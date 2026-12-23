"""Publish a reviewed draft as a new recipe in Mealie."""

import asyncio
import io
import json
import re
import zipfile
from hashlib import sha256
from pathlib import Path
from urllib.parse import quote, urlsplit
from uuid import UUID

from aiohttp import ClientError, FormData

from .draft_fields import NUTRIENTS, match_catalog, recipe_nutrition, recipe_times, unique_names
from .ingredients import catalog as index_foods, key, link_ingredients
from .jobs import IMPORT_COVER, IMPORT_MISSING, IMPORT_UNKNOWN


class ImportErrorMessage(Exception):
    """Report a Mealie import problem to the panel."""


class MealieHTTPError(ImportErrorMessage):
    def __init__(self, status):
        super().__init__(f"Mealie meldet HTTP {status}.")
        self.status = status


def validate_settings(base, token):
    base, token = base.strip().rstrip("/"), token.strip()
    url = urlsplit(base)
    if (url.scheme not in ("http", "https") or not url.hostname or url.username
            or url.password or url.query or url.fragment or not token
            or any(character.isspace() for character in base + token)):
        raise ValueError("Invalid Mealie URL or token")
    return base, token


def load_settings(config_dir):
    path = Path(config_dir) / "rezeptimport-mealie.local.json"
    try:
        settings = json.loads(path.read_text(encoding="utf-8"))
        return validate_settings(settings["url"], settings["token"])
    except (OSError, ValueError, KeyError, TypeError, AttributeError) as err:
        raise ImportErrorMessage("Bitte zuerst die Mealie-Verbindung für den Rezeptimport einrichten.") from err



class Mealie:
    def __init__(self, session, base, token):
        self.session = session
        self.base = base
        self.headers = {"Authorization": f"Bearer {token}"}
        self.updated_food_catalog = None

    async def request(self, method, path, *, missing=False, **kwargs):
        try:
            async with self.session.request(
                method, self.base + "/api" + path, headers=self.headers,
                timeout=25, allow_redirects=False, **kwargs,
            ) as response:
                if missing and response.status == 404:
                    return None
                if response.status >= 300:
                    raise MealieHTTPError(response.status)
                return await response.json()
        except (ClientError, TimeoutError, ValueError) as err:
            raise ImportErrorMessage("Mealie konnte nicht erreicht oder gelesen werden. Bitte erneut versuchen.") from err

    async def entries(self, path, **filters):
        entries = []
        page = 1
        while True:
            result = await self.request("GET", path, params={**filters, "page": page, "perPage": 100})
            entries.extend(result["items"])
            if page >= result["total_pages"]:
                return entries
            page += 1

    async def catalog(self):
        units, tools = await asyncio.gather(self.entries("/units"), self.entries("/organizers/tools"))
        return {"units": units, "tools": tools}

    async def approved_foods(self, rows):
        created = {}
        indexed = index_foods(await self.foods())
        for name in unique_names(row["name"] for row in rows if row.get("mealie_food_create")):
            candidate = link_ingredients({"zutaten": [{"name": name}]}, indexed)["zutaten"][0]
            if candidate["mealie_status"] == "mehrdeutig":
                raise ImportErrorMessage(f"Bitte die Mealie-Zutat für „{name}“ ausdrücklich auswählen.")
            if candidate["mealie_food_id"]:
                record = await self.request("GET", f"/foods/{quote(candidate['mealie_food_id'], safe='')}")
            else:
                try:
                    record = await self.request("POST", "/foods", json={"name": name})
                except MealieHTTPError as err:
                    if err.status not in (400, 409, 422):
                        raise
                    indexed = index_foods(await self.foods())
                    fixture = link_ingredients({"zutaten": [{"name": name}]}, indexed)
                    food_id = fixture["zutaten"][0]["mealie_food_id"]
                    if not food_id:
                        raise
                    record = await self.request("GET", f"/foods/{quote(food_id, safe='')}")
                indexed[0][record["id"]] = record["name"]
                indexed[1][key(record["name"])].add(record["id"])
            created[key(name)] = record
        self.updated_food_catalog = indexed
        return created

    async def foods(self):
        """Return a complete catalog using Mealie's unpaginated list option."""
        try:
            result = await self.request("GET", "/foods", params={"page": 1, "perPage": -1, "orderBy": "id"})
            rows = [
                (item["id"], item["name"], item.get("pluralName"),
                 [alias["name"] for alias in item.get("aliases") or []])
                for item in result["items"]
            ]
            if (len(rows) != result["total"] or len({row[0] for row in rows}) != len(rows)
                    or any(not isinstance(food_id, str) or not isinstance(name, str) for food_id, name, _, _ in rows)):
                raise ValueError("Incomplete food catalog")
            return rows
        except (AttributeError, KeyError, TypeError, ValueError) as err:
            raise ImportErrorMessage("Der Mealie-Zutatenkatalog konnte nicht vollständig gelesen werden.") from err

    async def ensure_organizer(self, path, name, catalog, *, tool=False):
        for entry in catalog:
            if key(entry["name"]) == key(name):
                return entry
        try:
            return await self.request("POST", path, json={"name": name})
        except MealieHTTPError as err:
            if err.status not in (400, 409, 422):
                raise
            # The organizer may have been created by another client since the preview.
            refreshed = await self.entries(path)
            if tool:
                found, _ = match_catalog(name, refreshed)
                if found:
                    return found
            else:
                for entry in refreshed:
                    if key(entry["name"]) == key(name):
                        return entry
            raise


