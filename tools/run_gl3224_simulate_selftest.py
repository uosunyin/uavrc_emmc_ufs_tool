#!/usr/bin/env python3
"""
No hardware / no 32-bit Python required: validates ustor-write-external-rom --simulate-success
NDJSON stream and exit code (for CI or agent smoke tests).

Usage (from repo root):
  python tools/run_gl3224_simulate_selftest.py
"""
from __future__ import annotations

import glob
import json
import os
import subprocess
import sys


def main() -> int:
    root = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    cfg = os.path.join(root, "extend", "GL3224 update tool v1.0", "Config")
    bins = sorted(glob.glob(os.path.join(cfg, "*.bin")))
    if not bins:
        print("SKIP: no Config/*.bin", file=sys.stderr)
        return 0
    bin_path = bins[0]
    bridge = os.path.join(root, "tools", "gl3224_bridge_x86.py")
    cmd = [
        sys.executable,
        bridge,
        "--repo-root",
        root,
        "ustor-write-external-rom",
        "--file",
        bin_path,
        "--chunk",
        "8192",
        "--simulate-success",
    ]
    r = subprocess.run(cmd, capture_output=True, text=True, encoding="utf-8", errors="replace")
    lines = [ln.strip() for ln in r.stdout.splitlines() if ln.strip().startswith("{")]
    if r.returncode != 0:
        print(r.stdout, file=sys.stderr)
        print(r.stderr, file=sys.stderr)
        return 1
    if not lines:
        print("no NDJSON lines on stdout", file=sys.stderr)
        return 1
    last = json.loads(lines[-1])
    if last.get("type") != "done" or not last.get("ok") or not last.get("simulate_success"):
        print("unexpected last payload:", last, file=sys.stderr)
        return 1
    print("gl3224_simulate_selftest ok:", bin_path, last.get("total"), "bytes")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
