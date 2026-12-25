#!/usr/bin/env python3
"""Speak lines with Kokoro. Run with the project .venv; reads JSON jobs on stdin: [{"text", "out", "voice"}]."""
import json
import os
import subprocess
import sys
from pathlib import Path

threads = str(max(1, min(int(os.environ.get("FAST_EXPLAINER_ORT_THREADS", os.environ.get("OMP_NUM_THREADS", "4"))), os.cpu_count() or 4)))
for var in ("OMP_NUM_THREADS", "OPENBLAS_NUM_THREADS", "MKL_NUM_THREADS", "VECLIB_MAXIMUM_THREADS"):
    os.environ.setdefault(var, threads)

import onnxruntime as ort
import soundfile
from kokoro_onnx import Kokoro


def resolve_models_dir():
    env_dir = os.environ.get("FAST_EXPLAINER_MODELS_DIR")
    if env_dir:
        return Path(env_dir)
    here = Path(__file__).resolve().parent
    local = here / "models"
    if (local / "kokoro-v1.0.onnx").exists():
        return local
    try:
        common = subprocess.check_output(
            ["git", "-C", str(here), "rev-parse", "--path-format=absolute", "--git-common-dir"],
            text=True, stderr=subprocess.DEVNULL,
        ).strip()
        shared = Path(common).parent / "models"
        if (shared / "kokoro-v1.0.onnx").exists():
            return shared
    except Exception:
        pass
    return local


models = resolve_models_dir()
sess_opts = ort.SessionOptions()
sess_opts.intra_op_num_threads = int(threads)
sess_opts.inter_op_num_threads = 1
session = ort.InferenceSession(str(models / "kokoro-v1.0.onnx"), sess_options=sess_opts)
kokoro = Kokoro.from_session(session, str(models / "voices-v1.0.bin"))
for job in json.load(sys.stdin):
    lang = "en-gb" if job["voice"].startswith("b") else "en-us"
    samples, rate = kokoro.create(job["text"], voice=job["voice"], speed=1.0, lang=lang)
    soundfile.write(job["out"], samples, rate)
