"""Set up Mealie access and check the CodexInHA worker."""

import voluptuous as vol

from homeassistant.components.hassio import HassioNotReadyError, SupervisorError, get_apps_list
from homeassistant.config_entries import ConfigFlow
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.translation import async_get_translations
from homeassistant.helpers.selector import BooleanSelector, TextSelector, TextSelectorConfig, TextSelectorType

from .codex_setup import codex_apps, setup_worker, worker_status
from .mealie import ImportErrorMessage, Mealie, MealieHTTPError, validate_settings


class RezeptimportConfigFlow(ConfigFlow, domain="rezeptimport"):
    VERSION = 2

    async def async_step_user(self, user_input=None):
        if self._async_current_entries():
            return self.async_abort(reason="single_instance_allowed")
        return await self.connection_form("user", user_input)

    async def async_step_reconfigure(self, user_input=None):
        return await self.connection_form("reconfigure", user_input, self._get_reconfigure_entry())

    async def async_step_reauth(self, entry_data):
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input=None):
        entry = self._get_reauth_entry()
        errors = {}
        if user_input is not None:
            try:
                base, token = validate_settings(entry.data["url"], user_input["token"])
                api = Mealie(async_get_clientsession(self.hass), base, token)
                account = await api.request("GET", "/users/self")
                if isinstance(account, dict) and account.get("id"):
                    return self.async_update_reload_and_abort(
                        entry, data_updates={"token": token}, reason="reauth_successful",
                    )
                errors["base"] = "cannot_connect"
            except ValueError:
                errors["base"] = "invalid_settings"
            except MealieHTTPError as err:
                errors["base"] = "invalid_auth" if err.status in (401, 403) else "cannot_connect"
            except ImportErrorMessage:
                errors["base"] = "cannot_connect"
        return self.async_show_form(
            step_id="reauth_confirm", errors=errors,
            data_schema=vol.Schema({
                vol.Required("token"): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
            }),
        )

    async def connection_form(self, step, user_input, entry=None):
        slug = None
        try:
            apps = get_apps_list(self.hass)
            matching = codex_apps(apps)
            if len(matching) == 1:
                slug = matching[0].get("slug")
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
                if not errors and user_input.get("setup_worker"):
                    try:
                        if not slug:
                            errors["base"] = "worker_setup_failed"
                        elif not await setup_worker(self.hass, slug):
                            errors["base"] = "worker_start_timeout"
                    except (HassioNotReadyError, SupervisorError, OSError, ValueError):
                        errors["base"] = "worker_setup_failed"
                if not errors:
                    data = {"url": base, "token": token}
                    if entry is not None:
                        return self.async_update_reload_and_abort(entry, data_updates=data)
                    if self._async_current_entries():
                        return self.async_abort(reason="single_instance_allowed")
                    return self.async_create_entry(title="Rezeptimport", data=data)

        url = (user_input or {}).get("url", entry.data.get("url") if entry else None)
        fields = {
            vol.Required("url"): TextSelector(TextSelectorConfig(type=TextSelectorType.URL)),
            vol.Required("token"): TextSelector(TextSelectorConfig(type=TextSelectorType.PASSWORD)),
        }
        if slug:
            fields[vol.Optional("setup_worker", default=False)] = BooleanSelector()
        schema = self.add_suggested_values_to_schema(
            vol.Schema(fields),
            {key: value for key, value in {
                "url": url, "setup_worker": bool(slug and (user_input or {}).get("setup_worker"))
            }.items() if value},
        )
        translations = await async_get_translations(self.hass, self.hass.config.language, "common", {"rezeptimport"})
        status_key = f"component.rezeptimport.common.worker_{worker}"
        return self.async_show_form(
            step_id=step, data_schema=schema, errors=errors,
            description_placeholders={"codex_status_url": "https://github.com/LayerTM/CodexInHA#installation",
                                      "worker_docs": "https://github.com/rtreichl/ha-rezeptimport#installation",
                                      "worker_status": translations.get(status_key, worker)},
        )
