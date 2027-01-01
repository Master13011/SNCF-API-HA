"""The alert blueprint, run by Home Assistant with a registered phone."""

import shutil
from datetime import timedelta
from pathlib import Path
from types import SimpleNamespace
from typing import Any, cast
from unittest.mock import Mock

import pytest
import voluptuous as vol
from homeassistant.core import HomeAssistant
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers import entity_registry as er
from homeassistant.setup import async_setup_component
from homeassistant.util import dt as dt_util
from homeassistant.util.yaml import parse_yaml
from pytest_homeassistant.common import (
    MockConfigEntry,
    MockModule,
    async_capture_events,
    mock_integration,
    mock_platform,
)
from pytest_homeassistant.test_util.aiohttp import AiohttpClientMocker

from custom_components.sncf_trains.alerts import (
    TripAlerts,
    next_alert,
    next_single_unit_alert,
)
from custom_components.sncf_trains.const import EVENT_ALERT

from .common import JOURNEYS, journey, setup_entry

BLUEPRINTS = Path(__file__).parents[1] / "blueprints/automation/sncf_trains"
NOTIFY = "alerte_train.yaml"


@pytest.fixture(autouse=True)
async def paris(hass: HomeAssistant) -> None:
    """Set the time zone before any train is built: their dates are local."""
    await hass.config.async_set_time_zone("Europe/Paris")


async def _phone(hass: HomeAssistant, sent: list[dict]) -> str:
    """Register a phone and record the notifications of its device action.

    The real ``mobile_app`` integration needs many libraries to load: only its
    notify device action is replaced here, with the same schema.
    """

    async def _notify(hass, config, variables, context) -> None:
        sent.append(
            {
                key: config[key].async_render(variables, parse_result=False)
                for key in ("title", "message")
            }
        )

    schema = cv.DEVICE_ACTION_BASE_SCHEMA.extend(
        {
            vol.Required("type"): "notify",
            vol.Required("title"): cv.template,
            vol.Required("message"): cv.template,
        }
    )
    mock_integration(hass, MockModule("mobile_app"))
    mock_platform(
        hass,
        "mobile_app.device_action",
        Mock(
            ACTION_SCHEMA=schema,
            async_call_action_from_config=_notify,
            spec=["ACTION_SCHEMA", "async_call_action_from_config"],
        ),
    )
    entry = MockConfigEntry(domain="mobile_app")
    entry.add_to_hass(hass)
    device = dr.async_get(hass).async_get_or_create(
        config_entry_id=entry.entry_id, identifiers={("mobile_app", "phone-1")}
    )
    return device.id


async def _setup(
    hass: HomeAssistant,
    tmp_path: Path,
    inputs: dict[str, Any],
) -> None:
    """Create one automation from the blueprint."""
    hass.config.config_dir = str(tmp_path)
    await hass.config.async_set_time_zone("Europe/Paris")
    target = tmp_path / "blueprints/automation/sncf_trains"
    target.mkdir(parents=True)
    shutil.copy(BLUEPRINTS / NOTIFY, target / NOTIFY)
    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": f"sncf_trains/{NOTIFY}",
                    "input": inputs,
                }
            }
        },
    )
    await hass.async_block_till_done()


def _event(kind: str, device_id: str = "d1") -> dict:
    return {
        "type": kind,
        "device_id": device_id,
        "departure_name": "Paris",
        "arrival_name": "Lyon",
        "train_num": "6607",
        "scheduled_departure": "2026-12-24T07:30:00+01:00",
        "delay_minutes": 12,
        "cause": None,
    }


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("delay", "retard de 12 min"),
        ("delay_changed", "retard de 12 min"),
        ("cancelled", "supprimé"),
        ("restored", "rétabli"),
        ("on_time", "à l'heure"),
    ],
)
async def test_phone_is_notified_without_any_other_setting(
    hass: HomeAssistant,
    tmp_path: Path,
    kind: str,
    text: str,
) -> None:
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    await _setup(hass, tmp_path, {"phone": phone, "trip_devices": ["d1"]})

    hass.bus.async_fire(EVENT_ALERT, _event(kind, device_id="other"))
    hass.bus.async_fire(EVENT_ALERT, _event(kind))
    await hass.async_block_till_done()

    (message,) = sent
    assert message["title"] == "🚆 Paris → Lyon"
    assert "Train 6607" in message["message"]
    departure = "0̶7̶:̶3̶0̶" if kind == "cancelled" else "07:30"
    assert f"Départ : {departure}" in message["message"]
    assert text in message["message"]




