"""Helpers to run the integration end to end against a mocked SNCF API."""

from datetime import datetime, timedelta
from typing import Any
from unittest.mock import AsyncMock, MagicMock, patch

from homeassistant.config_entries import ConfigSubentryData
from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.sncf_trains.const import DOMAIN

BASE = "https://api.sncf.com/v1/coverage/sncf"
JOURNEYS = f"{BASE}/journeys"


def stamp(moment: datetime) -> str:
    """Return a date in the Navitia format."""
    return moment.strftime("%Y%m%dT%H%M%S")


def journey(
    number: str,
    minutes: int,
    delay: int = 0,
    cancelled: bool = False,
    now: datetime | None = None,
) -> dict[str, Any]:
    """Return a direct journey leaving ``minutes`` from now."""
    planned = (now or dt_util.now()).replace(microsecond=0) + timedelta(minutes=minutes)
    departure = planned + timedelta(minutes=delay)
    arrival = departure + timedelta(minutes=30)
    result: dict[str, Any] = {
        "nb_transfers": 0,
        "departure_date_time": stamp(departure),
        "arrival_date_time": stamp(arrival),
        "duration": 1800,
        "sections": [
            {
                "type": "public_transport",
                "base_departure_date_time": stamp(planned),
                "base_arrival_date_time": stamp(planned + timedelta(minutes=30)),
                "display_informations": {"trip_short_name": number},
                "from": {"id": "a"},
                "to": {"id": "b"},
            }
        ],
    }
    if cancelled:
        result["status"] = "NO_SERVICE"
    return result


def trip(
    origin: str = "stop_area:A",
    destination: str = "stop_area:B",
    count: int = 3,
) -> ConfigSubentryData:
    """Return the data of one configured trip."""
    return ConfigSubentryData(
        data={
            "from": origin,
            "to": destination,
            "departure_name": "Paris",
            "arrival_name": "Lyon",
            "time_start": "00:00",
            "time_end": "23:59",
            "train_count": count,
        },
        subentry_type="train",
        title="Paris → Lyon",
        unique_id=f"{origin}_{destination}_00:00_23:59",
    )


async def setup_entry(
    hass: HomeAssistant,
    options: dict[str, Any] | None = None,
    subentry: ConfigSubentryData | None = None,
    expect_loaded: bool = True,
) -> MockConfigEntry:
    """Set up a real config entry; only the frontend is faked."""
    entry = MockConfigEntry(
        domain=DOMAIN,
        data={"api_key": "key"},
        options=options or {},
        version=1,
        minor_version=2,
        subentries_data=[subentry or trip()],
    )
    entry.add_to_hass(hass)
    hass.config.components.update({"frontend", "http"})
    hass.http = MagicMock(async_register_static_paths=AsyncMock())
    with patch("custom_components.sncf_trains.add_extra_js_url"):
        loaded = await hass.config_entries.async_setup(entry.entry_id)
        assert loaded is expect_loaded
        await hass.async_block_till_done()
    return entry


def state_of(hass: HomeAssistant, platform: str, unique_id: str) -> Any:
    """Return the state of the entity with this unique id."""
    from homeassistant.helpers import entity_registry as er

    entity_id = er.async_get(hass).async_get_entity_id(platform, DOMAIN, unique_id)
    assert entity_id, unique_id
    return hass.states.get(entity_id)
