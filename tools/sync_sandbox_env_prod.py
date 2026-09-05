#!/usr/bin/env python3
"""Sync sandbox / notify env vars to production from .env.example defaults."""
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

KEYS = (
    "PAY_NOTIFY_BASE_URL",
    "STORE_CARD_SANDBOX_APP_KEY",
    "STORE_CARD_SANDBOX_SECRET",
    "STORE_CARD_VENDOR_TIMEOUT_SEC",
    "STORE_CARD_VENDOR_TS_WINDOW_SEC",
    "STORE_CARD_NOTIFY_TIMEOUT_SEC",
)


def parse_example() -> dict[str, str]:
    vals: dict[str, str] = {}
    for line in EXAMPLE.read_text(encoding="utf-8").splitlines():
        line = line.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k = k.strip()
        if k in KEYS and v.strip():
            vals[k] = v.strip()
    # 生产固定回调/沙箱基址（example 中 PAY_NOTIFY 常为空）
    vals.setdefault("PAY_NOTIFY_BASE_URL", "https://uavrc.uosun.cn/api")
    if "PAY_NOTIFY_BASE_URL" not in vals:
        print("ERROR: missing PAY_NOTIFY_BASE_URL", file=sys.stderr)
        sys.exit(1)
    return vals


def main() -> int:
    vals = parse_example()
    with tempfile.NamedTemporaryFile("w", delete=False, suffix=".json", encoding="utf-8") as f:
        json.dump(vals, f)
        jpath = f.name
    try:
        apply_script = ROOT / "tools" / "apply_sandbox_env_patch_server.py"
        subprocess.run(["scp", "-i", str(PEM), "-q", jpath, f"{HOST}:/tmp/sandbox_env_patch.json"], check=True)
        subprocess.run(["scp", "-i", str(PEM), "-q", str(apply_script), f"{HOST}:/tmp/apply_sandbox_env_patch_server.py"], check=True)
        subprocess.run(["ssh", "-i", str(PEM), HOST, "python3 /tmp/apply_sandbox_env_patch_server.py"], check=True)
        subprocess.run(["ssh", "-i", str(PEM), HOST, "systemctl restart emmc-ufs-api && systemctl is-active emmc-ufs-api"], check=True)
    finally:
        Path(jpath).unlink(missing_ok=True)
    print("OK production sandbox env patched")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
