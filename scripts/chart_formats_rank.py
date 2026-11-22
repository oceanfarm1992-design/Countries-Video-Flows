#!/usr/bin/env python3
"""
Chart formats for a ranked list -- the top 10 countries for one statistic, as it is now.

Every format takes (post, rows, bars=True) where rows are
{rank, name, iso2, value, label, lat, lon}, best first, and post is a chart_style.Post.
`bars` is False when bar length would mislead (a "lower is better" index), and formats that
size shapes by value are then not offered (chart_patterns.py knows which).
"""
import math
import os

from PIL import Image, ImageDraw

from chart_style import (FLAG_H, FLAG_W, LEFT, RIGHT, W, fit_name, flag, font, footer_top, on, text,
                         text_w)

BASEMAP = os.path.join(os.path.dirname(__file__), "..", "assets", "geo", "basemap_world.png")
MASKS = os.path.join(os.path.dirname(__file__), "..", "assets", "geo", "country_masks")
COMPACT = ((" trillion", "T"), (" billion", "B"), (" million", "M"), (" thousand", "K"))


def compact(label):
    """'$27.72 trillion' -> '$27.72T' for narrow spaces."""
    for long, short in COMPACT:
        label = label.replace(long, short)
    return label


def _share(rows, r, bars=True):
    vmax = max((x["value"] for x in rows), default=1) or 1
    return max(0.0, r["value"]) / vmax if bars else 1.0


def bar(post, rows, bars=True):
    img, top = post.start()
    t = post.t
    bottom = footer_top(post.source) - 20
    rh = (bottom - top) / max(1, len(rows))
    name_r, val_f = 390, font(34, 800)
    flag_x = name_r + 14
    x0 = flag_x + FLAG_W + 16
    span = RIGHT - max(text_w(r["label"], val_f) for r in rows) - 16 - x0
    d = ImageDraw.Draw(img)
    d.line((x0 - 1, top - 10, x0 - 1, bottom - 6), fill=t["grid"], width=2)
    for i, r in enumerate(rows):
        mid = top + i * rh + rh / 2
        text(img, (LEFT + 34, mid), str(r["rank"]), font(30, 600), t["sub"], anchor="rm")
        name, nf = fit_name(r["name"], name_r - LEFT - 50)
        text(img, (name_r, mid), name, nf, t["ink"], anchor="rm")
        fl = flag(r.get("iso2"), post.cache_dir)
        if fl:
            img.alpha_composite(fl, (flag_x, int(mid - FLAG_H / 2)))
        thick = min(56, rh * 0.66)
        x1 = x0 + max(8, span * _share(rows, r, bars))
        d.rectangle((x0, mid - thick / 2, x1, mid + thick / 2), fill=t["hi"] if i == 0 else t["series"][0])
        text(img, (x1 + 12, mid), r["label"], val_f, t["ink"], anchor="lm")
    return post.finish(img)


def lollipop(post, rows, bars=True):
    img, top = post.start()
    t = post.t
    bottom = footer_top(post.source) - 20
    rh = (bottom - top) / max(1, len(rows))
    x0 = LEFT + 330
    val_f = font(30, 800)
    span = RIGHT - 40 - x0
    d = ImageDraw.Draw(img)
    for i, r in enumerate(rows):
        mid = top + i * rh + rh / 2
        fl = flag(r.get("iso2"), post.cache_dir, 44, 44, round_=True)
        if fl:
            img.alpha_composite(fl, (LEFT, int(mid - 22)))
        name, nf = fit_name(r["name"], x0 - LEFT - 80, size=30)
        text(img, (LEFT + 58, mid), name, nf, t["ink"], anchor="lm")
        x1 = x0 + span * _share(rows, r, bars)
        d.line((x0, mid, RIGHT - 40, mid), fill=t["track"], width=4)
        d.line((x0, mid, x1, mid), fill=t["series"][i % 3], width=8)
        rad = 30
        d.ellipse((x1 - rad, mid - rad, x1 + rad, mid + rad), fill=t["series"][i % 3])
        text(img, (x1, mid), str(r["rank"]), font(26, 900), on(t["series"][i % 3]), anchor="mm")
        inside = x1 > RIGHT - 220
        lx = x1 - rad - 12 if inside else x1 + rad + 12
        if inside:   # on top of its own stick: give the label a patch of background
            lw = text_w(r["label"], val_f)
            d.rounded_rectangle((lx - lw - 10, mid - 22, lx + 6, mid + 22), 8, fill=t["bg"][0])
        text(img, (lx, mid), r["label"], val_f, t["ink"], anchor="rm" if inside else "lm")
    return post.finish(img)


