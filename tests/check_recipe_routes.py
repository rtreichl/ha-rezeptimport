import asyncio
import importlib
import io
import json
import os
import shutil
import sys
import time
import uuid
import tempfile
from pathlib import Path
from types import ModuleType, SimpleNamespace
from unittest.mock import patch

from aiohttp import web
from aiohttp.test_utils import TestClient, TestServer
from PIL import Image

sys.path.insert(0, str(Path.cwd() / "custom_components"))
for name in ("homeassistant", "homeassistant.components", "homeassistant.components.http",
             "homeassistant.components.http.const", "homeassistant.exceptions",
             "homeassistant.helpers", "homeassistant.helpers.aiohttp_client"):
    sys.modules[name] = ModuleType(name)
sys.modules["homeassistant.exceptions"].ConfigEntryNotReady = RuntimeError
components = sys.modules["homeassistant.components"]
components.frontend = components.panel_custom = None
http = sys.modules["homeassistant.components.http"]
class View:
    @staticmethod
    def json(data, status_code=200):
        return web.json_response(data, status=status_code)


http.HomeAssistantView = View
http.StaticPathConfig = None
sys.modules["homeassistant.components.http.const"].KEY_HASS = "hass"
sys.modules["homeassistant.components.http.const"].KEY_HASS_USER = "user"
sys.modules["homeassistant.helpers.aiohttp_client"].async_get_clientsession = lambda hass: None
sys.modules["homeassistant.helpers.config_validation"] = ModuleType("homeassistant.helpers.config_validation")
sys.modules["homeassistant.helpers.config_validation"].config_entry_only_config_schema = lambda domain: None
sys.modules["homeassistant.helpers.event"] = ModuleType("homeassistant.helpers.event")
sys.modules["homeassistant.helpers.event"].async_track_time_interval = lambda *args: None

module = importlib.import_module("rezeptimport")
jobs = importlib.import_module("rezeptimport.jobs")
views = importlib.import_module("rezeptimport.views")
image = io.BytesIO()
Image.new("RGB", (380, 400), "tan").save(image, "JPEG")
draft = dict(titel="Kartoffelpüree", zutaten=[{"name":"Kartoffeln","menge":1,"einheit":"kg"}],
             schritte=["Kartoffeln kochen"], zeiten=["Zubereitungszeit 45 Minuten"], utensilien=[])

def check_cleanup():
    try:
        import fcntl
    except ImportError:
        return

    now = time.time()
    with tempfile.TemporaryDirectory() as queue:
        root = Path(queue)

        def job_with_age(days, confirmed=False):
            folder = root / uuid.uuid4().hex
            folder.mkdir()
            (folder / "auftrag.json").write_text("{}")
            (folder / "seite-1.jpg").write_bytes(b"fixture")
            if confirmed:
                jobs.mark_imported(folder)
            old = now - days * 86400
            for file in folder.iterdir():
                os.utime(file, (old, old))
            os.utime(folder, (old, old))
            return folder

        imported = job_with_age(2, confirmed=True)
        recent_import = job_with_age(.5, confirmed=True)
        stale = job_with_age(8)
        recent = job_with_age(6)
        recently_used = job_with_age(8)
        os.utime(recently_used / "seite-1.jpg", (now, now))
        locked = job_with_age(8)
        outside = job_with_age(8)
        unrelated = root / "manual-backup"
        outside.rename(unrelated)
        alias = root / uuid.uuid4().hex
        alias.symlink_to(unrelated, target_is_directory=True)
        fd = os.open(locked, os.O_RDONLY)
        try:
            fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
            for path in jobs.queue_jobs(root):
                jobs.clean_job(path, now)
            assert not imported.exists() and not stale.exists()
            assert all(path.exists() for path in (recent_import, recent, recently_used, locked, unrelated, alias))
        finally:
            os.close(fd)
    print("Upload retention, active locks and unrelated files passed.")


def check_failed_upload():
    with tempfile.TemporaryDirectory() as queue:
        previous, jobs.QUEUE = jobs.QUEUE, Path(queue)
        try:
            for failing in ("seite-2.jpg", "auftrag.json"):
                def disk_full(path, *_args, **_kwargs):
                    if failing in path.name:
                        raise OSError(28, "No space left on device")

                with patch.object(Path, "write_bytes", disk_full), patch.object(Path, "write_text", disk_full):
                    try:
                        jobs.create_job([("jpg", b"1"), ("jpg", b"2")], "owner")
                    except OSError as err:
                        assert err.errno == 28
                    else:
                        raise AssertionError("Failed upload reported as saved")
                assert not list(jobs.QUEUE.iterdir())
        finally:
            jobs.QUEUE = previous


