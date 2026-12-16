"""Configure and start the recipe worker through Home Assistant's Supervisor."""

import asyncio
import re
import time

from aiohasupervisor.models import AddonsOptions, AddonState
from homeassistant.components.hassio import get_supervisor_client

from .worker_files import WORKER_DIR, WORKER_HEARTBEAT, heartbeat_mtime, install_worker_files, worker_current

WORKER_SCRIPT = str(WORKER_DIR / "codexinha-worker.sh")
START_COMMAND = f"nohup bash {WORKER_SCRIPT} >>/data/rezeptimport-worker.log 2>&1 </dev/null &"
START_COMMAND_PATH = re.compile(r"(?:^|[\s'\"])" + re.escape(WORKER_SCRIPT) + r"(?:$|[\s'\";&])")
CODEX_REPOSITORY = "https://github.com/layertm/codexinha"


def codex_apps(apps):
    return [
        app for app in apps
        if app.get("slug") == "49ecb751_codex"
        or (app.get("url") or "").lower().rstrip("/") == CODEX_REPOSITORY
    ]


def worker_status(apps, heartbeat=WORKER_HEARTBEAT):
    matching = codex_apps(apps)
    if not matching:
        return "missing"
    if not any(app.get("state") in ("started", "running") for app in matching):
        return "stopped"
    try:
        age = time.time() - heartbeat_mtime(heartbeat)
    except OSError:
        return "worker_missing"
    if not -2 <= age < 20:
        return "worker_missing"
    return "ready" if worker_current(heartbeat) else "worker_outdated"


async def setup_worker(hass, slug, heartbeat=WORKER_HEARTBEAT):
    """Keep the app's other options and wait for a fresh worker heartbeat."""
    await hass.async_add_executor_job(install_worker_files)
    addons = get_supervisor_client(hass).addons
    info = await addons.addon_info(slug)
    options = info.options
    commands = options.get("init_commands", [])
    if not isinstance(commands, list) or not all(isinstance(command, str) for command in commands):
        raise ValueError("Invalid CodexInHA init_commands")
    if not any(START_COMMAND_PATH.search(command) for command in commands):
        await addons.set_addon_options(
            slug, AddonsOptions(config={**options, "init_commands": [*commands, START_COMMAND]})
        )

    previous = await hass.async_add_executor_job(heartbeat_mtime, heartbeat)
    if info.state == AddonState.STARTED:
        age = time.time() - previous
        if -2 <= age < 20 and await hass.async_add_executor_job(worker_current, heartbeat):
            return True
        await addons.restart_addon(slug)
    else:
        await addons.start_addon(slug)

    for _ in range(12):
        if (await hass.async_add_executor_job(heartbeat_mtime, heartbeat) > previous
                and await hass.async_add_executor_job(worker_current, heartbeat)):
            return True
        await asyncio.sleep(1)
    return False
