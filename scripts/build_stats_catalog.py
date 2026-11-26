#!/usr/bin/env python3
"""
Build the verified statistics catalogue (config/stats_catalog.json) from the candidates in
config/stats_catalog_candidates.json -- the owner's 30-category country framework, mapped to
free official data (World Bank WDI and the Worldwide Governance Indicators).

For every candidate: fetch all countries since 2000, save the history to config/wb_history/,
and keep it only if enough real countries report it recently:
  - at least MIN_COUNTRIES countries with a reading in the last RECENT_YEARS years, and
  - a latest reading no older than RECENT_YEARS.
Each kept entry records its coverage, and whether it has enough history for the over-time
formats and bar races (race_ok: 120+ countries in 2000 and in a year after 2012).

Usage:
    python scripts/build_stats_catalog.py [--only inflation]
"""
import argparse
import json
import sys
import time
from datetime import date

import requests

import save_history_snapshot as hist

CANDIDATES = "config/stats_catalog_candidates.json"
OUT = "config/stats_catalog.json"
MIN_COUNTRIES = 100
RECENT_YEARS = 8
RACE_COUNTRIES = 120
COVID_SAFE_FROM = 2022   # a statistic whose latest full year is 2020/2021 shows the pandemic, not today


def coverage(series, this_year=None):
    """(countries with a recent reading, latest year with 100+ countries, race_ok)."""
    this_year = this_year or date.today().year
    real = {iso: dict(pts) for iso, pts in series.items() if iso != hist.WORLD}
    recent = sum(1 for pts in real.values() if any(y >= this_year - RECENT_YEARS for y in pts))
    years = sorted({y for pts in real.values() for y in pts})
    per_year = {y: sum(1 for pts in real.values() if y in pts) for y in years}
    good = [y for y in years if per_year[y] >= MIN_COUNTRIES]
    race_years = [y for y in years if per_year[y] >= RACE_COUNTRIES]
    race_ok = bool(race_years) and race_years[0] <= 2000 and race_years[-1] > 2012
    return recent, (good[-1] if good else None), race_ok


def verdict(recent, latest, this_year=None):
    """(keep?, why). A statistic surveyed in different years per country (literacy, poverty,
    Gini, R&D) has no single year with 100+ countries but still 100+ recent readings: it is
    kept as 'sparse' and shown as each country's latest available year."""
    this_year = this_year or date.today().year
    if recent < MIN_COUNTRIES:
        return False, f"only {recent} countries report it recently"
    if latest is None or latest < this_year - RECENT_YEARS:
        return True, "sparse"
    if latest < COVID_SAFE_FROM:
        return False, f"latest full year is {latest} (COVID-distorted or discontinued)"
    return True, "ok"


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--only", default=None, help="check just this candidate id")
    args = ap.parse_args()
    with open(CANDIDATES, encoding="utf-8") as fh:
        candidates = json.load(fh)["stats"]
    try:
        with open(OUT, encoding="utf-8") as fh:
            previous = {s["id"]: s for s in json.load(fh)["stats"]}
    except (OSError, ValueError):
        previous = {}
    keep = hist.known_countries()
    kept, dropped = [], []
    for cand in candidates:
        if args.only and cand["id"] != args.only:
            if cand["id"] in previous:
                kept.append(previous[cand["id"]])
            continue
        try:
            series = hist.fetch(cand["code"], keep, source=cand.get("source"))
        except (requests.RequestException, ValueError) as exc:
            print(f"[catalog] {cand['id']}: fetch failed ({type(exc).__name__})"
                  + (" -- keeping the earlier entry" if cand["id"] in previous else ""))
            if cand["id"] in previous:
                kept.append(previous[cand["id"]])
            continue
        recent, latest, race_ok = coverage(series)
        ok, why = verdict(recent, latest)
        if not ok:
            dropped.append((cand["id"], why))
            print(f"[catalog] {cand['id']}: dropped ({why})")
            continue
        with open(hist.path_for(cand["code"]), "w", encoding="utf-8") as fh:
            json.dump({"_saved": date.today().isoformat(), "series": series}, fh, separators=(",", ":"))
        kept.append(dict(cand, countries=recent, latest=latest, race_ok=race_ok and why == "ok",
                         sparse=why == "sparse"))
        print(f"[catalog] {cand['id']}: {recent} countries, latest {latest}, race {'yes' if race_ok else 'no'}"
              + (" (sparse: latest year per country)" if why == "sparse" else ""))
        time.sleep(0.5)
    with open(OUT, "w", encoding="utf-8") as fh:
        json.dump({"_comment": "Built by scripts/build_stats_catalog.py from stats_catalog_candidates.json; "
                               "only statistics with recent data for 100+ countries.",
                   "_built": date.today().isoformat(), "stats": kept}, fh, indent=1, ensure_ascii=False)
    print(f"[catalog] kept {len(kept)}, dropped {len(dropped)}: {[d[0] for d in dropped]}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
