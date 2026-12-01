#!/usr/bin/env python3
"""
Publish the finished short to Facebook and/or TikTok via Buffer's GraphQL API
(https://api.buffer.com).

Buffer holds the actual Facebook/TikTok connections; this script calls Buffer's
`createPost` mutation with the public video URL and a caption, using mode `shareNow`
so it publishes immediately. Buffer is an audited TikTok posting partner and handles
TikTok's consent/privacy requirements on its side, so this is much simpler than a raw
TikTok integration. Facebook is posted as a Reel (vertical video).

Instagram stays on the Google Sheet -> Zapier flow; YouTube stays on the direct API.

Requires (GitHub Secrets):
    BUFFER_API_KEY               personal token from https://publish.buffer.com/settings/api
    BUFFER_FACEBOOK_CHANNEL_ID   Buffer channel id of the Facebook page (optional)
    BUFFER_TIKTOK_CHANNEL_ID     Buffer channel id of the TikTok account (optional)
    BUFFER_ORG_ID                organization id (optional; auto-resolved if omitted)

List your channel ids once with:
    curl -s -X POST https://api.buffer.com -H "Authorization: Bearer $BUFFER_API_KEY" \
      -H "Content-Type: application/json" \
      -d '{"query":"query{account{organizations{id}}}"}'
    # then query channels(input:{organizationId:"..."}){id name service}

Usage:
    python scripts/post_buffer.py --video-url https://.../final.mp4 --script build/script.json
"""
import argparse
import json
import os
import sys

import requests

API = "https://api.buffer.com"

CREATE_POST = """
mutation($input: CreatePostInput!) {
  createPost(input: $input) {
    __typename
    ... on PostActionSuccess { post { id } }
    ... on NotFoundError { message }
    ... on UnauthorizedError { message }
    ... on UnexpectedError { message }
    ... on RestProxyError { message }
    ... on LimitReachedError { message }
    ... on InvalidInputError { message }
  }
}
"""


def gql(token, query, variables=None):
    r = requests.post(
        API, headers={"Authorization": f"Bearer {token}", "Content-Type": "application/json"},
        json={"query": query, "variables": variables or {}}, timeout=90,
    )
    r.raise_for_status()
    data = r.json()
    if data.get("errors"):
        raise RuntimeError(json.dumps(data["errors"])[:400])
    return data["data"]


def resolve_org(token):
    d = gql(token, "query { account { organizations { id } } }")
    orgs = d["account"]["organizations"]
    if not orgs:
        raise RuntimeError("Buffer account has no organizations.")
    return orgs[0]["id"]


def list_channels(token, org_id=None):
    org_id = org_id or resolve_org(token)
    # the id is inlined (as in this file's docstring) rather than typed as a variable
    d = gql(token, "query { channels(input: {organizationId: %s}) { id name service } }" % json.dumps(org_id))
    return d["channels"]


def resolve_tiktok_channel(token, org_id=None):
    """The Buffer TikTok channel when BUFFER_TIKTOK_CHANNEL_ID isn't set: used only when the
    account has exactly one, so a post can never land on the wrong account."""
    tiktok = [c for c in list_channels(token, org_id) if str(c.get("service", "")).lower() == "tiktok"]
    if len(tiktok) != 1:
        raise RuntimeError(f"found {len(tiktok)} TikTok channels in Buffer -- set BUFFER_TIKTOK_CHANNEL_ID")
    print(f"[post_buffer] TikTok channel: {tiktok[0].get('name', '?')}")
    return tiktok[0]["id"]


def read_text(path, default=""):
    if path and os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip()
    return default


def create_post(token, channel_id, text, video_url, metadata, image_url=None):
    """A video post, or an image post when image_url is given (video_url is then ignored)."""
    asset = {"image": {"url": image_url}} if image_url else {"video": {"url": video_url}}
    variables = {"input": {
        "channelId": channel_id,
        "text": text,
        "assets": [asset],
        "mode": "shareNow",
        "schedulingType": "automatic",
        "needsApproval": False,
        "metadata": metadata,
    }}
    d = gql(token, CREATE_POST, variables)
    res = d["createPost"]
    if res["__typename"] == "PostActionSuccess":
        return True, res["post"]["id"]
    return False, res.get("message", res["__typename"])


def direct_facebook_configured():
    return bool(os.environ.get("MAIN_FACEBOOK_PAGE_ID", "").strip()
                and os.environ.get("MAIN_FACEBOOK_PAGE_TOKEN", "").strip())


