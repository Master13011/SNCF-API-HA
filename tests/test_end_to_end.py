"""The new features through a real setup, with a mocked SNCF API."""

from datetime import timedelta

from homeassistant.core import HomeAssistant
from homeassistant.util import dt as dt_util
from pytest_homeassistant_custom_component.common import (
    async_capture_events,
    async_fire_time_changed,
)
from pytest_homeassistant_custom_component.test_util.aiohttp import AiohttpClientMocker

from custom_components.sncf_trains.const import EVENT_ALERT

from .common import BASE, JOURNEYS, journey, setup_entry, state_of


def _answer(aioclient_mock: AiohttpClientMocker, *journeys: dict) -> None:
    aioclient_mock.clear_requests()
    aioclient_mock.get(JOURNEYS, json={"journeys": list(journeys)})


async def _refresh(hass: HomeAssistant, entry) -> None:
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()


async def test_only_direct_trains_are_requested(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _answer(aioclient_mock, journey("1", 60))
    await setup_entry(hass)

    assert aioclient_mock.mock_calls[0][1].query["max_nb_transfers"] == "0"


async def test_quota_sensor_counts_requests(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _answer(aioclient_mock, journey("1", 60))
    entry = await setup_entry(hass, options={"daily_quota": 100})
    uid = f"{entry.entry_id}_api_quota"

    state = state_of(hass, "sensor", uid)
    assert state.state == "1"
    assert state.attributes["daily_limit"] == 100
    assert state.attributes["remaining"] == 99
    assert state.attributes["paused"] is False

    await _refresh(hass, entry)
    assert state_of(hass, "sensor", uid).state == "2"


async def test_exhausted_quota_stops_requests_and_keeps_trains(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _answer(aioclient_mock, journey("1", 60))
    entry = await setup_entry(hass, options={"daily_quota": 1})
    subentry_id = next(iter(entry.subentries))
    calls = aioclient_mock.call_count

    await _refresh(hass, entry)

    assert aioclient_mock.call_count == calls
    assert state_of(hass, "sensor", f"{subentry_id}_0").state != "unavailable"
    quota = state_of(hass, "sensor", f"{entry.entry_id}_api_quota")
    assert quota.attributes["paused"] is True
    assert quota.attributes["remaining"] == 0


async def test_429_blocks_requests_until_retry_after(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    _answer(aioclient_mock, journey("1", 60))
    entry = await setup_entry(hass)
    aioclient_mock.clear_requests()
    aioclient_mock.get(JOURNEYS, status=429, headers={"Retry-After": "3600"})

    await _refresh(hass, entry)
    calls = aioclient_mock.call_count
    await _refresh(hass, entry)

    assert calls == 1
    assert aioclient_mock.call_count == calls
    quota = state_of(hass, "sensor", f"{entry.entry_id}_api_quota")
    assert quota.attributes["paused"] is True
    assert quota.attributes["blocked_until"]


async def test_no_solution_is_an_empty_trip(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    aioclient_mock.get(JOURNEYS, status=404, json={"error": {"id": "no_solution"}})
    # An empty answer also makes the coordinator look the stations up by name.
    aioclient_mock.get(f"{BASE}/places", json={"places": []})
    entry = await setup_entry(hass)

    assert entry.runtime_data.last_update_success
    subentry_id = next(iter(entry.subentries))
    line = state_of(hass, "sensor", f"{subentry_id}_all_trains_line")
    assert line.state == "0"


async def test_next_train_skips_cancelled_and_follows_departures(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer
) -> None:
    now = dt_util.now().replace(hour=8, minute=0, second=0, microsecond=0)
    freezer.move_to(now)
    _answer(
        aioclient_mock,
        journey("1", 10, cancelled=True, now=now),
        journey("2", 20, delay=5, now=now),
        journey("3", 40, now=now),
        journey("4", 50, now=now),
    )
    entry = await setup_entry(hass, options={"outside_interval": 600})
    uid = f"{next(iter(entry.subentries))}_next_train"

    state = state_of(hass, "sensor", uid)
    assert state.attributes["train_num"] == "2"
    assert state.attributes["delay_minutes"] == 5
    assert dt_util.parse_datetime(state.state) == now + timedelta(minutes=25)
    # The dashboard card selects on these names: it must not list this train.
    assert "departure_time" not in state.attributes

    # Without any new data, the sensor moves on once the train has left.
    freezer.move_to(now + timedelta(minutes=26))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state_of(hass, "sensor", uid).attributes["train_num"] == "3"

    # Train 4 is beyond the 3 displayed trains: there is no next one.
    freezer.move_to(now + timedelta(minutes=41))
    async_fire_time_changed(hass)
    await hass.async_block_till_done()
    assert state_of(hass, "sensor", uid).state == "unknown"


async def test_alerts_follow_the_life_of_a_train(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, freezer
) -> None:
    now = dt_util.now().replace(hour=8, minute=0, second=0, microsecond=0)
    freezer.move_to(now)
    events = async_capture_events(hass, EVENT_ALERT)
    _answer(aioclient_mock, journey("7", 60, now=now))
    entry = await setup_entry(hass)
    assert not events

    for delay, cancelled in (
        (4, False),
        (8, False),
        (9, False),
        (15, False),
        (15, True),
        (15, True),
        (6, False),
        (0, False),
    ):
        _answer(
            aioclient_mock,
            journey("7", 60, delay=delay, cancelled=cancelled, now=now),
        )
        await _refresh(hass, entry)

    assert [e.data["type"] for e in events] == [
        "delay",
        "delay_changed",
        "cancelled",
        "restored",
        "on_time",
    ]
    data = events[0].data
    assert data["train_num"] == "7"
    assert data["delay_minutes"] == 8
    assert data["trip"] == "Paris → Lyon"
    assert data["device_id"]


async def test_alerts_are_not_repeated_after_a_reload(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    events = async_capture_events(hass, EVENT_ALERT)
    _answer(aioclient_mock, journey("7", 60, delay=10))
    entry = await setup_entry(hass)
    assert [e.data["type"] for e in events] == ["delay"]

    await hass.config_entries.async_reload(entry.entry_id)
    await hass.async_block_till_done()

    assert len(events) == 1


async def test_threshold_option_and_trains_not_displayed(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    events = async_capture_events(hass, EVENT_ALERT)
    _answer(
        aioclient_mock,
        journey("1", 30, delay=10),
        journey("2", 40),
        journey("3", 50),
        journey("4", 60, delay=45),
        journey("5", -90, delay=30),
    )
    await setup_entry(hass, options={"delay_threshold": 15})

    assert not events


async def test_theoretical_timetable_raises_no_alert(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    events = async_capture_events(hass, EVENT_ALERT)
    _answer(aioclient_mock, journey("7", 60, delay=10))
    entry = await setup_entry(hass)

    # Real time answers nothing: the theoretical timetable must not say "on time".
    aioclient_mock.clear_requests()
    aioclient_mock.get(
        JOURNEYS, params={"data_freshness": "realtime"}, json={"journeys": []}
    )
    aioclient_mock.get(
        JOURNEYS,
        params={"data_freshness": "base_schedule"},
        json={"journeys": [journey("7", 60)]},
    )
    await _refresh(hass, entry)

    assert [e.data["type"] for e in events] == ["delay"]


async def test_removing_the_entry_deletes_its_stores(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker, hass_storage
) -> None:
    _answer(aioclient_mock, journey("7", 60, delay=10))
    entry = await setup_entry(hass)
    await hass.config_entries.async_unload(entry.entry_id)
    key = f"sncf_trains.quota.{entry.entry_id}"
    assert key in hass_storage

    await hass.config_entries.async_remove(entry.entry_id)
    await hass.async_block_till_done()

    assert key not in hass_storage
    assert f"sncf_trains.alerts.{entry.entry_id}" not in hass_storage


async def test_failed_update_raises_no_alert_and_unload_cancels_timers(
    hass: HomeAssistant, aioclient_mock: AiohttpClientMocker
) -> None:
    events = async_capture_events(hass, EVENT_ALERT)
    _answer(aioclient_mock, journey("7", 60))
    entry = await setup_entry(hass)
    coordinator = entry.runtime_data

    coordinator.data = {next(iter(entry.subentries)): [journey("7", 60, delay=30)]}
    coordinator.last_update_success = False
    coordinator.async_update_listeners()
    await hass.async_block_till_done()
    assert not events

    assert await hass.config_entries.async_unload(entry.entry_id)
