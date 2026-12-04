"""Cross-series posting guard shared by the per-series workflow gates.

GitHub silently drops most scheduled cron ticks, so every due slot tends to fire
at the first tick that survives. Without a shared check, slots from different
series then post minutes apart. This enforces a minimum gap between ANY two
posts and a nightly blackout, so late catch-up runs spread out over later ticks.
"""
import json
import os
import subprocess
from datetime import datetime, timezone

MIN_GAP_MINUTES = 100
# Blackout 23:50-01:00 Dubai (UTC+4) == 19:50-21:00 UTC.
BLACKOUT_START = (19, 50)
BLACKOUT_END = (21, 0)
# Two channels share this repo; each is guarded only against its OWN posts and builds, so
# an India post never delays a world post (or the reverse). India's releases are tagged
# "india-..." and its workflow names are listed here.
WORLD_WORKFLOWS = {"daily-rotating-short", "daily-comparison-short", "daily-rankings-short",
                   "longform-video", "weekly-bar-race", "weekly-report-card"}
INDIA_WORKFLOWS = {"india-untold-short", "india-longform", "india-bar-race", "india-report-card"}
VIDEO_WORKFLOWS = WORLD_WORKFLOWS  # back-compat name
INDIA_TAG_PREFIX = "india-"
INDIA_RACE_PREFIX = "race-india-"   # the India bar race: an India post, not tagged india- so the
                                    # India Short's "posted today" check does not count it
# The daily chart image posts (chart-world-..., chart-india-...) host their picture on a
# release too, but an image post must never hold back a video, so the gap ignores them.
INDIA_REPORT_PREFIX = "report-india-"   # India's report card (world cards are report-YYYYMMDD-)
CHART_TAG_PREFIX = "chart-"
# Channels that post at most one video per (UTC) day, whatever kind (owner, 2026-12-02).
# daily_variation.world_post_for plans which one; this is the backstop against a second.
ONE_VIDEO_A_DAY = {"world", "india"}   # India from 2026-12-04 (india_series.india_post_for)


def _gh_json(args):
    out = subprocess.run(["gh", *args], check=True, capture_output=True, text=True).stdout
    return json.loads(out)


def _other_build_running(channel="world"):
    """A build takes ~20 min before its release exists, so a release-only check
    would let two workflows that pass their gates close together both post."""
    workflows = INDIA_WORKFLOWS if channel == "india" else WORLD_WORKFLOWS
    own_id = os.environ.get("GITHUB_RUN_ID", "")
    runs = _gh_json(["run", "list", "--status", "in_progress", "--limit", "20",
                     "--json", "databaseId,workflowName,event"])
    # Manual runs are skipped: they're nearly always dry runs that never post,
    # and counting them made a scheduled post wait out a test build.
    return any(r["workflowName"] in workflows and str(r["databaseId"]) != own_id
               and r.get("event") != "workflow_dispatch"
               for r in runs)


def channel_release_times(releases, channel="world"):
    """Publish times of the releases that belong to `channel` ("india" tags start with
    india-, everything else is the world channel)."""
    is_india = channel == "india"
    return [datetime.fromisoformat(r["publishedAt"].replace("Z", "+00:00"))
            for r in releases
            if r.get("publishedAt") and not r.get("tagName", "").startswith(CHART_TAG_PREFIX)
            and r.get("tagName", "").startswith((INDIA_TAG_PREFIX, INDIA_RACE_PREFIX, INDIA_REPORT_PREFIX)) == is_india]


def spacing_block(now=None, min_gap_minutes=MIN_GAP_MINUTES, channel="world"):
    """Return a reason string if posting must wait, else None. Fails closed if
    GitHub can't be queried."""
    now = now or datetime.now(timezone.utc)
    if BLACKOUT_START <= (now.hour, now.minute) < BLACKOUT_END:
        return f"blackout window (now {now:%H:%M} UTC)"
    try:
        releases = _gh_json(["release", "list", "--limit", "40", "--json", "publishedAt,tagName"])
        building = _other_build_running(channel)
    except Exception as exc:
        return f"could not query GitHub for spacing check ({type(exc).__name__}) -- failing closed"
    if building:
        return "another video workflow is mid-build"
    stamps = channel_release_times(releases, channel)
    if channel in ONE_VIDEO_A_DAY and any(s.date() == now.date() for s in stamps):
        return f"a {channel} video is already posted today (one a day)"
    if not stamps:
        return None
    age_min = (now - max(stamps)).total_seconds() / 60
    if age_min < min_gap_minutes:
        return f"last post was {age_min:.0f} min ago (< {min_gap_minutes} min gap)"
    return None
