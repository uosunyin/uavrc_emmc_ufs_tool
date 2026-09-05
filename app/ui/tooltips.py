"""Editable hover tips for buttons/menus.

Primary catalog: repo ``config/ui_tooltips.json`` (edit zh/en anytime, restart app).
Optional user override: OS app-data ``UAVRC_EMMC_UFS_Tool/config/ui_tooltips.json`` (frozen).

Tips render as a rounded blue bubble (white text), not the system square tooltip.
"""

from __future__ import annotations

import json
import os
import sys
from typing import Any, Dict, Optional, Union

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtWidgets import QProxyStyle, QStyle

TipTarget = Union[QtWidgets.QWidget, QtGui.QAction]

_CATALOG: Dict[str, Dict[str, str]] = {}
_META: Dict[str, Any] = {}
_LOADED = False
_BUBBLE: Optional["BubbleTipLabel"] = None
_FILTER: Optional["_BubbleTipFilter"] = None

# Deep blue bubble + soft outer glow
_BUBBLE_BG = "#1E3A8A"       # blue-900
_BUBBLE_BG_TOP = "#1E40AF"   # slight top highlight
_BUBBLE_BORDER = "#172554"   # blue-950 edge
_BUBBLE_FG = "#FFFFFF"
_BUBBLE_GLOW = "#0F172A"     # near-ink for soft rim blur


def _candidate_paths() -> list[str]:
    paths: list[str] = []
    app_dir = os.path.dirname(os.path.abspath(__file__))
    repo_root = os.path.abspath(os.path.join(app_dir, "..", ".."))
    paths.append(os.path.join(repo_root, "config", "ui_tooltips.json"))
    paths.append(os.path.join(app_dir, "ui_tooltips.json"))

    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        paths.append(os.path.join(meipass, "config", "ui_tooltips.json"))
        paths.append(os.path.join(meipass, "ui", "ui_tooltips.json"))
        paths.append(os.path.join(meipass, "app", "ui", "ui_tooltips.json"))
        exe_dir = os.path.dirname(sys.executable)
        paths.append(os.path.join(exe_dir, "config", "ui_tooltips.json"))

    try:
        from platform_paths import frozen_user_data_dir

        paths.append(os.path.join(frozen_user_data_dir(), "config", "ui_tooltips.json"))
    except Exception:
        local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        paths.append(os.path.join(local, "UAVRC_EMMC_UFS_Tool", "config", "ui_tooltips.json"))

    env_path = (os.environ.get("UAVRC_UI_TOOLTIPS") or "").strip()
    if env_path:
        paths.insert(0, env_path)
    return paths


def reload_catalog() -> Dict[str, Dict[str, str]]:
    """Load/merge tip catalogs. Later files override earlier keys (user last)."""
    global _CATALOG, _META, _LOADED
    merged: Dict[str, Dict[str, str]] = {}
    meta: Dict[str, Any] = {}
    for path in _candidate_paths():
        if not path or not os.path.isfile(path):
            continue
        try:
            with open(path, encoding="utf-8") as f:
                raw = json.load(f)
        except (OSError, json.JSONDecodeError):
            continue
        if not isinstance(raw, dict):
            continue
        if isinstance(raw.get("_meta"), dict):
            meta.update(raw["_meta"])
        for key, val in raw.items():
            if key.startswith("_") or not isinstance(val, dict):
                continue
            zh = str(val.get("zh") or "").strip()
            en = str(val.get("en") or "").strip()
            if zh or en:
                merged[str(key)] = {"zh": zh or en, "en": en or zh}
    _CATALOG = merged
    _META = meta
    _LOADED = True
    return _CATALOG


def catalog() -> Dict[str, Dict[str, str]]:
    if not _LOADED:
        reload_catalog()
    return _CATALOG


def tip_text(key: str, *, lang_zh: bool = True) -> str:
    entry = catalog().get(key) or {}
    if lang_zh:
        return str(entry.get("zh") or entry.get("en") or "")
    return str(entry.get("en") or entry.get("zh") or "")


def tip_duration_ms() -> int:
    catalog()
    try:
        return max(2000, int(_META.get("show_ms") or 12000))
    except (TypeError, ValueError):
        return 12000


