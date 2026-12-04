"""Offline smoke tests: no network, no API keys. Run with `python -m pytest tests`."""
import json
import os
import py_compile
import sys
from datetime import datetime, timezone
from glob import glob

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
sys.path.insert(0, os.path.join(ROOT, "scripts"))
os.chdir(ROOT)

import daily_variation  # noqa: E402
import fact_check  # noqa: E402
import post_gate  # noqa: E402
from fetch_rankings_stats import _assign_competition_ranks, format_value, get_ranked, load_metrics  # noqa: E402
import generate_comparison_script as comparison  # noqa: E402
import generate_rankings_script as rankings  # noqa: E402


def _countries():
    with open("config/countries.json", encoding="utf-8") as fh:
        return json.load(fh)["countries"]


def test_every_script_compiles():
    for path in glob("scripts/*.py"):
        py_compile.compile(path, doraise=True)


def test_competition_ranking_shares_rank_on_ties():
    rows = [{"value": v} for v in (10, 9, 9, 7)]
    ranked = _assign_competition_ranks(rows)
    assert [r["rank"] for r in ranked] == [1, 2, 2, 4]
    assert [r["tied"] for r in ranked] == [False, True, True, False]


def test_format_value_units():
    assert format_value("count", 1_412_400_000) == "1.41B"
    assert format_value("usd_big", 2_500_000_000) == "$2.5B"
    assert format_value("usd", 57_222.71) == "$57,223"


def test_static_rankings_are_consistent():
    metrics = load_metrics()
    for metric in (m for m in metrics["metrics"] if m["source_type"] == "static"):
        ranked = get_ranked(metric["id"], _countries(), top_n=8, metrics_cfg=metrics)
        assert len(ranked) == 8, metric["id"]
        for row in ranked:
            better = sum(1 for r in ranked if r["value"] != row["value"] and r["rank"] < row["rank"])
            assert row["rank"] == better + 1, metric["id"]
        assert ranked[-1].get("more_tied_beyond", 1) > 0


def test_rankings_fallback_script_covers_every_row():
    metrics = load_metrics()
    metric = next(m for m in metrics["metrics"] if m["id"] == "corruption_index")
    ranked = get_ranked(metric["id"], _countries(), top_n=8, metrics_cfg=metrics)
    hook, narration, segments = rankings._fallback_script(metric, ranked)
    assert "LEAST CORRUPT" in hook
    assert len(segments) == len(ranked) + 2
    assert sorted(s["visual"] for s in segments[1:-1]) == sorted(r["iso2"] for r in ranked)
    assert "Least Corrupt Countries of" not in narration


def test_fact_check_reference_uses_display_values():
    metrics = load_metrics()
    metric = next(m for m in metrics["metrics"] if m["id"] == "hdi")
    ranked = get_ranked("hdi", _countries(), top_n=8, metrics_cfg=metrics)
    lines = rankings.reference_lines(metric, ranked)
    assert len(lines) == len(ranked)
    assert fact_check._reference_block(lines).startswith("- ")

    rows = [{"label": "GDP per Capita", "unit": "usd", "value_a": 57222.71, "value_b": 5170.0,
             "year_a": 2024, "year_b": 2024}]
    line = comparison.reference_lines("Sweden", "Cabo Verde", rows)[0]
    assert "Sweden=$57,223" in line and "57222.71" not in line


def test_comparison_skips_rows_with_mismatched_years():
    a = {"gdp_per_capita": {"label": "GDP", "unit": "usd", "value": 1.0, "year": 2024}}
    b = {"gdp_per_capita": {"label": "GDP", "unit": "usd", "value": 2.0, "year": 2015}}
    assert comparison.build_rows(a, b) == []


def test_post_gate_blackout_window():
    assert post_gate.spacing_block(datetime(2026, 1, 1, 20, 0, tzinfo=timezone.utc))
    assert post_gate.spacing_block(datetime(2026, 1, 1, 19, 50, tzinfo=timezone.utc))


def test_rotating_lanes_stay_clear_of_utc_midnight():
    for day in range(0, 400):
        slots = daily_variation.profiles_for(day)
        assert len(slots) == 1
        assert slots[0]["hour"] <= 17


def test_rotating_series_cycle_covers_every_series_once_per_5_days():
    series_seen = {daily_variation.profiles_for(d)[0]["series"] for d in range(0, 5)}
    assert series_seen == {"country", "hook", "trending", "geography", "worlddata"}


def test_comparison_pair_schedule_advances_one_position_per_day():
    import generate_comparison_script as comparison
    countries = _countries()
    seen = set()
    for day in range(0, 50):
        pair = comparison.pick_pair_at(countries, day)
        seen.add(tuple(sorted(pair)))
    assert len(seen) == 50  # no position revisited within 50 days -> not skipping every other pair


