#!/usr/bin/env python3
"""
Country Report Card -- the weekly Short that grades one country, A to F, on eight subjects.

Every grade is the country's real standing among all countries with a recent World Bank
reading for that statistic (config/wb_history, saved weekly):
    top 20% -> A, next 20% -> B, C, D, bottom 20% -> F
Lower-is-better statistics (homicides, unemployment, fine dust) rank lowest first.

Two editions:
  world  one country from POOL (least recently graded first), today's grades
  india  "India's Report Card: then vs now": India's grade around THEN_YEAR and today, for the
         subjects where India really climbed (good news, honestly measured)

Writes build/script.json (+ script.txt and the platform captions), like the other series.

Usage:
    python scripts/report_card.py --edition world [--country JP]
    python scripts/report_card.py --edition india
"""
import argparse
import csv
import json
import os
import sys
from datetime import date

import save_history_snapshot as hist
import stats_catalog
from fetch_rankings_stats import format_value

GRADES = "ABCDF"
GRADE_POINTS = {"A": 4, "B": 3, "C": 2, "D": 1, "F": 0}
HISTORY_LOG = "logs/history_report_card.csv"
THEN_YEAR = 2005
THEN_WINDOW = 2          # a "then" reading may be up to this many years from THEN_YEAR
INDIA_MIN_CLIMB = 0.05   # India's position must improve by 5+ percentage points of the field
INDIA_ROWS = (4, 5)      # at least 4 subjects, at most 5 (then and now take ~25 spoken words each)
MIN_SUBJECTS = 6
PASS_GRADE = "C"       # the world edition grades countries whose overall is C or better

# (subject, catalogue ids in order of preference, how the figure is said)
SUBJECTS = [
    ("Wealth", ["gdp_pc", "gni_pc"], "GDP per person is {value}"),
    ("Health", ["life_exp", "infant_mort"], "{label} is {value}"),
    ("Education", ["tertiary_enrol", "secondary_enrol"], "{label} is {value}"),
    ("Internet", ["internet", "broadband"], "{label} is {value}"),
    ("Safety", ["homicide", "political_stability"], "{label} is {value}"),   # homicide: see _phrase
    ("Clean air", ["pm25"], "fine dust in the air averages {value}"),
    ("Government", ["gov_effectiveness", "corruption_control"], "{label} is {value}"),
    ("Jobs", ["unemployment", "employment"], "{label} is {value}"),
]
# India's then-vs-now pool: more subjects, so the good-news filter still leaves five or six
INDIA_SUBJECTS = SUBJECTS[:4] + [
    ("Electricity", ["electricity"], "{label} is {value}"),
    ("Clean water", ["safe_water", "clean_water"], "{label} is {value}"),
    ("Mothers", ["maternal_mort"], "{label} is {value}"),
    ("Children", ["infant_mort"], "{label} is {value}"),
    ("Banking", ["account_ownership"], "{label} is {value}"),
    ("Vaccines", ["measles_vacc"], "{label} is {value}"),
] + SUBJECTS[4:]

# How each statistic is named mid-sentence (the catalogue labels are written for charts)
SPOKEN_LABELS = {
    "life_exp": "life expectancy", "infant_mort": "the infant death rate",
    "tertiary_enrol": "university enrolment", "secondary_enrol": "secondary school enrolment",
    "internet": "the share of people online", "broadband": "broadband lines per 100 people",
    "homicide": "the murder rate", "political_stability": "the political stability score",
    "gov_effectiveness": "the government effectiveness score", "corruption_control": "the anti-corruption score",
    "unemployment": "unemployment", "employment": "the employment rate",
    "electricity": "the share of homes with electricity", "safe_water": "the share with safe drinking water",
    "clean_water": "the share with clean drinking water", "maternal_mort": "the maternal death rate",
    "account_ownership": "the share of adults with a bank account", "measles_vacc": "measles vaccination",
    "gdp_pc": "GDP per person", "gni_pc": "national earnings per person", "pm25": "fine dust in the air",
}
SHORT_LABELS = {   # the on-screen line under each subject
    "gdp_pc": "GDP per person", "gni_pc": "GNI per person", "life_exp": "Life expectancy",
    "infant_mort": "Infant deaths per 1,000", "tertiary_enrol": "University enrolment",
    "secondary_enrol": "Secondary enrolment", "internet": "People online", "broadband": "Broadband per 100",
    "homicide": "Murders per 100k", "political_stability": "Stability score",
    "pm25": "Fine dust (PM2.5)", "gov_effectiveness": "Effectiveness score",
    "corruption_control": "Anti-corruption score", "unemployment": "Unemployment", "employment": "Employment rate",
    "electricity": "Homes with power", "safe_water": "Safe drinking water", "clean_water": "Clean drinking water",
    "maternal_mort": "Maternal deaths per 100k", "account_ownership": "Adults with a bank account",
    "measles_vacc": "Measles vaccination",
}

