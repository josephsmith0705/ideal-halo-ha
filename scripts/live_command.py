"""Connect to the Halo WebSocket, show live state, and optionally send one mode command.

Usage:
  scripts/live_command.py EMAIL                                  # show state only
  scripts/live_command.py EMAIL --zone hot-water --mode Off      # dry run: prints the frame
  scripts/live_command.py EMAIL --zone heating --mode Manual --setpoint 19 --yes   # really sends
  scripts/live_command.py EMAIL --zone hot-water --mode OverridePlus --hold-minutes 20 --yes   # boost
  scripts/live_command.py EMAIL --zone heating --mode OverridePlus --setpoint 21 --hold-minutes 60 --yes

Sending changes your real boiler. A safe first test is re-applying the mode a zone is already in.
"""

from __future__ import annotations

import argparse
import asyncio
import getpass
import json
import logging
import os
import sys

import aiohttp

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from custom_components.ideal_halo.api import HaloApi, Home  # noqa: E402
from custom_components.ideal_halo.auth import CognitoAuth  # noqa: E402
from custom_components.ideal_halo.ws import HaloWebSocket  # noqa: E402


def show(home: Home) -> None:
    for zone in home.zones:
        print(
            f"  {zone.type:3} {zone.name!r}: mode={zone.mode} on={zone.on} target={zone.target_temperature} "
            f"current={zone.current_temperature} flame={zone.flame}"
        )


async def main(args: argparse.Namespace, password: str) -> int:
    async with aiohttp.ClientSession() as session:
        auth = CognitoAuth(session)
        api = HaloApi(session, auth, await auth.login(args.email, password))
        # The server only pushes `live` frames on changes, so initial state comes from REST.
        latest: list[Home] = list(await api.get_homes())[:1]
        if not latest:
            print("No homes on this account")
            return 1
        client = HaloWebSocket(session, api, latest.append, device_token=args.device_token)
        task = asyncio.create_task(client.run())
        try:
            for _ in range(150):
                if client.connected:
                    break
                await asyncio.sleep(0.1)
            if not client.connected:
                print("WebSocket did not connect within 15s (see debug output above)")
                return 1
            print("WebSocket connected")
            home = latest[-1]
            print(f"State for {home.name}:")
            show(home)

            if not args.mode:
                return 0
            zone = home.heating_zones[0] if args.zone == "heating" else home.hot_water_zone
            preview = HaloWebSocket._build_command(home, zone, args.mode, args.setpoint, args.hold_minutes)
            print(f"\nCommand: {json.dumps(preview)}")
            if not args.yes:
                print("Dry run only; add --yes to send.")
                return 0

            await client.set_mode(home, zone, args.mode, args.setpoint, args.hold_minutes)
            print("Cloud acknowledged the command.")
            await asyncio.sleep(10)  # the boiler takes a few seconds; its live update follows
            print("State after command:")
            show(latest[-1])
            return 0
        finally:
            task.cancel()
            await asyncio.gather(task, return_exceptions=True)


if __name__ == "__main__":
    parser = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    parser.add_argument("email")
    parser.add_argument("--zone", choices=["heating", "hot-water"], default="hot-water")
    parser.add_argument("--mode", choices=["Auto", "Off", "On", "Manual", "OverridePlus"], help="OverridePlus = hot water boost")
    parser.add_argument("--setpoint", type=float, help="degrees C: Manual heating, or heating boost target")
    parser.add_argument("--hold-minutes", type=int, help="boost duration, OverridePlus only")
    parser.add_argument("--device-token", help="optional iOS push token; omitted by default")
    parser.add_argument("--yes", action="store_true", help="actually send the command")
    parsed = parser.parse_args()
    logging.basicConfig(format="%(name)s: %(message)s")
    logging.getLogger("custom_components.ideal_halo").setLevel(logging.DEBUG)
    pw = os.environ.get("IDEAL_HALO_PASSWORD") or getpass.getpass("Halo password: ")
    sys.exit(asyncio.run(main(parsed, pw)))
