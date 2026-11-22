#!/usr/bin/env python3
"""
Shared look for the daily chart image posts (1080x1350): colour themes, title styles, text,
flags, the AI illustration and the footer. The chart formats (chart_formats_rank.py,
chart_formats_time.py) draw with these, so any format can wear any theme and title style --
together they make the hundreds of patterns chart_patterns.py rotates through.
"""
import os

import requests
from PIL import Image, ImageDraw, ImageFilter

import motion_kit as mk

W, H = 1080, 1350
LEFT, RIGHT = 56, W - 50
ART_LEFT = W - 270          # the illustration lives top-right, beside the title
FLAG_W, FLAG_H = 60, 40
FLAG_URL = "https://flagcdn.com/w160/{iso2}.png"

# bg: background (one colour, or two for a vertical gradient); ink/sub: text; grid/track: lines
# and empty bars; panel: cards; series: the colours a format cycles through; hi: the leader.
THEMES = {
    "paper": {"bg": [(245, 247, 250)], "ink": (18, 32, 56), "sub": (96, 108, 128), "grid": (226, 230, 237),
              "track": (233, 237, 243), "panel": (255, 255, 255), "hi": (240, 132, 30),
              "series": [(24, 140, 120), (60, 150, 220), (245, 140, 70), (170, 120, 225), (235, 95, 105),
                         (103, 170, 60), (230, 180, 40), (80, 120, 190), (200, 110, 170), (40, 170, 150)]},
    "night": {"bg": [(14, 22, 40), (24, 36, 64)], "ink": (240, 244, 250), "sub": (160, 172, 198),
              "grid": (44, 58, 88), "track": (36, 50, 80), "panel": (30, 44, 74), "hi": (255, 196, 70),
              "series": [(80, 200, 220), (255, 140, 90), (150, 120, 255), (90, 220, 140), (255, 100, 140),
                         (250, 210, 80), (100, 160, 255), (220, 130, 230), (120, 230, 200), (255, 170, 60)]},
    "cream": {"bg": [(250, 244, 232)], "ink": (52, 38, 28), "sub": (130, 110, 92), "grid": (232, 220, 200),
              "track": (238, 228, 210), "panel": (255, 251, 243), "hi": (200, 70, 50),
              "series": [(178, 92, 60), (70, 110, 90), (210, 150, 60), (110, 90, 140), (60, 120, 150),
                         (190, 120, 110), (130, 150, 70), (90, 80, 70), (200, 100, 90), (80, 140, 130)]},
    "mint": {"bg": [(232, 246, 240)], "ink": (16, 52, 44), "sub": (80, 118, 108), "grid": (204, 230, 220),
             "track": (214, 236, 228), "panel": (248, 255, 252), "hi": (230, 90, 70),
             "series": [(20, 140, 110), (40, 110, 160), (240, 160, 50), (130, 90, 170), (220, 90, 100),
                        (90, 170, 80), (40, 170, 190), (180, 120, 60), (110, 130, 200), (160, 190, 60)]},
    "sky": {"bg": [(236, 244, 255), (250, 252, 255)], "ink": (16, 36, 80), "sub": (84, 104, 148),
            "grid": (212, 224, 245), "track": (222, 232, 250), "panel": (255, 255, 255), "hi": (240, 90, 60),
            "series": [(40, 110, 220), (250, 150, 40), (40, 170, 140), (160, 100, 220), (230, 80, 120),
                       (80, 180, 230), (130, 170, 60), (240, 190, 40), (100, 120, 200), (200, 120, 80)]},
    "charcoal": {"bg": [(30, 32, 36)], "ink": (246, 246, 240), "sub": (170, 170, 162), "grid": (58, 60, 66),
                 "track": (50, 52, 58), "panel": (44, 46, 52), "hi": (255, 214, 0),
                 "series": [(255, 214, 0), (0, 200, 180), (255, 120, 80), (150, 140, 255), (120, 220, 90),
                            (255, 90, 150), (90, 180, 255), (240, 160, 40), (200, 200, 200), (180, 120, 220)]},
    "sunset": {"bg": [(255, 240, 228), (255, 226, 226)], "ink": (70, 24, 40), "sub": (140, 86, 96),
               "grid": (245, 212, 206), "track": (250, 222, 214), "panel": (255, 250, 246), "hi": (220, 60, 80),
               "series": [(230, 100, 80), (250, 160, 60), (190, 70, 120), (120, 90, 170), (60, 140, 160),
                          (240, 120, 140), (170, 120, 60), (100, 160, 110), (210, 90, 160), (90, 110, 180)]},
    "slate": {"bg": [(226, 232, 240)], "ink": (22, 30, 46), "sub": (90, 100, 118), "grid": (204, 212, 224),
              "track": (212, 220, 232), "panel": (244, 247, 251), "hi": (16, 160, 120),
              "series": [(50, 80, 140), (16, 160, 120), (230, 120, 50), (140, 80, 160), (200, 70, 80),
                         (60, 150, 200), (160, 160, 60), (110, 110, 130), (210, 150, 60), (90, 170, 150)]},
}
HEADERS = ("bar", "underline", "badge")


