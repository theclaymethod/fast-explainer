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
import sys
import time
from pathlib import Path

import soundfile
from kokoro_onnx import Kokoro


def load_model():
    models = Path(__file__).resolve().parent / "models"
    return Kokoro(str(models / "kokoro-v1.0.onnx"), str(models / "voices-v1.0.bin"))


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
