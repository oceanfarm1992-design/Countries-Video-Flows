#!/usr/bin/env python3
"""
Build one daily chart image post: a country statistic drawn exactly from the data, in one of
hundreds of looks (chart_patterns.py), with an AI illustration (FLUX Schnell on Replicate,
the cheapest image model) beside the title.

  --channel world   one of the ranking statistics (config/rankings_metrics.json), for the world
                    Facebook + TikTok: the top 10 now (8 formats) or how today's top 10 got there
                    since 2000 (5 formats, from the saved World Bank history)
  --channel india   one India Rising measure against the world and India's peers (5 formats),
                    for the Untold India Facebook Page

Writes to --out: chart.jpg, caption_facebook.txt, caption_tiktok.txt, title.txt, post.json
(post.json carries the pattern, which the workflow logs so it is not reused soon).
Rotation: one statistic a day, skipping the one today's video uses.

Usage:
    python scripts/chart_post.py --channel world --out build/chart [--pattern bar/night/badge]
"""
import argparse
import csv
import json
import math
import os
import sys
from datetime import date

import chart_formats_rank as rank
import chart_formats_time as timefmt
import chart_patterns
import fetch_rankings_stats as frs
import generate_india_rising_script as rising
import india_series
import save_history_snapshot as hist
import stats_catalog
from captions_common import _dedupe_tags
from chart_style import Post
from generate_rankings_script import ranking_sources, title_name
from replicate_image import generate_background

EPOCH = date(2026, 11, 23)  # the chart posts' day 0
HISTORY_LOG = "logs/history_charts.csv"
TOP_N = 10
MIN_ROWS = 5
WORLD_STRIDE = 5            # coprime with the 31 statistics: a spread-out, full cycle
BUMP_MIDDLE_YEAR = 2012
BUMP_MIN_COUNTRIES = 120    # the latest year used must have data for this many countries
ADDITIVE_UNITS = {"usd_big", "count", "km2"}   # totals that add up (treemap shares)
SCALE_WORDS = {"trillion", "billion", "million", "thousand"}
PEERS = {"CN": "China", "US": "United States", "BR": "Brazil"}
AI_NOTE = "Illustration: AI-generated. Every number: real data."

# What the AI illustration shows for each statistic: one object, never a chart.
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


RECENT_WORLD, RECENT_INDIA = 20, 6   # a statistic is not posted again within this many posts


def recent_metrics(channel, n, path=HISTORY_LOG):
    """The statistics this channel's last n chart posts used."""
    try:
        with open(path, encoding="utf-8") as fh:
            rows = [r for r in csv.reader(fh) if len(r) > 2 and r[1] == channel]
    except OSError:
        return set()
    return {r[2] for r in rows[-n:]}


def _stride(n):
    """A step coprime with n, so stepping by it visits every statistic before repeating."""
    s = WORLD_STRIDE
    while math.gcd(s, n) != 1:
        s += 1
    return s


def world_candidates(metrics, day, skip=()):
    n = len(metrics)
    step = _stride(n)
    order = [metrics[(day * step + k) % n] for k in range(n)]
    return [m for m in order if m["id"] not in skip] or order


def scene_for(metric):
    """What the AI illustration shows: the metric's own scene, the hand-written one, or the
    catalogue's (registry entries added from the catalogue carry its indicator code)."""
    if metric.get("scene"):
        return metric["scene"]
    if metric["id"] in WORLD_SCENES:
        return WORLD_SCENES[metric["id"]]
    by_code = {s["code"]: s.get("scene") for s in stats_catalog.load()}
    return by_code.get(metric.get("wb_indicator")) or "a globe"


def world_metrics(metrics_cfg):
    """The rankings registry plus the 30-category catalogue (indicators not already covered)."""
    live = {m.get("wb_indicator") for m in metrics_cfg["metrics"]}
    return metrics_cfg["metrics"] + stats_catalog.metrics(skip_codes=live)


