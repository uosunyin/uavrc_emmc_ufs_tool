"""断言脚本：任务队列页签必须显示真实任务（本轮缺陷「任务队列不显示」回归）。

故障现象：单分区读取 / 写入 / 导出等操作点下去，任务在跑、日志在动，但底栏
「任务队列」页签始终是空的。原因是这些操作直接在按钮槽里调用
``_run_cmd_with_progress``（同步跑子进程），从来没走过 ``enqueue_task``，
``_task_queue`` 因此一直是空列表；只有「批量导出」这类走 ``_enqueue_serial``
的路径才会往队列里写。用户看到的就是「任务队列不显示」。

本脚本在离屏（``QT_QPA_PLATFORM=offscreen``）用 ``python -c`` 假命令替代
gpt_tool，不触碰真实磁盘，覆盖：

1. 空队列：显示占位说明、隐藏空列表（空白面板会被误读成坏了）；
2. 直接执行：跑一条命令后必须新增一行，且状态落到 完成 / 失败 / 已停止；
3. 不重复：队列里已有 running 任务时，直连路径不得再补一行；
4. 收敛：任何路径（成功 / 失败 / 异常 / 中止）结束后不得留下 running；
5. 名称：``_describe_cmd`` 把 argv 翻译成 导出 / 写入 / 读取… 而不是原始参数；
6. i18n：占位说明与任务名中英都齐全，切换来回可还原；
7. 占位与列表同槽互斥，队列清空后能回到占位。

用法（仓库根目录）::

    python tools/verify_task_queue.py
"""

from __future__ import annotations

import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.join(ROOT, "app")
for _p in (ROOT, APP_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FAILURES = []

TOOL = os.path.join(ROOT, "tools", "gpt_tool.py")


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}" + (f" — {detail}" if detail else ""))
        FAILURES.append(name)


def has_cjk(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text)