def column(post, rows, bars=True):
    img, top = post.start()
    t = post.t
    bottom = footer_top(post.source) - 150
    n = len(rows)
    cw = (RIGHT - LEFT) / n
    d = ImageDraw.Draw(img)
    val_f = font(24, 800)
    plot_top = top + 50
    d.line((LEFT, bottom, RIGHT, bottom), fill=t["grid"], width=3)
    for i, r in enumerate(rows):
        cx = LEFT + cw * i + cw / 2
        h = (bottom - plot_top) * _share(rows, r, bars)
        colour = t["hi"] if i == 0 else t["series"][i % len(t["series"])]
        d.rounded_rectangle((cx - cw * 0.36, bottom - max(10, h), cx + cw * 0.36, bottom), 8, fill=colour)
        text(img, (cx, bottom - max(10, h) - 12), compact(r["label"]), val_f, t["ink"], anchor="mb")
        fl = flag(r.get("iso2"), post.cache_dir, 52, 52, round_=True)
        if fl:
            img.alpha_composite(fl, (int(cx - 26), int(bottom + 14)))
        name, nf = fit_name(r["name"], cw - 6, size=22, min_size=15)
        text(img, (cx, bottom + 78), name, nf, t["ink"], anchor="ma")
        text(img, (cx, bottom + 108), f"#{r['rank']}", font(20, 700), t["sub"], anchor="ma")
    return post.finish(img)


def podium(post, rows, bars=True):
    img, top = post.start()
    t = post.t
    d = ImageDraw.Draw(img)
    base_y = top + 440
    spots = [(1, W / 2, 300), (0, W / 2 - 300, 230), (2, W / 2 + 300, 170)]  # (index, x, height)
    for idx, cx, h in spots:
        if idx >= len(rows):
            continue
        r = rows[idx]
        colour = t["hi"] if idx == 0 else t["series"][idx]
        d.rounded_rectangle((cx - 130, base_y - h, cx + 130, base_y), 14, fill=colour)
        text(img, (cx, base_y - h + 50), str(r["rank"]), font(64, 900), on(colour), anchor="mm")
        text(img, (cx, base_y - h + 112), compact(r["label"]), font(30, 800), on(colour), anchor="mm")
        fl = flag(r.get("iso2"), post.cache_dir, 96, 96, round_=True)
        if fl:
            img.alpha_composite(fl, (int(cx - 48), int(base_y - h - 160)))
        name, nf = fit_name(r["name"], 250, size=32, min_size=20, weight=800)
        text(img, (cx, base_y - h - 40), name, nf, t["ink"], anchor="mm")
    rest = rows[3:]
    bottom = footer_top(post.source) - 20
    y0 = base_y + 40
    rh = (bottom - y0) / max(1, math.ceil(len(rest) / 2))
    for k, r in enumerate(rest):
        col, row = divmod(k, math.ceil(len(rest) / 2))
        x = LEFT + col * (RIGHT - LEFT) / 2
        y = y0 + row * rh + rh / 2
        text(img, (x + 30, y), str(r["rank"]), font(30, 800), t["sub"], anchor="rm")
        fl = flag(r.get("iso2"), post.cache_dir, 40, 40, round_=True)
        if fl:
            img.alpha_composite(fl, (int(x + 44), int(y - 20)))
        name, nf = fit_name(r["name"], 230, size=28)
        text(img, (x + 96, y), name, nf, t["ink"], anchor="lm")
        text(img, (x + (RIGHT - LEFT) / 2 - 24, y), compact(r["label"]), font(28, 800), t["ink"], anchor="rm")
    return post.finish(img)


