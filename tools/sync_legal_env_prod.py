#!/usr/bin/env python3
"""Sync LEGAL_* vars from backend/deploy/.env.example to production."""
from __future__ import annotations

import json
import subprocess
import sys
import tempfile
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
EXAMPLE = ROOT / "backend" / "deploy" / ".env.example"
PEM = ROOT / "backend" / "aliyun" / "uavrc-uosun-aliyun.pem"
HOST = "root@uavrc.uosun.cn"


def parse_example() -> dict[str, str]:
    vals: dict[str, str] = {}
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        if k.strip().startswith("LEGAL_"):
            vals[k.strip()] = v.strip()
    if "LEGAL_VERSION" not in vals:
        print("ERROR: LEGAL_VERSION not found in .env.example", file=sys.stderr)
        sys.exit(1)
    return vals


def main() -> int:
    vals = parse_example()
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json", encoding="utf-8") as f:
        json.dump(vals, f)
        jpath = f.name
    try:
        apply_script = ROOT / "tools" / "apply_legal_patch_server.py"
        subprocess.run(["scp", "-i", str(PEM), "-q", jpath, f"{HOST}:/tmp/legal_patch.json"], check=True)
        subprocess.run(["scp", "-i", str(PEM), "-q", str(apply_script), f"{HOST}:/tmp/apply_legal_patch_server.py"], check=True)
        subprocess.run(["ssh", "-i", str(PEM), HOST, "python3 /tmp/apply_legal_patch_server.py"], check=True)
        subprocess.run(["ssh", "-i", str(PEM), HOST, "systemctl restart emmc-ufs-api && systemctl is-active emmc-ufs-api"], check=True)
    finally:
        Path(jpath).unlink(missing_ok=True)
    print("OK production LEGAL_* patched and service restarted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
