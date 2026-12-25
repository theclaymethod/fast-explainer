#!/usr/bin/env python3
"""Speak lines with Kokoro. Run with the project .venv; reads JSON jobs on stdin: [{"text", "out", "voice"}]."""
import json
import sys
from pathlib import Path

import soundfile
from kokoro_onnx import Kokoro

models = Path(__file__).resolve().parent / "models"
kokoro = Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))
for job in json.load(sys.stdin):
    lang = "en-gb" if job["voice"].startswith("b") else "en-us"
    samples, rate = kokoro.create(job["text"], voice=job["voice"], speed=1.0, lang=lang)
    soundfile.write(job["out"], samples, rate)
