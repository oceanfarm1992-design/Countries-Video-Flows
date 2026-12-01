"""Run one job of a GitHub Actions workflow file on an ordinary Linux machine.

GitHub suspended the account (2026-11-26), so the workflows run on Modal instead. This
reads the same .github/workflows/*.yml and executes the job the way a GitHub runner
would: `run:` steps in bash -eo pipefail, `if:` conditions, step outputs/outcomes,
GITHUB_OUTPUT / GITHUB_ENV / GITHUB_PATH, continue-on-error and the job timeout.
`uses:` steps are handled by the caller's handlers (checkout/setup-python are no-ops
on a prepared image; upload-artifact copies files). Secrets are only given to the steps
whose `env:` names them, as on GitHub.
"""
from __future__ import annotations

import glob
import os
import re
import shutil
import signal
import subprocess
import tempfile
import threading
import time
import uuid
from dataclasses import dataclass, field
from typing import Callable

import yaml

from expressions import condition, render, render_value, to_str

DEFAULT_TIMEOUT_MINUTES = 360
_ANNOTATION = re.compile(r"^::(warning|error)[^:]*::(.*)$")


def load_workflow(path: str) -> dict:
    with open(path, encoding="utf-8") as f:
        wf = yaml.safe_load(f)
    # YAML 1.1 reads the bare key `on` as the boolean True.
    if True in wf and "on" not in wf:
        wf["on"] = wf.pop(True)
    return wf


def triggers(wf: dict) -> dict:
    on = wf.get("on") or {}
    if isinstance(on, str):
        return {on: {}}
    if isinstance(on, list):
        return {k: {} for k in on}
    return {k: (v or {}) for k, v in on.items()}


def schedule_crons(wf: dict) -> list[str]:
    return [s["cron"] for s in triggers(wf).get("schedule", []) or [] if "cron" in s]


def dispatch_inputs(wf: dict, given: dict | None, event: str) -> dict:
    """The `inputs` context: defaults plus what was passed (booleans as booleans).
    Scheduled runs get an empty context, as on GitHub."""
    if event != "workflow_dispatch":
        return {}
    spec = (triggers(wf).get("workflow_dispatch") or {}).get("inputs") or {}
    given = dict(given or {})
    unknown = set(given) - set(spec)
    if unknown:
        raise ValueError(f"unknown input(s): {', '.join(sorted(unknown))}")
    out = {}
    for name, meta in spec.items():
        meta = meta or {}
        value = given.get(name, meta.get("default", ""))
        if meta.get("type") == "boolean":
            value = value if isinstance(value, bool) else str(value).strip().lower() == "true"
        out[name] = value
    return out


def _parse_kv_file(path: str) -> dict:
    """GITHUB_OUTPUT / GITHUB_ENV syntax: name=value lines and name<<DELIM blocks."""
    out: dict[str, str] = {}
    if not os.path.exists(path):
        return out
    with open(path, encoding="utf-8", errors="replace") as f:
        lines = f.read().splitlines()
    i = 0
    while i < len(lines):
        line = lines[i]
        i += 1
        if "<<" in line and ("=" not in line or line.index("<<") < line.index("=")):
            name, delim = line.split("<<", 1)
            block = []
            while i < len(lines) and lines[i] != delim:
                block.append(lines[i])
                i += 1
            i += 1
            out[name.strip()] = "\n".join(block)
        elif "=" in line:
            name, value = line.split("=", 1)
            out[name.strip()] = value
    return out


@dataclass
class StepResult:
    name: str
    outcome: str
    conclusion: str
    outputs: dict = field(default_factory=dict)
    seconds: float = 0.0


@dataclass
class JobResult:
    workflow: str
    status: str  # success | failure
    steps: list[StepResult]
    warnings: list[str]
    errors: list[str]
    timed_out: bool = False

    def step(self, step_id: str) -> StepResult | None:
        return next((s for s in self.steps if s.name == step_id), None)


