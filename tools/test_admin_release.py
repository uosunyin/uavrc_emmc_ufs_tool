#!/usr/bin/env python3
"""本地自检：管理页 HTML、/health、/config/client、商店白名单是否正常。

用法（先在本机启动 API，默认 http://127.0.0.1:8765）：
  python -m uvicorn app.main:app --host 127.0.0.1 --port 8765
  # 另一终端：
  python tools/test_admin_release.py
  python tools/test_admin_release.py http://127.0.0.1:8765

云端验收（可选校验 data_store，例如 RDS 已启用）：
  python tools/test_admin_release.py https://uavrc.uosun.cn/api rds_mysql
  python tools/test_admin_release.py https://uavrc.uosun.cn/api local_mysql
"""

from __future__ import annotations

import json
import sys
import urllib.error
import urllib.request


def get(url: str) -> tuple[int, dict | str]:
    req = urllib.request.Request(url, headers={"X-Request-Id": "test_admin_release"})
    try:
        with urllib.request.urlopen(req, timeout=10) as r:
            body = r.read().decode("utf-8", "ignore")
            ct = (r.headers.get("Content-Type") or "").lower()
            if "json" in ct:
                return r.status, json.loads(body) if body else {}
            return r.status, body
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            return e.code, json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return e.code, raw


def main() -> None:
    base = (sys.argv[1] if len(sys.argv) > 1 else "http://127.0.0.1:8765").rstrip("/")
    expect_store: str | None = None
    if len(sys.argv) > 2 and sys.argv[2] in ("rds_mysql", "local_mysql", "memory"):
        expect_store = sys.argv[2]
    markers = [
        "服务状态与客户端策略",
        "btnRefreshPublic",
        "已绑定设备",
        "GET /config/client",
        "导航白名单",
        "btnLoadAllowlist",
        "allowlist",
    ]
    failed = False

    url_ui = base + "/admin/ui"
    req_ui = urllib.request.Request(url_ui, headers={"X-Request-Id": "test_admin_release"})
    try:
        with urllib.request.urlopen(req_ui, timeout=10) as r:
            code = r.status
            body = r.read().decode("utf-8", "ignore")
            cc = (r.headers.get("Cache-Control") or "").lower()
    except urllib.error.HTTPError as e:
        code = e.code
        body = e.read().decode("utf-8", "ignore") if e.fp else ""
        cc = ""
    if code != 200 or not isinstance(body, str):
        print(f"FAIL {url_ui} -> HTTP {code}")
        failed = True
    else:
        missing = [m for m in markers if m not in body]
        if missing:
            print(f"FAIL admin HTML 缺少片段: {missing}")
            failed = True
        else:
            print(f"OK   {url_ui} 含新版管理页标记 ({len(markers)} 项)")
        if "no-store" in cc or "must-revalidate" in cc:
            print(f"OK   Cache-Control: {cc[:100]}")
        else:
            print(f"WARN 管理页未设置强禁用缓存: Cache-Control={cc!r}")

    for path in ("/health", "/config/client"):
        url = base + path
        code, data = get(url)
        if code != 200:
            print(f"FAIL {url} HTTP {code} {data!r:.200}")
            failed = True
            continue
        if not isinstance(data, dict) or not data.get("ok", True):
            print(f"FAIL {url} body {str(data)[:200]}")
            failed = True
            continue
        d = data.get("data") or {}
        if path == "/health" and "api_version" not in d:
            print(f"FAIL /health 缺少 api_version: {d}")
            failed = True
        elif path == "/health":
            print(f"OK   /health api_version={d.get('api_version')!r}")
            ds = d.get("data_store")
            tgt = d.get("mysql_data_target")
            print(f"OK   /health data_store={ds!r} mysql_data_target={tgt!r}")
            if expect_store is not None and ds != expect_store:
                print(f"FAIL 期望 data_store={expect_store!r}，实际 {ds!r}")
                failed = True
        if path == "/config/client":
            need = "session_poll_interval_sec" in d and "offline_grace_sec" in d
            if not need:
                print(f"FAIL /config/client 字段不全: {d}")
                failed = True
            else:
                print(f"OK   /config/client poll={d.get('session_poll_interval_sec')} grace={d.get('offline_grace_sec')}")

    for path in ("/store/manifest", "/store/allowlist"):
        url = base + path
        code, data = get(url)
        if code != 200:
            print(f"FAIL {url} HTTP {code} {str(data)[:200]}")
            failed = True
            continue
        if not isinstance(data, dict) or not data.get("ok", True):
            print(f"FAIL {url} body {str(data)[:200]}")
            failed = True
            continue
        d = data.get("data") or {}
        if path == "/store/manifest":
            apps = d.get("apps")
            al = d.get("allowlist") if isinstance(d.get("allowlist"), dict) else {}
            entries = al.get("entries") if isinstance(al, dict) else None
            if not isinstance(apps, list):
                print(f"FAIL /store/manifest 缺少 apps 列表: {str(d)[:200]}")
                failed = True
            elif not isinstance(entries, list):
                print(f"FAIL /store/manifest 缺少 allowlist.entries: {str(d)[:200]}")
                failed = True
            else:
                print(f"OK   /store/manifest apps={len(apps)} allowlist.entries={len(entries)}")
        else:
            entries = d.get("entries")
            if not isinstance(entries, list):
                print(f"FAIL /store/allowlist 缺少 entries: {str(d)[:200]}")
                failed = True
            else:
                print(f"OK   /store/allowlist entries={len(entries)}")

    if failed:
        raise SystemExit(1)
    print("全部检查通过。")


if __name__ == "__main__":
    main()
