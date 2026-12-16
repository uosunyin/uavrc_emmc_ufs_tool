"""聊天相关复用 UI 组件：头像、消息气泡、附件卡片、输入工具栏。

风格：项目蓝 #2563EB / 灰阶背景 #F5F6F8 / 边框 #E5E7EB / 圆角 8-12。
样式一律走 ``app.qss`` 的 objectName（见 theme.py 的常量），本模块不再拼内联
stylesheet —— 内联样式会和主界面其它页的按钮高度/圆角/边框色对不上。
所有图标走 ``ui.icons.nav_icon`` SVG 通道，不使用 emoji 字符。
"""
from __future__ import annotations

import json
import os
from datetime import datetime, timezone
from typing import Any, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ui import theme
from ui.icons import nav_icon


def _parse_dt(raw: str) -> Optional[datetime]:
    """解析后端时间戳（ISO，可能带 Z 或毫秒），失败返回 None。

    不带时区的时间按 **UTC** 理解：服务端（MySQL ``DATETIME``）存的就是 UTC，
    当成本地时间会让同一条消息显示成两个不同的钟点。
    """
    text = str(raw or "").strip()
    if not text:
        return None
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt
    except Exception:
        pass
    for fmt in ("%Y-%m-%d %H:%M:%S", "%Y-%m-%dT%H:%M:%S", "%Y-%m-%d"):
        try:
            return datetime.strptime(text[: len(fmt) + 6], fmt).replace(tzinfo=timezone.utc)
        except Exception:
            continue
    return None


def format_time_hhmm(raw: str) -> str:
    """``created_at`` → 本地时区的 ``HH:mm``（没有时间戳时返回空串）。"""
    dt = _parse_dt(raw)
    if dt is None:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%H:%M")


def format_day_label(raw: str, *, zh: bool, now: Optional[datetime] = None) -> str:
    """日期分隔行的文案：今天 / 昨天 / 本年 ``M月D日`` / 跨年 ``YYYY-MM-DD``。"""
    dt = _parse_dt(raw)
    if dt is None:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    today = (now or datetime.now()).date()
    d = dt.date()
    delta = (today - d).days
    if delta == 0:
        return "今天" if zh else "Today"
    if delta == 1:
        return "昨天" if zh else "Yesterday"
    if d.year == today.year:
        return f"{d.month}月{d.day}日" if zh else d.strftime("%b %d")
    return d.strftime("%Y-%m-%d")


def day_key(raw: str) -> str:
    """用于判断「是否换了一天」的键（本地时区的 ``YYYY-MM-DD``）。"""
    dt = _parse_dt(raw)
    if dt is None:
        return ""
    if dt.tzinfo is not None:
        dt = dt.astimezone()
    return dt.strftime("%Y-%m-%d")


# ---- 颜色常量（与 theme.Colors 同源；保留给少量需要调色板的绘制代码） ----
COLOR_PRIMARY = theme.Colors.primary
COLOR_PRIMARY_HOVER = theme.Colors.primary_hover
COLOR_TEXT = theme.Colors.text
COLOR_TEXT_SUB = theme.Colors.text_muted
COLOR_BORDER = theme.Colors.border
COLOR_BG = theme.Colors.card
COLOR_BG_SOFT = theme.Colors.canvas
COLOR_DANGER = theme.Colors.danger
COLOR_HOVER = "#EFF6FF"


# ============================================================================
# 头像
# ============================================================================

