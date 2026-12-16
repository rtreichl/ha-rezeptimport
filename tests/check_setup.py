import asyncio
from hashlib import sha256
import json
from pathlib import Path
import sys
import tempfile
import time
from types import ModuleType, SimpleNamespace

from check_recipe_routes import jobs, module
from rezeptimport.ingredients import link_ingredients
from rezeptimport.worker_files import BUNDLED_WORKER, WORKER_FILES, install_worker_files


class ConfigFlow:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__()


def stub(name, **members):
    target = sys.modules[name] = ModuleType(name)
    vars(target).update(members)


stub("aiohasupervisor", __path__=[])
stub("aiohasupervisor.models", AddonsOptions=lambda **kwargs: SimpleNamespace(**kwargs),
     AddonState=SimpleNamespace(STARTED="started"))
stub("homeassistant.components.hassio", HassioNotReadyError=RuntimeError, SupervisorError=RuntimeError,
     get_apps_list=lambda hass: hass.apps, get_supervisor_client=lambda hass: SimpleNamespace(addons=hass.addons))
stub("homeassistant.config_entries", ConfigFlow=ConfigFlow)
stub("homeassistant.helpers.selector", TextSelector=lambda config: str, BooleanSelector=lambda: bool,
     TextSelectorConfig=lambda **keys: keys, TextSelectorType=SimpleNamespace(URL="url", PASSWORD="password"))


async def translations(*args):
    return {}


stub("homeassistant.helpers.translation", async_get_translations=translations)
issues = {}
stub("homeassistant.helpers.issue_registry",
     IssueSeverity=SimpleNamespace(WARNING="warning"),
     async_create_issue=lambda hass, domain, issue_id, **kwargs: issues.update({issue_id: kwargs}),
     async_delete_issue=lambda hass, domain, issue_id: issues.pop(issue_id, None))


class RepairsFlow:
    def async_show_form(self, **result):
        return result

    def async_create_entry(self, **result):
        issues.pop("codex_worker", None)
        return result


stub("homeassistant.components.repairs", RepairsFlow=RepairsFlow)
from rezeptimport import codex_setup, config_flow, repairs


class FakeMealie:
    def __init__(self, _session, _url, token):
        self.token = token

    async def request(self, method, path):
        assert (method, path) == ("GET", "/users/self")
        if self.token == "denied":
            raise config_flow.MealieHTTPError(401)
        return {"id": "test-account"}


async def execute(function, *args):
    return function(*args)


async def check_worker_setup(root):
    async def register_panel(*args, **kwargs):
        assert kwargs["embed_iframe"] and kwargs["require_admin"]

    destination = root / "share" / "rezeptimport-worker"
    module.install_worker_files = lambda: install_worker_files(destination)
    module.panel_custom = SimpleNamespace(async_register_panel=register_panel)
    hass = SimpleNamespace(data={}, apps=[], async_add_executor_job=execute)
    entry = SimpleNamespace(data={}, entry_id="test-entry", async_on_unload=lambda callback: None)

    assert await module.async_setup_entry(hass, entry)
    for name in WORKER_FILES:
        assert (destination / name).read_bytes() == (BUNDLED_WORKER / name).read_bytes()

    catalog = destination / "mealie-zutaten.json"
    catalog.write_bytes(b"fixture")
    (destination / "heartbeat").touch()
    schema, script = (destination / name for name in WORKER_FILES)
    script.write_bytes(b"old version")
    unchanged_schema = schema.stat().st_mtime_ns
    assert await module.async_setup_entry(hass, entry)
    assert script.read_bytes() == (BUNDLED_WORKER / script.name).read_bytes()
    assert schema.stat().st_mtime_ns == unchanged_schema
    assert catalog.read_bytes() == b"fixture" and (destination / "heartbeat").is_file()
    assert {path.name for path in destination.iterdir()} == {*WORKER_FILES, catalog.name, "heartbeat"}


