"""Config flow for the SNCF trains integration."""

from collections.abc import Mapping
from typing import Any

import voluptuous as vol
from aiohttp import ClientError
from homeassistant import config_entries
from homeassistant.config_entries import (
    ConfigEntry,
    ConfigSubentryFlow,
    OptionsFlow,
    SubentryFlowResult,
)
from homeassistant.core import callback
from homeassistant.helpers import selector
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import SncfApiClient
from .const import (
    CONF_API_KEY,
    CONF_ARRIVAL_CITY,
    CONF_ARRIVAL_NAME,
    CONF_ARRIVAL_STATION,
    CONF_DAILY_QUOTA,
    CONF_DELAY_THRESHOLD,
    CONF_DEPARTURE_CITY,
    CONF_DEPARTURE_NAME,
    CONF_DEPARTURE_STATION,
    CONF_FROM,
    CONF_OUTSIDE_INTERVAL,
    CONF_TIME_END,
    CONF_TIME_START,
    CONF_TO,
    CONF_TRAIN_COUNT,
    CONF_UPDATE_INTERVAL,
    DEFAULT_DAILY_QUOTA,
    DEFAULT_DELAY_THRESHOLD,
    DEFAULT_OUTSIDE_INTERVAL,
    DEFAULT_TIME_END,
    DEFAULT_TIME_START,
    DEFAULT_TRAIN_COUNT,
    DEFAULT_UPDATE_INTERVAL,
    DOMAIN,
    MAX_TRAIN_COUNT,
    MIN_INTERVAL,
    MIN_TRAIN_COUNT,
)
from .helpers import is_station_place, normalize_hhmm, station_label

TRAIN_COUNT_SCHEMA = vol.All(
    int,
    vol.Range(min=MIN_TRAIN_COUNT, max=MAX_TRAIN_COUNT),
)


def _time_selector() -> selector.TimeSelector:
    """Sélecteur d'heure (pas de saisie libre : plus d'erreur de format).

    Returns
    -------
    selector.TimeSelector
    """
    return selector.TimeSelector()


def _as_time_input(value: str) -> str:
    """Convert an HH:MM value to the HH:MM:SS selector format.

    Parameters
    ----------
    value : str

    Returns
    -------
    str
    """
    return value if value.count(":") >= 2 else f"{value}:00"


class SncfTrainsConfigFlow(config_entries.ConfigFlow, domain=DOMAIN):  # pylint: disable=abstract-method
    """Handle a config flow."""

    VERSION = 1
    MINOR_VERSION = 2

    async def async_step_user(self, user_input: dict[str, Any] | None = None):
        """Handle the initial step.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        """
        errors = {}
        if user_input is not None:
            session = async_get_clientsession(self.hass)
            api = SncfApiClient(session, user_input[CONF_API_KEY])
            if not await self._validate_api_key(api):
                errors["base"] = "invalid_api_key"
            else:
                if self.source == "user":
                    await self.async_set_unique_id("sncf_trains")
                    return self.async_create_entry(title="Trains SNCF", data=user_input)
                return self._async_update_credentials(
                    self._get_reconfigure_entry(),
                    user_input,
                    "reconfigure_successful",
                )

        data_schema = vol.Schema({vol.Required(CONF_API_KEY): str})
        if self.source == "reconfigure":
            entry = self._get_reconfigure_entry()
            data_schema = self.add_suggested_values_to_schema(data_schema, entry.data)

        return self.async_show_form(
            step_id="user", data_schema=data_schema, errors=errors
        )

    async def async_step_reauth(
        self, _entry_data: Mapping[str, Any]
    ) -> config_entries.ConfigFlowResult:
        """Start a reauthentication flow when the API key is rejected.

        Parameters
        ----------
        _entry_data : Mapping[str | Any]

        Returns
        -------
        config_entries.ConfigFlowResult
        """
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(
        self, user_input: dict[str, Any] | None = None
    ) -> config_entries.ConfigFlowResult:
        """Ask for a new API key.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        Returns
        -------
        config_entries.ConfigFlowResult
        """
        errors: dict[str, str] = {}

        if user_input is not None:
            session = async_get_clientsession(self.hass)
            api = SncfApiClient(session, user_input[CONF_API_KEY])
            if await self._validate_api_key(api):
                entry = self._get_reauth_entry()
                return self._async_update_credentials(
                    entry,
                    {**entry.data, CONF_API_KEY: user_input[CONF_API_KEY]},
                    "reauth_successful",
                )
            errors["base"] = "invalid_api_key"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_API_KEY): str}),
            errors=errors,
        )

    def _async_update_credentials(
        self, entry: ConfigEntry, data: dict[str, Any], reason: str
    ) -> config_entries.ConfigFlowResult:
        """Save new credentials and reload the entry exactly once.

        A loaded entry has an update listener that already reloads it when its
        data changes. A reload is only scheduled when the listener will not run
        (entry not set up, or unchanged data).

        Parameters
        ----------
        entry : ConfigEntry
        data : dict[str | Any]
        reason : str

        Returns
        -------
        config_entries.ConfigFlowResult
        """
        changed = self.hass.config_entries.async_update_entry(entry, data=data)
        if not (changed and entry.update_listeners):
            self.hass.config_entries.async_schedule_reload(entry.entry_id)
        return self.async_abort(reason=reason)

    async def _validate_api_key(self, api: SncfApiClient):
        """Check API Key.

        Parameters
        ----------
        api : SncfApiClient

        """
        try:
            results = await api.search_stations("paris")
            return bool(results)
        except (TimeoutError, ClientError):
            return False

    @classmethod
    @callback
    def async_get_supported_subentry_types(
        cls, config_entry: ConfigEntry
    ) -> dict[str, type[ConfigSubentryFlow]]:
        """Return subentries supported by this integration.

        Parameters
        ----------
        config_entry : ConfigEntry

        Returns
        -------
        dict[str | type[ConfigSubentryFlow]]
        """
        return {
            "train": TrainSubentryFlowHandler,
        }

    @staticmethod
    @callback
    def async_get_options_flow(config_entry: ConfigEntry):
        """Return options.

        Parameters
        ----------
        config_entry : ConfigEntry

        """
        return SncfTrainsOptionsFlowHandler()

    async_step_reconfigure = async_step_user


