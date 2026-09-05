#!/usr/bin/env python3
"""Diagnose card-key user cloud quota on production RDS."""
from __future__ import annotations

import json
import os
from pathlib import Path

import pymysql

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
DEFAULT_BYTES = 20 * (1024**3)
CARD_SOURCES = {"card_key", "card_file", "offline_key", "online_code", "import", "generate"}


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
    return "check_expire"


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
    cards_by_key: dict[str, dict] = {}
    with conn.cursor() as cur:
        cur.execute("SELECT card_key, payload_json FROM license_cards")
        for ck, pj in cur.fetchall():
            cards_by_key[str(ck)] = json.loads(pj)

        cur.execute("SELECT user_id, payload_json FROM app_licenses")
        rows = cur.fetchall()

    print("license_cards", len(cards_by_key))
    bound = sum(1 for c in cards_by_key.values() if str(c.get("status")) == "bound")
    with_quota = sum(1 for c in cards_by_key.values() if c.get("cloud_quota_bytes"))
    print("cards_bound", bound, "cards_with_quota_field", with_quota)

    by_source: dict[str, int] = {}
    card_like = 0
    missing_quota = 0
    zero_quota_resolved = 0
    samples: list[str] = []

    for user_id, pj in rows:
        lic = json.loads(pj)
        src = str(lic.get("source") or "").strip().lower() or "(empty)"
        by_source[src] = by_source.get(src, 0) + 1
        is_card = src in CARD_SOURCES or src == "card_key" or bool(lic.get("source_ref"))
        ref = str(lic.get("source_ref") or "").strip()
        if ref in cards_by_key:
            is_card = True
        if not is_card:
            continue
        card_like += 1
        cq = lic.get("cloud_quota_bytes")
        if cq is None or int(cq or 0) <= 0:
            missing_quota += 1
            if len(samples) < 5:
                samples.append(
                    f"uid={user_id} src={src} ref={ref[:12]} cq={cq} status={lic.get('status')} exp={lic.get('expire_at')}"
                )
        # simulate resolve
        active = bool(lic) and str(lic.get("status")) != "revoked"
        if active and lic.get("expire_at"):
            active = lic_status(lic) == "active" or lic_status(lic) == "check_expire"
        card_q = int(cq) if cq else 0
        if not card_q and ref in cards_by_key:
            card_q = int(cards_by_key[ref].get("cloud_quota_bytes") or DEFAULT_BYTES)
        if not card_q and src == "card_key":
            card_q = DEFAULT_BYTES
        if active and card_q <= 0 and src not in ("card_key",):
            zero_quota_resolved += 1

    print("licenses_total", len(rows))
    print("by_source", dict(sorted(by_source.items(), key=lambda x: -x[1])))
    print("card_like_licenses", card_like, "missing_cloud_quota_bytes", missing_quota)
    print("non_card_key_card_like_with_zero_after_rules", zero_quota_resolved)
    for s in samples:
        print("sample", s)
    conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
