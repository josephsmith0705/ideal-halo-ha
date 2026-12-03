"""Config flow for Ideal Halo."""

from __future__ import annotations

import asyncio
import logging
from typing import Any

import aiohttp
import voluptuous as vol
from homeassistant.config_entries import ConfigFlow, ConfigFlowResult
from homeassistant.const import CONF_EMAIL, CONF_PASSWORD
from homeassistant.helpers.aiohttp_client import async_get_clientsession

from .api import HaloApi, HaloApiError
from .auth import CognitoAuth, HaloAuthError, InvalidAuth, user_id_from_token
from .const import CONF_REFRESH_TOKEN, DOMAIN

_LOGGER = logging.getLogger(__name__)


class NoHomes(Exception):
    """The account has no Halo systems."""


class IdealHaloConfigFlow(ConfigFlow, domain=DOMAIN):
    VERSION = 1

    async def _async_login(self, email: str, password: str) -> tuple[str, str]:
        """Return (cognito user id, refresh token) after proving the account has a system."""
        session = async_get_clientsession(self.hass)
        auth = CognitoAuth(session)
        tokens = await auth.login(email, password)
        if not await HaloApi(session, auth, tokens).get_homes():
            raise NoHomes
        return user_id_from_token(tokens.id_token), tokens.refresh_token

    async def _async_try_login(self, email: str, password: str) -> tuple[tuple[str, str] | None, str | None]:
        try:
            return await self._async_login(email, password), None
        except InvalidAuth:
            return None, "invalid_auth"
        except NoHomes:
            return None, "no_homes"
        except (HaloAuthError, HaloApiError, aiohttp.ClientError, asyncio.TimeoutError):
            return None, "cannot_connect"
        except Exception:  # noqa: BLE001
            _LOGGER.exception("Unexpected error during Ideal Halo login")
            return None, "unknown"

    async def async_step_user(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        errors: dict[str, str] = {}
        if user_input is not None:
            result, error = await self._async_try_login(user_input[CONF_EMAIL], user_input[CONF_PASSWORD])
            if result:
                user_id, refresh_token = result
                await self.async_set_unique_id(user_id)
                self._abort_if_unique_id_configured()
                return self.async_create_entry(
                    title=user_input[CONF_EMAIL],
                    data={CONF_EMAIL: user_input[CONF_EMAIL], CONF_REFRESH_TOKEN: refresh_token},
                )
            errors["base"] = error or "unknown"

        return self.async_show_form(
            step_id="user",
            data_schema=vol.Schema({vol.Required(CONF_EMAIL): str, vol.Required(CONF_PASSWORD): str}),
            errors=errors,
        )

    async def async_step_reauth(self, entry_data: dict[str, Any]) -> ConfigFlowResult:
        return await self.async_step_reauth_confirm()

    async def async_step_reauth_confirm(self, user_input: dict[str, Any] | None = None) -> ConfigFlowResult:
        entry = self._get_reauth_entry()
        errors: dict[str, str] = {}
        if user_input is not None:
            result, error = await self._async_try_login(entry.data[CONF_EMAIL], user_input[CONF_PASSWORD])
            if result:
                user_id, refresh_token = result
                await self.async_set_unique_id(user_id)
                self._abort_if_unique_id_mismatch()
                return self.async_update_reload_and_abort(entry, data_updates={CONF_REFRESH_TOKEN: refresh_token})
            errors["base"] = error or "unknown"

        return self.async_show_form(
            step_id="reauth_confirm",
            data_schema=vol.Schema({vol.Required(CONF_PASSWORD): str}),
            description_placeholders={"email": entry.data[CONF_EMAIL]},
            errors=errors,
        )
