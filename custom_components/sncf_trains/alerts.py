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


def next_alert(
    state: dict[str, Any], delay: int, cancelled: bool, threshold: int
) -> str | None:
    """Update the state of one train and return the alert it calls for.

    Parameters
    ----------
    state : dict[str | Any]
        ``delay`` last notified (0 when on time) and ``cancelled`` flag.
    delay : int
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
    notified = state["delay"]
    if state["cancelled"]:
        state["cancelled"] = False
        state["delay"] = delay if delay >= threshold else 0
        return "restored"
    if delay >= threshold:
        if not notified:
            state["delay"] = delay
            return "delay"
        if abs(delay - notified) >= DELAY_CHANGE_STEP:
            state["delay"] = delay
            return "delay_changed"
        return None
    if notified:
        state["delay"] = 0
        return "on_time"
    return None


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
        delay = journey_delay_minutes(journey)
        threshold = self.coordinator.entry.options.get(
            CONF_DELAY_THRESHOLD, DEFAULT_DELAY_THRESHOLD
        )
        kind = next_alert(state, delay, is_cancelled(journey), threshold)
        if kind is None:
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
        self.hass.bus.async_fire(
            EVENT_ALERT,
            {
                "type": kind,
                "entry_id": self.coordinator.entry.entry_id,
                "trip_id": trip_id,
                "device_id": device.id if device else None,
                "trip": subentry.title,
                "departure_name": subentry.data.get(CONF_DEPARTURE_NAME),
                "arrival_name": subentry.data.get(CONF_ARRIVAL_NAME),
                "train_num": number,
                "scheduled_departure": scheduled.isoformat(),
                "departure": departure.isoformat(),
                "delay_minutes": delay,
                "cause": disruption_summary(journey)["disruption_cause"],
            },
        )
