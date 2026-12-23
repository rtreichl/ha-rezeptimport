"""Authenticated HTTP endpoints for the Rezeptimport panel."""
import re
import time

from aiohttp import web
from homeassistant.components.http import HomeAssistantView
from homeassistant.components.http.const import KEY_HASS, KEY_HASS_USER
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from PIL import Image, UnidentifiedImageError

from .const import DOMAIN, FOOD_CATALOG
from .cover import FULL_FRAME
from .draft_fields import NUTRIENTS, TOOL_VARIANTS, UNIT_VARIANTS, display_draft
from .ingredients import key, link_ingredients
from .jobs import (
    COVER, IMPORT_COVER, IMPORT_MISSING, IMPORT_STARTED, IMPORT_UNKNOWN, JOB, MAX_PAGES, MAX_PHOTO, cover_path,
    create_job, delete_draft, draft_revision, import_marker, job_status, mark_import, mark_imported, open_drafts, photo_extension, preview_file,
    read_cover, read_job, retouch_status, save_cover, validate_draft, write_json,
)
from .mealie import ImportErrorMessage, Mealie, MealieHTTPError, import_state, publish
from .worker_files import WORKER_HEARTBEAT, heartbeat_mtime

# Mealie may still finish an import for a while after the request for it was cut off.
LATE_IMPORT_SECONDS = 300


