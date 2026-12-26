"""Track the SNCF API requests made with a key over a rolling 24 hours."""

from datetime import datetime, timedelta
from email.utils import parsedate_to_datetime
from typing import Any

from homeassistant.core import HomeAssistant
from homeassistant.helpers.storage import Store
from homeassistant.util import dt as dt_util

from .const import DOMAIN

STORAGE_VERSION = 1
SAVE_DELAY = 30  # seconds
DEFAULT_RETRY_AFTER = timedelta(minutes=15)
MAX_RETRY_AFTER = timedelta(hours=24)


class SncfQuotaError(RuntimeError):
    """Raised instead of sending a request when the quota does not allow it."""


def parse_retry_after(value: Any, now: datetime) -> datetime:
    """Return the instant from which requests may be sent again after a 429.

    Parameters
    ----------
    value : Any
        The ``Retry-After`` header: seconds, an HTTP date, or nothing usable.
    now : datetime

    Returns
    -------
    datetime
    """
    delay = DEFAULT_RETRY_AFTER
    if isinstance(value, str):
        if value.strip().isdigit():
            delay = timedelta(seconds=int(value))
        else:
            try:
                delay = parsedate_to_datetime(value) - now
            except (TypeError, ValueError):
                pass
    return now + min(max(delay, timedelta(minutes=1)), MAX_RETRY_AFTER)


class ApiQuota:
    """Count requests in hourly buckets and remember a server side block."""

    def __init__(self, hass: HomeAssistant, entry_id: str, limit: int) -> None:
        """Initialize an empty counter.

        Parameters
        ----------
        hass : HomeAssistant
        entry_id : str
        limit : int
            Requests allowed per rolling 24 hours.
        """
        self.limit = limit
        self._store: Store[dict[str, Any]] = Store(
            hass, STORAGE_VERSION, f"{DOMAIN}.quota.{entry_id}"
        )
        self._buckets: dict[int, int] = {}
        self._blocked_until: datetime | None = None

    @staticmethod
    def _hour() -> int:
        """Return the number of the current hour since the epoch.

        Returns
        -------
        int
        """
        return int(dt_util.utcnow().timestamp() // 3600)

    @property
    def used(self) -> int:
        """Return the number of requests of the last 24 hours.

        Returns
        -------
        int
        """
        oldest = self._hour() - 23
        return sum(n for hour, n in self._buckets.items() if hour >= oldest)

    @property
    def remaining(self) -> int:
        """Return the number of requests still allowed.

        Returns
        -------
        int
        """
        return max(0, self.limit - self.used)

    @property
    def blocked_until(self) -> datetime | None:
        """Return the end of a block asked by the API, if it is still running.

        Returns
        -------
        datetime | None
        """
        if self._blocked_until and self._blocked_until > dt_util.utcnow():
            return self._blocked_until
        return None

    @property
    def paused(self) -> bool:
        """Return whether no request may be sent now.

        Returns
        -------
        bool
        """
        return self.blocked_until is not None or self.remaining == 0

    def acquire(self) -> None:
        """Count one request, or refuse it.

        Returns
        -------
        None

        Raises
        ------
        SncfQuotaError
            If the quota is exhausted or the API asked to wait
        """
        if self.paused:
            raise SncfQuotaError("Quota API SNCF épuisé, requête non envoyée")
        hour = self._hour()
        self._buckets = {h: n for h, n in self._buckets.items() if h >= hour - 23}
        self._buckets[hour] = self._buckets.get(hour, 0) + 1
        self._store.async_delay_save(self._data, SAVE_DELAY)

    def block(self, retry_after: Any) -> None:
        """Stop sending requests after a 429 answer.

        Parameters
        ----------
        retry_after : Any

        Returns
        -------
        None
        """
        self._blocked_until = parse_retry_after(retry_after, dt_util.utcnow())
        self._store.async_delay_save(self._data, SAVE_DELAY)

    def _data(self) -> dict[str, Any]:
        """Return the state to store.

        Returns
        -------
        dict[str | Any]
        """
        blocked = self.blocked_until
        return {
            "buckets": {str(h): n for h, n in self._buckets.items()},
            "blocked_until": blocked.isoformat() if blocked else None,
        }

    async def async_load(self) -> None:
        """Restore the counter saved before a restart or a reload.

        Returns
        -------
        None
        """
        data = await self._store.async_load()
        if not data:
            return
        self._buckets = {int(h): n for h, n in data.get("buckets", {}).items()}
        blocked = data.get("blocked_until")
        self._blocked_until = dt_util.parse_datetime(blocked) if blocked else None

    async def async_save(self) -> None:
        """Write the counter now.

        Returns
        -------
        None
        """
        await self._store.async_save(self._data())