async def check_codex_setup(root, flow):
    destination = root / "automatic-worker"
    heartbeat = destination / "heartbeat"
    codex_setup.install_worker_files = lambda: install_worker_files(destination)
    calls = []
    options = {"init_commands": ["echo existing"], "api_key": "!secret codex_key"}
    info = SimpleNamespace(options=options, state="stopped")

    async def addon_info(slug):
        assert slug == "49ecb751_codex"
        return info

    async def set_options(slug, payload):
        assert slug == "49ecb751_codex"
        calls.append("options")
        info.options = payload.config

    async def start(slug):
        assert slug == "49ecb751_codex"
        assert all((destination / name).is_file() for name in WORKER_FILES)
        calls.append("start")
        info.state = "started"
        heartbeat.with_suffix(".sha256").write_text(
            sha256((destination / "codexinha-worker.sh").read_bytes()).hexdigest(), encoding="ascii",
        )
        heartbeat.touch()

    async def restart(slug):
        calls.append("restart")
        await start(slug)

    flow.hass.addons = SimpleNamespace(addon_info=addon_info, set_addon_options=set_options,
                                      start_addon=start, restart_addon=restart)
    flow.hass.apps = [{"slug": "49ecb751_codex", "state": "stopped"}]
    config_flow.setup_worker = lambda hass, slug: codex_setup.setup_worker(hass, slug, heartbeat)
    form = await flow.async_step_user()
    assert "setup_worker" in form["data_schema"].schema
    settings = {"url": "http://mealie.example", "token": "denied", "setup_worker": True}
    assert (await flow.async_step_user(settings))["errors"]["base"] == "invalid_auth"
    assert calls == []
    settings["token"] = "my-test"
    assert (await flow.async_step_user(settings))["data"]["token"] == "my-test"
    assert calls == ["options", "start"]
    assert info.options == {**options, "init_commands": ["echo existing", codex_setup.START_COMMAND]}

    assert (await flow.async_step_reconfigure(settings))["data_updates"]["token"] == "my-test"
    assert calls == ["options", "start"]
    heartbeat.with_suffix(".sha256").write_text("old", encoding="ascii")
    assert (await flow.async_step_reconfigure(settings))["data_updates"]["token"] == "my-test"
    assert calls == ["options", "start", "restart", "start"]

    flow.hass.apps[0]["state"] = "started"
    flow.hass.data = {module.DOMAIN: jobs.JobLocks()}
    repair_entry = SimpleNamespace(entry_id="test-entry")
    repairs.worker_status = lambda apps: codex_setup.worker_status(apps, heartbeat)
    repairs.setup_worker = config_flow.setup_worker
    heartbeat.with_suffix(".sha256").write_text("old", encoding="ascii")
    await repairs.async_check_worker_issue(flow.hass, repair_entry)
    assert issues["codex_worker"]["is_fixable"]
    repair = await repairs.async_create_fix_flow(flow.hass, "codex_worker", None)
    repair.hass = flow.hass
    assert (await repair.async_step_init())["step_id"] == "confirm"
    assert calls == ["options", "start", "restart", "start"]
    assert (await repair.async_step_confirm({}))["data"] == {}
    assert calls == ["options", "start", "restart", "start", "restart", "start"]
    await repairs.async_check_worker_issue(flow.hass, repair_entry)
    assert "codex_worker" not in issues

    async def unavailable(*args):
        raise RuntimeError("Supervisor unavailable")

    flow.hass.addons.addon_info = unavailable
    assert (await flow.async_step_user(settings))["errors"]["base"] == "worker_setup_failed"
    settings["setup_worker"] = False
    assert (await flow.async_step_user(settings))["data"]["token"] == "my-test"


async def check_food_sync(root):
    module.install_worker_files = lambda: install_worker_files(root / "food-sync-worker")
    hass = SimpleNamespace(data={}, apps=[], async_add_executor_job=execute)
    entry = SimpleNamespace(data={"url": "http://mealie.example", "token": "test-token"},
                            async_on_unload=lambda callback: None,
                            async_create_background_task=lambda hass, coro, name: tasks.append(asyncio.create_task(coro)))
    tasks = []
    callbacks = {}
    module.async_track_time_interval = lambda hass, callback, interval: callbacks.update({interval: callback})
    original_request = module.Mealie.request
    names = ["Eier", "Kartoffeln"]
    now = 0
    module.time = SimpleNamespace(monotonic=lambda: now)

    async def request(api, method, path, *, params):
        assert api.base == entry.data["url"] and api.headers["Authorization"] == "Bearer test-token"
        assert (method, path, params) == ("GET", "/foods", {"page": 1, "perPage": -1, "orderBy": "id"})
        return {"items": [{"id": name, "name": name, "aliases": [{"name": "Erdäpfel"}] if name == "Kartoffeln" else []}
                          for name in names], "total": len(names) or 1}

    module.Mealie.request = request
    try:
        assert await module.async_setup_entry(hass, entry)
        assert module.FOOD_CATALOG not in hass.data
        await tasks[0]
        first = hass.data[module.FOOD_CATALOG]
        assert link_ingredients({"zutaten": [{"name": "Ei"}]}, first)["zutaten"][0]["mealie_food_id"] == "Eier"
        assert link_ingredients({"zutaten": [{"name": "Erdäpfel"}]}, first)["zutaten"][0]["mealie_food_id"] == "Kartoffeln"
        refresh = callbacks[module.timedelta(minutes=5)]
        names[:] = ["Tomaten"]
        now = 3600
        await refresh(None)
        assert hass.data[module.FOOD_CATALOG] is first
        now = 24 * 3600 - 300
        await refresh(None)
        assert hass.data[module.FOOD_CATALOG] is first
        names.clear()
        now += 300
        await refresh(None)
        assert hass.data[module.FOOD_CATALOG] is first
        names.append("Zwiebeln")
        now += 300
        await refresh(None)
        assert set(hass.data[module.FOOD_CATALOG][0]) == {"Zwiebeln"}
    finally:
        module.Mealie.request = original_request
        module.time = time


