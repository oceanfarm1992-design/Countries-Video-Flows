#!/usr/bin/env python3
"""
Bar-chart race Short (1080x1920): today's top 10 countries for one statistic racing year by
year from 2000 to the latest year, from the saved World Bank history (config/wb_history).
Bars slide past each other as ranks change, with round flags, values and a big year counter,
over an original music bed. No AI anywhere: every frame is drawn from the data.

Writes to --out: final.mp4, yt_title.txt, caption_youtube.txt, caption_meta.txt,
caption_tiktok.txt, yt_tags.txt, race.json.

Usage:
    python scripts/bar_race.py --out build/race [--metric gdp_nominal] [--theme night]
"""
import argparse
import hashlib
import json
import math
import os
import subprocess
import sys
from datetime import date

from PIL import ImageDraw

import chart_post as cp
import fetch_rankings_stats as frs
import motion_kit as mk
import save_history_snapshot as hist
import stats_catalog
from captions_common import _dedupe_tags
from chart_formats_rank import compact
from chart_formats_time import INDIA_C
from chart_style import LEFT, RIGHT, THEMES, canvas, fit_name, flag, font, header, on, text, theme

W, H = 1080, 1920
FPS = 30
SEC_PER_YEAR = 1.25
INTRO_SECONDS, OUTRO_SECONDS = 1.5, 3.5
SHOWN = 10
POOL = 14                    # countries tracked per year (the ones just outside slide in from below)
PLOT_TOP, PLOT_BOTTOM = 430, 1560
BAR_X0 = LEFT + 96
MUSIC_SECONDS_PER_BAR = 2.5  # generate_music_hype.py: 96 BPM, 4/4
EPOCH = date(2026, 11, 23)
HISTORY_LOG = "logs/history_race.csv"


def eligible_metrics(metrics_cfg, countries):
    """Live, higher-is-better statistics with enough saved history for a race."""
    base = [m for m in metrics_cfg["metrics"]
            if m.get("source_type") == "live" and m.get("sort_direction", "desc") == "desc"
            and cp.bump_columns(m["wb_indicator"], countries)]
    have = {m["wb_indicator"] for m in metrics_cfg["metrics"] if m.get("wb_indicator")}
    extra = [m for m in stats_catalog.metrics(skip_codes=have)
             if m["race_ok"] and cp.bump_columns(m["wb_indicator"], countries)]
    return base + extra


def race_years(code, countries, only=None):
    """{year: {name: value}} for every well-covered year, each country's gaps filled with its
    last reading (never past its own latest year), plus {name: iso2}. `only`: a set of iso2
    codes to race among (the India-vs-big-economies races)."""
    saved = hist.load(code)
    names = {c["iso2"]: c["name"] for c in countries if c.get("iso2") and (only is None or c["iso2"] in only)}
    series = {names[iso]: dict(pts) for iso, pts in saved.items() if iso in names}
    years = sorted({y for s in series.values() for y in s})
    need = cp.BUMP_MIN_COUNTRIES if only is None else max(3, len(only) - 2)
    covered = [y for y in years if sum(1 for s in series.values() if s.get(y) is not None) >= need]
    table = {}
    for name, s in series.items():
        last, latest = None, max((y for y, v in s.items() if v is not None), default=None)
        for y in covered:
            if s.get(y) is not None:
                last = s[y]
            if last is not None and latest is not None and y <= latest:
                table.setdefault(y, {})[name] = last
    iso_of = {v: k for k, v in names.items()}
    return {y: table.get(y, {}) for y in covered}, iso_of


def ranks_by_year(table):
    """{year: {name: rank (0 = first)}} for the POOL best each year."""
    out = {}
    for y, vals in table.items():
        best = sorted(vals.items(), key=lambda p: p[1], reverse=True)[:POOL]
        out[y] = {n: i for i, (n, _) in enumerate(best)}
    return out


