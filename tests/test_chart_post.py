"""Daily chart image posts: AI background (Replicate), exact chart, captions, posting. Offline."""
import os
import sys
from datetime import date, datetime, timezone

from PIL import Image

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "scripts"))

import chart_post as cp  # noqa: E402
import post_buffer  # noqa: E402
import post_facebook  # noqa: E402
import post_gate  # noqa: E402
import render_chart_post as rc  # noqa: E402
import replicate_image as ri  # noqa: E402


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
    assert {m["id"] for m in metrics} <= set(cp.WORLD_SCENES)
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


def test_world_captions_name_the_top_three_the_source_and_the_ai_background():
    title, subtitle, rows, source, caps = cp.world_post(METRIC, RANKED, CFG, ai_bg=True)
    fb = caps["facebook"]
    assert title == "Highest Fertility Rates"
    assert subtitle.startswith("Top 5 countries, in births per woman")
    assert rows[0]["label"] == "6.03"                       # the unit is said once, in the subtitle
    assert "🥇 Chad: 6.03 births per woman" in fb and "🥉 Niger" in fb and "Mali" not in fb
    assert "Source: World Bank" in fb and cp.AI_NOTE in fb
    tags = fb.split("\n")[-1].split()
    assert tags[0] == "#FertilityRate" and len({t.lower() for t in tags}) == len(tags)
    assert "#creatorsearchinsights" in caps["tiktok"]


def test_no_ai_note_when_the_background_is_plain():
    *_, source, caps = cp.world_post(METRIC, RANKED, CFG, ai_bg=False)
    assert cp.AI_NOTE not in caps["facebook"] and cp.AI_NOTE not in source


def test_the_images_are_drawn_at_feed_size(tmp_path, monkeypatch):
    monkeypatch.setattr(rc, "_flag", lambda iso2, cache: None)
    rows = [{"rank": r["rank"], "name": r["country_name"], "iso2": r["iso2"], "value": r["value"],
             "label": f"{r['value']}"} for r in RANKED]
    bar = rc.bar_chart(rows, "Highest Fertility Rates", "TOP 5", ["Source: World Bank"], None,
                       str(tmp_path / "bar.jpg"), str(tmp_path))
    line = rc.line_chart([(2000, 62.7), (2012, 68.1), (2024, 72.2)], [(2000, 67.0), (2024, 73.5)],
                         "Life expectancy in India", "INDIA 2000 → 2024", "62.7 yrs", "72.2 yrs",
                         ["Source: World Bank"], None, str(tmp_path / "line.jpg"))
    bump = rc.bump_chart([(2000, ["A", "B", "C"]), (2012, ["B", "A", "D"]), (2024, ["D", "B", "A"])],
                         "Biggest economies", "The top 3", ["Source: World Bank"], None, str(tmp_path / "bump.jpg"))
    assert Image.open(bar).size == Image.open(line).size == Image.open(bump).size == (1080, 1350)


def test_units_in_words_move_to_the_subtitle_but_symbols_stay():
    assert cp.split_unit(["6.03 births per woman", "5.9 births per woman"]) == (["6.03", "5.9"], "births per woman")
    assert cp.split_unit(["$27.7 trillion", "$18.7 trillion"]) == (["$27.7", "$18.7"], "trillion")
    assert cp.split_unit(["$27.7 trillion", "$900 billion"])[1] == ""
    assert cp.split_unit(["45.2%", "40.1%"]) == (["45.2%", "40.1%"], "")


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
    title, subtitle, source, caps = cp.bump_post(metric, cols, CFG)
    assert caps["title"] == "Countries by GDP (Nominal): 2000 vs 2025"
    assert subtitle == "The top 10 countries in 2000, 2012 and 2025"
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
        def post(self, url, params=None, timeout=None):
            self.url, self.params = url, params
            return Resp({"id": "1", "post_id": "page_1"})
    page = post_facebook.Page("123", "tok", session=Http())
    assert post_facebook.post_photo(page, "https://x/chart.jpg", "hi") == "page_1"
    assert page.http.url.endswith("/123/photos") and page.http.params["url"] == "https://x/chart.jpg"


def test_world_title_for_a_statistic_without_its_own_name():
    metric = dict(METRIC)
    metric.pop("display_label")
    assert cp.world_post(metric, RANKED, CFG)[0] == "Countries by Fertility Rate"
