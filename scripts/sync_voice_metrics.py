#!/usr/bin/env python3
"""
Add a batch of catalogue statistics (config/stats_catalog.json) to the VOICED countdowns:
higher-is-better / neutral ones to config/rankings_metrics.json (rankings Shorts and long
videos), lower-is-better ones to config/rankings_negative_metrics.json (the serious worst-of
countdowns). Entries get compact_phrasing ("Number 3: Greece, at 6.6 per 1,000."), since a
catalogue label like "Doctors per 1,000 people" does not fit "a ___ of 6.6".

Batches are added only after their units are checked by ear (CI dry run + Whisper); see
BATCHES. Idempotent: a statistic whose indicator is already in a registry is skipped.

Usage:
    python scripts/sync_voice_metrics.py --batch 1
"""
import argparse
import json
import sys

import stats_catalog

POSITIVE = "config/rankings_metrics.json"
NEGATIVE = "config/rankings_negative_metrics.json"


def _wgi(what):
    """Spoken note for a World Bank governance score (the bare number means nothing on its own)."""
    return (f"this is the World Bank's score for {what}, on a scale from about minus 2.5 "
            f"to plus 2.5, where higher is better")


# catalogue id -> positive: an optional note read at the start;
#                 worst-of: (countdown phrase, optional note read at the start)
BATCHES = {
    1: {
        "positive": ["doctors", "nurses", "hospital_beds", "measles_vacc", "women_parliament", "broadband",
                     "internet", "mobile", "productivity", "tertiary_enrol", "edu_spend", "sci_articles",
                     "patents", "cereal_production", "electricity_pc", "air_passengers", "lpi",
                     "account_ownership"],
        "negative": {
            "youth_unemployment": ("countries with the highest youth unemployment",
                                   "youth means people aged 15 to 24 who want a job but cannot find one"),
            "maternal_mort": ("countries with the highest maternal death rates",
                              "the figure is deaths of mothers for every 100,000 babies born alive"),
            "undernourished": ("countries with the most undernourished people",
                               "the share of people who do not get enough food to eat"),
            "water_stress": ("most water-stressed countries",
                             "it is the freshwater taken each year as a share of what nature renews, "
                             "and over 100 percent means using up reserves"),
            "tb_incidence": ("countries with the highest tuberculosis rates",
                             "new cases each year for every 100,000 people"),
            "out_of_pocket": ("countries where patients pay the most of their own health costs",
                              "the share of all health spending paid directly by patients"),
        },
    },
    # Governance scores, research and inequality. Literacy and extreme poverty are left out:
    # only some countries have a recent survey, so a "top 8" would skip the real leaders.
    2: {
        "positive": {
            "gov_effectiveness": _wgi("the quality of public services and government policy"),
            "rule_of_law": _wgi("how well courts, police, contracts and property rights work"),
            "regulatory_quality": _wgi("how well governments make rules that let private business grow"),
            "corruption_control": _wgi("how well public power is kept from being used for private gain"),
            "voice_accountability": _wgi("how freely citizens choose their government and speak their minds"),
            "political_stability": _wgi("how unlikely political unrest or violence is"),
            "researchers": "the figure is researchers for every million people",
        },
        "negative": {
            "gini": ("most unequal countries by income",
                     "inequality is measured with the Gini index, where 0 means everyone earns the same and "
                     "100 means one person earns everything, and only countries with a recent household "
                     "survey are counted"),
        },
    },
}
CHAPTERS = {"Economy": "Economy & Wealth", "Jobs": "Economy & Wealth", "Trade": "Economy & Wealth",
            "Finance": "Economy & Wealth", "Health": "Quality of Life & Human Development",
            "Living standards": "Quality of Life & Human Development", "Water": "Quality of Life & Human Development",
            "Equality": "Quality of Life & Human Development", "Education": "Innovation, Technology & Education",
            "Science": "Innovation, Technology & Education", "Technology": "Innovation, Technology & Education",
            "Government": "Governance & Political Freedom", "Safety": "Governance & Political Freedom",
            "Defence": "Geopolitics & Defense"}


def entry(stat, negative=None, note=None):
    e = {"id": f"cat_{stat['id']}", "chapter": CHAPTERS.get(stat["cat"], "Geography, Population & Environment"),
         "label": stat["label"], "display_label": stat["title"], "unit": stat["unit"], "source_type": "live",
         "wb_indicator": stat["code"], "sort_direction": "desc", "source_label": "World Bank",
         "compact_phrasing": True, "catalog_batch": True}
    if note:
        e["note"] = note
    if negative:
        phrase, note = negative
        e.update(countdown_phrase=phrase, tone="serious")
        if note:
            e["note"] = note
    return e


def add(path, entries):
    with open(path, encoding="utf-8") as fh:
        cfg = json.load(fh)
    have = {m.get("wb_indicator") for m in cfg["metrics"]} | {m["id"] for m in cfg["metrics"]}
    new = [e for e in entries if e["wb_indicator"] not in have and e["id"] not in have]
    cfg["metrics"] += new
    with open(path, "w", encoding="utf-8") as fh:
        json.dump(cfg, fh, indent=2, ensure_ascii=False)
        fh.write("\n")
    return [e["id"] for e in new]


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--batch", type=int, required=True, choices=sorted(BATCHES))
    args = ap.parse_args()
    stats = {s["id"]: s for s in stats_catalog.load()}
    batch = BATCHES[args.batch]
    missing = [i for i in [*batch["positive"], *batch["negative"]] if i not in stats]
    if missing:
        sys.exit(f"[sync_voice] not in the verified catalogue: {missing}")
    positive = batch["positive"] if isinstance(batch["positive"], dict) else dict.fromkeys(batch["positive"])
    pos = add(POSITIVE, [entry(stats[i], note=positive[i]) for i in positive])
    neg = add(NEGATIVE, [entry(stats[i], batch["negative"][i]) for i in batch["negative"]])
    print(f"[sync_voice] batch {args.batch}: rankings +{len(pos)} {pos}; worst-of +{len(neg)} {neg}")
    return 0


if __name__ == "__main__":
    sys.exit(main())