def frame_state(table, ranks, years, t):
    """At time t (in years since the first), [(name, value, rank position)] for the bars on
    screen. Values move linearly; rank positions ease, so overtakes glide."""
    i = min(int(t), len(years) - 2)
    k = min(1.0, max(0.0, t - i))
    a, b = years[i], years[i + 1]
    ease = mk.ease_io(k)
    rows = []
    for name in set(ranks[a]) | set(ranks[b]):
        va, vb = table[a].get(name), table[b].get(name)
        if va is None and vb is None:
            continue
        va = vb if va is None else va
        vb = va if vb is None else vb
        ra, rb = ranks[a].get(name, POOL), ranks[b].get(name, POOL)
        pos = ra + (rb - ra) * ease
        if pos < SHOWN - 0.4:      # a newcomer appears as it slides into 10th place
            rows.append((name, va + (vb - va) * k, pos))
    return sorted(rows, key=lambda r: r[2]), a + (b - a) * k


def colour_for(name, th):
    return th["series"][int(hashlib.sha256(name.encode()).hexdigest()[:6], 16) % len(th["series"])]


def make_static(th, title, subtitle, source, brand=""):
    base = canvas(th, (W, H))
    header(base, th, "badge", title, subtitle, kicker="BAR CHART RACE", right_limit=RIGHT)
    f = font(28, 500)
    y = H - 70 - 36 * len(source)
    ImageDraw.Draw(base).line((LEFT, y - 20, RIGHT, y - 20), fill=th["grid"], width=2)
    for line in source:
        text(base, (LEFT, y), line, f, th["sub"])
        y += 36
    if brand:
        text(base, (RIGHT, H - 70 - 36), brand, font(40, 900), th["ink"], anchor="ra")
    return base


def bar_colour(name, th, highlight=None):
    """Each country keeps its colour; with a highlight, it alone is saffron and the rest fade."""
    c = colour_for(name, th)
    if not highlight:
        return c
    if name == highlight:
        return INDIA_C
    return tuple(int(a * 0.45 + b * 0.55) for a, b in zip(c, th["track"]))


def draw_frame(base, th, rows, year, fmt, flags, scale_max, highlight=None):
    img = base.copy()
    d = ImageDraw.Draw(img)
    rh = (PLOT_BOTTOM - PLOT_TOP) / SHOWN
    thick = rh * 0.74
    span = RIGHT - 190 - BAR_X0
    for name, value, pos in reversed(rows):
        y = PLOT_TOP + pos * rh + rh / 2
        c = bar_colour(name, th, highlight)
        x1 = BAR_X0 + max(12, span * max(0.0, value) / scale_max)
        if name == highlight:
            d.rounded_rectangle((BAR_X0 - 6, y - thick / 2 - 6, x1 + 6, y + thick / 2 + 6), 18, fill=th["ink"])
        d.rounded_rectangle((BAR_X0, y - thick / 2, x1, y + thick / 2), 14, fill=c)
        fl = flags.get(name)
        if fl:
            img.alpha_composite(fl, (int(LEFT), int(y - fl.height / 2)))
        label, nf = fit_name(name, max(60, x1 - BAR_X0 - 30), size=38, min_size=24, weight=800)
        if x1 - BAR_X0 > 260:
            text(img, (BAR_X0 + 20, y), label, nf, on(c), anchor="lm")
            text(img, (x1 + 14, y), compact(fmt(value)), font(36, 800), th["ink"], anchor="lm")
        else:
            label, nf = fit_name(name, 330, size=34, min_size=22, weight=800)
            text(img, (x1 + 14, y - 18), label, nf, th["ink"], anchor="lm")
            text(img, (x1 + 14, y + 22), compact(fmt(value)), font(30, 700), th["sub"], anchor="lm")
    text(img, (RIGHT, PLOT_BOTTOM + 105), str(int(year)), font(160, 900), th["sub"], anchor="rm")
    return img


def music(out, seconds):
    path = os.path.join(out, "music.mp3")
    bars = math.ceil(seconds / MUSIC_SECONDS_PER_BAR) + 1
    subprocess.run([sys.executable, os.path.join(os.path.dirname(__file__), "generate_music_hype.py"),
                    "--out", path, "--bars", str(bars)], check=True)
    return path


