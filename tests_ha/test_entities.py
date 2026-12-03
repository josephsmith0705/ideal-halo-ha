"""climate and water_heater entities driven through the Home Assistant service layer."""

from __future__ import annotations

import asyncio
import json
from pathlib import Path
from unittest.mock import MagicMock, patch

import pytest
from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    ATTR_PRESET_MODE,
    DOMAIN as CLIMATE_DOMAIN,
    SERVICE_SET_HVAC_MODE,
    SERVICE_SET_PRESET_MODE,
    SERVICE_SET_TEMPERATURE,
    HVACAction,
    HVACMode,
)
from homeassistant.components.water_heater import (
    ATTR_OPERATION_MODE,
    DOMAIN as WATER_HEATER_DOMAIN,
    SERVICE_SET_OPERATION_MODE,
)
from homeassistant.const import ATTR_ENTITY_ID, ATTR_TEMPERATURE, SERVICE_TURN_OFF, SERVICE_TURN_ON
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import HomeAssistantError, ServiceValidationError
from homeassistant.helpers import entity_registry as er

from custom_components.ideal_halo import water_heater
from custom_components.ideal_halo.ws import HaloCommandError, HaloConnectionError

from .conftest import make_home

CLIMATE = "climate.kitchen_boiler_zone_1"
WATER = "water_heater.kitchen_boiler_hot_water"


def _last_call(ws_mock: MagicMock):
    home, zone, *rest = ws_mock.set_mode.await_args.args
    return zone.type, tuple(rest)


async def _let_background_refresh_run(hass: HomeAssistant) -> None:
    # Not async_block_till_done(wait_background_tasks=True): the WebSocket task never finishes.
    await asyncio.sleep(0.05)
    await hass.async_block_till_done()


async def test_every_water_heater_operation_has_a_display_name(hass: HomeAssistant, integration) -> None:
    translations = json.loads((Path(water_heater.__file__).parent / "translations" / "en.json").read_text())
    key = er.async_get(hass).async_get(WATER).translation_key
    names = translations["entity"]["water_heater"][key]["state"]
    operations = hass.states.get(WATER).attributes["operation_list"]
    assert names == {mode: mode.capitalize() for mode in operations}


async def test_entities_reflect_captured_state(hass: HomeAssistant, integration) -> None:
    climate = hass.states.get(CLIMATE)
    assert climate.state == HVACMode.AUTO
    assert climate.attributes["current_temperature"] == 18.2  # HA rounds Celsius to 0.1
    assert climate.attributes["temperature"] == 5.0
    assert climate.attributes["hvac_action"] == HVACAction.IDLE
    assert climate.attributes["min_temp"] == 5.0
    assert climate.attributes["max_temp"] == 30.0

    water = hass.states.get(WATER)
    assert water.state == "boost"  # fixture hot water is in OverridePlus
    assert water.attributes["boost_ends"] == "2026-12-03T06:43Z"
    assert water.attributes["output_on"] is True


@pytest.mark.parametrize(
    ("hvac_mode", "expected"),
    [(HVACMode.AUTO, ("Auto", None, None)), (HVACMode.OFF, ("Off", None, None)), (HVACMode.HEAT, ("Manual", 5.0, None))],
)
async def test_set_hvac_mode(hass, integration, ws_mock, hvac_mode, expected) -> None:
    await hass.services.async_call(
        CLIMATE_DOMAIN,
        SERVICE_SET_HVAC_MODE,
        {ATTR_ENTITY_ID: CLIMATE, ATTR_HVAC_MODE: hvac_mode},
        blocking=True,
    )
    assert _last_call(ws_mock) == ("CH", expected)


async def test_set_temperature_switches_to_manual(hass, integration, ws_mock) -> None:
    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_SET_TEMPERATURE, {ATTR_ENTITY_ID: CLIMATE, ATTR_TEMPERATURE: 20.5}, blocking=True
    )
    assert _last_call(ws_mock) == ("CH", ("Manual", 20.5, None))


async def test_turn_on_and_off(hass, integration, ws_mock) -> None:
    await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    assert _last_call(ws_mock) == ("CH", ("Off", None, None))
    await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    assert _last_call(ws_mock) == ("CH", ("Auto", None, None))


async def test_boost_preset_and_service(hass, integration, ws_mock) -> None:
    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_SET_PRESET_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_PRESET_MODE: "boost"}, blocking=True
    )
    assert _last_call(ws_mock) == ("CH", ("OverridePlus", 21.0, 60))

    await hass.services.async_call(
        "ideal_halo", "boost_heating", {ATTR_ENTITY_ID: CLIMATE, "duration": 30, "temperature": 22}, blocking=True
    )
    assert _last_call(ws_mock) == ("CH", ("OverridePlus", 22.0, 30))

    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_SET_PRESET_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_PRESET_MODE: "none"}, blocking=True
    )
    assert _last_call(ws_mock) == ("CH", ("Auto", None, None))


