#!/usr/bin/env python3
"""Backfill cloud_quota_bytes for card-bound users (license_cards + app_licenses)."""
from __future__ import annotations

import json
import os
import sys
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


def quota_missing(obj: dict) -> bool:
    cq = obj.get("cloud_quota_bytes")
    if cq is None:
        return True
    try:
        return int(cq) <= 0
    except (TypeError, ValueError):
        return True


def card_quota(card: dict) -> int:
    cq = card.get("cloud_quota_bytes")
    if cq is None:
        return DEFAULT_BYTES
    try:
        v = int(cq)
        return v if v > 0 else DEFAULT_BYTES
    except (TypeError, ValueError):
        return DEFAULT_BYTES


def main() -> int:
    dry_run = "--dry-run" in sys.argv
    load_env(ENV_FILE)
    conn = pymysql.connect(
        host=os.environ["RDS_HOST"],
        port=int(os.environ.get("RDS_PORT", "3306")),
        user=os.environ["RDS_USER"],
        password=os.environ["RDS_PASSWORD"],
        database=os.environ["RDS_DB"],
        charset="utf8mb4",
        autocommit=False,
    )
    cards_updated = 0
    cards_skipped = 0
    lic_updated = 0
    lic_skipped = 0
    bound_user_quota: dict[str, int] = {}
    card_quota_by_key: dict[str, int] = {}
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT card_key, payload_json FROM license_cards")
            card_rows = cur.fetchall()
            for card_key, payload_json in card_rows:
                card = json.loads(payload_json)
                ck = str(card_key)
                if not quota_missing(card):
                    card_quota_by_key[ck] = int(card["cloud_quota_bytes"])
                    cards_skipped += 1
                else:
                    card["cloud_quota_bytes"] = DEFAULT_BYTES
                    card_quota_by_key[ck] = DEFAULT_BYTES
                    cards_updated += 1
                    if not dry_run:
                        cur.execute(
                            """
                            UPDATE license_cards
                            SET payload_json = %s, status = %s, bind_user_id = %s, bind_email = %s
                            WHERE card_key = %s
                            """,
                            (
                                json.dumps(card, ensure_ascii=False),
                                str(card.get("status") or "unused"),
                                str(card.get("bind_user_id") or "") or None,
                                str(card.get("bind_email") or "") or None,
                                ck,
                            ),
                        )
                if str(card.get("status") or "").lower() == "bound":
                    uid = str(card.get("bind_user_id") or "").strip()
                    if uid:
                        bound_user_quota[uid] = max(bound_user_quota.get(uid, 0), card_quota(card))

            cur.execute("SELECT user_id, payload_json FROM app_licenses")
            for user_id, payload_json in cur.fetchall():
                lic = json.loads(payload_json)
                uid = str(user_id)
                src = str(lic.get("source") or "").strip().lower()
                ref = str(lic.get("source_ref") or "").strip()
                cq = bound_user_quota.get(uid)
                if cq is None and ref in card_quota_by_key:
                    cq = card_quota_by_key[ref]
                if cq is None and src == "card_key":
                    cq = card_quota_by_key.get(ref, DEFAULT_BYTES)
                if cq is None:
                    lic_skipped += 1
                    continue
                changed = False
                if quota_missing(lic):
                    lic["cloud_quota_bytes"] = int(cq)
                    changed = True
                if src != "card_key" and uid in bound_user_quota:
                    lic["source"] = "card_key"
                    if not ref or ref == "first_register":
                        for ck, card in ((r[0], json.loads(r[1])) for r in card_rows):
                            if str(card.get("bind_user_id") or "") == uid and str(card.get("status") or "").lower() == "bound":
                                lic["source_ref"] = str(ck)
                                break
                    changed = True
                if not changed:
                    lic_skipped += 1
                    continue
                lic_updated += 1
                if not dry_run:
                    cur.execute(
                        "UPDATE app_licenses SET payload_json = %s WHERE user_id = %s",
                        (json.dumps(lic, ensure_ascii=False), uid),
                    )

        if dry_run:
            conn.rollback()
            print("DRY_RUN")
        else:
            conn.commit()
            print("COMMITTED")
        print(
            "cards_updated",
            cards_updated,
            "cards_already_ok",
            cards_skipped,
            "licenses_updated",
            lic_updated,
            "licenses_skipped",
            lic_skipped,
            "bound_users",
            len(bound_user_quota),
            "default_gb",
            20,
        )
    except Exception as e:
        conn.rollback()
        print("FAIL", type(e).__name__, e)
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
