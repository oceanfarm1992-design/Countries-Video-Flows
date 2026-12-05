#!/usr/bin/env python3
"""
Which India-channel series posts today. The series take turns, one Short a day, and each
series keeps its own rotation (the next place, the next measure), which advances only on
its own days. Add a series to INDIA_CYCLE once its generator and workflow steps exist.

Usage (workflow gate):  python scripts/india_series.py   -> prints "<series> <rotation>"
"""
import sys
from datetime import date, datetime, time, timedelta, timezone

EPOCH = date(2026, 11, 15)
INDIA_CYCLE = ["rising", "untold"]  # planned next: "vs_world", "different"

# One India video a day (owner, 2026-12-04), posted 14:00-16:00 IST on weekdays and
# 09:00-11:00 IST at weekends. Thursday is the bar race's day, Saturday the Report Card's,
# Sunday the long video's, and the Short posts on the other four days.
IST = timezone(timedelta(hours=5, minutes=30))
PLAN_START = 19                                   # 2026-12-04
WEEKDAY_WINDOW = (time(14, 0), time(16, 0))       # IST
WEEKEND_WINDOW = (time(9, 0), time(11, 0))        # IST
SPECIAL_DAYS = {3: "race", 5: "report", 6: "long"}   # Thursday, Saturday, Sunday
# Longest minutes from starting a build to its post going out: the last start is this long
# before the window closes. Builds never start before the window opens (some take only
# ~8 minutes, so an early start posted before the window on 2026-12-04/05).
BUILD_MINUTES = {"short": 30, "race": 20, "report": 25, "long": 45}


def day_number(today=None):
    return ((today or date.today()) - EPOCH).days


def india_post_for(day):
    """The one India video of this day: "short", "race", "report" or "long" (None before
    PLAN_START, when the extras came on top of the daily Short)."""
    if day < PLAN_START:
        return None
    return SPECIAL_DAYS.get((EPOCH + timedelta(days=day)).weekday(), "short")


def _short_step(day):
    """The day number the Short series rotate by: from PLAN_START it advances one step per
    Short day, so each series' rotation continues without skipping places or measures."""
    if day < PLAN_START:
        return day
    return PLAN_START + sum(1 for d in range(PLAN_START, day) if india_post_for(d) == "short")


def series_for(day):
    return INDIA_CYCLE[_short_step(day) % len(INDIA_CYCLE)]


def rotation_for(day):
    """How many times today's series has come up before today (its own rotation step)."""
    return _short_step(day) // len(INDIA_CYCLE)


def start_window(day, kind):
    """(earliest, latest) UTC times to START this kind's build on this day: from the IST
    window's opening until its build time before the window closes."""
    when = EPOCH + timedelta(days=day)
    first, last = WEEKEND_WINDOW if when.weekday() >= 5 else WEEKDAY_WINDOW
    lead = timedelta(minutes=BUILD_MINUTES[kind])

    def utc(t):
        return datetime.combine(when, t, IST).astimezone(timezone.utc)
    return utc(first), utc(last) - lead


def window_block(kind, now):
    """Reason this kind must not start now (not its day, or outside its window), else None."""
    day = day_number(now.astimezone(IST).date())
    planned = india_post_for(day)
    if planned != kind:
        return f"not the India {kind}'s day ({planned} posts today)"
    first, last = start_window(day, kind)
    if now < first:
        return f"too early (window opens {first.astimezone(IST):%H:%M} IST, {first:%H:%M} UTC)"
    if now > last:
        return f"today's window has closed (last start {last:%H:%M} UTC)"
    return None


if __name__ == "__main__":
    d = day_number()
    print(series_for(d), rotation_for(d))
    sys.exit(0)
