#!/usr/bin/env python3
"""Build smtp_patch.json from backend/deploy/.env.example and upload to prod."""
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
    vals: dict[str, str] = {
        "SMTP_HOST": "smtp.exmail.qq.com",
        "SMTP_PORT": "465",
        "SMTP_USER": "ai@uavrc.cn",
        "SMTP_FROM": "ai@uavrc.cn",
        "SMTP_FROM_NAME": "UAVRC",
    }
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if line.startswith("SMTP_PASS="):
            vals["SMTP_PASS"] = line.split("=", 1)[1].strip()
    if "SMTP_PASS" not in vals:
        print("ERROR: SMTP_PASS not found in .env.example", file=sys.stderr)
        sys.exit(1)
    return vals


def main() -> int:
    vals = parse_example()
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json", encoding="utf-8") as f:
        json.dump(vals, f)
        jpath = f.name
    try:
        apply_script = ROOT / "tools" / "apply_smtp_patch_server.py"
        subprocess.run(["scp", "-i", str(PEM), "-q", jpath, f"{HOST}:/tmp/smtp_patch.json"], check=True)
        subprocess.run(["scp", "-i", str(PEM), "-q", str(apply_script), f"{HOST}:/tmp/apply_smtp_patch_server.py"], check=True)
        subprocess.run(["ssh", "-i", str(PEM), HOST, "python3 /tmp/apply_smtp_patch_server.py"], check=True)
        subprocess.run(["ssh", "-i", str(PEM), HOST, "systemctl restart emmc-ufs-api && systemctl is-active emmc-ufs-api"], check=True)
    finally:
        Path(jpath).unlink(missing_ok=True)
    print("OK production SMTP patched and service restarted")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