def test_comparison_aired_pairs_reads_history(tmp_path):
    log = tmp_path / "history.csv"
    log.write_text(
        '2026-09-27T05:58:35Z,"South Korea vs Chile",KR_CL,success,success\n'
        '2026-09-28T05:58:35Z,"Chad vs Peru",TD_PE,failure,failure\n'
        '2026-09-21T10:53:08Z,"unknown",unknown,skipped\n',
        encoding="utf-8")
    aired = comparison.aired_pairs(str(log))
    assert aired == {frozenset({"KR", "CL"})}
    assert frozenset({"CL", "KR"}) in aired


def test_refresh_parser_expands_tied_rowspans():
    import refresh_rankings_static as refresh
    html = ("<table><tr><th>Rank</th><th>Country</th><th>HDI value</th></tr>"
            "<tr><td>1</td><td>Iceland</td><td>0.972</td></tr>"
            "<tr><td rowspan='2'>2</td><td>Norway</td><td rowspan='2'>0.970<sup>[a]</sup></td></tr>"
            "<tr><td>Switzerland</td></tr></table>")
    parser = refresh._TableParser()
    parser.feed(html)
    grid = refresh._grid(parser.tables[0]["rows"])
    assert grid[0] == (["Rank", "Country", "HDI value"], True)
    assert [row for row, _ in grid[1:]] == [["1", "Iceland", "0.972"], ["2", "Norway", "0.970"],
                                            ["2", "Switzerland", "0.970"]]


def test_refresh_name_matching_and_boundary_ties():
    import refresh_rankings_static as refresh
    assert refresh._norm("Czech Republic") == refresh._norm("Czechia")
    assert refresh._norm("Côte d'Ivoire") == refresh._norm("Ivory Coast")
    rows = [{"iso2": f"C{i}", "country_name": str(i), "raw": str(100 - i)} for i in range(refresh.TOP_N)]
    rows.append({"iso2": "TIE", "country_name": "tie", "raw": rows[-1]["raw"]})
    rows.append({"iso2": "OUT", "country_name": "out", "raw": "1"})
    top = refresh.top_entries(rows)
    assert [r["iso2"] for r in top][-1] == "TIE" and "OUT" not in {r["iso2"] for r in top}


def test_refresh_update_touches_only_one_block():
    import refresh_rankings_static as refresh
    with open("config/rankings_static.json", encoding="utf-8", newline="") as fh:
        original = fh.read()
    new_entries = [{"iso2": "IS", "country_name": "Iceland", "raw": "0.980"}]
    updated = refresh.apply_update(original, "hdi", "2026 edition", new_entries)
    data = json.loads(updated)
    assert data["hdi"]["edition"] == "2026 edition"
    assert data["hdi"]["entries"] == [{"iso2": "IS", "country_name": "Iceland", "value": 0.98}]
    assert '"value": 0.980}' in updated
    before, after = original.split('"world_happiness"', 1)[1], updated.split('"world_happiness"', 1)[1]
    assert before == after


def test_longform_chapters_follow_real_segment_timings():
    import assemble_long_video as assemble
    segs = [{"chapter": "Intro"}, {"chapter": "#2 B"}, {"chapter": "#1 A"}]
    timings = [{"dur": 45.2}, {"dur": 30.0}, {"dur": 3600.0}]
    assert assemble.chapter_lines(segs, timings) == ["00:00 Intro", "00:45 #2 B", "01:15 #1 A"]


def test_longform_past_ranks_and_trend_facts_use_real_readings():
    import generate_longform_rankings as longform
    metric = {"unit": "usd", "sort_direction": "desc"}
    series = {"AA": [(2015, 100.0), (2020, 300.0), (2025, 200.0)],
              "BB": [(2015, 100.0), (2025, 150.0)],
              "CC": [(2015, 50.0), (2025, 100.0)]}
    assert longform.past_ranks(metric, series, 2015) == {"AA": 1, "BB": 1, "CC": 3}
    ranked = [{"iso2": "AA", "country_name": "A", "rank": 1, "tied": False, "value": 200.0, "year_or_edition": "2025"},
              {"iso2": "BB", "country_name": "B", "rank": 2, "tied": False, "value": 150.0, "year_or_edition": "2025"}]
    rows = longform.build_rows(metric, ranked, series)
    facts = " | ".join(rows[0]["facts"])
    assert "up 100% over the past decade" in facts
    assert "best reading in that span was $300.00 in 2020" in facts
    assert "ranked number 1 ten years earlier, in 2015, unchanged since then" in facts
    assert any(f.startswith("ranked number 1 ten years earlier") and "down 1 place" in f for f in rows[1]["facts"])


def test_spoken_units_expand_display_formats():
    from generate_tts import apply_pronunciation_fixups as speak
    assert speak("a population of 1.41B, up from 71.6M") == "a population of 1.41 billion, up from 71.6 million"
    assert speak("82.8 yrs at #7, 12.3 t") == "82.8 years at number 7, 12.3 tonnes"


