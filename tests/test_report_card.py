"""The weekly Country Report Card: grading, the two editions' scripts, scheduling. Offline."""
import os
import sys
from datetime import datetime, timezone

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import report_card as rc  # noqa: E402

FIELD = [f"C{i}" for i in range(100)]          # a 100-country field
KNOWN = {iso: iso for iso in FIELD + ["IN", "JP"]}


def _stat(sid, code, unit="pct", direction="up", latest=2023):
    return {"id": sid, "code": code, "unit": unit, "dir": direction, "label": sid, "latest": latest,
            "sparse": False}


def test_grades_are_fifths_of_the_field_best_first():
    assert [rc.grade_for(r, 100) for r in (1, 20, 21, 40, 41, 60, 61, 80, 81, 100)] == list("AABBCCDDFF")
    assert rc.overall(list("AABB")) in ("A", "B") and rc.overall(list("AAAAF")) == "B"


def test_lower_is_better_statistics_rank_the_lowest_first_and_ties_share_a_place():
    ranks = rc._standings({"X": 1.0, "Y": 5.0, "Z": 5.0, "W": 9.0}, lower_better=True)
    assert ranks == {"X": 1, "Y": 2, "Z": 2, "W": 4}
    assert rc._standings({"X": 1.0, "W": 9.0}, lower_better=False) == {"W": 1, "X": 2}


def test_standing_needs_a_real_field_and_a_reading():
    field = {iso: (2023, float(i)) for i, iso in enumerate(FIELD)}
    up = _stat("s", "S")
    best = rc.standing(up, field, "C99")
    assert (best["rank"], best["total"], best["grade"]) == (1, 100, "A")
    assert rc.standing(up, field, "JP") is None                         # no reading, no grade
    assert rc.standing(up, dict(list(field.items())[:20]), "C1") is None   # 20 countries is no field


def test_names_read_naturally():
    assert rc.possessive("Japan") == "Japan's"
    assert rc.possessive("United States") == "the United States'"
    assert rc.possessive("Netherlands") == "the Netherlands'"
    assert rc.ordinal(1) == "1st" and rc.ordinal(12) == "12th" and rc.ordinal(22) == "22nd" and rc.ordinal(103) == "103rd"


def test_figures_are_said_without_symbols_the_voice_trips_on():
    assert rc.spoken_value(_stat("pm25", "P", "ugm3"), 54.05) == "54 micrograms per cubic metre"
    assert rc.spoken_value(_stat("g", "G", "wgi"), -0.18) == "minus 0.18"
    assert rc.spoken_value(_stat("life_exp", "L", "years"), 84.12) == "84.1 years"
    assert rc.spoken_value(_stat("infant_mort", "I", "per_1000"), 2.5) == "2.5 per 1,000 births"
    assert rc.spoken_value(_stat("maternal_mort", "M", "per_100k_births"), 277.4) == "277 per 100,000 births"


def _history(monkeypatch, series_by_code):
    monkeypatch.setattr(rc.hist, "load", lambda code: series_by_code.get(code, {}))


def test_world_card_grades_each_subject_and_names_best_and_weakest(monkeypatch):
    # Japan: richest of 101 on every subject except jobs, where it sits in the middle
    series = {}
    stats = {}
    for subject, ids, _ in rc.SUBJECTS:
        sid = ids[0]
        down = sid in ("homicide", "pm25", "unemployment")
        stats[sid] = _stat(sid, sid.upper(), direction="down" if down else "up")
        pts = {iso: [(2023, float(i))] for i, iso in enumerate(FIELD)}
        jp = 50.0 if sid == "unemployment" else (-1.0 if down else 1000.0)
        pts["JP"] = [(2023, jp)]
        series[sid.upper()] = pts
    _history(monkeypatch, series)
    rows = rc.world_rows("JP", KNOWN, stats)
    assert len(rows) == 8 and [r["now"]["grade"] for r in rows[:7]] == ["A"] * 7
    assert rows[-1]["subject"] == "Jobs" and rows[-1]["now"]["grade"] == "C"
    segs, final = rc.world_script("Japan", rows)
    assert final == "A"
    assert segs[0]["text"].startswith("This is Japan's report card: 8 subjects")
    assert "Most room to grow: jobs." in segs[-1]["text"]
    assert all(s["visual"] for s in segs)


