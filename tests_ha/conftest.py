"""Fixtures for Home Assistant layer tests (run with the HA pytest plugin enabled)."""

from __future__ import annotations

import asyncio
import base64
import json
import time
from collections.abc import AsyncIterator, Iterator
from pathlib import Path
from unittest.mock import AsyncMock, MagicMock, patch

import pytest
from homeassistant.const import CONF_EMAIL
from homeassistant.core import HomeAssistant
from pytest_homeassistant_custom_component.common import MockConfigEntry

from custom_components.ideal_halo.api import Home
from custom_components.ideal_halo.auth import Tokens
from custom_components.ideal_halo.const import CONF_REFRESH_TOKEN, DOMAIN

USER_ID = "00000000-0000-4000-8000-000000000002"
EMAIL = "user@example.com"
_ATTRS = json.loads((Path(__file__).parent.parent / "tests" / "fixtures" / "homes.json").read_text())["data"][0][
    "attributes"
]


def fake_jwt(sub: str = USER_ID) -> str:
    payload = base64.urlsafe_b64encode(json.dumps({"sub": sub}).encode()).decode().rstrip("=")
    return f"h.{payload}.s"


def make_home(home: dict | None = None, **zone_overrides: dict) -> Home:
    """Fixture home; `zone_overrides` maps zone type ("CH"/"DHW") to fields to override, `home` overrides home fields."""
    attrs = json.loads(json.dumps(_ATTRS))
    attrs.update(home or {})
    for zone in attrs["zones"]:
        zone.update(zone_overrides.get(zone["type"], {}))
    return Home.from_attributes("aabbccddeeff", attrs)


def make_tokens() -> Tokens:
    return Tokens("access", fake_jwt(), "refresh-token", time.time() + 3600)


@pytest.fixture(autouse=True)
def _enable_custom_integrations(enable_custom_integrations: None) -> None:
    """Let HA load custom_components/ideal_halo."""


@pytest.fixture
def mock_entry() -> MockConfigEntry:
    return MockConfigEntry(
        domain=DOMAIN,
        unique_id=USER_ID,
        title=EMAIL,
        data={CONF_EMAIL: EMAIL, CONF_REFRESH_TOKEN: "refresh-token"},
    )


@pytest.fixture
def ws_mock() -> MagicMock:
    async def run_forever() -> None:
        await asyncio.Event().wait()

    ws = MagicMock()
    ws.run = run_forever
    ws.set_mode = AsyncMock()
    return ws


@pytest.fixture
def homes_mock() -> Iterator[AsyncMock]:
    with patch("custom_components.ideal_halo.coordinator.HaloApi.get_homes", new_callable=AsyncMock) as mock:
        mock.return_value = [make_home()]
        yield mock


@pytest.fixture
async def integration(
    hass: HomeAssistant, mock_entry: MockConfigEntry, ws_mock: MagicMock, homes_mock: AsyncMock
) -> AsyncIterator[MockConfigEntry]:
    mock_entry.add_to_hass(hass)
    with (
        patch("custom_components.ideal_halo.CognitoAuth.refresh", AsyncMock(return_value=make_tokens())),
        patch("custom_components.ideal_halo.coordinator.HaloWebSocket", return_value=ws_mock),
        patch("custom_components.ideal_halo.coordinator._POLL_INTERVAL", 3600),
    ):
        assert await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()
        yield mock_entry
        await hass.config_entries.async_unload(mock_entry.entry_id)
        await hass.async_block_till_done()
