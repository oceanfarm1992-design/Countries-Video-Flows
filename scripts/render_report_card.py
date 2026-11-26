#!/usr/bin/env python3
"""
Motion graphics for the Country Report Card Short (scripts/report_card.py writes the script).

One clip per narration beat, timed like the rankings Short:
  intro   the report card slides in: flag, name, every subject with an empty "?" grade
  subject that row lights up, its figure and world position fill the lower panel, and the
          grade is stamped in as the voice says it (India: the old grade, an arrow, the new one)
  outro   the overall grade (world) or "climbing in N subjects" (India) is stamped across the card

Layout keeps clear of the burned-in captions (y ~1040-1420) and the end call-to-action
(bottom, last 4 s): the card sits above the captions, the detail panel below them.
Also writes build/sfx.wav (whoosh per subject, pop per grade, impact on the final stamp).

Output: build/footage_clip{i}.mp4, build/footage.json, build/sfx.wav

Usage:
    python scripts/render_report_card.py --video-config config/report_card_video.json
"""
import argparse
import json
import os

from PIL import Image, ImageDraw

import motion_kit as mk
from pipeline_common import segment_durations
from render_geography_map import resolve_duration
from render_rankings_graphics import _fetch_flag_resilient

W, H = 1080, 1920
CARD = (50, 96, 1030, 1024)
DETAIL = (50, 1450, 1030, 1830)
ROWS_TOP, ROWS_BOTTOM = 290, 1000
TAIL_PAD = 0.5
STAMP_BEFORE_END = 1.1    # the grade is the last thing said in a subject's sentence
GRADE_COLOURS = {"A": (72, 196, 140), "B": (90, 170, 230), "C": (240, 190, 60), "D": (240, 140, 60),
                 "F": (230, 90, 80)}
PENDING = (60, 70, 96)


def _background():
    """Night-blue gradient with faint notebook rules."""
    img = Image.new("RGBA", (W, H))
    d = ImageDraw.Draw(img)
    for y in range(H):
        k = y / H
        d.line((0, y, W, y), fill=(int(10 + 10 * k), int(16 + 14 * k), int(32 + 26 * k), 255))
    for y in range(64, H, 64):
        d.line((0, y, W, y), fill=(255, 255, 255, 7))
    d.line((130, 0, 130, H), fill=(230, 90, 80, 22), width=2)
    return img


def _flag(path, width):
    if not path or not os.path.exists(path):
        return Image.new("RGBA", (width, int(width * 0.66)), (40, 46, 66, 255))
    f = Image.open(path).convert("RGBA")
    return f.resize((width, max(1, int(width * f.height / f.width))), Image.LANCZOS)


def _badge(frame, centre, radius, grade, alpha=1.0, scale=1.0):
    """A grade disc: coloured with the letter, or a dim '?' while ungraded."""
    r = radius * scale
    cx, cy = centre
    colour = GRADE_COLOURS.get(grade, PENDING)
    layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
    ImageDraw.Draw(layer).ellipse((cx - r, cy - r, cx + r, cy + r), fill=colour + (int(255 * alpha),))
    frame.alpha_composite(layer)
    mk.draw_text(frame, (cx, cy + 2), grade or "?", mk.font(int(r * 1.25), 900),
                 ((14, 20, 38) if grade else mk.TEXT_DIM) + (int(255 * alpha),), anchor="mm", shadow=0)


def _stamp_scale(t, at):
    """1.9x -> 1.0x over 0.28 s from `at`, with a slight overshoot; 0 before."""
    if t < at:
        return 0.0
    k = mk.clamp((t - at) / 0.28)
    return 1.0 + 0.9 * (1 - mk.ease_back(k, 2.2))


