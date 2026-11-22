#!/usr/bin/env python3
"""
Draw the daily chart image posts (1080x1350, the 4:5 feed size) over an AI background.

Everything that carries information -- bars, lines, numbers, names, years, the source -- is
drawn here from the real data, never by the image model (see replicate_image.py).

  bar_chart(...)   world channel: the top 10 countries for one statistic, flags and values
  line_chart(...)  India page: India's line year by year against the world average
"""
import os

import requests
from PIL import Image, ImageDraw, ImageFilter

import motion_kit as mk

W, H = 1080, 1350
MARGIN = 60
ACCENT = mk.ACCENT
INDIA = (255, 153, 51)
WORLD_C = (170, 180, 205)
BAR = (255, 196, 70)
FLAG_W, FLAG_H = 60, 40
FLAG_URL = "https://flagcdn.com/w160/{iso2}.png"


def background(path):
    """The AI picture cropped to 4:5 and dimmed (darker at the top and bottom where the text
    sits), or a plain navy gradient when there is no picture."""
    if path and os.path.exists(path):
        img = Image.open(path).convert("RGB")
        scale = max(W / img.width, H / img.height)
        img = img.resize((round(img.width * scale), round(img.height * scale)), Image.LANCZOS)
        left, top = (img.width - W) // 2, (img.height - H) // 2
        img = img.crop((left, top, left + W, top + H)).filter(ImageFilter.GaussianBlur(1.2))
    else:
        img = Image.new("RGB", (W, H), (16, 24, 40))
    base = img.convert("RGBA")
    shade = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(shade)
    for y in range(H):
        edge = max(0.0, 1 - min(y, H - y) / 420)          # 0 in the middle, 1 at the edges
        d.line((0, y, W, y), fill=(8, 12, 22, int(150 + 80 * edge)))
    base.alpha_composite(shade)
    return base


def _flag(iso2, cache_dir):
    """Small flag from flagcdn (free), cached; None if it cannot be fetched."""
    if not iso2:
        return None
    path = os.path.join(cache_dir, f"flag_{iso2.lower()}.png")
    try:
        if not os.path.exists(path):
            resp = requests.get(FLAG_URL.format(iso2=iso2.lower()), timeout=20)
            resp.raise_for_status()
            with open(path, "wb") as fh:
                fh.write(resp.content)
        flag = Image.open(path).convert("RGBA")
        return flag.resize((FLAG_W, round(FLAG_W * flag.height / flag.width)), Image.LANCZOS)
    except (requests.RequestException, OSError):
        return None


def _wrap(text, f, width):
    lines, line = [], ""
    for word in text.split():
        trial = f"{line} {word}".strip()
        if mk.text_w(trial, f) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + ([line] if line else [])


def _header(img, kicker, title, y=70):
    mk.draw_text(img, (MARGIN, y), kicker, mk.font(40, 800), ACCENT + (255,))
    f = mk.fit_font(title, 76, 50, W - 2 * MARGIN, 900)
    lines = _wrap(title, f, W - 2 * MARGIN)[:2]
    for i, line in enumerate(lines):
        mk.draw_text(img, (MARGIN, y + 58 + i * (f.size + 8)), line, f, mk.TEXT + (255,))
    return y + 58 + len(lines) * (f.size + 8)


def _footer(img, lines):
    f = mk.font(26, 500)
    y = H - 40 - 34 * len(lines)
    for line in lines:
        mk.draw_text(img, (MARGIN, y), line, f, mk.TEXT_DIM + (255,), shadow=0.5)
        y += 34


