#!/usr/bin/env python3
"""
The one winner rule for the comparison Shorts -- the narration, the animated table and the
still table all use it, so the voice, the badge and the scoreboard always agree.

  - only comparable rows have a winner (population is shown, never "won")
  - higher wins, unless the row is lower_better (inflation, homicides, infant deaths...)
  - figures that DISPLAY the same (82.04 vs 82.01 -> "82.0 yrs") are a tie
"""
from fetch_country_stats import format_value as country_format
from fetch_rankings_stats import format_value as rankings_format


def shown(row, value):
    """The figure as it appears on screen (catalogue rows use the rankings formatter)."""
    fmt = rankings_format if row.get("catalog") else country_format
    return fmt(row["unit"], value)


def winner(row):
    """'a', 'b' or None."""
    if not row.get("comparable"):
        return None
    if shown(row, row["value_a"]) == shown(row, row["value_b"]) or row["value_a"] == row["value_b"]:
        return None
    a_higher = row["value_a"] > row["value_b"]
    if row.get("lower_better"):
        return "b" if a_higher else "a"
    return "a" if a_higher else "b"


def score(rows):
    """(wins for a, wins for b)."""
    won = [winner(r) for r in rows]
    return won.count("a"), won.count("b")
