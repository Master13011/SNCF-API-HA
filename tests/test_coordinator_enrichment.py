"""Tests for the Gares & Connexions enrichment of the SNCF coordinator."""

from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.config_entries import ConfigEntry
from homeassistant.util import dt as dt_util

from custom_components.sncf_trains.const import (
    CONF_API_KEY,
    CONF_FROM,
    CONF_OUTSIDE_INTERVAL,
    CONF_TIME_END,
    CONF_TIME_START,
    CONF_TO,
    CONF_UPDATE_INTERVAL,
)
from custom_components.sncf_trains.coordinator import SncfUpdateCoordinator
from custom_components.sncf_trains.helpers import parse_datetime

STATION = "0087686006"
TIMETABLE_URL = (
    f"https://www.garesetconnexions.sncf/schedule-table/Departures/{STATION}"
)
COURSE_URL = "https://live-portal-back.azurewebsites.net/api/course/87686006/circ-1"
ARRIVALS_URL = (
    "https://www.garesetconnexions.sncf/schedule-table/Arrivals/0087391003"
)


@pytest.fixture(autouse=True)
def mock_optional_arrivals_feed(aioclient_mock, monkeypatch):
    """Treat an unconfigured destination timetable as an unavailable feed."""
    original_match_request = aioclient_mock.match_request

    async def match_request(method, url, **kwargs):
        try:
            return await original_match_request(method, url, **kwargs)
        except AssertionError:
            if "/schedule-table/Arrivals/" not in str(url):
                raise
            aioclient_mock.get(str(url), json=[])
            return await original_match_request(method, url, **kwargs)

    monkeypatch.setattr(aioclient_mock, "match_request", match_request)


def _create_entry(subentries: dict | None = None) -> MagicMock:
    entry = MagicMock(spec=ConfigEntry)
    entry.data = {CONF_API_KEY: "test_api_key"}
    entry.options = {CONF_UPDATE_INTERVAL: 2, CONF_OUTSIDE_INTERVAL: 60}
    entry.subentries = subentries or {}
    return entry


def _create_subentry() -> MagicMock:
    subentry = MagicMock()
    subentry.title = "Paris → Lyon"
    subentry.data = {
        CONF_FROM: "stop_area:dep",
        CONF_TO: "stop_area:arr",
        CONF_TIME_START: "07:00",
        CONF_TIME_END: "10:00",
    }
    return subentry


def _journey(
    *,
    num: str = "860582",
    dep: str = "20261109T070600",
    from_id: str = "stop_area:SNCF:87686006",
    to_id: str = "stop_area:SNCF:87391003",
) -> dict:
    return {
        "departure_date_time": dep,
        "arrival_date_time": "20261109T080100",
        "nb_transfers": 0,
        "sections": [
            {
                "type": "public_transport",
                "base_departure_date_time": dep,
                "base_arrival_date_time": "20261109T080100",
                "from": {"id": from_id},
                "to": {"id": to_id},
                "display_informations": {"trip_short_name": num},
            }
        ],
    }


def _timetable_item(**overrides) -> dict:
    item = {
        "trainNumber": "860582",
        "scheduledTime": "2026-11-09T07:06:00",
        "platform": {"track": "5"},
    }
    item.update(overrides)
    return item


def _course_detail() -> dict:
    return {
        "JourneyStop": [
            {
                "uic": "87686006",
                "scheduledTime": "2026-11-09T07:06:00",
                "platform": {"track": "B"},
            },
            {"uic": "87391003", "platform": {"track": "12"}},
        ],
        "composition": {"element": [{"numeroAffectation": "0SSCA-B85075"}]},
        "trainLength": 150,
    }




@pytest.fixture
def paris_local_timezone(monkeypatch):
    """Use the station's local timezone when comparing aware G&C times."""
    from zoneinfo import ZoneInfo

    paris = ZoneInfo("Europe/Paris")
    monkeypatch.setattr(
        "custom_components.sncf_trains.coordinator.dt_util.as_local",
        lambda value: value.astimezone(paris),
    )


