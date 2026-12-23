import asyncio
import copy
import io
import json
import sys
import types
import uuid
import zipfile
from pathlib import Path

from aiohttp import ClientSession, web
from aiohttp.test_utils import TestServer
from jsonschema import Draft202012Validator
from PIL import Image, ImageDraw, ImageStat

repo = Path.cwd()
sys.path.insert(0, str(repo / "custom_components"))
package = types.ModuleType("rezeptimport")
package.__path__ = [str(repo / "custom_components/rezeptimport")]
sys.modules["rezeptimport"] = package

from rezeptimport.cover import FULL_FRAME, load_photo, preview_source, restore_photo
from rezeptimport.draft_fields import display_draft, match_catalog, NUTRIENTS, source_nutrients
from rezeptimport.ingredients import catalog, link_ingredients
from rezeptimport.mealie import ImportErrorMessage, Mealie, import_state, publish as publish_recipe, recipe_data

food = {"id": str(uuid.uuid4()), "name": "Kartoffeln"}
tools = [{"name": "Kartoffelpresse", "id": str(uuid.uuid4()), "slug": "kartoffelpresse"}]
units = [
    dict(name=name, abbreviation=abbreviation, id=str(uuid.uuid4()), aliases=[], pluralName=None)
    for name, abbreviation in [("Kilogramm", "kg"), ("Gramm", "g"), ("Milliliter", "ml"), ("Esslöffel", "EL")]
]
tags = [{"name": "HA-Rezepte-Importer", "id": str(uuid.uuid4()), "slug": "ha-rezepte-importer"}]
rows = [
    {"name": name, "menge": amount, "einheit": unit, "notiz": note, "gruppe": "Für das Kartoffelpüree"}
    for name, amount, unit, note in [
        ("Kartoffeln", 1, "kg", "mehligkochend, geschält und geviertelt"),
        ("Sahne", 250, "g", None), ("Gemüsebrühe", 100, "ml", None),
        ("Butter", 20, "g", None), ("Salz", None, None, None),
        ("Petersilie", 1, "EL", "fein gehackt"),
    ]
]
food_records = {entry["id"]: entry for entry in [{"id": food["id"] if row["name"] == "Kartoffeln" else str(uuid.uuid4()),
                                                "name": row["name"]} for row in rows]}

raw = {
    "titel": "Kartoffelpüree", "beschreibung": "Cremiges Kartoffelpüree.",
    "portionen": 4, "zeiten": ["Automatikprogramm"], "schritte": ["Kartoffeln 15–17 Minuten dampfgaren."],
    "dauer": {"prepTime": None, "performTime": 45, "totalTime": None}, "zutaten": rows,
    "utensilien": ["Kartoffelpresse", "Gelochter Garbehälter", "Ungelochter Garbehälter"],
    "urspruengliche_url": None, "quellnaehrwerte": [
        {"feld": "Energie", "wert": "1674 kJ / 400 kcal", "bezug": "pro Rezept"},
        {"feld": "Salz", "wert": "2 g", "bezug": "pro Rezept"},
        {"feld": "Fett", "wert": "2,5 g", "bezug": "pro 100 g"},
        {"feld": "Ballaststoffe", "wert": "7 g", "bezug": "unbekannt"},
    ], "pruefhinweise": [], "bildvorschlag": None, "fertiggewicht_gramm": 800,
    "geschaetzte_naehrwerte": {field: 2 if field in {"calories", "proteinContent"} else None for field in NUTRIENTS},
}
schema = json.loads((repo / "custom_components/rezeptimport/worker/rezept.schema.json").read_text(encoding="utf-8"))
Draft202012Validator.check_schema(schema)
Draft202012Validator(schema).validate(raw)
draft = display_draft(copy.deepcopy(raw))
for row, entry in zip(draft["zutaten"], food_records.values()):
    row["mealie_food_id"] = entry["id"]