def test_longform_a_only_uses_world_bank_metrics(monkeypatch):
    import generate_longform_rankings as longform
    seen = []
    monkeypatch.setattr(longform, "get_ranked", lambda mid, *a, **k: seen.append(mid) or [])
    try:
        longform.pick_metric(load_metrics(), _countries())
    except SystemExit:
        pass
    live = {m["id"] for m in load_metrics()["metrics"] if m["source_type"] == "live"}
    assert seen and set(seen) <= live


def test_longform_length_estimate_counts_digits():
    import generate_longform_rankings as longform
    plain = longform.estimate_seconds([{"text": "word " * 100}])
    numeric = longform.estimate_seconds([{"text": "$30,769.7 " * 100}])
    assert numeric > plain * 4
    assert format_value("usd_big", 30_769_700_000_000) == "$30.77T"


def test_strict_fact_check_fails_closed_when_checker_breaks(monkeypatch):
    class Broken:
        def __init__(self, **_):
            raise RuntimeError("network down")
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(fact_check, "OPENAI_AVAILABLE", True)
    monkeypatch.setattr(fact_check.ai_client, "client", lambda: Broken())
    ok, issues = fact_check.verify_narration("text", "X", {}, reference=["a"], strict=True)
    assert ok is False and issues
    ok, _ = fact_check.verify_narration("text", "X", {}, reference=["a"])
    assert ok is True


def test_motion_easing_and_sfx_track(tmp_path):
    import wave
    import motion_kit as mk
    assert mk.ease_io(0) == 0 and abs(mk.ease_io(1) - 1) < 1e-9 and mk.ease_out(0.5) > 0.5
    assert mk.phase(5, 4, 2) == 0.5 and mk.phase(1, 4, 2) == 0
    path = tmp_path / "sfx.wav"
    mk.write_sfx_track(str(path), 3.0, [(0.5, mk.sfx_pop()), (1.0, mk.sfx_whoosh())])
    with wave.open(str(path)) as w:
        assert w.getframerate() == 44100 and w.getnframes() == int(5.0 * 44100)


def test_motion_rankings_row_frame_renders_and_flight_rises():
    import motion_kit as mk
    import render_rankings_motion as rm
    a, b = (1000.0, 1000.0, 900.0), (7000.0, 1500.0, 900.0)
    assert mk.MapCamera.fly(a, b, 0.5)[2] > 900 * 2  # long trips zoom out mid-flight
    row = {"iso2": "BR", "country": "Brazil", "rank": 8, "tied": False, "value": 4.99e12, "value_text": "$4.99T"}
    payload = {"row": row, "prev_shot": (4000.0, 1500.0, 6400.0), "flag": None, "unit": "usd_big", "bar": 0.12,
               "label": "GDP (PPP)", "chips": [{"iso2": "BR", "rank": 8, "revealed": True}],
               "revealed_before": []}
    frame = rm.make_scene("row", payload)(3.5)
    assert frame.size == (1080, 1920)
    assert frame.getpixel((540, 300))[:3] != frame.getpixel((540, 1900))[:3]  # card drawn over the map


def test_raised_country_wears_its_flag(tmp_path):
    from PIL import Image
    import motion_kit as mk
    # a red/white/blue tricolour with transparent corners (like Nepal's pennant)
    flag = Image.new("RGBA", (300, 200), (0, 0, 0, 0))
    for i, c in enumerate([(220, 30, 40), (250, 250, 250), (20, 60, 200)]):
        flag.paste(c + (255,), (20, i * 60 + 10, 280, i * 60 + 70))
    path = tmp_path / "flag.png"
    flag.save(path)
    tex = mk.load_flag(str(path))
    assert tex.mode == "RGB" and tex.getpixel((2, 2)) != (255, 255, 255)  # corners take the field colour
    # a very wide country still shows every stripe (bend capped, then cover-fit)
    fill = mk.flag_fill(tex, (1000, 200), (0, 0, 1000, 200))
    colours = {fill.getpixel((500, y)) for y in (30, 100, 170)}
    assert len(colours) == 3
    # the lift paints the flag onto the raised country
    cam = mk.MapCamera((1080, 1920), [(-140, 470), (1220, 470), (2350, 1950), (-1270, 1950)], (540, 880))
    shot = cam.shot_for("BR", pad=2.9)
    plain = cam.render(shot, lifts=[("BR", 1.0, mk.LAND_LIT)])
    flagged = cam.render(shot, lifts=[("BR", 1.0, mk.LAND_LIT, tex)])
    x, y = (int(v) for v in cam.project("BR", shot))
    assert plain.getpixel((x, y - 30))[:3] != flagged.getpixel((x, y - 30))[:3]
    assert cam.render(shot, beams=[("BR", 1.0, mk.ACCENT, tex)]).size == (1080, 1920)


