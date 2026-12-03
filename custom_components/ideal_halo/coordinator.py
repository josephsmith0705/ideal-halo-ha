"""Data coordinator: REST snapshot plus WebSocket pushes."""

from __future__ import annotations

import asyncio
import logging
from dataclasses import dataclass
from datetime import datetime, timedelta

import aiohttp
from homeassistant.config_entries import ConfigEntry
from homeassistant.core import HomeAssistant, callback
from homeassistant.exceptions import ConfigEntryAuthFailed, HomeAssistantError, ServiceValidationError
from homeassistant.helpers.update_coordinator import DataUpdateCoordinator, UpdateFailed
from homeassistant.util import dt as dt_util

from .api import HaloApi, HaloApiError, Home, Zone
from .auth import HaloAuthError, InvalidAuth
from .const import DOMAIN, SCAN_INTERVAL_MINUTES
from .ws import HaloCommandError, HaloConnectionError, HaloWebSocket

_LOGGER = logging.getLogger(__name__)

# While a command is unconfirmed, re-read every device's state this often (seconds).
_POLL_INTERVAL = 3
# Seconds to keep showing a commanded mode while the cloud still reports the previous one.
_PENDING_TTL = 30

type HaloConfigEntry = ConfigEntry[HaloCoordinator]


@dataclass
class _PendingCommand:
    mode: str
    setpoint: float | None
    hold_minutes: int | None
    issued: datetime
    expires: float  # event loop time

    def confirmed_by(self, zone: Zone) -> bool:
        if zone.mode != self.mode:
            return False
        if self.setpoint is None or zone.target_temperature is None:
            return True
        return round(self.setpoint * 100) == round(zone.target_temperature * 100)


class HaloCoordinator(DataUpdateCoordinator[dict[str, Home]]):
    config_entry: HaloConfigEntry

    def __init__(
        self,
        hass: HomeAssistant,
        entry: HaloConfigEntry,
        api: HaloApi,
        session: aiohttp.ClientSession,
    ) -> None:
        super().__init__(
            hass,
            _LOGGER,
            config_entry=entry,
            name=DOMAIN,
            update_interval=timedelta(minutes=SCAN_INTERVAL_MINUTES),
        )
        self.api = api
        self._pending: dict[tuple[str, int], _PendingCommand] = {}
        self._poll_task: asyncio.Task[None] | None = None
        self.ws = HaloWebSocket(session, api, self._handle_live, on_command_failed=self._handle_command_failed)

    def _reconcile(self, home: Home) -> Home:
        """Overlay commands the cloud hasn't caught up with, so older updates can't undo them."""
        now = self.hass.loop.time()
        for zone in home.zones:
            pending = self._pending.get(zone.zone_id)
            if pending is None:
                continue
            if pending.confirmed_by(zone) or now >= pending.expires:
                del self._pending[zone.zone_id]
            else:
                zone = zone.apply_command(pending.mode, pending.setpoint, pending.hold_minutes, pending.issued)
                home = home.with_zone(zone)
        return home

    async def _async_update_data(self) -> dict[str, Home]:
        try:
            homes = await self.api.get_homes()
        except InvalidAuth as err:
            raise ConfigEntryAuthFailed(str(err)) from err
        except (HaloApiError, HaloAuthError, aiohttp.ClientError, asyncio.TimeoutError) as err:
            raise UpdateFailed(f"Error fetching Halo data: {err}") from err
        return {home.id: self._reconcile(home) for home in homes}

    @callback
    def _handle_live(self, home: Home) -> None:
        if self.data is not None:
            self.async_set_updated_data({**self.data, home.id: self._reconcile(home)})

    @callback
    def _handle_command_failed(self, request_id: str, outcome: str) -> None:
        # Drop the optimistic state shown after the command.
        self._pending.clear()
        self.config_entry.async_create_background_task(self.hass, self.async_refresh(), f"{DOMAIN}_refresh_after_failure")

    async def async_run_websocket(self) -> None:
        try:
            await self.ws.run()
        except InvalidAuth:
            self.config_entry.async_start_reauth(self.hass)

    async def async_set_mode(
        self,
        home_id: str,
        zone: Zone,
        mode: str,
        setpoint: float | None = None,
        hold_minutes: int | None = None,
    ) -> None:
        home = self.data[home_id]
        try:
            await self.ws.set_mode(home, zone, mode, setpoint, hold_minutes)
        except ValueError as err:
            raise ServiceValidationError(str(err)) from err
        except (HaloCommandError, HaloConnectionError) as err:
            raise HomeAssistantError(f"Ideal Halo command failed: {err}") from err

        # Show the change straight away; the cloud's live update follows a few seconds later.
        self._pending[zone.zone_id] = _PendingCommand(
            mode, setpoint, hold_minutes, dt_util.utcnow(), self.hass.loop.time() + _PENDING_TTL
        )
        if (current := self.data.get(home_id)) is not None:
            self.async_set_updated_data({**self.data, home_id: self._reconcile(current)})
        if self._poll_task is None or self._poll_task.done():
            self._poll_task = self.config_entry.async_create_background_task(
                self.hass, self._poll_until_confirmed(), f"{DOMAIN}_poll_after_command"
            )

    async def _poll_until_confirmed(self) -> None:
        """Re-read all devices until every commanded change shows up in the cloud's state or times out."""
        while self._pending:
            await asyncio.sleep(_POLL_INTERVAL)
            await self.async_refresh()