# Countries viewers know and the data covers well; graded in turn, least recently first.
POOL = ["US", "CN", "JP", "DE", "GB", "FR", "IT", "CA", "BR", "MX", "RU", "KR", "AU", "ES", "ID", "TR",
        "SA", "AE", "NL", "CH", "SE", "NO", "PL", "AR", "ZA", "NG", "EG", "PK", "BD", "VN", "TH", "PH",
        "MY", "SG", "NZ", "IE", "PT", "GR", "IL", "CL", "CO", "PE", "KE", "MA", "UA", "DK", "FI", "AT",
        "BE", "QA", "KZ", "ET", "IN"]


# --------------------------------------------------------------------------- grading
def grade_for(rank, total):
    """1st of 190 -> A ... 190th of 190 -> F: fifths of the field, best first."""
    share = (rank - 1) / max(1, total)
    return GRADES[min(4, int(share * 5))]


def _standings(values, lower_better):
    """{iso: value} -> {iso: rank} with competition ranking (a tie shares its rank)."""
    order = sorted(values.items(), key=lambda kv: kv[1], reverse=not lower_better)
    ranks, prev, rank = {}, None, 0
    for i, (iso, v) in enumerate(order):
        if v != prev:
            rank, prev = i + 1, v
        ranks[iso] = rank
    return ranks


def latest_field(stat, known):
    """{iso: (year, value)} of every country's latest reading, compared like with like
    (same reference-year rule as the chart posts and rankings)."""
    latest = {}
    for iso, pts in hist.load(stat["code"]).items():
        if iso in known and pts:
            y, v = max(pts)
            latest[iso] = (y, v)
    if not latest:
        return {}
    newest = max(y for y, _ in latest.values())
    if stat.get("sparse"):
        oldest = newest - stats_catalog.SPARSE_YEARS
    else:
        oldest = stat.get("latest") or newest - stats_catalog.STALE_YEARS
    return {iso: yv for iso, yv in latest.items() if yv[0] >= oldest}


def field_in(stat, known, year, window=THEN_WINDOW):
    """{iso: (year, value)}: each country's reading closest to `year` (within `window`)."""
    out = {}
    for iso, pts in hist.load(stat["code"]).items():
        if iso not in known:
            continue
        near = [(abs(y - year), y, v) for y, v in pts if abs(y - year) <= window]
        if near:
            _, y, v = min(near)
            out[iso] = (y, v)
    return out


def standing(stat, field, iso):
    """{rank, total, grade, value, year} for `iso` in `field`, or None if it has no reading."""
    if iso not in field or len(field) < 50:
        return None
    ranks = _standings({k: v for k, (_, v) in field.items()}, stat["dir"] == "down")
    year, value = field[iso]
    total = len(field)
    return {"rank": ranks[iso], "total": total, "grade": grade_for(ranks[iso], total), "value": value,
            "year": year}


def overall(grades):
    """Average of the grade points, rounded to the nearest letter."""
    avg = sum(GRADE_POINTS[g] for g in grades) / len(grades)
    return min(GRADE_POINTS, key=lambda g: abs(GRADE_POINTS[g] - avg))