assert draft["naehrwerte"] == {
    "calories": {"wert": 100.0, "herkunft": "quelle"}, "proteinContent": {"wert": 2, "herkunft": "geschätzt"},
    "sodiumContent": {"wert": 200.0, "herkunft": "quelle"}, "fatContent": {"wert": 5.0, "herkunft": "quelle"},
}
old = display_draft({"zeiten": ["Zubereitungszeit 45 Minuten", "Garzeit 15–17 Minuten"], "quellnaehrwerte": []})
assert old["dauer"] == {"performTime": 45} and old["zeiten"] == ["Garzeit 15–17 Minuten"]
assert display_draft({**raw, "fertiggewicht_gramm": None})["naehrwerte"].get("fatContent") is None
assert match_catalog("g", units, unit=True)[0]["name"] == "Gramm"
assert match_catalog("Esslöffel", units + [dict(name="Speziallöffel", abbreviation="EL")], unit=True)[0]["name"] == "Esslöffel"
assert match_catalog("EL", units + [dict(name="Speziallöffel", abbreviation="EL")], unit=True)[1] == "mehrdeutig"
def energy(label, value, basis="pro rezept"):
    return source_nutrients({"portionen": 4, "quellnaehrwerte": [{"feld": label, "wert": value, "bezug": basis}]})


assert energy("Brennwert", "1.250 kcal pro Rezept", "unbekannt")["calories"]["wert"] == 312
assert energy("Brennwert", "1.674 kJ")["calories"]["wert"] == 100
assert energy("Brennwert", "1674") == {}
assert energy("Brennwert (kJ)", "1674")["calories"]["wert"] == 100
assert energy("Brennwert", "1 674 kJ / 400 kcal")["calories"]["wert"] == 100
assert energy("Brennwert", "< 1.250 kcal") == {}
assert energy("Energie (kJ/kcal):", "1674/400")["calories"]["wert"] == 100
assert energy("Energie (kcal/kJ)", "400/1674")["calories"]["wert"] == 100
grams = source_nutrients({"quellnaehrwerte": [{"feld": "Fett", "wert": "1.125 g", "bezug": "pro Portion"}]})
assert grams["fatContent"]["wert"] == 1.1
avocado = {"name": "Avocado", "menge": 3}
manual = recipe_data({**draft, "zutaten": [avocado]}, uuid.uuid4().hex, {}, [], [], [], [], has_cover=False)
assert manual["recipeIngredient"][0]["quantity"] == 3 and manual["recipeIngredient"][0]["note"] == "Avocado"
carrots = catalog([("a", "Karotte", None, ["Möhrchen"]), ("b", "Karotten", None, [])])
linked = link_ingredients({"zutaten": [{"name": "Möhrchen"}]}, carrots)
assert link_ingredients(linked, carrots)["zutaten"][0]["mealie_food_id"] == "a"
grouped = [
    {"name": "Mehl", "gruppe": "Für den Teig"},
    {"name": "Äpfel", "gruppe": "Für die Füllung"},
    {"name": "Eier", "gruppe": "  für den  Teig "},
    {"name": "Salz", "gruppe": None},
    {"name": "Zucker", "gruppe": "Für die Füllung"},
    {"name": "Butter", "gruppe": " "},
]
mealie_rows = recipe_data(
    {**draft, "zutaten": grouped}, uuid.uuid4().hex, {}, [], [], [], [], has_cover=False,
)["recipeIngredient"]
assert [(item["title"], item["note"]) for item in mealie_rows] == [
    (None, "Salz"), (None, "Butter"), ("Für den Teig", "Mehl"), (None, "Eier"),
    ("Für die Füllung", "Äpfel"), (None, "Zucker"),
]
print("Schema, legacy drafts, ambiguity and nutrition conversions passed.")

# An artificial photographed page with a skewed illustration, white paper, cast and shadow.
im = Image.new("RGB", (850, 700), "#f6f5f0")
draw = ImageDraw.Draw(im)
polygon = [(119, 90), (746, 140), (688, 591), (166, 633)]
draw.polygon(polygon, fill="#7c4c31")
draw.ellipse((257, 185, 621, 547), fill="#a77c4a")
draw.ellipse((297, 201, 519, 464), fill="#cfa956")
draw.ellipse((365, 298, 587, 476), fill="#d5aa5d")
draw.ellipse((406, 349, 437, 387), fill="#70915a")
for y in range(75, 640, 13):
    draw.line((58, y, 81, y), fill="#2c2424", width=2)
