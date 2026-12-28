"""Fire an event when a followed train is delayed, cancelled or back to normal."""

from datetime import timedelta
from typing import Any

from homeassistant.config_entries import ConfigSubentry
from homeassistant.core import HomeAssistant, callback
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import (
    CONF_ARRIVAL_NAME,
    CONF_DELAY_THRESHOLD,
    CONF_DEPARTURE_NAME,
    CONF_TRAIN_COUNT,
    DEFAULT_DELAY_THRESHOLD,
    DELAY_CHANGE_STEP,
    DOMAIN,
    EVENT_ALERT,
)
from .coordinator import SncfUpdateCoordinator
from .helpers import (
    disruption_summary,
    get_train_num,
    get_transport_section,
    is_cancelled,
    journey_delay_minutes,
    parse_datetime,
)

STORAGE_VERSION = 1
SAVE_DELAY = 10  # seconds
KEEP_STATE = timedelta(days=1)


def next_single_unit_alert(state: dict[str, Any], train_units: Any) -> bool:
    """Return whether a newly detected single-unit train should be announced.

    Unknown or incomplete compositions do not change the last known state.
    """
    if not isinstance(train_units, int) or isinstance(train_units, bool):
        return False
    was_single = state.get("single_unit") is True
    state["single_unit"] = train_units == 1
    return train_units == 1 and not was_single


def departure_delay_minutes(journey: dict[str, Any]) -> int:
    """Return the delay at departure, in minutes.

    Parameters
    ----------
    journey : dict[str | Any]

    Returns
    -------
    int
    """
    departure = parse_datetime(journey.get("departure_date_time"))
    planned = parse_datetime(
        get_transport_section(journey).get("base_departure_date_time")
    )
    if not departure or not planned:
        return 0
    return int((departure - planned).total_seconds() / 60)


def next_alert(
    state: dict[str, Any], delays: tuple[int, int], cancelled: bool, threshold: int
) -> str | None:
    """Update the state of one train and return the alert it calls for.

    Parameters
    ----------
    state : dict[str | Any]
        Delays last notified (``delay`` is 0 when on time) and ``cancelled`` flag.
    delays : tuple[int | int]
        Delay at departure and at arrival: either one raises an alert.
    cancelled : bool
    threshold : int

    Returns
    -------
    str | None
    """
    if cancelled:
        if state["cancelled"]:
            return None
        state["cancelled"] = True
        return "cancelled"
    delay = max(delays)
    notified = state["delay"]
    # A state saved by a former version holds no detail: nothing has moved yet.
    previous = state.get("delays") or list(delays)
    kind = None
    if state["cancelled"]:
        state["cancelled"] = False
        kind = "restored"
    elif delay >= threshold:
        if not notified:
            kind = "delay"
        elif any(
            abs(new - old) >= DELAY_CHANGE_STEP for new, old in zip(delays, previous)
        ):
            kind = "delay_changed"
    elif notified:
        kind = "on_time"
    if kind:
        state["delay"] = delay if delay >= threshold else 0
        state["delays"] = list(delays)
    return kind


