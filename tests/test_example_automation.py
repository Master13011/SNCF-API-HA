"""The automation example of the repository, run on alert events."""

from pathlib import Path
from typing import Any

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from homeassistant.util.yaml import parse_yaml

from custom_components.sncf_trains.const import EVENT_ALERT

EXAMPLE = Path(__file__).parents[1] / "exemple_automatisation"


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("delay", "a 12 min de retard"),
        ("delay_changed", "a 12 min de retard"),
        ("cancelled", "est supprimé"),
        ("on_time", None),
    ],
)
async def test_example_notifies_each_train(
    hass: HomeAssistant, kind: str, text: str | None
) -> None:
    sent: list[dict[str, Any]] = []

    async def _notify(call) -> None:
        sent.append(dict(call.data))

    hass.services.async_register("notify", "notify", _notify)
    config = parse_yaml(EXAMPLE.read_text(encoding="utf-8"))
    assert await async_setup_component(hass, "automation", {"automation": config})

    for number in ("6607", "6609"):
        hass.bus.async_fire(
            EVENT_ALERT,
            {
                "type": kind,
                "trip": "Paris → Lyon",
                "train_num": number,
                "scheduled_departure": "2026-12-24T07:30:00+01:00",
                "departure": "2026-12-24T07:42:00+01:00",
                "delay_minutes": 12,
            },
        )
    await hass.async_block_till_done()

    assert len(sent) == (2 if text else 0)
    assert all(text in call["message"] for call in sent)
