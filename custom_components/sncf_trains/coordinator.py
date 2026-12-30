"""Data Update Coordinator."""

import asyncio
import logging
import time
import unicodedata
from datetime import datetime, timedelta
from typing import Any

from aiohttp import ClientError, ClientTimeout
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed
from homeassistant.helpers.aiohttp_client import async_get_clientsession
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import SncfApiClient
from .const import (
    CONF_API_KEY,
    CONF_ARRIVAL_NAME,
    CONF_DAILY_QUOTA,
    CONF_DEPARTURE_NAME,
    CONF_FROM,
    CONF_OUTSIDE_INTERVAL,
    CONF_TIME_END,
    CONF_TIME_START,
    CONF_TO,
    CONF_UPDATE_INTERVAL,
    DEFAULT_DAILY_QUOTA,
    DEFAULT_OUTSIDE_INTERVAL,
    DEFAULT_UPDATE_INTERVAL,
    MIN_INTERVAL,
)
from .helpers import (
    gc_disruption_info,
    gc_train_information,
    get_stop_uic,
    get_train_num,
    is_cancelled,
    legacy_uic,
    parse_datetime,
    parse_hhmm,
    stop_identifiers,
)
from .quota import ApiQuota, SncfQuotaError
from .rolling_stock import analyser_composition

_LOGGER = logging.getLogger(__name__)

# Après un échec complet du repli (horaires théoriques + résolution des IDs),
# on ne retente pas avant ce délai afin de ne pas consommer le quota de l'API.
FALLBACK_RETRY_SECONDS = 30 * 60


