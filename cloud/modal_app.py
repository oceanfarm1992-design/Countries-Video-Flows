"""Country Videos + Untold India on Modal -- the second way to run the same workflows
(the first is GitHub Actions; see README "Two ways to run"). Run only one of the two.

Deploy:   modal deploy cloud/modal_app.py
Dry run:  modal run cloud/modal_app.py::trigger --workflow weekly-report-card.yml --inputs '{"dry_run": true, "force_run": true}'
Status:   modal run cloud/modal_app.py::status

- `dispatcher` wakes every 5 minutes and starts every workflow whose cron fired since
  the last wake-up (the workflows' own `schedule:` lines; their gates decide the rest).
- `run_workflow` runs one workflow with cloud/runner.py on a big-enough container.
- `media` serves the posted videos at an unguessable URL, standing in for GitHub
  release downloads (Buffer and Facebook fetch the video from that link).
State: volume world-videos-state (logs/caches overlay, dry-run outputs, run logs),
volume world-videos-media (posted files), volume voice-reference (the owner's private
voice clips), Dict world-videos-ledger (post ledger, runs in progress, locks).
"""
from __future__ import annotations

import contextlib
import io
import json
import os
import secrets as pysecrets
import subprocess
import sys
import tarfile
import time
from datetime import datetime, timedelta, timezone
from pathlib import Path

import modal

APP_NAME = "world-videos"
# A fork sets CLOUD_REPOSITORY (owner/name) when deploying; the images carry it to the containers.
REPOSITORY = os.environ.get("CLOUD_REPOSITORY") or "oceanfarm1992-design/Countries-Video-Flows"
VARIABLES = {"INDIA_ENABLED": "true"}   # the old GitHub repo variables
VOICE_ENGINE_COMMIT = "7fde0e580c60475dbb55e5e7003f743892c3ce17"  # same pin as the workflows
# Keys the workflows read from `secrets.*` (stored in the Modal secret "world-videos").
SECRET_NAMES = (
    "OPENAI_API_KEY", "GROQ_API", "NEWS_API_KEY", "PEXELS_API_KEY", "PIXABAY_API_KEY", "REPLICATE_API_KEY",
    "BUFFER_API_KEY", "BUFFER_ORG_ID", "BUFFER_FACEBOOK_CHANNEL_ID", "BUFFER_TIKTOK_CHANNEL_ID",
    "YOUTUBE_CLIENT_ID", "YOUTUBE_CLIENT_SECRET", "YOUTUBE_REFRESH_TOKEN", "YOUTUBE_ANALYTICS_REFRESH_TOKEN",
    "INDIA_YOUTUBE_CLIENT_ID", "INDIA_YOUTUBE_CLIENT_SECRET", "INDIA_YOUTUBE_REFRESH_TOKEN",
    "INDIA_FACEBOOK_PAGE_ID", "INDIA_FACEBOOK_PAGE_TOKEN", "MAIN_FACEBOOK_PAGE_ID", "MAIN_FACEBOOK_PAGE_TOKEN",
    "INDIA_BUFFER_API_KEY", "INDIA_BUFFER_ORG_ID", "INDIA_BUFFER_FACEBOOK_CHANNEL_ID",
    "INDIA_BUFFER_TIKTOK_CHANNEL_ID",
)
NOT_SCHEDULED = {"ci.yml"}           # GitHub-only (pull requests)
DISPATCH_EVERY_MINUTES = 5
MAX_CATCH_UP_MINUTES = 60            # after an outage, don't replay more than this
KEEP_RUN_LOGS_DAYS = 14
KEEP_ARTIFACTS_DAYS = 5
KEEP_MEDIA_DAYS = 21

TEXT_SUFFIXES = {".py", ".sh", ".yml", ".yaml", ".json", ".csv", ".md", ".txt", ".toml", ".cfg", ".ini", ".srt"}
REPO_ROOT = Path(__file__).resolve().parents[1]
BUILD_DIR = Path(__file__).resolve().parent / ".build"

app = modal.App(APP_NAME)
state_vol = modal.Volume.from_name(f"{APP_NAME}-state", create_if_missing=True)
media_vol = modal.Volume.from_name(f"{APP_NAME}-media", create_if_missing=True)
voice_vol = modal.Volume.from_name("voice-reference", create_if_missing=True)
ledger = modal.Dict.from_name(f"{APP_NAME}-ledger", create_if_missing=True)
secret = modal.Secret.from_name(APP_NAME)
# YouTube sign-ins, written by scripts/authorize_youtube_modal.py (one secret per channel,
# so re-authorising one never touches the other's keys)
youtube_secrets = [modal.Secret.from_name(f"{APP_NAME}-youtube-main"),
                   modal.Secret.from_name(f"{APP_NAME}-youtube-india")]