@pytest.fixture
def coordinator(hass, aioclient_mock, freezer) -> SncfUpdateCoordinator:
    """Freeze time and use the station's local timezone for fixed-date fixtures."""
    freezer.move_to("2026-11-09T06:00:00+00:00")
    yield SncfUpdateCoordinator(hass, _create_entry())


# --- platform value normalization -------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ({"track": "B"}, "B"),
        ({"track": 2}, "2"),
        ("Voie A", "Voie A"),
        ("  4  ", "4"),
        (None, None),
        ({}, None),
        ("", None),
    ],
)
def test_platform_track_normalization(value, expected):
    assert SncfUpdateCoordinator._platform_track(value) == expected


# --- _train_number -----------------------------------------------------------


@pytest.mark.parametrize(
    ("value", "expected"),
    [
        ("860582", "860582"),
        ("0860582", "860582"),
        (" 86 05 82 ", "860582"),
        (860582, "860582"),
        ("000", "0"),
        ("", "0"),
        (None, "0"),
    ],
)
def test_train_number_normalisation(value, expected):
    assert SncfUpdateCoordinator._train_number(value) == expected


# --- _matching_departure -----------------------------------------------------


def test_departure_matches_within_twenty_minutes(hass):
    journey = _journey()
    match = SncfUpdateCoordinator._matching_departure

    assert match(journey, {"scheduledTime": "2026-11-09T07:06:00"}, STATION)
    assert match(journey, {"scheduledTime": "2026-11-09T07:26:00"}, STATION)
    assert match(journey, {"scheduledTime": "2026-11-09T06:46:00"}, STATION)
    assert not match(journey, {"scheduledTime": "2026-11-09T07:27:00"}, STATION)
    # Same hour, another day
    assert not match(journey, {"scheduledTime": "2026-11-10T07:06:00"}, STATION)


def test_departure_handles_utc_suffix(hass):
    journey = _journey()
    utc = dt_util.as_utc(parse_datetime("20261109T070600"))
    item = {"scheduledTime": utc.strftime("%Y-%m-%dT%H:%M:%SZ")}

    assert SncfUpdateCoordinator._matching_departure(journey, item, STATION)


def test_departure_uses_the_stop_of_the_selected_station(hass):
    journey = _journey()
    item = {
        "scheduledTime": "2026-11-09T05:00:00",  # terminus time, far from ours
        "JourneyStop": [
            {"uic": "87000000", "scheduledTime": "2026-11-09T05:00:00"},
            {"uic": "87686006", "scheduledTime": "2026-11-09T07:06:00"},
        ],
    }

    assert SncfUpdateCoordinator._matching_departure(journey, item, STATION)


def test_departure_uses_the_scheduled_not_the_real_time(hass):
    """A delayed train must still match its timetable entry."""
    journey = _journey(dep="20261109T071500")
    journey["sections"][0]["base_departure_date_time"] = "20261109T070600"

    assert SncfUpdateCoordinator._matching_departure(
        journey, {"scheduledTime": "2026-11-09T07:06:00"}, STATION
    )


def test_departure_without_public_transport_section_uses_journey_time(hass):
    journey = {"departure_date_time": "20261109T070600", "sections": []}

    assert SncfUpdateCoordinator._matching_departure(
        journey, {"scheduledTime": "2026-11-09T07:06:00"}, STATION
    )


@pytest.mark.parametrize("scheduled", [None, "", "not a date"])
def test_departure_with_unusable_timetable_time_does_not_match(hass, scheduled):
    assert not SncfUpdateCoordinator._matching_departure(
        _journey(), {"scheduledTime": scheduled}, STATION
    )


def test_departure_with_unusable_journey_time_does_not_match(hass):
    journey = {"departure_date_time": "", "sections": []}
    assert not SncfUpdateCoordinator._matching_departure(
        journey, {"scheduledTime": "2026-11-09T07:06:00"}, STATION
    )


