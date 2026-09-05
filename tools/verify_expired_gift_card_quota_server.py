#!/usr/bin/env python3
"""Simulate expired register_gift + bound card quota (post-fix logic)."""
from __future__ import annotations

import sys
from datetime import datetime, timedelta, timezone
from pathlib import Path

API_ROOT = Path("/opt/emmc-ufs-tool/api")
sys.path.insert(0, str(API_ROOT))

from app import user_cloud  # noqa: E402
from app.user_object_storage import DEFAULT_CARD_QUOTA_BYTES  # noqa: E402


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


def quota_like_api(lic: dict, bound_card: dict | None) -> dict:
    card_q = None
    if lic.get("cloud_quota_bytes") is not None:
        card_q = int(lic["cloud_quota_bytes"])
    elif bound_card:
        card_q = int(bound_card.get("cloud_quota_bytes") or DEFAULT_CARD_QUOTA_BYTES)
    lic_active = bool(lic) and lic_status(lic) == "active"
    card_active = bool(bound_card) and str(bound_card.get("status") or "").lower() == "bound"
    active = lic_active or (card_active and card_q and card_q > 0)
    src = str(lic.get("source") or "") or None
    if card_q and card_q > 0 and src != "card_key" and card_active:
        src = "card_key"
    return user_cloud.resolve_quota_limit(
        membership_plan=str(lic.get("membership_plan") or "none"),
        license_source=src,
        license_active=active,
        card_quota_bytes=card_q,
        user_id="test",
    )


def main() -> int:
    expired_gift = {
        "source": "register_gift",
        "membership_plan": "weekly",
        "expire_at": (datetime.now(timezone.utc) - timedelta(days=1)).isoformat(),
        "status": "active",
    }
    bound = {"status": "bound", "cloud_quota_bytes": DEFAULT_CARD_QUOTA_BYTES}
    r = quota_like_api(expired_gift, bound)
    print("expired_gift_with_bound_card", r)
    assert int(r["limit_bytes"]) == DEFAULT_CARD_QUOTA_BYTES, r
    print("OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