class Card:
    """Draws the report card (header + subject rows) at a given state."""

    def __init__(self, p):
        self.p = p
        n = len(p["rows"])
        self.row_h = min(96, (ROWS_BOTTOM - ROWS_TOP) / n)
        self.flag = _flag(p["flag"], 150)
        self.india = p["edition"] == "india"
        self.box = (CARD[0], CARD[1], CARD[2], int(ROWS_TOP + n * self.row_h + 24))

    def row_y(self, i):
        return ROWS_TOP + i * self.row_h

    def header(self, frame, dy=0):
        frame.alpha_composite(self.flag, (90, 132 + dy))
        mk.draw_text(frame, (272, 146 + dy), "REPORT CARD" if not self.india else "REPORT CARD · THEN vs NOW",
                     mk.font(32, 800), mk.ACCENT + (255,), shadow=0)
        f = mk.fit_font(self.p["country"], 74, 40, 520 if not self.india else 700, 900)
        mk.draw_text(frame, (272, 222 + dy), self.p["country"], f, mk.TEXT + (255,), anchor="lm", shadow=0.4)

    def row(self, frame, i, state, t=0.0, stamp_at=None, dy=0, alpha=1.0):
        """state: 'pending' (no grade yet), 'current' (lit, grade stamps in), 'done'."""
        r = self.p["rows"][i]
        y = self.row_y(i) + dy
        mid = y + self.row_h / 2
        layer = Image.new("RGBA", frame.size, (0, 0, 0, 0))
        d = ImageDraw.Draw(layer)
        if state == "current":
            d.rounded_rectangle((70, y + 4, 1010, y + self.row_h - 4), 18, fill=(255, 255, 255, 22),
                                outline=mk.ACCENT + (220,), width=3)
        elif i:
            d.line((100, y, 980, y), fill=(255, 255, 255, 30), width=2)
        frame.alpha_composite(layer)
        a = int(255 * alpha)
        mk.draw_text(frame, (100, mid - 14), r["subject"], mk.font(40, 800), mk.TEXT + (a,), anchor="lm", shadow=0)
        mk.draw_text(frame, (100, mid + 24), r["label"], mk.font(24, 500), mk.TEXT_DIM + (a,), anchor="lm",
                     shadow=0)
        shown = state != "pending"
        if self.india:
            if shown:
                vf = mk.fit_font(f"{r['then_text']} → {r['value_text']}", 34, 22, 330, 700)
                mk.draw_text(frame, (760, mid), f"{r['then_text']} → {r['value_text']}", vf, mk.TEXT + (a,),
                             anchor="rm", shadow=0)
            then_s = 1.0 if state == "done" else _stamp_scale(t, stamp_at - 0.5) if state == "current" else 0.0
            now_s = 1.0 if state == "done" else _stamp_scale(t, stamp_at) if state == "current" else 0.0
            _badge(frame, (830, mid), 27, r["then"]["grade"] if then_s else None, alpha, then_s or 1.0)
            mk.draw_text(frame, (877, mid), "→", mk.font(34, 800), mk.TEXT_DIM + (a,), anchor="mm", shadow=0)
            _badge(frame, (935, mid), 34, r["now"]["grade"] if now_s else None, alpha, now_s or 1.0)
        else:
            if shown:
                vf = mk.fit_font(r["value_text"], 38, 24, 320, 700)
                mk.draw_text(frame, (840, mid), r["value_text"], vf, mk.TEXT + (a,), anchor="rm", shadow=0)
            s = 1.0 if state == "done" else _stamp_scale(t, stamp_at) if state == "current" else 0.0
            _badge(frame, (930, mid), 36, r["now"]["grade"] if s else None, alpha, s or 1.0)

    def draw(self, frame, current=None, t=0.0, stamp_at=None, dy=0):
        mk.shadowed_panel(frame, (self.box[0], self.box[1] + dy, self.box[2], self.box[3] + dy))
        self.header(frame, dy)
        for i in range(len(self.p["rows"])):
            if current == "all":
                state = "done"
            else:
                state = "done" if current is not None and i < current else "current" if i == current else "pending"
            self.row(frame, i, state, t, stamp_at, dy)


