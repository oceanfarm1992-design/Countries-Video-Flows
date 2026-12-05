import os
import sys
from datetime import date

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import india_series as s  # noqa: E402


def test_series_take_turns_and_each_keeps_its_own_rotation():
    n = len(s.INDIA_CYCLE)
    days = range(0, 3 * n)
    assert [s.series_for(d) for d in days[:n]] == s.INDIA_CYCLE
    for series in s.INDIA_CYCLE:
        steps = [s.rotation_for(d) for d in days if s.series_for(d) == series]
        assert steps == list(range(len(steps)))  # 0, 1, 2: advances only on its own days


def test_day_number_counts_from_the_epoch():
    assert s.day_number(s.EPOCH) == 0 and s.day_number(date(2026, 11, 20)) == 5


def test_one_india_video_a_day_inside_the_ist_windows():
    from datetime import datetime, timedelta, timezone
    assert s.EPOCH + timedelta(days=s.PLAN_START) == date(2026, 12, 4)
    week = {(s.EPOCH + timedelta(days=d)).strftime("%a"): s.india_post_for(d)
            for d in range(s.PLAN_START, s.PLAN_START + 7)}
    assert week == {"Fri": "short", "Sat": "report", "Sun": "long", "Mon": "short",
                    "Tue": "short", "Wed": "short", "Thu": "race"}
    for d in range(s.PLAN_START, s.PLAN_START + 28):
        kind = s.india_post_for(d)
        first, last = s.start_window(d, kind)
        lead = timedelta(minutes=s.BUILD_MINUTES[kind])
        opens, post_to = first.astimezone(s.IST), (last + lead).astimezone(s.IST)
        weekend = opens.weekday() >= 5
        # never starts before the window opens (a fast build would post early), done by its close
        assert (opens.hour, opens.minute) == ((9, 0) if weekend else (14, 0))
        assert (post_to.hour, post_to.minute) == ((11, 0) if weekend else (16, 0))
        assert s.window_block(kind, first) is None and s.window_block(kind, last) is None
        assert s.window_block(kind, first - timedelta(minutes=1)) and s.window_block(kind, last + timedelta(minutes=1))
    friday = datetime(2026, 12, 4, 9, 0, tzinfo=timezone.utc)
    assert "not the India long" in s.window_block("long", friday)


def test_short_rotations_continue_without_gaps_across_the_switch():
    shorts = [d for d in range(0, s.PLAN_START + 120)
              if d < s.PLAN_START or s.india_post_for(d) == "short"]
    for series in s.INDIA_CYCLE:
        steps = [s.rotation_for(d) for d in shorts if s.series_for(d) == series]
        assert steps == list(range(len(steps)))