# ---------------------------------------------------------------- image (built locally)

def _export_code() -> str:
    """The files a GitHub checkout would have: tracked + new untracked, never ignored
    ones (.API.txt, client_secret*.json, build/ are all git-ignored)."""
    out = BUILD_DIR / "code"
    listing = subprocess.run(["git", "-C", str(REPO_ROOT), "ls-files", "--cached", "--others",
                              "--exclude-standard", "-z"], check=True, capture_output=True).stdout
    files = [f for f in listing.decode("utf-8").split("\0")
             if f and not f.startswith(("graphify-out/", "cloud/.build/")) and (REPO_ROOT / f).is_file()]
    if out.exists():
        import shutil
        shutil.rmtree(out)
    for rel in files:
        dest = out / rel
        dest.parent.mkdir(parents=True, exist_ok=True)
        data = (REPO_ROOT / rel).read_bytes()
        if Path(rel).suffix.lower() in TEXT_SUFFIXES:
            data = data.replace(b"\r\n", b"\n")   # Windows checkout (autocrlf) -> repo's LF
        dest.write_bytes(data)
    return str(out)


def _export_voice_engine() -> str:
    """The voice engine at the pinned commit, from a local clone (VOICE_ENGINE_SRC, by
    default the folder "my AI Voice" next to this repo)."""
    out = BUILD_DIR / f"voiceclone-{VOICE_ENGINE_COMMIT[:7]}"
    if not out.exists():
        src = Path(os.environ.get("VOICE_ENGINE_SRC") or REPO_ROOT.parent / "my AI Voice")
        tar = subprocess.run(["git", "-c", "core.autocrlf=false", "-C", str(src), "archive", "--format=tar",
                              VOICE_ENGINE_COMMIT],
                             check=True, capture_output=True).stdout
        out.mkdir(parents=True)
        with tarfile.open(fileobj=io.BytesIO(tar)) as t:
            t.extractall(out, filter="data")
    return str(out)


if modal.is_local():
    CODE_DIR, VOICE_ENGINE_DIR = _export_code(), _export_voice_engine()
else:
    CODE_DIR = VOICE_ENGINE_DIR = "/nonexistent"

TORCH = "torch==2.8.0+cpu torchaudio==2.8.0+cpu --index-url https://download.pytorch.org/whl/cpu"
heavy_image = (
    modal.Image.debian_slim(python_version="3.11")
    .apt_install("ffmpeg", "fonts-dejavu-core", "fonts-dejavu-extra", "espeak-ng", "git", "curl",
                 "ca-certificates", "libcurl4-openssl-dev", "libssl-dev")
    .run_commands(f"pip install {TORCH}")
    .pip_install_from_requirements(str(REPO_ROOT / "requirements.txt"))
    .pip_install("pyyaml==6.0.3")
    .add_local_dir(VOICE_ENGINE_DIR, "/opt/voiceclone-src", copy=True)
    .env({"VOICECLONE_HOME": "/opt/voiceclone", "APPLIO_DIR": "/opt/voiceclone/applio",
          "CLOUD_REPOSITORY": REPOSITORY})
    .run_commands("PYTHON=python3 bash /opt/voiceclone-src/setup_engines.sh styletts2",
                  "pip install /opt/voiceclone-src")
    # warm the model caches so runs don't download the checkpoints each time
    # (the checkpoints need weights_only=False, as generate_tts.py and the engine do)
    .run_commands("python -c \"import nltk; nltk.download('punkt'); nltk.download('punkt_tab')\" || true",
                  "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1 /opt/voiceclone/venvs/styletts2/bin/python"
                  " -c 'from styletts2 import tts; tts.StyleTTS2()' || true",
                  "TORCH_FORCE_NO_WEIGHTS_ONLY_LOAD=1 python -c 'from styletts2 import tts; tts.StyleTTS2()' || true")
    .add_local_dir(CODE_DIR, "/repo")
)
light_image = (
    modal.Image.debian_slim(python_version="3.11")
    .pip_install("pyyaml==6.0.3", "requests==2.34.2", "fastapi[standard]>=0.115,<1")
    .env({"CLOUD_REPOSITORY": REPOSITORY})
    .add_local_dir(CODE_DIR, "/repo")
)


