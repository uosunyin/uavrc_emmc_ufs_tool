"""通用 Worker：把任意可调用对象跑在 QThread 上。

抽出来供 ``app/ui/messages_page.py`` 等异步构建面板时复用，
避免 ``app/main.py`` 顶层互相 import 造成循环。
与 ``app/main.py`` 里的 ``Worker`` 类签名保持一致（含 ``log`` signal），
以便 ``_run_in_thread`` 接受任一类型。
"""
from __future__ import annotations

import traceback

from PySide6 import QtCore


class Worker(QtCore.QObject):
    finished = QtCore.Signal(object, object)  # (result, error)
    log = QtCore.Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    @QtCore.Slot()
    def run(self) -> None:
        try:
            res = self._fn(*self._args, **self._kwargs)
            self.finished.emit(res, None)
        except Exception as e:  # noqa: BLE001
            self.finished.emit(None, RuntimeError(str(e) + "\n" + traceback.format_exc()))
