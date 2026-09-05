#!/usr/bin/env python3
"""Verify user cloud RDS tables on ECS."""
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
    tables = ("user_cloud_profile", "user_vault_objects", "user_vault_file_refs")
    try:
        with conn.cursor() as cur:
            for t in tables:
                cur.execute("SHOW TABLES LIKE %s", (t,))
                if not cur.fetchone():
                    print("MISSING", t)
                    return 1
                cur.execute(f"SELECT COUNT(*) FROM {t}")
                print(t, "rows", cur.fetchone()[0])
    finally:
        conn.close()
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
