#!/usr/bin/env python3
"""
Build one daily chart image post in a clean, light infographic style: a country statistic
drawn exactly from the data, with an AI illustration (FLUX Schnell on Replicate, the cheapest
image model) in the empty corner.

  --channel world   one of the ranking statistics (config/rankings_metrics.json), for the
                    world Facebook + TikTok. Two formats take turns by day:
                      bar   the top 10 countries now, flags and values
                      bump  the top 10 in 2000, 2012 and the latest year, ranks joined by bands
                            (only for statistics with saved World Bank history)
  --channel india   India's line from 2000 against the world average for one of the India
                    Rising measures, for the Untold India Facebook Page

Writes to --out: chart.jpg, caption_facebook.txt, caption_tiktok.txt, title.txt, post.json.
Rotation: one statistic a day, skipping the one today's video uses.

Usage:
    python scripts/chart_post.py --channel world --out build/chart [--format bump]
"""
import argparse
import csv
import json
import os
import sys
from datetime import date

import fetch_rankings_stats as frs
import generate_india_rising_script as rising
import india_series
import save_history_snapshot as hist
from captions_common import _dedupe_tags
from generate_rankings_script import ranking_sources, title_name
from render_chart_post import DEFAULT_PALETTE, PALETTES, bar_chart, bump_chart, line_chart
from replicate_image import generate_background

EPOCH = date(2026, 11, 23)  # the chart posts' day 0
TOP_N = 10
MIN_ROWS = 5
WORLD_STRIDE = 5            # coprime with the 31 statistics: a spread-out, full cycle
BUMP_MIDDLE_YEAR = 2012
BUMP_MIN_COUNTRIES = 120    # the latest year used must have data for this many countries
AI_NOTE = "Illustration: AI-generated. Every number: real data."

# What the AI illustration shows for each statistic: one object, never a chart (the chart is
# drawn from the data).
WORLD_SCENES = {
    "gdp_nominal": "a globe with stacks of gold coins",
    "gdp_ppp": "a shopping basket full of groceries",
    "gdp_per_capita": "a wallet with banknotes",
    "fdi_inflows": "a container ship with cranes",
    "life_expectancy": "an elderly couple holding hands",
    "health_expenditure": "a stethoscope and a first aid kit",
    "hdi": "a graduation cap on a stack of books",
    "world_happiness": "a big smiling sun",
    "democracy_index": "a hand putting a ballot into a ballot box",
    "corruption_index": "a balanced scale of justice",
    "land_area": "a globe with mountains and rivers",
    "population": "a crowd of people of many ages",
    "co2_per_capita": "a factory chimney with grey smoke",
    "renewable_energy": "a wind turbine and solar panels",
    "global_innovation_index": "a glowing light bulb with gears",
    "pisa_science": "a microscope and test tubes",
    "military_strength": "a navy warship",
    "passport_index": "a passport and an airplane",
    "exports": "a cargo ship loaded with containers",
    "foreign_reserves": "gold bars in a vault",
    "remittances_received": "an envelope with money flying between two houses",
    "gdp_growth": "a growing plant made of coins",
    "military_expenditure": "a fighter jet",
    "research_spending": "a scientist with a microscope",
    "oldest_population": "a grandmother and grandfather on a bench",
    "youngest_population": "children playing with a ball",
    "fertility_rate": "a mother holding a baby",
    "population_density": "tall apartment buildings packed together",
    "urban_population": "a city skyline",
    "forest_cover": "a group of green trees",
    "women_in_workforce": "a woman engineer with a hard hat",
}
INDIA_SCENES = {
    "electricity": "a light bulb and power lines over an Indian village",
    "gdp": "a cargo ship and the Mumbai skyline",
    "internet": "a smartphone with a wifi signal",
    "life": "a smiling elderly Indian couple",
    "poverty": "a colourful Indian market stall",
    "income": "an Indian family with shopping bags",
    "infant": "an Indian mother holding her baby",
    "mobile": "a mobile phone",
    "water": "a water tap and a clay pot",
}


def day_number(today=None):
    return ((today or date.today()) - EPOCH).days


def todays_ranking_video(path="logs/history_rankings.csv", today=None):
    """The statistic today's rankings Short used (so the image post shows a different one)."""
    stamp = (today or date.today()).isoformat()
    try:
        with open(path, encoding="utf-8") as fh:
            return {row[2] for row in csv.reader(fh) if len(row) > 2 and row[0].startswith(stamp)}
    except OSError:
        return set()


def world_candidates(metrics, day, skip=()):
    n = len(metrics)
    order = [metrics[(day * WORLD_STRIDE + k) % n] for k in range(n)]
    return [m for m in order if m["id"] not in skip]


def world_format(day):
    return "bump" if day % 2 else "bar"


def india_metric(day, today=None):
    """The India Rising measure for today, never the one today's India Rising Short uses."""
    n = len(rising.METRICS)
    pick = rising.METRICS[(day + 4) % n]
    d = india_series.day_number(today)
    if india_series.series_for(d) == "rising" and \
            rising.pick_metric(india_series.rotation_for(d))["id"] == pick["id"]:
        pick = rising.METRICS[(day + 5) % n]
    return pick


