"""Files that outlive a run (post histories, stats caches) off GitHub.

On GitHub each run committed its log line and pushed it. In the cloud a persistent
"overlay" folder holds the latest copy of every such file: it is copied over the code
before a run, and afterwards the files the run `git add`-ed are merged back. Runs can
overlap, so a file that only grew (a CSV log) is merged by appending the new lines to
the overlay's current copy; any other file is replaced.
"""
from __future__ import annotations

import os
import shutil

TRACKED_DIRS = ("logs", "config", "data")


def _walk(root: str, rel_dir: str) -> list[str]:
    base = os.path.join(root, rel_dir)
    if os.path.isfile(base):
        return [rel_dir]
    out = []
    for dirpath, _, files in os.walk(base):
        for name in files:
            out.append(os.path.relpath(os.path.join(dirpath, name), root).replace(os.sep, "/"))
    return sorted(out)


def apply_overlay(overlay_dir: str, workspace: str) -> int:
    """Copy the overlay over the workspace; returns how many files were copied."""
    if not os.path.isdir(overlay_dir):
        return 0
    files = _walk(overlay_dir, ".")
    for rel in files:
        dest = os.path.join(workspace, rel)
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        shutil.copy2(os.path.join(overlay_dir, rel), dest)
    return len(files)


def snapshot(workspace: str, dirs: tuple[str, ...] = TRACKED_DIRS) -> dict[str, bytes]:
    snap = {}
    for d in dirs:
        if os.path.exists(os.path.join(workspace, d)):
            for rel in _walk(workspace, d):
                with open(os.path.join(workspace, rel), "rb") as f:
                    snap[os.path.normpath(rel).replace(os.sep, "/")] = f.read()
    return snap


def merged_content(start: bytes | None, current: bytes, stored: bytes | None) -> bytes | None:
    """New content for the overlay copy of one file, or None when the run didn't change it.
    `start` is the file when the run began, `current` when it ended, `stored` the overlay's
    copy now (another run may have changed it meanwhile)."""
    if start is not None and current == start:
        return None
    if start is not None and stored is not None and stored != start and current.startswith(start):
        added = current[len(start):]
        joiner = b"" if stored.endswith(b"\n") or not stored else b"\n"
        return stored + joiner + added
    return current


def expand(workspace: str, paths: list[str]) -> list[str]:
    out: list[str] = []
    for p in paths:
        p = os.path.normpath(p).replace(os.sep, "/")
        if p.startswith("..") or os.path.isabs(p):
            continue
        if os.path.exists(os.path.join(workspace, p)):
            out.extend(_walk(workspace, p))
    return sorted(set(out))


def merge_back(overlay_dir: str, workspace: str, added: list[str], start: dict[str, bytes]) -> list[str]:
    """Write the run's added files into the overlay; returns the paths written."""
    written = []
    for rel in expand(workspace, added):
        with open(os.path.join(workspace, rel), "rb") as f:
            current = f.read()
        dest = os.path.join(overlay_dir, rel)
        stored = None
        if os.path.exists(dest):
            with open(dest, "rb") as f:
                stored = f.read()
        new = merged_content(start.get(rel), current, stored)
        if new is None or new == stored:
            continue
        os.makedirs(os.path.dirname(dest), exist_ok=True)
        tmp = dest + ".tmp"
        with open(tmp, "wb") as f:
            f.write(new)
        os.replace(tmp, dest)
        written.append(rel)
    return written
