#!/usr/bin/env python3
"""
Stage 3: generate a voiceover WAV from the script text.

Engines, tried in order (first available wins unless --engine forces one):
  0. voiceclone -- the owner's voice engine (StyleTTS2 in the "storyteller" speaking
     style + RVC conversion with a model trained on the owner's voice). Installed by
     the workflow step `uses: oceanfarm1992-design/styletts2-voice-clone`; every
     engine below is a fallback if it is missing or fails.
  1. StyleTTS2 (MIT license) — clones the channel owner's own voice from a private
     reference sample (fetched at runtime via VOICE_REPO_PAT, never stored in this
     repo). Primary voice across every series when that secret is available.
  2. Kokoro-82M (https://huggingface.co/hexgrad/Kokoro-82M) — open-weights neural
     TTS, runs fully offline once its checkpoint is cached, no API key or per-run
     cost. Voice fixed to am_fenrir (deep male). Fallback if StyleTTS2 fails to
     load (e.g. VOICE_REPO_PAT not set, or the clone step errors).
  3. Piper (https://github.com/rhasspy/piper) — fast, fully-offline neural TTS,
     no API key needed. Voice models are downloaded once from HuggingFace and
     cached in ./voices/. Fallback if Kokoro also fails to load.
  4. espeak-ng — apt-installable on Ubuntu runners, always works, worst quality.
     Last-resort so the daily pipeline never fails outright.

OpenAI TTS (gpt-4o-mini-tts) is still supported via --engine openai for manual use,
but is no longer in the default auto chain.

Output: build/voice.wav

Usage:
    python scripts/generate_tts.py
    python scripts/generate_tts.py --config config/countries.json
    python scripts/generate_tts.py --engine styletts2
    python scripts/generate_tts.py --engine kokoro --voice am_fenrir
    python scripts/generate_tts.py --engine piper --voice en_US-ryan-high
    python scripts/generate_tts.py --engine espeak
"""
import argparse
import json
import os
import re
import subprocess
import sys

import requests

from spoken_text import to_spoken

OPENAI_AVAILABLE = False
try:
    from openai import OpenAI
    OPENAI_AVAILABLE = True
except ImportError:
    pass

_KOKORO_PIPELINE = None
_KOKORO_LANG = None
_STYLETTS2_MODEL = None
_VOICE_REF_PATH = None

VOICE_REF_CACHE = "build/.voice_reference.mp3"
VOICE_REF_REPO = "oceanfarm1992-design/voice-reference-audio"
VOICE_REF_FILE = "reference_voice.mp3"

# HuggingFace raw file base for piper voices.
# Path layout: <lang>/<lang_region>/<name>/<quality>/<voice>.onnx[.json]
HF_BASE = "https://huggingface.co/rhasspy/piper-voices/resolve/main"
VOICE_PATHS = {
    "en_US-lessac-medium": "en/en_US/lessac/medium/en_US-lessac-medium.onnx",
    "en_US-amy-medium": "en/en_US/amy/medium/en_US-amy-medium.onnx",
    "en_US-ryan-high": "en/en_US/ryan/high/en_US-ryan-high.onnx",
}

HEADERS = {"User-Agent": "yt-shorts-generator/1.0"}

