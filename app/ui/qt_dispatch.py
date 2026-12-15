"""把后台线程算出的结果送回 UI 线程的小工具。

为什么需要：``QTimer.singleShot`` 在**工作线程**里调用时，定时器挂在那个线程
上，而工作线程没有事件循环，回调永远不执行（一次性历史导入失败时用户看不到
任何提示）。Qt 的跨线程信号是排队投递的，才是正确做法。
"""
from __future__ import annotations

import threading
from typing import Any, Callable, Optional

from PySide6 import QtCore


class _Relay(QtCore.QObject):
    fired = QtCore.Signal(object)

    def __init__(self) -> None:
        super().__init__()
        self._cb: Optional[Callable] = None
        self.fired.connect(self._run, QtCore.Qt.ConnectionType.QueuedConnection)

    def post(self, cb: Callable, arg: Any) -> None:
        self._cb = cb
        self.fired.emit(arg)

    def _run(self, arg: Any) -> None:
        cb, self._cb = self._cb, None
        if cb is not None:
            try:
                cb(arg)
            except Exception:
                pass


_RELAY: Optional[_Relay] = None


def to_ui_thread(cb: Callable, arg: Any) -> None:
    """在主线程就直接调用；在工作线程就排队投递到主线程。"""
    global _RELAY
    app = QtCore.QCoreApplication.instance()
    if app is not None and threading.current_thread() is not threading.main_thread():
        if _RELAY is None:
            _RELAY = _Relay()
            # 可能是在工作线程里第一次创建：显式搬回主线程，否则信号
            # 投递到没有事件循环的工作线程，回调永远不执行。
            _RELAY.moveToThread(app.thread())
        _RELAY.post(cb, arg)
        return
    try:
        cb(arg)
    except Exception:
        pass
