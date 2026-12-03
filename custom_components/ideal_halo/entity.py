"""Shared base for Ideal Halo zone entities."""

from __future__ import annotations

from homeassistant.helpers.device_registry import DeviceInfo
from homeassistant.helpers.update_coordinator import CoordinatorEntity

from .api import Home, Zone
from .const import DOMAIN
from .coordinator import HaloCoordinator


class HaloZoneEntity(CoordinatorEntity[HaloCoordinator]):
    _attr_has_entity_name = True

    def __init__(self, coordinator: HaloCoordinator, home_id: str, zone_id: tuple[str, int]) -> None:
        super().__init__(coordinator)
        self._home_id = home_id
        self._zone_id = zone_id
        self._attr_unique_id = f"{home_id}_{zone_id[0]}_{zone_id[1]}"
        home = coordinator.data[home_id]
        self._attr_device_info = DeviceInfo(
            identifiers={(DOMAIN, home_id)},
            name=home.name,
            manufacturer="Ideal Heating",
            model=home.raw.get("type"),
            serial_number=home.serial_number,
            sw_version=home.raw.get("si", {}).get("firmwareVersionSi"),
        )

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
