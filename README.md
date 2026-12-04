# Countries Video Flows

A fully automated pipeline that builds vertical (9:16) country-themed Shorts and posts
them to **YouTube**, **Facebook** and **TikTok** every day. The same workflows run on
either GitHub Actions or Modal (see [Two ways to run](#two-ways-to-run)). Narration uses
the channel owner's cloned voice (StyleTTS2).

## Two ways to run

The `.github/workflows/*.yml` files are the single description of every job. Pick **one**
of the two runners. Running both posts every video twice.

| | A. GitHub Actions | B. Modal (`cloud/`) |
|---|---|---|
| Good for | Forks; free for public repos | Heavy daily use without Actions limits (this channel since 2026-11-27) |
| Scheduling | The workflows' own `schedule:` lines | `dispatcher` reads those same lines every 5 minutes |
| Secrets | Repo secrets (table below) | Modal secret `world-videos` with the same names, plus `world-videos-youtube-main` / `-india` |
| Posted files | GitHub Release assets | The `media` web endpoint (`MEDIA_BASE_URL`) |
| State (`logs/`, caches) | Committed back to the repo | Volume `world-videos-state` |
| Cost | Free minutes | About 1¢ per Short, 3¢ per long video (Modal's $30 monthly credit covers it) |

**A. GitHub Actions.** Fork the repo, add the secrets below, enable Actions on the fork,
then start with a dry run (`workflow_dispatch`, `dry_run: true`). Nothing else is needed;
the `cloud/` folder is ignored.

**B. Modal.** Turn Actions off for the repo (Settings → Actions → Disable), then:

```bash
pip install modal && modal setup
modal secret create world-videos OPENAI_API_KEY=... BUFFER_API_KEY=...   # the SECRET_NAMES in cloud/modal_app.py
python scripts/authorize_youtube_modal.py --channel main                 # and --channel india
modal volume put voice-reference <your voice_ref folder> /voice_ref      # your own voice reference
CLOUD_REPOSITORY=<owner>/<repo> VOICE_ENGINE_SRC=<voice engine clone> modal deploy cloud/modal_app.py
modal run cloud/modal_app.py::trigger --workflow weekly-report-card.yml --inputs '{"dry_run": true, "force_run": true}'
modal run cloud/modal_app.py::pause --no-on                              # start the schedule (paused after the first deploy)
```

`cloud/gha.py` runs the workflow steps and `${{ }}` expressions, and stand-ins replace
`gh` (releases, issues, run list) and `git` (commits go to the state volume). The scripts
check `CLOUD_RUNNER` and `MEDIA_BASE_URL`, and behave as before on GitHub.

To switch from B back to A: pause Modal (`modal run cloud/modal_app.py::pause`), copy
the state volume's `overlay/` (logs and caches) into the repo and commit it, then
re-enable Actions.

## Series

| Workflow | Series | Posts |
|---|---|---|
| `daily-comparison-short.yml` | Country vs country, real World Bank stats | its turn in the Short rotation |
| `daily-rankings-short.yml` | Top-8 countdown of one metric (live World Bank data + curated indices in `config/rankings_static.json`) | its turn in the Short rotation |
| `daily-rotating-short.yml` | Rotates 6 series: `country`, `hook`, `trending`, `geography`, `worlddata`, `worst` (cycled by `scripts/daily_variation.py`, each series once every 6 rotating turns) | its turn in the Short rotation |
| `ci.yml` | Installs pinned deps and runs `tests/`; gates Dependabot auto-merge | - |
| `longform-video.yml` | 8+ min 16:9 video every 3 days on YouTube + Facebook, rotating A (top-20 ranking explained), B (bar-chart race), D (weekly recap). Only A is built so far; B/D days fall back to A | 1 every 3 days |
| `weekly-bar-race.yml` | Top-10 bar-chart race Short from the saved World Bank history | its turn in the Short rotation |
| `weekly-report-card.yml` | Country Report Card, one country graded A to F | Saturdays (Sunday if Saturday is a long-video day) |

**One world video a day** (since 2026-12-02, `world_post_for` in `scripts/daily_variation.py`):
every third day is the long video's day and no Short posts; Saturday is the Report Card
(Sunday when Saturday is a long-video day); every other day posts one Short, taking turns
through comparison, rankings, rotating and the bar race. Each series' own rotation advances
one step per post. `post_gate.py` also refuses a second world video on the same (UTC) day.
Before: one Short a day plus the long video, races and report card on top (from
2026-10-30); 3 Shorts/day plus a long video every 2 days before that; 5 Shorts/day before
2026-10-03. Preview the plan with `python scripts/daily_variation.py`.

## Schedule

Each video workflow ticks hourly, but GitHub drops or delays many scheduled runs, so the
gate step posts a slot once its target hour has passed and it isn't posted yet. On days
that aren't its turn, a Short workflow skips. Each series keeps its own target-hour lane
(Dubai time): comparison 04-07, rankings 08-11, rotating 15-18. `scripts/post_gate.py`
also requires at least 100 minutes between any two posts, waits while another video
workflow is mid-build, and blocks posting from 23:50 to 01:00 Dubai.

## Long-form (format A)

`generate_longform_rankings.py` picks a World Bank metric (only those have the yearly
history a 10-minute video needs), skips any metric a Short covered in the past week, and
builds the narration only from real numbers: value, rank, ties, the decade change, the
rank ten years earlier, and the peak year. GPT phrases it; a strict fact-check rejects
any claim the data doesn't support, and a data-only template is the fallback.
`longform_tts.py` voices each segment with one locked engine, so timings and chapters
are exact. `render_longform_rankings.py` draws 16:9 cards over each country's footage,
and `assemble_long_video.py` builds the video, writes chapter timestamps and refuses
anything under 8:00.

## Pipeline

1. `generate_*_script.py`: narration and on-screen beats. GPT-4o-mini writes it,
   `fact_check.py` reviews it (against the real data for comparison/rankings), and a
   template built only from fetched numbers is used if the check fails.
2. `fetch_footage.py` (Pexels, then Pixabay, then generated animation) or a series
   renderer (`render_geography_map.py`, `render_worlddata_graphics.py`,
   `render_comparison_graphics.py`, `render_rankings_graphics.py`).
3. `generate_tts.py`: StyleTTS2 cloned voice, falling back to Kokoro, then Piper.
4. `generate_captions.py`, `generate_music.py`, `generate_intro.py`, `assemble_video.py`.
5. The video is uploaded as a GitHub Release asset (its public URL is what Buffer posts
   from, so the repo must stay public), then `post_buffer.py` (Facebook + TikTok) and
   `post_youtube.py`. If any platform fails, the run is marked failed.
6. A row is appended to `logs/history_<series>.csv`:
   date, title, identifier, Buffer outcome, YouTube outcome.

Repeats: a rankings Short skips any metric it posted in the last 90 days, and a curated
index whose Top 8 is exactly what it already posted (the data fingerprint is the 6th
column of `logs/history_rankings.csv`); if everything is a repeat it posts the first
one anyway. A long-form metric doesn't come back within 45 days.

Numbers are never invented: every figure comes from a live fetch or a curated snapshot
with a named source. Ties use competition ranking, and stale live data is dropped.

## Required secrets

| Secret | Used for |
|---|---|
| `OPENAI_API_KEY` | Narration, fact-check, captions |
| `VOICE_REPO_PAT` | Fetching the private voice reference sample |
| `BUFFER_API_KEY`, `BUFFER_ORG_ID`, `BUFFER_FACEBOOK_CHANNEL_ID`, `BUFFER_TIKTOK_CHANNEL_ID` | Facebook + TikTok posting |
| `YOUTUBE_CLIENT_ID`, `YOUTUBE_CLIENT_SECRET`, `YOUTUBE_REFRESH_TOKEN` | YouTube upload |
| `PEXELS_API_KEY`, `PIXABAY_API_KEY` | Stock footage (optional) |
| `NEWS_API_KEY` | Headlines for the trending series |
| `MAIN_FACEBOOK_PAGE_ID`, `MAIN_FACEBOOK_PAGE_TOKEN` | Optional: post Facebook straight to the Page (Buffer then only posts TikTok) |

## Manual runs

Every workflow has `workflow_dispatch`. `dry_run` defaults to **true** (builds the video
and uploads it as an artifact, posts nothing). `force_run` skips the hour gate. The
rotating workflow also accepts `series` and `country_index`; comparison accepts
`index_a`/`index_b`; rankings accepts `metric_id`.

## Local development

```bash
pip install torch==2.8.0+cpu torchaudio==2.8.0+cpu --index-url https://download.pytorch.org/whl/cpu
pip install -r requirements.txt pytest
python -m pytest tests          # offline smoke tests
python scripts/fetch_rankings_stats.py hdi --top 8
python scripts/daily_variation.py   # upcoming rotating slots
```

Output of a local build lands in `build/` (`build/final.mp4`).

## Maintenance

- `config/rankings_static.json` holds the curated indices. Every 3 days (the 1st, 4th,
  7th, ... of each month) `refresh-rankings-data.yml` re-reads their source pages, pushes
  any changes to a `data-refresh/<date>` branch and opens an issue listing every changed
  number with a link to the exact source revision; a new issue closes earlier open ones as
  superseded. Check the numbers, then open the pull request from the link in the issue. Global Firepower (military strength) isn't covered and stays manual;
  runs log a warning once `_last_refreshed` is over 400 days old.
- `config/rankings_metrics.json` and `config/countries.json` drive date-based rotations,
  so only append to them. Appending still moves the hook and geography offsets by one and
  reshuffles the comparison pairs (the schedules depend on the list length); inserting or
  reordering shifts every series much more.
- `scripts/build_geo_assets.py` regenerates the geography map masks offline whenever a
  country is added.
