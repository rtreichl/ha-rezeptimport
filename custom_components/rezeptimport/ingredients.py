"""Match recipe ingredients to existing Mealie foods."""

import json
from pathlib import Path
import re
import unicodedata
from collections import defaultdict
from functools import lru_cache

CATALOG = Path("/share/rezeptimport-worker/mealie-zutaten.json")
VARIANTS = {
    "ei": "eier",
    "zitrone": "zitronen",
    "zwiebel": "zwiebeln",
    "tomate": "tomaten",
    "kartoffel": "kartoffeln",
    "karotte": "karotten",
    "möhre": "möhren",
    "knoblauchzehe": "knoblauch",
    "knoblauchzehen": "knoblauch",
}


def key(name):
    return " ".join(unicodedata.normalize("NFC", name).casefold().split())


@lru_cache(maxsize=1)
def catalog(version):
    foods = {}
    names = defaultdict(set)
    alternatives = defaultdict(set)
    for food_id, name, plural, aliases in json.loads(CATALOG.read_text(encoding="utf-8")):
        foods[food_id] = name
        names[key(name)].add(food_id)
        for variant in (plural, *aliases):
            if not isinstance(variant, str) or not variant.strip():
                continue
            alternatives[key(variant)].add(food_id)
            # Mealie aliases such as "Ei (er)" also identify the base word.
            if match := re.fullmatch(r"([^()]+?)\s+\([\w-]+\)", variant):
                alternatives[key(match[1])].add(food_id)
    return foods, names, alternatives


def link_ingredients(draft):
    try:
        info = CATALOG.stat()
        foods, names, alternatives = catalog((info.st_ino, info.st_mtime_ns, info.st_size))
    except (OSError, ValueError, TypeError):
        foods, names, alternatives = {}, {}, {}
    for item in draft["zutaten"]:
        original = item["name"].strip()
        variant = key(original)
        preferred = VARIANTS.get(variant)
        matches = names.get(preferred) if preferred else None
        matches = matches or names.get(variant) or alternatives.get(variant, set())
        item["mealie_food_candidates"] = [
            {"id": food_id, "name": foods[food_id]}
            for food_id in sorted(matches, key=lambda food_id: (foods[food_id], food_id))
        ] if len(matches) > 1 else []
        item["mealie_food_id"] = None
        item["mealie_status"] = "mehrdeutig" if matches else "offen" if foods else "katalog_fehlt"
        choice = item.get("mealie_food_choice")
        if choice and choice not in matches:
            item["mealie_status"] = "auswahl_fehlt"
        elif choice or len(matches) == 1:
            food_id = choice or next(iter(matches))
            item["mealie_originalname"] = item.get("mealie_originalname") or original
            if not choice:
                item["name"] = foods[food_id]
            item["mealie_food_id"] = food_id
            item["mealie_status"] = "verknüpft"
    return draft
