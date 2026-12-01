#!/usr/bin/env python3
"""
Safety net for dropped GitHub schedules, across BOTH channels.

GitHub drops most scheduled runs when it is busy: on 2026-11-25 the chart workflow got its
first scheduled run at 18:02 (due 07:30 and 12:00) and the India Short none between 14:38 and
22:01 (due 15:00). But across all the workflows some scheduled run starts every hour or two.
Every scheduled run now calls this: for each post that is due, not posted yet, and whose
workflow is not running and has not started recently, it starts that workflow with
workflow_dispatch (manual starts are not dropped). The started workflow's own gate still
decides -- time of day, spacing, blackout, already posted -- so this cannot double-post or
post early.

Usage (in a scheduled workflow, GH_TOKEN with actions: write, INDIA_ENABLED from vars):
    python scripts/sweep_due.py
"""
import json
import os
import subprocess
import sys
from datetime import datetime, timedelta, timezone

STALE_MINUTES = 40          # the workflows' own crons tick every 30 min when GitHub keeps them
BUSY = ("in_progress", "queued", "pending", "waiting", "requested")

# name: (workflow file, weekday or None, (hour, minute) due from, last (hour, minute) to start,
#        posted-tag test, dispatch inputs, India channel?)
JOBS = {
    "india_short": ("india-untold-short.yml", None, (15, 0), (19, 30),
                    lambda tag, d: tag.startswith("india-") and not tag.startswith("india-long-") and f"-{d}-" in tag,
                    {"dry_run": "false", "force_run": "false"}, True),
    "india_long": ("india-longform.yml", 6, (15, 0), (19, 30),
                   lambda tag, d: tag.startswith(f"india-long-{d}-"),
                   {"dry_run": "false", "force_run": "false"}, True),
    "chart_india": ("daily-chart-post.yml", None, (7, 30), (18, 0),
                    lambda tag, d: tag.startswith(f"chart-india-{d}-"),
                    {"dry_run": "false", "channel": "auto"}, True),
    "chart_world": ("daily-chart-post.yml", None, (12, 0), (21, 0),
                    lambda tag, d: tag.startswith(f"chart-world-{d}-"),
                    {"dry_run": "false", "channel": "auto"}, False),
    "bar_race": ("weekly-bar-race.yml", (0, 2, 4), (14, 0), (19, 30),
                 lambda tag, d: tag.startswith(f"race-{d}-"),
                 {"dry_run": "false", "force_run": "false"}, False),
    "india_race": ("india-bar-race.yml", 3, (13, 0), (19, 30),
                   lambda tag, d: tag.startswith(f"race-india-{d}-"),
                   {"dry_run": "false", "force_run": "false"}, True),
    "report_card": ("weekly-report-card.yml", 5, (14, 0), (19, 30),
                    lambda tag, d: tag.startswith(f"report-{d}-"),
                    {"dry_run": "false", "force_run": "false"}, False),
    "india_report": ("india-report-card.yml", 5, (12, 30), (19, 30),
                     lambda tag, d: tag.startswith(f"report-india-{d}-"),
                     {"dry_run": "false", "force_run": "false"}, True),
}


def _gh(*args):
    return subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout


def due_jobs(now, tags, india_enabled):
    """Names of the posts that are due now and not posted today (pure, for tests)."""
    day = f"{now:%Y%m%d}"
    out = []
    for name, (_, weekday, start, last, posted, _, india) in JOBS.items():
        if india and not india_enabled:
            continue
        days = weekday if isinstance(weekday, tuple) else (weekday,)
        if weekday is not None and now.weekday() not in days:
            continue
        if name == "india_short" and now.weekday() == 6:
            start = (17, 0)            # Sunday: the long video goes first
        if not start <= (now.hour, now.minute) <= last:
            continue
        if any(posted(t, day) for t in tags):
            continue
        out.append(name)
    return out


def should_start(status, minutes):
    """(start?, reason) for a due post's workflow (pure, for tests)."""
    if status in BUSY:
        return False, "already running"
    if minutes is not None and minutes < STALE_MINUTES:
        return False, f"started {minutes:.0f} min ago"
    return True, "its schedule was dropped" if minutes is None else f"no run for {minutes:.0f} min"


def last_run(workflow, now):
    rows = json.loads(_gh("run", "list", "--workflow", workflow, "--limit", "1", "--json", "createdAt,status"))
    if not rows:
        return None, None
    started = datetime.fromisoformat(rows[0]["createdAt"].replace("Z", "+00:00"))
    return rows[0]["status"], (now - started) / timedelta(minutes=1)


def main():
    if os.environ.get("CLOUD_RUNNER"):
        print("[sweep] not needed: the cloud scheduler runs every schedule")
        return 0
    now = datetime.now(timezone.utc)
    try:
        tags =[r["tagName"] for r in json.loads(_gh("release", "list", "--limit", "100", "--json", "tagName"))]
        started = set()
        for name in due_jobs(now, tags, os.environ.get("INDIA_ENABLED") == "true"):
            workflow, *_, inputs, _ = JOBS[name]
            if workflow in started:
                continue
            status, minutes = last_run(workflow, now)
            start, reason = should_start(status, minutes)
            if not start:
                print(f"[sweep] {name} due, {workflow} {reason} -- leaving it")
                continue
            _gh("workflow", "run", workflow, *[a for k, v in inputs.items() for a in ("-f", f"{k}={v}")])
            started.add(workflow)
            print(f"::warning::[sweep] started {workflow} for {name}: {reason}")
        if not started:
            print("[sweep] nothing overdue")
    except Exception as exc:  # noqa: BLE001 -- a safety net must never fail the run it rides on
        print(f"[sweep] skipped ({type(exc).__name__}: {exc})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
