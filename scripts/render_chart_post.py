#!/usr/bin/env python3
"""
Draw the daily chart image posts (1080x1350, the 4:5 feed size) in a clean, light
infographic style: bold title, subtitle, ranked rows with flags and values, an AI
illustration in the empty corner, the source at the bottom.

Everything that carries information -- bars, lines, numbers, names, years, the source -- is
drawn here from the real data, never by the image model (see replicate_image.py). The
illustration only decorates.

  bar_chart(...)   world: the top 10 countries for one statistic
  bump_chart(...)  world: the top 10 then and now (2000 -> 2012 -> latest), ranks joined by bands
  line_chart(...)  India: India's line year by year against the world average
"""
import os

import requests
from PIL import Image, ImageDraw, ImageFilter

import motion_kit as mk

W, H = 1080, 1350
LEFT, RIGHT = 56, W - 50
BG = (245, 247, 250)
INK = (18, 32, 56)
SUB = (96, 108, 128)
GRID = (226, 230, 237)
TRACK = (233, 237, 243)
INDIA = (240, 132, 30)
WORLD_C = (120, 134, 160)
# one colour family per topic, like a publisher's chart series
PALETTES = {
    "Economy & Wealth": ((24, 140, 120), (66, 196, 150)),
    "Quality of Life & Human Development": ((70, 140, 90), (120, 200, 110)),
    "Governance & Political Freedom": ((40, 96, 170), (80, 150, 230)),
    "Geography, Population & Environment": ((214, 110, 50), (246, 160, 70)),
    "Innovation, Technology & Education": ((110, 80, 180), (160, 120, 230)),
    "Geopolitics & Defense": ((170, 60, 60), (225, 95, 85)),
}
DEFAULT_PALETTE = ((24, 140, 120), (66, 196, 150))
BAND_COLOURS = [(103, 170, 60), (60, 150, 220), (245, 140, 70), (170, 120, 225), (235, 95, 105),
                (40, 170, 150), (230, 180, 40), (120, 130, 200), (200, 110, 170), (90, 160, 110),
                (220, 120, 60), (80, 120, 190)]
FLAG_W, FLAG_H = 60, 40
FLAG_URL = "https://flagcdn.com/w160/{iso2}.png"


def font(size, weight=700):
    return mk.font(size, weight)


def text(img, xy, s, f, fill, anchor="la"):
    ImageDraw.Draw(img).text(xy, s, font=f, fill=fill, anchor=anchor)


def _wrap(s, f, width):
    lines, line = [], ""
    for word in s.split():
        trial = f"{line} {word}".strip()
        if mk.text_w(trial, f) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + ([line] if line else [])


def canvas():
    return Image.new("RGBA", (W, H), BG + (255,))


def illustration(path, box, opacity=0.95):
    """The AI picture with its white background made see-through, fitted into box."""
    if not (path and os.path.exists(path)):
        return None
    pic = Image.open(path).convert("RGB")
    bw, bh = box[2] - box[0], box[3] - box[1]
    scale = min(bw / pic.width, bh / pic.height)
    pic = pic.resize((max(1, round(pic.width * scale)), max(1, round(pic.height * scale))), Image.LANCZOS)
    gray = pic.convert("L")
    # near-white -> transparent, soft edge so the shape keeps its outline
    alpha = gray.point(lambda v: 0 if v > 238 else (255 if v < 200 else int(255 * (238 - v) / 38)))
    alpha = alpha.filter(ImageFilter.GaussianBlur(1)).point(lambda a: int(a * opacity))
    pic = pic.convert("RGBA")
    pic.putalpha(alpha)
    x = box[0] + (bw - pic.width) // 2
    y = box[1] + (bh - pic.height) // 2
    return pic, (x, y)


ART_LEFT = W - 270      # the illustration lives top-right, beside the title, never over the data


def place_art(img, art_path, bottom):
    """The illustration in the top-right corner, from the top edge down to `bottom`."""
    art = illustration(art_path, (ART_LEFT, 24, W - 36, max(150, bottom - 16)), opacity=0.95)
    if art:
        img.alpha_composite(art[0], art[1])


def header(img, title, subtitle, right_limit=RIGHT):
    """Accent bar, bold title (up to 2 lines), grey subtitle. Returns the y below it."""
    width = right_limit - (LEFT + 30)
    f = mk.fit_font(title, 70, 46, width, 900)
    lines = _wrap(title, f, width)[:2]
    y = 52
    for line in lines:
        text(img, (LEFT + 30, y), line, f, INK)
        y += int(f.size * 1.12)
    sf = font(32, 500)
    sub_lines = _wrap(subtitle, sf, width)[:2]
    for line in sub_lines:
        text(img, (LEFT + 30, y + 8), line, sf, SUB)
        y += 42
    ImageDraw.Draw(img).rectangle((LEFT, 58, LEFT + 12, y + 2), fill=INK)
    return y + 40