def test_geography_dolly_keeps_the_country_pinned():
    from PIL import Image, ImageDraw
    import render_geography_motion as rg
    still = Image.new("RGB", (rg.W * rg.SS, rg.H * rg.SS), (0, 0, 0))
    anchor = (1100, 1600)
    ImageDraw.Draw(still).ellipse((anchor[0] - 90, anchor[1] - 90, anchor[0] + 90, anchor[1] + 90), fill=(255, 0, 0))  # wider than the drift
    for k in (0.0, 0.5, 1.0):  # the dolly closes in, the country stays near FOCUS
        frame, _ = rg.dolly(still, anchor, k)
        assert frame.size == (rg.W, rg.H)
        assert frame.getpixel((rg.FOCUS[0] - 3, rg.FOCUS[1]))[0] > 200
    card = rg.label_layer("Ubangi River", None)
    assert card.width == rg.W and card.getbbox() is not None


def test_longform_backdrop_moves_over_the_ranked_countries(tmp_path):
    import longform_map_backdrop as lb
    still = tmp_path / "still.png"
    lb.render_still(["NE", "TD", "IS"], {}, str(still))  # Iceland is an outlier; no flags -> tint
    scene = lb.make_scene(str(still), 10.0)
    first, last = scene(0.0), scene(10.0)
    assert first.size == last.size == (lb.W, lb.H)
    assert first.tobytes() != last.tobytes()  # the camera actually moves


def test_worst_of_countdowns_rotate_through_every_metric():
    import json
    import daily_variation as dv
    import generate_rankings_script as gr
    from fetch_rankings_stats import format_value, load_metrics
    from generate_tts import apply_pronunciation_fixups
    cfg = load_metrics("config/rankings_negative_metrics.json")
    static = json.load(open("config/rankings_static.json", encoding="utf-8"))
    step = len(dv.SERIES_CYCLE)
    assert "worst" in dv.SERIES_CYCLE
    # one worst day in six must still reach every metric, not just half of them
    worst_days = [d for d in range(400) if dv.SERIES_CYCLE[d % step] == "worst"]
    seen = {gr.pick_metric_id(cfg, d, step) for d in worst_days}
    assert seen == {m["id"] for m in cfg["metrics"]}
    for m in cfg["metrics"]:
        assert m["tone"] == "serious" and m["countdown_phrase"] and m["display_label"]
        if m["source_type"] == "static":  # the bottom of a published table, worst first
            block = static[m["static_key"]]
            assert block["bottom"] and m["sort_direction"] == "asc" and len(block["entries"]) >= 8
        format_value(m["unit"], 12.5)  # every unit is known
    assert format_value("mt_co2e", 15540.2) == "15.54B tonnes"
    assert format_value("mt_co2e", 640.0) == "640M tonnes"
    spoken = apply_pronunciation_fixups("Qatar at 107.8 µg/m³ and 41.2 per 100k")
    assert "micrograms per cubic metre" in spoken and "per 100,000 people" in spoken
    metric = next(m for m in cfg["metrics"] if m["id"] == "most_corrupt")
    rows = [{"iso2": "SO", "country_name": "Somalia", "value": 9, "rank": 1, "tied": False}]
    _, narration, _ = gr._fallback_script(metric, rows)
    assert "countries seen as the most corrupt" in narration and "by corruption" not in narration


def test_rankings_fallback_fits_the_word_budget_and_split_outro_is_repaired(monkeypatch):
    import json
    import types
    import generate_rankings_script as gr
    from fetch_rankings_stats import load_metrics
    metric = next(m for m in load_metrics("config/rankings_negative_metrics.json")["metrics"]
                  if m["id"] == "most_polluted_air")
    rows = [{"iso2": f"C{i}", "country_name": f"Countryland Number {i}", "value": 100 - i,
             "rank": i + 1, "tied": False, "year_or_edition": "2023"} for i in range(8)]
    assert len(gr._fallback_script(metric, rows, 130)[1].split()) <= 130
    # GPT splitting the closing line into two empty-visual beats is merged, not rejected
    beats = ([{"text": "Intro.", "visual": ""}] + [{"text": f"Row {r['iso2']}.", "visual": r["iso2"]} for r in rows]
             + [{"text": "Where does your country rank?", "visual": ""}, {"text": "Follow for more.", "visual": ""}])
    reply = types.SimpleNamespace(choices=[types.SimpleNamespace(message=types.SimpleNamespace(
        content=json.dumps({"hook": "TOP 8", "segments": beats})))])
    client = types.SimpleNamespace(chat=types.SimpleNamespace(completions=types.SimpleNamespace(
        create=lambda **k: reply)))
    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(gr.ai_client, "client", lambda: client)
    _, narration, segments = gr._gpt_script(metric, rows, {}, 80, 130)
    assert len(segments) == 10 and segments[-1]["text"] == "Where does your country rank? Follow for more."


