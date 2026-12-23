"""Match recipe ingredients to existing Mealie foods."""

import re
import unicodedata
from collections import defaultdict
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


def catalog(rows):
    foods = {}
    names = defaultdict(set)
    alternatives = defaultdict(set)
    for food_id, name, plural, aliases in rows:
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


def link_ingredients(draft, food_catalog=None):
    if food_catalog is None:
        # Keep earlier links. They cannot be checked or restored without the catalog.
        for item in draft["zutaten"]:
            item.update(mealie_food_candidates=[], mealie_food_id=item.get("mealie_food_id"), mealie_status="katalog_fehlt")
        return draft
    foods, names, alternatives = food_catalog
    for item in draft["zutaten"]:
        original = item["name"].strip()
        variant = key(original)
        preferred = VARIANTS.get(variant)
        linked_id = item.get("mealie_food_id")
        # A canonical name written by the previous pass must keep its association.
        choice = item.get("mealie_food_choice")
        matches = {linked_id} if not choice and foods.get(linked_id) == original else None
        matches = matches or (names.get(preferred) if preferred else None)
        matches = matches or names.get(variant) or alternatives.get(variant, set())
        item["mealie_food_candidates"] = [
            {"id": food_id, "name": foods[food_id]}
            for food_id in sorted(matches, key=lambda food_id: (foods[food_id], food_id))
        ] if len(matches) > 1 else []
        item["mealie_food_id"] = None
        item["mealie_status"] = "mehrdeutig" if matches else "offen"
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