class Avatar(QtWidgets.QWidget):
    """圆形头像：有图片时画图，否则首字母 fallback + 圆形底色。"""

    def __init__(self, text: str = "", size: int = 40, parent=None) -> None:
        super().__init__(parent)
        self._size = size
        self.setFixedSize(size, size)
        self._text = (text or "").strip()
        self._bg = QtGui.QColor("#E0E7FF")  # 蓝灰
        self._fg = QtGui.QColor("#1D4ED8")
        self._dot = ""  # online / busy / offline / ""
        self._unread_dot = False  # 未读红点（微信式，不带数字）
        self._image: QtGui.QImage | None = None
        self._pixmap: QtGui.QPixmap | None = None

    def set_text(self, text: str) -> None:
        self._text = (text or "").strip()
        self.update()

    def text(self) -> str:
        return self._text

    def set_image(self, image: QtGui.QImage | None) -> None:
        """设置头像图片；传 None 回到首字母。图片按控件尺寸预缩放并圆角裁切。"""
        if image is None or image.isNull():
            self._image = None
            self._pixmap = None
            self.update()
            return
        self._image = image
        side = max(1, int(self._size))
        scaled = QtGui.QPixmap.fromImage(
            image.scaled(
                side,
                side,
                QtCore.Qt.AspectRatioMode.KeepAspectRatioByExpanding,
                QtCore.Qt.TransformationMode.SmoothTransformation,
            )
        )
        pm = QtGui.QPixmap(side, side)
        pm.fill(QtCore.Qt.GlobalColor.transparent)
        painter = QtGui.QPainter(pm)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        path = QtGui.QPainterPath()
        path.addEllipse(0, 0, side, side)
        painter.setClipPath(path)
        # 居中裁切：多出来的边裁掉两边
        painter.drawPixmap(
            (side - scaled.width()) // 2,
            (side - scaled.height()) // 2,
            scaled,
        )
        painter.end()
        self._pixmap = pm
        self.update()

    def has_image(self) -> bool:
        return self._pixmap is not None

    def set_presence(self, presence: str) -> None:
        """右下角状态点：online 绿 / busy 橙 / away 灰蓝 / offline 灰。

        三态都画点：只画在线的话，「离线」和「还没拉到状态」长得一模一样，
        用户没法判断对方到底是掉了还是根本没数据。``away`` 单列一档，因为后端
        只能从 ``last_login_at`` 推出「最近活跃」，不能当在线。
        """
        self._dot = (presence or "").strip().lower()
        self.update()

    def set_unread_dot(self, on: bool) -> None:
        """右上角未读红点（只有点、没有数字；条数显示在预览行）。

        与右下角的在线状态点分开：一个有状态在身份上，一个是「有消息没看」。
        """
        on = bool(on)
        if on == self._unread_dot:
            return
        self._unread_dot = on
        self.update()

    def has_unread_dot(self) -> bool:
        return self._unread_dot

    def paintEvent(self, _ev) -> None:  # noqa: D401
        p = QtGui.QPainter(self)
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRect(0, 0, self._size, self._size)
        if self._pixmap is not None:
            p.drawPixmap(0, 0, self._pixmap)
        else:
            p.setPen(QtCore.Qt.PenStyle.NoPen)
            p.setBrush(self._bg)
            p.drawEllipse(rect)
            if self._text:
                p.setPen(self._fg)
                font = p.font()
                font.setPixelSize(max(10, int(self._size * 0.42)))
                font.setBold(True)
                p.setFont(font)
                p.drawText(rect, QtCore.Qt.AlignmentFlag.AlignCenter, self._text[0].upper())

        if self._dot in {"online", "busy", "away", "offline"}:
            d = max(7, int(self._size * 0.3))
            color = QtGui.QColor(
                {"online": "#16A34A", "busy": "#D97706", "away": "#9CA3AF"}.get(
                    self._dot, "#D1D5DB"
                )
            )
            ring = QtGui.QColor(theme.Colors.card)
            p.setPen(QtGui.QPen(ring, 2))
            p.setBrush(color)
            p.drawEllipse(
                QtCore.QRect(self._size - d - 1, self._size - d - 1, d, d)
            )
        if self._unread_dot:
            # 右上角：与左下/右下的状态点错开，红点带一圈卡片底色描边。
            ud = max(8, int(self._size * 0.26))
            p.setPen(QtGui.QPen(QtGui.QColor(theme.Colors.card), 2))
            p.setBrush(QtGui.QColor("#DC2626"))
            p.drawEllipse(QtCore.QRect(self._size - ud - 1, 1, ud, ud))
        p.end()


# ============================================================================
# 分享卡片（文件 / 项目档案 / 分享链接共用一套外观）
# ============================================================================

