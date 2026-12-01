#!/usr/bin/env python3
"""
ONE-TIME, run on your own computer: lets the cloud runner (Modal) upload to a YouTube channel.

The GitHub account that held the old tokens was suspended (2026-11-26), so the channels are
authorised again here. It reads your OAuth client file (client_secret.json in the repo folder:
Google Cloud Console > APIs & Services > Credentials > your OAuth client > Download JSON),
opens a browser to sign in, and saves the keys straight into a Modal secret, so nothing is
pasted or shown anywhere:
    --channel main   -> Modal secret world-videos-youtube-main:
                        YOUTUBE_CLIENT_ID, YOUTUBE_CLIENT_SECRET, YOUTUBE_REFRESH_TOKEN,
                        YOUTUBE_ANALYTICS_REFRESH_TOKEN (one sign-in covers upload + the
                        weekly retention report's read-only analytics)
    --channel india  -> Modal secret world-videos-youtube-india:
                        INDIA_YOUTUBE_CLIENT_ID, INDIA_YOUTUBE_CLIENT_SECRET, INDIA_YOUTUBE_REFRESH_TOKEN

Run:  python scripts/authorize_youtube_modal.py --channel main
      python scripts/authorize_youtube_modal.py --channel india
  1. a browser window opens: sign in with the Google account that owns that channel; if it
     asks which channel, pick the right one, then click Allow
  2. the script prints the channel's name -- check it is the right channel
  3. the keys are saved to Modal (needs the modal CLI logged in to the right workspace)
If Google says "redirect_uri_mismatch", add  http://localhost:8080/  to the OAuth client's
Authorized redirect URIs and run it again.
"""
import argparse
import json
import subprocess
import sys

from google_auth_oauthlib.flow import InstalledAppFlow

UPLOAD = "https://www.googleapis.com/auth/youtube.upload"
READONLY = "https://www.googleapis.com/auth/youtube.readonly"
ANALYTICS = "https://www.googleapis.com/auth/yt-analytics.readonly"
CHANNELS = {
    "main": {"secret": "world-videos-youtube-main", "prefix": "YOUTUBE_", "scopes": [UPLOAD, READONLY, ANALYTICS],
             "also": ["YOUTUBE_ANALYTICS_REFRESH_TOKEN"]},
    "india": {"secret": "world-videos-youtube-india", "prefix": "INDIA_YOUTUBE_", "scopes": [UPLOAD, READONLY],
              "also": []},
}


def client_from_file(path):
    with open(path, encoding="utf-8") as fh:
        data = json.load(fh)
    block = data.get("installed") or data.get("web") or {}
    if not (block.get("client_id") and block.get("client_secret")):
        sys.exit(f"{path} has no client_id/client_secret -- download the OAuth client JSON again.")
    return block["client_id"], block["client_secret"]


def secret_values(channel, client_id, client_secret, refresh_token):
    spec = CHANNELS[channel]
    values = {f"{spec['prefix']}CLIENT_ID": client_id, f"{spec['prefix']}CLIENT_SECRET": client_secret,
              f"{spec['prefix']}REFRESH_TOKEN": refresh_token}
    values.update({name: refresh_token for name in spec["also"]})
    return values


def save_to_modal(name, values):
    """`modal secret create --force` with the values as arguments (never printed)."""
    args = ["modal", "secret", "create", name, "--force", *[f"{k}={v}" for k, v in values.items()]]
    done = subprocess.run(args, capture_output=True, text=True)
    return done.returncode == 0


def main():
    ap = argparse.ArgumentParser(description=__doc__.split("\n\n")[0])
    ap.add_argument("--channel", choices=sorted(CHANNELS), required=True)
    ap.add_argument("--client-file", default="client_secret.json")
    args = ap.parse_args()
    spec = CHANNELS[args.channel]
    cid, secret = client_from_file(args.client_file)
    print(f"\nA browser window will open: sign in and choose the {args.channel.upper()} channel, then click Allow.\n")
    flow = InstalledAppFlow.from_client_config(
        {"installed": {"client_id": cid, "client_secret": secret,
                       "auth_uri": "https://accounts.google.com/o/oauth2/auth",
                       "token_uri": "https://oauth2.googleapis.com/token",
                       "redirect_uris": ["http://localhost:8080/"]}}, spec["scopes"])
    creds = flow.run_local_server(port=8080, access_type="offline", prompt="consent")
    if not creds.refresh_token:
        sys.exit("Google returned no refresh token -- run it again (it asks for consent each time).")
    try:  # show which channel was authorised, so a wrong pick is caught now, not on first post
        from googleapiclient.discovery import build
        me = build("youtube", "v3", credentials=creds).channels().list(part="snippet", mine=True).execute()
        names = [c["snippet"]["title"] for c in me.get("items", [])]
        print(f"Authorised channel: {', '.join(names) or '(none found)'}")
    except Exception as exc:  # noqa: BLE001 -- the name is only a check
        print(f"(could not read the channel name: {type(exc).__name__})")
    if save_to_modal(spec["secret"], secret_values(args.channel, cid, secret, creds.refresh_token)):
        print(f"\nDone: saved to the Modal secret {spec['secret']}. You can close this window.")
        return 0
    print("\nCould not save to Modal -- is the modal CLI installed and logged in (modal profile current)?")
    return 1


if __name__ == "__main__":
    sys.exit(main())
