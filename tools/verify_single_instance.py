"""单实例唤醒与接管的验收（打不开软件这类问题最容易复发）。

覆盖本轮修复的四个点：

1. 无参启动必须发唤醒哨兵 ``uavrc://show``，不能发空串；
2. 接收端按行分发，哨兵 / ping 与深链走同一入口；
3. ``dispatch_deep_link`` 对哨兵用 ``showNormal()``（最小化也能还原）；
4. ``listen()`` 只有在 ping 有回执时才让位，否则接管僵死实例；
5. 关闭流程在 ``quit()`` 之后有无条件兜底退出。

用法：``python tools/verify_single_instance.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import re
import subprocess
import sys
import tempfile
import time

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

CHECKS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond)))
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not cond else ""))


# ---------------------------------------------------------------- 子进程角色
def _serve(out_path: str) -> int:
    """活的常驻实例：监听并把收到的每一行写进文件。"""
    from PySide6 import QtCore, QtWidgets

    import main as app_main

    app = QtWidgets.QApplication([])
    fh = open(out_path, "w", encoding="utf-8", buffering=1)

    def on_payload(payload: str) -> None:
        fh.write(payload + "\n")

    srv = app_main._SingleInstanceServer(on_payload)
    fh.write(f"#listen={srv.listen()}\n")
    QtCore.QTimer.singleShot(12000, app.quit)
    app.exec()
    fh.close()
    return 0


def _zombie() -> int:
    """僵死实例：占着套接字但没有事件循环，永远不回 pong。"""
    from PySide6 import QtCore, QtNetwork

    app = QtCore.QCoreApplication([])
    server = QtNetwork.QLocalServer()
    ok = server.listen("UAVRC_EMMC_UFS_Tool_single_instance")
    print(f"#zombie_listen={ok}", flush=True)
    time.sleep(20)
    return 0


def _spawn(args: list[str]) -> subprocess.Popen:
    return subprocess.Popen(
        [sys.executable, os.path.abspath(__file__), *args],
        cwd=ROOT,
        stdout=subprocess.PIPE,
        stderr=subprocess.STDOUT,
        text=True,
        env={**os.environ, "QT_QPA_PLATFORM": "offscreen"},
    )


# ---------------------------------------------------------------- 主流程
def _static_checks() -> None:
    src = open(os.path.join(ROOT, "app", "main.py"), encoding="utf-8").read()

    check("声明唤醒哨兵常量", 'SHOW_SENTINEL = "uavrc://show"' in src)
    check("声明 ping / pong 协议", "PING_SENTINEL" in src and "PONG_PREFIX" in src)

    # 空 payload 必须退化成哨兵，否则第二次点图标静默退出。
    m = re.search(r"def _forward_to_running_instance.*?(?=\ndef |\nclass )", src, re.S)
    body = m.group(0) if m else ""
    check("转发函数存在", bool(body))
    check("空 payload 退化为唤醒哨兵", "or SHOW_SENTINEL" in body, body[:200])
    check("转发以换行结尾（行协议）", "IPC_MSG_SEP" in body)

    # 接收端不能只认 ticket / 邮箱。
    m = re.search(r"def _dispatch_line.*?(?=\n    def )", src, re.S)
    disp = m.group(0) if m else ""
    check("行分发函数存在", bool(disp))
    check("行分发处理 ping", "PING_SENTINEL" in disp)
    check("行分发不再要求 ticket/邮箱", "parse_desktop_auth_ticket" not in disp)

    # 哨兵必须真的把窗口带到前台，且能从未最小化状态还原。
    m = re.search(r"def dispatch_deep_link.*?(?=\n    app\.installEventFilter)", src, re.S)
    ddl = m.group(0) if m else ""
    check("深链分发用 showNormal 唤醒", "win.showNormal()" in ddl, ddl[:300])
    check("哨兵在分发后直接返回", "if raw == SHOW_SENTINEL:" in ddl)

    # 接管僵死实例。
    m = re.search(r"    def listen\(self\).*?(?=\n    def )", src, re.S)
    lis = m.group(0) if m else ""
    check("listen 用 ping 判断存活", "_primary_responds(" in lis, lis[:300])
    check("listen 仍会 removeServer 接管", "removeServer(SINGLE_INSTANCE_KEY)" in lis)

    # 关闭兜底。
    m = re.search(r"def _run_shutdown_async.*?(?=\n    def )", src, re.S)
    close = m.group(0) if m else ""
    check("关闭流程有兜底退出", "_force_exit" in close and "os._exit(0)" in close)
    check("兜底在 quit 之后挂定时器", "singleShot(1500, _force_exit)" in close)


def _runtime_checks(tmp: str) -> None:
    from PySide6 import QtCore

    import main as app_main

    out_path = os.path.join(tmp, "recv.txt")
    proc = _spawn(["--serve", out_path])
    try:
        deadline = time.time() + 15
        while time.time() < deadline:
            if os.path.exists(out_path) and "#listen=" in open(out_path, encoding="utf-8").read():
                break
            time.sleep(0.2)
        time.sleep(0.5)

        check("常驻实例在监听", "#listen=True" in open(out_path, encoding="utf-8").read())

        check("ping 有回执", app_main._primary_responds(800) is True)
        check("无参转发成功", app_main._forward_to_running_instance("") is True)
        ticket = "uavrc://desktop-auth?ticket=abcdefgh12345678"
        check("深链转发成功", app_main._forward_to_running_instance(ticket) is True)
        time.sleep(0.6)
        lines = [x for x in open(out_path, encoding="utf-8").read().splitlines() if not x.startswith("#")]
        check("常驻实例收到唤醒哨兵", app_main.SHOW_SENTINEL in lines, str(lines))
        check("常驻实例收到深链", ticket in lines, str(lines))
        check("ping 本身不当作深链分发", app_main.PING_SENTINEL not in lines, str(lines))
    finally:
        proc.kill()
        proc.wait(timeout=10)


def _takeover_checks() -> None:
    from PySide6 import QtWidgets

    import main as app_main

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    zombie = _spawn(["--zombie"])
    try:
        time.sleep(2.5)
        check("僵死实例不回应 ping", app_main._primary_responds(500) is False)
        srv = app_main._SingleInstanceServer(lambda _p: None)
        check("僵死实例被接管（listen 成功）", srv.listen() is True)
        app.processEvents()
        if srv.server is not None:
            srv.server.close()
    finally:
        zombie.kill()
        zombie.wait(timeout=10)


def main() -> int:
    if len(sys.argv) > 1 and sys.argv[1] == "--serve":
        return _serve(sys.argv[2])
    if len(sys.argv) > 1 and sys.argv[1] == "--zombie":
        return _zombie()

    with tempfile.TemporaryDirectory() as tmp:
        print("[1] 源码断言")
        _static_checks()
        print("[2] 唤醒哨兵与深链转发（真实套接字）")
        _runtime_checks(tmp)
        print("[3] 僵死实例接管")
        _takeover_checks()

    failed = [n for n, ok in CHECKS if not ok]
    print()
    if failed:
        print(f"FAILED ({len(failed)}): {failed}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
