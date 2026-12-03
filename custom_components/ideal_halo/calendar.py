"""Heating and hot water schedules, shown read-only as calendars."""

from __future__ import annotations

from datetime import timedelta

from homeassistant.components.calendar import CalendarEntity, CalendarEvent
from homeassistant.core import HomeAssistant
from homeassistant.helpers.entity_platform import AddConfigEntryEntitiesCallback
from homeassistant.util import dt as dt_util

from .coordinator import HaloConfigEntry, HaloCoordinator
from .entity import HaloZoneEntity
from .schedule import Slot, occurrences, parse_schedule


async def async_setup_entry(
    hass: HomeAssistant, entry: HaloConfigEntry, async_add_entities: AddConfigEntryEntitiesCallback
) -> None:
    coordinator: HaloCoordinator = entry.runtime_data
    async_add_entities(
        HaloScheduleCalendar(coordinator, home.id, zone.zone_id)
        for home in coordinator.data.values()
        for zone in home.zones
        if zone.raw.get("schedule")
    )


class HaloScheduleCalendar(HaloZoneEntity, CalendarEntity):
    def __init__(self, coordinator: HaloCoordinator, home_id: str, zone_id: tuple[str, int]) -> None:
        super().__init__(coordinator, home_id, zone_id)
        self._attr_unique_id = f"{self._attr_unique_id}_schedule"

    @property
    def name(self) -> str | None:
        zone = self.zone
        return f"{zone.name} schedule" if zone else None

    def _summary(self, slot: Slot) -> str | None:
        if self.zone.type == "DHW":
            return "On" if slot.value else None  # only the times the hot water is on are worth showing
        return f"{slot.value:g}°C"

    def _events(self, start, end) -> list[CalendarEvent]:
        zone = self.zone
        tz = dt_util.get_default_time_zone()
        events = []
        for slot_start, slot_end, slot in occurrences(parse_schedule(zone), start, end, tz):
            if (summary := self._summary(slot)) is not None:
                events.append(CalendarEvent(start=slot_start, end=slot_end, summary=summary, description=zone.name))
        return events

    @property
    def event(self) -> CalendarEvent | None:
        now = dt_util.now()
        return next((ev for ev in self._events(now, now + timedelta(days=8)) if ev.end > now), None)

    async def async_get_events(self, hass: HomeAssistant, start_date, end_date) -> list[CalendarEvent]:
        return self._events(start_date, end_date)
