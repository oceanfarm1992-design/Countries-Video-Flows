#!/usr/bin/env python3
"""
Stage 1 (comparison variant): a 6th series, alongside country/hook/trending/
geography/worlddata, on the same channels -- but unlike those (one country per
video), this one picks TWO countries and narrates a side-by-side "X vs Y"
comparison across a small table of real statistics (GDP per capita, income,
literacy, population, life expectancy). Own dedicated 1-video/day schedule
(.github/workflows/daily-comparison-short.yml; reduced 2026-10-03 from 2/day),
not part of the 5-day single-country rotation in daily_variation.py.

Numbers are NEVER invented: they come from scripts/fetch_country_stats.py
(World Bank public API, cached), the same "cite only supplied numbers" rule
worlddata's "stats" sub-type already applies to its curated facts[]. A table
row is only included when BOTH countries in the pair have a value for that
metric -- a missing figure is omitted, never guessed.

Rotation: today's pair is drawn from a full round-robin schedule (the classic
tournament "circle method") indexed by day number + slot, so a re-run of the
same day/slot always picks the same pair, and -- unlike a hashed-partner
offset -- every country is guaranteed to eventually face every other country
exactly once per full cycle, rather than only ever meeting a pseudo-random
subset of partners.

Requires:
    OPENAI_API_KEY environment variable (optional -- falls back to a template
    narration built only from the fetched numbers if unset or if GPT/fact-
    check both fail).

Output:
    build/script.json   { id, name, hook, narration, segments, country_a,
                           country_b, rows, series="comparison", ... }
    build/script.txt    raw narration text for TTS
    build/caption_meta.txt / caption_tiktok.txt / caption_youtube.txt / yt_title.txt

Usage:
    python scripts/generate_comparison_script.py
    python scripts/generate_comparison_script.py --slot 0
    python scripts/generate_comparison_script.py --index-a 12 --index-b 88
"""
import argparse
import csv
import hashlib
import json
import os
import textwrap
from datetime import date

import comparison_rules
import save_history_snapshot as hist
import stats_catalog
from captions_common import write_platform_captions
from daily_variation import day_number_for, series_day
from fact_check import verify_narration
from fetch_country_stats import COMPARABLE_METRICS, INDICATORS, format_value, get_stats

CORE_CODES = {code for _, code, _, _ in INDICATORS}   # never repeated as a catalogue row

OPENAI_AVAILABLE = False
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    pass

import ai_client  # OpenAI first, Groq fallback

EPOCH = date(2026, 7, 23)  # same pipeline epoch as daily_variation.py

# Preference order for which metrics make the table when more than MAX_ROWS
# are available for a pair -- economic/income/education first (what the user
# asked this series to lead with), population and life expectancy fill out
# "and more".
ROW_PRIORITY = ["gdp_per_capita", "life_expectancy", "income", "literacy", "population"]
MAX_ROWS = 4
MIN_ROWS = 3

# A stat is only comparable if both countries' readings are roughly
# contemporaneous -- the World Bank doesn't publish every indicator for every
# country in the same year, so without this a "current" comparison could
# silently pit e.g. one country's 2024 figure against the other's 2011 one.
# Same threshold fetch_rankings_stats.py uses for the same reason.
MAX_YEAR_GAP = 3

# Some entities in the country list aren't tracked by the World Bank at all
# (e.g. Taiwan) -- how many scheduled pairs to try skipping forward past
# before giving up (see the fallback loop in main()). Comfortably more than
# the handful of data-sparse entities expected in any 195-country list.
MAX_PAIR_ATTEMPTS = 20
# Hard ceiling on schedule positions walked past (already-aired pairs don't
# count as attempts, so this bounds the loop if the log ever covers a long run).
MAX_SCHEDULE_SCAN = 5000
HISTORY_LOG = "logs/history_comparison.csv"
# Fair match-ups only (user request 2026-11-12): a very poor country against a very rich
# one is a foregone, unfair contest. Both countries' GDP per person must be within this
# ratio of each other (e.g. $6.7k vs $5.1k fine; $2.5k vs $48k skipped).
MAX_WEALTH_RATIO = 3.0
# Pairs whose full stats are fetched, at most. Each fetch can take minutes when the
# World Bank API is timing out (2026-11-13: a run walked pair after pair until the
# 45-minute job timeout) -- better to fail fast and let the next slot try again.
MAX_PAIRS_FETCHED = 6


