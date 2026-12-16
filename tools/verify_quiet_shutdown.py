"""关闭流程「静默后台退出」的验收（离屏 + 源码结构检查）。

用户反馈：关闭软件时弹出「正在关闭」窗口并不友好，希望直接后台退出。
这里检查两点：

1. 源码里关闭流程不再创建/显示任何窗口（不 import SplashWindow、不 show）；
2. 运行时真的没有可见窗口，且收尾步骤确实执行完毕。

用法：``python tools/verify_quiet_shutdown.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import re
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

CHECKS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond), detail))
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not cond else ""))


def _shutdown_src() -> str:
    src = open(os.path.join(ROOT, "app", "main.py"), encoding="utf-8").read()
    m = re.search(r"def _run_shutdown_async.*?(?=\n    def )", src, re.S)
    return m.group(0) if m else ""


def test_source() -> None:
    body = _shutdown_src()
    check("找到关闭流程函数", bool(body))
    code = "\n".join(ln for ln in body.splitlines() if not ln.strip().startswith("#"))
    check("关闭流程不再创建启动窗", "SplashWindow(" not in code, code[:300])
    check("关闭流程不显示任何窗口", not re.search(r"\bcloser\.(show|raise_)\(", code), code[:300])
    check("关闭流程仍保留兜底退出", "_force_exit" in code and "os._exit(0)" in code)
    check("兜底仍在 quit 之后挂定时器", "singleShot(1500, _force_exit)" in code)
    check("看门狗仍然存在", "singleShot(4000, _watchdog)" in code)


def test_runtime() -> None:
    from PySide6 import QtWidgets

    import main as app_main

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    win = app_main.MainWindow()
    win.resize(1100, 760)
    win.show()
    qapp.processEvents()

    ran = []
    real_steps = win._shutdown_steps
    win._shutdown_steps = lambda: [
        ("步骤一", "step one", lambda: ran.append("one")),
        ("步骤二", "step two", lambda: ran.append("two")),
    ]  # type: ignore[method-assign]
    real_hide = win.hide
    hidden = []
    win.hide = lambda: (hidden.append(True), real_hide())[1]  # type: ignore[method-assign]
    try:
        # 没有 _uavrc_exec_running 时走同步分支：验证步骤执行且没有新窗口。
        before = {id(w) for w in QtWidgets.QApplication.topLevelWidgets()}
        ev = type("Ev", (), {"accept": lambda self: None, "ignore": lambda self: None})()
        win._closing_done = False
        win._run_shutdown_async(ev)
        qapp.processEvents()
        after = {id(w) for w in QtWidgets.QApplication.topLevelWidgets()}
        check("收尾步骤全部执行", ran == ["one", "two"], str(ran))
        check("收尾完成后标记已完成", win._closing_done is True)
        new_widgets = [
            w for w in QtWidgets.QApplication.topLevelWidgets() if id(w) not in before and w.isVisible()
        ]
        check("关闭时没有新的可见窗口", not new_widgets, str([type(w).__name__ for w in new_widgets]))
        check("关闭流程不保存关闭窗", getattr(win, "_closing_window", None) is None)
    finally:
        win._shutdown_steps = real_steps  # type: ignore[method-assign]
        win.hide = real_hide  # type: ignore[method-assign]
        win.close()
        qapp.processEvents()


def main() -> int:
    print("[源码结构]")
    test_source()
    print("[运行时]")
    test_runtime()
    failed = [n for n, ok, _ in CHECKS if not ok]
    print()
    if failed:
        print(f"FAILED ({len(failed)}): {failed}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
