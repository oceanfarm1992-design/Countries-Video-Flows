"""Daily chart image posts: AI background (Replicate), exact chart, captions, posting. Offline."""
import os
import sys
from datetime import date, datetime, timezone

from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import chart_formats_rank as rank  # noqa: E402
import chart_formats_time as timefmt  # noqa: E402
import chart_patterns  # noqa: E402
import chart_post as cp  # noqa: E402
import post_buffer  # noqa: E402
import post_facebook  # noqa: E402
import post_gate  # noqa: E402
import replicate_image as ri  # noqa: E402
from chart_style import HEADERS, THEMES, Post  # noqa: E402


class Resp:
    status_code, text = 200, ""

    def __init__(self, data=None, content=b""):
        self.data, self.content = data, content

    def raise_for_status(self):
        pass

    def json(self):
        return self.data


class FakeReplicate:
    def __init__(self, first, polls=(), image=b"JPEGDATA"):
        self.first, self.polls, self.image, self.calls = first, list(polls), image, []

    def post(self, url, json=None, headers=None, timeout=None):
        self.calls.append(("post", url, json, headers))
        return Resp(self.first)

    def get(self, url, headers=None, timeout=None):
        self.calls.append(("get", url))
        return Resp(self.polls.pop(0)) if url.endswith("/poll") else Resp(content=self.image)


def test_no_key_means_a_plain_background(tmp_path, monkeypatch):
    monkeypatch.delenv("REPLICATE_API_KEY", raising=False)
    monkeypatch.delenv("REPLICATE_API_TOKEN", raising=False)
    assert ri.generate_background("a port", str(tmp_path / "bg.jpg")) is None


def test_flux_schnell_picture_is_saved_and_the_prompt_forbids_text(tmp_path):
    http = FakeReplicate({"status": "succeeded", "output": ["https://x/out.jpg"]})
    dest = ri.generate_background("a port at dawn", str(tmp_path / "bg.jpg"), token="t", http=http)
    assert dest and open(dest, "rb").read() == b"JPEGDATA"
    _, url, body, headers = http.calls[0]
    assert "flux-schnell" in url and headers["Authorization"] == "Bearer t"
    assert body["input"]["prompt"].startswith("a port at dawn") and "no text" in body["input"]["prompt"]


def test_the_illustration_style_asks_for_a_flat_drawing_on_white():
    prompt = ri.build_prompt("a microscope", style="illustration")
    assert prompt.startswith("a microscope") and "flat vector illustration" in prompt and "white background" in prompt


def test_a_slow_prediction_is_polled_until_it_finishes(tmp_path):
    http = FakeReplicate({"status": "starting", "urls": {"get": "https://x/poll"}},
                         polls=[{"status": "processing", "urls": {"get": "https://x/poll"}},
                                {"status": "succeeded", "output": "https://x/out.jpg"}])
    assert ri.generate_background("x", str(tmp_path / "bg.jpg"), token="t", http=http, sleep=lambda s: None)


def test_a_failed_prediction_falls_back(tmp_path):
    http = FakeReplicate({"status": "failed", "error": "nsfw"})
    assert ri.generate_background("x", str(tmp_path / "bg.jpg"), token="t", http=http) is None


def test_every_statistic_has_a_scene_and_the_rotation_covers_them_all():
    import fetch_rankings_stats as frs
    metrics = frs.load_metrics()["metrics"]
    assert all(cp.scene_for(m) != "a globe" for m in metrics), [m["id"] for m in metrics if cp.scene_for(m) == "a globe"]
    firsts = {cp.world_candidates(metrics, d)[0]["id"] for d in range(len(metrics))}
    assert len(firsts) == len(metrics)
    assert cp.world_candidates(metrics, 0, skip={metrics[0]["id"]})[0]["id"] != metrics[0]["id"]
    assert {m["id"] for m in cp.rising.METRICS} <= set(cp.INDIA_SCENES)


