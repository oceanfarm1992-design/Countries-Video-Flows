"""Stand-in for `git` inside cloud runs (the workspace is a plain copy, not a clone).

Only `git add` matters: on main it records the paths for the runner to merge into the
persistent overlay (state.py) after the run. After `git checkout -b <branch>` (the
monthly rankings refresh proposes changes for review instead of applying them) added
files are copied to proposals/<branch>/ and are NOT applied. Everything else --
config, commit, fetch, reset, pull, push -- succeeds without doing anything.
"""
from __future__ import annotations

import os
import shutil
import sys


def _state_dir() -> str:
    d = os.environ.get("CLOUD_GIT_STATE", "")
    if not d:
        raise SystemExit("git (cloud): CLOUD_GIT_STATE is not set")
    os.makedirs(d, exist_ok=True)
    return d


def _branch(state: str) -> str:
    path = os.path.join(state, "branch")
    if os.path.exists(path):
        with open(path, encoding="utf-8") as f:
            return f.read().strip() or "main"
    return "main"


def add(state: str, paths: list[str]) -> int:
    paths = [p for p in paths if not p.startswith("-")]
    branch = _branch(state)
    if branch == "main":
        with open(os.path.join(state, "added.txt"), "a", encoding="utf-8") as f:
            for p in paths:
                f.write(p + "\n")
        return 0
    dest_root = os.path.join(state, "proposals", branch.replace("/", "_"))
    for p in paths:
        if os.path.isdir(p):
            shutil.copytree(p, os.path.join(dest_root, p), dirs_exist_ok=True)
        elif os.path.isfile(p):
            os.makedirs(os.path.dirname(os.path.join(dest_root, p)) or dest_root, exist_ok=True)
            shutil.copy2(p, os.path.join(dest_root, p))
    return 0


def main(argv: list[str]) -> int:
    args = [a for a in argv if a not in ("-q", "--quiet")]
    if not args:
        return 0
    cmd, rest = args[0], args[1:]
    state = _state_dir()
    if cmd == "add":
        return add(state, rest)
    if cmd == "checkout" and rest[:1] in (["-b"], ["-B"]) and len(rest) > 1:
        with open(os.path.join(state, "branch"), "w", encoding="utf-8") as f:
            f.write(rest[1])
        return 0
    if cmd == "rev-parse":
        print(_branch(state) if "--abbrev-ref" in rest else "0" * 40)
        return 0
    return 0


if __name__ == "__main__":
    sys.exit(main(sys.argv[1:]))
