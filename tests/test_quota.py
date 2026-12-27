"""Rolling quota and 429 handling."""

from datetime import UTC, datetime, timedelta
from unittest.mock import AsyncMock, MagicMock

import pytest
from homeassistant.core import HomeAssistant

from custom_components.sncf_trains.quota import (
    ApiQuota,
    SncfQuotaError,
    parse_retry_after,
)

NOW = datetime(2026, 12, 24, 12, 0, tzinfo=UTC)


@pytest.mark.parametrize(
    ("header", "delay"),
    [
        ("120", timedelta(seconds=120)),
        ("0", timedelta(minutes=1)),
        ("999999", timedelta(hours=24)),
        ("Thu, 24 Dec 2026 13:00:00 GMT", timedelta(hours=1)),
        ("soon", timedelta(minutes=15)),
        (None, timedelta(minutes=15)),
        (MagicMock(), timedelta(minutes=15)),
    ],
)
def test_parse_retry_after(header, delay) -> None:
    assert parse_retry_after(header, NOW) == NOW + delay


async def test_quota_rolls_over_24_hours(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    quota = ApiQuota(hass, "entry", 2)
    quota.acquire()
    quota.acquire()

    assert (quota.used, quota.remaining, quota.paused) == (2, 0, True)
    with pytest.raises(SncfQuotaError):
        quota.acquire()

    freezer.move_to(NOW + timedelta(hours=24))
    assert (quota.used, quota.paused) == (0, False)
    quota.acquire()
    assert quota.used == 1


async def test_quota_survives_a_restart(hass: HomeAssistant, freezer) -> None:
    freezer.move_to(NOW)
    quota = ApiQuota(hass, "entry", 10)
    quota.acquire()
    quota.block("600")
    await quota.async_save()

    restored = ApiQuota(hass, "entry", 10)
    await restored.async_load()

    assert restored.used == 1
    assert restored.blocked_until == NOW + timedelta(minutes=10)

    freezer.move_to(NOW + timedelta(minutes=11))
    assert restored.blocked_until is None
    assert not restored.paused


async def test_quota_without_saved_state(hass: HomeAssistant) -> None:
    quota = ApiQuota(hass, "new", 10)
    await quota.async_load()

    assert quota.used == 0


def test_quota_error_is_handled_like_other_request_errors() -> None:
    assert issubclass(SncfQuotaError, RuntimeError)


async def test_first_refresh_with_an_exhausted_quota_fails(
    hass: HomeAssistant,
) -> None:
    from homeassistant.helpers.update_coordinator import UpdateFailed

    from custom_components.sncf_trains.coordinator import SncfUpdateCoordinator

    entry = MagicMock()
    entry.entry_id = "x"
    entry.options = {"daily_quota": 1}
    entry.subentries = {}
    coordinator = SncfUpdateCoordinator(hass, entry)
    coordinator.quota.acquire()
    coordinator.api_client = AsyncMock()

    with pytest.raises(UpdateFailed):
        await coordinator._async_update_data()
