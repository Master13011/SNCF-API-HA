"""A credentials change must reload the loaded entry exactly once."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.sncf_trains.const import CONF_API_KEY, DOMAIN

API = "custom_components.sncf_trains.api.SncfApiClient.search_stations"


@pytest.mark.parametrize("source", ["reauth", "reconfigure"])
@pytest.mark.parametrize("new_key", ["new", "old"])
async def test_single_reload(
    hass: HomeAssistant,
    caplog: pytest.LogCaptureFixture,
    source: str,
    new_key: str,
) -> None:
    """Changed or unchanged key: one reload and no deprecation report."""
    entry = MockConfigEntry(
        domain=DOMAIN, data={CONF_API_KEY: "old"}, version=1, minor_version=2
    )
    entry.add_to_hass(hass)
    # le paquet frontend n'est pas installé dans les tests
    hass.config.components.update({"frontend", "http"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    with (
        patch(API, new=AsyncMock(return_value=[{"id": "x"}])),
        patch("custom_components.sncf_trains.add_extra_js_url"),
    ):
        assert await hass.config_entries.async_setup(entry.entry_id)
        await hass.async_block_till_done()
        with patch(
            "custom_components.sncf_trains.async_unload_entry",
            return_value=True,
        ) as unload:
            start = getattr(entry, f"start_{source}_flow")
            result = await start(hass)
            await hass.config_entries.flow.async_configure(
                result["flow_id"], {CONF_API_KEY: new_key}
            )
            await hass.async_block_till_done()

    assert entry.data[CONF_API_KEY] == new_key
    assert unload.call_count == 1
    assert "update listener" not in caplog.text
