"""Real-time WebSocket client for Ideal Halo: state pushes and control commands."""

from __future__ import annotations

import asyncio
import json
import logging
import uuid
from collections.abc import Callable
from typing import Any

import aiohttp

from .api import HaloApi, Home, Zone
from .const import APP_VERSION, WS_URL

_LOGGER = logging.getLogger(__name__)

HEATING_MODES = frozenset({"Auto", "Off", "Manual", "OverridePlus"})  # OverridePlus is the boost
HOT_WATER_MODES = frozenset({"Auto", "Off", "On", "OverridePlus"})  # OverridePlus is the boost


class HaloConnectionError(Exception):
    """The WebSocket is not connected or dropped mid-command."""


class HaloCommandError(Exception):
    """The Halo cloud rejected a command or did not confirm it in time."""


class HaloWebSocket:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        api: HaloApi,
        on_home: Callable[[Home], None],
        *,
        url: str = WS_URL,
        device_token: str | None = None,
        on_command_failed: Callable[[str, str], None] | None = None,
        command_timeout: float = 10.0,
        keepalive_interval: float = 240.0,
        reconnect_delay: float = 1.0,
        max_reconnect_delay: float = 60.0,
    ) -> None:
        self._session = session
        self._api = api
        self._on_home = on_home
        self._on_command_failed = on_command_failed
        self._url = url
        self._device_token = device_token
        self._command_timeout = command_timeout
        self._keepalive_interval = keepalive_interval
        self._reconnect_delay = reconnect_delay
        self._max_reconnect_delay = max_reconnect_delay
        self._ws: aiohttp.ClientWebSocketResponse | None = None
        self._acks: dict[str, asyncio.Future[None]] = {}
        # request id -> (zone key, sequence number) until the boiler reports an outcome.
        self._inflight: dict[str, tuple[tuple[str, int], int]] = {}
        self._latest_seq: dict[tuple[str, int], int] = {}
        self._seq = 0

    @property
    def connected(self) -> bool:
        return self._ws is not None and not self._ws.closed

    async def run(self) -> None:
        """Stay connected until cancelled; raises InvalidAuth if the refresh token is rejected."""
        delay = self._reconnect_delay
        while True:
            try:
                ws = await self._open()
                delay = self._reconnect_delay
                await self._listen(ws)
            except (aiohttp.ClientError, asyncio.TimeoutError) as err:
                _LOGGER.warning("Halo WebSocket error, reconnecting: %r", err)
            finally:
                if self._ws is not None and not self._ws.closed:
                    await self._ws.close()
                self._drop()
            await asyncio.sleep(delay)
            delay = min(delay * 2, self._max_reconnect_delay)

    async def _open(self) -> aiohttp.ClientWebSocketResponse:
        id_token = await self._api.get_id_token()
        ws = await self._session.ws_connect(self._url, params={"token": id_token}, heartbeat=30)
        self._ws = ws
        _LOGGER.debug("Halo WebSocket connected")
        # The official app sends this on connect/foreground.
        await self._send_active(ws)
        return ws

    @staticmethod
    async def _send_active(ws: aiohttp.ClientWebSocketResponse) -> None:
        await ws.send_str(json.dumps({"action": "active", "meta": {"appVersion": APP_VERSION}}))

    async def _keepalive(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        """Re-announce ourselves so an idle connection isn't dropped or deprioritised by the cloud."""
        try:
            while True:
                await asyncio.sleep(self._keepalive_interval)
                await self._send_active(ws)
        except (ConnectionError, aiohttp.ClientError):
            return

    async def _listen(self, ws: aiohttp.ClientWebSocketResponse) -> None:
        keepalive = asyncio.create_task(self._keepalive(ws))
        try:
            async for msg in ws:
                if msg.type != aiohttp.WSMsgType.TEXT:
                    continue
                try:
                    data = json.loads(msg.data)
                except ValueError:
                    _LOGGER.debug("Ignoring non-JSON WebSocket frame")
                    continue
                if isinstance(data, dict):
                    self._handle(data)
        finally:
            keepalive.cancel()
        _LOGGER.debug("Halo WebSocket closed by server (code=%s)", ws.close_code)

    def _drop(self) -> None:
        self._ws = None
        for future in self._acks.values():
            if not future.done():
                future.set_exception(HaloConnectionError("WebSocket disconnected"))
        self._acks.clear()
        self._inflight.clear()

    def _handle(self, data: dict[str, Any]) -> None:
        if data.get("command") == "live" and isinstance(data.get("home"), dict):
            try:
                home = Home.from_attributes(data["home"]["id"], data["home"])
                self._on_home(home)
            except Exception:  # noqa: BLE001 - a bad frame must not kill the listener
                _LOGGER.exception("Failed to process live update")
        elif data.get("command") == "desiredState":
            for goal in data.get("goals", []):
                self._ack(goal.get("clientRequestId"))
            for result in data.get("resolved", []):
                request_id = result.get("clientRequestId")
                self._ack(request_id)
                self._resolve(request_id, result.get("outcome"))
        elif data.get("type") == "commandStatus":
            if data.get("status") == "ack":
                self._ack(data.get("requestId"))
            else:
                self._reject(data.get("requestId"), str(data.get("status")))

    def _ack(self, request_id: str | None) -> None:
        future = self._acks.pop(request_id, None) if request_id else None
        if future is not None and not future.done():
            future.set_result(None)

    def _reject(self, request_id: str | None, status: str) -> None:
        future = self._acks.pop(request_id, None) if request_id else None
        self._inflight.pop(request_id, None)
        if future is not None and not future.done():
            future.set_exception(HaloCommandError(f"Command rejected: {status}"))

    def _resolve(self, request_id: str | None, outcome: str | None) -> None:
        entry = self._inflight.pop(request_id, None) if request_id else None
        if entry is None or outcome == "success":
            return
        zone_key, seq = entry
        if outcome == "superseded" and self._latest_seq.get(zone_key, 0) > seq:
            _LOGGER.debug("Command %s replaced by a newer one for the same zone", request_id)
            return
        _LOGGER.warning("Halo command %s was not applied: %s", request_id, outcome)
        if self._on_command_failed:
            self._on_command_failed(request_id, str(outcome))

    async def set_mode(
        self,
        home: Home,
        zone: Zone,
        mode: str,
        setpoint: float | None = None,
        hold_minutes: int | None = None,
    ) -> None:
        """Send a mode command and return once the cloud acknowledges it.

        The boiler can take seconds to apply it; a failure after the ack is reported via on_command_failed.
        Heating Manual needs a setpoint (deg C); boost (OverridePlus) needs hold_minutes, plus a setpoint for heating.
        """
        data = self._build_command(home, zone, mode, setpoint, hold_minutes)
        request_id = data["requestId"]
        zone_key = (data["prtId"], data["endpointId"])
        frame: dict[str, Any] = {"action": "siDesiredMode", "data": data, "meta": {"appVersion": APP_VERSION}}
        if self._device_token:
            frame["deviceToken"] = self._device_token

        self._seq += 1
        seq = self._seq
        self._latest_seq[zone_key] = seq

        ws = self._ws if self.connected else await self._wait_connected()
        for attempt in (1, 2):
            future: asyncio.Future[None] = asyncio.get_running_loop().create_future()
            self._acks[request_id] = future
            self._inflight[request_id] = (zone_key, seq)
            try:
                await ws.send_str(json.dumps(frame))
                await asyncio.wait_for(future, self._command_timeout)
                return
            except (asyncio.TimeoutError, HaloConnectionError, ConnectionError) as err:
                self._inflight.pop(request_id, None)
                if attempt == 2:
                    if isinstance(err, asyncio.TimeoutError):
                        raise HaloCommandError("Timed out waiting for the cloud to acknowledge the command") from err
                    raise HaloConnectionError("WebSocket disconnected") from err
                # A connection that goes quiet can look healthy; start afresh and resend with the same id.
                _LOGGER.warning("No acknowledgement from Halo (%r); reconnecting and retrying once", err)
                ws = await self._reconnect(ws)
            finally:
                self._acks.pop(request_id, None)

    async def _wait_connected(self, replacing: aiohttp.ClientWebSocketResponse | None = None):
        loop = asyncio.get_running_loop()
        deadline = loop.time() + self._command_timeout
        while loop.time() < deadline:
            if self.connected and self._ws is not replacing:
                return self._ws
            await asyncio.sleep(0.05)
        raise HaloConnectionError("WebSocket is not connected")

    async def _reconnect(self, stale: aiohttp.ClientWebSocketResponse):
        """Close the stale socket so run() reopens it, and return the new one."""
        if not stale.closed:
            await stale.close()
        return await self._wait_connected(replacing=stale)

    @staticmethod
    def _build_command(
        home: Home, zone: Zone, mode: str, setpoint: float | None, hold_minutes: int | None = None
    ) -> dict[str, Any]:
        allowed = HEATING_MODES if zone.type == "CH" else HOT_WATER_MODES
        if mode not in allowed:
            raise ValueError(f"Mode {mode!r} is not valid for a {zone.type} zone")

        data: dict[str, Any] = {
            "siId": home.id,
            "prtId": zone.zone_id[0],
            "endpointId": zone.zone_id[1],
            "requestId": str(uuid.uuid4()),
            "mode": mode,
        }
        if zone.type == "CH" and mode in ("Manual", "OverridePlus"):
            if setpoint is None:
                raise ValueError(f"{mode} heating needs a setpoint")
            low, high = zone.min_temperature, zone.max_temperature
            if (low is not None and setpoint < low) or (high is not None and setpoint > high):
                raise ValueError(f"Setpoint {setpoint} is outside {low}-{high}")
            data["setpoint"] = round(setpoint * 100)
        elif setpoint is not None:
            raise ValueError("A setpoint is only valid for Manual or heating boost")
        if mode == "OverridePlus":
            if hold_minutes is None or hold_minutes <= 0:
                raise ValueError("Boost needs a positive hold_minutes")
            data["holdDuration"] = int(hold_minutes)
        elif hold_minutes is not None:
            raise ValueError("hold_minutes is only valid for boost")
        return data
