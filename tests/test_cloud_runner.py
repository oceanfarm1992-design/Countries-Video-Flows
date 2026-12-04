"""The cloud runner that replaces GitHub Actions (cloud/)."""
import json
import os
import shutil
import sys
import textwrap
from datetime import datetime, timezone

import pytest

sys.path.insert(0, os.path.join(os.path.dirname(__file__), "..", "cloud"))

import cron  # noqa: E402
import expressions as ex  # noqa: E402
import gh_shim  # noqa: E402
import gha  # noqa: E402
import git_shim  # noqa: E402
import state  # noqa: E402

def _working_bash():
    """A bash that runs scripts (on Windows, Git Bash; WSL's bash.exe may have no distro)."""
    if os.name == "nt":
        git = shutil.which("git")
        git_root = os.path.dirname(os.path.dirname(git)) if git else ""
        # usr\bin\bash.exe, not the bin\bash.exe launcher: the launcher puts Git's own
        # folders first on PATH, ahead of the runner's gh/git stand-ins.
        candidates = [os.path.join(git_root, "usr", "bin", "bash.exe"),
                      r"C:\Program Files\Git\usr\bin\bash.exe"]
    else:
        candidates = [shutil.which("bash")]
    return next((c for c in candidates if c and os.path.exists(c)), None)


BASH = _working_bash()
HAS_BASH = BASH is not None
if BASH:
    os.environ.setdefault("GHA_BASH", BASH)
    if os.name == "nt":  # MSYS coreutils (mkdir, date) sit next to its bash
        os.environ["PATH"] = os.path.dirname(BASH) + os.pathsep + os.environ["PATH"]


def ok():
    return "success"


# ---- expressions ----

def test_scheduled_run_posts_because_empty_input_is_not_true():
    ctx = {"inputs": {}, "github": {"event_name": "schedule"}}
    assert ex.evaluate("github.event_name != 'workflow_dispatch' || inputs.dry_run != true", ctx) is True
    assert ex.evaluate("inputs.dry_run != true", ctx) is True


def test_dispatched_dry_run_does_not_post():
    ctx = {"inputs": {"dry_run": True}, "github": {"event_name": "workflow_dispatch"}}
    assert ex.evaluate("github.event_name != 'workflow_dispatch' || inputs.dry_run != true", ctx) is False


def test_string_compare_ignores_case_and_and_or_return_operands():
    ctx = {"steps": {"gate": {"outputs": {"skip": "False"}}}}
    assert ex.evaluate("steps.gate.outputs.skip == 'false'", ctx) is True
    assert ex.evaluate("startsWith('long-preview', 'long') && 150 || 50", {}) == 150
    assert ex.evaluate("startsWith('collect', 'long') && 150 || 50", {}) == 50


def test_render_and_functions():
    ctx = {"github": {"event": {"inputs": {"stage": "produce"}}}, "vars": {}}
    assert ex.render("stage=${{ github.event.inputs.stage || 'collect' }}", ctx) == "stage=produce"
    assert ex.render("${{ vars.MISSING || '1.1' }}", ctx) == "1.1"
    assert ex.evaluate("contains('styletts2 rvc', 'rvc')", {}) is True
    assert ex.evaluate("format('{0}-{1}', 'a', 2)", {}) == "a-2"


def test_condition_adds_success_unless_a_status_function_is_used():
    failed = lambda: "failure"  # noqa: E731
    assert ex.condition("true", {}, failed) is False
    assert ex.condition("always() && true", {}, failed) is True
    assert ex.condition(None, {}, ok) is True
    assert ex.condition("${{ failure() }}", {}, failed) is True


# ---- cron ----

def test_cron_fields_and_steps():
    c = cron.Cron("23 6 */3 * *")
    assert c.matches(datetime(2026, 11, 28, 6, 23))       # day 28 = 1 + 3*9
    assert not c.matches(datetime(2026, 11, 27, 6, 23))
    sat = cron.Cron("41 * * * 6")
    assert sat.matches(datetime(2026, 11, 28, 14, 41))   # a Saturday
    assert not sat.matches(datetime(2026, 11, 27, 14, 41))


def test_cron_day_of_month_or_day_of_week_when_both_set():
    c = cron.Cron("0 0 1 * 1")
    assert c.matches(datetime(2026, 12, 1, 0, 0))   # the 1st (a Tuesday)
    assert c.matches(datetime(2026, 11, 30, 0, 0))  # a Monday


def test_fired_between_window():
    t0 = datetime(2026, 11, 28, 14, 35, tzinfo=timezone.utc)
    t1 = datetime(2026, 11, 28, 14, 45, tzinfo=timezone.utc)
    assert cron.fired_between("41 * * * 6", t0, t1)
    assert not cron.fired_between("47 * * * *", t0, t1)


