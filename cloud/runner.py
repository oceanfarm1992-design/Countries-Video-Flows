"""One cloud run of a workflow: prepare a fresh workspace, run the job with the gh/git
stand-ins on PATH, then save state, artifacts and the log. Platform-neutral; the Modal
app (modal_app.py) supplies the paths and the store."""
from __future__ import annotations

import contextlib
import json
import os
import shutil
import stat
import sys
import tempfile
import time
from dataclasses import dataclass
from datetime import datetime, timezone

HERE = os.path.dirname(os.path.abspath(__file__))
sys.path.insert(0, HERE)

import gh_shim  # noqa: E402
import gha  # noqa: E402
import state  # noqa: E402

NOOP_ACTIONS = ("actions/checkout", "actions/setup-python", "actions/cache",
                "oceanfarm1992-design/styletts2-voice-clone", "r-lib/actions/setup-r")

_APT_WRAPPER = """#!/bin/bash
# Packages are baked into the image; only reach for apt when one is missing.
if [ "$1" = "update" ]; then exit 0; fi
if [ "$1" = "install" ]; then
  missing=""
  for p in "${@:2}"; do case "$p" in -*) ;; *) dpkg -s "$p" >/dev/null 2>&1 || missing="$missing $p";; esac; done
  [ -z "$missing" ] && exit 0
  /usr/bin/apt-get update -qq && exec /usr/bin/apt-get install -y -qq $missing
fi
exec /usr/bin/apt-get "$@"
"""


@dataclass
class RunPaths:
    code_dir: str        # pristine copy of the repo (image)
    overlay_dir: str     # persistent logs/caches
    artifacts_dir: str   # persistent dry-run outputs
    proposals_dir: str   # persistent review proposals
    runlogs_dir: str     # persistent run logs


def write_shims(bin_dir: str, python: str = sys.executable) -> None:
    os.makedirs(bin_dir, exist_ok=True)
    scripts = {
        "gh": f'#!/bin/bash\nexec "{python}" "{HERE}/gh_shim.py" "$@"\n',
        "git": f'#!/bin/bash\nexec "{python}" "{HERE}/git_shim.py" "$@"\n',
        "sudo": '#!/bin/bash\nwhile [[ "$1" == -* ]]; do shift; done\nexec "$@"\n',
        "apt-get": _APT_WRAPPER,
    }
    for name, body in scripts.items():
        path = os.path.join(bin_dir, name)
        with open(path, "w", encoding="utf-8", newline="\n") as f:
            f.write(body)
        os.chmod(path, os.stat(path).st_mode | stat.S_IXUSR | stat.S_IXGRP | stat.S_IXOTH)


def prepare_workspace(paths: RunPaths, workspace: str) -> dict[str, bytes]:
    shutil.copytree(paths.code_dir, workspace, dirs_exist_ok=True,
                    ignore=shutil.ignore_patterns("__pycache__", ".pytest_cache"))
    state.apply_overlay(paths.overlay_dir, workspace)
    os.makedirs(os.path.join(workspace, "build"), exist_ok=True)
    return state.snapshot(workspace)


def _read_lines(path: str) -> list[str]:
    if not os.path.exists(path):
        return []
    with open(path, encoding="utf-8") as f:
        return [line.strip() for line in f if line.strip()]


def child_usage() -> tuple[float, float] | None:
    """(CPU seconds used so far by finished child processes, peak memory MB of the
    largest one). None where the OS doesn't report it (Windows)."""
    try:
        import resource
    except ImportError:
        return None
    ru = resource.getrusage(resource.RUSAGE_CHILDREN)
    return ru.ru_utime + ru.ru_stime, ru.ru_maxrss / 1024   # Linux reports KB


def usage_between(before: tuple[float, float] | None, after: tuple[float, float] | None,
                  wall_seconds: float) -> dict | None:
    """What a run cost in compute: CPU seconds, average cores busy, peak memory."""
    if before is None or after is None:
        return None
    cpu = max(after[0] - before[0], 0.0)
    return {"cpu_seconds": round(cpu, 1), "avg_cores": round(cpu / max(wall_seconds, 1.0), 2),
            "peak_memory_mb": round(after[1])}


