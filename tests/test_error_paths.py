"""Failures of the API: station lookups, fallback and credential forms."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from aiohttp import ClientError
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.sncf_trains.api import SncfApiClient
from custom_components.sncf_trains.coordinator import SncfUpdateCoordinator
from custom_components.sncf_trains.quota import SncfQuotaError

from .common import BASE, JOURNEYS, journey, setup_entry

AREA = f"{BASE}/stop_areas/stop_area:A"
POINT = f"{BASE}/stop_points/stop_point:A"
CODES = [{"type": "uic", "value": "87686006"}]


def _client(hass: HomeAssistant) -> SncfApiClient:
    return SncfApiClient(async_get_clientsession(hass), "key")


def _coordinator(
    hass: HomeAssistant,
) -> tuple[SncfUpdateCoordinator, AsyncMock]:
    entry = MagicMock()
    entry.entry_id = "x"
    entry.options = {}
    coordinator = SncfUpdateCoordinator(hass, entry)
    client = AsyncMock()
    coordinator.api_client = client
    return coordinator, client


@pytest.mark.parametrize(
    ("stop_id", "url", "payload"),
    [
        ("stop_area:A", AREA, {"stop_areas": [{"codes": CODES}]}),
        (
            "stop_point:A",
            POINT,
            {"stop_points": [{"stop_area": {"codes": CODES}}]},
        ),
    ],
)
async def test_fetch_stop_uic(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    stop_id: str,
    url: str,
    payload: dict,
) -> None:
    aioclient_mock.get(url, json=payload)

    assert await _client(hass).fetch_stop_uic(stop_id) == "87686006"


@pytest.mark.parametrize(
    "answer",
    [
        {"status": 404},
        {"status": 429},
        {"status": 500},
        {"json": {"stop_areas": []}},
        {"json": {"stop_areas": [{"codes": []}]}},
    ],
    ids=["404", "429", "500", "empty", "no_code"],
)
async def test_fetch_stop_uic_without_result(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, answer: dict
) -> None:
    aioclient_mock.get(AREA, **answer)

    assert await _client(hass).fetch_stop_uic("stop_area:A") is None


async def test_lookups_reject_a_bad_key_and_unknown_ids(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(AREA, status=401)
    aioclient_mock.get(f"{BASE}/stop_points", status=401)
    client = _client(hass)

    assert await client.fetch_stop_uic("admin:fr:75056") is None
    assert await client.resolve_legacy_station("stop_area:NEW") is None
    with pytest.raises(ConfigEntryAuthFailed):
        await client.fetch_stop_uic("stop_area:A")
    with pytest.raises(ConfigEntryAuthFailed):
        await client.resolve_legacy_station("stop_area:SNCF:87391003")


async def test_unreadable_404_stays_a_failure(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(JOURNEYS, status=404, text="<html>")

    result = await _client(hass).fetch_journeys("a", "b", "20261224T070000")

    assert result is None


async def test_station_without_name(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(AREA, json={"stop_areas": [{}]})

    assert await _client(hass).fetch_station_name("stop_area:A") is None


async def test_quota_refusal_is_not_cached_as_unknown_station(
    hass: HomeAssistant,
) -> None:
    coordinator, client_mock = _coordinator(hass)
    client_mock.fetch_stop_uic.side_effect = SncfQuotaError("full")

    assert await coordinator._async_stop_uic({"id": "stop_area:A"}) is None
    assert coordinator._uic_cache == {}


async def test_uic_lookup_failure(hass: HomeAssistant) -> None:
    coordinator, client_mock = _coordinator(hass)
    client_mock.fetch_stop_uic.side_effect = ClientError()

    assert await coordinator._async_stop_uic({"id": "stop_area:A"}) is None

    client_mock.fetch_stop_uic.side_effect = ConfigEntryAuthFailed()
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_stop_uic({"id": "stop_area:B"})


async def test_setup_steps_without_a_client(hass: HomeAssistant) -> None:
    coordinator, _ = _coordinator(hass)
    coordinator.api_client = None

    await coordinator._async_backfill_station_names()
    await coordinator._async_migrate_station_ids()

    assert await coordinator._async_stop_uic({"id": "stop_area:A"}) is None


async def test_station_search_stops_at_the_quota(hass: HomeAssistant) -> None:
    coordinator, client_mock = _coordinator(hass)
    client_mock.fetch_journeys.return_value = []
    client_mock.search_stations.side_effect = SncfQuotaError("full")
    subentry = MagicMock()
    subentry.data = {"departure_name": "Paris", "arrival_name": "Lyon"}

    result = await coordinator._async_fallback_journeys(
        subentry, "stop_area:A", "stop_area:B", "20261224T070000"
    )

    assert result == ([], None)


@pytest.mark.parametrize("error", [ClientError(), RuntimeError("429")])
async def test_fallback_errors_do_not_break_the_update(
    hass: HomeAssistant, error: Exception
) -> None:
    coordinator, client_mock = _coordinator(hass)
    subentry = MagicMock()
    subentry.data = {"departure_name": "Paris", "arrival_name": "Lyon"}
    client_mock.fetch_journeys.side_effect = [error, error]

    with patch.object(
        coordinator, "_resolve_station_ids", return_value=("stop_area:C", "d")
    ):
        result = await coordinator._async_fallback_journeys(
            subentry, "stop_area:A", "stop_area:B", "20261224T070000"
        )

    assert result == (None, None)


async def test_key_forms(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(JOURNEYS, json={"journeys": [journey("1", 60)]})
    entry = await setup_entry(hass)
    result = await entry.start_reauth_flow(hass)

    for outcome in ({"return_value": None}, {"side_effect": ClientError()}):
        with patch.object(SncfApiClient, "search_stations", **outcome):
            result = await hass.config_entries.flow.async_configure(
                result["flow_id"], {"api_key": "wrong"}
            )
        assert result["errors"] == {"base": "invalid_api_key"}


async def test_trip_reconfiguration(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(JOURNEYS, json={"journeys": [journey("1", 60)]})
    entry = await setup_entry(hass)
    subentry_id = next(iter(entry.subentries))

    result = await entry.start_subentry_reconfigure_flow(hass, subentry_id)
    result = await hass.config_entries.subentries.async_configure(
        result["flow_id"],
        {"time_start": "06:00:00", "time_end": "09:00:00", "train_count": 2},
    )
    await hass.async_block_till_done()

    assert result["reason"] == "reconfigure_successful"
    data = entry.subentries[subentry_id].data
    assert (data["time_start"], data["time_end"], data["train_count"]) == (
        "06:00",
        "09:00",
        2,
    )


async def test_station_name_backfill_is_best_effort(hass: HomeAssistant) -> None:
    coordinator, client_mock = _coordinator(hass)
    subentry = MagicMock()
    subentry.data = {"from": "stop_area:A", "to": "stop_area:B", "arrival_name": " "}
    coordinator.entry.subentries = {"s": subentry}
    client_mock.fetch_station_name.side_effect = [ClientError(), "Lyon"]

    with patch.object(
        hass.config_entries, "async_update_subentry", side_effect=ValueError
    ) as update:
        await coordinator._async_backfill_station_names()

    assert update.call_args.kwargs["data"]["arrival_name"] == "Lyon"

    client_mock.fetch_station_name.side_effect = ConfigEntryAuthFailed()
    with pytest.raises(ConfigEntryAuthFailed):
        await coordinator._async_backfill_station_names()
