"""Busy/wait override cursor.

macOS 15 (Sequoia) CoreGraphics rejects Qt pixmap cursors
(QImage::toCGImage → CGImageCreate → verify_image_parameters / SIGSEGV),
including Qt's stock WaitCursor and a self-drawn ARGB32 bitmap.
Wait/Busy are remapped to ArrowCursor (NSCursor, no CGImage).
"""

from __future__ import annotations

import sys
from typing import Any

from PySide6 import QtCore, QtGui, QtWidgets

_INSTALLED = False


def _wait_shapes() -> tuple:
    wait = QtCore.Qt.CursorShape.WaitCursor
    busy = QtCore.Qt.CursorShape.BusyCursor
    extra = []
    legacy = getattr(QtCore.Qt, "WaitCursor", None)
    if legacy is not None and legacy is not wait:
        extra.append(legacy)
    return (wait, busy, *extra)


def _cursor_shape(cursor: Any) -> Any:
    if isinstance(cursor, QtCore.Qt.CursorShape):
        return cursor
    if isinstance(cursor, int):
        try:
            return QtCore.Qt.CursorShape(cursor)
        except (ValueError, TypeError):
            return None
    try:
        return cursor.shape()
    except Exception:
        return None


def remap_wait_cursor(cursor: Any) -> Any:
    if sys.platform != "darwin":
        return cursor
    if _cursor_shape(cursor) in _wait_shapes():
        return QtGui.QCursor(QtCore.Qt.CursorShape.ArrowCursor)
    return cursor


def install_macos_wait_cursor_guard() -> None:
    """Rewrite Q*Application.setOverrideCursor so Wait/Busy never use a pixmap."""
    global _INSTALLED
    if sys.platform != "darwin" or _INSTALLED:
        return
    orig = QtGui.QGuiApplication.setOverrideCursor

    def _set(cursor: Any) -> None:
        orig(remap_wait_cursor(cursor))

    QtGui.QGuiApplication.setOverrideCursor = staticmethod(_set)  # type: ignore[method-assign]
    QtWidgets.QApplication.setOverrideCursor = staticmethod(_set)  # type: ignore[method-assign]
    _INSTALLED = True