@pytest.mark.parametrize(
    ("operation", "expected"),
    [("off", ("Off", None, None)), ("on", ("On", None, None)), ("auto", ("Auto", None, None)), ("boost", ("OverridePlus", None, 60))],
)
async def test_water_heater_operation_modes(hass, integration, ws_mock, operation, expected) -> None:
    await hass.services.async_call(
        WATER_HEATER_DOMAIN,
        SERVICE_SET_OPERATION_MODE,
        {ATTR_ENTITY_ID: WATER, ATTR_OPERATION_MODE: operation},
        blocking=True,
    )
    assert _last_call(ws_mock) == ("DHW", expected)


async def test_water_heater_on_off_and_boost_service(hass, integration, ws_mock) -> None:
    await hass.services.async_call(WATER_HEATER_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: WATER}, blocking=True)
    assert _last_call(ws_mock) == ("DHW", ("Off", None, None))
    await hass.services.async_call(WATER_HEATER_DOMAIN, SERVICE_TURN_ON, {ATTR_ENTITY_ID: WATER}, blocking=True)
    assert _last_call(ws_mock) == ("DHW", ("On", None, None))
    await hass.services.async_call(
        "ideal_halo", "boost_hot_water", {ATTR_ENTITY_ID: WATER, "duration": 120}, blocking=True
    )
    assert _last_call(ws_mock) == ("DHW", ("OverridePlus", None, 120))


async def test_live_push_updates_entities(hass, integration) -> None:
    coordinator = integration.runtime_data
    coordinator._handle_live(
        make_home(CH={"temperatureMode": "Manual", "heatingSetpoint": 2150, "flame": True}, DHW={"temperatureMode": "Off", "on": False})
    )
    await hass.async_block_till_done()

    climate = hass.states.get(CLIMATE)
    assert climate.state == HVACMode.HEAT
    assert climate.attributes["temperature"] == 21.5
    assert climate.attributes["hvac_action"] == HVACAction.HEATING
    assert hass.states.get(WATER).state == "off"


async def test_commands_update_the_ui_immediately(hass, integration) -> None:
    await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    assert hass.states.get(CLIMATE).state == HVACMode.OFF

    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_SET_TEMPERATURE, {ATTR_ENTITY_ID: CLIMATE, ATTR_TEMPERATURE: 20.5}, blocking=True
    )
    climate = hass.states.get(CLIMATE)
    assert climate.state == HVACMode.HEAT
    assert climate.attributes["temperature"] == 20.5

    await hass.services.async_call(WATER_HEATER_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: WATER}, blocking=True)
    assert hass.states.get(WATER).state == "off"

    await hass.services.async_call("ideal_halo", "boost_hot_water", {ATTR_ENTITY_ID: WATER, "duration": 30}, blocking=True)
    water = hass.states.get(WATER)
    assert water.state == "boost"
    assert water.attributes["output_on"] is True
    assert "boost_ends" in water.attributes


async def test_boost_then_mode_changes_do_not_error(hass, integration, ws_mock) -> None:
    for service, data in [
        (SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "boost"}),
        (SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: HVACMode.OFF}),
        (SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "boost"}),
        (SERVICE_SET_PRESET_MODE, {ATTR_PRESET_MODE: "none"}),
        (SERVICE_SET_HVAC_MODE, {ATTR_HVAC_MODE: HVACMode.HEAT}),
    ]:
        await hass.services.async_call(CLIMATE_DOMAIN, service, {ATTR_ENTITY_ID: CLIMATE, **data}, blocking=True)
    assert ws_mock.set_mode.await_count == 5


async def test_live_update_confirming_the_command_replaces_optimistic_state(hass, integration) -> None:
    await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    integration.runtime_data._handle_live(make_home(CH={"temperatureMode": "Off", "localTemperature": 1950}))
    await hass.async_block_till_done()

    climate = hass.states.get(CLIMATE)
    assert climate.state == HVACMode.OFF
    assert climate.attributes["current_temperature"] == 19.5


async def test_stale_live_update_does_not_revert_a_newer_command(hass, integration) -> None:
    for hvac_mode in (HVACMode.HEAT, HVACMode.AUTO):
        await hass.services.async_call(
            CLIMATE_DOMAIN, SERVICE_SET_HVAC_MODE, {ATTR_ENTITY_ID: CLIMATE, ATTR_HVAC_MODE: hvac_mode}, blocking=True
        )
    assert hass.states.get(CLIMATE).state == HVACMode.AUTO

    # The cloud reports the earlier command's result after we've already sent the second.
    integration.runtime_data._handle_live(make_home(CH={"temperatureMode": "Manual"}))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == HVACMode.AUTO

    integration.runtime_data._handle_live(make_home(CH={"temperatureMode": "Auto"}))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == HVACMode.AUTO

    # Once confirmed, later changes (for example from the app) are shown as usual.
    integration.runtime_data._handle_live(make_home(CH={"temperatureMode": "Off"}))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == HVACMode.OFF