def tip_wake_up_ms() -> int:
    catalog()
    try:
        return max(200, int(_META.get("wake_up_ms") or 900))
    except (TypeError, ValueError):
        return 900


def bind_tip(target: TipTarget, key: str) -> None:
    """Remember tip key on widget/action for later refresh."""
    if target is None or not key:
        return
    try:
        target.setProperty("tipKey", str(key))
    except Exception:
        pass


def apply_tip(target: TipTarget, key: str, *, lang_zh: bool = True, duration_ms: Optional[int] = None) -> None:
    """Set tooltip from catalog and bind tipKey."""
    if target is None or not key:
        return
    bind_tip(target, key)
    text = tip_text(key, lang_zh=lang_zh)
    if not text:
        return
    dur = tip_duration_ms() if duration_ms is None else duration_ms
    try:
        target.setToolTip(text)
        if isinstance(target, QtWidgets.QWidget) and hasattr(target, "setToolTipDuration"):
            target.setToolTipDuration(int(dur))
            attach_bubble_filter(target)
        if isinstance(target, QtGui.QAction):
            target.setStatusTip(text)
            target.setWhatsThis(text)
    except Exception:
        pass


def reapply_bound_tip(target: TipTarget, *, lang_zh: bool = True) -> None:
    """Restore catalog tip for a previously bound control (e.g. after license tip)."""
    if target is None:
        return
    try:
        key = str(target.property("tipKey") or "").strip()
    except Exception:
        key = ""
    if key:
        apply_tip(target, key, lang_zh=lang_zh)


def apply_tips(pairs: list[tuple[TipTarget, str]], *, lang_zh: bool = True) -> None:
    for target, key in pairs:
        apply_tip(target, key, lang_zh=lang_zh)


class _TooltipDelayStyle(QProxyStyle):
    def styleHint(self, hint, option=None, widget=None, returnData=None):  # type: ignore[override]
        if hint == QStyle.StyleHint.SH_ToolTip_WakeUpDelay:
            return tip_wake_up_ms()
        if hint == QStyle.StyleHint.SH_ToolTip_FallAsleepDelay:
            return tip_duration_ms()
        return super().styleHint(hint, option, widget, returnData)


