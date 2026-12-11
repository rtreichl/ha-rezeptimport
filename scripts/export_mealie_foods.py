"""Export an existing Mealie food catalog for the Home Assistant import panel."""

import argparse
from getpass import getpass
import json
import os
from pathlib import Path
from tempfile import NamedTemporaryFile
from urllib.parse import urlencode, urlsplit
from urllib.request import HTTPRedirectHandler, Request, build_opener


class NoRedirect(HTTPRedirectHandler):
    """Keep the Mealie bearer token on the configured origin."""

    def redirect_request(self, req, fp, code, msg, headers, newurl):
        return None


def export_foods(base_url, token):
    endpoint = base_url.rstrip("/") + "/api/foods"
    opener = build_opener(NoRedirect())
    foods = {}
    page = 1
    while True:
        query = urlencode({"page": page, "perPage": 250, "orderBy": "id"})
        request = Request(f"{endpoint}?{query}", headers={"Authorization": f"Bearer {token}"})
        with opener.open(request, timeout=30) as response:
            data = json.load(response)
        for item in data["items"]:
            food_id = item["id"]
            foods[food_id] = [
                food_id, item["name"], item.get("pluralName"),
                [alias["name"] for alias in item.get("aliases") or []],
            ]
        if page >= data["total_pages"]:
            if len(foods) != data["total"]:
                raise ValueError("Der Zutatenbestand hat sich während des Exports geändert. Bitte wiederholen.")
            return sorted(foods.values(), key=lambda row: row[0])
        page += 1


def main():
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("mealie_url", help="Basis-URL der Mealie-Instanz ohne /api")
    parser.add_argument("--output", type=Path, default=Path("mealie-zutaten.json"))
    args = parser.parse_args()
    url = urlsplit(args.mealie_url)
    if url.scheme not in ("http", "https") or not url.hostname or url.username or url.query or url.fragment:
        parser.error("Bitte eine HTTP(S)-Basis-URL ohne Anmeldedaten oder Parameter angeben.")
    token = os.environ.get("MEALIE_API_TOKEN") or getpass("Mealie API-Token: ")
    if not token.strip():
        parser.error("Ein Mealie API-Token ist erforderlich.")
    foods = export_foods(args.mealie_url, token)
    output = args.output.resolve()
    with NamedTemporaryFile(mode="w", encoding="utf-8", dir=output.parent, delete=False) as handle:
        tmp = Path(handle.name)
        json.dump(foods, handle, ensure_ascii=False, indent=2)
    try:
        tmp.replace(output)
    finally:
        tmp.unlink(missing_ok=True)
    print(f"{len(foods)} Zutaten exportiert: {output}")


if __name__ == "__main__":
    main()