def footer(img, lines, brand=""):
    f = font(26, 500)
    y = H - 44 - 34 * len(lines)
    ImageDraw.Draw(img).line((LEFT, y - 22, RIGHT, y - 22), fill=GRID, width=2)
    for line in lines:
        text(img, (LEFT, y), line, f, SUB)
        y += 34
    if brand:
        text(img, (RIGHT, H - 44 - 34), brand, font(36, 900), INK, anchor="ra")


def _flag(iso2, cache_dir):
    """Small flag from flagcdn (free), cached, with a hairline border; None if unavailable."""
    if not iso2:
        return None
    path = os.path.join(cache_dir, f"flag_{iso2.lower()}.png")
    try:
        if not os.path.exists(path):
            resp = requests.get(FLAG_URL.format(iso2=iso2.lower()), timeout=20)
            resp.raise_for_status()
            with open(path, "wb") as fh:
                fh.write(resp.content)
        flag = Image.open(path).convert("RGBA").resize((FLAG_W, FLAG_H), Image.LANCZOS)
        ImageDraw.Draw(flag).rectangle((0, 0, FLAG_W - 1, FLAG_H - 1), outline=(200, 205, 215), width=1)
        return flag
    except (requests.RequestException, OSError):
        return None


SHORT_NAMES = {
    "Democratic Republic of the Congo": "DR Congo",
    "Central African Republic": "Central African Rep.",
    "United Arab Emirates": "UAE",
    "Bosnia and Herzegovina": "Bosnia & Herz.",
    "Saint Vincent and the Grenadines": "St Vincent & Gren.",
    "Saint Kitts and Nevis": "St Kitts & Nevis",
    "Antigua and Barbuda": "Antigua & Barbuda",
    "Trinidad and Tobago": "Trinidad & Tobago",
    "Sao Tome and Principe": "São Tomé & Príncipe",
    "São Tomé and Príncipe": "São Tomé & Príncipe",
    "Republic of the Congo": "Congo",
    "United States of America": "United States",
}


def _fit_name(name, max_w, size=32, min_size=24):
    name = SHORT_NAMES.get(name, name)
    while size > min_size and mk.text_w(name, font(size, 600)) > max_w:
        size -= 2
    f = font(size, 600)
    while mk.text_w(name, f) > max_w and len(name) > 4:
        name = name[:-2].rstrip() + "…"
    return name, f


def save(img, out):
    img.convert("RGB").save(out, quality=93)
    return out


def bar_chart(rows, title, subtitle, source_lines, art_path, out, cache_dir, bars=True,
              palette=DEFAULT_PALETTE, brand=""):
    """rows: [{rank, name, iso2, value (number), label (formatted)}], best first."""
    img = canvas()
    top = header(img, title, subtitle, right_limit=ART_LEFT - 20)
    bottom = H - 90 - 34 * len(source_lines)
    place_art(img, art_path, top)
    rh = (bottom - top) / max(1, len(rows))
    name_r = 390
    flag_x = name_r + 14
    bar_x0 = flag_x + FLAG_W + 16
    val_f = font(34, 800)
    widest = max((mk.text_w(r["label"], val_f) for r in rows), default=0)
    bar_max = RIGHT - widest - 16 - bar_x0
    vmax = max((r["value"] for r in rows), default=1) or 1
    d = ImageDraw.Draw(img)
    d.line((bar_x0 - 1, top - 10, bar_x0 - 1, bottom - 6), fill=(190, 196, 206), width=2)
    for i, r in enumerate(rows):
        y = top + i * rh
        mid = y + rh / 2
        text(img, (LEFT + 34, mid), str(r["rank"]), font(30, 600), SUB, anchor="rm")
        name, nf = _fit_name(r["name"], name_r - (LEFT + 50))
        text(img, (name_r, mid), name, nf, INK, anchor="rm")
        flag = _flag(r.get("iso2"), cache_dir)
        if flag:
            img.alpha_composite(flag, (flag_x, int(mid - FLAG_H / 2)))
        thick = min(56, rh * 0.66)
        share = max(0.0, r["value"]) / vmax if bars else 1.0
        x1 = bar_x0 + max(8, bar_max * share)
        colour = palette[1] if i == 0 else palette[0]
        d.rectangle((bar_x0, mid - thick / 2, x1, mid + thick / 2), fill=colour)
        text(img, (x1 + 12, mid), r["label"], val_f, INK, anchor="lm")
    footer(img, source_lines, brand)
    return save(img, out)


