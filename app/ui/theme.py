from __future__ import annotations

import os
import sys
from typing import TYPE_CHECKING

if TYPE_CHECKING:
    from PySide6.QtWidgets import QApplication


class Colors:
    canvas = "#F5F6F8"
    card = "#FFFFFF"
    sidebar = "#ECEEF2"
    text = "#111827"
    text_muted = "#6B7280"
    border = "#E5E7EB"
    border_strong = "#111827"
    primary = "#2563EB"
    primary_hover = "#1D4ED8"
    success = "#16A34A"
    success_bg = "#EAF8F1"
    danger = "#DC2626"
    danger_bg = "#FDEEEE"
    warn = "#9A5B1E"
    warn_bg = "#FFF4E8"
    nav_hover = "#E4E7EC"
    nav_selected = "#FFFFFF"


class Radii:
    sm = 8
    md = 10
    lg = 12
    pill = 16


class Spaces:
    xs = 4
    sm = 8
    md = 16
    lg = 24


class TypeScale:
    """Font sizes in px — see docs/DESKTOP_UI_SPEC.md §4."""

    page_title = 18
    section = 14
    body = 13
    caption = 12
    price = 14


# Canonical button objectNames — same as login dialog / shell (app.qss)
BTN_PRIMARY = "primaryBtn"
BTN_GHOST = "ghostBtn"
BTN_DANGER_OUTLINE = "dangerBtn"
# Store plaza / side rail
STORE_PLAZA_SEARCH = "storePlazaSearch"
STORE_CATEGORY_BAR = "storeCategoryBar"
STORE_APP_CARD = "storeAppCard"
STORE_CARD_ICON = "storeCardIcon"
APPS_SIDE_RAIL = "appsSideRail"
APPS_NAV_LIST = "appsNavList"
APPS_HOT_LIST = "appsHotList"
APPS_HOT_ROW = "appsHotRow"
APPS_HOT_TITLE = "appsHotTitle"
APPS_HOT_SUB = "appsHotSub"


def _theme_dir() -> str:
    return os.path.dirname(os.path.abspath(__file__))


def load_stylesheet() -> str:
    candidates = [
        os.path.join(_theme_dir(), "app.qss"),
    ]
    # PyInstaller: datas map app/ui/app.qss → ui/app.qss beside extracted modules
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        candidates.append(os.path.join(meipass, "ui", "app.qss"))
        candidates.append(os.path.join(meipass, "app", "ui", "app.qss"))
    for path in candidates:
        try:
            if os.path.isfile(path):
                with open(path, encoding="utf-8") as f:
                    return f.read()
        except OSError:
            continue
    return ""


def apply_app_theme(app: "QApplication") -> None:
    qss = load_stylesheet()
    if not qss:
        return
    try:
        from platform_paths import mono_font_stack, ui_font_stack

        ui = ui_font_stack()
        mono = mono_font_stack()
        # Inject OS font stacks without rewriting the whole QSS file.
        qss = (
            f"QWidget {{ font-family: {ui}; }}\n"
            + qss.replace(
                'font-family: Consolas, "Cascadia Mono", "Courier New", monospace;',
                f"font-family: {mono};",
            )
        )
    except Exception:
        pass
    app.setStyleSheet(qss)
