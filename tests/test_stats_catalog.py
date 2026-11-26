"""The 30-category statistics catalogue: verification, ranking from history, India stories. Offline."""
import json
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import build_stats_catalog as build  # noqa: E402
import fetch_rankings_stats as frs  # noqa: E402
import stats_catalog as sc  # noqa: E402

ROOT = os.path.join(os.path.dirname(__file__), "..")
COUNTRIES = [{"iso2": c, "name": n} for c, n in (("US", "United States"), ("CN", "China"), ("IN", "India"),
                                                 ("JP", "Japan"))]


def test_every_candidate_is_well_formed():
    with open(os.path.join(ROOT, "config", "stats_catalog_candidates.json"), encoding="utf-8") as fh:
        stats = json.load(fh)["stats"]
    assert len(stats) >= 110
    assert len({s["id"] for s in stats}) == len(stats) and len({s["code"] for s in stats}) == len(stats)
    for s in stats:
        assert s["dir"] in ("up", "down", "neutral") and s["title"] and s["label"] and s["scene"], s["id"]
        assert frs.format_value(s["unit"], 12.345) != "12.345", f"{s['id']}: unit {s['unit']} has no format"


def test_coverage_keeps_well_reported_statistics_and_drops_thin_ones():
    full = {f"C{i}": [(2000, 1.0), (2012, 2.0), (2023, 3.0)] for i in range(130)}
    recent, latest, race_ok = build.coverage(full, this_year=2026)
    assert (recent, latest, race_ok) == (130, 2023, True)
    assert build.verdict(recent, latest, 2026)[0] is True
    thin = {f"C{i}": [(2023, 1.0)] for i in range(60)}
    assert build.verdict(*build.coverage(thin, 2026)[:2], 2026)[0] is False
    old = {f"C{i}": [(2010, 1.0)] for i in range(150)}
    assert build.verdict(*build.coverage(old, 2026)[:2], 2026)[0] is False
    covid = {f"C{i}": [(2000, 1.0), (2020, 2.0)] for i in range(150)}           # last full year 2020
    assert build.verdict(*build.coverage(covid, 2026)[:2], 2026)[0] is False
    surveys = {f"C{i}": [(2016 + i % 8, 1.0)] for i in range(150)}               # different years
    assert build.verdict(*build.coverage(surveys, 2026)[:2], 2026) == (True, "sparse")
    no_history = {f"C{i}": [(2020, 1.0), (2023, 2.0)] for i in range(150)}
    assert build.coverage(no_history, 2026)[2] is False


def test_ranked_from_history_uses_latest_readings_and_drops_stale_ones(monkeypatch):
    saved = {"US": [(2022, 5.0), (2023, 6.0)], "CN": [(2023, 9.0)], "IN": [(2015, 50.0)],   # India too old
             "JP": [(2023, 6.0)], "1W": [(2023, 100.0)]}
    monkeypatch.setattr(sc.hist, "load", lambda code: saved)
    metric = sc.as_metric({"id": "x", "code": "X", "cat": "Economy", "label": "X", "title": "Most X",
                           "unit": "pct", "dir": "up"})
    rows = sc.ranked(metric, COUNTRIES, top_n=10)
    assert [r["country_name"] for r in rows] == ["China", "United States", "Japan"]
    assert rows[1]["rank"] == rows[2]["rank"] == 2 and rows[1]["tied"]          # a tie shares its rank


def test_india_only_gets_good_news_statistics():
    up = {"direction": "up"}
    down = {"direction": "down"}
    rising_pts = [(y, 10 + (y - 2000)) for y in range(2000, 2021, 2)]
    falling_pts = [(y, 40 - (y - 2000)) for y in range(2000, 2021, 2)]
    assert sc.india_story_ok(up, rising_pts) and not sc.india_story_ok(up, falling_pts)
    assert sc.india_story_ok(down, falling_pts) and not sc.india_story_ok(down, rising_pts)
    assert not sc.india_story_ok({"direction": "neutral"}, rising_pts)
    flat = [(y, 0.70 + (y - 2000) * 0.001) for y in range(2000, 2021, 2)]       # 0.70 -> 0.72: no story
    short = [(y, 1 + y - 2014) for y in range(2014, 2021)]                       # 7 years: too short
    assert not sc.india_story_ok(up, flat) and not sc.india_story_ok(up, short)


def test_rankings_compare_like_with_like_years(monkeypatch):
    saved = {"FR": [(2023, 100.0)], "ES": [(2020, 36.0)], "PL": [(2023, 88.0)], "US": [(2022, 45.0)]}
    monkeypatch.setattr(sc.hist, "load", lambda code: saved)
    countries = [{"iso2": c, "name": c} for c in saved]
    metric = dict(sc.as_metric({"id": "t", "code": "T", "cat": "Tourism", "label": "T", "title": "T",
                                "unit": "count", "dir": "up", "latest": 2022}))
    assert [r["country_name"] for r in sc.ranked(metric, countries)] == ["FR", "PL", "US"]   # no 2020 Spain


