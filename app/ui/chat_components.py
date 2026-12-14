"""聊天相关复用 UI 组件：头像、消息气泡、附件卡片、输入工具栏。

风格：项目蓝 #2563EB / 灰阶背景 #F5F6F8 / 边框 #E5E7EB / 圆角 8-12。
样式一律走 ``app.qss`` 的 objectName（见 theme.py 的常量），本模块不再拼内联
stylesheet —— 内联样式会和主界面其它页的按钮高度/圆角/边框色对不上。
所有图标走 ``ui.icons.nav_icon`` SVG 通道，不使用 emoji 字符。
"""
from __future__ import annotations

import os
from typing import Any, Optional

from PySide6 import QtCore, QtGui, QtWidgets

from ui import theme
from ui.icons import nav_icon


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
        """右下角状态点：online 绿 / busy 橙 / away 灰蓝 / 其它不画。

        ``away`` 单列一档：后端只能从 ``last_login_at`` 推出「最近活跃」，
        画成灰色小点与真实的「在线」区分开，避免满屏绿点造成误判。
        """
        self._dot = (presence or "").strip().lower()
        self.update()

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

        if self._dot in {"online", "busy", "away"}:
            d = max(7, int(self._size * 0.3))
            color = QtGui.QColor(
                {"online": "#16A34A", "busy": "#D97706"}.get(self._dot, "#9CA3AF")
            )
            ring = QtGui.QColor(theme.Colors.card)
            p.setPen(QtGui.QPen(ring, 2))
            p.setBrush(color)
            p.drawEllipse(
                QtCore.QRect(self._size - d - 1, self._size - d - 1, d, d)
            )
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

        if action_text:
            self._action = QtWidgets.QPushButton(action_text)
            self._action.setObjectName(theme.BTN_GHOST)
            self._action.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            if action_icon:
                self._action.setIcon(nav_icon(action_icon, size=14))
                self._action.setIconSize(QtCore.QSize(14, 14))
            self._action.setFixedHeight(28)
            lay.addWidget(self._action, 0, QtCore.Qt.AlignmentFlag.AlignLeft)

        self.setMaximumWidth(360)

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
        super().__init__(
            icon_key="file_attachment",
            title=title or file_ref or (t_zh and "文件" or "File"),
            meta=self._format_size(file_ref),
            mine=mine,
            action_text=(t_zh and "打开文件夹" or "Open folder") if mine
            else (t_zh and "另存为" or "Save as"),
            action_icon="" if mine else "download",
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

    def __init__(self, *, who: str, payload: dict, t_zh: bool, parent=None) -> None:
        super().__init__(parent)
        self._who = who  # "me" | "peer"
        self._t_zh = t_zh
        self._payload = payload
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, False)

        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(self.SIDE_GAP, 4, self.SIDE_GAP, 4)
        lay.setSpacing(8)

        self._avatar = Avatar(self._peer_label(payload), size=32)

        content = QtWidgets.QWidget()
        cv = QtWidgets.QVBoxLayout(content)
        cv.setContentsMargins(0, 0, 0, 0)
        cv.setSpacing(2)
        name_label = QtWidgets.QLabel(self._sender_name(payload))
        name_label.setObjectName(theme.MSG_SENDER_NAME)
        cv.addWidget(
            name_label,
            0,
            QtCore.Qt.AlignmentFlag.AlignRight
            if self._who == "me"
            else QtCore.Qt.AlignmentFlag.AlignLeft,
        )
        cv.addWidget(self._build_body())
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

    # ----- 内容 -----
    def _build_body(self) -> QtWidgets.QWidget:
        kind = str(self._payload.get("kind") or "text").strip().lower()
        if kind == "text":
            return self._make_text_bubble(str(self._payload.get("body") or ""))
        if kind == "file":
            ref = str(self._payload.get("file_ref") or "")
            title = str(self._payload.get("body") or os.path.basename(ref))
            return FileAttachmentCard(
                file_ref=ref, title=title, t_zh=self._t_zh, mine=self._who == "me"
            )
        if kind == "share_archive":
            return self._make_archive_card()
        if kind == "share_link":
            return self._make_link_card()
        return self._make_text_bubble(
            str(self._payload.get("body") or f"[{kind}]")
        )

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
        if ref.startswith("vault:"):
            bits.append(self._t_zh and "云端档案" or "Cloud archive")
        return ShareCard(
            icon_key="image",
            title=str(self._payload.get("body") or (self._t_zh and "项目档案" or "Project archive")),
            meta=" · ".join(bits),
            mine=self._who == "me",
            t_zh=self._t_zh,
        )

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
    def _peer_label(self, payload: dict) -> str:
        if self._who == "me":
            return str(payload.get("from_email") or (self._t_zh and "我" or "Me"))
        return str(payload.get("from_email") or payload.get("peer_email") or "?")

    def _sender_name(self, payload: dict) -> str:
        if self._who == "me":
            return self._t_zh and "我" or "Me"
        return str(payload.get("from_email") or payload.get("peer_email") or "?")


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
            t_zh and "分享云端镜像" or "Share cloud image",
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
        input_row.addWidget(self._edit, 1)

        self._send_btn = QtWidgets.QPushButton(t_zh and "发送" or "Send")
        self._send_btn.setObjectName(theme.BTN_PRIMARY)
        self._send_btn.setIcon(nav_icon("send", size=14))
        self._send_btn.setIconSize(QtCore.QSize(14, 14))
        self._send_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._send_btn.clicked.connect(self._on_send_clicked)
        input_row.addWidget(self._send_btn, 0, QtCore.Qt.AlignmentFlag.AlignBottom)
        lay.addLayout(input_row)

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

    def _on_send_clicked(self) -> None:
        text = self._edit.toPlainText().strip()
        if not text:
            return
        self.text_submitted.emit(text)
        self._edit.clear()

    def set_enabled_send(self, enabled: bool) -> None:
        self._send_btn.setEnabled(enabled)
        self._edit.setEnabled(enabled)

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