buffer = io.BytesIO()
exif = im.getexif()
exif[270] = "test metadata must not survive"
im.save(buffer, "JPEG", exif=exif)
photo = buffer.getvalue()
corners = [[x / (im.width - 1), y / (im.height - 1)] for x, y in polygon]
cover, _ = restore_photo(photo, corners, 90)
output = Image.open(io.BytesIO(cover))
assert output.format == "JPEG" and output.height > output.width and not output.getexif()
assert ImageStat.Stat(output).mean[0] > ImageStat.Stat(output).mean[2]
assert not Image.open(io.BytesIO(preview_source(photo))).getexif()
assert load_photo(photo).size == im.size
try:
    restore_photo(photo, corners[::-1])
except ValueError:
    pass
else:
    raise AssertionError("Reversed corners accepted")
flat = io.BytesIO()
Image.new("RGB", (90, 90), "tan").save(flat, "PNG")
assert restore_photo(flat.getvalue(), FULL_FRAME)[1]
print("Photo perspective, rotation, metadata removal, and image warnings passed.")

draft["utensilien_anlegen"] = ["Gelochter Garbehälter"]
draft["titelbild"] = "a" * 64
job_id = uuid.uuid4().hex
stored = None
image_uploads = 0
catalog_reads = 0
creates = 0
counts = dict()
async def handle(request):
    global stored, image_uploads, creates, catalog_reads
    assert request.headers["Authorization"] == "Bearer mock"
    path = request.match_info["path"]
    method = request.method
    if path == "recipes":
        return web.json_response({"items": [stored] if stored else [], "total_pages": 1})
    if path == "units":
        page = int(request.query["page"])
        return web.json_response({"items": units[(page - 1) * 2: page * 2], "total_pages": 2})
    if path in ("organizers/tools", "organizers/tags"):
        items = tools if path.endswith("tools") else tags
        if method == "POST":
            name = (await request.json())["name"]
            counts[name] = counts.get(name, 0) + 1
            added = {"name": name, "id": str(uuid.uuid4()), "slug": "mock-" + str(len(items))}
            items.append(added)
            return web.json_response(added)
        return web.json_response({"items": items, "total_pages": 1})
    if path.startswith("foods/"):
        return web.json_response(food_records[path.split("/")[-1]])
    if path == "foods":
        if method == "POST":
            name = (await request.json())["name"]
            counts[name] = counts.get(name, 0) + 1
            food_id = str(uuid.uuid4())
            food_records[food_id] = {"id": food_id, "name": name}
            return web.json_response(food_records[food_id], status=201)
        catalog_reads += 1
        return web.json_response({"items": list(food_records.values()), "total": len(food_records)})
    if path == "recipes/create/zip" and zip_status:
        return web.json_response({}, status=zip_status)
    if path == "recipes/create/zip":
        creates += 1
        part = await (await request.multipart()).next()
        assert part.name == "archive"
        with zipfile.ZipFile(io.BytesIO(await part.read())) as archive:
            stored = json.loads(archive.read("recipe.json"))
        stored["slug"] = "kartoffelpuree"
        stored["image"] = None
        return web.json_response("kartoffelpuree")
    if path == "recipes/kartoffelpuree/image":
        image_uploads += 1
        parts = await request.multipart()
        image_part = await parts.next()
        assert image_part.name == "image" and (await image_part.read()) == cover
        extension_part = await parts.next()
        assert extension_part.name == "extension" and await extension_part.text() == "jpg"
        if image_uploads == 1:
            return web.json_response({"error": True}, status=503)
        stored["image"] = "mock-1"
        return web.json_response({"image": stored["image"]})
    if path in ("recipes/" + str(uuid.UUID(job_id)), "recipes/kartoffelpuree"):
        return web.json_response(stored) if stored else web.Response(status=404)
    if path.startswith("recipes/"):
        return web.Response(status=404)
    raise AssertionError(path)

marks = []
zip_status = None


async def mark_import(marker):
    marks.append(marker)


async def publish(*args, **kwargs):
    return await publish_recipe(*args, mark_import=mark_import, **kwargs)


