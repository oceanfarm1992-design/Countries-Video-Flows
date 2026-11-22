#!/usr/bin/env python3
"""
Chart formats over time, from the saved World Bank history (config/wb_history).

World formats take (post, hist) with hist = {
    "order":   the latest top 10 names, best first,
    "series":  {name: {year: value}},
    "iso2":    {name: iso2},
    "columns": [(year, [names best first])] for 2000 / 2012 / latest (bump),
    "fmt":     value -> display label}
India formats take (post, india) with india = {
    "india": [(year, value)], "world": [(year, value)], "peers": {name: [(year, value)]},
    "fmt": value -> display label}
"""
from PIL import Image, ImageDraw

from chart_style import LEFT, RIGHT, W, fit_name, flag, font, footer_top, on, text, text_w
from chart_formats_rank import compact

INDIA_C = (240, 132, 30)


def _colour(t, k):
    return t["hi"] if k == 0 else t["series"][k % len(t["series"])]


def _range(values, zero=False):
    lo, hi = min(values), max(values)
    pad = (hi - lo) * 0.1 or abs(hi) * 0.1 or 1
    lo = 0 if zero or (lo - pad < 0 <= lo) else lo - pad
    return lo, hi + pad


# ------------------------------------------------------------------ world, from the history

def bump(post, hist):
    columns = hist["columns"]
    img, top = post.start()
    t = post.t
    bottom = footer_top(post.source) - 30
    n_cols, n_rows = len(columns), max(len(c[1]) for c in columns)
    pill_w = 286
    gap = (RIGHT - LEFT - pill_w * n_cols) / max(1, n_cols - 1)
    xs = [LEFT + i * (pill_w + gap) for i in range(n_cols)]
    for (year, _), x in zip(columns, xs):
        text(img, (x + pill_w / 2, top), str(year), font(40, 900), t["ink"], anchor="ma")
    row0 = top + 70
    rh = (bottom - row0) / n_rows
    pill_h = min(56, rh * 0.78)
    order = []
    for _, names in columns:
        order += [n for n in names if n not in order]
    colour = {n: t["series"][i % len(t["series"])] for i, n in enumerate(order)}
    layer = Image.new("RGBA", img.size, (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    def yc(r):
        return row0 + r * rh + rh / 2

    for c in range(n_cols - 1):
        a, b = columns[c][1], columns[c + 1][1]
        for name in a:
            if name in b:
                y1, y2, h = yc(a.index(name)), yc(b.index(name)), pill_h / 2
                xa, xb = xs[c] + pill_w - 4, xs[c + 1] + 4
                d.polygon([(xa, y1 - h), (xb, y2 - h), (xb, y2 + h), (xa, y1 + h)], fill=colour[name] + (150,))
    img.alpha_composite(layer)
    d = ImageDraw.Draw(img)
    for (_, names), x in zip(columns, xs):
        for r, name in enumerate(names):
            y = yc(r)
            d.rounded_rectangle((x, y - pill_h / 2, x + pill_w, y + pill_h / 2), 10, fill=colour[name])
            label, nf = fit_name(name, pill_w - 66, size=30, min_size=20)
            text(img, (x + 34, y), f"{r + 1}", font(24, 800), on(colour[name]), anchor="rm")
            text(img, (x + 46, y), label, nf, on(colour[name]), anchor="lm")
    return post.finish(img)


def _ends(hist):
    """(first year, latest year, names with values in both), latest order."""
    years = sorted({y for s in hist["series"].values() for y in s})
    y0, y1 = years[0], years[-1]
    names = [n for n in hist["order"] if hist["series"][n].get(y0) is not None
             and hist["series"][n].get(y1) is not None]
    return y0, y1, names


def slope(post, hist):
    """Each country's value in the first year (left) joined to the latest (right)."""
    img, top = post.start()
    t = post.t
    y0, y1, names = _ends(hist)
    s = hist["series"]
    bottom = footer_top(post.source) - 40
    plot_top = top + 70
    lo, hi = _range([s[n][y0] for n in names] + [s[n][y1] for n in names])
    xa, xb = LEFT + 250, RIGHT - 330

    def ys(v):
        return bottom - (bottom - plot_top) * (v - lo) / (hi - lo)

    d = ImageDraw.Draw(img)
    for x, yr in ((xa, y0), (xb, y1)):
        d.line((x, plot_top - 10, x, bottom + 10), fill=t["grid"], width=3)
        text(img, (x, top + 10), str(yr), font(40, 900), t["ink"], anchor="ma")
    placed_l, placed_r = [], []
    for k, n in enumerate(names):
        c = _colour(t, k)
        ya, yb = ys(s[n][y0]), ys(s[n][y1])
        d.line((xa, ya, xb, yb), fill=c, width=7)
        for x, y in ((xa, ya), (xb, yb)):
            d.ellipse((x - 10, y - 10, x + 10, y + 10), fill=c)
        lb = _nudge(yb, placed_r)
        la = _nudge(ya, placed_l)
        name, nf = fit_name(n, 200, size=26, min_size=18, weight=700)
        text(img, (xb + 22, lb), f"{name} {compact(hist['fmt'](s[n][y1]))}", nf, t["ink"], anchor="lm")
        text(img, (xa - 22, la), compact(hist["fmt"](s[n][y0])), font(24, 700), t["sub"], anchor="rm")
    return post.finish(img)


def _nudge(y, placed, gap=30):
    """Move a label down until it clears the ones already placed."""
    for p in sorted(placed):
        if abs(y - p) < gap:
            y = p + gap
    placed.append(y)
    return y


def dumbbell(post, hist):
    """One row per country: a hollow dot for the first year, a filled dot for the latest."""
    img, top = post.start()
    t = post.t
    y0, y1, names = _ends(hist)
    s = hist["series"]
    bottom = footer_top(post.source) - 60
    text(img, (LEFT, top), f"○ {y0}", font(30, 800), t["sub"])
    text(img, (LEFT + 150, top), f"● {y1}", font(30, 800), t["hi"])
    row0 = top + 60
    rh = (bottom - row0) / max(1, len(names))
    x0, x1 = LEFT + 300, RIGHT - 40
    lo, hi = _range([s[n][y0] for n in names] + [s[n][y1] for n in names])
    d = ImageDraw.Draw(img)
    for k, n in enumerate(names):
        y = row0 + k * rh + rh / 2
        fl = flag(hist["iso2"].get(n), post.cache_dir, 40, 40, round_=True)
        if fl:
            img.alpha_composite(fl, (LEFT, int(y - 20)))
        name, nf = fit_name(n, 230, size=28)
        text(img, (LEFT + 52, y), name, nf, t["ink"], anchor="lm")
        a = x0 + (x1 - x0) * (s[n][y0] - lo) / (hi - lo)
        b = x0 + (x1 - x0) * (s[n][y1] - lo) / (hi - lo)
        d.line((x0, y, x1, y), fill=t["track"], width=2)
        d.line((a, y, b, y), fill=t["series"][1], width=8)
        d.ellipse((a - 12, y - 12, a + 12, y + 12), outline=t["sub"], width=5, fill=t["panel"])
        d.ellipse((b - 14, y - 14, b + 14, y + 14), fill=t["hi"])
        text(img, (b, y - 20), compact(hist["fmt"](s[n][y1])), font(22, 800), t["ink"], anchor="mb")
    text(img, (x0, bottom + 20), compact(hist["fmt"](lo)), font(22, 600), t["sub"], anchor="la")
    text(img, (x1, bottom + 20), compact(hist["fmt"](hi)), font(22, 600), t["sub"], anchor="ra")
    return post.finish(img)


def heat(post, hist):
    """A table: countries down, years across, each cell shaded by its value."""
    img, top = post.start()
    t = post.t
    years = sorted({y for s in hist["series"].values() for y in s})
    pick = [y for y in years if y % 5 == 0] + ([years[-1]] if years[-1] % 5 else [])
    names = hist["order"]
    s = hist["series"]
    vals = [s[n][y] for n in names for y in pick if s[n].get(y) is not None]
    lo, hi = min(vals), max(vals)
    bottom = footer_top(post.source) - 20
    name_w = 250
    cw = (RIGHT - LEFT - name_w) / len(pick)
    rh = (bottom - top - 60) / len(names)
    for j, y in enumerate(pick):
        text(img, (LEFT + name_w + cw * j + cw / 2, top), str(y), font(28, 800), t["ink"], anchor="ma")
    d = ImageDraw.Draw(img)
    base = t["hi"]
    for i, n in enumerate(names):
        yy = top + 50 + i * rh
        name, nf = fit_name(n, name_w - 16, size=27, min_size=18)
        text(img, (LEFT, yy + rh / 2), name, nf, t["ink"], anchor="lm")
        for j, y in enumerate(pick):
            v = s[n].get(y)
            x = LEFT + name_w + cw * j
            if v is None:
                d.rounded_rectangle((x + 3, yy + 3, x + cw - 3, yy + rh - 3), 8, fill=t["track"])
                continue
            k = 0.15 + 0.85 * ((v - lo) / (hi - lo) if hi > lo else 1)
            bg = t["panel"]
            c = tuple(int(bg[q] + (base[q] - bg[q]) * k) for q in range(3))
            d.rounded_rectangle((x + 3, yy + 3, x + cw - 3, yy + rh - 3), 8, fill=c)
            label = compact(hist["fmt"](v))
            lf = font(22 if text_w(label, font(22, 700)) < cw - 10 else 17, 700)
            text(img, (x + cw / 2, yy + rh / 2), label, lf, on(c), anchor="mm")
    return post.finish(img)


def lines(post, hist):
    """The top 5 today, year by year, labelled at the end of each line."""
    img, top = post.start()
    t = post.t
    names = hist["order"][:5]
    s = hist["series"]
    years = sorted({y for n in names for y in s[n]})
    y0, y1 = years[0], years[-1]
    bottom = footer_top(post.source) - 60
    plot = (LEFT + 10, top + 30, RIGHT - 250, bottom)
    lo, hi = _range([v for n in names for v in s[n].values()])

    def xy(y, v):
        return (plot[0] + (plot[2] - plot[0]) * (y - y0) / max(1, y1 - y0),
                plot[3] - (plot[3] - plot[1]) * (v - lo) / (hi - lo))

    d = ImageDraw.Draw(img)
    for q in range(5):
        _, gy = xy(y0, lo + (hi - lo) * q / 4)
        d.line((plot[0], gy, plot[2], gy), fill=t["grid"], width=2)
    for yr in range(y0 - y0 % 5 + (5 if y0 % 5 else 0), y1 + 1, 5):
        x, _ = xy(yr, lo)
        text(img, (x, plot[3] + 14), str(yr), font(24, 600), t["sub"], anchor="ma")
    placed = []
    for k, n in enumerate(names):
        pts = [xy(y, v) for y, v in sorted(s[n].items())]
        c = _colour(t, k)
        if len(pts) >= 2:
            d.line(pts, fill=c, width=8 if k == 0 else 6, joint="curve")
        ex, ey = pts[-1]
        d.ellipse((ex - 10, ey - 10, ex + 10, ey + 10), fill=c)
        ly = _nudge(ey, placed, 34)
        name, nf = fit_name(n, 220, size=26, min_size=18, weight=800)
        text(img, (plot[2] + 22, ly), name, nf, c, anchor="lm")
    return post.finish(img)


WORLD_FORMATS = {"bump": bump, "slope": slope, "dumbbell": dumbbell, "heat": heat, "lines": lines}


# ------------------------------------------------------------------ India against the world

def _plot_lines(img, t, plot, series, fmt, thick_first=True):
    """series: [(label, colour, [(year, value)])]; draws grid, years, lines, end labels."""
    allv = [v for _, _, pts in series for _, v in pts]
    ys_ = [y for _, _, pts in series for y, _ in pts]
    y0, y1 = min(ys_), max(ys_)
    lo, hi = _range(allv)

    def xy(y, v):
        return (plot[0] + (plot[2] - plot[0]) * (y - y0) / max(1, y1 - y0),
                plot[3] - (plot[3] - plot[1]) * (v - lo) / (hi - lo))

    d = ImageDraw.Draw(img)
    for q in range(5):
        _, gy = xy(y0, lo + (hi - lo) * q / 4)
        d.line((plot[0], gy, plot[2], gy), fill=t["grid"], width=2)
        text(img, (plot[0] - 10, gy), compact(fmt(lo + (hi - lo) * q / 4)), font(20, 600), t["sub"], anchor="rm")
    for yr in range(y0 - y0 % 5 + (5 if y0 % 5 else 0), y1 + 1, 5):
        x, _ = xy(yr, lo)
        text(img, (x, plot[3] + 14), str(yr), font(24, 600), t["sub"], anchor="ma")
    placed = []
    for k, (label, colour, pts) in reversed(list(enumerate(series))):
        p = [xy(y, v) for y, v in pts]
        if len(p) >= 2:
            d.line(p, fill=colour, width=10 if (k == 0 and thick_first) else 5, joint="curve")
        ex, ey = p[-1]
        d.ellipse((ex - 9, ey - 9, ex + 9, ey + 9), fill=colour)
    for k, (label, colour, pts) in enumerate(series):
        ex, ey = xy(*pts[-1])
        ly = _nudge(ey, placed, 32)
        text(img, (plot[2] + 16, ly), label, font(26, 800), colour, anchor="lm")


def _peer_series(t, india):
    s = [("India", INDIA_C, india["india"])]
    for k, (name, pts) in enumerate(india["peers"].items()):
        if len(pts) >= 2:
            s.append((name, t["series"][(k + 1) % len(t["series"])], pts))
    if len(india["world"]) >= 2:
        s.append(("World", t["sub"], india["world"]))
    return s


def india_line(post, india):
    img, top = post.start()
    t = post.t
    pts = india["india"]
    (y0, v0), (y1, v1) = pts[0], pts[-1]
    big = font(76, 900)
    text(img, (LEFT, top), str(y0), font(30, 600), t["sub"])
    text(img, (LEFT, top + 36), india["fmt"](v0), big, t["ink"])
    ax = LEFT + 40 + text_w(india["fmt"](v0), big)
    text(img, (ax, top + 36 + big.size / 2 + 4), "→", font(60, 800), t["sub"], anchor="lm")
    text(img, (ax + 84, top), str(y1), font(30, 600), t["sub"])
    text(img, (ax + 84, top + 36), india["fmt"](v1), big, INDIA_C)
    series = [("India", INDIA_C, pts)] + ([("World", t["sub"], india["world"])] if len(india["world"]) >= 2 else [])
    _plot_lines(img, t, (LEFT + 70, top + 190, RIGHT - 120, footer_top(post.source) - 60), series, india["fmt"])
    return post.finish(img)


def india_peers(post, india):
    img, top = post.start()
    _plot_lines(img, post.t, (LEFT + 70, top + 30, RIGHT - 210, footer_top(post.source) - 60),
                _peer_series(post.t, india), india["fmt"])
    return post.finish(img)


def india_then_now(post, india):
    """Pairs of bars per country: the first year (pale) and the latest (strong)."""
    img, top = post.start()
    t = post.t
    rows = [(n, c, pts) for n, c, pts in _peer_series(t, india)]
    y0 = min(p[0][0] for _, _, p in rows)
    y1 = max(p[-1][0] for _, _, p in rows)
    bottom = footer_top(post.source) - 30
    d = ImageDraw.Draw(img)
    for x, yr, fill in ((LEFT, y0, t["track"]), (LEFT + 160, y1, INDIA_C)):   # legend matches the bars
        d.rectangle((x, top + 6, x + 26, top + 32), fill=fill, outline=t["sub"], width=2)
        text(img, (x + 38, top + 19), str(yr), font(30, 800), t["ink"], anchor="lm")
    row0 = top + 60
    rh = (bottom - row0) / len(rows)
    vmax = max(max(v for _, v in pts) for _, _, pts in rows) or 1
    x0 = LEFT + 230
    span = RIGHT - 170 - x0
    d = ImageDraw.Draw(img)
    for k, (name, colour, pts) in enumerate(rows):
        y = row0 + k * rh
        text(img, (LEFT, y + rh / 2), name, font(32, 800), colour if name == "India" else t["ink"], anchor="lm")
        first, last = pts[0][1], pts[-1][1]
        bh = rh * 0.3
        d.rectangle((x0, y + rh * 0.18, x0 + max(6, span * max(0, first) / vmax), y + rh * 0.18 + bh), fill=t["track"])
        text(img, (x0 + max(6, span * max(0, first) / vmax) + 10, y + rh * 0.18 + bh / 2),
             compact(india["fmt"](first)), font(22, 600), t["sub"], anchor="lm")
        d.rectangle((x0, y + rh * 0.52, x0 + max(6, span * max(0, last) / vmax), y + rh * 0.52 + bh), fill=colour)
        text(img, (x0 + max(6, span * max(0, last) / vmax) + 10, y + rh * 0.52 + bh / 2),
             compact(india["fmt"](last)), font(26, 800), t["ink"], anchor="lm")
    return post.finish(img)


def india_card(post, india):
    """Two big numbers, the change, and a small line underneath."""
    img, top = post.start()
    t = post.t
    pts = india["india"]
    (y0, v0), (y1, v1) = pts[0], pts[-1]
    d = ImageDraw.Draw(img)
    box = (LEFT, top + 10, RIGHT, top + 520)
    d.rounded_rectangle(box, 36, fill=t["panel"])
    mid = (box[0] + box[2]) / 2
    for x, yr, v, c in ((box[0] + 230, y0, v0, t["ink"]), (box[2] - 230, y1, v1, INDIA_C)):
        text(img, (x, box[1] + 70), str(yr), font(40, 800), t["sub"], anchor="ma")
        text(img, (x, box[1] + 130), compact(india["fmt"](v)), font(84, 900), c, anchor="ma")
    text(img, (mid, box[1] + 170), "→", font(80, 900), t["sub"], anchor="mm")
    if v0:
        change = (v1 - v0) / abs(v0)
        badge = f"{'+' if change >= 0 else '−'}{abs(change):.0%} since {y0}"
        bf = font(40, 900)
        bw = text_w(badge, bf) + 60
        d.rounded_rectangle((mid - bw / 2, box[1] + 330, mid + bw / 2, box[1] + 410), 40, fill=INDIA_C)
        text(img, (mid, box[1] + 370), badge, bf, on(INDIA_C), anchor="mm")
    series = [("India", INDIA_C, pts)] + ([("World", t["sub"], india["world"])] if len(india["world"]) >= 2 else [])
    _plot_lines(img, t, (LEFT + 70, box[3] + 70, RIGHT - 120, footer_top(post.source) - 60), series, india["fmt"])
    return post.finish(img)


def india_dumbbell(post, india):
    """India, its peers and the world: where each started and where it is now."""
    img, top = post.start()
    t = post.t
    rows = _peer_series(t, india)
    y0 = min(p[0][0] for _, _, p in rows)
    y1 = max(p[-1][0] for _, _, p in rows)
    text(img, (LEFT, top), f"○ {y0}", font(30, 800), t["sub"])
    text(img, (LEFT + 150, top), f"● {y1}", font(30, 800), INDIA_C)
    bottom = footer_top(post.source) - 70
    row0 = top + 70
    rh = (bottom - row0) / len(rows)
    x0, x1 = LEFT + 250, RIGHT - 40
    lo, hi = _range([v for _, _, p in rows for v in (p[0][1], p[-1][1])])
    d = ImageDraw.Draw(img)
    for k, (name, colour, pts) in enumerate(rows):
        y = row0 + k * rh + rh / 2
        text(img, (LEFT, y), name, font(32, 800), colour if name == "India" else t["ink"], anchor="lm")
        a = x0 + (x1 - x0) * (pts[0][1] - lo) / (hi - lo)
        b = x0 + (x1 - x0) * (pts[-1][1] - lo) / (hi - lo)
        d.line((x0, y, x1, y), fill=t["track"], width=2)
        d.line((a, y, b, y), fill=colour, width=8)
        d.ellipse((a - 13, y - 13, a + 13, y + 13), outline=t["sub"], width=5, fill=t["panel"])
        d.ellipse((b - 16, y - 16, b + 16, y + 16), fill=colour)
        text(img, (b, y - 24), compact(india["fmt"](pts[-1][1])), font(24, 800), t["ink"], anchor="mb")
        text(img, (a, y + 24), compact(india["fmt"](pts[0][1])), font(22, 600), t["sub"], anchor="ma")
    return post.finish(img)


INDIA_FORMATS = {"line": india_line, "peers": india_peers, "then_now": india_then_now,
                 "card": india_card, "dumbbell": india_dumbbell}