@dataclass
class RunSpec:
    workflow_path: str
    workspace: str
    event: str = "workflow_dispatch"
    inputs: dict | None = None
    secrets: dict = field(default_factory=dict)
    variables: dict = field(default_factory=dict)
    repository: str = "owner/repo"
    run_id: str = ""
    extra_env: dict = field(default_factory=dict)
    path_prepend: list = field(default_factory=list)
    job: str | None = None
    timeout_minutes: float | None = None


UsesHandler = Callable[[dict, dict, "JobContext"], None]


class JobContext:
    """Mutable state of one job run, shared with `uses:` handlers."""

    def __init__(self, spec: RunSpec, wf: dict, log: Callable[[str], None]):
        self.spec, self.wf, self.log = spec, wf, log
        self.run_id = spec.run_id or str(int(time.time() * 1000))
        self.temp = tempfile.mkdtemp(prefix="runner-")
        self.inputs = dispatch_inputs(wf, spec.inputs, spec.event)
        self.steps: dict[str, dict] = {}
        self.env_file_vars: dict[str, str] = {}
        self.path_extra: list[str] = []
        self.failed = False
        self.warnings: list[str] = []
        self.errors: list[str] = []

    def status(self) -> str:
        return "failure" if self.failed else "success"

    def github(self) -> dict:
        event_inputs = {k: to_str(v) for k, v in self.inputs.items()}
        return {"event_name": self.spec.event, "repository": self.spec.repository,
                "repository_owner": self.spec.repository.split("/")[0],
                "run_id": self.run_id, "run_number": self.run_id, "run_attempt": "1",
                "workspace": self.spec.workspace, "ref": "refs/heads/main", "ref_name": "main",
                "actor": "cloud-runner", "workflow": self.wf.get("name", ""),
                "event": {"inputs": event_inputs}, "server_url": "https://github.com"}

    def context(self, env: dict) -> dict:
        return {"github": self.github(), "inputs": self.inputs, "secrets": self.spec.secrets,
                "vars": self.spec.variables, "steps": self.steps, "env": env,
                "runner": {"os": "Linux", "temp": self.temp, "arch": "X64"},
                "job": {"status": self.status()}}

    def github_env(self) -> dict:
        g = self.github()
        return {"CI": "true", "GITHUB_ACTIONS": "true", "GITHUB_WORKSPACE": self.spec.workspace,
                "GITHUB_REPOSITORY": self.spec.repository, "GITHUB_RUN_ID": self.run_id,
                "GITHUB_RUN_NUMBER": self.run_id, "GITHUB_EVENT_NAME": self.spec.event,
                "GITHUB_WORKFLOW": g["workflow"], "GITHUB_REF": g["ref"], "GITHUB_REF_NAME": "main",
                "GITHUB_SERVER_URL": g["server_url"], "RUNNER_OS": "Linux", "RUNNER_TEMP": self.temp}


def _base_env(spec: RunSpec, ctx: JobContext) -> dict:
    env = {k: v for k, v in os.environ.items() if k not in spec.secrets}
    env.update(spec.extra_env)
    env.update(ctx.github_env())
    path_parts = list(spec.path_prepend) + list(reversed(ctx.path_extra))
    env["PATH"] = os.pathsep.join(path_parts + [env.get("PATH", "/usr/bin:/bin")])
    return env


def _run_bash(script: str, env: dict, cwd: str, timeout: float, ctx: JobContext) -> tuple[int, bool]:
    fd, path = tempfile.mkstemp(suffix=".sh", dir=ctx.temp)
    with os.fdopen(fd, "w", encoding="utf-8") as f:
        f.write(script)
    bash = os.environ.get("GHA_BASH", "bash")
    proc = subprocess.Popen([bash, "--noprofile", "--norc", "-eo", "pipefail", path], cwd=cwd, env=env,
                            stdout=subprocess.PIPE, stderr=subprocess.STDOUT, text=True,
                            errors="replace", start_new_session=True)
    fired = threading.Event()

    def kill() -> None:
        fired.set()
        try:
            os.killpg(proc.pid, signal.SIGKILL)
        except (ProcessLookupError, PermissionError):
            proc.kill()

    timer = threading.Timer(max(timeout, 1), kill)
    timer.daemon = True
    timer.start()
    try:
        for line in proc.stdout:
            line = line.rstrip("\n")
            ctx.log(line)
            m = _ANNOTATION.match(line)
            if m:
                (ctx.warnings if m.group(1) == "warning" else ctx.errors).append(m.group(2))
        proc.wait()
    finally:
        timer.cancel()
    if fired.is_set():
        return 124, True
    return proc.returncode, False