def _detail(frame, t, r, p, stamp_at):
    """Lower panel: big grade, the figure, the world position."""
    k = mk.ease_out(mk.phase(t, 0.1, 0.45))
    if k <= 0:
        return
    dy = int(120 * (1 - k))
    box = (DETAIL[0], DETAIL[1] + dy, DETAIL[2], DETAIL[3] + dy)
    mk.shadowed_panel(frame, box)
    a = int(255 * k)
    india = p["edition"] == "india"
    n = r["now"]
    x = 400
    mk.draw_text(frame, (x, box[1] + 70), r["subject"].upper(), mk.font(40, 900), mk.ACCENT + (a,), anchor="lm",
                 shadow=0)
    value = f"{r['then_text']} → {r['value_text']}" if india else r["value_text"]
    mk.draw_text(frame, (x, box[1] + 150), value, mk.fit_font(value, 70, 34, box[2] - x - 40, 800),
                 mk.TEXT + (a,), anchor="lm", shadow=0)
    if india:
        th = r["then"]
        line = f"{_ord(th['rank'])} → {_ord(n['rank'])} in the world"
        sub = f"{r['label']} · {th['year']} vs {n['year']}"
    else:
        line = f"{_ord(n['rank'])} of {n['total']} countries"
        sub = f"{r['label']} · World Bank, {n['year']}"
    mk.draw_text(frame, (x, box[1] + 225), line, mk.fit_font(line, 40, 26, box[2] - x - 40, 700),
                 mk.TEXT + (a,), anchor="lm", shadow=0)
    mk.draw_text(frame, (x, box[1] + 290), sub, mk.fit_font(sub, 28, 18, box[2] - x - 40, 500),
                 mk.TEXT_DIM + (a,), anchor="lm", shadow=0)
    s = _stamp_scale(t, stamp_at)
    _badge(frame, (220, box[1] + 190), 130, n["grade"] if s else None, k, s or 1.0)
    if india and s:
        _badge(frame, (110, box[1] + 70), 44, r["then"]["grade"], k, 1.0)


def _ord(n):
    suffix = "th" if 10 <= n % 100 <= 20 else {1: "st", 2: "nd", 3: "rd"}.get(n % 10, "th")
    return f"{n}{suffix}"


def _final_stamp(frame, t, p, at):
    s = _stamp_scale(t, at)
    if not s:
        return
    india = p["edition"] == "india"
    text = f"CLIMBING IN {len(p['rows'])} SUBJECTS" if india else f"OVERALL: {p['overall']}"
    colour = (72, 196, 140) if india else GRADE_COLOURS[p["overall"]]
    f = mk.font(88 if not india else 64, 900)
    tw = mk.text_w(text, f) + 90
    layer = Image.new("RGBA", (tw, 170), (0, 0, 0, 0))
    d = ImageDraw.Draw(layer)
    d.rounded_rectangle((6, 6, tw - 6, 164), 26, outline=colour + (255,), width=10, fill=(10, 16, 32, 215))
    d.text((tw / 2, 88), text, font=f, fill=colour + (255,), anchor="mm")
    layer = layer.rotate(8, resample=Image.BICUBIC, expand=True)
    layer = layer.resize((int(layer.width * s), int(layer.height * s)), Image.BILINEAR)
    box = Card(p).box
    mid = (box[1] + box[3]) / 2 + 40
    frame.alpha_composite(layer, (int(W / 2 - layer.width / 2), int(mid - layer.height / 2)))


_BG = []