async def run():
    with tempfile.TemporaryDirectory() as queue:
        jobs.QUEUE = Path(queue)
        job = jobs.create_job([("jpg", image.getvalue())], "owner")
        queued_path = jobs.QUEUE / job / "auftrag.json"
        order = json.loads(queued_path.read_text(encoding="utf-8"))
        order["created"] -= 900
        jobs.write_json(queued_path, order)
        assert jobs.job_status(job, "owner")["status"] == "wartet"
        folder = jobs.QUEUE / job
        jobs.write_json(folder / "status.json", {"status": "fertig"})
        jobs.write_json(folder / "entwurf.json", draft)
        view = views.RezeptView()
        received = []
        interrupted = []
        blocked = []
        async def mock_mealie(hass):
            return None
        async def mock_publish(api, draft, job_id, uploader, cover, *, mark_import, confirmed, load_cover, locks):
            assert not blocked
            if interrupted:
                await mark_import(jobs.IMPORT_UNKNOWN)
                raise ConnectionError("Home Assistant stopped")
            if confirmed:
                raise module.ImportErrorMessage("Dieses Rezept wurde bereits importiert.")
            received.append((draft, job_id, uploader, cover))
            return {"name": draft["titel"], "slug": "kartoffelpuree"}, ""
        views.publish = mock_publish
        view.mealie = mock_mealie
        async def executor(fn, *args):
            return fn(*args)
        app = web.Application()
        app["hass"] = SimpleNamespace(data={module.DOMAIN: jobs.JobLocks(), module.FOOD_CATALOG: ({}, {}, {})}, async_add_executor_job=executor)
        @web.middleware
        async def auth(request, handler):
            request["user"] = SimpleNamespace(is_admin=True, id=request.headers.get("owner", "owner"), name="Testperson")
            return await handler(request)
        app.middlewares.append(auth)
        root = "/api/rezeptimport"
        def dispatch(method):
            async def wrapped(request):
                return await method(request, **request.match_info)
            return wrapped
        app.router.add_get(root, dispatch(view.get))
        app.router.add_get(root + "/{job_id}", dispatch(view.get))
        app.router.add_get(root + "/{job_id}/{photo}", dispatch(view.get))
        app.router.add_post(root + "/{job_id}/{photo}", dispatch(view.post))
        app.router.add_put(root + "/{job_id}", dispatch(view.put))
        app.router.add_delete(root + "/{job_id}", dispatch(view.delete))
        async with TestClient(TestServer(app)) as client:
            assert [row["id"] for row in await (await client.get(root)).json()] == [job]
            assert await (await client.get(root, headers={"owner": "other"})).json() == []
            base = root + "/" + job
            original = await client.get(base + "/seite-1.jpg-vorschau")
            assert original.status == 200 and original.content_type == "image/jpeg", await original.text()
            response = await client.post(base + "/titelbild", json={"seite":"seite-1.jpg","ecken":views.FULL_FRAME})
            assert response.status == 200, await response.text()
            token = (await response.json())["titelbild"]
            assert (await client.get(base + "/" + token, headers={"owner": "other"})).status == 404
            assert (await client.get(base + "/" + token)).status == 200
            studio_path = base + "/studio-" + token
            jobs.heartbeat_mtime = lambda heartbeat: time.time()
            jobs.worker_current = lambda: False
            rejected = await (await client.post(studio_path)).json()
            assert rejected["status"] == "fehler" and "alten Version" in rejected["meldung"]
            jobs.worker_current = lambda: True
            assert (await client.post(studio_path, headers={"owner": "other"})).status == 404
            queued = await client.post(studio_path)
            assert queued.status == 202 and (await queued.json())["status"] == "wartet"
            studio_task = folder / ("studio-" + token)
            request_file = studio_task / "quelle.jpg"
            assert request_file.read_bytes() == (folder / f"titelbild-{token}.jpg").read_bytes()
            # A new click restarts the time limit of an unfinished request.
            old = time.time() - 700
            for status in ("wartet", "liest"):
                jobs.write_json(studio_task / "status.json", {"status": status})
                os.utime(request_file, (old, old))
                assert "zu lange" in (await (await client.get(studio_path)).json())["meldung"]
                assert (await (await client.post(studio_path)).json())["status"] == status
                assert (await (await client.get(studio_path)).json())["status"] == status
            (studio_task / "ergebnis").write_bytes(b"invalid image")
            jobs.write_json(studio_task / "status.json", {"status": "fertig"})
            assert (await (await client.get(studio_path)).json())["status"] == "fehler"
            assert (await (await client.post(studio_path)).json())["status"] == "wartet"
            (studio_task / "ergebnis").write_bytes(image.getvalue())
            jobs.write_json(studio_task / "status.json", {"status": "fertig"})
            studio = await (await client.get(studio_path)).json()
            assert studio["status"] == "fertig" and not (studio_task / "ergebnis").exists()
            assert (await (await client.get(studio_path)).json())["titelbild"] == studio["titelbild"]
            assert (await client.get(base + "/" + studio["titelbild"])).status == 200
            editable = {**draft, "titelbild": token}
            first = await (await client.put(base, json=editable)).json()
            snapshot = {
                **draft,
                "titel": "Zwischenstand",
                "speicher_id": "a" * 32,
                "gespeicherte_version": first["gespeicherte_version"],
            }
            without_cover_choice = await (await client.put(base, json=snapshot)).json()
            assert without_cover_choice["entwurf"]["titelbild"] == token
            retry = await client.put(base, json=snapshot)
            assert retry.status == 200 and await retry.json() == without_cover_choice
            assert (await (await client.get(base)).json())["speicher_id"] == snapshot["speicher_id"]
            stale = await client.put(base, json={**snapshot, "speicher_id": "b" * 32})
            assert stale.status == 409
            second = await (await client.put(base, json={
                **editable,
                "titel": "Feines Kartoffelpüree",
                "speicher_id": "b" * 32,
                "gespeicherte_version": without_cover_choice["gespeicherte_version"],
            })).json()
            assert (await client.put(base, json=snapshot)).status == 409
            assert (await client.post(base + "/mealie", params={"version": first["version"]})).status == 409
            food_catalog = app["hass"].data.pop(module.FOOD_CATALOG)
            unlinked = await client.post(base + "/mealie", params={"version": second["version"]})
            assert unlinked.status == 409 and "Zutatenliste" in await unlinked.text()
            assert not received and not (folder / "import-bestaetigt").exists()
            app["hass"].data[module.FOOD_CATALOG] = food_catalog
            assert (await (await client.get(base)).json())["importiert"] is False
            result = await client.post(base + "/mealie", params={"version": second["version"]})
            assert result.status == 200, await result.text()
            imported = await (await client.get(base)).json()
            assert imported["importiert"] is True
            late = await client.put(base, json={**editable, "titel": "Zu spät", "speicher_id": "c" * 32,
                                                "gespeicherte_version": imported["gespeicherte_version"]})
            assert late.status == 409 and "bereits in Mealie" in await late.text()
            assert (await (await client.get(base)).json())["entwurf"]["titel"] == "Feines Kartoffelpüree"
            assert (folder / "import-bestaetigt").is_file()
            assert await (await client.get(root)).json() == []
            repeated = await client.post(base + "/mealie", params={"version": second["version"]})
            assert repeated.status == 409 and "bereits importiert" in await repeated.text()
            [published] = received
            assert published[0]["dauer"]["performTime"] == 45 and published[0]["titel"] == "Feines Kartoffelpüree"
            assert published[1:3] == (job, "Testperson") and published[3].startswith(b"\xff\xd8")

            # Saving without a catalog keeps a link that its shared name could not restore.
            linked = jobs.create_job([("jpg", image.getvalue())], "owner")
            linked_url = root + "/" + linked
            assert [(row["id"], row["status"]) for row in await (await client.get(root)).json()] == [(linked, "wartet")]
            jobs.write_json(jobs.QUEUE / linked / "status.json", {"status": "fertig"})
            jobs.write_json(jobs.QUEUE / linked / "entwurf.json", {**draft, "zutaten": [{"name": "Möhrchen"}, {"name": "Salz"}]})
            app["hass"].data[module.FOOD_CATALOG] = module.index_foods(
                [("a", "Karotte", None, ["Möhrchen"]), ("b", "Karotte", None, [])])
            state = await (await client.get(linked_url)).json()
            for catalog in (app["hass"].data[module.FOOD_CATALOG], None):
                app["hass"].data[module.FOOD_CATALOG] = catalog
                saved = await client.put(linked_url, json={**draft, "zutaten": [{"name": "Karotte"}, {"name": "Pfeffer"}],
                                                           "gespeicherte_version": state["gespeicherte_version"]})
                assert saved.status == 200, await saved.text()
                state = await saved.json()
                assert [row["mealie_food_id"] for row in state["entwurf"]["zutaten"]] == ["a", None]
            assert state["entwurf"]["zutaten"][0]["mealie_status"] == "katalog_fehlt"
            app["hass"].data[module.FOOD_CATALOG] = module.index_foods(
                [("a", "Karotte", None, ["Möhrchen"]), ("b", "Karotte", None, [])])
            restored = (await (await client.get(linked_url)).json())["entwurf"]["zutaten"][0]
            assert (restored["mealie_food_id"], restored["mealie_status"]) == ("a", "verknüpft")

            # Two foods can share a display name, so links follow the row and not the name.
            app["hass"].data[module.FOOD_CATALOG] = module.index_foods(
                [("a", "Karotte", None, ["Möhrchen"]), ("b", "Karotte", None, ["Rübli"])])
            jobs.write_json(jobs.QUEUE / linked / "entwurf.json", {**draft, "zutaten": [{"name": "Möhrchen"}, {"name": "Rübli"}]})
            state = await (await client.put(linked_url, json={**draft, "zutaten": [{"name": "Möhrchen"}, {"name": "Rübli"}]})).json()
            assert [(row["name"], row["mealie_food_id"]) for row in state["entwurf"]["zutaten"]] == [("Karotte", "a"), ("Karotte", "b")]
            app["hass"].data[module.FOOD_CATALOG] = None
            for sent, expected in (
                    ([{"mealie_food_id": "b"}, {"mealie_food_id": "a"}], ["b", "a"]),
                    ([{"mealie_food_id": "a"}, {"mealie_food_id": "foreign"}], ["a", None]),
                    ([{}, {}], [None, None])):
                state = await (await client.put(linked_url, json={
                    **draft, "zutaten": [{"name": "Karotte", **row} for row in sent]})).json()
                assert [row["mealie_food_id"] for row in state["entwurf"]["zutaten"]] == expected
            app["hass"].data[module.FOOD_CATALOG] = ({}, {}, {})

            # An import that started without a recorded result is settled by asking Mealie.
            marker = jobs.QUEUE / linked / jobs.IMPORT_STARTED
            answer = []
            async def mock_import_state(api, job_id):
                assert job_id == linked
                if not answer:
                    raise module.ImportErrorMessage("Mealie konnte nicht erreicht werden.")
                return answer[0]
            views.import_state = mock_import_state
            async def refuse_delete(url, text):
                if sys.platform != "win32":
                    refused = await client.delete(url)
                    assert refused.status == 409 and text in await refused.text()
            for outcome in ("fehlt", "titelbild", "importiert"):
                saved = await client.put(linked_url, json=draft)
                assert saved.status == 200, await saved.text()
                interrupted.append(True)
                stopped = await client.post(linked_url + "/mealie", params={"version": (await saved.json())["version"]})
                interrupted.clear()
                assert stopped.status == 500 and marker.exists()
                version = (await saved.json())["version"]
                for reply in ([], [("fehlt", None)]):
                    answer[:] = reply
                    state = await (await client.get(linked_url)).json()
                    assert state["status"] == "import_offen" and ("noch nicht in Mealie" in state["meldung"]) is bool(reply)
                    refused = await client.put(linked_url, json=draft)
                    assert refused.status == 409 and "noch nicht bestätigt" in await refused.text()
                    # A stale tab must not send the recipe a second time.
                    blocked.append(True)
                    refused = await client.post(linked_url + "/mealie", params={"version": version})
                    blocked.clear()
                    assert refused.status == 409 and "noch nicht bestätigt" in await refused.text()
                    await refuse_delete(linked_url, "noch nicht bestätigt")
                if outcome == "fehlt":
                    old = time.time() - 301
                    os.utime(marker, (old, old))
                answer[:] = [(outcome, None)]
                state = await (await client.get(linked_url)).json()
                answer.clear()
                assert state["importiert"] is (outcome == "importiert") and state["status"] == "fertig"
                assert state.get("titelbild_offen", False) is (outcome == "titelbild")
                if outcome == "titelbild":
                    # The original cover is still needed, also while Mealie is unreachable.
                    await refuse_delete(linked_url, "nur das Titelbild fehlt")
                    assert (await (await client.get(linked_url)).json())["titelbild_offen"] is True
                if outcome != "importiert":
                    # Kept, so that later visits still ask Mealie.
                    assert jobs.import_marker(jobs.QUEUE / linked) == outcome
                    assert (await client.put(linked_url, json=draft)).status == 200
            confirmed_file = jobs.QUEUE / linked / "import-bestaetigt"
            assert confirmed_file.exists()
            # Mealie finished an import after its draft was released for editing.
            confirmed_file.unlink()
            # A tab opened before that must not delete the cover Mealie still needs.
            for reply, text in (([], "nicht erreichbar"), ([("titelbild", None)], "nur das Titelbild fehlt"),
                                ([("importiert", None)], "inzwischen in Mealie")):
                jobs.mark_import(jobs.QUEUE / linked, jobs.IMPORT_MISSING)
                answer[:] = reply
                await refuse_delete(linked_url, text)
                assert (jobs.QUEUE / linked).exists()
            # One 404, such as from another Mealie server, must not discard a cover known to be missing.
            confirmed_file.unlink(missing_ok=True)
            jobs.mark_import(jobs.QUEUE / linked, jobs.IMPORT_COVER)
            answer[:] = [("fehlt", None)]
            await refuse_delete(linked_url, "nur das Titelbild fehlt")
            assert jobs.import_marker(jobs.QUEUE / linked) == jobs.IMPORT_COVER
            confirmed_file.unlink(missing_ok=True)
            jobs.mark_import(jobs.QUEUE / linked, jobs.IMPORT_MISSING)
            answer[:] = [("importiert", None)]
            state = await (await client.get(linked_url)).json()
            assert state["importiert"] is True and "direkt in Mealie" in state["import_hinweis"]
            assert confirmed_file.exists()
            assert (await client.put(linked_url, json=draft)).status == 409
            confirmed_file.unlink()
            answer[:] = [("fehlt", None)]
            if sys.platform != "win32":
                assert (await client.delete(linked_url)).status == 204
            shutil.rmtree(jobs.QUEUE / linked, ignore_errors=True)

            # An interrupted job the worker can still resume must not be deleted.
            stale = jobs.create_job([("jpg", image.getvalue())], "owner")
            stale_status = jobs.QUEUE / stale / "status.json"
            # The worker writes the draft before its final status.
            jobs.write_json(jobs.QUEUE / stale / "entwurf.json", draft)
            for attempts, status in ((1, "unterbrochen"), (3, "fehler")):
                jobs.write_json(stale_status, {"status": "liest", "versuche": attempts})
                old = time.time() - 700
                os.utime(stale_status, (old, old))
                assert [row["status"] for row in await (await client.get(root)).json()] == [status]
                assert (await (await client.get(root + "/" + stale)).json())["wiederholbar"] is (attempts == 1)
                if sys.platform != "win32":
                    assert (await client.delete(root + "/" + stale)).status == (409 if attempts == 1 else 204)
            shutil.rmtree(jobs.QUEUE / stale, ignore_errors=True)

            # A failed job stays listed until its owner removes it.
            failed = jobs.create_job([("jpg", image.getvalue())], "owner")
            jobs.write_json(jobs.QUEUE / failed / "status.json", {"status": "fehler", "meldung": "Unlesbar"})
            [listed] = await (await client.get(root)).json()
            assert (listed["id"], listed["status"], listed["titel"]) == (failed, "fehler", None)
            if sys.platform != "win32":
                assert (await client.delete(root + "/" + failed)).status == 204
            shutil.rmtree(jobs.QUEUE / failed, ignore_errors=True)
            if sys.platform != "win32":
                import fcntl

                disposable = jobs.create_job([("jpg", image.getvalue())], "owner")
                disposable_folder = jobs.QUEUE / disposable
                disposable_url = root + "/" + disposable
                assert (await client.delete(disposable_url)).status == 409
                jobs.write_json(disposable_folder / "status.json", {"status": "fertig"})
                jobs.write_json(disposable_folder / "entwurf.json", draft)
                assert (await client.delete(disposable_url, headers={"owner": "other"})).status == 404
                fd = os.open(disposable_folder, os.O_RDONLY)
                try:
                    fcntl.flock(fd, fcntl.LOCK_EX | fcntl.LOCK_NB)
                    assert (await client.delete(disposable_url)).status == 409
                finally:
                    os.close(fd)
                assert (await client.delete(disposable_url)).status == 204
                assert not disposable_folder.exists()
                assert (await client.get(disposable_url)).status == 404
                assert await (await client.get(root)).json() == []
                assert (await client.delete(base)).status == 409
                assert folder.exists() and len(received) == 1
    print("Home Assistant route fixture passed: original image, image processing, access control, draft revision and publish.")

if __name__ == "__main__":
    check_cleanup()
    check_failed_upload()
    asyncio.run(run())