def _pick_job(wf: dict, name: str | None) -> tuple[str, dict]:
    jobs = wf.get("jobs") or {}
    if name:
        return name, jobs[name]
    for job_name, job in jobs.items():
        if not job.get("needs"):
            return job_name, job
    raise ValueError("workflow has no job without `needs`")


def run_job(spec: RunSpec, uses_handlers: dict[str, UsesHandler] | None = None,
            log: Callable[[str], None] = print) -> JobResult:
    wf = load_workflow(spec.workflow_path)
    job_name, job = _pick_job(wf, spec.job)
    ctx = JobContext(spec, wf, log)
    handlers = uses_handlers or {}
    wf_env_raw = dict(wf.get("env") or {})
    job_env_raw = dict(job.get("env") or {})
    results: list[StepResult] = []

    timeout_min = spec.timeout_minutes
    if timeout_min is None:
        raw = render_value(job.get("timeout-minutes", DEFAULT_TIMEOUT_MINUTES), ctx.context({}), ctx.status)
        timeout_min = float(to_str(raw) or DEFAULT_TIMEOUT_MINUTES)
    deadline = time.monotonic() + timeout_min * 60
    timed_out = False

    try:
        for index, step in enumerate(job.get("steps") or []):
            step_id = step.get("id") or f"__step{index}"
            label = step.get("name") or step.get("uses") or (step.get("run") or "").split("\n")[0][:60]
            env = {}
            for raw_env in (wf_env_raw, job_env_raw):
                env.update({k: to_str(render_value(v, ctx.context(env), ctx.status)) for k, v in raw_env.items()})
            env.update(ctx.env_file_vars)
            if timed_out or not condition(step.get("if"), ctx.context(env), ctx.status):
                ctx.steps[step_id] = {"outputs": {}, "outcome": "skipped", "conclusion": "skipped"}
                results.append(StepResult(step_id, "skipped", "skipped"))
                continue
            step_env = dict(env)
            step_env.update({k: to_str(render_value(v, ctx.context(env), ctx.status))
                             for k, v in (step.get("env") or {}).items()})
            log(f"##[step] {label}")
            started = time.monotonic()
            outputs: dict[str, str] = {}
            remaining = deadline - time.monotonic()
            if remaining <= 0:
                ok, timed_out = False, True
            elif "uses" in step:
                ok = _run_uses(step, step_env, ctx, handlers)
            else:
                ok, step_timed_out, outputs = _run_step_script(step, step_env, spec, ctx, remaining)
                timed_out = timed_out or step_timed_out
            continue_on_error = bool(render_value(step.get("continue-on-error", False),
                                                  ctx.context(env), ctx.status) in (True, "true"))
            outcome = "success" if ok else "failure"
            conclusion = "success" if ok or continue_on_error else "failure"
            if conclusion == "failure":
                ctx.failed = True
            ctx.steps[step_id] = {"outputs": outputs, "outcome": outcome, "conclusion": conclusion}
            results.append(StepResult(step_id, outcome, conclusion, outputs, time.monotonic() - started))
            log(f"##[step-end] {label}: {outcome}{' (continue-on-error)' if not ok and continue_on_error else ''}")
            if timed_out:
                ctx.errors.append(f"job timed out after {timeout_min:.0f} minutes")
                ctx.failed = True
    finally:
        shutil.rmtree(ctx.temp, ignore_errors=True)
    return JobResult(wf.get("name", job_name), ctx.status(), results, ctx.warnings, ctx.errors, timed_out)