class SncfTrainsOptionsFlowHandler(OptionsFlow):
    """Options flow."""

    async def async_step_init(self, user_input: dict[str, Any] | None = None):
        """Handle the initial options step.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        """
        if user_input is not None:
            return self.async_create_entry(title="", data=user_input)

        entry = self.config_entry

        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_UPDATE_INTERVAL,
                    default=entry.options.get(
                        CONF_UPDATE_INTERVAL, DEFAULT_UPDATE_INTERVAL
                    ),
                ): vol.All(int, vol.Range(min=MIN_INTERVAL)),
                vol.Required(
                    CONF_OUTSIDE_INTERVAL,
                    default=entry.options.get(
                        CONF_OUTSIDE_INTERVAL, DEFAULT_OUTSIDE_INTERVAL
                    ),
                ): vol.All(int, vol.Range(min=MIN_INTERVAL)),
                vol.Optional(
                    CONF_DELAY_THRESHOLD,
                    default=entry.options.get(
                        CONF_DELAY_THRESHOLD, DEFAULT_DELAY_THRESHOLD
                    ),
                ): vol.All(int, vol.Range(min=1)),
                vol.Optional(
                    CONF_DAILY_QUOTA,
                    default=entry.options.get(CONF_DAILY_QUOTA, DEFAULT_DAILY_QUOTA),
                ): vol.All(int, vol.Range(min=1)),
            }
        )

        return self.async_show_form(step_id="init", data_schema=data_schema)


