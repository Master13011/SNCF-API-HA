"""Sensors for trains hours."""

from datetime import datetime, timedelta
from typing import Any

from homeassistant.components.sensor import (
    SensorDeviceClass,
    SensorEntity,
    SensorStateClass,
)
from homeassistant.core import CALLBACK_TYPE, HomeAssistant, callback
from homeassistant.helpers.device_registry import DeviceEntryType, DeviceInfo
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.helpers.event import async_track_point_in_time
from homeassistant.helpers.update_coordinator import CoordinatorEntity
from homeassistant.util import dt as dt_util

from . import SncfDataConfigEntry
from .const import (
    ATTRIBUTION,
    CONF_ARRIVAL_NAME,
    CONF_DEPARTURE_NAME,
    CONF_FROM,
    CONF_TO,
    CONF_TRAIN_COUNT,
    DOMAIN,
)
from .coordinator import SncfUpdateCoordinator
from .helpers import (
    disruption_summary,
    format_time,
    get_duration,
    get_train_num,
    get_transport_section,
    is_cancelled,
    journey_delay_minutes,
    parse_datetime,
)

# Data comes from the coordinator: entities never poll on their own.
PARALLEL_UPDATES = 0


async def async_setup_entry(
    _hass: HomeAssistant,
    entry: SncfDataConfigEntry,
    async_add_entities: AddConfigEntryEntitiesCallback,
) -> None:
    """Set up SNCF entities from a config entry.

    Parameters
    ----------
    _hass : HomeAssistant
    entry : SncfDataConfigEntry
    async_add_entities : AddConfigEntryEntitiesCallback

    Returns
    -------
    None
    """
    coordinator: SncfUpdateCoordinator = entry.runtime_data

    # Capteur global "Trajets"
    async_add_entities(
        [SncfJourneySensor(coordinator), SncfQuotaSensor(coordinator)],
    )

    for subentry in entry.subentries.values():
        # Always create the configured number of train sensors, even if the
        # API currently returns fewer journeys (for example at night or right
        # after a restart). Missing journeys are handled at update time.
        display_count = subentry.data.get(CONF_TRAIN_COUNT, 0)

        sensors: list[SensorEntity] = []

        # Capteurs individuels pour chaque train
        for idx in range(display_count):
            sensors.append(
                SncfTrainSensor(
                    coordinator,
                    subentry.subentry_id,
                    idx,
                )
            )

        # Capteur résumé ligne par ligne
        sensors.append(
            SncfAllTrainsLineSensor(
                coordinator,
                subentry.subentry_id,
            )
        )

        sensors.append(
            SncfNextTrainSensor(coordinator, subentry.subentry_id, display_count)
        )

        async_add_entities(
            sensors,
            config_subentry_id=subentry.subentry_id,
        )


# -------------------------------------------------------------------------
# Helpers
# -------------------------------------------------------------------------


