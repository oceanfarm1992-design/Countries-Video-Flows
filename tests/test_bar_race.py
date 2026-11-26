"""Bar-chart race: data per year, smooth overtakes, the caption story, rotation. Offline."""
import os
import sys

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import bar_race as br  # noqa: E402

COUNTRIES = [{"iso2": c, "name": n} for c, n in (("US", "United States"), ("CN", "China"), ("JP", "Japan"),
                                                 ("IN", "India"))]
SAVED = {"US": [(2000, 10.0), (2001, 11.0), (2002, 12.0)],
         "CN": [(2000, 1.0), (2001, 6.0), (2002, 13.0)],
         "JP": [(2000, 5.0), (2001, 5.0)],                     # stops reporting after 2001
         "IN": [(2000, 0.5), (2002, 3.0)],                     # a gap in 2001
         "1W": [(2000, 40.0), (2001, 45.0), (2002, 50.0)]}


def _table(monkeypatch):
    monkeypatch.setattr(br.hist, "load", lambda code: SAVED)
    monkeypatch.setattr(br.cp, "BUMP_MIN_COUNTRIES", 3)
    return br.race_years("X", COUNTRIES)


def test_each_year_holds_real_countries_with_gaps_filled_but_never_past_their_last_year(monkeypatch):
    table, iso_of = _table(monkeypatch)
    assert sorted(table) == [2000, 2001, 2002]
    assert "World" not in table[2000] and iso_of["China"] == "CN"
    assert table[2001]["India"] == 0.5          # the 2001 gap carries 2000's reading
    assert "Japan" not in table[2002]           # no invented reading after its latest year


def test_overtakes_glide_and_values_move_linearly(monkeypatch):
    table, _ = _table(monkeypatch)
    years = sorted(table)
    ranks = br.ranks_by_year(table)
    assert ranks[2001]["United States"] == 0 and ranks[2002]["China"] == 0
    rows, year = br.frame_state(table, ranks, years, 1.5)
    pos = {n: p for n, _, p in rows}
    val = {n: v for n, v, _ in rows}
    assert year == 2001.5 and abs(val["China"] - 9.5) < 1e-9
    assert 0 < pos["China"] < 1 and 0 < pos["United States"] < 1   # mid-overtake, both between slots
    rows_end, _ = br.frame_state(table, ranks, years, 2.0)
    assert rows_end[0][0] == "China"


def test_the_story_names_a_new_leader_or_the_biggest_climber():
    table = {2000: {"A": 10, "B": 5, "C": 1}, 2024: {"B": 20, "A": 10, "C": 2}}
    assert br.story(table, 2000, 2024).startswith("A led in 2000. In 2024 it's B.")
    table = {2000: {"A": 10, "B": 5, "C": 1, "D": 0.5}, 2024: {"A": 30, "D": 20, "B": 6, "C": 2}}
    assert "watch D climb from number 4 to number 2" in br.story(table, 2000, 2024)


def test_the_statistic_raced_least_recently_goes_next():
    metrics = [{"id": "a"}, {"id": "b"}, {"id": "c"}]
    assert br.pick_metric(metrics, 0, ["a", "b"])["id"] == "c"
    assert br.pick_metric(metrics, 7, [])["id"] == "b"       # the weekly rotation when none were raced


def test_captions_carry_the_source_and_no_ai_claim(monkeypatch):
    table, _ = _table(monkeypatch)
    metric = {"id": "gdp_nominal", "label": "GDP (Nominal)", "wb_indicator": "NY.GDP.MKTP.CD", "unit": "usd_big"}
    cfg = {"hashtags_data": {"youtube": "#Shorts #worldrankings", "facebook": "#worldrankings", "tiktok": "#fyp"}}
    title, yt, fb, tt, tags = br.captions(metric, sorted(table), table, cfg, "")
    assert title.endswith("#Shorts") and "2000 → 2002" in title
    assert "indicator NY.GDP.MKTP.CD" in yt and "https://data.worldbank.org/indicator/NY.GDP.MKTP.CD" in yt
    assert "AI" not in yt and "#barchartrace" in fb and "#creatorsearchinsights" in tt
    assert tags[0] == "bar chart race"


def test_india_races_take_turns_least_recent_first():
    import bar_race_india as bi
    assert bi.pick_race([]) == bi.WORLD_RACES[0]
    used = bi.races()[:-1]
    assert bi.pick_race(used) == bi.races()[-1]
    assert bi.pick_race(bi.races() + ["population"]) == bi.races()[1]


def test_india_story_leads_with_india():
    import bar_race_india as bi
    table = {2000: {"India": 61, "China": 97, "US": 100}, 2024: {"India": 99, "China": 100, "US": 100}}
    s = bi.india_story(table, 2000, 2024, peers=True, fmt=lambda v: f"{v:.0f}%")
    assert s.startswith("India: 61% in 2000, 99% in 2024, the biggest jump")
    world = {2000: {"US": 10, "Japan": 5, "India": 0.5, "X": 1}, 2024: {"US": 30, "India": 4, "Japan": 4.2, "X": 2}}
    assert "India climbs from number 4 to number 3 in the world" in bi.india_story(world, 2000, 2024, peers=False)
