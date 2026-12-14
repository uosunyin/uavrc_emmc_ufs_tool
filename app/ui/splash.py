"""Brand splash / boot window shown before MainWindow."""

from __future__ import annotations

import math
import os
from typing import Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ui.theme import Colors, Radii


class _SpinnerWidget(QtWidgets.QWidget):
    """Lightweight animated arc (no extra assets)."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None) -> None:
        super().__init__(parent)
        self._angle = 0.0
        self.setFixedSize(56, 56)
        self._timer = QtCore.QTimer(self)
        self._timer.setInterval(16)
        self._timer.timeout.connect(self._tick)
        self._timer.start()

    def _tick(self) -> None:
        self._angle = (self._angle + 6.0) % 360.0
        self.update()

    def paintEvent(self, _event: QtGui.QPaintEvent) -> None:  # noqa: N802
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRectF(6, 6, self.width() - 12, self.height() - 12)
        pen_track = QtGui.QPen(QtGui.QColor("#E5E7EB"))
        pen_track.setWidth(4)
        pen_track.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        p.setPen(pen_track)
        p.drawEllipse(rect)
        pen = QtGui.QPen(QtGui.QColor(Colors.primary))
        pen.setWidth(4)
        pen.setCapStyle(QtCore.Qt.PenCapStyle.RoundCap)
        p.setPen(pen)
        # Sweep 110° rotating arc
        start = int(-self._angle * 16)
        span = int(-110 * 16)
        p.drawArc(rect, start, span)
        # Soft inner dot
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(Colors.primary))
        cx = self.width() / 2.0
        cy = self.height() / 2.0
        rad = rect.width() / 2.0
        ang = math.radians(self._angle)
        dx = cx + rad * math.cos(ang)
        dy = cy - rad * math.sin(ang)
        p.drawEllipse(QtCore.QPointF(dx, dy), 3.2, 3.2)
        p.end()

    def stop(self) -> None:
        self._timer.stop()


class SplashWindow(QtWidgets.QWidget):
    """Frameless centered splash with progress + status line."""

    def __init__(
        self,
        *,
        app_name: str,
        app_version: str,
        icon_path: str = "",
        parent: Optional[QtWidgets.QWidget] = None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName("uavrcSplash")
        self.setWindowTitle(app_name)
        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.SplashScreen
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedSize(420, 280)

        card = QtWidgets.QFrame(self)
        card.setObjectName("splashCard")
        card.setGeometry(0, 0, 420, 280)
        card.setStyleSheet(
            f"""
            QFrame#splashCard {{
              background: {Colors.card};
              border: 1px solid {Colors.border};
              border-radius: {Radii.lg}px;
            }}
            QLabel#splashBrand {{
              color: {Colors.primary};
              font-size: 18px;
              font-weight: 700;
              letter-spacing: -0.3px;
            }}
            QLabel#splashProduct {{
              color: {Colors.text};
              font-size: 14px;
              font-weight: 600;
            }}
            QLabel#splashVersion {{
              color: {Colors.text_muted};
              font-size: 12px;
            }}
            QLabel#splashStatus {{
              color: {Colors.text_muted};
              font-size: 12px;
            }}
            QProgressBar#splashProgress {{
              background: {Colors.canvas};
              border: 1px solid {Colors.border};
              border-radius: 6px;
              height: 10px;
              text-align: center;
            }}
            QProgressBar#splashProgress::chunk {{
              background: {Colors.primary};
              border-radius: 5px;
            }}
            """
        )

        root = QtWidgets.QVBoxLayout(card)
        root.setContentsMargins(28, 24, 28, 22)
        root.setSpacing(10)

        head = QtWidgets.QHBoxLayout()
        head.setSpacing(12)
        ico = QtWidgets.QLabel()
        ico.setFixedSize(40, 40)
        if icon_path and os.path.isfile(icon_path):
            pix = QtGui.QPixmap(icon_path)
            if not pix.isNull():
                ico.setPixmap(
                    pix.scaled(
                        40,
                        40,
                        QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                        QtCore.Qt.TransformationMode.SmoothTransformation,
                    )
                )
        titles = QtWidgets.QVBoxLayout()
        titles.setSpacing(2)
        lb_brand = QtWidgets.QLabel("UAVRC")
        lb_brand.setObjectName("splashBrand")
        lb_product = QtWidgets.QLabel(app_name)
        lb_product.setObjectName("splashProduct")
        lb_ver = QtWidgets.QLabel(f"v{app_version}")
        lb_ver.setObjectName("splashVersion")
        titles.addWidget(lb_brand)
        titles.addWidget(lb_product)
        titles.addWidget(lb_ver)
        head.addWidget(ico, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        head.addLayout(titles, 1)
        root.addLayout(head)

        root.addStretch(1)
        self._spinner = _SpinnerWidget(card)
        spin_row = QtWidgets.QHBoxLayout()
        spin_row.addStretch(1)
        spin_row.addWidget(self._spinner)
        spin_row.addStretch(1)
        root.addLayout(spin_row)
        root.addStretch(1)

        self._status = QtWidgets.QLabel("正在启动…")
        self._status.setObjectName("splashStatus")
        self._status.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._status.setWordWrap(True)
        root.addWidget(self._status)

        self._bar = QtWidgets.QProgressBar()
        self._bar.setObjectName("splashProgress")
        self._bar.setRange(0, 100)
        self._bar.setValue(0)
        self._bar.setTextVisible(False)
        self._bar.setFixedHeight(10)
        root.addWidget(self._bar)

        self._center_on_screen()

    def _center_on_screen(self) -> None:
        screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.move(
            geo.center().x() - self.width() // 2,
            geo.center().y() - self.height() // 2,
        )

    @QtCore.Slot(int, str)
    def set_progress(self, percent: int, status: str) -> None:
        self._bar.setValue(max(0, min(100, int(percent))))
        if status:
            self._status.setText(str(status))
        QtWidgets.QApplication.processEvents(
            QtCore.QEventLoop.ProcessEventsFlag.ExcludeUserInputEvents
        )

    def finish(self) -> None:
        self._spinner.stop()
        self.close()

    def set_status(self, status: str) -> None:
        """只更新状态行（关闭阶段的进度文案），不处理事件。"""
        if status:
            self._status.setText(str(status))

    def set_busy(self) -> None:
        """不确定进度：隐藏进度条，只留转圈与状态行。"""
        self._bar.setVisible(False)
