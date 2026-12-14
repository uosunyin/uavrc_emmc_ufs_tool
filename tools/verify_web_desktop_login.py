#!/usr/bin/env python3
"""联调：网页授权登录（desktop-auth ticket 链路）。

覆盖：
  - 营销站 web 登录拿 access_token
  - POST /auth/web/desktop-callback 发一次性 ticket（device_fingerprint 仅审计，可为空）
  - redirect_uri 能被桌面端 parse_desktop_auth_ticket 解析回来
  - POST /auth/web/exchange 用 ticket 换 access/refresh，并绑定本机指纹
  - 重复使用 → AUTH_WEB_002；过期 → AUTH_WEB_001；缺指纹 → AUTH_WEB_003
  - 超过 DESKTOP_TICKET_RATE_LIMIT → 429

用法：
  python tools/verify_web_desktop_login.py

成功时输出 WEB_DESKTOP_LOGIN_OK。
"""
from __future__ import annotations

import os
import sys
from datetime import timedelta
from pathlib import Path

REPO = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(REPO / "backend" / "api"))
# 桌面端解析函数来自 app/main.py
sys.path.insert(0, str(REPO / "app"))

DESKTOP_FP = "fp_VERIFYHOST"
AGREEMENT = "2026-08-10"


def _fail(*args: object) -> int:
    print("FAIL", *args)
    return 1


def _static_checks() -> int:
    """源码级断言：网页端 autoReturn 与桌面端 hint 修复（不依赖 Qt / 网络）。"""
    spa = REPO / "appspa" / "src"
    act = (spa / "components" / "DesktopActions.tsx").read_text(encoding="utf-8")
    gift = (spa / "pages" / "GiftPage.tsx").read_text(encoding="utf-8")
    desktop = (REPO / "app" / "main.py").read_text(encoding="utf-8")

    checks = [
        ("DesktopActions 接受 autoReturn", "autoReturn?: boolean" in act),
        ("autoReturn 只尝试一次", "tried.current" in act),
        ("跳转后延时要求手动点击", "setTimeout(() => setNeedsClick(true), 2500)" in act),
        ("手动按钮高亮", "needsClick" in act and "ring-2 ring-blue-400/40" in act),
        ("AUTH_006 提示后端不一致", 'code === "AUTH_006"' in act and "desktopLoginBackendMismatch" in act),
        ("礼包页传入 autoReturn", "autoReturn={webLoginEntry}" in gift),
        ("_set_action_hint 挂到实例", "self._set_action_hint = _set_action_hint" in desktop),
        ("对话框关闭清除 hint", 'dlg.finished.connect(lambda _r: setattr(self, "_set_action_hint", None))' in desktop),
        ("_set_hint_if_any 判空而非 hasattr", "hint = getattr(self, \"_set_action_hint\", None)" in desktop),
    ]
    bad = [name for name, ok in checks if not ok]
    for name, ok in checks:
        print(("ok   " if ok else "FAIL ") + name)
    if bad:
        return _fail("static checks", bad)
    return 0


