"""Cognito authentication for the Ideal Halo cloud."""

from __future__ import annotations

import base64
import json
import time
from dataclasses import dataclass
from typing import Any

import aiohttp

from .const import COGNITO_CLIENT_ID, COGNITO_ENDPOINT, COGNITO_USER_POOL_ID
from .srp import SrpClient

_TARGET_PREFIX = "AWSCognitoIdentityProviderService."
_AUTH_ERRORS = {"NotAuthorizedException", "UserNotFoundException", "UserNotConfirmedException"}


class HaloAuthError(Exception):
    """Base error for authentication problems."""


class InvalidAuth(HaloAuthError):
    """Credentials or refresh token were rejected."""


@dataclass
class Tokens:
    access_token: str
    id_token: str
    refresh_token: str
    expires_at: float

    @property
    def expired(self) -> bool:
        return time.time() >= self.expires_at - 60


class CognitoAuth:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        *,
        endpoint: str = COGNITO_ENDPOINT,
        pool_id: str = COGNITO_USER_POOL_ID,
        client_id: str = COGNITO_CLIENT_ID,
    ) -> None:
        self._session = session
        self._endpoint = endpoint
        self._pool_id = pool_id
        self._client_id = client_id

    async def _call(self, target: str, payload: dict[str, Any]) -> dict[str, Any]:
        headers = {
            "Content-Type": "application/x-amz-json-1.1",
            "X-Amz-Target": _TARGET_PREFIX + target,
        }
        async with self._session.post(self._endpoint, json=payload, headers=headers) as resp:
            data = await resp.json(content_type=None)
            if resp.status == 200:
                return data
        error_type = str(data.get("__type", "")).rsplit("#", 1)[-1]
        if error_type in _AUTH_ERRORS:
            raise InvalidAuth(data.get("message", error_type))
        raise HaloAuthError(f"{target} failed ({resp.status}): {data}")

    async def login(self, username: str, password: str) -> Tokens:
        srp = SrpClient(self._pool_id, username, password)
        challenge = await self._call(
            "InitiateAuth",
            {
                "AuthFlow": "USER_SRP_AUTH",
                "AuthParameters": {"USERNAME": username, "SRP_A": srp.srp_a_hex},
                "ClientId": self._client_id,
            },
        )
        if challenge.get("ChallengeName") != "PASSWORD_VERIFIER":
            raise HaloAuthError(f"Unsupported challenge: {challenge.get('ChallengeName')}")

        result = await self._call(
            "RespondToAuthChallenge",
            {
                "ChallengeName": "PASSWORD_VERIFIER",
                "ChallengeResponses": srp.process_challenge(challenge["ChallengeParameters"]),
                "ClientId": self._client_id,
            },
        )
        if "AuthenticationResult" not in result:
            raise HaloAuthError(f"Unsupported challenge: {result.get('ChallengeName')}")
        return _to_tokens(result["AuthenticationResult"])

    async def refresh(self, refresh_token: str) -> Tokens:
        result = await self._call(
            "InitiateAuth",
            {
                "AuthFlow": "REFRESH_TOKEN_AUTH",
                "AuthParameters": {"REFRESH_TOKEN": refresh_token},
                "ClientId": self._client_id,
            },
        )
        # Cognito omits RefreshToken here; the existing one stays valid.
        return _to_tokens(result["AuthenticationResult"], fallback_refresh=refresh_token)


def user_id_from_token(jwt: str) -> str:
    """Return the Cognito user id (`sub`) from a token we just received over TLS; not verified."""
    payload = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))["sub"]


def _to_tokens(auth_result: dict[str, Any], fallback_refresh: str | None = None) -> Tokens:
    return Tokens(
        access_token=auth_result["AccessToken"],
        id_token=auth_result["IdToken"],
        refresh_token=auth_result.get("RefreshToken", fallback_refresh or ""),
        expires_at=time.time() + int(auth_result["ExpiresIn"]),
    )