def test_word_by_word_captions_highlight_the_spoken_word():
    import karaoke_captions as kc
    words = [{"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4}
             for i, w in enumerate("GDP of $40,430 per person".split())]
    ass = kc.build_ass(words, 3)
    events = [ln for ln in ass.splitlines() if ln.startswith("Dialogue:")]
    assert len(events) == len(words)                       # one event per spoken word
    assert kc.ACTIVE_ON + "GDP" in events[0] and kc.POP_IN in events[0]
    assert kc.NUMBER_ON + "$40,430" in events[0]            # numbers stay highlighted
    assert events[1].split(",", 3)[1] == "0:00:00.50"       # each word lights up on time
    assert "PlayResY: 1920" in ass


def test_hook_card_and_finishing_pass(tmp_path):
    import subprocess
    from PIL import Image
    import finish_video
    from hook_card import make_hook_card
    from pipeline_common import ffprobe_duration
    card = Image.open(make_hook_card("Turkmenistan's hidden gate to hell!", str(tmp_path / "hook.png")))
    assert card.size == (1080, 1920) and card.getbbox()[1] >= 100 and card.getbbox()[3] < 700
    src = str(tmp_path / "v.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "testsrc2=s=1080x1920:r=30",
                    "-f", "lavfi", "-i", "sine=f=440:sample_rate=44100", "-t", "3", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", src], check=True)
    out = str(tmp_path / "out.mp4")
    finish_video.finish(src, out)
    assert abs(ffprobe_duration(out) - 3.0) < 0.2
    top = str(tmp_path / "top.png")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-ss", "2.0", "-i", out, "-frames:v", "1", top], check=True)
    bar = Image.open(top).convert("RGB")
    assert bar.getpixel((200, 4))[0] > 200 and bar.getpixel((1060, 4)) != bar.getpixel((200, 4))  # filling


def test_alternative_hooks_must_stay_inside_the_narration():
    import improve_hook as ih
    narration = "Turkmenistan's Darvaza crater has burned since 1971 in the Karakum Desert."
    others = ["Iran", "Kazakhstan"]
    assert ih.valid("WHY HAS THIS CRATER BURNED SINCE 1971?", narration, "Turkmenistan", others)
    assert not ih.valid("A CRATER BURNING FOR 80 YEARS", narration, "Turkmenistan", others)   # invented number
    assert not ih.valid("HOTTER THAN IRAN'S DESERTS?", narration, "Turkmenistan", others)    # another country
    assert not ih.valid("X" * (ih.MAX_CHARS + 1), narration, "Turkmenistan", others)
    assert not ih.valid("THE ONLY BURNING CRATER ON EARTH", narration, "Turkmenistan", others)  # claim word
    assert not ih.valid("TURKMENISTAN'S SECRET CRATER", narration, "Turkmenistan", others)       # vague teaser


def test_quality_gate_blocks_a_black_video(tmp_path):
    import subprocess
    import qa_video
    black = str(tmp_path / "black.mp4")
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=black:s=1080x1920:r=30",
                    "-f", "lavfi", "-i", "sine=f=300:sample_rate=44100", "-t", "3", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", black], check=True)
    block, _ = qa_video.check(black)
    assert any("black screen" in b for b in block)
    block, _ = qa_video.check(black, long_form=True)
    assert any("frame size" in b for b in block)
    navy = str(tmp_path / "navy.mp4")  # the dark design background is not "black screen"
    subprocess.run(["ffmpeg", "-y", "-loglevel", "error", "-f", "lavfi", "-i", "color=c=0x101828:s=1080x1920:r=30",
                    "-f", "lavfi", "-i", "sine=f=300:sample_rate=44100", "-t", "3", "-pix_fmt", "yuv420p",
                    "-c:v", "libx264", "-preset", "ultrafast", "-c:a", "aac", navy], check=True)
    assert qa_video.check(navy)[0] == []


def test_feature_pins_only_land_on_the_country():
    import motion_kit as mk
    import feature_pins as fp
    cam = mk.MapCamera((540, 960), [(-30, 85), (570, 85), (1175, 1175), (-635, 1175)], (270, 400))
    chad = cam.mask("TD")[1.0]
    assert fp.near_country(chad, 14.53, 13.10)          # Lake Chad, on the western border
    assert not fp.near_country(chad, 2.35, 48.86)       # Paris: a same-named match elsewhere
    assert not fp.pinnable("Chad", "Chad") and not fp.pinnable("Follow Us!", "Chad")
    assert fp.pinnable("Tibesti Mountains", "Chad")


def test_descriptions_carry_the_data_and_its_source(tmp_path):
    import json
    import captions_common as cc
    import generate_rankings_script as gr
    from fetch_rankings_stats import load_metrics
    metric = next(m for m in load_metrics("config/rankings_negative_metrics.json")["metrics"]
                  if m["id"] == "most_polluted_air")
    rows = [{"iso2": "QA", "country_name": "Qatar", "value": 107.8, "rank": 1, "tied": False},
            {"iso2": "SA", "country_name": "Saudi Arabia", "value": 73.5, "rank": 2, "tied": False}]
    src = gr.ranking_sources(metric, rows, "2023")
    assert "#1 Qatar — 107.8 µg/m³" in src["lines"] and "EN.ATM.PM25.MC.M3" in src["credit"]
    assert src["link"].endswith("/EN.ATM.PM25.MC.M3")
    config = json.load(open("config/countries.json", encoding="utf-8"))
    cc.write_platform_captions("worst", {"name": "Most Polluted Air", "facts": []}, "TOP 8 MOST POLLUTED AIR",
                               config, str(tmp_path), 7, sources=src)
    yt = (tmp_path / "caption_youtube.txt").read_text(encoding="utf-8")
    tt = (tmp_path / "caption_tiktok.txt").read_text(encoding="utf-8")
    assert "Saudi Arabia — 73.5" in yt and src["link"] in yt and "World Bank" in tt
    assert "#traveltok" not in tt and "#amazingplaces" not in yt   # data videos get data tags


def test_refresh_name_aliases_match_after_normalising():
    import refresh_rankings_static as rr
    assert rr._norm("DR Congo") == rr._norm("Democratic Republic of the Congo")
    assert rr._norm("Congo-Brazzaville") == rr._norm("Republic of the Congo")
    assert rr._norm("The Gambia") == rr._norm("Gambia")


def test_captions_show_script_numbers_timed_by_whisper():
    import generate_captions as gc
    script = "GDP of $40,430 and 61.7% literacy, about 1.41B people.".split()
    heard = ["GDP", "of", "40", "430", "and", "61", "7", "literacy", "about", "1.41", "billion", "people"]
    times = [{"word": w, "start": i * 0.5, "end": i * 0.5 + 0.4} for i, w in enumerate(heard)]
    words, share = gc.align_script_words(script, times)
    assert [w["word"] for w in words] == script
    assert share > 0.8
    by = {w["word"]: w for w in words}
    assert by["$40,430"]["start"] == 1.0 and by["$40,430"]["end"] == 1.9
    assert by["61.7%"]["start"] == 2.5
    assert all(b["start"] >= a["start"] for a, b in zip(words, words[1:]))
    srt = gc.build_srt_from_word_timestamps(words, 3)
    assert "$40,430" in srt and "61.7%" in srt


def test_main_landmass_framing_ignores_far_territories():
    import motion_kit as mk
    cam = mk.MapCamera((540, 690), [(-30, 70), (570, 70), (1175, 1250), (-635, 1250)], (270, 470))
    us_full, us_main = cam.mask("US")["full_bbox"], cam.mask("US")["bbox"]
    assert us_full[2] - us_full[0] > 7000          # Alaska/Aleutians/Hawaii span the map
    assert 1000 < us_main[2] - us_main[0] < 1600     # lower 48 only
    assert cam.shot_for("RU")[2] <= 6000


def test_comparison_split_frame_and_scoring():
    import render_comparison_motion as rc
    assert rc.winner({"comparable": True, "unit": "usd", "value_a": 2000, "value_b": 1000}) == "a"
    assert rc.winner({"comparable": False, "unit": "usd", "value_a": 2000, "value_b": 1000}) is None
    assert rc.winner({"comparable": True, "unit": "usd", "value_a": 1000, "value_b": 1000}) is None
    # values that display identically ("82.0 yrs") are a tie, here and in the narration
    same = {"comparable": True, "unit": "years", "value_a": 82.04, "value_b": 82.01}
    assert rc.winner(same) is None and comparison._winner(same) is None
    base = {"a": {"name": "United States", "iso2": "US"}, "b": {"name": "Japan", "iso2": "JP"},
            "flags": [None, None], "subtitle": "HEAD TO HEAD", "tagline": "4 STATS", "dur": 6.0}
    frame = rc.make_scene("intro", base)(3.0)
    assert frame.size == (1080, 1920)
    left, right = frame.getpixel((200, 450))[:3], frame.getpixel((880, 450))[:3]
    assert left != right  # two different panels/countries


def test_motion_intro_frame_and_duration_rule():
    import generate_motion_intro as gmi
    scene = gmi.make_scene({"name": "Japan", "lat": 36.2, "lon": 138.25, "iso": "JP", "flag": None, "duration": 3.4})
    end = scene(3.39)
    assert end.size == (1080, 1920)
    assert end.getpixel((540, 1500))[:3] != scene(0.1).getpixel((540, 1500))[:3]  # title card has landed


def test_transition_sfx_hits_every_cut(tmp_path):
    import json
    import subprocess
    import sys
    import wave
    script = {"narration": "one two three four five six", "segments": [
        {"text": "one two", "visual": ""}, {"text": "three four", "visual": ""}, {"text": "five six", "visual": ""}]}
    (tmp_path / "script.json").write_text(json.dumps(script), encoding="utf-8")
    out = tmp_path / "sfx.wav"
    subprocess.run([sys.executable, "scripts/make_transition_sfx.py", "--script", str(tmp_path / "script.json"),
                    "--audio", str(tmp_path / "missing.wav"), "--out", str(out)], check=True)
    with wave.open(str(out)) as w:
        assert w.getnframes() > 0


def test_waving_flag_keeps_transparency_and_fits_box(tmp_path):
    from PIL import Image
    import render_worlddata_motion as rw
    tall = Image.new("RGBA", (300, 600), (0, 0, 0, 0))
    tall.paste((220, 20, 60, 255), (0, 0, 150, 600))   # left half opaque, right half transparent
    path = tmp_path / "tall.png"
    tall.save(path)
    flag = rw.WavingFlag(str(path))
    assert flag.w <= rw.FLAG_MAX[0] and flag.h <= rw.FLAG_MAX[1]
    frame = flag.frame(1.0)
    assert frame.getpixel((int(flag.w * 0.9), flag.pad + flag.h // 2))[3] == 0   # transparent stays transparent
    assert frame.getpixel((5, flag.pad + flag.h // 2))[3] == 255


def test_longform_slide_animates_then_settles():
    import render_longform_rankings as rl
    rec = {"unit": "usd_big", "slide_title": "Top 20 Countries by GDP", "source_label": "World Bank", "as_of": "2025",
           "rows": [{"iso2": "GB", "country": "United Kingdom", "rank": 5, "tied": False, "value": "$4.00T",
                     "raw_value": 4.0e12, "year": "2025", "trend": [[2015, 2.9e12], [2025, 4.0e12]], "facts": []}]}
    row = rec["rows"][0]
    early = rl.country_slide(rec, row, {"GB"}, None, 0.1)
    final = rl.country_slide(rec, row, {"GB"}, None)
    assert final.getbbox() is not None
    assert list(early.getdata()) != list(final.getdata())
    assert list(rl.country_slide(rec, row, {"GB"}, None, rl.ANIM_SECONDS).getdata()) == list(final.getdata())


def test_comparison_rejects_gpt_beats_that_dont_match_the_stats(monkeypatch):
    import json as _json
    rows = [{"label": "GDP per Capita", "unit": "usd", "value_a": 2.0, "value_b": 1.0, "year_a": 2024,
             "year_b": 2024, "comparable": True}]

    class Fake:
        def __init__(self, **_):
            self.chat = self
            self.completions = self

        def create(self, **_):
            segs = [{"text": "Intro.", "visual": ""}, {"text": "GDP.", "visual": "GDP per Capita"},
                    {"text": "GDP again.", "visual": "GDP per Capita"}, {"text": "Bye.", "visual": ""}]
            msg = type("M", (), {"content": _json.dumps({"hook": "A VS B", "segments": segs})})
            return type("R", (), {"choices": [type("C", (), {"message": msg})]})

    monkeypatch.setenv("OPENAI_API_KEY", "test")
    monkeypatch.setattr(comparison.ai_client, "client", lambda: Fake())
    import pytest
    with pytest.raises(RuntimeError, match="don't match"):
        comparison._gpt_script("A", "B", rows, {}, 10, 200)


def test_one_short_per_day_after_the_switch():
    import daily_variation as dv
    start = dv.SHORT_CYCLE_START
    for day in range(start - 3, start):
        assert all(dv.is_short_turn(s, day) for s in dv.SHORT_CYCLE)
    for day in range(start, dv.DAY_PLAN_START):
        assert sum(dv.is_short_turn(s, day) for s in dv.SHORT_CYCLE) == 1
    for day in range(dv.DAY_PLAN_START, dv.DAY_PLAN_START + 300):
        assert sum(dv.is_short_turn(s, day) for s in dv.SHORT_CYCLE) <= 1


def test_one_world_video_a_day_long_video_days_have_no_short():
    import daily_variation as dv
    from datetime import date
    start = dv.DAY_PLAN_START
    assert dv.EPOCH + __import__("datetime").timedelta(days=start) == date(2026, 12, 2)
    plan = {d: dv.world_post_for(d) for d in range(start, start + 364)}
    assert dv.world_post_for(start - 1) is None
    assert plan[start] == "comparison"                      # 2026-12-02 aired the comparison Short
    longs = [d for d, p in plan.items() if p == "longform"]
    assert all(b - a == 3 for a, b in zip(longs, longs[1:]))   # every third day, nothing else then
    for d in longs:
        assert not any(dv.is_short_turn(s, d) for s in dv.SHORT_CYCLE)
    cards = [d for d, p in plan.items() if p == "report_card"]
    assert len(cards) == 52 and all(b - a in (6, 7, 8) for a, b in zip(cards, cards[1:]))
    shorts = [p for p in plan.values() if p in dv.WORLD_SHORT_CYCLE]
    assert shorts[:len(dv.WORLD_SHORT_CYCLE)] == dv.WORLD_SHORT_CYCLE   # each takes its turn
    counts = {s: shorts.count(s) for s in dv.WORLD_SHORT_CYCLE}
    assert max(counts.values()) - min(counts.values()) <= 1


def test_short_rotations_advance_one_step_per_post_across_the_switch():
    import daily_variation as dv
    start = dv.SHORT_CYCLE_START
    for series in dv.SHORT_CYCLE:
        turns = [d for d in range(start - 6, dv.DAY_PLAN_START + 300) if dv.is_short_turn(series, d)]
        steps = [dv.series_day(d) for d in turns]
        # consecutive posts take consecutive rotation steps: nothing skipped or repeated
        assert steps == list(range(steps[0], steps[0] + len(steps)))
    rotating_days = [d for d in range(start, start + 300) if dv.is_short_turn("rotating", d)]
    # every sub-series still airs, not just the two whose day_number % 6 lands on the turns
    assert {dv.profiles_for(d)[0]["series"] for d in rotating_days[:6]} == set(dv.SERIES_CYCLE)
    # the first rotating post after the switch continues the cycle from the day before
    last_old = dv.profiles_for(start - 1)[0]["series"]
    first_new = dv.profiles_for(rotating_days[0])[0]["series"]
    i = dv.SERIES_CYCLE.index(last_old)
    assert first_new == dv.SERIES_CYCLE[(i + 1) % len(dv.SERIES_CYCLE)]
    # each single-country series moves on to a new country every time it airs
    country_days = [d for d in rotating_days if dv.profiles_for(d)[0]["series"] == "country"]
    idx = [dv.rotation_index(d) for d in country_days]
    assert idx == list(range(idx[0], idx[0] + len(idx)))


def test_every_rankings_metric_is_well_formed():
    cfg = load_metrics()
    ids = [m["id"] for m in cfg["metrics"]]
    assert len(ids) == len(set(ids))
    for m in cfg["metrics"]:
        assert format_value(m["unit"], 12.34567) != "12.34567"  # a known unit, not the raw fallback
        if m["source_type"] == "live":
            assert m["wb_indicator"] and m["sort_direction"] in ("asc", "desc")
    assert format_value("per_km2", 26150.3) == "26,150 people/km²"
    assert format_value("births", 6.126) == "6.13 births per woman"
    from generate_tts import apply_pronunciation_fixups
    assert apply_pronunciation_fixups("26,150 people/km²") == "26,150 people per square kilometre"


def test_rankings_skip_recent_and_unchanged_repeats(tmp_path):
    from datetime import date
    cfg = load_metrics()
    hdi = next(m for m in cfg["metrics"] if m["id"] == "hdi")
    ranked = get_ranked("hdi", _countries(), metrics_cfg=cfg)
    fp = rankings.data_fingerprint(ranked)
    log = tmp_path / "history.csv"
    log.write_text(
        f'2026-01-10T06:00:00Z,"Top 8 Countries by Human Development Index",hdi,success,success,{fp}\n'
        '2026-10-20T06:00:00Z,"Top 8 Countries by Population",population,success,failure\n'
        '2026-10-21T06:00:00Z,"Top 8 Countries by GDP (Nominal)",gdp_nominal,failure,failure\n'
        '2026-10-22T06:00:00Z,"Top 8 Countries by GDP (PPP)",gdp_ppp,success,success\n',
        encoding="utf-8")
    aired = rankings.aired_rankings(str(log))
    today = date(2026, 10, 30)
    assert rankings.recent_repeat("population", aired, today) == date(2026, 10, 20)
    assert rankings.recent_repeat("gdp_nominal", aired, today) is None  # never reached viewers
    assert rankings.recent_repeat("gdp_ppp", aired, date(2027, 2, 1)) is None  # 90+ days later
    # a curated index long past the 90 days still doesn't repeat with the same numbers ...
    assert rankings.recent_repeat("hdi", aired, today) is None
    assert rankings.same_data_repeat(hdi, ranked, aired) == date(2026, 1, 10)
    # ... but does once its numbers change
    changed = [dict(ranked[0], value=0.999)] + ranked[1:]
    assert rankings.same_data_repeat(hdi, changed, aired) is None


def test_comparison_pairs_are_fair_matchups():
    import generate_comparison_script as g
    v = lambda x: {"gdp_per_capita": {"value": x}}  # noqa: E731
    assert g.balanced(v(6751), v(5074))            # similar wealth: a real contest
    assert not g.balanced(v(2500), v(48000))       # very poor vs very rich: skipped
    assert not g.balanced({}, v(5000))             # unknown wealth: never paired blind
