"""Central heating as a climate entity."""

from __future__ import annotations

from typing import Any

import voluptuous as vol
from homeassistant.components.climate import (
    ATTR_HVAC_MODE,
    PRESET_BOOST,
    PRESET_NONE,
    ClimateEntity,
    ClimateEntityFeature,
    HVACAction,
    HVACMode,
)
from homeassistant.const import ATTR_TEMPERATURE, UnitOfTemperature
from homeassistant.core import HomeAssistant
from homeassistant.helpers import entity_platform
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback

from .const import (
    ATTR_DURATION,
    DEFAULT_BOOST_MINUTES,
    DEFAULT_HEATING_BOOST_TEMPERATURE,
    SERVICE_BOOST_HEATING,
)
from .coordinator import HaloConfigEntry, HaloCoordinator
from .entity import HaloZoneEntity

_MODE_TO_HVAC = {
    "Auto": HVACMode.AUTO,
    "Manual": HVACMode.HEAT,
    "OverridePlus": HVACMode.HEAT,
    "Off": HVACMode.OFF,
}

# Newer Home Assistant deprecates the un-prefixed temperature names; older versions only know those.
_NATIVE_TEMPERATURE_API = hasattr(ClimateEntity, "native_current_temperature")


async def async_setup_entry(
    hass: HomeAssistant, entry: HaloConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator = entry.runtime_data
    async_add_entities(
        HaloClimate(coordinator, home.id, zone.zone_id)
        for home in coordinator.data.values()
        for zone in home.heating_zones
    )
    entity_platform.async_get_current_platform().async_register_entity_service(
        SERVICE_BOOST_HEATING,
        {
            vol.Optional(ATTR_DURATION, default=DEFAULT_BOOST_MINUTES): vol.All(vol.Coerce(int), vol.Range(min=1)),
            vol.Optional(ATTR_TEMPERATURE, default=DEFAULT_HEATING_BOOST_TEMPERATURE): vol.Coerce(float),
        },
        "async_boost_heating",
    )


class HaloClimate(HaloZoneEntity, ClimateEntity):
    _attr_hvac_modes = [HVACMode.AUTO, HVACMode.HEAT, HVACMode.OFF]
    _attr_preset_modes = [PRESET_NONE, PRESET_BOOST]
    _attr_target_temperature_step = 0.5
    _attr_supported_features = (
        ClimateEntityFeature.TARGET_TEMPERATURE
        | ClimateEntityFeature.PRESET_MODE
        | ClimateEntityFeature.TURN_ON
        | ClimateEntityFeature.TURN_OFF
    )

    if _NATIVE_TEMPERATURE_API:
        _attr_native_temperature_unit = UnitOfTemperature.CELSIUS
        native_current_temperature = property(lambda self: self.zone.current_temperature)
        native_target_temperature = property(lambda self: self.zone.target_temperature)
    else:
        _attr_temperature_unit = UnitOfTemperature.CELSIUS
        current_temperature = property(lambda self: self.zone.current_temperature)
        target_temperature = property(lambda self: self.zone.target_temperature)
    @property
    def min_temp(self) -> float:
        return self.zone.min_temperature or 5.0

    @property
    def max_temp(self) -> float:
        return self.zone.max_temperature or 30.0

    @property
    def hvac_mode(self) -> HVACMode | None:
        return _MODE_TO_HVAC.get(self.zone.mode)

    @property
    def hvac_action(self) -> HVACAction | None:
        if self.hvac_mode is HVACMode.OFF:
            return HVACAction.OFF
        return HVACAction.HEATING if self.zone.flame else HVACAction.IDLE

    @property
    def preset_mode(self) -> str:
        return PRESET_BOOST if self.zone.mode == "OverridePlus" else PRESET_NONE

    @property
    def extra_state_attributes(self) -> dict[str, Any]:
        zone = self.zone
        return {"boost_ends": zone.override_end} if zone.mode == "OverridePlus" else {}

    def _clamp(self, temperature: float) -> float:
        return max(self.min_temp, min(self.max_temp, temperature))

    async def async_set_hvac_mode(self, hvac_mode: HVACMode) -> None:
        if hvac_mode is HVACMode.AUTO:
            await self._async_set_mode("Auto")
        elif hvac_mode is HVACMode.OFF:
            await self._async_set_mode("Off")
        else:
            # Hold the temperature the zone is currently aiming for.
            await self._async_set_mode("Manual", self._clamp(self.target_temperature or self.min_temp))

    async def async_set_temperature(self, **kwargs: Any) -> None:
        if (hvac_mode := kwargs.get(ATTR_HVAC_MODE)) is HVACMode.OFF:
            await self._async_set_mode("Off")
        elif (temperature := kwargs.get(ATTR_TEMPERATURE)) is not None:
            # The app also switches to Manual when you change the temperature.
            await self._async_set_mode("Manual", temperature)
        elif hvac_mode is not None:
            await self.async_set_hvac_mode(hvac_mode)

    async def async_turn_on(self) -> None:
        await self._async_set_mode("Auto")

    async def async_turn_off(self) -> None:
        await self._async_set_mode("Off")

    async def async_set_preset_mode(self, preset_mode: str) -> None:
        if preset_mode == PRESET_BOOST:
            await self.async_boost_heating()
        else:
            await self._async_set_mode("Auto")

    async def async_boost_heating(
        self, duration: int = DEFAULT_BOOST_MINUTES, temperature: float = DEFAULT_HEATING_BOOST_TEMPERATURE
    ) -> None:
        await self._async_set_mode("OverridePlus", self._clamp(temperature), duration)