# StyleTTS2's phonemizer (gruut) mis-parses these specific country names as
# compound words and stamps TWO primary stresses into one word (e.g. Myanmar ->
# /mjˈɑnmˈɑɹ/ instead of one stressed syllable) -- audibly a broken mid-word
# pause/"double emphasis", not a natural pronunciation. Confirmed by scanning
# all 195 country names in config/countries.json through gruut directly and
# checking for 2+ primary-stress markers within a single (non-hyphenated) word;
# these 4 were the only hits. Applied ONLY to the TTS input text -- captions,
# titles, and hooks keep the correctly-spelled country name; only what the
# speech engine hears changes. Word-boundary-matched, case-sensitive.
PRONUNCIATION_FIXUPS = {
    # Each respelling was read aloud by the voice (default style, no RVC) and transcribed back;
    # only ones heard as the real name are kept (2026-11-14, scripts/pron_candidates.json run).
    "Myanmar": "Myanmahr",
    "Luxembourg": "Luxemborg",
    "Taiwan": "Tiwan",
    "Czechia": "Chekia",
    "Gabon": "Gabohn",
    "Nauru": "Nah-oo-roo",
    "Uganda": "Yoogandah",
    "Vanuatu": "Vah-noo-ah-too",
    "Guinea-Bissau": "Guinea Bissow",
    "Timor-Leste": "Timor Leste",
    "Côte d'Ivoire": "Coat Divwahr",
    "Cote d'Ivoire": "Coat Divwahr",
    "São Tomé and Príncipe": "Sao Tomay and Preensipay",
    "Sao Tome and Principe": "Sao Tomay and Preensipay",
    # India channel places
    "Gurez": "Goorez",
    "Tawang": "Tah-wang",
    "Mawlynnong": "Maw-lin-nong",
    "Dholavira": "Dho-la-vee-ra",
    "Ladakh": "Lah-dahk",
    "Loktak": "Loke-tak",
    "Uttarakhand": "Oo-ta-ra-khand",
    "Spiti": "Speetee",
    "Meghalaya": "Megha-laya",
    # Report card grades: a bare capital A is read as the word "a" (heard as "grade 8" on
    # 2026-11-26) and "ay" as "I"; "aey" was heard as "A" every time. Other letters read fine.
    "Grade A": "Grade aey",
    "grade A": "grade aey",
    # heard as "missiles"; "meazles" was heard as "measles" (2026-11-26)
    "measles": "meazles",
    "Measles": "Meazles",
}


def apply_pronunciation_fixups(text):
    for wrong, fixed in PRONUNCIATION_FIXUPS.items():
        text = re.sub(rf"\b{re.escape(wrong)}\b", fixed, text)
    return to_spoken(text)  # "$997 billion" etc.: forms the phonemizer would drop


# --------------------------------------------------------------------------- OpenAI
def run_openai_tts(text, out_wav, model, voice, instructions=None):
    api_key = os.environ.get("OPENAI_API_KEY", "").strip()
    if not api_key:
        raise RuntimeError("OPENAI_API_KEY is not set.")
    if not OPENAI_AVAILABLE:
        raise RuntimeError("openai package not installed.")

    client = OpenAI(api_key=api_key)
    kwargs = dict(model=model, voice=voice, input=text, response_format="wav")
    if instructions:
        kwargs["instructions"] = instructions
    print(f"[generate_tts] calling OpenAI TTS ({model}, voice={voice}) ...")
    with client.audio.speech.with_streaming_response.create(**kwargs) as response:
        response.stream_to_file(out_wav)


# ---------------------------------------------------------------------------- Kokoro
def _get_kokoro_pipeline(lang_code):
    """Load Kokoro-82M once and reuse it across the narration + intro-line calls
    in the same run — construction downloads/loads the model and is by far the
    slowest part (10s+), so paying that cost twice per video would be wasteful."""
    global _KOKORO_PIPELINE, _KOKORO_LANG
    if _KOKORO_PIPELINE is None or _KOKORO_LANG != lang_code:
        from kokoro import KPipeline
        print("[generate_tts] loading Kokoro-82M ...")
        _KOKORO_PIPELINE = KPipeline(lang_code=lang_code)
        _KOKORO_LANG = lang_code
    return _KOKORO_PIPELINE


def run_kokoro(text, out_wav, voice, lang_code="a"):
    import numpy as np
    import soundfile as sf

    pipeline = _get_kokoro_pipeline(lang_code)
    print(f"[generate_tts] calling Kokoro TTS (voice={voice}) ...")
    chunks = [audio for _, _, audio in pipeline(text, voice=voice)]
    full = np.concatenate(chunks) if len(chunks) > 1 else chunks[0]
    sf.write(out_wav, full, 24000)