class BubbleTipLabel(QtWidgets.QWidget):
    """Frameless deep-blue bubble with soft outer glow (Windows-safe paint)."""

    _PAD_X = 14
    _PAD_Y = 10
    _RADIUS = 12
    _MAX_TEXT_W = 320
    _GLOW = 10  # outer soft-blur margin (px)

    def __init__(self) -> None:
        flags = (
            QtCore.Qt.WindowType.ToolTip
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowDoesNotAcceptFocus
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        super().__init__(None, flags)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_ShowWithoutActivating, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_NoSystemBackground, True)
        self.setObjectName("uiBubbleTip")
        self._text = ""
        self._hide_timer = QtCore.QTimer(self)
        self._hide_timer.setSingleShot(True)
        self._hide_timer.timeout.connect(self.hide)

    def _font(self) -> QtGui.QFont:
        font = QtGui.QFont(self.font())
        if font.pointSize() <= 0:
            font.setPointSize(10)
        else:
            font.setPointSize(max(10, font.pointSize()))
        font.setWeight(QtGui.QFont.Weight.Medium)
        return font

    def _text_size(self) -> QtCore.QSize:
        fm = QtGui.QFontMetrics(self._font())
        br = fm.boundingRect(
            QtCore.QRect(0, 0, self._MAX_TEXT_W, 2000),
            int(QtCore.Qt.TextFlag.TextWordWrap),
            self._text,
        )
        return br.size()

    def _body_rect(self) -> QtCore.QRectF:
        g = float(self._GLOW)
        return QtCore.QRectF(self.rect()).adjusted(g, g, -g, -g)

    def show_text(self, text: str, global_pos: QtCore.QPoint) -> None:
        text = (text or "").strip()
        if not text:
            self.hide()
            return
        self._text = text
        ts = self._text_size()
        g = self._GLOW
        w = ts.width() + self._PAD_X * 2 + g * 2
        h = ts.height() + self._PAD_Y * 2 + g * 2
        self.resize(max(48 + g * 2, w), max(32 + g * 2, h))
        x = global_pos.x() + 12
        y = global_pos.y() + 18
        screen = QtGui.QGuiApplication.screenAt(global_pos) or QtGui.QGuiApplication.primaryScreen()
        if screen is not None:
            geo = screen.availableGeometry()
            if x + self.width() > geo.right() - 8:
                x = max(geo.left() + 8, geo.right() - self.width() - 8)
            if y + self.height() > geo.bottom() - 8:
                y = max(geo.top() + 8, global_pos.y() - self.height() - 12)
        self.move(x, y)
        self.update()
        self.show()
        self.raise_()
        self._hide_timer.start(tip_duration_ms())

    def dismiss(self) -> None:
        self._hide_timer.stop()
        self.hide()

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:  # noqa: N802
        del event
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        body = self._body_rect()
        radius = float(self._RADIUS)

        # Soft edge blur: concentric rounded rings, alpha falls off outward
        glow = QtGui.QColor(_BUBBLE_GLOW)
        for i in range(self._GLOW, 0, -1):
            # Outer rings more transparent
            alpha = int(28 * (1.0 - (i / float(self._GLOW))) ** 1.4)
            if alpha <= 0:
                continue
            glow.setAlpha(alpha)
            r = body.adjusted(-i, -i, i, i)
            path = QtGui.QPainterPath()
            path.addRoundedRect(r, radius + i * 0.35, radius + i * 0.35)
            p.fillPath(path, glow)

        # Opaque deep-blue body with subtle top→bottom gradient
        path = QtGui.QPainterPath()
        path.addRoundedRect(body, radius, radius)
        grad = QtGui.QLinearGradient(body.topLeft(), body.bottomLeft())
        grad.setColorAt(0.0, QtGui.QColor(_BUBBLE_BG_TOP))
        grad.setColorAt(1.0, QtGui.QColor(_BUBBLE_BG))
        p.fillPath(path, grad)

        # Soft inner rim (lighter) + dark outer stroke for depth
        rim = QtGui.QPen(QtGui.QColor(255, 255, 255, 36))
        rim.setWidthF(1.0)
        p.setPen(rim)
        p.drawPath(path)
        pen = QtGui.QPen(QtGui.QColor(_BUBBLE_BORDER))
        pen.setWidthF(1.0)
        p.setPen(pen)
        p.drawRoundedRect(body.adjusted(0.5, 0.5, -0.5, -0.5), radius, radius)

        p.setPen(QtGui.QColor(_BUBBLE_FG))
        p.setFont(self._font())
        text_rect = body.toRect().adjusted(self._PAD_X, self._PAD_Y, -self._PAD_X, -self._PAD_Y)
        p.drawText(
            text_rect,
            int(QtCore.Qt.TextFlag.TextWordWrap | QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignVCenter),
            self._text,
        )
        p.end()


class _BubbleTipFilter(QtCore.QObject):
    """Replace native tooltips with BubbleTipLabel for rounded blue bubbles."""

    def __init__(self, bubble: BubbleTipLabel, parent: Optional[QtCore.QObject] = None) -> None:
        super().__init__(parent)
        self._bubble = bubble

    @staticmethod
    def _tip_for(obj: QtCore.QObject, event: QtCore.QEvent) -> str:
        if not isinstance(obj, QtWidgets.QWidget):
            return ""
        text = str(obj.toolTip() or "").strip()
        if text:
            return text
        view: Optional[QtWidgets.QAbstractItemView] = None
        if isinstance(obj, QtWidgets.QAbstractItemView):
            view = obj
            pos = event.pos() if isinstance(event, QtGui.QHelpEvent) else obj.mapFromGlobal(QtGui.QCursor.pos())
        elif isinstance(obj.parent(), QtWidgets.QAbstractItemView):
            view = obj.parent()  # type: ignore[assignment]
            # event.pos() is in viewport coords when ToolTip is sent to viewport
            pos = event.pos() if isinstance(event, QtGui.QHelpEvent) else view.viewport().mapFromGlobal(QtGui.QCursor.pos())
        if view is not None:
            idx = view.indexAt(pos)
            if idx.isValid():
                tip = idx.data(QtCore.Qt.ItemDataRole.ToolTipRole)
                if tip:
                    return str(tip).strip()
                # QListWidget items
                if isinstance(view, QtWidgets.QListWidget):
                    item = view.item(idx.row())
                    if item is not None:
                        return str(item.toolTip() or "").strip()
        return ""

    def eventFilter(self, obj: QtCore.QObject, event: QtCore.QEvent) -> bool:  # type: ignore[override]
        # Do not inspect ChildEvent.child() — wrapping unknown QObjects on
        # frozen macOS SIGSEGVs in QObjectWrapper dtor (WebEngine / QThread).
        et = event.type()
        if et == QtCore.QEvent.Type.ToolTip:
            text = self._tip_for(obj, event)
            if isinstance(event, QtGui.QHelpEvent) and text:
                self._bubble.show_text(text, event.globalPos())
                return True
            self._bubble.dismiss()
            # Suppress empty native tip chrome as well
            return bool(isinstance(event, QtGui.QHelpEvent))
        if et in (
            QtCore.QEvent.Type.Leave,
            QtCore.QEvent.Type.HoverLeave,
            QtCore.QEvent.Type.WindowDeactivate,
            QtCore.QEvent.Type.MouseButtonPress,
            QtCore.QEvent.Type.Wheel,
        ):
            if self._bubble.isVisible():
                self._bubble.dismiss()
        return False


