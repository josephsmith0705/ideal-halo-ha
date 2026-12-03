"""WebSocket client behaviour against a fake Halo server that replays the captured frame sequence."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.ideal_halo.api import HaloApi, Home
from custom_components.ideal_halo.auth import Tokens
from custom_components.ideal_halo.const import APP_VERSION
from custom_components.ideal_halo.ws import HaloCommandError, HaloConnectionError, HaloWebSocket

ATTRS = json.loads((Path(__file__).parent / "fixtures" / "homes.json").read_text())["data"][0]["attributes"]
HOME_ID = "aabbccddeeff"
HOME = Home.from_attributes(HOME_ID, ATTRS)
HEATING = HOME.heating_zones[0]
HOT_WATER = HOME.hot_water_zone


class StubAuth:
    async def refresh(self, refresh_token):
        return Tokens("a", "id-fresh", refresh_token, time.time() + 3600)


class FakeServer:
    """Mimics the captured server sequence: ack, desiredState goal, result, live, resolved."""

    def __init__(self, outcome: str = "success", respond: bool = True) -> None:
        self.outcome = outcome
        self.respond = respond
        self.ack_status = "ack"
        self.supersede = False  # never resolve; a newer command supersedes the previous one
        self._held: str | None = None
        self.tokens: list[str] = []
        self.received: list[dict] = []
        self.close_first_connection = False
        self.ignore_commands_on_first_connection = False  # a connection that looks healthy but is deaf
        self._connections = 0

    async def handler(self, request: web.Request) -> web.WebSocketResponse:
        self.tokens.append(request.query.get("token", ""))
        self._connections += 1
        connection = self._connections
        ws = web.WebSocketResponse()
        await ws.prepare(request)
        if self.close_first_connection and self._connections == 1:
            await ws.close()
            return ws

        async for msg in ws:
            frame = json.loads(msg.data)
            self.received.append(frame)
            if frame["action"] == "active":
                await ws.send_json({"command": "live", "reason": "live", "home": {"id": HOME_ID, **ATTRS}})
            elif frame["action"] == "siDesiredMode" and self.respond:
                if self.ignore_commands_on_first_connection and connection == 1:
                    continue
                rid = frame["data"]["requestId"]
                await ws.send_json({"type": "commandStatus", "status": self.ack_status, "messageId": "m", "requestId": rid})
                if self.ack_status != "ack":
                    continue
                goal = {"kind": "control", "clientRequestId": rid, **{
                    k: frame["data"][k] for k in ("prtId", "endpointId", "mode")}}
                await ws.send_json({"command": "desiredState", "stateVersion": 1, "goals": [goal], "resolved": []})
                if self.supersede:
                    if self._held:
                        resolved = [{"clientRequestId": self._held, "outcome": "superseded"}]
                        await ws.send_json({"command": "desiredState", "stateVersion": 2, "goals": [goal], "resolved": resolved})
                    self._held = rid
                    continue
                await ws.send_json({"requestId": "srv", "state": "complete", "command": "setPrtModeAuto", "reason": ""})
                await ws.send_json(
                    {
                        "command": "desiredState",
                        "stateVersion": 3,
                        "goals": [],
                        "resolved": [{"clientRequestId": rid, "outcome": self.outcome}],
                    }
                )
        return ws


def _scenario(server: FakeServer, scenario, **ws_kwargs):
    async def go():
        app = web.Application()
        app.router.add_get("/", server.handler)
        homes: list[Home] = []
        async with TestServer(app) as srv, aiohttp.ClientSession() as session:
            api = HaloApi(session, StubAuth(), Tokens("a", "id-initial", "r", time.time() + 3600))
            client = HaloWebSocket(session, api, homes.append, url=str(srv.make_url("/")), **ws_kwargs)
            task = asyncio.create_task(client.run())
            try:
                for _ in range(100):
                    if client.connected and homes:
                        break
                    await asyncio.sleep(0.02)
                return await scenario(client, homes)
            finally:
                task.cancel()
                with pytest.raises(asyncio.CancelledError):
                    await task

    return asyncio.run(go())


def test_connect_sends_active_and_delivers_live_state():
    server = FakeServer()

    async def scenario(client, homes):
        assert homes[0].id == HOME_ID
        assert homes[0].hot_water_zone.on is True

    _scenario(server, scenario)
    assert server.tokens == ["id-initial"]
    assert server.received[0] == {"action": "active", "meta": {"appVersion": APP_VERSION}}


def test_manual_heating_command_matches_captured_frame():
    server = FakeServer()

    async def scenario(client, homes):
        await client.set_mode(HOME, HEATING, "Manual", 20.5)

    _scenario(server, scenario)
    frame = server.received[-1]
    assert set(frame) == {"action", "data", "meta"}  # deviceToken omitted unless configured
    assert frame["action"] == "siDesiredMode"
    assert frame["meta"] == {"appVersion": APP_VERSION}
    data = frame["data"]
    assert set(data) == {"siId", "prtId", "endpointId", "requestId", "mode", "setpoint"}
    assert (data["siId"], data["prtId"], data["endpointId"]) == (HOME_ID, "001122334455667788", 5)
    assert (data["mode"], data["setpoint"]) == ("Manual", 2050)


def test_hot_water_command_has_no_setpoint_and_includes_device_token():
    server = FakeServer()

    async def scenario(client, homes):
        await client.set_mode(HOME, HOT_WATER, "Off")

    _scenario(server, scenario, device_token="tok")
    frame = server.received[-1]
    assert frame["deviceToken"] == "tok"
    assert frame["data"]["endpointId"] == 6
    assert "setpoint" not in frame["data"]


def test_hot_water_boost_matches_captured_frame():
    server = FakeServer()

    async def scenario(client, homes):
        await client.set_mode(HOME, HOT_WATER, "OverridePlus", hold_minutes=120)

    _scenario(server, scenario)
    data = server.received[-1]["data"]
    assert set(data) == {"siId", "prtId", "endpointId", "requestId", "mode", "holdDuration"}
    assert (data["endpointId"], data["mode"], data["holdDuration"]) == (6, "OverridePlus", 120)


def test_heating_boost_matches_captured_frame():
    server = FakeServer()

    async def scenario(client, homes):
        await client.set_mode(HOME, HEATING, "OverridePlus", setpoint=22, hold_minutes=120)

    _scenario(server, scenario)
    data = server.received[-1]["data"]
    assert set(data) == {"siId", "prtId", "endpointId", "requestId", "mode", "setpoint", "holdDuration"}
    assert (data["endpointId"], data["mode"], data["setpoint"], data["holdDuration"]) == (5, "OverridePlus", 2200, 120)


@pytest.mark.parametrize(
    ("zone", "mode", "hold"),
    [
        (HOT_WATER, "OverridePlus", None),  # boost needs a duration
        (HOT_WATER, "OverridePlus", 0),
        (HOT_WATER, "On", 30),  # duration only valid for boost
        (HEATING, "OverridePlus", 30),  # heating boost also needs a setpoint
    ],
)
def test_invalid_boost_commands_are_rejected(zone, mode, hold):
    server = FakeServer()

    async def scenario(client, homes):
        with pytest.raises(ValueError):
            await client.set_mode(HOME, zone, mode, hold_minutes=hold)

    _scenario(server, scenario)
    assert [f["action"] for f in server.received] == ["active"]


def test_set_mode_returns_after_ack_without_waiting_for_the_boiler():
    server = FakeServer()
    server.supersede = True  # the boiler never reports an outcome

    async def scenario(client, homes):
        await asyncio.wait_for(client.set_mode(HOME, HOT_WATER, "On"), 1)

    _scenario(server, scenario)


def test_failure_after_ack_is_reported_via_callback():
    server = FakeServer(outcome="failure")
    failures: list[tuple[str, str]] = []

    async def scenario(client, homes):
        await client.set_mode(HOME, HOT_WATER, "On")
        await asyncio.sleep(0.2)

    _scenario(server, scenario, on_command_failed=lambda rid, outcome: failures.append((rid, outcome)))
    assert [outcome for _, outcome in failures] == ["failure"]
    assert failures[0][0] == server.received[-1]["data"]["requestId"]


def test_command_replaced_by_newer_one_is_not_a_failure():
    server = FakeServer()
    server.supersede = True
    failures: list[tuple[str, str]] = []

    async def scenario(client, homes):
        await client.set_mode(HOME, HEATING, "Auto")
        await client.set_mode(HOME, HEATING, "Off")
        await asyncio.sleep(0.2)

    _scenario(server, scenario, on_command_failed=lambda rid, outcome: failures.append((rid, outcome)))
    assert failures == []


def test_superseded_without_a_newer_command_is_reported():
    server = FakeServer()
    server.supersede = True  # keep our command unresolved so we can resolve it by hand
    failures: list[tuple[str, str]] = []

    async def scenario(client, homes):
        # Another client (or the cloud) replaces our goal; we never sent anything newer.
        await client.set_mode(HOME, HEATING, "Auto")
        rid = server.received[-1]["data"]["requestId"]
        client._handle(
            {"command": "desiredState", "goals": [], "resolved": [{"clientRequestId": rid, "outcome": "superseded"}]}
        )

    _scenario(server, scenario, on_command_failed=lambda rid, outcome: failures.append((rid, outcome)))
    assert [outcome for _, outcome in failures] == ["superseded"]


def test_rejected_ack_raises():
    server = FakeServer()
    server.ack_status = "rejected"

    async def scenario(client, homes):
        with pytest.raises(HaloCommandError, match="rejected"):
            await client.set_mode(HOME, HOT_WATER, "On")

    _scenario(server, scenario)


def test_unconfirmed_command_times_out():
    server = FakeServer(respond=False)

    async def scenario(client, homes):
        with pytest.raises(HaloCommandError, match="Timed out"):
            await client.set_mode(HOME, HOT_WATER, "On")

    _scenario(server, scenario, command_timeout=0.2, reconnect_delay=0.05)


def test_deaf_connection_is_replaced_and_command_resent_once():
    server = FakeServer()
    server.ignore_commands_on_first_connection = True

    async def scenario(client, homes):
        await client.set_mode(HOME, HEATING, "Auto")

    _scenario(server, scenario, command_timeout=0.3, reconnect_delay=0.05)
    commands = [f for f in server.received if f["action"] == "siDesiredMode"]
    assert len(commands) == 2
    assert commands[0]["data"]["requestId"] == commands[1]["data"]["requestId"]
    assert len(server.tokens) == 2


def test_keepalive_resends_active_while_connected():
    server = FakeServer()

    async def scenario(client, homes):
        await asyncio.sleep(0.3)

    _scenario(server, scenario, keepalive_interval=0.05)
    assert sum(f["action"] == "active" for f in server.received) >= 3


@pytest.mark.parametrize(
    ("zone", "mode", "setpoint"),
    [
        (HEATING, "On", None),  # hot-water-only mode
        (HOT_WATER, "Manual", 20),  # heating-only mode
        (HEATING, "Manual", None),  # missing setpoint
        (HEATING, "Manual", 35),  # above the zone limit
        (HEATING, "Manual", 4),  # below the zone limit
        (HEATING, "Auto", 20),  # setpoint outside Manual
    ],
)
def test_invalid_commands_are_rejected_before_sending(zone, mode, setpoint):
    server = FakeServer()

    async def scenario(client, homes):
        with pytest.raises(ValueError):
            await client.set_mode(HOME, zone, mode, setpoint)

    _scenario(server, scenario)
    assert [f["action"] for f in server.received] == ["active"]


def test_set_mode_when_disconnected_raises():
    async def go():
        async with aiohttp.ClientSession() as session:
            api = HaloApi(session, StubAuth(), Tokens("a", "i", "r", time.time() + 3600))
            client = HaloWebSocket(session, api, lambda h: None, command_timeout=0.2)
            with pytest.raises(HaloConnectionError):
                await client.set_mode(HOME, HOT_WATER, "Off")

    asyncio.run(go())


def test_reconnects_after_server_closes_connection():
    server = FakeServer()
    server.close_first_connection = True

    async def scenario(client, homes):
        assert client.connected
        assert len(server.tokens) == 2

    # _scenario waits for live data, which only arrives on the second connection.
    _scenario(server, scenario, reconnect_delay=0.05)