def test_the_india_post_never_repeats_todays_india_rising_short():
    for offset in range(20):
        today = date(2026, 11, 23 + offset % 7) if offset < 7 else date(2026, 12, offset)
        d = cp.india_series.day_number(today)
        pick = cp.india_metric(cp.day_number(today), today)
        if cp.india_series.series_for(d) == "rising":
            assert pick["id"] != cp.rising.pick_metric(cp.india_series.rotation_for(d))["id"]


RANKED = [{"rank": i + 1, "country_name": n, "iso2": c, "value": v, "year_or_edition": 2024,
           "source_label": "World Bank", "tied": False}
          for i, (n, c, v) in enumerate([("Chad", "TD", 6.03), ("Somalia", "SO", 6.01), ("Niger", "NE", 5.93),
                                         ("Mali", "ML", 5.51), ("Angola", "AO", 5.05)])]
METRIC = {"id": "fertility_rate", "label": "Fertility Rate", "display_label": "Highest Fertility Rates",
          "unit": "births", "source_type": "live", "wb_indicator": "SP.DYN.TFRT.IN", "sort_direction": "desc"}
CFG = {"hashtags_data": {"facebook": "#worldrankings #FertilityRate #statistics", "tiktok": "#fyp #facts"}}


COUNTRIES = [{"iso2": r["iso2"], "name": r["country_name"], "lat": 10.0, "lon": 10.0 * i}
             for i, r in enumerate(RANKED)]


def test_world_captions_name_the_top_three_the_source_and_the_ai_note():
    rows, unit = cp.rank_rows(METRIC, RANKED, COUNTRIES)
    credit, years, caps = cp.world_rank_captions(METRIC, rows, RANKED, CFG, ai=True)
    fb = caps["facebook"]
    assert unit == "births per woman" and rows[0]["label"] == "6.03"   # the unit is said once
    assert rows[0]["lat"] == 10.0                                      # the map format can place it
    assert "🥇 Chad: 6.03 births per woman" in fb and "🥉 Niger" in fb and "Mali" not in fb
    assert credit.startswith("Source: World Bank") and cp.AI_NOTE in fb
    tags = fb.split("\n")[-1].split()
    assert tags[0] == "#FertilityRate" and len({t.lower() for t in tags}) == len(tags)
    assert "#creatorsearchinsights" in caps["tiktok"]


def test_no_ai_note_when_there_is_no_illustration():
    rows, _ = cp.rank_rows(METRIC, RANKED, COUNTRIES)
    assert cp.AI_NOTE not in cp.world_rank_captions(METRIC, rows, RANKED, CFG, ai=False)[2]["facebook"]


HIST = {"order": ["Chad", "Somalia", "Niger", "Mali", "Angola"],
        "series": {n: {y: v - (2024 - y) * 0.03 * (k + 1) for y in range(2000, 2025)}
                   for k, (n, v) in enumerate([("Chad", 6.03), ("Somalia", 6.01), ("Niger", 5.93),
                                               ("Mali", 5.51), ("Angola", 5.05)])},
        "iso2": {r["country_name"]: r["iso2"] for r in RANKED},
        "columns": [(2000, ["Niger", "Somalia", "Mali", "Chad", "Angola"]),
                    (2012, ["Niger", "Somalia", "Chad", "Mali", "Angola"]),
                    (2024, ["Chad", "Somalia", "Niger", "Mali", "Angola"])],
        "fmt": lambda v: f"{v:.2f}", "unit": "births per woman"}
INDIA = {"india": [(y, 62.7 + (y - 2000) * 0.4) for y in range(2000, 2025)],
         "world": [(y, 67 + (y - 2000) * 0.27) for y in range(2000, 2025)],
         "peers": {"China": [(y, 71 + (y - 2000) * 0.3) for y in range(2000, 2025)],
                   "United States": [(y, 76.6 + (y - 2000) * 0.1) for y in range(2000, 2025)]},
         "fmt": lambda v: f"{v:.1f} yrs"}