def cards(post, rows, bars=True):
    img, top = post.start()
    t = post.t
    bottom = footer_top(post.source) - 20
    per_col = math.ceil(len(rows) / 2)
    gap = 18
    cw = (RIGHT - LEFT - gap) / 2
    ch = (bottom - top - gap * (per_col - 1)) / per_col
    d = ImageDraw.Draw(img)
    for k, r in enumerate(rows):
        col, row = divmod(k, per_col)
        x, y = LEFT + col * (cw + gap), top + row * (ch + gap)
        colour = t["hi"] if k == 0 else t["series"][k % len(t["series"])]
        d.rounded_rectangle((x, y, x + cw, y + ch), 22, fill=t["panel"])
        d.rounded_rectangle((x, y, x + 14, y + ch), 7, fill=colour)
        text(img, (x + 40, y + 26), f"#{r['rank']}", font(30, 900), colour)
        fl = flag(r.get("iso2"), post.cache_dir, 62, 42)
        if fl:
            img.alpha_composite(fl, (int(x + cw - 84), int(y + 22)))
        name, nf = fit_name(r["name"], cw - 70, size=34, min_size=22, weight=800)
        text(img, (x + 40, y + ch / 2 + 6), name, nf, t["ink"], anchor="lm")
        text(img, (x + 40, y + ch - 24), compact(r["label"]), font(38, 900), t["ink"], anchor="lb")
    return post.finish(img)


