"""SSE 客户端鉴权失效行为的离线验收（不需要后端服务）。

覆盖：

1. ``/events/stream`` 返回 401 时发 ``auth_expired`` 并**停止重试**（修前是无限退避重试）；
2. 401 之后 ``is_running()`` 为假，下一次 ``start()`` 能重新建线程（不会被旧 worker 卡死）；
3. 非 401（500）仍然按退避重连，不会被当成鉴权问题。

用法：``python tools/verify_sse_auth.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import sys
import threading
import time
from http.server import BaseHTTPRequestHandler, HTTPServer

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for p in (ROOT, os.path.join(ROOT, "app")):
    if p not in sys.path:
        sys.path.insert(0, p)

RESULTS: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail and not ok else ""))


class _Handler(BaseHTTPRequestHandler):
    status = 401
    hits = 0

    def do_GET(self) -> None:  # noqa: N802
        type(self).hits += 1
        self.send_response(type(self).status)
        self.send_header("Content-Type", "application/json")
        self.end_headers()
        self.wfile.write(b'{"ok":false,"error":{"code":"AUTH_006","message":"token expired"}}')

    def log_message(self, *args) -> None:  # 静音
        return


def _serve(status: int) -> tuple[HTTPServer, str]:
    _Handler.status = status
    _Handler.hits = 0
    srv = HTTPServer(("127.0.0.1", 0), _Handler)
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    return srv, f"http://127.0.0.1:{srv.server_address[1]}"


def _wait(qapp, cond, timeout: float) -> bool:
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        qapp.processEvents()
        if cond():
            return True
        time.sleep(0.02)
    qapp.processEvents()
    return cond()


def main() -> int:
    from PySide6 import QtWidgets

    from ui.sse_client import SSEClient

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

    print("[1] 401 → auth_expired 并停止重试")
    srv, base = _serve(401)
    client = SSEClient(base_url=base, get_token=lambda: "expired-token")
    states: list = []
    client.state_changed.connect(states.append)
    client.start()
    got = _wait(qapp, lambda: "auth_expired" in states, 10)
    check("收到 auth_expired", got, str(states))
    hits_at_expiry = _Handler.hits
    # 再多等 3 秒：修前会每轮重试一次，计数会继续涨
    _wait(qapp, lambda: False, 3)
    check("401 后不再重试", _Handler.hits == hits_at_expiry, f"{hits_at_expiry} → {_Handler.hits}")
    check("请求次数很少（没有空转）", _Handler.hits <= 2, str(_Handler.hits))
    check("is_running() 为假", client.is_running() is False)

    print("[2] auth_expired 之后可以重新启动")
    _Handler.status = 200
    _Handler.hits = 0
    states.clear()
    client.start()
    # 200 的响应没有事件流，读超时会循环；只要没立刻再报 auth_expired 就说明线程真的重建了
    _wait(qapp, lambda: _Handler.hits >= 1, 8)
    check("重新 start 后发出了新请求", _Handler.hits >= 1, str(_Handler.hits))
    check("没有立刻再次 auth_expired", "auth_expired" not in states, str(states))
    client.stop()
    srv.shutdown()

    print("[3] 500 → 退避重连，不当成鉴权失效")
    srv2, base2 = _serve(500)
    client2 = SSEClient(base_url=base2, get_token=lambda: "token")
    states2: list = []
    client2.state_changed.connect(states2.append)
    client2.start()
    _wait(qapp, lambda: _Handler.hits >= 2, 10)
    check("500 仍会重试", _Handler.hits >= 2, str(_Handler.hits))
    check("500 不报 auth_expired", "auth_expired" not in states2, str(states2))
    check("500 报 reconnecting", "reconnecting" in states2, str(states2))
    client2.stop()
    srv2.shutdown()

    print()
    failed = [r for r in RESULTS if not r[1]]
    if failed:
        print(f"FAILED ({len(failed)}):")
        for name, _ok, detail in failed:
            print(f"  - {name}" + (f" — {detail}" if detail else ""))
        return 1
    print(f"ALL PASSED ({len(RESULTS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
