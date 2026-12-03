"""Connect to the Halo WebSocket and print every frame received (read-only, sends nothing).

Usage:  .venv/bin/python scripts/ws_probe.py you@example.com [seconds]
Change a control in the app while this runs to see the push messages.
"""

from __future__ import annotations

import asyncio
import getpass
import os
import sys
import time

import aiohttp

sys.path.insert(0, os.path.join(os.path.dirname(__file__), ".."))

from custom_components.ideal_halo.auth import CognitoAuth  # noqa: E402

WS_URL = "wss://ws.idealhalo.co.uk/"


async def main(email: str, password: str, seconds: float) -> None:
    async with aiohttp.ClientSession() as session:
        tokens = await CognitoAuth(session).login(email, password)
        start = time.monotonic()
        async with session.ws_connect(WS_URL, params={"token": tokens.id_token}, heartbeat=30) as ws:
            print(f"connected, listening for {seconds:.0f}s")
            while (remaining := seconds - (time.monotonic() - start)) > 0:
                try:
                    msg = await ws.receive(timeout=remaining)
                except asyncio.TimeoutError:
                    break
                if msg.type in (aiohttp.WSMsgType.TEXT, aiohttp.WSMsgType.BINARY):
                    print(f"[{time.monotonic() - start:6.1f}s] {msg.data!r}")
                else:
                    print(f"[{time.monotonic() - start:6.1f}s] {msg.type.name}")
                    if msg.type in (aiohttp.WSMsgType.CLOSED, aiohttp.WSMsgType.ERROR):
                        break


if __name__ == "__main__":
    if len(sys.argv) not in (2, 3):
        sys.exit(__doc__)
    pw = os.environ.get("IDEAL_HALO_PASSWORD") or getpass.getpass("Halo password: ")
    asyncio.run(main(sys.argv[1], pw, float(sys.argv[2]) if len(sys.argv) == 3 else 60))