def india_pool():
    """The India Rising measures plus catalogue statistics where India's own line is good news
    (the channel is positive but honest: up for 'higher is better', down for 'lower is better')."""
    pool = list(rising.METRICS)
    have = {m["code"] for m in pool}
    for m in stats_catalog.metrics(skip_codes=have):
        india = [p for p in hist.load(m["wb_indicator"]).get("IN", []) if p[0] >= rising.START_YEAR]
        if stats_catalog.india_story_ok(m, india):
            pool.append({"id": m["id"], "code": m["wb_indicator"], "title": f"{m['label']} in India",
                         "unit": m["unit"], "better": m["direction"], "catalog": True, "scene": m["scene"],
                         "line": ""})
    return pool


def india_metric(day, today=None, recent=(), pool=None):
    """Today's India measure: never the one today's India Rising Short uses, and not one
    posted in the last few chart posts (on 11-23/24 the old rule picked 'income' twice)."""
    pool = pool or rising.METRICS
    n = len(pool)
    d = india_series.day_number(today)
    video = rising.pick_metric(india_series.rotation_for(d))["id"] if india_series.series_for(d) == "rising" else None
    order = [pool[(day * _stride(n) + 4 + k) % n] for k in range(n)]
    for avoid in ({video} | set(recent), {video}):
        picks = [m for m in order if m["id"] not in avoid]
        if picks:
            return picks[0]
    return order[0]


def split_unit(labels):
    """('6.03 births per woman', '5.98 births per woman') -> (['6.03', '5.98'], 'births per woman'):
    a unit written out in words is said once in the subtitle, so the chart keeps its room.
    Scale words (trillion, billion...) stay: they are shortened to T, B... instead."""
    if not labels or any(" " not in s for s in labels):
        return labels, ""
    tails = {s.split(" ", 1)[1] for s in labels}
    if len(tails) != 1:
        return labels, ""
    unit = tails.pop()
    if not any(ch.isalpha() for ch in unit) or unit in SCALE_WORDS:
        return labels, ""
    return [s.split(" ", 1)[0] for s in labels], unit


def short_formatter(fmt, samples):
    """(formatter without the unit words, the unit) when every sample shares a worded unit."""
    _, unit = split_unit([fmt(v) for v in samples])
    if unit:
        return (lambda v: fmt(v).split(" ", 1)[0]), unit
    return fmt, ""


def chart_title(metric):
    return title_name(metric) if "display_label" in metric else f"Countries by {metric['label']}"


def _topic_tag(metric):
    # drop apostrophes first: "Women's".title() is "Women'S" -> #WomenSWorkforce
    return "#" + "".join(ch for ch in metric["label"].replace("'", "").replace("’", "").title() if ch.isalnum())


def _tags(cfg, key, *extra):
    return _dedupe_tags(" ".join([*extra, cfg.get("hashtags_data", {}).get(key, "")]))


# ------------------------------------------------------------------ data

def rank_rows(metric, ranked, countries):
    where = {c["iso2"]: c for c in countries if c.get("iso2")}
    full = [frs.format_value(metric["unit"], r["value"]) for r in ranked]
    short, unit = split_unit(full)
    rows = [{"rank": r["rank"], "name": r["country_name"], "iso2": r.get("iso2"), "value": r["value"],
             "label": s, "full": f, "lat": where.get(r.get("iso2"), {}).get("lat"),
             "lon": where.get(r.get("iso2"), {}).get("lon")} for r, s, f in zip(ranked, short, full)]
    return rows, unit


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