# ---- workflow loading ----

def test_inputs_have_defaults_and_booleans():
    wf = {"on": {"workflow_dispatch": {"inputs": {"dry_run": {"type": "boolean", "default": True},
                                                   "country": {"default": ""}}}}}
    assert gha.dispatch_inputs(wf, {"dry_run": "false"}, "workflow_dispatch") == {"dry_run": False, "country": ""}
    assert gha.dispatch_inputs(wf, None, "schedule") == {}
    with pytest.raises(ValueError):
        gha.dispatch_inputs(wf, {"nope": 1}, "workflow_dispatch")


def test_real_workflows_parse_with_their_schedules():
    root = os.path.join(os.path.dirname(__file__), "..", ".github", "workflows")
    wf = gha.load_workflow(os.path.join(root, "weekly-report-card.yml"))
    assert gha.schedule_crons(wf) == ["41 * * * 6,0", "11 * * * 6,0"]
    for name in os.listdir(root):
        for expr in gha.schedule_crons(gha.load_workflow(os.path.join(root, name))):
            cron.Cron(expr)


def test_kv_file_parsing(tmp_path):
    p = tmp_path / "out"
    p.write_text("a=1\nb=x=y\nbody<<EOF\nline1\nline2\nEOF\n", encoding="utf-8")
    assert gha._parse_kv_file(str(p)) == {"a": "1", "b": "x=y", "body": "line1\nline2"}


# ---- running a job ----

WORKFLOW = """
name: demo
on:
  workflow_dispatch:
    inputs:
      dry_run: {type: boolean, default: true}
env:
  TOP: top
jobs:
  build:
    runs-on: ubuntu-latest
    timeout-minutes: 5
    steps:
      - uses: actions/checkout@v7
      - id: gate
        run: |
          echo "skip=false" >> "$GITHUB_OUTPUT"
          echo "SERIES=rankings" >> "$GITHUB_ENV"
      - name: uses the secret it was given
        env:
          KEY: ${{ secrets.API_KEY }}
        run: test "$KEY" = "s3cret" && test "$TOP" = "top" && test "$SERIES" = "rankings"
      - name: other steps never see secrets
        run: test -z "${API_KEY:-}"
      - id: flaky
        continue-on-error: true
        run: exit 3
      - name: post
        if: steps.gate.outputs.skip == 'false' && inputs.dry_run != true
        run: echo posted > posted.txt
      - name: summary
        if: always()
        run: echo "flaky=${{ steps.flaky.outcome }}" > summary.txt
"""


@pytest.mark.skipif(not HAS_BASH, reason="needs bash")
def test_run_job_end_to_end(tmp_path, monkeypatch):
    wf = tmp_path / "wf.yml"
    wf.write_text(WORKFLOW, encoding="utf-8")
    monkeypatch.setenv("API_KEY", "s3cret")
    spec = gha.RunSpec(workflow_path=str(wf), workspace=str(tmp_path), inputs={"dry_run": False},
                       secrets={"API_KEY": "s3cret"})
    result = gha.run_job(spec, {"actions/checkout": gha.noop_handler}, log=lambda s: None)
    assert result.status == "success", result
    assert (tmp_path / "posted.txt").exists()
    assert (tmp_path / "summary.txt").read_text().strip() == "flaky=failure"


@pytest.mark.skipif(not HAS_BASH, reason="needs bash")
def test_failed_step_skips_the_rest_but_not_always(tmp_path):
    wf = tmp_path / "wf.yml"
    wf.write_text(textwrap.dedent("""
        name: f
        on: workflow_dispatch
        jobs:
          j:
            steps:
              - run: exit 1
              - run: echo no > no.txt
              - if: always()
                run: echo yes > yes.txt
    """), encoding="utf-8")
    result = gha.run_job(gha.RunSpec(workflow_path=str(wf), workspace=str(tmp_path)), log=lambda s: None)
    assert result.status == "failure"
    assert not (tmp_path / "no.txt").exists() and (tmp_path / "yes.txt").exists()


def test_unknown_action_fails_its_step(tmp_path):
    wf = tmp_path / "wf.yml"
    wf.write_text("name: u\non: workflow_dispatch\njobs:\n  j:\n    steps:\n      - uses: someone/thing@v1\n",
                  encoding="utf-8")
    result = gha.run_job(gha.RunSpec(workflow_path=str(wf), workspace=str(tmp_path)), log=lambda s: None)
    assert result.status == "failure" and "someone/thing" in result.errors[0]


# ---- state overlay ----

