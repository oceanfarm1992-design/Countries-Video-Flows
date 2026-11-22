#!/usr/bin/env python3
"""
Which look today's chart post gets, so the posts never look the same day after day.

A pattern is "format/theme/header":
  world  13 formats (8 ranked-list + 5 over-time) x 8 colour themes x 3 title styles = 312
  india   5 formats x 8 themes x 3 title styles = 120
The pick takes the format, then the theme, then the title style that was used LEAST recently,
skips any combination posted in the last RECENT posts, and never repeats yesterday's format
or theme. Past patterns come from logs/history_charts.csv (6th column).
"""
import csv
import hashlib

import chart_formats_rank as rank
import chart_formats_time as timefmt
from chart_style import HEADERS, THEMES

RECENT = 100
WORLD_FORMATS = list(rank.FORMATS) + list(timefmt.WORLD_FORMATS)
INDIA_FORMATS = list(timefmt.INDIA_FORMATS)


def all_patterns(channel):
    formats = INDIA_FORMATS if channel == "india" else WORLD_FORMATS
    return [f"{f}/{t}/{h}" for f in formats for t in THEMES for h in HEADERS]


def parts(pattern):
    fmt, theme, header = pattern.split("/")
    return fmt, theme, header


def used_patterns(path, channel):
    """This channel's past patterns, oldest first."""
    try:
        with open(path, encoding="utf-8") as fh:
            return [row[5] for row in csv.reader(fh) if len(row) > 5 and row[1] == channel and row[5].count("/") == 2]
    except OSError:
        return []


def _last_use(used, index, value):
    """How recently a part was used: the position of its last use (-1 when never)."""
    for pos in range(len(used) - 1, -1, -1):
        if parts(used[pos])[index] == value:
            return pos
    return -1


def pick_pattern(channel, allowed_formats, used, day=0):
    candidates = [p for p in all_patterns(channel) if parts(p)[0] in allowed_formats]
    if not candidates:
        raise ValueError(f"no chart format available for {channel}")
    window = min(RECENT, max(0, len(candidates) - 1))
    recent = set(used[-window:]) if window else set()
    pool = [p for p in candidates if p not in recent] or candidates
    if used:
        last_fmt, last_theme, _ = parts(used[-1])
        fresher = [p for p in pool if parts(p)[0] != last_fmt and parts(p)[1] != last_theme]
        pool = fresher or pool

    def score(p):
        f, t, h = parts(p)
        tie = int(hashlib.sha256(f"{day}:{p}".encode()).hexdigest()[:8], 16)
        return (_last_use(used, 0, f), _last_use(used, 1, t), _last_use(used, 2, h), tie)

    return min(pool, key=score)
