"""Convert extracted recipe metadata into editable Mealie fields."""

import re
from decimal import Decimal
from math import isfinite

from .ingredients import key

NUTRIENTS = {
    "calories": ("Kalorien", "kcal", ("energie", "brennwert", "energy", "kcal")),
    "carbohydrateContent": ("Kohlenhydrate", "g", ("carbs", "carbohydrates")),
    "cholesterolContent": ("Cholesterin", "mg", ("cholesterol",)),
    "fatContent": ("Fett", "g", ("gesamtfett", "total fat", "fat")),
    "fiberContent": ("Ballaststoffe", "g", ("fiber", "fibre")),
    "proteinContent": ("Eiweiß", "g", ("protein", "proteine")),
    "saturatedFatContent": ("Gesättigte Fettsäuren", "g", ("gesättigte fette", "davon gesättigte fettsäuren", "saturated fat")),
    "sodiumContent": ("Natrium", "mg", ("sodium", "salz", "salt")),
    "sugarContent": ("Zucker", "g", ("sugar", "davon zucker")),
    "transFatContent": ("Trans-Fettsäuren", "g", ("transfettsäuren", "trans fat")),
    "unsaturatedFatContent": ("Ungesättigte Fettsäuren", "g", ("ungesättigte fette", "unsaturated fat")),
}
TIME_LABELS = {
    "prepTime": r"vorbereitungszeit|vorbereitung|prep time",
    "performTime": r"zubereitungszeit|zubereitung|garzeit|kochzeit|backzeit|cook time",
    "totalTime": r"gesamtzeit|gesamtdauer|total time",
}
DURATION = re.compile(
    r"(?:(\d+)\s*(?:stunden?|std\.?|h)\s*)?"
    r"(?:(\d+)\s*(?:minuten?|min\.?|m))?", re.IGNORECASE,
)
UNIT_VARIANTS = (
    ("kg", "kilo", "kilogramm"), ("g", "gr", "gramm"), ("mg", "milligramm"),
    ("l", "liter"), ("ml", "milliliter"), ("el", "esslöffel", "tbsp"),
    ("tl", "teelöffel", "tsp"), ("stk", "stück", "stücke", "pcs", "piece"),
)
TOOL_VARIANTS = (
    ("stabmixer", "pürierstab"), ("schneebesen", "quirl"),
    ("nudelholz", "teigrolle", "wellholz"), ("sieb", "küchensieb"),
)


def normalized_label(value):
    return key(value).rstrip(".")


def match_catalog(value, catalog, *, unit=False):
    if not value:
        return None, "leer"
    needle = normalized_label(value)
    columns = ("name", "pluralName", "abbreviation", "pluralAbbreviation") if unit else ("name",)

    def labels(entry):
        words = [entry.get(column) for column in columns]
        if unit:
            words.extend(alias.get("name") for alias in (entry.get("aliases") or []))
        return {normalized_label(word) for word in words if word}

    variants = UNIT_VARIANTS if unit else TOOL_VARIANTS
    equivalents = next((set(group) for group in variants if needle in group), {needle})
    candidates = [entry for entry in catalog if labels(entry) & equivalents]
    if len(candidates) > 1:
        exact = [entry for entry in candidates if normalized_label(entry["name"]) == needle]
        if len(exact) == 1:
            candidates = exact
    if len(candidates) == 1:
        return candidates[0], "verknüpft"
    return None, "mehrdeutig" if candidates else "fehlt"


def unique_names(names):
    result = {}
    for value in names:
        if value.strip():
            result.setdefault(key(value), value.strip())
    return list(result.values())


def set_durations(draft):
    if "dauer" in draft:
        draft["dauer"] = {
            field: value for field, value in (draft["dauer"] or {}).items()
            if field in TIME_LABELS and type(value) is int and 1 <= value <= 525600
        }
        return
    draft["dauer"] = {}
    remaining = []
    for line in draft.get("zeiten", []):
        for field, labels in TIME_LABELS.items():
            match = re.fullmatch(rf"(?:{labels})\s*:?\s*(.+)", line.strip(), re.IGNORECASE)
            duration = DURATION.fullmatch(match[1]) if match else None
            if duration and any(duration.groups()) and field not in draft["dauer"]:
                hours, minutes = duration.groups()
                total_minutes = int(hours or 0) * 60 + int(minutes or 0)
                if 1 <= total_minutes <= 525600:
                    draft["dauer"][field] = total_minutes
                    break
        else:
            remaining.append(line)
    draft["zeiten"] = remaining


def recipe_times(draft):
    times = {}
    for field, minutes in draft["dauer"].items():
        if field in TIME_LABELS and type(minutes) is int and minutes > 0:
            times[field] = str(minutes)
            times[field + "Seconds"] = minutes * 60
    return times