async def test_trip_alerts_emit_single_unit_only_on_composition_change(
    hass: HomeAssistant,
) -> None:
    entry = SimpleNamespace(
        entry_id="test-entry",
        options={},
    )
    coordinator = SimpleNamespace(entry=entry)
    alerts = TripAlerts(hass, coordinator)
    subentry = SimpleNamespace(
        title="Paris → Lyon",
        data={"departure_name": "Paris", "arrival_name": "Lyon"},
    )
    train = journey("6607", 30)
    train["train_units"] = 1
    events = async_capture_events(hass, EVENT_ALERT)

    alerts._process_journey("trip", subentry, train)
    await hass.async_block_till_done()
    assert len(events) == 1
    assert events[0].data["type"] == "single_unit"
    assert events[0].data["train_units"] == 1

    alerts._process_journey("trip", subentry, train)
    await hass.async_block_till_done()
    assert len(events) == 1

    train["train_units"] = 2
    alerts._process_journey("trip", subentry, train)
    train["train_units"] = 1
    alerts._process_journey("trip", subentry, train)
    await hass.async_block_till_done()
    assert len(events) == 2


async def test_single_unit_event_notifies_the_phone(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    await _setup(hass, tmp_path, {"phone": phone})

    hass.bus.async_fire(
        EVENT_ALERT, {**_event("single_unit"), "train_units": 1}
    )
    await hass.async_block_till_done()

    assert len(sent) == 1
    assert sent[0]["title"] == "🚆 Paris → Lyon"
    assert "Train 6607 circule avec une rame unique" in sent[0]["message"]


async def test_manual_run_detects_single_unit_without_delay(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
) -> None:
    sent = await _real_trains(
        hass, aioclient_mock, tmp_path, [journey("1", 30)]
    )
    train_entities = [
        entity
        for entity in hass.states.async_entity_ids("sensor")
        if hass.states.get(entity)
        and entity.endswith("_train_1")
        and hass.states.get(entity).attributes.get("train_num") == "1"
    ]
    assert len(train_entities) == 1
    state = hass.states.get(train_entities[0])
    assert state
    hass.states.async_set(
        train_entities[0], state.state, {**state.attributes, "train_units": 1}
    )

    await _run_by_hand(hass)

    assert len(sent) == 1
    assert "Train 1 circule avec une rame unique" in sent[0]["message"]


async def _run_by_hand(hass: HomeAssistant, skip_condition: bool = True) -> None:
    await hass.services.async_call(
        "automation",
        "trigger",
        {
            "entity_id": hass.states.async_entity_ids("automation")[0],
            "skip_condition": skip_condition,
        },
        blocking=True,
    )
    await hass.async_block_till_done()


async def _real_trains(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
    journeys: list[dict],
    inputs: dict[str, Any] | None = None,
) -> list[dict]:
    """Set up the integration and the blueprint, and return what is notified."""
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    aioclient_mock.get(JOURNEYS, json={"journeys": journeys})
    await setup_entry(hass)
    await _setup(hass, tmp_path, {"phone": phone, **(inputs or {})})
    return sent


@pytest.mark.parametrize("skip_condition", [True, False])
async def test_manual_run_reads_the_real_trains(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
    skip_condition: bool,
) -> None:
    sent = await _real_trains(
        hass,
        aioclient_mock,
        tmp_path,
        [
            journey("1", 30, delay=10),
            journey("2", 40, delay=2),
            journey("3", 50, cancelled=True),
            journey("4", 60, delay=45),
        ],
    )

    await _run_by_hand(hass, skip_condition)

    # Train 2 is below the threshold and train 4 is not displayed.
    assert [m["title"] for m in sent] == ["🚆 Paris → Lyon"] * 2
    assert "Train 1 : retard" in sent[0]["message"]
    assert "retard de 10 min" in sent[0]["message"]
    assert "Train 3 supprimé" in sent[1]["message"]
    assert "supprimé" in sent[1]["message"]


@pytest.mark.parametrize(
    ("inputs", "count"),
    [
        ({}, 0),
        ({"manual_delay": 2}, 1),
        ({"manual_delay": 2, "alert_types": ["cancelled"]}, 0),
        ({"manual_delay": 2, "trip_devices": ["another"]}, 0),
    ],
    ids=["below_threshold", "lower_threshold", "situation", "trip"],
)
async def test_manual_run_applies_the_filters(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
    inputs: dict[str, Any],
    count: int,
) -> None:
    sent = await _real_trains(
        hass, aioclient_mock, tmp_path, [journey("1", 30, delay=3)], inputs
    )

    await _run_by_hand(hass)

    assert len(sent) == count


@pytest.mark.parametrize(
    "late", [{"delay": 12}, {"cancelled": True}], ids=["delay", "cancelled"]
)
async def test_manual_and_automatic_notifications_are_identical(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
    late: dict,
) -> None:
    sent = await _real_trains(hass, aioclient_mock, tmp_path, [journey("7", 60)])
    events = async_capture_events(hass, EVENT_ALERT)

    # The train changes: the integration raises the alert by itself.
    aioclient_mock.clear_requests()
    aioclient_mock.get(JOURNEYS, json={"journeys": [journey("7", 60, **late)]})
    (entry,) = hass.config_entries.async_entries("sncf_trains")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    assert len(events) == 1
    (automatic,) = sent

    await _run_by_hand(hass)

    assert sent == [automatic, automatic]


async def test_only_the_phone_is_needed(
    hass: HomeAssistant, tmp_path: Path, caplog: pytest.LogCaptureFixture
) -> None:
    await _setup(hass, tmp_path, {})

    assert "Missing input phone" in caplog.text
    states = hass.states.async_all("automation")
    assert all(state.state == "unavailable" for state in states)


@pytest.mark.parametrize(
    "inputs",
    [
        {"title": "", "message": ""},
        # Saved by the previous version of the blueprint, which had more fields.
        {"title": "{{ title }}", "message": "{{ message }}", "actions": []},
    ],
    ids=["emptied", "former_inputs"],
)
async def test_automatic_text_is_the_fallback(
    hass: HomeAssistant, tmp_path: Path, inputs: dict[str, str]
) -> None:
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    await _setup(hass, tmp_path, {"phone": phone, **inputs})

    hass.bus.async_fire(EVENT_ALERT, _event("delay"))
    await hass.async_block_till_done()

    assert sent[0]["title"] == "🚆 Paris → Lyon"
    assert "retard de 12 min" in sent[0]["message"]


async def test_custom_title_and_message(hass: HomeAssistant, tmp_path: Path) -> None:
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    inputs = {
        "phone": phone,
        "title": "Mon train",
        "message": "Le {{ alert.train_num }} a {{ alert.delay_minutes }} min",
    }
    await _setup(hass, tmp_path, inputs)

    hass.bus.async_fire(EVENT_ALERT, _event("delay"))
    await hass.async_block_till_done()

    assert sent == [{"title": "Mon train", "message": "Le 6607 a 12 min"}]


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        (
            "delay",
            (
                "⚠️ Train 6607 : retard de 12 min (Test)\n"
                "Départ : 18:30 → 18:42 (+12 min)\n"
                "Arrivée : 20:35 (à l'heure)"
            ),
        ),
        (
            "cancelled",
            "❌ Train 6607 supprimé (Test)\nDépart : 1̶8̶:̶3̶0̶\nArrivée : 2̶0̶:̶3̶5̶",
        ),
    ],
)
async def test_readme_example_can_be_fired_by_hand(
    hass: HomeAssistant, tmp_path: Path, kind: str, text: str
) -> None:
    """The event documented in the README, run through the blueprint."""
    readme = (Path(__file__).parents[1] / "README.md").read_text(encoding="utf-8")
    section = readme.split("### Tester avec un faux retard")[1]
    data = cast(dict[str, Any], parse_yaml(section.split("```yaml")[1].split("```")[0]))
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    await _setup(hass, tmp_path, {"phone": phone})

    hass.bus.async_fire(EVENT_ALERT, {**data, "type": kind})
    await hass.async_block_till_done()

    assert sent[0]["title"] == "🚆 Paris → Lyon"
    assert sent[0]["message"].strip() == text


