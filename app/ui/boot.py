"""Coordinated startup pipeline driven by SplashWindow progress."""

from __future__ import annotations

import os
import time
import traceback
from typing import TYPE_CHECKING, Callable, List, Tuple

from PySide6 import QtCore

if TYPE_CHECKING:
    from ui.splash import SplashWindow


class BootPipeline(QtCore.QObject):
    """Run startup prep while splash is visible; emit finished when MainWindow may show."""

    finished = QtCore.Signal()
    failed = QtCore.Signal(str)

    MIN_MS = 900

    def __init__(self, splash: "SplashWindow", main_window, parent=None) -> None:
        super().__init__(parent)
        self._splash = splash
        self._win = main_window
        self._started_at = 0.0
        self._step = 0
        self._steps: List[Tuple[int, str, Callable[[], None]]] = []

    def start(self) -> None:
        self._started_at = time.monotonic()
        self._steps = [
            (8, "初始化界面…", self._step_noop),
            (18, "检查运行环境…", self._step_env),
            (40, "预热应用组件…", self._step_prewarm),
            (70, "扫描磁盘设备…", self._step_scan),
            (85, "刷新工具状态…", self._step_tools),
            (95, "同步客户端配置…", self._step_config),
            (100, "即将进入…", self._step_ready),
        ]
        self._step = 0
        QtCore.QTimer.singleShot(0, self._run_next)

    def _report(self, percent: int, status: str) -> None:
        try:
            self._splash.set_progress(percent, status)
        except Exception:
            pass

    def _run_next(self) -> None:
        if self._step >= len(self._steps):
            self._finish()
            return
        percent, status, fn = self._steps[self._step]
        self._step += 1
        self._report(percent, status)
        try:
            fn()
        except Exception:
            traceback.print_exc()
            # Non-fatal: continue boot so offline / partial failure still enters UI.
            self._report(percent, f"{status}（已跳过）")
            QtCore.QTimer.singleShot(40, self._run_next)

    def _continue(self) -> None:
        QtCore.QTimer.singleShot(40, self._run_next)

    def _step_noop(self) -> None:
        self._continue()

    def _step_env(self) -> None:
        # Light checks only — full release self-check stays after main show.
        try:
            from platform_paths import ensure_runtime_dirs, resolve_runtime_dirs
            import sys as _sys

            root = getattr(self._win, "ROOT_DIR", None)
            if not root:
                root = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", ".."))
            user_data, workspace, cache = resolve_runtime_dirs(
                root, frozen=bool(getattr(_sys, "frozen", False))
            )
            ensure_runtime_dirs(user_data, workspace, cache)
            for path in (user_data, workspace, cache):
                if not os.path.isdir(path):
                    raise RuntimeError(f"path missing: {path}")
        except Exception:
            # Fallback: ensure home-relative writable dirs
            home = os.path.expanduser("~")
            for path in (
                os.path.join(home, "UAVRC_EMMC_UFS_Tool"),
                os.path.join(home, "UAVRC_EMMC_UFS_Tool", "cache"),
            ):
                os.makedirs(path, exist_ok=True)
        self._continue()

    def _step_prewarm(self) -> None:
        import sys as _sys

        # Frozen macOS: creating QWebEngineView during splash races Chromium
        # startup and previously SIGSEGV'd with an app-level event filter.
        if _sys.platform == "darwin" and getattr(_sys, "frozen", False):
            self._continue()
            return
        self._win._prewarm_webengine_pages()
        self._continue()

    def _step_scan(self) -> None:
        self._win.boot_initial_scan(done_cb=lambda: self._continue())

    def _step_tools(self) -> None:
        try:
            self._win._apply_emmc_u3_menu_status()
        except Exception:
            traceback.print_exc()
        try:
            import sys as _sys

            if _sys.platform.startswith("win") and self._win._hw_auto_probe_mipi():
                self._win._poll_mipi_hw_status()
            else:
                self._win._apply_mipi_menu_status()
        except Exception:
            traceback.print_exc()
        self._continue()

    def _step_config(self) -> None:
        # Fire-and-forget async config; do not block splash on network.
        try:
            self._win._refresh_client_config_from_backend(timeout=5)
        except Exception:
            traceback.print_exc()
        self._continue()

    def _step_ready(self) -> None:
        elapsed_ms = int((time.monotonic() - self._started_at) * 1000)
        wait = max(0, self.MIN_MS - elapsed_ms)
        QtCore.QTimer.singleShot(wait, self._finish)

    def _finish(self) -> None:
        self._report(100, "就绪")
        self.finished.emit()
