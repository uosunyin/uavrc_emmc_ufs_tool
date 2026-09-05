#!/usr/bin/env python3
"""Verify register_gift_devices table exists on ECS RDS."""
from __future__ import annotations

import os
from pathlib import Path

import pymysql

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")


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
    try:
        with conn.cursor() as cur:
            cur.execute("SHOW TABLES LIKE 'register_gift_devices'")
            row = cur.fetchone()
            if not row:
                print("MISSING register_gift_devices")
                return 1
            cur.execute("DESCRIBE register_gift_devices")
            cols = [r[0] for r in cur.fetchall()]
            print("OK register_gift_devices columns:", ",".join(cols))
            cur.execute("SELECT COUNT(*) FROM register_gift_devices")
            print("rows", cur.fetchone()[0])
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
