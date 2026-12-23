"""Store, validate and expire recipe import jobs."""
import asyncio
from datetime import timedelta
from hashlib import sha256
import json
import logging
import os
from pathlib import Path
import re
import shutil
import stat
import time
import uuid
from weakref import WeakValueDictionary

from aiohttp import web
from PIL import Image

from .cover import preview_source, restore_photo
from .draft_fields import NUTRIENTS, TIME_LABELS, display_draft, valid_number
from .ingredients import link_ingredients
from .worker_files import WORKER_HEARTBEAT, heartbeat_mtime, worker_current

QUEUE = Path("/share/rezeptimport")
MAX_PHOTO = 12 * 1024 * 1024
MAX_PAGES = 6
MAX_QUEUED = 8
QUEUE_WAIT_SECONDS = 7200
WORKER_TASK_TIMEOUT = 600
WORKER_ATTEMPTS = 3
IMPORT_STARTED = "import-begonnen"
# Contents of IMPORT_STARTED. Anything else, such as an empty file, means the outcome is unknown.
IMPORT_UNKNOWN = ""
IMPORT_MISSING = "fehlt"
IMPORT_COVER = "titelbild"
JOB = re.compile(r"[0-9a-f]{32}")
COVER = re.compile(r"[0-9a-f]{64}")
IMPORTED_RETENTION = timedelta(hours=24)
DRAFT_RETENTION = timedelta(days=7)
_LOGGER = logging.getLogger(__name__)


class JobLocks:
    """Serialize writes to the same job without retaining idle locks."""

    def __init__(self):
        self._locks = WeakValueDictionary()

    def for_key(self, key):
        lock = self._locks.get(key)
        if lock is None:
            lock = self._locks[key] = asyncio.Lock()
        return lock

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


def queue_jobs(queue):
    if not queue.is_dir() or queue.is_symlink():
        return []
    return [job for job in queue.iterdir() if JOB.fullmatch(job.name)]


