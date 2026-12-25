"""The alert blueprint, loaded and run by the automation integration."""

import shutil
from pathlib import Path

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.setup import async_setup_component
from pytest_homeassistant_custom_component.common import async_mock_service

from custom_components.sncf_trains.const import EVENT_ALERT

BLUEPRINT = (
    Path(__file__).parents[1] / "blueprints/automation/sncf_trains/alerte_train.yaml"
)


def _event(kind: str, device_id: str = "d1") -> dict:
    return {
        "type": kind,
        "device_id": device_id,
        "departure_name": "Paris",
        "arrival_name": "Lyon",
        "train_num": "6607",
        "scheduled_departure": "2026-12-24T07:30:00+01:00",
        "delay_minutes": 12,
        "cause": None,
    }


@pytest.mark.parametrize(
    ("kind", "text"),
    [
        ("delay", "+12 min"),
        ("delay_changed", "+12 min"),
        ("cancelled", "supprimé"),
        ("restored", "rétabli"),
        ("on_time", "à l'heure"),
    ],
)
async def test_blueprint_runs_the_actions(
    hass: HomeAssistant, tmp_path: Path, kind: str, text: str
) -> None:
    hass.config.config_dir = str(tmp_path)
    await hass.config.async_set_time_zone("Europe/Paris")
    target = tmp_path / "blueprints/automation/sncf_trains"
    target.mkdir(parents=True)
    shutil.copy(BLUEPRINT, target / BLUEPRINT.name)
    calls = async_mock_service(hass, "test", "notify")

    assert await async_setup_component(
        hass,
        "automation",
        {
            "automation": {
                "use_blueprint": {
                    "path": "sncf_trains/alerte_train.yaml",
                    "input": {
                        "trip_devices": ["d1"],
                        "actions": [
                            {
                                "action": "test.notify",
                                "data": {
                                    "title": "{{ title }}",
                                    "message": "{{ message }}",
                                },
                            }
                        ],
                    },
                }
            }
        },
    )
    hass.bus.async_fire(EVENT_ALERT, _event(kind, device_id="other"))
    hass.bus.async_fire(EVENT_ALERT, _event(kind))
    await hass.async_block_till_done()

    assert len(calls) == 1
    assert calls[0].data["title"] == "🚆 Paris → Lyon"
    assert "6607 de 07:30" in calls[0].data["message"]
    assert text in calls[0].data["message"]
