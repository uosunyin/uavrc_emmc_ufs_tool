"""消息中心（抽屉）+ 好友聊天（独立 QDialog）+ 好友详情（QDialog）。

好友主页面已拆到 ``ui/friends_page.py``（三栏 + 好友|云端数据分段）。
本模块保留：

- ``FriendsPage`` —— 三栏页面（从 ``ui.friends_page`` 重导出，兼容旧调用点）
- ``MessagesDrawer``  —— 顶部铃铛点出的右侧抽屉
- ``ChatDialog``  —— 单聊弹窗（二级入口：抽屉点会话、文件图谱分享完成）
- ``FriendDetailDialog``  —— 好友详情弹窗（二级入口：右栏「完整资料」）

风格：项目蓝 #2563EB / 灰阶背景 / 圆角 8-12, 所有图标走 SVG 通道,
无 emoji 字符。
"""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ui.chat_components import (
    Avatar,
    ChatInputBar,
    FileAttachmentCard,
    MessageBubble,
)
from ui.icons import nav_icon


def _state_text(t_fn, peer: dict) -> str:
    """抽屉/弹窗里的状态副标题：与会话头同一套 presence → status 降级。"""
    from ui.friends_page import _status_text

    return _status_text(t_fn, peer)


# ---- 颜色常量 ----
COLOR_PRIMARY = "#2563EB"
COLOR_PRIMARY_HOVER = "#1D4ED8"
COLOR_TEXT = "#111827"
COLOR_TEXT_SUB = "#6B7280"
COLOR_BORDER = "#E5E7EB"
COLOR_BG = "#FFFFFF"
COLOR_BG_SOFT = "#F5F6F8"
COLOR_DANGER = "#DC2626"
COLOR_HOVER = "#EFF6FF"
COLOR_SUCCESS = "#16A34A"
# 列表空态占位行的标记（与真实数据的 UserRole 分开，避免误删）
_EMPTY_ROLE = QtCore.Qt.ItemDataRole.UserRole + 1

# 与好友页同一套 8px 网格间距（避免跨模块导入造成循环依赖）
GAP_XS = 4
GAP_SM = 8
GAP_MD = 12
GAP_LG = 16


def _detail_divider() -> QtWidgets.QFrame:
    """详情弹窗内的 1px 横线：走 friendPaneDivider 的 horizontal 变体。"""
    line = QtWidgets.QFrame()
    line.setObjectName("friendPaneDivider")
    line.setProperty("orient", "h")
    line.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
    line.setFixedHeight(1)
    line.setSizePolicy(QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed)
    return line


# ============================================================================
# 共享：网络请求 + Worker（与旧实现保持一致，复用 app/worker.py）
# ============================================================================

def _run_thread(parent: QtCore.QObject, fn: Callable, done_cb: Callable) -> None:
    """跑后台请求。

    统一委托给 ``msg_api.run_thread``：QThread 不能挂父对象（父对象析构会连带
    销毁运行中的线程，Qt fail-fast 退出，Windows 上 0xC0000409），生命周期由
    ``msg_api._ACTIVE_JOBS`` 持有。这里保留同名包装只为兼容旧调用点。
    """
    from ui.msg_api import run_thread as _safe_run_thread  # type: ignore

    _safe_run_thread(parent, fn, done_cb)


def _api_request(
    host_ctx: Dict[str, Any],
    method: str,
    path: str,
    payload: Optional[dict] = None,
    timeout: float = 12.0,
) -> dict:
    """带 Bearer 的后端请求（统一走 ``msg_api.api_request``）。

    旧实现在这里又抄了一份：HTTP 错误只保留 ``reason``、丢掉响应体，且没有令牌时
    直接返回空 data，调用方分不清「失败」和「没有数据」。统一到一份实现后，错误码
    与 detail 都能透传到 UI。
    """
    from ui.msg_api import api_request as _shared_api_request  # type: ignore

    return _shared_api_request(host_ctx, method, path, payload, timeout)


# ============================================================================
# 好友列表页（嵌入 nav 的页）
# ============================================================================

# 好友主页面已迁移到 ui/friends_page.py（三栏 + 好友|云端数据分段）。
# 这里重导出，保持 app/main.py 与外部调用点不变。
from ui.friends_page import FriendsPage  # noqa: E402  (re-export)

# 兼容旧名字
MessagesPage = FriendsPage


# ============================================================================
# 顶部铃铛抽屉
# ============================================================================