def chart_title(metric):
    return title_name(metric) if "display_label" in metric else f"Countries by {metric['label']}"


def _topic_tag(metric):
    return "#" + "".join(ch for ch in metric["label"].title() if ch.isalnum())


def split_unit(labels):
    """('6.03 births per woman', '5.98 births per woman') -> (['6.03', '5.98'], 'births per woman'):
    a unit written out in words is said once in the subtitle, so the bars keep their room."""
    if not labels or any(" " not in s for s in labels):
        return labels, ""
    tails = {s.split(" ", 1)[1] for s in labels}
    if len(tails) != 1:
        return labels, ""
    unit = tails.pop()
    if not any(ch.isalpha() for ch in unit):
        return labels, ""
    return [s.split(" ", 1)[0] for s in labels], unit


def world_post(metric, ranked, cfg, ai_bg=True):
    """(chart title, subtitle, rows, source lines, captions dict) for the bar format."""
    title = chart_title(metric)
    full = [frs.format_value(metric["unit"], r["value"]) for r in ranked]
    short, unit = split_unit(full)
    rows = [{"rank": r["rank"], "name": r["country_name"], "iso2": r.get("iso2"), "value": r["value"],
             "label": s, "full": f} for r, s, f in zip(ranked, short, full)]
    years = frs.year_range_label(ranked)
    credit = ranking_sources(metric, ranked, years)["credit"].rstrip(".")
    medals = "\n".join(f"{m} {r['name']}: {r['full']}" for m, r in zip("🥇🥈🥉", rows))
    tags = cfg.get("hashtags_data", {})
    note = [AI_NOTE] if ai_bg else []
    fb = "\n".join([f"📊 Top {len(rows)}: {title}", medals, "Where does your country rank? 👇",
                    credit, *note, _dedupe_tags(f"{_topic_tag(metric)} {tags.get('facebook', '')}")])
    tt = "\n".join([f"Top {len(rows)}: {title} 📊", medals,
                    _dedupe_tags(f"{_topic_tag(metric)} #creatorsearchinsights {tags.get('tiktok', '')}")])
    subtitle = f"Top {len(rows)} countries" + (f", in {unit}" if unit else "") + \
        (f" ({years})" if years else "")
    source = [credit if len(credit) < 70 else credit.split(" (")[0], *note]
    return title, subtitle, rows, source, {"facebook": fb, "tiktok": tt, "title": f"Top {len(rows)}: {title}"}


def bump_columns(code, countries, sort_desc=True, top_n=TOP_N, middle=BUMP_MIDDLE_YEAR):
    """[(year, [names best first])] for 2000, `middle` and the latest well-covered year, from the
    saved World Bank history; None when the history is missing or too thin."""
    saved = hist.load(code)
    names = {c["iso2"]: c["name"] for c in countries if c.get("iso2")}
    series = {iso: dict(pts) for iso, pts in saved.items() if iso in names}
    if not series:
        return None
    years = sorted({y for pts in series.values() for y in pts})
    covered = [y for y in years if sum(1 for pts in series.values() if pts.get(y) is not None) >= BUMP_MIN_COUNTRIES]
    if not covered or covered[0] > 2000 or covered[-1] <= middle:
        return None
    cols = []
    for year in (covered[0], middle, covered[-1]):
        vals = [(iso, pts[year]) for iso, pts in series.items() if pts.get(year) is not None]
        vals.sort(key=lambda p: p[1], reverse=sort_desc)
        cols.append((year, [names[iso] for iso, _ in vals[:top_n]]))
    return cols


def bump_post(metric, columns, cfg, ai_bg=True):
    """(title, subtitle, source lines, captions) for the then-and-now format."""
    title = chart_title(metric)
    (y0, first), (_, _), (y1, last) = columns
    climbers = [n for n in last if n not in first]
    new_line = f"New in the top {TOP_N} since {y0}: {', '.join(climbers[:4])}" if climbers else \
        f"The same {TOP_N} countries as in {y0}, in a new order"
    credit = f"Source: World Bank, {metric['label']} (indicator {metric['wb_indicator']})"
    tags = cfg.get("hashtags_data", {})
    note = [AI_NOTE] if ai_bg else []
    head = f"{title}: {y0} vs {y1}"
    fb = "\n".join([f"📊 {head}", f"🥇 {y1}: {last[0]} · {y0}: {first[0]}", new_line,
                    "Who surprised you? 👇", credit, *note,
                    _dedupe_tags(f"{_topic_tag(metric)} {tags.get('facebook', '')}")])
    tt = "\n".join([f"{head} 📊", new_line,
                    _dedupe_tags(f"{_topic_tag(metric)} #creatorsearchinsights {tags.get('tiktok', '')}")])
    years = [str(c[0]) for c in columns]
    subtitle = f"The top {TOP_N} countries in {', '.join(years[:-1])} and {years[-1]}"
    source = [credit if len(credit) < 80 else credit.split(" (")[0], *note]
    return title, subtitle, source, {"facebook": fb, "tiktok": tt, "title": head}