def test_log_lines_from_overlapping_runs_are_both_kept():
    start = b"date,series\n2026-11-25,a\n"
    mine = start + b"2026-11-27,mine\n"
    stored = start + b"2026-11-27,theirs\n"
    assert state.merged_content(start, mine, stored) == stored + b"2026-11-27,mine\n"


def test_unchanged_file_is_not_written_and_rewritten_file_replaces():
    assert state.merged_content(b"x", b"x", b"y") is None
    assert state.merged_content(b'{"a":1}', b'{"a":2}', b'{"a":1}') == b'{"a":2}'
    assert state.merged_content(None, b"new", None) == b"new"


def test_overlay_round_trip(tmp_path):
    overlay, ws = tmp_path / "overlay", tmp_path / "ws"
    (overlay / "logs").mkdir(parents=True)
    (overlay / "logs" / "h.csv").write_text("a\n", encoding="utf-8")
    (ws / "logs").mkdir(parents=True)
    (ws / "logs" / "h.csv").write_text("old\n", encoding="utf-8")
    assert state.apply_overlay(str(overlay), str(ws)) == 1
    snap = state.snapshot(str(ws))
    (ws / "logs" / "h.csv").write_text("a\nb\n", encoding="utf-8")
    assert state.merge_back(str(overlay), str(ws), ["logs/h.csv"], snap) == ["logs/h.csv"]
    assert (overlay / "logs" / "h.csv").read_text(encoding="utf-8") == "a\nb\n"


# ---- a whole run through runner.run ----

POST_WORKFLOW = """
name: demo-post
on:
  schedule:
    - cron: "17 * * * *"
  workflow_dispatch:
    inputs:
      dry_run: {type: boolean, default: true}
jobs:
  build_and_post:
    steps:
      - uses: actions/checkout@v7
      - id: gate
        run: |
          python -c "import json,subprocess; print(subprocess.run(['gh','run','list','--status','in_progress','--json','workflowName'],capture_output=True,text=True).stdout)" > runs.json
          echo "skip=false" >> "$GITHUB_OUTPUT"
      - run: mkdir -p build && echo video > build/final.mp4
      - id: publish
        if: github.event_name != 'workflow_dispatch' || inputs.dry_run != true
        run: |
          TAG="demo-$(date -u +%Y%m%d-%H%M%S)"
          gh release create "$TAG" build/final.mp4 --title "$TAG" --notes "n" --latest=false
          echo "video_url=${MEDIA_BASE_URL:-https://github.com/${GITHUB_REPOSITORY}/releases/download}/${TAG}/final.mp4" >> "$GITHUB_OUTPUT"
      - uses: actions/upload-artifact@v7
        if: always() && inputs.dry_run == true
        with:
          name: dry-run-output
          path: |
            build/final.mp4
      - if: always() && (github.event_name != 'workflow_dispatch' || inputs.dry_run != true)
        run: |
          echo "2026-11-28,${{ steps.publish.outputs.video_url }}" >> logs/history_demo.csv
          git config user.name bot
          git add logs/history_demo.csv
          git commit -m log || echo nothing
          for i in 1 2 3; do git pull --rebase && git push && break || sleep 1; done
"""


@pytest.mark.skipif(not HAS_BASH, reason="needs bash")
@pytest.mark.parametrize("event,inputs,posts", [("schedule", None, True),
                                                ("workflow_dispatch", {"dry_run": True}, False)])
def test_runner_posts_logs_and_merges_state(tmp_path, monkeypatch, event, inputs, posts):
    import runner
    code = tmp_path / "code"
    (code / ".github" / "workflows").mkdir(parents=True)
    (code / ".github" / "workflows" / "demo.yml").write_text(POST_WORKFLOW, encoding="utf-8")
    (code / "logs").mkdir()
    (code / "logs" / "history_demo.csv").write_text("date,url\n", encoding="utf-8")
    store_dir = tmp_path / "store"
    monkeypatch.setenv("CLOUD_STORE", f"file:{store_dir}")
    store = gh_shim.FileStore(str(store_dir))
    paths = runner.RunPaths(str(code), str(tmp_path / "overlay"), str(tmp_path / "artifacts"),
                            str(tmp_path / "proposals"), str(tmp_path / "runs"))
    summary = runner.run("demo.yml", paths, event=event, inputs=inputs, secrets={}, variables={},
                         repository="o/r", store=store, extra_env={"MEDIA_BASE_URL": "https://media.example/t"},
                         log=lambda s: None)
    assert summary["status"] == "success", summary
    releases = store.get_all("release/")
    history = tmp_path / "overlay" / "logs" / "history_demo.csv"
    if posts:
        assert len(releases) == 1
        tag = next(iter(releases.values()))["tagName"]
        assert (store_dir / "media" / tag / "final.mp4").exists()
        assert history.read_text(encoding="utf-8") == f"date,url\n2026-11-28,https://media.example/t/{tag}/final.mp4\n"
        assert summary["state_written"] == ["logs/history_demo.csv"]
    else:
        assert releases == {} and not history.exists()
        assert summary["artifacts"] and os.path.exists(os.path.join(summary["artifacts"], "dry-run-output", "build", "final.mp4"))
    assert store.get_all("run/") == {}   # the run deregistered itself
    assert len(os.listdir(tmp_path / "runs")) == 2   # .log + .json