# --------------------------------------------------------------------------- spoken text
def ordinal(n):
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def spoken_value(stat, value):
    """The figure as the voice should say it (no symbols the voice stumbles on)."""
    unit = stat["unit"]
    if unit == "ugm3":
        return f"{value:.0f} micrograms per cubic metre"
    if unit == "years":
        return f"{value:.1f} years"
    if unit == "wgi":
        return f"{'minus ' if value < 0 else ''}{abs(value):.2f}"
    if unit == "per_1000":
        shown = f"{value:.1f}" if value >= 10 else f"{value:.2f}".rstrip("0").rstrip(".")
        return f"{shown} per 1,000 births" if stat["id"] == "infant_mort" else f"{shown} per 1,000 people"
    if unit == "per_100k_births":
        return f"{value:,.0f} per 100,000 births"
    if unit == "per_100k":
        return f"{value:.1f} per 100,000 people"
    return format_value(unit, value)


def shown_value(stat, value):
    if stat["unit"] == "ugm3":
        return f"{value:.0f} µg/m³"
    if stat["unit"] in ("per_1000", "per_100k_births", "per_100k", "per_100"):
        return format_value(stat["unit"], value).split(" ")[0]
    return format_value(stat["unit"], value)


def _then_and_now(stat, then, now):
    """'277 to 80 per 100,000 births' -- the unit is said once when both figures share it."""
    a, b = spoken_value(stat, then), spoken_value(stat, now)
    head_a, _, tail_a = a.partition(" ")
    if tail_a and b.endswith(" " + tail_a):
        a = head_a
    return f"{a} to {b}"


def _phrase(template, stat, value):
    if stat["id"] == "homicide":   # "the murder rate is 0.2 per 100,000 people" was heard as "0.2%"
        return f"there are {value:.1f} murders a year for every 100,000 people"
    return template.format(label=SPOKEN_LABELS.get(stat["id"], stat["label"].lower()),
                           value=spoken_value(stat, value))


THE_NAMES = {"United States", "United Kingdom", "Netherlands", "Philippines", "United Arab Emirates",
             "Czech Republic", "Dominican Republic", "Central African Republic", "Bahamas", "Gambia",
             "Maldives", "Marshall Islands", "Solomon Islands", "Comoros", "Seychelles"}


def possessive(name):
    """'Japan' -> "Japan's", 'United States' -> "the United States'"."""
    base = f"the {name}" if name in THE_NAMES else name
    return f"{base}'" if name.endswith("s") else f"{base}'s"


# --------------------------------------------------------------------------- the two editions
def _catalogue():
    return {s["id"]: s for s in stats_catalog.load()}


def world_rows(iso, known, stats=None):
    stats = stats or _catalogue()
    rows = []
    for subject, ids, template in SUBJECTS:
        for sid in ids:
            stat = stats.get(sid)
            if not stat:
                continue
            now = standing(stat, latest_field(stat, known), iso)
            if now:
                rows.append({"subject": subject, "stat": sid, "label": SHORT_LABELS.get(sid, stat["label"]),
                             "lower_better": stat["dir"] == "down", "now": now,
                             "value_text": shown_value(stat, now["value"]),
                             "said": _phrase(template, stat, now["value"]), "code": stat["code"]})
                break
    return rows


def india_rows(known, stats=None, then_year=THEN_YEAR):
    """Subjects where India's place in the field rose by INDIA_MIN_CLIMB or more."""
    stats = stats or _catalogue()
    rows = []
    for subject, ids, template in INDIA_SUBJECTS:
        if any(r["subject"] == subject for r in rows):
            continue
        for sid in ids:
            stat = stats.get(sid)
            if not stat or stat["dir"] == "neutral":
                continue
            now = standing(stat, latest_field(stat, known), "IN")
            then = standing(stat, field_in(stat, known, then_year), "IN")
            if not now or not then:
                continue
            climb = (then["rank"] - 1) / then["total"] - (now["rank"] - 1) / now["total"]
            better_value = now["value"] < then["value"] if stat["dir"] == "down" else now["value"] > then["value"]
            if climb >= INDIA_MIN_CLIMB and better_value:
                rows.append({"subject": subject, "stat": sid, "label": SHORT_LABELS.get(sid, stat["label"]),
                             "lower_better": stat["dir"] == "down", "now": now, "then": then, "climb": climb,
                             "value_text": shown_value(stat, now["value"]),
                             "then_text": shown_value(stat, then["value"]),
                             "said": _phrase(template, stat, now["value"]),
                             "said_change": f"{SPOKEN_LABELS.get(sid, stat['label'].lower())} went from "
                                            f"{_then_and_now(stat, then['value'], now['value'])}",
                             "code": stat["code"]})
                break
    if len(rows) > INDIA_ROWS[1]:   # keep the biggest climbs, in subject order
        keep = {id(r) for r in sorted(rows, key=lambda r: -r["climb"])[:INDIA_ROWS[1]]}
        rows = [r for r in rows if id(r) in keep]
    return rows