def test_india_card_keeps_only_subjects_where_india_really_climbed(monkeypatch):
    stats = {"electricity": _stat("electricity", "EL"), "unemployment": _stat("unemployment", "UN", direction="down"),
             "internet": _stat("internet", "IT")}
    then = {iso: [(2005, float(i))] for i, iso in enumerate(FIELD)}
    series = {
        # electricity: India 10th from bottom in 2005 -> near the top today (a real climb)
        "EL": {iso: then[iso] + [(2023, float(i))] for i, iso in enumerate(FIELD)} | {"IN": [(2005, 9.5), (2023, 95.5)]},
        # unemployment (lower is better): India's rate fell and it climbed the field
        "UN": {iso: then[iso] + [(2023, float(i))] for i, iso in enumerate(FIELD)} | {"IN": [(2005, 80.5), (2023, 20.5)]},
        # internet: India's place did not change -- left out
        "IT": {iso: then[iso] + [(2023, float(i))] for i, iso in enumerate(FIELD)} | {"IN": [(2005, 50.5), (2023, 50.5)]},
    }
    _history(monkeypatch, series)
    rows = rc.india_rows(KNOWN, stats)
    assert [r["stat"] for r in rows] == ["electricity", "unemployment"]
    segs = rc.india_script(rows, 2005)
    jobs = segs[2]["text"]
    # the figure fell (good news): never "unemployment is 20.5%, up from 80.5%"
    assert "unemployment went from 80.5% to 20.5%, 82nd to 22nd in the world." in jobs and "%, up from" not in jobs
    assert jobs.endswith("Up from grade F to grade B.")


def test_a_shared_unit_is_said_once():
    births = _stat("maternal_mort", "M", "per_100k_births", "down")
    assert rc._then_and_now(births, 277.0, 80.0) == "277 to 80 per 100,000 births"
    assert rc._then_and_now(_stat("e", "E"), 68.8, 99.9) == "68.8% to 99.9%"


def test_report_cards_post_on_saturdays_and_count_for_the_right_channel():
    import post_gate
    import sweep_due as sw
    saturday = datetime(2026, 12, 5, 14, 30, tzinfo=timezone.utc)
    india_morning = datetime(2026, 12, 5, 3, 30, tzinfo=timezone.utc)      # 09:00 IST
    assert "report_card" in sw.due_jobs(saturday, [], True)
    assert "india_report" in sw.due_jobs(india_morning, [], True) and "india_short" not in sw.due_jobs(india_morning, [], True)
    assert "report_card" not in sw.due_jobs(saturday, ["report-20261205-140500"], True)
    assert "india_report" in sw.due_jobs(india_morning, ["report-20261205-140500"], True)   # the world card is not India's
    assert "report_card" not in sw.due_jobs(datetime(2026, 12, 4, 15, 0, tzinfo=timezone.utc), [], True)
    # a Saturday that is the long video's day moves the world card to Sunday (India's stays)
    long_saturday = datetime(2026, 12, 19, 14, 30, tzinfo=timezone.utc)
    assert "report_card" not in sw.due_jobs(long_saturday, [], True)
    assert "india_report" in sw.due_jobs(long_saturday.replace(hour=3, minute=30), [], True)
    assert "report_card" in sw.due_jobs(datetime(2026, 12, 20, 14, 30, tzinfo=timezone.utc), [], True)
    stamp = "2026-11-28T13:05:00Z"
    releases = [{"tagName": "report-india-20261128-130500", "publishedAt": stamp},
                {"tagName": "report-20261128-140500", "publishedAt": stamp}]
    assert len(post_gate.channel_release_times(releases, "india")) == 1
    assert len(post_gate.channel_release_times(releases, "world")) == 1


def test_world_pool_skips_india_and_cards_below_a_c(monkeypatch):
    calls = []

    def fake_rows(iso, known, stats=None):
        calls.append(iso)
        grade = "F" if iso == "US" else "B"
        return [{"subject": s, "stat": ids[0], "now": {"grade": grade, "rank": 5, "total": 100}, "said": "x"}
                for s, ids, _ in rc.SUBJECTS]
    monkeypatch.setattr(rc, "world_rows", fake_rows)
    countries = [{"iso2": iso, "name": iso} for iso in ("US", "CN", "IN")]
    card = rc.build("world", countries, history=[])
    assert card["iso2"] == "CN" and calls == ["US", "CN"]            # US (all F) is skipped, never India
    assert rc.build("world", countries, history=["CN"])["iso2"] == "CN"   # the only passing country