def history_data(metric, countries):
    """The over-time data for today's top 10, or None (no saved history / too thin)."""
    if metric.get("source_type") != "live" or metric.get("sort_direction", "desc") != "desc":
        return None
    columns = bump_columns(metric["wb_indicator"], countries)
    if not columns:
        return None
    saved = hist.load(metric["wb_indicator"])
    iso_of = {c["name"]: c["iso2"] for c in countries if c.get("iso2")}
    first, last = columns[0][0], columns[-1][0]
    order = columns[-1][1]
    series = {n: {y: v for y, v in saved.get(iso_of[n], []) if first <= y <= last and v is not None}
              for n in order}
    fmt, unit = short_formatter(lambda v: frs.format_value(metric["unit"], v),
                                [v for s in series.values() for v in list(s.values())[:3]])
    return {"order": order, "series": series, "iso2": {n: iso_of[n] for n in order},
            "columns": columns, "fmt": fmt, "unit": unit}


SPREAD_FORMATS = {"slope"}   # need values of a similar size, or the labels pile up
LOPSIDED_RATIO = 6


def lopsided(data):
    """True when the biggest value is many times the smallest (GDP: $30T vs $0.5T)."""
    vals = [v for s in data["series"].values() for v in s.values() if v and v > 0]
    return not vals or max(vals) / min(vals) > LOPSIDED_RATIO


def india_data(metric):
    india, world, source = rising.load_series(metric["code"])
    facts = rising.facts_for(metric, india, world)
    saved = hist.load(metric["code"])
    y0 = facts["y0"]
    peers = {name: [(y, v) for y, v in saved.get(iso, []) if y >= y0 and v is not None]
             for iso, name in PEERS.items()}
    return {"india": facts["points"], "world": facts["world"],
            "peers": {n: p for n, p in peers.items() if len(p) >= 4},
            "fmt": india_fmt(metric), "facts": facts, "source": source}


def india_fmt(metric):
    """Catalogue statistics use the rankings formatter; the India Rising ones their own."""
    if metric.get("catalog"):
        return lambda v: frs.format_value(metric["unit"], v)
    return lambda v: rising.shown(metric["unit"], v)


# ------------------------------------------------------------------ captions

def world_rank_captions(metric, rows, ranked, cfg, ai):
    title = chart_title(metric)
    years = frs.year_range_label(ranked)
    credit = ranking_sources(metric, ranked, years)["credit"].rstrip(".")
    medals = "\n".join(f"{m} {r['name']}: {r['full']}" for m, r in zip("🥇🥈🥉", rows))
    note = [AI_NOTE] if ai else []
    fb = "\n".join([f"📊 Top {len(rows)}: {title}", medals, "Where does your country rank? 👇", credit,
                    *note, _tags(cfg, "facebook", _topic_tag(metric))])
    tt = "\n".join([f"Top {len(rows)}: {title} 📊", medals,
                    _tags(cfg, "tiktok", _topic_tag(metric), "#creatorsearchinsights")])
    return credit, years, {"facebook": fb, "tiktok": tt, "title": f"Top {len(rows)}: {title}"}


def world_time_captions(metric, data, cfg, ai):
    title = chart_title(metric)
    (y0, first), _, (y1, last) = data["columns"]
    climbers = [n for n in last if n not in first]
    new_line = f"New in the top {TOP_N} since {y0}: {', '.join(climbers[:4])}" if climbers else \
        f"The same {TOP_N} countries as in {y0}, in a new order"
    credit = f"Source: World Bank, {metric['label']} (indicator {metric['wb_indicator']})"
    note = [AI_NOTE] if ai else []
    head = f"{title}: {y0} vs {y1}"
    fb = "\n".join([f"📊 {head}", f"🥇 {y1}: {last[0]} · {y0}: {first[0]}", new_line, "Who surprised you? 👇",
                    credit, *note, _tags(cfg, "facebook", _topic_tag(metric))])
    tt = "\n".join([f"{head} 📊", new_line, _tags(cfg, "tiktok", _topic_tag(metric), "#creatorsearchinsights")])
    return credit, {"facebook": fb, "tiktok": tt, "title": head}