class ShareCard(QtWidgets.QFrame):
    """分享卡片：图标 + 标题 + 副行，可选操作按钮（复制 / 打开 / 另存为）。

    ``mine`` 为真时用浅蓝底（自己发出的消息），与对方发来的白卡区分。
    """

    def __init__(
        self,
        *,
        icon_key: str,
        title: str,
        meta: str,
        mine: bool,
        action_text: str = "",
        action_icon: str = "",
        link_text: str = "",
        t_zh: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self.setObjectName(theme.SHARE_CARD_MINE if mine else theme.SHARE_CARD)
        self._action: Optional[QtWidgets.QPushButton] = None
        self._status_lbl: Optional[QtWidgets.QLabel] = None

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(8)

        icon_lbl = QtWidgets.QLabel()
        icon_lbl.setPixmap(nav_icon(icon_key, size=20).pixmap(20, 20))
        icon_lbl.setFixedSize(20, 20)
        row.addWidget(icon_lbl, 0, QtCore.Qt.AlignmentFlag.AlignTop)

        text_box = QtWidgets.QVBoxLayout()
        text_box.setContentsMargins(0, 0, 0, 0)
        text_box.setSpacing(2)
        title_lbl = QtWidgets.QLabel(title)
        title_lbl.setObjectName(theme.SHARE_CARD_TITLE)
        title_lbl.setWordWrap(True)
        text_box.addWidget(title_lbl)
        if meta:
            meta_lbl = QtWidgets.QLabel(meta)
            meta_lbl.setObjectName(theme.SHARE_CARD_META)
            meta_lbl.setWordWrap(True)
            text_box.addWidget(meta_lbl)
        row.addLayout(text_box, 1)
        lay.addLayout(row)

        if link_text:
            link_lbl = QtWidgets.QLabel(link_text)
            link_lbl.setObjectName(theme.SHARE_CARD_LINK)
            link_lbl.setTextInteractionFlags(
                QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
            )
            lay.addWidget(link_lbl)

        # 动作区：一份卡片可能有多个动作（下载 / 保存到我的云盘 / 打开文件夹），
        # 以前只能挂一个按钮，接收侧就只剩「另存为」。
        self._actions_row = QtWidgets.QHBoxLayout()
        self._actions_row.setContentsMargins(0, 0, 0, 0)
        self._actions_row.setSpacing(8)
        self._actions: Dict[str, QtWidgets.QPushButton] = {}
        lay.addLayout(self._actions_row)
        if action_text:
            self._action = self.add_action(action_text, icon_key=action_icon)

        self.setMaximumWidth(360)

    def set_status(self, text: str) -> None:
        """卡片底部的灰色状态行（已下载 / 已保存到云端 / 对方已下载）。

        没有状态时整行不显示：未下载的消息不该多出一行空白。
        """
        if not text:
            if self._status_lbl is not None:
                self._status_lbl.setVisible(False)
            return
        if self._status_lbl is None:
            self._status_lbl = QtWidgets.QLabel("")
            self._status_lbl.setObjectName(theme.SHARE_CARD_META)
            self._status_lbl.setWordWrap(True)
            self.layout().addWidget(self._status_lbl)
        self._status_lbl.setText(text)
        self._status_lbl.setVisible(True)

    def status_text(self) -> str:
        if self._status_lbl is None:
            return ""
        return self._status_lbl.text() if not self._status_lbl.isHidden() else ""

    def add_action(
        self, text: str, *, icon_key: str = "", key: str = ""
    ) -> QtWidgets.QPushButton:
        """追加一个动作按钮；``key`` 用于之后按名字取回（默认取文案）。"""
        btn = QtWidgets.QPushButton(text)
        btn.setObjectName(theme.BTN_GHOST)
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        if icon_key:
            btn.setIcon(nav_icon(icon_key, size=14))
            btn.setIconSize(QtCore.QSize(14, 14))
        btn.setFixedHeight(28)
        self._actions_row.addWidget(btn, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        self._actions[key or text] = btn
        return btn

    def action(self, key: str) -> Optional[QtWidgets.QPushButton]:
        return self._actions.get(key)

    def action_button(self) -> Optional[QtWidgets.QPushButton]:
        return self._action


class FileAttachmentCard(ShareCard):
    """文件卡片：文件名 + 大小 + 操作按钮（接收侧「另存为」/ 发送侧「打开文件夹」）。"""

    def __init__(
        self,
        *,
        file_ref: str,
        title: str,
        t_zh: bool,
        mine: bool = False,
        parent=None,
    ) -> None:
        self._file_ref = file_ref
        self._t_zh = t_zh
        # 接收侧：本地路径才有「另存为」；云端引用交给气泡补「下载 / 保存到我的云盘」，
        # 否则会多出一个点了没反应的按钮。
        local = bool(file_ref) and not str(file_ref).startswith("vault:") and os.path.isfile(file_ref)
        super().__init__(
            icon_key="file_attachment",
            title=title or file_ref or (t_zh and "文件" or "File"),
            meta=self._format_size(file_ref),
            mine=mine,
            action_text=(t_zh and "打开文件夹" or "Open folder") if mine
            else ((t_zh and "另存为" or "Save as") if local else ""),
            action_icon="" if mine or not local else "download",
            t_zh=t_zh,
            parent=parent,
        )
        btn = self.action_button()
        if btn is not None:
            btn.clicked.connect(self._on_action_clicked)

    def _format_size(self, ref: str) -> str:
        if not ref:
            return self._t_zh and "本地文件" or "Local file"
        if ref.startswith("vault:"):
            return self._t_zh and "云端引用" or "Cloud reference"
        try:
            if os.path.isfile(ref):
                size = os.path.getsize(ref)
                if size < 1024:
                    return f"{size} B"
                if size < 1024 * 1024:
                    return f"{size / 1024:.1f} KB"
                if size < 1024 * 1024 * 1024:
                    return f"{size / 1024 / 1024:.1f} MB"
                return f"{size / 1024 / 1024 / 1024:.2f} GB"
        except Exception:
            pass
        return self._t_zh and "云端引用" or "Cloud reference"

    def _on_action_clicked(self) -> None:
        if not self._file_ref:
            return
        path = self._file_ref
        try:
            if os.path.isfile(path):
                if os.name == "nt":
                    os.startfile(os.path.dirname(path) or ".", "open")  # type: ignore[attr-defined]
                else:
                    import subprocess

                    subprocess.Popen(["xdg-open", os.path.dirname(path) or "."])
        except Exception:
            pass


# ============================================================================
# 消息气泡
# ============================================================================

class MessageBubble(QtWidgets.QWidget):
    """聊天气泡：``who`` 决定对齐与配色，支持 text / file / share_archive / share_link。

    间距规范：气泡最大宽 62%，组外垂直间距 8、组内 4；左右留 12。
    """

    HEIGHT_GAP = 8
    SIDE_GAP = 12
    MAX_WIDTH_RATIO = 0.62

    link_copy_requested = QtCore.Signal(str)
    # 接收侧的两个动作：下载到本地 / 保存一份到我的云盘（参数是消息 payload）
    share_download_requested = QtCore.Signal(dict)
    share_copy_requested = QtCore.Signal(dict)
    # 撤回自己发出的消息（参数是消息 payload）
    recall_requested = QtCore.Signal(dict)

    def __init__(
        self,
        *,
        who: str,
        payload: dict,
        t_zh: bool,
        show_time: bool = True,
        peer_label: str = "",
        my_label: str = "",
        peer_avatar_url: str = "",
        my_avatar_url: str = "",
        avatar_for=None,
        show_identity: bool = True,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._who = who  # "me" | "peer"
        self._t_zh = t_zh
        self._payload = payload
        self._show_time = show_time
        # 昵称/头像由 ChatView 统一解析后传进来：气泡本身不该再去猜字段，
        # 以前只读 from_email（后端根本不返回）于是对方恒为「?」、自己恒为「我」。
        self._peer_label = str(peer_label or "")
        self._my_label = str(my_label or "")
        self._peer_avatar_url = str(peer_avatar_url or "")
        self._my_avatar_url = str(my_avatar_url or "")
        self._avatar_for = avatar_for
        self._show_identity = bool(show_identity)
        self._new_tag: Optional[QtWidgets.QLabel] = None
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, False)

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(self.SIDE_GAP, 4, self.SIDE_GAP, 4)
        lay.setSpacing(8)

        self._avatar = Avatar(self._identity_text(), size=32)
        self._load_avatar()

        content = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(content)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(2)
        name_label = QtWidgets.QLabel(self._identity_text())
        name_label.setObjectName(theme.MSG_SENDER_NAME)
        name_label.setVisible(self._show_identity)
        cv.addWidget(
            name_label,
            0,
            QtCore.Qt.AlignmentFlag.AlignRight
            if self._who == "me"
            else QtCore.Qt.AlignmentFlag.AlignLeft,
        )
        cv.addWidget(self._build_body())
        # NEW 标签的容器：这里只占位，标签本身在 set_new(True) 时才创建。
        # 一个 stretch 负责对齐：自己发的靠右，对方的靠左。
        self._new_tag_row = QtWidgets.QHBoxLayout()
        self._new_tag_row.setContentsMargins(0, 0, 0, 0)
        self._new_tag_row.setSpacing(4)
        self._new_tag_row.addStretch(1)
        cv.addLayout(self._new_tag_row)
        stamp = self._time_text()
        if self._show_time and stamp:
            time_lbl = QtWidgets.QLabel(stamp)
            time_lbl.setObjectName(theme.MSG_TIME)
            cv.addWidget(
                time_lbl,
                0,
                QtCore.Qt.AlignmentFlag.AlignRight
                if self._who == "me"
                else QtCore.Qt.AlignmentFlag.AlignLeft,
            )
        content.setMaximumWidth(
            max(280, int(self.window().width() * self.MAX_WIDTH_RATIO) or 520)
        )

        if self._who == "me":
            lay.addStretch(1)
            lay.addWidget(content, 0, QtCore.Qt.AlignmentFlag.AlignRight)
            lay.addWidget(self._avatar, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        else:
            lay.addWidget(self._avatar, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            lay.addWidget(content, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
            lay.addStretch(1)

    def message_id(self) -> str:
        return str(self._payload.get("id") or "")

    def set_new(self, on: bool) -> None:
        """在最新一条消息上加 / 摘 NEW 标签。"""
        if on:
            if self._new_tag is None:
                self._new_tag = QtWidgets.QLabel("NEW")
                self._new_tag.setObjectName(theme.MSG_NEW_TAG)
                self._new_tag.setSizePolicy(
                    QtWidgets.QSizePolicy.Policy.Maximum, QtWidgets.QSizePolicy.Policy.Maximum
                )
                self._new_tag_row.addWidget(self._new_tag)
            self._new_tag.setVisible(True)
        elif self._new_tag is not None:
            self._new_tag.setVisible(False)

    def contextMenuEvent(self, ev) -> None:  # noqa: N802
        """自己发的、未撤回的消息可以撤回（防止发错文件或发错好友）。"""
        if self._who != "me" or self._recalled():
            return
        menu = QtWidgets.QMenu(self)
        act = menu.addAction(self._t_zh and "撤回" or "Recall")
        if menu.exec(ev.globalPos()) is act:
            box = QtWidgets.QMessageBox(self)
            box.setWindowTitle(self._t_zh and "撤回消息" or "Recall message")
            box.setText(
                self._t_zh
                and "撤回后对方也将看不到这条消息，确定撤回？"
                or "The recipient will no longer see this message. Recall it?"
            )
            box.setIcon(QtWidgets.QMessageBox.Icon.Question)
            yes = box.addButton(
                self._t_zh and "撤回" or "Recall", QtWidgets.QMessageBox.ButtonRole.AcceptRole
            )
            box.addButton(QtWidgets.QMessageBox.StandardButton.Cancel)
            box.exec()
            if box.clickedButton() is yes:
                self.recall_requested.emit(dict(self._payload))

    def _identity_text(self) -> str:
        """署名/头像文字：我 → 我的昵称；对方 → 好友昵称或邮箱，绝不出现「?」。"""
        if self._who == "me":
            return self._my_label or (self._t_zh and "我" or "Me")
        if self._peer_label:
            return self._peer_label
        return str(
            self._payload.get("peer_email")
            or self._payload.get("from_user")
            or (self._t_zh and "好友" or "Friend")
        )

    def _load_avatar(self) -> None:
        url = self._my_avatar_url if self._who == "me" else self._peer_avatar_url
        if not url or not callable(self._avatar_for):
            return
        try:
            self._avatar_for(url, self._avatar.set_image)
        except Exception:
            pass

    # ----- 内容 -----
    def _recalled(self) -> bool:
        """这条消息是否已撤回（后端标 ``kind=recalled``，本地库标 ``extra.recalled``）。"""
        if str(self._payload.get("kind") or "") == "recalled":
            return True
        return bool(self._extra().get("recalled"))

    def _build_body(self) -> QtWidgets.QWidget:
        if self._recalled():
            return self._make_recalled_body()
        kind = str(self._payload.get("kind") or "text").strip().lower()
        if kind == "text":
            return self._make_text_bubble(str(self._payload.get("body") or ""))
        if kind == "file":
            ref = str(self._payload.get("file_ref") or "")
            title = str(self._payload.get("body") or os.path.basename(ref))
            card = FileAttachmentCard(
                file_ref=ref, title=title, t_zh=self._t_zh, mine=self._who == "me"
            )
            self._attach_receive_actions(card)
            self._apply_receipt_status(card)
            return card
        if kind == "share_archive":
            return self._make_archive_card()
        if kind == "share_link":
            return self._make_link_card()
        return self._make_text_bubble(
            str(self._payload.get("body") or f"[{kind}]")
        )

    def _make_recalled_body(self) -> QtWidgets.QWidget:
        """撤回占位：双方都只看到一句灰字，不再渲染卡片与动作按钮。"""
        mine = self._who == "me"
        text = (
            (self._t_zh and "你撤回了一条消息" or "You recalled a message")
            if mine
            else (self._t_zh and "对方撤回了一条消息" or "Message recalled by peer")
        )
        lbl = QtWidgets.QLabel(text)
        lbl.setObjectName(theme.MSG_RECALLED)
        lbl.setWordWrap(True)
        return lbl

    def _attach_receive_actions(self, card: ShareCard) -> None:
        """接收侧的卡片补上「保存到我的云盘 / 设备档案」与「下载」。

        好友分享的是一整个设备档案时，主按钮是「保存到我的设备档案」：对方想要的
        是这台设备出现在自己名下，而不是一堆散文件；下载作为次按钮，落进
        「下载/<档案名>/」。
        """
        if self._who == "me":
            return
        ref = str(self._payload.get("file_ref") or "")
        has_ref = ref.startswith("vault:")
        has_entity = bool(str(self._extra().get("entity_id") or ""))
        if not has_ref and not has_entity:
            return
        if has_entity and not has_ref:
            cp = card.add_action(
                self._t_zh and "保存到我的设备档案" or "Save to my device archive",
                icon_key="cloud",
                key="copy",
            )
            cp.clicked.connect(lambda: self.share_copy_requested.emit(dict(self._payload)))
            dl = card.add_action(
                self._t_zh and "下载到本地" or "Download", icon_key="download", key="download"
            )
            dl.clicked.connect(lambda: self.share_download_requested.emit(dict(self._payload)))
            return
        if has_ref:
            dl = card.add_action(
                self._t_zh and "下载" or "Download", icon_key="download", key="download"
            )
            dl.clicked.connect(lambda: self.share_download_requested.emit(dict(self._payload)))
        cp = card.add_action(
            self._t_zh and "保存到我的云盘" or "Save to my cloud", icon_key="cloud", key="copy"
        )
        cp.clicked.connect(lambda: self.share_copy_requested.emit(dict(self._payload)))

    def _extra(self) -> dict:
        extra = self._payload.get("extra")
        if isinstance(extra, dict):
            return extra
        if isinstance(extra, str) and extra:
            import json

            try:
                obj = json.loads(extra)
                return obj if isinstance(obj, dict) else {}
            except Exception:
                return {}
        return {}

    def _receipt_actions(self) -> List[str]:
        """已收到的回执动作：``["download"]`` / ``["save"]``。

        两侧数据来源不同：
        - 我发的卡片：后端在消息里带 ``receipts``（对方上报的回执）。
        - 对方发的卡片：本地库的 ``local_receipts``（我自己做过什么）。
        """
        if self._who == "me":
            raw = self._payload.get("receipts")
            if isinstance(raw, str):
                try:
                    raw = json.loads(raw)
                except Exception:
                    raw = []
            return [str((r or {}).get("action") or "") for r in (raw or []) if isinstance(r, dict)]
        raw_local = self._payload.get("local_receipts")
        return [str(a or "") for a in (raw_local or [])]

    def _receipt_status_text(self) -> str:
        acts = self._receipt_actions()
        if self._who == "me":
            # 发送方：告诉用户对方到底动没动手
            if "download" in acts:
                return self._t_zh and "对方已下载" or "Downloaded by peer"
            if "save" in acts:
                return self._t_zh and "对方已保存到云端" or "Saved to cloud by peer"
            return self._t_zh and "未下载" or "Not downloaded"
        # 接收方：只在我确实做过动作时显示，否则不占位置
        if "download" in acts and "save" in acts:
            return self._t_zh and "已下载 · 已保存到云端" or "Downloaded · saved to cloud"
        if "download" in acts:
            return self._t_zh and "已下载" or "Downloaded"
        if "save" in acts:
            return self._t_zh and "已保存到云端" or "Saved to cloud"
        return ""

    def _apply_receipt_status(self, card: ShareCard) -> None:
        card.set_status(self._receipt_status_text())

    def _make_archive_card(self) -> QtWidgets.QWidget:
        extra = self._extra()
        files = int(extra.get("file_count") or 0)
        total = int(extra.get("total_bytes") or 0)
        bits = []
        if files:
            bits.append(
                self._t_zh and f"{files} 个文件" or f"{files} files"
            )
        if total:
            bits.append(self._fmt_bytes(total))
        ref = str(self._payload.get("file_ref") or "")
        if ref.startswith("vault:") or extra.get("entity_id"):
            bits.append(self._t_zh and "云端档案" or "Cloud archive")
        entity_id = str(extra.get("entity_id") or "")
        if entity_id:
            bits.append(str(extra.get("entity_name") or entity_id[:8]))
        card = ShareCard(
            icon_key="image",
            title=str(self._payload.get("body") or (self._t_zh and "项目档案" or "Project archive")),
            meta=" · ".join(bits),
            mine=self._who == "me",
            t_zh=self._t_zh,
        )
        self._attach_receive_actions(card)
        self._apply_receipt_status(card)
        return card

    def _make_link_card(self) -> QtWidgets.QWidget:
        extra = self._extra()
        url = str(extra.get("url") or self._payload.get("file_ref") or "")
        bits = []
        if extra.get("expire_text"):
            bits.append(str(extra.get("expire_text")))
        elif extra.get("expire_hours"):
            hours = int(extra.get("expire_hours") or 0)
            bits.append(
                (self._t_zh and f"{hours} 小时内有效" or f"Valid for {hours}h")
                if hours
                else (self._t_zh and "长期有效" or "No expiry")
            )
        if extra.get("has_password"):
            bits.append(self._t_zh and "需要密码" or "Password required")
        card = ShareCard(
            icon_key="share",
            title=str(self._payload.get("body") or (self._t_zh and "分享链接" or "Share link")),
            meta=" · ".join(bits),
            mine=self._who == "me",
            action_text=self._t_zh and "复制链接" or "Copy link",
            action_icon="copy",
            link_text=url,
            t_zh=self._t_zh,
        )
        btn = card.action_button()
        if btn is not None:
            btn.clicked.connect(lambda: self.link_copy_requested.emit(url))
        return card

    def _make_text_bubble(self, text: str) -> QtWidgets.QWidget:
        label = QtWidgets.QLabel(text)
        label.setObjectName(
            theme.MSG_BUBBLE_ME if self._who == "me" else theme.MSG_BUBBLE_PEER
        )
        label.setWordWrap(True)
        label.setTextInteractionFlags(
            QtCore.Qt.TextInteractionFlag.TextSelectableByMouse
        )
        label.setMaximumWidth(420)
        return label

    @staticmethod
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

    # ----- 文案 -----
    def _time_text(self) -> str:
        """消息时间 ``HH:mm``（本地时区）；没有时间戳就返回空串，不画占位。"""
        raw = str(self._payload.get("created_at") or "").strip()
        if not raw:
            return ""
        return format_time_hhmm(raw)


# ============================================================================
# 输入栏
# ============================================================================

class ChatInputBar(QtWidgets.QWidget):
    """聊天输入栏：附件 / 分享 / 分发按钮 + 多行输入 + 发送。"""

    text_submitted = QtCore.Signal(str)
    file_requested = QtCore.Signal()
    cloud_requested = QtCore.Signal()

    def __init__(self, t_zh: bool, parent=None) -> None:
        super().__init__(parent)
        self._t_zh = t_zh
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(8)

        row = QtWidgets.QHBoxLayout()
        row.setContentsMargins(0, 0, 0, 0)
        row.setSpacing(4)

        self._file_btn = self._make_tool_button(
            "file_attachment",
            t_zh and "发送文件（先上传到云端再分享）" or "Send file (uploads to cloud first)",
        )
        self._file_btn.clicked.connect(self.file_requested.emit)
        row.addWidget(self._file_btn)

        self._cloud_btn = self._make_tool_button(
            "cloud" if self._icon_exists("cloud") else "graph",
            t_zh and "选择云端数据发送" or "Pick cloud data to send",
        )
        self._cloud_btn.clicked.connect(self.cloud_requested.emit)
        row.addWidget(self._cloud_btn)

        row.addStretch(1)
        lay.addLayout(row)

        input_row = QtWidgets.QHBoxLayout()
        input_row.setContentsMargins(0, 0, 0, 0)
        input_row.setSpacing(8)
        self._edit = QtWidgets.QTextEdit()
        self._edit.setObjectName(theme.FORM_INPUT)
        self._edit.setPlaceholderText(
            t_zh
            and "输入消息（Enter 发送，Shift+Enter 换行）"
            or "Type a message (Enter to send, Shift+Enter for newline)"
        )
        self._edit.setFixedHeight(38)
        self._edit.installEventFilter(self)
        self._edit.textChanged.connect(self._sync_send_state)
        input_row.addWidget(self._edit, 1)

        self._send_btn = QtWidgets.QPushButton(t_zh and "发送" or "Send")
        self._send_btn.setObjectName(theme.BTN_SEND)
        self._send_btn.setIcon(nav_icon("send", size=14))
        self._send_btn.setIconSize(QtCore.QSize(14, 14))
        self._send_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._send_btn.clicked.connect(self._on_send_clicked)
        input_row.addWidget(self._send_btn, 0, QtCore.Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(input_row)
        # 初始无内容 → 灰色不可点；一有内容就变主色高亮。
        self._sync_send_state()

    @staticmethod
    def _icon_exists(key: str) -> bool:
        try:
            return not nav_icon(key, size=16).isNull()
        except Exception:
            return False

    def _make_tool_button(self, icon_key: str, tip: str) -> QtWidgets.QPushButton:
        btn = QtWidgets.QPushButton()
        btn.setObjectName(theme.BTN_GHOST)
        btn.setIcon(nav_icon(icon_key, size=16))
        btn.setIconSize(QtCore.QSize(16, 16))
        btn.setToolTip(tip)
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn.setFixedSize(32, 32)
        return btn

    def eventFilter(self, obj, event) -> bool:
        if obj is self._edit and event.type() == QtCore.QEvent.Type.KeyPress:
            ke = event
            if ke.key() in (QtCore.Qt.Key.Key_Return, QtCore.Qt.Key.Key_Enter):
                if ke.modifiers() & QtCore.Qt.KeyboardModifier.ShiftModifier:
                    return False  # 允许换行
                self._on_send_clicked()
                return True
        return super().eventFilter(obj, event)

    def _sync_send_state(self) -> None:
        """有内容才高亮可点；空白（含只有空格/换行）一律灰色不可点。"""
        has_text = bool(self._edit.toPlainText().strip())
        blocked = getattr(self, "_send_blocked", False)
        self._send_btn.setEnabled(has_text and not blocked)

    def _on_send_clicked(self) -> None:
        text = self._edit.toPlainText().strip()
        if not text:
            return
        self.text_submitted.emit(text)
        self._edit.clear()

    def set_enabled_send(self, enabled: bool) -> None:
        """整栏可用性（如被拉黑时禁用）；不清空已输入的内容。"""
        self._send_blocked = not enabled
        self._edit.setEnabled(enabled)
        self._sync_send_state()

    def set_draft(self, text: str) -> None:
        """切会话时恢复/清除草稿（按好友分别保存，见 ChatView）。"""
        self._edit.setPlainText(str(text or ""))
        cursor = self._edit.textCursor()
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.End)
        self._edit.setTextCursor(cursor)

    def draft(self) -> str:
        return self._edit.toPlainText()

    def focus_input(self) -> None:
        self._edit.setFocus(QtCore.Qt.FocusReason.OtherFocusReason)

    def retranslate(self, t_fn) -> None:
        """中英切换：重设按钮文字、悬浮提示与输入占位。"""
        self._t_zh = t_fn("是", "yes") == "是"
        self._file_btn.setToolTip(
            t_fn("发送文件（先上传到云端再分享）", "Send a file (uploads to cloud first)")
        )
        self._cloud_btn.setToolTip(t_fn("分享云端镜像", "Share a cloud image"))
        self._edit.setPlaceholderText(
            t_fn(
                "输入消息（Enter 发送，Shift+Enter 换行）",
                "Type a message (Enter to send, Shift+Enter for newline)",
            )
        )
        self._send_btn.setText(t_fn("发送", "Send"))