class MessagesDrawer(QtWidgets.QWidget):
    """铃铛抽屉：右侧 360px, 三段(系统通知 / 好友请求 / 未读会话)。"""

    open_chat = QtCore.Signal(dict)  # 好友/会话 payload
    unread_changed = QtCore.Signal()  # 抽屉内读掉消息后，请宿主重新对账未读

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
        self._system_msgs: List[dict] = []
        self._friend_requests: List[dict] = []
        self._unread_conversations: List[dict] = []

        self.setWindowFlags(
            QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
        )
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setFixedWidth(380)
        self.setMinimumHeight(480)
        self.setStyleSheet(
            f"QWidget#DrawerRoot{{background:{COLOR_BG}; border:1px solid {COLOR_BORDER}; border-radius:12px;}}"
        )

        outer = QtWidgets.QVBoxLayout(self)
        # 透明窗口要留边距，否则 DrawerRoot 的 12px 圆角被窗口方角裁掉。
        outer.setContentsMargins(8, 8, 8, 8)
        outer.setSpacing(0)

        root = QtWidgets.QFrame()
        root.setObjectName("DrawerRoot")
        rl = QtWidgets.QVBoxLayout(root)
        rl.setContentsMargins(0, 0, 0, 0)
        rl.setSpacing(0)
        outer.addWidget(root)

        # 顶栏
        header = QtWidgets.QWidget()
        hl = QtWidgets.QHBoxLayout(header)
        hl.setContentsMargins(16, 14, 12, 12)
        hl.setSpacing(8)
        title = QtWidgets.QLabel(self._t("消息中心", "Messages"))
        title.setStyleSheet(f"font-size:15px; font-weight:700; color:{COLOR_TEXT};")
        hl.addWidget(title)
        hl.addStretch(1)
        close_btn = QtWidgets.QPushButton()
        close_btn.setIcon(nav_icon("close", size=16))
        close_btn.setIconSize(QtCore.QSize(16, 16))
        close_btn.setFixedSize(24, 24)
        close_btn.setStyleSheet(
            "QPushButton{background:transparent; border:none; border-radius:6px;}"
            "QPushButton:hover{background:#F3F4F6;}"
        )
        close_btn.clicked.connect(self.hide)
        hl.addWidget(close_btn)
        rl.addWidget(header)

        # 搜索框
        search_row = QtWidgets.QWidget()
        sl = QtWidgets.QHBoxLayout(search_row)
        sl.setContentsMargins(16, 0, 16, 12)
        sl.setSpacing(0)
        search = QtWidgets.QLineEdit()
        search.setPlaceholderText(self._t("搜索", "Search"))
        search.setStyleSheet(
            f"QLineEdit{{background:{COLOR_BG_SOFT}; border:1px solid {COLOR_BORDER};"
            f" border-radius:8px; padding:6px 10px; color:{COLOR_TEXT};}}"
            f"QLineEdit:focus{{border-color:{COLOR_PRIMARY}; background:{COLOR_BG};}}"
        )
        # 放大镜只挂在输入框自带的 action 上：以前另外手摆了一个 icon_wrap，
        # 加上一个没入布局的 search_icon，屏幕上就出现两个放大镜。
        search.addAction(nav_icon("search", size=14), QtWidgets.QLineEdit.ActionPosition.LeadingPosition)
        sl.addWidget(search)
        rl.addWidget(search_row)
        search.textChanged.connect(self._on_search_changed)

        # 三段 Tab
        self._tabs = QtWidgets.QTabWidget()
        # documentMode 会给 Tab 画直角分隔与直角 pane，与抽屉的 12px 圆角冲突。
        self._tabs.setDocumentMode(False)
        self._tabs.setStyleSheet(
            f"QTabWidget::pane{{border:none; background:{COLOR_BG};}}"
            f"QTabBar{{background:transparent;}}"
            f"QTabBar::tab{{background:transparent; color:{COLOR_TEXT_SUB};"
            f" padding:7px 14px; margin:0 4px 8px 4px; border:none; border-radius:8px;}}"
            f"QTabBar::tab:hover{{background:{COLOR_HOVER};}}"
            f"QTabBar::tab:selected{{background:{COLOR_PRIMARY}; color:#FFFFFF; font-weight:600;}}"
        )
        self._system_list = self._make_list()
        self._requests_list = self._make_list()
        self._unread_list = self._make_list()
        self._system_list.itemClicked.connect(self._on_system_item_clicked)
        self._requests_list.itemClicked.connect(self._on_request_item_clicked)
        self._unread_list.itemClicked.connect(self._on_unread_item_clicked)

        self._tabs.addTab(self._system_list, self._t("通知", "Notices"))
        self._tabs.addTab(self._requests_list, self._t("请求", "Requests"))
        self._tabs.addTab(self._unread_list, self._t("未读", "Unread"))
        rl.addWidget(self._tabs, 1)

    def _make_list(self) -> QtWidgets.QListWidget:
        lw = QtWidgets.QListWidget()
        # 行间用留白 + 圆角 hover，不再铺满整行的直角下划线。
        lw.setSpacing(0)
        lw.setStyleSheet(
            f"QListWidget{{background:{COLOR_BG}; border:none; padding:0 8px 8px 8px;}}"
            f"QListWidget::item{{padding:9px 10px; margin:2px 0; border:none; border-radius:8px;"
            f" color:{COLOR_TEXT};}}"
            f"QListWidget::item:hover{{background:{COLOR_HOVER};}}"
            f"QListWidget::item:selected{{background:{COLOR_HOVER}; color:{COLOR_TEXT};}}"
        )
        return lw

    def _set_empty(self, lw: QtWidgets.QListWidget, text: str) -> None:
        """空 Tab 补一句占位：否则打开抽屉是一片白，看不出是「空」还是「没加载」。"""
        # 先摘掉上一轮留下的占位行（用哨兵标记，绝不误删真实数据行）
        for i in reversed(range(lw.count())):
            if lw.item(i).data(_EMPTY_ROLE):
                lw.takeItem(i)
        if lw.count() > 0:
            return
        item = QtWidgets.QListWidgetItem(text)
        item.setData(_EMPTY_ROLE, True)
        item.setFlags(QtCore.Qt.ItemFlag.NoItemFlags)
        item.setForeground(QtGui.QBrush(QtGui.QColor(COLOR_TEXT_SUB)))
        lw.addItem(item)

    # ----- 公开 -----
    def refresh(self) -> None:
        self._refresh_system()
        self._refresh_requests()
        self._refresh_unread()

    # ----- 系统通知 -----
    def _refresh_system(self) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", "/messages/system?limit=50")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            data = res.get("data") or {}
            self._system_msgs = data.get("messages") or []
            self._system_list.clear()
            for m in self._system_msgs:
                title = str(m.get("title") or self._t("通知", "Notice"))
                body = str(m.get("body") or "")
                created = str(m.get("created_at") or "")[:19].replace("T", " ")
                marker = "● " if not m.get("read_at") else "   "
                item = QtWidgets.QListWidgetItem(f"{marker}{title}\n{body[:80]}\n{created}")
                item.setData(QtCore.Qt.ItemDataRole.UserRole, m)
                self._system_list.addItem(item)
            self._set_empty(
                self._system_list,
                self._t("暂无通知", "No notifications yet"),
            )

        _run_thread(self, work, done)

    def _on_system_item_clicked(self, item) -> None:
        if item is None:
            return
        m = item.data(QtCore.Qt.ItemDataRole.UserRole) or {}
        if not m.get("read_at"):
            host_ctx = self._host_ctx() or {}
            mid = m.get("id") or m.get("message_id")
            if mid:
                def work():
                    return _api_request(host_ctx, "POST", f"/messages/system/{mid}/read")

                def done(_r, _e, _t):
                    # 读掉一条就请宿主对账，而不是只在点铃铛那一刻清零
                    self.unread_changed.emit()

                _run_thread(self, work, done)
            # 视觉立即去除未读点
            text = item.text().lstrip("●").lstrip()
            item.setText(f"   {text}")

    # ----- 好友请求 -----
    def _refresh_requests(self) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", "/friends")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            data = res.get("data") or {}
            all_friends = data.get("friends") or []
            # 抽屉里只列「他加我、等我接受」的（incoming=True）；
            # 我发出去的那些不该出现「接受」按钮，否则点了等于接受自己的申请
            self._friend_requests = [
                f
                for f in all_friends
                if str(f.get("status") or "").lower() in {"pending", "requested", "invited", "incoming"}
                and bool(f.get("incoming", str(f.get("status") or "").lower() in {"invited", "incoming"}))
            ]
            self._requests_list.clear()
            for f in self._friend_requests:
                email = str(
                    f.get("remark") or f.get("display_name") or f.get("peer_email") or f.get("peer_id") or "?"
                )
                fid = str(f.get("id") or f.get("friendship_id") or "")
                item = QtWidgets.QListWidgetItem(email)
                item.setData(QtCore.Qt.ItemDataRole.UserRole, f)
                # 自定义 widget: 行内按钮
                wrap = QtWidgets.QWidget()
                wl = QtWidgets.QHBoxLayout(wrap)
                wl.setContentsMargins(0, 0, 0, 0)
                wl.setSpacing(8)
                avatar = Avatar(email[:1].upper() or "?", size=32)
                wl.addWidget(avatar)
                lbl = QtWidgets.QLabel(email)
                lbl.setStyleSheet(f"color:{COLOR_TEXT}; font-size:13px;")
                wl.addWidget(lbl, 1)
                accept_btn = QtWidgets.QPushButton(self._t("接受", "Accept"))
                accept_btn.setStyleSheet(
                    f"QPushButton{{background:{COLOR_SUCCESS}; color:#FFFFFF; border:none; border-radius:6px; padding:3px 10px;}}"
                )
                accept_btn.clicked.connect(lambda _=False, x=fid: self._accept_friend(x))
                wl.addWidget(accept_btn)
                self._requests_list.addItem(item)
                self._requests_list.setItemWidget(item, wrap)
            self._set_empty(
                self._requests_list,
                self._t("暂无好友请求", "No friend requests"),
            )

        _run_thread(self, work, done)

    def _on_request_item_clicked(self, item) -> None:
        if item is None:
            return
        f = item.data(QtCore.Qt.ItemDataRole.UserRole) or {}
        fid = str(f.get("id") or f.get("friendship_id") or "")
        if fid:
            self._accept_friend(fid)

    def _accept_friend(self, fid: str) -> None:
        if not fid:
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "POST", f"/friends/{fid}/accept")

        def done(res, err, _th):
            self._refresh_requests()

        _run_thread(self, work, done)

    # ----- 未读会话 -----
    def _refresh_unread(self) -> None:
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", "/messages/conversations")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            data = res.get("data") or {}
            self._unread_conversations = data.get("conversations") or []
            self._unread_list.clear()
            for c in self._unread_conversations:
                email = str(c.get("peer_email") or c.get("peer_id") or "?")
                preview = str(c.get("last_body") or "")
                badge = int(c.get("unread") or 0)
                line = f"{email}\n{preview[:60]}"
                if badge:
                    line = f"[{badge}] " + line
                item = QtWidgets.QListWidgetItem(line)
                item.setData(QtCore.Qt.ItemDataRole.UserRole, c)
                self._unread_list.addItem(item)
            self._set_empty(
                self._unread_list,
                self._t("暂无未读消息", "No unread messages"),
            )

        _run_thread(self, work, done)

    def _on_unread_item_clicked(self, item) -> None:
        if item is None:
            return
        c = item.data(QtCore.Qt.ItemDataRole.UserRole) or {}
        self.open_chat.emit(c)
        self.hide()

    # ----- 搜索 -----
    def _on_search_changed(self, text: str) -> None:
        text = (text or "").lower().strip()
        # 简化: 在当前 tab 内过滤
        current = self._tabs.currentWidget()
        if not isinstance(current, QtWidgets.QListWidget):
            return
        for i in range(current.count()):
            it = current.item(i)
            visible = (not text) or (text in it.text().lower())
            it.setHidden(not visible)

    # ----- 抽屉定位 -----
    def position_under_bell(self, bell_widget: QtWidgets.QWidget) -> None:
        """把抽屉放到 bell 右下, 父窗口内。"""
        try:
            top_left = bell_widget.mapToGlobal(QtCore.QPoint(bell_widget.width(), 0))
            host_window = self.parent()
            if host_window is not None:
                top_left = bell_widget.mapTo(host_window, QtCore.QPoint(bell_widget.width(), bell_widget.height()))
            self.move(top_left.x() - self.width() + bell_widget.width(), top_left.y() + 4)
        except Exception:
            pass