def india_post(metric, facts, cfg, ai_bg=True):
    y0, y1 = facts["y0"], facts["y1"]
    start, end = rising.shown(metric["unit"], facts["v0"]), rising.shown(metric["unit"], facts["v1"])
    words, topic = rising.KEYWORDS.get(metric["id"], ([], ""))
    credit = f"Source: World Bank, indicator {metric['code']}"
    tags = cfg.get("hashtags_data", {})
    title = metric["title"]
    note = [AI_NOTE] if ai_bg else []
    fb = "\n".join([f"📈 India {y0} vs {y1}: {title}", f"{y0}: {start} → {y1}: {end}",
                    "How has this changed where you live? 👇", " · ".join(words[:3]), credit, *note,
                    _dedupe_tags(f"#India {topic} #IndiaRising {tags.get('facebook', '')}")])
    subtitle = "India against the world average"
    return title, subtitle, start, end, [credit, *note], \
        {"facebook": fb, "tiktok": fb, "title": f"India {y0} vs {y1}: {title}"}


def _art(subject, out):
    return generate_background(subject, os.path.join(out, "illustration.jpg"), aspect_ratio="1:1",
                               style="illustration")


def build_world(out, today=None, metric_id=None, fmt=None):
    cfg = json.load(open("config/countries.json", encoding="utf-8"))
    metrics_cfg = frs.load_metrics()
    metrics = metrics_cfg["metrics"]
    day = day_number(today)
    fmt = fmt or world_format(day)
    pool = [m for m in metrics if m["id"] == metric_id] if metric_id else \
        world_candidates(metrics, day, todays_ranking_video(today=today))
    if fmt == "bump":
        for metric in pool[:12]:
            if metric.get("source_type") != "live" or metric.get("sort_direction", "desc") != "desc":
                continue
            columns = bump_columns(metric["wb_indicator"], cfg["countries"])
            if not columns:
                continue
            art = _art(WORLD_SCENES.get(metric["id"], "a globe"), out)
            title, subtitle, source, caps = bump_post(metric, columns, cfg, bool(art))
            bump_chart(columns, title, subtitle, source, art, os.path.join(out, "chart.jpg"))
            return metric["id"], "bump", caps, bool(art)
        print("[chart_post] no statistic with enough history -- using the bar format")
    for metric in pool[:6]:
        try:
            ranked = frs.get_ranked(metric["id"], cfg["countries"], top_n=TOP_N, metrics_cfg=metrics_cfg)
        except Exception as exc:  # noqa: BLE001 -- one bad statistic must not stop the post
            print(f"[chart_post] {metric['id']}: no data ({type(exc).__name__})")
            continue
        if len(ranked) < MIN_ROWS:
            print(f"[chart_post] {metric['id']}: only {len(ranked)} countries -- next statistic")
            continue
        art = _art(WORLD_SCENES.get(metric["id"], "a globe"), out)
        title, subtitle, rows, source, caps = world_post(metric, ranked, cfg, bool(art))
        bar_chart(rows, title, subtitle, source, art, os.path.join(out, "chart.jpg"), out,
                  bars=metric.get("sort_direction", "desc") == "desc",
                  palette=PALETTES.get(metric.get("chapter"), DEFAULT_PALETTE))
        return metric["id"], "bar", caps, bool(art)
    raise SystemExit("[chart_post] no statistic had enough data today")


def build_india(out, today=None, metric_id=None, fmt=None):
    cfg = json.load(open("config/india.json", encoding="utf-8"))
    metric = rising.pick_metric(0, metric_id) if metric_id else india_metric(day_number(today), today)
    india, world, source = rising.load_series(metric["code"])
    facts = rising.facts_for(metric, india, world)
    art = _art(INDIA_SCENES.get(metric["id"], "the Indian flag"), out)
    title, subtitle, start, end, src, caps = india_post(metric, facts, cfg, bool(art))
    line_chart(facts["points"], facts["world"], title, subtitle, start, end, src, art,
               os.path.join(out, "chart.jpg"))
    print(f"[chart_post] India data: {source}")
    return metric["id"], "line", caps, bool(art)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--channel", choices=["world", "india"], required=True)
    ap.add_argument("--out", default="build/chart")
    ap.add_argument("--metric", default=None, help="force a statistic id")
    ap.add_argument("--format", choices=["bar", "bump"], default=None, help="world only: force the format")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    build = build_world if args.channel == "world" else build_india
    metric_id, fmt, caps, ai_art = build(args.out, metric_id=args.metric, fmt=args.format)
    for name, key in (("caption_facebook.txt", "facebook"), ("caption_tiktok.txt", "tiktok"), ("title.txt", "title")):
        with open(os.path.join(args.out, name), "w", encoding="utf-8") as fh:
            fh.write(caps[key].strip() + "\n")
    with open(os.path.join(args.out, "post.json"), "w", encoding="utf-8") as fh:
        json.dump({"channel": args.channel, "metric": metric_id, "format": fmt, "title": caps["title"],
                   "ai_illustration": ai_art}, fh, indent=2)
    print(f"[chart_post] {args.channel} ({fmt}): {caps['title']} (AI illustration: {'yes' if ai_art else 'no'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
