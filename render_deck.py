#!/usr/bin/env python3
"""fast-explainer: render a JSON deck of single-purpose motion cards to a fast, phone-first video.

Needs Python 3, ffmpeg and Google Chrome. Speech uses Kokoro from ./.venv, or macOS say as a fallback.
"""
import argparse
import atexit
import base64
import hashlib
import html
import json
import math
import multiprocessing
import os
import random
import re
import shutil
import signal
import socket
import struct
import subprocess
import sys
import tempfile
import time
import wave
from concurrent.futures import ThreadPoolExecutor
from pathlib import Path

HOME = Path(__file__).resolve().parent
ASPECTS = {"1:1": (1080, 1080), "9:16": (1080, 1920), "16:9": (1920, 1080)}
W, H = ASPECTS["1:1"]
WIDE = TALL = False
FPS = 60
GRID = 6
WIPE = 0.1
LEAD = 0.05
SNAP = 0.08
VOICE_GRACE = 0.4
SPOKEN_WPM = 255
VOICE = {"engine": "kokoro", "name": "af_heart", "say_name": "Samantha", "rate": 150, "tempo": 1.75,
         "lufs": -14.0, "bed_lufs": -26.0}
VOICE_CACHE = Path.home() / ".cache/fast-explainer/voice"
SR = 48000
CHROME_CANDIDATES = [
    "/Applications/Google Chrome.app/Contents/MacOS/Google Chrome",
    "/Applications/Chromium.app/Contents/MacOS/Chromium",
    "google-chrome",
    "chromium",
]

THEME = {
    "paper": "#f2f0ea",
    "ink": "#1d1d1b",
    "grey": "#716f68",
    "mute": "#c9c6bc",
    "accent": "#e5431f",
    "flag": "#ffd21f",
    "ok": "#1f8f55",
    "font": "'Neue Haas Grotesk Display Pro', 'Helvetica Neue', Helvetica, Arial, sans-serif",
    "mono": "'Geist Mono', Menlo, monospace",
}

COMMON = {"type", "voice", "seconds", "enter"}
MEDIA_FIELDS = {"media", "start", "speed", "crop", "pan_to", "gravity"}
TEMPLATES = {
    "hook": {
        "purpose": "State the thesis.", "motion": "Word pop, highlight sweep", "seconds": (1.2, 1.6),
        "words": "6 words, 3 word kicker", "caps": {"text": 6, "kicker": 3},
        "need": {"text"}, "may": {"kicker"}, "cheat": "text<=6w kicker?",
    },
    "delta": {
        "purpose": "Show one metric move.", "motion": "Number ticker, drawn arrow", "seconds": (1.6, 2.2),
        "words": "2 values, 3 word sub", "caps": {"sub": 3, "chip": 3},
        "need": {"before", "after", "sub"}, "may": {"unit", "chip"}, "cheat": "before after sub<=3w unit? chip?",
    },
    "proof": {
        "purpose": "Show the real thing.", "motion": "Loupe, box callout, pan", "seconds": (2.0, 2.8),
        "words": "5 word headline, badge", "caps": {"headline": 5, "badge": 2},
        "need": {"media", "headline"}, "may": {"badge", "fill", "loupe", "box"} | MEDIA_FIELDS,
        "cheat": "media headline<=5w badge? start? speed? crop? pan_to? fill? loupe{from,at,size,zoom}? box{rect,label}?",
    },
    "split": {
        "purpose": "Compare A against B.", "motion": "Reveal wipe, winner slam", "seconds": (2.0, 2.8),
        "words": "2 labels, 2 words each", "caps": {},
        "need": {"a", "b"}, "may": {"winner", "layout"}, "cheat": "a{media,label} b{media,label} winner:a|b layout:rows|cols?",
    },
    "rank": {
        "purpose": "Name the winner.", "motion": "Bars race, winner sweep", "seconds": (1.8, 2.4),
        "words": "3 to 4 bars, 4 word title", "caps": {"title": 4},
        "need": {"title", "bars"}, "may": {"winner"}, "cheat": "title<=4w bars[3-4]{label<=2w,value} winner:max|min",
    },
    "flow": {
        "purpose": "Explain how it works.", "motion": "Nodes pop, arrows draw", "seconds": (1.8, 2.2),
        "words": "3 nodes, 2 words each", "caps": {"title": 3},
        "need": {"nodes"}, "may": {"title"}, "cheat": "nodes[2-3]<=2w title?",
    },
    "code": {
        "purpose": "Show the command or code.", "motion": "Lines type, one line sweeps", "seconds": (1.8, 2.6),
        "words": "2 to 4 lines, 30 chars", "caps": {"title": 3},
        "need": {"lines"}, "may": {"highlight", "title"}, "cheat": "lines[2-4]<=30ch highlight:n title?",
    },
    "timeline": {
        "purpose": "Place it in a sequence.", "motion": "Steps light up in order", "seconds": (1.8, 2.4),
        "words": "3 to 4 steps, 3 words each", "caps": {"title": 3},
        "need": {"steps", "active"}, "may": {"title"}, "cheat": "steps[3-4]<=3w active:n title?",
    },
    "callout": {
        "purpose": "Land one insight or stat.", "motion": "Stat ticks, phrase sweeps", "seconds": (1.4, 2.2),
        "words": "8 words, optional stat", "caps": {"text": 8, "source": 3},
        "need": {"text"}, "may": {"stat", "source"}, "cheat": "text<=8w stat? source<=3w?",
    },
    "matrix": {
        "purpose": "Show coverage at a glance.", "motion": "Cells pop in reading order", "seconds": (1.8, 2.4),
        "words": "2x2 to 3x3, 2 word labels", "caps": {"title": 4},
        "need": {"cols", "rows"}, "may": {"title"}, "cheat": "cols[2-3]<=2w rows[2-3]{label<=2w,cells[ok|warn|bad|off]} title?",
    },
    "flag": {
        "purpose": "Admit the caveat or decision.", "motion": "Word pop, choice fill", "seconds": (1.4, 2.0),
        "words": "10 words, one thought", "caps": {"text": 10, "label": 1},
        "need": {"text"}, "may": {"label", "choices", "chosen"}, "cheat": "text<=10w label? choices[]? chosen?",
    },
    "stamp": {
        "purpose": "Check off what shipped.", "motion": "Rapid-fire stamp slams", "seconds": (1.5, 2.0),
        "words": "3 to 5 items, 3 words each", "caps": {"title": 3},
        "need": {"items"}, "may": {"title"}, "cheat": "items[3-5]{text<=3w,state:LIVE|DONE} title?",
    },
}
MEDIA_CARDS = ("proof", "split")
CELLS = ("ok", "warn", "bad", "off")
BANNED = ["\u2014", "#00ffff"]
SPRING = "cubic-bezier(.2,1.5,.4,1)"
OUT = "cubic-bezier(.16,1,.3,1)"
STILLS = (".png", ".jpg", ".jpeg", ".webp")


def set_aspect(name):
    global W, H, WIDE, TALL
    if name not in ASPECTS:
        fail(f"unknown aspect {name!r}; use one of {', '.join(ASPECTS)}")
    W, H = ASPECTS[name]
    WIDE, TALL = W > H, H > W


def fail(message):
    sys.exit(f"fast-explainer: {message}")


def run(cmd, stdin=None):
    result = subprocess.run([str(c) for c in cmd], capture_output=True, text=True, input=stdin)
    if result.returncode != 0:
        fail(f"command failed: {' '.join(str(c) for c in cmd)[:600]}\n{result.stderr[-2500:]}")
    return result


def words(text):
    return len(re.findall(r"[A-Za-z0-9][\w.'²%+/-]*", str(text)))


def media_specs(card):
    if card.get("type") == "proof":
        return [card]
    if card.get("type") == "split":
        return [card[side] for side in ("a", "b") if isinstance(card.get(side), dict)]
    return []


def cheatsheet():
    lines = [
        'deck {"voice":{"name":"af_heart"},"cards":[...]}  aspect 1:1 default',
        "every card: type, voice (5-9 spoken words, sets length), enter:wipe? on a new topic. *stars* highlight a phrase. ? = optional",
    ]
    lines += [f"{kind}: {spec['cheat']}" for kind, spec in TEMPLATES.items()]
    lines.append("media: mp4 or image path relative to the deck. image crop [x,y,width] px, pan_to [x,y]. loupe/box coords 0-1 of the media")
    return "\n".join(lines)


def check_items(problems, where, card, field, low, high, cap, text=lambda item: item):
    items = card.get(field)
    if not isinstance(items, list) or not low <= len(items) <= high:
        problems.append(f"{where}: {field} needs {low} to {high} entries")
        return
    for item in items:
        try:
            label = text(item)
        except (KeyError, TypeError):
            problems.append(f"{where}: bad {field} entry {item!r}")
            continue
        if words(label) > cap:
            problems.append(f"{where}: {field} entry {label!r} is over {cap} words")


def validate(deck, timed=True):
    problems = []
    blob = json.dumps(deck, ensure_ascii=False).lower()
    problems += [f"deck contains banned token {token!r}" for token in BANNED if token in blob]
    if not isinstance(deck.get("cards"), list) or not deck["cards"]:
        fail("deck needs a non-empty cards list")
    for i, card in enumerate(deck["cards"], 1):
        kind = card.get("type")
        if kind not in TEMPLATES:
            problems.append(f"card {i}: unknown type {kind!r}; use {', '.join(TEMPLATES)}")
            continue
        spec = TEMPLATES[kind]
        where = f"card {i} ({kind})"
        allowed = COMMON | spec["need"] | spec["may"]
        problems += [f"{where}: missing {field}" for field in sorted(spec["need"] - card.keys())]
        problems += [f"{where}: unknown field {field}; allowed: {' '.join(sorted(allowed))}"
                     for field in sorted(k for k in card.keys() - allowed if not k.startswith("voice_"))]
        if spec["need"] - card.keys():
            continue
        for field, cap in spec["caps"].items():
            if field in card and words(card[field]) > cap:
                problems.append(f"{where}: {field} has {words(card[field])} words, cap is {cap}")
        if kind == "rank":
            check_items(problems, where, card, "bars", 3, 4, 2, lambda b: (float(b["value"]), b["label"])[1])
        if kind == "flow":
            check_items(problems, where, card, "nodes", 2, 3, 2)
        if kind == "stamp":
            check_items(problems, where, card, "items", 3, 5, 3, lambda it: it["text"])
        if kind == "timeline":
            check_items(problems, where, card, "steps", 3, 4, 3)
        if kind == "code":
            check_items(problems, where, card, "lines", 2, 4, 99)
            problems += [f"{where}: line {line!r} is over 30 characters" for line in card["lines"] if len(str(line)) > 30]
        if kind == "matrix":
            check_items(problems, where, card, "cols", 2, 3, 2)
            check_items(problems, where, card, "rows", 2, 3, 2, lambda r: r["label"])
            for row in card["rows"] if isinstance(card["rows"], list) else []:
                cells = row.get("cells", []) if isinstance(row, dict) else []
                if len(cells) != len(card["cols"]) or any(c not in CELLS for c in cells):
                    problems.append(f"{where}: each row needs {len(card['cols'])} cells from {'|'.join(CELLS)}")
        if kind == "split":
            for side in ("a", "b"):
                if not isinstance(card[side], dict) or not {"media", "label"} <= card[side].keys():
                    problems.append(f"{where}: {side} needs media and label")
                elif words(card[side]["label"]) > 2:
                    problems.append(f"{where}: {side} label is over 2 words")
        for spec_media in media_specs(card):
            if "media" in spec_media and not Path(spec_media["media"]).exists():
                problems.append(f"{where}: media not found: {spec_media['media']}")
        low, high = spec["seconds"]
        if card.get("voice"):
            high += VOICE_GRACE
        if "seconds" not in card and not card.get("voice"):
            problems.append(f"{where}: needs a voice line or seconds")
        elif timed and "seconds" in card and not low - 1e-6 <= card["seconds"] <= high + 1e-6:
            hint = ": shorten the voice line" if card.get("voice") else ""
            problems.append(f"{where}: {card['seconds']:.2f}s is outside the {low} to {high:g}s budget{hint}")
        elif not timed and card.get("voice") and words(card["voice"]) / SPOKEN_WPM * 60 > high:
            problems.append(f"{where}: voice line has {words(card['voice'])} words, about "
                            f"{words(card['voice']) / SPOKEN_WPM * 60:.1f}s; budget is {high:g}s")
    if problems:
        fail("deck failed validation:\n  " + "\n  ".join(problems))


