#!/usr/bin/env python3
"""
Build one daily chart image post: a country statistic drawn exactly from the data over an
AI background (FLUX Schnell on Replicate, the cheapest image model).

  --channel world   the top 10 countries for one of the ranking statistics
                    (config/rankings_metrics.json), for the world Facebook + TikTok
  --channel india   India's line from 2000 against the world average for one of the
                    India Rising measures, for the Untold India Facebook Page

Writes to --out: chart.jpg, caption_facebook.txt, caption_tiktok.txt, title.txt, post.json.
Rotation: one statistic a day, skipping the one today's video uses.

Usage:
    python scripts/chart_post.py --channel world --out build/chart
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
from captions_common import _dedupe_tags
from generate_rankings_script import ranking_sources, title_name
from render_chart_post import bar_chart, line_chart
from replicate_image import generate_background

EPOCH = date(2026, 11, 23)  # the chart posts' day 0
TOP_N = 10
MIN_ROWS = 5
WORLD_STRIDE = 5            # coprime with the 31 statistics: a spread-out, full cycle
AI_NOTE = "Background image: AI-generated. Every number: real data."

# The AI background for each statistic: a scene, never a chart (the chart is drawn on top).
WORLD_SCENES = {
    "gdp_nominal": "aerial view of a glittering financial district skyline at dusk",
    "gdp_ppp": "busy colourful market street with shoppers and stalls at golden hour",
    "gdp_per_capita": "modern luxury city waterfront with yachts at sunset",
    "fdi_inflows": "huge container port with cranes and cargo ships at dawn",
    "life_expectancy": "elderly couple walking happily in a sunny green park",
    "health_expenditure": "modern bright hospital corridor with doctors",
    "hdi": "happy schoolchildren in a bright modern classroom",
    "world_happiness": "friends laughing at a lakeside picnic in summer",
    "democracy_index": "crowd of voters queuing outside a polling station",
    "corruption_index": "grand courthouse columns in soft morning light",
    "land_area": "vast empty landscape seen from space, curved horizon of the earth",
    "population": "aerial view of a huge crowd on a city square",
    "co2_per_capita": "factory chimneys with smoke against an orange sky",
    "renewable_energy": "wind turbines and solar panels on green hills at sunrise",
    "global_innovation_index": "futuristic research lab with glowing equipment",
    "pisa_science": "students doing science experiments in a laboratory",
    "military_strength": "naval fleet of warships at sea under dramatic clouds",
    "passport_index": "airport departure hall with planes through big windows",
    "exports": "cargo ship loaded with containers sailing on open sea",
    "foreign_reserves": "gold bars stacked in a bank vault",
    "remittances_received": "family reunion hugging at an airport arrivals gate",
    "gdp_growth": "city under construction with many cranes at sunrise",
    "military_expenditure": "fighter jets flying in formation over mountains",
    "research_spending": "scientist looking through a microscope in a high-tech lab",
    "oldest_population": "grandparents and grandchildren on a park bench",
    "youngest_population": "children playing football on a dusty field at sunset",
    "fertility_rate": "mother holding a newborn baby in soft window light",
    "population_density": "packed high-rise apartment blocks seen from above",
    "urban_population": "megacity at night with light trails of traffic",
    "forest_cover": "aerial view of an endless green rainforest with mist",
    "women_in_workforce": "women engineers working in a modern factory",
}
INDIA_SCENES = {
    "electricity": "power lines and a solar farm in rural India at sunset",
    "gdp": "Mumbai skyline and a busy container port in India at dusk",
    "internet": "young Indians using smartphones on a busy city street",
    "life": "smiling elderly Indian couple in a sunny garden",
    "poverty": "busy colourful Indian village market at golden hour",
    "income": "modern Indian shopping mall with families",
    "infant": "Indian mother holding her baby in a bright clinic",
    "mobile": "Indian train passengers looking at their phones",
    "water": "clean water flowing from a tap in an Indian village",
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


def india_metric(day, today=None):
    """The India Rising measure for today, never the one today's India Rising Short uses."""
    n = len(rising.METRICS)
    pick = rising.METRICS[(day + 4) % n]
    d = india_series.day_number(today)
    if india_series.series_for(d) == "rising" and \
            rising.pick_metric(india_series.rotation_for(d))["id"] == pick["id"]:
        pick = rising.METRICS[(day + 5) % n]
    return pick