def aired_pairs(path=HISTORY_LOG):
    """ISO2 pairs (order-insensitive) that reached at least one platform,
    read from the committed history log."""
    aired = set()
    if not os.path.exists(path):
        return aired
    with open(path, encoding="utf-8", newline="") as fh:
        for row in csv.reader(fh):
            if len(row) >= 4 and "_" in row[2] and "success" in row[3:]:
                aired.add(frozenset(row[2].split("_")))
    return aired


def _seed(day_number, salt):
    h = hashlib.sha256(f"comparison:{day_number}:{salt}".encode("utf-8")).hexdigest()
    return int(h[:8], 16)


_SCHEDULE_CACHE = {}


def _round_robin_schedule(n):
    """Circle-method round-robin schedule: a flat, fixed-order list of (i, j)
    country-index pairs such that EVERY unordered pair of distinct countries
    appears EXACTLY ONCE (matching every country against every other country,
    not just a hashed subset of partners). Deterministic -- same input length
    always produces the same schedule, so no state needs to be stored.

    n-1 "rounds" (n rounds with a bye slot when n is odd) of up to n//2 pairs
    each, built by fixing index 0 and rotating everyone else -- the standard
    tournament-scheduling algorithm. Cheap even for n=195 (~19k pairs total),
    recomputed fresh each run rather than cached to disk."""
    if n in _SCHEDULE_CACHE:
        return _SCHEDULE_CACHE[n]
    teams = list(range(n))
    if n % 2 == 1:
        teams.append(None)  # bye
    m = len(teams)
    arr = teams[:]
    schedule = []
    for _ in range(m - 1):
        for k in range(m // 2):
            a, b = arr[k], arr[m - 1 - k]
            if a is not None and b is not None:
                schedule.append((a, b) if a < b else (b, a))
        arr = [arr[0]] + [arr[-1]] + arr[1:-1]
    _SCHEDULE_CACHE[n] = schedule
    return schedule


def pick_pair_at(countries, global_index):
    """The country pair at a specific absolute position in the round-robin
    schedule (see _round_robin_schedule). Presentation side (which country
    renders on the left) is hashed by that same position so the same country
    isn't always shown on the same side."""
    schedule = _round_robin_schedule(len(countries))
    idx_a, idx_b = schedule[global_index % len(schedule)]
    if _seed(global_index, "side") % 2 == 1:
        idx_a, idx_b = idx_b, idx_a
    return idx_a, idx_b


def wealth_table(countries):
    """{iso2: GDP per person} for every country from ONE bulk World Bank request
    (cached), so checking a pair's balance costs nothing -- fetching each candidate's
    full stats live took 20+ minutes when the schedule walked past many mismatches."""
    try:
        from fetch_rankings_stats import _get_live_values
        values = _get_live_values("NY.GDP.PCAP.CD", known_iso2={c["iso2"] for c in countries})
        return {iso: v["value"] for iso, v in values.items() if v.get("value")}
    except Exception as exc:  # noqa: BLE001 -- fall back to the per-pair stats check
        print(f"[generate_comparison_script] wealth table unavailable ({exc}) -- checking pairs one by one")
        return {}


def balanced(stats_a, stats_b):
    """True when the two countries are in a similar wealth bracket (GDP per person,
    else income per person, within MAX_WEALTH_RATIO). Unknown wealth -> not paired."""
    for key in ("gdp_per_capita", "income"):
        a, b = stats_a.get(key, {}).get("value"), stats_b.get(key, {}).get("value")
        if a and b and a > 0 and b > 0:
            return max(a, b) / min(a, b) <= MAX_WEALTH_RATIO
    return False


CORE_ROWS = 2          # GDP per person and life expectancy lead; the rest rotate through the catalogue
CATALOG_ROWS = 2
CATALOG_MAX_AGE = 6    # a catalogue figure older than this many years is not compared


def _core_rows(stats_a, stats_b):
    rows = []
    for key in ROW_PRIORITY:
        if key in stats_a and key in stats_b:
            a, b = stats_a[key], stats_b[key]
            if abs(a["year"] - b["year"]) > MAX_YEAR_GAP:
                continue  # too far apart in vintage to present as a fair comparison
            rows.append({
                "key": key,
                "label": a["label"],
                "unit": a["unit"],
                "value_a": a["value"],
                "value_b": b["value"],
                "year_a": a["year"],
                "year_b": b["year"],
                "comparable": key in COMPARABLE_METRICS,
            })
    return rows


def catalog_rows(iso_a, iso_b, seed, limit=CATALOG_ROWS, this_year=None):
    """Up to `limit` rows from the 30-category catalogue that both countries report recently
    and within MAX_YEAR_GAP of each other, from different categories, rotated by `seed`.
    Only statistics with a clear better direction (up or down) -- so every row has a fair winner."""
    this_year = this_year or date.today().year
    stats = sorted((s for s in stats_catalog.load() if s["dir"] in ("up", "down")
                    and s["code"] not in CORE_CODES), key=lambda s: s["id"])
    if not stats or not (iso_a and iso_b):
        return []
    start = seed % len(stats)
    rows, cats = [], set()
    for s in stats[start:] + stats[:start]:
        if s["cat"] in cats:
            continue
        saved = hist.load(s["code"])
        pa, pb = saved.get(iso_a), saved.get(iso_b)
        if not (pa and pb):
            continue
        (ya, va), (yb, vb) = max(pa), max(pb)
        if abs(ya - yb) > MAX_YEAR_GAP or min(ya, yb) < this_year - CATALOG_MAX_AGE:
            continue
        rows.append({"key": f"cat_{s['id']}", "label": s["label"], "unit": s["unit"],
                     "value_a": va, "value_b": vb, "year_a": ya, "year_b": yb,
                     "comparable": True, "lower_better": s["dir"] == "down", "catalog": True})
        cats.add(s["cat"])
        if len(rows) >= limit:
            break
    return rows


def build_rows(stats_a, stats_b, iso_a=None, iso_b=None, seed=0):
    """Two core rows (ROW_PRIORITY order), then two catalogue rows that change with every
    pair, topped up from the core list if the catalogue has too few -- capped at MAX_ROWS.
    Returns [{"key","label","unit","value_a","value_b","year_a","year_b","comparable",
    "lower_better"?, "catalog"?}]."""
    core = _core_rows(stats_a, stats_b)
    extra = catalog_rows(iso_a, iso_b, seed)
    rows = core[:CORE_ROWS] + extra
    rows += core[CORE_ROWS:][:max(0, MAX_ROWS - len(rows))]
    return rows[:MAX_ROWS]


def _winner(row):
    """The shared rule (comparison_rules.winner): higher wins unless lower is better, and
    identical-looking figures are a tie."""
    return comparison_rules.winner(row)


def pair_seed(iso_a, iso_b, day_number):
    """Which catalogue statistics a pair gets: stable for the pair and day, different across them."""
    key = f"{min(iso_a, iso_b)}:{max(iso_a, iso_b)}:{day_number}"
    return int(hashlib.sha256(key.encode()).hexdigest()[:8], 16)


# ---------------------------------------------------------------------------
# Fallback: template narration built ONLY from the fetched numbers
# ---------------------------------------------------------------------------

def _fallback_script(name_a, name_b, rows):
    """Kept deliberately terse (one short sentence per row, folding the winner
    callout into that same sentence with a dash rather than a second sentence)
    so the total word count stays comfortably under the video's duration cap
    even at a slow TTS engine's natural pace, without needing to speed up the
    voice to compensate."""
    hook = f"{name_a.upper()} VS {name_b.upper()}"
    segments = [{
        "text": f"{name_a} versus {name_b} -- let's compare the numbers.",
        "visual": "",
    }]
    for row in rows:
        va = comparison_rules.shown(row, row["value_a"])
        vb = comparison_rules.shown(row, row["value_b"])
        winner = _winner(row)
        line = f"{row['label']}: {name_a} {va}, {name_b} {vb}"
        if winner == "a":
            line += f" -- {name_a} leads."
        elif winner == "b":
            line += f" -- {name_b} leads."
        else:
            line += "."
        segments.append({"text": line, "visual": row["label"]})
    segments.append({
        "text": "Which country surprised you more? Comment below and follow for more comparisons.",
        "visual": "",
    })
    narration = " ".join(s["text"] for s in segments)
    return hook, narration, segments


# ---------------------------------------------------------------------------
# OpenAI narration -- STRICTLY limited to the supplied numbers
# ---------------------------------------------------------------------------

def reference_lines(name_a, name_b, rows):
    """Display-formatted rows, identical to what GPT is given, so the fact-check
    compares like with like (raw floats made it flag ordinary rounding)."""
    return [
        f"{r['label']}{' [lower is better]' if r.get('lower_better') else ''}: "
        f"{name_a}={comparison_rules.shown(r, r['value_a'])} "
        f"({r['year_a']}), {name_b}={comparison_rules.shown(r, r['value_b'])} ({r['year_b']})"
        for r in rows
    ]


def _gpt_script(name_a, name_b, rows, openai_cfg, min_words, max_words):
    api_key = ai_client.available()
    if not api_key:
        raise RuntimeError("no AI key set (OPENAI_API_KEY / GROQ_API_KEY) -- cannot call GPT.")

    client = ai_client.client()
    rows_block = "\n".join(f"- {line}" for line in reference_lines(name_a, name_b, rows))

    system_prompt = textwrap.dedent(f"""
        You are writing a short YouTube Shorts narration comparing {name_a} and
        {name_b} side by side for a country-comparison series. This is shown
        over an on-screen comparison TABLE (not video footage), so the
        narration should read out and react to the numbers as they appear on
        screen, one row at a time. Write ONLY the spoken narration -- no stage
        directions, no titles. The video runs 30-40 seconds read at a natural
        pace, so keep it tight and punchy.

        Open with a hook sentence framing this as a head-to-head comparison,
        then go through the supplied statistics ONE AT A TIME in the order
        given, stating each country's number and a brief, honest reaction
        (which country leads, or how big the gap is). Close with a brief line,
        then speak this call-to-action naturally: "Which country surprised you
        more, {name_a} or {name_b}? Comment below! Follow for more country
        comparisons."

        STRICT RULES (non-negotiable):
        - You may ONLY cite a number that is EXPLICITLY present in the
          statistics supplied below, using the value and year as given. NEVER
          invent, round differently, estimate, or infer a new statistic.
        - Do not introduce any statistic, record, or claim not present below.
        - Stay strictly about the numbers supplied -- no unrelated history,
          culture, or politics.

        Tone: energetic head-to-head comparison, like a great "which country
        wins" video -- not a dry recitation. No bullet points or headers --
        pure flowing prose only.

        Return your answer as a JSON object with two keys:
          - "hook": a short, punchy, ALL-CAPS title-card line (under 70
            characters) framing this as {name_a} vs {name_b} -- burned onto
            the video as text, so it must stand alone without the narration.
          - "segments": an array of {len(rows) + 2} SHORT objects (one for
            the opening hook line, one per statistic IN THE ORDER SUPPLIED,
            and one for the closing call-to-action). Each object has:
              - "text": a short beat of the narration.
              - "visual": for a statistic beat, the EXACT label of that
                statistic as given below (e.g. "GDP per Capita"); empty
                string "" for the opening and closing beats.
        Concatenating every "text" in order must read as one smooth narration
        that starts with the hook and ends with the call-to-action above
        (both sentences, in that order). IMPORTANT: the combined narration
        must total between {min_words} and {max_words} spoken words -- count
        them; if short, add a touch more reaction to each number rather than
        inventing new figures. Output ONLY the JSON object.
    """).strip()

    user_message = textwrap.dedent(f"""
        Comparison: {name_a} vs {name_b}

        Statistics you may cite (do not use any number not present here):
        {rows_block}
    """).strip()

    response = client.chat.completions.create(
        model=openai_cfg.get("model", "gpt-4o-mini"),
        messages=[
            {"role": "system", "content": system_prompt},
            {"role": "user", "content": user_message},
        ],
        max_tokens=openai_cfg.get("max_tokens", 700),
        temperature=openai_cfg.get("temperature", 0.7),
        response_format={"type": "json_object"},
    )
    data = json.loads(response.choices[0].message.content)
    hook = (data.get("hook") or "").strip() or f"{name_a.upper()} VS {name_b.upper()}"
    segments = []
    for seg in data.get("segments", []):
        text = (seg.get("text") or "").strip()
        visual = (seg.get("visual") or "").strip()
        if text:
            segments.append({"text": text, "visual": visual})
    if not segments:
        raise RuntimeError("GPT returned no usable segments.")
    # Exactly: intro, one beat per stat (its exact label, each once, in order), outro.
    # Otherwise a repeated label double-counted a win on the scoreboard and an
    # unknown one showed the verdict mid-video (and the narration skipped a stat).
    expected = [""] + [r["label"] for r in rows] + [""]
    if [s["visual"] for s in segments] != expected:
        raise RuntimeError(f"GPT beats {[s['visual'] for s in segments]} don't match the stats {expected}")
    narration = " ".join(s["text"] for s in segments)
    return hook, narration, segments


# ---------------------------------------------------------------------------
# Main
# ---------------------------------------------------------------------------

def main():
    ap = argparse.ArgumentParser(description="Generate a country-comparison short script.")
    ap.add_argument("--config", default="config/countries.json")
    ap.add_argument("--video-config", default="config/comparison_video.json")
    ap.add_argument("--out", default="build")
    ap.add_argument("--index-a", type=int, default=None, help="Force country A's index (0-based).")
    ap.add_argument("--index-b", type=int, default=None, help="Force country B's index (0-based).")
    ap.add_argument("--slot", type=int, default=0, choices=[0, 1],
                    help="Which of today's comparison videos this is (always 0 now there's 1/day; "
                         "non-default values are not re-visited by the schedule-advance logic).")
    ap.add_argument("--min-words", type=int, default=None,
                    help="Defaults to video-config's min_seconds * words_per_second.")
    ap.add_argument("--max-words", type=int, default=None,
                    help="Defaults to video-config's max_seconds * words_per_second.")
    ap.add_argument("--variant-seed", type=int, default=None)
    args = ap.parse_args()

    with open(args.config, encoding="utf-8") as fh:
        config = json.load(fh)
    with open(args.video_config, encoding="utf-8") as fh:
        video_cfg = json.load(fh)["video"]

    countries = config["countries"]
    if len(countries) < 2:
        raise SystemExit("Need at least 2 countries in config to compare.")

    day_number = day_number_for()
    wps = video_cfg.get("words_per_second", 2.3)
    min_words = args.min_words or video_cfg.get("min_words") or round(video_cfg["min_seconds"] * wps)
    max_words = args.max_words or video_cfg.get("max_words") or round(video_cfg["max_seconds"] * wps)

    if args.index_a is not None and args.index_b is not None:
        idx_a, idx_b = args.index_a % len(countries), args.index_b % len(countries)
        country_a, country_b = countries[idx_a], countries[idx_b]
        name_a, name_b = country_a["name"], country_b["name"]
        print(f"[generate_comparison_script] fetching stats for {name_a} and {name_b} ...")
        stats_a, stats_b = get_stats(country_a["iso2"]), get_stats(country_b["iso2"])
        rows = build_rows(stats_a, stats_b, country_a["iso2"], country_b["iso2"],
                          pair_seed(country_a["iso2"], country_b["iso2"], day_number))
        if len(rows) < MIN_ROWS:
            raise SystemExit(
                f"Only {len(rows)} comparable metric(s) available for {name_a} vs {name_b} "
                f"(need >= {MIN_ROWS}) -- World Bank data too sparse for this forced pair.")
    else:
        # Some entities in config/countries.json (e.g. Taiwan) aren't tracked
        # by the World Bank at all, so their round-robin pairing has no real
        # stats to show. Rather than fail the whole day's post over one
        # data-sparse pair, walk forward through the schedule -- deterministic
        # per day+slot (same failure, same fallback, every time), so this
        # never silently invents data, it just skips to the next real pair.
        # Pairs already posted are skipped: a data-sparse pair makes the walk
        # borrow the NEXT position, which the next run would otherwise post
        # again (South Korea vs Chile aired twice on 2026-09-27 this way).
        # One position per comparison post (every third day since 2026-10-30).
        base_index = series_day(day_number) + args.slot
        aired = aired_pairs()
        wealth = wealth_table(countries)
        rows = None
        position = base_index
        attempt = fetched = 0
        while (attempt < MAX_PAIR_ATTEMPTS and fetched < MAX_PAIRS_FETCHED
               and position < base_index + MAX_SCHEDULE_SCAN):
            idx_a, idx_b = pick_pair_at(countries, position)
            position += 1
            country_a, country_b = countries[idx_a], countries[idx_b]
            if frozenset((country_a["iso2"], country_b["iso2"])) in aired:
                continue
            wa, wb = wealth.get(country_a["iso2"]), wealth.get(country_b["iso2"])
            if wealth and not (wa and wb and max(wa, wb) / min(wa, wb) <= MAX_WEALTH_RATIO):
                continue  # mismatched (or unknown) wealth: skipped without any fetch
            attempt += 1
            name_a, name_b = country_a["name"], country_b["name"]
            print(f"[generate_comparison_script] fetching stats for {name_a} and {name_b} ...")
            stats_a, stats_b = get_stats(country_a["iso2"]), get_stats(country_b["iso2"])
            fetched += 1
            # Only without the bulk table: with it, the pair is already known to be fair, and a
            # per-country fetch that just failed (502 / timeout) must not count as "unfair".
            if not wealth and not balanced(stats_a, stats_b):
                attempt -= 1  # a mismatch isn't a data problem; keep walking the schedule
                print(f"[generate_comparison_script] {name_a} vs {name_b}: wealth too far apart "
                      f"or unknown -- skipping")
                continue
            candidate_rows = build_rows(stats_a, stats_b, country_a["iso2"], country_b["iso2"],
                                        pair_seed(country_a["iso2"], country_b["iso2"], day_number))
            if len(candidate_rows) >= MIN_ROWS:
                rows = candidate_rows
                if attempt > 1:
                    print(f"[generate_comparison_script] skipped {attempt - 1} data-sparse pair(s) "
                          f"before landing on {name_a} vs {name_b}")
                break
            print(f"[generate_comparison_script] only {len(candidate_rows)} comparable metric(s) "
                  f"for {name_a} vs {name_b} -- trying the next scheduled pair")
        if rows is None:
            raise SystemExit(
                f"Could not find an unaired pair with >= {MIN_ROWS} comparable metrics in "
                f"{attempt} attempts ({fetched} pairs fetched) starting from schedule position "
                f"{base_index}. If the World Bank API was timing out, the next slot retries.")

    openai_cfg = config.get("openai", {})
    api_key = ai_client.available()

    if OPENAI_AVAILABLE and api_key:
        print(f"[generate_comparison_script] calling OpenAI {openai_cfg.get('model', 'gpt-4o-mini')} ...")
        try:
            hook, narration, segments = _gpt_script(name_a, name_b, rows, openai_cfg, min_words, max_words)
            ok, issues = verify_narration(narration, f"{name_a} and {name_b}", openai_cfg,
                                          reference=reference_lines(name_a, name_b, rows))
            if not ok:
                print(f"[generate_comparison_script] fact-check flagged: {issues} -- regenerating once")
                hook, narration, segments = _gpt_script(name_a, name_b, rows, openai_cfg, min_words, max_words)
                ok, issues = verify_narration(narration, f"{name_a} and {name_b}", openai_cfg,
                                          reference=reference_lines(name_a, name_b, rows))
                if not ok:
                    print(f"[generate_comparison_script] fact-check flagged again: {issues} -- using fallback script")
                    hook, narration, segments = _fallback_script(name_a, name_b, rows)
                    source = "fallback"
                else:
                    source = "openai"
            else:
                source = "openai"
        except Exception as exc:
            print(f"[generate_comparison_script] OpenAI error: {exc} -- using fallback script")
            hook, narration, segments = _fallback_script(name_a, name_b, rows)
            source = "fallback"
    else:
        reason = "openai library not installed" if not OPENAI_AVAILABLE else "no AI key set"
        print(f"[generate_comparison_script] {reason} -- using fallback script")
        hook, narration, segments = _fallback_script(name_a, name_b, rows)
        source = "fallback"

    for seg in segments:
        seg["words"] = len(seg["text"].split())

    seed = args.variant_seed if args.variant_seed is not None else day_number

    record = {
        "id": f"{country_a['id']}_vs_{country_b['id']}",
        "name": f"{name_a} vs {name_b}",
        "title": f"{name_a} vs {name_b}",
        "hook": hook,
        "narration": narration,
        "segments": segments,
        "narration_source": source,
        "series": "comparison",
        "country_a": {"name": name_a, "iso2": country_a["iso2"],
                      "lat": country_a.get("lat"), "lon": country_a.get("lon")},
        "country_b": {"name": name_b, "iso2": country_b["iso2"],
                      "lat": country_b.get("lat"), "lon": country_b.get("lon")},
        "rows": rows,
        "day_number": day_number,
        "slot": args.slot,
        "variant_seed": seed,
    }

    os.makedirs(args.out, exist_ok=True)
    with open(os.path.join(args.out, "script.json"), "w", encoding="utf-8") as fh:
        json.dump(record, fh, indent=2, ensure_ascii=False)
    with open(os.path.join(args.out, "script.txt"), "w", encoding="utf-8") as fh:
        fh.write(narration)

    # write_platform_captions expects a single "country" dict -- synthesize one
    # representing the pairing so the existing caption/hashtag machinery (and
    # its per-day variation) works unmodified.
    synthetic_country = {
        "name": f"{name_a} vs {name_b}",
        "specialty": f"{name_a} and {name_b}, compared side by side",
        "facts": [
            f"{r['label']}: {name_a} {comparison_rules.shown(r, r['value_a'])} vs "
            f"{name_b} {comparison_rules.shown(r, r['value_b'])}"
            for r in rows
        ],
    }
    # the proof: every figure from the video, with its year and World Bank indicator
    codes = {key: code for key, code, _label, _unit in INDICATORS}
    lines = [f"{r['label']}: {name_a} {comparison_rules.shown(r, r['value_a'])} ({r['year_a']}) vs "
             f"{name_b} {comparison_rules.shown(r, r['value_b'])} ({r['year_b']})"
             + (f" — indicator {codes[r['key']]}" if r.get("key") in codes else "") for r in rows]
    sources = {"lines": lines, "credit": "Source: World Bank Open Data (latest year per country).",
               "link": "https://data.worldbank.org/indicator"}
    write_platform_captions("comparison", synthetic_country, hook, config, args.out, seed, sources=sources)

    words = len(narration.split())
    print(
        f"[generate_comparison_script] {name_a} (#{idx_a}) vs {name_b} (#{idx_b}): "
        f"hook={hook!r}, {len(rows)} rows, {words} narration words, source={source}"
    )


if __name__ == "__main__":
    main()
