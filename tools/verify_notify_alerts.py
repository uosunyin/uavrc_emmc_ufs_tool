"""后台提醒（任务栏闪烁 + 差异化提示音）的验收。

重点覆盖容易悄悄退化的行为：

1. 三个音效都存在、是合法 PCM WAV，且**互不相同**（任务完成音不能等于消息音）；
2. 只在窗口最小化 / 失焦时提醒，前台不打扰；
3. 窗口回到前台会撤掉闪烁；
4. 消息与任务结束都接进了真实调用点；
5. 设置开关能关掉提醒。

不真的发声、不真的闪任务栏：替换 ``QApplication.alert`` 只做记录。

用法：``python tools/verify_notify_alerts.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import hashlib
import os
import sys
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtCore, QtWidgets  # noqa: E402

import main as app_main  # noqa: E402
from ui import notify as notify_mod  # noqa: E402

CHECKS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond)))
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not cond else ""))


class _FakeWin(QtWidgets.QWidget):
    """最小化 / 前台状态可控的窗口替身（真实 QWidget，父对象语义与生产一致）。"""

    def __init__(self, minimized: bool = False, active: bool = False) -> None:
        super().__init__()
        self.minimized = minimized
        self.active = active

    def isMinimized(self) -> bool:  # noqa: N802 - 对齐 Qt 命名
        return self.minimized

    def isActiveWindow(self) -> bool:  # noqa: N802
        return self.active


def _digest(path: str) -> str:
    with open(path, "rb") as fh:
        return hashlib.sha256(fh.read()).hexdigest()


def main() -> int:
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

    print("[1] 音效资源")
    paths = {}
    for kind, name in notify_mod.SOUND_FILES.items():
        path = os.path.join(ROOT, "assets", "sounds", name)
        paths[kind] = path
        check(f"{name} 存在", os.path.isfile(path), path)
        if os.path.isfile(path):
            with wave.open(path) as wf:
                ok = wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == 44100
                dur = wf.getnframes() / float(wf.getframerate())
            check(f"{name} 是 PCM WAV", ok)
            check(f"{name} 时长合理", 0.15 <= dur <= 1.5, f"{dur:.3f}s")
    digests = {k: _digest(p) for k, p in paths.items() if os.path.isfile(p)}
    check(
        "每种提示音互不相同",
        len(set(digests.values())) == len(digests) == len(notify_mod.SOUND_FILES),
        str(digests),
    )

    print("[2] 提醒时机与开关")
    alerts = []
    real_alert = QtWidgets.QApplication.alert
    QtWidgets.QApplication.alert = staticmethod(lambda win, msec=0: alerts.append((id(win), msec)))  # type: ignore[assignment]
    played = []
    try:
        settings = QtCore.QSettings(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, "verify_notify", "tmp")
        settings.clear()

        bg = _FakeWin(minimized=True, active=False)
        n = notify_mod.Notifier(bg, settings)  # type: ignore[arg-type]
        n._play_file = lambda kind, path: played.append(kind)  # type: ignore[method-assign]

        alerts.clear()
        played.clear()
        n.message()
        check("最小化时消息会闪烁", len(alerts) == 1, str(alerts))
        check("最小化时消息会响", played == ["message"], str(played))

        fg = _FakeWin(minimized=False, active=True)
        n_fg = notify_mod.Notifier(fg, settings)  # type: ignore[arg-type]
        n_fg._play_file = lambda kind, path: played.append(kind)  # type: ignore[method-assign]
        played.clear()
        alerts.clear()
        n_fg.message()
        check("前台消息不打扰（不闪不响）", not alerts and not played, f"{alerts} {played}")

        unfocused = _FakeWin(minimized=False, active=False)
        n_un = notify_mod.Notifier(unfocused, settings)  # type: ignore[arg-type]
        n_un._play_file = lambda kind, path: played.append(kind)  # type: ignore[method-assign]
        played.clear()
        alerts.clear()
        n_un.task_finished(True)
        check("失焦时任务完成会提醒", len(alerts) == 1 and played == ["task_done"], f"{alerts} {played}")
        played.clear()
        n_un.task_finished(False)
        check("任务失败用另一种音", played == ["task_failed"], str(played))

        # 节流：连续两条消息只响一次。
        played.clear()
        bg2 = _FakeWin(minimized=True)
        n2 = notify_mod.Notifier(bg2, settings)  # type: ignore[arg-type]
        n2._play_file = lambda kind, path: played.append(kind)  # type: ignore[method-assign]
        n2.message()
        n2.message()
        check("消息提示音有节流", played == ["message"], str(played))

        # 开关。
        settings.setValue(notify_mod.SETTING_SOUND, False)
        played.clear()
        alerts.clear()
        n2.message()
        check("关闭提示音后不响", not played, str(played))
        settings.setValue(notify_mod.SETTING_SOUND, True)
        settings.setValue(notify_mod.SETTING_FLASH, False)
        played.clear()
        alerts.clear()
        n2.message()
        check("关闭闪烁后不闪", not alerts, str(alerts))
        settings.setValue(notify_mod.SETTING_FLASH, True)

        # 回到前台清除闪烁。
        alerts.clear()
        n2.clear()
        check("回到前台清除闪烁", alerts == [(id(bg2), 0)], str(alerts))
        settings.clear()
    finally:
        QtWidgets.QApplication.alert = real_alert  # type: ignore[assignment]

    print("[3] 接入点")
    src = open(os.path.join(ROOT, "app", "main.py"), encoding="utf-8").read()
    notify_src = open(os.path.join(ROOT, "app", "ui", "notify.py"), encoding="utf-8").read()
    check("消息事件接入 notifier", "_notifier.message()" in src)
    check("任务结束接入 notifier", "_notifier.task_finished(" in src)
    check("队列任务结束提醒", "self._notifier.task_finished(nxt.status == \"done\")" in src)
    check("直接操作结束提醒", "self._notifier.task_finished(item.status == \"done\")" in src)
    check("激活时清除闪烁", "_notifier.clear()" in src)
    check("设置项有提示音开关", "SETTING_NOTIFY_SOUND" in src)
    check("设置项有闪烁开关", "SETTING_NOTIFY_FLASH" in src)
    check(
        "不依赖 QtMultimedia 播放",
        "from PySide6.QtMultimedia" not in notify_src and "import QtMultimedia" not in notify_src,
    )

    print("[4] 打包：音效随包分发")
    spec_path = os.path.join(ROOT, "packaging", "uavrc_desktop.spec")
    if not os.path.isfile(spec_path):
        # The macOS branch ships a platform-specific spec instead.
        spec_path = os.path.join(ROOT, "packaging", "uavrc_desktop_macos.spec")
    spec = open(spec_path, encoding="utf-8").read()
    check("spec 收集 assets 目录", '(str(ROOT / "assets"), "assets")' in spec, spec[:0])

    failed = [n for n, ok in CHECKS if not ok]
    print()
    if failed:
        print(f"FAILED ({len(failed)}): {failed}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
