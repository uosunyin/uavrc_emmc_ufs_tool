#!/usr/bin/env python3
"""Verify store card tables exist on ECS RDS."""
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
            for table in ("store_app_cards", "store_card_orders", "app_kv_config"):
                cur.execute(f"SHOW TABLES LIKE %s", (table,))
                if not cur.fetchone():
                    print("MISSING", table)
                    return 1
            cur.execute("SELECT config_key FROM app_kv_config WHERE config_key IN ('store_apps','store_allowlist')")
            keys = sorted(r[0] for r in cur.fetchall())
            print("KV_KEYS", ",".join(keys))
            cur.execute("SELECT COUNT(*) FROM store_app_cards")
            print("store_app_cards_rows", cur.fetchone()[0])
            cur.execute("SELECT COUNT(*) FROM store_card_orders")
            print("store_card_orders_rows", cur.fetchone()[0])
    finally:
        conn.close()
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