async def test_stale_update_for_same_mode_but_old_temperature_is_ignored(hass, integration) -> None:
    await hass.services.async_call(
        CLIMATE_DOMAIN, SERVICE_SET_TEMPERATURE, {ATTR_ENTITY_ID: CLIMATE, ATTR_TEMPERATURE: 21}, blocking=True
    )
    integration.runtime_data._handle_live(make_home(CH={"temperatureMode": "Manual", "heatingSetpoint": 2000}))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 21

    integration.runtime_data._handle_live(make_home(CH={"temperatureMode": "Manual", "heatingSetpoint": 2100}))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).attributes["temperature"] == 21


async def test_unconfirmed_command_stops_overriding_the_cloud_after_the_ttl(hass, integration) -> None:
    await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    coordinator = integration.runtime_data
    for pending in coordinator._pending.values():
        pending.expires = 0

    coordinator._handle_live(make_home(CH={"temperatureMode": "Auto"}))
    await hass.async_block_till_done()
    assert hass.states.get(CLIMATE).state == HVACMode.AUTO
    assert not coordinator._pending


async def _wait_for_polling_to_finish(coordinator) -> None:
    await asyncio.wait_for(coordinator._poll_task, 5)


async def test_polls_until_the_cloud_confirms_the_command(hass, integration, homes_mock) -> None:
    stale, confirmed = [make_home()], [make_home(CH={"temperatureMode": "Off"})]
    homes_mock.side_effect = [stale, stale, confirmed, confirmed]
    calls = homes_mock.await_count
    with patch("custom_components.ideal_halo.coordinator._POLL_INTERVAL", 0.01):
        await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
        await _wait_for_polling_to_finish(integration.runtime_data)

    assert homes_mock.await_count == calls + 3  # two stale reads, then the confirming one
    assert hass.states.get(CLIMATE).state == HVACMode.OFF
    assert not integration.runtime_data._pending


async def test_polling_stops_when_the_cloud_never_confirms(hass, integration, homes_mock) -> None:
    calls = homes_mock.await_count  # the cloud keeps reporting Auto
    with (
        patch("custom_components.ideal_halo.coordinator._POLL_INTERVAL", 0.01),
        patch("custom_components.ideal_halo.coordinator._PENDING_TTL", 0.1),
    ):
        await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
        await _wait_for_polling_to_finish(integration.runtime_data)

    assert 0 < homes_mock.await_count - calls < 40
    assert hass.states.get(CLIMATE).state == HVACMode.AUTO  # what the cloud reports wins


async def test_rapid_commands_share_one_polling_task(hass, integration) -> None:
    coordinator = integration.runtime_data
    await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    first = coordinator._poll_task
    await hass.services.async_call(WATER_HEATER_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: WATER}, blocking=True)
    assert coordinator._poll_task is first


async def test_failed_command_after_ack_refreshes_state(hass, integration, homes_mock) -> None:
    await hass.services.async_call(CLIMATE_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: CLIMATE}, blocking=True)
    assert hass.states.get(CLIMATE).state == HVACMode.OFF

    integration.runtime_data._handle_command_failed("request-id", "failure")
    await _let_background_refresh_run(hass)
    assert hass.states.get(CLIMATE).state == HVACMode.AUTO  # back to what the cloud reports


async def test_disconnected_zone_is_unavailable(hass, integration) -> None:
    integration.runtime_data._handle_live(make_home(DHW={"connectionStatus": False}))
    await hass.async_block_till_done()
    assert hass.states.get(WATER).state == "unavailable"
    assert hass.states.get(CLIMATE).state != "unavailable"


@pytest.mark.parametrize("error", [HaloCommandError("not applied"), HaloConnectionError("down")])
async def test_command_failures_surface_as_ha_errors(hass, integration, ws_mock, error) -> None:
    ws_mock.set_mode.side_effect = error
    with pytest.raises(HomeAssistantError):
        await hass.services.async_call(WATER_HEATER_DOMAIN, SERVICE_TURN_OFF, {ATTR_ENTITY_ID: WATER}, blocking=True)


async def test_invalid_request_surfaces_as_validation_error(hass, integration, ws_mock) -> None:
    ws_mock.set_mode.side_effect = ValueError("Setpoint 40 is outside 5.0-30.0")
    with pytest.raises(ServiceValidationError):
        await hass.services.async_call(
            CLIMATE_DOMAIN, SERVICE_SET_TEMPERATURE, {ATTR_ENTITY_ID: CLIMATE, ATTR_TEMPERATURE: 29}, blocking=True
        )
