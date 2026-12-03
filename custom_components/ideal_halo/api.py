"""Client for the Ideal Halo cloud API."""

from __future__ import annotations

from dataclasses import dataclass, field, replace
from datetime import datetime, timedelta
from typing import Any

import aiohttp

from .auth import CognitoAuth, HaloAuthError, InvalidAuth, Tokens
from .const import API_BASE_URL


class HaloApiError(Exception):
    """The Halo API returned an unexpected response."""


@dataclass(frozen=True)
class Zone:
    zone_id: tuple[str, int]
    type: str  # "CH" (central heating) or "DHW" (hot water)
    name: str
    connected: bool
    mode: str
    override_end: str | None
    flame: bool
    # Degrees C; heating zones only.
    target_temperature: float | None = None
    current_temperature: float | None = None
    min_temperature: float | None = None
    max_temperature: float | None = None
    # Hot water zones only.
    on: bool | None = None
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Zone:
        zone_id = data["zoneId"]
        return cls(
            zone_id=(zone_id[0], int(zone_id[1])),
            type=data["type"],
            name=data.get("friendlyName", data["type"]),
            connected=bool(data.get("connectionStatus")),
            mode=data.get("temperatureMode", ""),
            override_end=data.get("overrideEndtime"),
            flame=bool(data.get("flame")),
            target_temperature=_centi(data.get("heatingSetpoint")),
            current_temperature=_centi(data.get("localTemperature")),
            min_temperature=_centi(data.get("lowerLimitLock")),
            max_temperature=_centi(data.get("upperLimitLock")),
            on=data.get("on"),
            raw=data,
        )

    def apply_command(
        self, mode: str, setpoint: float | None, hold_minutes: int | None, now: datetime
    ) -> Zone:
        """Best guess at this zone right after a command, until the cloud's live update arrives."""
        changes: dict[str, Any] = {"mode": mode}
        if setpoint is not None:
            changes["target_temperature"] = setpoint
        if mode == "OverridePlus" and hold_minutes:
            changes["override_end"] = (now + timedelta(minutes=hold_minutes)).strftime("%Y-%m-%dT%H:%MZ")
        if self.type == "DHW" and mode in ("On", "OverridePlus", "Off"):
            changes["on"] = mode != "Off"
        return replace(self, **changes)


@dataclass(frozen=True)
class Home:
    id: str
    name: str
    serial_number: str
    connected: bool
    zones: tuple[Zone, ...]
    raw: dict[str, Any] = field(default_factory=dict, repr=False, compare=False)

    @property
    def heating_zones(self) -> list[Zone]:
        return [z for z in self.zones if z.type == "CH"]

    @property
    def hot_water_zone(self) -> Zone | None:
        return next((z for z in self.zones if z.type == "DHW"), None)

    def with_zone(self, zone: Zone) -> Home:
        zones = tuple(zone if z.zone_id == zone.zone_id else z for z in self.zones)
        return replace(self, zones=zones)

    @classmethod
    def from_api(cls, data: dict[str, Any]) -> Home:
        return cls.from_attributes(data["id"], data["attributes"])

    @classmethod
    def from_attributes(cls, home_id: str, attrs: dict[str, Any]) -> Home:
        return cls(
            id=home_id,
            name=attrs.get("friendlyName", home_id),
            serial_number=attrs.get("serialNumber", home_id),
            connected=bool(attrs.get("connectedDevice")),
            zones=tuple(Zone.from_api(z) for z in attrs.get("zones", [])),
            raw=attrs,
        )


def _centi(value: int | None) -> float | None:
    """The API reports temperatures in hundredths of a degree C."""
    return None if value is None else value / 100


class HaloApi:
    def __init__(
        self,
        session: aiohttp.ClientSession,
        auth: CognitoAuth,
        tokens: Tokens,
        base_url: str = API_BASE_URL,
    ) -> None:
        self._session = session
        self._auth = auth
        self.tokens = tokens
        self._base_url = base_url

    async def get_id_token(self) -> str:
        if self.tokens.expired:
            self.tokens = await self._auth.refresh(self.tokens.refresh_token)
        return self.tokens.id_token

    async def _request(self, method: str, path: str, **kwargs: Any) -> Any:
        await self.get_id_token()

        for attempt in (1, 2):
            # The API expects the raw ID token, not "Bearer <access token>".
            headers = {"Authorization": self.tokens.id_token}
            async with self._session.request(
                method, f"{self._base_url}{path}", headers=headers, **kwargs
            ) as resp:
                if resp.status == 401 and attempt == 1:
                    self.tokens = await self._auth.refresh(self.tokens.refresh_token)
                    continue
                if resp.status in (401, 403):
                    raise InvalidAuth(f"{method} {path} rejected ({resp.status})")
                if resp.status >= 400:
                    raise HaloApiError(f"{method} {path} failed ({resp.status}): {await resp.text()}")
                return None if resp.status == 204 else await resp.json(content_type=None)

    async def get_homes(self) -> list[Home]:
        body = await self._request("GET", "/homes")
        try:
            return [Home.from_api(item) for item in body["data"]]
        except (KeyError, TypeError, IndexError, ValueError) as err:
            raise HaloApiError(f"Unexpected /homes response: {err!r}") from err


__all__ = ["HaloApi", "HaloApiError", "HaloAuthError", "Home", "Zone"]
