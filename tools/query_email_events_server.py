#!/usr/bin/env python3
"""Query recent email_send_failed from RDS on ECS."""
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
    try:
        with conn.cursor() as cur:
            cur.execute(
                """
                SELECT event_type, target, detail, created_at
                FROM security_events
                WHERE event_type IN ('email_send_failed', 'otp_rate_limit')
                ORDER BY created_at DESC
                LIMIT 15
                """
            )
            rows = cur.fetchall()
            if not rows:
                print("NO_EVENTS")
                return 0
            for et, target, detail, created_at in rows:
                if isinstance(detail, (bytes, bytearray)):
                    detail = detail.decode("utf-8", "ignore")
                if isinstance(detail, str):
                    try:
                        detail = json.loads(detail)
                    except json.JSONDecodeError:
                        pass
                print(created_at, et, target, detail)
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