def recipe_data(draft, job_id, foods, units, tags, tools, pending_tools, *, has_cover, approved_foods=None):
    general = []
    sections = {}
    for row in draft["zutaten"]:
        title = " ".join((row.get("gruppe") or "").split())
        if title:
            sections.setdefault(key(title), (title, []))[1].append(row)
        else:
            general.append(row)

    # Mealie treats a title as the start of a section. Unassigned rows go first.
    ingredients = []
    ordered = (
        (row, title if index == 0 else None)
        for title, rows in [(None, general), *sections.values()]
        for index, row in enumerate(rows)
    )
    for row, title in ordered:
        quantity, unit, note = row.get("menge"), row.get("einheit"), row.get("notiz")
        name = row["name"].strip()
        if not name:
            raise ImportErrorMessage("Bitte leere Zutatenzeilen korrigieren.")
        original = " ".join(filter(None, (str(quantity) if quantity is not None else "", unit, name, note)))
        food = foods.get(row.get("mealie_food_id"))
        if not food and row.get("mealie_food_create") and approved_foods:
            food = approved_foods.get(key(name))
        if row.get("mealie_food_choice") and not food:
            raise ImportErrorMessage(f"Die gewählte Mealie-Zutat für „{name}“ fehlt. Bitte die Auswahl aktualisieren.")
        unit_choice = row.get("mealie_unit_choice")
        if unit_choice:
            linked_unit = next((entry for entry in units if entry["id"] == unit_choice), None)
            if not linked_unit:
                raise ImportErrorMessage(f"Die gewählte Mealie-Einheit für „{name}“ fehlt. Bitte die Auswahl aktualisieren.")
        else:
            linked_unit, _ = match_catalog(unit, units, unit=True)
        item = {"title": title, "originalText": original}
        if food or linked_unit or quantity is not None:
            remainder = " · ".join(filter(None, (
                unit if not linked_unit else None, name if not food else None, note,
            )))
            item.update(quantity=quantity or 0, food=food, unit=linked_unit, note=remainder)
        else:
            item["note"] = original
        ingredients.append(item)
    if not ingredients or not draft["schritte"]:
        raise ImportErrorMessage("Bitte Zutaten und Zubereitungsschritte ergänzen.")

    notes = []
    if draft.get("zeiten"):
        notes.append({"title": "Zeiten und Geräteeinstellungen", "text": "\n".join(draft["zeiten"])})
    if pending_tools:
        notes.append({"title": "Weitere Utensilien", "text": ", ".join(pending_tools)})
    portions = draft.get("portionen")
    nutrition = recipe_nutrition(draft)
    extras = {"rezeptimport_job": job_id}
    if has_cover:
        extras["rezeptimport_titelbild"] = draft["titelbild"]
    if nutrition:
        estimated = [NUTRIENTS[field][0] for field, row in draft["naehrwerte"].items()
                     if row["herkunft"] == "geschätzt"]
        if estimated:
            notes.append({"title": "Geschätzte Nährwerte pro Portion", "text": ", ".join(estimated)})
        extras["rezeptimport_naehrwertquellen"] = json.dumps(
            {field: row["herkunft"] for field, row in draft["naehrwerte"].items()}, ensure_ascii=False,
        )

    result = {
        "id": str(UUID(job_id)), "name": draft["titel"].strip(), "description": draft.get("beschreibung"),
        "recipeIngredient": ingredients, "recipeInstructions": [{"text": step} for step in draft["schritte"]],
        "orgURL": draft.get("urspruengliche_url"), "recipeServings": portions or 0,
        "recipeYield": f"{portions:g} Portionen" if portions else None,
        "tags": tags, "tools": tools, "notes": notes, "extras": extras,
        **recipe_times(draft),
    }
    if nutrition:
        result.update(nutrition=nutrition, settings={"showNutrition": True})
    return result