# ============================================================================
# 聊天弹窗（主对话）
# ============================================================================

class ChatDialog(QtWidgets.QDialog):
    """单聊 QDialog: 顶栏 / 消息列表 / 输入栏。"""

    read_done = QtCore.Signal()  # 会话标已读后通知宿主对账未读

    def __init__(
        self,
        peer_payload: dict,
        host_ctx_fn: Callable[[], Dict[str, Any]],
        lang_zh: Callable[[], bool],
        t_fn: Callable[[str, str], str],
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._peer = peer_payload or {}
        self._host_ctx = host_ctx_fn
        self._lang_zh = lang_zh
        self._t = t_fn
        self._messages: List[dict] = []
        self._do_not_disturb = False  # 本地缓存
        self._blacklisted = False  # 本地

        peer_email = str(self._peer.get("peer_email") or self._peer.get("peer_id") or "")
        self.setWindowTitle(self._t("与 %s 聊天" if self._lang_zh() else "Chat with %s", peer_email) if False else f"{peer_email}")
        self.resize(640, 720)
        self.setMinimumSize(480, 520)
        self.setStyleSheet(f"QDialog{{background:{COLOR_BG};}}")

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶栏
        header = QtWidgets.QWidget()
        header.setStyleSheet(f"background:{COLOR_BG}; border-bottom:1px solid {COLOR_BORDER};")
        hl = QtWidgets.QHBoxLayout(header)
        hl.setContentsMargins(12, 10, 12, 10)
        hl.setSpacing(10)
        avatar = Avatar(peer_email[:1].upper() or "?", size=36)
        hl.addWidget(avatar)
        title_box = QtWidgets.QVBoxLayout()
        title_box.setContentsMargins(0, 0, 0, 0)
        title_box.setSpacing(0)
        name_lbl = QtWidgets.QLabel(peer_email or self._t("未知", "Unknown"))
        name_lbl.setStyleSheet(f"color:{COLOR_TEXT}; font-size:14px; font-weight:600;")
        title_box.addWidget(name_lbl)
        state_lbl = QtWidgets.QLabel(_state_text(self._t, self._peer))
        state_lbl.setStyleSheet(f"color:{COLOR_TEXT_SUB}; font-size:11px;")
        title_box.addWidget(state_lbl)
        hl.addLayout(title_box, 1)
        self._more_btn = QtWidgets.QToolButton()
        self._more_btn.setIcon(nav_icon("more", size=20))
        self._more_btn.setIconSize(QtCore.QSize(20, 20))
        self._more_btn.setAutoRaise(True)
        self._more_btn.setFixedSize(32, 32)
        self._more_btn.setStyleSheet(
            "QToolButton{background:transparent; border:none; border-radius:6px;}"
            "QToolButton:hover{background:#F3F4F6;}"
        )
        self._more_btn.clicked.connect(self._on_more_clicked)
        hl.addWidget(self._more_btn)
        close_btn = QtWidgets.QToolButton()
        close_btn.setIcon(nav_icon("close", size=16))
        close_btn.setIconSize(QtCore.QSize(16, 16))
        close_btn.setAutoRaise(True)
        close_btn.setFixedSize(28, 28)
        close_btn.setStyleSheet(
            "QToolButton{background:transparent; border:none; border-radius:6px;}"
            "QToolButton:hover{background:#F3F4F6;}"
        )
        close_btn.clicked.connect(self.close)
        hl.addWidget(close_btn)
        root.addWidget(header)

        # 消息列表
        self._msg_list = QtWidgets.QListWidget()
        self._msg_list.setStyleSheet(
            f"QListWidget{{background:{COLOR_BG_SOFT}; border:none;}}"
            f"QListWidget::item{{border:none; padding:0;}}"
        )
        self._msg_list.setVerticalScrollMode(QtWidgets.QAbstractItemView.ScrollMode.ScrollPerPixel)
        self._msg_list.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        root.addWidget(self._msg_list, 1)

        # 输入栏
        input_wrap = QtWidgets.QWidget()
        input_wrap.setStyleSheet(f"background:{COLOR_BG}; border-top:1px solid {COLOR_BORDER};")
        iwl = QtWidgets.QVBoxLayout(input_wrap)
        iwl.setContentsMargins(12, 8, 12, 12)
        iwl.setSpacing(0)
        self._input = ChatInputBar(self._lang_zh())
        self._input.text_submitted.connect(self._on_text_submitted)
        self._input.file_requested.connect(self._on_file_requested)
        iwl.addWidget(self._input)
        root.addWidget(input_wrap)

        self._refresh_messages()

    def peer_payload(self) -> dict:
        return self._peer

    def _my_id(self) -> str:
        ctx = self._host_ctx() or {}
        return str(ctx.get("user_id") or "")

    def _refresh_messages(self) -> None:
        peer_id = str(self._peer.get("peer_id") or self._peer.get("peer_email") or "")
        if not peer_id:
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", f"/messages/peer/{peer_id}?limit=80")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            data = res.get("data") or {}
            self._messages = data.get("messages") or []
            self._render_messages()
            # 标已读
            def mark():
                return _api_request(host_ctx, "POST", f"/messages/peer/{peer_id}/read")

            def marked(_r, _e, _t):
                # 会话已读后请宿主重新对账未读角标
                self.read_done.emit()

            _run_thread(self, mark, marked)

        _run_thread(self, work, done)

    def _render_messages(self) -> None:
        self._msg_list.clear()
        my_id = self._my_id()
        for m in self._messages:
            who = "me" if str(m.get("from_user") or "") == my_id else "peer"
            self._append_message(m, who=who, scroll=False)
        self._msg_list.scrollToBottom()

    def _append_message(self, m: dict, *, who: str, scroll: bool = True) -> None:
        item = QtWidgets.QListWidgetItem()
        bubble = MessageBubble(who=who, payload=m, t_zh=self._lang_zh())
        item.setSizeHint(bubble.sizeHint())
        self._msg_list.addItem(item)
        self._msg_list.setItemWidget(item, bubble)
        if scroll:
            self._msg_list.scrollToBottom()

    # ----- 发送 -----
    def _on_text_submitted(self, text: str) -> None:
        peer_id = str(self._peer.get("peer_id") or self._peer.get("peer_email") or "")
        if not peer_id or not text:
            return
        host_ctx = self._host_ctx() or {}
        # 先乐观显示
        optimistic = {
            "body": text,
            "kind": "text",
            "from_user": self._my_id(),
            "from_email": host_ctx.get("user_email") or "",
        }
        self._messages.append(optimistic)
        self._append_message(optimistic, who="me")

        def work():
            return _api_request(host_ctx, "POST", f"/messages/peer/{peer_id}", {"kind": "text", "body": text})

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            # 用真实返回替换
            data = res.get("data") or {}
            real = data.get("message") or {}
            if real:
                self._messages[-1] = real
                self._render_messages()

        _run_thread(self, work, done)

    def _on_file_requested(self) -> None:
        peer_id = str(self._peer.get("peer_id") or self._peer.get("peer_email") or "")
        if not peer_id:
            return
        path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, self._t("选择本地文件", "Choose local file")
        )
        if not path:
            return
        host_ctx = self._host_ctx() or {}
        name = os.path.basename(path)

        optimistic = {
            "body": name,
            "kind": "file",
            "file_ref": path,
            "from_user": self._my_id(),
            "from_email": host_ctx.get("user_email") or "",
        }
        self._messages.append(optimistic)
        self._append_message(optimistic, who="me")

        def work():
            return _api_request(
                host_ctx,
                "POST",
                f"/messages/peer/{peer_id}",
                {"kind": "file", "body": name, "file_ref": path},
            )

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            data = res.get("data") or {}
            real = data.get("message") or {}
            if real:
                self._messages[-1] = real
                self._render_messages()

        _run_thread(self, work, done)

    # ----- SSE -----
    def on_sse_event(self, payload: dict) -> None:
        evt = str(payload.get("event") or "")
        if evt != "message":
            return
        data = payload.get("data") or payload
        if str(data.get("peer_id") or "") != str(self._peer.get("peer_id") or self._peer.get("peer_email") or ""):
            return
        if str(data.get("from_user") or "") == self._my_id():
            return
        self._messages.append(data)
        self._append_message(data, who="peer")

    # ----- 顶栏「…」 -----
    def _on_more_clicked(self) -> None:
        dlg = FriendDetailDialog(
            self._peer,
            host_ctx_fn=self._host_ctx,
            lang_zh=self._lang_zh,
            t_fn=self._t,
            do_not_disturb=self._do_not_disturb,
            parent=self,
        )
        if dlg.exec() == QtWidgets.QDialog.DialogCode.Accepted:
            self._do_not_disturb = dlg.do_not_disturb()
            self._blacklisted = dlg.blacklisted()
            self._input.set_enabled_send(not self._blacklisted)


