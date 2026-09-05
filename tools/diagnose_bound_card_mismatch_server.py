#!/usr/bin/env python3
"""Inspect specific users with bound cards but wrong license source."""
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
    licenses: dict[str, dict] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT user_id, payload_json FROM app_licenses")
        for uid, pj in cur.fetchall():
            licenses[str(uid)] = json.loads(pj)
        cur.execute("SELECT card_key, payload_json FROM license_cards WHERE status='bound'")
        bound = cur.fetchall()
    conn.close()

    for ck, pj in bound:
        card = json.loads(pj)
        uid = str(card.get("bind_user_id") or "")
        lic = licenses.get(uid) or {}
        print("---")
        print("card_key", ck)
        print("bind_user", uid, "bind_email", card.get("bind_email"))
        print("lic_source", lic.get("source"), "source_ref", lic.get("source_ref"))
        print("lic_cq", lic.get("cloud_quota_bytes"), "card_cq", card.get("cloud_quota_bytes"))
        print("lic_status", lic.get("status"), "exp", lic.get("expire_at"))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
