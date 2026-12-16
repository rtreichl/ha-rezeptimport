"""Upload und Vorschau für den Rezeptimport."""

import asyncio
from datetime import timedelta
import json
import logging
import os
from hashlib import sha256
from pathlib import Path
import re
import shutil
import stat
import time
import uuid

from aiohttp import web
from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import HomeAssistantView, StaticPathConfig
from homeassistant.components.http.const import KEY_HASS, KEY_HASS_USER
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval
from PIL import Image, UnidentifiedImageError

from .cover import FULL_FRAME, preview_source, restore_photo
from .draft_fields import NUTRIENTS, TIME_LABELS, TOOL_VARIANTS, UNIT_VARIANTS, display_draft, valid_number
from .ingredients import catalog as index_foods, link_ingredients
from .mealie import ImportErrorMessage, Mealie, load_settings, publish
from .worker_files import WORKER_HEARTBEAT, heartbeat_mtime, install_worker_files, worker_current

DOMAIN = "rezeptimport"
FOOD_CATALOG = "rezeptimport_food_catalog"
FOOD_SYNC_INTERVAL = timedelta(days=1)
QUEUE = Path("/share/rezeptimport")
MAX_PHOTO = 12 * 1024 * 1024
MAX_PAGES = 6
MAX_QUEUED = 8
QUEUE_WAIT_SECONDS = 7200
WORKER_TASK_TIMEOUT = 600
PANEL = Path(__file__).with_name("panel.js")
PHOTO = re.compile(r"seite-[1-6]\.(jpg|png|webp)")
JOB = re.compile(r"[0-9a-f]{32}")
COVER = re.compile(r"[0-9a-f]{64}")
IMPORTED_RETENTION = timedelta(hours=24)
DRAFT_RETENTION = timedelta(days=7)
_LOGGER = logging.getLogger(__name__)


def expired(job, now):
    if (confirmed := job / "import-bestaetigt").is_file():
        return now - confirmed.stat().st_mtime >= IMPORTED_RETENTION.total_seconds()

    newest = job.stat().st_mtime
    for root, dirs, files in os.walk(job, followlinks=False):
        for name in dirs + files:
            try:
                newest = max(newest, (Path(root) / name).lstat().st_mtime)
            except FileNotFoundError:
                continue
    return now - newest >= DRAFT_RETENTION.total_seconds()


