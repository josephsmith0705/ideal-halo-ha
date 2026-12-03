"""Thermostat battery level and radio signal."""

from __future__ import annotations

from typing import Any

from homeassistant.components.sensor import SensorDeviceClass, SensorEntity, SensorStateClass
from homeassistant.const import SIGNAL_STRENGTH_DECIBELS_MILLIWATT, EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HaloConfigEntry, HaloCoordinator
from .entity import HaloThermostatEntity


async def async_setup_entry(
    hass: HomeAssistant, entry: HaloConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[HaloThermostatEntity] = []
    for home in coordinator.data.values():
        for prt_id in dict.fromkeys(zone.zone_id[0] for zone in home.zones):
            zones = [zone for zone in home.zones if zone.zone_id[0] == prt_id]
            if any(zone.raw.get("batteryLevel") is not None for zone in zones):
                entities.append(HaloBatteryLevel(coordinator, home.id, prt_id))
            if any(zone.raw.get("lastMessageRssi") is not None for zone in zones):
                entities.append(HaloSignalStrength(coordinator, home.id, prt_id))
    async_add_entities(entities)


class HaloBatteryLevel(HaloThermostatEntity, SensorEntity):
    """The cloud reports a coarse level such as "high", not a percentage."""

    _attr_translation_key = "battery_level"
    _attr_entity_category = EntityCategory.DIAGNOSTIC
    _attr_icon = "mdi:battery"

    def __init__(self, coordinator: HaloCoordinator, home_id: str, prt_id: str) -> None:
        super().__init__(coordinator, home_id, prt_id)
        self._attr_unique_id = f"{home_id}_{prt_id}_battery_level"

    @property
    def native_value(self) -> str | None:
        return self.raw_value("batteryLevel")


class HaloSignalStrength(HaloThermostatEntity, SensorEntity):
    _attr_translation_key = "signal_strength"
    _attr_device_class = SensorDeviceClass.SIGNAL_STRENGTH
    _attr_native_unit_of_measurement = SIGNAL_STRENGTH_DECIBELS_MILLIWATT
    _attr_state_class = SensorStateClass.MEASUREMENT
    _attr_entity_category = EntityCategory.DIAGNOSTIC

    def __init__(self, coordinator: HaloCoordinator, home_id: str, prt_id: str) -> None:
        super().__init__(coordinator, home_id, prt_id)
        self._attr_unique_id = f"{home_id}_{prt_id}_signal_strength"

    @property
    def native_value(self) -> int | None:
        return self.raw_value("lastMessageRssi")

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        quality = self.raw_value("connectionStrength")
        return {"connection_strength": quality} if quality is not None else {}