def install_tooltip_style(app: QtWidgets.QApplication) -> None:
    """Install rounded blue bubble tips + hover delay from JSON _meta."""
    global _BUBBLE, _FILTER
    reload_catalog()
    try:
        app.setStyle(_TooltipDelayStyle(app.style()))
    except Exception:
        pass
    # Keep palette aligned (fallback if a native tip still appears).
    try:
        pal = QtWidgets.QToolTip.palette()
        pal.setColor(QtGui.QPalette.ColorRole.ToolTipBase, QtGui.QColor(_BUBBLE_BG))
        pal.setColor(QtGui.QPalette.ColorRole.ToolTipText, QtGui.QColor(_BUBBLE_FG))
        pal.setColor(QtGui.QPalette.ColorRole.Window, QtGui.QColor(_BUBBLE_BG))
        pal.setColor(QtGui.QPalette.ColorRole.WindowText, QtGui.QColor(_BUBBLE_FG))
        QtWidgets.QToolTip.setPalette(pal)
    except Exception:
        pass
    if _BUBBLE is None:
        _BUBBLE = BubbleTipLabel()
    if _FILTER is None:
        _FILTER = _BubbleTipFilter(_BUBBLE)
    # Do NOT install on QApplication. PySide wraps every QObject that hits an
    # app-level filter; Qt WebEngine's QWebEngineUrlRequestJob then SIGSEGV
    # in PySide::typeName (seen on frozen macOS). Attach to QWidget trees only.


_SKIP_BUBBLE_TYPES = frozenset(
    {
        "QStatusBar",
        "QMenuBar",
        "QSizeGrip",
        "QRubberBand",
        "QTipLabel",
        "QToolTip",
    }
)


def _is_webengine_widget(w: QtWidgets.QWidget) -> bool:
    name = type(w).__name__
    return "WebEngine" in name or name.startswith("QWebEngine")


def _skip_bubble_host(w: QtWidgets.QWidget) -> bool:
    if _is_webengine_widget(w):
        return True
    if type(w).__name__ in _SKIP_BUBBLE_TYPES:
        return True
    parent = w.parentWidget()
    while parent is not None:
        if _is_webengine_widget(parent):
            return True
        parent = parent.parentWidget()
    return False


def attach_bubble_filter(root: QtWidgets.QWidget) -> None:
    """Install bubble-tip filter on a widget tree, skipping WebEngine / chrome."""
    global _BUBBLE, _FILTER
    if not isinstance(root, QtWidgets.QWidget):
        return
    if _skip_bubble_host(root):
        return
    if _BUBBLE is None:
        _BUBBLE = BubbleTipLabel()
    if _FILTER is None:
        _FILTER = _BubbleTipFilter(_BUBBLE)
    root.installEventFilter(_FILTER)
    for child in root.findChildren(QtWidgets.QWidget):
        if not _skip_bubble_host(child):
            child.installEventFilter(_FILTER)