def bubbles(post, rows, bars=True):
    """Circles whose AREA follows the value, in a 3-4-3 honeycomb."""
    img, top = post.start()
    t = post.t
    bottom = footer_top(post.source) - 20
    layout = [3, 4, 3] if len(rows) == 10 else [math.ceil(len(rows) / 2), len(rows) // 2]
    rh = (bottom - top) / len(layout)
    rmax = min(rh * 0.36, (RIGHT - LEFT) / 8.6)
    vmax = max(r["value"] for r in rows) or 1
    d = ImageDraw.Draw(img)
    k = 0
    for line, count in enumerate(layout):
        cy = top + rh * line + rh * 0.42
        for j in range(count):
            if k >= len(rows):
                break
            r = rows[k]
            cx = LEFT + (RIGHT - LEFT) * (j + 0.5) / count
            rad = max(26, rmax * math.sqrt(max(0.0, r["value"]) / vmax))
            colour = t["hi"] if k == 0 else t["series"][k % len(t["series"])]
            d.ellipse((cx - rad, cy - rad, cx + rad, cy + rad), fill=colour)
            fl = flag(r.get("iso2"), post.cache_dir, int(rad * 0.7), int(rad * 0.7), round_=True)
            if fl and rad > 40:
                img.alpha_composite(fl, (int(cx - fl.width / 2), int(cy - fl.height / 2)))
            else:
                text(img, (cx, cy), str(r["rank"]), font(30, 900), on(colour), anchor="mm")
            name, nf = fit_name(r["name"], (RIGHT - LEFT) / count - 10, size=28, min_size=18, weight=800)
            text(img, (cx, cy + rmax + 14), f"{r['rank']}. {name}", nf, t["ink"], anchor="ma")
            text(img, (cx, cy + rmax + 50), compact(r["label"]), font(26, 700), t["sub"], anchor="ma")
            k += 1
    return post.finish(img)


def _worst(areas, side):
    s = sum(areas)
    return max(max(side * side * a / (s * s), s * s / (side * side * a)) for a in areas)


def _squarify(values, x, y, w, h):
    """Squarified treemap (Bruls et al.): [(x, y, w, h)] in the order given, values best first."""
    total = sum(values) or 1
    areas = [max(1e-9, v) / total * w * h for v in values]
    rects, i = [], 0
    while i < len(areas):
        side = min(w, h)
        row = [areas[i]]
        while i + len(row) < len(areas) and \
                _worst(row + [areas[i + len(row)]], side) <= _worst(row, side):
            row.append(areas[i + len(row)])
        thick = sum(row) / side
        pos = 0.0
        for a in row:
            length = a / thick
            rects.append((x, y + pos, thick, length) if w >= h else (x + pos, y, length, thick))
            pos += length
        if w >= h:
            x, w = x + thick, w - thick
        else:
            y, h = y + thick, h - thick
        i += len(row)
    return rects


def treemap(post, rows, bars=True):
    """Rectangles sized by value (for totals that add up: money, people, land)."""
    img, top = post.start()
    t = post.t
    bottom = footer_top(post.source) - 20
    values = [max(0.0, r["value"]) for r in rows]
    total = sum(values) or 1
    d = ImageDraw.Draw(img)
    for k, (r, (x, y, w, h)) in enumerate(zip(rows, _squarify(values, LEFT, top, RIGHT - LEFT, bottom - top))):
        colour = t["hi"] if k == 0 else t["series"][k % len(t["series"])]
        d.rounded_rectangle((x + 3, y + 3, x + w - 3, y + h - 3), 10, fill=colour)
        ink = on(colour)
        big = max(18, min(46, int(min(w, h) / 4.2)))
        name, nf = fit_name(r["name"], w - 30, size=big, min_size=14, weight=800)
        if h > 60:
            text(img, (x + 16, y + 14), name, nf, ink)
        share_f = font(max(14, big - 14), 500)
        share = f"{values[k] / total:.0%} of the top {len(rows)}"
        if text_w(share, share_f) > w - 30:
            share = f"{values[k] / total:.0%}"
        y_line = y + 20 + nf.size
        for s, f in ((compact(r["label"]), font(max(16, big - 6), 700)), (share, share_f)):
            if y_line + f.size < y + h - 10 and text_w(s, f) < w - 24:   # only what fits
                text(img, (x + 16, y_line), s, f, ink)
                y_line += f.size + 6
    return post.finish(img)


def _land_map(t, width, height):
    base = Image.open(BASEMAP).convert("L").resize((width, height), Image.LANCZOS)
    land = base.point(lambda v: 255 if v > 40 else 0)
    img = Image.new("RGBA", (width, height), t["panel"] + (255,))
    img.paste(Image.new("RGBA", (width, height), t["track"] + (255,)), (0, 0), land)
    return img


def world_map(post, rows, bars=True):
    """The top 10 shaded on a world map, numbered, with the list below."""
    img, top = post.start()
    t = post.t
    mw = RIGHT - LEFT
    mh = mw // 2
    crop_top, crop_bottom = int(mh * 0.06), int(mh * 0.86)   # trim the poles
    try:
        world = _land_map(t, mw, mh)
    except OSError:
        world = Image.new("RGBA", (mw, mh), t["panel"] + (255,))
    for k, r in enumerate(rows):
        path = os.path.join(MASKS, f"{(r.get('iso2') or '').upper()}.png")
        if not os.path.exists(path):
            continue
        mask = Image.open(path).convert("L").resize((mw, mh), Image.BILINEAR)
        colour = t["hi"] if k == 0 else t["series"][k % len(t["series"])]
        world.paste(Image.new("RGBA", (mw, mh), colour + (255,)), (0, 0), mask)
    d = ImageDraw.Draw(world)
    for k, r in enumerate(rows):
        if r.get("lon") is None or r.get("lat") is None:
            continue
        x, y = (r["lon"] + 180) / 360 * mw, (90 - r["lat"]) / 180 * mh
        colour = t["hi"] if k == 0 else t["series"][k % len(t["series"])]
        d.ellipse((x - 17, y - 17, x + 17, y + 17), fill=colour, outline=t["panel"], width=3)
        d.text((x, y), str(r["rank"]), font=font(20, 900), fill=on(colour), anchor="mm")
    world = world.crop((0, crop_top, mw, crop_bottom))
    img.alpha_composite(world, (LEFT, top))
    y0 = top + world.height + 30
    bottom = footer_top(post.source) - 20
    per_col = math.ceil(len(rows) / 2)
    rh = (bottom - y0) / max(1, per_col)
    for k, r in enumerate(rows):
        col, row = divmod(k, per_col)
        x = LEFT + col * (RIGHT - LEFT) / 2
        y = y0 + row * rh + rh / 2
        colour = t["hi"] if k == 0 else t["series"][k % len(t["series"])]
        ImageDraw.Draw(img).ellipse((x, y - 17, x + 34, y + 17), fill=colour)
        text(img, (x + 17, y), str(r["rank"]), font(20, 900), on(colour), anchor="mm")
        name, nf = fit_name(r["name"], 250, size=28)
        text(img, (x + 46, y), name, nf, t["ink"], anchor="lm")
        text(img, (x + (RIGHT - LEFT) / 2 - 24, y), compact(r["label"]), font(28, 800), t["ink"], anchor="rm")
    return post.finish(img)


FORMATS = {"bar": bar, "lollipop": lollipop, "column": column, "podium": podium, "cards": cards,
           "bubbles": bubbles, "treemap": treemap, "map": world_map}
NEEDS_BARS = {"lollipop", "column", "bubbles", "treemap"}   # shapes sized by value
NEEDS_TOTALS = {"treemap"}                                  # values must add up meaningfully
