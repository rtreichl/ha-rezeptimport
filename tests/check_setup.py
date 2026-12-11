import asyncio
import json
from pathlib import Path
import sys
import tempfile
from types import ModuleType, SimpleNamespace

from check_recipe_routes import module
from rezeptimport.worker_files import BUNDLED_WORKER, WORKER_FILES, install_worker_files


class ConfigFlow:
    def __init_subclass__(cls, **kwargs):
        super().__init_subclass__()


def stub(name, **members):
    target = sys.modules[name] = ModuleType(name)
    vars(target).update(members)


stub("homeassistant.components.hassio", HassioNotReadyError=RuntimeError, get_apps_list=lambda hass: hass.apps)
stub("homeassistant.config_entries", ConfigFlow=ConfigFlow)
stub("homeassistant.helpers.selector", TextSelector=lambda config: str,
     TextSelectorConfig=lambda **keys: keys, TextSelectorType=SimpleNamespace(URL="url", PASSWORD="password"))


async def translations(*args):
    return {}


stub("homeassistant.helpers.translation", async_get_translations=translations)
from rezeptimport import config_flow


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
        pass

    destination = root / "share" / "rezeptimport-worker"
    module.install_worker_files = lambda: install_worker_files(destination)
    module.panel_custom = SimpleNamespace(async_register_panel=register_panel)
    hass = SimpleNamespace(data={}, async_add_executor_job=execute)
    entry = SimpleNamespace(async_on_unload=lambda callback: None)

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
        assert config_flow.worker_status([app], heartbeat) == "ready"
        (root / "rezeptimport-mealie.local.json").write_text(json.dumps({"url": "http://mealie.example", "token": "legacy"}))
        entry = SimpleNamespace(version=1, data={})
        update = lambda obj, **kwargs: vars(obj).update(kwargs)
        hass = SimpleNamespace(config=SimpleNamespace(config_dir=root), async_add_executor_job=execute,
                               config_entries=SimpleNamespace(async_update_entry=update))
        assert await module.async_migrate_entry(hass, entry)
        assert entry.data["token"] == "legacy" and entry.version == 2
        await check_worker_setup(root)
    print("Setup, rejected token, reconfiguration, migration, worker status and bundled worker updates passed.")


if __name__ == "__main__":
    asyncio.run(run())