def make_scene(kind, p):
    if not _BG:
        _BG.append(_background())
    bg = _BG[0]
    card = Card(p)
    cache = {}

    if kind == "intro":
        def scene(t):
            frame = bg.copy()
            k = mk.ease_out(mk.phase(t, 0.0, 0.6))
            card_dy = int(-900 * (1 - k))
            mk.shadowed_panel(frame, (card.box[0], card.box[1] + card_dy, card.box[2], card.box[3] + card_dy))
            card.header(frame, card_dy)
            for i in range(len(p["rows"])):
                a = mk.ease_out(mk.phase(t, 0.6 + 0.12 * i, 0.35))
                if a > 0:
                    card.row(frame, i, "pending", dy=card_dy + int(30 * (1 - a)), alpha=a)
            b = mk.ease_out(mk.phase(t, 1.2, 0.5))
            if b > 0:
                box = (DETAIL[0], DETAIL[1] + int(100 * (1 - b)), DETAIL[2], DETAIL[3] + int(100 * (1 - b)))
                mk.shadowed_panel(frame, box)
                mk.draw_text(frame, (W / 2, box[1] + 120), p["intro_line"], mk.fit_font(p["intro_line"], 46, 28, 860),
                             mk.TEXT + (int(255 * b),), anchor="mm", shadow=0)
                mk.draw_text(frame, (W / 2, box[1] + 230), "Top fifth of the world = A  ·  bottom fifth = F",
                             mk.font(32, 600), mk.TEXT_DIM + (int(255 * b),), anchor="mm", shadow=0)
            return frame
        return scene

    if kind == "row":
        i, stamp_at = p["index"], p["stamp_at"]
        r = p["rows"][i]

        def scene(t):
            if "done" in cache and t > stamp_at + 0.4:
                return cache["done"].copy()
            frame = bg.copy()
            card.draw(frame, current=i, t=t, stamp_at=stamp_at)
            _detail(frame, t, r, p, stamp_at)
            if t > stamp_at + 0.4:
                cache["done"] = frame.copy()
            return frame
        return scene

    def scene(t):   # outro
        if "done" in cache and t > p["stamp_at"] + 0.4:
            return cache["done"].copy()
        frame = bg.copy()
        card.draw(frame, current="all")
        _final_stamp(frame, t, p, p["stamp_at"])
        if t > p["stamp_at"] + 0.4:
            cache["done"] = frame.copy()
        return frame
    return scene


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", default="build/script.json")
    ap.add_argument("--video-config", default="config/report_card_video.json")
    ap.add_argument("--out", default="build")
    ap.add_argument("--audio", default="build/voice.wav")
    ap.add_argument("--processes", type=int, default=None)
    args = ap.parse_args()

    with open(args.script, encoding="utf-8") as fh:
        script = json.load(fh)
    with open(args.video_config, encoding="utf-8") as fh:
        video_cfg = json.load(fh)["video"]
    rc, segments = script["report_card"], script["segments"]
    duration, src = resolve_duration(script, video_cfg, args.audio)
    durs = segment_durations(script, duration)
    print(f"[render_report_card] {len(segments)} beats, {duration:.1f}s (from {src})")
    os.makedirs(args.out, exist_ok=True)

    flag_path = os.path.join(args.out, f"_rc_flag_{rc['iso2'].lower()}.png")
    flag_ok = _fetch_flag_resilient(rc["iso2"], flag_path)
    fields = max(r["now"]["total"] for r in rc["rows"])
    base = {"edition": rc["edition"], "country": rc["country"], "rows": rc["rows"], "overall": rc["overall"],
            "flag": flag_path if flag_ok else None,
            "intro_line": f"Graded against up to {fields} countries" if rc["edition"] == "world"
            else "Then vs now, against every country with data"}
    by_stat = {r["stat"]: k for k, r in enumerate(rc["rows"])}

    jobs, clips, events, start = [], [], [(0.3, mk.sfx_whoosh())], 0.0
    for i, (seg, dur) in enumerate(zip(segments, durs)):
        visual = seg.get("visual", "")
        payload = dict(base)
        if visual in by_stat:
            kind = "row"
            payload.update(index=by_stat[visual], stamp_at=max(0.8, dur - STAMP_BEFORE_END))
            events.append((start + 0.05, mk.sfx_whoosh(0.6)))
            events.append((start + payload["stamp_at"], mk.sfx_pop()))
        elif i == 0:
            kind = "intro"
        else:
            kind = "outro"
            payload["stamp_at"] = min(2.2, max(0.6, dur * 0.35))
            events.append((start + payload["stamp_at"] - 1.4, mk.sfx_riser(1.4)))
            events.append((start + payload["stamp_at"], mk.sfx_impact()))
        out = os.path.join(args.out, f"footage_clip{i}.mp4")
        jobs.append((out, dur + TAIL_PAD, (kind, payload)))
        clips.append({"source": "report_card_motion", "query": visual, "source_url": "",
                      "attribution": "Rendered motion graphics (data: World Bank)", "resolution": f"{W}x{H}",
                      "license": "Generated content -- original render", "type": "video",
                      "path": os.path.basename(out)})
        start += dur

    mk.render_clips(jobs, (W, H), make_scene, args.processes)
    mk.write_sfx_track(os.path.join(args.out, "sfx.wav"), duration, events)
    if os.path.exists(flag_path):
        os.remove(flag_path)
    with open(os.path.join(args.out, "footage.json"), "w", encoding="utf-8") as fh:
        json.dump({"clip_count": len(clips), "clips": clips, "source": "report_card_motion",
                   "identifier": f"{rc['edition']}_{rc['iso2']}"}, fh, indent=2)
    print(f"[render_report_card] wrote {len(clips)} clips + sfx.wav")


if __name__ == "__main__":
    main()