def post_facebook_direct(args, fb_type, caption, title):
    """Post to the main Facebook Page with the Graph API (post_facebook.py): a Reel for
    Shorts, a regular video for the long-form, a photo for the chart image."""
    import requests
    import post_facebook as fb

    page = fb.Page(os.environ["MAIN_FACEBOOK_PAGE_ID"].strip(), os.environ["MAIN_FACEBOOK_PAGE_TOKEN"].strip(),
                   os.environ.get("FB_GRAPH_VERSION", "v23.0"))
    try:
        page.use_page_token()
        if args.image_url:
            post_id = fb.post_photo(page, args.image_url, caption)
        elif fb_type == "post":
            post_id = fb.post_video(page, args.video_url, title, caption)
        else:
            post_id = page.post_reel(args.video_url, caption)
        print(f"[post_buffer] facebook (direct to the Page): posted {post_id}")
        return True
    except fb.FacebookError as exc:
        print(f"[post_buffer] facebook (direct to the Page): FAILED {exc}")
    except requests.RequestException as exc:  # its text can contain the URL with the token
        print(f"[post_buffer] facebook (direct to the Page): FAILED network error ({type(exc).__name__})")
    return False


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--video-url", default=None,
                    help="Publicly reachable HTTPS URL of the finished .mp4.")
    ap.add_argument("--image-url", default=None,
                    help="Post this public image instead of a video (the daily chart posts).")
    ap.add_argument("--not-ai", action="store_true",
                    help="TikTok label: no AI in this post (the bar-chart race: data, code-made music)")
    ap.add_argument("--script", default="build/script.json")
    ap.add_argument("--caption-facebook", default="build/caption_meta.txt")
    ap.add_argument("--caption-tiktok", default="build/caption_tiktok.txt")
    ap.add_argument("--title-file", default="build/yt_title.txt")
    ap.add_argument("--platforms", default="facebook,tiktok",
                    help="Comma-separated subset to post to (long-form posts Facebook only).")
    ap.add_argument("--facebook-type", default="reel", choices=["reel", "post"],
                    help="'reel' for vertical Shorts; 'post' for a regular (long, 16:9) video.")
    args = ap.parse_args()
    if not (args.video_url or args.image_url):
        ap.error("--video-url or --image-url is required")
    platforms = {p.strip() for p in args.platforms.split(",") if p.strip()}
    fb_type = "post" if args.image_url else args.facebook_type

    script = {}
    if os.path.exists(args.script):
        with open(args.script, encoding="utf-8") as f:
            script = json.load(f)
    name = script.get("name", "")
    title = read_text(args.title_file) or (f"{name}" if name else "A new country every day")

    failures = 0
    # Facebook goes straight to the main Page when its token is set (since 2026-11-27);
    # Buffer then only carries TikTok.
    if "facebook" in platforms and direct_facebook_configured():
        caption = read_text(args.caption_facebook) or f"{name} — {script.get('specialty','')}"
        failures += 0 if post_facebook_direct(args, fb_type, caption, title) else 1
        platforms.discard("facebook")

    token = os.environ.get("BUFFER_API_KEY", "").strip()
    if not token:
        if platforms:
            print("::warning::[post_buffer] BUFFER_API_KEY not set — skipping Buffer posting.",
                  file=sys.stderr)
        sys.exit(1 if failures else 0)  # optional platform: don't fail the whole run

    fb_id = os.environ.get("BUFFER_FACEBOOK_CHANNEL_ID", "").strip() if "facebook" in platforms else ""
    tt_id = os.environ.get("BUFFER_TIKTOK_CHANNEL_ID", "").strip() if "tiktok" in platforms else ""
    if "tiktok" in platforms and not tt_id:
        try:
            tt_id = resolve_tiktok_channel(token, os.environ.get("BUFFER_ORG_ID", "").strip() or None)
        except (RuntimeError, requests.RequestException, KeyError) as exc:
            print(f"[post_buffer] tiktok: FAILED to find the channel ({type(exc).__name__}: {str(exc)[:200]})")
            failures += 1
    if not (fb_id or tt_id):
        if platforms:
            print("[post_buffer] no BUFFER_FACEBOOK_CHANNEL_ID / BUFFER_TIKTOK_CHANNEL_ID "
                  "set — nothing to post.", file=sys.stderr)
        sys.exit(1 if failures else 0)

    if fb_id:
        caption = read_text(args.caption_facebook) or f"{name} — {script.get('specialty','')}"
        ok, info = create_post(token, fb_id, caption, args.video_url,
                               {"facebook": {"type": fb_type}}, image_url=args.image_url)
        print(f"[post_buffer] facebook: {'posted ' + info if ok else 'FAILED ' + info}")
        failures += 0 if ok else 1

    if tt_id:
        caption = read_text(args.caption_tiktok) or f"{name} — {script.get('specialty','')}"
        ok, info = create_post(token, tt_id, caption, args.video_url,
                               {"tiktok": {"isAiGenerated": not args.not_ai, "title": title[:90]}},
                               image_url=args.image_url)
        print(f"[post_buffer] tiktok: {'posted ' + info if ok else 'FAILED ' + info}")
        failures += 0 if ok else 1

    if failures:
        sys.exit(1)


if __name__ == "__main__":
    main()