def source_nutrients(draft):
    result = {}
    portions = draft.get("portionen")
    finished_weight = draft.get("fertiggewicht_gramm")
    for row in draft.get("quellnaehrwerte", []):
        label = key(row["feld"])
        paired_energy = re.search(r"\s*\(?\s*(kj|kcal)\s*/\s*(kj|kcal)\s*\)?\s*:?$", label)
        if paired_energy and paired_energy[1] != paired_energy[2]:
            label = label[:paired_energy.start()].strip()
        else:
            paired_energy = None
        label_unit = re.search(r"\b(kcal|kj|mg|g)\)?$", label)
        if label_unit and label not in {"kcal", "kj"}:
            label = label[:label_unit.start()].rstrip(" (")
        field = next((name for name, (title, _, aliases) in NUTRIENTS.items()
                      if label in (key(title), key(name), *aliases)
                      or (name == "calories" and label == "kj")), None)
        if not field:
            continue
        _, target, _ = NUTRIENTS[field]
        number = r"(?:[1-9]\d{0,2}(?:[. \u00a0\u202f]\d{3})+(?:,\d+)?|\d+(?:[.,]\d+)?)"
        basis = key(row["bezug"])
        value_text = row["wert"].strip()
        if suffix := re.search(r"\s+(pro\s+(?:rezept|portion|100\s*g))$", value_text, re.IGNORECASE):
            if basis in {"", "unbekannt"}:
                basis = key(suffix[1])
            value_text = value_text[:suffix.start()]
        if target == "kcal" and paired_energy:
            pair = re.fullmatch(rf"({number})\s*/\s*({number})", value_text)
            if pair:
                kcal_index = 1 if paired_energy[1] == "kcal" else 2
                value_text = f"{pair[kcal_index]} kcal"
        measure = None
        if target == "kcal":
            # Prefer explicitly printed kcal when both energy units are given.
            measure = re.search(rf"(?<![\d.,<>≤≥+\-])(?<![<>≤≥+\-]\s)({number})\s*(kcal)\b",
                                value_text, re.IGNORECASE)
        measure = measure or re.fullmatch(rf"({number})\s*(kcal|kj|mg|g)?", value_text, re.IGNORECASE)
        if not measure:
            continue
        given = (measure[2] or (label_unit[1] if label_unit else "")).lower()
        if not given and target == "kcal" and label == "kalorien":
            given = target
        raw_number = re.sub(r"[ \u00a0\u202f]", "", measure[1])
        if given in {"kcal", "kj", "mg"} and re.fullmatch(r"[1-9]\d{0,2}(?:\.\d{3})+(?:,\d+)?", raw_number):
            raw_number = raw_number.replace(".", "")
        if raw_number.count(".") + raw_number.count(",") > 1:
            continue
        value = Decimal(raw_number.replace(",", "."))
        if not given:
            continue
        scale = {("kcal", "kcal"): 1, ("kj", "kcal"): Decimal(1) / Decimal("4.184"),
                 ("mg", "g"): Decimal("0.001"), ("g", "mg"): 1000}
        if given != target and (given, target) not in scale:
            continue
        value *= scale.get((given, target), 1)
        if label in {"salz", "salt"}:
            value /= Decimal("2.5")
        if basis in {"pro rezept", "ganzes rezept", "gesamtes rezept", "gesamt", "gesamtmenge"}:
            if not portions or portions <= 0:
                continue
            value /= Decimal(str(portions))
        elif basis in {"pro 100 g", "pro 100g", "je 100 g", "per 100 g"}:
            if not portions or portions <= 0 or not valid_number(finished_weight) or not finished_weight:
                continue
            value *= Decimal(str(finished_weight)) / (100 * Decimal(str(portions)))
        elif basis not in {"pro portion", "je portion", "portion", "pro servierportion", "per serving"}:
            continue
        if 0 <= value <= 1_000_000:
            result[field] = {"wert": round(float(value), 1 if target == "g" else 0), "herkunft": "quelle"}
    return result


def display_draft(draft):
    """Populate new fields when opening a draft saved by an older worker."""
    set_durations(draft)
    if "naehrwerte" not in draft:
        values = {}
        for field, value in (draft.get("geschaetzte_naehrwerte") or {}).items():
            if field in NUTRIENTS and valid_number(value):
                values[field] = {"wert": value, "herkunft": "geschätzt"}
        values.update(source_nutrients(draft))
        draft["naehrwerte"] = values
    return draft


def valid_number(value):
    return type(value) in (float, int) and 0 <= value <= 1_000_000 and isfinite(value)


def recipe_nutrition(draft):
    return {
        field: f"{row['wert']:g} {NUTRIENTS[field][1]}"
        for field, row in draft["naehrwerte"].items()
    }
