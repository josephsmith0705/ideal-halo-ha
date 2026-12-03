"""Weekly schedule parsing, using the shape of schedules seen in the Halo cloud."""

from __future__ import annotations

from datetime import datetime, timedelta
from zoneinfo import ZoneInfo

from custom_components.ideal_halo.api import Zone
from custom_components.ideal_halo.schedule import MINUTES_PER_WEEK, Slot, occurrences, parse_schedule

LONDON = ZoneInfo("Europe/London")
DAYS = ["Monday", "Tuesday", "Wednesday", "Thursday", "Friday", "Saturday", "Sunday"]


def _zone(zone_type: str, per_day: dict[str, list[dict]]) -> Zone:
    return Zone.from_api(
        {
            "zoneId": ["prt", 5 if zone_type == "CH" else 6],
            "type": zone_type,
            "schedule": [{"day": day, "events": events} for day, events in per_day.items()],
        }
    )


HEATING_DAY = [
    {"startTime": 450, "endTime": 570, "setpoint": 2000},
    {"startTime": 570, "endTime": 1140, "setpoint": 1750},
    {"startTime": 1140, "endTime": 1320, "setpoint": 100},
    {"startTime": 1320, "setpoint": 100},
]
HOT_WATER_DAY = [
    {"startTime": 540, "endTime": 600, "on": True},
    {"startTime": 600, "endTime": 960, "on": False},
    {"startTime": 960, "endTime": 1080, "on": False},
    {"startTime": 1080, "on": False},
]


def test_heating_blocks_hold_until_the_next_switch_point_and_equal_neighbours_merge():
    slots = parse_schedule(_zone("CH", {day: HEATING_DAY for day in DAYS}))

    assert len(slots) == 21  # three distinct blocks a day
    assert slots[0] == Slot(start=450, duration=120, value=20.0)
    assert slots[1] == Slot(start=570, duration=570, value=17.5)
    # 19:00 and 22:00 are both 1 deg C, so they merge and run on to 07:30 the next morning.
    assert slots[2] == Slot(start=1140, duration=300 + 450, value=1.0)
    assert sum(slot.duration for slot in slots) == MINUTES_PER_WEEK


def test_hot_water_slots_cover_on_and_off():
    slots = parse_schedule(_zone("DHW", {day: HOT_WATER_DAY for day in DAYS}))

    on = [slot for slot in slots if slot.value]
    assert len(on) == 7
    assert all(slot.duration == 60 for slot in on)
    assert on[0].start == 540  # Monday 09:00
    assert sum(slot.duration for slot in slots) == MINUTES_PER_WEEK


def test_equal_values_merge_across_the_week_boundary():
    zone = _zone(
        "CH",
        {
            "Monday": [{"startTime": 0, "setpoint": 1000}, {"startTime": 480, "setpoint": 2000}],
            "Sunday": [{"startTime": 1320, "setpoint": 1000}],
        },
    )
    slots = parse_schedule(zone)

    assert len(slots) == 2
    night = next(slot for slot in slots if slot.value == 10.0)
    assert night.start == 6 * 1440 + 1320  # starts Sunday 22:00
    assert night.duration == 120 + 480  # through Monday 08:00


def test_single_value_all_week_is_one_slot():
    slots = parse_schedule(_zone("CH", {"Monday": [{"startTime": 0, "setpoint": 1900}]}))
    assert slots == [Slot(start=0, duration=MINUTES_PER_WEEK, value=19.0)]


def test_missing_or_empty_schedule():
    assert parse_schedule(_zone("CH", {})) == []
    zone = Zone.from_api({"zoneId": ["prt", 5], "type": "CH"})
    assert parse_schedule(zone) == []


def test_occurrences_for_a_day():
    slots = parse_schedule(_zone("CH", {day: HEATING_DAY for day in DAYS}))
    thursday = datetime(2026, 12, 3, tzinfo=LONDON)  # a Thursday

    found = occurrences(slots, thursday, thursday + timedelta(days=1), LONDON)

    spans = [(start.strftime("%a %H:%M"), end.strftime("%a %H:%M"), slot.value) for start, end, slot in found]
    assert spans == [
        ("Wed 19:00", "Thu 07:30", 1.0),  # began the evening before
        ("Thu 07:30", "Thu 09:30", 20.0),
        ("Thu 09:30", "Thu 19:00", 17.5),
        ("Thu 19:00", "Fri 07:30", 1.0),
    ]


def test_times_stay_on_local_wall_clock_across_the_clocks_changing():
    slots = parse_schedule(_zone("CH", {day: HEATING_DAY for day in DAYS}))
    sunday = datetime(2027, 3, 28, tzinfo=LONDON)  # clocks go forward at 01:00

    starts = [start for start, _, slot in occurrences(slots, sunday, sunday + timedelta(days=1), LONDON) if slot.value == 20.0]

    assert [(s.hour, s.minute) for s in starts] == [(7, 30)]
    assert starts[0].utcoffset() == timedelta(hours=1)
