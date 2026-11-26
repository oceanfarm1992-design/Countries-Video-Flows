"""Comparison Shorts: two core rows + two rotating catalogue rows, one shared winner rule. Offline."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import comparison_rules as cr  # noqa: E402
import generate_comparison_script as gc  # noqa: E402


def _row(a, b, **kw):
    return dict({"label": "X", "unit": "pct", "value_a": a, "value_b": b, "comparable": True}, **kw)


def test_higher_wins_lower_better_flips_and_lookalikes_tie():
    assert cr.winner(_row(5.0, 3.0)) == "a"
    assert cr.winner(_row(5.0, 3.0, lower_better=True)) == "b"            # inflation: lower wins
    assert cr.winner(_row(5.01, 5.04)) is None                            # both show "5.0%"
    assert cr.winner(_row(5.0, 3.0, comparable=False)) is None
    assert cr.score([_row(5, 3), _row(5, 3, lower_better=True), _row(1, 1)]) == (1, 1)


def test_catalogue_rows_are_recent_fair_and_from_different_categories(monkeypatch):
    stats = [{"id": "inflation", "code": "I", "cat": "Economy", "label": "Inflation", "unit": "pct", "dir": "down"},
             {"id": "unemp", "code": "U", "cat": "Jobs", "label": "Unemployment", "unit": "pct", "dir": "down"},
             {"id": "gdpg", "code": "G", "cat": "Economy", "label": "GDP growth", "unit": "pct", "dir": "up"},
             {"id": "pop", "code": "P", "cat": "Population", "label": "Population", "unit": "count", "dir": "neutral"},
             {"id": "old", "code": "O", "cat": "Health", "label": "Old", "unit": "pct", "dir": "up"}]
    saved = {"I": {"AA": [(2024, 3.0)], "BB": [(2024, 9.0)]},
             "U": {"AA": [(2023, 5.0)], "BB": [(2024, 4.0)]},
             "G": {"AA": [(2024, 2.0)], "BB": [(2024, 4.0)]},
             "P": {"AA": [(2024, 1.0)], "BB": [(2024, 2.0)]},
             "O": {"AA": [(2010, 1.0)], "BB": [(2010, 2.0)]}}
    monkeypatch.setattr(gc.stats_catalog, "load", lambda: stats)
    monkeypatch.setattr(gc.hist, "load", lambda code: saved[code])
    rows = gc.catalog_rows("AA", "BB", seed=0, this_year=2026)
    assert len(rows) == 2
    assert all(r["comparable"] for r in rows) and "cat_pop" not in [r["key"] for r in rows]
    assert "cat_old" not in [r["key"] for r in rows]                       # 2010 is too old
    assert len({r["label"] for r in rows}) == 2
    cats = {"cat_inflation": "Economy", "cat_gdpg": "Economy", "cat_unemp": "Jobs"}
    assert len({cats[r["key"]] for r in rows}) == 2                         # never two from one category
    infl = next((r for r in rows if r["key"] == "cat_inflation"), None)
    if infl:
        assert infl["lower_better"] and cr.winner(infl) == "a"              # 3% beats 9%


def test_a_pair_keeps_its_statistics_for_the_day_but_pairs_differ():
    assert gc.pair_seed("IN", "CN", 100) == gc.pair_seed("CN", "IN", 100)
    assert gc.pair_seed("IN", "CN", 100) != gc.pair_seed("IN", "BR", 100)


def test_rows_lead_with_two_core_stats_then_the_catalogue(monkeypatch):
    core = {k: {"label": k, "unit": "usd", "value": 1.0, "year": 2024} for k in gc.ROW_PRIORITY}
    monkeypatch.setattr(gc, "catalog_rows", lambda a, b, seed: [{"key": "cat_x"}, {"key": "cat_y"}])
    rows = gc.build_rows(core, core, "AA", "BB", 1)
    assert [r["key"] for r in rows] == ["gdp_per_capita", "life_expectancy", "cat_x", "cat_y"]
    monkeypatch.setattr(gc, "catalog_rows", lambda a, b, seed: [])
    assert len(gc.build_rows(core, core, "AA", "BB", 1)) == gc.MAX_ROWS     # topped up from the core list
