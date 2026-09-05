#!/usr/bin/env python3
"""Load backend/deploy/.env then run a command. Usage: python tools/run_with_deploy_env.py [--] cmd ..."""
from __future__ import annotations

import os
import subprocess
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
ENV_PATH = ROOT / "backend" / "deploy" / ".env"


def load_env() -> None:
    if not ENV_PATH.is_file():
        raise SystemExit(f"missing {ENV_PATH}")
    for line in ENV_PATH.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        key, val = line.split("=", 1)
        val = val.strip()
        if len(val) >= 2 and val[0] == val[-1] and val[0] in "\"'":
            val = val[1:-1]
        os.environ.setdefault(key.strip(), val)


def main() -> None:
    argv = sys.argv[1:]
    if argv[:1] == ["--"]:
        argv = argv[1:]
    if not argv:
        raise SystemExit("usage: run_with_deploy_env.py [--] command [args...]")
    load_env()
    raise SystemExit(subprocess.run(argv, env=os.environ, cwd=str(ROOT)).returncode)


if __name__ == "__main__":
    main()
