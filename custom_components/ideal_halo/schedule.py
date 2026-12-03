"""Turn the cloud's weekly switch points into slots that repeat every week."""

from __future__ import annotations

from dataclasses import dataclass, replace
from datetime import datetime, time, timedelta, tzinfo

from .api import Zone

DAYS = ("Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday")
MINUTES_PER_DAY = 24 * 60
MINUTES_PER_WEEK = 7 * MINUTES_PER_DAY


@dataclass(frozen=True)
class Slot:
    start: int  # minutes after Monday 00:00 local time
    duration: int  # minutes
    value: float | bool  # setpoint in deg C (heating) or on/off (hot water)


def parse_schedule(zone: Zone) -> list[Slot]:
    """Each event is a switch point whose value holds until the next one, wrapping across days and weeks."""
    points: dict[int, float | bool] = {}
    for day in zone.raw.get("schedule") or []:
        if day.get("day") not in DAYS:
            continue
        offset = DAYS.index(day["day"]) * MINUTES_PER_DAY
        for event in day.get("events", []):
            if "startTime" not in event:
                continue
            if zone.type == "DHW" and "on" in event:
                points[offset + event["startTime"]] = bool(event["on"])
            elif zone.type == "CH" and "setpoint" in event:
                points[offset + event["startTime"]] = event["setpoint"] / 100

    ordered = sorted(points.items())
    if not ordered:
        return []

    # Begin at a real change of value so equal neighbours (including across the week boundary) merge.
    first = next((i for i, (_, value) in enumerate(ordered) if value != ordered[i - 1][1]), None)
    if first is None:
        return [Slot(ordered[0][0], MINUTES_PER_WEEK, ordered[0][1])]
    rotated = ordered[first:] + [(minute + MINUTES_PER_WEEK, value) for minute, value in ordered[:first]]

    slots: list[Slot] = []
    ends = [minute for minute, _ in rotated[1:]] + [rotated[0][0] + MINUTES_PER_WEEK]
    for (minute, value), end in zip(rotated, ends, strict=True):
        if slots and slots[-1].value == value:
            slots[-1] = replace(slots[-1], duration=end - slots[-1].start)
        else:
            slots.append(Slot(minute, end - minute, value))
    return [replace(slot, start=slot.start % MINUTES_PER_WEEK) for slot in slots]


def occurrences(
    slots: list[Slot], start: datetime, end: datetime, tz: tzinfo
) -> list[tuple[datetime, datetime, Slot]]:
    """Every slot occurrence overlapping [start, end), in local wall-clock time."""
    local_start = start.astimezone(tz)
    monday = datetime.combine((local_start - timedelta(days=local_start.weekday())).date(), time(), tzinfo=tz)
    monday -= timedelta(weeks=1)  # a slot may have begun last week

    found: list[tuple[datetime, datetime, Slot]] = []
    while monday < end:
        for slot in slots:
            slot_start = monday + timedelta(minutes=slot.start)
            slot_end = slot_start + timedelta(minutes=slot.duration)
            if slot_end > start and slot_start < end:
                found.append((slot_start, slot_end, slot))
        monday += timedelta(weeks=1)
    return sorted(found, key=lambda item: item[0])
