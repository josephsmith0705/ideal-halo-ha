"""Whether the system's hardware is online."""

from __future__ import annotations

from homeassistant.components.binary_sensor import BinarySensorDeviceClass, BinarySensorEntity
from homeassistant.const import EntityCategory
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .coordinator import HaloConfigEntry, HaloCoordinator
from .entity import (
    HaloDeviceEntity,
    HaloThermostatEntity,
    home_device_info,
    wiring_centre_device_info,
)


async def async_setup_entry(
    hass: HomeAssistant, entry: HaloConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    entities: list[HaloDeviceEntity] = []
    for home in coordinator.data.values():
        entities.append(HaloHomeConnection(coordinator, home.id))
        entities.extend(
            HaloThermostatConnection(coordinator, home.id, prt_id)
            for prt_id in dict.fromkeys(zone.zone_id[0] for zone in home.zones)
        )
        if "connectionStatus" in (home.raw.get("swc") or {}):
            entities.append(HaloWiringCentreConnection(coordinator, home.id))
    async_add_entities(entities)


class _Connection(BinarySensorEntity):
    _attr_translation_key = "connection"
    _attr_device_class = BinarySensorDeviceClass.CONNECTIVITY
    _attr_entity_category = EntityCategory.DIAGNOSTIC


class HaloHomeConnection(_Connection, HaloDeviceEntity):
    """The boiler's controller (Smart Interface) and its link to the Ideal cloud."""

    def __init__(self, coordinator: HaloCoordinator, home_id: str) -> None:
        super().__init__(coordinator, home_id)
        self._attr_unique_id = f"{home_id}_connection"
        self._attr_device_info = home_device_info(coordinator.data[home_id])

    @property
    def is_on(self) -> bool:
        return self.home.connected


class HaloThermostatConnection(_Connection, HaloThermostatEntity):
    def __init__(self, coordinator: HaloCoordinator, home_id: str, prt_id: str) -> None:
        super().__init__(coordinator, home_id, prt_id)
        self._attr_unique_id = f"{home_id}_{prt_id}_connection"

    @property
    def is_on(self) -> bool:
        return any(zone.connected for zone in self.zones)


class HaloWiringCentreConnection(_Connection, HaloDeviceEntity):
    def __init__(self, coordinator: HaloCoordinator, home_id: str) -> None:
        super().__init__(coordinator, home_id)
        self._attr_unique_id = f"{home_id}_swc_connection"
        self._attr_device_info = wiring_centre_device_info(coordinator.data[home_id])

    @property
    def is_on(self) -> bool:
        return bool(self.home.raw["swc"].get("connectionStatus"))