def _post(tmp_path, name, theme="paper", header="bar"):
    return Post("Highest Fertility Rates", "Top 5 countries, in births per woman", ["Source: World Bank"],
                str(tmp_path / f"{name}.jpg"), theme, header, kicker="TOP 5")


def test_every_format_draws_a_feed_sized_image(tmp_path):
    rows, _ = cp.rank_rows(METRIC, RANKED, COUNTRIES)
    for name, fn in rank.FORMATS.items():
        assert Image.open(fn(_post(tmp_path, f"r_{name}"), rows)).size == (1080, 1350), name
    for name, fn in timefmt.WORLD_FORMATS.items():
        assert Image.open(fn(_post(tmp_path, f"w_{name}"), HIST)).size == (1080, 1350), name
    for name, fn in timefmt.INDIA_FORMATS.items():
        assert Image.open(fn(_post(tmp_path, f"i_{name}"), INDIA)).size == (1080, 1350), name


def test_every_theme_and_title_style_draws(tmp_path):
    rows, _ = cp.rank_rows(METRIC, RANKED, COUNTRIES)
    for k, theme in enumerate(THEMES):
        header = HEADERS[k % len(HEADERS)]
        assert Image.open(rank.bar(_post(tmp_path, theme, theme, header), rows)).size == (1080, 1350)


def test_there_are_well_over_100_looks_per_channel():
    assert len(chart_patterns.all_patterns("world")) >= 300
    assert len(chart_patterns.all_patterns("india")) >= 100


def test_the_look_changes_every_day_and_cycles_through_everything():
    used = []
    for day in range(len(chart_patterns.WORLD_FORMATS) * 2):
        p = chart_patterns.pick_pattern("world", chart_patterns.WORLD_FORMATS, used, day)
        if used:
            f0, t0, _ = chart_patterns.parts(used[-1])
            f1, t1, _ = chart_patterns.parts(p)
            assert f1 != f0 and t1 != t0                     # never yesterday's format or theme
        used.append(p)
    first = [chart_patterns.parts(p)[0] for p in used[:len(chart_patterns.WORLD_FORMATS)]]
    assert sorted(first) == sorted(chart_patterns.WORLD_FORMATS)   # every format before any repeats
    assert len(set(used)) == len(used)


def test_a_pattern_waits_for_the_recent_window_before_coming_back():
    used = []
    for day in range(150):
        used.append(chart_patterns.pick_pattern("india", chart_patterns.INDIA_FORMATS, used, day))
    for k, p in enumerate(used):
        window = used[max(0, k - min(chart_patterns.RECENT, 119)):k]
        assert p not in window


def test_formats_that_need_history_are_only_offered_with_it():
    used = []
    p = chart_patterns.pick_pattern("world", ["bar", "cards"], used)
    assert chart_patterns.parts(p)[0] in {"bar", "cards"}


def test_past_patterns_are_read_from_the_log(tmp_path):
    log = tmp_path / "log.csv"
    log.write_text('2026-11-22T09:08:09Z,india,life,"t",success\n'
                   '2026-11-23T07:31:00Z,india,gdp,"t",success,peers/night/badge\n'
                   '2026-11-23T12:01:00Z,world,gdp_nominal,"t",success,treemap/cream/bar\n', encoding="utf-8")
    assert chart_patterns.used_patterns(str(log), "india") == ["peers/night/badge"]


def test_units_in_words_move_to_the_subtitle_but_symbols_stay():
    assert cp.split_unit(["6.03 births per woman", "5.9 births per woman"]) == (["6.03", "5.9"], "births per woman")
    assert cp.split_unit(["$27.7 trillion", "$18.7 trillion"]) == (["$27.7 trillion", "$18.7 trillion"], "")
    assert cp.split_unit(["$27.7 trillion", "$900 billion"])[1] == ""
    assert cp.split_unit(["45.2%", "40.1%"]) == (["45.2%", "40.1%"], "")
    assert rank.compact("$27.72 trillion") == "$27.72T"


