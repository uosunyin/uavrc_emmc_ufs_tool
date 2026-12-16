"""好友页（三栏）：左会话列表 / 中聊天 / 右好友详情，右上分段切到云端数据。

设计与间距遵循 ``docs/DESKTOP_UI_SPEC.md`` §13：

- 栏宽 264 / 自适应（最小 360）/ 240（可折叠）
- 栏间只用 1px ``#E5E7EB`` 竖线，不加阴影不加栏间距
- 会话行高 56，选中 ``#EFF6FF`` 铺底（不用主色填满）
- 按钮只用 ``primaryBtn`` / ``ghostBtn`` / ``dangerBtn`` / ``dangerTextBtn``
- 间距只用 4 / 8 / 12 / 16 四档

文案中英成对；切换语言由宿主调用 ``retranslate()`` 重建静态文字。
"""
from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Optional

from PySide6 import QtCore, QtWidgets

from ui import theme
from ui.chat_components import Avatar, ChatInputBar, MessageBubble
from ui.chat_view import ChatView
from ui.chat_share import (
    pick_cloud_for_share,
    pick_device_for_share,
    resolve_entity_names,
    share_extra_for,
    share_row_from_payload,
)
from ui.icons import nav_icon
from ui.peer_status import PRESENCE_TEXT, STATUS_TEXT, status_text
from ui.msg_api import api_request as _api_request
from ui.msg_api import normalize_messages, resolve_peer
from ui.msg_api import run_thread as _run_thread

# 间距档位：只允许这四档
GAP_XS = 4
GAP_SM = 8
GAP_MD = 12
GAP_LG = 16

LEFT_PANE_W = 264
RIGHT_PANE_W = 240
CHAT_MIN_W = 360
ROW_H = 56


def _make_divider(horizontal: bool = False) -> QtWidgets.QFrame:
    """1px 分隔线。

    ``horizontal=False``：三栏之间的**竖线**（固定宽 1）。
    ``horizontal=True``：栏内区块之间的**横线**（固定高 1、横向铺满）。
    以前只有竖线版本，却也被插进详情栏的垂直布局，于是「横线」实际是 1px 宽的竖条，
    在界面上几乎看不见。
    """
    line = QtWidgets.QFrame()
    line.setObjectName(theme.FRIEND_PANE_DIVIDER)
    line.setProperty("orient", "h" if horizontal else "v")
    line.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    if horizontal:
        line.setFixedHeight(1)
        line.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
    else:
        line.setFixedWidth(1)
        line.setSizePolicy(QtWidgets.QSizePolicy.Policy.Fixed, QtWidgets.QSizePolicy.Policy.Expanding)
    return line


def _seg_tabs(
    options: List[tuple], *, on_change: Callable[[str], None], t_zh: bool
) -> QtWidgets.QWidget:
    """分段切换：灰底胶囊 + 选中白底深边；返回控件带 ``set_active(key)``。"""
    wrap = QtWidgets.QWidget()
    wrap.setObjectName(theme.SEG_TABS)
    lay = QtWidgets.QHBoxLayout(wrap)
    lay.setContentsMargins(GAP_XS, GAP_XS, GAP_XS, GAP_XS)
    lay.setSpacing(0)
    buttons: Dict[str, QtWidgets.QPushButton] = {}
    for key, label in options:
        btn = QtWidgets.QPushButton(label)
        btn.setObjectName(theme.SEG_TAB)
        btn.setProperty("active", "false")
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn.clicked.connect(lambda _=False, k=key: on_change(k))
        lay.addWidget(btn)
        buttons[key] = btn

    def set_active(active_key: str) -> None:
        for key, btn in buttons.items():
            btn.setProperty("active", "true" if key == active_key else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)

    wrap.set_active = set_active  # type: ignore[attr-defined]
    wrap.buttons = buttons  # type: ignore[attr-defined]
    return wrap


def _section_title(text: str) -> QtWidgets.QLabel:
    lbl = QtWidgets.QLabel(text)
    lbl.setObjectName(theme.PANE_SECTION_TITLE)
    return lbl


def _field_row(label: str, value: str) -> QtWidgets.QWidget:
    row = QtWidgets.QWidget()
    lay = QtWidgets.QHBoxLayout(row)
    lay.setContentsMargins(0, 0, 0, 0)
    lay.setSpacing(GAP_SM)
    l = QtWidgets.QLabel(label)
    l.setObjectName(theme.PANE_FIELD_LABEL)
    l.setMinimumWidth(56)
    v = QtWidgets.QLabel(value or "—")
    v.setObjectName(theme.PANE_FIELD_VALUE)
    v.setWordWrap(True)
    v.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
    lay.addWidget(l, 0, QtCore.Qt.AlignmentFlag.AlignTop)
    lay.addWidget(v, 1)
    return row


