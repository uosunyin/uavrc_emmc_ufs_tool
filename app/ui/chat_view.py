"""聊天主视图：头栏 + 消息区 + 输入栏（内嵌面板与弹窗共用一套）。

为什么抽出来：``friends_page._ChatPanel``（内嵌三栏）和 ``messages_page.ChatDialog``
（弹窗）各自实现了一遍头栏、气泡渲染、发送和 SSE 过滤，于是同一个 bug 要修两处、
而且两边行为还不一致（弹窗按 ``peer_id`` 过滤把消息全丢了、历史一处倒序一处正序）。
这里只保留一份实现，两处都变成薄壳。

消息来源：聊天记录默认在本地（``app/chat``），服务端只做投递中转。本视图通过
``history`` 读本地库，通过 ``send`` 发消息，SSE 由宿主调用 ``on_sse_event`` 转发。
"""
from __future__ import annotations

from datetime import datetime
from typing import Any, Callable, Dict, List, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ui import theme
from ui.chat_components import Avatar, ChatInputBar, MessageBubble, day_key, format_day_label
from ui.icons import nav_icon
from ui.peer_status import presence_pill

GAP_XS = 4
GAP_SM = 8
GAP_MD = 12
GAP_LG = 16

# 同一条消息可能同时从 SSE 和 HTTP 回包到达：统一按 id 去重。
_PAGE_SIZE = 50


def _presence_pill_text(t_fn: Callable[[str, str], str], presence: str) -> tuple[str, str]:
    """presence → (文案, 属性值)。属性值给 QSS 上色（online 绿 / away 灰 / offline 淡）。"""
    return presence_pill(t_fn, {"presence": presence})


