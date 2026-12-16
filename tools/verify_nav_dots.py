"""菜单圆点自检：好友未读圆点 + 任务完成圆点（行 / 页签）。

跑法：
    python tools/verify_nav_dots.py

覆盖：
1. 好友导航图标在 peer / system / friend 任一未读时都带圆点，清零后恢复。
2. 任务 done / failed 后行圆点可见、页签带图标。
3. 打开任务队列页签后 seen=True，行圆点与页签圆点一起熄灭。
4. 任务 failed 时行圆点的 state 属性为 failed（配色靠 QSS 选择器）。
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = r"e:\BD课件\EMMC.DESIGN"
sys.path[:0] = [ROOT, os.path.join(ROOT, "app")]

from PySide6 import QtWidgets  # noqa: E402

_ = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def _icon_image(icon):
    if icon is None or icon.isNull():
        return None
    return icon.pixmap(22, 22).toImage()


def _same_icon(a, b) -> bool:
    ia, ib = _icon_image(a), _icon_image(b)
    if ia is None or ib is None:
        return ia is None and ib is None
    return ia == ib


def main() -> int:
    import main as app_main

    win = app_main.MainWindow()
    win.show()
    QtWidgets.QApplication.processEvents()

    nav = win.nav
    plain = win._nav_icon_for_key("messages")

    # --- 1. 好友未读圆点 -------------------------------------------------
    for field in ("peer", "system", "friend"):
        win._msg_unread = {"system": 0, "peer": 0, "friend": 0}
        win._msg_unread[field] = 1
        dotted = win._nav_icon_for_key("messages")
        check(f"{field}=1 时导航带圆点", not _same_icon(dotted, plain))
    win._msg_unread = {"system": 0, "peer": 0, "friend": 0}
    win._msg_fresh = {}
    check("未读清零后恢复原图标", _same_icon(win._nav_icon_for_key("messages"), plain))

    # --- 1b. 服务端对账归零后，刚到的消息仍要亮圆点 ------------------------
    # 真机路径：SSE 先 +1，随后 /messages/unread 因为会话已被自动已读返回 0。
    win._msg_unread = {"system": 0, "peer": 0, "friend": 0}
    win._msg_fresh = {}
    win._on_sse_event({"event": "message", "data": {"from_user": "u_friend", "to_user": win._auth_user_id or "u_me"}})
    check("SSE 消息后导航带圆点", not _same_icon(win._nav_icon_for_key("messages"), plain))
    win._msg_unread = {"system": 0, "peer": 0, "friend": 0}  # 对账返回 0
    check("对账归零后仍保留新消息圆点", not _same_icon(win._nav_icon_for_key("messages"), plain))
    win._on_conversation_opened("u_friend")
    check("打开会话后圆点熄灭", _same_icon(win._nav_icon_for_key("messages"), plain))
    win._msg_fresh = {}

    # --- 2. 任务完成圆点 -------------------------------------------------
    win.footer_tabs.setCurrentIndex(0)  # 停在日志页签，模拟「没看见」
    tk_ok = app_main.TaskItem(id=9001, kind="读取", target="userdata")
    tk_bad = app_main.TaskItem(id=9002, kind="写入", target="boot")
    win._task_queue = [tk_ok, tk_bad]
    tk_ok.status = "done"
    tk_bad.status = "failed"
    win._refresh_task_queue_ui()
    QtWidgets.QApplication.processEvents()

    row_ok = win._task_rows.get(9001)
    row_bad = win._task_rows.get(9002)
    dot_ok = row_ok.findChild(QtWidgets.QLabel, "taskDot") if row_ok else None
    dot_bad = row_bad.findChild(QtWidgets.QLabel, "taskDot") if row_bad else None
    check("完成任务行圆点可见", bool(dot_ok and not dot_ok.isHidden()))
    check("失败任务行圆点可见", bool(dot_bad and not dot_bad.isHidden()))
    check("失败行圆点 state=failed", bool(dot_bad and dot_bad.property("state") == "failed"))
    check("任务页签带圆点图标", not win.footer_tabs.tabIcon(1).isNull())

    # 运行中的任务不该亮
    tk_run = app_main.TaskItem(id=9003, kind="导出", target="data")
    win._task_queue.append(tk_run)
    tk_run.status = "running"
    win._refresh_task_queue_ui()
    QtWidgets.QApplication.processEvents()
    row_run = win._task_rows.get(9003)
    dot_run = row_run.findChild(QtWidgets.QLabel, "taskDot") if row_run else None
    check("运行中任务不亮圆点", bool(dot_run and dot_run.isHidden()))

    # --- 3. 打开页签即已读 -----------------------------------------------
    win.footer_tabs.setCurrentIndex(1)
    QtWidgets.QApplication.processEvents()
    check("打开页签后 seen=True", bool(tk_ok.seen and tk_bad.seen))
    check("打开页签后任务页签圆点消失", win.footer_tabs.tabIcon(1).isNull())
    check("打开页签后行圆点熄灭", bool(dot_ok and dot_ok.isHidden()))

    # --- 4. 新结果再次点亮 -----------------------------------------------
    tk_new = app_main.TaskItem(id=9004, kind="读取", target="rpmb")
    win._task_queue.append(tk_new)
    tk_new.status = "done"
    win.footer_tabs.setCurrentIndex(0)
    win._refresh_task_queue_ui()
    QtWidgets.QApplication.processEvents()
    check("新完成任务再次点亮页签", not win.footer_tabs.tabIcon(1).isNull())

    win.close()

    failed = [r for r in RESULTS if not r[1]]
    for name, ok, detail in RESULTS:
        print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    print()
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