class SncfJourneySensor(
    CoordinatorEntity[SncfUpdateCoordinator],
    SensorEntity,
):
    """Main SNCF sensor: number of direct journeys & summary."""

    _attr_has_entity_name = True
    _attr_name = "Trajets"
    _attr_icon = "mdi:train"
    _attr_native_unit_of_measurement = "trajets"

    def __init__(
        self,
        coordinator: SncfUpdateCoordinator,
    ) -> None:
        """Initialize.

        Parameters
        ----------
        coordinator : SncfUpdateCoordinator

        Returns
        -------
        None
        """
        super().__init__(coordinator)

        self._attr_unique_id = f"sncf_trains_{coordinator.entry.entry_id}"

        self._attr_device_info = DeviceInfo(
            identifiers={
                (DOMAIN, coordinator.entry.entry_id),
            },
            name="SNCF",
            manufacturer="Master13011",
            model="API",
            entry_type=DeviceEntryType.SERVICE,
        )

        self._attr_native_value = len(coordinator.data)

        self._attr_extra_state_attributes = {
            "update_interval": coordinator.update_interval_minutes,
            "outside_interval": coordinator.outside_interval_minutes,
        }

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator.

        Returns
        -------
        None
        """
        self._attr_native_value = len(self.coordinator.data)

        self._attr_extra_state_attributes = {
            "update_interval": self.coordinator.update_interval_minutes,
            "outside_interval": self.coordinator.outside_interval_minutes,
        }

        self.async_write_ha_state()


class SncfTrainSensor(
    CoordinatorEntity[SncfUpdateCoordinator],
    SensorEntity,
):
    """Sensor for an individual train."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:train"
    _attr_attribution = ATTRIBUTION
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self,
        coordinator: SncfUpdateCoordinator,
        train_id: str,
        journey_id: int,
    ) -> None:
        """Initialize the sensor.

        Parameters
        ----------
        coordinator : SncfUpdateCoordinator
        train_id : str
        journey_id : int

        Returns
        -------
        None
        """
        super().__init__(coordinator)

        self.tid = train_id
        self.jid = journey_id

        entry = self.coordinator.entry.subentries[train_id]

        dep_name = entry.data[CONF_DEPARTURE_NAME]
        arr_name = entry.data[CONF_ARRIVAL_NAME]

        self.departure = entry.data[CONF_FROM]
        self.arrival = entry.data[CONF_TO]

        self._attr_name = f"Train {journey_id + 1}"

        self._attr_unique_id = f"{entry.subentry_id}_{journey_id}"

        self._attr_device_info = DeviceInfo(
            identifiers={
                (DOMAIN, entry.subentry_id),
            },
            name=f"SNCF {dep_name} → {arr_name}",
            manufacturer="Master13011",
            model="API",
            entry_type=DeviceEntryType.SERVICE,
        )

        self._update_from_journeys()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Handle updated data from the coordinator.

        Returns
        -------
        None
        """
        self._update_from_journeys()
        self.async_write_ha_state()

    def _update_from_journeys(self) -> None:
        """Compute state and attributes from the coordinator data.

        Returns
        -------
        None
        """
        journeys = self.coordinator.data.get(
            self.tid,
            [],
        )

        if self.jid >= len(journeys):
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}
            return

        journey = journeys[self.jid]

        section = get_transport_section(journey)

        self._attr_native_value = parse_datetime(
            section.get(
                "base_departure_date_time",
                "",
            )
        )

        self._attr_extra_state_attributes = self._extra_attributes(journey)

    def _extra_attributes(
        self,
        journey: dict[str, Any],
    ) -> dict[str, Any]:
        """Return extra attributes for a journey.

        Parameters
        ----------
        journey : dict[str | Any]

        Returns
        -------
        dict[str | Any]
        """
        section = get_transport_section(journey)

        delay = journey_delay_minutes(journey)

        display_informations = section.get(
            "display_informations",
            {},
        )

        if not isinstance(display_informations, dict):
            display_informations = {}

        return {
            "departure_time": format_time(
                journey.get(
                    "departure_date_time",
                    "",
                )
            ),
            "arrival_time": format_time(
                journey.get(
                    "arrival_date_time",
                    "",
                )
            ),
            "base_departure_time": format_time(
                section.get(
                    "base_departure_date_time",
                    "",
                )
            ),
            "base_arrival_time": format_time(
                section.get(
                    "base_arrival_date_time",
                    "",
                )
            ),
            "delay_minutes": delay,
            "duration_minutes": get_duration(journey),
            "has_delay": delay > 0,
            "departure_stop_id": self.departure,
            "arrival_stop_id": self.arrival,
            "departure_uic": journey.get("departure_uic"),
            "arrival_uic": journey.get("arrival_uic"),
            "direction": display_informations.get(
                "direction",
                "",
            ),
            "physical_mode": display_informations.get(
                "physical_mode",
                "",
            ),
            "commercial_mode": display_informations.get(
                "commercial_mode",
                "",
            ),
            "train_num": get_train_num(journey),
            "platform": journey.get("platform_track", "N/A"),
            "arrival_platform": journey.get("arrival_platform_track", "N/A"),
            "train_units": journey.get("train_units", "N/A"),
            "train_composition": journey.get("train_composition", "N/A"),
            "train_length": journey.get("train_length", "N/A"),
            "train_family": journey.get("train_family", "N/A"),
            "train_type": journey.get("train_type", "N/A"),
            "train_cars": journey.get("train_cars", "N/A"),
            "train_cars_source": journey.get("train_cars_source", "N/A"),
            "train_brand": journey.get("train_brand"),
            "onboard_services": journey.get("onboard_services", []),
            "train_information": journey.get("train_information", []),
            "intermediate_stops": journey.get("intermediate_stops", []),
            "journey_status": journey.get("status") or None,
            **disruption_summary(journey),
        }


class SncfAllTrainsLineSensor(
    CoordinatorEntity[SncfUpdateCoordinator],
    SensorEntity,
):
    """Sensor that aggregates all trains on a single line per attribute."""

    _attr_has_entity_name = True
    _attr_icon = "mdi:train"
    _attr_attribution = ATTRIBUTION

    def __init__(
        self,
        coordinator: SncfUpdateCoordinator,
        train_id: str,
    ) -> None:
        """Initialize the line sensor.

        Parameters
        ----------
        coordinator : SncfUpdateCoordinator
        train_id : str

        Returns
        -------
        None
        """
        super().__init__(coordinator)

        self.tid = train_id
        subentry = coordinator.entry.subentries[train_id]
        departure_name = subentry.data.get(CONF_DEPARTURE_NAME, "Départ")
        arrival_name = subentry.data.get(CONF_ARRIVAL_NAME, "Arrivée")
        self._attr_name = "Tous les trains (ligne)"

        self._attr_unique_id = f"{train_id}_all_trains_line"

        self._attr_device_info = DeviceInfo(
            identifiers={
                (DOMAIN, train_id),
            },
            name=f"SNCF {departure_name} → {arrival_name}",
            manufacturer="Master13011",
            model="API",
            entry_type=DeviceEntryType.SERVICE,
        )

        self._update_state()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update all trains values on a single line.

        Returns
        -------
        None
        """
        self._update_state()
        self.async_write_ha_state()

    def _update_state(self) -> None:
        """Compute state and attributes from the coordinator data.

        Returns
        -------
        None
        """
        journeys = self.coordinator.data.get(
            self.tid,
            [],
        )

        departure_times = []
        base_departure_times = []
        delays = []

        overall_has_delay = False

        for journey in journeys:
            if not isinstance(journey, dict):
                continue

            section = get_transport_section(journey)

            delay = journey_delay_minutes(journey)

            departure_times.append(
                format_time(
                    journey.get(
                        "departure_date_time",
                        "",
                    )
                )
            )

            base_departure_times.append(
                format_time(
                    section.get(
                        "base_departure_date_time",
                        "",
                    )
                )
            )

            delays.append(str(delay))

            if delay > 0:
                overall_has_delay = True

        self._attr_extra_state_attributes = {
            "departure_time": "; ".join(departure_times),
            "base_departure_time": "; ".join(base_departure_times),
            "delay_minutes": "; ".join(delays),
            "has_delay": overall_has_delay,
        }

        self._attr_native_value = len(journeys)