def main() -> int:  # noqa: C901
    from PySide6 import QtWidgets

    import main as app_main

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    win = app_main.MainWindow()
    win.resize(1100, 720)
    win.show()
    win.footer_tabs.setCurrentIndex(1)
    qapp.processEvents()

    # -- 1. empty state ---------------------------------------------------
    print("[1] 空队列显示占位而不是空白面板")
    check("初始队列为空", len(win._task_queue) == 0, str(len(win._task_queue)))
    check("显示空队列占位说明", win.task_empty_hint.isVisible())
    check("空列表已隐藏", not win.task_queue_list.isVisible())
    check("占位文案非空", bool(win.task_empty_hint.text().strip()))
    check("占位与列表在同一页签",
          win.task_empty_hint.parent() is not None
          and win.task_empty_hint.parent() is win.footer_tabs.widget(1))

    # -- 2. direct execution reaches the queue ----------------------------
    print("[2] 直接执行的操作会进任务队列（本轮缺陷核心）")
    win._describe_cmd = lambda c: ("导出", "mmcblk0p1")
    rc = win._run_cmd_with_progress([sys.executable, "-c", "print('hi')"], timeout_sec=60)
    qapp.processEvents()
    check("命令本身成功返回", rc == 0, str(rc))
    check("执行后队列有一行", len(win._task_queue) == 1, str(len(win._task_queue)))
    check("列表渲染出一行", win.task_queue_list.count() == 1, str(win.task_queue_list.count()))
    check("行状态为完成", win._task_queue[0].status == "done", win._task_queue[0].status)
    check("有行后隐藏占位", not win.task_empty_hint.isVisible())
    check("有行后列表可见", win.task_queue_list.isVisible())
    kids = (win._task_rows[win._task_queue[0].id].property("taskKids") or {})
    check("行进度的数值已落到控件", kids.get("pct") is not None)
    check("行结果列显示完成", kids["state"].text() == "完成", kids["state"].text())

    # -- 3. failure / abort verdicts --------------------------------------
    print("[3] 失败与中止都收敛成明确结果")
    win._describe_cmd = lambda c: ("命令", "fail-test")
    rc = win._run_cmd_with_progress([sys.executable, "-c", "import sys; sys.exit(3)"], timeout_sec=60)
    qapp.processEvents()
    failed = win._task_queue[-1]
    check("退出码透传给调用方", rc == 3, str(rc))
    check("失败任务记为 failed", failed.status == "failed", failed.status)
    check("失败原因带 exit 码", failed.detail == "exit=3", repr(failed.detail))

    win._describe_cmd = lambda c: ("命令", "abort-test")
    real_exec = win._exec_cmd_with_progress

    def _fake_abort(cmd, timeout_sec=3600):
        win._task_aborted = True
        return 1

    win._exec_cmd_with_progress = _fake_abort
    try:
        win._run_cmd_with_progress([sys.executable, "-c", "print(1)"], timeout_sec=5)
    finally:
        win._exec_cmd_with_progress = real_exec
    qapp.processEvents()
    check("中止记为 stopped 而不是 failed",
          win._task_queue[-1].status == "stopped", win._task_queue[-1].status)

    # -- 4. exception path still settles ----------------------------------
    print("[4] 执行体抛异常也必须收敛行状态")
    def _explode(cmd, timeout_sec=3600):
        raise RuntimeError("kaboom")

    win._exec_cmd_with_progress = _explode
    raised = False
    try:
        win._run_cmd_with_progress([sys.executable, "-c", "print(1)"], timeout_sec=5)
    except RuntimeError:
        raised = True
    finally:
        win._exec_cmd_with_progress = real_exec
    qapp.processEvents()
    check("异常继续抛给调用方", raised)
    check("异常行记为 failed", win._task_queue[-1].status == "failed",
          win._task_queue[-1].status)
    check("异常信息写进 detail", win._task_queue[-1].detail == "kaboom",
          repr(win._task_queue[-1].detail))
    check("没有任务卡在 running",
          not any(tk.status == "running" for tk in win._task_queue),
          str([(tk.id, tk.status) for tk in win._task_queue]))

    # -- 5. no duplicate rows for queued work -----------------------------
    print("[5] 已排队的任务不会因为直连路径多出一行")
    win._task_queue_seq += 1
    held = app_main.TaskItem(id=win._task_queue_seq, kind="导出", target="held", runner=None)
    held.status = "running"
    win._task_queue.append(held)
    win._refresh_task_queue_ui()
    adopted = win._adopt_live_task([sys.executable, "-c", "print(1)"])
    check("队列已有运行任务时不补行", adopted is None)
    check("队列长度未变",
          sum(1 for tk in win._task_queue if tk.id == held.id) == 1)
    held.status = "done"
    win._refresh_task_queue_ui()
    qapp.processEvents()

    # -- 6. one row per task, all settled --------------------------------
    print("[6] 一行一任务，且全部收敛")
    check("行数等于任务数",
          win.task_queue_list.count() == len(win._task_queue),
          f"rows={win.task_queue_list.count()} tasks={len(win._task_queue)}")

    # -- 7. command labels ------------------------------------------------
    print("[7] 队列行用操作名而不是原始参数")
    win._lang = app_main.LANG_ZH
    win._describe_cmd = app_main.MainWindow._describe_cmd.__get__(win, type(win))
    label_cases = [
        ([TOOL, "dump", "--disk", "1", "--name", "mmcblk0p1", "--out", "x.bin"], "导出", "mmcblk0p1"),
        ([TOOL, "dump-range", "--disk", "1", "--offset", "4096", "--size", "512"], "读取", "磁盘 1"),
        ([TOOL, "write", "--disk", "1", "--offset", "0", "--size", "512", "--in", "x.bin"],
         "写入", "x.bin"),
        ([TOOL, "erase", "--disk", "1", "--name", "cache"], "擦除", "cache"),
        ([TOOL, "write-test", "--disk", "1", "--name", "userdata"], "写入测试", "userdata"),
    ]
    for cmd, want_kind, want_in_target in label_cases:
        kind, target = win._describe_cmd(cmd)
        check(f"{cmd[1]} 归类为「{want_kind}」", kind == want_kind, repr(kind))
        check(f"{cmd[1]} 目标含 {want_in_target!r}", want_in_target in target, repr(target))
        check(f"{cmd[1]} 目标不为空", bool(target.strip()), repr(target))

    win._lang = app_main.LANG_EN
    for cmd, _k, _t in label_cases:
        kind, target = win._describe_cmd(cmd)
        check(f"{cmd[1]} 英文名无汉字", not has_cjk(kind), repr(kind))
        check(f"{cmd[1]} 英文目标无汉字", not has_cjk(target), repr(target))

    # -- 8. i18n round trip for the placeholder ---------------------------
    print("[8] 占位说明中英同步且可往返")
    win._lang = app_main.LANG_EN
    win._apply_i18n_registry()
    en_text = win.task_empty_hint.text()
    check("英文占位无汉字", not has_cjk(en_text), repr(en_text[:40]))
    check("英文占位有内容", bool(en_text.strip()))
    win._lang = app_main.LANG_ZH
    win._apply_i18n_registry()
    zh_text = win.task_empty_hint.text()
    check("中文占位回到中文", has_cjk(zh_text), repr(zh_text[:40]))
    check("中英文案不同", zh_text != en_text)

    # -- 9. placeholder returns when the queue is emptied -----------------
    print("[9] 队列清空后回到占位")
    win._task_queue.clear()
    win._task_rows.clear()
    win.task_queue_list.clear()
    win._refresh_task_queue_ui()
    qapp.processEvents()
    check("清空后显示占位", win.task_empty_hint.isVisible())
    check("清空后隐藏列表", not win.task_queue_list.isVisible())
    check("页签标题去掉计数", win.footer_tabs.tabText(1) == win._t("任务队列", "Tasks"),
          win.footer_tabs.tabText(1))

    # -- 9b. tab badge reflects history, not just running ------------------
    print("[9b] 页签角标显示队列条数")
    win._task_queue.append(app_main.TaskItem(id=9901, kind="导出", target="boot.img", status="done"))
    win._refresh_task_queue_ui()
    qapp.processEvents()
    check("完成后页签仍带条数", "1" in win.footer_tabs.tabText(1),
          win.footer_tabs.tabText(1))
    win._task_queue.clear()
    win._task_rows.clear()
    win.task_queue_list.clear()
    win._refresh_task_queue_ui()
    qapp.processEvents()

    # -- 10. layout at several widths --------------------------------------
    print("[10] 多种窗口宽度下占位与行都不溢出")
    win._task_queue.clear()
    win._task_rows.clear()
    win.task_queue_list.clear()
    win._refresh_task_queue_ui()
    for w_px, h_px in ((964, 640), (1100, 720), (1440, 900)):
        win.resize(w_px, h_px)
        qapp.processEvents()
        page = win.footer_tabs.widget(1)
        hint = win.task_empty_hint
        need = hint.heightForWidth(hint.width()) if hint.width() > 0 else hint.sizeHint().height()
        check(f"[{w_px}] 占位说明放得下", hint.height() >= need and hint.isVisible(),
              f"h={hint.height()} need={need}")
        check(f"[{w_px}] 占位不溢出页签",
              hint.geometry().bottom() <= page.height(),
              f"bottom={hint.geometry().bottom()} pageH={page.height()}")

        for i, (kind, target, status) in enumerate(
            [("导出", "mmcblk0p1", "done"), ("写入", "system.img", "running"),
             ("读取", "磁盘 1 0 +1048576", "failed")],
            1,
        ):
            win._task_queue.append(app_main.TaskItem(
                id=i, kind=kind, target=target, status=status,
                progress=100.0 if status == "done" else 42.0,
                speed_bps=2 * 1024 * 1024 if status == "running" else 0,
                stage="传输中" if status == "running" else "",
            ))
        win._refresh_task_queue_ui()
        qapp.processEvents()

        hbar = win.task_queue_list.horizontalScrollBar()
        check(f"[{w_px}] 任务行不出现横向滚动条",
              not hbar.isVisible() or hbar.maximum() == 0, f"max={hbar.maximum()}")
        for i in range(win.task_queue_list.count()):
            row = win.task_queue_list.itemWidget(win.task_queue_list.item(i))
            check(f"[{w_px}] 行{i}不超视口",
                  row.width() <= win.task_queue_list.viewport().width() + 1,
                  f"row={row.width()} vp={win.task_queue_list.viewport().width()}")

        win._lang = app_main.LANG_EN
        win._apply_language_to_ui()
        qapp.processEvents()
        hbar_en = win.task_queue_list.horizontalScrollBar()
        check(f"[{w_px}] 英文任务行不溢出",
              not hbar_en.isVisible() or hbar_en.maximum() == 0, f"max={hbar_en.maximum()}")
        win._lang = app_main.LANG_ZH
        win._apply_language_to_ui()

        win._task_queue.clear()
        win._task_rows.clear()
        win.task_queue_list.clear()
        win._refresh_task_queue_ui()
        qapp.processEvents()

    win.close()
    qapp.processEvents()

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