def _trip_and_trains(hass: HomeAssistant) -> tuple[str, str]:
    """Return the device of the trip and the entity of its second train."""
    registry = er.async_get(hass)
    (entry,) = hass.config_entries.async_entries("sncf_trains")
    trip_id = next(iter(entry.subentries))
    second = registry.async_get_entity_id("sensor", "sncf_trains", f"{trip_id}_1")
    assert second
    device_id = registry.async_get(second).device_id
    assert device_id
    return device_id, second


@pytest.mark.parametrize("manual", [True, False], ids=["manual", "automatic"])
@pytest.mark.parametrize(
    ("trip", "train", "expected"),
    [
        (None, False, ["1", "2"]),
        ("own", False, ["1", "2"]),
        (None, True, ["2"]),
        ("own", True, ["1", "2"]),
        ("another", True, ["2"]),
        ("another", False, []),
    ],
    ids=["nothing", "trip", "train", "both", "other_trip_and_train", "other_trip"],
)
async def test_trips_and_trains_selection(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
    manual: bool,
    trip: str | None,
    train: bool,
    expected: list[str],
) -> None:
    """Both ways of running apply the same selection."""
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    journeys = [journey("1", 30, delay=10), journey("2", 40, delay=10)]
    aioclient_mock.get(JOURNEYS, json={"journeys": journeys})
    events = async_capture_events(hass, EVENT_ALERT)
    await setup_entry(hass)
    device_id, second = _trip_and_trains(hass)
    inputs: dict[str, Any] = {"phone": phone}
    if trip:
        inputs["trip_devices"] = [device_id if trip == "own" else "another"]
    if train:
        inputs["train_sensors"] = [second]
    await _setup(hass, tmp_path, inputs)

    if manual:
        await _run_by_hand(hass)
    else:
        for event in list(events):
            hass.bus.async_fire(EVENT_ALERT, event.data)
        await hass.async_block_till_done()

    assert [m["message"].split()[2] for m in sent] == expected
    assert all("→" in m["message"] for m in sent)