def bump_chart(columns, title, subtitle, source_lines, art_path, out, brand=""):
    """columns: [(year, [country names, best first])] -- usually 3 of them. The same country
    is joined by a band from column to column, so climbs and falls are easy to follow."""
    img = canvas()
    top = header(img, title, subtitle, right_limit=ART_LEFT - 20) + 10
    bottom = H - 100 - 34 * len(source_lines)
    place_art(img, art_path, top - 10)
    n_cols, n_rows = len(columns), max(len(c[1]) for c in columns)
    pill_w, gap = 286, (RIGHT - LEFT - 286 * n_cols) / max(1, n_cols - 1)
    xs = [LEFT + i * (pill_w + gap) for i in range(n_cols)]
    text_y = top
    for (year, _), x in zip(columns, xs):
        text(img, (x + pill_w / 2, text_y), str(year), font(40, 900), INK, anchor="ma")
    row0 = top + 70
    rh = (bottom - row0) / n_rows
    pill_h = min(56, rh * 0.78)
    order = []
    for _, names in columns:
        order += [n for n in names if n not in order]
    colour = {n: BAND_COLOURS[i % len(BAND_COLOURS)] for i, n in enumerate(order)}
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)

    def yc(r):
        return row0 + r * rh + rh / 2

    for c in range(n_cols - 1):
        a, b = columns[c][1], columns[c + 1][1]
        for name in a:
            if name in b:
                y1, y2 = yc(a.index(name)), yc(b.index(name))
                xa, xb = xs[c] + pill_w - 4, xs[c + 1] + 4
                h = pill_h / 2
                d.polygon([(xa, y1 - h), (xb, y2 - h), (xb, y2 + h), (xa, y1 + h)], fill=colour[name] + (150,))
    img.alpha_composite(layer)
    d = ImageDraw.Draw(img)
    for (year, names), x in zip(columns, xs):
        for r, name in enumerate(names):
            y = yc(r)
            d.rounded_rectangle((x, y - pill_h / 2, x + pill_w, y + pill_h / 2), 10, fill=colour[name])
            label, nf = _fit_name(name, pill_w - 66, size=30, min_size=20)
            text(img, (x + 34, y), f"{r + 1}", font(24, 800), (255, 255, 255), anchor="rm")
            text(img, (x + 46, y), label, nf, (255, 255, 255), anchor="lm")
    footer(img, source_lines, brand)
    return save(img, out)


def _nice_range(values):
    lo, hi = min(values), max(values)
    pad = (hi - lo) * 0.12 or abs(hi) * 0.1 or 1
    return (lo - pad if lo - pad > 0 or lo < 0 else 0), hi + pad


def line_chart(india, world, title, subtitle, start_label, end_label, source_lines, art_path, out,
               brand="Untold India"):
    """india/world: [(year, value)]; start_label/end_label: the formatted first and last values."""
    img = canvas()
    top = header(img, title, subtitle, right_limit=ART_LEFT - 20)
    place_art(img, art_path, top + 10)
    y0, y1 = india[0][0], india[-1][0]
    big, small = font(78, 900), font(30, 600)
    text(img, (LEFT + 30, top), str(y0), small, SUB)
    text(img, (LEFT + 30, top + 36), start_label, big, INK)
    arrow_x = LEFT + 60 + mk.text_w(start_label, big)
    text(img, (arrow_x, top + 36 + big.size / 2 + 4), "→", font(64, 800), SUB, anchor="lm")
    end_x = arrow_x + 90
    text(img, (end_x, top), str(y1), small, SUB)
    text(img, (end_x, top + 36), end_label, big, INDIA)
    plot = (LEFT + 60, top + 190, RIGHT - 20, H - 150 - 34 * len(source_lines))
    world = [(y, v) for y, v in world if y0 <= y <= y1]
    lo, hi = _nice_range([v for _, v in india] + [v for _, v in world])

    def xy(year, value):
        return (plot[0] + (plot[2] - plot[0]) * (year - y0) / max(1, y1 - y0),
                plot[3] - (plot[3] - plot[1]) * (value - lo) / (hi - lo))

    d = ImageDraw.Draw(img)
    tick = font(26, 500)
    for k in range(5):
        v = lo + (hi - lo) * k / 4
        _, yy = xy(y0, v)
        d.line((plot[0], yy, plot[2], yy), fill=GRID, width=2)
    for year in range(y0 - y0 % 5 + (5 if y0 % 5 else 0), y1 + 1, 5):
        x, _ = xy(year, lo)
        text(img, (x, plot[3] + 16), str(year), tick, SUB, anchor="ma")
    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ld = ImageDraw.Draw(layer)
    pts = [xy(y, v) for y, v in india]
    ld.polygon(pts + [(pts[-1][0], plot[3]), (pts[0][0], plot[3])], fill=INDIA + (40,))
    img.alpha_composite(layer)
    d = ImageDraw.Draw(img)
    if len(world) >= 2:
        wpts = [xy(y, v) for y, v in world]
        d.line(wpts, fill=WORLD_C, width=6, joint="curve")
        text(img, (wpts[-1][0], wpts[-1][1] - 14), "World", font(28, 700), WORLD_C, anchor="rb")
    d.line(pts, fill=INDIA, width=10, joint="curve")
    hx, hy = pts[-1]
    d.ellipse((hx - 13, hy - 13, hx + 13, hy + 13), fill=(255, 255, 255), outline=INDIA, width=6)
    text(img, (pts[0][0] + 4, pts[0][1] - 16), "India", font(30, 800), INDIA, anchor="lb")
    footer(img, source_lines, brand)
    return save(img, out)
