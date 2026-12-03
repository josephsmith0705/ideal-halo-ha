"""Shared bases for Ideal Halo entities."""

from __future__ import annotations

from typing import Any

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Home, Zone
from .const import DOMAIN
from .coordinator import HaloCoordinator

MANUFACTURER = "Ideal Heating"


def home_device_info(home: Home) -> DeviceInfo:
    return DeviceInfo(
        identifiers={(DOMAIN, home.id)},
        name=home.name,
        manufacturer=MANUFACTURER,
        model=home.raw.get("type"),
        serial_number=home.serial_number,
        sw_version=home.raw.get("si", {}).get("firmwareVersionSi"),
    )


def thermostat_device_info(home: Home, prt_id: str) -> DeviceInfo:
    zones = [z for z in home.zones if z.zone_id[0] == prt_id]
    # Only the heating zone carries the thermostat's model and firmware.
    zone = next((z for z in zones if z.type == "CH"), zones[0])
    return DeviceInfo(
        identifiers={(DOMAIN, f"{home.id}_{prt_id}")},
        name=f"{zone.name} thermostat",
        manufacturer=MANUFACTURER,
        model=zone.raw.get("modelIdentifier"),
        sw_version=zone.raw.get("firmwareVersionPrt"),
        via_device=(DOMAIN, home.id),
    )


def wiring_centre_device_info(home: Home) -> DeviceInfo | None:
    swc = home.raw.get("swc")
    if not swc:
        return None
    return DeviceInfo(
        identifiers={(DOMAIN, f"{home.id}_swc")},
        name="Smart wiring centre",
        manufacturer=MANUFACTURER,
        model=swc.get("modelIdentifier"),
        sw_version=swc.get("firmwareVersionSwcZ"),
        via_device=(DOMAIN, home.id),
    )


class HaloZoneEntity(CoordinatorEntity[HaloCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: HaloCoordinator, home_id: str, zone_id: tuple[str, int]) -> None:
        super().__init__(coordinator)
        self._home_id = home_id
        self._zone_id = zone_id
        self._attr_unique_id = f"{home_id}_{zone_id[0]}_{zone_id[1]}"
        self._attr_device_info = home_device_info(coordinator.data[home_id])

    @property
    def home(self) -> Home | None:
        return self.coordinator.data.get(self._home_id)

    @property
    def zone(self) -> Zone | None:
        home = self.home
        return next((z for z in home.zones if z.zone_id == self._zone_id), None) if home else None

    @property
    def name(self) -> str | None:
        zone = self.zone
        return zone.name if zone else None

    @property
    def available(self) -> bool:
        home, zone = self.home, self.zone
        return super().available and home is not None and zone is not None and home.connected and zone.connected

    async def _async_set_mode(self, mode: str, setpoint: float | None = None, hold_minutes: int | None = None) -> None:
        await self.coordinator.async_set_mode(self._home_id, self.zone, mode, setpoint, hold_minutes)


class HaloDeviceEntity(CoordinatorEntity[HaloCoordinator]):
    """A piece of the system's hardware; stays available while that hardware is offline so it can say so."""

    _attr_has_entity_name = True

    def __init__(self, coordinator: HaloCoordinator, home_id: str) -> None:
        super().__init__(coordinator)
        self._home_id = home_id

    @property
    def home(self) -> Home | None:
        return self.coordinator.data.get(self._home_id)

    @property
    def available(self) -> bool:
        return super().available and self.home is not None


class HaloThermostatEntity(HaloDeviceEntity):
    """The room thermostat; its heating and hot water zones share one device (the same prtId)."""

    def __init__(self, coordinator: HaloCoordinator, home_id: str, prt_id: str) -> None:
        super().__init__(coordinator, home_id)
        self._prt_id = prt_id
        self._attr_device_info = thermostat_device_info(coordinator.data[home_id], prt_id)

    @property
    def zones(self) -> list[Zone]:
        home = self.home
        return [z for z in home.zones if z.zone_id[0] == self._prt_id] if home else []

    def raw_value(self, key: str) -> Any:
        return next((z.raw[key] for z in self.zones if z.raw.get(key) is not None), None)