# ============================================================================
# 好友详情弹窗
# ============================================================================

class FriendDetailDialog(QtWidgets.QDialog):
    """好友资料/文件/设置。"""

    def __init__(
        self,
        peer_payload: dict,
        host_ctx_fn: Callable[[], Dict[str, Any]],
        lang_zh: Callable[[], bool],
        t_fn: Callable[[str, str], str],
        *,
        do_not_disturb: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._peer = peer_payload or {}
        self._host_ctx = host_ctx_fn
        self._lang_zh = lang_zh
        self._t = t_fn
        self._dnd = do_not_disturb

        self.setWindowTitle(self._t("好友详情", "Friend details"))
        self.resize(420, 560)
        self.setObjectName("friendDetailDialog")

        root = QtWidgets.QVBoxLayout(self)
        root.setContentsMargins(0, 0, 0, 0)
        root.setSpacing(0)

        # 顶：头像 + 邮箱 + 状态；与下部用 1px 横线分隔（原来给 QWidget 挂 border-bottom，普通 QWidget 不绘制）
        head = QtWidgets.QWidget()
        hl = QtWidgets.QVBoxLayout(head)
        hl.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_MD)
        hl.setSpacing(GAP_SM)
        hl.setAlignment(QtCore.Qt.AlignmentFlag.AlignHCenter)
        email = str(self._peer.get("peer_email") or self._peer.get("peer_id") or "?")
        avatar = Avatar(email[:1].upper() or "?", size=64)
        hl.addWidget(avatar, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
        name = QtWidgets.QLabel(email)
        name.setObjectName("pageTitle")
        name.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        hl.addWidget(name)
        sub = QtWidgets.QLabel(_state_text(self._t, self._peer))
        sub.setObjectName("pageDesc")
        sub.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        hl.addWidget(sub)
        root.addWidget(head)
        head_div = _detail_divider()
        root.addWidget(head_div)

        # 分段切换（资料 / 文件 / 设置）：与好友页同一套 segTabs 观感，而不是 QTabWidget 默认页签
        self._seg: Dict[str, Any] = {}
        seg_host = QtWidgets.QWidget()
        seg_lay = QtWidgets.QHBoxLayout(seg_host)
        seg_lay.setContentsMargins(GAP_LG, GAP_MD, GAP_LG, GAP_SM)
        seg_lay.setSpacing(0)
        tabs_wrap = QtWidgets.QWidget()
        tabs_wrap.setObjectName("segTabs")
        tabs_inner = QtWidgets.QHBoxLayout(tabs_wrap)
        tabs_inner.setContentsMargins(GAP_XS, GAP_XS, GAP_XS, GAP_XS)
        tabs_inner.setSpacing(0)

        self._stack = QtWidgets.QStackedWidget()
        pages = (
            ("info", self._t("资料", "Profile"), self._build_info_tab()),
            ("files", self._t("文件", "Files"), self._build_files_tab()),
            ("settings", self._t("设置", "Settings"), self._build_settings_tab()),
        )
        for key, label, widget in pages:
            btn = QtWidgets.QPushButton(label)
            btn.setObjectName("segTab")
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._on_seg_clicked(k))
            self._seg[key] = btn
            tabs_inner.addWidget(btn)
            self._stack.addWidget(widget)
        seg_lay.addWidget(tabs_wrap, 1)
        root.addWidget(seg_host)
        root.addWidget(self._stack, 1)
        self._on_seg_clicked("info")

        # 底部动作：次要在左、主操作在右
        btn_row = QtWidgets.QHBoxLayout()
        btn_row.setContentsMargins(GAP_LG, GAP_MD, GAP_LG, GAP_LG)
        btn_row.setSpacing(GAP_SM)
        btn_row.addStretch(1)
        ok_btn = QtWidgets.QPushButton(self._t("完成", "Done"))
        ok_btn.setObjectName("primaryBtn")
        ok_btn.setFixedHeight(32)
        ok_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        ok_btn.clicked.connect(self.accept)
        btn_row.addWidget(ok_btn)
        root.addLayout(btn_row)

    def _on_seg_clicked(self, key: str) -> None:
        for k, btn in self._seg.items():
            active = k == key
            btn.setProperty("active", "true" if active else "false")
            btn.style().unpolish(btn)
            btn.style().polish(btn)
        idx = list(self._seg).index(key) if key in self._seg else 0
        self._stack.setCurrentIndex(idx)

    def _build_info_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)
        email = str(self._peer.get("peer_email") or self._peer.get("peer_id") or "?")
        peer_id = str(self._peer.get("peer_id") or "")
        # 「状态」行给可读文案；原始枚举只在无人值守的日志里出现
        status_text = _state_text(self._t, self._peer)
        for label, value in (
            (self._t("邮箱", "Email"), email),
            (self._t("ID", "ID"), peer_id or "—"),
            (self._t("状态", "Status"), status_text or "—"),
        ):
            row = QtWidgets.QHBoxLayout()
            row.setContentsMargins(0, 0, 0, 0)
            row.setSpacing(GAP_SM)
            l = QtWidgets.QLabel(label)
            l.setObjectName("paneFieldLabel")
            l.setFixedWidth(64)
            v = QtWidgets.QLabel(value)
            v.setObjectName("paneFieldValue")
            v.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)
            row.addWidget(l, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            row.addWidget(v, 1)
            lay.addLayout(row)

        lay.addWidget(_detail_divider())

        # 备注：与右栏同一接口（POST /friends/peer/{key}/remark），失焦即保存
        note_lbl = QtWidgets.QLabel(self._t("备注", "Note"))
        note_lbl.setObjectName("paneSectionTitle")
        lay.addWidget(note_lbl)
        self._note_edit = QtWidgets.QLineEdit(str(self._peer.get("remark") or ""))
        self._note_edit.setObjectName("formInput")
        self._note_edit.setPlaceholderText(self._t("仅自己可见", "Only visible to you"))
        self._note_edit.setFixedHeight(32)
        self._note_edit.editingFinished.connect(self._save_remark)
        lay.addWidget(self._note_edit)
        self._note_hint = QtWidgets.QLabel(self._t("仅本地生效，换机后需重设", "Stored for your account only"))
        self._note_hint.setObjectName("paneEmptyHint")
        lay.addWidget(self._note_hint)
        lay.addStretch(1)
        return w

    def _save_remark(self) -> None:
        """把备注写回服务端；空串表示清除。"""
        peer_key = str(self._peer.get("peer_id") or self._peer.get("peer_email") or "")
        if not peer_key:
            return
        remark = self._note_edit.text().strip()
        if remark == str(self._peer.get("remark") or ""):
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(
                host_ctx,
                "POST",
                f"/friends/peer/{peer_key}/remark",
                {"peer_id": peer_key, "remark": remark},
            )

        def done(res, err, _th):
            if err is not None or not isinstance(res, dict) or res.get("error"):
                self._note_hint.setText(self._t("备注保存失败", "Failed to save note"))
                return
            self._peer["remark"] = remark
            self._note_hint.setText(self._t("已保存", "Saved"))

        _run_thread(self, work, done)

    def _build_files_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_SM)
        title = QtWidgets.QLabel(self._t("历史文件", "File history"))
        title.setObjectName("paneSectionTitle")
        lay.addWidget(title)
        self._files_list = QtWidgets.QListWidget()
        self._files_list.setObjectName("cloudTable")
        lay.addWidget(self._files_list, 1)
        self._load_file_history()
        return w

    def _load_file_history(self) -> None:
        peer_id = str(self._peer.get("peer_id") or self._peer.get("peer_email") or "")
        if not peer_id:
            return
        host_ctx = self._host_ctx() or {}

        def work():
            return _api_request(host_ctx, "GET", f"/messages/peer/{peer_id}?kind=file&limit=80")

        def done(res, err, _th):
            if err or not res or res.get("error"):
                return
            data = res.get("data") or {}
            msgs = data.get("messages") or []
            self._files_list.clear()
            if not msgs:
                self._files_list.addItem(self._t("暂无文件", "No files yet"))
                return
            for m in msgs:
                name = str(m.get("body") or m.get("file_ref") or "?")
                created = str(m.get("created_at") or "")[:19].replace("T", " ")
                self._files_list.addItem(f"{name}\n{created}")

        _run_thread(self, work, done)

    def _build_settings_tab(self) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        dnd_row = QtWidgets.QHBoxLayout()
        dnd_row.setContentsMargins(0, 0, 0, 0)
        dnd_lbl = QtWidgets.QLabel(self._t("免打扰", "Do not disturb"))
        dnd_lbl.setObjectName("paneFieldValue")
        dnd_row.addWidget(dnd_lbl)
        dnd_row.addStretch(1)
        dnd_switch = QtWidgets.QCheckBox()
        dnd_switch.setChecked(self._dnd)
        dnd_switch.setStyleSheet(
            f"QCheckBox{{spacing:{GAP_SM}px;}}"
            f"QCheckBox::indicator{{width:36px; height:20px;}}"
            f"QCheckBox::indicator:unchecked{{background:#E5E7EB; border-radius:10px;}}"
            f"QCheckBox::indicator:checked{{background:{COLOR_PRIMARY}; border-radius:10px;}}"
        )
        dnd_switch.toggled.connect(self._set_dnd)
        dnd_row.addWidget(dnd_switch)
        lay.addLayout(dnd_row)

        bl_row = QtWidgets.QHBoxLayout()
        bl_row.setContentsMargins(0, 0, 0, 0)
        bl_lbl = QtWidgets.QLabel(self._t("加入黑名单", "Block"))
        bl_lbl.setObjectName("paneFieldValue")
        bl_row.addWidget(bl_lbl)
        bl_row.addStretch(1)
        bl_switch = QtWidgets.QCheckBox()
        bl_switch.setStyleSheet(dnd_switch.styleSheet())
        bl_switch.toggled.connect(self._set_blocked)
        bl_row.addWidget(bl_switch)
        lay.addLayout(bl_row)

        lay.addWidget(_detail_divider())

        # 分组
        grp_lbl = QtWidgets.QLabel(self._t("分组（本地）", "Group (local)"))
        grp_lbl.setObjectName("paneSectionTitle")
        lay.addWidget(grp_lbl)
        grp_edit = QtWidgets.QLineEdit()
        grp_edit.setObjectName("formInput")
        grp_edit.setFixedHeight(32)
        grp_edit.setPlaceholderText(self._t("例如：同事 / 客户", "e.g. Colleagues / Customers"))
        lay.addWidget(grp_edit)

        lay.addStretch(1)
        tip = QtWidgets.QLabel(self._t("免打扰与黑名单仅在本设备生效；同步到服务端留待后续。", "DND and block are local only; server sync is a future task."))
        tip.setWordWrap(True)
        tip.setObjectName("paneEmptyHint")
        lay.addWidget(tip)
        return w

    def _set_dnd(self, on: bool) -> None:
        self._dnd = on

    def _set_blocked(self, on: bool) -> None:
        self._bl = on

    def do_not_disturb(self) -> bool:
        return bool(self._dnd)

    def blacklisted(self) -> bool:
        return bool(getattr(self, "_bl", False))
