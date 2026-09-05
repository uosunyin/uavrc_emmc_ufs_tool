#!/usr/bin/env python3
"""Detailed card_key license quota simulation on production RDS."""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from pathlib import Path

import pymysql

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
DEFAULT_BYTES = 20 * (1024**3)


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


def lic_status(lic: dict) -> str:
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

    print("=== card_key licenses ===")
    for user_id, pj in rows:
        lic = json.loads(pj)
        if str(lic.get("source") or "").strip().lower() != "card_key":
            continue
        ref = str(lic.get("source_ref") or "")
        cq = lic.get("cloud_quota_bytes")
        st = lic_status(lic)
        card = cards.get(ref) or {}
        card_cq = card.get("cloud_quota_bytes")
        card_st = card.get("status")
        # simulate _quota_for_user
        active = bool(lic) and st == "active"
        card_q = None
        if cq is not None:
            try:
                card_q = int(cq)
            except Exception:
                card_q = None
        elif card and card_cq is not None:
            try:
                card_q = int(card_cq)
            except Exception:
                card_q = None
        limit = 0
        if active:
            if card_q and card_q > 0:
                limit = card_q
            else:
                limit = DEFAULT_BYTES
        print(
            f"uid={user_id} lic_status={st} exp={lic.get('expire_at')} "
            f"lic_cq={cq} card_cq={card_cq} card_status={card_st} resolved_limit={limit}"
        )

    print("=== bound cards without matching card_key license ===")
    for ck, card in cards.items():
        if str(card.get("status") or "").lower() != "bound":
            continue
        bu = str(card.get("bind_user_id") or "")
        if not bu:
            continue
        lic = None
        for user_id, pj in rows:
            if str(user_id) == bu:
                lic = json.loads(pj)
                break
        src = str((lic or {}).get("source") or "")
        cq = (lic or {}).get("cloud_quota_bytes")
        print(f"card={ck[:16]}... bind={bu} lic_source={src} lic_cq={cq} card_cq={card.get('cloud_quota_bytes')}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