def bar_chart(rows, title, kicker, source_lines, bg_path, out, cache_dir, bars=True):
    """rows: [{rank, name, iso2, value (number), label (formatted)}], best first."""
    img = background(bg_path)
    top = _header(img, kicker, title) + 40
    bottom = H - 70 - 34 * len(source_lines)
    row_h = (bottom - top) / max(1, len(rows))
    vmax = max((r["value"] for r in rows), default=1) or 1
    bar_layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))   # see-through tracks need their own layer
    d = ImageDraw.Draw(bar_layer)
    name_f, rank_f, val_f = mk.font(36, 700), mk.font(34, 900), mk.font(36, 800)
    x_name = MARGIN + 60 + FLAG_W + 18
    bar_x1 = W - MARGIN
    for i, r in enumerate(rows):
        y = top + i * row_h
        mk.draw_text(img, (MARGIN, y + 4), f"{r['rank']}", rank_f, ACCENT + (255,))
        flag = _flag(r.get("iso2"), cache_dir)
        if flag:
            img.alpha_composite(flag, (MARGIN + 60, int(y + 6)))
        mk.draw_text(img, (bar_x1, y + 4), r["label"], val_f, mk.TEXT + (255,), anchor="ra")
        name_room = bar_x1 - x_name - mk.text_w(r["label"], val_f) - 24
        name = r["name"]
        while mk.text_w(name, name_f) > name_room and len(name) > 4:
            name = name[:-2].rstrip() + "…"
        mk.draw_text(img, (x_name, y + 4), name, name_f, mk.TEXT + (255,))
        if bars:
            by = int(y + 52)
            d.rounded_rectangle((x_name, by, bar_x1, by + 14), 7, fill=(255, 255, 255, 40))
            width = max(14, (bar_x1 - x_name) * max(0.0, r["value"]) / vmax)
            d.rounded_rectangle((x_name, by, x_name + width, by + 14), 7, fill=BAR + (255,))
    img.alpha_composite(bar_layer)
    _footer(img, source_lines)
    img.convert("RGB").save(out, quality=92)
    return out


def _nice_range(values):
    lo, hi = min(values), max(values)
    pad = (hi - lo) * 0.12 or abs(hi) * 0.1 or 1
    return (lo - pad if lo - pad > 0 or lo < 0 else 0), hi + pad


def line_chart(india, world, title, kicker, start_label, end_label, source_lines, bg_path, out):
    """india/world: [(year, value)]; start_label/end_label: the formatted first and last values."""
    img = background(bg_path)
    top = _header(img, kicker, title) + 30
    y0, y1 = india[0][0], india[-1][0]
    # the two numbers that matter, big
    big, small = mk.font(84, 900), mk.font(32, 700)
    mk.draw_text(img, (MARGIN, top), str(y0), small, mk.TEXT_DIM + (255,))
    mk.draw_text(img, (MARGIN, top + 40), start_label, big, mk.TEXT + (255,))
    mk.draw_text(img, (W - MARGIN, top), str(y1), small, mk.TEXT_DIM + (255,), anchor="ra")
    mk.draw_text(img, (W - MARGIN, top + 40), end_label, big, INDIA + (255,), anchor="ra")
    plot = (MARGIN + 10, top + 190, W - MARGIN - 10, H - 120 - 34 * len(source_lines))
    panel = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    ImageDraw.Draw(panel).rounded_rectangle((plot[0] - 20, plot[1] - 30, plot[2] + 20, plot[3] + 60), 28,
                                            fill=(10, 16, 30, 150))
    img.alpha_composite(panel)
    world = [(y, v) for y, v in world if y0 <= y <= y1]
    lo, hi = _nice_range([v for _, v in india] + [v for _, v in world])

    def xy(year, value):
        return (plot[0] + (plot[2] - plot[0]) * (year - y0) / max(1, y1 - y0),
                plot[3] - (plot[3] - plot[1]) * (value - lo) / (hi - lo))

    layer = Image.new("RGBA", (W, H), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    tick = mk.font(26, 600)
    for year in range(y0 - y0 % 5 + (5 if y0 % 5 else 0), y1 + 1, 5):
        x, _ = xy(year, lo)
        d.line((x, plot[1], x, plot[3]), fill=(255, 255, 255, 28), width=2)
        d.text((x, plot[3] + 18), str(year), font=tick, fill=mk.TEXT_DIM + (255,), anchor="ma")
    if len(world) >= 2:
        pts = [xy(y, v) for y, v in world]
        for a, b in zip(pts, pts[1:]):
            d.line((a, b), fill=WORLD_C + (230,), width=5)
        d.text((pts[-1][0] - 8, pts[-1][1] - 14), "World", font=tick, fill=WORLD_C + (255,), anchor="rb")
    pts = [xy(y, v) for y, v in india]
    d.polygon(pts + [(pts[-1][0], plot[3]), (pts[0][0], plot[3])], fill=INDIA + (50,))
    d.line(pts, fill=INDIA + (255,), width=10, joint="curve")
    hx, hy = pts[-1]
    d.ellipse((hx - 14, hy - 14, hx + 14, hy + 14), fill=(255, 255, 255, 255), outline=INDIA + (255,), width=6)
    d.text((pts[0][0] + 6, pts[0][1] - 18), "India", font=mk.font(30, 800), fill=INDIA + (255,), anchor="lb")
    img.alpha_composite(layer)
    _footer(img, source_lines)
    img.convert("RGB").save(out, quality=92)
    return out
