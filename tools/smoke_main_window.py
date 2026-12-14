"""冒烟：构造主窗口、切页、切语言、跑一次进度模拟，确认无异常。"""

from __future__ import annotations

import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtWidgets  # noqa: E402

import main as app_main  # noqa: E402


def main() -> int:
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    win = app_main.MainWindow()
    win.resize(1240, 860)
    win.show()
    qapp.processEvents()

    failures = []

    def step(name, fn):
        try:
            fn()
            qapp.processEvents()
            print(f"  ok   {name}")
        except Exception:
            failures.append(name)
            print(f"  FAIL {name}")
            traceback.print_exc()

    for idx in range(win.stack.count()):
        step(f"switch page {idx}", lambda i=idx: win.stack.setCurrentIndex(i))

    step("reset progress", win._reset_progress)
    step("status running", lambda: win._set_status("running"))
    step("stage prepare", lambda: win._set_task_stage("准备中：自动测速…", "Preparing…"))
    step("ensure determinate", win._ensure_determinate_progress)
    step("feed progress line",
         lambda: win._handle_progress_stdout_line(
             "PROGRESS percent=42.5 kind=write done=1024 total=4096 speed_Bps=8388608"))
    for status in ("success", "failed", "aborted", "idle"):
        step(f"status {status}", lambda s=status: win._set_status(s))
    step("meter fields", lambda: win._set_meter_fields(progress="9%", speed="1 KB/s", eta="1 秒", stage="读取"))
    step("lang en", lambda: win._set_language(app_main.LANG_EN, save=False))
    step("lang zh", lambda: win._set_language(app_main.LANG_ZH, save=False))
    step("mode batch", win.on_mode_batch_clicked)
    step("mode single", win.on_mode_single_clicked)
    step("footer tabs 0", lambda: win.footer_tabs.setCurrentIndex(0))
    step("footer tabs 1", lambda: win.footer_tabs.setCurrentIndex(1))
    step("narrow", lambda: win.resize(880, 640))
    step("wide", lambda: win.resize(1400, 900))

    win.close()
    if failures:
        print(f"\nFAILED: {failures}")
        return 1
    print("\nSMOKE OK")
    return 0


if __name__ == "__main__":
    sys.exit(main())
