"""GET /halo/homes parsing and request behaviour, using a sanitised copy of the captured response."""

from __future__ import annotations

import asyncio
import json
import time
from pathlib import Path

import aiohttp
import pytest
from aiohttp import web
from aiohttp.test_utils import TestServer

from custom_components.ideal_halo.api import HaloApi, HaloApiError, Home
from custom_components.ideal_halo.auth import InvalidAuth, Tokens

FIXTURE = json.loads((Path(__file__).parent / "fixtures" / "homes.json").read_text())


class StubAuth:
    def __init__(self) -> None:
        self.refreshed = 0

    async def refresh(self, refresh_token: str) -> Tokens:
        self.refreshed += 1
        return Tokens("access-new", "id-new", refresh_token, time.time() + 3600)


def _tokens(id_token: str = "id-ok", expires_in: float = 3600) -> Tokens:
    return Tokens("access", id_token, "refresh", time.time() + expires_in)


def _serve(handler):
    app = web.Application()
    app.router.add_get("/halo/homes", handler)
    return TestServer(app)


def _run(handler, tokens, scenario):
    async def go():
        async with _serve(handler) as server, aiohttp.ClientSession() as session:
            auth = StubAuth()
            api = HaloApi(session, auth, tokens, base_url=str(server.make_url("/halo")))
            return await scenario(api, auth)

    return asyncio.run(go())


def test_parse_captured_homes_response():
    home = Home.from_api(FIXTURE["data"][0])

    assert (home.id, home.name, home.connected) == ("aabbccddeeff", "Kitchen Boiler", True)
    assert [z.type for z in home.zones] == ["CH", "DHW"]

    heating = home.heating_zones[0]
    assert heating.zone_id == ("001122334455667788", 5)
    assert heating.name == "Zone 1"
    assert heating.mode == "Auto"
    assert heating.current_temperature == 18.23
    assert heating.target_temperature == 5.0
    assert (heating.min_temperature, heating.max_temperature) == (5.0, 30.0)
    assert heating.flame is False
    assert heating.on is None

    hot_water = home.hot_water_zone
    assert hot_water is not None
    assert hot_water.zone_id[1] == 6
    assert hot_water.mode == "OverridePlus"
    assert hot_water.on is True
    assert hot_water.flame is True
    assert hot_water.override_end == "2026-12-03T06:43Z"
    assert hot_water.current_temperature is None


def test_apply_command_predicts_zone_state():
    from datetime import datetime, timezone

    home = Home.from_api(FIXTURE["data"][0])
    heating, hot_water = home.heating_zones[0], home.hot_water_zone
    now = datetime(2026, 12, 3, 7, 0, tzinfo=timezone.utc)

    manual = heating.apply_command("Manual", 20.5, None, now)
    assert (manual.mode, manual.target_temperature) == ("Manual", 20.5)

    boost = heating.apply_command("OverridePlus", 22.0, 120, now)
    assert (boost.mode, boost.target_temperature, boost.override_end) == ("OverridePlus", 22.0, "2026-12-03T09:00Z")

    assert hot_water.apply_command("Off", None, None, now).on is False
    assert hot_water.apply_command("On", None, None, now).on is True
    assert hot_water.apply_command("OverridePlus", None, 30, now).override_end == "2026-12-03T07:30Z"
    assert hot_water.apply_command("Auto", None, None, now).on is hot_water.on  # unknown until the live update

    updated = home.with_zone(manual)
    assert updated.heating_zones[0].mode == "Manual"
    assert updated.hot_water_zone == hot_water
    assert home.heating_zones[0].mode == "Auto"  # original untouched


def test_get_homes_sends_raw_id_token_and_parses():
    seen = {}

    async def handler(request):
        seen["auth"] = request.headers.get("Authorization")
        return web.json_response(FIXTURE)

    async def scenario(api, auth):
        return await api.get_homes()

    homes = _run(handler, _tokens(), scenario)
    assert seen["auth"] == "id-ok"
    assert [h.id for h in homes] == ["aabbccddeeff"]


def test_expired_token_is_refreshed_before_request():
    async def handler(request):
        return web.json_response(FIXTURE) if request.headers["Authorization"] == "id-new" else web.Response(status=401)

    async def scenario(api, auth):
        await api.get_homes()
        return auth.refreshed

    assert _run(handler, _tokens(expires_in=-10), scenario) == 1


def test_401_triggers_one_refresh_and_retry():
    async def handler(request):
        return web.json_response(FIXTURE) if request.headers["Authorization"] == "id-new" else web.Response(status=401)

    async def scenario(api, auth):
        await api.get_homes()
        return auth.refreshed

    assert _run(handler, _tokens("id-stale"), scenario) == 1


def test_persistent_401_raises_invalid_auth():
    async def handler(request):
        return web.Response(status=401)

    async def scenario(api, auth):
        with pytest.raises(InvalidAuth):
            await api.get_homes()

    _run(handler, _tokens(), scenario)


def test_malformed_body_raises_api_error():
    async def handler(request):
        return web.json_response({"data": [{"type": "homes"}]})

    async def scenario(api, auth):
        with pytest.raises(HaloApiError):
            await api.get_homes()

    _run(handler, _tokens(), scenario)
