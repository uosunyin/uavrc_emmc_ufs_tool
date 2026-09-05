#!/usr/bin/env python3
"""Find bound cards whose bind_user_id has no app_licenses row."""
from __future__ import annotations

import json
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
    lic_uids: set[str] = set()
    with conn.cursor() as cur:
        cur.execute("SELECT user_id FROM app_licenses")
        lic_uids = {str(r[0]) for r in cur.fetchall()}
        cur.execute("SELECT card_key, payload_json FROM license_cards WHERE status='bound'")
        bound = cur.fetchall()
    conn.close()
    orphan = []
    for ck, pj in bound:
        card = json.loads(pj)
        uid = str(card.get("bind_user_id") or "")
        if uid and uid not in lic_uids:
            orphan.append((ck, uid, card.get("bind_email")))
    print("orphan_bound_cards", len(orphan))
    for o in orphan:
        print(o)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