def theme(name):
    return dict(THEMES[name], name=name, dark=sum(THEMES[name]["bg"][0]) < 300)


def font(size, weight=700):
    return mk.font(size, weight)


def text(img, xy, s, f, fill, anchor="la"):
    ImageDraw.Draw(img).text(xy, s, font=f, fill=fill, anchor=anchor)


def text_w(s, f):
    return mk.text_w(s, f)


def wrap(s, f, width):
    lines, line = [], ""
    for word in s.split():
        trial = f"{line} {word}".strip()
        if mk.text_w(trial, f) <= width or not line:
            line = trial
        else:
            lines.append(line)
            line = word
    return lines + ([line] if line else [])


def canvas(t, size=(W, H)):
    w, h = size
    if len(t["bg"]) == 1:
        return Image.new("RGBA", (w, h), t["bg"][0] + (255,))
    (r1, g1, b1), (r2, g2, b2) = t["bg"]
    img = Image.new("RGBA", (w, h))
    d = ImageDraw.Draw(img)
    for y in range(h):
        k = y / (h - 1)
        d.line((0, y, w, y), fill=(int(r1 + (r2 - r1) * k), int(g1 + (g2 - g1) * k), int(b1 + (b2 - b1) * k), 255))
    return img


def on(colour):
    """Readable text colour on top of `colour`."""
    r, g, b = colour[:3]
    return (20, 24, 32) if 0.299 * r + 0.587 * g + 0.114 * b > 165 else (255, 255, 255)


