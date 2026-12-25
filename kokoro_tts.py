#!/usr/bin/env python3
"""Speak lines with Kokoro.

Batch mode (default): reads JSON jobs on stdin: [{"text", "out", "voice"}].
Daemon mode (--serve <sock>): keeps the ONNX model warm in memory over a Unix socket
and auto-exits after idle seconds so subsequent renders skip model cold-start.
"""
import argparse
import json
import os
import socket
import subprocess
import sys
import time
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


def load_model():
    models = resolve_models_dir()
    sess_opts = ort.SessionOptions()
    sess_opts.intra_op_num_threads = int(threads)
    sess_opts.inter_op_num_threads = 1
    session = ort.InferenceSession(str(models / "kokoro-v1.0.onnx"), sess_options=sess_opts)
    return Kokoro.from_session(session, str(models / "voices-v1.0.bin"))


def synthesize(kokoro, jobs):
    for job in jobs:
        lang = "en-gb" if job["voice"].startswith("b") else "en-us"
        samples, rate = kokoro.create(job["text"], voice=job["voice"], speed=1.0, lang=lang)
        soundfile.write(job["out"], samples, rate)


def serve(sock_path, idle_timeout):
    sock_file = Path(sock_path)
    sock_file.parent.mkdir(parents=True, exist_ok=True)
    if sock_file.exists():
        sock_file.unlink()
    kokoro = load_model()
    srv = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
    srv.bind(str(sock_file))
    srv.listen(8)
    srv.settimeout(1.0)
    last_used = time.monotonic()
    try:
        while time.monotonic() - last_used < idle_timeout:
            try:
                conn, _ = srv.accept()
            except socket.timeout:
                continue
            last_used = time.monotonic()
            with conn:
                try:
                    chunks = []
                    while True:
                        data = conn.recv(65536)
                        if not data:
                            break
                        chunks.append(data)
                        if b"\n" in data:
                            break
                    raw = b"".join(chunks).split(b"\n", 1)[0]
                    jobs = json.loads(raw.decode("utf-8"))
                    synthesize(kokoro, jobs)
                    conn.sendall(json.dumps({"ok": True, "count": len(jobs)}).encode("utf-8") + b"\n")
                except Exception as exc:
                    conn.sendall(json.dumps({"ok": False, "error": str(exc)}).encode("utf-8") + b"\n")
            last_used = time.monotonic()
    finally:
        srv.close()
        sock_file.unlink(missing_ok=True)


def main():
    parser = argparse.ArgumentParser()
    parser.add_argument("--serve", metavar="SOCK", help="run warm Unix-socket daemon")
    parser.add_argument("--idle-timeout", type=float, default=600.0)
    args = parser.parse_args()
    if args.serve:
        serve(args.serve, args.idle_timeout)
        return
    kokoro = load_model()
    synthesize(kokoro, json.load(sys.stdin))


if __name__ == "__main__":
    main()