def india_captions(metric, facts, cfg, ai):
    y0, y1 = facts["y0"], facts["y1"]
    fmt = india_fmt(metric)
    start, end = fmt(facts["v0"]), fmt(facts["v1"])
    label = metric["title"].removesuffix(" in India")
    words, topic = rising.KEYWORDS.get(metric["id"], ([f"India {label}", f"{label} India {y1}", "India progress"],
                                                      "#" + "".join(ch for ch in label.replace("'", "").title()
                                                                    if ch.isalnum())))
    credit = f"Source: World Bank, indicator {metric['code']}"
    note = [AI_NOTE] if ai else []
    fb = "\n".join([f"📈 India {y0} vs {y1}: {metric['title']}", f"{y0}: {start} → {y1}: {end}",
                    "How has this changed where you live? 👇", " · ".join(words[:3]), credit, *note,
                    _tags(cfg, "facebook", "#India", topic, "#IndiaRising")])
    return credit, {"facebook": fb, "tiktok": fb, "title": f"India {y0} vs {y1}: {metric['title']}"}


TIME_SUBTITLES = {
    "bump": "The top {n} countries in {years}",
    "slope": "Today's top {n}: {y0} vs {y1}",
    "dumbbell": "Today's top {n}: where each stood in {y0} and in {y1}",
    "heat": "Today's top {n}, every five years since {y0}",
    "lines": "Today's top 5, year by year since {y0}",
}
INDIA_SUBTITLES = {
    "line": "India against the world average",
    "peers": "India, China, the US, Brazil and the world",
    "then_now": "{y0} and {y1}: India, its peers and the world",
    "card": "India, {y0} vs {y1}",
    "dumbbell": "Where each started in {y0}, and where it is in {y1}",
}


# ------------------------------------------------------------------ build

def _art(subject, out):
    return generate_background(subject, os.path.join(out, "illustration.jpg"), aspect_ratio="1:1",
                               style="illustration")


def _choose(channel, allowed, pattern=None, today=None):
    if pattern:
        return pattern
    return chart_patterns.pick_pattern(channel, allowed, chart_patterns.used_patterns(HISTORY_LOG, channel),
                                       day_number(today))


def build_world(out, today=None, metric_id=None, pattern=None):
    cfg = json.load(open("config/countries.json", encoding="utf-8"))
    metrics_cfg = frs.load_metrics()
    every = world_metrics(metrics_cfg)
    day = day_number(today)
    pool = [m for m in every if m["id"] == metric_id] if metric_id else \
        world_candidates(every, day, todays_ranking_video(today=today) | recent_metrics("world", RECENT_WORLD))
    for metric in pool[:6]:
        try:
            ranked = stats_catalog.ranked(metric, cfg["countries"], TOP_N) if metric.get("catalog") else \
                frs.get_ranked(metric["id"], cfg["countries"], top_n=TOP_N, metrics_cfg=metrics_cfg)
        except Exception as exc:  # noqa: BLE001 -- one bad statistic must not stop the post
            print(f"[chart_post] {metric['id']}: no data ({type(exc).__name__})")
            continue
        if len(ranked) < MIN_ROWS:
            print(f"[chart_post] {metric['id']}: only {len(ranked)} countries -- next statistic")
            continue
        bars = metric.get("sort_direction", "desc") == "desc"
        allowed = [f for f in rank.FORMATS
                   if (bars or f not in rank.NEEDS_BARS)
                   and (metric.get("additive", metric["unit"] in ADDITIVE_UNITS) or f not in rank.NEEDS_TOTALS)]
        timed = history_data(metric, cfg["countries"])
        if timed:
            allowed += [f for f in timefmt.WORLD_FORMATS if not (f in SPREAD_FORMATS and lopsided(timed))]
        chosen = _choose("world", allowed, pattern, today)
        fmt, theme, header = chart_patterns.parts(chosen)
        art = _art(scene_for(metric), out)
        rows, unit = rank_rows(metric, ranked, cfg["countries"])
        if fmt in timefmt.WORLD_FORMATS:
            credit, caps = world_time_captions(metric, timed, cfg, bool(art))
            (y0, _), _, (y1, _) = timed["columns"]
            years = ", ".join(str(c[0]) for c in timed["columns"][:-1]) + f" and {y1}"
            subtitle = TIME_SUBTITLES[fmt].format(n=TOP_N, years=years, y0=y0, y1=y1) + \
                (f" ({timed['unit']})" if timed["unit"] else "")
            kicker = f"{y0} → {y1}"
        else:
            credit, years, caps = world_rank_captions(metric, rows, ranked, cfg, bool(art))
            subtitle = f"Top {len(rows)} countries" + (f", in {unit}" if unit else "") + (f" ({years})" if years else "")
            kicker = f"TOP {len(rows)}"
        source = [credit if len(credit) < 80 else credit.split(" (")[0]] + ([AI_NOTE] if art else [])
        post = Post(chart_title(metric), subtitle, source, os.path.join(out, "chart.jpg"), theme, header,
                    art=art, kicker=kicker, cache_dir=out)
        if fmt in timefmt.WORLD_FORMATS:
            timefmt.WORLD_FORMATS[fmt](post, timed)
        else:
            rank.FORMATS[fmt](post, rows, bars=bars)
        return metric["id"], chosen, caps, bool(art)
    raise SystemExit("[chart_post] no statistic had enough data today")


