"""「我的云端分享记录」弹层：头栏云端按钮打开的就是它。

与输入栏的「选择云端数据发送」是两件事：
- 头栏：回看我**发出去**的分享（给谁、什么时候、哪个对象），可以打开对话、
  再次发送、复制引用；
- 输入栏：挑选云端对象发出去。
以前两个按钮都发同一个信号，用户点哪个都一样，完全分不清。
"""
from __future__ import annotations

from typing import Callable, List, Optional

from PySide6 import QtCore, QtWidgets

from ui import theme

GAP_SM = 8
GAP_MD = 12
GAP_LG = 16


def _short_time(raw: str) -> str:
    text = str(raw or "").replace("T", " ")
    return text[:16] if text else "—"


class MySharesDialog(QtWidgets.QDialog):
    """列出我发出的分享；每行三个动作。"""

    COL_NAME = 0
    COL_PEER = 1
    COL_TIME = 2

    def __init__(
        self,
        *,
        rows: List[dict],
        t_fn: Callable[[str, str], str],
        peer_names: Optional[dict] = None,
        on_open_chat: Optional[Callable[[str], None]] = None,
        on_reshare: Optional[Callable[[str, str], None]] = None,
        on_copy_ref: Optional[Callable[[str], None]] = None,
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._rows = list(rows or [])
        self._peer_names = dict(peer_names or {})
        self._on_open_chat = on_open_chat
        self._on_reshare = on_reshare
        self._on_copy_ref = on_copy_ref
        self.setModal(True)
        self.setWindowTitle(self._t("我的云端分享记录", "My cloud shares"))
        self.resize(640, 460)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        head = QtWidgets.QLabel(self._t("我的云端分享记录", "My cloud shares"))
        head.setObjectName(theme.PAGE_TITLE)
        lay.addWidget(head)
        desc = QtWidgets.QLabel(
            self._t(
                "这里是我发出去的云端分享。要发送新的云端数据，请用输入栏的云端按钮。",
                "Shares I have sent. To send new cloud data, use the cloud button in the input bar.",
            )
        )
        desc.setObjectName(theme.PAGE_DESC)
        desc.setWordWrap(True)
        lay.addWidget(desc)

        self._table = QtWidgets.QTableWidget(0, 3)
        self._table.setObjectName(theme.CLOUD_TABLE)
        self._table.setHorizontalHeaderLabels(
            [self._t("对象", "Object"), self._t("发给", "To"), self._t("时间", "Time")]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(self.COL_NAME, QtWidgets.QHeaderView.ResizeMode.Stretch)
        hdr.setSectionResizeMode(self.COL_PEER, QtWidgets.QHeaderView.ResizeMode.Interactive)
        hdr.setSectionResizeMode(self.COL_TIME, QtWidgets.QHeaderView.ResizeMode.Interactive)
        self._table.setColumnWidth(self.COL_PEER, 160)
        self._table.setColumnWidth(self.COL_TIME, 130)
        lay.addWidget(self._table, 1)

        self._empty = QtWidgets.QLabel(
            self._t("还没有分享过云端数据", "No cloud shares yet")
        )
        self._empty.setObjectName(theme.PANE_EMPTY_HINT)
        self._empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        lay.addWidget(self._empty)

        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(GAP_SM)
        self._open_btn = QtWidgets.QPushButton(self._t("打开对话", "Open chat"))
        self._open_btn.setObjectName(theme.BTN_GHOST)
        self._reshare_btn = QtWidgets.QPushButton(self._t("再次发送", "Send again"))
        self._reshare_btn.setObjectName(theme.BTN_GHOST)
        self._copy_btn = QtWidgets.QPushButton(self._t("复制引用", "Copy reference"))
        self._copy_btn.setObjectName(theme.BTN_GHOST)
        for b in (self._open_btn, self._reshare_btn, self._copy_btn):
            b.setFixedHeight(32)
            b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btns.addWidget(b)
        btns.addStretch(1)
        close = QtWidgets.QPushButton(self._t("关闭", "Close"))
        close.setObjectName(theme.BTN_PRIMARY)
        close.setFixedHeight(32)
        close.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        close.clicked.connect(self.reject)
        btns.addWidget(close)
        lay.addLayout(btns)

        self._open_btn.clicked.connect(lambda: self._run(self._on_open_chat, self._selected_ref()))
        self._reshare_btn.clicked.connect(lambda: self._run(self._on_reshare, self._selected_ref()))
        self._copy_btn.clicked.connect(lambda: self._run(self._on_copy_ref, self._selected_ref()))
        self._table.itemSelectionChanged.connect(self._sync_buttons)
        self._table.itemDoubleClicked.connect(lambda _i: self._run(self._on_open_chat, self._selected_ref()))
        self._render()

    # ----- 内部 -----
    def _render(self) -> None:
        self._table.setRowCount(0)
        for row in self._rows:
            r = self._table.rowCount()
            self._table.insertRow(r)
            title = str(row.get("title") or row.get("file_ref") or "?")
            cell = QtWidgets.QTableWidgetItem(title)
            cell.setData(QtCore.Qt.ItemDataRole.UserRole, row)
            self._table.setItem(r, self.COL_NAME, cell)
            peer = str(row.get("peer_id") or "")
            self._table.setItem(
                r, self.COL_PEER, QtWidgets.QTableWidgetItem(self._peer_names.get(peer, peer or "?"))
            )
            self._table.setItem(
                r, self.COL_TIME, QtWidgets.QTableWidgetItem(_short_time(str(row.get("created_at") or "")))
            )
        has_rows = bool(self._rows)
        self._table.setVisible(has_rows)
        self._empty.setVisible(not has_rows)
        self._sync_buttons()

    def _selected_row(self) -> Optional[dict]:
        idx = self._table.selectionModel().selectedRows() if self._table.selectionModel() else []
        if not idx:
            return None
        cell = self._table.item(idx[0].row(), self.COL_NAME)
        data = cell.data(QtCore.Qt.ItemDataRole.UserRole) if cell is not None else None
        return data if isinstance(data, dict) else None

    def _selected_ref(self) -> str:
        row = self._selected_row() or {}
        ref = str(row.get("file_ref") or "")
        return ref[6:] if ref.startswith("vault:") else ref

    def _sync_buttons(self) -> None:
        has = self._selected_row() is not None
        self._open_btn.setEnabled(has and callable(self._on_open_chat))
        self._reshare_btn.setEnabled(has and callable(self._on_reshare))
        self._copy_btn.setEnabled(has and callable(self._on_copy_ref))

    def _run(self, cb, ref_id: str) -> None:
        if not callable(cb) or not ref_id:
            return
        row = self._selected_row() or {}
        try:
            if cb is self._on_open_chat:
                cb(str(row.get("peer_id") or ""))
            else:
                cb(ref_id, str(row.get("title") or ""))
        except Exception:  # noqa: BLE001
            pass
