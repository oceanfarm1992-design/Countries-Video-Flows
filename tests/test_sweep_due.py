"""The overdue-post safety net across both channels. Offline."""
import os
import sys
from datetime import date, datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import chart_post as cp  # noqa: E402
import sweep_due as sw  # noqa: E402

WED = datetime(2026, 11, 25, 16, 0, tzinfo=timezone.utc)      # a Wednesday, 16:00 UTC


def test_what_is_due_on_a_wednesday_afternoon():
    assert sw.due_jobs(WED, [], india_enabled=True) == ["india_short", "chart_india", "chart_world", "bar_race"]


def test_posted_items_and_the_india_switch_are_respected():
    tags = ["india-rising-20261125-150500", "chart-world-20261125-120100", "race-20261125-141000",
            "chart-india-20261124-073000"]                       # yesterday's India chart does not count
    assert sw.due_jobs(WED, tags, india_enabled=True) == ["chart_india"]
    assert sw.due_jobs(WED, [], india_enabled=False) == ["chart_world", "bar_race"]


def test_the_india_long_video_is_not_mistaken_for_the_daily_short():
    sunday = datetime(2026, 11, 29, 17, 30, tzinfo=timezone.utc)
    due = sw.due_jobs(sunday, ["india-long-20261129-150300"], india_enabled=True)
    assert "india_short" in due and "india_long" not in due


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