def test_new_units_read_naturally():
    assert frs.format_value("per_1000", 2.53) == "2.53 per 1,000"
    assert frs.format_value("per_1000", 9.5) == "9.5 per 1,000" and frs.format_value("per_1000", 12.34) == "12.3 per 1,000"
    assert frs.format_value("wgi", 1.8432) == "+1.84"
    assert frs.format_value("tonnes_big", 7_400_000) == "7.4M tonnes"
    assert frs.format_value("kwh", 12345.6) == "12,346 kWh"


def test_catalogue_countdowns_use_the_compact_rows_and_read_their_units():
    import generate_rankings_script as g
    from spoken_text import to_spoken
    metric = {"id": "cat_doctors", "label": "Doctors per 1,000 people", "display_label": "Most Doctors per Person",
              "unit": "per_1000", "compact_phrasing": True}
    ranked = [{"rank": 2, "country_name": "Monaco", "iso2": "MC", "value": 8.6, "tied": False},
              {"rank": 1, "country_name": "Cuba", "iso2": "CU", "value": 9.5, "tied": False}]
    _, narration, _ = g._fallback_script(metric, ranked)
    assert "Number 1: Cuba, at 9.5 per 1,000." in narration and "with a Doctors" not in narration
    assert "by doctors per 1,000 people" in narration
    assert to_spoken("at 518 per 100k births") == "at 518 per 100,000 births"
    assert to_spoken("at 14,655 kWh") == "at 14,655 kilowatt hours"
    assert to_spoken("a score of +1.84") == "a score of 1.84"


def test_batch_two_scores_explain_their_scale_and_researchers_read_per_million():
    import generate_longform_rankings as lf
    import sync_voice_metrics as sv
    assert frs.format_value("per_million", 18059.4) == "18,059 per million"
    # a governance score near zero: "up 0.40 points", never "up 400%"
    assert lf._change_text("wgi", (2015, 0.1), (2025, 0.5)) == "up 0.40 points over the past decade"
    stats = {s["id"]: s for s in sc.load()}
    batch = sv.BATCHES[2]
    for sid, note in batch["positive"].items():
        e = sv.entry(stats[sid], note=note)
        assert e["note"] and e["compact_phrasing"], sid
        if stats[sid]["unit"] == "wgi":
            assert "minus 2.5" in e["note"] and "higher is better" in e["note"]
    assert "literacy" not in batch["positive"] and "poverty" not in batch["negative"]
    gini = sv.entry(stats["gini"], batch["negative"]["gini"])
    assert gini["tone"] == "serious" and "Gini index" in gini["note"]


def test_governance_scores_that_look_the_same_are_a_tie(monkeypatch):
    saved = {"FI": [(2025, 2.0131)], "DK": [(2025, 2.0074)], "LU": [(2025, 1.7112)], "LI": [(2025, 1.7071)]}
    monkeypatch.setattr(sc.hist, "load", lambda code: saved)
    countries = [{"iso2": c, "name": c} for c in saved]
    metric = sc.as_metric({"id": "rl", "code": "GOV_WGI_RL.EST", "cat": "Government", "label": "Rule of law",
                           "title": "Strongest Rule of Law", "unit": "wgi", "dir": "up", "latest": 2025})
    rows = sc.ranked(metric, countries)
    assert [(r["rank"], r["tied"]) for r in rows] == [(1, True), (1, True), (3, True), (3, True)]
    monkeypatch.setattr(frs, "_get_live_values", lambda code, known_iso2=None: {
        iso: {"value": pts[0][1], "year": 2025} for iso, pts in saved.items()})
    cfg = {"metrics": [{"id": "rl", "unit": "wgi", "source_type": "live", "wb_indicator": "X",
                        "sort_direction": "desc"}]}
    live = frs.get_ranked("rl", countries, top_n=4, metrics_cfg=cfg)
    assert [r["rank"] for r in live] == [1, 1, 3, 3] and live[0]["value"] == 2.01


def test_catalogue_notes_are_read_word_for_word(monkeypatch):
    import generate_rankings_script as g
    src = open(g.__file__, encoding="utf-8").read()
    assert 'metric.get("catalog_batch") and metric.get("note")' in src
    metric = {"id": "cat_gini", "label": "Income inequality (Gini)", "display_label": "Most Unequal Countries",
              "unit": "index", "compact_phrasing": True, "catalog_batch": True,
              "countdown_phrase": "most unequal countries by income", "note": "only recent surveys count"}
    ranked = [{"rank": 1, "country_name": "Colombia", "iso2": "CO", "value": 54.4, "tied": False}]
    _, narration, _ = g._fallback_script(metric, ranked)
    assert "One note before we start: only recent surveys count." in narration
