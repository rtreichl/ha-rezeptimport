"""Set up Mealie access and check the CodexInHA worker."""

from pathlib import Path
import time

import voluptuous as vol

from homeassistant.components.hassio import HassioNotReadyError, get_apps_list
from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.translation import async_get_translations
from homeassistant.helpers.selector import TextSelector, TextSelectorConfig, TextSelectorType

from .mealie import ImportErrorMessage, Mealie, MealieHTTPError, validate_settings

WORKER_HEARTBEAT = Path("/share/rezeptimport-worker/heartbeat")
CODEX_REPOSITORY = "https://github.com/layertm/codexinha"


def worker_status(apps, heartbeat=WORKER_HEARTBEAT):
    matching = [
        app for app in apps
        if app.get("slug") == "49ecb751_codex"
        or (app.get("url") or "").lower().rstrip("/") == CODEX_REPOSITORY
    ]
    if not matching:
        return "missing"
    if not any(app.get("state") in ("started", "running") for app in matching):
        return "stopped"
    try:
        age = time.time() - heartbeat.stat().st_mtime
    except OSError:
        return "worker_missing"
    return "ready" if -2 <= age < 20 else "worker_missing"


class RezeptimportConfigFlow(ConfigFlow, domain="rezeptimport"):
    VERSION = 2

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self.connection_form("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return await self.connection_form("reconfigure", user_input, self._get_reconfigure_entry())

    async def connection_form(self, step, user_input, entry=None):
        try:
            apps = get_apps_list(self.hass)
            worker = await self.hass.async_add_executor_job(worker_status, apps)
        except HassioNotReadyError:
            worker = "supervisor_unavailable"

        errors = {}
        if user_input is not None:
            try:
                base, token = validate_settings(user_input["url"], user_input["token"])
            except ValueError:
                errors["base"] = "invalid_settings"
            else:
                api = Mealie(async_get_clientsession(self.hass), base, token)
                try:
                    account = await api.request("GET", "/users/self")
                    if not isinstance(account, dict) or not account.get("id"):
                        errors["base"] = "cannot_connect"
                except MealieHTTPError as err:
                    errors["base"] = "invalid_auth" if err.status in (401, 403) else "cannot_connect"
                except ImportErrorMessage:
                    errors["base"] = "cannot_connect"
                if not errors:
                    data = {"url": base, "token": token}
                    if entry is not None:
                        return self.async_update_reload_and_abort(entry, data_updates=data)
                    if self._async_current_entries():
                        return self.async_abort(reason="single_instance_allowed")
                    return self.async_create_entry(title="Rezeptimport", data=data)

        url = (user_input or {}).get("url", entry.data.get("url") if entry else None)
        schema = self.add_suggested_values_to_schema(
            vol.Schema({
                vol.Required("url"): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
                vol.Required("token"): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }),
            {"url": url} if url else {},
        )
        translations = await async_get_translations(self.hass, self.hass.config.language, "config", {"rezeptimport"})
        status_key = f"component.rezeptimport.config.worker.{worker}"
        return self.async_show_form(
            step_id=step, data_schema=schema, errors=errors,
            description_placeholders={"codex_status_url": "https://github.com/LayerTM/CodexInHA#installation",
                                      "worker_docs": "https://github.com/LayerTM/CodexInHA/blob/main/codex/DOCS.md",
                                      "worker_status": translations.get(status_key, worker)},
        )