def test_arrival_matches_train_destination_and_scheduled_time(
    hass, paris_local_timezone
):
    journey = _journey()
    item = {
        "direction": "Arrival",
        "trainNumber": "860582",
        "uic": "0087391003",
        "scheduledTime": "2026-11-09T08:01:00+01:00",
    }
    assert SncfUpdateCoordinator._matching_arrival(
        journey, item, "0087391003"
    )
    assert not SncfUpdateCoordinator._matching_arrival(
        journey, {**item, "uic": "0087686006"}, "0087391003"
    )
    assert not SncfUpdateCoordinator._matching_arrival(
        journey, {**item, "scheduledTime": "2026-11-10T08:01:00+00:00"},
        "0087391003",
    )
    assert not SncfUpdateCoordinator._matching_arrival(
        journey, {**item, "trainNumber": "999999"}, "0087391003"
    )


async def test_arrival_platform_uses_destination_station_feed(
    coordinator, aioclient_mock, paris_local_timezone
):
    detail = {
        "JourneyStop": [
            {
                "uic": "87686006",
                "scheduledTime": "2026-11-09T07:06:00",
                "platform": {"track": "B"},
            },
            {"uic": "87391003", "platform": {"track": ""}},
        ]
    }
    arrival = {
        "direction": "Arrival",
        "trainNumber": "860582",
        "uic": "0087391003",
        "scheduledTime": "2026-11-09T08:01:00+01:00",
        "platform": {"track": "9", "isTrackactive": True},
    }
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[detail])
    aioclient_mock.get(ARRIVALS_URL, json=[arrival])
    journey = _journey()

    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "B"
    assert journey["arrival_platform_track"] == "9"


async def test_inactive_arrival_platform_is_ignored(
    coordinator, aioclient_mock, paris_local_timezone
):
    detail = {
        "JourneyStop": [
            {
                "uic": "87686006",
                "scheduledTime": "2026-11-09T07:06:00",
                "platform": {"track": "B"},
            },
            {"uic": "87391003", "platform": {"track": ""}},
        ]
    }
    arrival = {
        "direction": "Arrival",
        "trainNumber": "860582",
        "uic": "0087391003",
        "scheduledTime": "2026-11-09T08:01:00+01:00",
        "platform": {"track": "9", "isTrackactive": False},
    }
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[detail])
    aioclient_mock.get(ARRIVALS_URL, json=[arrival])
    journey = _journey()

    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "B"
    assert "arrival_platform_track" not in journey


# --- _enrich_journeys --------------------------------------------------------


async def test_platform_from_timetable_without_course_id(coordinator, aioclient_mock):
    item = _timetable_item(
        JourneyStop=[
            {"uic": "87686006", "platform": {"track": "5"}},
            {"uic": "87391003", "platform": {"track": "7"}},
        ]
    )
    aioclient_mock.get(TIMETABLE_URL, json=[item])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "5"
    assert journey["arrival_platform_track"] == "7"
    assert "train_cars" not in journey
    assert aioclient_mock.call_count == 1


async def test_platform_string_from_timetable(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(platform="Voie B")])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "Voie B"


async def test_leading_zeros_of_train_number_are_ignored(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(trainNumber="0860582")])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "5"


async def test_timetable_platform_is_used_when_course_stop_has_no_platform(
    coordinator, aioclient_mock
):
    """Course details can omit platforms that are present in the timetable."""
    item = _timetable_item(
        circulationId="circ-1",
        JourneyStop=[
            {"uic": "87686006", "platform": {"track": "5"}},
            {"uic": "87391003", "platform": {"track": "7"}},
        ],
    )
    detail = _course_detail()
    for stop in detail["JourneyStop"]:
        stop.pop("platform", None)
    aioclient_mock.get(TIMETABLE_URL, json=[item])
    aioclient_mock.get(COURSE_URL, json=[detail])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "5"
    assert journey["arrival_platform_track"] == "7"


async def test_course_details_add_platforms_and_composition(
    coordinator, aioclient_mock
):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[_course_detail()])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "B"
    assert journey["arrival_platform_track"] == "12"
    assert journey["train_units"] == 1
    assert journey["train_cars"] == 6
    assert journey["train_cars_source"] == "catalogue"
    assert journey["train_family"] == "Régiolis"
    assert journey["train_type"] == "Coradia Liner"
    assert journey["train_composition"] == ["0SSCA-B85075"]
    assert journey["train_length"] == 150


