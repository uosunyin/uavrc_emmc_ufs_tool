"""后台提醒：任务栏闪烁 + 差异化提示音。

只在前台之后才打扰用户（窗口最小化或失焦时）：

- ``message()``      收到聊天 / 系统消息  -> ``notify_message.wav``（轻快的「叮咚」）
- ``task_finished()`` 任务结束           -> ``notify_task_done.wav`` 或 ``notify_task_failed.wav``

任务完成音与消息音刻意不同，用户不用看屏幕就能分辨「有消息」还是「活干完了」。

播放走系统能力（Windows ``winsound``、macOS ``afplay``），不依赖
``QtMultimedia``：打包规格把它排在 ``excludes`` 里，引进来会让安装包变大，
还要处理音频后端失败的情况。
"""

from __future__ import annotations

import os
import subprocess
import sys
from typing import Any, Optional

from PySide6 import QtCore, QtWidgets

SOUND_FILES = {
    "message": "notify_message.wav",
    "task_done": "notify_task_done.wav",
    "task_failed": "notify_task_failed.wav",
}

# 同样的声音不要连着炸：SSE 一次刷新可能连着来好几条消息。
THROTTLE_MS = {"message": 3000, "task_done": 0, "task_failed": 0}

SETTING_SOUND = "notify/sound"
SETTING_FLASH = "notify/flash"


class Notifier(QtCore.QObject):
    """窗口级提醒器；``settings`` 是 QSettings，缺省时全部按开启处理。"""

    def __init__(self, window: QtWidgets.QWidget, settings: Optional[Any] = None) -> None:
        super().__init__(window)
        self._win = window
        self._settings = settings
        self._last_played: dict[str, int] = {}
        self._player: Optional[subprocess.Popen] = None
        self._player_lock = False

    # ------------------------------------------------------------------ 开关
    def _enabled(self, key: str) -> bool:
        if self._settings is None:
            return True
        try:
            val = self._settings.value(key, True, type=bool)
        except TypeError:
            val = self._settings.value(key, True)
        return True if val is None else bool(val)

    def sound_enabled(self) -> bool:
        return self._enabled(SETTING_SOUND)

    def flash_enabled(self) -> bool:
        return self._enabled(SETTING_FLASH)

    # ------------------------------------------------------------------ 时机
    def should_alert(self) -> bool:
        """只有用户看不到界面时才提醒（最小化或不在前台）。"""
        try:
            return bool(self._win.isMinimized() or not self._win.isActiveWindow())
        except Exception:
            return False

    # ------------------------------------------------------------------ 动作
    def message(self) -> None:
        self._alert("message")

    def task_finished(self, ok: bool = True) -> None:
        self._alert("task_done" if ok else "task_failed")

    def clear(self) -> None:
        """窗口回到前台：撤掉任务栏闪烁状态。"""
        try:
            QtWidgets.QApplication.alert(self._win, 0)
        except Exception:
            pass

    def _alert(self, kind: str) -> None:
        if not self.should_alert():
            return
        if self.flash_enabled():
            self._flash()
        if self.sound_enabled():
            self._play(kind)

    def _flash(self) -> None:
        """Windows 任务栏闪烁（类似微信）；macOS 表现为 Dock 图标跳动。

        ``msec=0`` 表示一直闪，直到窗口被激活（``clear()`` 负责收尾）。
        """
        try:
            QtWidgets.QApplication.alert(self._win, 0)
        except Exception:
            pass

    def _throttled(self, kind: str) -> bool:
        gap = THROTTLE_MS.get(kind, 0)
        if gap <= 0:
            return False
        now = int(QtCore.QDateTime.currentMSecsSinceEpoch())
        last = self._last_played.get(kind)
        if last is not None and now - last < gap:
            return True
        self._last_played[kind] = now
        return False

    def sound_path(self, kind: str) -> str:
        name = SOUND_FILES.get(kind)
        if not name:
            return ""
        bundle = getattr(sys, "_MEIPASS", "")
        candidates = []
        if bundle:
            candidates.append(os.path.join(bundle, "assets", "sounds", name))
        here = os.path.dirname(os.path.abspath(__file__))
        candidates.append(os.path.join(here, "..", "..", "assets", "sounds", name))
        candidates.append(os.path.join(os.path.dirname(sys.executable), "assets", "sounds", name))
        for path in candidates:
            if os.path.isfile(path):
                return os.path.abspath(path)
        return ""

    def _play(self, kind: str) -> None:
        """带节流的播放入口：同一类声音不连着炸。"""
        if self._throttled(kind):
            return
        path = self.sound_path(kind)
        if not path:
            return
        self._play_file(kind, path)

    def _play_file(self, kind: str, path: str) -> None:
        """真正发声（可被测试替换）；任何失败都吞掉，提示音不能影响主流程。"""
        try:
            if sys.platform == "win32":
                import winsound

                # ASYNC 不阻塞界面；NODEFAULT 避免系统再叠一声。
                winsound.PlaySound(path, winsound.SND_FILENAME | winsound.SND_ASYNC | winsound.SND_NODEFAULT)
            elif sys.platform == "darwin":
                self._player = subprocess.Popen(
                    ["afplay", path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
            else:
                self._player = subprocess.Popen(
                    ["paplay", path],
                    stdout=subprocess.DEVNULL,
                    stderr=subprocess.DEVNULL,
                )
        except Exception:
            # 提示音永远不能影响主流程。
            pass
