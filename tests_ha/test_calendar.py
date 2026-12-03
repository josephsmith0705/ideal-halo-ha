"""Schedules shown as read-only calendar entities."""

from __future__ import annotations

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_registry as er

from .conftest import make_home

HEATING_CAL = "calendar.kitchen_boiler_zone_1_schedule"
HOT_WATER_CAL = "calendar.kitchen_boiler_hot_water_schedule"

HEATING_DAY = [
    {"startTime": 450, "endTime": 570, "setpoint": 2000},
    {"startTime": 570, "endTime": 1140, "setpoint": 1750},
    {"startTime": 1140, "endTime": 1320, "setpoint": 100},
    {"startTime": 1320, "setpoint": 100},
]
HOT_WATER_DAY = [
    {"startTime": 540, "endTime": 600, "on": True},
    {"startTime": 600, "endTime": 960, "on": False},
    {"startTime": 960, "endTime": 1080, "on": False},
    {"startTime": 1080, "on": False},
]
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def week(events: list[dict]) -> list[dict]:
    return [{"day": day, "events": events} for day in DAYS]


@pytest.fixture(autouse=True)
async def _london_thursday_morning(hass: HomeAssistant, freezer) -> None:
    await hass.config.async_set_time_zone("Europe/London")
    freezer.move_to("2026-12-03 08:00:00+00:00")  # a Thursday


@pytest.fixture
def homes_mock(homes_mock):
    homes_mock.return_value = [
        make_home(CH={"schedule": week(HEATING_DAY)}, DHW={"schedule": week(HOT_WATER_DAY)})
    ]
    return homes_mock


async def test_heating_schedule_is_a_calendar_showing_the_current_setpoint(hass: HomeAssistant, integration) -> None:
    state = hass.states.get(HEATING_CAL)
    assert state.state == "on"  # inside the 07:30-09:30 block
    assert state.attributes["message"] == "20°C"
    assert state.attributes["start_time"].startswith("2026-12-03 07:30")
    assert state.attributes["end_time"].startswith("2026-12-03 09:30")


async def test_hot_water_calendar_shows_only_the_on_times(hass: HomeAssistant, integration) -> None:
    state = hass.states.get(HOT_WATER_CAL)
    assert state.state == "off"  # 08:00 is before the 09:00 slot
    assert state.attributes["message"] == "On"
    assert state.attributes["start_time"].startswith("2026-12-03 09:00")
    assert state.attributes["end_time"].startswith("2026-12-03 10:00")


async def test_get_events_lists_blocks_in_a_range(hass: HomeAssistant, integration) -> None:
    response = await hass.services.async_call(
        "calendar",
        "get_events",
        {
            "entity_id": [HEATING_CAL, HOT_WATER_CAL],
            "start_date_time": "2026-12-03 00:00:00",
            "end_date_time": "2026-12-04 00:00:00",
        },
        blocking=True,
        return_response=True,
    )

    heating = [(e["start"][11:16], e["end"][11:16], e["summary"]) for e in response[HEATING_CAL]["events"]]
    assert heating == [
        ("19:00", "07:30", "1°C"),  # started Wednesday evening
        ("07:30", "09:30", "20°C"),
        ("09:30", "19:00", "17.5°C"),
        ("19:00", "07:30", "1°C"),
    ]
    hot_water = [(e["start"][11:16], e["end"][11:16], e["summary"]) for e in response[HOT_WATER_CAL]["events"]]
    assert hot_water == [("09:00", "10:00", "On")]


async def test_live_schedule_change_updates_the_calendar(hass: HomeAssistant, integration) -> None:
    later = [{"startTime": 720, "endTime": 780, "on": True}, {"startTime": 780, "on": False}]
    integration.runtime_data._handle_live(make_home(DHW={"schedule": week(later)}))
    await hass.async_block_till_done()

    assert hass.states.get(HOT_WATER_CAL).attributes["start_time"].startswith("2026-12-03 12:00")


async def test_schedule_entities_have_their_own_unique_ids(hass: HomeAssistant, integration) -> None:
    registry = er.async_get(hass)
    heating = registry.async_get(HEATING_CAL).unique_id
    assert heating.endswith("_5_schedule")
    assert registry.async_get(HOT_WATER_CAL).unique_id.endswith("_6_schedule")
    assert registry.async_get("climate.kitchen_boiler_zone_1").unique_id != heating