class RezeptView(HomeAssistantView):
    """Autorisierter Zugriff auf einen Rezeptauftrag."""

    url = "/api/rezeptimport"
    extra_urls = ["/api/rezeptimport/{job_id}", "/api/rezeptimport/{job_id}/{photo}"]
    name = "api:rezeptimport"

    @staticmethod
    def context(request):
        hass, user = request.app[KEY_HASS], request[KEY_HASS_USER]
        if not user.is_admin:
            raise web.HTTPForbidden()
        if not hass.data.get(DOMAIN, False):
            raise web.HTTPServiceUnavailable()
        return hass, user

    @staticmethod
    async def mealie(hass):
        entry = next(iter(hass.config_entries.async_entries(DOMAIN)), None)
        if entry is None or not {"url", "token"} <= entry.data.keys():
            raise ImportErrorMessage("Bitte die Mealie-Verbindung unter Rezeptimport → Neu konfigurieren einrichten.")
        base, token = entry.data["url"], entry.data["token"]
        return Mealie(async_get_clientsession(hass), base, token)

    async def reconcile_import(self, hass, job_id, user, state, marker):
        """Settle an import that started without a recorded result."""
        job, _ = await hass.async_add_executor_job(read_job, job_id, user.id)
        try:
            result, hint = await import_state(await self.mealie(hass), job_id)
        except ImportErrorMessage as err:
            self.check_auth(hass, err)
            if marker == IMPORT_UNKNOWN:
                return {"status": "import_offen", "meldung":
                        "Mealie ist nicht erreichbar. Ob der Import abgeschlossen wurde, wird weiter geprüft …"}
            return {**state, "titelbild_offen": marker == IMPORT_COVER, "import_ungeprueft": True}
        if result == "importiert":
            await hass.async_add_executor_job(mark_imported, job)
            if marker == IMPORT_MISSING:
                # The draft was editable again before Mealie finished the import.
                late = "Falls du den Entwurf nach dem Import geändert hast, übernimm das direkt in Mealie."
                hint = f"{hint} {late}" if hint else late
            return {**state, "importiert": True, "import_hinweis": hint}
        if result == "fehlt" and marker == IMPORT_UNKNOWN:
            started = await hass.async_add_executor_job(lambda: (job / IMPORT_STARTED).stat().st_mtime)
            if abs(time.time() - started) < LATE_IMPORT_SECONDS:
                return {"status": "import_offen", "meldung":
                        "Das Rezept ist noch nicht in Mealie angekommen. Das wird bis zu fünf Minuten lang weiter geprüft …"}
        settled = IMPORT_COVER if result == "titelbild" else IMPORT_MISSING
        if settled != marker:
            await hass.async_add_executor_job(mark_import, job, settled)
        return {**state, "titelbild_offen": settled == IMPORT_COVER}

    async def post(self, request, job_id=None, photo=None):
        hass, user = self.context(request)
        if job_id is not None and not JOB.fullmatch(job_id):
            raise web.HTTPNotFound()
        if job_id and photo and (edit := re.fullmatch(r"studio-([0-9a-f]{64})", photo)):
            async with hass.data[DOMAIN].for_key(job_id):
                job, _ = await hass.async_add_executor_job(read_job, job_id, user.id)
                status = await hass.async_add_executor_job(
                    lambda: retouch_status(job, edit[1], start=True)
                )
            return self.json(status, status_code=202)
        if job_id and photo == "titelbild":
            job, order = await hass.async_add_executor_job(read_job, job_id, user.id)
            state = await hass.async_add_executor_job(job_status, job_id, user.id, hass.data.get(FOOD_CATALOG))
            if state["status"] != "fertig":
                raise web.HTTPConflict(text="Der Entwurf ist noch nicht fertig.")
            if request.content_type.startswith("multipart/"):
                reader = await request.multipart()
                part = await reader.next()
                if part is None or part.name != "foto":
                    raise web.HTTPBadRequest(text="Bitte ein Gerichtsfoto wählen.")
                source = bytearray()
                while chunk := await part.read_chunk():
                    source.extend(chunk)
                    if len(source) > MAX_PHOTO:
                        raise web.HTTPRequestEntityTooLarge(max_size=MAX_PHOTO, actual_size=len(source))
                photo_extension(source)
                corners, rotation = FULL_FRAME, 0
            else:
                if request.content_length is None or request.content_length > 4096:
                    raise web.HTTPBadRequest(text="Ungültige Bildauswahl.")
                try:
                    selection = await request.json()
                except ValueError as err:
                    raise web.HTTPBadRequest(text="Ungültige Bildauswahl.") from err
                if not isinstance(selection, dict) or selection.get("seite") not in order["bilder"]:
                    raise web.HTTPBadRequest(text="Diese Rezeptseite ist nicht verfügbar.")
                source = await hass.async_add_executor_job((job / selection["seite"]).read_bytes)
                corners, rotation = selection.get("ecken"), selection.get("drehung", 0)
            try:
                async with hass.data[DOMAIN].for_key(job_id):
                    await hass.async_add_executor_job(read_job, job_id, user.id)
                    result = await hass.async_add_executor_job(save_cover, job, source, corners, rotation)
            except (ValueError, Image.DecompressionBombError) as err:
                raise web.HTTPBadRequest(text=str(err)) from err
            except (UnidentifiedImageError, OSError) as err:
                raise web.HTTPBadRequest(text="Das Foto konnte nicht verarbeitet werden.") from err
            return self.json(result)
        if job_id and photo == "mealie":
            if hass.data.get(FOOD_CATALOG) is None:
                raise web.HTTPConflict(text="Die Mealie-Zutatenliste ist noch nicht geladen. Versuche es in fünf Minuten erneut.")
            lock = hass.data[DOMAIN].for_key(job_id)
            async with lock:
                state = await hass.async_add_executor_job(job_status, job_id, user.id, hass.data.get(FOOD_CATALOG))
                if state["status"] != "fertig":
                    raise web.HTTPConflict(text="Der Entwurf ist noch nicht fertig.")
                if state["importmarke"] == IMPORT_UNKNOWN:
                    raise web.HTTPConflict(text="Der Import nach Mealie ist noch nicht bestätigt. Öffne den Entwurf erneut.")
                if request.query.get("version") != draft_revision(state["entwurf"]):
                    raise web.HTTPConflict(text="Der Entwurf wurde inzwischen geändert. Bitte erneut prüfen und speichern.")
                try:
                    job, _ = await hass.async_add_executor_job(read_job, job_id, user.id)
                    draft = state["entwurf"]
                    cover = await hass.async_add_executor_job(read_cover, job, draft.get("titelbild"))
                    api = await self.mealie(hass)
                    confirmed = await hass.async_add_executor_job((job / "import-bestaetigt").is_file)

                    async def load_original_cover(token):
                        try:
                            return await hass.async_add_executor_job(read_cover, job, token)
                        except web.HTTPNotFound:
                            return None

                    async def record_import(marker):
                        await hass.async_add_executor_job(mark_import, job, marker)

                    locks = hass.data[DOMAIN]
                    async with locks.for_key("title:" + key(draft["titel"])):
                        result, pending = await publish(
                            api, draft, job_id, user.name or user.id, cover,
                            mark_import=record_import, confirmed=confirmed, load_cover=load_original_cover, locks=locks,
                        )
                    await hass.async_add_executor_job(mark_imported, job)
                except ImportErrorMessage as err:
                    self.check_auth(hass, err)
                    raise web.HTTPConflict(text=str(err)) from err
            if api is not None and api.updated_food_catalog is not None and hass.data.get(DOMAIN) is locks:
                hass.data[FOOD_CATALOG] = api.updated_food_catalog
            return self.json({"titel": result["name"], "slug": result["slug"], "offene_utensilien": pending,
                              "nur_titelbild": result.get("nur_titelbild", False)})
        if job_id is not None or not request.content_type.startswith("multipart/"):
            raise web.HTTPBadRequest(text="Fotos als Upload senden.")
        files = []
        total_size = 0
        reader = await request.multipart()
        async for part in reader:
            if part.name != "foto" or len(files) >= MAX_PAGES:
                raise web.HTTPBadRequest(text=f"Maximal {MAX_PAGES} Rezeptseiten pro Auftrag.")
            buf = bytearray()
            while chunk := await part.read_chunk():
                buf.extend(chunk)
                total_size += len(chunk)
                if len(buf) > MAX_PHOTO or total_size > 30 * 1024 * 1024:
                    raise web.HTTPRequestEntityTooLarge(max_size=MAX_PHOTO, actual_size=total_size)
            files.append((photo_extension(buf), buf))
        if not files:
            raise web.HTTPBadRequest(text="Bitte mindestens ein Foto wählen.")
        if not -2 <= time.time() - await hass.async_add_executor_job(heartbeat_mtime, WORKER_HEARTBEAT) < 20:
            raise web.HTTPServiceUnavailable(text="CodexInHA antwortet nicht. Prüfe die Home-Assistant-Reparaturen.")
        async with hass.data[DOMAIN].for_key("queue"):
            job = await hass.async_add_executor_job(create_job, files, user.id)
        return self.json({"id": job}, status_code=202)

    async def get(self, request, job_id=None, photo=None):
        hass, user = self.context(request)
        if not job_id:
            return self.json(await hass.async_add_executor_job(open_drafts, user.id))
        if photo == "katalog":
            await hass.async_add_executor_job(read_job, job_id, user.id)
            try:
                api = await self.mealie(hass)
                catalog = await api.catalog()
            except ImportErrorMessage as err:
                self.check_auth(hass, err)
                raise web.HTTPConflict(text=str(err)) from err
            return self.json({
                "units": [{field: entry.get(field) for field in ("id", "name", "pluralName", "abbreviation", "pluralAbbreviation", "aliases")}
                          for entry in catalog["units"]],
                "tools": [entry["name"] for entry in catalog["tools"]],
                "unit_variants": UNIT_VARIANTS, "tool_variants": TOOL_VARIANTS,
            })
        if photo is not None:
            job, order = await hass.async_add_executor_job(read_job, job_id, user.id)
            if edit := re.fullmatch(r"studio-([0-9a-f]{64})", photo):
                async with hass.data[DOMAIN].for_key(job_id):
                    await hass.async_add_executor_job(read_job, job_id, user.id)
                    return self.json(await hass.async_add_executor_job(retouch_status, job, edit[1]))
            if COVER.fullmatch(photo):
                path = await hass.async_add_executor_job(cover_path, job, photo)
                return web.FileResponse(path, headers={"Cache-Control": "private, no-store"})
            if photo.endswith("-vorschau") and photo.removesuffix("-vorschau") in order["bilder"]:
                path = job / photo.removesuffix("-vorschau")
                try:
                    data = await hass.async_add_executor_job(preview_file, path)
                except (OSError, ValueError, Image.DecompressionBombError) as err:
                    raise web.HTTPBadRequest(text="Für diese Seite konnte keine Bildvorschau erstellt werden.") from err
                return web.Response(body=data, content_type="image/jpeg", headers={"Cache-Control": "private, no-store"})
            raise web.HTTPNotFound()
        async with hass.data[DOMAIN].for_key(job_id):
            state = await hass.async_add_executor_job(
                job_status, job_id, user.id, hass.data.get(FOOD_CATALOG)
            )
            if (marker := state.pop("importmarke", None)) is not None:
                state = await self.reconcile_import(hass, job_id, user, state, marker)
        if state["status"] == "fertig":
            state["nutrients"] = {field: [label, unit] for field, (label, unit, _) in NUTRIENTS.items()}
        return self.json(state)

    async def delete(self, request, job_id=None, photo=None):
        hass, user = self.context(request)
        if not job_id or photo is not None or not JOB.fullmatch(job_id):
            raise web.HTTPNotFound()
        async with hass.data[DOMAIN].for_key(job_id):
            job, _ = await hass.async_add_executor_job(read_job, job_id, user.id)
            marker = await hass.async_add_executor_job(import_marker, job)
            # A known missing cover is refused by delete_draft. Only opening the draft may settle it.
            if marker not in (None, IMPORT_COVER):
                # Mealie may have finished the import since the last check, and then still needs the cover.
                state = await self.reconcile_import(hass, job_id, user, {}, marker)
                if state.get("importiert"):
                    raise web.HTTPConflict(text="Dieses Rezept ist inzwischen in Mealie importiert. Öffne den Entwurf erneut.")
                if marker == IMPORT_MISSING and state.get("import_ungeprueft"):
                    raise web.HTTPConflict(text="Mealie ist nicht erreichbar. Vor dem Löschen muss geprüft werden, "
                                                "ob ein früherer Import doch noch angekommen ist. Versuche es später erneut.")
            await hass.async_add_executor_job(delete_draft, job_id, user.id)
        return web.Response(status=204)

    async def put(self, request, job_id=None, photo=None):
        hass, user = self.context(request)
        if not job_id or photo or request.content_length is None or request.content_length > 131072:
            raise web.HTTPBadRequest(text="Ungültiger Entwurf.")
        try:
            draft = await request.json()
        except ValueError as err:
            raise web.HTTPBadRequest(text="Ungültiger Entwurf.") from err
        if not isinstance(draft, dict) or not isinstance(draft.get("titel"), str) or not draft["titel"].strip():
            raise web.HTTPBadRequest(text="Bitte einen Titel eingeben.")
        if not JOB.fullmatch(job_id):
            raise web.HTTPNotFound()
        save_id = draft.get("speicher_id")
        if save_id is not None and (not isinstance(save_id, str) or not JOB.fullmatch(save_id)):
            raise web.HTTPBadRequest(text="Ungültige Speicher-ID.")
        if not isinstance(draft.get("zutaten"), list) or not all(
            isinstance(item, dict) and isinstance(item.get("name"), str)
            for item in draft["zutaten"]
        ):
            raise web.HTTPBadRequest(text="Ungültige Zutatenliste.")
        editable = ("titel", "beschreibung", "portionen", "dauer", "zeiten", "zutaten", "schritte",
                    "utensilien", "utensilien_anlegen", "urspruengliche_url", "naehrwerte", "titelbild")
        async with hass.data[DOMAIN].for_key(job_id):
            job, _ = await hass.async_add_executor_job(read_job, job_id, user.id)
            food_catalog = hass.data.get(FOOD_CATALOG)
            state = await hass.async_add_executor_job(job_status, job_id, user.id, food_catalog)
            if state["status"] != "fertig":
                raise web.HTTPConflict(text="Der Entwurf ist noch nicht fertig.")
            if save_id is not None and save_id == state["speicher_id"]:
                return self.json({"gespeichert": True, "entwurf": state["entwurf"],
                                  "version": draft_revision(state["entwurf"]),
                                  "gespeicherte_version": state["gespeicherte_version"]})
            if state["importiert"]:
                raise web.HTTPConflict(text="Dieses Rezept ist bereits in Mealie importiert. Ändere es direkt in Mealie.")
            if state["importmarke"] == IMPORT_UNKNOWN:
                raise web.HTTPConflict(text="Der Import nach Mealie ist noch nicht bestätigt. Öffne den Entwurf erneut.")
            if (expected := draft.get("gespeicherte_version")) is not None and expected != state["gespeicherte_version"]:
                raise web.HTTPConflict(text="Dieser Entwurf wurde anderswo geändert. Öffne ihn erneut, bevor du speicherst.")
            changes = {name: draft[name] for name in editable if name in draft}
            if "zutaten" in changes:
                # Only accept IDs this draft already holds. Names can be shared by several foods.
                known = {}
                for row in state["entwurf"]["zutaten"]:
                    if not row.get("mealie_food_choice"):
                        known.setdefault(row["name"], set()).add(row.get("mealie_food_id"))
                linked = set().union(*known.values()) - {None}
                for row in changes["zutaten"]:
                    same_name = known.get(row["name"].strip(), set())
                    by_name = next(iter(same_name)) if len(same_name) == 1 else None
                    food_id = row.pop("mealie_food_id", by_name)
                    if not row.get("mealie_food_choice") and isinstance(food_id, str) and food_id in linked:
                        row["mealie_food_id"] = food_id
            draft = {**state["entwurf"], **changes}
            await hass.async_add_executor_job(validate_draft, job, draft)
            draft = await hass.async_add_executor_job(link_ingredients, draft, food_catalog)
            stored = {**draft, "speicher_id": save_id} if save_id is not None else draft
            await hass.async_add_executor_job(write_json, job / "entwurf.json", stored)
        return self.json({"gespeichert": True, "entwurf": draft, "version": draft_revision(display_draft(draft)),
                          "gespeicherte_version": draft_revision(stored)})

    @staticmethod
    def check_auth(hass, error):
        if isinstance(error, MealieHTTPError) and error.status == 401:
            entries = hass.config_entries.async_entries(DOMAIN)
            if entries:
                entries[0].async_start_reauth_if_available(hass)
