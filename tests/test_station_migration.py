"""Conversion of the station identifiers stored in the former SNCF format."""

import pytest
from homeassistant.config_entries import ConfigEntryState
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.sncf_trains.helpers import legacy_uic

from .common import BASE, JOURNEYS, journey, setup_entry, trip

OLD_A = "stop_point:SNCF:87686006:Train"
OLD_B = "stop_area:SNCF:87391003"
STOPS = f"{BASE}/stop_points"


@pytest.mark.parametrize(
    ("station_id", "uic"),
    [
        (OLD_A, "87686006"),
        (OLD_B, "87391003"),
        ("stop_area:SNC:FR::LMU:123", None),
        ("stop_area:SNCF:123", None),
        ("admin:fr:75056", None),
        (None, None),
    ],
)
def test_legacy_uic(station_id, uic) -> None:
    assert legacy_uic(station_id) == uic


def _point(area_id: str) -> dict:
    return {"stop_points": [{"stop_area": {"id": area_id}}]}


def _stops(aioclient_mock: AiohttpClientMocker, uic: str, **kwargs) -> None:
    aioclient_mock.get(
        STOPS,
        params={"filter": f"stop_point.has_code(UIC,{uic})", "depth": "1"},
        **kwargs,
    )


async def test_former_identifiers_are_converted(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _stops(aioclient_mock, "87686006", json=_point("stop_area:NEW:A"))
    _stops(aioclient_mock, "87391003", json=_point("stop_area:NEW:B"))
    aioclient_mock.get(JOURNEYS, json={"journeys": [journey("1", 60)]})

    entry = await setup_entry(hass, subentry=trip(OLD_A, OLD_B))

    subentry = next(iter(entry.subentries.values()))
    assert subentry.data["from"] == "stop_area:NEW:A"
    assert subentry.data["to"] == "stop_area:NEW:B"
    # The duplicate detection key follows the identifiers.
    assert subentry.unique_id == "stop_area:NEW:A_stop_area:NEW:B_00:00_23:59"
    assert aioclient_mock.mock_calls[-1][1].query["from"] == "stop_area:NEW:A"


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 404},
        {"status": 500},
        {"json": {"stop_points": []}},
        {"json": _point(OLD_B)},
    ],
    ids=["unknown", "server_error", "empty", "still_former"],
)
async def test_unresolved_identifier_is_kept(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, answer
) -> None:
    _stops(aioclient_mock, "87391003", **answer)
    aioclient_mock.get(JOURNEYS, json={"journeys": [journey("1", 60)]})

    entry = await setup_entry(hass, subentry=trip("stop_area:CURRENT", OLD_B))

    assert entry.runtime_data.last_update_success
    assert next(iter(entry.subentries.values())).data["to"] == OLD_B


async def test_migration_waits_when_the_api_asks_to(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _stops(aioclient_mock, "87686006", status=429)

    entry = await setup_entry(hass, subentry=trip(OLD_A, OLD_B), expect_loaded=False)

    # One request answered 429, then nothing more is sent: HA retries later.
    assert aioclient_mock.call_count == 1
    assert entry.state is ConfigEntryState.SETUP_RETRY
    assert next(iter(entry.subentries.values())).data["from"] == OLD_A