async def test_course_details_expose_onboard_services_and_information(
    coordinator, aioclient_mock
):
    detail = _course_detail()
    detail["listServicesABord"] = [
        {
            "uic": None,
            "libelle": "Espace vélo gratuit",
            "url": "https://example.test/velo.png",
        },
        {"uic": None, "libelle": "Prise USB", "url": "https://example.test/usb.png"},
    ]
    detail["shortTermInformations"] = [
        {
            "value": "Vérification technique du train avant le départ.",
            "source": "",
            "category": "INFORMATION",
            "startdate": "2026-11-09T06:00:00+00:00",
            "enddate": "2026-11-09T07:00:00+00:00",
            "typeImpact": "",
            "LibelTypeMessage": "Circulation",
            "contentLanguage": "fr",
        }
    ]
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[detail])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["onboard_services"] == [
        {"libelle": "Espace vélo gratuit", "url": "https://example.test/velo.png"},
        {"libelle": "Prise USB", "url": "https://example.test/usb.png"},
    ]
    assert journey["train_information"][0]["value"] == (
        "Vérification technique du train avant le départ."
    )
    assert journey["train_information"][0]["category"] == "INFORMATION"


async def test_course_request_is_well_formed(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[_course_detail()])

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([_journey()], STATION)

    assert aioclient_mock.call_count == 2
    _, url, _, headers = aioclient_mock.mock_calls[-1]
    assert url.path.endswith("/api/course/87686006/circ-1")
    assert url.query["isDeparture"] == "true"
    assert headers["x-environment"] == "PROD"


async def test_course_is_requested_only_once_per_circulation(
    coordinator, aioclient_mock
):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[_course_detail()])
    first, second = _journey(), _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([first, second], STATION)

    assert first["platform_track"] == second["platform_track"] == "B"
    assert aioclient_mock.call_count == 2  # departures + one course request


async def test_timetable_item_is_used_when_course_is_unavailable(
    coordinator, aioclient_mock
):
    item = _timetable_item(
        circulationId="circ-1",
        JourneyStop=[
            {"uic": "87686006", "platform": {"track": "5"}},
            {"uic": "87391003", "platform": {"track": "7"}},
        ],
    )
    aioclient_mock.get(TIMETABLE_URL, json=[item])
    aioclient_mock.get(COURSE_URL, status=404)
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "5"
    assert journey["arrival_platform_track"] == "7"
    assert "train_cars" not in journey


async def test_empty_course_payload_is_ignored(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "5"
    assert "train_cars" not in journey


async def test_course_network_error_is_ignored(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, exc=TimeoutError())
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "5"


async def test_train_at_another_time_is_not_matched(coordinator, aioclient_mock):
    aioclient_mock.get(
        TIMETABLE_URL,
        json=[_timetable_item(scheduledTime="2026-11-09T12:00:00")],
    )
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert "platform_track" not in journey


async def test_second_candidate_is_used_when_the_first_does_not_match(
    coordinator, aioclient_mock
):
    """The same train number can run at several times of the day."""
    aioclient_mock.get(
        TIMETABLE_URL,
        json=[
            _timetable_item(
                scheduledTime="2026-11-09T12:00:00", platform={"track": "1"}
            ),
            _timetable_item(platform={"track": "7"}),
        ],
    )
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "7"


async def test_unknown_train_number_is_left_untouched(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(trainNumber="111111")])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert "platform_track" not in journey


async def test_timetable_http_error_is_ignored(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, status=500)
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert "platform_track" not in journey


async def test_unexpected_timetable_format_is_ignored(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json={"error": "nope"})
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert "platform_track" not in journey


async def test_timetable_ignores_malformed_items(coordinator, aioclient_mock):
    aioclient_mock.get(TIMETABLE_URL, json=["oops", _timetable_item()])
    journey = _journey()

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert journey["platform_track"] == "5"