# ---- gh / git stand-ins ----

def test_gh_releases_runs_and_issues(tmp_path, capsys, monkeypatch):
    store = gh_shim.FileStore(str(tmp_path / "store"))
    video = tmp_path / "final.mp4"
    video.write_bytes(b"mp4")
    assert gh_shim.release_create(store, ["report-20261128-140000", str(video), "--title", "t",
                                          "--notes", "n", "--latest=false"]) == 0
    assert (tmp_path / "store" / "media" / "report-20261128-140000" / "final.mp4").exists()
    assert gh_shim.release_create(store, ["report-20261128-140000", str(video)]) == 1
    capsys.readouterr()
    gh_shim.release_list(store, ["--limit", "40", "--json", "publishedAt,tagName"])
    rows = json.loads(capsys.readouterr().out)
    assert rows[0]["tagName"] == "report-20261128-140000" and set(rows[0]) == {"publishedAt", "tagName"}

    gh_shim.register_run(store, "7", "weekly-report-card", "schedule")
    gh_shim.run_list(store, ["--status", "in_progress", "--json", "databaseId,workflowName,event"])
    assert json.loads(capsys.readouterr().out)[0]["workflowName"] == "weekly-report-card"
    gh_shim.finish_run(store, "7")
    gh_shim.run_list(store, ["--status", "in_progress", "--json", "databaseId"])
    assert json.loads(capsys.readouterr().out) == []

    body = tmp_path / "b.md"
    body.write_text("report", encoding="utf-8")
    gh_shim.issue_create(store, ["--title", "Rankings data refresh 2026-11-28", "--body-file", str(body)])
    capsys.readouterr()
    gh_shim.issue_list(store, ["--state", "open", "--search", 'in:title "Rankings data refresh"', "--json",
                               "number,title", "--jq",
                               '.[] | select(.title | startswith("Rankings data refresh")) | .number'])
    assert capsys.readouterr().out.strip() == "1"
    assert gh_shim.issue_close(store, ["1", "--reason", "not planned"]) == 0
    gh_shim.issue_list(store, ["--state", "open", "--json", "number", "--jq", "length"])
    assert capsys.readouterr().out.strip() == "0"


def test_gh_workflow_run_is_a_no_op_and_unknown_commands_fail(monkeypatch, tmp_path):
    monkeypatch.setenv("CLOUD_STORE", f"file:{tmp_path}")
    assert gh_shim.main(["workflow", "run", "x.yml"]) == 0
    assert gh_shim.main(["secret", "set", "X"]) == 1


def test_git_add_records_on_main_and_proposes_on_a_branch(tmp_path, monkeypatch):
    monkeypatch.chdir(tmp_path)
    monkeypatch.setenv("CLOUD_GIT_STATE", str(tmp_path / "gs"))
    (tmp_path / "config").mkdir()
    (tmp_path / "config" / "rankings_static.json").write_text("{}", encoding="utf-8")
    assert git_shim.main(["add", "logs/history.csv"]) == 0
    assert (tmp_path / "gs" / "added.txt").read_text(encoding="utf-8") == "logs/history.csv\n"
    git_shim.main(["checkout", "-b", "data-refresh/2026-11-28"])
    git_shim.main(["add", "config/rankings_static.json"])
    assert (tmp_path / "gs" / "proposals" / "data-refresh_2026-11-28" / "config" / "rankings_static.json").exists()
    assert (tmp_path / "gs" / "added.txt").read_text(encoding="utf-8") == "logs/history.csv\n"
    assert git_shim.main(["push", "-q", "origin", "HEAD:main"]) == 0


def test_usage_between_reports_cpu_cores_and_peak_memory():
    import runner
    usage = runner.usage_between((10.0, 300.0), (130.0, 2048.0), wall_seconds=60.0)
    assert usage == {"cpu_seconds": 120.0, "avg_cores": 2.0, "peak_memory_mb": 2048}


def test_usage_between_is_none_where_the_os_does_not_report_it():
    import runner
    assert runner.usage_between(None, None, wall_seconds=5.0) is None