class SncfQuotaSensor(CoordinatorEntity[SncfUpdateCoordinator], SensorEntity):
    """Requests sent to the SNCF API during the last 24 hours."""

    _attr_has_entity_name = True
    _attr_translation_key = "api_quota"
    _attr_icon = "mdi:counter"
    _attr_native_unit_of_measurement = "requêtes"
    _attr_state_class = SensorStateClass.MEASUREMENT

    def __init__(self, coordinator: SncfUpdateCoordinator) -> None:
        """Initialize the quota sensor on the main device.

        Parameters
        ----------
        coordinator : SncfUpdateCoordinator
        """
        super().__init__(coordinator)
        entry_id = coordinator.entry.entry_id
        self._attr_unique_id = f"{entry_id}_api_quota"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, entry_id)})

    @property
    def available(self) -> bool:
        """Stay available: the counter matters most when updates fail.

        Returns
        -------
        bool
        """
        return True

    @property
    def native_value(self) -> int:
        """Return the number of requests of the last 24 hours.

        Returns
        -------
        int
        """
        return self.coordinator.quota.used

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        """Return the limit and the state of the quota.

        Returns
        -------
        dict[str | Any]
        """
        quota = self.coordinator.quota
        blocked = quota.blocked_until
        return {
            "daily_limit": quota.limit,
            "remaining": quota.remaining,
            "used_percent": round(100 * quota.used / quota.limit, 1),
            "paused": quota.paused,
            "blocked_until": blocked.isoformat() if blocked else None,
        }