def world_post(metric, ranked, cfg, ai_bg=True):
    """(chart title, kicker, rows, source lines, captions dict)."""
    name = title_name(metric)
    title = name if "display_label" in metric else f"Countries by {metric['label']}"
    rows = [{"rank": r["rank"], "name": r["country_name"], "iso2": r.get("iso2"), "value": r["value"],
             "label": frs.format_value(metric["unit"], r["value"])} for r in ranked]
    years = frs.year_range_label(ranked)
    src = ranking_sources(metric, ranked, years)
    credit = src["credit"].rstrip(".")
    medals = "\n".join(f"{m} {r['name']}: {r['label']}" for m, r in zip("🥇🥈🥉", rows))
    topic = "#" + "".join(ch for ch in metric["label"].title() if ch.isalnum())
    tags = cfg.get("hashtags_data", {})
    note = [AI_NOTE] if ai_bg else []
    fb = "\n".join([f"📊 Top {len(rows)}: {title}", medals, "Where does your country rank? 👇",
                    credit, *note, _dedupe_tags(f"{topic} {tags.get('facebook', '')}")])
    tt = "\n".join([f"Top {len(rows)}: {title} 📊", medals,
                    _dedupe_tags(f"{topic} #creatorsearchinsights {tags.get('tiktok', '')}")])
    source = [credit if len(credit) < 70 else credit.split(" (")[0], *note]
    return title, f"TOP {len(rows)}" + (f" · {years}" if years else ""), rows, source, \
        {"facebook": fb, "tiktok": tt, "title": f"Top {len(rows)}: {title}"}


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
    return title, f"INDIA {y0} → {y1}", start, end, [credit, *note], \
        {"facebook": fb, "tiktok": fb, "title": f"India {y0} vs {y1}: {title}"}


def build_world(out, today=None, metric_id=None):
    cfg = json.load(open("config/countries.json", encoding="utf-8"))
    metrics_cfg = frs.load_metrics()
    metrics = metrics_cfg["metrics"]
    day = day_number(today)
    pool = [m for m in metrics if m["id"] == metric_id] if metric_id else \
        world_candidates(metrics, day, todays_ranking_video(today=today))
    for metric in pool[:6]:
        try:
            ranked = frs.get_ranked(metric["id"], cfg["countries"], top_n=TOP_N, metrics_cfg=metrics_cfg)
        except Exception as exc:  # noqa: BLE001 -- one bad statistic must not stop the post
            print(f"[chart_post] {metric['id']}: no data ({type(exc).__name__})")
            continue
        if len(ranked) < MIN_ROWS:
            print(f"[chart_post] {metric['id']}: only {len(ranked)} countries -- next statistic")
            continue
        bg = generate_background(WORLD_SCENES.get(metric["id"], "world map at night from space"),
                                 os.path.join(out, "background.jpg"))
        title, kicker, rows, source, caps = world_post(metric, ranked, cfg, bool(bg))
        bar_chart(rows, title, kicker, source, bg, os.path.join(out, "chart.jpg"), out,
                  bars=metric.get("sort_direction", "desc") == "desc")
        return metric["id"], caps, bool(bg)
    raise SystemExit("[chart_post] no statistic had enough data today")


def build_india(out, today=None, metric_id=None):
    cfg = json.load(open("config/india.json", encoding="utf-8"))
    metric = rising.pick_metric(0, metric_id) if metric_id else india_metric(day_number(today), today)
    india, world, source = rising.load_series(metric["code"])
    facts = rising.facts_for(metric, india, world)
    bg = generate_background(INDIA_SCENES.get(metric["id"], "Indian city skyline at sunset"),
                             os.path.join(out, "background.jpg"))
    title, kicker, start, end, src, caps = india_post(metric, facts, cfg, bool(bg))
    line_chart(facts["points"], facts["world"], title, kicker, start, end, src, bg,
               os.path.join(out, "chart.jpg"))
    print(f"[chart_post] India data: {source}")
    return metric["id"], caps, bool(bg)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--channel", choices=["world", "india"], required=True)
    ap.add_argument("--out", default="build/chart")
    ap.add_argument("--metric", default=None, help="force a statistic id")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    build = build_world if args.channel == "world" else build_india
    metric_id, caps, ai_bg = build(args.out, metric_id=args.metric)
    for name, key in (("caption_facebook.txt", "facebook"), ("caption_tiktok.txt", "tiktok"), ("title.txt", "title")):
        with open(os.path.join(args.out, name), "w", encoding="utf-8") as fh:
            fh.write(caps[key].strip() + "\n")
    with open(os.path.join(args.out, "post.json"), "w", encoding="utf-8") as fh:
        json.dump({"channel": args.channel, "metric": metric_id, "title": caps["title"],
                   "ai_background": ai_bg}, fh, indent=2)
    print(f"[chart_post] {args.channel}: {caps['title']} (AI background: {'yes' if ai_bg else 'no'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
