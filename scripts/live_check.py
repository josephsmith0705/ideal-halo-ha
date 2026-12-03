"""Live check: log in with real credentials and compare the results to the captured traffic.

Usage:  .venv/bin/python scripts/live_check.py you@example.com
The password is prompted for (or read from IDEAL_HALO_PASSWORD). Tokens are never printed.
"""

from __future__ import annotations

import asyncio
import base64
import getpass
import json
import os
import sys

import aiohttp

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from custom_components.ideal_halo.api import HaloApi  # noqa: E402
from custom_components.ideal_halo.auth import CognitoAuth  # noqa: E402
from custom_components.ideal_halo.const import (  # noqa: E402
    API_BASE_URL,
    COGNITO_CLIENT_ID,
    COGNITO_USER_POOL_ID,
)

ISS = f"https://cognito-idp.eu-west-2.amazonaws.com/{COGNITO_USER_POOL_ID}"
ACCOUNT_ATTRIBUTES = {"FirstName", "LastName", "AcceptedMarketing", "TermsVersion", "TermsAgreedAt"}

results: list[tuple[bool, str]] = []


def check(ok: bool, label: str) -> None:
    results.append((ok, label))
    print(f"[{'PASS' if ok else 'FAIL'}] {label}")


def claims(jwt: str) -> dict:
    payload = jwt.split(".")[1]
    return json.loads(base64.urlsafe_b64decode(payload + "=" * (-len(payload) % 4)))


async def main(email: str, password: str) -> None:
    async with aiohttp.ClientSession() as session:
        auth = CognitoAuth(session)

        tokens = await auth.login(email, password)
        check(True, "SRP login (InitiateAuth + RespondToAuthChallenge) accepted")

        access, ident = claims(tokens.access_token), claims(tokens.id_token)
        check(access["iss"] == ISS and ident["iss"] == ISS, "token issuer is the captured user pool")
        check(access["client_id"] == COGNITO_CLIENT_ID and ident["aud"] == COGNITO_CLIENT_ID, "token client id matches")
        check(access["token_use"] == "access" and ident["token_use"] == "id", "token_use access/id")
        check(ident.get("cognito:groups") == ["Platform_Halo"], "user group is Platform_Halo")
        check(access["sub"] == ident["sub"], "sub is consistent across tokens")
        check(tokens.refresh_token.count(".") == 4, "refresh token is a JWE (5 segments)")

        refreshed = await auth.refresh(tokens.refresh_token)
        check(claims(refreshed.access_token)["sub"] == access["sub"], "refresh token flow returns same user")

        account_id = ident["sub"]
        url = f"{API_BASE_URL}/accounts/{account_id}"
        schemes = {
            "id token, raw": tokens.id_token,
            "id token, Bearer": f"Bearer {tokens.id_token}",
            "access token, raw": tokens.access_token,
            "access token, Bearer": f"Bearer {tokens.access_token}",
        }
        working = None
        for name, value in schemes.items():
            async with session.get(url, headers={"Authorization": value}) as resp:
                print(f"       GET account with {name}: HTTP {resp.status}")
                if resp.status == 200:
                    working = (name, await resp.json(content_type=None))
                    break
        check(working is not None, "GET /halo/accounts/{id} succeeds with one Authorization scheme")
        if working:
            print(f"       -> Authorization scheme that works: {working[0]}")
            data = working[1]["data"]
            check(data["type"] == "accounts" and data["id"] == account_id, "account response type/id match")
            check(set(data["attributes"]) == ACCOUNT_ATTRIBUTES, "account attributes match captured keys")

        await check_homes(HaloApi(session, auth, tokens))


async def check_homes(api: HaloApi) -> None:
    homes = await api.get_homes()
    check(len(homes) >= 1, f"GET /homes returns {len(homes)} home(s)")
    for home in homes:
        print(f"       home '{home.name}' ({home.id}) connected={home.connected}")
        check(home.connected, "home reports connectedDevice")
        check(len(home.heating_zones) >= 1, "home has a heating (CH) zone")
        check(home.hot_water_zone is not None, "home has a hot water (DHW) zone")
        for zone in home.zones:
            print(
                f"       {zone.type} '{zone.name}': mode={zone.mode} on={zone.on} "
                f"target={zone.target_temperature} current={zone.current_temperature} "
                f"flame={zone.flame} override_end={zone.override_end}"
            )
        for zone in home.heating_zones:
            check(
                zone.current_temperature is not None and 0 < zone.current_temperature < 40,
                "heating current temperature is plausible (deg C)",
            )
            check(
                zone.target_temperature is not None and zone.min_temperature <= zone.target_temperature <= zone.max_temperature,
                "heating target is within the zone limits",
            )
        if home.hot_water_zone:
            check(isinstance(home.hot_water_zone.on, bool), "hot water 'on' is a boolean")


if __name__ == "__main__":
    if len(sys.argv) != 2:
        sys.exit(__doc__)
    pw = os.environ.get("IDEAL_HALO_PASSWORD") or getpass.getpass("Halo password: ")
    asyncio.run(main(sys.argv[1], pw))
    sys.exit(0 if all(ok for ok, _ in results) else 1)