class SncfUpdateCoordinator(DataUpdateCoordinator):
    """Coordonnateur pour récupérer les données des trajets SNCF."""

    def __init__(self, hass: HomeAssistant, entry: ConfigEntry):
        """Initialize the coordinator.

        Parameters
        ----------
        hass : HomeAssistant
        entry : ConfigEntry

        """
        self.entry = entry
        self.api_client: SncfApiClient = None  # type: ignore[assignment]
        # IDs NeTEx may differ from the legacy Navitia IDs. Cache resolved IDs
        # for this coordinator lifetime; persisted station names remain stable.
        self._netex_station_ids: dict[tuple[str, str], tuple[str, str]] = {}
        # subentry_id -> instant (time.monotonic) avant lequel le repli est suspendu
        self._fallback_retry_at: dict[str, float] = {}
        # stop_id -> UIC (ou None) résolu via l'API quand la réponse du trajet
        # n'embarque pas les ``codes`` de l'arrêt (gares frontalières).
        self._uic_cache: dict[str, str | None] = {}
        self._uic_warned: set[str] = set()
        self._circulation_cache: dict[tuple, dict] = {}
        # Trips whose current data carries no real time information.
        self.unreliable_trips: set[str] = set()
        self.quota = ApiQuota(
            hass,
            getattr(entry, "entry_id", "default"),
            entry.options.get(CONF_DAILY_QUOTA, DEFAULT_DAILY_QUOTA),
        )

        # Les anciennes options peuvent contenir 0 ou une valeur négative.
        self.update_interval_minutes = max(
            MIN_INTERVAL,
            entry.options.get(CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL),
        )

        self.outside_interval_minutes = max(
            MIN_INTERVAL,
            entry.options.get(CONF_OUTSIDE_INTERVAL, DEFAULT_OUTSIDE_INTERVAL),
        )

        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name="SNCF Train Journeys",
            update_interval=timedelta(minutes=self.update_interval_minutes),
        )

    async def _async_setup(self) -> None:
        """Paramétrage du coordinateur.

        Returns
        -------
        None

        Raises
        ------
        ConfigEntryAuthFailed
            If '401' in str(err) or '403' in str(err)
        UpdateFailed
            Re-Raised from Exception
        """
        api_key = self.entry.data[CONF_API_KEY]

        try:
            session = async_get_clientsession(self.hass)
            await self.quota.async_load()
            self.api_client = SncfApiClient(session, api_key, quota=self.quota)

        except Exception as err:
            if "401" in str(err) or "403" in str(err):
                raise ConfigEntryAuthFailed("Clé API invalide ou expirée") from err

            _LOGGER.error(
                "Erreur lors de la récupération des trajets SNCF: %s",
                err,
            )
            raise UpdateFailed(err) from err

        await self._async_backfill_station_names()
        await self._async_migrate_station_ids()

    @staticmethod
    def _needs_station_name(name: Any, station_id: str) -> bool:
        """Indique si le nom enregistré est absent ou n'est qu'un identifiant.

        Parameters
        ----------
        name : Any
        station_id : str

        Returns
        -------
        bool
        """
        if not isinstance(name, str) or not name.strip():
            return True
        return name == station_id or name.startswith(
            ("stop_area:", "stop_point:", "admin:")
        )

    async def _async_backfill_station_names(self) -> None:
        """Complète les noms de gares manquants des trajets déjà configurés.

        Les trajets migrés depuis d'anciennes versions peuvent n'avoir que des
        identifiants, ce qui empêche de retrouver les nouveaux IDs NeTEx.
        Tant que les anciens IDs sont reconnus par l'API, on récupère le nom
        et on le sauvegarde dans la sous-entrée. Meilleur effort : toute erreur
        est ignorée et sera retentée au prochain démarrage.

        Returns
        -------
        None

        Raises
        ------
        ConfigEntryAuthFailed
            Re-raising this handled exception
        """
        if self.api_client is None:
            return

        for subentry in self.entry.subentries.values():
            data = dict(subentry.data)
            changes: dict[str, str] = {}
            for id_key, name_key in (
                (CONF_FROM, CONF_DEPARTURE_NAME),
                (CONF_TO, CONF_ARRIVAL_NAME),
            ):
                station_id = data.get(id_key)
                if not isinstance(station_id, str):
                    continue
                if not self._needs_station_name(data.get(name_key), station_id):
                    continue
                try:
                    name = await self.api_client.fetch_station_name(station_id)
                except ConfigEntryAuthFailed:
                    raise
                except Exception as err:  # noqa: BLE001 - meilleur effort
                    _LOGGER.debug(
                        "Nom de gare introuvable pour %s : %s", station_id, err
                    )
                    continue
                if name:
                    changes[name_key] = name

            if changes:
                try:
                    self.hass.config_entries.async_update_subentry(
                        self.entry, subentry, data={**data, **changes}
                    )
                    _LOGGER.info(
                        "Noms de gares enregistrés pour '%s' : %s",
                        subentry.title,
                        changes,
                    )
                except Exception as err:  # noqa: BLE001 - meilleur effort
                    _LOGGER.warning(
                        "Impossible d'enregistrer les noms de gares : %s", err
                    )

    async def _async_migrate_station_ids(self) -> None:
        """Convert station identifiers stored in the former SNCF format.

        The UIC code carried by a former identifier finds the current station.
        Best effort: on failure the old identifier is kept and the next start
        tries again.

        Returns
        -------
        None
        """
        if self.api_client is None:
            return

        for subentry in list(self.entry.subentries.values()):
            changes: dict[str, str] = {}
            for key in (CONF_FROM, CONF_TO):
                station_id = subentry.data.get(key)
                if not legacy_uic(station_id):
                    continue
                try:
                    new_id = await self.api_client.resolve_legacy_station(
                        str(station_id)
                    )
                except SncfQuotaError:
                    return
                if new_id:
                    changes[key] = new_id
            if changes:
                self._save_migrated_stations(subentry, changes)

    def _save_migrated_stations(self, subentry: Any, changes: dict[str, str]) -> None:
        """Store the new identifiers, and the duplicate detection key with them.

        Parameters
        ----------
        subentry : Any
        changes : dict[str | str]

        Returns
        -------
        None
        """
        data = {**subentry.data, **changes}

        def _key(values: Any) -> str:
            return "_".join(
                str(values.get(k))
                for k in (CONF_FROM, CONF_TO, CONF_TIME_START, CONF_TIME_END)
            )

        updates: dict[str, Any] = {"data": data}
        taken = {other.unique_id for other in self.entry.subentries.values()}
        if subentry.unique_id == _key(subentry.data) and _key(data) not in taken:
            updates["unique_id"] = _key(data)
        self.hass.config_entries.async_update_subentry(self.entry, subentry, **updates)
        _LOGGER.info("Gares du trajet '%s' converties : %s", subentry.title, changes)

    def _build_datetime_param(self, time_start, time_end) -> str:
        """Construit le paramètre datetime pour l'API.

        Parameters
        ----------
        time_start
        time_end

        Returns
        -------
        str
        """
        now = dt_util.now()

        h_start, m_start = parse_hhmm(time_start)
        h_end, m_end = parse_hhmm(time_end)

        dt_start = now.replace(
            hour=h_start,
            minute=m_start,
            second=0,
            microsecond=0,
        )

        dt_end = now.replace(
            hour=h_end,
            minute=m_end,
            second=0,
            microsecond=0,
        )

        # Plage qui passe minuit (ex. 22:00 → 02:00).
        if dt_end <= dt_start:
            if now <= dt_end:
                # La plage commencée hier soir est encore en cours.
                dt_start -= timedelta(days=1)
            else:
                dt_end += timedelta(days=1)

        if now > dt_end:
            dt_start += timedelta(days=1)

        return dt_start.strftime("%Y%m%dT%H%M%S")

    def _adjust_update_interval(
        self,
        time_start,
        time_end,
    ) -> timedelta:
        """Ajuste la fréquence selon la plage horaire.

        Parameters
        ----------
        time_start
        time_end

        Returns
        -------
        timedelta | None
        """
        now = dt_util.now()

        h_start, m_start = parse_hhmm(time_start)
        h_end, m_end = parse_hhmm(time_end)

        start = now.replace(
            hour=h_start,
            minute=m_start,
            second=0,
            microsecond=0,
        )

        end = now.replace(
            hour=h_end,
            minute=m_end,
            second=0,
            microsecond=0,
        )

        if end <= start:
            end += timedelta(days=1)

        pre_start = start - timedelta(hours=1)

        if now < pre_start:
            start -= timedelta(days=1)
            end -= timedelta(days=1)
            pre_start -= timedelta(days=1)

        in_fast_mode = pre_start <= now <= end

        interval_minutes = (
            self.update_interval_minutes
            if in_fast_mode
            else self.outside_interval_minutes
        )

        new_interval = timedelta(minutes=interval_minutes)

        if self.update_interval != new_interval:
            _LOGGER.debug(
                "Update interval: %s → %s minutes",
                (
                    None
                    if self.update_interval is None
                    else self.update_interval.total_seconds() / 60
                ),
                interval_minutes,
            )

        return new_interval

    async def _async_stop_uic(self, place: Any) -> str | None:
        """Return the UIC (8 digits) of a section ``from``/``to`` place.

        1. ``codes`` embedded in the journey response (new NeTEx referential);
        2. legacy IDs carrying the UIC;
        3. lookup of the stop through the API (cached).

        Parameters
        ----------
        place : Any

        Returns
        -------
        str | None

        Raises
        ------
        ConfigEntryAuthFailed
            Re-raising this handled exception
        """
        uic = get_stop_uic(place)
        if uic:
            return uic
        if self.api_client is None:
            return None
        for identifier in stop_identifiers(place):
            if not identifier.startswith(("stop_point:", "stop_area:")):
                continue
            if identifier not in self._uic_cache:
                try:
                    self._uic_cache[identifier] = await self.api_client.fetch_stop_uic(
                        identifier
                    )
                except ConfigEntryAuthFailed:
                    raise
                except SncfQuotaError:
                    return None
                except Exception as err:  # noqa: BLE001 - meilleur effort
                    _LOGGER.debug("UIC lookup failed for %s: %s", identifier, err)
                    self._uic_cache[identifier] = None
            if self._uic_cache[identifier]:
                return self._uic_cache[identifier]
        # Une seule alerte par gare, pour pouvoir l'ajouter à la table de repli
        # (_UIC_FALLBACK_BY_NETEX dans helpers.py).
        key = next(iter(stop_identifiers(place)), None)
        if key and key not in self._uic_warned:
            self._uic_warned.add(key)
            _LOGGER.warning(
                "Aucun UIC pour la gare '%s' (id=%s) : quai et composition "
                "indisponibles. UIC connu ? Ajoutez-le dans "
                "_UIC_FALLBACK_BY_NETEX (helpers.py).",
                (place or {}).get("name") if isinstance(place, dict) else None,
                key,
            )
        return None

    @staticmethod
    def _platform_track(value: Any) -> str | None:
        """Normalize a Gares & Connexions platform value.

        The live endpoint may return an object ({"track": "B"}) or a plain string.
        """
        if isinstance(value, dict):
            value = value.get("track") or value.get("name") or value.get("label")
        if isinstance(value, (str, int)):
            track = str(value).strip()
            return track or None
        return None

    @staticmethod
    def _platform_at_station(
        source: Any, station_uic: str, *, allow_direct: bool = True
    ) -> str | None:
        """Return the platform for a station from a timetable or course payload."""
        if not isinstance(source, dict):
            return None

        stops = source.get("JourneyStop")
        if isinstance(stops, list):
            stop = next(
                (
                    item
                    for item in stops
                    if isinstance(item, dict)
                    and str(item.get("uic", "")).zfill(10) == station_uic
                ),
                None,
            )
            if stop:
                platform = SncfUpdateCoordinator._platform_track(stop.get("platform"))
                if platform:
                    return platform

        # Timetable-level platform is the departure platform only. Never use it
        # as an arrival platform when no matching JourneyStop is available.
        if allow_direct:
            return SncfUpdateCoordinator._platform_track(source.get("platform"))
        return None

    @staticmethod
    def _intermediate_stops(
        sources: Any, departure_uic: str | None, arrival_uic: str | None
    ) -> list[dict[str, Any]]:
        """Normalize the intermediate stops exposed by a G&C course."""
        if isinstance(sources, dict):
            sources = [sources]
        if not isinstance(sources, list):
            return []
        stops: list[dict[str, Any]] = []
        seen: set[str] = set()
        arrival_index = next(
            (
                index
                for index, source in enumerate(sources)
                if isinstance(source, dict)
                and source.get("uic")
                and str(source["uic"]).zfill(10) == arrival_uic
            ),
            None,
        )
        for index, source in enumerate(sources):
            if not isinstance(source, dict):
                continue
            raw_uic = source.get("uic")
            uic = str(raw_uic).zfill(10) if raw_uic else None
            if uic and uic in {departure_uic, arrival_uic}:
                continue
            if uic and uic in seen:
                continue
            if uic:
                seen.add(uic)
            name: str | None = None
            for key in (
                "name",
                "stopName",
                "stationName",
                "stopAreaName",
                "stopPointName",
                "label",
            ):
                value = source.get(key)
                if isinstance(value, str) and value.strip():
                    name = value.strip()
                    break
            stop: dict[str, Any] = {}
            if uic:
                stop["uic"] = uic
            if arrival_index is not None:
                stop["before_arrival"] = index < arrival_index
            if name:
                stop["name"] = name.strip()
            for output, keys in (
                (
                    "scheduled_arrival",
                    (
                        "scheduledArrivalTime",
                        "scheduledArrival",
                        "arrivalScheduledTime",
                    ),
                ),
                (
                    "scheduled_departure",
                    (
                        "scheduledDepartureTime",
                        "scheduledDeparture",
                        "departureScheduledTime",
                    ),
                ),
                (
                    "actual_arrival",
                    ("actualArrivalTime", "actualArrival", "arrivalActualTime"),
                ),
                (
                    "actual_departure",
                    ("actualDepartureTime", "actualDeparture", "departureActualTime"),
                ),
            ):
                value = next((source.get(key) for key in keys if source.get(key)), None)
                if value:
                    stop[output] = value
            if not stop.get("scheduled_arrival") and source.get("scheduledTime"):
                stop["scheduled_time"] = source["scheduledTime"]
            if not stop.get("actual_arrival") and source.get("actualTime"):
                stop["actual_time"] = source["actualTime"]
            # Gares & Connexions fournit le temps d'arrêt en secondes.
            # Ne l'exposer que lorsqu'il s'agit d'une valeur numérique valide.
            downtime = source.get("downtime")
            if isinstance(downtime, (int, float, str)):
                try:
                    downtime_seconds = float(downtime)
                except ValueError:
                    downtime_seconds = 0
            else:
                downtime_seconds = 0
            if downtime_seconds > 0 and downtime_seconds.is_integer():
                stop["downtime"] = int(downtime_seconds)
            elif downtime_seconds > 0:
                stop["downtime"] = downtime_seconds
            platform = SncfUpdateCoordinator._platform_track(source.get("platform"))
            if platform:
                stop["platform"] = platform
            if name or uic:
                stops.append(stop)
        return stops

    @staticmethod
    def _train_number(value: Any) -> str:
        """Normalize train numbers without changing their significant digits.

        Parameters
        ----------
        value : Any

        Returns
        -------
        str
        """
        return "".join(str(value or "").split()).lstrip("0") or "0"

    @staticmethod
    def _station_scheduled_time(value: Any) -> datetime | None:
        """Parse schedule values as local wall-clock times at one station.

        Navitia compact values are local station times without a timezone.
        G&C ISO values may be timezone-aware; convert those to Home Assistant's
        local timezone before comparing their wall-clock time with Navitia.
        """
        if not isinstance(value, str) or not value:
            return None
        try:
            if len(value) == 15 and value[8] == "T":
                return datetime.strptime(value, "%Y%m%dT%H%M%S")
            # Every timezone-aware ISO value represents an absolute instant.
            # Convert it to Home Assistant's local timezone before comparing
            # it with Navitia's naive local station timetable values. This
            # applies to +00:00, +01:00, Z, and any other explicit offset.
            parsed = datetime.fromisoformat(value)
            return (
                dt_util.as_local(parsed).replace(tzinfo=None)
                if parsed.tzinfo
                else parsed
            )
        except ValueError:
            return None

    @staticmethod
    def _matching_departure(journey: dict, item: dict, station_uic: str) -> bool:
        """Match a train at the selected boarding station and on the same day.

        Parameters
        ----------
        journey : dict
        item : dict
        station_uic : str

        Returns
        -------
        bool
        """
        sections = journey.get("sections") or []
        section = next(
            (
                s
                for s in sections
                if isinstance(s, dict) and s.get("type") == "public_transport"
            ),
            {},
        )
        scheduled = section.get("base_departure_date_time") or journey.get(
            "departure_date_time"
        )
        stop = next(
            (
                s
                for s in (item.get("JourneyStop") or [])
                if isinstance(s, dict)
                and str(s.get("uic", "")).zfill(10) == station_uic
            ),
            None,
        )
        # JourneyStop.scheduledTime is the arrival time at this station,
        # whereas the timetable item (and Navitia section) describe departure.
        # Add the station dwell time to compare like with like. If no matching
        # JourneyStop is available, the timetable scheduledTime is already the
        # departure time and must be used unchanged.
        gc_time = (stop or {}).get("scheduledTime")
        if stop and gc_time:
            gc_dt = SncfUpdateCoordinator._station_scheduled_time(gc_time)
            if gc_dt is not None:
                try:
                    downtime = float(stop.get("downtime") or 0)
                except (TypeError, ValueError):
                    downtime = 0
                gc_dt += timedelta(seconds=downtime)
        else:
            gc_dt = SncfUpdateCoordinator._station_scheduled_time(
                item.get("scheduledTime")
            )

        nav_time = SncfUpdateCoordinator._station_scheduled_time(scheduled)
        if nav_time is None or gc_dt is None:
            return False
        return abs((nav_time - gc_dt).total_seconds()) <= 20 * 60

    @staticmethod
    def _matching_arrival(journey: dict, item: dict, arrival_uic: str) -> bool:
        """Match a Gares & Connexions arrival to the journey destination.

        Train number, destination UIC, direction and scheduled arrival time are
        all checked so that another run of the same train is never selected.
        """
        if not isinstance(item, dict):
            return False
        if str(item.get("uic", "")).zfill(10) != arrival_uic:
            return False
        direction = item.get("direction")
        if direction and str(direction).casefold() != "arrival":
            return False
        number = get_train_num(journey)
        if not number or SncfUpdateCoordinator._train_number(
            item.get("trainNumber")
        ) != SncfUpdateCoordinator._train_number(number):
            return False

        section = next(
            (
                part
                for part in (journey.get("sections") or [])
                if isinstance(part, dict) and part.get("type") == "public_transport"
            ),
            {},
        )
        scheduled = section.get("base_arrival_date_time") or journey.get(
            "arrival_date_time"
        )
        nav_time = SncfUpdateCoordinator._station_scheduled_time(scheduled)
        gc_dt = SncfUpdateCoordinator._station_scheduled_time(item.get("scheduledTime"))
        if nav_time is None or gc_dt is None:
            return False
        return abs((nav_time - gc_dt).total_seconds()) <= 20 * 60

    def _circulation_key(self, journey: dict, station_uic: str) -> tuple | None:
        """Build the key used to look up live train circulation data.

        Parameters
        ----------
        journey : dict
        station_uic : str

        Returns
        -------
        tuple | None
        """
        section = next(
            (
                s
                for s in journey.get("sections", [])
                if isinstance(s, dict) and s.get("type") == "public_transport"
            ),
            {},
        )
        scheduled = parse_datetime(section.get("base_departure_date_time"))
        number = get_train_num(journey)
        arrival = journey.get("arrival_uic") or get_stop_uic(section.get("to"))
        if not (scheduled and number and arrival):
            return None
        return (
            self._train_number(number),
            station_uic,
            str(arrival).zfill(10),
            scheduled.isoformat(),
        )

    @staticmethod
    def _cancelled(journey: dict) -> bool:
        """Return whether the journey is cancelled.

        Parameters
        ----------
        journey : dict

        Returns
        -------
        bool
        """
        return is_cancelled(journey)

    @staticmethod
    def _gc_live_status(*sources: Any) -> dict[str, Any]:
        """Lit retard / suppression dans les données Gares & Connexions.

        Navitia ne fournit pas toujours le temps réel (data_freshness =
        base_schedule) alors que G&C expose ``informationStatus`` (trainStatus,
        delay) et ``actualTime``. Retourne ``{"delay", "status", "cancelled"}``
        à partir de la première source exploitable.

        Parameters
        ----------
        sources : Any

        Returns
        -------
        dict[str | Any]
        """
        for source in sources:
            if not isinstance(source, dict):
                continue
            info = source.get("informationStatus")
            info = info if isinstance(info, dict) else {}
            traffic = source.get("traffic")
            traffic = traffic if isinstance(traffic, dict) else {}

            status = info.get("trainStatus") or traffic.get("eventStatus")
            texts = [
                info.get("trainStatus"),
                traffic.get("eventStatus"),
                source.get("statusModification"),
            ]
            normalized = "".join(
                char
                for char in unicodedata.normalize(
                    "NFKD", " ".join(str(x) for x in texts if x)
                ).upper()
                if not unicodedata.combining(char)
            )
            cancelled = any(
                marker in normalized
                for marker in ("SUPPR", "ANNUL", "CANCEL", "NO_SERVICE")
            )

            delay = None
            raw_delay = info.get("delay")
            if isinstance(raw_delay, (int, float)) and not isinstance(raw_delay, bool):
                delay = int(raw_delay)
            elif isinstance(raw_delay, str) and raw_delay.strip().lstrip("-").isdigit():
                delay = int(raw_delay.strip())
            if delay is None:
                try:
                    actual = datetime.fromisoformat(str(source.get("actualTime")))
                    scheduled = datetime.fromisoformat(str(source.get("scheduledTime")))
                    delay = round((actual - scheduled).total_seconds() / 60)
                except (TypeError, ValueError):
                    delay = None

            if delay is None and not status and not cancelled:
                continue
            return {"delay": delay, "status": status, "cancelled": cancelled}
        return {"delay": None, "status": None, "cancelled": False}

    def _record_gc_live_status(self, journey: dict, *sources: Any) -> None:
        """Record live delay or cancellation status on a journey.

        Parameters
        ----------
        journey : dict
        sources : Any

        Returns
        -------
        None
        """
        live = self._gc_live_status(*sources)
        _LOGGER.debug("G&C live status for train %s: %s", get_train_num(journey), live)
        if live["status"]:
            journey["gc_status"] = live["status"]
        if live["cancelled"]:
            journey["status"] = "NO_SERVICE"
        elif live["delay"] is not None:
            journey["gc_delay_minutes"] = live["delay"]

    @staticmethod
    def _apply_gc_delay(journey: dict) -> None:
        """Décale départ/arrivée du retard G&C quand Navitia n'a que le théorique.

        Parameters
        ----------
        journey : dict

        Returns
        -------
        None
        """
        delay = journey.get("gc_delay_minutes")
        if not isinstance(delay, int) or delay <= 0 or journey.get("_gc_delay_applied"):
            return
        section = next(
            (
                s
                for s in journey.get("sections") or []
                if isinstance(s, dict) and s.get("type") == "public_transport"
            ),
            {},
        )
        departure = parse_datetime(journey.get("departure_date_time"))
        base_departure = parse_datetime(section.get("base_departure_date_time"))
        if departure and base_departure and departure != base_departure:
            return  # Navitia fournit déjà un horaire temps réel
        arrival = parse_datetime(journey.get("arrival_date_time"))
        shift = timedelta(minutes=delay)
        fmt = "%Y%m%dT%H%M%S"
        if departure:
            journey["departure_date_time"] = (departure + shift).strftime(fmt)
        if arrival:
            journey["arrival_date_time"] = (arrival + shift).strftime(fmt)
        journey["_gc_delay_applied"] = True

    async def _enrich_journeys(self, journeys: list[dict], station_uic: str) -> None:
        """Refresh live enrichment and retain last known data for each trip.

        Parameters
        ----------
        journeys : list[dict]
        station_uic : str

        Returns
        -------
        None
        """
        now = dt_util.now()
        active = []

        for journey in journeys:
            key = self._circulation_key(journey, station_uic)
            arrival = parse_datetime(journey.get("arrival_date_time"))

            if self._cancelled(journey):
                if key is not None:
                    self._circulation_cache.pop(key, None)
                continue

            if arrival:
                known_delay = (
                    (self._circulation_cache.get(key) or {})
                    .get("fields", {})
                    .get("gc_delay_minutes")
                    if key is not None
                    else None
                )
                if isinstance(known_delay, int) and known_delay > 0:
                    arrival += timedelta(minutes=known_delay)

            if key is not None and arrival:
                cached = self._circulation_cache.get(key)

                if cached and cached["expires"] <= now:
                    self._circulation_cache.pop(key, None)

                if arrival > now:
                    self._circulation_cache.setdefault(key, {"fields": {}})[
                        "expires"
                    ] = arrival + timedelta(hours=1)

            if not arrival or arrival > now:
                active.append(journey)

        try:
            if active:
                await self._fetch_enrichment(active, station_uic)
        finally:
            for journey in journeys:
                key = self._circulation_key(journey, station_uic)
                cached = self._circulation_cache.get(key) if key is not None else None

                if self._cancelled(journey):
                    if key is not None:
                        self._circulation_cache.pop(key, None)
                    continue

                if not cached:
                    continue

                fields = cached["fields"]

                # Composition is a coherent snapshot: never mix two formations.
                if journey.get("train_composition"):
                    for field in (
                        "train_composition",
                        "train_units",
                        "train_family",
                        "train_type",
                        "train_cars",
                        "train_cars_source",
                    ):
                        fields[field] = journey.get(field)
                else:
                    journey.update(
                        {
                            k: v
                            for k, v in fields.items()
                            if k.startswith("train_") and k != "train_length"
                        }
                    )

                for field in (
                    "platform_track",
                    "arrival_platform_track",
                    "train_length",
                    "gc_delay_minutes",
                    "gc_status",
                    "gc_cause",
                    "gc_message",
                    "onboard_services",
                    "train_information",
                    "train_brand",
                    "intermediate_stops",
                ):
                    if journey.get(field) not in (None, "", "N/A") and (
                        not isinstance(journey.get(field), list) or journey[field]
                    ):
                        fields[field] = journey[field]
                    elif field in fields:
                        journey[field] = fields[field]

            for journey in journeys:
                if not self._cancelled(journey):
                    self._apply_gc_delay(journey)

    async def _fetch_enrichment(self, journeys: list[dict], station_uic: str) -> None:
        """Fetch boarding platforms and, where available, train compositions.

        Parameters
        ----------
        journeys : list[dict]
        station_uic : str

        Returns
        -------
        None
        """
        session = async_get_clientsession(self.hass)
        url = (
            "https://www.garesetconnexions.sncf/schedule-table/"
            f"Departures/{station_uic}"
        )
        timetable = []
        try:
            async with session.get(url, timeout=ClientTimeout(total=8)) as response:
                if response.status == 200:
                    timetable = await response.json(content_type=None)
                elif response.status == 403:
                    _LOGGER.warning(
                        "G&C timetable blocked (HTTP 403) for station %s; "
                        "platform enrichment is unavailable from this request.",
                        station_uic,
                    )
                else:
                    _LOGGER.debug("G&C timetable HTTP %s", response.status)
        except (TimeoutError, ClientError, ValueError) as err:
            _LOGGER.debug("G&C timetable unavailable: %s", err)
        if not isinstance(timetable, list):
            timetable = []
        _LOGGER.debug("G&C station %s: %d departures", station_uic, len(timetable))

        # A train may pass this station after starting at an earlier station.
        by_number: dict[str, list[dict]] = {}
        for item in timetable:
            if isinstance(item, dict):
                by_number.setdefault(
                    self._train_number(item.get("trainNumber")), []
                ).append(item)

        # Reuse course and destination-arrival results within this refresh.
        details_cache: dict[tuple[str, str], dict | None] = {}
        arrivals_cache: dict[str, list[dict]] = {}
        for journey in journeys:
            number = self._train_number(get_train_num(journey))
            candidates = list(by_number.get(number, []))
            cache_key = self._circulation_key(journey, station_uic)
            cached = (
                self._circulation_cache.get(cache_key)
                if cache_key is not None
                else None
            )
            if cached and cached.get("circulation_id"):
                saved_id = cached["circulation_id"]
                if not any(
                    item.get("circulationId") == saved_id for item in candidates
                ):
                    candidates.append({"circulationId": saved_id})
            if not candidates:
                _LOGGER.debug(
                    "G&C no departure match for train %s at station %s",
                    number,
                    station_uic,
                )

            # Timetable items may omit JourneyStop; fetch details before matching.
            for item in candidates:
                circulation_id = item.get("circulationId")
                if not isinstance(circulation_id, str) or not circulation_id:
                    if not self._matching_departure(journey, item, station_uic):
                        _LOGGER.debug(
                            "G&C timetable candidate mismatch for train %s "
                            "at station %s (scheduledTime=%s)",
                            number,
                            station_uic,
                            item.get("scheduledTime"),
                        )
                        continue
                    self._record_gc_live_status(journey, item)
                    platform = self._platform_track(item.get("platform"))
                    if platform:
                        journey["platform_track"] = platform

                    # Sans circulationId, aucun appel au détail n'est possible.
                    # Le timetable peut néanmoins contenir les arrêts et la
                    # voie de destination dans JourneyStop.
                    section = next(
                        (
                            part
                            for part in (journey.get("sections") or [])
                            if isinstance(part, dict)
                            and part.get("type") == "public_transport"
                        ),
                        None,
                    )
                    arrival_uic = get_stop_uic((section or {}).get("to"))
                    arrival_uic = str(arrival_uic).zfill(10) if arrival_uic else None
                    intermediate_stops = self._intermediate_stops(
                        item.get("JourneyStop"), str(station_uic).zfill(10), arrival_uic
                    )
                    if intermediate_stops:
                        journey["intermediate_stops"] = intermediate_stops
                    if arrival_uic:
                        arrival_track = self._platform_at_station(
                            item, arrival_uic, allow_direct=False
                        )
                        if arrival_track:
                            journey["arrival_platform_track"] = arrival_track
                    _LOGGER.debug(
                        "G&C platform lookup train %s (no circulationId): "
                        "departure_uic=%s departure_platform=%s "
                        "arrival_uic=%s arrival_platform=%s JourneyStop=%s",
                        number,
                        station_uic,
                        journey.get("platform_track"),
                        arrival_uic,
                        journey.get("arrival_platform_track"),
                        [
                            {
                                "uic": stop.get("uic"),
                                "platform": stop.get("platform"),
                            }
                            for stop in (item.get("JourneyStop") or [])
                            if isinstance(stop, dict)
                        ],
                    )
                    break
                key = (station_uic, circulation_id)
                if key not in details_cache:
                    course_url = (
                        "https://live-portal-back.azurewebsites.net/api/course/"
                        f"{station_uic.lstrip('0')}/{circulation_id}"
                    )
                    try:
                        async with session.get(
                            course_url,
                            params={"isDeparture": "true"},
                            headers={
                                "x-environment": "PROD",
                                "Origin": "https://green-pebble-049918603.7.azurestaticapps.net",
                            },
                            timeout=ClientTimeout(total=8),
                        ) as response:
                            if response.status == 200:
                                payload = await response.json(content_type=None)
                                details_cache[key] = (
                                    payload[0]
                                    if isinstance(payload, list)
                                    and payload
                                    and isinstance(payload[0], dict)
                                    else None
                                )
                            else:
                                details_cache[key] = None
                    except (TimeoutError, ClientError, ValueError) as err:
                        _LOGGER.debug("G&C course unavailable: %s", err)
                        details_cache[key] = None

                detail = details_cache[key]
                match_source = detail if detail else item
                # Diagnostic : données brutes G&C (retard / suppression), tronquées.
                _LOGGER.debug(
                    "G&C raw timetable item for train %s: %.3000s", number, item
                )
                _LOGGER.debug(
                    "G&C raw course detail for train %s: %.6000s", number, detail
                )
                if not self._matching_departure(journey, match_source, station_uic):
                    _LOGGER.debug(
                        "G&C time mismatch for train %s at station %s",
                        number,
                        station_uic,
                    )
                    continue

                if cached is not None:
                    cached["circulation_id"] = circulation_id
                stop = next(
                    (
                        s
                        for s in (match_source.get("JourneyStop") or [])
                        if isinstance(s, dict)
                        and str(s.get("uic", "")).zfill(10) == station_uic
                    ),
                    None,
                )
                # The course detail is not always complete: keep the timetable
                # platform as a fallback when the matching stop has no platform.
                platform = self._platform_at_station(
                    match_source, station_uic
                ) or self._platform_at_station(item, station_uic)
                if platform:
                    journey["platform_track"] = platform
                self._record_gc_live_status(journey, item, stop, match_source)
                if detail and cached is not None:
                    # A fresh answer replaces the cached cause, even when empty.
                    cached["fields"].pop("gc_cause", None)
                    cached["fields"].pop("gc_message", None)
                cause, message = gc_disruption_info(detail, stop, item)
                if message:
                    journey["gc_cause"] = cause
                    journey["gc_message"] = message

                # La voie d'arrivée doit aussi être recherchée lorsque le détail
                # de circulation est indisponible : le timetable peut déjà
                # contenir le JourneyStop de la destination du trajet.
                arrival_uic = journey.get("arrival_uic")
                if not arrival_uic:
                    section = next(
                        (
                            part
                            for part in (journey.get("sections") or [])
                            if isinstance(part, dict)
                            and part.get("type") == "public_transport"
                        ),
                        None,
                    )
                    arrival_uic = get_stop_uic((section or {}).get("to"))
                arrival_uic = str(arrival_uic).zfill(10) if arrival_uic else None
                if arrival_uic:
                    arrival_track = self._platform_at_station(
                        match_source, arrival_uic, allow_direct=False
                    ) or self._platform_at_station(
                        item, arrival_uic, allow_direct=False
                    )
                    if arrival_track:
                        journey["arrival_platform_track"] = arrival_track
                _LOGGER.debug(
                    "G&C platform lookup train %s (circulationId=%s): "
                    "departure_uic=%s departure_platform=%s "
                    "arrival_uic=%s arrival_platform=%s "
                    "detail_stops=%s timetable_stops=%s",
                    number,
                    circulation_id,
                    station_uic,
                    journey.get("platform_track"),
                    arrival_uic,
                    journey.get("arrival_platform_track"),
                    [
                        {
                            "uic": stop.get("uic"),
                            "platform": stop.get("platform"),
                        }
                        for stop in (match_source.get("JourneyStop") or [])
                        if isinstance(stop, dict)
                    ],
                    [
                        {
                            "uic": stop.get("uic"),
                            "platform": stop.get("platform"),
                        }
                        for stop in (item.get("JourneyStop") or [])
                        if isinstance(stop, dict)
                    ],
                )

                stops_source = (
                    match_source.get("JourneyStop")
                    if isinstance(match_source, dict)
                    else None
                ) or item.get("JourneyStop")
                intermediate_stops = self._intermediate_stops(
                    stops_source, str(station_uic).zfill(10), arrival_uic
                )
                if intermediate_stops:
                    journey["intermediate_stops"] = intermediate_stops

                if detail:
                    # Informations complémentaires fournies par le détail G&C.
                    services = detail.get("listServicesABord")
                    if isinstance(services, list):
                        journey["onboard_services"] = [
                            {
                                key: value
                                for key, value in service.items()
                                if key in ("libelle", "url", "uic")
                                and value not in (None, "")
                            }
                            for service in services
                            if isinstance(service, dict) and service.get("libelle")
                        ]

                    information = detail.get("shortTermInformations")
                    if isinstance(information, list):
                        journey["train_information"] = gc_train_information(information)

                    if detail.get("brand"):
                        journey["train_brand"] = detail["brand"]

                    composition = detail.get("composition") or {}
                    elements = (
                        composition.get("element")
                        if isinstance(composition, dict)
                        else None
                    )
                    if isinstance(elements, list):
                        journey.update(analyser_composition(elements))

                    journey["train_length"] = detail.get("trainLength")
                break

            # La voie d'arrivée est publiée par le tableau des arrivées de la
            # gare de destination. L'UIC vient du trajet : aucune gare n'est
            # codée en dur et le résultat est réutilisé pour les trajets voisins.
            if not journey.get("arrival_platform_track"):
                section = next(
                    (
                        part
                        for part in (journey.get("sections") or [])
                        if isinstance(part, dict)
                        and part.get("type") == "public_transport"
                    ),
                    None,
                )
                arrival_uic = journey.get("arrival_uic") or await self._async_stop_uic(
                    (section or {}).get("to")
                )
                arrival_uic = str(arrival_uic).zfill(10) if arrival_uic else None
                if arrival_uic:
                    if arrival_uic not in arrivals_cache:
                        arrivals_url = (
                            "https://www.garesetconnexions.sncf/schedule-table/"
                            f"Arrivals/{arrival_uic}"
                        )
                        try:
                            async with session.get(
                                arrivals_url, timeout=ClientTimeout(total=8)
                            ) as response:
                                if response.status == 200:
                                    payload = await response.json(content_type=None)
                                    arrivals_cache[arrival_uic] = (
                                        payload if isinstance(payload, list) else []
                                    )
                                else:
                                    _LOGGER.debug(
                                        "G&C arrivals HTTP %s for station %s",
                                        response.status,
                                        arrival_uic,
                                    )
                                    arrivals_cache[arrival_uic] = []
                        except (TimeoutError, ClientError, ValueError) as err:
                            _LOGGER.debug(
                                "G&C arrivals unavailable for station %s: %s",
                                arrival_uic,
                                err,
                            )
                            arrivals_cache[arrival_uic] = []

                    matching_arrivals = [
                        item
                        for item in arrivals_cache[arrival_uic]
                        if self._matching_arrival(journey, item, arrival_uic)
                    ]
                    for arrival_item in matching_arrivals:
                        platform_data = arrival_item.get("platform")
                        if not isinstance(platform_data, dict):
                            continue
                        track = self._platform_track(platform_data)
                        if track and platform_data.get("isTrackactive") is True:
                            journey["arrival_platform_track"] = track
                            _LOGGER.debug(
                                "G&C arrival platform from destination timetable: "
                                "train=%s station=%s scheduled=%s track=%s",
                                number,
                                arrival_uic,
                                arrival_item.get("scheduledTime"),
                                track,
                            )
                            break

    @staticmethod
    def _normalize_station_name(value: Any) -> str:
        """Normalize station labels for matching API place search results.

        Parameters
        ----------
        value : Any

        Returns
        -------
        str
        """
        text = unicodedata.normalize("NFKD", str(value or ""))
        return " ".join(
            "".join(char for char in text if not unicodedata.combining(char))
            .casefold()
            .replace("-", " ")
            .split()
        )

    async def _resolve_station_ids(
        self, departure_name: str, arrival_name: str
    ) -> tuple[str, str] | None:
        """Resolve saved station names to the current SNCF repository IDs.

        Parameters
        ----------
        departure_name : str
        arrival_name : str

        Returns
        -------
        tuple[str | str] | None
        """
        cache_key = (departure_name, arrival_name)
        if cache_key in self._netex_station_ids:
            return self._netex_station_ids[cache_key]

        resolved: list[str] = []
        for station_name in cache_key:
            places = await self.api_client.search_stations(station_name)
            if not places:
                _LOGGER.warning(
                    "Impossible de résoudre la gare SNCF '%s' avec le nouveau référentiel",
                    station_name,
                )
                return None

            wanted = self._normalize_station_name(station_name)
            candidates = [
                place
                for place in places
                if isinstance(place, dict)
                and isinstance(place.get("id"), str)
                and place["id"].startswith(("stop_area:", "stop_point:"))
            ]
            exact = next(
                (
                    place
                    for place in candidates
                    if self._normalize_station_name(place.get("name")) == wanted
                ),
                None,
            )
            # The search endpoint can return a station label with a suffix
            # (e.g. "Paris (toutes gares)"). Never silently select an
            # unrelated result: require an exact normalized name match.
            if exact is None:
                _LOGGER.warning(
                    "Aucun résultat exact pour la gare '%s' dans le nouveau référentiel",
                    station_name,
                )
                return None
            resolved.append(exact["id"])

        result = (resolved[0], resolved[1])
        self._netex_station_ids[cache_key] = result
        return result

    def _fallback_allowed(self, subentry_id: str) -> bool:
        """Indique si le repli (horaires théoriques / nouveaux IDs) est permis.

        Parameters
        ----------
        subentry_id : str

        Returns
        -------
        bool
        """
        return time.monotonic() >= self._fallback_retry_at.get(subentry_id, 0.0)

    async def _async_fallback_journeys(
        self, entry: Any, departure: str, arrival: str, datetime_str: str
    ) -> tuple[list | None, tuple[str, str] | None]:
        """Retry with base schedules and resolve updated station IDs.

        Return journeys and updated IDs, if the journeys used IDs different
        from the ones currently stored.

        Parameters
        ----------
        entry : Any
        departure : str
        arrival : str
        datetime_str : str

        Returns
        -------
        tuple[list | None | tuple[str | str] | None]
        """
        journeys = None
        try:
            journeys = await self.api_client.fetch_journeys(
                departure,
                arrival,
                datetime_str,
                count=10,
                data_freshness="base_schedule",
            )
        except (TimeoutError, ClientError, RuntimeError) as err:
            _LOGGER.warning("Horaires théoriques indisponibles : %s", err)
        if journeys:
            return journeys, None

        departure_name = entry.data.get(CONF_DEPARTURE_NAME)
        arrival_name = entry.data.get(CONF_ARRIVAL_NAME)
        if not (departure_name and arrival_name):
            return journeys, None
        if self._needs_station_name(
            departure_name, departure
        ) or self._needs_station_name(arrival_name, arrival):
            _LOGGER.warning(
                "Trajet '%s' : noms de gares absents, impossible de retrouver "
                "les nouveaux identifiants. Recréez le trajet.",
                entry.title,
            )
            return journeys, None

        try:
            new_ids = await self._resolve_station_ids(departure_name, arrival_name)
        except SncfQuotaError:
            return journeys, None
        if not new_ids or new_ids == (departure, arrival):
            return journeys, None

        _LOGGER.info("Nouveaux identifiants SNCF pour '%s' : %s", entry.title, new_ids)
        try:
            journeys = await self.api_client.fetch_journeys(
                new_ids[0], new_ids[1], datetime_str, count=10
            )
            if not journeys:
                journeys = await self.api_client.fetch_journeys(
                    new_ids[0],
                    new_ids[1],
                    datetime_str,
                    count=10,
                    data_freshness="base_schedule",
                )
        except (TimeoutError, ClientError, RuntimeError) as err:
            _LOGGER.warning("Échec avec les nouveaux identifiants SNCF : %s", err)
            return None, None
        return journeys, new_ids if journeys else None

    def _persist_station_ids(self, subentry: Any, new_ids: tuple[str, str]) -> None:
        """Enregistre les nouveaux IDs dans la sous-entrée (meilleur effort).

        Parameters
        ----------
        subentry : Any
        new_ids : tuple[str | str]

        Returns
        -------
        None
        """
        try:
            self.hass.config_entries.async_update_subentry(
                self.entry,
                subentry,
                data={**subentry.data, CONF_FROM: new_ids[0], CONF_TO: new_ids[1]},
            )
            _LOGGER.info("Identifiants SNCF mis à jour pour '%s'", subentry.title)
        except Exception as err:  # noqa: BLE001 - ne doit pas casser la mise à jour
            _LOGGER.warning(
                "Impossible d'enregistrer les nouveaux identifiants : %s", err
            )

    async def _async_update_data(self) -> dict[str, Any]:
        """Récupère les données de l'API SNCF.

        Returns
        -------
        dict[str | Any]
        """
        now = dt_util.now()
        self._circulation_cache = {
            key: value
            for key, value in self._circulation_cache.items()
            if value["expires"] > now
        }

        self.unreliable_trips = set()

        if self.quota.paused:
            # Keep the last timetables rather than emptying the entities.
            if self.data:
                self.unreliable_trips = set(self.data)
                _LOGGER.debug("Quota API SNCF épuisé, données précédentes gardées")
                return self.data
            raise UpdateFailed("Quota API SNCF épuisé")

        if not self.entry.subentries:
            _LOGGER.warning("Pas de subentries configurés")
            return {}

        update_intervals = []
        trains = {}
        pending_id_updates: list[tuple[Any, tuple[str, str]]] = []
        received_response = False

        max_retries = 3
        retry_delay = 2

        for subentry_id, entry in self.entry.subentries.items():
            _LOGGER.debug(
                "Traitement du trajet : %s",
                entry.title,
            )

            departure = entry.data[CONF_FROM]
            arrival = entry.data[CONF_TO]
            time_start = entry.data[CONF_TIME_START]
            time_end = entry.data[CONF_TIME_END]

            update_intervals.append(
                self._adjust_update_interval(
                    time_start,
                    time_end,
                )
            )

            datetime_str = self._build_datetime_param(
                time_start,
                time_end,
            )

            journeys = None

            # ---------------------------------------------------------
            # Appel API avec retry
            # ---------------------------------------------------------
            for attempt in range(1, max_retries + 1):
                try:
                    journeys = await self.api_client.fetch_journeys(
                        departure,
                        arrival,
                        datetime_str,
                        count=10,
                    )

                    if journeys is not None:
                        break

                except SncfQuotaError as err:
                    _LOGGER.warning("%s", err)
                    break

                except (TimeoutError, ClientError, RuntimeError) as err:
                    _LOGGER.warning(
                        "Erreur réseau lors de la récupération des trajets "
                        "(tentative %d/%d) : %s",
                        attempt,
                        max_retries,
                        err,
                    )

                if attempt < max_retries:
                    await asyncio.sleep(retry_delay)

            # ---------------------------------------------------------
            # Compatibilité avec le nouveau référentiel SNCF (NeTEx/SIRI,
            # 24/11/2026) : si rien n'est reçu, on demande les horaires
            # théoriques, puis on tente de retrouver les nouveaux IDs à partir
            # des noms de gares. Un échec complet suspend le repli pendant
            # FALLBACK_RETRY_SECONDS pour économiser le quota.
            # ---------------------------------------------------------
            if (
                not journeys
                and not self.quota.paused
                and self._fallback_allowed(subentry_id)
            ):
                fallback, new_ids = await self._async_fallback_journeys(
                    entry, departure, arrival, datetime_str
                )
                # Un repli en échec n'efface pas une réponse temps réel vide.
                if fallback is not None:
                    journeys = fallback
                if journeys:
                    _LOGGER.warning(
                        "Trajet '%s' : aucune réponse temps réel, horaires "
                        "THÉORIQUES utilisés (retards et suppressions non "
                        "visibles)",
                        entry.title,
                    )
                    self._fallback_retry_at.pop(subentry_id, None)
                    self.unreliable_trips.add(subentry_id)
                    if new_ids:
                        pending_id_updates.append((entry, new_ids))
                else:
                    self._fallback_retry_at[subentry_id] = (
                        time.monotonic() + FALLBACK_RETRY_SECONDS
                    )

            # ---------------------------------------------------------
            # Vérification de la réponse API
            # ---------------------------------------------------------
            previous = (self.data or {}).get(subentry_id)
            if journeys is None and self.quota.paused and previous is not None:
                trains[subentry_id] = previous
                self.unreliable_trips.add(subentry_id)
                continue

            if journeys is None or not isinstance(journeys, list):
                _LOGGER.error(
                    "Aucune donnée reçue de l'API SNCF pour le trajet '%s'",
                    entry.title,
                )
                if previous is not None:
                    trains[subentry_id] = previous
                    self.unreliable_trips.add(subentry_id)
                continue

            received_response = True
            _LOGGER.debug(
                "Trajet '%s' : %d journey(s) reçu(s) depuis l'API "
                "(datetime demandé=%s)",
                entry.title,
                len(journeys),
                datetime_str,
            )
            for received in journeys:
                if not isinstance(received, dict):
                    continue
                received_section = next(
                    (
                        s
                        for s in received.get("sections") or []
                        if isinstance(s, dict) and s.get("type") == "public_transport"
                    ),
                    {},
                )
                _LOGGER.debug(
                    "Train %s : départ=%s (base=%s) data_freshness=%s statut=%s",
                    get_train_num(received),
                    received.get("departure_date_time"),
                    received_section.get("base_departure_date_time"),
                    received_section.get("data_freshness"),
                    received.get("status") or "-",
                )

            # ---------------------------------------------------------
            # Filtrage des trajets
            #
            # On ne teste plus le nombre de sections.
            #
            # Un trajet direct peut maintenant être représenté par :
            #
            #   crow_fly
            #   public_transport
            #   crow_fly
            #
            # tout en ayant nb_transfers = 0.
            #
            # nb_transfers est donc le critère approprié pour
            # éliminer les trajets avec correspondance.
            # ---------------------------------------------------------
            filtered_journeys = []

            for journey in journeys:
                if not isinstance(journey, dict):
                    continue

                if journey.get("nb_transfers", 0) == 0:
                    filtered_journeys.append(journey)

            _LOGGER.debug(
                "Trajet '%s' : %d journey(s) conservé(s) après filtrage "
                "(sans correspondance)",
                entry.title,
                len(filtered_journeys),
            )

            # Resolve the actual boarding station from Navitia public_transport
            # sections, not from the configured origin (which may be admin:fr).
            if filtered_journeys:
                by_station: dict[str, list[dict]] = {}
                for journey in filtered_journeys:
                    sections = journey.get("sections") or []
                    section = next(
                        (
                            item
                            for item in sections
                            if isinstance(item, dict)
                            and item.get("type") == "public_transport"
                        ),
                        None,
                    )
                    if not section:
                        _LOGGER.debug(
                            "G&C: train %s has no public_transport section; section types=%s",
                            get_train_num(journey),
                            [
                                part.get("type")
                                for part in sections
                                if isinstance(part, dict)
                            ],
                        )
                        continue
                    origin = section.get("from") or {}
                    if not isinstance(origin, dict):
                        _LOGGER.debug(
                            "G&C: invalid boarding stop for train %s",
                            get_train_num(journey),
                        )
                        continue
                    _LOGGER.debug(
                        "G&C: train %s boarding stop IDs=%s, keys=%s",
                        get_train_num(journey),
                        stop_identifiers(origin),
                        list(origin),
                    )
                    uic = await self._async_stop_uic(origin)
                    station_uic = uic.zfill(10) if uic else ""
                    journey["departure_uic"] = uic
                    destination = section.get("to") or {}
                    journey["arrival_uic"] = await self._async_stop_uic(destination)
                    if station_uic:
                        by_station.setdefault(station_uic, []).append(journey)
                    else:
                        _LOGGER.debug(
                            "G&C: no UIC in boarding stop for train %s; origin=%s",
                            get_train_num(journey),
                            origin.get("id"),
                        )
                _LOGGER.debug(
                    "G&C: resolved %d boarding stations from %d journeys",
                    len(by_station),
                    len(filtered_journeys),
                )
                for station_uic, station_journeys in by_station.items():
                    try:
                        await self._enrich_journeys(station_journeys, station_uic)
                    except Exception:
                        _LOGGER.exception(
                            "G&C enrichment failed for station %s; retaining base journeys",
                            station_uic,
                        )

            trains[subentry_id] = filtered_journeys

        # -------------------------------------------------------------
        # Mise à jour de l'intervalle
        # -------------------------------------------------------------
        if update_intervals:
            new_interval = min(update_intervals)

            if self.update_interval != new_interval:
                self.update_interval = new_interval

                _LOGGER.debug(
                    "Coordinator update interval set to %s minutes",
                    self.update_interval.total_seconds() / 60,
                )

        # Une liste vide est une réponse valide (aucun train) ; ici, aucun trajet
        # n'a obtenu de réponse exploitable.
        if not trains:
            raise UpdateFailed("Aucune réponse de l'API SNCF pour les trajets")

        if not received_response and not self.quota.paused:
            raise UpdateFailed("Aucune réponse de l'API SNCF pour les trajets")

        # Sauvegarde des IDs résolus (déclenche un rechargement de l'intégration).
        for subentry, new_ids in pending_id_updates:
            self._persist_station_ids(subentry, new_ids)

        return trains
