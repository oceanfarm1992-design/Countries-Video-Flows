"""Stand-in for the `gh` CLI inside cloud runs.

The workflows use GitHub releases as the post ledger and public video host, `gh run
list` to see builds in progress (post_gate spacing), and issues for reports. Off GitHub
those go to a store: releases -> ledger + media volume (served by the media endpoint),
runs -> the runner's registry, issues -> stored reports. Commands that only made sense
on GitHub (`workflow run` catch-ups) succeed as no-ops.

Store: CLOUD_STORE=file:<dir> (tests, local) or modal:<prefix> (Modal Dict + Volume).
"""
from __future__ import annotations

import argparse
import json
import os
import re
import shutil
import sys
import time
from datetime import datetime, timezone

RUN_STALE_SECONDS = 4 * 3600
# the one jq filter the workflows use beyond `length`
_SELECT_PREFIX = re.compile(r'\.\[\]\s*\|\s*select\(\.title\s*\|\s*startswith\("([^"]*)"\)\)\s*\|\s*\.number')


def now_iso() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


class FileStore:
    """Everything in one directory: ledger.json, media/<tag>/<file>, issues/."""

    def __init__(self, root: str):
        self.root = root
        os.makedirs(root, exist_ok=True)

    def _load(self) -> dict:
        path = os.path.join(self.root, "ledger.json")
        if not os.path.exists(path):
            return {}
        with open(path, encoding="utf-8") as f:
            return json.load(f)

    def _save(self, data: dict) -> None:
        path = os.path.join(self.root, "ledger.json")
        tmp = path + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(data, f, indent=1)
        os.replace(tmp, path)

    def get_all(self, prefix: str) -> dict:
        return {k: v for k, v in self._load().items() if k.startswith(prefix)}

    def put(self, key: str, value) -> None:
        data = self._load()
        data[key] = value
        self._save(data)

    def delete(self, key: str) -> None:
        data = self._load()
        data.pop(key, None)
        self._save(data)

    def upload_media(self, tag: str, files: list[str]) -> None:
        dest = os.path.join(self.root, "media", tag)
        os.makedirs(dest, exist_ok=True)
        for f in files:
            shutil.copy2(f, os.path.join(dest, os.path.basename(f)))


class ModalStore:
    def __init__(self, prefix: str):
        import modal
        self.dict = modal.Dict.from_name(f"{prefix}-ledger", create_if_missing=True)
        self.media = modal.Volume.from_name(f"{prefix}-media", create_if_missing=True)

    def get_all(self, prefix: str) -> dict:
        return {k: v for k, v in self.dict.items() if k.startswith(prefix)}

    def put(self, key: str, value) -> None:
        self.dict[key] = value

    def delete(self, key: str) -> None:
        self.dict.pop(key, None)

    def upload_media(self, tag: str, files: list[str]) -> None:
        with self.media.batch_upload(force=True) as batch:
            for f in files:
                batch.put_file(f, f"/{tag}/{os.path.basename(f)}")


def open_store(spec: str | None = None):
    spec = spec or os.environ.get("CLOUD_STORE", "")
    kind, _, arg = spec.partition(":")
    if kind == "file" and arg:
        return FileStore(arg)
    if kind == "modal" and arg:
        return ModalStore(arg)
    raise SystemExit(f"gh (cloud): CLOUD_STORE is not set or invalid ({spec!r})")


# ---- releases ----