def run(workflow_file: str, paths: RunPaths, *, event: str, inputs: dict | None, secrets: dict,
        variables: dict, repository: str, store, extra_env: dict | None = None,
        merge_lock=None, log=print) -> dict:
    """Run one workflow; returns a summary dict (also written to the run log folder)."""
    run_id = f"{int(time.time())}{os.getpid() % 1000:03d}"
    started = datetime.now(timezone.utc)
    work_root = tempfile.mkdtemp(prefix="wf-")
    workspace = os.path.join(work_root, "repo")
    git_state = os.path.join(work_root, "git-state")
    bin_dir = os.path.join(work_root, "bin")
    write_shims(bin_dir)
    start_snapshot = prepare_workspace(paths, workspace)
    wf_path = os.path.join(workspace, ".github", "workflows", workflow_file)
    wf = gha.load_workflow(wf_path)
    name = wf.get("name", workflow_file)
    run_name = f"{started:%Y%m%d-%H%M%S}-{workflow_file[:-4]}-{run_id}"
    # Outputs are staged locally and only copied to the persistent folders at the end,
    # inside merge_lock (the cloud volume is reloaded there, which would drop
    # uncommitted writes made during the run).
    staged_artifacts = os.path.join(work_root, "artifacts")
    handlers = {a: gha.noop_handler for a in NOOP_ACTIONS}
    handlers["actions/upload-artifact"] = gha.upload_artifact_handler(staged_artifacts)
    env = {"CLOUD_GIT_STATE": git_state, "CLOUD_RUNNER": "1", "PIP_DISABLE_PIP_VERSION_CHECK": "1",
           "PYTHONUNBUFFERED": "1"}
    env.update(extra_env or {})
    spec = gha.RunSpec(workflow_path=wf_path, workspace=workspace, event=event, inputs=inputs,
                       secrets=secrets, variables=variables, repository=repository, run_id=run_id,
                       extra_env=env, path_prepend=[bin_dir])
    log_lines: list[str] = []

    def tee(line: str) -> None:
        log_lines.append(line)
        log(line)

    gh_shim.register_run(store, run_id, name, event)
    usage_before = child_usage()
    try:
        result = gha.run_job(spec, handlers, log=tee)
    finally:
        gh_shim.finish_run(store, run_id)
    finished = datetime.now(timezone.utc)
    added = _read_lines(os.path.join(git_state, "added.txt"))
    artifact_dest = os.path.join(paths.artifacts_dir, run_name) if os.path.isdir(staged_artifacts) else None
    summary = {"run_id": run_id, "workflow": name, "file": workflow_file, "event": event,
               "inputs": inputs or {}, "status": result.status, "timed_out": result.timed_out,
               "started": started.isoformat(), "finished": finished.isoformat(),
               "usage": usage_between(usage_before, child_usage(), (finished - started).total_seconds()),
               "steps": [{"id": s.name, "outcome": s.outcome, "seconds": round(s.seconds, 1)}
                         for s in result.steps if s.outcome != "skipped"],
               "warnings": result.warnings, "errors": result.errors, "state_written": [],
               "artifacts": artifact_dest}
    with (merge_lock() if merge_lock is not None else _no_lock()):
        summary["state_written"] = state.merge_back(paths.overlay_dir, workspace, added, start_snapshot)
        if artifact_dest:
            shutil.copytree(staged_artifacts, artifact_dest, dirs_exist_ok=True)
        proposals = os.path.join(git_state, "proposals")
        if os.path.isdir(proposals):
            shutil.copytree(proposals, paths.proposals_dir, dirs_exist_ok=True)
        os.makedirs(paths.runlogs_dir, exist_ok=True)
        stem = os.path.join(paths.runlogs_dir, run_name)
        with open(stem + ".log", "w", encoding="utf-8") as f:
            f.write("\n".join(log_lines) + "\n")
        with open(stem + ".json", "w", encoding="utf-8") as f:
            json.dump(summary, f, indent=1)
    shutil.rmtree(work_root, ignore_errors=True)
    return summary


@contextlib.contextmanager
def _no_lock():
    yield


def prune(folder: str, max_age_days: float) -> int:
    """Delete files older than max_age_days under folder (run logs, dry-run artifacts)."""
    if not os.path.isdir(folder):
        return 0
    cutoff = time.time() - max_age_days * 86400
    removed = 0
    for dirpath, _, files in os.walk(folder, topdown=False):
        for name in files:
            path = os.path.join(dirpath, name)
            if os.path.getmtime(path) < cutoff:
                os.remove(path)
                removed += 1
        if dirpath != folder and not os.listdir(dirpath):
            os.rmdir(dirpath)
    return removed
