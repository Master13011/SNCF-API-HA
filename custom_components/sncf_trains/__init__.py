"""The SNCF Train integration."""

from logging import getLogger
from pathlib import Path
from types import MappingProxyType
from typing import Any

from homeassistant.components.frontend import add_extra_js_url
from homeassistant.components.http import StaticPathConfig
from homeassistant.config_entries import ConfigEntry, ConfigSubentry
from homeassistant.const import EVENT_HOMEASSISTANT_STARTED, Platform
from homeassistant.core import CoreState, HomeAssistant, callback
from homeassistant.helpers import config_validation as cv
from homeassistant.helpers.start import async_at_started
from homeassistant.helpers.storage import Store

from .alerts import STORAGE_VERSION as ALERTS_VERSION
from .alerts import TripAlerts
from .const import (
    CONF_API_KEY,
    CONF_ARRIVAL_NAME,
    CONF_DEPARTURE_NAME,
    CONF_FROM,
    CONF_TIME_END,
    CONF_TIME_START,
    CONF_TO,
    CONF_TRAIN_COUNT,
    DEFAULT_TIME_END,
    DEFAULT_TIME_START,
    DEFAULT_TRAIN_COUNT,
    DOMAIN,
)
from .coordinator import SncfUpdateCoordinator
from .quota import STORAGE_VERSION as QUOTA_VERSION

type SncfDataConfigEntry = ConfigEntry[SncfUpdateCoordinator]

PLATFORMS: list[Platform] = [Platform.SENSOR, Platform.CALENDAR]
CONFIG_SCHEMA = cv.config_entry_only_config_schema(DOMAIN)

CARD_URL = "/sncf_trains/sncf-train-card.js"
CARD_FILE = Path(__file__).parent / "www" / "sncf-train-card.js"
LOGGER = getLogger(__name__)


async def async_setup(hass: HomeAssistant, _config: dict) -> bool:
    """Set up SNCF Trains component — register the Lovelace card.

    Parameters
    ----------
    hass : HomeAssistant
    _config : dict

    Returns
    -------
    bool
    """

    async def _setup_frontend(_event: Any = None) -> None:
        """Inner function to register frontend modules.

        Parameters
        ----------
        _event : Any, optional, default None

        Returns
        -------
        None
        """
        await hass.http.async_register_static_paths(
            [StaticPathConfig(CARD_URL, str(CARD_FILE), cache_headers=False)]
        )
        add_extra_js_url(hass, CARD_URL)

    if hass.state == CoreState.running:
        LOGGER.debug(
            "Home Assistant already running, registering frontend modules immediately."
        )
        await _setup_frontend()
    else:
        LOGGER.debug(
            "Home Assistant not running yet, scheduling frontend module registration."
        )
        hass.bus.async_listen_once(EVENT_HOMEASSISTANT_STARTED, _setup_frontend)

    return True


async def async_setup_entry(hass: HomeAssistant, entry: SncfDataConfigEntry) -> bool:
    """Set up SNCF Train as config entry.

    Parameters
    ----------
    hass : HomeAssistant
    entry : SncfDataConfigEntry

    Returns
    -------
    bool
    """
    coordinator = SncfUpdateCoordinator(hass, entry)
    # Saved even when the setup fails, so retries do not forget their requests.
    entry.async_on_unload(coordinator.quota.async_save)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator

    entry.async_on_unload(entry.add_update_listener(async_reload_entry))
    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)

    alerts = TripAlerts(hass, coordinator)
    await alerts.async_load()

    @callback
    def _start_alerts(_hass: HomeAssistant) -> None:
        # Once started, so that automations are listening to the first alerts.
        entry.async_on_unload(coordinator.async_add_listener(alerts.process))
        alerts.process()

    entry.async_on_unload(async_at_started(hass, _start_alerts))
    entry.async_on_unload(alerts.async_save)

    return True


async def async_unload_entry(hass: HomeAssistant, entry: SncfDataConfigEntry) -> bool:
    """Unload a config entry.

    Parameters
    ----------
    hass : HomeAssistant
    entry : SncfDataConfigEntry

    Returns
    -------
    bool
    """
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)


async def async_remove_entry(hass: HomeAssistant, entry: SncfDataConfigEntry) -> None:
    """Delete the files stored for a removed entry.

    Parameters
    ----------
    hass : HomeAssistant
    entry : SncfDataConfigEntry

    Returns
    -------
    None
    """
    for name, version in (("quota", QUOTA_VERSION), ("alerts", ALERTS_VERSION)):
        await Store(hass, version, f"{DOMAIN}.{name}.{entry.entry_id}").async_remove()


async def async_reload_entry(hass: HomeAssistant, entry: SncfDataConfigEntry) -> None:
    """Reload entry if change option.

    Parameters
    ----------
    hass : HomeAssistant
    entry : SncfDataConfigEntry

    Returns
    -------
    None
    """
    await hass.config_entries.async_reload(entry.entry_id)


async def async_migrate_entry(hass: HomeAssistant, entry: SncfDataConfigEntry) -> bool:
    """Migrate old config entries.

    - Move the API key from ``options`` to ``data``.
    - Convert the legacy single journey (stored in the entry itself) into a
      ``train`` subentry.

    The migration is idempotent and always bumps the entry to
    version 1.2 so that it is not executed again at the next startup.

    Parameters
    ----------
    hass : HomeAssistant
    entry : SncfDataConfigEntry

    Returns
    -------
    bool
    """
    if entry.version > 1:
        # Entry created by a newer version of the integration.
        return False

    if entry.minor_version < 2:
        data = dict(entry.data)
        options = dict(entry.options)

        if CONF_API_KEY in options:
            data.setdefault(CONF_API_KEY, options.pop(CONF_API_KEY))

        def _pop(key: str, default: Any) -> Any:
            """Pop a legacy key from options, then data, else use default.

            Parameters
            ----------
            key : str
            default : Any

            Returns
            -------
            Any
            """
            if key in options:
                return options.pop(key)
            return data.pop(key, default)

        from_ = data.pop(CONF_FROM, None)
        to_ = data.pop(CONF_TO, None)
        dep_name = data.pop(CONF_DEPARTURE_NAME, None) or from_
        arr_name = data.pop(CONF_ARRIVAL_NAME, None) or to_
        time_start = _pop(CONF_TIME_START, DEFAULT_TIME_START)
        time_end = _pop(CONF_TIME_END, DEFAULT_TIME_END)
        train_count = _pop(CONF_TRAIN_COUNT, DEFAULT_TRAIN_COUNT)

        hass.config_entries.async_update_entry(
            entry,
            data=data,
            options=options,
            unique_id=entry.unique_id or "sncf_trains",
            title=entry.title or "Trains SNCF",
            version=1,
            minor_version=2,
        )

        if from_ and to_ and not entry.subentries:
            unique_id = f"{from_}_{to_}_{time_start}_{time_end}"
            hass.config_entries.async_add_subentry(
                entry,
                ConfigSubentry(
                    title=f"Trajet: {dep_name} → {arr_name} ({time_start} - {time_end})",
                    data=MappingProxyType(
                        {
                            CONF_FROM: from_,
                            CONF_TO: to_,
                            CONF_DEPARTURE_NAME: dep_name,
                            CONF_ARRIVAL_NAME: arr_name,
                            CONF_TIME_START: time_start,
                            CONF_TIME_END: time_end,
                            CONF_TRAIN_COUNT: train_count,
                        }
                    ),
                    subentry_id=f"{entry.entry_id}_MIGRATE",
                    subentry_type="train",
                    unique_id=unique_id,
                ),
            )

    return True
