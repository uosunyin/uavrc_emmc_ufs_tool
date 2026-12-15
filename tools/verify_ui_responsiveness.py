"""界面卡顿与实时通道的验收（拔盘后「再点一下就卡住」这类问题最容易复发）。

覆盖本轮修复的四点：

1. 实时通道 ``stopped`` 后会按指数退避自动重连（以前只有重新登录才会再启动）；
2. ``_run_in_thread`` 的收尾不再在 UI 线程 ``wait(5000)``；
3. 会话轮询 ``_poll_online_session`` 走后台线程，不再同步发 HTTP；
4. 十六进制页的设备读取在后台线程完成，并用序号丢弃过期结果。

不碰真实设备、不发真实网络请求：只做源码断言 + 一个真实的事件循环验证。

用法：``python tools/verify_ui_responsiveness.py``（退出码 0 表示全部通过）。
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
    CHECKS.append((name, bool(cond)))
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not cond else ""))


def _read(rel: str) -> str:
    with open(os.path.join(ROOT, rel), encoding="utf-8") as f:
        return f.read()


def _static_checks() -> None:
    src = _read(os.path.join("app", "main.py"))

    # --- 1. SSE 自动重连 ---
    m = re.search(r"def _on_sse_state.*?(?=\n    def )", src, re.S)
    body = m.group(0) if m else ""
    check("_on_sse_state 存在", bool(body))
    check("stopped 后安排重连", "_schedule_sse_restart()" in body)
    check("connected 时清零退避", "_sse_restart_attempt = 0" in body)
    check("reconnecting 不再空过", 'elif state == "reconnecting":\n            self._set_sse_indicator(False)' in body)

    m = re.search(r"def _schedule_sse_restart.*?(?=\n    def )", src, re.S)
    sched = m.group(0) if m else ""
    check("退避有上限 30s", "min(30000" in sched)
    check("关闭中不重连", "_shutting_down" in sched)
    check("未登录不重连", "not self._auth_access_token" in sched)
    check("令牌刷新互斥", "_sse_auth_recovering" in sched)
    check("重连定时器已初始化", "_sse_restart_timer = QtCore.QTimer(self)" in src)

    # --- 2. 非阻塞收尾 ---
    m = re.search(r"def _run_in_thread.*?(?=\n    @QtCore\.Slot)", src, re.S)
    rit = m.group(0) if m else ""
    check("_run_in_thread 存在", bool(rit))
    # 只看代码，不看注释：注释里解释了「以前是 wait(5000)」。
    rit_code = "\n".join(ln for ln in rit.splitlines() if not ln.strip().startswith("#"))
    check("收尾不再 wait(5000)", "wait(5000)" not in rit_code)
    check("快速路径仍同步收尾", "th.wait(50)" in rit)
    check("慢线程进入待回收表", "_PENDING_BG_RELEASE.append(job)" in rit)
    check("待回收表已声明", "_PENDING_BG_RELEASE: List[Dict[str, Any]] = []" in src)
    m = re.search(r"def _release_pending_bg_jobs.*?(?=\n    def )", src, re.S)
    rel = m.group(0) or ""
    check("回收函数存在", "def _release_pending_bg_jobs" in src)
    check("只回收已退出的线程", "th.isRunning()" in rel)
    check("未清空时继续排下一轮", "QtCore.QTimer.singleShot(200" in rel)

    # --- 3. 会话轮询 ---
    m = re.search(r"def _poll_online_session.*?(?=\n    def )", src, re.S)
    poll = m.group(0) if m else ""
    check("会话轮询走后台线程", "_run_in_thread(_work, _done)" in poll)
    check("会话轮询不再同步发请求", "_api_request(" in poll and "self._api_request(\"GET\", \"/licenses/current\", None, self._auth_access_token" not in poll)
    check("会话轮询防重入", "_session_poll_busy" in poll)

    # --- 4. 十六进制异步读取 ---
    m = re.search(r"    def reload_sector.*?(?=\n    def _fit_grid_to_viewport)", src, re.S)
    rs = m.group(0) if m else ""
    check("reload_sector 支持回调", "def reload_sector(self, on_done=None)" in rs)
    check("设备读放后台线程", "_host._run_in_thread(_work, _done)" in rs)
    check("读取序号防过期结果", "seq != self._reload_seq" in rs)
    check("文件模式仍同步", "本地文件是普通读" in rs)
    m = re.search(r"    def on_write_sector.*?(?=\n    def _write_file_range)", src, re.S)
    ws = m.group(0) if m else ""
    check("写回校验用回调而非同步读", "self.reload_sector(on_done=_verify)" in ws)
    check("写回校验不再同步比较", "if self._sector_data == new_data:" not in ws)


def _runtime_checks() -> None:
    """真实事件循环：卡住的后台线程不能阻塞 UI 线程收尾。"""
    from PySide6 import QtCore, QtWidgets

    import main as app_main

    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    win = QtWidgets.QMainWindow()
    win._release_pending_bg_jobs = lambda: app_main.MainWindow._release_pending_bg_jobs(win)

    done = {"called": False}
    ticks = {"n": 0}

    def slow_fn():
        # 模拟卡在设备读上的线程：足够长，确保收尾时线程还在跑。
        QtCore.QThread.msleep(900)
        return "ok"

    def on_done(_res, _err, _th):
        done["called"] = True

    timer = QtCore.QTimer()
    timer.timeout.connect(lambda: ticks.__setitem__("n", ticks["n"] + 1))
    timer.start(20)

    started = QtCore.QElapsedTimer()
    started.start()
    app_main.MainWindow._run_in_thread(win, slow_fn, on_done)
    # 处理事件直到回调触发。若收尾在 UI 线程 wait，单次 processEvents 会停顿数秒，
    # 所以记录相邻两次之间的最大间隔，而不是只看总时长。
    last = started.elapsed()
    max_gap = 0
    deadline = last + 3000
    while not done["called"] and started.elapsed() < deadline:
        app.processEvents()
        now = started.elapsed()
        max_gap = max(max_gap, now - last)
        last = now
        QtCore.QThread.msleep(10)
    timer.stop()

    check("回调在 UI 线程触发", done["called"])
    check("事件循环没有被卡住（单次停顿 < 300ms）", max_gap < 300, f"max_gap={max_gap}ms")

    # 等慢线程真正结束，回收表应清空。
    deadline = started.elapsed() + 3000
    while app_main._PENDING_BG_RELEASE and started.elapsed() < deadline:
        app.processEvents()
        QtCore.QThread.msleep(10)
    check("线程结束后被回收", not app_main._PENDING_BG_RELEASE)
    check("作业表已清理", all(j.get("thread") is None or not j["thread"].isRunning() for j in app_main._HOST_BG_JOBS))

    win.deleteLater()
    app.processEvents()


def main() -> int:
    print("[1] 源码断言")
    _static_checks()
    print("[2] 运行时：收尾不阻塞事件循环")
    _runtime_checks()
    bad = [n for n, ok in CHECKS if not ok]
    if bad:
        print(f"\nFAILED ({len(bad)}): {bad}")
        return 1
    print(f"\nALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