def render(out, table, ranks, years, fmt, iso_of, th, title, subtitle, source, music_path=None,
           highlight=None, brand=""):
    """Draw every frame straight into ffmpeg. Returns the video path."""
    names = {n for y in years for n in ranks[y]}
    flags = {n: flag(iso_of.get(n), out, 70, 70, round_=True) for n in names}
    base = make_static(th, title, subtitle, source, brand)
    span_years = len(years) - 1
    total = INTRO_SECONDS + span_years * SEC_PER_YEAR + OUTRO_SECONDS
    video = os.path.join(out, "final.mp4")
    cmd = ["ffmpeg", "-y", "-loglevel", "error", "-f", "rawvideo", "-pix_fmt", "rgb24", "-s", f"{W}x{H}",
           "-r", str(FPS), "-i", "-"]
    if music_path:
        cmd += ["-i", music_path, "-af", f"loudnorm=I=-15:TP=-1.5:LRA=11,afade=t=out:st={max(0.0, total - 2.5):.2f}:d=2.5",
                "-c:a", "aac", "-b:a", "160k", "-shortest"]
    cmd += ["-c:v", "libx264", "-pix_fmt", "yuv420p", "-preset", "veryfast", "-crf", "20",
            "-movflags", "+faststart", video]
    proc = subprocess.Popen(cmd, stdin=subprocess.PIPE)
    scale = None
    for n in range(int(total * FPS)):
        sec = n / FPS
        t = min(span_years, max(0.0, (sec - INTRO_SECONDS) / SEC_PER_YEAR))
        rows, year = frame_state(table, ranks, years, t)
        target = max((v for _, v, p in rows if p < SHOWN - 0.5), default=1) or 1
        scale = target if scale is None else scale + (target - scale) * 0.12   # the axis grows smoothly
        proc.stdin.write(draw_frame(base, th, rows, year, fmt, flags, scale, highlight).convert("RGB").tobytes())
    proc.stdin.close()
    if proc.wait() != 0:
        raise SystemExit("[bar_race] ffmpeg failed")
    return video, total


def story(table, y0, y1):
    """One line about the race: a new leader, or else the biggest climb into today's top 10."""
    def order(y):
        return [n for n, _ in sorted(table[y].items(), key=lambda p: p[1], reverse=True)]
    start, end = order(y0), order(y1)
    if start[0] != end[0]:
        return f"{start[0]} led in {y0}. In {y1} it's {end[0]}. Watch the race 👇"
    climbs = [(start.index(n) - i if n in start else len(start), n) for i, n in enumerate(end[:SHOWN])]
    gain, who = max(climbs)
    where = f"from number {start.index(who) + 1}" if who in start and start.index(who) < 50 else "from far behind"
    if gain <= 0:
        return f"{end[0]} leads from {y0} to {y1}. Watch who overtakes whom 👇"
    return f"{end[0]} leads all the way, but watch {who} climb {where} to number {end.index(who) + 1} 👇"


def captions(metric, years, table, cfg, unit):
    title = cp.chart_title(metric)
    y0, y1 = years[0], years[-1]
    lead = story(table, y0, y1)
    credit = f"Source: World Bank, {metric['label']} (indicator {metric['wb_indicator']}), {y0}–{y1}"
    link = f"https://data.worldbank.org/indicator/{metric['wb_indicator']}"
    tags = cfg.get("hashtags_data", {})
    topic = cp._topic_tag(metric)
    yt_title = f"{title}: {y0} → {y1} 📊 Bar Chart Race #Shorts"
    yt = "\n".join([f"📊 {title}, {y0} to {y1}" + (f" ({unit})" if unit else ""), lead, "", credit, link, "",
                    "Every frame is drawn from the data. Music: original.", "",
                    _dedupe_tags(f"#barchartrace {topic} {tags.get('youtube', '')}")])
    fb = "\n".join([f"📊 {title}, {y0} → {y1}", lead, "Where is your country? 👇", credit,
                    _dedupe_tags(f"#barchartrace {topic} {tags.get('facebook', '')}")])
    tt = "\n".join([f"{title}, {y0} → {y1} 📊", lead,
                    _dedupe_tags(f"#barchartrace {topic} #creatorsearchinsights {tags.get('tiktok', '')}")])
    plain = [t.lstrip("#") for t in yt.split() if t.startswith("#") and len(t) > 1]
    keywords = ["bar chart race", f"{metric['label']} by country", f"{metric['label']} ranking {y1}",
                "world rankings", "countries compared"]
    return yt_title, yt, fb, tt, list(dict.fromkeys(keywords + plain))[:20]