async def test_departure_time_is_not_announced_when_unchanged(
    hass: HomeAssistant, tmp_path: Path
) -> None:
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    await _setup(hass, tmp_path, {"phone": phone})
    event = {**_event("delay"), "departure": "2026-12-24T07:30:00+01:00"}

    hass.bus.async_fire(EVENT_ALERT, event)
    await hass.async_block_till_done()

    assert sent[0]["message"].strip() == (
        "⚠️ Train 6607 : retard de 12 min\nDépart : 07:30 (à l'heure)"
    )


@pytest.mark.parametrize("late", ["departure", "arrival", "both"])
async def test_one_message_for_departure_and_arrival(
    hass: HomeAssistant,
    aioclient_mock: AiohttpClientMocker,
    tmp_path: Path,
    late: str,
) -> None:
    """A delay at either end alerts, identically by itself and by hand."""
    sent: list[dict] = []
    phone = await _phone(hass, sent)
    now = dt_util.now().replace(second=0, microsecond=0)
    train = journey("7", 60, now=now)
    aioclient_mock.get(JOURNEYS, json={"journeys": [train]})
    await setup_entry(hass)
    await _setup(hass, tmp_path, {"phone": phone})

    delayed = journey("7", 60, delay=12, now=now)
    if late == "departure":
        delayed["arrival_date_time"] = train["arrival_date_time"]
    elif late == "arrival":
        delayed["departure_date_time"] = train["departure_date_time"]
    aioclient_mock.clear_requests()
    aioclient_mock.get(JOURNEYS, json={"journeys": [delayed]})
    (entry,) = hass.config_entries.async_entries("sncf_trains")
    await entry.runtime_data.async_refresh()
    await hass.async_block_till_done()
    (automatic,) = sent

    def hour(minutes: int) -> str:
        return (now + timedelta(minutes=minutes)).strftime("%H:%M")

    departure = (
        f"Départ : {hour(60)} (à l'heure)"
        if late == "arrival"
        else f"Départ : {hour(60)} → {hour(72)} (+12 min)"
    )
    arrival = (
        f"Arrivée : {hour(90)} (à l'heure)"
        if late == "departure"
        else f"Arrivée : {hour(90)} → {hour(102)} (+12 min)"
    )
    assert automatic["message"].strip().split("\n") == [
        "⚠️ Train 7 : retard de 12 min",
        departure,
        arrival,
    ]

    await _run_by_hand(hass)
    assert sent == [automatic, automatic]


@pytest.mark.parametrize(
    ("state", "delays", "kind"),
    [
        ({"delay": 0, "cancelled": False}, (12, 0), "delay"),
        ({"delay": 0, "cancelled": False}, (0, 12), "delay"),
        (
            {"delay": 12, "delays": [12, 0], "cancelled": False},
            (12, 12),
            "delay_changed",
        ),
        ({"delay": 12, "delays": [12, 12], "cancelled": False}, (12, 14), None),
        ({"delay": 12, "cancelled": False}, (0, 12), None),
        ({"delay": 12, "delays": [12, 0], "cancelled": False}, (0, 0), "on_time"),
    ],
    ids=["departure", "arrival", "arrival_follows", "small", "former", "on_time"],
)
def test_next_alert_watches_both_ends(state: dict, delays: tuple, kind: str) -> None:
    assert next_alert(dict(state), delays, False, 5) == kind

@pytest.mark.parametrize(
    ("initial", "train_units", "expected"),
    [
        ({}, 1, True),
        ({"single_unit": True}, 1, False),
        ({"single_unit": False}, 1, True),
        ({"single_unit": True}, 2, False),
        ({"single_unit": False}, 2, False),
        ({"single_unit": True}, None, False),
        ({"single_unit": True}, "N/A", False),
    ],
)
def test_single_unit_alert_only_on_new_known_single_formation(
    initial: dict, train_units: Any, expected: bool
) -> None:
    state = dict(initial)
    assert next_single_unit_alert(state, train_units) is expected
    if isinstance(train_units, int) and not isinstance(train_units, bool):
        assert state["single_unit"] is (train_units == 1)
    else:
        assert state == initial
