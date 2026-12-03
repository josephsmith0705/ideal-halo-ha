"""Hot water as a water_heater entity."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.water_heater import WaterHeaterEntity, WaterHeaterEntityFeature
from homeassistant.const import STATE_OFF, STATE_ON, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import ATTR_DURATION, DEFAULT_BOOST_MINUTES, SERVICE_BOOST_HOT_WATER
from .coordinator import HaloConfigEntry
from .entity import HaloZoneEntity

OPERATION_AUTO = "auto"
OPERATION_BOOST = "boost"

_MODE_TO_OPERATION = {
    "Auto": OPERATION_AUTO,
    "On": STATE_ON,
    "Off": STATE_OFF,
    "OverridePlus": OPERATION_BOOST,
}


async def async_setup_entry(
    hass: HomeAssistant, entry: HaloConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        HaloWaterHeater(coordinator, home.id, home.hot_water_zone.zone_id)
        for home in coordinator.data.values()
        if home.hot_water_zone
    )
    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_BOOST_HOT_WATER,
        {vol.Optional(ATTR_DURATION, default=DEFAULT_BOOST_MINUTES): vol.All(vol.Coerce(int), vol.Range(min=1))},
        "async_boost_hot_water",
    )


class HaloWaterHeater(HaloZoneEntity, WaterHeaterEntity):
    _attr_translation_key = "hot_water"  # display names for the lowercase operation modes
    if hasattr(WaterHeaterEntity, "native_temperature_unit"):
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS
    _attr_operation_list = [STATE_OFF, STATE_ON, OPERATION_AUTO, OPERATION_BOOST]
    _attr_supported_features = WaterHeaterEntityFeature.OPERATION_MODE | WaterHeaterEntityFeature.ON_OFF

    @property
    def current_operation(self) -> str | None:
        return _MODE_TO_OPERATION.get(self.zone.mode)

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        zone = self.zone
        attrs: dict[str, Any] = {"output_on": zone.on, "flame": zone.flame}
        if zone.mode == "OverridePlus":
            attrs["boost_ends"] = zone.override_end
        return attrs

    async def async_set_operation_mode(self, operation_mode: str) -> None:
        if operation_mode == OPERATION_BOOST:
            await self.async_boost_hot_water()
        elif operation_mode == OPERATION_AUTO:
            await self._async_set_mode("Auto")
        elif operation_mode == STATE_ON:
            await self._async_set_mode("On")
        else:
            await self._async_set_mode("Off")

    async def async_turn_on(self, **kwargs: Any) -> None:
        await self._async_set_mode("On")

    async def async_turn_off(self, **kwargs: Any) -> None:
        await self._async_set_mode("Off")

    async def async_boost_hot_water(self, duration: int = DEFAULT_BOOST_MINUTES) -> None:
        await self._async_set_mode("OverridePlus", hold_minutes=duration)
