"""Exercise integration loading and repair registration in real Home Assistant."""

from unittest.mock import patch

from homeassistant.config_entries import ConfigEntryState
from homeassistant.helpers import issue_registry
from pytest_homeassistant.common import MockConfigEntry

from custom_components.rezeptimport.const import DOMAIN
from custom_components.rezeptimport.repairs import ISSUE_ID


async def test_setup_and_worker_repair(hass):
    entry = MockConfigEntry(domain=DOMAIN, version=2, data={})
    entry.add_to_hass(hass)
    app = {"slug": "49ecb751_codex", "state": "stopped"}

    with (
        patch("custom_components.rezeptimport.install_worker_files"),
        patch("custom_components.rezeptimport.repairs.get_apps_list", return_value=[app]),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        assert entry.state is ConfigEntryState.LOADED
        issue = issue_registry.async_get(hass).async_get_issue(DOMAIN, ISSUE_ID)
        assert issue is not None and issue.is_fixable
        assert await hass.config_entries.async_unload(entry.entry_id)
