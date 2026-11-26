#!/usr/bin/env python3
"""
Weekly bar-chart race for the Untold India channel: India's bar in saffron, the rest faded.

Two kinds, taking turns by whichever was raced least recently (logs/history_race_india.csv):
  world  the world's top 10 for a statistic India is in today's top 10 of (population,
         remittances, GDP PPP, foreign reserves, military spending, GDP, land, exports)
  peers  India against nine big economies for a measure where its climb is the story
         (electricity, mobile phones, internet, GDP growth) -- all ten always on screen

Same renderer and files as bar_race.py (no AI; data from the saved World Bank history).

Usage:
    python scripts/bar_race_india.py --out build/race [--race population] [--theme sunset]
"""
import argparse
import json
import os
import sys

import bar_race as br
import chart_post as cp
import fetch_rankings_stats as frs
import generate_india_rising_script as rising
from captions_common import _dedupe_tags
from chart_style import THEMES

HISTORY_LOG = "logs/history_race_india.csv"
BRAND = "Untold India"
PEERS = {"IN", "CN", "US", "JP", "DE", "GB", "FR", "BR", "ID", "RU"}   # India + nine big economies
WORLD_RACES = ["population", "remittances_received", "gdp_ppp", "foreign_reserves", "military_expenditure",
               "gdp_nominal", "land_area", "exports"]
# id: (World Bank code, India Rising unit, the measure in words)
PEER_RACES = {
    "electricity": ("EG.ELC.ACCS.ZS", "pct", "Access to electricity"),
    "mobile": ("IT.CEL.SETS.P2", "per100", "Mobile phones per 100 people"),
    "internet": ("IT.NET.USER.ZS", "pct", "Internet users"),
    "gdp_growth": ("NY.GDP.MKTP.KD.ZG", "pct", "Economic growth (GDP, % a year)"),
}


def races():
    """Every India race id, world ones first."""
    return WORLD_RACES + list(PEER_RACES)


def pick_race(used):
    """The race run least recently (never run first, in the listed order)."""
    order = races()
    last = {r: max((i for i, u in enumerate(used) if u == r), default=-1) for r in order}
    return min(order, key=lambda r: (last[r], order.index(r)))


def india_rank(table, year):
    order = sorted(table[year], key=table[year].get, reverse=True)
    return order.index("India") + 1 if "India" in order else None


def india_story(table, y0, y1, peers, fmt=str):
    r0, r1 = india_rank(table, y0), india_rank(table, y1)
    where = "among these ten big economies" if peers else "in the world"
    if peers and "India" in table[y0] and "India" in table[y1]:
        gains = {n: table[y1][n] - table[y0][n] for n in table[y1] if n in table[y0]}
        jump = f"India: {fmt(table[y0]['India'])} in {y0}, {fmt(table[y1]['India'])} in {y1}"
        if gains and max(gains, key=gains.get) == "India" and gains["India"] > 0:
            return f"{jump}, the biggest jump of these ten big economies. Watch it rise 🇮🇳👇"
        return f"{jump}. Watch it rise 🇮🇳👇"
    if r0 and r1 and r1 < r0:
        return f"India climbs from number {r0} to number {r1} {where}. Watch it rise 🇮🇳👇"
    if r1 == 1:
        return f"India is number 1 {where} in {y1}. Watch how it got there 🇮🇳👇"
    return f"Watch India's bar from {y0} to {y1} 🇮🇳👇"


def setup(race_id, countries):
    """(table, iso_of, formatter, unit, title, subtitle, code, label, peers?)"""
    if race_id in PEER_RACES:
        code, unit_id, label = PEER_RACES[race_id]
        table, iso_of = br.race_years(code, countries, only=PEERS)
        fmt, unit = (lambda v: rising.shown(unit_id, v)), ""
        title = f"{label}: India vs the big economies"
        subtitle = "India, China, the US, Japan, Germany, the UK, France, Brazil, Indonesia and Russia"
        return table, iso_of, fmt, unit, title, subtitle, code, label, True
    metric = next(m for m in frs.load_metrics()["metrics"] if m["id"] == race_id)
    table, iso_of = br.race_years(metric["wb_indicator"], countries)
    years = sorted(table)
    fmt, unit = cp.short_formatter(lambda v: frs.format_value(metric["unit"], v),
                                   [v for y in years[-3:] for v in list(table[y].values())[:10]])
    title = f"{cp.chart_title(metric)}: where India stands"
    subtitle = f"The world's top {br.SHOWN}, {years[0]} → {years[-1]}" + (f" ({unit})" if unit else "")
    return table, iso_of, fmt, unit, title, subtitle, metric["wb_indicator"], metric["label"], False


def captions(race_id, title, label, code, table, peers, cfg, fmt=str):
    years = sorted(table)
    y0, y1 = years[0], years[-1]
    lead = india_story(table, y0, y1, peers, fmt)
    credit = f"Source: World Bank, {label} (indicator {code}), {y0}–{y1}"
    link = f"https://data.worldbank.org/indicator/{code}"
    tags = cfg.get("hashtags_data", {})
    topic = "#" + "".join(ch for ch in label.replace("'", "").title() if ch.isalnum())
    yt_title = f"India {y0} → {y1}: {label} 📊 Bar Chart Race #Shorts"
    yt = "\n".join([f"📊 {title}, {y0} to {y1}", lead, "", credit, link, "",
                    "Every frame is drawn from the data. Music: original.", "",
                    _dedupe_tags(f"#India #barchartrace {topic} #IndiaRising {tags.get('youtube', '')}")])
    fb = "\n".join([f"📊 {title}, {y0} → {y1}", lead, "Did India's climb surprise you? 👇", credit,
                    _dedupe_tags(f"#India #barchartrace {topic} #IndiaRising {tags.get('facebook', '')}")])
    plain = [t.lstrip("#") for t in yt.split() if t.startswith("#") and len(t) > 1]
    keywords = ["India bar chart race", f"India {label}", f"India vs world {label}", "India rising",
                "India growth"]
    return yt_title, yt, fb, fb, list(dict.fromkeys(keywords + plain))[:20]


def raced(path=HISTORY_LOG):
    try:
        with open(path, encoding="utf-8") as fh:
            return [line.split(",")[1] for line in fh if line.count(",") >= 2]
    except OSError:
        return []


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default="build/race")
    ap.add_argument("--race", default=None, choices=races())
    ap.add_argument("--theme", default=None, choices=list(THEMES))
    ap.add_argument("--no-music", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    countries = json.load(open("config/countries.json", encoding="utf-8"))["countries"]
    cfg = json.load(open("config/india.json", encoding="utf-8"))
    race_id = args.race or pick_race(raced())
    table, iso_of, fmt, _unit, title, subtitle, code, label, peers = setup(race_id, countries)
    if "India" not in table[max(table)]:
        sys.exit(f"[bar_race_india] {race_id}: India has no reading for {max(table)}")
    source = [f"Source: World Bank, indicator {code}", "Every frame drawn from the data"]
    br.produce(args.out, table, iso_of, fmt, args.theme or br.least_used_theme(HISTORY_LOG), title, subtitle,
               source, captions(race_id, title, label, code, table, peers, cfg, fmt), {"metric": race_id},
               args.no_music, highlight="India", brand=BRAND)
    return 0


if __name__ == "__main__":
    sys.exit(main())
