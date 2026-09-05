"""Styled modal dialog for cloud upload / download progress."""

from __future__ import annotations

from typing import Optional

from PySide6 import QtCore, QtWidgets


class CloudTransferDialog(QtWidgets.QDialog):
    """Card-style transfer progress aligned with desktop light theme."""

    def __init__(
        self,
        parent: Optional[QtWidgets.QWidget] = None,
        *,
        title: str = "",
        mode: str = "upload",
    ) -> None:
        super().__init__(parent)
        self.setObjectName("cloudTransferDialog")
        self.setWindowTitle(title or ("上传到云端" if mode == "upload" else "从云端恢复"))
        self.setModal(True)
        self.setWindowModality(QtCore.Qt.WindowModality.ApplicationModal)
        self.setMinimumWidth(420)
        self.setMaximumWidth(520)
        flags = self.windowFlags()
        self.setWindowFlags(flags & ~QtCore.Qt.WindowType.WindowContextHelpButtonHint)

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(20, 20, 20, 20)
        root.setSpacing(12)

        card = QtWidgets.QFrame()
        card.setObjectName("cloudTransferCard")
        lay = QtWidgets.QVBoxLayout(card)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)

        self._title = QtWidgets.QLabel(title or self.windowTitle())
        self._title.setObjectName("cloudTransferTitle")
        self._title.setWordWrap(True)
        lay.addWidget(self._title)

        self._mode_hint = QtWidgets.QLabel(
            "正在将文件同步到私有云空间…" if mode == "upload" else "正在从私有云空间下载到本机…"
        )
        self._mode_hint.setObjectName("cloudTransferHint")
        self._mode_hint.setWordWrap(True)
        lay.addWidget(self._mode_hint)

        self._file = QtWidgets.QLabel("准备中…")
        self._file.setObjectName("cloudTransferFile")
        self._file.setWordWrap(True)
        lay.addWidget(self._file)

        self._detail = QtWidgets.QLabel("")
        self._detail.setObjectName("cloudTransferDetail")
        self._detail.setWordWrap(True)
        lay.addWidget(self._detail)

        self._bar = QtWidgets.QProgressBar()
        self._bar.setObjectName("cloudTransferBar")
        self._bar.setRange(0, 1000)
        self._bar.setValue(0)
        self._bar.setTextVisible(True)
        self._bar.setFormat("%p%")
        lay.addWidget(self._bar)

        self._count = QtWidgets.QLabel("0 / 0")
        self._count.setObjectName("cloudTransferCount")
        self._count.setAlignment(QtCore.Qt.AlignmentFlag.AlignRight)
        lay.addWidget(self._count)

        root.addWidget(card)
        self._mode = mode

    def update_progress(
        self,
        done: int,
        total: int,
        name: str = "",
        bytes_done: int = 0,
        bytes_total: int = 0,
    ) -> None:
        total = max(0, int(total))
        done = max(0, int(done))
        if name:
            self._file.setText(name)
        elif done >= total and total:
            self._file.setText("即将完成…")
        # Overall progress with intra-file fraction
        if total <= 0:
            pct = 0.0
        else:
            frac = 0.0
            if bytes_total > 0:
                frac = min(1.0, float(bytes_done) / float(bytes_total))
            elif done >= total:
                frac = 0.0
            pct = (float(done) + frac) / float(total)
            if done >= total:
                pct = 1.0
        self._bar.setValue(int(round(min(1.0, max(0.0, pct)) * 1000)))
        self._count.setText(f"{min(done, total)} / {total}")
        if bytes_total > 0:
            self._detail.setText(f"当前文件 {_fmt_bytes(bytes_done)} / {_fmt_bytes(bytes_total)}")
        elif name:
            verb = "上传" if self._mode == "upload" else "下载"
            self._detail.setText(f"正在{verb}第 {min(done + 1, total) if total else 0} 个文件")
        else:
            self._detail.setText("")
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 50)


def _fmt_bytes(n: int) -> str:
    try:
        v = float(int(n))
    except Exception:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while v >= 1024 and i < len(units) - 1:
        v /= 1024.0
        i += 1
    if i == 0:
        return f"{int(v)} {units[i]}"
    return f"{v:.1f} {units[i]}"