def release_create(store, args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gh release create")
    p.add_argument("tag")
    p.add_argument("files", nargs="*")
    p.add_argument("--title", "-t", default="")
    p.add_argument("--notes", "-n", default="")
    p.add_argument("--notes-file", "-F")
    p.add_argument("--latest", default=None)
    p.add_argument("--target", default=None)
    a = p.parse_args(args)
    if f"release/{a.tag}" in store.get_all(f"release/{a.tag}"):
        print(f"gh (cloud): release {a.tag} already exists", file=sys.stderr)
        return 1
    files = [f.split("#", 1)[0] for f in a.files]
    for f in files:
        if not os.path.isfile(f):
            print(f"gh (cloud): no such file {f}", file=sys.stderr)
            return 1
    store.upload_media(a.tag, files)
    store.put(f"release/{a.tag}", {"tagName": a.tag, "name": a.title or a.tag,
                                   "publishedAt": now_iso(), "createdAt": now_iso(),
                                   "isDraft": False, "isPrerelease": False,
                                   "assets": [os.path.basename(f) for f in files]})
    base = os.environ.get("MEDIA_BASE_URL", "")
    print(f"{base}/{a.tag}" if base else a.tag)
    return 0


def release_list(store, args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gh release list")
    p.add_argument("--limit", "-L", type=int, default=30)
    p.add_argument("--json", default=None)
    p.add_argument("--jq", "-q", default=None)
    p.add_argument("--exclude-drafts", action="store_true")
    p.add_argument("--exclude-pre-releases", action="store_true")
    a = p.parse_args(args)
    rows = sorted(store.get_all("release/").values(), key=lambda r: r["publishedAt"], reverse=True)[: a.limit]
    return _emit(rows, a.json, a.jq, lambda r: f"{r['name']}\t\t{r['tagName']}\t{r['publishedAt']}")


# ---- runs (registered by the cloud runner) ----

def register_run(store, run_id: str, workflow_name: str, event: str) -> None:
    store.put(f"run/{run_id}", {"databaseId": run_id, "workflowName": workflow_name, "event": event,
                                "status": "in_progress", "createdAt": now_iso(), "started": time.time()})


def finish_run(store, run_id: str) -> None:
    store.delete(f"run/{run_id}")


def run_list(store, args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gh run list")
    p.add_argument("--status", "-s", default=None)
    p.add_argument("--workflow", "-w", default=None)
    p.add_argument("--limit", "-L", type=int, default=20)
    p.add_argument("--json", default=None)
    p.add_argument("--jq", "-q", default=None)
    p.add_argument("--branch", "-b", default=None)
    a = p.parse_args(args)
    cutoff = time.time() - RUN_STALE_SECONDS
    rows = [r for r in store.get_all("run/").values() if r.get("started", 0) >= cutoff]
    if a.status and a.status not in ("in_progress", "queued"):
        rows = []
    if a.workflow:
        rows = [r for r in rows if a.workflow in (r["workflowName"], r.get("file", ""))]
    rows = sorted(rows, key=lambda r: r["createdAt"], reverse=True)[: a.limit]
    return _emit(rows, a.json, a.jq, lambda r: f"{r['status']}\t{r['workflowName']}\t{r['databaseId']}")


# ---- issues (weekly reports, data-refresh proposals) ----

def _issues(store) -> list[dict]:
    return sorted(store.get_all("issue/").values(), key=lambda r: r["number"])


def issue_create(store, args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gh issue create")
    p.add_argument("--title", "-t", required=True)
    p.add_argument("--body", "-b", default="")
    p.add_argument("--body-file", "-F", default=None)
    p.add_argument("--label", "-l", action="append", default=[])
    a = p.parse_args(args)
    body = a.body
    if a.body_file:
        with open(a.body_file, encoding="utf-8") as f:
            body = f.read()
    number = max([i["number"] for i in _issues(store)] or [0]) + 1
    store.put(f"issue/{number:06d}", {"number": number, "title": a.title, "body": body,
                                      "state": "OPEN", "createdAt": now_iso()})
    print(f"issue://{number}")
    return 0


def issue_list(store, args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gh issue list")
    p.add_argument("--state", "-s", default="open")
    p.add_argument("--search", "-S", default="")
    p.add_argument("--json", default=None)
    p.add_argument("--jq", "-q", default=None)
    p.add_argument("--limit", "-L", type=int, default=30)
    a = p.parse_args(args)
    rows = [i for i in _issues(store) if a.state == "all" or i["state"].lower() == a.state.lower()]
    needle = a.search.replace("in:title", "").strip().strip('"').lower()
    if needle:
        rows = [i for i in rows if needle in i["title"].lower()]
    return _emit(rows[: a.limit], a.json, a.jq, lambda r: f"{r['number']}\t{r['state']}\t{r['title']}")


def issue_close(store, args: list[str]) -> int:
    p = argparse.ArgumentParser(prog="gh issue close")
    p.add_argument("number")
    p.add_argument("--reason", "-r", default=None)
    p.add_argument("--comment", "-c", default=None)
    a = p.parse_args(args)
    number = int(str(a.number).rsplit("/", 1)[-1])
    key = f"issue/{number:06d}"
    rows = store.get_all(key)
    if key not in rows:
        print(f"gh (cloud): no issue {number}", file=sys.stderr)
        return 1
    issue = dict(rows[key], state="CLOSED")
    store.put(f"issue/{number:06d}", issue)
    return 0


def _emit(rows: list[dict], fields: str | None, jq: str | None, text_line) -> int:
    if fields is None:
        for r in rows:
            print(text_line(r))
        return 0
    wanted = [f.strip() for f in fields.split(",") if f.strip()]
    out = [{f: r.get(f) for f in wanted} for r in rows]
    if jq is None:
        print(json.dumps(out))
    elif jq.strip() == "length":
        print(len(out))
    elif jq.strip() == ".[].number" or _SELECT_PREFIX.fullmatch(jq.strip()):
        m = _SELECT_PREFIX.fullmatch(jq.strip())
        for r in out:
            if m is None or str(r.get("title", "")).startswith(m.group(1)):
                print(r.get("number"))
    else:
        print(f"gh (cloud): unsupported --jq {jq!r}", file=sys.stderr)
        return 1
    return 0


def main(argv: list[str]) -> int:
    if len(argv) < 2:
        print("gh (cloud runner stand-in)", file=sys.stderr)
        return 1
    group, cmd, rest = argv[0], argv[1], argv[2:]
    if (group, cmd) == ("workflow", "run"):
        print("gh (cloud): workflow run ignored -- the cloud scheduler runs every schedule")
        return 0
    commands = {("release", "create"): release_create, ("release", "list"): release_list,
                ("run", "list"): run_list, ("issue", "create"): issue_create,
                ("issue", "list"): issue_list, ("issue", "close"): issue_close}
    fn = commands.get((group, cmd))
    if fn is None:
        print(f"gh (cloud): `gh {group} {cmd}` is not available off GitHub", file=sys.stderr)
        return 1
    return fn(open_store(), rest)


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
