"""The overdue-post safety net across both channels. Offline."""
import os
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import chart_post as cp  # noqa: E402
import sweep_due as sw  # noqa: E402

TUE = datetime(2026, 12, 8, 16, 0, tzinfo=timezone.utc)       # the bar race's day in the daily plan, 16:00 UTC


def test_what_is_due_on_a_race_day_afternoon():
    assert sw.due_jobs(TUE, [], india_enabled=True) == ["chart_india", "chart_world", "bar_race"]


def test_india_posts_start_inside_their_ist_windows():
    weekday_short = datetime(2026, 12, 8, 8, 30, tzinfo=timezone.utc)    # 14:00 IST, Tuesday
    assert "india_short" in sw.due_jobs(weekday_short, [], True)
    assert "india_short" not in sw.due_jobs(datetime(2026, 12, 8, 7, 0, tzinfo=timezone.utc), [], True)
    assert "india_short" not in sw.due_jobs(datetime(2026, 12, 8, 10, 30, tzinfo=timezone.utc), [], True)
    assert "india_short" not in sw.due_jobs(weekday_short, ["india-untold-20261208-083000"], True)


def test_posted_items_and_the_india_switch_are_respected():
    tags = ["india-rising-20261208-150500", "chart-world-20261208-120100", "race-20261208-141000",
            "chart-india-20261207-073000"]                       # yesterday's India chart does not count
    assert sw.due_jobs(TUE, tags, india_enabled=True) == ["chart_india"]
    assert sw.due_jobs(TUE, [], india_enabled=False) == ["chart_world", "bar_race"]


def test_sunday_is_the_india_long_videos_day_with_no_short():
    sunday = datetime(2026, 12, 6, 3, 0, tzinfo=timezone.utc)            # 08:30 IST
    due = sw.due_jobs(sunday, [], india_enabled=True)
    assert "india_long" in due and "india_short" not in due
    assert "india_long" not in sw.due_jobs(sunday, ["india-long-20261206-033000"], india_enabled=True)


def test_nothing_is_started_before_its_time_or_in_the_night():
    early = datetime(2026, 11, 25, 7, 0, tzinfo=timezone.utc)
    late = datetime(2026, 11, 25, 22, 0, tzinfo=timezone.utc)
    assert sw.due_jobs(early, [], True) == []
    assert sw.due_jobs(late, [], True) == []
    sunday_16 = datetime(2026, 11, 29, 16, 0, tzinfo=timezone.utc)
    assert "india_short" not in sw.due_jobs(sunday_16, [], True)   # Sunday's Short waits for 17:00


def test_a_running_or_freshly_started_workflow_is_left_alone():
    assert sw.should_start("in_progress", 90)[0] is False
    assert sw.should_start("completed", 20)[0] is False
    assert sw.should_start("completed", 300)[0] is True
    assert sw.should_start(None, None)[0] is True


def test_the_india_chart_does_not_repeat_a_recent_statistic():
    today = date(2026, 11, 24)
    first = cp.india_metric(cp.day_number(today), today, recent=())
    again = cp.india_metric(cp.day_number(today), today, recent={first["id"]})
    assert again["id"] != first["id"]


def test_recent_metrics_are_read_per_channel(tmp_path):
    log = tmp_path / "log.csv"
    log.write_text('2026-11-23T19:22:59Z,world,gdp_nominal,"t",success,lollipop/sky/badge\n'
                   '2026-11-23T19:23:14Z,india,income,"t",success,peers/cream/underline\n'
                   '2026-11-24T18:59:24Z,india,infant,"t",success,card/sky/badge\n', encoding="utf-8")
    assert cp.recent_metrics("india", 6, str(log)) == {"income", "infant"}
    assert cp.recent_metrics("india", 1, str(log)) == {"infant"}


def test_the_world_race_follows_the_daily_plan_and_the_india_race_is_on_thursday():
    race_day = datetime(2026, 12, 15, 15, 0, tzinfo=timezone.utc)
    other_day = datetime(2026, 12, 14, 15, 0, tzinfo=timezone.utc)      # a rotating Short's day
    thursday = datetime(2026, 12, 10, 8, 30, tzinfo=timezone.utc)        # 14:00 IST
    assert "bar_race" in sw.due_jobs(race_day, [], True)
    assert "bar_race" not in sw.due_jobs(other_day, [], True)
    assert "india_race" in sw.due_jobs(thursday, [], True) and "bar_race" not in sw.due_jobs(thursday, [], True)
    assert "india_race" not in sw.due_jobs(thursday, ["race-india-20261210-083500"], True)
    assert "india_short" not in sw.due_jobs(thursday, [], True)          # Thursday's only India video is the race


def test_the_india_race_counts_as_an_india_post_for_spacing():
    import post_gate
    stamp = "2026-11-26T13:05:00Z"
    releases = [{"tagName": "race-india-20261126-130500", "publishedAt": stamp},
                {"tagName": "race-20261125-141000", "publishedAt": stamp}]
    assert len(post_gate.channel_release_times(releases, "india")) == 1
    assert len(post_gate.channel_release_times(releases, "world")) == 1
