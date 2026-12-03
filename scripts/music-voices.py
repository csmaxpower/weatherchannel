#!/usr/bin/env python3
"""Find music tracks that carry a broadcast voice-over.

Some rips were recorded off air and still have the announcer under the music
("the temperature is 34 degrees", "now the Doppler radar"). Those read as
nonsense on a channel showing today's weather. This runs every MP3 through
Whisper speech-to-text and writes server/music/VOICES.md: one row per track
with how many seconds of speech were heard, which weather words showed up,
and the transcript with timestamps so the decision can be made by reading.

    scripts/music-voices.py christmas              # one folder
    scripts/music-voices.py christmas default      # several
    scripts/music-voices.py --model large-v3 --json /tmp/voices.json christmas
    scripts/music-voices.py --from-json /tmp/voices.json     # re-report, no transcribing

Needs the virtualenv built by scripts/music-voices-setup.sh (faster-whisper
plus CUDA libraries). Uses the GPU when one is found, otherwise all CPU
cores. Whisper invents words over pure music now and then, so a row is
only called VOICE when the words include weather vocabulary or the track
has a sustained run of speech; MAYBE rows had a few words of something and
deserve a listen; CLEAN rows heard nothing worth reporting.
"""
import argparse
import ctypes
import glob
import json
import os
import re
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
MUSIC_ROOT = ROOT / "server" / "music"
OUT = MUSIC_ROOT / "VOICES.md"

# Words an on-air forecast voice-over uses. Any hit marks the track VOICE.
WEATHER_WORDS = r"""
temperature|degrees|forecast|radar|doppler|humidity|wind|winds|gust|barometer|
pressure|dew ?point|precip|rain|snow|showers|thunder|storm|cloudy|sunny|partly|
mostly|overnight|tonight|tomorrow|high of|low of|highs?|lows?|chance of|
weather channel|local on the 8s|local forecast|currently|conditions|visibility|
wind chill|heat index|advisory|warning|watch|extended|travel|airport|outlook|
sunrise|sunset|tides|ultraviolet|uv index|almanac|regional|national|
top of the screen|color code|36-hour|in your area|cities nationwide|precipitation|
national weather service|coming up|your area|fair skies|clear skies|miles per hour
""".replace("\n", "").strip("|")
WEATHER_RE = re.compile(r"\b(" + WEATHER_WORDS + r")\b", re.IGNORECASE)

# Filler Whisper emits over music: drop these segments before judging.
JUNK_RE = re.compile(
    r"^\W*$|^(thank you|thanks for watching|you|bye|\.+|music|♪+|\[.*\]|\(.*\))\W*$",
    re.IGNORECASE,
)


def preload_cuda_libs():
    """Make the pip-installed cuBLAS/cuDNN visible to CTranslate2 (Linux)."""
    try:
        import nvidia  # noqa: F401
    except ImportError:
        return
    base = Path(sys.prefix) / "lib"
    for pattern in ("python3*/site-packages/nvidia/cublas/lib/*.so*",
                    "python3*/site-packages/nvidia/cudnn/lib/*.so*"):
        for lib in sorted(glob.glob(str(base / pattern))):
            try:
                ctypes.CDLL(lib, mode=ctypes.RTLD_GLOBAL)
            except OSError:
                pass


def load_model(name, device):
    from faster_whisper import WhisperModel
    if device in ("auto", "cuda"):
        try:
            m = WhisperModel(name, device="cuda", compute_type="float16")
            return m, "cuda"
        except Exception as e:  # noqa: BLE001
            if device == "cuda":
                raise
            print(f"cuda unavailable ({e.__class__.__name__}), using cpu", file=sys.stderr)
    m = WhisperModel(name, device="cpu", compute_type="int8", cpu_threads=os.cpu_count() or 4)
    return m, "cpu"


def transcribe(model, path):
    segments, info = model.transcribe(
        str(path),
        language="en",
        beam_size=5,
        vad_filter=True,
        vad_parameters={"min_silence_duration_ms": 500},
        condition_on_previous_text=False,
        no_speech_threshold=0.5,
        log_prob_threshold=-1.0,
    )
    kept = []
    for s in segments:
        text = s.text.strip()
        if JUNK_RE.match(text):
            continue
        if s.no_speech_prob > 0.6 or s.avg_logprob < -1.0:
            continue
        kept.append({"start": s.start, "end": s.end, "text": text,
                     "nsp": round(s.no_speech_prob, 2), "lp": round(s.avg_logprob, 2)})
    return kept, info.duration


# A voice-over that reads out numbers (temperature, highs, lows, wind) is the
# kind that contradicts the live data on screen; the segment narration
# ("coming up, a look at your local radar") is merely out of place.
SPECIFIC_RE = re.compile(
    r"\b\d+ ?degrees?\b|\b(high|low)s?,? ?(of )?-?\d|\bchance of\b|\bwinds?\b|\bminus \d|"
    r"\b(monday|tuesday|wednesday|thursday|friday|saturday|sunday)\b|\d+ ?%|\bwarning\b",
    re.IGNORECASE,
)


def kind_of(segs):
    text = " ".join(s["text"] for s in segs)
    return "specific forecast" if SPECIFIC_RE.search(text) else "segment narration"


def classify(segs):
    speech = sum(s["end"] - s["start"] for s in segs)
    words = sum(len(s["text"].split()) for s in segs)
    hits = sorted({m.group(0).lower() for s in segs for m in WEATHER_RE.finditer(s["text"])})
    if hits or (speech >= 8 and words >= 12):
        verdict = "VOICE"
    elif segs and (speech >= 2 or words >= 4):
        verdict = "MAYBE"
    else:
        verdict = "CLEAN"
    return verdict, speech, words, hits


