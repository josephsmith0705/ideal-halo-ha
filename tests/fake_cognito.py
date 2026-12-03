"""In-process fake of Cognito's USER_SRP_AUTH server, served over real HTTP."""

from __future__ import annotations

import base64
import hashlib
import hmac
import json
import secrets

from aiohttp import web

from custom_components.ideal_halo.srp import (
    G,
    K,
    N,
    calculate_u,
    compute_hkdf,
    pad_hex,
)

TARGET = "AWSCognitoIdentityProviderService."


def _hex_hash(hex_string: str) -> str:
    return hashlib.sha256(bytes.fromhex(hex_string)).hexdigest()


class FakeCognito:
    def __init__(self, pool_id: str, client_id: str, user_id: str, password: str) -> None:
        self.pool_id = pool_id
        self.pool_name = pool_id.split("_", 1)[1]
        self.client_id = client_id
        self.user_id = user_id
        self.refresh_token = "refresh-" + secrets.token_hex(8)
        self.requests: list[tuple[str, dict]] = []

        self._salt_hex = secrets.token_hex(16)
        identity = f"{self.pool_name}{user_id}:{password}".encode()
        x = int(_hex_hash(pad_hex(self._salt_hex) + hashlib.sha256(identity).hexdigest()), 16)
        self._verifier = pow(G, x, N)
        self._secret_block = base64.b64encode(secrets.token_bytes(64)).decode()
        self._b = secrets.randbits(1024) % N
        self._big_b = (K * self._verifier + pow(G, self._b, N)) % N
        self._large_a = 0

    def app(self) -> web.Application:
        app = web.Application()
        app.router.add_post("/", self._handle)
        return app

    async def _handle(self, request: web.Request) -> web.Response:
        target = request.headers.get("X-Amz-Target", "")
        assert request.headers["Content-Type"].startswith("application/x-amz-json-1.1")
        body = json.loads(await request.text())
        self.requests.append((target.removeprefix(TARGET), body))
        assert body["ClientId"] == self.client_id

        if target == TARGET + "InitiateAuth":
            if body["AuthFlow"] == "USER_SRP_AUTH":
                return self._start_srp(body)
            if body["AuthFlow"] == "REFRESH_TOKEN_AUTH":
                if body["AuthParameters"]["REFRESH_TOKEN"] != self.refresh_token:
                    return self._error("NotAuthorizedException", "Invalid Refresh Token")
                return web.json_response({"AuthenticationResult": self._tokens(refresh=False)})
        if target == TARGET + "RespondToAuthChallenge":
            return self._verify(body)
        return self._error("InvalidParameterException", "unexpected request")

    def _start_srp(self, body: dict) -> web.Response:
        self._large_a = int(body["AuthParameters"]["SRP_A"], 16)
        return web.json_response(
            {
                "ChallengeName": "PASSWORD_VERIFIER",
                "ChallengeParameters": {
                    "SALT": self._salt_hex,
                    "SECRET_BLOCK": self._secret_block,
                    "SRP_B": f"{self._big_b:x}",
                    "USERNAME": self.user_id,
                    "USER_ID_FOR_SRP": self.user_id,
                },
            }
        )

    def _verify(self, body: dict) -> web.Response:
        resp = body["ChallengeResponses"]
        u = calculate_u(self._large_a, self._big_b)
        s = pow(self._large_a * pow(self._verifier, u, N), self._b, N)
        key = compute_hkdf(bytes.fromhex(pad_hex(s)), bytes.fromhex(pad_hex(u)))
        message = (
            self.pool_name.encode()
            + self.user_id.encode()
            + base64.b64decode(self._secret_block)
            + resp["TIMESTAMP"].encode()
        )
        expected = base64.b64encode(hmac.new(key, message, hashlib.sha256).digest()).decode()
        if (
            resp["USERNAME"] != self.user_id
            or resp["PASSWORD_CLAIM_SECRET_BLOCK"] != self._secret_block
            or not hmac.compare_digest(resp["PASSWORD_CLAIM_SIGNATURE"], expected)
        ):
            return self._error("NotAuthorizedException", "Incorrect username or password.")
        return web.json_response({"AuthenticationResult": self._tokens(), "ChallengeParameters": {}})

    def _tokens(self, refresh: bool = True) -> dict:
        result = {
            "AccessToken": "access-" + secrets.token_hex(8),
            "IdToken": "id-" + secrets.token_hex(8),
            "ExpiresIn": 3600,
            "TokenType": "Bearer",
        }
        if refresh:
            result["RefreshToken"] = self.refresh_token
        return result

    @staticmethod
    def _error(error_type: str, message: str) -> web.Response:
        return web.json_response({"__type": error_type, "message": message}, status=400)