def _run_step_script(step: dict, step_env: dict, spec: RunSpec, ctx: JobContext,
                     remaining: float) -> tuple[bool, bool, dict]:
    shell = step.get("shell", "bash")
    if shell not in ("bash", "sh"):
        ctx.errors.append(f"unsupported shell {shell!r}")
        return False, False, {}
    script = render(step["run"], ctx.context(step_env), ctx.status)
    files = {}
    for name in ("GITHUB_OUTPUT", "GITHUB_ENV", "GITHUB_PATH", "GITHUB_STEP_SUMMARY"):
        files[name] = os.path.join(ctx.temp, f"{name.lower()}-{uuid.uuid4().hex}")
        open(files[name], "w").close()
    env = _base_env(spec, ctx)
    env.update(step_env)
    env.update(files)
    workdir = os.path.join(spec.workspace, step.get("working-directory", "")) if step.get("working-directory") else spec.workspace
    step_timeout = step.get("timeout-minutes")
    timeout = min(remaining, float(step_timeout) * 60) if step_timeout else remaining
    code, timed_out = _run_bash(script, env, workdir, timeout, ctx)
    outputs = _parse_kv_file(files["GITHUB_OUTPUT"])
    ctx.env_file_vars.update(_parse_kv_file(files["GITHUB_ENV"]))
    if os.path.exists(files["GITHUB_PATH"]):
        with open(files["GITHUB_PATH"], encoding="utf-8") as f:
            ctx.path_extra.extend(p.strip() for p in f if p.strip())
    if timed_out:
        ctx.log(f"##[error] step timed out")
    return code == 0, timed_out, outputs


def _run_uses(step: dict, step_env: dict, ctx: JobContext, handlers: dict[str, UsesHandler]) -> bool:
    uses = step["uses"]
    with_args = {k: to_str(render_value(v, ctx.context(step_env), ctx.status))
                 for k, v in (step.get("with") or {}).items()}
    name = uses.split("@", 1)[0]
    handler = handlers.get(name)
    if handler is None:
        ctx.errors.append(f"no handler for uses: {uses}")
        ctx.log(f"##[error] no handler for uses: {uses}")
        return False
    try:
        handler(with_args, step_env, ctx)
        return True
    except Exception as exc:  # a failing action fails its step, like on GitHub
        ctx.log(f"##[error] {name}: {type(exc).__name__}: {exc}")
        return False


def noop_handler(with_args: dict, env: dict, ctx: JobContext) -> None:
    ctx.log("(already provided by the cloud image)")


def upload_artifact_handler(root: str) -> UsesHandler:
    """actions/upload-artifact: copy the listed files under <root>/<name>/."""
    def handler(with_args: dict, env: dict, ctx: JobContext) -> None:
        name = with_args.get("name") or "artifact"
        dest_root = os.path.join(root, name)
        copied = 0
        for pattern in (p.strip() for p in with_args.get("path", "").splitlines()):
            if not pattern or pattern.startswith("!"):
                continue
            for src in glob.glob(os.path.join(ctx.spec.workspace, pattern), recursive=True):
                if os.path.isfile(src):
                    rel = os.path.relpath(src, ctx.spec.workspace)
                    dest = os.path.join(dest_root, rel)
                    os.makedirs(os.path.dirname(dest), exist_ok=True)
                    shutil.copy2(src, dest)
                    copied += 1
        ctx.log(f"artifact {name}: {copied} file(s) saved")
        if copied == 0 and with_args.get("if-no-files-found") == "error":
            raise FileNotFoundError("no files matched")
    return handler


def concurrency_group(wf: dict, spec: RunSpec) -> str | None:
    conc = wf.get("concurrency")
    if not conc:
        return None
    group = conc.get("group") if isinstance(conc, dict) else conc
    ctx = JobContext(spec, wf, lambda s: None)
    try:
        return render(group, ctx.context({}), ctx.status)
    finally:
        shutil.rmtree(ctx.temp, ignore_errors=True)