async def run():
    global zip_status
    app = web.Application()
    app.router.add_route("*", "/api/{path:.*}", handle)
    async with TestServer(app) as server, ClientSession() as session:
        api = Mealie(session, str(server.make_url("")).rstrip("/"), "mock")
        assert await import_state(api, job_id) == ("fehlt", None)
        # Only a clear refusal proves that Mealie did not take the recipe.
        for zip_status, expected in ((422, ["", "fehlt"]), (408, [""]), (504, [""])):
            marks.clear()
            try:
                await publish(api, draft, job_id, "Testperson", cover)
            except ImportErrorMessage as err:
                assert str(zip_status) in str(err) and marks == expected
            else:
                raise AssertionError("Refused import reported as success")
        zip_status = None
        marks.clear()
        try:
            await publish(api, draft, job_id, "Testperson", cover)
        except ImportErrorMessage as err:
            assert "Bild-Upload" in str(err)
        else:
            raise AssertionError("Temporary image failure reported as success")
        assert marks == [""] and await import_state(api, job_id) == ("titelbild", None)
        async def original_cover(token):
            assert token == draft["titelbild"]
            return cover

        edited = {**draft, "beschreibung": "Nachträglich geändert", "titelbild": None}
        result, unlinked = await publish(api, edited, job_id, "Testperson", None, load_cover=original_cover)
        assert result["nur_titelbild"] and result["description"] == draft["beschreibung"]
        assert unlinked == "Ungelochter Garbehälter"
        assert marks == ["", "titelbild"] and await import_state(api, job_id) == ("importiert", None)
        removed_tags, stored["tags"] = stored["tags"], []
        assert "Tags" in (await import_state(api, job_id))[1]
        stored["tags"] = removed_tags
        assert result["image"] == "mock-1" and result["id"] == str(uuid.UUID(job_id))
        assert result["performTime"] == "45" and result["performTimeSeconds"] == 2700
        assert result["nutrition"] == {"calories": "100 kcal", "proteinContent": "2 g", "sodiumContent": "200 mg", "fatContent": "5 g"}
        assert result["settings"]["showNutrition"]
        assert {"title": "Geschätzte Nährwerte pro Portion", "text": "Eiweiß"} in result["notes"]
        assert [x["name"] for x in result["tags"]] == ["HA-Rezepte-Importer", "Hochgeladen von: Testperson"]
        assert [x["name"] for x in result["tools"]] == ["Kartoffelpresse", "Gelochter Garbehälter"]
        assert [x.get("unit", {}).get("name") if x.get("unit") else None for x in result["recipeIngredient"]] == [
            "Kilogramm", "Gramm", "Milliliter", "Gramm", None, "Esslöffel"]
        assert result["recipeIngredient"][0]["note"] == "mehligkochend, geschält und geviertelt"
        assert result["recipeIngredient"][-1]["note"] == "fein gehackt"
        await publish(api, draft, job_id, "Testperson", cover)
        try:
            await publish(api, {**draft, "beschreibung": "Nachträglich geändert"}, job_id, "Testperson", cover)
        except ImportErrorMessage as err:
            assert "bereits importiert" in str(err) and marks == ["", "titelbild", "fehlt", "fehlt"]
        else:
            raise AssertionError("Edits to an existing import reported as saved")
        assert image_uploads == 2 and creates == 1 and counts == {"Gelochter Garbehälter": 1, "Hochgeladen von: Testperson": 1}
        try:
            await publish(api, draft, uuid.uuid4().hex, "Testperson", cover)
        except ImportErrorMessage as err:
            assert "bereits ein Rezept" in str(err)
        else:
            raise AssertionError("Duplicate guard failed")
        stored.clear()
        recreated, _ = await publish(api, draft, job_id, "Testperson", cover, confirmed=True)
        assert recreated["image"] and creates == 2
        fresh = [{**avocado, "mealie_food_create": True}, {"name": "Kaki", "mealie_food_create": True}]
        reads = catalog_reads
        first = await api.approved_foods(fresh)
        assert catalog_reads == reads + 1
        assert api.updated_food_catalog[0][first["avocado"]["id"]] == "Avocado"
        second = await api.approved_foods(fresh)
        assert first == second and counts["Avocado"] == counts["Kaki"] == 1
        linked_payload = recipe_data(
            {**draft, "zutaten": fresh}, uuid.uuid4().hex, {}, [], [], [], [],
            has_cover=False, approved_foods=first,
        )
        assert linked_payload["recipeIngredient"][0]["food"]["name"] == "Avocado"
        print("HTTP integration fixture passed: structured import, image retry and duplicate protection.")

asyncio.run(run())