class TripAlerts:
    """Compare each refresh with what was already notified."""

    def __init__(self, hass: HomeAssistant, coordinator: SncfUpdateCoordinator) -> None:
        """Initialize the alert tracker.

        Parameters
        ----------
        hass : HomeAssistant
        coordinator : SncfUpdateCoordinator
        """
        self.hass = hass
        self.coordinator = coordinator
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.alerts.{coordinator.entry.entry_id}"
        )
        self._state: dict[str, dict[str, Any]] = {}

    async def async_load(self) -> None:
        """Restore what was notified, so a restart does not notify it again.

        Returns
        -------
        None
        """
        self._state = await self._store.async_load() or {}

    async def async_save(self) -> None:
        """Write the state now.

        Returns
        -------
        None
        """
        await self._store.async_save(self._state)

    @callback
    def process(self) -> None:
        """Fire the alerts of the latest data.

        Returns
        -------
        None
        """
        if not self.coordinator.last_update_success:
            return
        now = dt_util.now()
        before = {key: dict(value) for key, value in self._state.items()}
        self._state = {
            key: value
            for key, value in self._state.items()
            if (parse := dt_util.parse_datetime(value["departure"]))
            and parse > now - KEEP_STATE
        }
        for trip_id, subentry in self.coordinator.entry.subentries.items():
            # Theoretical or outdated timetables carry no real time information.
            if trip_id in self.coordinator.unreliable_trips:
                continue
            journeys = self.coordinator.data.get(trip_id, [])
            for journey in journeys[: subentry.data.get(CONF_TRAIN_COUNT, 0)]:
                self._process_journey(trip_id, subentry, journey)
        if self._state != before:
            self._store.async_delay_save(lambda: self._state, SAVE_DELAY)

    def _process_journey(
        self, trip_id: str, subentry: ConfigSubentry, journey: dict[str, Any]
    ) -> None:
        """Fire the alert of one train, if something changed.

        Parameters
        ----------
        trip_id : str
        subentry : ConfigSubentry
        journey : dict[str | Any]

        Returns
        -------
        None
        """
        section = get_transport_section(journey)
        departure = parse_datetime(journey.get("departure_date_time"))
        scheduled = parse_datetime(section.get("base_departure_date_time")) or departure
        if not departure or not scheduled or departure < dt_util.now():
            return

        number = get_train_num(journey)
        key = f"{trip_id}|{number}|{scheduled.isoformat()}"
        state = self._state.get(key) or {
            "delay": 0,
            "cancelled": False,
            "departure": scheduled.isoformat(),
        }
        delays = (departure_delay_minutes(journey), journey_delay_minutes(journey))
        arrival = parse_datetime(journey.get("arrival_date_time"))
        planned_arrival = parse_datetime(section.get("base_arrival_date_time"))
        threshold = self.coordinator.entry.options.get(
            CONF_DELAY_THRESHOLD, DEFAULT_DELAY_THRESHOLD
        )
        kind = next_alert(state, delays, is_cancelled(journey), threshold)
        train_units = journey.get("train_units")
        single_unit_alert = next_single_unit_alert(state, train_units)
        if kind is None and not single_unit_alert:
            if isinstance(train_units, int) and not isinstance(train_units, bool):
                self._state[key] = state
            return
        self._state[key] = state

        # async_get_device is deprecated, and its replacement is too recent for
        # the minimum supported version.
        device = next(
            (
                item
                for item in dr.async_entries_for_config_entry(
                    dr.async_get(self.hass), self.coordinator.entry.entry_id
                )
                if (DOMAIN, trip_id) in item.identifiers
            ),
            None,
        )
        event_data = {
                "entry_id": self.coordinator.entry.entry_id,
                "trip_id": trip_id,
                "device_id": device.id if device else None,
                "trip": subentry.title,
                "departure_name": subentry.data.get(CONF_DEPARTURE_NAME),
                "arrival_name": subentry.data.get(CONF_ARRIVAL_NAME),
                "train_num": number,
                "train_units": train_units,
                "scheduled_departure": scheduled.isoformat(),
                "departure": departure.isoformat(),
                "scheduled_arrival": planned_arrival.isoformat()
                if planned_arrival
                else None,
                "arrival": arrival.isoformat() if arrival else None,
                "delay_minutes": max(delays),
                "departure_delay_minutes": delays[0],
                "arrival_delay_minutes": delays[1],
                "cause": disruption_summary(journey)["disruption_cause"],
            }
        if kind is not None:
            self.hass.bus.async_fire(EVENT_ALERT, {**event_data, "type": kind})
        if single_unit_alert:
            self.hass.bus.async_fire(
                EVENT_ALERT, {**event_data, "type": "single_unit"}
            )

        # async_get_device is deprecated, and its replacement is too recent for
                "entry_id": self.coordinator.entry.entry_id,
                "trip_id": trip_id,
                "device_id": device.id if device else None,
                "trip": subentry.title,
                "departure_name": subentry.data.get(CONF_DEPARTURE_NAME),
                "arrival_name": subentry.data.get(CONF_ARRIVAL_NAME),
                "train_num": number,
                "scheduled_departure": scheduled.isoformat(),
                "departure": departure.isoformat(),
                "scheduled_arrival": planned_arrival.isoformat()
                if planned_arrival
                else None,
                "arrival": arrival.isoformat() if arrival else None,
                "delay_minutes": max(delays),
                "departure_delay_minutes": delays[0],
                "arrival_delay_minutes": delays[1],
                "cause": disruption_summary(journey)["disruption_cause"],
            },
        )