class ChatView(QtWidgets.QWidget):
    """会话主视图。宿主负责取数据（``history`` / ``send``），本视图只管展示。

    必需的回调（都在 ``host`` 字典里，缺省时降级为不可用而不是崩溃）：

    - ``history(peer_id, before, limit) -> [msg]``：读本地历史（时间正序）
    - ``send(peer_id, kind, body, file_ref, extra) -> tmp_id``：发消息
    - ``mark_read(peer_id)``：标已读
    - ``peer_info(peer_id) -> dict``：可选的 presence / avatar
    - ``avatar_for(url, cb)``：头像下载
    """

    text_submitted = QtCore.Signal(str)
    file_requested = QtCore.Signal()
    cloud_requested = QtCore.Signal()
    # 头栏「我分享的」：回看已发出的分享记录（与输入栏的 cloud_requested 区分）
    shares_requested = QtCore.Signal()
    device_requested = QtCore.Signal()
    more_requested = QtCore.Signal()
    popout_requested = QtCore.Signal(dict)
    link_copy_requested = QtCore.Signal(str)
    share_download_requested = QtCore.Signal(dict)
    share_copy_requested = QtCore.Signal(dict)
    # 撤回自己发出的消息（右键气泡 → 撤回）
    recall_requested = QtCore.Signal(dict)
    read_done = QtCore.Signal(str)

    def __init__(
        self,
        *,
        t_fn: Callable[[str, str], str],
        host: Optional[Dict[str, Any]] = None,
        compact: bool = False,
        show_popout: bool = False,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._zh = t_fn("是", "yes") == "是"
        self._host: Dict[str, Any] = dict(host or {})
        self._compact = bool(compact)
        self._show_popout = bool(show_popout)
        self._peer: dict = {}
        self._my_id = ""
        self._my_email = ""
        self._my_avatar_url = ""
        self._my_label = ""
        self._rows: List[dict] = []
        self._bubbles: List[QtWidgets.QWidget] = []
        self._seen_ids: set = set()
        self._last_day = ""
        self._last_minute = ""
        self._last_sender = ""
        self._drafts: Dict[str, str] = {}
        self._at_bottom = True
        self._loading = False
        self._unread_after: str = ""

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        lay.addWidget(self._build_header())

        # ---- 消息区 ----
        self._scroll = QtWidgets.QScrollArea()
        self._scroll.setObjectName(theme.PANE_SCROLL)
        self._scroll.setWidgetResizable(True)
        self._scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        body = QtWidgets.QWidget()
        body.setObjectName(theme.CHAT_SCROLL_BODY)
        self._msg_lay = QtWidgets.QVBoxLayout(body)
        self._msg_lay.setContentsMargins(GAP_LG, GAP_MD, GAP_LG, GAP_MD)
        self._msg_lay.setSpacing(GAP_SM)
        self._msg_lay.addStretch(1)

        # 顶部「加载更早」：只有还有更早的页时才显示
        self._load_more = QtWidgets.QPushButton(self._t("加载更早的消息", "Load earlier messages"))
        self._load_more.setObjectName(theme.BTN_GHOST)
        self._load_more.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._load_more.setFixedHeight(28)
        self._load_more.clicked.connect(self._on_load_more)
        self._load_more.setVisible(False)
        self._msg_lay.insertWidget(0, self._load_more)

        self._empty = QtWidgets.QLabel(
            self._t("选择左侧好友开始聊天", "Pick a friend on the left to start chatting")
        )
        self._empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._empty.setStyleSheet("color:#6B7280; font-size:12px; padding:24px 0;")
        self._msg_lay.insertWidget(1, self._empty)

        self._scroll.setWidget(body)
        lay.addWidget(self._scroll, 1)

        # 「新消息 ↓」浮标：覆盖在消息区右下角，回看历史时新消息不抢滚动位置
        self._new_badge = QtWidgets.QPushButton(self._t("新消息 ↓", "New messages ↓"), self)
        self._new_badge.setObjectName(theme.CHAT_NEW_BADGE)
        self._new_badge.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._new_badge.clicked.connect(self._scroll_to_bottom)
        self._new_badge.setVisible(False)

        # ---- 输入区 ----
        self._input_wrap = QtWidgets.QWidget()
        self._input_wrap.setObjectName(theme.CHAT_INPUT_WRAP)
        iwl = QtWidgets.QVBoxLayout(self._input_wrap)
        iwl.setContentsMargins(GAP_MD, GAP_MD, GAP_MD, GAP_MD)
        iwl.setSpacing(0)
        self._input = ChatInputBar(self._zh)
        self._input.text_submitted.connect(self._on_text_submitted)
        self._input.file_requested.connect(self.file_requested.emit)
        self._input.cloud_requested.connect(self.cloud_requested.emit)
        iwl.addWidget(self._input)
        lay.addWidget(self._input_wrap)

        self._scroll.verticalScrollBar().valueChanged.connect(self._on_scrolled)
        # 布局是异步的：插入气泡后 maximum 还没更新，单次 singleShot(0) 常常滚不到位
        # （用户反馈「发完消息不滚动」）。改成「等范围变化再滚」。
        self._scroll.verticalScrollBar().rangeChanged.connect(self._on_range_changed)
        self._pending_bottom = False
        self._auto_scrolling = False
        self._newest_id = ""
        self.set_peer(None)

    # ------------------------------------------------------------------
    # 头栏
    # ------------------------------------------------------------------
    def _build_header(self) -> QtWidgets.QWidget:
        header = QtWidgets.QWidget()
        header.setObjectName(theme.CHAT_HEADER)
        header.setFixedHeight(56 if self._compact else 64)
        hl = QtWidgets.QHBoxLayout(header)
        hl.setContentsMargins(GAP_MD, GAP_SM, GAP_MD, GAP_SM)
        hl.setSpacing(GAP_SM)

        self._avatar = Avatar("", size=32 if self._compact else 36)
        hl.addWidget(self._avatar)

        name_box = QtWidgets.QVBoxLayout()
        name_box.setContentsMargins(0, 0, 0, 0)
        name_box.setSpacing(2)
        self._name = QtWidgets.QLabel("—")
        self._name.setObjectName(theme.CHAT_PEER_NAME)
        name_box.addWidget(self._name)

        # 状态用胶囊（彩点 + 文案）而不是一行灰色小字 + 上下横线：
        # 横线在 56px 的头栏里会被读成「又一个分隔线」，反而更乱。
        self._state_row = QtWidgets.QHBoxLayout()
        self._state_row.setContentsMargins(0, 0, 0, 0)
        self._state_row.setSpacing(GAP_XS)
        self._state = QtWidgets.QLabel("")
        self._state.setObjectName(theme.CHAT_STATUS_PILL)
        self._state.setProperty("presence", "offline")
        self._state_row.addWidget(self._state)
        self._state_row.addStretch(1)
        name_box.addLayout(self._state_row)
        hl.addLayout(name_box, 1)

        self._file_btn = self._action_button(
            "file_attachment",
            self._t("文件", "File"),
            self._t("发送文件（先上传到云端再分享）", "Send a file (uploads to cloud first)"),
        )
        self._cloud_btn = self._action_button(
            "graph", self._t("我分享的", "My shares"), self._t("我的云端分享记录", "My cloud shares")
        )
        # 「设备」指文件图谱里的设备档案，不是插着的物理磁盘：档案能把多次
        # 导出 / 备份的文件聚到一起，好友收到也认得出。
        self._device_btn = self._action_button(
            "device",
            self._t("设备档案", "Devices"),
            self._t("分享我的设备档案（文件图谱）", "Share my device archives (file graph)"),
        )
        self._file_btn.clicked.connect(self.file_requested.emit)
        # 头栏「我分享的」→ 回看已发出的分享；输入栏云图标才是「选数据发送」。
        self._cloud_btn.clicked.connect(self.shares_requested.emit)
        self._device_btn.clicked.connect(self.device_requested.emit)
        for b in (self._file_btn, self._cloud_btn, self._device_btn):
            hl.addWidget(b)

        self._popout_btn = QtWidgets.QPushButton()
        self._popout_btn.setObjectName(theme.BTN_GHOST)
        self._popout_btn.setIcon(nav_icon("share", size=16))
        self._popout_btn.setIconSize(QtCore.QSize(16, 16))
        self._popout_btn.setFixedSize(32, 32)
        self._popout_btn.setToolTip(self._t("在独立窗口打开", "Open in a separate window"))
        self._popout_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._popout_btn.clicked.connect(lambda: self.popout_requested.emit(self._peer))
        self._popout_btn.setVisible(bool(self._show_popout))
        hl.addWidget(self._popout_btn)

        self._more_btn = QtWidgets.QPushButton()
        self._more_btn.setObjectName(theme.BTN_GHOST)
        self._more_btn.setIcon(nav_icon("more", size=16))
        self._more_btn.setIconSize(QtCore.QSize(16, 16))
        self._more_btn.setFixedSize(32, 32)
        self._more_btn.setToolTip(self._t("好友详情", "Friend details"))
        self._more_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._more_btn.clicked.connect(self.more_requested.emit)
        hl.addWidget(self._more_btn)
        return header

    def _action_button(self, icon_key: str, text: str, tip: str) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton(text)
        btn.setObjectName(theme.BTN_GHOST)
        btn.setIcon(nav_icon(icon_key, size=16))
        btn.setIconSize(QtCore.QSize(16, 16))
        btn.setToolTip(tip)
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn.setFixedHeight(32)
        return btn

    # ------------------------------------------------------------------
    # 会话切换
    # ------------------------------------------------------------------
    def set_peer(self, peer: Optional[dict]) -> None:
        # 先存草稿，再换人：切走时不能把刚打的字丢掉
        if self._peer:
            self._drafts[self.peer_key()] = self._input.draft()
        self._peer = dict(peer or {})
        has_peer = bool(self._peer)
        self._input_wrap.setVisible(has_peer)
        self._avatar.setVisible(has_peer)
        for btn in (self._file_btn, self._cloud_btn, self._device_btn, self._more_btn, self._popout_btn):
            btn.setVisible(has_peer)
        self._load_more.setVisible(False)
        if not has_peer:
            self._avatar.set_text("")
            self._name.setText(self._t("未选择好友", "No friend selected"))
            self._state.setText("")
            self.clear_messages()
            self._empty.setVisible(True)
            return
        self._apply_peer_header()
        self._empty.setVisible(not self._rows)
        self._input.set_draft(self._drafts.get(self.peer_key(), ""))
        self._input.focus_input()

    def _apply_peer_header(self) -> None:
        p = self._peer
        email = str(p.get("peer_email") or p.get("peer_id") or "?")
        self._avatar.set_text(email[:1].upper() or "?")
        self._avatar.set_presence(str(p.get("presence") or ""))
        self._load_avatar(str(p.get("avatar_url") or ""))
        self._name.setText(str(p.get("remark") or p.get("display_name") or email))
        self._render_pill()

    def _load_avatar(self, url: str) -> None:
        fn = self._host.get("avatar_for")
        if not str(url or "").strip():
            self._avatar.set_image(None)
            return
        if not callable(fn):
            return
        try:
            fn(str(url), self._avatar.set_image)
        except Exception:
            pass

    def set_presence(self, presence: str) -> None:
        """更新状态胶囊（收到 presence SSE 或刷新好友列表时调用）。"""
        self._peer["presence"] = str(presence or "")
        self._render_pill()

    def _render_pill(self) -> None:
        """状态胶囊：有 presence 说在线/最近活跃/离线，否则退回好友关系文案。

        关系状态（好友 / 待接受 / 已拉黑）走中性灰，不能伪装成「在线」。
        """
        text, attr = presence_pill(self._t, self._peer)
        self._state.setText(text)
        self._state.setProperty("presence", attr)
        self._state.style().unpolish(self._state)
        self._state.style().polish(self._state)
        self._avatar.set_presence(str(self._peer.get("presence") or ""))

    def peer(self) -> dict:
        return self._peer

    def peer_key(self) -> str:
        return str(self._peer.get("peer_id") or self._peer.get("peer_email") or "")

    def set_my_id(self, user_id: str) -> None:
        self._my_id = str(user_id or "")

    def set_my_email(self, email: str) -> None:
        self._my_email = str(email or "")
        if self._my_email:
            self._my_label = self._my_email.split("@")[0]

    def set_my_avatar_url(self, url: str) -> None:
        self._my_avatar_url = str(url or "")

    def peer_label(self) -> str:
        """会话对端的显示名：备注 > 昵称 > 邮箱 > id（与项目里其他地方同序）。"""
        p = self._peer
        for key in ("remark", "display_name", "peer_email", "peer_id"):
            value = str(p.get(key) or "").strip()
            if value:
                return value
        return ""

    def peer_avatar_url(self) -> str:
        return str(self._peer.get("avatar_url") or "")

    # ------------------------------------------------------------------
    # 消息渲染
    # ------------------------------------------------------------------
    def _clear_widgets(self) -> None:
        for w in self._bubbles:
            w.setParent(None)
            w.deleteLater()
        self._bubbles = []
        for i in reversed(range(self._msg_lay.count())):
            item = self._msg_lay.itemAt(i)
            w = item.widget() if item else None
            if w is not None and w not in (self._load_more, self._empty):
                w.setParent(None)
                w.deleteLater()

    def clear_messages(self) -> None:
        self._clear_widgets()
        self._rows = []
        self._seen_ids = set()
        self._last_day = ""
        self._last_minute = ""
        self._last_sender = ""

    def set_messages(self, rows: List[dict], *, unread_after: str = "") -> None:
        """整表替换（切会话 / 首次加载）。``rows`` 必须是时间正序。"""
        self.clear_messages()
        self._unread_after = str(unread_after or "")
        self._insert_rows(rows)
        self._scroll_to_bottom()
        # 刚打开会话时最新一条就在眼前：不打 NEW，避免一进来就满屏标签。
        self._newest_id = ""
        self._load_more.setVisible(len(rows) >= _PAGE_SIZE)

    def prepend_messages(self, rows: List[dict]) -> None:
        """加载更早的一页：插在最前面，并尽量保住原来的滚动位置。"""
        bar = self._scroll.verticalScrollBar()
        before = bar.maximum()
        old = bar.value()
        # 从最前面插入，所以按正序逐条放到锚点之前
        anchor = self._anchor_index()
        for m in reversed(rows or []):
            self._insert_one(m, index=anchor)
        bar.setValue(old + (bar.maximum() - before))

    def _anchor_index(self) -> int:
        """第一条消息在布局中的位置（「加载更早」与空态之后）。"""
        for i in range(self._msg_lay.count()):
            w = self._msg_lay.itemAt(i).widget()
            if w is not None and w not in (self._load_more, self._empty):
                return i
        return self._msg_lay.count() - 1

    def append_message(self, m: dict, *, scroll: Optional[bool] = None) -> None:
        """新消息上屏（SSE 或发送回包）。按 id 去重，同一分钟不重复画时间。"""
        if not self._insert_one(m):
            return
        should_scroll = self._at_bottom if scroll is None else bool(scroll)
        # 最新一条永远带 NEW 标签；滚到底（或用户已经看到）就摘掉。
        self._set_newest(str(m.get("id") or ""))
        if should_scroll:
            self._scroll_to_bottom()
        else:
            self._new_badge.setVisible(True)

    def _insert_rows(self, rows: List[dict]) -> None:
        for m in rows or []:
            self._insert_one(m)

    def _insert_one(self, m: dict, *, index: Optional[int] = None) -> bool:
        if not isinstance(m, dict):
            return False
        mid = str(m.get("id") or "")
        if mid and mid in self._seen_ids:
            return False
        if mid:
            self._seen_ids.add(mid)
        self._rows.append(m)
        pos = index if index is not None else self._msg_lay.count() - 1

        day = day_key(str(m.get("created_at") or ""))
        if day and day != self._last_day:
            sep = QtWidgets.QLabel(format_day_label(str(m.get("created_at") or ""), zh=self._zh))
            sep.setObjectName(theme.MSG_DAY_SEPARATOR)
            sep.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            holder = QtWidgets.QWidget()
            hb = QtWidgets.QHBoxLayout(holder)
            hb.setContentsMargins(0, GAP_SM, 0, GAP_XS)
            hb.addStretch(1)
            hb.addWidget(sep)
            hb.addStretch(1)
            self._msg_lay.insertWidget(pos, holder)
            self._bubbles.append(holder)
            pos += 1
            self._last_day = day

        # 未读分隔线：只在首次整表加载时插一次，位置在第一条未读之前
        if self._unread_after and mid and mid == self._unread_after:
            lbl = QtWidgets.QLabel(self._t("以下为新消息", "New messages below"))
            lbl.setObjectName(theme.MSG_DAY_SEPARATOR)
            lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            self._msg_lay.insertWidget(pos, lbl)
            self._bubbles.append(lbl)
            pos += 1
            self._unread_after = ""

        minute = str(m.get("created_at") or "")[:16]
        show_time = minute != self._last_minute
        self._last_minute = minute
        who = "me" if str(m.get("from_user") or "") == self._my_id else "peer"
        # 同一发送者的连续消息不再重复画署名/头像（聊天窗口里会显得很吵）。
        show_identity = who != self._last_sender
        self._last_sender = who
        bubble = MessageBubble(
            who=who,
            payload=m,
            t_zh=self._zh,
            show_time=show_time,
            peer_label=self.peer_label(),
            my_label=self._my_label,
            peer_avatar_url=self.peer_avatar_url(),
            my_avatar_url=self._my_avatar_url,
            avatar_for=self._host.get("avatar_for"),
            show_identity=show_identity,
        )
        bubble.link_copy_requested.connect(self.link_copy_requested.emit)
        bubble.share_download_requested.connect(self.share_download_requested.emit)
        bubble.share_copy_requested.connect(self.share_copy_requested.emit)
        bubble.recall_requested.connect(self.recall_requested.emit)
        self._msg_lay.insertWidget(pos, bubble)
        self._bubbles.append(bubble)
        self._empty.setVisible(False)
        return True

    def update_message(self, tmp_id: str, real: dict) -> None:
        """把乐观气泡换成服务端确认后的真实消息（就地替换，不整表重建）。"""
        for i, m in enumerate(self._rows):
            if str(m.get("id") or "") == str(tmp_id or ""):
                self._rows[i] = real
                break
        mid = str((real or {}).get("id") or "")
        if mid:
            self._seen_ids.add(mid)
        self._rebuild()

    def mark_recalled(self, message_id: str) -> bool:
        """把一条消息就地换成「已撤回」占位（不整表重建，滚动位置不动）。"""
        mid = str(message_id or "")
        if not mid:
            return False
        changed = False
        for i, m in enumerate(self._rows):
            if str(m.get("id") or "") != mid:
                continue
            extra = m.get("extra") if isinstance(m.get("extra"), dict) else {}
            self._rows[i] = {
                **m,
                "kind": "recalled",
                "body": "",
                "file_ref": "",
                "extra": {**extra, "recalled": True},
            }
            changed = True
            break
        if not changed:
            return False
        # 整表重建是这里最简单可靠的做法（占位高度与卡片不同），
        # 但要保住「用户原本没在底部」这个状态，不能强行滚到底。
        at_bottom = self._at_bottom
        rows = list(self._rows)
        self.clear_messages()
        self._insert_rows(rows)
        if at_bottom:
            self._scroll_to_bottom()
        return True

    def refresh_message(self, message_id: str, patch: dict) -> bool:
        """就地把某条消息的字段并进去并重画（回执变化用，不动滚动位置）。

        与 ``mark_recalled`` 同一套路：先改 ``_rows``，再重建。回执只是卡片里多
        一行字，重建代价可以忽略，而局部改控件反而容易漏状态。
        """
        mid = str(message_id or "")
        if not mid or not isinstance(patch, dict):
            return False
        changed = False
        for i, m in enumerate(self._rows):
            if str(m.get("id") or "") != mid:
                continue
            merged = {**m, **patch}
            if patch.get("local_receipts"):
                old = m.get("local_receipts") or []
                acts = list(dict.fromkeys([*old, *patch["local_receipts"]]))
                merged["local_receipts"] = acts
            self._rows[i] = merged
            changed = True
            break
        if not changed:
            return False
        at_bottom = self._at_bottom
        rows = list(self._rows)
        self.clear_messages()
        self._insert_rows(rows)
        if at_bottom:
            self._scroll_to_bottom()
        return True

    def _rebuild(self) -> None:
        rows = list(self._rows)
        self.clear_messages()
        self._insert_rows(rows)
        self._scroll_to_bottom()

    def _on_text_submitted(self, text: str) -> None:
        if not self.peer_key():
            return
        self.text_submitted.emit(text)

    # ------------------------------------------------------------------
    # 滚动
    # ------------------------------------------------------------------
    def _on_scrolled(self, value: int) -> None:
        bar = self._scroll.verticalScrollBar()
        self._at_bottom = value >= bar.maximum() - 4
        if not self._at_bottom:
            return
        self._new_badge.setVisible(False)
        # 只有**用户自己**滚到底才摘 NEW：自动滚动也会触发 valueChanged，
        # 若不区分，标签刚贴上就被自己摘掉，等于永远看不见。
        if not self._auto_scrolling:
            self._clear_new_tag()

    def _on_range_changed(self, _min: int, _max: int) -> None:
        """内容高度变化后再滚到底。

        这是「发完消息不滚动」的正解：插入气泡时 ``maximum`` 还没算出来，
        在 rangeChanged 里滚才滚得准。它会连续触发多次（每插入一个气泡、
        每次样式重算都来一次），所以只滚不在这里收尾；
        收尾交给 ``_scroll_to_bottom`` 里的超时。
        """
        if not self._pending_bottom:
            return
        bar = self._scroll.verticalScrollBar()
        bar.setValue(bar.maximum())
        self._at_bottom = True

    def _scroll_to_bottom(self) -> None:
        bar = self._scroll.verticalScrollBar()
        self._at_bottom = True
        self._new_badge.setVisible(False)
        self._auto_scrolling = True
        bar.setValue(bar.maximum())
        # 先试一次通常不够：插入气泡后布局还没算完，maximum 还是旧值。
        # 所以总是挂起，等 rangeChanged 把视图推到真正的底部。
        self._pending_bottom = True

        def _release() -> None:
            # 兜底：如果范围没再变化（内容高度不变），rangeChanged 不会来，
            # 这里负责把挂起状态收掉，避免之后的无关布局变化把视图拽到底部。
            self._pending_bottom = False
            self._auto_scrolling = False

        QtCore.QTimer.singleShot(80, _release)

    # ----- NEW 标签 -----
    def _set_newest(self, message_id: str) -> None:
        """把最新一条打上 NEW 标签（旧的那条摘掉）。"""
        mid = str(message_id or "")
        if mid == self._newest_id:
            return
        self._newest_id = mid
        for b in self._bubbles:
            try:
                b.set_new(bool(mid) and str(b.message_id() or "") == mid)
            except Exception:
                pass

    def _clear_new_tag(self) -> None:
        if not self._newest_id:
            return
        self._newest_id = ""
        for b in self._bubbles:
            try:
                b.set_new(False)
            except Exception:
                pass


    def _on_load_more(self) -> None:
        if self._loading:
            return
        loader = self._host.get("load_more")
        if not callable(loader):
            self._load_more.setEnabled(False)
            return
        self._loading = True
        self._load_more.setText(self._t("加载中…", "Loading…"))
        try:
            rows = loader() or []
        except Exception:
            rows = []
        finally:
            self._loading = False
            self._load_more.setText(self._t("加载更早的消息", "Load earlier messages"))
        if rows:
            self.prepend_messages(rows)
        else:
            self._load_more.setVisible(False)

    def resizeEvent(self, ev) -> None:  # noqa: N802
        super().resizeEvent(ev)
        self._place_badge()

    # ------------------------------------------------------------------
    # 右键菜单：会话区可复制全部文本，空会话可刷新
    # ------------------------------------------------------------------
    def contextMenuEvent(self, ev) -> None:  # noqa: N802
        if not self.peer_key():
            return
        menu = QtWidgets.QMenu(self)
        act_copy_last = menu.addAction(self._t("复制最后一条", "Copy last message"))
        act_copy_all = menu.addAction(self._t("复制全部对话", "Copy whole conversation"))
        menu.addSeparator()
        act_reload = menu.addAction(self._t("重新加载", "Reload"))
        chosen = menu.exec(ev.globalPos())
        if chosen is act_copy_last:
            if self._rows:
                QtWidgets.QApplication.clipboard().setText(str(self._rows[-1].get("body") or ""))
        elif chosen is act_copy_all:
            lines = [
                f"[{str(m.get('created_at') or '')[:16]}] {m.get('body') or ''}"
                for m in self._rows
            ]
            QtWidgets.QApplication.clipboard().setText("\n".join(lines))
        elif chosen is act_reload:
            reload_fn = self._host.get("reload")
            if callable(reload_fn):
                try:
                    reload_fn()
                except Exception:
                    pass

    def _place_badge(self) -> None:
        self._new_badge.adjustSize()
        self._new_badge.move(
            max(0, self.width() - self._new_badge.width() - GAP_LG),
            max(0, self.height() - self._new_badge.height() - 96),
        )

    # ------------------------------------------------------------------
    # 中英切换
    # ------------------------------------------------------------------
    def retranslate(self, t_fn: Callable[[str, str], str]) -> None:
        self._t = t_fn
        self._zh = t_fn("是", "yes") == "是"
        self._empty.setText(self._t("选择左侧好友开始聊天", "Pick a friend on the left to start chatting"))
        self._load_more.setText(self._t("加载更早的消息", "Load earlier messages"))
        self._new_badge.setText(self._t("新消息 ↓", "New messages ↓"))
        self._popout_btn.setToolTip(self._t("在独立窗口打开", "Open in a separate window"))
        self._more_btn.setToolTip(self._t("好友详情", "Friend details"))
        for btn, (zh, en), (tip_zh, tip_en) in (
            (self._file_btn, ("文件", "File"), ("发送文件（先上传到云端再分享）", "Send a file (uploads to cloud first)")),
            (self._cloud_btn, ("云端", "Cloud"), ("分享云端镜像", "Share a cloud image")),
            (
                self._device_btn,
                ("设备档案", "Devices"),
                ("分享我的设备档案（文件图谱）", "Share my device archives (file graph)"),
            ),
        ):
            btn.setText(t_fn(zh, en))
            btn.setToolTip(t_fn(tip_zh, tip_en))
        self._input.retranslate(t_fn)
        if not self._peer:
            self._name.setText(self._t("未选择好友", "No friend selected"))
        else:
            self._render_pill()
        # 气泡里的「我 / 打开文件夹 / 复制链接」与日期分隔行是构造期定死的，必须重建
        if self._rows:
            self._rebuild()