async def run():
    config_flow.Mealie = FakeMealie
    flow = config_flow.RezeptimportConfigFlow()
    flow.hass = SimpleNamespace(apps=[], config=SimpleNamespace(language="en"), async_add_executor_job=execute)
    flow._async_current_entries = lambda: []
    flow.async_create_entry = lambda **result: result
    flow.async_show_form = lambda **result: result
    flow.async_update_reload_and_abort = lambda entry, **result: result
    flow.add_suggested_values_to_schema = lambda schema, suggested: schema
    flow._get_reconfigure_entry = lambda: SimpleNamespace(data={"url": "http://old.example", "token": "old"})
    flow._get_reauth_entry = flow._get_reconfigure_entry
    assert (await flow.async_step_reauth({}))["step_id"] == "reauth_confirm"
    assert (await flow.async_step_reauth_confirm({"token": "denied"}))["errors"]["base"] == "invalid_auth"
    assert await flow.async_step_reauth_confirm({"token": "new"}) == {
        "data_updates": {"token": "new"}, "reason": "reauth_successful",
    }
    form = await flow.async_step_user()
    assert form["description_placeholders"]["worker_status"] == "missing"
    assert (await flow.async_step_user({"url": "file:///test", "token": "my-test"}))["errors"]["base"] == "invalid_settings"
    assert (await flow.async_step_user({"url": "http://mealie.example", "token": "denied"}))["errors"]["base"] == "invalid_auth"
    assert (await flow.async_step_user({"url": "http://mealie.example/", "token": "my-test"}))["data"]["url"] == "http://mealie.example"
    assert (await flow.async_step_reconfigure({"url": "http://mealie.example", "token": "new"}))["data_updates"]["token"] == "new"
    with tempfile.TemporaryDirectory() as folder:
        root = Path(folder)
        heartbeat = root / "heartbeat"
        app = {"slug": "49ecb751_codex", "state": "stopped"}
        assert config_flow.worker_status([app], heartbeat) == "stopped"
        app["state"] = "started"
        assert config_flow.worker_status([app], heartbeat) == "worker_missing"
        heartbeat.touch()
        assert config_flow.worker_status([app], heartbeat) == "worker_outdated"
        heartbeat.with_suffix(".sha256").write_text(
            sha256((BUNDLED_WORKER / "codexinha-worker.sh").read_bytes()).hexdigest(), encoding="ascii",
        )
        assert config_flow.worker_status([app], heartbeat) == "ready"
        (root / "rezeptimport-mealie.local.json").write_text(json.dumps({"url": "http://mealie.example", "token": "legacy"}))
        entry = SimpleNamespace(version=1, data={})
        update = lambda obj, **kwargs: vars(obj).update(kwargs)
        hass = SimpleNamespace(config=SimpleNamespace(config_dir=root), async_add_executor_job=execute,
                               config_entries=SimpleNamespace(async_update_entry=update))
        assert await module.async_migrate_entry(hass, entry)
        assert entry.data["token"] == "legacy" and entry.version == 2
        await check_worker_setup(root)
        await check_codex_setup(root, flow)
        await check_food_sync(root)
    print("Setup, automatic CodexInHA setup and Mealie catalog synchronization passed.")


if __name__ == "__main__":
    asyncio.run(run())