def clean_queue(queue, now):
    """Remove only expired importer jobs, excluding jobs locked by CodexInHA."""
    import fcntl

    if not queue.is_dir() or queue.is_symlink():
        return
    for job in queue.iterdir():
        if not JOB.fullmatch(job.name):
            continue
        try:
            fd = os.open(job, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
        except OSError:
            continue
        try:
            try:
                fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            except BlockingIOError:
                continue
            order = (job / "auftrag.json").lstat()
            if stat.S_ISREG(order.st_mode) and expired(job, now):
                shutil.rmtree(job)
        except FileNotFoundError:
            continue
        except OSError:
            _LOGGER.warning("Rezeptauftrag %s konnte nicht bereinigt werden", job.name)
        finally:
            os.close(fd)


def mark_imported(job):
    try:
        # Keep the first successful import time even when the request is repeated.
        (job / "import-bestaetigt").touch(exist_ok=False)
    except FileExistsError:
        pass
    except OSError:
        _LOGGER.warning("Löschfrist für Rezeptauftrag %s konnte nicht gespeichert werden", job.name)


def write_json(path, value):
    temp = path.with_name(f".{path.name}-{uuid.uuid4().hex}.tmp")
    temp.write_text(json.dumps(value, ensure_ascii=False, allow_nan=False), encoding="utf-8")
    os.replace(temp, path)


def draft_revision(draft):
    return sha256(json.dumps(draft, sort_keys=True, ensure_ascii=False).encode()).hexdigest()


def photo_extension(data):
    if data.startswith(b"\xff\xd8\xff"):
        return "jpg"
    if data.startswith(b"\x89PNG\r\n\x1a\n"):
        return "png"
    if data[:4] == b"RIFF" and data[8:12] == b"WEBP":
        return "webp"
    raise web.HTTPBadRequest(text="Bitte JPEG, PNG oder WebP wählen.")


def create_job(photos, owner):
    QUEUE.mkdir(mode=0o700, parents=True, exist_ok=True)
    now = time.time()
    waiting = (order for order in QUEUE.glob("*/auftrag.json") if not (order.parent / "status.json").exists())
    if sum(1 for order in waiting if now - heartbeat_mtime(order) < QUEUE_WAIT_SECONDS) >= MAX_QUEUED:
        raise web.HTTPServiceUnavailable(text="Es warten bereits mehrere Aufträge. Bitte später erneut versuchen.")
    job = QUEUE / uuid.uuid4().hex
    job.mkdir(mode=0o700)
    names = []
    for index, (extension, data) in enumerate(photos, 1):
        name = f"seite-{index}.{extension}"
        (job / name).write_bytes(data)
        names.append(name)
    write_json(job / "auftrag.json", {"owner": owner, "bilder": names, "created": time.time()})
    return job.name


def read_job(job_id, owner):
    if not JOB.fullmatch(job_id):
        raise web.HTTPNotFound()
    job = QUEUE / job_id
    try:
        order = json.loads((job / "auftrag.json").read_text(encoding="utf-8"))
    except FileNotFoundError as err:
        raise web.HTTPNotFound() from err
    if order["owner"] != owner:
        raise web.HTTPNotFound()
    return job, order


def open_drafts(owner):
    results = []
    for path in QUEUE.glob("*/entwurf.json"):
        job_id = path.parent.name
        try:
            job, order = read_job(job_id, owner)
            if (job / "import-bestaetigt").exists() or expired(job, time.time()):
                continue
            draft = json.loads(path.read_text(encoding="utf-8"))
            results.append({"id": job_id, "titel": draft["titel"], "created": order["created"]})
        except (web.HTTPNotFound, OSError, ValueError, KeyError):
            continue
    return sorted(results, key=lambda row: row["created"], reverse=True)


def job_status(job_id, owner, food_catalog=None):
    job, order = read_job(job_id, owner)
    if (path := job / "status.json").exists():
        state = json.loads(path.read_text(encoding="utf-8"))
    else:
        state = {"status": "wartet"}
    if state["status"] == "wartet" and time.time() - order["created"] >= QUEUE_WAIT_SECONDS:
        state = {"status": "fehler", "meldung": "Die Wartezeit des Auftrags ist abgelaufen. Lade die Fotos erneut hoch."}
    elif state["status"] == "liest" and time.time() - path.stat().st_mtime > WORKER_TASK_TIMEOUT:
        state = {"status": "fehler", "meldung": "Kein Ergebnis von CodexInHA. Prüfe, ob der Rezept-Worker läuft."}
    if state["status"] == "fertig":
        draft = json.loads((job / "entwurf.json").read_text(encoding="utf-8"))
        state["entwurf"] = display_draft(link_ingredients(draft, food_catalog))
    state["bilder"] = order["bilder"]
    return state


def cover_path(job, token):
    if token is None:
        return None
    if not isinstance(token, str) or not COVER.fullmatch(token):
        raise web.HTTPBadRequest(text="Ungültiges Titelbild.")
    path = job / f"titelbild-{token}.jpg"
    if not path.is_file():
        raise web.HTTPNotFound(text="Das gewählte Titelbild fehlt.")
    return path


def read_cover(job, token):
    path = cover_path(job, token)
    return path.read_bytes() if path else None


def preview_file(path):
    return preview_source(path.read_bytes())


def save_cover(job, source, corners, rotation):
    photo, warning = restore_photo(source, corners, rotation)
    return {"titelbild": store_cover(job, photo), "hinweis": warning}


def store_cover(job, photo):
    token = sha256(photo).hexdigest()
    target = job / f"titelbild-{token}.jpg"
    if not target.is_file():
        tmp = job / f".titelbild-{uuid.uuid4().hex}.tmp"
        tmp.write_bytes(photo)
        os.replace(tmp, target)
    return token


def retouch_status(job, source, *, start=False, studio=False):
    original = cover_path(job, source)
    task = job / f"{'studio' if studio else 'retusche'}-{source}"
    request = task / "quelle.jpg"
    status_file = task / "status.json"
    status = json.loads(status_file.read_text(encoding="utf-8")) if status_file.exists() else {"status": "wartet"}
    if studio and status["status"] in ("wartet", "liest", "fehler") and (start or request.exists()):
        if not -2 <= time.time() - heartbeat_mtime(WORKER_HEARTBEAT) < 20:
            return {"status": "fehler", "meldung": "Der CodexInHA-Worker antwortet nicht. Prüfe, ob CodexInHA läuft."}
        if not worker_current():
            return {"status": "fehler", "meldung": "Der CodexInHA-Worker läuft noch mit einer alten Version. Starte die CodexInHA-App neu."}
    retry = start and status["status"] == "fehler"
    if start and (retry or not request.exists()):
        task.mkdir(mode=0o700, exist_ok=True)
        temporary = task / f".quelle-{uuid.uuid4().hex}.tmp"
        temporary.write_bytes(original.read_bytes())
        os.replace(temporary, request)
        if retry:
            status_file.unlink(missing_ok=True)
            status = {"status": "wartet"}
    if not request.is_file():
        raise web.HTTPNotFound()
    if status["status"] in ("wartet", "liest") and time.time() - request.stat().st_mtime > 600:
        return {"status": "fehler", "meldung": "Die Retusche dauert zu lange. Der bisherige Ausschnitt bleibt verfügbar."}
    if status["status"] == "fertig":
        try:
            if "titelbild" not in status:
                photo = preview_source((task / "ergebnis").read_bytes())
                status["titelbild"] = store_cover(job, photo)
                write_json(status_file, status)
            (task / "ergebnis").unlink(missing_ok=True)
        except (OSError, ValueError, Image.DecompressionBombError):
            status = {"status": "fehler", "meldung": "CodexInHA hat eine ungültige Bilddatei zurückgegeben."}
            write_json(status_file, status)
            (task / "ergebnis").unlink(missing_ok=True)
    return status


def validate_draft(job, draft):
    def is_text_list(items):
        return isinstance(items, list) and all(isinstance(item, str) for item in items)

    for name in ("schritte", "zeiten", "utensilien", "utensilien_anlegen"):
        if not is_text_list(draft.get(name, [])):
            raise web.HTTPBadRequest(text="Ungültige Rezeptangaben.")
    for row in draft["zutaten"]:
        if any(row.get(name) is not None and not isinstance(row[name], str)
               for name in ("einheit", "gruppe", "notiz", "mealie_originalname", "mealie_food_choice", "mealie_unit_choice")):
            raise web.HTTPBadRequest(text="Ungültige Zutatenangaben.")
        if row.get("menge") is not None and not valid_number(row["menge"]):
            raise web.HTTPBadRequest(text="Ungültige Zutatenmenge.")
    if draft.get("portionen") is not None and not valid_number(draft["portionen"]):
        raise web.HTTPBadRequest(text="Ungültige Portionszahl.")
    durations = draft.get("dauer", {})
    if not isinstance(durations, dict) or any(
        field not in TIME_LABELS or type(value) is not int or not 1 <= value <= 525600
        for field, value in durations.items()
    ):
        raise web.HTTPBadRequest(text="Bitte Zeiten in ganzen Minuten angeben.")
    nutrition = draft.get("naehrwerte", {})
    if not isinstance(nutrition, dict) or any(
        field not in NUTRIENTS or not isinstance(row, dict) or not valid_number(row.get("wert"))
        or row.get("herkunft") not in ("quelle", "geschätzt", "manuell")
        for field, row in nutrition.items()
    ):
        raise web.HTTPBadRequest(text="Ungültige Nährwerte.")
    if any(draft.get(name) is not None and not isinstance(draft[name], str)
           for name in ("beschreibung", "urspruengliche_url")):
        raise web.HTTPBadRequest(text="Ungültige Beschreibung oder Quellen-URL.")
    cover_path(job, draft.get("titelbild"))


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

    async def post(self, request, job_id=None, photo=None):
        hass, user = self.context(request)
        if job_id and photo and (edit := re.fullmatch(r"(retusche|studio)-([0-9a-f]{64})", photo)):
            async with hass.data[DOMAIN]:
                job, _ = await hass.async_add_executor_job(read_job, job_id, user.id)
                status = await hass.async_add_executor_job(
                    lambda: retouch_status(job, edit[2], start=True, studio=edit[1] == "studio")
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
                async with hass.data[DOMAIN]:
                    await hass.async_add_executor_job(read_job, job_id, user.id)
                    result = await hass.async_add_executor_job(save_cover, job, source, corners, rotation)
            except (ValueError, Image.DecompressionBombError) as err:
                raise web.HTTPBadRequest(text=str(err)) from err
            except (UnidentifiedImageError, OSError) as err:
                raise web.HTTPBadRequest(text="Das Foto konnte nicht verarbeitet werden.") from err
            return self.json(result)
        if job_id and photo == "mealie":
            lock = hass.data[DOMAIN]
            async with lock:
                state = await hass.async_add_executor_job(job_status, job_id, user.id, hass.data.get(FOOD_CATALOG))
                if state["status"] != "fertig":
                    raise web.HTTPConflict(text="Der Entwurf ist noch nicht fertig.")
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

                    result, pending = await publish(
                        api, draft, job_id, user.name or user.id, cover,
                        confirmed=confirmed, load_cover=load_original_cover,
                    )
                    await hass.async_add_executor_job(mark_imported, job)
                except ImportErrorMessage as err:
                    raise web.HTTPConflict(text=str(err)) from err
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
        async with hass.data[DOMAIN]:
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
                raise web.HTTPConflict(text=str(err)) from err
            return self.json({
                "units": [{field: entry.get(field) for field in ("id", "name", "pluralName", "abbreviation", "pluralAbbreviation", "aliases")}
                          for entry in catalog["units"]],
                "tools": [entry["name"] for entry in catalog["tools"]],
                "unit_variants": UNIT_VARIANTS, "tool_variants": TOOL_VARIANTS,
            })
        if photo is not None:
            job, order = await hass.async_add_executor_job(read_job, job_id, user.id)
            if edit := re.fullmatch(r"(retusche|studio)-([0-9a-f]{64})", photo):
                async with hass.data[DOMAIN]:
                    await hass.async_add_executor_job(read_job, job_id, user.id)
                    return self.json(await hass.async_add_executor_job(
                        lambda: retouch_status(job, edit[2], studio=edit[1] == "studio")
                    ))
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
            if not PHOTO.fullmatch(photo):
                raise web.HTTPNotFound()
            if photo not in order["bilder"]:
                raise web.HTTPNotFound()
            return web.FileResponse(job / photo, headers={"Cache-Control": "private, no-store"})
        return self.json(await hass.async_add_executor_job(
            job_status, job_id, user.id, hass.data.get(FOOD_CATALOG)
        ))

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
        job, _ = await hass.async_add_executor_job(read_job, job_id, user.id)
        if not isinstance(draft.get("zutaten"), list) or not all(
            isinstance(item, dict) and isinstance(item.get("name"), str)
            for item in draft["zutaten"]
        ):
            raise web.HTTPBadRequest(text="Ungültige Zutatenliste.")
        editable = ("titel", "beschreibung", "portionen", "dauer", "zeiten", "zutaten", "schritte",
                    "utensilien", "utensilien_anlegen", "urspruengliche_url", "naehrwerte", "titelbild")
        async with hass.data[DOMAIN]:
            food_catalog = hass.data.get(FOOD_CATALOG)
            state = await hass.async_add_executor_job(job_status, job_id, user.id, food_catalog)
            if state["status"] != "fertig":
                raise web.HTTPConflict(text="Der Entwurf ist noch nicht fertig.")
            changes = {name: draft[name] for name in editable if name in draft}
            if "zutaten" in changes:
                # Only carry server-resolved IDs forward for unchanged ingredient names.
                known = {row["name"]: row.get("mealie_food_id") for row in state["entwurf"]["zutaten"]
                         if not row.get("mealie_food_choice")}
                for row in changes["zutaten"]:
                    row.pop("mealie_food_id", None)
                    if not row.get("mealie_food_choice") and (food_id := known.get(row["name"].strip())):
                        row["mealie_food_id"] = food_id
            draft = {**state["entwurf"], **changes}
            await hass.async_add_executor_job(validate_draft, job, draft)
            draft = await hass.async_add_executor_job(link_ingredients, draft, food_catalog)
            await hass.async_add_executor_job(write_json, job / "entwurf.json", draft)
        return self.json({"gespeichert": True, "entwurf": draft, "version": draft_revision(display_draft(draft))})


async def async_setup(hass, config):
    hass.http.register_view(RezeptView())
    await hass.http.async_register_static_paths([
        StaticPathConfig("/api/rezeptimport-panel.js", str(PANEL), False),
    ])
    return True


async def async_migrate_entry(hass, entry):
    if entry.version != 1:
        return False
    data = dict(entry.data)
    if not {"url", "token"} <= data.keys():
        try:
            base, token = await hass.async_add_executor_job(load_settings, hass.config.config_dir)
        except ImportErrorMessage:
            pass
        else:
            data.update(url=base, token=token)
    hass.config_entries.async_update_entry(entry, data=data, version=2)
    return True


async def async_setup_entry(hass, entry):
    from .repairs import async_check_worker_issue

    try:
        await hass.async_add_executor_job(install_worker_files)
    except OSError as err:
        raise ConfigEntryNotReady(f"Cannot install CodexInHA worker files: {err}") from err

    version = await hass.async_add_executor_job(
        lambda: json.loads(PANEL.with_name("manifest.json").read_text(encoding="utf-8"))["version"]
    )
    await panel_custom.async_register_panel(
        hass, frontend_url_path=DOMAIN, webcomponent_name="rezeptimport-panel",
        sidebar_title="Rezeptimport", sidebar_icon="mdi:book-open-page-variant",
        module_url=f"/api/rezeptimport-panel.js?v={version}",
        require_admin=True,
    )
    lock = hass.data[DOMAIN] = asyncio.Lock()
    last_food_sync = None
    sync_failed = False

    async def refresh_foods(_now=None):
        nonlocal last_food_sync, sync_failed
        if last_food_sync is not None and time.monotonic() - last_food_sync < FOOD_SYNC_INTERVAL.total_seconds():
            return
        try:
            api = Mealie(async_get_clientsession(hass), entry.data["url"], entry.data["token"])
            rows = await api.foods()
            food_catalog = await hass.async_add_executor_job(index_foods, rows)
        except (ImportErrorMessage, TypeError, ValueError):
            if not sync_failed:
                _LOGGER.warning("Mealie-Zutatenkatalog konnte nicht aktualisiert werden. Neuer Versuch in fünf Minuten")
            sync_failed = True
            return
        if hass.data.get(DOMAIN) is lock:
            hass.data[FOOD_CATALOG] = food_catalog
            last_food_sync = time.monotonic()
            sync_failed = False

    async def cleanup(_now):
        async with lock:
            await hass.async_add_executor_job(clean_queue, QUEUE, time.time())

    async def check_worker(_now):
        await async_check_worker_issue(hass, entry)

    entry.async_on_unload(async_track_time_interval(hass, cleanup, timedelta(minutes=15)))
    await check_worker(None)
    entry.async_on_unload(async_track_time_interval(hass, check_worker, timedelta(minutes=1)))
    if {"url", "token"} <= entry.data.keys():
        entry.async_create_background_task(hass, refresh_foods(), "rezeptimport-foods")
        entry.async_on_unload(async_track_time_interval(hass, refresh_foods, timedelta(minutes=5)))
    return True


async def async_unload_entry(hass, entry):
    hass.data[DOMAIN] = False
    hass.data.pop(FOOD_CATALOG, None)
    frontend.async_remove_panel(hass, DOMAIN)
    return True