async def test_arrived_train_does_not_trigger_enrichment(coordinator, aioclient_mock):
    """An already arrived journey is intentionally excluded from live lookups."""
    journey = _journey()
    journey["arrival_date_time"] = "2026-11-09T05:00:00+00:00"

    aioclient_mock.get(ARRIVALS_URL, json=[])


    await coordinator._enrich_journeys([journey], STATION)

    assert aioclient_mock.call_count == 0
    assert "platform_track" not in journey


# --- boarding station resolution in _async_update_data -----------------------


async def _update(coordinator, journeys, enrich) -> dict:
    coordinator.entry.subentries = {"sub1": _create_subentry()}
    coordinator.api_client = MagicMock()
    coordinator.api_client.fetch_journeys = AsyncMock(return_value=journeys)
    with patch.object(coordinator, "_enrich_journeys", enrich):
        return await coordinator._async_update_data()


async def test_journeys_are_enriched_per_boarding_station(coordinator):
    at_first = _journey(from_id="stop_area:SNCF:87686006")
    also_at_first = _journey(num="860584", from_id="stop_point:OCE:SP:Train-87686006")
    at_second = _journey(num="860590", from_id="stop_area:SNCF:87391003")
    enrich = AsyncMock()

    await _update(coordinator, [at_first, also_at_first, at_second], enrich)

    calls = {call.args[1]: call.args[0] for call in enrich.await_args_list}
    assert set(calls) == {"0087686006", "0087391003"}
    assert calls["0087686006"] == [at_first, also_at_first]
    assert calls["0087391003"] == [at_second]


async def test_zero_padded_uic_is_resolved(coordinator):
    enrich = AsyncMock()

    await _update(coordinator, [_journey(from_id="stop_area:SNCF:0087686006")], enrich)

    assert enrich.await_args.args[1] == STATION


async def test_administrative_origin_without_uic_is_not_enriched(coordinator):
    enrich = AsyncMock()

    data = await _update(coordinator, [_journey(from_id="admin:fr:69123")], enrich)

    enrich.assert_not_awaited()
    assert len(data["sub1"]) == 1  # the journey itself is kept


async def test_journey_without_public_transport_section_is_not_enriched(coordinator):
    journey = _journey()
    journey["sections"] = [{"type": "crow_fly"}]
    enrich = AsyncMock()

    data = await _update(coordinator, [journey], enrich)

    enrich.assert_not_awaited()
    assert data["sub1"] == [journey]


async def test_enrichment_failure_does_not_break_the_update(coordinator):
    enrich = AsyncMock(side_effect=RuntimeError("G&C is down"))
    journey = _journey()

    data = await _update(coordinator, [journey], enrich)

    enrich.assert_awaited_once()
    assert data == {"sub1": [journey]}


async def test_no_enrichment_without_journeys(coordinator):
    enrich = AsyncMock()

    data = await _update(coordinator, [], enrich)

    enrich.assert_not_awaited()
    assert data == {"sub1": []}


# --- _async_setup ------------------------------------------------------------


async def test_async_setup_builds_the_api_client(coordinator):
    with patch(
        "custom_components.sncf_trains.coordinator.SncfApiClient"
    ) as client_class:
        await coordinator._async_setup()

    client_class.assert_called_once()
    assert client_class.call_args.args[1] == "test_api_key"
    assert coordinator.api_client is client_class.return_value


# --- Retard / suppression lus dans Gares & Connexions -------------------------

REAL_DELAYED_ITEM = {
    "trainNumber": "86024",
    "scheduledTime": "2026-11-26T09:17:00+00:00",
    "actualTime": "2026-11-26T09:32:00+00:00",
    "informationStatus": {
        "trainStatus": "RETARD",
        "eventLevel": "Information",
        "delay": 15,
    },
    "traffic": {"eventStatus": "RETARD"},
    "statusModification": None,
}


def test_gc_live_status_reads_delay_from_real_item():
    live = SncfUpdateCoordinator._gc_live_status(REAL_DELAYED_ITEM)
    assert live == {"delay": 15, "status": "RETARD", "cancelled": False}