def models_dir():
    env_dir = os.environ.get("FAST_EXPLAINER_MODELS_DIR")
    if env_dir:
        return Path(env_dir)
    local = HOME / "models"
    if (local / "kokoro-v1.0.onnx").exists():
        return local
    try:
        common = subprocess.check_output(
            ["git", "-C", str(HOME), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        shared = Path(common).parent / "models"
        if (shared / "kokoro-v1.0.onnx").exists():
            return shared
    except Exception:
        pass
    return local


def kokoro_ready():
    python = HOME / ".venv/bin/python"
    if not python.exists():
        python = Path(sys.executable)
    models = models_dir()
    return python.exists() and (models / "kokoro-v1.0.onnx").exists() and (models / "voices-v1.0.bin").exists()


def render_workers(card_count):
    cpu = os.cpu_count() or 4
    override = os.environ.get("FAST_EXPLAINER_WORKERS")
    cap = int(override) if override else max(2, min(4, cpu // 2))
    return max(1, min(cap, card_count))


def ffmpeg_threads(workers):
    override = os.environ.get("FAST_EXPLAINER_FFMPEG_THREADS")
    if override:
        return max(1, int(override))
    cpu = os.cpu_count() or 4
    return max(1, min(4, cpu // max(1, workers)))


_ACTIVE_BROWSERS = set()


def _cleanup_browsers():
    for browser in list(_ACTIVE_BROWSERS):
        try:
            browser.close()
        except Exception:
            pass


atexit.register(_cleanup_browsers)


def _handle_terminate(signum, _frame):
    _cleanup_browsers()
    raise SystemExit(128 + signum)


for _sig in (signal.SIGTERM, signal.SIGINT):
    if signal.getsignal(_sig) == signal.SIG_DFL or _sig == signal.SIGTERM:
        signal.signal(_sig, _handle_terminate)


KOKORO_SOCK = Path.home() / ".cache/fast-explainer/kokoro.sock"


def _kokoro_rpc(jobs, timeout=120.0):
    sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    sock.settimeout(timeout)
    try:
        sock.connect(str(KOKORO_SOCK))
        sock.sendall(json.dumps(jobs).encode("utf-8") + b"\n")
        chunks = []
        while True:
            data = sock.recv(65536)
            if not data:
                break
            chunks.append(data)
            if b"\n" in data:
                break
        resp = json.loads(b"".join(chunks).split(b"\n", 1)[0].decode("utf-8"))
        if not resp.get("ok"):
            fail(f"kokoro daemon error: {resp.get('error')}")
        return True
    finally:
        sock.close()


def _kokoro_python():
    python = HOME / ".venv/bin/python"
    return python if python.exists() else Path(sys.executable)


def _start_kokoro_daemon():
    KOKORO_SOCK.parent.mkdir(parents=True, exist_ok=True)
    subprocess.Popen(
        [str(_kokoro_python()), str(HOME / "kokoro_tts.py"), "--serve", str(KOKORO_SOCK)],
        stdin=subprocess.DEVNULL,
        stdout=subprocess.DEVNULL,
        stderr=subprocess.DEVNULL,
        start_new_session=True,
    )
    deadline = time.time() + 30.0
    while time.time() < deadline:
        if KOKORO_SOCK.exists():
            return True
        time.sleep(0.05)
    return False


def kokoro_batch(jobs):
    if not jobs:
        return
    if os.environ.get("FAST_EXPL_NO_DAEMON") != "1":
        try:
            if KOKORO_SOCK.exists():
                _kokoro_rpc(jobs)
                return
        except (ConnectionError, OSError):
            KOKORO_SOCK.unlink(missing_ok=True)
        if _start_kokoro_daemon():
            try:
                _kokoro_rpc(jobs)
                return
            except (ConnectionError, OSError):
                KOKORO_SOCK.unlink(missing_ok=True)
    run([_kokoro_python(), HOME / "kokoro_tts.py"], stdin=json.dumps(jobs))


def tighten(job):
    """Strip every silence over 60 ms, then speed up with pitch kept."""
    raw, out, tempo = job
    run(["ffmpeg", "-v", "error", "-y", "-threads", "1", "-i", raw, "-af",
         "silenceremove=start_periods=1:start_threshold=-45dB:stop_periods=-1:stop_duration=0.06:stop_threshold=-45dB,"
         f"atempo={tempo},afade=t=in:d=0.004", "-ar", SR, "-ac", "1", out])


def lock_to_voice(deck, work):
    """Card length follows its accelerated voice line plus one snap beat, so there is no dead air."""
    voice = {**VOICE, **deck.get("voice", {})}
    voiced = [card for card in deck["cards"] if card.get("voice")]
    if not voiced:
        return None
    if voice["engine"] == "kokoro" and not kokoro_ready():
        voice["engine"], voice["fallback"] = "say", True
    if voice["engine"] == "say":
        if not shutil.which("say"):
            fail("no speech engine: install Kokoro into .venv (see README) or run on macOS for say")
        voice["name"] = voice["say_name"]
    VOICE_CACHE.mkdir(parents=True, exist_ok=True)
    todo = []
    for card in voiced:
        key = hashlib.sha1(json.dumps([voice["engine"], voice["name"], voice["rate"], voice["tempo"], card["voice"]]).encode()).hexdigest()
        card["voice_wav"] = str(VOICE_CACHE / f"{key}.wav")
        if not Path(card["voice_wav"]).exists():
            todo.append((card, work / f"speech_{key}.{'wav' if voice['engine'] == 'kokoro' else 'aiff'}"))
    voice["cached"] = len(voiced) - len(todo)
    if todo:
        work.mkdir(parents=True, exist_ok=True)
        with ThreadPoolExecutor(max_workers=min(4, max(1, len(todo)))) as pool:
            if voice["engine"] == "kokoro":
                # Single Kokoro session avoids loading two 325 MB ONNX models and ORT thread thrashing.
                jobs = [{"text": card["voice"], "out": str(raw), "voice": voice["name"]} for card, raw in todo]
                kokoro_batch(jobs)
            else:
                list(pool.map(lambda item: run(["say", "-v", voice["name"], "-r", voice["rate"], "-o", item[1], item[0]["voice"]]), todo))
            list(pool.map(tighten, [(raw, card["voice_wav"], voice["tempo"]) for card, raw in todo]))
    for card in voiced:
        with wave.open(card["voice_wav"]) as clip:
            card["voice_seconds"] = clip.getnframes() / SR
        low = TEMPLATES[card["type"]]["seconds"][0] if card.get("type") in TEMPLATES else 0
        step = GRID / FPS
        card["seconds"] = max(low, math.ceil((card["voice_seconds"] + SNAP) / step - 1e-6) * step)
    return voice


def css(theme):
    t = theme
    pad = "84px 120px 88px" if WIDE else "72px 72px 76px"
    return f"""
* {{ box-sizing: border-box; margin: 0; padding: 0; }}
html, body {{ width: {W}px; height: {H}px; overflow: hidden; background: transparent; }}
body {{ font-family: {t['font']}; font-weight: 500; -webkit-font-smoothing: antialiased;
  font-variant-numeric: tabular-nums; letter-spacing: -0.02em; }}
@keyframes rise {{ from {{ transform: translateY(55%); opacity: 0; }} }}
@keyframes pop {{ from {{ transform: scale(.55); opacity: 0; }} }}
@keyframes slam {{ from {{ transform: scale(2.4) rotate(-9deg); opacity: 0; }} }}
@keyframes wipeR {{ from {{ clip-path: inset(0 100% 0 0); }} to {{ clip-path: inset(0); }} }}
@keyframes enter {{ from {{ clip-path: inset(0 0 0 100%); }} to {{ clip-path: inset(0); }} }}
@keyframes growW {{ from {{ width: 0; }} }}
@keyframes growH {{ from {{ transform: scaleY(0); }} }}
@keyframes draw {{ from {{ stroke-dashoffset: 1; }} to {{ stroke-dashoffset: 0; }} }}
@keyframes sweep {{ from {{ background-size: 0% 100%; }} to {{ background-size: 100% 100%; }} }}
@keyframes sweepInk {{ from {{ background-size: 0% 100%; color: {t['ink']}; }} to {{ background-size: 100% 100%; color: {t['flag']}; }} }}
@keyframes sweepHot {{ from {{ background-size: 0% 100%; color: {t['paper']}; }} to {{ background-size: 100% 100%; color: {t['ink']}; }} }}
@keyframes sweepUnder {{ from {{ background-size: 0% .075em; }} to {{ background-size: 100% .075em; }} }}
.card {{ position: absolute; inset: 0; padding: {pad}; display: flex; flex-direction: column; }}
.paper {{ background: {t['paper']}; color: {t['ink']}; }}
.ink {{ background: {t['ink']}; color: {t['paper']}; }}
.flagbg {{ background: {t['flag']}; color: {t['ink']}; }}
.abs {{ position: absolute; }}
.w {{ display: inline-block; }}
.hl {{ background: linear-gradient({t['accent']}, {t['accent']}) no-repeat left / 0% 100%; padding: 0 .07em; margin: 0 -.07em;
  -webkit-box-decoration-break: clone; box-decoration-break: clone; }}
.flagbg .hl, .choice.on {{ background-image: linear-gradient({t['ink']}, {t['ink']}); }}
.amber .hl {{ background-image: linear-gradient({t['flag']}, {t['flag']}); }}
.tag {{ align-self: flex-start; flex: none; font-family: {t['mono']}; font-size: 40px; letter-spacing: 0.05em; line-height: 1;
  text-transform: uppercase; padding: 14px 22px 12px; background: {t['accent']}; color: {t['ink']}; white-space: nowrap; }}
.tag.dark {{ background: {t['ink']}; color: {t['flag']}; }}
.tag.plain {{ background: {t['ink']}; color: {t['paper']}; }}
.fitbox {{ flex: 1; min-height: 0; min-width: 0; display: flex; }}
.fitbox.bottom {{ align-items: flex-end; }}
.fitbox.middle {{ align-items: center; }}
.fitbox.top {{ align-items: flex-start; }}
.fit {{ display: block; }}
.bigtext {{ width: 100%; line-height: 0.94; letter-spacing: -0.05em; text-wrap: balance; }}
.deltarow {{ display: inline-flex; align-items: baseline; white-space: nowrap; line-height: 1; letter-spacing: -0.05em; }}
.deltastack {{ display: inline-block; white-space: nowrap; line-height: 0.98; letter-spacing: -0.05em; }}
.deltastack .top {{ font-size: 0.5em; display: flex; align-items: center; margin-bottom: 0.1em; }}
.before {{ color: {t['grey']}; }}
.after {{ background: linear-gradient({t['accent']}, {t['accent']}) no-repeat left bottom / 0% .075em; padding-bottom: .04em; }}
.unit {{ font-size: 0.4em; letter-spacing: -0.02em; margin-left: 0.16em; }}
.arrow {{ color: {t['accent']}; flex: none; }}
.arrow path {{ stroke-dasharray: 1; }}
.deltarow .arrow, .deltastack .arrow {{ width: 0.72em; height: 0.46em; margin: 0 0.16em; align-self: center; }}
.subline {{ display: flex; align-items: center; flex-wrap: wrap; gap: 18px 30px; font-size: 68px; letter-spacing: -0.03em; line-height: 1; }}
.chip {{ font-family: {t['mono']}; font-size: 46px; letter-spacing: 0; padding: 12px 22px 10px;
  background: {t['accent']}; color: {t['ink']}; white-space: nowrap; }}
.title {{ font-size: 84px; letter-spacing: -0.035em; line-height: 1; flex: none; }}
.bars {{ flex: 1; display: flex; flex-direction: column; justify-content: flex-end; gap: 30px; }}
.barrow {{ display: flex; align-items: center; color: {t['grey']}; }}
.barrow .lab {{ width: 640px; font-size: 88px; letter-spacing: -0.03em; white-space: nowrap; }}
.bar {{ background: {t['mute']}; flex: none; }}
.barrow .val {{ font-size: 96px; margin-left: 28px; letter-spacing: -0.03em; }}
.win {{ color: {t['ink']}; }}
.win .bar {{ background: {t['accent']}; }}
.stack {{ color: {t['grey']}; }}
.stack .head {{ display: flex; justify-content: space-between; align-items: baseline; font-size: 76px; letter-spacing: -0.035em;
  line-height: 1; white-space: nowrap; margin-bottom: 12px; }}
.stack.win {{ color: {t['ink']}; }}
.flowrow {{ flex: 1; display: flex; align-items: center; justify-content: space-between; }}
.flowcol {{ flex: 1; margin-top: 30px; display: flex; flex-direction: column; align-items: center; justify-content: flex-end; gap: 14px; }}
.node {{ border: 8px solid {t['ink']}; display: flex; padding: 0 28px; }}
.flowrow .node {{ width: 504px; height: 420px; }}
.flowcol .node {{ width: 100%; flex: 1; min-height: 0; max-height: 300px; }}
.node.last {{ background: {t['accent']}; border-color: {t['accent']}; }}
.node .fit {{ white-space: nowrap; line-height: 1; letter-spacing: -0.04em; margin: auto; }}
.flowrow .arrow {{ width: 76px; height: 48px; }}
.flowcol .arrow {{ width: 70px; height: 46px; transform: rotate(90deg); margin: 8px 0; }}
.choices {{ display: flex; gap: 24px; margin-top: 36px; flex: none; }}
.choice {{ font-family: {t['mono']}; font-size: 60px; letter-spacing: 0.04em; padding: 16px 36px 12px; line-height: 1;
  border: 6px solid {t['ink']}; text-transform: uppercase; background-repeat: no-repeat; background-size: 0% 100%; }}
.rows {{ flex: 1; display: flex; flex-direction: column; justify-content: flex-end; }}
.srow {{ display: flex; align-items: center; gap: 24px; border-top: 3px solid rgba(242,240,234,.2); }}
.nbox {{ flex: 1; min-width: 0; height: 1.3em; display: flex; align-items: center; }}
.nbox .fit {{ white-space: nowrap; letter-spacing: -0.04em; line-height: 1; }}
.state {{ font-family: {t['mono']}; letter-spacing: 0.06em; padding: 0.16em 0.42em 0.1em; white-space: nowrap; line-height: 1; flex: none; }}
.state.live {{ background: {t['accent']}; color: {t['ink']}; }}
.state.done {{ background: {t['paper']}; color: {t['ink']}; }}
.phead {{ left: 0; top: 0; width: {W}px; background: {t['ink']}; color: {t['paper']}; display: flex;
  padding: {'0 56px' if WIDE else '44px 56px 40px'}; gap: {'32px' if WIDE else '20px'};
  flex-direction: {'row' if WIDE else 'column'}; align-items: {'center' if WIDE else 'stretch'}; }}
.phead .fit {{ line-height: 0.96; letter-spacing: -0.045em; {'white-space: nowrap;' if WIDE else 'width: 100%; text-wrap: balance;'} }}
.phead .fitbox {{ align-items: {'center' if WIDE else 'flex-end'}; }}
.phead .tag {{ align-self: {'center' if WIDE else 'flex-start'}; }}
.ring {{ border: 10px solid {t['accent']}; border-radius: 50%; }}
.box {{ border: 8px solid {t['accent']}; }}
.divider {{ background: {t['paper']}; }}
.codeblock {{ display: inline-block; white-space: pre; font-family: {t['mono']}; letter-spacing: -0.01em; line-height: 1.55; font-weight: 500; }}
.cl {{ padding: 0 .45em; margin: 0 -.45em; }}
.cl.hot {{ background: linear-gradient({t['accent']}, {t['accent']}) no-repeat left / 0% 100%; }}
.cl.hot span {{ color: inherit; }}
.k {{ color: {t['accent']}; }} .s {{ color: {t['flag']}; }} .c {{ color: {t['grey']}; }} .n {{ color: #9fd0b4; }}
.steps {{ flex: 1; display: flex; flex-direction: column; justify-content: flex-end; }}
.step {{ display: flex; gap: 36px; color: {t['grey']}; }}
.rail {{ flex: none; width: 88px; display: flex; flex-direction: column; align-items: center; }}
.dot {{ flex: none; width: 88px; height: 88px; border-radius: 50%; border: 8px solid {t['mute']}; display: flex; }}
.dot svg {{ width: 40px; height: 40px; margin: auto; }}
.line {{ flex: 1; width: 8px; min-height: 28px; background: {t['mute']}; transform-origin: top; }}
.step.done {{ color: {t['ink']}; }}
.step.done .dot, .step.done .line {{ background: {t['ink']}; border-color: {t['ink']}; }}
.step.now {{ color: {t['ink']}; }}
.step.now .dot {{ background: {t['accent']}; border-color: {t['accent']}; }}
.step .nbox {{ height: 104px; margin: -8px 0 40px; }}
.stat {{ white-space: nowrap; line-height: 0.9; letter-spacing: -0.06em; color: {t['accent']}; }}
.source {{ font-family: {t['mono']}; font-size: 40px; letter-spacing: 0.02em; color: {t['grey']}; margin-top: 26px; flex: none; }}
.grid {{ flex: 1; min-height: 0; display: grid; gap: 14px; margin-top: 34px; }}
.colhead {{ font-family: {t['mono']}; font-size: 38px; letter-spacing: 0.03em; text-transform: uppercase; align-self: end;
  text-align: center; white-space: nowrap; line-height: 1; padding-bottom: 6px; }}
.rowhead {{ font-size: 60px; letter-spacing: -0.035em; align-self: center; white-space: nowrap; line-height: 1; padding-right: 18px; }}
.cell {{ display: flex; min-height: 0; }}
.cell svg {{ width: 42%; max-height: 62%; margin: auto; }}
.cell.ok {{ background: {t['ok']}; color: {t['paper']}; }}
.cell.warn {{ background: {t['flag']}; color: {t['ink']}; }}
.cell.bad {{ background: {t['accent']}; color: {t['ink']}; }}
.cell.off {{ background: {t['mute']}; color: {t['grey']}; }}
"""


PAGE_JS = """
function fit(el) {
  const box = el.parentElement;
  const style = getComputedStyle(box);
  const pad = parseFloat(style.paddingLeft) + parseFloat(style.paddingRight);
  let lo = 10, hi = +el.dataset.max;
  while (hi - lo > 0.5) {
    const mid = (lo + hi) / 2;
    el.style.fontSize = mid + 'px';
    const ok = el.scrollWidth <= box.clientWidth - pad && el.offsetWidth <= box.clientWidth - pad
      && el.offsetHeight <= box.clientHeight;
    if (ok) lo = mid; else hi = mid;
  }
  el.style.fontSize = lo + 'px';
}
const tickers = [...document.querySelectorAll('[data-to]')];
function seek(t) {
  document.getAnimations().forEach(a => { a.currentTime = t * 1000; });
  tickers.forEach(el => {
    const d = el.dataset;
    const p = Math.min(1, Math.max(0, (t - d.start) / d.dur));
    el.textContent = d.pre + (+d.from + (d.to - d.from) * (1 - Math.pow(1 - p, 3))).toFixed(+d.dp) + d.suf;
  });
}
window.ready = document.fonts.ready.then(() => { document.querySelectorAll('.fit').forEach(fit); seek(0); return 1; });
"""

GLYPHS = {
    "ok": "<path d='M5 21l10 10L35 9' fill='none' stroke='currentColor' stroke-width='7' stroke-linecap='square'/>",
    "warn": "<path d='M20 5v19M20 31v5' fill='none' stroke='currentColor' stroke-width='7' stroke-linecap='square'/>",
    "bad": "<path d='M8 8l24 24M32 8L8 32' fill='none' stroke='currentColor' stroke-width='7' stroke-linecap='square'/>",
    "off": "<path d='M9 20h22' fill='none' stroke='currentColor' stroke-width='7' stroke-linecap='square'/>",
}


def esc(text):
    return html.escape(str(text), quote=True)


def anim(name, seconds, delay, ease=OUT):
    return f"animation:{name} {seconds}s {ease} {delay:.3f}s both paused"


def both(first, second):
    return f"{first},{second.removeprefix('animation:')}"


def arrow(delay):
    return (
        "<svg class='arrow' viewBox='0 0 110 70'><path pathLength='1' d='M4 35H100M68 5l32 30-32 30' fill='none' "
        f"stroke='currentColor' stroke-width='11' stroke-linecap='square' style='{anim('draw', 0.12, delay)}'/></svg>"
    )


def tag(text, delay, kind=""):
    return f"<div class='tag {kind}' style='{anim('wipeR', 0.1, delay)}'>{esc(text)}</div>" if text else ""


def kinetic_text(text, start, sweep_at, sweep="sweep"):
    """Words pop in one by one; a *starred phrase* gets a highlight sweep."""
    out, n, chunks = [], 0, re.split(r"\*", str(text))
    for k, chunk in enumerate(chunks):
        spans = []
        for word in chunk.split():
            spans.append(f"<span class='w' style='{anim('rise', 0.12, start + 0.035 * n)}'>{esc(word)}</span>")
            n += 1
        joined = " ".join(spans)
        out.append(f"<span class='hl' style='{anim(sweep, 0.14, sweep_at)}'>{joined}</span>" if k % 2 else joined)
    return " ".join(part for part in out if part), len(chunks) > 1


def number(text):
    match = re.fullmatch(r"(\D*?)(-?\d+(?:\.(\d+))?)(\D*)", str(text))
    return (match.group(1), float(match.group(2)), len(match.group(3) or ""), match.group(4)) if match else None


def ticker(text, start_value, start, seconds):
    parsed = number(text)
    if not parsed:
        return esc(text), ""
    pre, value, places, suf = parsed
    return esc(text), (f" data-pre='{esc(pre)}' data-suf='{esc(suf)}' data-from='{start_value}' data-to='{value}' "
                       f"data-dp='{places}' data-start='{start:.3f}' data-dur='{seconds}'")


def hook_card(card, t0):
    text, starred = kinetic_text(card["text"], t0 + 0.02, t0 + 0.3)
    body = f"{tag(card.get('kicker'), t0)}<div class='fitbox bottom'><div class='fit bigtext' data-max='330'>{text}</div></div>"
    return "ink", body, [(t0, "boom")] + ([(t0 + 0.3, "sweep")] if starred else []), t0 + 0.5


def delta_card(card, t0):
    before = number(card["before"])
    text, attrs = ticker(card["after"], before[1] if before else 0, t0 + 0.14, 0.34)
    show = anim("pop", 0.08, t0 + 0.14)
    unit = f"<span class='unit' style='{show}'>{esc(card['unit'])}</span>" if card.get("unit") else ""
    chip = f"<span class='chip' style='{anim('slam', 0.12, t0 + 0.54, SPRING)}'>{esc(card['chip'])}</span>" if card.get("chip") else ""
    was = f"<span class='before' style='{anim('rise', 0.1, t0)}'>{esc(card['before'])}</span>{arrow(t0 + 0.06)}"
    now = f"<span class='after' style='{both(show, anim('sweepUnder', 0.12, t0 + 0.48))}'{attrs}>{text}</span>{unit}"
    if WIDE:
        figure = f"<div class='fit deltarow' data-max='330'>{was}{now}</div>"
    else:
        figure = f"<div class='fit deltastack' data-max='460'><div class='top'>{was}</div><div>{now}</div></div>"
    body = (
        f"<div class='fitbox middle'>{figure}</div>"
        f"<div class='subline'><span style='{anim('rise', 0.1, t0 + 0.04)}'>{esc(card['sub'])}</span>{chip}</div>"
    )
    cues = [(t0 + 0.14, "count", 0.34), (t0 + 0.48, "land")] + ([(t0 + 0.54, "slam")] if chip else [])
    return "paper", body, cues, t0 + 0.72


def rank_card(card, t0):
    bars = card["bars"]
    values = [float(b["value"]) for b in bars]
    pick = card.get("winner", "max")
    winner = values.index(min(values) if pick == "min" else max(values)) if pick in ("min", "max") else int(pick)
    span = 700 if WIDE else W - 144
    thick = (150 if len(bars) == 4 else 200) if WIDE else (76 if len(bars) == 4 else 104)
    rows, cues = [], []
    for i, bar in enumerate(bars):
        start = t0 + 0.06 + 0.05 * i
        text, attrs = (esc(bar["display"]), "") if "display" in bar else ticker(bar["value"], 0, start, 0.24)
        label = f"<span style='{anim('rise', 0.1, start - 0.04)}' class='w'>{esc(bar['label'])}</span>"
        if i == winner:
            label = f"<span class='hl' style='{anim('sweep', 0.14, t0 + 0.42)}'>{label}</span>"
        strip = (f"<div class='bar' style='width:{max(14, round(span * values[i] / max(values)))}px;height:{thick}px;"
                 f"{anim('growW', 0.24, start)}'></div>")
        value = f"<span class='val' style='{anim('pop', 0.06, start)}'{attrs}>{text}</span>"
        win = " win" if i == winner else ""
        if WIDE:
            rows.append(f"<div class='barrow{win}'><div class='lab'>{label}</div>{strip}{value}</div>")
        else:
            rows.append(f"<div class='stack{win}'><div class='head'><span>{label}</span>{value}</div>{strip}</div>")
        cues.append((start, "tick", i))
    body = f"<div class='title' style='{anim('rise', 0.1, t0)}'>{esc(card['title'])}</div><div class='bars'>{''.join(rows)}</div>"
    return "paper", body, cues + [(t0 + 0.42, "sweep")], t0 + 0.62


def flow_card(card, t0):
    nodes = card["nodes"]
    parts, cues = [], []
    for i, node in enumerate(nodes):
        start = t0 + 0.16 * i
        if i:
            parts.append(arrow(start - 0.08))
        last = " last" if i == len(nodes) - 1 else ""
        parts.append(
            f"<div class='node{last}' style='{anim('pop', 0.14, start, SPRING)}'>"
            f"<span class='fit' data-max='{170 if WIDE else 190}'>{esc(node)}</span></div>"
        )
        cues.append((start, "note", i * 2))
    layout = "flowrow" if WIDE else "flowcol"
    style = " style='justify-content:center;gap:60px'" if WIDE and len(nodes) == 2 else ""
    return "paper", f"{tag(card.get('title'), t0)}<div class='{layout}'{style}>{''.join(parts)}</div>", cues, t0 + 0.16 * len(nodes) + 0.2


def flag_card(card, t0):
    text, starred = kinetic_text(card["text"], t0 + 0.02, t0 + 0.32, "sweepInk")
    choices, cues = "", [(t0, "buzz")]
    if card.get("choices"):
        chips = []
        for i, choice in enumerate(card["choices"]):
            style = anim("pop", 0.1, t0 + 0.26 + 0.05 * i, SPRING)
            if choice == card.get("chosen"):
                style = both(style, anim("sweepInk", 0.14, t0 + 0.5))
                cues.append((t0 + 0.5, "slam"))
            chips.append(f"<span class='choice{' on' if choice == card.get('chosen') else ''}' style='{style}'>{esc(choice)}</span>")
        choices = f"<div class='choices'>{''.join(chips)}</div>"
    body = (
        f"{tag(card.get('label', 'Caveat'), t0, 'dark')}"
        f"<div class='fitbox bottom'><div class='fit bigtext' data-max='260'>{text}</div></div>{choices}"
    )
    return "flagbg", body, cues + ([(t0 + 0.32, "sweep")] if starred else []), t0 + 0.7


def stamp_card(card, t0):
    items = card["items"]
    size = {3: 168, 4: 138, 5: 112}[len(items)] if WIDE else {3: 120, 4: 108, 5: 96}[len(items)]
    rows, cues = [], []
    for i, item in enumerate(items):
        start = t0 + 0.04 + 0.16 * i
        state = esc(item.get("state", "DONE"))
        rows.append(
            f"<div class='srow' style='font-size:{size}px;padding:{round(size * 0.13)}px 0 {round(size * 0.1)}px;{anim('rise', 0.1, start)}'>"
            f"<div class='nbox'><span class='fit' data-max='{size}'>{esc(item['text'])}</span></div>"
            f"<span class='state {state.lower()}' style='font-size:{round(size * 0.5)}px;{anim('slam', 0.12, start + 0.08, SPRING)}'>{state}</span></div>"
        )
        cues.append((start + 0.08, "stamp", i))
    end = t0 + 0.12 + 0.16 * len(items)
    return "ink", f"{tag(card.get('title'), t0)}<div class='rows'>{''.join(rows)}</div>", cues + [(end + 0.08, "chord")], end + 0.1


def code_tokens(line):
    out, pattern = [], re.compile(r"(#.*$|//.*$)|(\"[^\"]*\"|'[^']*')|((?<![\w-])--?[A-Za-z][\w-]*)|(\b\d[\d.]*\b)")
    cursor = 0
    for match in pattern.finditer(line):
        out.append(esc(line[cursor:match.start()]))
        kind = " cskn"[match.lastindex]
        out.append(f"<span class='{kind}'>{esc(match.group())}</span>")
        cursor = match.end()
    return "".join(out) + esc(line[cursor:])


def code_card(card, t0):
    hot = card.get("highlight")
    rows, cues = [], []
    for i, line in enumerate(card["lines"]):
        start = t0 + 0.04 + 0.09 * i
        style = anim("wipeR", 0.1, start)
        if i == hot:
            style = both(style, anim("sweepHot", 0.16, t0 + 0.42))
        rows.append(f"<div class='cl{' hot' if i == hot else ''}' style='{style}'>{code_tokens(str(line)) or '&nbsp;'}</div>")
        cues.append((start, "tick", i))
    body = (
        f"{tag(card.get('title'), t0)}<div class='fitbox middle'>"
        f"<div class='fit codeblock' data-max='150'>{''.join(rows)}</div></div>"
    )
    return "ink", body, cues + ([(t0 + 0.42, "sweep")] if hot is not None else []), t0 + 0.64


def timeline_card(card, t0):
    steps, active = card["steps"], int(card["active"])
    size = 100
    check = f"<svg viewBox='0 0 40 40' style='color:{THEME['paper']}'>" + GLYPHS["ok"] + "</svg>"
    rows, cues = [], []
    for i, step in enumerate(steps):
        start = t0 + 0.04 + 0.14 * i
        state = "done" if i < active else "now" if i == active else "next"
        label = f"<span class='fit' data-max='{size}'>{esc(step)}</span>"
        if i == active:
            label = f"<span class='fit' data-max='{size}'><span class='hl' style='{anim('sweep', 0.14, start + 0.12)}'>{esc(step)}</span></span>"
        line = f"<div class='line' style='{anim('growH', 0.12, start + 0.06)}'></div>" if i < len(steps) - 1 else ""
        rows.append(
            f"<div class='step {state}'><div class='rail'><div class='dot' style='{anim('pop', 0.12, start, SPRING)}'>"
            f"{check if state == 'done' else ''}</div>{line}</div>"
            f"<div class='nbox' style='{anim('rise', 0.1, start)}'>{label}</div></div>"
        )
        cues.append((start, "note", i))
        if i == active:
            cues.append((start + 0.12, "sweep"))
    return "paper", f"{tag(card.get('title'), t0)}<div class='steps'>{''.join(rows)}</div>", cues, t0 + 0.14 * len(steps) + 0.3


def callout_card(card, t0):
    text, starred = kinetic_text(card["text"], t0 + 0.1, t0 + 0.42)
    stat, cues = "", []
    if card.get("stat"):
        shown, attrs = ticker(card["stat"], 0, t0, 0.36)
        stat = (f"<div class='fitbox bottom' style='flex:1.15;margin-bottom:22px'><span class='fit stat' data-max='520' "
                f"style='{anim('pop', 0.08, t0)}'{attrs}>{shown}</span></div>")
        cues += [(t0, "count", 0.36), (t0 + 0.36, "land")]
    else:
        cues.append((t0, "boom"))
    source = f"<div class='source' style='{anim('rise', 0.1, t0 + 0.3)}'>{esc(card['source'])}</div>" if card.get("source") else ""
    body = (
        f"{stat}<div class='fitbox {'top' if stat else 'bottom'} amber' style='flex:1'>"
        f"<div class='fit bigtext' data-max='{210 if stat else 300}'>{text}</div></div>{source}"
    )
    return "paper", body, cues + ([(t0 + 0.42, "sweep")] if starred else []), t0 + 0.62


def matrix_card(card, t0):
    cols, rows = card["cols"], card["rows"]
    cells, cues, n = ["<div></div>"], [], 0
    cells += [f"<div class='colhead' style='{anim('rise', 0.1, t0 + 0.03 * i)}'>{esc(col)}</div>" for i, col in enumerate(cols)]
    for r, row in enumerate(rows):
        cells.append(f"<div class='rowhead' style='{anim('rise', 0.1, t0 + 0.04 + 0.1 * r)}'>{esc(row['label'])}</div>")
        for state in row["cells"]:
            start = t0 + 0.08 + 0.04 * n
            cells.append(f"<div class='cell {state}' style='{anim('pop', 0.1, start, SPRING)}'><svg viewBox='0 0 40 40'>{GLYPHS[state]}</svg></div>")
            if n % 2 == 0:
                cues.append((start, "tick", n // 2 % 5))
            n += 1
    end = t0 + 0.08 + 0.04 * n
    title = f"<div class='title' style='{anim('rise', 0.1, t0)}'>{esc(card['title'])}</div>" if card.get("title") else ""
    grid = (f"<div class='grid' style='grid-template-columns:max-content repeat({len(cols)},1fr);"
            f"grid-template-rows:auto repeat({len(rows)},1fr)'>{''.join(cells)}</div>")
    return "paper", f"{title}{grid}", cues + [(end, "land")], end + 0.14


def proof_geometry(card):
    """Header band height and media height. The headline lives in the band, so it never covers the capture."""
    if WIDE:
        head = 150
    elif TALL:
        head = 420
    elif Path(card["media"]).suffix.lower() in STILLS or card.get("fill"):
        head = 300
    else:
        head = H - round(W * 9 / 32) * 2
    return head, H - head


def proof_card(card, t0):
    head, tall = proof_geometry(card)
    words_html, _ = kinetic_text(card["headline"], t0 + 0.02, 0)
    parts = [
        f"<div class='abs phead' style='height:{head}px'>{tag(card.get('badge'), t0)}"
        f"<div class='fitbox'><div class='fit' data-max='{84 if WIDE else 190}'>{words_html}</div></div></div>"
    ]
    cues, end = [], t0 + 0.3
    if card.get("box"):
        x, y, w, h = card["box"]["rect"]
        x, y, w, h = x * W, head + y * tall, w * W, h * tall
        parts.append(f"<div class='abs box' style='left:{x:.0f}px;top:{y:.0f}px;width:{w:.0f}px;height:{h:.0f}px;{anim('pop', 0.14, t0 + 0.3, SPRING)}'></div>")
        if card["box"].get("label"):
            parts.append(f"<div class='abs' style='left:{x:.0f}px;top:{y - 70:.0f}px'>{tag(card['box']['label'], t0 + 0.38)}</div>")
        cues.append((t0 + 0.3, "land"))
        end = t0 + 0.55
    if card.get("loupe"):
        lens = card["loupe"]
        size = lens["size"] * W
        small = size / lens["zoom"]
        fx, fy = lens["from"][0] * W, head + lens["from"][1] * tall
        ax, ay = lens["at"][0] * W, head + lens["at"][1] * tall
        dx, dy = ax - fx, ay - fy
        reach = math.hypot(dx, dy) or 1
        x1, y1 = fx + dx / reach * small / 2, fy + dy / reach * small / 2
        x2, y2 = ax - dx / reach * size / 2, ay - dy / reach * size / 2
        start = t0 + 0.3
        parts.append(
            f"<svg class='abs' style='left:0;top:0' width='{W}' height='{H}'><path pathLength='1' d='M{x1:.1f} {y1:.1f}L{x2:.1f} {y2:.1f}' "
            f"stroke='{THEME['accent']}' stroke-width='8' stroke-dasharray='1' style='{anim('draw', 0.1, start)}'/></svg>"
        )
        parts.append(
            f"<div class='abs ring' style='left:{fx - small / 2 - 4:.1f}px;top:{fy - small / 2 - 4:.1f}px;width:{small + 8:.1f}px;"
            f"height:{small + 8:.1f}px;border-width:8px;{anim('pop', 0.12, start, SPRING)}'></div>"
        )
        parts.append(
            f"<div class='abs ring' style='left:{ax - size / 2 - 10:.1f}px;top:{ay - size / 2 - 10:.1f}px;width:{size + 20:.1f}px;"
            f"height:{size + 20:.1f}px;{anim('pop', 0.14, start + 0.08, SPRING)}'></div>"
        )
        cues.append((start + 0.08, "land"))
        end = start + 0.3
    return None, "".join(parts), cues, end


def split_layout(card):
    return card.get("layout", "cols" if WIDE else "rows")


def split_card(card, t0):
    cols = split_layout(card) == "cols"
    winner = card.get("winner")
    parts = []
    for side, at in (("a", t0 + 0.06), ("b", t0 + 0.34)):
        won = side == winner
        left = 28 + (W // 2 if cols and side == "b" else 0)
        top = 28 + (H // 2 if not cols and side == "b" else 0)
        style = anim("slam", 0.14, at + 0.1, SPRING) if won else anim("wipeR", 0.1, at)
        mark = " ✓" if won else ""
        parts.append(f"<div class='abs' style='left:{left}px;top:{top}px'><div class='tag {'' if won else 'plain'}' "
                     f"style='font-size:48px;{style}'>{esc(card[side]['label'])}{mark}</div></div>")
    bar = (f"left:{W // 2 - 5}px;top:0;width:10px;height:{H}px" if cols else f"left:0;top:{H // 2 - 5}px;width:{W}px;height:10px")
    parts.append(f"<div class='abs divider' style='{bar};{anim('pop', 0.06, t0 + 0.3)}'></div>")
    cues = [(t0 + 0.16, "sweep")] + ([(t0 + 0.44, "slam")] if winner else [(t0 + 0.34, "land")])
    return None, "".join(parts), cues, t0 + 0.62


CARDS = {
    "hook": hook_card, "delta": delta_card, "proof": proof_card, "split": split_card, "rank": rank_card,
    "flow": flow_card, "code": code_card, "timeline": timeline_card, "callout": callout_card,
    "matrix": matrix_card, "flag": flag_card, "stamp": stamp_card,
}


class Browser:
    """Minimal Chrome DevTools client: seek a page to a time and capture the frame."""

    def __init__(self, chrome):
        self.profile = tempfile.mkdtemp(prefix="explainer-chrome-")
        self.process = subprocess.Popen(
            [chrome, "--headless=new", "--disable-gpu", "--hide-scrollbars", "--no-first-run", "--remote-debugging-port=0",
             f"--user-data-dir={self.profile}", f"--window-size={W},{H}", "about:blank"],
            stdout=subprocess.DEVNULL, stderr=subprocess.DEVNULL,
        )
        port_file = Path(self.profile) / "DevToolsActivePort"
        deadline = time.time() + 20
        while not (port_file.exists() and len(port_file.read_text().splitlines()) == 2):
            if time.time() > deadline:
                fail("Chrome did not open its DevTools port")
            time.sleep(0.05)
        port, path = port_file.read_text().splitlines()
        self.sock = socket.create_connection(("127.0.0.1", int(port)))
        key = base64.b64encode(os.urandom(16)).decode()
        self.sock.sendall(
            f"GET {path} HTTP/1.1\r\nHost: 127.0.0.1:{port}\r\nUpgrade: websocket\r\nConnection: Upgrade\r\n"
            f"Sec-WebSocket-Key: {key}\r\nSec-WebSocket-Version: 13\r\n\r\n".encode()
        )
        self.buffer = b""
        while b"\r\n\r\n" not in self.buffer:
            self.buffer += self.sock.recv(4096)
        self.buffer = self.buffer.split(b"\r\n\r\n", 1)[1]
        self.next_id = 0
        self.session = None
        target = self.call("Target.createTarget", {"url": "about:blank"})["targetId"]
        self.session = self.call("Target.attachToTarget", {"targetId": target, "flatten": True})["sessionId"]
        self.call("Emulation.setDefaultBackgroundColorOverride", {"color": {"r": 0, "g": 0, "b": 0, "a": 0}})
        self.resize(W, H, 1)
        _ACTIVE_BROWSERS.add(self)

    def read(self, count):
        while len(self.buffer) < count:
            chunk = self.sock.recv(1 << 20)
            if not chunk:
                fail("Chrome closed the DevTools connection")
            self.buffer += chunk
        data, self.buffer = self.buffer[:count], self.buffer[count:]
        return data

    def message(self):
        payload = b""
        while True:
            head = self.read(2)
            length = head[1] & 0x7F
            if length == 126:
                length = struct.unpack(">H", self.read(2))[0]
            elif length == 127:
                length = struct.unpack(">Q", self.read(8))[0]
            data = self.read(length)
            opcode = head[0] & 0x0F
            if opcode == 9:
                self.frame(data, 10)
                continue
            if opcode == 8:
                fail("Chrome closed the DevTools connection")
            payload += data
            if head[0] & 0x80:
                return json.loads(payload)

    def frame(self, data, opcode=1):
        mask = os.urandom(4)
        size = len(data)
        head = bytes([0x80 | opcode]) + (
            bytes([0x80 | size]) if size < 126 else bytes([0xFE]) + struct.pack(">H", size) if size < 65536
            else bytes([0xFF]) + struct.pack(">Q", size)
        )
        self.sock.sendall(head + mask + bytes(b ^ mask[i % 4] for i, b in enumerate(data)))

    def call(self, method, params=None):
        self.next_id += 1
        request = {"id": self.next_id, "method": method, "params": params or {}}
        if self.session:
            request["sessionId"] = self.session
        self.frame(json.dumps(request).encode())
        while True:
            reply = self.message()
            if reply.get("id") == self.next_id:
                if "error" in reply:
                    fail(f"{method}: {reply['error']}")
                return reply["result"]

    def resize(self, width, height, scale):
        self.call("Emulation.setDeviceMetricsOverride", {"width": width, "height": height, "deviceScaleFactor": scale, "mobile": False})

    def evaluate(self, expression):
        result = self.call("Runtime.evaluate", {"expression": expression, "awaitPromise": True, "returnByValue": True})
        if "exceptionDetails" in result:
            fail(f"page script failed: {result['exceptionDetails'].get('text')}")
        return result["result"].get("value")

    def open(self, page):
        self.call("Page.navigate", {"url": f"file://{page}"})
        deadline = time.time() + 20
        ready = f"location.pathname.endsWith('{Path(page).name}') && document.readyState === 'complete' ? window.ready : 0"
        while self.evaluate(ready) != 1:
            if time.time() > deadline:
                fail(f"page never became ready: {page}")
            time.sleep(0.02)

    def shot(self, out):
        data = self.call("Page.captureScreenshot", {"format": "png", "optimizeForSpeed": True})["data"]
        Path(out).write_bytes(base64.b64decode(data))

    def close(self):
        _ACTIVE_BROWSERS.discard(self)
        try:
            self.sock.close()
        except OSError:
            pass
        if self.process.poll() is None:
            self.process.terminate()
            try:
                self.process.wait(timeout=3)
            except subprocess.TimeoutExpired:
                self.process.kill()
                self.process.wait()
        shutil.rmtree(self.profile, ignore_errors=True)




class Renderer:
    yuv = "scale=in_range=full:out_range=tv:out_color_matrix=bt709:flags=lanczos,format=yuv420p,setsar=1"
    yuva = "scale=in_range=full:out_range=tv:out_color_matrix=bt709,format=yuva420p"
    enc = ["-r", FPS, "-c:v", "libx264", "-preset", "veryfast", "-crf", "16", "-profile:v", "high", "-pix_fmt", "yuv420p", "-chroma_sample_location", "left",
           "-g", FPS, "-colorspace", "bt709", "-color_primaries", "bt709", "-color_trc", "bt709", "-an"]

    def __init__(self, deck, work):
        self.deck = deck
        self.work = Path(work)
        self.work.mkdir(parents=True, exist_ok=True)
        self.theme = {**THEME, **deck.get("theme", {})}
        THEME.update(self.theme)
        self.chrome = next((c for c in CHROME_CANDIDATES if Path(c).exists() or shutil.which(c)), None)
        if not self.chrome:
            fail("Google Chrome or Chromium is required to draw cards")
        self.timeline = []
        cards = deck["cards"]
        for i, card in enumerate(cards):
            wiping = card.get("enter") == "wipe" and i > 0
            ground, body, cues, motion = CARDS[card["type"]](card, WIPE * 0.6 if wiping else 0.0)
            if ground:
                enter = f" style='{anim('enter', WIPE, 0)}'" if wiping else ""
                body = f"<div class='card {ground}'{enter}>{body}</div>"
            self.timeline.append({
                "index": i, "card": card, "wiping": wiping, "body": body,
                "lead": 0.0 if wiping else LEAD, "cues": cues, "motion": math.ceil(motion * FPS) + 2,
                "media": card["type"] in MEDIA_CARDS,
                "feeds_wipe": i + 1 < len(cards) and cards[i + 1].get("enter") == "wipe",
            })

    def schedule(self):
        """Place every card on the clock once its length is known."""
        cursor = 0
        for e in self.timeline:
            e["start"], e["frames"] = cursor, round(e["card"]["seconds"] * FPS / GRID) * GRID
            cursor += e["frames"]
        self.total_frames = cursor

    def page(self, name, body):
        path = self.work / f"{name}.html"
        path.write_text(f"<!doctype html><meta charset='utf-8'><style>{css(self.theme)}</style><body>{body}<script>{PAGE_JS}</script></body>")
        return path

    def capture(self, entries):
        if not entries:
            return
        browser = Browser(self.chrome)
        try:
            for e in entries:
                frames = self.work / f"frames{e['index']:02d}"
                frames.mkdir(exist_ok=True)
                browser.open(self.page(f"card{e['index']:02d}", e["body"]))
                for n in range(e["motion"]):
                    browser.evaluate(f"seek({n / FPS + e['lead']:.5f})")
                    browser.shot(frames / f"{n:04d}.png")
                e["frames_dir"] = frames
                e["last"] = None if e["media"] else frames / f"{e['motion'] - 1:04d}.png"
                e["captured"] = True
        finally:
            browser.close()

    def still_chain(self, spec, slot, width, height, seconds):
        """Cut the still down to the region the pan covers once, so each frame only crops and halves it."""
        media = Path(spec["media"])
        probe = run(["ffprobe", "-v", "error", "-show_entries", "stream=width,height", "-of", "csv=p=0", media])
        src_w, src_h = (int(v) for v in probe.stdout.strip().split(",")[:2])
        x0, y0, crop_w = spec.get("crop", [0, 0, src_w])
        x1, y1 = spec.get("pan_to", [x0, y0])
        scale = max(width / crop_w, height / src_h)
        view_w, view_h = width / scale, height / scale
        clamp = lambda value, limit: max(0.0, min(float(value), limit))
        x0, x1 = clamp(x0, src_w - view_w), clamp(x1, src_w - view_w)
        y0, y1 = clamp(y0, src_h - view_h), clamp(y1, src_h - view_h)
        left, top = math.floor(min(x0, x1)), math.floor(min(y0, y1))
        region_w = min(src_w - left, math.ceil(abs(x1 - x0) + view_w) + 1)
        region_h = min(src_h - top, math.ceil(abs(y1 - y0) + view_h) + 1)
        moving = (x0, y0) != (x1, y1)
        factor = 2 if moving else 1
        key = hashlib.sha1(json.dumps([str(media), left, top, region_w, region_h, width, height, factor]).encode()).hexdigest()[:12]
        plate = self.work / f"plate_{key}.png"
        plate_w = max(width * factor, round(region_w * scale * factor / 2) * 2)
        plate_h = max(height * factor, round(region_h * scale * factor / 2) * 2)
        if not plate.exists():
            run(["ffmpeg", "-v", "error", "-y", "-i", media, "-vf",
                 f"crop={region_w}:{region_h}:{left}:{top},scale={plate_w}:{plate_h}:flags=lanczos", "-frames:v", "1", plate])
        tail = f"scale={width}:{height}:in_range=full:out_range=tv:out_color_matrix=bt709:flags=bicubic,format=yuv420p,setsar=1"
        if not moving:
            return ["-loop", "1", "-framerate", FPS, "-i", plate], f"[{slot}:v]crop={width}:{height}:0:0,{tail}"
        step = scale * factor
        pan_x = f"min({plate_w - width * factor},{step}*({x0 - left}+({x1 - x0})*t/{seconds}))"
        pan_y = f"min({plate_h - height * factor},{step}*({y0 - top}+({y1 - y0})*t/{seconds}))"
        return (["-loop", "1", "-framerate", FPS, "-i", plate],
                f"[{slot}:v]crop={width * factor}:{height * factor}:x='{pan_x}':y='{pan_y}',{tail}")

    def media_chain(self, spec, slot, width, height, seconds):
        media = Path(spec["media"])
        if media.suffix.lower() in STILLS:
            return self.still_chain(spec, slot, width, height, seconds)
        crop = f"crop={spec['crop']}," if spec.get("crop") else ""
        gravity = spec.get("gravity", 0.5)
        chain = (
            f"[{slot}:v]{crop}setpts=PTS/{spec.get('speed', 1)},fps={FPS},"
            f"scale={width}:{height}:force_original_aspect_ratio=increase:flags=lanczos:out_color_matrix=bt709,"
            f"crop={width}:{height}:(iw-{width})*{gravity}:(ih-{height})*{gravity},format=yuv420p,setsar=1"
        )
        return ["-ss", spec.get("start", 0), "-i", media], chain

    def segment(self, e):
        card, frames = e["card"], e["frames"]
        out = self.work / f"seg{e['index']:02d}.mp4"
        seconds = frames / FPS
        t0 = WIPE * 0.6 if e["wiping"] else 0.0
        ink = "0x" + self.theme["ink"].lstrip("#")
        inputs = ["-framerate", FPS, "-start_number", "0", "-i", e["frames_dir"] / "%04d.png"]
        graph, slot = [f"[0:v]tpad=stop_mode=clone:stop=-1,{self.yuva}[ui]"], 1
        if e["wiping"]:
            inputs += ["-loop", "1", "-framerate", FPS, "-i", self.timeline[e["index"] - 1]["last"]]
            graph.append(f"[{slot}:v]{self.yuv}[prev]")
            slot += 1
        if not e["media"]:
            if e["wiping"]:
                graph.append("[prev][ui]overlay=0:0:format=yuv420[v]")
            else:
                graph = [f"[0:v]tpad=stop_mode=clone:stop=-1,{self.yuv}[v]"]
        else:
            if card["type"] == "split":
                cols = split_layout(card) == "cols"
                pane_w, pane_h = (W // 2, H) if cols else (W, H // 2)
                args_a, chain_a = self.media_chain(card["a"], slot, pane_w, pane_h, seconds)
                args_b, chain_b = self.media_chain(card["b"], slot + 1, pane_w, pane_h, seconds)
                inputs += args_a + args_b
                slot += 2
                ease = f"pow(1-min(1,max(0,t-{t0 + 0.14})/0.18),3)"
                place = f"x='{W // 2}+{W // 2}*{ease}':y=0" if cols else f"x=0:y='{H // 2}+{H // 2}*{ease}'"
                graph += [
                    f"{chain_a}[ma]", f"{chain_b}[mb]", f"color=c={ink}:s={W}x{H}:r={FPS},format=yuv420p[ground]",
                    "[ground][ma]overlay=0:0:shortest=0[left]", f"[left][mb]overlay={place}[m9]",
                ]
            else:
                head, tall = proof_geometry(card)
                args, chain = self.media_chain(card, slot, W, tall, seconds)
                inputs += args
                slot += 1
                graph.append(f"{chain}[m0]")
                media = "[m0]"
                if card.get("loupe"):
                    lens = card["loupe"]
                    size = round(lens["size"] * W / 2) * 2
                    source = round(size / lens["zoom"] / 2) * 2
                    fx, fy = lens["from"][0] * W, lens["from"][1] * tall
                    ax, ay = lens["at"][0] * W, lens["at"][1] * tall
                    mask = self.work / f"mask{size}.png"
                    if not mask.exists():
                        run(["ffmpeg", "-v", "error", "-y", "-f", "lavfi", "-i", f"color=black:s={size}x{size},format=gray,"
                             f"geq=lum='255*lt(hypot(X-{size / 2},Y-{size / 2}),{size / 2})'", "-frames:v", "1", mask])
                    inputs += ["-loop", "1", "-framerate", FPS, "-i", mask]
                    sx = round(min(W - source, max(0, fx - source / 2)))
                    sy = round(min(tall - source, max(0, fy - source / 2)))
                    graph += [
                        "[m0]split[m1][tap]",
                        f"[tap]crop={source}:{source}:{sx}:{sy},scale={size}:{size}:flags=lanczos,format=yuv420p[zoom]",
                        f"[{slot}:v]format=gray[mask]", "[zoom][mask]alphamerge[lens]",
                        f"[m1][lens]overlay={round(ax - size / 2)}:{round(ay - size / 2)}:enable='gte(t,{t0 + 0.4})':format=yuv420[m2]",
                    ]
                    media = "[m2]"
                    slot += 1
                graph.append(f"{media}pad={W}:{H}:0:{head}:color={ink}[m9]")
            media = "[m9]"
            if e["wiping"]:
                graph.append(f"[prev]{media}overlay=x='W*pow(1-min(1,t/{WIPE}),3)':y=0[m10]")
                media = "[m10]"
            graph.append(f"{media}[ui]overlay=0:0:format=yuv420[v]")
        graph.append("[v]format=yuv420p,setsar=1,setparams=range=tv:color_primaries=bt709:color_trc=bt709:colorspace=bt709[out]")
        threads = ffmpeg_threads(self.workers)
        run(["ffmpeg", "-v", "error", "-y", "-threads", threads, *inputs, "-filter_complex", ";".join(graph), "-map", "[out]",
             "-frames:v", frames, *self.enc, "-threads", threads, out])
        if e["media"] and e["feeds_wipe"]:
            e["last"] = self.work / f"seg{e['index']:02d}_last.png"
            run(["ffmpeg", "-v", "error", "-y", "-sseof", "-0.05", "-i", out, "-update", "1", e["last"]])
        e["segment"] = out

    def draw(self):
        """Start drawing card frames in the background; they do not depend on speech timing."""
        self.workers = render_workers(len(self.timeline))
        self.pool = ThreadPoolExecutor(max_workers=self.workers)
        self.drawing = [self.pool.submit(self.capture, self.timeline[k::self.workers]) for k in range(self.workers)]

    def picture(self):
        with self.pool as pool:
            for job in self.drawing:
                job.result()
            pending = list(self.timeline)
            while pending:
                ready = [e for e in pending if not e["wiping"] or self.timeline[e["index"] - 1].get("last")]
                list(pool.map(self.segment, ready))
                pending = [e for e in pending if e not in ready]
        listing = self.work / "concat.txt"
        listing.write_text("".join(f"file '{e['segment']}'\n" for e in self.timeline))
        return listing

    def sample_frames(self, at=0.8):
        return [e["start"] + min(e["frames"] - 1, round(e["frames"] * at)) for e in self.timeline]

    def contact(self, video, out, columns=None):
        picks = self.sample_frames()
        columns = columns or min(5, len(picks))
        rows = math.ceil(len(picks) / columns)
        select = "+".join(f"eq(n,{n})" for n in picks)
        paper = "0x" + self.theme["paper"].lstrip("#")
        tile_h = round(432 * H / W / 2) * 2 if not WIDE else 432
        tile_w = 432 if not WIDE else 768
        run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vf",
             f"select='{select}',scale={tile_w}:{tile_h}:flags=lanczos,tile={columns}x{rows}:padding=12:margin=12:color={paper}",
             "-fps_mode", "vfr", "-frames:v", "1", "-update", "1", out])

    def specimen(self, video, out):
        select = "+".join(f"eq(n,{n})" for n in self.sample_frames())
        run(["ffmpeg", "-v", "error", "-y", "-i", video, "-vf", f"select='{select}'", "-fps_mode", "vfr",
             "-start_number", "0", self.work / "specimen_%02d.png"])
        cells = []
        for e in self.timeline:
            kind = e["card"]["type"]
            spec = TEMPLATES[kind]
            low, high = spec["seconds"]
            cells.append(
                f"<div class='cell'><img src='file://{self.work}/specimen_{e['index']:02d}.png'><div class='meta'>"
                f"<div class='kind'><span class='num'>{e['index'] + 1}</span>{kind}</div>"
                f"<div class='why'>{esc(spec['purpose'])}</div>"
                f"<div class='spec'><b>{low:g} to {high:g} s</b><span>{esc(spec['words'])}</span></div>"
                f"<div class='spec'><span>{esc(spec['motion'])}</span></div></div></div>"
            )
        t = self.theme
        columns = 4
        cell_w = (1920 - 2 * 64 - (columns - 1) * 32) / columns
        sheet_h = round(250 + math.ceil(len(cells) / columns) * (cell_w * H / W + 190))
        body = (
            "<style>"
            f"html,body{{width:1920px;height:{sheet_h}px}}body{{background:{t['paper']};color:{t['ink']}}}"
            ".sheet{position:absolute;inset:0;padding:48px 64px}"
            "h1{font-size:76px;letter-spacing:-0.045em;line-height:1;font-weight:500}"
            f".lede{{font-size:27px;color:{t['grey']};margin-top:12px;letter-spacing:-0.01em;font-weight:400}}"
            f".grid{{display:grid;grid-template-columns:repeat({columns},minmax(0,1fr));gap:30px 32px;margin-top:34px;flex:none}}"
            ".grid .cell{display:block}.cell img{display:block;width:100%;border:1px solid rgba(17,17,16,.25)}"
            ".meta{margin-top:14px}"
            ".kind{font-size:44px;letter-spacing:-0.035em;line-height:1;display:flex;align-items:baseline;gap:14px}"
            f".num{{font-family:{t['mono']};font-size:24px;color:{t['accent']};letter-spacing:0}}"
            ".why{font-size:26px;margin-top:8px;letter-spacing:-0.015em;font-weight:400;line-height:1.25}"
            f".spec{{display:flex;gap:16px;margin-top:7px;font-family:{t['mono']};font-size:16.5px;letter-spacing:0;color:{t['grey']};white-space:nowrap}}"
            f".spec b{{color:{t['ink']};font-weight:500}}"
            "</style>"
            f"<div class='sheet'><h1>Explainer card suite v2</h1>"
            f"<div class='lede'>{len(cells)} composable, single-purpose motion cards, {W}x{H}, built for a phone at 2.5x. "
            "One focal point each, readable in half a second, any order. fast-explainer templates prints the schema.</div>"
            f"<div class='grid'>{''.join(cells)}</div></div>"
        )
        browser = Browser(self.chrome)
        try:
            browser.resize(1920, sheet_h, 2)
            browser.open(self.page("specimen_sheet", body))
            browser.shot(out)
        finally:
            browser.close()


def tone(freq, seconds, decay, harmonics=((1, 1.0),), attack=0.002):
    count = int(seconds * SR)
    ramp = max(1, int(attack * SR))
    return [
        sum(g * math.sin(2 * math.pi * freq * h * i / SR) for h, g in harmonics)
        * math.exp(-decay * i / SR) * min(1.0, i / ramp) * min(1.0, (count - i) / 96)
        for i in range(count)
    ]


def kick(seconds=0.2, punch=1.0):
    count = int(seconds * SR)
    out = []
    for i in range(count):
        t = i / SR
        phase = 2 * math.pi * (48 * t + (130 / 30) * (1 - math.exp(-30 * t)))
        out.append(math.sin(phase) * math.exp(-t * 16 / punch) * min(1.0, i / 48) * min(1.0, (count - i) / 200))
    return out


def noise(seconds, decay, rng, dark=0.0, swell=0.0):
    count = int(seconds * SR)
    out, previous, smooth = [], 0.0, 0.0
    for i in range(count):
        white = rng.uniform(-1, 1)
        smooth += (1 - dark) * (white - smooth)
        sample = smooth if dark else white - previous
        previous = white
        shape = math.sin(math.pi * i / count) ** 2 if swell else math.exp(-decay * i / SR)
        out.append(sample * shape * min(1.0, i / 24) * min(1.0, (count - i) / 96))
    return out


def midi(note):
    return 440.0 * 2 ** ((note - 69) / 12)


def score(timeline, total_frames, path):
    """Percussive bed: a hit on every cut, and one sound for every motion cue inside a card."""
    import array
    rng = random.Random(24)
    total = total_frames / FPS
    count = int(total * SR)
    left = array.array("d", [0.0]) * count
    right = array.array("d", [0.0]) * count
    tone_cache = {}

    def put(sound, at, gain=1.0, pan=0.0):
        start = int(round(at * SR))
        limit = min(len(sound), max(0, count - start))
        if limit <= 0:
            return
        gl, gr = gain * math.sqrt(0.5 * (1 - pan)), gain * math.sqrt(0.5 * (1 + pan))
        for i in range(limit):
            s = sound[i]
            idx = start + i
            left[idx] += s * gl
            right[idx] += s * gr

    def pluck(note, seconds=0.16, decay=22):
        key = ("p", note, round(seconds, 3), decay)
        buf = tone_cache.get(key)
        if buf is None:
            buf = tone(midi(note), seconds, decay, ((1, 1.0), (2, 0.35), (3, 0.12)))
            tone_cache[key] = buf
        return buf

    def tick(note):
        key = ("t", note)
        buf = tone_cache.get(key)
        if buf is None:
            buf = tone(midi(note), 0.05, 75, ((1, 1.0), (2.4, 0.4)), attack=0.0006)
            tone_cache[key] = buf
        return buf

    def bass(note, seconds=0.17):
        key = ("b", note, round(seconds, 3))
        buf = tone_cache.get(key)
        if buf is None:
            buf = tone(midi(note), seconds, 9, ((1, 1.0), (2, 0.3)), attack=0.004)
            tone_cache[key] = buf
        return buf

    thump, boom = kick(), kick(0.42, 2.4)
    hat, ghost, clap = noise(0.03, 150, rng), noise(0.018, 260, rng), noise(0.09, 46, rng, dark=0.55)
    swish = noise(0.14, 0, rng, swell=1.0)
    bass_line = [45, 45, 48, 43, 50, 45, 52, 47]
    climb = [69, 72, 74, 76, 79, 81, 84]

    grid = GRID * 2 / FPS
    for step in range(int(total / grid)):
        at = step * grid
        put(hat, at, 0.13, pan=0.25 if step % 2 else -0.25)
        put(ghost, at + grid / 2, 0.06, pan=-0.25 if step % 2 else 0.25)
        if step % 4 == 2:
            put(clap, at, 0.32)

    for n, e in enumerate(timeline):
        at, seconds, root = e["start"] / FPS, e["frames"] / FPS, bass_line[n % len(bass_line)]
        put(thump, at, 0.95)
        put(bass(root), at, 0.5)
        if e["wiping"]:
            put(swish, max(0, at - 0.07), 0.2)
        if e["media"]:
            for k in range(1, int(seconds / 0.4 + 1e-6)):
                put(thump, at + 0.4 * k, 0.5)
                put(bass(root, 0.14), at + 0.4 * k + 0.2, 0.34)
        for cue in e["cues"]:
            when, kind = at + max(0.0, cue[0] - e["lead"]), cue[1]
            if kind == "boom":
                put(boom, when, 0.7)
                put(pluck(81, 0.5, 7), when, 0.24)
                put(pluck(76, 0.5, 7), when, 0.18)
            elif kind == "sweep":
                put(swish, when, 0.16)
                put(pluck(88, 0.3, 12), when + 0.1, 0.24)
            elif kind == "count":
                steps = 7
                for k in range(steps):
                    put(tick(72 + 2 * k), when + cue[2] * (1 - (1 - k / steps) ** 2), 0.2, pan=-0.3 + 0.1 * k)
            elif kind == "land":
                put(pluck(84, 0.3, 11), when, 0.3)
                put(thump, when, 0.55)
            elif kind == "slam":
                put(thump, when, 0.7)
                put(tick(91), when, 0.3)
            elif kind == "tick":
                put(tick(76 + 2 * cue[2]), when, 0.26, pan=-0.3 + 0.2 * cue[2])
            elif kind == "note":
                put(pluck(climb[cue[2] % len(climb)], 0.22, 14), when, 0.32, pan=-0.4 + 0.2 * cue[2])
                put(tick(84), when, 0.18)
            elif kind == "buzz":
                for k, note in enumerate((57, 54)):
                    put(tone(midi(note), 0.13, 5, ((1, 1.0), (3, 0.4), (5, 0.22), (7, 0.1)), attack=0.004), when + 0.14 * k, 0.32)
            elif kind == "stamp":
                put(tick(88), when, 0.34, pan=-0.3 + 0.15 * cue[2])
                put(pluck(climb[cue[2] % len(climb)], 0.2, 16), when, 0.3)
                put(thump, when, 0.6)
            elif kind == "chord":
                ring = min(0.9, max(0.12, at + seconds - when))
                for note in (57, 64, 69, 76, 81):
                    put(pluck(note, ring, 4.5), when, 0.22)
                put(boom, when, 0.75)

    fade = int(0.12 * SR)
    tail = count - fade
    # 2048-bin tanh LUT matches math.tanh(1.15 * x) to <0.001 while avoiding ~2M libm calls.
    lut_n = 2048
    lut_max = 4.0
    lut_scale = lut_n / (2.0 * lut_max)
    tanh_lut = [math.tanh(1.15 * ((k / lut_scale) - lut_max)) * 27852.0 for k in range(lut_n + 1)]
    samples = array.array("h", [0]) * (count * 2)
    lut_hi = lut_n
    for i in range(count):
        lv, rv = left[i], right[i]
        lk = int((lv + lut_max) * lut_scale)
        rk = int((rv + lut_max) * lut_scale)
        sl = tanh_lut[0 if lk < 0 else lut_hi if lk > lut_hi else lk]
        sr = tanh_lut[0 if rk < 0 else lut_hi if rk > lut_hi else rk]
        if i >= tail:
            f = (count - i) / fade
            sl *= f
            sr *= f
        j = i * 2
        samples[j] = int(sl)
        samples[j + 1] = int(sr)
    if sys.byteorder != "little":
        samples.byteswap()
    with wave.open(str(path), "wb") as out:
        out.setnchannels(2)
        out.setsampwidth(2)
        out.setframerate(SR)
        out.writeframes(samples.tobytes())


def voice_track(timeline, total_frames, out):
    clips = [e for e in timeline if e["card"].get("voice_wav")]
    inputs, graph = [], []
    for k, e in enumerate(clips):
        inputs += ["-i", e["card"]["voice_wav"]]
        graph.append(f"[{k}:a]adelay={round(e['start'] / FPS * 1000)}:all=1[a{k}]")
    labels = "".join(f"[a{k}]" for k in range(len(clips)))
    total = total_frames / FPS
    graph.append(f"{labels}amix=inputs={len(clips)}:normalize=0,apad=whole_dur={total},pan=stereo|c0=c0|c1=c0[v]")
    run(["ffmpeg", "-v", "error", "-y", *inputs, "-filter_complex", ";".join(graph), "-map", "[v]", "-t", total, "-ar", SR, out])


def loudness(path):
    result = subprocess.run(["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-map", "0:a", "-af", "ebur128=peak=true",
                             "-f", "null", "-"], capture_output=True, text=True)
    summary = result.stderr.split("Summary:")[-1]
    integrated = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary).group(1))
    peak = float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary).group(1))
    return integrated, peak


def normalize(source, out, target):
    """Measure source LUFS once, apply exact gain + limiter, verify inline, and trim only if needed."""
    integrated, _ = loudness(source)
    gain = target - integrated
    for _ in range(3):
        result = subprocess.run(
            ["ffmpeg", "-hide_banner", "-nostats", "-y", "-i", str(source), "-filter_complex",
             f"[0:a]volume={gain:.2f}dB,alimiter=limit=0.84:level=false:attack=2:release=40,asplit[w][m];[m]ebur128=peak=true[n]",
             "-map", "[w]", "-ar", str(SR), str(out), "-map", "[n]", "-f", "null", "-"],
            capture_output=True, text=True,
        )
        if result.returncode != 0:
            fail(f"normalize failed:\n{result.stderr[-1500:]}")
        summary = result.stderr.split("Summary:")[-1]
        measured = float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary).group(1))
        if abs(measured - target) < 0.05:
            break
        gain += target - measured




def soundtrack(timeline, total_frames, work, voice, target):
    """Pulse bed from the motion cues, speech on top, mixed to the target loudness. Runs beside the picture."""
    work = Path(work)
    raw, bed = work / "bed_raw.wav", work / "bed.wav"
    score(timeline, total_frames, raw)
    if not voice:
        normalize(raw, bed, target)
        return
    pulse, said_raw, said, mixed = work / "pulse.wav", work / "voice_raw.wav", work / "voice.wav", work / "mix_raw.wav"
    normalize(raw, pulse, voice["bed_lufs"])
    voice_track(timeline, total_frames, said_raw)
    normalize(said_raw, said, voice["lufs"])
    run(["ffmpeg", "-v", "error", "-y", "-i", said, "-i", pulse, "-filter_complex",
         "[0:a][1:a]amix=inputs=2:normalize=0[m]", "-map", "[m]", "-ar", SR, mixed])
    normalize(mixed, bed, target)


def verify(path):
    """One decode pass: decode errors, black frames, loudness."""
    result = subprocess.run(
        ["ffmpeg", "-hide_banner", "-nostats", "-i", str(path), "-filter_complex",
         "[0:v]blackdetect=d=0.03:pic_th=0.98:pix_th=0.10[v];[0:a]ebur128=peak=true[a]",
         "-map", "[v]", "-map", "[a]", "-f", "null", "-"], capture_output=True, text=True)
    summary = result.stderr.split("Summary:")[-1]
    probe = json.loads(run(["ffprobe", "-v", "error", "-show_entries",
                            "format=duration,size:stream=codec_name,profile,pix_fmt,width,height,r_frame_rate",
                            "-of", "json", path]).stdout)
    video = next(s for s in probe["streams"] if s.get("width"))
    return {
        "seconds": round(float(probe["format"]["duration"]), 2),
        "bytes": int(probe["format"]["size"]),
        "video": f"{video['width']}x{video['height']}@{video['r_frame_rate'].split('/')[0]} {video['codec_name']}-{video['profile'].lower()} {video['pix_fmt']}",
        "decode_errors": len(re.findall(r"(?im)^.*\b(error|corrupt|invalid data)\b", result.stderr)) + (result.returncode != 0),
        "black": result.stderr.count("black_start"),
        "lufs": float(re.search(r"I:\s+(-?[\d.]+) LUFS", summary).group(1)),
        "peak": float(re.search(r"Peak:\s+(-?[\d.]+) dBFS", summary).group(1)),
    }


def load(path, args):
    deck = json.loads(Path(path).read_text())
    base = Path(path).resolve().parent
    for card in deck.get("cards", []):
        for spec in media_specs(card):
            if "media" in spec:
                spec["media"] = str((base / spec["media"]).resolve())
    set_aspect(getattr(args, "aspect", None) or deck.get("aspect", "1:1"))
    voice = deck.setdefault("voice", {})
    if getattr(args, "voice", None):
        voice["engine"] = args.voice
    if getattr(args, "speed", None):
        voice["tempo"] = args.speed
    return deck


def table(renderer, voice):
    rows = [f"{'#':>2}  {'card':<8} {'start':>6} {'len':>5}  {'enter':<5} spoken"]
    for e in renderer.timeline:
        card = e["card"]
        spoken = f"{card['voice_seconds']:.2f}s {card['voice']}" if card.get("voice_wav") else ""
        rows.append(f"{e['index'] + 1:>2}  {card['type']:<8} {e['start'] / FPS:>5.1f}s {e['frames'] / FPS:>4.1f}s  "
                    f"{'wipe' if e['wiping'] else 'cut':<5} {spoken}")
    return "\n".join(rows)


def spoken_wpm(deck):
    said = [c for c in deck["cards"] if c.get("voice_wav")]
    return round(sum(words(c["voice"]) for c in said) / sum(c["voice_seconds"] for c in said) * 60) if said else 0


def render(args):
    began = time.time()
    deck = load(args.deck, args)
    validate(deck, timed=False)
    work = Path(args.work) if args.work else Path(tempfile.mkdtemp(prefix="fast-explainer-"))
    renderer = Renderer(deck, work)
    renderer.draw()
    voice = lock_to_voice(deck, work)
    marks = [("voice", time.time())]
    validate(deck)
    renderer.schedule()
    if args.verbose:
        print(table(renderer, voice))
    slim = [{"start": e["start"], "frames": e["frames"], "wiping": e["wiping"], "lead": e["lead"], "cues": e["cues"],
             "media": e["media"], "card": {"voice_wav": e["card"].get("voice_wav")}} for e in renderer.timeline]
    audio = multiprocessing.Process(target=soundtrack, args=(slim, renderer.total_frames, str(work), voice, deck.get("lufs", -14.0)))
    audio.start()
    listing = renderer.picture()
    marks.append(("picture", time.time()))
    audio.join()
    marks.append(("audio_wait", time.time()))
    if audio.exitcode != 0:
        fail("soundtrack failed")
    out = Path(args.out)
    out.parent.mkdir(parents=True, exist_ok=True)
    run(["ffmpeg", "-v", "error", "-y", "-f", "concat", "-safe", "0", "-i", listing, "-i", work / "bed.wav",
         "-c:v", "copy", "-c:a", "aac", "-b:a", "256k", "-ar", SR, "-movflags", "+faststart", out])
    contact = Path(args.contact) if args.contact else out.with_name(out.stem + "-contact.png")
    with ThreadPoolExecutor(max_workers=3) as pool:
        checks = pool.submit(verify, out)
        sheet = pool.submit(renderer.contact, out, contact)
        special = pool.submit(renderer.specimen, out, args.specimen) if args.specimen else None
        report = checks.result()
        sheet.result()
        if special:
            special.result()
    marks.append(("mux_verify_contact", time.time()))
    if args.verbose:
        print("stages " + " ".join(f"{name}={at - before:.1f}s" for (name, at), before in zip(marks, [began] + [m[1] for m in marks])))
    target = deck.get("lufs", -14.0)
    ok = report["decode_errors"] == 0 and report["black"] == 0 and abs(report["lufs"] - target) <= 0.3
    speech = "none"
    if voice:
        speech = f"{voice['engine']}:{voice['name']} tempo={voice['tempo']} wpm={spoken_wpm(deck)} cached={voice['cached']}/{len([c for c in deck['cards'] if c.get('voice')])}"
        if voice.get("fallback"):
            speech += " fallback=kokoro-missing"
    print(f"ok={int(ok)} mp4={out} contact={contact}" + (f" specimen={args.specimen}" if args.specimen else ""))
    print(f"video={report['video']} seconds={report['seconds']} cards={len(renderer.timeline)} bytes={report['bytes']}")
    print(f"audio=lufs:{report['lufs']} peak:{report['peak']} voice={speech}")
    print(f"checks=decode:{report['decode_errors']} black:{report['black']} render_s={time.time() - began:.1f}")
    if not args.work:
        shutil.rmtree(work, ignore_errors=True)
    sys.exit(0 if ok else 1)


def main():
    parser = argparse.ArgumentParser(prog="fast-explainer", description="Fast, phone-first explainer videos from a JSON deck of motion cards.")
    commands = parser.add_subparsers(dest="command", required=True)
    commands.add_parser("templates", help="print the one-line-per-card schema cheatsheet")
    check = commands.add_parser("validate", help="check a deck without rendering")
    check.add_argument("deck")
    check.add_argument("--aspect", choices=list(ASPECTS))
    make = commands.add_parser("render", help="validate, render MP4 and contact sheet, verify, print a receipt")
    make.add_argument("deck")
    make.add_argument("-o", "--out", required=True, help="output MP4")
    make.add_argument("--aspect", choices=list(ASPECTS), help="default 1:1")
    make.add_argument("--speed", type=float, help="speech tempo, default 1.75")
    make.add_argument("--voice", choices=["kokoro", "say"], help="speech engine, default kokoro")
    make.add_argument("--contact", help="contact sheet path, default <out>-contact.png")
    make.add_argument("--specimen", help="also write a labelled specimen sheet, one cell per card")
    make.add_argument("--work", help="keep intermediates in this directory")
    make.add_argument("-v", "--verbose", action="store_true", help="print the card timing table")
    args = parser.parse_args()
    if args.command == "templates":
        print(cheatsheet())
    elif args.command == "validate":
        deck = load(args.deck, args)
        validate(deck, timed=False)
        spoken = sum(words(c.get("voice", "")) for c in deck["cards"])
        print(f"ok=1 cards={len(deck['cards'])} aspect={W}x{H} est_seconds={spoken / SPOKEN_WPM * 60:.0f}")
    else:
        render(args)


if __name__ == "__main__":
    main()
