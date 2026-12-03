"""Thermostat battery, radio signal and connectivity diagnostics."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import pytest
from homeassistant.core import HomeAssistant
from homeassistant.helpers import device_registry as dr

from custom_components.ideal_halo.const import DOMAIN

from .conftest import make_home, make_tokens

BATTERY = "sensor.zone_1_thermostat_battery_level"
SIGNAL = "sensor.zone_1_thermostat_signal_strength"
HOME_CONNECTION = "binary_sensor.kitchen_boiler_connection"
THERMOSTAT_CONNECTION = "binary_sensor.zone_1_thermostat_connection"
WIRING_CONNECTION = "binary_sensor.smart_wiring_centre_connection"

THERMOSTAT = {
    "lastMessageRssi": -52,
    "connectionStrength": "OK",
    "firmwareVersionPrt": "5.09",
    "batteryLevel": "high",
}
SWC = {"deviceId": "swc-1", "connectionStatus": True, "modelIdentifier": "SWC2", "firmwareVersionSwcZ": "1.02"}


@pytest.fixture
def homes_mock(homes_mock):
    homes_mock.return_value = [make_home({"swc": SWC}, CH=THERMOSTAT)]
    return homes_mock


async def test_battery_level_is_reported_as_the_cloud_describes_it(hass: HomeAssistant, integration) -> None:
    assert hass.states.get(BATTERY).state == "high"

    integration.runtime_data._handle_live(make_home({"swc": SWC}, CH={**THERMOSTAT, "batteryLevel": "low"}))
    await hass.async_block_till_done()
    assert hass.states.get(BATTERY).state == "low"


async def test_signal_strength_is_a_dbm_diagnostic(hass: HomeAssistant, integration) -> None:
    state = hass.states.get(SIGNAL)
    assert state.state == "-52"
    assert state.attributes["device_class"] == "signal_strength"
    assert state.attributes["unit_of_measurement"] == "dBm"
    assert state.attributes["connection_strength"] == "OK"


async def test_connectivity_sensors_report_each_part_online(hass: HomeAssistant, integration) -> None:
    for entity_id in (HOME_CONNECTION, THERMOSTAT_CONNECTION, WIRING_CONNECTION):
        state = hass.states.get(entity_id)
        assert state.state == "on", entity_id
        assert state.attributes["device_class"] == "connectivity"


async def test_offline_hardware_reads_off_while_controls_become_unavailable(hass: HomeAssistant, integration) -> None:
    offline = {"connectionStatus": False}
    integration.runtime_data._handle_live(
        make_home({"connectedDevice": False, "swc": {**SWC, "connectionStatus": False}}, CH={**THERMOSTAT, **offline}, DHW=offline)
    )
    await hass.async_block_till_done()

    for entity_id in (HOME_CONNECTION, THERMOSTAT_CONNECTION, WIRING_CONNECTION):
        assert hass.states.get(entity_id).state == "off", entity_id
    assert hass.states.get(BATTERY).state == "high"  # last known value rather than unavailable
    assert hass.states.get("climate.kitchen_boiler_zone_1").state == "unavailable"


async def test_thermostat_and_wiring_centre_are_devices_of_the_boiler(hass: HomeAssistant, integration) -> None:
    registry = dr.async_get(hass)
    boiler = registry.async_get_device(identifiers={(DOMAIN, "aabbccddeeff")})
    thermostat = registry.async_get_device(identifiers={(DOMAIN, "aabbccddeeff_001122334455667788")})
    wiring = registry.async_get_device(identifiers={(DOMAIN, "aabbccddeeff_swc")})

    assert thermostat.name == "Zone 1 thermostat"
    assert thermostat.model == "ELBSingleCHHW"
    assert thermostat.sw_version == "5.09"
    assert wiring.name == "Smart wiring centre"
    assert wiring.sw_version == "1.02"
    assert thermostat.via_device_id == boiler.id
    assert wiring.via_device_id == boiler.id


async def test_no_wiring_centre_means_no_wiring_centre_entities(hass: HomeAssistant, mock_entry, ws_mock, homes_mock) -> None:
    homes_mock.return_value = [make_home(CH=THERMOSTAT)]
    mock_entry.add_to_hass(hass)
    with (
        patch("custom_components.ideal_halo.CognitoAuth.refresh", AsyncMock(return_value=make_tokens())),
        patch("custom_components.ideal_halo.coordinator.HaloWebSocket", return_value=ws_mock),
    ):
        assert await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
        assert hass.states.get(WIRING_CONNECTION) is None
        await hass.config_entries.async_unload(mock_entry.entry_id)
