#!/usr/bin/env python3
"""
The verified 30-category statistics catalogue (config/stats_catalog.json, built by
scripts/build_stats_catalog.py) in the shapes the chart posts and bar races already use.

  metrics()            catalogue entries as rankings-style metric dicts (label, display_label,
                       unit, wb_indicator, source_type "live", sort_direction "desc", ...)
  ranked(metric, ...)  the top countries from the saved history, like fetch_rankings_stats.get_ranked
  india_story_ok(...)  whether India's own line tells a good-news story for this statistic
"""
import json

import fetch_rankings_stats as frs
import save_history_snapshot as hist

PATH = "config/stats_catalog.json"
STALE_YEARS = 3          # a country's reading must be within this many years of the newest
SPARSE_YEARS = 8         # ...or this many, for statistics surveyed in different years per country
INDIA_MIN_POINTS, INDIA_MIN_SPAN, INDIA_MIN_CHANGE = 8, 10, 0.05   # an India story needs a real trend


def load(path=PATH):
    try:
        with open(path, encoding="utf-8") as fh:
            return json.load(fh)["stats"]
    except (OSError, ValueError, KeyError):
        return []


def as_metric(stat):
    return {"id": f"cat_{stat['id']}", "label": stat["label"], "display_label": stat["title"],
            "unit": stat["unit"], "source_type": "live", "wb_indicator": stat["code"],
            "sort_direction": "desc", "chapter": stat["cat"], "direction": stat["dir"],
            "additive": bool(stat.get("additive")), "scene": stat.get("scene", "a globe"),
            "race_ok": bool(stat.get("race_ok")), "sparse": bool(stat.get("sparse")),
            "latest": stat.get("latest"), "catalog": True}


def metrics(path=PATH, skip_codes=()):
    """Catalogue statistics not already covered by the rankings registry (by indicator)."""
    return [as_metric(s) for s in load(path) if s["code"] not in set(skip_codes)]


def ranked(metric, countries, top_n=10):
    """[{rank, country_name, iso2, value, year_or_edition, source_label, tied}] best first,
    from each country's latest saved reading (no older than STALE_YEARS before the newest)."""
    names = {c["iso2"]: c["name"] for c in countries if c.get("iso2")}
    latest = {}
    for iso, pts in hist.load(metric["wb_indicator"]).items():
        if iso in names and pts:
            y, v = max(pts)
            digits = frs.RANK_DECIMALS.get(metric.get("unit"))
            latest[iso] = (y, round(v, digits) if digits is not None else v)
    if not latest:
        return []
    newest = max(y for y, _ in latest.values())
    if metric.get("sparse"):
        oldest = newest - SPARSE_YEARS
    else:
        # compare like with like: only readings from the catalogue's reference year (the latest
        # with 100+ countries) or after -- a 2020 COVID-year figure never ranks against 2024 ones
        oldest = metric.get("latest") or newest - STALE_YEARS
    rows = sorted(((iso, y, v) for iso, (y, v) in latest.items() if y >= oldest),
                  key=lambda r: r[2], reverse=True)[:top_n]
    out = []
    for i, (iso, y, v) in enumerate(rows):
        tied = (i > 0 and v == rows[i - 1][2]) or (i + 1 < len(rows) and v == rows[i + 1][2])
        rank = out[-1]["rank"] if i > 0 and v == rows[i - 1][2] else i + 1
        out.append({"rank": rank, "country_name": names[iso], "iso2": iso, "value": v,
                    "year_or_edition": y, "source_label": "World Bank", "tied": tied})
    return out


def india_story_ok(metric, india_points):
    """True when India's line from first to last reading is good news (up for 'higher is
    better', down for 'lower is better'); neutral statistics are not used for India."""
    if len(india_points) < INDIA_MIN_POINTS or india_points[-1][0] - india_points[0][0] < INDIA_MIN_SPAN:
        return False
    first, last = india_points[0][1], india_points[-1][1]
    if not first or abs(last - first) / abs(first) < INDIA_MIN_CHANGE:
        return False      # 0.7 -> 0.7 is not a story
    if metric.get("direction") == "up":
        return last > first
    if metric.get("direction") == "down":
        return last < first
    return False