def test_treemap_rectangles_fill_the_box_in_proportion():
    rects = rank._squarify([50, 30, 20], 0, 0, 100, 100)
    areas = [w * h for _, _, w, h in rects]
    assert [round(a) for a in areas] == [5000, 3000, 2000]


def test_then_and_now_columns_come_from_the_saved_history(monkeypatch):
    countries = [{"iso2": c, "name": n} for c, n in (("US", "United States"), ("CN", "China"), ("IN", "India"))]
    saved = {"US": [(2000, 10), (2012, 16), (2024, 29)], "CN": [(2000, 1), (2012, 8), (2024, 19)],
             "IN": [(2000, 0.5), (2012, 1.8), (2024, 3.9)], "1W": [(2000, 30), (2012, 70), (2024, 110)]}
    monkeypatch.setattr(cp.hist, "load", lambda code: saved)
    monkeypatch.setattr(cp, "BUMP_MIN_COUNTRIES", 3)
    cols = cp.bump_columns("NY.GDP.MKTP.CD", countries, top_n=2)
    assert cols == [(2000, ["United States", "China"]), (2012, ["United States", "China"]),
                    (2024, ["United States", "China"])]          # the World aggregate is never ranked
    monkeypatch.setattr(cp, "BUMP_MIN_COUNTRIES", 4)
    assert cp.bump_columns("NY.GDP.MKTP.CD", countries) is None  # too few countries reported


def test_then_and_now_captions_name_the_newcomers():
    metric = {"id": "gdp_nominal", "label": "GDP (Nominal)", "wb_indicator": "NY.GDP.MKTP.CD", "unit": "usd_big"}
    cols = [(2000, ["United States", "Japan", "Mexico"]), (2012, ["United States", "China", "Japan"]),
            (2025, ["United States", "China", "India"])]
    credit, caps = cp.world_time_captions(metric, {"columns": cols}, CFG, ai=True)
    assert caps["title"] == "Countries by GDP (Nominal): 2000 vs 2025"
    assert "New in the top 10 since 2000: China, India" in caps["facebook"]
    assert "indicator NY.GDP.MKTP.CD" in caps["facebook"]


def test_chart_releases_never_hold_back_a_video():
    stamp = datetime(2026, 11, 22, 12, 0, tzinfo=timezone.utc).isoformat().replace("+00:00", "Z")
    releases = [{"tagName": "chart-world-20261122-120000", "publishedAt": stamp},
                {"tagName": "chart-india-20261122-073000", "publishedAt": stamp}]
    assert post_gate.channel_release_times(releases, "world") == []
    assert post_gate.channel_release_times(releases, "india") == []


def test_buffer_sends_an_image_asset(monkeypatch):
    sent = {}
    monkeypatch.setattr(post_buffer, "gql", lambda token, q, v: sent.update(v) or
                        {"createPost": {"__typename": "PostActionSuccess", "post": {"id": "p1"}}})
    ok, _ = post_buffer.create_post("t", "ch", "caption", None, {"facebook": {"type": "post"}},
                                    image_url="https://x/chart.jpg")
    assert ok and sent["input"]["assets"] == [{"image": {"url": "https://x/chart.jpg"}}]


def test_facebook_photo_post(monkeypatch):
    class Http:
        def post(self, url, params=None, timeout=None, files=None):
            self.url, self.params, self.files = url, params, files
            return Resp({"id": "1", "post_id": "page_1"})
    monkeypatch.setattr(post_facebook, "fetch_bytes", lambda url: b"JPEG")
    page = post_facebook.Page("123", "tok", session=Http())
    assert post_facebook.post_photo(page, "https://x/chart.jpg", "hi") == "page_1"
    assert page.http.url.endswith("/123/photos") and page.http.files["source"][1] == b"JPEG"


def test_world_title_for_a_statistic_without_its_own_name():
    metric = dict(METRIC)
    metric.pop("display_label")
    assert cp.chart_title(metric) == "Countries by Fertility Rate"