def pick_metric(metrics, day, used):
    """The eligible statistic raced least recently (rotation by week when none were raced)."""
    order = [metrics[(day // 7 + k) % len(metrics)] for k in range(len(metrics))]
    fresh = [m for m in order if m["id"] not in used]
    return (fresh or order)[0]


def raced(path=HISTORY_LOG):
    try:
        with open(path, encoding="utf-8") as fh:
            return [line.split(",")[1] for line in fh if line.count(",") >= 2]
    except OSError:
        return []


def least_used_theme(log_path):
    """The colour theme used least recently in this log (its last column)."""
    used = []
    if os.path.exists(log_path):
        with open(log_path, encoding="utf-8") as fh:
            used = [line.rstrip().split(",")[-1] for line in fh]
    return min(THEMES, key=lambda n: (max((i for i, u in enumerate(used) if u == n), default=-1), n))


def produce(out, table, iso_of, fmt, th_name, title, subtitle, source, texts, meta,
            no_music=False, highlight=None, brand=""):
    """Render the race and write its caption files. texts: (yt_title, yt, fb, tt, tags)."""
    years = sorted(table)
    total = INTRO_SECONDS + (len(years) - 1) * SEC_PER_YEAR + OUTRO_SECONDS
    track = None if no_music else music(out, total)
    video, seconds = render(out, table, ranks_by_year(table), years, fmt, iso_of, theme(th_name), title,
                            subtitle, source, track, highlight=highlight, brand=brand)
    yt_title, yt, fb, tt, tags = texts
    files = {"yt_title.txt": yt_title, "caption_youtube.txt": yt, "caption_meta.txt": fb,
             "caption_tiktok.txt": tt, "yt_tags.txt": "\n".join(tags)}
    for name, body in files.items():
        with open(os.path.join(out, name), "w", encoding="utf-8") as fh:
            fh.write(body.strip() + "\n")
    with open(os.path.join(out, "race.json"), "w", encoding="utf-8") as fh:
        json.dump(dict(meta, theme=th_name, years=[years[0], years[-1]], seconds=round(seconds, 1), name=title),
                  fh, indent=2)
    print(f"[bar_race] {meta.get('metric')} {years[0]}-{years[-1]} ({seconds:.0f}s, theme {th_name}) -> {video}")
    return video


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--out", default="build/race")
    ap.add_argument("--metric", default=None)
    ap.add_argument("--theme", default=None, choices=list(THEMES))
    ap.add_argument("--no-music", action="store_true")
    args = ap.parse_args()
    os.makedirs(args.out, exist_ok=True)
    cfg = json.load(open("config/countries.json", encoding="utf-8"))
    metrics = eligible_metrics(frs.load_metrics(), cfg["countries"])
    if args.metric:
        metrics = [m for m in metrics if m["id"] == args.metric] or sys.exit(f"[bar_race] {args.metric}: no history")
    metric = pick_metric(metrics, (date.today() - EPOCH).days, raced())
    table, iso_of = race_years(metric["wb_indicator"], cfg["countries"])
    years = sorted(table)
    fmt, unit = cp.short_formatter(lambda v: frs.format_value(metric["unit"], v),
                                   [v for y in years[-3:] for v in list(table[y].values())[:10]])
    title = cp.chart_title(metric)
    subtitle = f"The top {SHOWN} countries, {years[0]} → {years[-1]}" + (f" ({unit})" if unit else "")
    source = [f"Source: World Bank, indicator {metric['wb_indicator']}", "Every frame drawn from the data"]
    produce(args.out, table, iso_of, fmt, args.theme or least_used_theme(HISTORY_LOG), title, subtitle, source,
            captions(metric, years, table, cfg, unit), {"metric": metric["id"]}, args.no_music)
    return 0


if __name__ == "__main__":
    sys.exit(main())