def illustration(path, box, opacity=0.95):
    """The AI picture with its white background made see-through, fitted into box."""
    if not (path and os.path.exists(path)):
        return None
    pic = Image.open(path).convert("RGB")
    bw, bh = box[2] - box[0], box[3] - box[1]
    if bw < 20 or bh < 20:
        return None
    scale = min(bw / pic.width, bh / pic.height)
    pic = pic.resize((max(1, round(pic.width * scale)), max(1, round(pic.height * scale))), Image.LANCZOS)
    alpha = pic.convert("L").point(lambda v: 0 if v > 238 else (255 if v < 200 else int(255 * (238 - v) / 38)))
    alpha = alpha.filter(ImageFilter.GaussianBlur(1)).point(lambda a: int(a * opacity))
    pic = pic.convert("RGBA")
    pic.putalpha(alpha)
    return pic, (box[0] + (bw - pic.width) // 2, box[1] + (bh - pic.height) // 2)


def place_art(img, art_path, bottom, box=None):
    art = illustration(art_path, box or (ART_LEFT, 24, W - 36, max(150, bottom - 16)))
    if art:
        img.alpha_composite(art[0], art[1])


def header(img, t, style, title, subtitle, kicker="", right_limit=ART_LEFT - 20):
    """The title block in one of three styles. Returns the y below it."""
    width = right_limit - LEFT - (30 if style == "bar" else 0)
    x = LEFT + (30 if style == "bar" else 0)
    y = 48
    if style == "badge" and kicker:
        kf = font(28, 800)
        kw = text_w(kicker, kf) + 36
        ImageDraw.Draw(img).rounded_rectangle((x, y, x + kw, y + 48), 24, fill=t["hi"])
        text(img, (x + kw / 2, y + 24), kicker, kf, on(t["hi"]), anchor="mm")
        y += 66
    f = mk.fit_font(title, 70, 44, width, 900)
    for line in wrap(title, f, width)[:2]:
        text(img, (x, y), line, f, t["ink"])
        y += int(f.size * 1.12)
    sf = font(31, 500)
    for line in wrap(subtitle, sf, width)[:2]:
        text(img, (x, y + 8), line, sf, t["sub"])
        y += 42
    d = ImageDraw.Draw(img)
    if style == "bar":
        d.rectangle((LEFT, 54, LEFT + 12, y + 2), fill=t["ink"])
    elif style == "underline":
        d.rectangle((LEFT, y + 22, LEFT + 140, y + 30), fill=t["hi"])
        y += 20
    return y + 40


def footer(img, t, lines, brand=""):
    f = font(26, 500)
    y = H - 44 - 34 * len(lines)
    ImageDraw.Draw(img).line((LEFT, y - 22, RIGHT, y - 22), fill=t["grid"], width=2)
    for line in lines:
        text(img, (LEFT, y), line, f, t["sub"])
        y += 34
    if brand:
        text(img, (RIGHT, H - 44 - 34), brand, font(36, 900), t["ink"], anchor="ra")


def footer_top(source_lines):
    """The y where the footer starts (the plot must stay above it)."""
    return H - 70 - 34 * len(source_lines)


def flag(iso2, cache_dir, w=FLAG_W, h=FLAG_H, round_=False):
    """A flag from flagcdn (free), cached; rectangular with a hairline, or round. None if missing."""
    if not iso2 or not cache_dir:
        return None
    path = os.path.join(cache_dir, f"flag_{iso2.lower()}.png")
    try:
        if not os.path.exists(path):
            resp = requests.get(FLAG_URL.format(iso2=iso2.lower()), timeout=20)
            resp.raise_for_status()
            with open(path, "wb") as fh:
                fh.write(resp.content)
        img = Image.open(path).convert("RGBA")
    except (requests.RequestException, OSError):
        return None
    if round_:
        side = min(img.width, img.height)
        img = img.crop(((img.width - side) // 2, (img.height - side) // 2,
                        (img.width + side) // 2, (img.height + side) // 2)).resize((w, w), Image.LANCZOS)
        mask = Image.new("L", (w * 4, w * 4), 0)
        ImageDraw.Draw(mask).ellipse((0, 0, w * 4 - 1, w * 4 - 1), fill=255)
        img.putalpha(mask.resize((w, w), Image.LANCZOS))
        return img
    img = img.resize((w, h), Image.LANCZOS)
    ImageDraw.Draw(img).rectangle((0, 0, w - 1, h - 1), outline=(200, 205, 215), width=1)
    return img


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


def fit_name(name, max_w, size=32, min_size=22, weight=600):
    name = SHORT_NAMES.get(name, name)
    while size > min_size and text_w(name, font(size, weight)) > max_w:
        size -= 2
    f = font(size, weight)
    while text_w(name, f) > max_w and len(name) > 4:
        name = name[:-2].rstrip() + "…"
    return name, f


def save(img, out):
    img.convert("RGB").save(out, quality=93)
    return out


class Post:
    """Everything every format needs besides its data."""

    def __init__(self, title, subtitle, source, out, theme_name="paper", header_style="bar",
                 art=None, brand="", kicker="", cache_dir=None):
        self.title, self.subtitle, self.source, self.out = title, subtitle, source, out
        self.t, self.header_style, self.art, self.brand = theme(theme_name), header_style, art, brand
        self.kicker, self.cache_dir = kicker, cache_dir

    def start(self):
        """A fresh canvas with the title block and illustration; returns (img, y below the title)."""
        img = canvas(self.t)
        top = header(img, self.t, self.header_style, self.title, self.subtitle, self.kicker)
        place_art(img, self.art, top)
        return img, top

    def finish(self, img):
        footer(img, self.t, self.source, self.brand)
        return save(img, self.out)