def mmss(t):
    return f"{int(t // 60)}:{int(t % 60):02d}"


def main():
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    ap.add_argument("folders", nargs="*", help="folders under server/music, or absolute paths")
    ap.add_argument("--model", default="medium.en", help="Whisper model (default medium.en; large-v3 is slower and sharper)")
    ap.add_argument("--device", default="auto", choices=["auto", "cuda", "cpu"])
    ap.add_argument("--out", default=str(OUT), help="markdown report path")
    ap.add_argument("--json", default="", help="also write raw results as JSON here")
    ap.add_argument("--from-json", default="", help="rebuild the report from an earlier --json file, no transcription")
    args = ap.parse_args()

    if args.from_json:
        rows = json.loads(Path(args.from_json).read_text())
        for r in rows:
            r["verdict"], speech, r["words"], r["hits"] = classify(r["segments"])
            r["speech_s"] = round(speech, 1)
            r["kind"] = kind_of(r["segments"]) if r["verdict"] != "CLEAN" else ""
        Path(args.json or args.from_json).write_text(json.dumps(rows, indent=1))
        write_report(rows, args, f"rebuilt from {Path(args.from_json).name}", 0.0)
        return

    if not args.folders:
        ap.error("give at least one folder, or --from-json")
    files = []
    for f in args.folders:
        d = Path(f) if f.startswith("/") else MUSIC_ROOT / f
        if not d.is_dir():
            sys.exit(f"no such folder: {d}")
        files += sorted(p for p in d.iterdir() if p.suffix.lower() == ".mp3")
    if not files:
        sys.exit("no mp3 files found")

    preload_cuda_libs()
    model, device = load_model(args.model, args.device)
    print(f"model {args.model} on {device}, {len(files)} tracks", file=sys.stderr)

    rows = []
    t0 = time.time()
    for i, p in enumerate(files, 1):
        segs, dur = transcribe(model, p)
        verdict, speech, words, hits = classify(segs)
        rows.append({"folder": p.parent.name, "track": p.name, "duration": dur, "verdict": verdict,
                     "kind": kind_of(segs) if verdict != "CLEAN" else "",
                     "speech_s": round(speech, 1), "words": words, "hits": hits, "segments": segs})
        print(f"[{i}/{len(files)}] {verdict:5s} {speech:5.1f}s {p.name}", file=sys.stderr)
    elapsed = time.time() - t0
    if args.json:
        Path(args.json).write_text(json.dumps(rows, indent=1))
    write_report(rows, args, f"{args.model} on {device}", elapsed)


def write_report(rows, args, how, elapsed):
    order = {"VOICE": 0, "MAYBE": 1, "CLEAN": 2}
    kind_order = {"specific forecast": 0, "segment narration": 1, "": 2}
    rows.sort(key=lambda r: (order[r["verdict"]], kind_order[r["kind"]], -r["speech_s"], r["folder"], r["track"]))
    files = rows
    counts = {k: sum(1 for r in rows if r["verdict"] == k) for k in order}
    kinds = {k: sum(1 for r in rows if r["verdict"] == "VOICE" and r["kind"] == k) for k in kind_order}

    lines = [
        "# Voice-over scan",
        "",
        f"Generated by `scripts/music-voices.py` ({how}) on {time.strftime('%Y-%m-%d')} "
        f"over {len(files)} tracks in {elapsed / 60:.0f} min.",
        "",
        "**VOICE** rows contain weather vocabulary or a sustained stretch of speech and are the ones to",
        "review. **MAYBE** rows had a few words of something; Whisper invents words over music, so",
        "listen before deciding. **CLEAN** rows heard nothing. Timestamps are where in the track the",
        "words were heard. Kind splits the voice-overs: **specific forecast** reads out temperatures,",
        "highs, lows and winds that will contradict the screen; **segment narration** is the generic",
        "\"coming up, a look at your local radar\" patter with no numbers in it.",
        "",
        f"VOICE {counts['VOICE']} ({kinds['specific forecast']} specific forecast, {kinds['segment narration']} segment narration), "
        f"MAYBE {counts['MAYBE']}, CLEAN {counts['CLEAN']}.",
        "",
        "| Verdict | Kind | Folder | Track | Speech s | Words | Weather words | Heard |",
        "|---|---|---|---|---:|---:|---|---|",
    ]
    for r in rows:
        heard = " ".join(f"[{mmss(s['start'])}] {s['text']}" for s in r["segments"])
        heard = heard.replace("|", "/")
        if len(heard) > 600:
            heard = heard[:600] + " …"
        lines.append(f"| **{r['verdict']}** | {r['kind']} | {r['folder']} | {r['track']} | {r['speech_s']} | {r['words']} | "
                     f"{', '.join(r['hits'])} | {heard} |")
    lines += ["", "## Review list", "", "Tracks called VOICE, with the full transcript:", ""]
    for r in rows:
        if r["verdict"] != "VOICE":
            continue
        lines.append(f"### {r['folder']}/{r['track']}  ({r['kind']})")
        lines.append("")
        for s in r["segments"]:
            lines.append(f"- [{mmss(s['start'])}-{mmss(s['end'])}] {s['text']}")
        lines.append("")

    Path(args.out).write_text("\n".join(lines) + "\n")
    print(f"written: {args.out}", file=sys.stderr)


if __name__ == "__main__":
    main()