# ---------------------------------------------------------------- helpers (in containers)

def _cloud_modules():
    if "/repo/cloud" not in sys.path:
        sys.path.insert(0, "/repo/cloud")
    import gh_shim
    import gha
    import runner
    return gh_shim, gha, runner


@contextlib.contextmanager
def _lock(name: str, ttl: float, wait: float):
    """A lock in the ledger Dict (put-if-absent with an expiry, so a crashed holder
    doesn't block forever). Raises TimeoutError when it can't be taken in `wait` s."""
    key = f"lock/{name}"
    deadline = time.time() + wait
    while True:
        now = time.time()
        if ledger.put(key, now + ttl, skip_if_exists=True):
            break
        expiry = ledger.get(key)
        if expiry is not None and expiry < now:
            ledger.pop(key, None)
            continue
        if now >= deadline:
            raise TimeoutError(f"lock {name} is busy")
        time.sleep(5)
    try:
        yield
    finally:
        ledger.pop(key, None)


@contextlib.contextmanager
def _state_merge_lock():
    with _lock("state", ttl=600, wait=900):
        state_vol.reload()
        yield
        state_vol.commit()


def _media_token() -> str:
    ledger.put("config/media_token", pysecrets.token_urlsafe(18), skip_if_exists=True)
    return ledger["config/media_token"]


def _media_base_url() -> str:
    url = modal.Function.from_name(APP_NAME, "media").get_web_url()
    return f"{url.rstrip('/')}/{_media_token()}"


# ---------------------------------------------------------------- functions

# Modal bills the larger of what a container reserves (the first number) and what it
# really uses. Most runs are 2-second "not my slot yet" checks, so the reservation is
# kept at the minimum; a render still grows to the limit and pays only for what it uses.
# The container shuts down 2 s after a run instead of idling (and billing) for a minute.
@app.function(image=heavy_image, secrets=[secret, *youtube_secrets], timeout=4 * 3600,
              volumes={"/state": state_vol, "/voice": voice_vol},
              cpu=(0.125, 8.0), memory=(512, 16384), scaledown_window=2)
def run_workflow(workflow_file: str, event: str = "schedule", inputs: dict | None = None) -> dict:
    gh_shim, gha, runner = _cloud_modules()
    wf_path = f"/repo/.github/workflows/{workflow_file}"
    wf = gha.load_workflow(wf_path)
    group = gha.concurrency_group(wf, gha.RunSpec(wf_path, "/repo", event=event, inputs=inputs,
                                                  variables=VARIABLES, repository=REPOSITORY))
    job_minutes = float(next(iter(wf["jobs"].values())).get("timeout-minutes", 120) or 120)
    try:
        lock = _lock(f"group/{group}", ttl=job_minutes * 60 + 600,
                     wait=0 if event == "schedule" else 1800) if group else contextlib.nullcontext()
        lock.__enter__()
    except TimeoutError:
        print(f"[cloud] {workflow_file}: another run of {group!r} is in progress -- skipping this tick")
        return {"workflow": workflow_file, "status": "skipped", "reason": "concurrency group busy"}
    try:
        state_vol.reload()
        paths = runner.RunPaths("/repo", "/state/overlay", "/state/artifacts", "/state/proposals", "/state/runs")
        found = {k: os.environ[k] for k in SECRET_NAMES if os.environ.get(k)}
        summary = runner.run(
            workflow_file, paths, event=event, inputs=inputs, secrets=found, variables=VARIABLES,
            repository=REPOSITORY, store=gh_shim.ModalStore(APP_NAME),
            extra_env={"CLOUD_STORE": f"modal:{APP_NAME}", "MEDIA_BASE_URL": _media_base_url(),
                       "VOICE_REF_DIR": "/voice/voice_ref"},
            merge_lock=_state_merge_lock)
    finally:
        lock.__exit__(None, None, None)
    print(f"[cloud] {workflow_file} ({event}): {summary['status']}")
    return summary


@app.function(image=light_image, schedule=modal.Cron(f"*/{DISPATCH_EVERY_MINUTES} * * * *"),
              volumes={"/state": state_vol, "/media": media_vol}, cpu=0.125, memory=512, timeout=600,
              scaledown_window=2)