def zip_payload(payload):
    output = io.BytesIO()
    with zipfile.ZipFile(output, "w", zipfile.ZIP_DEFLATED) as archive:
        archive.writestr("recipe.json", json.dumps(payload, ensure_ascii=False, allow_nan=False))
    return output.getvalue()


def recipe_confirmation(payload):
    return {
        "tags": [row["id"] for row in payload["tags"]],
        "tools": [row["id"] for row in payload["tools"]],
        "times": {name: payload[name + "Seconds"] for name in ("prepTime", "performTime", "totalTime") if name in payload},
        "nutrition": payload.get("nutrition", {}),
        "ingredient_titles": [row.get("title") or None for row in payload["recipeIngredient"]],
        "ingredients": [
            {field: row[field]["id"] for field in ("food", "unit") if row.get(field)}
            for row in payload["recipeIngredient"]
        ],
    }


def verify_recipe(expected, saved):
    for group in ("tags", "tools"):
        actual_ids = {row["id"] for row in saved[group]}
        if any(item not in actual_ids for item in expected[group]):
            raise ImportErrorMessage(f"Mealie hat die {('Tags' if group == 'tags' else 'Utensilien')} nicht vollständig verknüpft.")
    for field, seconds in expected["times"].items():
        if saved.get(field) != str(seconds // 60) and saved.get(field + "Seconds") != seconds:
            raise ImportErrorMessage("Mealie konnte die Zeitangaben nicht bestätigen.")
    for field, value in expected["nutrition"].items():
        if saved.get("nutrition", {}).get(field) != value:
            raise ImportErrorMessage("Mealie konnte die Nährwerte nicht vollständig bestätigen.")
    ingredients = saved["recipeIngredient"]
    if "ingredient_titles" in expected and [row.get("title") or None for row in ingredients] != expected["ingredient_titles"]:
        raise ImportErrorMessage("Mealie konnte die Zutatenabschnitte nicht bestätigen.")
    if len(ingredients) != len(expected["ingredients"]) or any(
        expected_id != (after.get(field) or {}).get("id")
        for before, after in zip(expected["ingredients"], ingredients)
        for field, expected_id in before.items()
    ):
        raise ImportErrorMessage("Mealie konnte die Zutaten und Einheiten nicht vollständig bestätigen.")


async def import_state(api, job_id):
    """Ask Mealie what became of an import whose result was never recorded."""
    existing = await api.request("GET", f"/recipes/{UUID(job_id)}", missing=True)
    if not existing:
        return "fehlt", None
    extras = existing.get("extras") or {}
    if extras.get("rezeptimport_titelbild") and not existing.get("image"):
        return "titelbild", None
    try:
        verify_recipe(json.loads(extras["rezeptimport_pruefung"]), existing)
    except ImportErrorMessage as err:
        return "importiert", str(err)
    except (ValueError, KeyError, TypeError):
        return "importiert", "Prüfe die Angaben in Mealie."
    return "importiert", None


async def publish(api, draft, job_id, uploader, cover, *, mark_import, confirmed=False, load_cover=None, locks=None):
    """Create one recipe and resume a failed image upload on the same recipe."""
    path = f"/recipes/{UUID(job_id)}"
    revision = sha256(json.dumps(draft, sort_keys=True, ensure_ascii=False).encode()).hexdigest()
    try:
        existing = await api.request("GET", path, missing=True)
        confirmation = None
        if not existing:
            title = draft["titel"].strip()
            matches = await api.entries("/recipes", search=title)
            if any(key(item["name"]) == key(title) for item in matches):
                raise ImportErrorMessage("In Mealie gibt es bereits ein Rezept mit diesem Titel.")

            catalog = await api.catalog()
            food_ids = sorted({row["mealie_food_id"] for row in draft["zutaten"] if row.get("mealie_food_id")})
            limit = asyncio.Semaphore(5)

            async def get_food(food_id):
                async with limit:
                    return await api.request("GET", f"/foods/{quote(food_id, safe='')}", missing=True)

            records = await asyncio.gather(*(get_food(food_id) for food_id in food_ids))
            foods = {food_id: food for food_id, food in zip(food_ids, records) if food}

            if not title or any(not row["name"].strip() for row in draft["zutaten"]) or not draft["zutaten"] or not draft["schritte"]:
                raise ImportErrorMessage("Bitte Titel, Zutaten und Zubereitungsschritte prüfen.")
            approved_foods = {}
            unlinked = [row for row in draft["zutaten"] if row.get("mealie_food_create")
                        and not row.get("mealie_food_choice") and row.get("mealie_food_id") not in foods]
            if unlinked:
                async with (locks.for_key("foods") if locks else asyncio.Lock()):
                    approved_foods = await api.approved_foods(unlinked)
            tags_path = "/organizers/tags"
            tags_catalog = await api.entries(tags_path)
            tags = [await api.ensure_organizer(tags_path, name, tags_catalog)
                    for name in ("HA-Rezepte-Importer", f"Hochgeladen von: {uploader}")]
            tools = {}
            pending = []
            approved = {key(name) for name in draft.get("utensilien_anlegen", [])}
            for name in unique_names(draft["utensilien"]):
                tool, status = match_catalog(name, catalog["tools"])
                if status == "fehlt" and key(name) in approved:
                    tool = await api.ensure_organizer("/organizers/tools", name, catalog["tools"], tool=True)
                    catalog["tools"].append(tool)
                if tool:
                    tools[tool["id"]] = tool
                else:
                    pending.append(name)

            payload = recipe_data(
                draft, job_id, foods, catalog["units"], tags, list(tools.values()), pending, has_cover=bool(cover),
                approved_foods=approved_foods,
            )
            confirmation = recipe_confirmation(payload)
            payload["extras"]["rezeptimport_pruefung"] = json.dumps(confirmation)
            payload["extras"]["rezeptimport_revision"] = revision
            data = FormData()
            data.add_field("archive", zip_payload(payload), filename="rezept.zip", content_type="application/zip")
            await mark_import(IMPORT_UNKNOWN)
            try:
                slug = await api.request("POST", "/recipes/create/zip", data=data)
            except MealieHTTPError as err:
                if err.status < 500 and err.status != 408:
                    await mark_import(IMPORT_MISSING)
                raise
            if not isinstance(slug, str) or not re.fullmatch(r"[a-z0-9][a-z0-9_-]*", slug):
                raise ImportErrorMessage("Mealie hat keine gültige Rezeptadresse zurückgegeben.")
            existing = await api.request("GET", f"/recipes/{slug}")

        extras = existing.get("extras") or {}
        if extras.get("rezeptimport_job") != job_id:
            raise ImportErrorMessage("Mealie konnte das gespeicherte Rezept nicht eindeutig bestätigen.")
        changed = confirmation is None and extras.get("rezeptimport_revision") != revision
        pending_cover = extras.get("rezeptimport_titelbild") if not existing.get("image") else None
        if confirmation is None:
            # An earlier attempt created this recipe, so a lost answer must still be settled with Mealie.
            await mark_import(IMPORT_COVER if pending_cover else IMPORT_MISSING)
        if not pending_cover and (changed or (confirmed and confirmation is None)):
            raise ImportErrorMessage("Dieses Rezept wurde bereits importiert. Änderungen kannst du direkt in Mealie speichern.")
        if confirmation is None and extras.get("rezeptimport_pruefung"):
            confirmation = json.loads(extras["rezeptimport_pruefung"])
        if confirmation:
            verify_recipe(confirmation, existing)

        if pending_cover:
            if pending_cover != draft.get("titelbild"):
                cover = await load_cover(pending_cover) if load_cover else None
            if not cover:
                raise ImportErrorMessage("Das Rezept ist in Mealie gespeichert. Für den erneuten Upload fehlt das ursprünglich gewählte Bild.")
            image_data = FormData()
            image_data.add_field("image", cover, filename="titelbild.jpg", content_type="image/jpeg")
            image_data.add_field("extension", "jpg")
            recipe_path = f"/recipes/{quote(existing['slug'], safe='')}"
            try:
                upload = await api.request("PUT", recipe_path + "/image", data=image_data)
                existing = await api.request("GET", recipe_path)
                if not upload.get("image") or upload["image"] != existing.get("image"):
                    raise ImportErrorMessage("Mealie hat das Titelbild nicht bestätigt.")
            except ImportErrorMessage as err:
                raise ImportErrorMessage("Das Rezept ist in Mealie gespeichert. Der Bild-Upload kann erneut versucht werden.") from err

        tool_notes = [row["text"] for row in existing.get("notes", []) if row["title"] == "Weitere Utensilien"]
        return {**existing, "nur_titelbild": bool(pending_cover and changed)}, ", ".join(tool_notes)
    except (ValueError, KeyError, TypeError) as err:
        raise ImportErrorMessage("Mealie konnte den Import nicht bestätigen. Prüfe den Entwurf und versuche es erneut.") from err