def clean_job(job, now):
    """Remove only expired importer jobs, excluding jobs locked by CodexInHA."""
    import fcntl

    try:
        fd = os.open(job, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except OSError:
        return
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError:
            return
        order = (job / "auftrag.json").lstat()
        if stat.S_ISREG(order.st_mode) and expired(job, now):
            shutil.rmtree(job)
    except FileNotFoundError:
        pass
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
    try:
        names = []
        for index, (extension, data) in enumerate(photos, 1):
            name = f"seite-{index}.{extension}"
            (job / name).write_bytes(data)
            names.append(name)
        write_json(job / "auftrag.json", {"owner": owner, "bilder": names, "created": time.time()})
    except OSError:
        # Without auftrag.json the cleanup would never remove this folder.
        shutil.rmtree(job, ignore_errors=True)
        raise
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
    """List drafts together with jobs that are still running or have failed."""
    results = []
    for path in QUEUE.glob("*/auftrag.json"):
        job_id = path.parent.name
        try:
            job, order = read_job(job_id, owner)
            if (job / "import-bestaetigt").exists() or expired(job, time.time()):
                continue
            state = worker_state(job, order)
            status = "unterbrochen" if state.get("wiederholbar") else state["status"]
            draft = json.loads((job / "entwurf.json").read_text(encoding="utf-8")) if status == "fertig" else {"titel": None}
            results.append({"id": job_id, "titel": draft["titel"], "created": order["created"], "status": status})
        except (web.HTTPNotFound, OSError, ValueError, KeyError):
            continue
    return sorted(results, key=lambda row: row["created"], reverse=True)


def import_marker(job):
    """Return what is known about an import that was started but not confirmed."""
    try:
        marker = (job / IMPORT_STARTED).read_text(encoding="utf-8")
    except FileNotFoundError:
        return None
    return marker if marker in (IMPORT_MISSING, IMPORT_COVER) else IMPORT_UNKNOWN


def mark_import(job, marker):
    (job / IMPORT_STARTED).write_text(marker, encoding="utf-8")


def delete_draft(job_id, owner):
    """Remove an open draft and its images while the worker is idle for this job."""
    import fcntl

    if not JOB.fullmatch(job_id) or QUEUE.is_symlink() or (QUEUE / job_id).is_symlink():
        raise web.HTTPNotFound()
    job, order = read_job(job_id, owner)
    try:
        fd = os.open(job, os.O_RDONLY | os.O_DIRECTORY | os.O_NOFOLLOW)
    except FileNotFoundError as err:
        raise web.HTTPNotFound() from err
    try:
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
        except BlockingIOError as err:
            raise web.HTTPConflict(text="Für diesen Entwurf läuft noch ein Auftrag. Bitte warte, bis er abgeschlossen ist.") from err
        read_job(job_id, owner)
        state = worker_state(job, order)
        # The worker writes the draft before its final status, so only the status tells whether it is done.
        if (job / "import-bestaetigt").exists() or state["status"] not in ("fertig", "fehler") or state.get("wiederholbar"):
            raise web.HTTPConflict(text="Dieser Auftrag ist kein offener Entwurf.")
        marker = import_marker(job)
        if marker == IMPORT_UNKNOWN:
            raise web.HTTPConflict(text="Der Import nach Mealie ist noch nicht bestätigt. Öffne den Entwurf erneut.")
        if marker == IMPORT_COVER:
            raise web.HTTPConflict(text="Das Rezept ist in Mealie gespeichert, nur das Titelbild fehlt. "
                                        "Starte den Import erneut oder ergänze das Bild in Mealie und öffne den Entwurf erneut.")
        shutil.rmtree(job)
    except OSError as err:
        raise web.HTTPInternalServerError(text="Der Entwurf konnte nicht vollständig gelöscht werden.") from err
    finally:
        os.close(fd)


def worker_state(job, order):
    if (path := job / "status.json").exists():
        state = json.loads(path.read_text(encoding="utf-8"))
    else:
        state = {"status": "wartet"}
    if state["status"] == "wartet" and time.time() - order["created"] >= QUEUE_WAIT_SECONDS:
        state = {"status": "fehler", "meldung": "Die Wartezeit des Auftrags ist abgelaufen. Lade die Fotos erneut hoch."}
    elif state["status"] == "liest" and time.time() - path.stat().st_mtime > WORKER_TASK_TIMEOUT:
        attempts = state.get("versuche", 0)
        # The worker resumes an interrupted job until its attempts are used up.
        state = {"status": "fehler", "meldung": "Kein Ergebnis von CodexInHA. Prüfe, ob der Rezept-Worker läuft.",
                 "wiederholbar": type(attempts) is int and attempts < WORKER_ATTEMPTS}
    return state


def job_status(job_id, owner, food_catalog=None):
    job, order = read_job(job_id, owner)
    state = worker_state(job, order)
    if state["status"] == "fertig":
        draft = json.loads((job / "entwurf.json").read_text(encoding="utf-8"))
        state["gespeicherte_version"] = draft_revision(draft)
        state["speicher_id"] = draft.pop("speicher_id", None)
        state["entwurf"] = display_draft(link_ingredients(draft, food_catalog))
        state["importiert"] = (job / "import-bestaetigt").exists()
        state["importmarke"] = None if state["importiert"] else import_marker(job)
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


def retouch_status(job, source, *, start=False):
    original = cover_path(job, source)
    task = job / f"studio-{source}"
    request = task / "quelle.jpg"
    status_file = task / "status.json"
    status = json.loads(status_file.read_text(encoding="utf-8")) if status_file.exists() else {"status": "wartet"}
    if status["status"] in ("wartet", "liest", "fehler") and (start or request.exists()):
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
        if start:
            os.utime(request)
            return status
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
        if "mealie_food_create" in row and type(row["mealie_food_create"]) is not bool:
            raise web.HTTPBadRequest(text="Ungültige Freigabe zur Zutatenanlage.")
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
