#!/usr/bin/env python3
"""
Background pictures from Replicate's cheapest image model, FLUX Schnell (about $0.003 an
image, https://replicate.com/black-forest-labs/flux-schnell).

Only the BACKGROUND is AI-generated. Image models draw charts that look right but carry
made-up bars and numbers, so every chart, number and label is drawn on top from the real
data (render_chart_post.py). Prompts ask for a scene with no text, and the picture is
dimmed under the chart anyway.

Needs the REPLICATE_API_KEY secret (REPLICATE_API_TOKEN also works). Without it, or if
Replicate fails, generate_background() returns None and the post uses a plain gradient.
"""
import os
import time

import requests

MODEL_URL = "https://api.replicate.com/v1/models/black-forest-labs/flux-schnell/predictions"
NO_TEXT = ("no text, no letters, no words, no numbers, no logos, no watermark, no charts, "
           "no graphs, cinematic photograph, dramatic light, high detail")
# the light infographic style: one flat illustration on white, placed in the chart's empty corner
ILLUSTRATION = ("minimal flat vector illustration, soft muted colours, a single centered subject "
                "isolated on a plain pure white background, no shadow, no frame, no text, no letters, "
                "no numbers, no logos, no charts, no graphs")
POLL_SECONDS = 2
MAX_WAIT_SECONDS = 120


def api_token():
    return (os.environ.get("REPLICATE_API_KEY") or os.environ.get("REPLICATE_API_TOKEN") or "").strip()


def build_prompt(scene, style="photo"):
    return f"{scene}, {ILLUSTRATION}" if style == "illustration" else f"{scene}, {NO_TEXT}"


def _first_output(prediction):
    out = prediction.get("output")
    if isinstance(out, list):
        return out[0] if out else None
    return out


def generate_background(scene, dest, aspect_ratio="4:5", token=None, http=requests, sleep=time.sleep,
                        style="photo"):
    """Make one picture of `scene` and save it to `dest`. Returns dest, or None on any failure
    (no key, API error, timeout) so the caller can fall back to a plain background.
    style="illustration": a flat drawing on white, for the light infographic layout."""
    token = token or api_token()
    if not token:
        print("[replicate] REPLICATE_API_KEY not set -- plain background")
        return None
    headers = {"Authorization": f"Bearer {token}", "Content-Type": "application/json", "Prefer": "wait=60"}
    body = {"input": {"prompt": build_prompt(scene, style), "aspect_ratio": aspect_ratio, "num_outputs": 1,
                      "output_format": "jpg", "output_quality": 90, "go_fast": True}}
    try:
        resp = http.post(MODEL_URL, json=body, headers=headers, timeout=90)
        resp.raise_for_status()
        pred = resp.json()
        waited = 0
        while pred.get("status") not in ("succeeded", "failed", "canceled") and waited < MAX_WAIT_SECONDS:
            sleep(POLL_SECONDS)
            waited += POLL_SECONDS
            poll = http.get(pred["urls"]["get"], headers=headers, timeout=30)
            poll.raise_for_status()
            pred = poll.json()
        url = _first_output(pred)
        if pred.get("status") != "succeeded" or not url:
            print(f"[replicate] no image (status {pred.get('status')}: {pred.get('error') or 'no output'})")
            return None
        img = http.get(url, timeout=60)
        img.raise_for_status()
        with open(dest, "wb") as fh:
            fh.write(img.content)
        print(f"[replicate] FLUX Schnell background saved ({len(img.content) // 1024} KB)")
        return dest
    except (requests.RequestException, ValueError, KeyError) as exc:
        # the exception text can include the request; never print the token
        print(f"[replicate] failed ({type(exc).__name__}) -- plain background")
        return None