def world_script(name, rows):
    grades = [r["now"]["grade"] for r in rows]
    final = overall(grades)
    best = min(rows, key=lambda r: r["now"]["rank"] / r["now"]["total"])
    worst = max(rows, key=lambda r: r["now"]["rank"] / r["now"]["total"])
    segs = [{"text": f"This is {possessive(name)} report card: {len(rows)} subjects, each graded against every "
                     f"country with real World Bank data. The top 20 percent of countries get grade A.", "visual": "intro"}]
    for r in rows:
        segs.append({"text": f"{r['subject']}: {r['said']}, {ordinal(r['now']['rank'])} in the world. "
                             f"Grade {r['now']['grade']}.", "visual": r["stat"]})
    segs.append({"text": f"Best subject: {best['subject'].lower()}. Most room to grow: {worst['subject'].lower()}. "
                         f"Overall: grade {final}. What grade would your country get? Comment below and follow "
                         f"for more.", "visual": "outro"})
    return segs, final


def india_script(rows, then_year):
    segs = [{"text": f"India's report card, {then_year} versus today. For each subject, India is graded "
                     f"against every country with real World Bank data, then and now.", "visual": "intro"}]
    for r in rows:
        t, n = r["then"], r["now"]
        # every letter is said as "grade X": the voice reads a bare "A" as the word "a"
        change = (f"Up from grade {t['grade']} to grade {n['grade']}" if t["grade"] != n["grade"]
                  else f"Still grade {n['grade']}, but climbing")
        segs.append({"text": f"{r['subject']}: {r['said_change']}, "
                             f"{ordinal(t['rank'])} to {ordinal(n['rank'])} in the world. "
                             f"{change}.", "visual": r["stat"]})
    segs.append({"text": "Real progress, real numbers. Which subject surprised you? Comment below and follow "
                         "for more of India's story.", "visual": "outro"})
    return segs


# --------------------------------------------------------------------------- history
def graded_before(path=HISTORY_LOG):
    """ISO2 codes already graded, oldest first (column 3 of the log)."""
    try:
        with open(path, encoding="utf-8", newline="") as fh:
            return [row[2] for row in csv.reader(fh) if len(row) > 2]
    except OSError:
        return []


# --------------------------------------------------------------------------- output
def sources(rows, edition):
    lines = []
    for r in rows:
        n = r["now"]
        line = f"{r['subject']} — {r['label']}: {r['value_text']} ({n['year']}), {ordinal(n['rank'])} of " \
               f"{n['total']} → {n['grade']}"
        if edition == "india":
            t = r["then"]
            line += f" (was {r['then_text']} in {t['year']}, {ordinal(t['rank'])} of {t['total']} → {t['grade']})"
        lines.append(line)
    lines.append("Grades: top 20% of countries with data = A, next 20% B, then C, D, bottom 20% = F.")
    codes = ", ".join(dict.fromkeys(r["code"] for r in rows))
    return {"lines": lines, "credit": "Source: World Bank, World Development Indicators and Worldwide "
                                       "Governance Indicators",
            "link": "https://data.worldbank.org", "codes": codes}