# ------------------------------------------------------------------------- StyleTTS2
def _local_voice_file(name):
    """Path of `name` in VOICE_REF_DIR (the private voice folder mounted in the cloud
    runner, replacing the GitHub repo), or None when that folder isn't set."""
    root = os.environ.get("VOICE_REF_DIR", "").strip()
    if not root:
        return None
    path = os.path.join(root, name)
    if not os.path.isfile(path):
        raise RuntimeError(f"{name} is missing from VOICE_REF_DIR")
    return path


def _fetch_voice_reference(cache_path=VOICE_REF_CACHE):
    """Download the private reference voice clip at runtime via a fine-grained,
    read-only PAT scoped to a separate private repo. Never committed anywhere —
    the clip is personal and this repo is public."""
    global _VOICE_REF_PATH
    if _VOICE_REF_PATH and os.path.exists(_VOICE_REF_PATH):
        return _VOICE_REF_PATH
    local = _local_voice_file(VOICE_REF_FILE)
    if local:
        _VOICE_REF_PATH = local
        return local
    pat = os.environ.get("VOICE_REPO_PAT", "").strip()
    if not pat:
        raise RuntimeError("VOICE_REPO_PAT is not set — cannot fetch the cloned-voice reference sample.")
    url = f"https://api.github.com/repos/{VOICE_REF_REPO}/contents/{VOICE_REF_FILE}"
    headers = {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github.raw+json"}
    resp = requests.get(url, headers=headers, timeout=60)
    resp.raise_for_status()
    os.makedirs(os.path.dirname(cache_path) or ".", exist_ok=True)
    with open(cache_path, "wb") as f:
        f.write(resp.content)
    _VOICE_REF_PATH = cache_path
    return cache_path


# Speaking style from the private voice repo's profile.json (styles -> <name> -> en):
# the voice keeps the reference sample's timbre and takes pacing/intonation from the
# style's clip. Set VOICE_STYLE to another style name, or "default" for none.
VOICE_STYLE = os.environ.get("VOICE_STYLE", "").strip() or "storyteller"


# ------------------------------------------------------------------------ voiceclone
# Long-form narrates segment by segment: a segment whose RVC step failed would sound
# like a different person mid-video, so longform_tts.py makes RVC failure fail the engine.
REQUIRE_RVC = False
# VOICE_RVC=off skips the voice-conversion step: the raw StyleTTS2 clone. The India channel uses
# it because the owner judged that voice more mature than the RVC output (2026-11-14).
VOICE_RVC = os.environ.get("VOICE_RVC", "").strip().lower()


def rvc_mode():
    """'off' when VOICE_RVC=off, else 'on' for a locked-voice (long-form) run, else 'auto'."""
    if VOICE_RVC == "off":
        return "off"
    return "on" if REQUIRE_RVC else "auto"


# StyleTTS2 reads at most 512 phonetic symbols per call, and numbers multiply them: "$314 billion"
# is "three hundred and fourteen billion dollars" (~2.3 symbols per written character). Groups are
# packed by their measured phonetic length, with room for punctuation and stress marks.
VOICECLONE_MAX_IPA = 400
JOIN_GAP_SECONDS = 0.15


def _ipa_len(text):
    """Phonetic length of `text` as StyleTTS2 sees it (gruut, as its phonemizer), or an
    estimate when gruut is unavailable."""
    try:
        from gruut import sentences
        return sum(len(" ".join("".join(w.phonemes or []) for w in sent)) + 1
                   for sent in sentences(text, lang="en-us"))
    except Exception:  # noqa: BLE001 -- estimate rather than fail
        return int(len(text) * 2.4)


def _pack_for_voiceclone(text, limit=VOICECLONE_MAX_IPA, measure=None):
    """Whole sentences packed into groups whose phonetic length stays under `limit`; a single
    over-long sentence is split at its commas/semicolons."""
    measure = measure or _ipa_len
    pieces = []  # (text, phonetic length), each sentence measured once -- gruut is slow
    for sent in re.split(r"(?<=[.!?])\s+", text.strip()):
        if not sent:
            continue
        n = measure(sent)
        if n <= limit:
            pieces.append((sent, n))
            continue
        current, cur_n = "", 0
        for part in re.split(r"(?<=[,;])\s+", sent):
            pn = measure(part)
            if current and cur_n + 1 + pn > limit:
                pieces.append((current, cur_n))
                current, cur_n = part, pn
            else:
                current, cur_n = f"{current} {part}".strip(), (cur_n + 1 + pn if current else pn)
        if current:
            pieces.append((current, cur_n))
    groups = []  # [text, phonetic length]; lengths add up (+1 for the joining space)
    for piece, n in pieces:
        if groups and groups[-1][1] + 1 + n <= limit:
            groups[-1] = [groups[-1][0] + " " + piece, groups[-1][1] + 1 + n]
        else:
            groups.append([piece, n])
    return [g for g, _ in groups]


def _join_wavs(parts, out_wav):
    """Concatenate same-rate WAVs with a short natural pause, then delete the parts."""
    import numpy as np
    import soundfile as sf

    audio, rate = [], None
    for path in parts:
        data, sr = sf.read(path, dtype="float32", always_2d=False)
        if rate is None:
            rate = sr
        elif sr != rate:
            raise RuntimeError(f"voice parts differ in sample rate ({sr} vs {rate})")
        if audio:
            audio.append(np.zeros(int(rate * JOIN_GAP_SECONDS), dtype="float32"))
        audio.append(data if data.ndim == 1 else data.mean(axis=1))
    sf.write(out_wav, np.concatenate(audio), rate)
    for path in parts:
        os.remove(path)


def run_voiceclone(text, out_wav):
    """The channel owner's voice engine (oceanfarm1992-design/styletts2-voice-clone,
    installed by the workflow's `voiceclone` step): StyleTTS2 in the profile's speaking
    style, then RVC voice conversion with the model trained on the owner's own voice --
    the step that makes it sound like them rather than a generic clone. Raises if the
    package isn't installed or no cloned voice came out, so synth() moves on."""
    from voiceclone import synthesize

    # One call reads at most ~512 phonemes: a long-form chart segment ("one point six eight
    # trillion dollars" x 8) overflowed it and the whole video fell back to the plain clone
    # (2026-11-14). Long text is read in packed sentence groups and joined.
    chunks = _pack_for_voiceclone(text)
    parts = [out_wav if len(chunks) == 1 else f"{out_wav}.part{i}.wav" for i in range(len(chunks))]
    # engine="styletts2": its stock-voice fallbacks would be rejected below anyway, so
    # don't spend minutes on them -- the plain clone in this file is the next step.
    for chunk, part in zip(chunks, parts):
        used = synthesize(chunk, part, engine="styletts2", language="en", style=VOICE_STYLE,
                          voice_ref_repo=VOICE_REF_REPO, rvc=rvc_mode())
        if not used.startswith("styletts2"):
            break
    if len(chunks) > 1 and used.startswith("styletts2"):
        _join_wavs(parts, out_wav)
    print(f"[generate_tts] voiceclone engine: {used} (style={VOICE_STYLE})")
    if not used.startswith("styletts2"):
        raise RuntimeError(f"voiceclone fell back to a stock voice ({used})")
    if rvc_mode() != "off" and not used.endswith("+rvc"):
        print("::warning::voice conversion (RVC) failed -- narration is the plain StyleTTS2 clone")
_VOICE_KWARGS = None


def _fetch_repo_file(name, cache_dir="build/.voice_refs"):
    """Download one file from the private voice repo (same read-only PAT)."""
    local = _local_voice_file(name)
    if local:
        return local
    pat = os.environ.get("VOICE_REPO_PAT", "").strip()
    if not pat:
        raise RuntimeError("VOICE_REPO_PAT is not set — cannot fetch voice reference files.")
    url = f"https://api.github.com/repos/{VOICE_REF_REPO}/contents/{name}"
    headers = {"Authorization": f"Bearer {pat}", "Accept": "application/vnd.github.raw+json"}
    resp = requests.get(url, headers=headers, timeout=60)
    resp.raise_for_status()
    dest = os.path.join(cache_dir, name)
    os.makedirs(os.path.dirname(dest), exist_ok=True)
    with open(dest, "wb") as f:
        f.write(resp.content)
    return dest


def _voice_kwargs(model, ref_path):
    """model.inference() arguments that select the voice (+ style). If the style can't be
    loaded this falls back to the plain cloned voice, never to a different voice."""
    global _VOICE_KWARGS
    if _VOICE_KWARGS is None:
        _VOICE_KWARGS = {"target_voice_path": ref_path}
        try:
            import json

            import torch

            with open(_fetch_repo_file("profile.json"), encoding="utf-8") as f:
                block = json.load(f)["styles"][VOICE_STYLE]["en"]
            clip = block.get("style")
            if clip:
                voice = model.compute_style(ref_path)
                style = model.compute_style(_fetch_repo_file(clip))
                _VOICE_KWARGS = {
                    "ref_s": torch.cat([voice[:, :128], style[:, 128:]], dim=1),
                    "beta": block.get("beta", 0.0),
                    "embedding_scale": block.get("embedding_scale", 1.0),
                }
                print(f"[generate_tts] speaking style: {VOICE_STYLE}")
        except Exception as exc:  # noqa: BLE001
            print(f"[generate_tts] style '{VOICE_STYLE}' unavailable ({type(exc).__name__}: {exc}); "
                  "using the plain cloned voice", file=sys.stderr)
    return _VOICE_KWARGS


def _get_styletts2_model():
    global _STYLETTS2_MODEL
    if _STYLETTS2_MODEL is None:
        import functools

        import nltk
        import torch

        # styletts2's TextCleaner debug-prints raw phoneme text (including rare IPA
        # characters) on any symbol outside its vocabulary — harmless on Linux CI
        # (UTF-8 locale) but crashes on Windows consoles (cp1252). Widen stdout
        # defensively so local runs behave the same as CI.
        sys.stdout.reconfigure(encoding="utf-8", errors="replace")

        # styletts2's bundled checkpoint loader calls torch.load() without
        # weights_only=False. PyTorch >=2.6 defaults weights_only=True, which
        # rejects this (older, trusted, official StyleTTS2/LibriTTS) checkpoint
        # format. Patch the default rather than editing the installed package.
        torch.load = functools.partial(torch.load, weights_only=False)
        nltk.download("punkt_tab", quiet=True)

        from styletts2.tts import StyleTTS2

        print("[generate_tts] loading StyleTTS2 (cloned voice) ...")
        _STYLETTS2_MODEL = StyleTTS2()
    return _STYLETTS2_MODEL


# StyleTTS2's text encoder is a BERT-style transformer with a hard 512-token
# phoneme-sequence limit. A single long call can exceed that well before its
# raw character count looks dangerous -- currency/percentage figures ("$1,362",
# "94.7%") expand to far more phonemes than their character count suggests
# (observed: a 55-word, ~350-character comparison-series narration -- dense
# with those figures -- phonemized to 651 tokens and crashed with a tensor
# size mismatch, silently falling back to the Kokoro voice instead of the
# cloned one). Chunking below keeps every single call comfortably under the
# limit for ANY narration style, not just number-heavy ones.
MAX_CHARS_PER_STYLETTS2_CALL = 220


def _split_for_styletts2(text, limit=None):
    """Split `text` into chunks safe for one StyleTTS2 call each: whole sentences,
    packed together up to the limit; an unusually long single sentence is split on
    its clause commas. Packing matters -- one call per short sentence comes out
    ~40% slower and drawn out, with dead air between sentences (measured
    2026-11-13: the same 5 sentences took 15.3 s one by one, 11.0 s together)."""
    limit = limit or MAX_CHARS_PER_STYLETTS2_CALL
    sentences = re.split(r"(?<=[.!?])\s+", text.strip())
    chunks = []
    for sent in sentences:
        if not sent:
            continue
        if len(sent) <= limit:
            if chunks and len(chunks[-1]) + 1 + len(sent) <= limit:
                chunks[-1] += " " + sent
            else:
                chunks.append(sent)
            continue
        parts = sent.split(", ")
        current = ""
        for i, part in enumerate(parts):
            piece = part if i == 0 else ", " + part
            if current and len(current) + len(piece) > limit:
                chunks.append(current)
                current = part
            else:
                current += piece
        if current:
            chunks.append(current)
    return chunks or [text]


def run_styletts2(text, out_wav):
    ref_path = _fetch_voice_reference()
    model = _get_styletts2_model()
    chunks = _split_for_styletts2(text)
    print(f"[generate_tts] calling StyleTTS2 (cloned voice) -- {len(chunks)} chunk(s) ...")

    if len(chunks) == 1:
        model.inference(chunks[0], **_voice_kwargs(model, ref_path), output_wav_file=out_wav)
        return

    import numpy as np
    import soundfile as sf

    tmp_dir = os.path.dirname(out_wav) or "."
    pieces, sr = [], None
    for i, chunk in enumerate(chunks):
        tmp_wav = os.path.join(tmp_dir, f".styletts2_chunk{i}.wav")
        model.inference(chunk, **_voice_kwargs(model, ref_path), output_wav_file=tmp_wav)
        audio, file_sr = sf.read(tmp_wav)
        sr = sr or file_sr
        pieces.append(audio)
        os.remove(tmp_wav)

    # A short gap between chunks -- they were split at sentence/clause
    # boundaries, so this reads as a natural pause rather than a splice.
    gap = np.zeros(int(0.25 * sr), dtype=pieces[0].dtype)
    combined = pieces[0]
    for p in pieces[1:]:
        combined = np.concatenate([combined, gap, p])
    sf.write(out_wav, combined, sr)


# ----------------------------------------------------------------------------- Piper
def download(url, dest):
    if os.path.exists(dest) and os.path.getsize(dest) > 0:
        return
    print(f"[generate_tts] downloading {url}")
    with requests.get(url, headers=HEADERS, stream=True, timeout=300) as r:
        r.raise_for_status()
        with open(dest, "wb") as f:
            for chunk in r.iter_content(chunk_size=1 << 20):
                f.write(chunk)


def ensure_voice(voice, voices_dir):
    if voice not in VOICE_PATHS:
        raise SystemExit(f"Unknown voice '{voice}'. Known: {list(VOICE_PATHS)}")
    os.makedirs(voices_dir, exist_ok=True)
    onnx_rel = VOICE_PATHS[voice]
    onnx_path = os.path.join(voices_dir, os.path.basename(onnx_rel))
    json_path = onnx_path + ".json"
    download(f"{HF_BASE}/{onnx_rel}", onnx_path)
    download(f"{HF_BASE}/{onnx_rel}.json", json_path)
    return onnx_path


def run_piper(text, onnx_path, out_wav, length_scale=1.0, sentence_silence=0.3):
    cmd = [
        "piper", "--model", onnx_path, "--output_file", out_wav,
        "--length_scale", str(length_scale),
        "--sentence_silence", str(sentence_silence),
    ]
    print(f"[generate_tts] running: {' '.join(cmd)}")
    proc = subprocess.run(cmd, input=text.encode("utf-8"), capture_output=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr.decode("utf-8", "replace"))
        raise SystemExit(f"piper failed with code {proc.returncode}")


# ---------------------------------------------------------------------------- espeak
def run_espeak(text, out_wav):
    cmd = ["espeak-ng", "-v", "en-us+m3", "-s", "135", "-p", "45", "-g", "6",
           "-w", out_wav, text]
    print("[generate_tts] fallback espeak-ng")
    proc = subprocess.run(cmd, capture_output=True)
    if proc.returncode != 0:
        sys.stderr.write(proc.stderr.decode("utf-8", "replace"))
        raise SystemExit(f"espeak-ng failed with code {proc.returncode}")


def synth(text, out, engines, openai_model, openai_voice, instructions,
          piper_voice, voices_dir, kokoro_voice, kokoro_lang):
    """Synthesize `text` to `out`, trying each engine in order until one succeeds."""
    os.makedirs(os.path.dirname(out) or ".", exist_ok=True)
    last_error = None
    for engine in engines:
        try:
            if engine == "voiceclone":
                run_voiceclone(text, out)
            elif engine == "styletts2":
                run_styletts2(text, out)
            elif engine == "kokoro":
                run_kokoro(text, out, kokoro_voice, kokoro_lang)
            elif engine == "openai":
                run_openai_tts(text, out, openai_model, openai_voice, instructions)
            elif engine == "piper":
                onnx_path = ensure_voice(piper_voice, voices_dir)
                run_piper(text, onnx_path, out)
            elif engine == "espeak":
                run_espeak(text, out)
            if os.path.exists(out) and os.path.getsize(out) > 0:
                print(f"[generate_tts] wrote {out} (engine={engine})")
                return
        except Exception as exc:  # noqa: BLE001 — try the next engine
            last_error = exc
            print(f"[generate_tts] {engine} failed: {type(exc).__name__}: {exc}", file=sys.stderr)
    raise SystemExit(f"All TTS engines failed. Last error: {last_error}")


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--script", default="build/script.txt")
    ap.add_argument("--out", default="build/voice.wav")
    ap.add_argument("--config", default="config/countries.json")
    ap.add_argument("--engine", choices=["auto", "voiceclone", "styletts2", "kokoro", "openai", "piper", "espeak"], default="auto",
                    help="auto tries voiceclone (StyleTTS2 + RVC, the owner's voice), then plain "
                         "StyleTTS2, then Kokoro, then Piper, then espeak-ng.")
    ap.add_argument("--voice", default=None,
                    help="Override the Kokoro voice name (config's tts.kokoro_voice otherwise).")
    ap.add_argument("--voices-dir", default="voices")
    ap.add_argument("--fallback", choices=["espeak"], default=None,
                    help="Deprecated alias for --engine espeak.")
    ap.add_argument("--intro-json", default="build/script.json",
                    help="If it has an 'intro_line', also render it to --intro-out "
                         "(the spoken opening over the globe zoom).")
    ap.add_argument("--intro-out", default="build/intro_voice.wav")
    args = ap.parse_args()

    if args.fallback == "espeak":
        args.engine = "espeak"

    with open(args.script, encoding="utf-8") as f:
        text = f.read().strip()

    tts_cfg = {}
    if os.path.exists(args.config):
        with open(args.config, encoding="utf-8") as f:
            tts_cfg = json.load(f).get("tts", {})

    kokoro_voice = args.voice or tts_cfg.get("kokoro_voice", "am_fenrir")
    kokoro_lang = tts_cfg.get("kokoro_lang", "a")
    piper_voice = tts_cfg.get("piper_voice", "en_US-amy-medium")
    openai_model = tts_cfg.get("openai_model", "gpt-4o-mini-tts")
    openai_voice = tts_cfg.get("openai_voice", "marin")
    instructions = tts_cfg.get("instructions")
    engines = [args.engine] if args.engine != "auto" else ["voiceclone", "styletts2", "kokoro", "piper", "espeak"]

    common = dict(engines=engines, openai_model=openai_model, openai_voice=openai_voice,
                  instructions=instructions, piper_voice=piper_voice, voices_dir=args.voices_dir,
                  kokoro_voice=kokoro_voice, kokoro_lang=kokoro_lang)

    # main narration
    synth(apply_pronunciation_fixups(text), args.out, **common)

    # intro announcement (best-effort; a failure here shouldn't break the run)
    if args.intro_json and os.path.exists(args.intro_json):
        try:
            with open(args.intro_json, encoding="utf-8") as f:
                intro_line = (json.load(f).get("intro_line") or "").strip()
        except Exception:  # noqa: BLE001
            intro_line = ""
        if intro_line:
            try:
                synth(apply_pronunciation_fixups(intro_line), args.intro_out, **common)
            except SystemExit as exc:
                print(f"[generate_tts] intro line TTS failed: {exc}", file=sys.stderr)


if __name__ == "__main__":
    main()