class TrainSubentryFlowHandler(ConfigSubentryFlow):
    """Flow for managing trains subentries."""

    def __init__(self) -> None:
        """Initialize the train subentry flow."""
        super().__init__()
        self.departure_options: dict[str, dict[str, Any]] = {}
        self.arrival_options: dict[str, dict[str, Any]] = {}

    api: SncfApiClient | None = None
    departure_city: str | None = None
    departure_station: str | None = None
    arrival_city: str | None = None
    arrival_station: str | None = None
    config_entry: ConfigEntry | None = None

    async def async_step_departure_city(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Handle the departure city step.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        Returns
        -------
        SubentryFlowResult
        """
        errors = {}
        if user_input is not None:
            self.config_entry = self._get_entry()
            api_key = self.config_entry.options.get(
                "api_key"
            ) or self.config_entry.data.get("api_key", "")
            session = async_get_clientsession(self.hass)
            self.api = SncfApiClient(session, api_key)

            self.departure_city = user_input[CONF_DEPARTURE_CITY]
            stations = [
                s
                for s in (await self.api.search_stations(self.departure_city) or [])
                if is_station_place(s)
            ]
            if not stations:
                errors["base"] = "no_stations"
            else:
                self.departure_options = {s["id"]: s for s in stations}
                return await self.async_step_departure_station()
        return self.async_show_form(
            step_id="departure_city",
            data_schema=vol.Schema({vol.Required(CONF_DEPARTURE_CITY): str}),
            errors=errors,
        )

    async def async_step_departure_station(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Handle the departure station step.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        Returns
        -------
        SubentryFlowResult
        """
        if user_input is not None:
            self.departure_station = user_input[CONF_DEPARTURE_STATION]
            return await self.async_step_arrival_city()
        options = {k: station_label(v) for k, v in self.departure_options.items()}
        return self.async_show_form(
            step_id="departure_station",
            data_schema=vol.Schema(
                {vol.Required(CONF_DEPARTURE_STATION): vol.In(options)}
            ),
        )

    async def async_step_arrival_city(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Handle the arrival city step.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        Returns
        -------
        SubentryFlowResult
        """
        errors = {}
        if user_input is not None:
            assert self.api is not None  # créé à l'étape de départ
            self.arrival_city = user_input[CONF_ARRIVAL_CITY]
            stations = [
                s
                for s in (await self.api.search_stations(self.arrival_city) or [])
                if is_station_place(s)
            ]
            if not stations:
                errors["base"] = "no_stations"
            else:
                self.arrival_options = {s["id"]: s for s in stations}
                return await self.async_step_arrival_station()
        return self.async_show_form(
            step_id="arrival_city",
            data_schema=vol.Schema({vol.Required(CONF_ARRIVAL_CITY): str}),
            errors=errors,
        )

    async def async_step_arrival_station(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Handle the arrival station step.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        Returns
        -------
        SubentryFlowResult
        """
        if user_input is not None:
            self.arrival_station = user_input[CONF_ARRIVAL_STATION]
            return await self.async_step_time_range()
        options = {k: station_label(v) for k, v in self.arrival_options.items()}
        return self.async_show_form(
            step_id="arrival_station",
            data_schema=vol.Schema(
                {vol.Required(CONF_ARRIVAL_STATION): vol.In(options)}
            ),
        )

    async def async_step_time_range(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """Handle the time range step.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        Returns
        -------
        SubentryFlowResult
        """
        if user_input is not None:
            dep_name = self.departure_options.get(self.departure_station or "", {}).get(
                "name", self.departure_station
            )
            arr_name = self.arrival_options.get(self.arrival_station or "", {}).get(
                "name", self.arrival_station
            )
            user_input = {
                **user_input,
                CONF_TIME_START: normalize_hhmm(user_input[CONF_TIME_START]),
                CONF_TIME_END: normalize_hhmm(user_input[CONF_TIME_END]),
            }
            time_start = user_input[CONF_TIME_START]
            time_end = user_input[CONF_TIME_END]
            unique_id = f"{self.departure_station}_{self.arrival_station}_{time_start}_{time_end}"

            assert self.config_entry is not None
            for subentry in self.config_entry.subentries.values():
                if unique_id == subentry.unique_id:
                    return self.async_abort(reason="already_configured_as_entry")

            return self.async_create_entry(
                title=f"Trajet: {dep_name} → {arr_name} ({time_start} - {time_end})",
                data={
                    CONF_FROM: self.departure_station,
                    CONF_TO: self.arrival_station,
                    CONF_DEPARTURE_NAME: dep_name,
                    CONF_ARRIVAL_NAME: arr_name,
                    **user_input,
                },
                unique_id=unique_id,
            )
        return self.async_show_form(
            step_id="time_range",
            data_schema=vol.Schema(
                {
                    vol.Required(
                        CONF_TIME_START, default=_as_time_input(DEFAULT_TIME_START)
                    ): _time_selector(),
                    vol.Required(
                        CONF_TIME_END, default=_as_time_input(DEFAULT_TIME_END)
                    ): _time_selector(),
                    vol.Required(
                        CONF_TRAIN_COUNT, default=DEFAULT_TRAIN_COUNT
                    ): TRAIN_COUNT_SCHEMA,
                }
            ),
        )

    async def async_step_reconfigure(
        self, user_input: dict[str, Any] | None = None
    ) -> SubentryFlowResult:
        """User flow to modify an existing entry.

        Parameters
        ----------
        user_input : dict[str | Any] | None, optional, default None

        Returns
        -------
        SubentryFlowResult
        """
        config_subentry = self._get_reconfigure_subentry()

        if user_input is not None:
            data = config_subentry.data.copy()
            data.update(user_input)
            data[CONF_TIME_START] = normalize_hhmm(data[CONF_TIME_START])
            data[CONF_TIME_END] = normalize_hhmm(data[CONF_TIME_END])

            return self.async_update_and_abort(
                self._get_entry(),
                config_subentry,
                data=data,
                title=(
                    f"Trajet: {data[CONF_DEPARTURE_NAME]} → {data[CONF_ARRIVAL_NAME]} "
                    f"({data[CONF_TIME_START]} - {data[CONF_TIME_END]})"
                ),
            )

        data_schema = vol.Schema(
            {
                vol.Required(
                    CONF_TIME_START, default=_as_time_input(DEFAULT_TIME_START)
                ): _time_selector(),
                vol.Required(
                    CONF_TIME_END, default=_as_time_input(DEFAULT_TIME_END)
                ): _time_selector(),
                vol.Required(
                    CONF_TRAIN_COUNT, default=DEFAULT_TRAIN_COUNT
                ): TRAIN_COUNT_SCHEMA,
            }
        )

        return self.async_show_form(
            step_id="reconfigure",
            data_schema=self.add_suggested_values_to_schema(
                data_schema,
                {
                    **config_subentry.data,
                    CONF_TIME_START: _as_time_input(
                        config_subentry.data.get(CONF_TIME_START, DEFAULT_TIME_START)
                    ),
                    CONF_TIME_END: _as_time_input(
                        config_subentry.data.get(CONF_TIME_END, DEFAULT_TIME_END)
                    ),
                },
            ),
        )

    async_step_user = async_step_departure_city