def build(edition, countries, country=None, history=None):
    known = {c["iso2"]: c["name"] for c in countries if c.get("iso2")}
    if edition == "india":
        rows = india_rows(known)
        if len(rows) < INDIA_ROWS[0]:
            raise SystemExit(f"[report_card] only {len(rows)} subjects where India climbed -- not enough")
        segs = india_script(rows, THEN_YEAR)
        return {"edition": "india", "iso2": "IN", "country": "India", "rows": rows, "segments": segs,
                "overall": None, "title": f"India's Report Card: {THEN_YEAR} vs Today",
                "hook": f"India's Report Card: {THEN_YEAR} vs Today"}
    if country:
        order = [country]
    else:
        history = history if history is not None else graded_before()
        last = {iso: i for i, iso in enumerate(history)}
        order = sorted((iso for iso in POOL if iso in known and iso != "IN"),
                       key=lambda iso: (last.get(iso, -1), POOL.index(iso)))
    for iso in order:
        rows = world_rows(iso, known)
        if len(rows) < MIN_SUBJECTS:
            print(f"[report_card] {known[iso]}: only {len(rows)} subjects have data -- next country")
            continue
        segs, final = world_script(known[iso], rows)
        # always positive, still honest: a country is graded on the show when its real overall
        # grade is C or better (an all-F card would be a pile-on, not a report)
        if not country and GRADE_POINTS[final] < GRADE_POINTS[PASS_GRADE]:
            print(f"[report_card] {known[iso]}: overall {final} -- not this week's card")
            continue
        title = possessive(known[iso])
        title = title[0].upper() + title[1:]
        return {"edition": "world", "iso2": iso, "country": known[iso], "rows": rows, "segments": segs,
                "overall": final, "title": f"{title} Report Card", "hook": f"{title.upper()} REPORT CARD"}
    raise SystemExit("[report_card] no country in the pool has a full report card")


def write(card, out_dir, config, seed):
    from captions_common import write_platform_captions
    narration = " ".join(s["text"] for s in card["segments"])
    for s in card["segments"]:
        s["words"] = len(s["text"].split())
    record = {"id": f"report_{card['edition']}_{card['iso2']}_{seed}", "name": card["title"],
              "title": card["title"], "hook": card["hook"], "narration": narration,
              "segments": card["segments"], "narration_source": "template", "series": "report_card",
              "report_card": {k: card[k] for k in ("edition", "iso2", "country", "rows", "overall")},
              "day_number": seed, "variant_seed": seed, "cta_text": "What grade would YOUR country get?" if card["edition"] == "world"
              else "Which subject surprised you most?"}
    os.makedirs(out_dir, exist_ok=True)
    with open(os.path.join(out_dir, "script.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, ensure_ascii=False)
    with open(os.path.join(out_dir, "script.txt"), "w", encoding="utf-8") as fh:
        fh.write(narration)
    src = sources(card["rows"], card["edition"])
    facts = [f"{r['subject']}: {r['now']['grade']}" for r in card["rows"]]
    if card["edition"] == "india":
        src["compact_figure"] = False   # every subject is the story; the full list is in the sources
        keywords = ["India report card", "India progress", f"India {THEN_YEAR} vs today", "India development",
                    "India rising", "India growth"]
        write_platform_captions("india_report", {"name": "India", "specialty": card["title"], "facts": facts},
                                card["hook"], config, out_dir, seed, sources=src, keywords=keywords,
                                extra_tags="#ReportCard #IndiaRising")
    else:
        write_platform_captions("report_card", {"name": card["country"], "specialty": card["title"],
                                                "facts": facts},
                                card["hook"], config, out_dir, seed, sources=src)
    return record


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--edition", choices=("world", "india"), default="world")
    ap.add_argument("--country", default=None, help="World edition: force an ISO2 code")
    ap.add_argument("--config", default="config/countries.json", help="Captions/hashtags config")
    ap.add_argument("--countries-config", default="config/countries.json",
                    help="The full country list the grades are measured against")
    ap.add_argument("--out", default="build")
    args = ap.parse_args()
    with open(args.config, encoding="utf-8") as fh:
        config = json.load(fh)
    with open(args.countries_config, encoding="utf-8") as fh:
        countries = json.load(fh)["countries"]
    card = build(args.edition, countries, (args.country or "").upper() or None)
    seed = (date.today() - date(2026, 1, 1)).days
    write(card, args.out, config, seed)
    print(f"[report_card] {card['title']}: " + ", ".join(
        f"{r['subject']} {r.get('then', {}).get('grade', '') + '->' if 'then' in r else ''}{r['now']['grade']}"
        for r in card["rows"]) + (f"; overall {card['overall']}" if card["overall"] else ""))
    return 0


if __name__ == "__main__":
    sys.exit(main())