def dispatcher() -> list[str]:
    _, gha, runner = _cloud_modules()
    sys.path.insert(0, "/repo/cloud")
    import cron
    now = datetime.now(timezone.utc)
    last_iso = ledger.get("dispatch/last")
    last = datetime.fromisoformat(last_iso) if last_iso else now - timedelta(minutes=DISPATCH_EVERY_MINUTES)
    last = max(last, now - timedelta(minutes=MAX_CATCH_UP_MINUTES))
    started = []
    # Paused until explicitly resumed (`pause --no-on`), so a fresh deploy never posts
    # before the secrets and the voice are in place and a dry run has been checked.
    if ledger.get("dispatch/paused", True):
        print("[dispatcher] paused")
    else:
        for path in sorted(Path("/repo/.github/workflows").glob("*.yml")):
            if path.name in NOT_SCHEDULED:
                continue
            crons = gha.schedule_crons(gha.load_workflow(str(path)))
            if any(cron.fired_between(c, last, now) for c in crons):
                run_workflow.spawn(path.name, "schedule", None)
                started.append(path.name)
    ledger["dispatch/last"] = now.isoformat()
    print(f"[dispatcher] {now:%H:%M} started: {', '.join(started) or 'nothing'}")
    if now.hour == 3 and now.minute < DISPATCH_EVERY_MINUTES:   # daily housekeeping
        state_vol.reload()
        removed = runner.prune("/state/runs", KEEP_RUN_LOGS_DAYS) + runner.prune("/state/artifacts", KEEP_ARTIFACTS_DAYS)
        state_vol.commit()
        media_vol.reload()
        removed += runner.prune("/media", KEEP_MEDIA_DAYS)
        media_vol.commit()
        print(f"[dispatcher] housekeeping removed {removed} old file(s)")
    return started


@app.function(image=light_image, volumes={"/media": media_vol}, cpu=0.125, memory=256)
@modal.asgi_app()
def media():
    from fastapi import FastAPI, HTTPException
    from fastapi.responses import FileResponse

    web = FastAPI(docs_url=None, redoc_url=None, openapi_url=None)
    types = {".mp4": "video/mp4", ".jpg": "image/jpeg", ".jpeg": "image/jpeg", ".png": "image/png"}

    @web.get("/robots.txt")
    def robots():
        from fastapi.responses import PlainTextResponse
        return PlainTextResponse("User-agent: *\nAllow: /\n")   # Buffer/Facebook fetchers check this

    # HEAD too: Buffer checks a video with HEAD before fetching it, and gave up on 405.
    @web.api_route("/{token}/{tag}/{filename}", methods=["GET", "HEAD"])
    def get(token: str, tag: str, filename: str):
        if not pysecrets.compare_digest(token, _media_token()):
            raise HTTPException(status_code=404)
        if "/" in tag or ".." in tag or "/" in filename or ".." in filename:
            raise HTTPException(status_code=404)
        path = Path("/media") / tag / filename
        if not path.is_file():
            media_vol.reload()
        if not path.is_file():
            raise HTTPException(status_code=404)
        return FileResponse(path, media_type=types.get(path.suffix.lower(), "application/octet-stream"))

    return web


@app.function(image=light_image, secrets=[secret, *youtube_secrets], cpu=0.25, memory=256)
def secret_check() -> dict:
    """Which secret names are set (names only, never values)."""
    return {"set": [k for k in SECRET_NAMES if os.environ.get(k)],
            "missing": [k for k in SECRET_NAMES if not os.environ.get(k)]}


@app.function(image=light_image, secrets=[secret], cpu=0.25, memory=256)
def buffer_channels() -> list[dict]:
    """The Buffer channels the main key can post to (name + service, no ids or keys)."""
    sys.path.insert(0, "/repo/scripts")
    import post_buffer
    org = os.environ.get("BUFFER_ORG_ID", "").strip() or None
    return [{"name": c.get("name"), "service": c.get("service")}
            for c in post_buffer.list_channels(os.environ["BUFFER_API_KEY"].strip(), org)]


# ---------------------------------------------------------------- local commands

@app.local_entrypoint()
def trigger(workflow: str, inputs: str = "{}", event: str = "workflow_dispatch"):
    """Start one workflow on the DEPLOYED app (it keeps running if this PC disconnects)
    and wait for its summary (dry runs: pass dry_run true)."""
    call = modal.Function.from_name(APP_NAME, "run_workflow").spawn(workflow, event, json.loads(inputs))
    print(f"started {workflow}: call {call.object_id}")
    _wait(call.object_id)


@app.local_entrypoint()
def result(call_id: str):
    """Wait for / print the summary of a run started by `trigger`."""
    _wait(call_id)


