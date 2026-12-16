"""Set up the Rezeptimport panel, catalog and worker monitoring."""
from datetime import timedelta
import json
import logging
from pathlib import Path
import time

from homeassistant.components import frontend, panel_custom
from homeassistant.components.http import StaticPathConfig
from homeassistant.exceptions import ConfigEntryNotReady
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.event import async_track_time_interval

from . import jobs
from .const import DOMAIN, FOOD_CATALOG, FOOD_SYNC_INTERVAL
from .ingredients import catalog as index_foods
from .mealie import ImportErrorMessage, Mealie, MealieHTTPError, load_settings
from .views import RezeptView
from .worker_files import install_worker_files

PANEL = Path(__file__).with_name("panel.js")
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)
_LOGGER = logging.getLogger(__name__)


async def async_setup(hass, config):
    hass.http.register_view(RezeptView())
    await hass.http.async_register_static_paths([
        StaticPathConfig("/api/rezeptimport-panel.js", str(PANEL), False),
    ])
    return True


async def async_migrate_entry(hass, entry):
    if entry.version != 1:
        return False
    data = dict(entry.data)
    if not {"url", "token"} <= data.keys():
        try:
            base, token = await hass.async_add_executor_job(load_settings, hass.config.config_dir)
        except ImportErrorMessage:
            pass
        else:
            data.update(url=base, token=token)
    hass.config_entries.async_update_entry(entry, data=data, version=2)
    return True


async def async_setup_entry(hass, entry):
    from .repairs import async_check_worker_issue

    try:
        await hass.async_add_executor_job(install_worker_files)
    except OSError as err:
        raise ConfigEntryNotReady(f"Cannot install CodexInHA worker files: {err}") from err

    version = await hass.async_add_executor_job(
        lambda: json.loads(PANEL.with_name("manifest.json").read_text(encoding="utf-8"))["version"]
    )
    await panel_custom.async_register_panel(
        hass, frontend_url_path=DOMAIN, webcomponent_name="rezeptimport-panel",
        sidebar_title="Rezeptimport", sidebar_icon="mdi:book-open-page-variant",
        module_url=f"/api/rezeptimport-panel.js?v={version}",
        require_admin=True, embed_iframe=True,
    )
    locks = hass.data[DOMAIN] = jobs.JobLocks()
    last_food_sync = None
    sync_failed = False

    async def refresh_foods(_now=None):
        nonlocal last_food_sync, sync_failed
        if last_food_sync is not None and time.monotonic() - last_food_sync < FOOD_SYNC_INTERVAL.total_seconds():
            return
        try:
            api = Mealie(async_get_clientsession(hass), entry.data["url"], entry.data["token"])
            rows = await api.foods()
            food_catalog = await hass.async_add_executor_job(index_foods, rows)
        except (ImportErrorMessage, TypeError, ValueError) as err:
            if isinstance(err, MealieHTTPError) and err.status == 401:
                entry.async_start_reauth_if_available(hass)
            if not sync_failed:
                _LOGGER.warning("Mealie-Zutatenkatalog konnte nicht aktualisiert werden. Neuer Versuch in fünf Minuten")
            sync_failed = True
            return
        if hass.data.get(DOMAIN) is locks:
            hass.data[FOOD_CATALOG] = food_catalog
            last_food_sync = time.monotonic()
            sync_failed = False

    async def cleanup(_now):
        paths = await hass.async_add_executor_job(jobs.queue_jobs, jobs.QUEUE)
        for path in paths:
            lock = locks.for_key(path.name)
            if not lock.locked():
                async with lock:
                    await hass.async_add_executor_job(jobs.clean_job, path, time.time())

    async def check_worker(_now):
        await async_check_worker_issue(hass, entry)

    entry.async_on_unload(async_track_time_interval(hass, cleanup, timedelta(minutes=15)))
    await check_worker(None)
    entry.async_on_unload(async_track_time_interval(hass, check_worker, timedelta(minutes=1)))
    if {"url", "token"} <= entry.data.keys():
        entry.async_create_background_task(hass, refresh_foods(), "rezeptimport-foods")
        entry.async_on_unload(async_track_time_interval(hass, refresh_foods, timedelta(minutes=5)))
    return True


async def async_unload_entry(hass, entry):
    hass.data[DOMAIN] = False
    hass.data.pop(FOOD_CATALOG, None)
    frontend.async_remove_panel(hass, DOMAIN)
    return True
