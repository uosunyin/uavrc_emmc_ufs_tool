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

# ---- 好友与分享（app.qss「好友与分享」节；见 docs/DESKTOP_UI_SPEC.md §13）----
FRIENDS_ROOT = "friendsRoot"
PAGE_TITLE = "pageTitle"
PAGE_DESC = "pageDesc"
FRIEND_PANE_CARD = "friendPaneCard"
FRIEND_PANE_DIVIDER = "friendPaneDivider"
FRIEND_ROW = "friendRow"
FRIEND_ROW_NAME = "friendRowName"
FRIEND_ROW_PREVIEW = "friendRowPreview"
FRIEND_ROW_TIME = "friendRowTime"
FRIEND_UNREAD_BADGE = "friendUnreadBadge"
FRIEND_REQUEST_CARD = "friendRequestCard"
FRIEND_REQUEST_NAME = "friendRequestName"
FRIEND_REQUEST_META = "friendRequestMeta"
FRIEND_SEARCH = "friendSearch"
SEG_TABS = "segTabs"
SEG_TAB = "segTab"
PANE_SECTION_TITLE = "paneSectionTitle"
PANE_FIELD_LABEL = "paneFieldLabel"
PANE_FIELD_VALUE = "paneFieldValue"
PANE_EMPTY_HINT = "paneEmptyHint"
PANE_SCROLL = "paneScroll"
CHAT_HEADER = "chatHeader"
CHAT_PEER_NAME = "chatPeerName"
CHAT_PEER_STATE = "chatPeerState"
CHAT_SCROLL_BODY = "chatScrollBody"
CHAT_INPUT_WRAP = "chatInputWrap"
MSG_BUBBLE_ME = "msgBubbleMe"
MSG_BUBBLE_PEER = "msgBubblePeer"
MSG_SENDER_NAME = "msgSenderName"
MSG_TIME = "msgTime"
MSG_DAY_SEPARATOR = "msgDaySeparator"
MSG_RECALLED = "msgRecalled"
MSG_NEW_TAG = "msgNewTag"
CHAT_STATUS_PILL = "chatStatusPill"
CHAT_NEW_BADGE = "chatNewBadge"
BTN_SEND = "sendBtn"
SHARE_CARD = "shareCard"
SHARE_CARD_MINE = "shareCardMine"
SHARE_CARD_TITLE = "shareCardTitle"
SHARE_CARD_META = "shareCardMeta"
SHARE_CARD_LINK = "shareCardLink"
CLOUD_TABLE = "cloudTable"
FORM_LABEL = "formLabel"
FORM_HINT = "formHint"
FORM_INPUT = "formInput"
DANGER_TEXT_BTN = "dangerTextBtn"
FRIEND_SPLITTER = "friendSplitter"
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
