"""Offer to restore the CodexInHA worker through Home Assistant Repairs."""

import voluptuous as vol

from homeassistant.components.hassio import HassioNotReadyError, SupervisorError, get_apps_list
from homeassistant.components.repairs import RepairsFlow
from homeassistant.helpers import issue_registry as ir

from . import DOMAIN
from .codex_setup import codex_apps, setup_worker, worker_status

ISSUE_ID = "codex_worker"


async def async_check_worker_issue(hass, entry):
    """Keep one repair for a stopped, unresponsive or outdated worker."""
    try:
        apps = codex_apps(get_apps_list(hass))
    except (HassioNotReadyError, SupervisorError):
        return
    if len(apps) != 1 or await hass.async_add_executor_job(worker_status, apps) == "ready":
        ir.async_delete_issue(hass, DOMAIN, ISSUE_ID)
        return
    ir.async_create_issue(
        hass, DOMAIN, ISSUE_ID, config_entry_id=entry.entry_id,
        is_fixable=True, severity=ir.IssueSeverity.WARNING, translation_key=ISSUE_ID,
    )


class CodexWorkerRepairFlow(RepairsFlow):
    """Ask the administrator before starting or restarting CodexInHA."""

    async def async_step_init(self, user_input=None):
        return await self.async_step_confirm()

    async def async_step_confirm(self, user_input=None):
        errors = {}
        if user_input is not None:
            lock = self.hass.data.get(DOMAIN)
            if not lock:
                errors["base"] = "integration_unavailable"
            else:
                try:
                    async with lock.for_key("worker"):
                        apps = codex_apps(get_apps_list(self.hass))
                        if self.hass.data.get(DOMAIN) is not lock or len(apps) != 1:
                            errors["base"] = "integration_unavailable"
                        elif await setup_worker(self.hass, apps[0]["slug"]):
                            return self.async_create_entry(data={})
                        else:
                            errors["base"] = "worker_timeout"
                except (HassioNotReadyError, SupervisorError, OSError, ValueError):
                    errors["base"] = "worker_failed"
        return self.async_show_form(step_id="confirm", data_schema=vol.Schema({}), errors=errors)


async def async_create_fix_flow(hass, issue_id, data):
    """Create the repair flow for the CodexInHA worker."""
    return CodexWorkerRepairFlow()
