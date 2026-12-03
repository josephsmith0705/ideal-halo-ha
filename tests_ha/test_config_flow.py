"""Config flow, reauth and setup failure handling."""

from __future__ import annotations

from unittest.mock import AsyncMock, patch

import aiohttp
import pytest
from homeassistant.config_entries import SOURCE_REAUTH, SOURCE_USER, ConfigEntryState
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.core import HomeAssistant
from homeassistant.data_entry_flow import FlowResultType

from custom_components.ideal_halo.auth import HaloAuthError, InvalidAuth
from custom_components.ideal_halo.const import CONF_REFRESH_TOKEN, DOMAIN

from .conftest import EMAIL, USER_ID, make_home, make_tokens

LOGIN = "custom_components.ideal_halo.config_flow.CognitoAuth.login"
GET_HOMES = "custom_components.ideal_halo.config_flow.HaloApi.get_homes"


async def _start_user_flow(hass: HomeAssistant, password: str = "pw"):
    result = await hass.config_entries.flow.async_init(DOMAIN, context={"source": SOURCE_USER})
    assert result["type"] is FlowResultType.FORM
    return await hass.config_entries.flow.async_configure(
        result["flow_id"], {CONF_EMAIL: EMAIL, CONF_PASSWORD: password}
    )


async def test_user_flow_creates_entry_without_storing_password(hass: HomeAssistant) -> None:
    with (
        patch(LOGIN, AsyncMock(return_value=make_tokens())),
        patch(GET_HOMES, AsyncMock(return_value=[make_home()])),
        patch("custom_components.ideal_halo.async_setup_entry", return_value=True),
    ):
        result = await _start_user_flow(hass)

    assert result["type"] is FlowResultType.CREATE_ENTRY
    assert result["title"] == EMAIL
    assert result["data"] == {CONF_EMAIL: EMAIL, CONF_REFRESH_TOKEN: "refresh-token"}
    assert result["result"].unique_id == USER_ID


@pytest.mark.parametrize(
    ("login_error", "homes", "expected"),
    [
        (InvalidAuth("bad"), [make_home()], "invalid_auth"),
        (HaloAuthError("boom"), [make_home()], "cannot_connect"),
        (aiohttp.ClientError(), [make_home()], "cannot_connect"),
        (RuntimeError("?"), [make_home()], "unknown"),
        (None, [], "no_homes"),
    ],
)
async def test_user_flow_errors(hass: HomeAssistant, login_error, homes, expected) -> None:
    login = AsyncMock(side_effect=login_error) if login_error else AsyncMock(return_value=make_tokens())
    with patch(LOGIN, login), patch(GET_HOMES, AsyncMock(return_value=homes)):
        result = await _start_user_flow(hass)

    assert result["type"] is FlowResultType.FORM
    assert result["errors"] == {"base": expected}


async def test_user_flow_aborts_for_same_account(hass: HomeAssistant, mock_entry) -> None:
    mock_entry.add_to_hass(hass)
    with patch(LOGIN, AsyncMock(return_value=make_tokens())), patch(GET_HOMES, AsyncMock(return_value=[make_home()])):
        result = await _start_user_flow(hass)

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "already_configured"


async def test_reauth_updates_refresh_token(hass: HomeAssistant, mock_entry) -> None:
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reauth_flow(hass)
    assert result["step_id"] == "reauth_confirm"

    new_tokens = make_tokens()
    new_tokens.refresh_token = "new-refresh"
    with (
        patch(LOGIN, AsyncMock(return_value=new_tokens)),
        patch(GET_HOMES, AsyncMock(return_value=[make_home()])),
        patch("custom_components.ideal_halo.async_setup_entry", return_value=True),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PASSWORD: "pw"})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "reauth_successful"
    assert mock_entry.data[CONF_REFRESH_TOKEN] == "new-refresh"


async def test_reauth_rejects_a_different_account(hass: HomeAssistant, mock_entry) -> None:
    mock_entry.add_to_hass(hass)
    result = await mock_entry.start_reauth_flow(hass)
    with (
        patch(LOGIN, AsyncMock(return_value=make_tokens())),
        patch(GET_HOMES, AsyncMock(return_value=[make_home()])),
        patch("custom_components.ideal_halo.config_flow.user_id_from_token", return_value="someone-else"),
    ):
        result = await hass.config_entries.flow.async_configure(result["flow_id"], {CONF_PASSWORD: "pw"})

    assert result["type"] is FlowResultType.ABORT
    assert result["reason"] == "unique_id_mismatch"


async def test_setup_with_rejected_refresh_token_starts_reauth(hass: HomeAssistant, mock_entry) -> None:
    mock_entry.add_to_hass(hass)
    with patch("custom_components.ideal_halo.CognitoAuth.refresh", AsyncMock(side_effect=InvalidAuth("expired"))):
        await hass.config_entries.async_setup(mock_entry.entry_id)
        await hass.async_block_till_done()

    assert mock_entry.state is ConfigEntryState.SETUP_ERROR
    assert any(flow["context"]["source"] == SOURCE_REAUTH for flow in hass.config_entries.flow.async_progress())


async def test_setup_retries_when_cloud_unreachable(hass: HomeAssistant, mock_entry) -> None:
    mock_entry.add_to_hass(hass)
    with patch("custom_components.ideal_halo.CognitoAuth.refresh", AsyncMock(side_effect=aiohttp.ClientError())):
        await hass.config_entries.async_setup(mock_entry.entry_id)

    assert mock_entry.state is ConfigEntryState.SETUP_RETRY
