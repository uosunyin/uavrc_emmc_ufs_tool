#!/usr/bin/env python3
"""Verify quota resolution using deployed API code + RDS data."""
from __future__ import annotations

import json
import os
import sys
from datetime import datetime, timezone
from pathlib import Path

import pymysql

API_ROOT = Path("/opt/emmc-ufs-tool/api")
sys.path.insert(0, str(API_ROOT))

from app import user_cloud  # noqa: E402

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


def license_row_status(lic: dict) -> str:
    if str(lic.get("status")) == "revoked":
        return "revoked"
    exp_raw = lic.get("expire_at")
    if exp_raw is None or str(exp_raw).strip() in {"", "null", "None"}:
        return "active"
    now = datetime.now(timezone.utc)
    try:
        exp = datetime.fromisoformat(str(exp_raw))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
    except Exception:
        return "expired"
    return "active" if exp > now else "expired"


def quota_for_user(user_id: str, lic: dict, cards: dict) -> dict:
    active = bool(lic) and license_row_status(lic) == "active"
    card_q = None
    if lic.get("cloud_quota_bytes") is not None:
        try:
            card_q = int(lic.get("cloud_quota_bytes"))
        except Exception:
            card_q = None
    elif str(lic.get("source") or "") == "card_key":
        card = cards.get(str(lic.get("source_ref") or ""))
        if card and card.get("cloud_quota_bytes") is not None:
            try:
                card_q = int(card.get("cloud_quota_bytes"))
            except Exception:
                card_q = None
    resolved = user_cloud.resolve_quota_limit(
        membership_plan=str(lic.get("membership_plan") or "none"),
        license_source=str(lic.get("source") or "") or None,
        license_active=active,
        card_quota_bytes=card_q,
        user_id=user_id,
    )
    return resolved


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
    cards: dict[str, dict] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT card_key, payload_json FROM license_cards")
        for ck, pj in cur.fetchall():
            cards[str(ck)] = json.loads(pj)
        cur.execute("SELECT user_id, payload_json FROM app_licenses")
        rows = cur.fetchall()
    conn.close()

    zero = []
    for user_id, pj in rows:
        lic = json.loads(pj)
        r = quota_for_user(str(user_id), lic, cards)
        if int(r.get("limit_bytes") or 0) <= 0:
            zero.append((str(user_id), str(lic.get("source")), str(lic.get("source_ref"))))
    print("users_with_zero_quota", len(zero))
    for z in zero:
        print(" ", z)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