def main() -> int:
    rc = _static_checks()
    if rc:
        return rc
    os.environ.setdefault("UAVRC_DATA_STORE", "memory")
    os.environ.setdefault("OTP_FIXED_CODE", "123456")
    from fastapi.testclient import TestClient  # noqa: E402

    from app import main as api  # noqa: E402

    from main import parse_desktop_auth_ticket  # noqa: E402  桌面端解析

    c = TestClient(api.app)
    email = "web_desktop_login@example.com"
    code = os.environ["OTP_FIXED_CODE"]

    # --- 1. 营销站 web 登录 ---
    r = c.post("/auth/send-code", json={"channel": "email", "target": email})
    if r.status_code != 200 or not r.json().get("ok"):
        return _fail("send-code", r.status_code, r.text[:300])
    r = c.post(
        "/auth/verify-code",
        json={
            "channel": "email",
            "target": email,
            "code": code,
            "platform": "web",
            "agreement_version": AGREEMENT,
            "device_fingerprint": "",
        },
    )
    if r.status_code != 200:
        return _fail("verify-code", r.status_code, r.text[:400])
    web = r.json().get("data") or {}
    token = str(web.get("access_token") or "")
    if not token:
        return _fail("missing web access_token", r.json())
    auth = {"Authorization": f"Bearer {token}"}

    calls = {"n": 0}

    def callback(**body: object) -> dict:
        calls["n"] += 1
        res = c.post("/auth/web/desktop-callback", json=body, headers=auth)
        if res.status_code != 200:
            raise RuntimeError(f"desktop-callback {res.status_code} {res.text[:300]}")
        return res.json().get("data") or {}

    # --- 2. 发 ticket：不带指纹也应成功（浏览器不知道桌面真实指纹） ---
    data = callback()
    ticket1 = str(data.get("ticket") or "")
    redirect_uri = str(data.get("redirect_uri") or "")
    if not ticket1:
        return _fail("no ticket", data)
    if int(data.get("expire_seconds") or 0) <= 0:
        return _fail("expire_seconds missing", data)
    if parse_desktop_auth_ticket(redirect_uri) != ticket1:
        return _fail("redirect_uri not parseable by desktop", redirect_uri)

    # --- 3. 换票成功 ---
    r = c.post("/auth/web/exchange", json={"ticket": ticket1, "device_fingerprint": DESKTOP_FP, "agreement_version": AGREEMENT})
    if r.status_code != 200:
        return _fail("exchange", r.status_code, r.text[:400])
    ex = r.json().get("data") or {}
    if not ex.get("access_token") or not ex.get("refresh_token"):
        return _fail("exchange missing tokens", r.json())
    if str((ex.get("user") or {}).get("email") or "") != email:
        return _fail("exchange user mismatch", ex.get("user"))

    # --- 4. 重复使用同一 ticket ---
    r = c.post("/auth/web/exchange", json={"ticket": ticket1, "device_fingerprint": DESKTOP_FP})
    if r.status_code != 401 or (r.json().get("error") or {}).get("code") != "AUTH_WEB_002":
        return _fail("expected AUTH_WEB_002", r.status_code, r.text[:300])

    # --- 5. 过期 ticket ---
    ticket2 = str(callback().get("ticket") or "")
    rec = api._DESKTOP_TICKETS.get(ticket2)
    if rec is None:
        return _fail("ticket not stored")
    rec["expire_at"] = api._now_utc() - timedelta(seconds=1)
    api._DESKTOP_TICKETS[ticket2] = rec
    r = c.post("/auth/web/exchange", json={"ticket": ticket2, "device_fingerprint": DESKTOP_FP})
    if r.status_code != 401 or (r.json().get("error") or {}).get("code") != "AUTH_WEB_001":
        return _fail("expected AUTH_WEB_001", r.status_code, r.text[:300])

    # --- 6. 缺少设备指纹：400 且不消耗 ticket ---
    ticket3 = str(callback().get("ticket") or "")
    r = c.post("/auth/web/exchange", json={"ticket": ticket3, "device_fingerprint": ""})
    if r.status_code != 400 or (r.json().get("error") or {}).get("code") != "AUTH_WEB_003":
        return _fail("expected AUTH_WEB_003", r.status_code, r.text[:300])
    r = c.post("/auth/web/exchange", json={"ticket": ticket3, "device_fingerprint": DESKTOP_FP})
    if r.status_code != 200:
        return _fail("ticket consumed by failed attempt", r.status_code, r.text[:300])

    # --- 7. 频控：DESKTOP_TICKET_RATE_LIMIT 次之后返回 429 ---
    limit = int(api.DESKTOP_TICKET_RATE_LIMIT)
    while calls["n"] < limit:
        callback()
    r = c.post("/auth/web/desktop-callback", json={}, headers=auth)
    if r.status_code != 429:
        return _fail("expected 429 rate limit", r.status_code, r.text[:300])

    print("WEB_DESKTOP_LOGIN_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