class SncfNextTrainSensor(CoordinatorEntity[SncfUpdateCoordinator], SensorEntity):
    """Next train of a trip that has not left yet, among the displayed ones.

    Attribute names differ from those of the train sensors on purpose, so that
    the dashboard card does not list this train twice.
    """

    _attr_has_entity_name = True
    _attr_translation_key = "next_train"
    _attr_icon = "mdi:train-variant"
    _attr_attribution = ATTRIBUTION
    _attr_device_class = SensorDeviceClass.TIMESTAMP

    def __init__(
        self, coordinator: SncfUpdateCoordinator, trip_id: str, train_count: int
    ) -> None:
        """Initialize the next train sensor.

        Parameters
        ----------
        coordinator : SncfUpdateCoordinator
        trip_id : str
        train_count : int
            Number of trains displayed for the trip: the search stops there.
        """
        super().__init__(coordinator)
        self.tid = trip_id
        self._train_count = train_count
        self._unsub_departure: CALLBACK_TYPE | None = None
        self._attr_unique_id = f"{trip_id}_next_train"
        self._attr_device_info = DeviceInfo(identifiers={(DOMAIN, trip_id)})
        self._update_state()

    async def async_added_to_hass(self) -> None:
        """Arm the refresh at the departure of the current train.

        Returns
        -------
        None
        """
        await super().async_added_to_hass()
        self._schedule()

    async def async_will_remove_from_hass(self) -> None:
        """Cancel the pending refresh.

        Returns
        -------
        None
        """
        self._cancel()
        await super().async_will_remove_from_hass()

    @callback
    def _cancel(self) -> None:
        """Cancel the pending refresh, if any.

        Returns
        -------
        None
        """
        if self._unsub_departure:
            self._unsub_departure()
            self._unsub_departure = None

    @callback
    def _schedule(self) -> None:
        """Move to the following train as soon as this one has left.

        Returns
        -------
        None
        """
        self._cancel()
        departure = self._attr_native_value
        if isinstance(departure, datetime):
            self._unsub_departure = async_track_point_in_time(
                self.hass, self._departed, departure + timedelta(seconds=1)
            )

    @callback
    def _departed(self, _now: datetime) -> None:
        """Select the following train between two coordinator refreshes.

        Parameters
        ----------
        _now : datetime

        Returns
        -------
        None
        """
        self._unsub_departure = None
        self._handle_coordinator_update()

    @callback
    def _handle_coordinator_update(self) -> None:
        """Update the state and arm the next refresh.

        Returns
        -------
        None
        """
        self._update_state()
        self._schedule()
        self.async_write_ha_state()

    def _update_state(self) -> None:
        """Select the first train, not cancelled, that has not left.

        Returns
        -------
        None
        """
        now = dt_util.now()
        journeys = self.coordinator.data.get(self.tid, [])[: self._train_count]
        upcoming = [
            (departure, journey)
            for journey in journeys
            if (departure := parse_datetime(journey.get("departure_date_time")))
            and departure >= now
            and not is_cancelled(journey)
        ]
        if not upcoming:
            self._attr_native_value = None
            self._attr_extra_state_attributes = {}
            return
        departure, journey = min(upcoming, key=lambda item: item[0])
        section = get_transport_section(journey)
        delay = journey_delay_minutes(journey)
        self._attr_native_value = departure
        self._attr_extra_state_attributes = {
            "train_num": get_train_num(journey),
            "scheduled_departure": format_time(
                section.get("base_departure_date_time", "")
            ),
            "expected_departure": format_time(journey.get("departure_date_time", "")),
            "expected_arrival": format_time(journey.get("arrival_date_time", "")),
            "delay_minutes": delay,
            "has_delay": delay > 0,
            "platform": journey.get("platform_track", "N/A"),
        }
