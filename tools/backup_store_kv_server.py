#!/usr/bin/env python3
"""Backup store_apps / store_allowlist from RDS to /tmp on ECS."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pymysql

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
OUT = Path("/tmp/store_kv_backup.json")


def load_env(p: Path) -> None:
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ[k] = v


def main() -> int:
    load_env(ENV_FILE)
    conn = pymysql.connect(
        host=os.environ["RDS_HOST"],
        port=int(os.environ.get("RDS_PORT", "3306")),
        user=os.environ["RDS_USER"],
        password=os.environ["RDS_PASSWORD"],
        database=os.environ["RDS_DB"],
        charset="utf8mb4",
    )
    backup: dict[str, object] = {"backed_up_at": datetime.now(timezone.utc).isoformat(), "keys": {}}
    try:
        with conn.cursor() as cur:
            for key in ("store_apps", "store_allowlist", "store_card_supply"):
                cur.execute("SELECT payload_json FROM app_kv_config WHERE config_key=%s", (key,))
                row = cur.fetchone()
                if not row:
                    backup["keys"][key] = None
                    continue
                payload = row[0]
                if isinstance(payload, (bytes, bytearray)):
                    payload = payload.decode("utf-8", "ignore")
                backup["keys"][key] = json.loads(payload) if isinstance(payload, str) else payload
    finally:
        conn.close()
    OUT.write_text(json.dumps(backup, ensure_ascii=False, indent=2), encoding="utf-8")
    apps = backup["keys"].get("store_apps") or {}
    app_count = len(apps.get("apps", [])) if isinstance(apps, dict) else 0
    allow = backup["keys"].get("store_allowlist") or {}
    allow_count = len(allow.get("entries", [])) if isinstance(allow, dict) else 0
    print("BACKUP_OK", OUT, "apps", app_count, "allowlist", allow_count)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