def build_india(out, today=None, metric_id=None, pattern=None):
    cfg = json.load(open("config/india.json", encoding="utf-8"))
    pool = india_pool()
    if metric_id:
        metric = next((m for m in pool if m["id"] == metric_id), None) or rising.pick_metric(0, metric_id)
    else:
        metric = india_metric(day_number(today), today, recent_metrics("india", RECENT_INDIA), pool)
    data = india_data(metric)
    allowed = list(timefmt.INDIA_FORMATS) if data["peers"] else ["line", "card"]
    chosen = _choose("india", allowed, pattern, today)
    fmt, theme, header = chart_patterns.parts(chosen)
    art = _art(metric.get("scene") or INDIA_SCENES.get(metric["id"], "the Indian flag"), out)
    facts = data["facts"]
    credit, caps = india_captions(metric, facts, cfg, bool(art))
    post = Post(metric["title"], INDIA_SUBTITLES[fmt].format(y0=facts["y0"], y1=facts["y1"]),
                [credit] + ([AI_NOTE] if art else []), os.path.join(out, "chart.jpg"), theme, header,
                art=art, brand="Untold India", kicker="INDIA RISING", cache_dir=out)
    timefmt.INDIA_FORMATS[fmt](post, data)
    print(f"[chart_post] India data: {data['source']}")
    return metric["id"], chosen, caps, bool(art)


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--channel", choices=["world", "india"], required=True)
    ap.add_argument("--out", default="build/chart")
    ap.add_argument("--metric", default=None, help="force a statistic id")
    ap.add_argument("--pattern", default=None, help="force a look, e.g. bar/night/badge (format/theme/title)")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    build = build_world if args.channel == "world" else build_india
    metric_id, pattern, caps, ai_art = build(args.out, metric_id=args.metric, pattern=args.pattern)
    for name, key in (("caption_facebook.txt", "facebook"), ("caption_tiktok.txt", "tiktok"), ("title.txt", "title")):
        with open(os.path.join(args.out, name), "w", encoding="utf-8") as fh:
            fh.write(caps[key].strip() + "\n")
    with open(os.path.join(args.out, "post.json"), "w", encoding="utf-8") as fh:
        json.dump({"channel": args.channel, "metric": metric_id, "pattern": pattern, "title": caps["title"],
                   "ai_illustration": ai_art}, fh, indent=2)
    print(f"[chart_post] {args.channel} [{pattern}]: {caps['title']} (AI illustration: {'yes' if ai_art else 'no'})")
    return 0


if __name__ == "__main__":
    sys.exit(main())
