"""Ideal Halo integration."""

from __future__ import annotations

import asyncio

import aiohttp
from homeassistant.const import Platform
from homeassistant.core import HomeAssistant
from homeassistant.exceptions import ConfigEntryAuthFailed, ConfigEntryNotReady
from homeassistant.helpers import device_registry as dr
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HaloApi
from .auth import CognitoAuth, HaloAuthError, InvalidAuth
from .const import CONF_REFRESH_TOKEN, DOMAIN
from .coordinator import HaloConfigEntry, HaloCoordinator
from .entity import home_device_info

PLATFORMS = [Platform.BINARY_SENSOR, Platform.CALENDAR, Platform.CLIMATE, Platform.SENSOR, Platform.WATER_HEATER]


async def async_setup_entry(hass: HomeAssistant, entry: HaloConfigEntry) -> bool:
    session = async_get_clientsession(hass)
    auth = CognitoAuth(session)
    try:
        tokens = await auth.refresh(entry.data[CONF_REFRESH_TOKEN])
    except InvalidAuth as err:
        raise ConfigEntryAuthFailed(str(err)) from err
    except (HaloAuthError, aiohttp.ClientError, asyncio.TimeoutError) as err:
        raise ConfigEntryNotReady(f"Cannot reach Ideal Halo: {err}") from err

    coordinator = HaloCoordinator(hass, entry, HaloApi(session, auth, tokens), session)
    await coordinator.async_config_entry_first_refresh()
    entry.runtime_data = coordinator
    entry.async_create_background_task(hass, coordinator.async_run_websocket(), f"{DOMAIN}_websocket")

    # Sub-devices (thermostat, wiring centre) point at this one, so it must exist before the platforms load.
    registry = dr.async_get(hass)
    for home in coordinator.data.values():
        registry.async_get_or_create(config_entry_id=entry.entry_id, **home_device_info(home))

    await hass.config_entries.async_forward_entry_setups(entry, PLATFORMS)
    return True


async def async_unload_entry(hass: HomeAssistant, entry: HaloConfigEntry) -> bool:
    return await hass.config_entries.async_unload_platforms(entry, PLATFORMS)