def _empty_hint(text: str, parent: Optional[QtWidgets.QWidget] = None) -> QtWidgets.QWidget:
    """空态：图标 40 + 文案 13 muted，居中，上下留白 32。

    返回的容器带 ``text_label`` 属性：文案标签是第二个 QLabel（第一个是图标），
    切语言时按属性取，避免用 findChildren 误改到图标。
    """
    w = QtWidgets.QWidget(parent)
    lay = QtWidgets.QVBoxLayout(w)
    lay.setContentsMargins(GAP_LG, 32, GAP_LG, 32)
    lay.setSpacing(GAP_MD)
    # 这里不能用 lay.setAlignment(AlignCenter)：那会把子控件压到 sizeHint 宽度，
    # 而带 wordWrap 的 QLabel 的 sizeHint 很窄，文案就被从中间折成两行。
    # 改成上下 stretch 撑开、文字标签吃满宽度后自己居中。
    lay.addStretch(1)
    icon = QtWidgets.QLabel()
    icon.setPixmap(nav_icon("friends", size=40).pixmap(40, 40))
    icon.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    lay.addWidget(icon, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
    lbl = QtWidgets.QLabel(text)
    lbl.setObjectName(theme.PANE_EMPTY_HINT)
    lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
    lbl.setWordWrap(True)
    lay.addWidget(lbl, 0)
    lay.addStretch(1)
    w.text_label = lbl  # type: ignore[attr-defined]
    return w


def _is_zh(t_fn: Callable[[str, str], str]) -> bool:
    """通过翻译函数自检判断当前语言，避免再传一个 lang 回调。"""
    try:
        return t_fn("是", "yes") == "是"
    except Exception:
        return True


# 后端 status 枚举 → 界面文案。后端把内部状态直接回给前端，
# 之前会话头把 "accepted" 原样显示在中文界面里，这里统一收口。
#
# 注意：``accepted`` 只代表「好友关系已成立」，不代表人在线。
# 把它映射成「在线」等于换了个说法的假绿点，真正的在线与否一律看 ``presence``。
# 映射表本体在 ui/peer_status.py：friends_page 与 chat_view 互相不能 import，
# 只有放到第三个模块才能共用同一份文案。
_STATUS_TEXT = STATUS_TEXT

# presence → 会话头副标题。offline 不显示具体时间，只说「离线」。
_PRESENCE_TEXT = PRESENCE_TEXT


def _status_text(t_fn: Callable[[str, str], str], peer: dict) -> str:
    """把 peer 的 presence / status 折成一行副标题（实现见 ui/peer_status.py）。"""
    return status_text(t_fn, peer)


class _Texts:
    """静态文案登记表：登记 ``(控件, 中文, 英文, 方式, 索引)``，切语言时整表重放。

    为什么需要：Qt 控件的文字是构造时定值，``self._t`` 换语言不会让既有文字跟着变。
    三栏里的栏标题、按钮、占位符、表头都是一次性设置的，所以留一份原值，
    ``retranslate()`` 时逐条重放——对应 `i18n-zh-en-sync.mdc` 的 ``_reg_text``。
    """

    def __init__(self) -> None:
        self._items: List[tuple] = []

    def add(self, widget, zh: str, en: str, kind: str = "text", *, index: int = -1):
        item = (widget, zh, en, kind, index)
        self._items.append(item)
        self._apply_one(item, None)
        return widget

    def apply(self, t_fn: Callable[[str, str], str]) -> None:
        for item in self._items:
            self._apply_one(item, t_fn)

    @staticmethod
    def _apply_one(item: tuple, t_fn: Optional[Callable[[str, str], str]]) -> None:
        widget, zh, en, kind, index = item
        if widget is None:
            return
        text = t_fn(zh, en) if t_fn is not None else zh
        try:
            if kind == "text":
                widget.setText(text)
            elif kind == "placeholder":
                widget.setPlaceholderText(text)
            elif kind == "tooltip":
                widget.setToolTip(text)
            elif kind == "header":
                widget.setHorizontalHeaderItem(index, QtWidgets.QTableWidgetItem(text))
        except RuntimeError:
            pass  # 控件已 deleteLater


def _fmt_bytes(n: int) -> str:
    size = float(n or 0)
    if size <= 0:
        return "—"
    if size < 1024:
        return f"{int(size)} B"
    if size < 1024 * 1024:
        return f"{size / 1024:.1f} KB"
    if size < 1024 ** 3:
        return f"{size / 1024 / 1024:.1f} MB"
    return f"{size / 1024 ** 3:.2f} GB"


def _derive_transfers(messages: List[dict], *, limit: int = 6) -> List[dict]:
    """从会话消息里派生「最近传输」行。

    后端 ``/friends`` 从来就不给 ``transfers`` 字段，右栏那块因此恒空。
    真正能反映「传过什么」的只有会话消息本身：筛出 file / share_archive /
    share_link，按时间倒序取前 ``limit`` 条，折叠成右栏要的 ``{kind, title,
    size_text, created_at, direction}``。

    ``direction`` 用来区分「我发的 / 对方发的」，右栏据此显示小箭头。
    """
    out: List[dict] = []
    for msg in messages or []:
        if not isinstance(msg, dict):
            continue
        kind = str(msg.get("kind") or "").strip().lower()
        if kind == "share_file":
            kind = "file"
        if kind not in {"file", "share_archive", "share_link"}:
            continue
        extra = msg.get("extra") if isinstance(msg.get("extra"), dict) else {}
        title = (
            str(extra.get("title") or "").strip()
            or str(msg.get("body") or "").strip()
            or str(msg.get("file_ref") or "").strip()
        )
        size = int(extra.get("total_bytes") or 0)
        out.append(
            {
                "kind": kind,
                "title": title or "—",
                "size_text": _fmt_bytes(size) if size else "",
                "created_at": str(msg.get("created_at") or ""),
                "direction": str(msg.get("direction") or ""),
                "file_ref": str(msg.get("file_ref") or ""),
            }
        )
    out.sort(key=lambda r: r.get("created_at") or "", reverse=True)
    return out[:limit]


def _vault_rows(data: dict) -> List[dict]:
    """把 ``/user/cloud/vault`` 或 ``/messages/shares`` 的 ``items`` 归一成表格行。

    两个接口的字段不同：
    - vault：``{ref_id, entity_id, display_name, logical_path, created_at, object:{size_bytes}}``
    - shares：``{ref_id, kind, entity_id, title, size_bytes, shared_by_email, created_at}``

    ``entity_id`` 一律带上：表格要显示「所属设备档案」，没有就留空。
    """
    rows: List[dict] = []
    for it in (data.get("items") or []):
        if not isinstance(it, dict):
            continue
        obj = it.get("object") if isinstance(it.get("object"), dict) else {}
        ref_id = str(it.get("ref_id") or obj.get("object_id") or "")
        title = str(it.get("title") or it.get("display_name") or it.get("logical_path") or ref_id or "—")
        size = int(it.get("size_bytes") or obj.get("size_bytes") or 0)
        sender = str(it.get("shared_by_email") or it.get("shared_by") or "")
        rows.append(
            {
                "ref_id": ref_id,
                "kind": str(it.get("kind") or "file"),
                "entity_id": str(it.get("entity_id") or ""),
                "title": title,
                "size_text": _fmt_bytes(size),
                "shared_by": sender,
                "created_at": str(it.get("created_at") or ""),
                "raw": it,
            }
        )
    return rows


# ============================================================================
# 左栏：搜索 + 邀请 + 好友请求 + 会话列表
# ============================================================================

class _FriendRow(QtWidgets.QFrame):
    """会话行：头像 + 名称/预览 + 时间 + 未读角标（高 56）。"""

    clicked = QtCore.Signal(dict)
    double_clicked = QtCore.Signal(dict)
    detach_requested = QtCore.Signal(dict)

    # 横向拖动多少像素算「拖出去」：太小会和普通点选/轻微抖动混淆。
    DRAG_DETACH_PX = 40

    def __init__(self, payload: dict, *, t_zh: bool, avatar_fn=None, parent=None) -> None:
        super().__init__(parent)
        self._payload = payload or {}
        self._t_zh = t_zh
        self._press_x: Optional[int] = None
        self._drag_fired = False
        self.setObjectName(theme.FRIEND_ROW)
        self.setProperty("selected", "false")
        self.setProperty("hover", "false")
        self.setFixedHeight(ROW_H)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(GAP_SM, GAP_SM, GAP_SM, GAP_SM)
        lay.setSpacing(GAP_SM)

        email = str(self._payload.get("peer_email") or self._payload.get("peer_id") or "?")
        self._avatar = Avatar(email[:1].upper() or "?", size=36)
        # presence 由后端推导；缺省时不画点（以前兜底 online 会让每个头像恒亮绿点）
        self._avatar.set_presence(str(self._payload.get("presence") or ""))
        _apply_avatar(self._avatar, str(self._payload.get("avatar_url") or ""), avatar_fn)
        lay.addWidget(self._avatar, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)

        text_box = QtWidgets.QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(2)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(GAP_XS)
        self._name = QtWidgets.QLabel(self.display_name())
        self._name.setObjectName(theme.FRIEND_ROW_NAME)
        top.addWidget(self._name, 1)
        self._time = QtWidgets.QLabel(str(self._payload.get("last_at_text") or ""))
        self._time.setObjectName(theme.FRIEND_ROW_TIME)
        top.addWidget(self._time, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        text_box.addLayout(top)

        bottom = QtWidgets.QHBoxLayout()
        bottom.setContentsMargins(0, 0, 0, 0)
        bottom.setSpacing(GAP_XS)
        self._preview = QtWidgets.QLabel(self._preview_text())
        self._preview.setObjectName(theme.FRIEND_ROW_PREVIEW)
        bottom.addWidget(self._preview, 1)
        self._badge = QtWidgets.QLabel("")
        self._badge.setObjectName(theme.FRIEND_UNREAD_BADGE)
        self._badge.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._badge.setVisible(False)
        bottom.addWidget(self._badge, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        text_box.addLayout(bottom)

        lay.addLayout(text_box, 1)
        self.set_unread(int(self._payload.get("unread") or 0))

    def display_name(self) -> str:
        remark = str(self._payload.get("remark") or "").strip()
        if remark:
            return remark
        name = str(self._payload.get("display_name") or "").strip()
        if name:
            return name
        return str(self._payload.get("peer_email") or self._payload.get("peer_id") or "?")

    def _preview_text(self) -> str:
        kind = str(self._payload.get("last_kind") or "")
        body = str(self._payload.get("last_body") or "")
        if kind == "file":
            return f"{'文件' if self._t_zh else 'File'}: {body}" if body else (
                "文件" if self._t_zh else "File"
            )
        if kind == "share_archive":
            return "分享了项目档案" if self._t_zh else "Shared a project archive"
        if kind == "share_link":
            return "分享了链接" if self._t_zh else "Shared a link"
        if body:
            return body
        # 没有最后一条消息时退回状态文案：不能原样吐 accepted / pending 这类枚举
        status = str(self._payload.get("status") or "").strip().lower()
        if status in _STATUS_TEXT:
            zh, en = _STATUS_TEXT[status]
            return zh if self._t_zh else en
        return "" if status else ("暂无消息" if self._t_zh else "No messages yet")

    def set_unread(self, n: int) -> None:
        """未读条数：预览行显示数字，头像右上角显示红点（微信式，不带数字）。"""
        n = max(0, int(n or 0))
        self._payload["unread"] = n
        self._badge.setText(str(n))
        self._badge.setVisible(n > 0)
        try:
            self._avatar.set_unread_dot(n > 0)
        except Exception:
            pass

    def set_presence(self, presence: str) -> None:
        self._avatar.set_presence(presence)

    def set_last_message(self, body: str, kind: str = "text") -> None:
        """就地更新预览行（不动选中态与滚动位置）。"""
        self._payload["last_body"] = str(body or "")
        self._payload["last_kind"] = str(kind or "text")
        # 有未读时预览行要跟着变，否则红点亮着、内容还是旧的。
        self._preview.setText(self._preview_text())

    def retranslate(self, t_zh: bool) -> None:
        """切语言时就地改预览行文字，不重建整行（保留选中与滚动位置）。"""
        self._t_zh = t_zh
        self._preview.setText(self._preview_text())

    def set_selected(self, on: bool) -> None:
        self.setProperty("selected", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def payload(self) -> dict:
        return self._payload

    def _set_hover(self, on: bool) -> None:
        self.setProperty("hover", "true" if on else "false")
        self.style().unpolish(self)
        self.style().polish(self)

    def enterEvent(self, ev) -> None:  # noqa: N802
        self._set_hover(True)
        super().enterEvent(ev)

    def leaveEvent(self, ev) -> None:  # noqa: N802
        self._set_hover(False)
        super().leaveEvent(ev)

    def mousePressEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == QtCore.Qt.MouseButton.LeftButton:
            self._press_x = int(ev.position().x())
            self._drag_fired = False
        super().mousePressEvent(ev)

    def mouseMoveEvent(self, ev) -> None:  # noqa: N802
        # 横向右拖 = 把会话「拖出来」变成独立窗口（与双击同义），
        # 拖的过程中只发一次，松手后不再重复触发单击。
        if self._press_x is not None and not self._drag_fired:
            dx = int(ev.position().x()) - self._press_x
            if dx >= self.DRAG_DETACH_PX:
                self._drag_fired = True
                self.detach_requested.emit(self._payload)
        super().mouseMoveEvent(ev)

    def mouseReleaseEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == QtCore.Qt.MouseButton.LeftButton and not self._drag_fired:
            self.clicked.emit(self._payload)
        self._press_x = None
        super().mouseReleaseEvent(ev)

    def mouseDoubleClickEvent(self, ev) -> None:  # noqa: N802
        if ev.button() == QtCore.Qt.MouseButton.LeftButton:
            self.double_clicked.emit(self._payload)
        super().mouseDoubleClickEvent(ev)


def _peer_key(payload: dict) -> str:
    return str(payload.get("peer_id") or payload.get("peer_email") or "")


def _apply_avatar(avatar: "Avatar", url: str, avatar_fn) -> None:
    """把后端给的 avatar_url 落到 Avatar 上。

    ``avatar_fn`` 由宿主提供（负责带鉴权头下载 + 本地缓存），签名是
    ``fn(url, on_loaded)``；没有图或没接回调时保持首字母，不会留空框。
    """
    u = str(url or "").strip()
    if not u:
        # 换人/换账户时清掉旧图，避免沿用上一个人的头像
        avatar.set_image(None)
        return
    if avatar_fn is None:
        return
    try:
        avatar_fn(u, avatar.set_image)
    except Exception:
        pass


class _FriendListPanel(QtWidgets.QWidget):
    """左栏 264px：搜索、添加、好友/请求分段、会话列表。"""

    friend_selected = QtCore.Signal(dict)
    friend_detach_requested = QtCore.Signal(dict)
    invite_requested = QtCore.Signal(str)
    add_friend_requested = QtCore.Signal()
    accept_requested = QtCore.Signal(str)
    decline_requested = QtCore.Signal(str)
    cancel_requested = QtCore.Signal(str)

    def __init__(self, *, t_fn: Callable[[str, str], str], avatar_fn=None, parent=None) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._zh = _is_zh(t_fn)
        self._avatar_fn = avatar_fn
        self._rows: List[_FriendRow] = []
        self._selected_key = ""
        self._query = ""
        self._requests: List[dict] = []
        self._empty_override = ""

        self.setFixedWidth(LEFT_PANE_W)
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_MD, GAP_MD, GAP_MD, GAP_MD)
        lay.setSpacing(GAP_MD)

        # 搜索 + 新增
        search_row = QtWidgets.QHBoxLayout()
        search_row.setContentsMargins(0, 0, 0, 0)
        search_row.setSpacing(GAP_SM)
        self._search = QtWidgets.QLineEdit()
        self._search.setObjectName(theme.FRIEND_SEARCH)
        self._search.setPlaceholderText(self._t("搜索好友…", "Search friends…"))
        self._search.setFixedHeight(36)
        self._search.setClearButtonEnabled(True)
        self._search.textChanged.connect(self._on_search)
        search_row.addWidget(self._search, 1)

        self._add_btn = QtWidgets.QPushButton()
        self._add_btn.setObjectName(theme.BTN_GHOST)
        self._add_btn.setIcon(nav_icon("add_friend", size=16))
        self._add_btn.setIconSize(QtCore.QSize(16, 16))
        self._add_btn.setFixedSize(36, 36)
        self._add_btn.setToolTip(self._t("按邮箱添加好友", "Add friend by email"))
        self._add_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._add_btn.clicked.connect(self.add_friend_requested.emit)
        search_row.addWidget(self._add_btn)
        lay.addLayout(search_row)

        # 分段：好友 · N / 请求 · N。
        # 以前请求卡直接插在列表上方，来一条就把整列好友往下推；
        # 现在两块互斥切换，列表位置不再随请求数量漂移。
        self._seg = _seg_tabs(
            [
                ("friends", self._seg_label("friends")),
                ("requests", self._seg_label("requests")),
            ],
            on_change=self._on_seg_changed,
            t_zh=self._zh,
        )
        self._seg.set_active("friends")  # type: ignore[attr-defined]
        lay.addWidget(self._seg)

        # 滚动区
        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName(theme.PANE_SCROLL)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QtWidgets.QWidget()
        body.setObjectName(theme.PANE_SCROLL)
        self._body_lay = QtWidgets.QVBoxLayout(body)
        self._body_lay.setContentsMargins(0, 0, 0, 0)
        self._body_lay.setSpacing(GAP_SM)

        self._stack = QtWidgets.QStackedWidget()
        self._stack.setObjectName(theme.PANE_SCROLL)

        # ---- 页 0：好友列表 ----
        self._rows_host = QtWidgets.QWidget()
        self._rows_lay = QtWidgets.QVBoxLayout(self._rows_host)
        self._rows_lay.setContentsMargins(0, 0, 0, 0)
        self._rows_lay.setSpacing(GAP_XS)
        rows_page = QtWidgets.QWidget()
        rows_page_lay = QtWidgets.QVBoxLayout(rows_page)
        rows_page_lay.setContentsMargins(0, 0, 0, 0)
        rows_page_lay.setSpacing(GAP_SM)
        rows_page_lay.addWidget(self._rows_host)
        self._empty_host = _empty_hint(self._t("还没有好友", "No friends yet"))
        self._empty_host.setVisible(False)
        rows_page_lay.addWidget(self._empty_host)
        rows_page_lay.addStretch(1)
        self._rows_page = rows_page
        self._stack.addWidget(rows_page)

        # ---- 页 1：好友请求 ----
        self._requests_host = QtWidgets.QWidget()
        self._requests_lay = QtWidgets.QVBoxLayout(self._requests_host)
        self._requests_lay.setContentsMargins(0, 0, 0, 0)
        self._requests_lay.setSpacing(GAP_SM)
        req_page = QtWidgets.QWidget()
        req_page_lay = QtWidgets.QVBoxLayout(req_page)
        req_page_lay.setContentsMargins(0, 0, 0, 0)
        req_page_lay.setSpacing(GAP_SM)
        req_page_lay.addWidget(self._requests_host)
        self._requests_empty = _empty_hint(
            self._t("没有待处理的好友请求", "No pending requests")
        )
        req_page_lay.addWidget(self._requests_empty)
        req_page_lay.addStretch(1)
        self._requests_page = req_page
        self._stack.addWidget(req_page)

        self._body_lay.addWidget(self._stack)
        self._body_lay.addStretch(1)
        scroll.setWidget(body)
        lay.addWidget(scroll, 1)

        self._requests_title = _section_title(self._t("好友请求", "Friend requests"))
        self._seg_key = "friends"
        self._sync_seg_labels()

    # ----- 分段 -----
    def _seg_label(self, key: str) -> str:
        n = len(self._requests) if key == "requests" else len(self._rows)
        base = (
            self._t("好友", "Friends")
            if key == "friends"
            else self._t("请求", "Requests")
        )
        return f"{base} · {n}" if n else base

    def _sync_seg_labels(self) -> None:
        """分段文字带计数：好友 · 5 / 请求 · 2，数目为 0 时省略「· 0」。"""
        for key in ("friends", "requests"):
            btn = self._seg.buttons.get(key)  # type: ignore[attr-defined]
            if btn is not None:
                btn.setText(self._seg_label(key))

    def _on_seg_changed(self, key: str) -> None:
        self._seg_key = key
        self._seg.set_active(key)  # type: ignore[attr-defined]
        self._stack.setCurrentIndex(0 if key == "friends" else 1)
        if key == "requests":
            self._requests_empty.setVisible(not self._requests)

    def current_segment(self) -> str:
        return self._seg_key

    def show_segment(self, key: str) -> None:
        """外部（如收到好友申请）可主动切到请求页。"""
        self._on_seg_changed("requests" if key == "requests" else "friends")

    # ----- 中英切换 -----
    def retranslate(self, t_fn: Callable[[str, str], str]) -> None:
        self._t = t_fn
        self._zh = _is_zh(t_fn)
        self._search.setPlaceholderText(t_fn("搜索好友…", "Search friends…"))
        self._add_btn.setToolTip(t_fn("按邮箱添加好友", "Add friend by email"))
        # 有错误提示在显示时保留它，否则改回默认空态文案（_apply_filter 会重写）
        if not self._empty_override:
            self._empty_host.text_label.setText(t_fn("还没有好友", "No friends yet"))
        self._requests_empty.text_label.setText(
            t_fn("没有待处理的好友请求", "No pending requests")
        )
        self._apply_filter()
        self._sync_seg_labels()

        self._requests_title.setText(t_fn("好友请求", "Friend requests"))
        # 请求卡里的按钮与提示是批量生成的，重建一次最稳
        if self._requests:
            self.set_requests(self._requests)
        # 会话行的预览文字含中英文案（文件/分享），逐行就地重译
        for row in self._rows:
            row.retranslate(self._zh)

    # ----- 数据 -----
    def set_conversations(self, rows: List[dict]) -> None:
        while self._rows_lay.count():
            item = self._rows_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        self._rows = []
        merged = self._merge_friends(rows)
        for payload in merged:
            row = _FriendRow(payload, t_zh=self._zh, avatar_fn=self._avatar_fn)
            row.clicked.connect(self._on_row_clicked)
            row.double_clicked.connect(self._on_row_detach)
            row.detach_requested.connect(self._on_row_detach)
            self._rows_lay.addWidget(row)
            self._rows.append(row)
        self._apply_filter()
        self._sync_seg_labels()
        if self._selected_key:
            self.select(self._selected_key)

    def set_friends(self, friends: List[dict]) -> None:
        """好友列表（无会话的也要出现在左栏）。"""
        self.set_conversations(friends)

    @staticmethod
    def _merge_friends(rows: List[dict]) -> List[dict]:
        seen: Dict[str, dict] = {}
        for r in rows:
            key = _peer_key(r)
            if not key:
                continue
            seen.setdefault(key, r)
        return list(seen.values())

    def set_requests(self, rows: List[dict]) -> None:
        self._requests = list(rows or [])
        while self._requests_lay.count():
            item = self._requests_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        for f in rows:
            self._requests_lay.addWidget(self._make_request_card(f))
        # 空态与卡片互斥：有请求时藏空态，没请求时给一句说明
        self._requests_empty.setVisible(not rows)
        self._sync_seg_labels()

    def _make_request_card(self, f: dict) -> QtWidgets.QWidget:
        card = QtWidgets.QFrame()
        card.setObjectName(theme.FRIEND_REQUEST_CARD)
        lay = QtWidgets.QVBoxLayout(card)
        lay.setContentsMargins(GAP_SM, GAP_SM, GAP_SM, GAP_SM)
        lay.setSpacing(GAP_SM)

        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(GAP_SM)
        email = str(f.get("peer_email") or f.get("peer_id") or "?")
        display = str(f.get("remark") or f.get("display_name") or email)
        req_avatar = Avatar(display[:1].upper() or "?", size=28)
        _apply_avatar(req_avatar, str(f.get("avatar_url") or ""), self._avatar_fn)
        head.addWidget(req_avatar)
        who = QtWidgets.QVBoxLayout()
        who.setContentsMargins(0, 0, 0, 0)
        who.setSpacing(0)
        name = QtWidgets.QLabel(display)
        name.setObjectName(theme.FRIEND_REQUEST_NAME)
        who.addWidget(name)
        # 第二行给邮箱：同名好友不会认错人
        meta_text = email if display != email else str(f.get("created_at") or "")[:10]
        meta = QtWidgets.QLabel(meta_text)
        meta.setObjectName(theme.FRIEND_REQUEST_META)
        who.addWidget(meta)
        head.addLayout(who, 1)
        lay.addLayout(head)

        fid = str(f.get("id") or f.get("friendship_id") or "")
        raw_status = str(f.get("status") or "").lower()
        # 谁在等谁，由后端给的 incoming 决定，不能再靠 status 猜：
        #   incoming=True  → 等我处理（接受 / 拒绝）
        #   incoming=False → 我发的，等对方（可以撤回）
        # 后端没给 incoming 时退回 status 推断。
        if "incoming" in f:
            incoming = bool(f.get("incoming"))
        else:
            incoming = raw_status in {"invited", "incoming"}
        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(GAP_XS)
        if incoming:
            ok = QtWidgets.QPushButton(self._t("接受", "Accept"))
            ok.setObjectName(theme.BTN_PRIMARY)
            ok.setFixedHeight(28)
            ok.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            ok.clicked.connect(lambda _=False, x=fid: self.accept_requested.emit(x))
            btns.addWidget(ok)
            no = QtWidgets.QPushButton(self._t("拒绝", "Decline"))
            no.setObjectName(theme.BTN_GHOST)
            no.setFixedHeight(28)
            no.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            no.clicked.connect(lambda _=False, x=fid: self.decline_requested.emit(x))
            btns.addWidget(no)
        else:
            # 我发出去的申请：状态说明 + 撤回。没有撤回入口时，发错了只能等对方处理。
            hint = QtWidgets.QLabel(self._t("等待对方接受", "Waiting for acceptance"))
            hint.setObjectName(theme.FRIEND_REQUEST_META)
            btns.addWidget(hint)
            cancel = QtWidgets.QPushButton(self._t("撤回", "Withdraw"))
            cancel.setObjectName(theme.BTN_GHOST)
            cancel.setFixedHeight(28)
            cancel.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            cancel.clicked.connect(lambda _=False, x=fid: self.cancel_requested.emit(x))
            btns.addWidget(cancel)
        btns.addStretch(1)
        lay.addLayout(btns)
        return card

    def select(self, key: str) -> None:
        self._selected_key = key or ""
        for row in self._rows:
            row.set_selected(_peer_key(row.payload()) == self._selected_key)

    def update_unread(self, peer_key: str, n: int) -> None:
        for row in self._rows:
            if _peer_key(row.payload()) == peer_key:
                row.set_unread(n)

    def bump_unread(self, peer_key: str, delta: int = 1) -> int:
        """未读 +delta（SSE 新消息用），返回新的条数。

        以前直接 ``update_unread(peer, 1)``：第二条消息来了还是显示 1，
        而且刷新一次就被服务端覆盖回去。
        """
        for row in self._rows:
            if _peer_key(row.payload()) == peer_key:
                n = max(0, int(row.payload().get("unread") or 0) + int(delta))
                row.set_unread(n)
                return n
        return max(0, int(delta))

    def update_preview(self, peer_key: str, body: str, kind: str = "text") -> None:
        """左栏预览即时更新（收到/发出消息时），不用整表刷新。"""
        for row in self._rows:
            if _peer_key(row.payload()) == peer_key:
                row.set_last_message(body, kind)

    def set_presence(self, peer_key: str, presence: str) -> None:
        """好友行的状态点即时更新（SSE presence 事件）。"""
        for row in self._rows:
            if _peer_key(row.payload()) == peer_key:
                row.payload()["presence"] = presence
                row.set_presence(presence)

    def selected_key(self) -> str:
        return self._selected_key

    # ----- 内部 -----
    def _on_row_clicked(self, payload: dict) -> None:
        self.select(_peer_key(payload))
        self.friend_selected.emit(payload)

    def _on_row_detach(self, payload: dict) -> None:
        """双击 / 横向拖动：先选中，再请求弹出独立窗口。"""
        self.select(_peer_key(payload))
        self.friend_selected.emit(payload)
        self.friend_detach_requested.emit(payload)

    def _on_search(self, text: str) -> None:
        self._query = (text or "").strip().lower()
        self._apply_filter()

    def show_empty_hint(self, text: str) -> None:
        """外部（页面加载失败）改写左栏空态文案。"""
        self._empty_override = text
        self._apply_filter()

    def _apply_filter(self) -> None:
        any_visible = False
        for row in self._rows:
            hay = " ".join(
                str(row.payload().get(k) or "")
                for k in ("peer_email", "peer_id", "display_name", "remark")
            ).lower()
            visible = (not self._query) or (self._query in hay)
            row.setVisible(visible)
            any_visible = any_visible or visible
        # 两种空态分开说：真的没有好友 vs 搜索没命中；
        # 后者以前也写「还没有好友」，会让用户以为好友都没了
        if not self._rows:
            self._empty_host.text_label.setText(
                self._empty_override or self._t("还没有好友", "No friends yet")
            )
            self._empty_host.setVisible(True)
        elif not any_visible:
            self._empty_host.text_label.setText(
                self._t("没有匹配的好友", "No matching friends")
            )
            self._empty_host.setVisible(True)
        else:
            self._empty_host.setVisible(False)


# ============================================================================
# 加好友弹层：邮箱探测 + 三态结果卡片
# ============================================================================

class _AddFriendDialog(QtWidgets.QDialog):
    """按邮箱加好友：先探测再下单，三态结果摆在弹层里。

    为什么要弹层而不是左栏内联输入框：内联只能显示「发送了」，
    无法告诉用户「这已经是你的好友」或「对方已经申请过你」，
    而这三种情况在真实使用里都不罕见，混淆一次就多发一条无效申请。

    探测走 ``/friends/probe``（``probe_fn``）；发给宿主的提交动作由
    ``invite_requested`` 信号带出，宿主负责真正调用 ``/friends/invite``。
    """

    invite_requested = QtCore.Signal(str)

    def __init__(
        self,
        *,
        t_fn: Callable[[str, str], str],
        probe_fn: Optional[Callable[[str], None]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._probe_fn = probe_fn
        self._state = "idle"
        self._probe_token = 0
        self.setModal(True)
        self.setWindowTitle(self._t("添加好友", "Add friend"))
        self.setFixedWidth(400)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        self._title = QtWidgets.QLabel(self._t("按邮箱添加好友", "Add a friend by email"))
        self._title.setObjectName(theme.PAGE_TITLE)
        lay.addWidget(self._title)

        self._desc = QtWidgets.QLabel(
            self._t(
                "输入对方注册用的邮箱，我们会先确认关系再发送申请。",
                "Enter the email they signed up with; we check the relationship before sending.",
            )
        )
        self._desc.setObjectName(theme.PAGE_DESC)
        self._desc.setWordWrap(True)
        lay.addWidget(self._desc)

        self._input = QtWidgets.QLineEdit()
        self._input.setObjectName(theme.FORM_INPUT)
        self._input.setPlaceholderText(self._t("对方邮箱", "Their email"))
        self._input.setFixedHeight(36)
        self._input.textChanged.connect(self._on_text_changed)
        self._input.returnPressed.connect(self._on_primary)
        lay.addWidget(self._input)

        # 结果卡：默认隐藏，探测/提交后有结论才出现
        self._card = QtWidgets.QFrame()
        self._card.setObjectName(theme.FRIEND_REQUEST_CARD)
        card_lay = QtWidgets.QVBoxLayout(self._card)
        card_lay.setContentsMargins(GAP_MD, GAP_MD, GAP_MD, GAP_MD)
        card_lay.setSpacing(GAP_XS)
        self._card_title = QtWidgets.QLabel("")
        self._card_title.setObjectName(theme.FRIEND_REQUEST_NAME)
        self._card_title.setWordWrap(True)
        card_lay.addWidget(self._card_title)
        self._card_meta = QtWidgets.QLabel("")
        self._card_meta.setObjectName(theme.FRIEND_REQUEST_META)
        self._card_meta.setWordWrap(True)
        card_lay.addWidget(self._card_meta)
        self._card.setVisible(False)
        lay.addWidget(self._card)

        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(GAP_SM)
        btns.addStretch(1)
        self._cancel_btn = QtWidgets.QPushButton(self._t("取消", "Cancel"))
        self._cancel_btn.setObjectName(theme.BTN_GHOST)
        self._cancel_btn.setFixedHeight(32)
        self._cancel_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._cancel_btn.clicked.connect(self.reject)
        btns.addWidget(self._cancel_btn)
        self._primary_btn = QtWidgets.QPushButton(self._t("发送申请", "Send request"))
        self._primary_btn.setObjectName(theme.BTN_PRIMARY)
        self._primary_btn.setFixedHeight(32)
        self._primary_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._primary_btn.setEnabled(False)
        self._primary_btn.clicked.connect(self._on_primary)
        btns.addWidget(self._primary_btn)
        lay.addLayout(btns)

    # ----- 对外 -----
    def email(self) -> str:
        return self._input.text().strip().lower()

    def set_state(self, state: str, *, detail: str = "") -> None:
        """渲染三态：addable / request_sent / already_friend / incoming / blocked / not_found。

        ``detail`` 是后端回来的补充信息（显示名、邮箱等），只用于副行。
        """
        self._state = state
        title = ""
        meta = detail
        enabled = False
        primary = self._t("发送申请", "Send request")
        if state == "probing":
            title = self._t("正在查询…", "Looking up…")
        elif state == "addable":
            title = self._t("可以添加为好友", "You can add this person")
            enabled = True
        elif state == "request_sent":
            title = self._t("申请已发送，等待对方接受", "Request sent, waiting for acceptance")
            primary = self._t("重新发送", "Resend")
            enabled = True
            meta = meta or self._t("对方还没处理你的申请。", "They have not responded yet.")
        elif state == "incoming":
            title = self._t("对方已向你发送申请", "They already sent you a request")
            meta = meta or self._t(
                "请在左侧「请求」分段里接受。", "Accept it under Requests on the left."
            )
        elif state == "already_friend":
            title = self._t("已经是好友了", "Already friends")
            meta = meta or self._t("在左侧列表里直接聊天即可。", "Just pick them on the left.")
        elif state == "blocked":
            title = self._t("该好友已被你拉黑", "You blocked this friend")
            meta = meta or self._t("请先解除拉黑再添加。", "Unblock them first.")
        elif state == "self":
            title = self._t("这是你自己的邮箱", "That is your own email")
        elif state == "not_found":
            title = self._t("该邮箱还没有注册", "This email is not registered")
            meta = meta or self._t(
                "请确认对方用的是注册账号的邮箱。", "Ask them which email they signed up with."
            )
        else:
            title = self._t("请输入有效的邮箱地址", "Enter a valid email address")

        self._card_title.setText(title)
        self._card_meta.setText(meta or "")
        self._card_meta.setVisible(bool(meta))
        self._card.setVisible(True)
        self._primary_btn.setText(primary)
        self._primary_btn.setEnabled(enabled and "@" in self.email())

    def retranslate(self, t_fn: Callable[[str, str], str]) -> None:
        self._t = t_fn
        self.setWindowTitle(t_fn("添加好友", "Add friend"))
        self._title.setText(t_fn("按邮箱添加好友", "Add a friend by email"))
        self._desc.setText(
            t_fn(
                "输入对方注册用的邮箱，我们会先确认关系再发送申请。",
                "Enter the email they signed up with; we check the relationship before sending.",
            )
        )
        self._input.setPlaceholderText(t_fn("对方邮箱", "Their email"))
        self._cancel_btn.setText(t_fn("取消", "Cancel"))
        self.set_state(self._state)

    # ----- 内部 -----
    def _on_text_changed(self, text: str) -> None:
        valid = "@" in (text or "") and "." in (text or "").split("@")[-1]
        self._primary_btn.setEnabled(valid and self._state in {"idle", "addable", "request_sent"})
        if not valid:
            self._card.setVisible(False)
            self._state = "idle"
            return
        self._request_probe()

    def _request_probe(self) -> None:
        if self._probe_fn is None:
            return
        self._probe_token += 1
        self.set_state("probing")
        self._primary_btn.setEnabled(False)
        self._probe_fn(self.email())

    def on_probe_result(self, state: str, detail: str = "") -> None:
        """宿主拿到 ``/friends/probe`` 结果后回调。"""
        self.set_state(state, detail=detail)

    def _on_primary(self) -> None:
        email = self.email()
        if "@" not in email:
            return
        self.invite_requested.emit(email)
        self.set_state("request_sent")


# ============================================================================
# 分享收件人弹层：一次选多位好友
# ============================================================================

class _ShareTargetsDialog(QtWidgets.QDialog):
    """把云端对象发给谁：勾选列表，默认选中当前会话好友。

    以前用 ``QInputDialog.getItem`` 单选，发给第二个人就得重走一遍选对象流程；
    群发镜像给同组同事是常见动作，所以改成一次勾多位。
    """

    def __init__(
        self,
        *,
        t_fn: Callable[[str, str], str],
        peers: List[dict],
        preselected: str = "",
        object_title: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._peers = list(peers or [])
        self.setModal(True)
        self.setWindowTitle(self._t("选择好友", "Choose friends"))
        self.setFixedWidth(400)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        title = QtWidgets.QLabel(self._t("分享给谁", "Share with"))
        title.setObjectName(theme.PAGE_TITLE)
        lay.addWidget(title)

        desc_text = self._t("勾选一位或多位好友，一次发送", "Pick one or more friends to send in one go")
        if object_title:
            desc_text = f"{object_title} · {desc_text}"
        self._desc = QtWidgets.QLabel(desc_text)
        self._desc.setObjectName(theme.PAGE_DESC)
        self._desc.setWordWrap(True)
        lay.addWidget(self._desc)

        self._list = QtWidgets.QListWidget()
        self._list.setObjectName(theme.CLOUD_TABLE)
        self._list.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.NoSelection
        )
        for p in self._peers:
            key = _peer_key(p)
            label = str(p.get("remark") or p.get("display_name") or p.get("peer_email") or key)
            item = QtWidgets.QListWidgetItem(label)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, key)
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(
                QtCore.Qt.CheckState.Checked
                if key and key == preselected
                else QtCore.Qt.CheckState.Unchecked
            )
            self._list.addItem(item)
        self._list.setFixedHeight(200)
        lay.addWidget(self._list)

        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(GAP_SM)
        self._count = QtWidgets.QLabel("")
        self._count.setObjectName(theme.PANE_EMPTY_HINT)
        btns.addWidget(self._count, 1)
        cancel = QtWidgets.QPushButton(self._t("取消", "Cancel"))
        cancel.setObjectName(theme.BTN_GHOST)
        cancel.setFixedHeight(32)
        cancel.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        self._ok = QtWidgets.QPushButton(self._t("发送", "Send"))
        self._ok.setObjectName(theme.BTN_PRIMARY)
        self._ok.setFixedHeight(32)
        self._ok.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._ok.clicked.connect(self.accept)
        btns.addWidget(self._ok)
        lay.addLayout(btns)

        self._list.itemChanged.connect(lambda _i: self._refresh_count())
        self._refresh_count()

    def _refresh_count(self) -> None:
        n = len(self.selected_keys())
        self._count.setText(
            self._t(f"已选 {n} 位", f"{n} selected") if n else self._t("未选择", "None selected")
        )
        self._ok.setEnabled(n > 0)

    def selected_keys(self) -> List[str]:
        keys: List[str] = []
        for i in range(self._list.count()):
            item = self._list.item(i)
            if item.checkState() == QtCore.Qt.CheckState.Checked:
                key = str(item.data(QtCore.Qt.ItemDataRole.UserRole) or "")
                if key:
                    keys.append(key)
        return keys


# ============================================================================
# 中栏：会话头 + 消息 + 输入
# ============================================================================

class _ChatPanel(QtWidgets.QWidget):
    """中栏会话面板：薄壳，真正的头栏/气泡/输入栏在 ``ui.chat_view.ChatView``。

    这里只保留对外接口（信号 + set_peer/set_messages/append_message…），
    让 ``FriendsPage`` 与既有回归脚本不用改调用方式。
    """

    file_requested = QtCore.Signal()
    cloud_requested = QtCore.Signal()
    shares_requested = QtCore.Signal()
    device_requested = QtCore.Signal()
    more_requested = QtCore.Signal()
    link_copy_requested = QtCore.Signal(str)
    share_download_requested = QtCore.Signal(dict)
    share_copy_requested = QtCore.Signal(dict)
    recall_requested = QtCore.Signal(dict)
    text_submitted = QtCore.Signal(str)
    popout_requested = QtCore.Signal(dict)

    def __init__(self, *, t_fn: Callable[[str, str], str], avatar_fn=None, parent=None) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._avatar_fn = avatar_fn
        self._peer: dict = {}
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)
        host = {
            "avatar_for": avatar_fn,
            "history": None,  # 由 FriendsPage 注入（读本地库）
            "load_more": None,
        }
        self._view = ChatView(t_fn=t_fn, host=host, compact=True, show_popout=True)
        self._view.file_requested.connect(self.file_requested.emit)
        self._view.cloud_requested.connect(self.cloud_requested.emit)
        self._view.shares_requested.connect(self.shares_requested.emit)
        self._view.device_requested.connect(self.device_requested.emit)
        self._view.more_requested.connect(self.more_requested.emit)
        self._view.text_submitted.connect(self.text_submitted.emit)
        self._view.link_copy_requested.connect(self.link_copy_requested.emit)
        self._view.share_download_requested.connect(self.share_download_requested.emit)
        self._view.share_copy_requested.connect(self.share_copy_requested.emit)
        self._view.recall_requested.connect(self.recall_requested.emit)
        self._view.popout_requested.connect(self.popout_requested.emit)
        # 旧调用点直接读这两个标签（回归脚本也断言它们的文案）
        self._peer_state = self._view._state
        self._peer_name = self._view._name
        self._peer_avatar = self._view._avatar
        lay.addWidget(self._view)

    # ----- 对外接口（与旧 _ChatPanel 保持一致）-----
    def set_host(self, **kwargs) -> None:
        """FriendsPage 注入取数回调（history / load_more）。"""
        self._view._host.update(kwargs)

    def set_peer(self, peer: Optional[dict]) -> None:
        self._peer = peer or {}
        self._view.set_peer(peer)

    def peer(self) -> dict:
        return self._peer

    def peer_key(self) -> str:
        return _peer_key(self._peer)

    def set_presence(self, presence: str) -> None:
        self._view.set_presence(presence)

    def retranslate(self, t_fn: Callable[[str, str], str]) -> None:
        self._t = t_fn
        self._view.retranslate(t_fn)

    def clear_messages(self) -> None:
        self._view.clear_messages()

    def set_messages(self, rows: List[dict], *, unread_after: str = "") -> None:
        self._view.set_messages(rows, unread_after=unread_after)

    def append_message(self, m: dict, *, scroll: bool = True) -> None:
        self._view.append_message(m, scroll=scroll)

    def update_message(self, tmp_id: str, real: dict) -> None:
        self._view.update_message(tmp_id, real)

    def mark_recalled(self, message_id: str) -> bool:
        return self._view.mark_recalled(message_id)

    def refresh_receipt(self, message_id: str, action: str) -> None:
        """回执变化后就地重画这条消息（下载 / 保存成功后立刻显示「已下载」）。"""
        self._view.refresh_message(message_id, {"local_receipts": [str(action)]})

    def set_my_id(self, user_id: str) -> None:
        self._view.set_my_id(user_id)

    def set_my_email(self, email: str) -> None:
        self._view.set_my_email(email)

    def set_my_avatar_url(self, url: str) -> None:
        self._view.set_my_avatar_url(url)

    def set_input_enabled(self, enabled: bool) -> None:
        self._view._input.set_enabled_send(enabled)



# ============================================================================
# 右栏：好友资料 / 传输记录 / 拉黑删除
# ============================================================================

class _FriendDetailPanel(QtWidgets.QWidget):
    """右栏 240px：资料 → 传输记录 → 危险操作；内容超长整栏滚动。"""

    remark_changed = QtCore.Signal(str, str)  # peer_key, remark
    block_toggled = QtCore.Signal(dict)
    remove_requested = QtCore.Signal(dict)
    open_details = QtCore.Signal(dict)

    def __init__(self, *, t_fn: Callable[[str, str], str], avatar_fn=None, parent=None) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._zh = _is_zh(t_fn)
        self._avatar_fn = avatar_fn
        self._peer: dict = {}
        self._transfers: List[dict] = []
        self._blocked = False

        self.setFixedWidth(RIGHT_PANE_W)
        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)

        scroll = QtWidgets.QScrollArea()
        scroll.setObjectName(theme.PANE_SCROLL)
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QtWidgets.QWidget()
        body.setObjectName(theme.PANE_SCROLL)
        self._lay = QtWidgets.QVBoxLayout(body)
        self._lay.setContentsMargins(GAP_MD, GAP_MD, GAP_MD, GAP_MD)
        self._lay.setSpacing(GAP_MD)
        self._lay.addStretch(1)
        scroll.setWidget(body)
        outer.addWidget(scroll)

        self._build_static()

    def _build_static(self) -> None:
        # 头像 + 名称
        head = QtWidgets.QWidget()
        hl = QtWidgets.QVBoxLayout(head)
        hl.setContentsMargins(0, 0, 0, 0)
        hl.setSpacing(GAP_SM)
        hl.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        self._avatar = Avatar("", size=64)
        hl.addWidget(self._avatar, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        self._name = QtWidgets.QLabel("—")
        self._name.setObjectName(theme.CHAT_PEER_NAME)
        self._name.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._name.setWordWrap(True)
        hl.addWidget(self._name)
        self._sub = QtWidgets.QLabel("")
        self._sub.setObjectName(theme.CHAT_PEER_STATE)
        self._sub.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._sub.setWordWrap(True)
        hl.addWidget(self._sub)
        self._insert(head)

        # 备注
        self._insert(_make_divider(horizontal=True))
        self._remark_section = _section_title(self._t("备注名", "Nickname"))
        self._insert(self._remark_section)
        self._remark = QtWidgets.QLineEdit()
        self._remark.setObjectName(theme.FORM_INPUT)
        self._remark.setPlaceholderText(self._t("仅自己可见", "Only visible to you"))
        self._remark.setFixedHeight(36)
        self._remark.editingFinished.connect(self._on_remark_edited)
        self._insert(self._remark)

        # 资料
        self._insert(_make_divider(horizontal=True))
        self._profile_section = _section_title(self._t("资料", "Profile"))
        self._insert(self._profile_section)
        self._info_host = QtWidgets.QWidget()
        self._info_lay = QtWidgets.QVBoxLayout(self._info_host)
        self._info_lay.setContentsMargins(0, 0, 0, 0)
        self._info_lay.setSpacing(GAP_SM)
        self._insert(self._info_host)

        # 传输记录
        self._insert(_make_divider(horizontal=True))
        tr_head = QtWidgets.QHBoxLayout()
        tr_head.setContentsMargins(0, 0, 0, 0)
        tr_head.setSpacing(GAP_XS)
        self._transfer_section = _section_title(self._t("最近传输", "Recent transfers"))
        tr_head.addWidget(self._transfer_section, 1)
        self._transfer_count = QtWidgets.QLabel("0")
        self._transfer_count.setObjectName(theme.PANE_FIELD_LABEL)
        tr_head.addWidget(self._transfer_count, 0, QtCore.Qt.AlignmentFlag.AlignRight)
        self._insert_layout(tr_head)

        self._transfer_host = QtWidgets.QWidget()
        self._transfer_lay = QtWidgets.QVBoxLayout(self._transfer_host)
        self._transfer_lay.setContentsMargins(0, 0, 0, 0)
        self._transfer_lay.setSpacing(GAP_SM)
        self._insert(self._transfer_host)

        # 危险操作：先描边按钮（完整资料 / 黑名单），再一条纯文字的破坏性操作
        self._insert(_make_divider(horizontal=True))
        self._details_btn = QtWidgets.QPushButton(self._t("完整资料", "Full profile"))
        self._details_btn.setObjectName(theme.BTN_GHOST)
        self._details_btn.setFixedHeight(28)
        self._details_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._details_btn.clicked.connect(lambda: self.open_details.emit(self._peer))
        self._insert(self._details_btn)

        self._block_btn = QtWidgets.QPushButton(self._t("加入黑名单", "Block"))
        self._block_btn.setObjectName(theme.BTN_DANGER_OUTLINE)
        self._block_btn.setFixedHeight(28)
        self._block_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._block_btn.clicked.connect(lambda: self.block_toggled.emit(self._peer))
        self._insert(self._block_btn)

        self._remove_btn = QtWidgets.QPushButton(self._t("删除好友", "Remove friend"))
        self._remove_btn.setObjectName(theme.DANGER_TEXT_BTN)
        self._remove_btn.setFixedHeight(28)
        self._remove_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._remove_btn.clicked.connect(lambda: self.remove_requested.emit(self._peer))
        self._insert(self._remove_btn)

        self.set_peer(None, [])

    # ----- 布局小工具：始终插在末尾 stretch 之前 -----
    def _insert(self, w: QtWidgets.QWidget) -> None:
        self._lay.insertWidget(self._lay.count() - 1, w)

    def _insert_layout(self, l) -> None:
        self._lay.insertLayout(self._lay.count() - 1, l)

    # ----- 数据 -----
    def set_presence(self, presence: str) -> None:
        """就地更新右栏状态点与状态文案（SSE presence），不重排整栏。"""
        if not self._peer:
            return
        self._peer["presence"] = str(presence or "")
        self._avatar.set_presence(str(presence or ""))
        self._sub.setText(_status_text(self._t, self._peer))
    def set_peer(self, peer: Optional[dict], transfers: Optional[List[dict]] = None) -> None:
        self._peer = peer or {}
        self._transfers = transfers or []
        enabled = bool(self._peer)
        for w in (self._remark, self._details_btn, self._block_btn, self._remove_btn):
            w.setEnabled(enabled)

        while self._info_lay.count():
            item = self._info_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()
        while self._transfer_lay.count():
            item = self._transfer_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
                w.deleteLater()

        if not enabled:
            self._avatar.set_text("")
            self._name.setText(self._t("未选择好友", "No friend selected"))
            self._sub.setText("")
            self._remark.clear()
            self._transfer_count.setText("0")
            self._transfer_lay.addWidget(
                QtWidgets.QLabel(self._t("暂无记录", "No records"))
            )
            return

        email = str(self._peer.get("peer_email") or self._peer.get("peer_id") or "?")
        self._avatar.set_text(email[:1].upper() or "?")
        self._avatar.set_presence(str(self._peer.get("presence") or ""))
        _apply_avatar(self._avatar, str(self._peer.get("avatar_url") or ""), self._avatar_fn)
        self._name.setText(
            str(self._peer.get("remark") or self._peer.get("display_name") or email)
        )
        self._sub.setText(_status_text(self._t, self._peer))
        self._remark.setText(str(self._peer.get("remark") or ""))

        for label, value in (
            (self._t("邮箱", "Email"), email),
            (self._t("ID", "ID"), str(self._peer.get("peer_id") or "")),
            (self._t("分组", "Group"), str(self._peer.get("group") or "")),
            (self._t("加入时间", "Added"), str(self._peer.get("created_at") or "")[:10]),
        ):
            self._info_lay.addWidget(_field_row(label, value))

        self._transfer_count.setText(str(len(self._transfers)))
        if not self._transfers:
            self._transfer_lay.addWidget(
                QtWidgets.QLabel(self._t("暂无记录", "No records"))
            )
            return
        for tr in self._transfers[:6]:
            self._transfer_lay.addWidget(self._make_transfer_row(tr))

    def _make_transfer_row(self, tr: dict) -> QtWidgets.QWidget:
        row = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(row)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(GAP_SM)
        icon_key = "file_attachment"
        kind = str(tr.get("kind") or "")
        if kind in ("share_archive", "image"):
            icon_key = "image"
        elif kind == "share_link":
            icon_key = "share"
        icon = QtWidgets.QLabel()
        icon.setPixmap(nav_icon(icon_key, size=16).pixmap(16, 16))
        icon.setFixedSize(16, 16)
        lay.addWidget(icon, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        text = QtWidgets.QVBoxLayout()
        text.setContentsMargins(0, 0, 0, 0)
        text.setSpacing(0)
        title = QtWidgets.QLabel(str(tr.get("title") or tr.get("body") or "—"))
        title.setObjectName(theme.PANE_FIELD_VALUE)
        title.setWordWrap(True)
        text.addWidget(title)
        # 副行：时间 + 大小（有就带上，没有只显示时间）
        when = str(tr.get("created_at") or "")[:16].replace("T", " ")
        size_text = str(tr.get("size_text") or "").strip()
        meta_text = f"{when} · {size_text}" if size_text and when else (when or size_text)
        meta = QtWidgets.QLabel(meta_text)
        meta.setObjectName(theme.SHARE_CARD_META)
        text.addWidget(meta)
        lay.addLayout(text, 1)
        return row

    def _on_remark_edited(self) -> None:
        if not self._peer:
            return
        self.remark_changed.emit(_peer_key(self._peer), self._remark.text().strip())

    def set_blocked(self, blocked: bool) -> None:
        self._blocked = bool(blocked)
        self._block_btn.setText(
            self._t("移出黑名单", "Unblock") if blocked else self._t("加入黑名单", "Block")
        )

    def retranslate(self, t_fn: Callable[[str, str], str]) -> None:
        """重译栏标题、占位符与危险按钮；已选中好友的资料区按当前语言重建。"""
        self._t = t_fn
        self._zh = _is_zh(t_fn)
        self._remark_section.setText(t_fn("备注名", "Nickname"))
        self._remark.setPlaceholderText(t_fn("仅自己可见", "Only visible to you"))
        self._profile_section.setText(t_fn("资料", "Profile"))
        self._transfer_section.setText(t_fn("最近传输", "Recent transfers"))
        self._details_btn.setText(t_fn("完整资料", "Full profile"))
        self._remove_btn.setText(t_fn("删除好友", "Remove friend"))
        self.set_blocked(getattr(self, "_blocked", False))
        self.set_peer(self._peer or None, self._transfers)


# ============================================================================
# 云端数据页签：我的云端 / 好友分享
# ============================================================================

class _CloudSharePanel(QtWidgets.QWidget):
    """云端数据：分段（我的云端 / 好友分享）+ 表格 + 底部动作。"""

    upload_requested = QtCore.Signal()
    download_requested = QtCore.Signal(dict)
    share_requested = QtCore.Signal(dict)
    copy_requested = QtCore.Signal(dict)
    delete_requested = QtCore.Signal(dict)
    refresh_requested = QtCore.Signal()

    COL_KIND = 0
    COL_TITLE = 1
    # 所属设备档案：文件图谱里的 entity 名；没有关联就留空（不写「未关联」，避免噪声）
    COL_DEVICE = 2
    COL_SIZE = 3
    COL_TIME = 4
    COL_ACTIONS = 5

    def __init__(
        self,
        *,
        t_fn: Callable[[str, str], str],
        entity_names: Optional[Callable[[], Dict[str, str]]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._zh = _is_zh(t_fn)
        self._mine: List[dict] = []
        self._shared: List[dict] = []
        self._tab = "mine"
        # 设备档案名表（entity_id → 名称）：可能为空/取不到，取不到就只显示短 id
        self._entity_names_fn = entity_names

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(GAP_MD)
        self._tabs = _seg_tabs(
            [
                ("mine", self._t("我的云端", "My cloud")),
                ("shared", self._t("好友分享", "Shared by friends")),
            ],
            on_change=self._on_tab_changed,
            t_zh=self._zh,
        )
        top.addWidget(self._tabs, 0)
        top.addStretch(1)

        self._upload_btn = QtWidgets.QPushButton(self._t("上传文件", "Upload"))
        self._upload_btn.setObjectName(theme.BTN_PRIMARY)
        self._upload_btn.setIcon(nav_icon("cloud", size=14))
        self._upload_btn.setIconSize(QtCore.QSize(14, 14))
        self._upload_btn.setFixedHeight(32)
        self._upload_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._upload_btn.clicked.connect(self.upload_requested.emit)
        top.addWidget(self._upload_btn)

        self._refresh_btn = QtWidgets.QPushButton()
        self._refresh_btn.setObjectName(theme.BTN_GHOST)
        self._refresh_btn.setIcon(nav_icon("refresh", size=16))
        self._refresh_btn.setIconSize(QtCore.QSize(16, 16))
        self._refresh_btn.setFixedSize(32, 32)
        self._refresh_btn.setToolTip(self._t("刷新", "Refresh"))
        self._refresh_btn.clicked.connect(self.refresh_requested.emit)
        top.addWidget(self._refresh_btn)
        lay.addLayout(top)

        self._table = QtWidgets.QTableWidget(0, 6)
        self._table.setObjectName(theme.CLOUD_TABLE)
        self._table.setHorizontalHeaderLabels(
            [
                self._t("类型", "Type"),
                self._t("名称", "Name"),
                self._t("设备档案", "Device archive"),
                self._t("大小", "Size"),
                self._t("时间", "Time"),
                self._t("操作", "Actions"),
            ]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        self._table.setEditTriggers(
            QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers
        )
        self._table.verticalHeader().setDefaultSectionSize(44)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(self.COL_KIND, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(self.COL_KIND, 72)
        hdr.setSectionResizeMode(
            self.COL_TITLE, QtWidgets.QHeaderView.ResizeMode.Stretch
        )
        hdr.setSectionResizeMode(self.COL_DEVICE, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(self.COL_DEVICE, 140)
        hdr.setSectionResizeMode(self.COL_SIZE, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(self.COL_SIZE, 88)
        hdr.setSectionResizeMode(self.COL_TIME, QtWidgets.QHeaderView.ResizeMode.Fixed)
        self._table.setColumnWidth(self.COL_TIME, 140)
        hdr.setSectionResizeMode(
            self.COL_ACTIONS, QtWidgets.QHeaderView.ResizeMode.Fixed
        )
        self._table.setColumnWidth(self.COL_ACTIONS, 120)
        lay.addWidget(self._table, 1)

        self._empty = _empty_hint(
            self._t("云端还没有数据", "No cloud data yet")
        )
        self._empty.setVisible(False)
        lay.addWidget(self._empty)

    # ----- 数据 -----
    def set_rows(self, mine: List[dict], shared: List[dict]) -> None:
        self._mine = mine or []
        self._shared = shared or []
        self._render()

    def retranslate(self, t_fn: Callable[[str, str], str]) -> None:
        """重译分段、表头与空态；已加载的行按当前语言重绘（类型列需要重算）。"""
        self._t = t_fn
        self._zh = _is_zh(t_fn)
        for key, (zh, en) in {
            "mine": ("我的云端", "My cloud"),
            "shared": ("好友分享", "Shared by friends"),
        }.items():
            btn = self._tabs.buttons.get(key)  # type: ignore[attr-defined]
            if btn is not None:
                btn.setText(t_fn(zh, en))
        self._upload_btn.setText(t_fn("上传文件", "Upload"))
        self._refresh_btn.setToolTip(t_fn("刷新", "Refresh"))
        for idx, (zh, en) in enumerate(
            (
                ("类型", "Type"),
                ("名称", "Name"),
                ("设备档案", "Device archive"),
                ("大小", "Size"),
                ("时间", "Time"),
                ("操作", "Actions"),
            )
        ):
            self._table.setHorizontalHeaderItem(idx, QtWidgets.QTableWidgetItem(t_fn(zh, en)))
        self._empty.text_label.setText(t_fn("云端还没有数据", "No cloud data yet"))

        self._render()

    def _on_tab_changed(self, key: str) -> None:
        self._tab = key
        self._tabs.set_active(key)  # type: ignore[attr-defined]
        self._render()

    def _render(self) -> None:
        rows = self._mine if self._tab == "mine" else self._shared
        self._table.setRowCount(0)
        self._empty.setVisible(not rows)
        self._table.setVisible(bool(rows))
        for r in rows:
            self._append_row(r)

    def _append_row(self, r: dict) -> None:
        row = self._table.rowCount()
        self._table.insertRow(row)
        kind = str(r.get("kind") or "file")
        kind_text = {
            "file": self._t("文件", "File"),
            "share_archive": self._t("项目", "Project"),
            "share_link": self._t("链接", "Link"),
        }.get(kind, kind)

        it_kind = QtWidgets.QTableWidgetItem(kind_text)
        it_kind.setData(QtCore.Qt.ItemDataRole.UserRole, r)
        self._table.setItem(row, self.COL_KIND, it_kind)
        self._table.setItem(
            row, self.COL_TITLE, QtWidgets.QTableWidgetItem(str(r.get("title") or "—"))
        )
        it_dev = QtWidgets.QTableWidgetItem(self._device_label(str(r.get("entity_id") or "")))
        # 完整档案名进 tooltip：列宽固定，长名字会被省略号截断。
        it_dev.setToolTip(it_dev.text())
        self._table.setItem(row, self.COL_DEVICE, it_dev)
        self._table.setItem(
            row, self.COL_SIZE, QtWidgets.QTableWidgetItem(str(r.get("size_text") or "—"))
        )
        self._table.setItem(
            row,
            self.COL_TIME,
            QtWidgets.QTableWidgetItem(str(r.get("created_at") or "")[:16].replace("T", " ")),
        )

        actions = QtWidgets.QWidget()
        al = QtWidgets.QHBoxLayout(actions)
        al.setContentsMargins(GAP_XS, 0, GAP_XS, 0)
        al.setSpacing(GAP_XS)

        if self._tab == "mine":
            share_btn = self._icon_button("share", self._t("分享给好友", "Share to friend"))
            share_btn.clicked.connect(lambda _=False, x=r: self.share_requested.emit(x))
            al.addWidget(share_btn)
        else:
            # 好友分享：直接保存一份到自己的云盘（服务端复制，不耗流量）
            keep_btn = self._icon_button("cloud", self._t("保存到我的云盘", "Save to my cloud"))
            keep_btn.clicked.connect(lambda _=False, x=r: self.copy_requested.emit(x))
            al.addWidget(keep_btn)

        dl_btn = self._icon_button("download", self._t("下载", "Download"))
        dl_btn.clicked.connect(lambda _=False, x=r: self.download_requested.emit(x))
        al.addWidget(dl_btn)

        if self._tab == "mine":
            del_btn = self._icon_button("delete", self._t("删除", "Delete"))
            del_btn.clicked.connect(lambda _=False, x=r: self.delete_requested.emit(x))
            al.addWidget(del_btn)

        al.addStretch(1)
        self._table.setCellWidget(row, self.COL_ACTIONS, actions)

    def _device_label(self, eid: str) -> str:
        """entity_id → 设备档案名；没有关联就留空（用户明确要求空着，不写占位字）。

        名称表取不到时退回短 id：至少能看出「属于某个档案」，而不是假装没有。
        """
        if not eid:
            return ""
        names: Dict[str, str] = {}
        if callable(self._entity_names_fn):
            try:
                names = dict(self._entity_names_fn() or {})
            except Exception:  # noqa: BLE001
                names = {}
        return str(names.get(eid) or eid[:8])

    def _icon_button(self, icon: str, tip: str) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton()
        btn.setObjectName(theme.BTN_GHOST)
        btn.setIcon(nav_icon(icon, size=14))
        btn.setIconSize(QtCore.QSize(14, 14))
        btn.setFixedSize(28, 28)
        btn.setToolTip(tip)
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        return btn


# ============================================================================
# 好友页（页面外壳：标题 + 分段 + 三栏 / 云端数据）
# ============================================================================

class FriendsPage(QtWidgets.QWidget):
    """好友页三栏外壳；``chat_requested`` 保留为对外兼容信号。"""

    chat_requested = QtCore.Signal(dict)
    detail_requested = QtCore.Signal(dict)
    link_copy_requested = QtCore.Signal(str)
    # 用户真正打开了某个会话（peer_key）：宿主据此熄灭导航圆点。
    conversation_opened = QtCore.Signal(str)

    TAB_FRIENDS = "friends"
    TAB_CLOUD = "cloud"

    def __init__(
        self,
        host_ctx_fn: Callable[[], Dict[str, Any]],
        lang_zh: Callable[[], bool],
        t_fn: Callable[[str, str], str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._host_ctx = host_ctx_fn
        self._lang_zh = lang_zh
        self._t = t_fn
        self._zh = _is_zh(t_fn)
        self._friends: List[dict] = []
        self._conversations: List[dict] = []
        self._requests: List[dict] = []
        self._current_peer: dict = {}
        self._tab = self.TAB_FRIENDS
        # 右栏默认收起，并记住用户上一次的开关：与 ui/nav_collapsed 同一套 QSettings。
        self._settings = QtCore.QSettings("EMMC_UFS_TOOL", "MVP")
        detail_raw = self._settings.value("ui/friends_detail_open", False)
        self._detail_open = str(detail_raw).lower() in ("1", "true", "yes", "on")
        self._refresh_pending = False
        self._load_error = ""
        self._load_error_raw = ("", "")
        self._add_dialog: Optional[_AddFriendDialog] = None
        self._share_dialog: Optional[QtWidgets.QDialog] = None
        # 头像下载/缓存由宿主注入（带鉴权头）；子面板只把 URL 交出去。
        # 用方法而不是构造时取值：宿主上下文可能在页面创建后才就绪。
        self._avatar_fn = self._dispatch_avatar
        self._history = None
        self._history_peer = ""
        self._presence_timer = None

        self.setObjectName(theme.FRIENDS_ROOT)
        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        root.setSpacing(GAP_LG)

        # ---- 标题区 ----
        head = QtWidgets.QHBoxLayout()
        head.setContentsMargins(0, 0, 0, 0)
        head.setSpacing(GAP_MD)
        title_box = QtWidgets.QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(GAP_XS)
        self._title = QtWidgets.QLabel(self._t("好友与云端数据", "Friends & cloud data"))
        self._title.setObjectName(theme.PAGE_TITLE)
        title_box.addWidget(self._title)
        self._desc = QtWidgets.QLabel(
            self._t(
                "管理好友与会话，分享云端镜像与本地文件",
                "Manage friends and chats, share cloud images and local files",
            )
        )
        self._desc.setObjectName(theme.PAGE_DESC)
        title_box.addWidget(self._desc)
        head.addLayout(title_box, 1)

        self._seg = _seg_tabs(
            [
                (self.TAB_FRIENDS, self._t("好友", "Friends")),
                (self.TAB_CLOUD, self._t("云端数据", "Cloud data")),
            ],
            on_change=self._on_tab_changed,
            t_zh=self._zh,
        )
        self._seg.set_active(self.TAB_FRIENDS)  # type: ignore[attr-defined]
        head.addWidget(self._seg, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        root.addLayout(head)

        # ---- 内容堆栈 ----
        self._stack = QtWidgets.QStackedWidget()
        root.addWidget(self._stack, 1)

        # 好友页签：三栏
        card = QtWidgets.QFrame()
        card.setObjectName(theme.FRIEND_PANE_CARD)
        cl = QtWidgets.QVBoxLayout(card)
        cl.setContentsMargins(0, 0, 0, 0)
        cl.setSpacing(0)

        self._splitter = QtWidgets.QSplitter(QtCore.Qt.Orientation.Horizontal)
        self._splitter.setObjectName(theme.FRIEND_SPLITTER)
        self._splitter.setChildrenCollapsible(False)
        self._splitter.setHandleWidth(4)

        self.list_panel = _FriendListPanel(t_fn=self._t, avatar_fn=self._avatar_fn)
        self.list_panel.friend_selected.connect(self._on_friend_selected)
        self.list_panel.friend_detach_requested.connect(self._on_detach_chat)
        self.list_panel.invite_requested.connect(self._on_invite)
        self.list_panel.add_friend_requested.connect(self._open_add_friend)
        self.list_panel.accept_requested.connect(self._on_accept)
        self.list_panel.decline_requested.connect(self._on_decline)
        self.list_panel.cancel_requested.connect(self._on_cancel)
        self._splitter.addWidget(self.list_panel)

        left_div = _make_divider()
        self._splitter.addWidget(left_div)

        self.chat_panel = _ChatPanel(t_fn=self._t, avatar_fn=self._avatar_fn)
        self.chat_panel.text_submitted.connect(self._on_send_text)
        self.chat_panel.file_requested.connect(self._on_send_file)
        self.chat_panel.cloud_requested.connect(self._on_share_cloud)
        self.chat_panel.shares_requested.connect(self._on_my_shares)
        self.chat_panel.device_requested.connect(self._on_share_device)
        self.chat_panel.more_requested.connect(self._on_more)
        self.chat_panel.popout_requested.connect(self.chat_requested.emit)
        self.chat_panel.link_copy_requested.connect(self.link_copy_requested.emit)
        self.chat_panel.share_download_requested.connect(self._on_share_download)
        self.chat_panel.share_copy_requested.connect(self._on_share_copy)
        self.chat_panel.recall_requested.connect(self._on_recall)
        self.chat_panel.setMinimumWidth(CHAT_MIN_W)
        self._sync_identity()
        self._start_presence_timer()
        self._splitter.addWidget(self.chat_panel)
        right_div = _make_divider()
        self._splitter.addWidget(right_div)

        self.detail_panel = _FriendDetailPanel(t_fn=self._t, avatar_fn=self._avatar_fn)
        self.detail_panel.remark_changed.connect(self._on_remark_changed)
        self.detail_panel.block_toggled.connect(self._on_toggle_block)
        self.detail_panel.remove_requested.connect(self._on_remove_friend)
        self.detail_panel.open_details.connect(self.detail_requested.emit)
        self._splitter.addWidget(self.detail_panel)

        self._splitter.setStretchFactor(0, 0)
        self._splitter.setStretchFactor(1, 1)
        self._splitter.setStretchFactor(2, 0)
        self._splitter.setCollapsible(0, False)
        self._splitter.setCollapsible(1, False)
        self._splitter.setCollapsible(2, True)
        self._right_div = right_div
        cl.addWidget(self._splitter, 1)
        self._friends_card = card
        self._stack.addWidget(card)

        # 云端页签：设备档案列要显示所属档案名，名称表由宿主给（可能取不到，取不到退回短 id）
        self.cloud_panel = _CloudSharePanel(
            t_fn=self._t,
            entity_names=lambda: resolve_entity_names(self._host_ctx() or {}),
        )
        self.cloud_panel.refresh_requested.connect(self._refresh_cloud)
        self.cloud_panel.download_requested.connect(self._on_cloud_download)
        self.cloud_panel.upload_requested.connect(self._on_cloud_upload)
        self.cloud_panel.delete_requested.connect(self._on_cloud_delete)
        self.cloud_panel.share_requested.connect(self._on_cloud_share)
        self.cloud_panel.copy_requested.connect(self._on_cloud_copy)
        self._stack.addWidget(self.cloud_panel)

        self._stack.setCurrentIndex(0)
        # 首帧就按「未选好友」摆好：右栏收起、中栏只留空态提示。
        self._sync_detail_visibility()

    # ----- 分段 -----
    def _on_tab_changed(self, key: str) -> None:
        self._tab = key
        self._seg.set_active(key)  # type: ignore[attr-defined]
        self._stack.setCurrentIndex(0 if key == self.TAB_FRIENDS else 1)
        if key == self.TAB_CLOUD:
            self._refresh_cloud()

    def current_tab(self) -> str:
        return self._tab

    # ----- 刷新 -----
    def showEvent(self, ev) -> None:  # noqa: N802
        """每次显示都拉一次数据。

        以前只有 SSE 推来消息才会顺带刷新，页面刚建出来是空的：用户点进好友页
        看到「还没有好友」，其实好友都在后端。登录态也可能在页面建好之后才就绪
        （先开页面、后登录），所以不能只在首次显示拉一次。
        用 0ms 定时器推迟到事件循环，避免在 showEvent 里同步起线程。
        """
        super().showEvent(ev)
        if self._refresh_pending:
            return
        self._refresh_pending = True

        def _fire() -> None:
            self._refresh_pending = False
            self.refresh()

        QtCore.QTimer.singleShot(0, _fire)

    def refresh(self) -> None:
        self._sync_identity()
        self._refresh_friends()
        self._refresh_conversations()
        if self._tab == self.TAB_CLOUD:
            self._refresh_cloud()

    def _dispatch_avatar(self, url: str, on_loaded) -> None:
        """把头像 URL 交给宿主的下载器（带 Authorization 与本地缓存）。"""
        try:
            fn = (self._host_ctx() or {}).get("avatar_for")
        except Exception:
            fn = None
        if callable(fn):
            fn(str(url or ""), on_loaded)

    def _sync_identity(self) -> None:
        """把宿主上下文里的本人 id / 邮箱下发给中栏。

        消息气泡要靠 id 判断「我发的」、靠邮箱显示署名；这两样丢了就会
        把每条消息都画成对方的、署名挂一个「?」。
        """
        ctx = self._host_ctx() or {}
        uid = str(ctx.get("user_id") or "")
        email = str(ctx.get("user_email") or "")
        avatar = str(ctx.get("avatar_url") or "")
        if uid:
            self.chat_panel.set_my_id(uid)
        if email:
            self.chat_panel.set_my_email(email)
        if avatar:
            self.chat_panel.set_my_avatar_url(avatar)

    def _refresh_friends(self) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", "/friends")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                # 失败时给一句可读的说明，而不是让左栏停在「还没有好友」上误导用户
                self._show_load_error(res, err)
                return
            data = res.get("data") or {}
            # 没有 friends 字段说明这次请求根本没拿到有效数据（未登录、后端不通、
            # 或宿主上下文过期），此时不能当成「好友列表为空」把已有行清掉。
            if "friends" not in data:
                self._show_load_error(res, err)
                return
            self._load_error_raw = ("", "")
            self._load_error = ""
            friends = data.get("friends") or []
            self._friends = friends
            # 请求 = 等对方处理（我发起）或等我处理（他发起），两种都进请求段；
            # 但只有「他发起」的才该出现「接受 / 拒绝」按钮（incoming=True）。
            # 已拉黑的不进任何一段——落在好友列表里会让人误以为还能正常聊。
            self._requests = [
                f
                for f in friends
                if str(f.get("status") or "").lower() in {"pending", "requested", "invited", "incoming"}
            ]
            self.list_panel.set_requests(self._requests)
            self._render_list()

        _run_thread(self, work, done)

    def _show_load_error(self, res, err) -> None:
        """把拉取失败的原因写到左栏空态里（不弹窗，避免每次切页都打断）。"""
        code = ""
        msg = ""
        if isinstance(res, dict):
            e = res.get("error")
            if isinstance(e, dict):
                code = str(e.get("code") or "")
                msg = str(e.get("message") or "")
        if err:
            msg = msg or str(err)
        # 存原始 code/msg，语言切换时按新语言重算文案（否则英文界面会残留中文错误提示）
        self._load_error_raw = (code, msg)
        self._render_load_error()

    def _render_load_error(self) -> None:
        code, msg = getattr(self, "_load_error_raw", ("", ""))
        if not code and not msg:
            self._load_error = ""
            return
        if code in {"401", "403"} or "AUTH" in code:
            text = self._t(
                "登录已过期，请重新登录",
                "Session expired, please sign in again",
            )
        elif code or msg:
            text = self._t(
                f"好友列表加载失败（{code or msg}）",
                f"Could not load friends ({code or msg})",
            )
        else:
            text = self._t("好友列表加载失败", "Could not load friends")
        if text == self._load_error:
            return
        self._load_error = text
        # 只有真的没有好友行时才占用空态文案，免得盖掉「还没有好友」
        if not self.list_panel._rows:
            self.list_panel.show_empty_hint(text)

    def _refresh_conversations(self) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", "/messages/conversations")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            data = res.get("data") or {}
            if "conversations" not in data:
                return
            self._conversations = data.get("conversations") or []
            self._render_list()

        _run_thread(self, work, done)

    def _merge_last_message(
        self,
        friends: List[dict],
        conversations: List[dict],
        excluded: Optional[set] = None,
    ) -> List[dict]:
        """好友行为主，会话行只补「最后一条消息」相关字段。

        旧实现是 ``list(conversations) + list(friends)`` 再按 key 去重，会话行在
        前面就把好友行整条挤掉了：``display_name`` / ``presence`` / ``status``
        全丢，左栏只剩邮箱、头像没有在线点，预览行也退化成空。

        ``excluded`` 是「不该出现在好友段」的 key（拉黑 / 待接受等）：
        会话接口不按好友状态过滤，不挡的话已拉黑的人会从会话那边漏回来。

        未读数取「本地库」与「服务端会话」的较大值：本地库离线也准，
        服务端在别的设备已读过时更准，取大值不会漏显示。
        """
        excluded = excluded or set()
        local_unread: Dict[str, int] = {}
        history = getattr(self, "_history", None)
        if history is not None:
            try:
                local_unread = history.unread_by_peer(self._my_id()) or {}
            except Exception:
                local_unread = {}
        by_key: Dict[str, dict] = {}
        for c in conversations or []:
            k = _peer_key(c)
            if k:
                by_key[k] = c
        out: List[dict] = []
        for f in friends or []:
            row = dict(f)
            key = _peer_key(row)
            conv = by_key.get(key) or {}
            for field in ("last_body", "last_at", "last_at_text", "last_kind", "unread"):
                if conv.get(field) not in (None, ""):
                    row[field] = conv[field]
            merged = max(int(row.get("unread") or 0), int(local_unread.get(key) or 0))
            if merged:
                row["unread"] = merged
            out.append(row)
        known = {_peer_key(r) for r in out} | excluded
        for c in conversations or []:
            k = _peer_key(c)
            if k and k not in known:
                row = dict(c)
                merged = max(int(row.get("unread") or 0), int(local_unread.get(k) or 0))
                if merged:
                    row["unread"] = merged
                out.append(row)
        return out

    _INACTIVE_STATUS = {"pending", "requested", "invited", "incoming", "blocked", "declined"}

    def _render_list(self) -> None:
        """按当前好友 + 会话重画左栏（两个请求谁先回来都不会互相覆盖）。"""
        excluded = {
            _peer_key(f)
            for f in self._friends
            if str(f.get("status") or "").lower() in self._INACTIVE_STATUS
        }
        active = [
            f
            for f in self._friends
            if str(f.get("status") or "").lower() not in self._INACTIVE_STATUS
        ]
        self.list_panel.set_conversations(
            self._merge_last_message(active, self._conversations, excluded)
        )

    # ----- 选中好友 -----
    def _on_friend_selected(self, payload: dict) -> None:
        self.select_friend(payload)

    def _on_detach_chat(self, payload: dict) -> None:
        """双击 / 横向拖动好友行：把当前会话弹成独立窗口。

        先确保会话已经选中（读的是同一个 peer），再复用 ``chat_requested``
        这条既有通道，主窗口那边不需要新增入口。
        """
        payload = payload or {}
        if not payload:
            return
        if _peer_key(payload) != self.chat_panel.peer_key():
            self.select_friend(payload)
        self.chat_requested.emit(payload)

    def select_friend(self, payload: dict) -> None:
        """选中好友：只在中栏内嵌显示会话，不再自动弹窗。

        弹窗是独立窗口，原来是「点一下好友就跳出来」，用户还得手动关掉才能继续
        看列表。现在单击 = 内嵌，双击 / 横向拖动（见 ``_FriendRow``）或头栏的
        「在独立窗口打开」才弹窗。
        """
        payload = payload or {}
        if not payload:
            return
        # 只给了 peer_id（例如文件图谱跳过来）时补全好友资料：
        # 否则会话头只剩一串 id，没有昵称/邮箱/头像。
        if not (payload.get("peer_email") or payload.get("display_name") or payload.get("remark")):
            key = _peer_key(payload)
            for f in getattr(self, "_friends", []) or []:
                if _peer_key(f) == key:
                    payload = {**f, **payload}
                    break
        self._current_peer = payload
        key = _peer_key(payload)
        self.list_panel.select(key)
        self.chat_panel.set_peer(payload)
        self._sync_detail_visibility()
        # 传输记录不是后端字段，等消息回来再从消息里派生；
        # 这里先清空，避免上一位好友的记录挂在新好友名下
        self.detail_panel.set_peer(payload, [])
        self.detail_panel.set_blocked(
            str(payload.get("status") or "").lower() == "blocked"
        )
        # 用户主动打开了这个会话：宿主可以熄灭对应的导航圆点。
        try:
            self.conversation_opened.emit(key)
        except Exception:
            pass
        self._load_messages(key)

    def current_peer(self) -> dict:
        return self._current_peer

    # ----- 本地历史 -----
    def set_history_service(self, history) -> None:
        """注入本地聊天库（``app/chat/history_service.py``）。

        聊天记录默认在本地：中栏从本地库读，服务器只做投递中转。没有注入时
        退化为直接请求后端（老行为），不会崩。
        """
        self._history = history
        if history is None:
            return
        me = str((self._host_ctx() or {}).get("user_id") or "")
        self.chat_panel.set_host(
            history=lambda peer_id, before="", limit=50: history.page(
                peer_id, me, before=before, limit=limit
            ),
            load_more=lambda: self._load_more_messages(),
            reload=lambda: self._load_messages(self.chat_panel.peer_key()),
        )

    def _my_id(self) -> str:
        return str((self._host_ctx() or {}).get("user_id") or "")

    def _attach_local_receipts(self, rows: List[dict]) -> List[dict]:
        """给收到的消息补上本地回执（我下载 / 保存过），卡片才能显示「已下载」。"""
        history = getattr(self, "_history", None)
        if history is None or not rows:
            return rows
        try:
            rec = history.receipts_for([str(r.get("id") or "") for r in rows])
        except Exception:
            return rows
        if not rec:
            return rows
        out = []
        for r in rows:
            acts = rec.get(str(r.get("id") or ""))
            out.append({**r, "local_receipts": acts} if acts else r)
        return out

    def _load_messages(self, peer_key: str) -> None:
        """读当前会话历史（本地优先），失败时给出提示 + 重试，而不是静默空白。"""
        if not peer_key:
            return
        history = getattr(self, "_history", None)
        if history is not None:
            try:
                rows = history.page(peer_key, self._my_id(), limit=50)
            except Exception as e:  # noqa: BLE001
                self._show_history_error(peer_key, str(e))
                return
            if _peer_key(self._current_peer) != peer_key:
                return  # 期间切走了
            self._history_peer = peer_key
            if not rows:
                # 本地空不等于没有历史：服务端仍有短期暂存。先显示服务端内容，
                # 同时把这一会话的增量补进本地库（内嵌面板才不会是空白）。
                self._sync_peer_history(peer_key)
                self._load_messages_from_server(peer_key)
                return
            # 未读分隔线：把「第一条未读」的消息 id 交给视图
            unread_after = ""
            for m in rows:
                if str(m.get("to_user") or "") == self._my_id() and not m.get("read_at"):
                    unread_after = str(m.get("id") or "")
                    break
            rows = self._attach_local_receipts(rows)
            self.chat_panel.set_messages(rows, unread_after=unread_after)
            self.detail_panel.set_peer(self._current_peer, _derive_transfers(rows))
            self._mark_read(peer_key)
            # 本地已有内容也要补收：离线期间对方发的消息可能还没落库。
            self._sync_peer_history(peer_key)
            return

        self._load_messages_from_server(peer_key)

    def _sync_peer_history(self, peer_key: str) -> None:
        """把服务端这一会话的增量补进本地库（后台线程，完成后刷新）。"""
        history = getattr(self, "_history", None)
        if history is None or not peer_key:
            return
        host_ctx = self._host_ctx() or {}

        def _request(method: str, path: str, payload=None, **_kw):
            return _api_request(host_ctx, method, path, payload)

        def _done(added: int) -> None:
            if added > 0 and _peer_key(self._current_peer) == peer_key:
                self._load_messages(peer_key)

        try:
            history.sync_peer(_request, peer_key, self._my_id(), on_done=_done)
        except Exception:
            pass

    def _load_messages_from_server(self, peer_key: str) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", f"/messages/peer/{peer_key}?limit=100")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                code = ""
                if isinstance(res, dict) and isinstance(res.get("error"), dict):
                    code = str(res["error"].get("code") or "")
                self._show_history_error(peer_key, code or (err or "NET"))
                return
            data = res.get("data") or {}
            msgs = normalize_messages(data.get("messages") or [])
            if _peer_key(self._current_peer) != peer_key:
                return  # 期间切走了
            self._history_peer = peer_key
            self.chat_panel.set_messages(msgs)
            self.detail_panel.set_peer(self._current_peer, _derive_transfers(msgs))
            self._mark_read(peer_key)
            # 顺手落到本地库：下次进来（包括断网）就不用再等网络。
            history = getattr(self, "_history", None)
            if history is not None and msgs:
                try:
                    history.seed_from_server(msgs)
                except Exception:
                    pass

        _run_thread(self, work, done)

    def _show_history_error(self, peer_key: str, code: str) -> None:
        """会话区插一行错误提示（带错误码），并给一个重试入口。"""
        if _peer_key(self._current_peer) != peer_key:
            return
        self.chat_panel.set_messages([])
        msg = self._t(
            f"历史记录加载失败（{code}），点这里重试",
            f"Failed to load history ({code}), click to retry",
        )
        self.chat_panel.append_message(
            {
                "id": f"__err_{peer_key}_{code}",
                "from_user": "",
                "to_user": self._my_id(),
                "kind": "text",
                "body": msg,
                "created_at": "",
                "extra": {"error": code, "retry_peer": peer_key},
            },
            scroll=False,
        )

    def _load_more_messages(self) -> list:
        """加载更早的一页（本地库按 created_at 游标）。"""
        history = getattr(self, "_history", None)
        peer = getattr(self, "_history_peer", "")
        if history is None or not peer:
            return []
        rows = self.chat_panel._view._rows if hasattr(self.chat_panel, "_view") else []
        earliest = str(rows[0].get("created_at") or "") if rows else ""
        return history.page(peer, self._my_id(), before=earliest, limit=50)

    def _mark_read(self, peer_key: str) -> None:
        history = getattr(self, "_history", None)
        if history is not None:
            try:
                if history.mark_read(peer_key, self._my_id()):
                    self.list_panel.update_unread(peer_key, 0)
            except Exception:
                pass
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "POST", f"/messages/peer/{peer_key}/read")

        def done(res, err, _th):
            if not err and res and not res.get("error"):
                self.list_panel.update_unread(peer_key, 0)

        _run_thread(self, work, done)

    # ----- 撤回 -----
    def _on_recall(self, payload: dict) -> None:
        """撤回自己发出的消息：本地先生效（离线也能撤），再尽力同步服务端。

        先本地的好处是界面立刻变成「已撤回」，不会因为网络慢而让人以为没点上；
        服务端失败时本地也不再显示原文，避免发错的内容继续留在屏幕上。
        """
        payload = payload or {}
        mid = str(payload.get("id") or "")
        if not mid:
            return
        history = getattr(self, "_history", None)
        if history is not None:
            try:
                history.recall(mid)
            except Exception:
                pass
        self.chat_panel.mark_recalled(mid)
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "POST", f"/messages/{mid}/recall")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                self._notify(
                    self._t(
                        "已在本地撤回，但同步给对方失败（网络或服务端不可用）",
                        "Recalled locally, but syncing to the peer failed",
                    )
                )

        _run_thread(self, work, done)

    def receive_recall(self, data: dict) -> None:
        """SSE ``message_recall``：对方（或我的其它窗口）撤回了某条消息。"""
        mid = str((data or {}).get("id") or "")
        if not mid:
            return
        history = getattr(self, "_history", None)
        if history is not None:
            try:
                history.recall(mid)
            except Exception:
                pass
        self.chat_panel.mark_recalled(mid)

    def receive_receipt(self, data: dict) -> None:
        """SSE ``message_receipt``：对方下载 / 保存了我分享的东西。

        只更新自己发出的那条卡片（回执是「对方做了什么」），
        并把它并进内存里的行，避免下次刷新又退回「未下载」。
        """
        data = data or {}
        mid = str(data.get("id") or "")
        if not mid:
            return
        receipts = [r for r in (data.get("receipts") or []) if isinstance(r, dict)]
        if not receipts:
            act = str(data.get("action") or "")
            receipts = [{"action": act}] if act else []
        if not receipts:
            return
        self.chat_panel.refresh_message(mid, {"receipts": receipts})

    # ----- 发文本 -----
    def _on_send_text(self, text: str) -> None:
        self._send_peer_message(kind="text", body=text)

    def _send_peer_message(
        self,
        *,
        kind: str,
        body: str,
        file_ref: str = "",
        extra: Optional[dict] = None,
        peer_key: str = "",
    ) -> None:
        """发一条 peer 消息。

        ``peer_key`` 不传时用当前会话好友；群发分享会显式传多位好友的 key，
        此时只有当前会话那一条才回填到中栏，其余静默完成。
        """
        peer_key = peer_key or self.chat_panel.peer_key()
        if not peer_key:
            return
        host_ctx = self._host_ctx() or {}
        payload: Dict[str, Any] = {
            "peer_id": peer_key,
            "kind": kind,
            "body": body,
        }
        if file_ref:
            payload["file_ref"] = file_ref
        if extra:
            payload["extra"] = extra

        history = getattr(self, "_history", None)
        tmp_id = ""
        if history is not None:
            # 先本地落库并上屏，再发请求：网络慢时用户也能立刻看到自己的消息
            try:
                tmp_id = f"tmp_{peer_key}_{QtCore.QDateTime.currentMSecsSinceEpoch()}"
                optimistic = history.append(
                    {
                        "id": tmp_id,
                        "from_user": self._my_id(),
                        "to_user": peer_key,
                        "kind": kind,
                        "body": body,
                        "file_ref": file_ref,
                        "extra": extra or {},
                        "created_at": QtCore.QDateTime.currentDateTimeUtc().toString(
                            QtCore.Qt.DateFormat.ISODate
                        ),
                        "pending": True,
                    }
                )
                if peer_key == self.chat_panel.peer_key():
                    self.chat_panel.append_message(optimistic)
            except Exception:
                tmp_id = ""

        def work():
            return _api_request(host_ctx, "POST", f"/messages/peer/{peer_key}", payload)

        def done(res, err, _th):
            ok = not err and res and not res.get("error")
            data = (res or {}).get("data") or {} if ok else {}
            msg = data.get("message") or {}
            if history is not None and tmp_id:
                try:
                    if msg:
                        history.replace_pending(tmp_id, msg)
                    else:
                        history.replace_pending(
                            tmp_id,
                            {
                                "id": tmp_id,
                                "from_user": self._my_id(),
                                "to_user": peer_key,
                                "kind": kind,
                                "body": body,
                                "file_ref": file_ref,
                                "extra": {
                                    **(extra or {}),
                                    "failed": True,
                                },
                                "created_at": QtCore.QDateTime.currentDateTimeUtc().toString(
                                    QtCore.Qt.DateFormat.ISODate
                                ),
                            },
                        )
                except Exception:
                    pass
            # 只有当前会话需要更新界面；群发时其余静默完成，避免串到别的对话里
            if peer_key == self.chat_panel.peer_key():
                if msg:
                    self.chat_panel.update_message(tmp_id, msg)
                elif tmp_id:
                    self.chat_panel.update_message(
                        tmp_id,
                        {
                            "id": tmp_id,
                            "from_user": self._my_id(),
                            "to_user": peer_key,
                            "kind": kind,
                            "body": body,
                            "file_ref": file_ref,
                            "extra": {**(extra or {}), "failed": True},
                        },
                    )

        _run_thread(self, work, done)

    def receive_message(self, data: dict) -> None:
        """SSE 推来的新消息：落本地库、更新左栏，当前会话直接追加。

        peer 推导必须按方向来：``from_user`` 是我 → 对方是 ``to_user``。旧代码写
        成 ``peer_id or from_user``，于是自己发出的回显被当成「对方发来的」，
        未读数和预览都挂错了人。
        """
        if not data:
            return
        me = self._my_id()
        from_user = str(data.get("from_user") or "")
        peer_id = resolve_peer(data, me)
        if not peer_id or peer_id == me:
            return
        msg = dict(data)
        msg.setdefault("peer_id", peer_id)
        history = getattr(self, "_history", None)
        if history is not None:
            try:
                history.append(msg)
            except Exception:
                pass
        if peer_id == self.chat_panel.peer_key():
            self.chat_panel.append_message(msg)
            # 只有用户真的在看这一屏才算已读：窗口最小化 / 失焦 / 停在别的页面时
            # 自动 mark_read 会把服务端未读清零，导航圆点随即消失，
            # 用户回来时完全看不到「刚才来过消息」。
            if from_user and from_user != me and self._user_is_watching():
                self._mark_read(peer_id)
            return
        if from_user != me:
            self.list_panel.bump_unread(peer_id, 1)
        self.list_panel.update_preview(peer_id, str(msg.get("body") or ""))

    def _user_is_watching(self) -> bool:
        """这一屏是否真的在用户眼前：可见 + 窗口激活（不是最小化 / 被别的应用盖住）。

        自动已读必须以此为前提，否则后台收消息也会把未读清零，圆点永远不亮。
        """
        try:
            if not self.isVisible():
                return False
            win = self.window()
            if win is None or not win.isActiveWindow():
                return False
            return not bool(win.isMinimized())
        except Exception:
            return False

    def receive_presence(self, data: dict) -> None:
        """SSE ``presence``：就地更新好友行与当前会话头。"""
        uid = str((data or {}).get("user_id") or "")
        presence = str((data or {}).get("presence") or "")
        if not uid:
            return
        for f in self._friends:
            if _peer_key(f) == uid:
                f["presence"] = presence
                break
        if _peer_key(self._current_peer) == uid:
            self._current_peer["presence"] = presence
            self.chat_panel.set_presence(presence)
            self.detail_panel.set_presence(presence)
        self.list_panel.set_presence(uid, presence)

    def _start_presence_timer(self) -> None:
        """60s 定时刷新好友列表里的 presence（页面不可见时跳过，省一次请求）。

        SSE 的 presence 事件是主通道，定时刷新只是兜底：客户端掉线重连期间可能
        错过事件，没有兜底就会一直显示旧状态。
        """
        if getattr(self, "_presence_timer", None) is not None:
            return
        timer = QtCore.QTimer(self)
        timer.setInterval(60_000)
        timer.timeout.connect(self._tick_presence)
        timer.start()
        self._presence_timer = timer

    def _tick_presence(self) -> None:
        if not self.isVisible() or self._refresh_pending:
            return
        self.refresh()

    # ----- 发送文件 / 云端 / 设备 -----
    def _on_send_file(self) -> None:
        peer_key = self.chat_panel.peer_key()
        if not peer_key:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, self._t("选择要发送的文件", "Choose a file to send")
        )
        if not path:
            return
        host_ctx = self._host_ctx() or {}
        uploader = host_ctx.get("upload_file")
        if not callable(uploader):
            self._notify(
                self._t("请先登录后再发送文件", "Please sign in before sending files")
            )
            return
        name = os.path.basename(path)

        def work():
            ref_id = uploader(path)
            if not ref_id:
                return {"error": {"code": "UPLOAD", "message": "upload failed"}}
            return _api_request(
                host_ctx,
                "POST",
                f"/messages/peer/{peer_key}",
                {
                    "kind": "file",
                    "body": name,
                    "file_ref": f"vault:{ref_id}",
                },
            )

        def done(res, err, _th):
            if err or not res or res.get("error"):
                self._notify(
                    self._t("文件发送失败", "Failed to send the file")
                )
                return
            data = res.get("data") or {}
            msg = data.get("message") or {}
            if msg:
                self.chat_panel.append_message(msg)

        _run_thread(self, work, done)

    def _on_share_cloud(self) -> None:
        host_ctx = self._host_ctx() or {}
        # 选择器挂在「当前活动窗口」上：聊天弹窗在最前面时，若挂在好友页
        # 就会被压在弹窗后面点不到（用户反馈的「弹出窗口下选不了」）。
        active = QtWidgets.QApplication.activeWindow()
        host = active if isinstance(active, QtWidgets.QWidget) else self
        picked = pick_cloud_for_share(host, host_ctx, self._t)
        if not picked:
            return
        targets = self._ask_share_targets(
            ", ".join(str(o.get("title") or o.get("ref_id") or "?") for o in picked)
        )
        if not targets:
            return
        for obj in picked:
            ref_id = str(obj.get("ref_id") or "")
            obj_title = str(obj.get("title") or ref_id)
            extra = share_extra_for(obj)
            for peer_key in targets:
                self._send_peer_message(
                    kind="share_archive",
                    body=obj_title,
                    file_ref=f"vault:{ref_id}",
                    extra=extra,
                    peer_key=peer_key,
                )
        if len(targets) > 1 or len(picked) > 1:
            self._notify(
                self._t(
                    f"已分享 {len(picked)} 项给 {len(targets)} 位好友",
                    f"Shared {len(picked)} item(s) with {len(targets)} friend(s)",
                )
            )

    def _ask_share_targets(self, object_title: str) -> List[str]:
        """弹多选；只有一位好友时跳过弹层直接发，少一次点击。"""
        peers = [
            f
            for f in self._friends
            if str(f.get("status") or "").lower() not in {"pending", "requested", "invited", "blocked"}
        ]
        if not peers:
            self._notify(self._t("还没有可以分享的好友", "No friends to share with yet"))
            return []
        current = self.chat_panel.peer_key()
        if len(peers) == 1:
            return [_peer_key(peers[0])] if _peer_key(peers[0]) else []
        dlg = _ShareTargetsDialog(
            t_fn=self._t,
            peers=peers,
            preselected=current,
            object_title=object_title,
            parent=self,
        )
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return []
        return dlg.selected_keys()

    def _share_row_from_payload(self, payload: dict) -> dict:
        """消息 payload → 云端动作要的行结构（ref_id / title / size / entity）。"""
        return share_row_from_payload(payload)

    def _on_share_download(self, payload: dict) -> None:
        """下载好友分享的对象（按分享消息授权，不占我的配额）。"""
        row = self._share_row_from_payload(payload)
        # 设备档案分享没有单一 ref_id：整份档案按 entity_id 逐个下载。
        if not row["ref_id"] and not row.get("entity_id"):
            self._notify(self._t("这条分享没有可下载的对象", "This share has nothing to download"))
            return
        handler = (self._host_ctx() or {}).get("share_download")
        if not callable(handler):
            self._notify(self._t("当前版本不支持下载分享文件", "Downloading shared files is unavailable"))
            return
        handler(row)

    def _on_share_copy(self, payload: dict) -> None:
        """保存一份到我的云盘（可关联设备，也可作为单独文件）。"""
        row = self._share_row_from_payload(payload)
        if not row["ref_id"] and not row.get("entity_id"):
            self._notify(self._t("这条分享没有可保存的对象", "This share has nothing to save"))
            return
        handler = (self._host_ctx() or {}).get("cloud_copy_from_share")
        if not callable(handler):
            self._notify(self._t("请先登录后再保存", "Please sign in to save"))
            return
        handler(row)

    def _on_my_shares(self) -> None:
        """头栏「我分享的」：回看自己发出的云端分享记录。"""
        handler = (self._host_ctx() or {}).get("show_my_shares")
        if callable(handler):
            handler()
            return
        self._notify(self._t("暂时无法查看分享记录", "Share records are unavailable"))

    def _on_share_device(self) -> None:
        """分享**一个**选中的设备档案（以前是把全部档案拼成文字发出去）。"""
        if not self.chat_panel.peer_key():
            return
        active = QtWidgets.QApplication.activeWindow()
        host = active if isinstance(active, QtWidgets.QWidget) else self
        picked = pick_device_for_share(host, self._host_ctx() or {}, self._t)
        if not picked:
            return
        self._send_peer_message(
            kind="share_archive",
            body=str(picked.get("title") or ""),
            file_ref=str(picked.get("file_ref") or ""),
            extra=dict(picked.get("extra") or {}),
        )

    def _on_more(self) -> None:
        if self._current_peer:
            self.detail_requested.emit(self._current_peer)

    # ----- 好友管理 -----
    def _on_invite(self, email: str) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "POST", "/friends/invite", {"email": email})

        def done(res, err, _th):
            self.refresh()
            dlg = self._add_dialog
            if dlg is None:
                return
            if err or not res or res.get("error"):
                # 后端拒绝（未注册 / 不能加自己等）按错误态回显，别吞掉
                code = str(((res or {}).get("error") or {}).get("code") or "")
                state = {
                    "FRIEND_002": "not_found",
                    "FRIEND_003": "self",
                }.get(code, "invalid")
                dlg.set_state(state)
                return
            dlg.on_probe_result("request_sent")

        _run_thread(self, work, done)

    def _open_add_friend(self) -> None:
        """打开加好友弹层；探测请求复用宿主 thread 机制。"""
        if self._add_dialog is None:
            dlg = _AddFriendDialog(t_fn=self._t, parent=self)
            dlg.invite_requested.connect(self._on_invite)
            self._add_dialog = dlg
        else:
            dlg = self._add_dialog
            dlg.retranslate(self._t)
            dlg.set_state("idle")
        dlg._probe_fn = self._probe_email  # noqa: SLF001 — 弹层与页共享同一实现
        dlg.show()
        dlg.raise_()
        dlg.activateWindow()
        dlg._input.setFocus()  # noqa: SLF001

    def _probe_email(self, email: str) -> None:
        host_ctx = self._host_ctx() or {}
        dlg = self._add_dialog

        def work():
            return _api_request(host_ctx, "POST", "/friends/probe", {"email": email})

        def done(res, err, _th):
            if dlg is None:
                return
            # 用户可能已经改了邮箱，过期结果丢弃
            if dlg.email() != email:
                return
            if err or not res or res.get("error"):
                dlg.on_probe_result("addable")
                return
            data = res.get("data") or {}
            state = str(data.get("state") or "addable")
            detail = ""
            name = str(data.get("display_name") or "").strip()
            if name:
                detail = name
            if not data.get("found", True):
                state = "not_found"
            dlg.on_probe_result(state, detail=detail)

        _run_thread(self, work, done)

    def _on_accept(self, fid: str) -> None:
        if not fid:
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "POST", f"/friends/{fid}/accept")

        def done(res, err, _th):
            # 以前只看 err，``res["error"]`` 被忽略：403/404 时界面毫无反应，
            # 用户会以为按钮没生效而反复点。
            self._after_request_action(res, err, self._t("接受好友申请失败", "Could not accept the request"))

        _run_thread(self, work, done)

    def _on_decline(self, fid: str) -> None:
        if not fid:
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "POST", f"/friends/{fid}/decline")

        def done(res, err, _th):
            self._after_request_action(res, err, self._t("拒绝好友申请失败", "Could not decline the request"))

        _run_thread(self, work, done)

    def _on_cancel(self, fid: str) -> None:
        """撤回我发出的申请：两个方向一起删，对方那边也随之消失。"""
        if not fid:
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "POST", f"/friends/{fid}/cancel")

        def done(res, err, _th):
            self._after_request_action(res, err, self._t("撤回申请失败", "Could not withdraw the request"))

        _run_thread(self, work, done)

    def _after_request_action(self, res, err, fail_title: str) -> None:
        """好友申请类操作的统一收尾：成功刷新，失败给出可读原因。"""
        code = ""
        msg = ""
        if isinstance(res, dict):
            e = res.get("error")
            if isinstance(e, dict):
                code = str(e.get("code") or "")
                msg = str(e.get("message") or "")
        if err is not None and not msg:
            msg = str(err)
        self.refresh()
        if not code and not msg:
            return
        if code == "FRIEND_006":
            text = self._t("已经是好友了，请用「删除好友」。", "You are already friends; use Remove friend.")
        elif code == "FRIEND_005":
            text = self._t("只有发起方可以撤回申请。", "Only the sender can withdraw the request.")
        elif code in {"401", "403"} or code.startswith("AUTH"):
            text = self._t("登录已过期，请重新登录。", "Session expired, please sign in again.")
        else:
            text = self._t(f"操作失败（{code or msg}）", f"Action failed ({code or msg})")
        QtWidgets.QMessageBox.warning(self, fail_title, text)

    def _on_remark_changed(self, peer_key: str, remark: str) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(
                host_ctx, "POST", f"/friends/peer/{peer_key}/remark", {"peer_id": peer_key, "remark": remark}
            )

        _run_thread(self, work, lambda r, e, t: None)

    def _on_toggle_block(self, peer: dict) -> None:
        peer_key = _peer_key(peer)
        if not peer_key:
            return
        blocked = str(peer.get("status") or "").lower() == "blocked"
        host_ctx = self._host_ctx() or {}
        action = "unblock" if blocked else "block"

        def work():
            return _api_request(host_ctx, "POST", f"/friends/peer/{peer_key}/{action}")

        def done(res, err, _th):
            self.refresh()

        _run_thread(self, work, done)

    def _on_remove_friend(self, peer: dict) -> None:
        peer_key = _peer_key(peer)
        if not peer_key:
            return
        yes = QtWidgets.QMessageBox.question(
            self,
            self._t("删除好友", "Remove friend"),
            self._t(
                f"确定删除好友 {peer_key}？聊天记录会同时清除。",
                f"Remove {peer_key}? Chat history will be cleared too.",
            ),
        )
        if yes != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "DELETE", f"/friends/peer/{peer_key}")

        def done(res, err, _th):
            self._current_peer = {}
            self.chat_panel.set_peer(None)
            self.detail_panel.set_peer(None, [])
            self.refresh()

        _run_thread(self, work, done)

    # ----- 云端数据 -----
    def _refresh_cloud(self) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            # 我的云端：vault 列表；好友分享：别人发给我的分享消息（/messages/shares）
            mine = _api_request(host_ctx, "GET", "/user/cloud/vault")
            shared = _api_request(host_ctx, "GET", "/messages/shares")
            return {"mine": mine, "shared": shared}

        def done(res, err, _th):
            if err or not res:
                return
            mine_rows = _vault_rows(((res.get("mine") or {}).get("data") or {}))
            shared_rows = _vault_rows(((res.get("shared") or {}).get("data") or {}))
            self.cloud_panel.set_rows(mine_rows, shared_rows)

        _run_thread(self, work, done)

    def _on_cloud_download(self, row: dict) -> None:
        host_ctx = self._host_ctx() or {}
        handler = host_ctx.get("cloud_download")
        if callable(handler):
            handler(row)
            return
        self._notify(self._t("下载功能未就绪", "Download is not available yet"))

    def _on_cloud_upload(self) -> None:
        host_ctx = self._host_ctx() or {}
        handler = host_ctx.get("cloud_upload")
        if callable(handler):
            handler()
            return
        self._notify(self._t("上传功能未就绪", "Upload is not available yet"))

    def _on_cloud_delete(self, row: dict) -> None:
        host_ctx = self._host_ctx() or {}
        handler = host_ctx.get("cloud_delete")
        if callable(handler):
            handler(row)
            self._refresh_cloud()

    def _on_cloud_copy(self, row: dict) -> None:
        """好友分享 → 保存到我的云盘（服务端复制，客户端零流量）。"""
        host_ctx = self._host_ctx() or {}
        handler = host_ctx.get("cloud_copy_from_share")
        if callable(handler):
            handler(row)
            self._refresh_cloud()

    def _on_cloud_share(self, row: dict) -> None:
        self._on_tab_changed(self.TAB_FRIENDS)
        self._seg.set_active(self.TAB_FRIENDS)  # type: ignore[attr-defined]
        self._notify(
            self._t(
                "请选择左侧好友，再点「云端」分享该对象",
                "Pick a friend on the left, then use Cloud to share it",
            )
        )

    # ----- 杂项 -----
    def _notify(self, text: str) -> None:
        box = QtWidgets.QMessageBox(self)
        box.setWindowTitle(self._t("提示", "Notice"))
        box.setText(text)
        box.setIcon(QtWidgets.QMessageBox.Icon.Information)
        box.exec()

    def toggle_detail(self) -> None:
        self._detail_open = not self._detail_open
        # 立刻落盘：下次启动按用户最后一次操作还原
        self._settings.setValue("ui/friends_detail_open", bool(self._detail_open))
        self._sync_detail_visibility()

    def _sync_detail_visibility(self) -> None:
        """右栏只在「选中了好友」且「详情开着」时才占位。

        未选好友时整栏收起：先给一屏空资料、再让用户自己去关，不是正常浏览顺序。
        """
        show = bool(self._current_peer) and self._detail_open
        self.detail_panel.setVisible(show)
        self._right_div.setVisible(show)

    def retranslate(self) -> None:
        """语言切换后重建静态文案（宿主在切语言时调用）。

        只改本页文字不够：三栏与云端面板里的标题/占位符/表头都是构造时写死的，
        所以逐个下发新的 ``t_fn`` 让它们自己重译。
        """
        self._t = lambda zh, en: zh if self._lang_zh() else en
        self._zh = _is_zh(self._t)
        self._title.setText(self._t("好友与云端数据", "Friends & cloud data"))
        self._desc.setText(
            self._t(
                "管理好友与会话，分享云端镜像与本地文件",
                "Manage friends and chats, share cloud images and local files",
            )
        )
        for key, (zh, en) in {
            self.TAB_FRIENDS: ("好友", "Friends"),
            self.TAB_CLOUD: ("云端数据", "Cloud data"),
        }.items():
            btn = self._seg.buttons.get(key)  # type: ignore[attr-defined]
            if btn is not None:
                btn.setText(self._t(zh, en))
        # 三栏与云端面板逐层重译（各自持有 t_fn 快照）
        for panel in (self.list_panel, self.chat_panel, self.detail_panel, self.cloud_panel):
            fn = getattr(panel, "retranslate", None)
            if callable(fn):
                fn(self._t)
        # 会话行的预览/时间文字在行内，重建一次最稳
        if getattr(self, "_load_error_raw", ("", "")) != ("", ""):
            self._load_error = ""
            self._render_load_error()
        if self._friends or self._conversations:
            self._refresh_friends()
