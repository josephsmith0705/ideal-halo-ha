"""End-to-end login against a fake Cognito server; request shapes mirror the captured traffic."""

from __future__ import annotations

import aiohttp
import pytest
from aiohttp.test_utils import TestServer

from custom_components.ideal_halo.auth import CognitoAuth, HaloAuthError, InvalidAuth
from custom_components.ideal_halo.const import COGNITO_CLIENT_ID, COGNITO_USER_POOL_ID
from tests.fake_cognito import FakeCognito

USER_ID = "00000000-0000-4000-8000-000000000001"
EMAIL = "user@example.com"
PASSWORD = "S3cret!pass"


async def _run(fn):
    cognito = FakeCognito(COGNITO_USER_POOL_ID, COGNITO_CLIENT_ID, USER_ID, PASSWORD)
    async with TestServer(cognito.app()) as server, aiohttp.ClientSession() as session:
        auth = CognitoAuth(session, endpoint=str(server.make_url("/")))
        return await fn(auth, cognito)


def run(fn):
    import asyncio

    return asyncio.run(_run(fn))


def test_login_succeeds_and_sends_captured_request_shapes():
    async def scenario(auth, cognito):
        tokens = await auth.login(EMAIL, PASSWORD)
        assert tokens.access_token.startswith("access-")
        assert tokens.id_token.startswith("id-")
        assert tokens.refresh_token == cognito.refresh_token
        assert not tokens.expired

        (t1, first), (t2, second) = cognito.requests
        assert (t1, t2) == ("InitiateAuth", "RespondToAuthChallenge")
        assert set(first) == {"AuthFlow", "AuthParameters", "ClientId"}
        assert first["AuthFlow"] == "USER_SRP_AUTH"
        assert set(first["AuthParameters"]) == {"USERNAME", "SRP_A"}
        assert first["AuthParameters"]["USERNAME"] == EMAIL
        assert set(second) == {"ChallengeName", "ChallengeResponses", "ClientId"}
        assert second["ChallengeName"] == "PASSWORD_VERIFIER"
        assert set(second["ChallengeResponses"]) == {
            "USERNAME",
            "PASSWORD_CLAIM_SECRET_BLOCK",
            "TIMESTAMP",
            "PASSWORD_CLAIM_SIGNATURE",
        }
        # The second call switches from the email to the user's UUID, as in the capture.
        assert second["ChallengeResponses"]["USERNAME"] == USER_ID

    run(scenario)


def test_user_id_from_token_reads_sub_claim():
    import base64
    import json

    from custom_components.ideal_halo.auth import user_id_from_token

    payload = base64.urlsafe_b64encode(json.dumps({"sub": USER_ID}).encode()).decode().rstrip("=")
    assert user_id_from_token(f"header.{payload}.sig") == USER_ID


def test_wrong_password_raises_invalid_auth():
    async def scenario(auth, cognito):
        with pytest.raises(InvalidAuth):
            await auth.login(EMAIL, "wrong")

    run(scenario)


def test_refresh_keeps_refresh_token():
    async def scenario(auth, cognito):
        tokens = await auth.refresh(cognito.refresh_token)
        assert tokens.refresh_token == cognito.refresh_token
        assert tokens.access_token.startswith("access-")

    run(scenario)


def test_bad_refresh_token_raises_invalid_auth():
    async def scenario(auth, cognito):
        with pytest.raises(InvalidAuth):
            await auth.refresh("nope")

    run(scenario)


def test_unsupported_challenge_is_reported():
    async def scenario(auth, cognito):
        async def fake_call(target, payload):
            return {"ChallengeName": "SMS_MFA"}

        auth._call = fake_call
        with pytest.raises(HaloAuthError):
            await auth.login(EMAIL, PASSWORD)

    run(scenario)