def _wait(call_id: str) -> None:
    call = modal.FunctionCall.from_id(call_id)
    while True:
        try:
            print(json.dumps(call.get(timeout=60), indent=1))
            return
        except TimeoutError:
            print(f"... still running ({datetime.now():%H:%M})", flush=True)
        except (modal.exception.ConnectionError, OSError) as exc:
            print(f"... connection problem ({type(exc).__name__}); the run continues in the cloud -- "
                  f"retrying (or later: modal run cloud/modal_app.py::result --call-id {call_id})", flush=True)
            time.sleep(30)


@app.local_entrypoint()
def status():
    print(json.dumps(secret_check.remote(), indent=1))
    print("paused:", bool(ledger.get("dispatch/paused", True)), "| last dispatch:", ledger.get("dispatch/last"))
    releases = sorted((v for k, v in ledger.items() if k.startswith("release/")),
                      key=lambda r: r["publishedAt"], reverse=True)[:10]
    for r in releases:
        print(r["publishedAt"], r["tagName"])


@app.function(image=heavy_image, secrets=[secret, *youtube_secrets], cpu=0.5, memory=1024, timeout=300)
def connections() -> dict:
    """Read-only check that each posting key works: which Page / channel it reaches."""
    sys.path.insert(0, "/repo/scripts")
    import post_facebook as fb
    out = {}
    for label, prefix in (("facebook_main", "MAIN_"), ("facebook_india", "INDIA_")):
        page_id = os.environ.get(f"{prefix}FACEBOOK_PAGE_ID", "").strip()
        token = os.environ.get(f"{prefix}FACEBOOK_PAGE_TOKEN", "").strip()
        if not (page_id and token):
            out[label] = "not set"
            continue
        try:
            page = fb.Page(page_id, token)
            page.use_page_token()
            out[label] = f"ok: {page.name()}"
        except Exception as exc:  # noqa: BLE001 -- report, never echo the token
            out[label] = f"FAILED ({type(exc).__name__}: {str(exc)[:120]})"
    from google.oauth2.credentials import Credentials
    from googleapiclient.discovery import build
    for label, prefix in (("youtube_main", "YOUTUBE_"), ("youtube_india", "INDIA_YOUTUBE_")):
        cid, csec, rt = (os.environ.get(f"{prefix}{k}", "").strip() for k in ("CLIENT_ID", "CLIENT_SECRET", "REFRESH_TOKEN"))
        if not (cid and csec and rt):
            out[label] = "not set"
            continue
        try:
            creds = Credentials(None, refresh_token=rt, client_id=cid, client_secret=csec,
                                token_uri="https://oauth2.googleapis.com/token")
            me = build("youtube", "v3", credentials=creds, cache_discovery=False).channels().list(
                part="snippet", mine=True).execute()
            out[label] = "ok: " + ", ".join(c["snippet"]["title"] for c in me.get("items", []))
        except Exception as exc:  # noqa: BLE001
            out[label] = f"FAILED ({type(exc).__name__}: {str(exc)[:120]})"
    return out


@app.function(image=light_image, secrets=[secret, *youtube_secrets], cpu=0.25, memory=256)
def key_shapes() -> dict:
    """Shape of each set key -- length, stray spaces/quotes, pattern -- never the value."""
    import re
    patterns = {"PEXELS_API_KEY": r"[A-Za-z0-9]{56}", "PIXABAY_API_KEY": r"\d+-[0-9a-f]{20,40}"}
    out = {}
    for k in SECRET_NAMES:
        v = os.environ.get(k)
        if not v:
            continue
        info = {"length": len(v), "spaces_around": v != v.strip(), "quotes": v.strip()[:1] in "\"'" or v.strip()[-1:] in "\"'",
                "has_equals_or_name": "=" in v or k in v}
        if k in patterns:
            info["looks_right"] = bool(re.fullmatch(patterns[k], v.strip().strip("\"'")))
        out[k] = info
    return out


@app.local_entrypoint()
def shapes():
    print(json.dumps(key_shapes.remote(), indent=1))


@app.local_entrypoint()
def check():
    print(json.dumps(connections.remote(), indent=1))


@app.local_entrypoint()
def buffer():
    print(json.dumps(buffer_channels.remote(), indent=1))


@app.local_entrypoint()
def pause(on: bool = True):
    """Stop (or with --no-on, resume) the scheduled runs without undeploying."""
    ledger["dispatch/paused"] = bool(on)
    print("paused" if on else "resumed")