@pytest.mark.parametrize("suffix", ["+00:00", "Z"])
def test_gc_live_status_delay_from_actual_time_when_no_delay_field(suffix):
    live = SncfUpdateCoordinator._gc_live_status(
        {
            "scheduledTime": f"2026-11-26T09:17:00{suffix}",
            "actualTime": f"2026-11-26T09:22:00{suffix}",
        }
    )
    assert live["delay"] == 5 and live["cancelled"] is False


@pytest.mark.parametrize(
    "label", ["SUPPRIME", "Supprimé", "ANNULE", "CANCELLED", "NO_SERVICE"]
)
def test_gc_live_status_detects_cancellation(label):
    live = SncfUpdateCoordinator._gc_live_status(
        {"informationStatus": {"trainStatus": label, "delay": 0}}
    )
    assert live["cancelled"] is True


def test_gc_live_status_without_information():
    live = SncfUpdateCoordinator._gc_live_status({"circulationId": "x"}, None)
    assert live == {"delay": None, "status": None, "cancelled": False}


def test_apply_gc_delay_shifts_theoretical_times_only():
    journey = {
        "gc_delay_minutes": 15,
        "departure_date_time": "20261126T101700",
        "arrival_date_time": "20261126T103200",
        "sections": [
            {"type": "public_transport", "base_departure_date_time": "20261126T101700"}
        ],
    }
    SncfUpdateCoordinator._apply_gc_delay(journey)
    assert journey["departure_date_time"] == "20261126T103200"
    assert journey["arrival_date_time"] == "20261126T104700"
    SncfUpdateCoordinator._apply_gc_delay(journey)  # idempotent
    assert journey["departure_date_time"] == "20261126T103200"


def test_apply_gc_delay_keeps_navitia_realtime():
    journey = {
        "gc_delay_minutes": 15,
        "departure_date_time": "20261126T102200",  # Navitia: déjà +5
        "arrival_date_time": "20261126T103700",
        "sections": [
            {"type": "public_transport", "base_departure_date_time": "20261126T101700"}
        ],
    }
    SncfUpdateCoordinator._apply_gc_delay(journey)
    assert journey["departure_date_time"] == "20261126T102200"


# --- cause G&C ---------------------------------------------------------------


def _course_with_cause() -> dict:
    return {
        **_course_detail(),
        "shortTermInformations": [
            {
                "value": "Votre train est retardé.  Cause : panne de signalisation.",
                "category": "PERTURBATION",
                "contentLanguage": "fr",
            }
        ],
    }


async def test_gc_cause_is_kept_when_the_feed_is_unavailable(
    coordinator, aioclient_mock
):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[_course_with_cause()])
    journey = _journey()
    aioclient_mock.get(ARRIVALS_URL, json=[])

    await coordinator._enrich_journeys([journey], STATION)
    assert journey["gc_cause"] == "panne de signalisation"

    aioclient_mock.clear_requests()
    aioclient_mock.get(TIMETABLE_URL, status=500)
    aioclient_mock.get(COURSE_URL, status=500)
    refreshed = _journey()
    aioclient_mock.get(ARRIVALS_URL, json=[])

    await coordinator._enrich_journeys([refreshed], STATION)
    assert refreshed["gc_cause"] == "panne de signalisation"


async def test_gc_cause_is_dropped_when_no_longer_published(
    coordinator, aioclient_mock
):
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[_course_with_cause()])
    aioclient_mock.get(ARRIVALS_URL, json=[])

    await coordinator._enrich_journeys([_journey()], STATION)

    aioclient_mock.clear_requests()
    aioclient_mock.get(TIMETABLE_URL, json=[_timetable_item(circulationId="circ-1")])
    aioclient_mock.get(COURSE_URL, json=[_course_detail()])
    refreshed = _journey()
    aioclient_mock.get(ARRIVALS_URL, json=[])

    await coordinator._enrich_journeys([refreshed], STATION)
    assert "gc_cause" not in refreshed
    assert "gc_message" not in refreshed
