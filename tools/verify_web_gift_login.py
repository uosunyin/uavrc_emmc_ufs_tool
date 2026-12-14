#!/usr/bin/env python3
"""联调：营销站礼包页 web 登录契约（send-code + verify-code platform=web）。

用法：
  python tools/verify_web_gift_login.py              # 本地 TestClient（memory）
  python tools/verify_web_gift_login.py --prod       # 探测生产（仅错误码，不发真邮件）

成功时输出 WEB_GIFT_LOGIN_OK。
"""
from __future__ import annotations

import argparse
import json
import os
import sys
import re
import urllib.error
import urllib.request
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend" / "api"))


def prod_probe() -> int:
    base = "https://uavrc.uosun.cn/api"
    headers = {"Content-Type": "application/json", "Origin": "https://app.uavrc.uosun.cn"}
    body = {
        "channel": "email",
        "target": "probe@example.com",
        "code": "000000",
        "platform": "web",
        "agreement_version": "2026-08-10",
        "device_fingerprint": "",
    }
    req = urllib.request.Request(
        base + "/auth/verify-code",
        data=json.dumps(body).encode(),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=20) as r:
            print("unexpected OK", r.read()[:200])
            return 1
    except urllib.error.HTTPError as e:
        payload = e.read().decode()
        print("prod verify-code", e.code, payload[:300])
        if e.code == 422:
            print("FAIL: still 422 — API or payload mismatch")
            return 1
        if e.code == 401 and "AUTH_001" in payload:
            print("WEB_GIFT_LOGIN_OK (prod accepts web payload; code check reached)")
            return 0
        print("FAIL: unexpected status")
        return 1


def local_flow() -> int:
    os.environ.setdefault("UAVRC_DATA_STORE", "memory")
    os.environ.setdefault("OTP_FIXED_CODE", "123456")
    from fastapi.testclient import TestClient  # noqa: E402

    from app import main  # noqa: E402

    email = "web_gift_login@example.com"
    code = "123456"
    c = TestClient(main.app)
    r = c.post("/auth/send-code", json={"channel": "email", "target": email})
    if r.status_code != 200 or not r.json().get("ok"):
        print("FAIL send-code", r.status_code, r.text[:300])
        return 1
    r = c.post(
        "/auth/verify-code",
        json={
            "channel": "email",
            "target": email,
            "code": code,
            "platform": "web",
            "agreement_version": "2026-08-10",
            "device_fingerprint": "",
        },
    )
    if r.status_code != 200:
        print("FAIL verify-code", r.status_code, r.text[:400])
        return 1
    data = r.json().get("data") or {}
    if not data.get("access_token") or not data.get("refresh_token"):
        print("FAIL: missing tokens", r.json())
        return 1
    if data.get("register_gift_skipped") != "web_session":
        print("WARN: expected register_gift_skipped=web_session", data)
    token = data["access_token"]
    r = c.get("/store/gift-entitlements", headers={"Authorization": f"Bearer {token}"})
    if r.status_code != 200 or not r.json().get("ok"):
        print("FAIL gift-entitlements", r.status_code, r.text[:300])
        return 1
    print("WEB_GIFT_LOGIN_OK")
    return 0


def main() -> int:
    p = argparse.ArgumentParser()
    p.add_argument("--prod", action="store_true", help="probe production verify-code only")
    args = p.parse_args()
    if args.prod:
        return prod_probe()
    return local_flow()


if __name__ == "__main__":
    raise SystemExit(main())
