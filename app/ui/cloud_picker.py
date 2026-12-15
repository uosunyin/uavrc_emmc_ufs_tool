"""云端对象选择器：按文件 / 按设备档案两种方式选要分享的对象。

为什么单独一个弹窗：原来的实现是 ``QInputDialog.getItem(parent=好友页)``，而聊天
弹窗是 ``Tool + WindowStaysOnTopHint`` 的顶层窗口，选择器被挂在后面那一层，表现
为「弹出窗口打开时云端数据选不了」。这里父窗口取当前活动窗口，并且是真正的
非输入式列表（多选 + 搜索），不再依赖输入框。

两种方式共用一份数据（``/user/cloud/vault`` 的全量引用），只是过滤维度不同：

- **按文件**：名称 / 大小 / 创建时间 / 所属设备档案，支持搜索与多选。
- **按设备档案**：先列设备档案（本地文件图谱的 entity 名），选中后只显示该档案的文件。

「设备」一律指文件图谱中的设备档案（entity），不是物理磁盘。
"""
from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from PySide6 import QtCore, QtWidgets

from ui import theme
from ui.icons import nav_icon

GAP_XS = 4
GAP_SM = 8
GAP_MD = 12
GAP_LG = 16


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


def _short_time(raw: str) -> str:
    """ISO 时间 → 本地时区的 ``YYYY-MM-DD HH:MM``。

    后端回来的时间戳有时带时区、有时不带（MySQL ``DATETIME`` 会丢掉偏移）。
    不带时区的一律按 UTC 理解再转本地，否则同一时刻会显示成两个不同的钟点。
    """
    text = str(raw or "").strip()
    if not text:
        return "—"
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
        if dt.tzinfo is None:
            dt = dt.replace(tzinfo=timezone.utc)
        return dt.astimezone().strftime("%Y-%m-%d %H:%M")
    except Exception:
        pass
    return text.replace("T", " ")[:16]


def _short_fp(raw: str) -> str:
    """指纹只取前 8 位：够区分同名文件，又不会把表格撑爆。"""
    return str(raw or "").strip()[:8]


def _path_text(it: dict) -> str:
    """路径列：有逻辑路径就用它，否则退回短 ref id（至少能区分两条同名记录）。"""
    path = str(it.get("logical_path") or "").strip()
    if path:
        return path
    ref = str(it.get("ref_id") or "")
    fp = _short_fp(it.get("fingerprint") or "")
    bits = [f"#{ref[:8]}"] if ref else []
    if fp:
        bits.append(fp)
    return " · ".join(bits) or "—"


def _detail_text(it: dict, device_label: Callable[[str], str], t_fn: Callable[[str, str], str]) -> str:
    """选中项的完整描述：名称、大小、时间、设备、路径与指纹都列出来。"""
    parts = [str(it.get("title") or it.get("ref_id") or "?")]
    parts.append(_fmt_bytes(int(it.get("size_bytes") or 0)))
    when = _short_time(str(it.get("created_at") or ""))
    if when and when != "—":
        parts.append(when)
    parts.append(device_label(str(it.get("entity_id") or "")))
    path = str(it.get("logical_path") or "").strip()
    if path:
        parts.append(path)
    fp = _short_fp(it.get("fingerprint") or "")
    if fp:
        parts.append(t_fn(f"指纹 {fp}", f"fp {fp}"))
    return " · ".join(p for p in parts if p)


class CloudPickDialog(QtWidgets.QDialog):
    """选择一个或多个云端对象；``selected()`` 返回 ``[{ref_id, title, ...}]``。"""

    MODE_FILES = "files"
    MODE_DEVICES = "devices"

    COL_NAME = 0
    COL_SIZE = 1
    COL_TIME = 2
    COL_DEVICE = 3
    COL_PATH = 4

    def __init__(
        self,
        *,
        items: List[dict],
        entity_names: Optional[Dict[str, str]] = None,
        t_fn: Callable[[str, str], str] = lambda zh, en: zh,
        multi: bool = False,
        title: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._items = [dict(x or {}) for x in (items or [])]
        # 调用方可能把「取名字的回调」直接传进来；dict(method) 会抛 TypeError，
        # 让整个选择器打不开，所以这里自己兜住。
        try:
            names = entity_names() if callable(entity_names) else entity_names
            self._entity_names = dict(names or {})
        except Exception:
            self._entity_names = {}
        self._multi = bool(multi)
        self._mode = self.MODE_FILES
        self._device_filter = ""
        self._picked: List[dict] = []

        self.setWindowTitle(title or self._t("选择云端对象", "Pick a cloud object"))
        self.setModal(True)
        self.resize(620, 520)
        self.setMinimumSize(480, 400)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        # 顶部：两种方式 + 搜索
        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(GAP_SM)
        self._mode_files = QtWidgets.QPushButton(self._t("按文件", "By file"))
        self._mode_devices = QtWidgets.QPushButton(self._t("按设备档案", "By device archive"))
        for btn, mode in ((self._mode_files, self.MODE_FILES), (self._mode_devices, self.MODE_DEVICES)):
            btn.setCheckable(True)
            btn.setObjectName("segTab")
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, m=mode: self._set_mode(m))
            top.addWidget(btn)
        top.addStretch(1)
        self._search = QtWidgets.QLineEdit()
        self._search.setObjectName(theme.FORM_INPUT)
        self._search.setPlaceholderText(self._t("搜索名称", "Search by name"))
        self._search.setFixedHeight(32)
        self._search.addAction(
            nav_icon("search", size=14), QtWidgets.QLineEdit.ActionPosition.LeadingPosition
        )
        self._search.textChanged.connect(lambda _t: self._render())
        top.addWidget(self._search, 1)
        lay.addLayout(top)

        # 按设备档案：档案下拉（只在档案模式下显示）
        self._device_row = QtWidgets.QWidget()
        dl = QtWidgets.QHBoxLayout(self._device_row)
        dl.setContentsMargins(0, 0, 0, 0)
        dl.setSpacing(GAP_SM)
        dl.addWidget(QtWidgets.QLabel(self._t("设备档案", "Device archive")))
        self._device_combo = QtWidgets.QComboBox()
        self._device_combo.setObjectName(theme.FORM_INPUT)
        self._device_combo.setFixedHeight(32)
        self._device_combo.currentIndexChanged.connect(self._on_device_changed)
        dl.addWidget(self._device_combo, 1)
        lay.addWidget(self._device_row)
        self._device_row.setVisible(False)

        self._table = QtWidgets.QTableWidget(0, 5)
        self._table.setObjectName(theme.CLOUD_TABLE)
        self._table.setHorizontalHeaderLabels(
            [
                self._t("名称", "Name"),
                self._t("大小", "Size"),
                self._t("创建时间", "Created"),
                self._t("设备档案", "Device archive"),
                self._t("路径 / 指纹", "Path / fingerprint"),
            ]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(
            QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows
        )
        self._table.setSelectionMode(
            QtWidgets.QAbstractItemView.SelectionMode.ExtendedSelection
            if self._multi
            else QtWidgets.QAbstractItemView.SelectionMode.SingleSelection
        )
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(self.COL_NAME, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col, width in ((self.COL_SIZE, 88), (self.COL_TIME, 140), (self.COL_DEVICE, 120), (self.COL_PATH, 180)):
            hdr.setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeMode.Interactive)
            self._table.setColumnWidth(col, width)
        self._table.itemDoubleClicked.connect(lambda _i: self._accept())
        lay.addWidget(self._table, 1)

        self._empty = QtWidgets.QLabel(self._t("没有可用的云端对象", "No cloud objects available"))
        self._empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._empty.setStyleSheet("color:#6B7280; font-size:12px;")
        lay.addWidget(self._empty)

        # 选中详情：同名文件只看表格一行还是分不清，这里把路径 / 指纹 / 所属档案都摊开。
        self._detail = QtWidgets.QLabel("")
        self._detail.setObjectName(theme.PANE_EMPTY_HINT)
        self._detail.setWordWrap(True)
        lay.addWidget(self._detail)

        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(GAP_SM)
        self._count = QtWidgets.QLabel("")
        self._count.setStyleSheet("color:#6B7280; font-size:11px;")
        btns.addWidget(self._count, 1)
        cancel = QtWidgets.QPushButton(self._t("取消", "Cancel"))
        cancel.setObjectName(theme.BTN_GHOST)
        cancel.setFixedHeight(32)
        cancel.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        self._ok = QtWidgets.QPushButton(self._t("确定", "OK"))
        self._ok.setObjectName(theme.BTN_PRIMARY)
        self._ok.setFixedHeight(32)
        self._ok.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._ok.clicked.connect(self._accept)
        btns.addWidget(self._ok)
        lay.addLayout(btns)

        self._table.itemSelectionChanged.connect(self._sync_ok)
        self._set_mode(self.MODE_FILES)

    # ----- 数据 -----
    def _device_ids(self) -> List[str]:
        seen: List[str] = []
        for it in self._items:
            eid = str(it.get("entity_id") or "")
            if eid and eid not in seen:
                seen.append(eid)
        return seen

    def _device_label(self, eid: str) -> str:
        if not eid:
            return self._t("未关联档案", "No archive")
        return self._entity_names.get(eid) or eid[:8]

    def _set_mode(self, mode: str) -> None:
        self._mode = mode
        self._mode_files.setChecked(mode == self.MODE_FILES)
        self._mode_devices.setChecked(mode == self.MODE_DEVICES)
        self._device_row.setVisible(mode == self.MODE_DEVICES)
        if mode == self.MODE_DEVICES and self._device_combo.count() == 0:
            self._device_combo.blockSignals(True)
            self._device_combo.addItem(self._t("全部设备档案", "All device archives"), "")
            for eid in self._device_ids():
                self._device_combo.addItem(self._device_label(eid), eid)
            self._device_combo.blockSignals(False)
        self._render()

    def _on_device_changed(self, _idx: int) -> None:
        self._device_filter = str(self._device_combo.currentData() or "")
        self._render()

    def _visible_items(self) -> List[dict]:
        query = self._search.text().strip().lower()
        out = []
        for it in self._items:
            if self._mode == self.MODE_DEVICES and self._device_filter:
                if str(it.get("entity_id") or "") != self._device_filter:
                    continue
            title = str(it.get("title") or it.get("ref_id") or "")
            # 搜索同时匹配名称与路径：同名文件只能靠路径区分。
            haystack = f"{title} {it.get('logical_path') or ''}".lower()
            if query and query not in haystack:
                continue
            out.append(it)
        return out

    def _render(self) -> None:
        rows = self._visible_items()
        self._table.setRowCount(0)
        for it in rows:
            r = self._table.rowCount()
            self._table.insertRow(r)
            it_row = QtWidgets.QTableWidgetItem(str(it.get("title") or it.get("ref_id") or "?"))
            it_row.setData(QtCore.Qt.ItemDataRole.UserRole, it)
            self._table.setItem(r, self.COL_NAME, it_row)
            self._table.setItem(
                r, self.COL_SIZE, QtWidgets.QTableWidgetItem(_fmt_bytes(int(it.get("size_bytes") or 0)))
            )
            self._table.setItem(
                r, self.COL_TIME, QtWidgets.QTableWidgetItem(_short_time(str(it.get("created_at") or "")))
            )
            self._table.setItem(
                r,
                self.COL_DEVICE,
                QtWidgets.QTableWidgetItem(self._device_label(str(it.get("entity_id") or ""))),
            )
            self._table.setItem(
                r, self.COL_PATH, QtWidgets.QTableWidgetItem(_path_text(it))
            )
        self._table.setVisible(bool(rows))
        self._empty.setVisible(not rows)
        self._sync_ok()

    def _selected_items(self) -> List[dict]:
        out: List[dict] = []
        for idx in self._table.selectionModel().selectedRows() if self._table.selectionModel() else []:
            cell = self._table.item(idx.row(), self.COL_NAME)
            if cell is not None:
                data = cell.data(QtCore.Qt.ItemDataRole.UserRole)
                if isinstance(data, dict):
                    out.append(data)
        return out

    def _sync_ok(self) -> None:
        picked = self._selected_items()
        n = len(picked)
        self._ok.setEnabled(n > 0)
        self._ok.setText(
            self._t(f"确定（{n}）", f"OK ({n})") if self._multi and n else self._t("确定", "OK")
        )
        self._count.setText(
            self._t(f"已选 {n} 项", f"{n} selected") if n else ""
        )
        if not picked:
            self._detail.setText("")
        elif len(picked) == 1:
            self._detail.setText(_detail_text(picked[0], self._device_label, self._t))
        else:
            self._detail.setText(
                self._t(
                    f"已选 {n} 项，共 {_fmt_bytes(sum(int(x.get('size_bytes') or 0) for x in picked))}",
                    f"{n} selected, {_fmt_bytes(sum(int(x.get('size_bytes') or 0) for x in picked))} total",
                )
            )

    def _accept(self) -> None:
        picked = self._selected_items()
        if not picked:
            return
        self._picked = picked
        self.accept()

    # ----- 对外 -----
    def selected(self) -> List[dict]:
        return list(self._picked)


def pick_cloud_objects(
    host: Optional[QtWidgets.QWidget],
    *,
    items: List[dict],
    entity_names: Optional[Dict[str, str]] = None,
    t_fn: Callable[[str, str], str] = lambda zh, en: zh,
    multi: bool = False,
    title: str = "",
) -> List[dict]:
    """同步弹出选择器，返回选中的对象（取消返回空列表）。

    ``host`` 传当前活动窗口而不是固定的某个页面：聊天弹窗在最前面时，选择器
    必须挂在它上面，否则会被压在后面、点不到（正是「弹出窗口下选不了」的成因）。
    """
    dlg = CloudPickDialog(
        items=items,
        entity_names=entity_names,
        t_fn=t_fn,
        multi=multi,
        title=title,
        parent=host,
    )
    if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
        return []
    return dlg.selected()


class DevicePickDialog(QtWidgets.QDialog):
    """从文件图谱的设备档案里选**一个**要分享的档案。

    与 ``CloudPickDialog`` 的分工：那个选的是云端对象（文件 / 引用），这个选的是
    设备档案本身（``entity``）。「设备档案」是图谱里的 entity，不是此刻插着的物理
    磁盘，所以这里只读 ``FileGraphStore.list_entities`` 的结果。
    """

    COL_NAME = 0
    COL_TYPE = 1
    COL_FILES = 2
    COL_UPDATED = 3

    def __init__(
        self,
        *,
        items: List[dict],
        type_label: Optional[Callable[[str], str]] = None,
        t_fn: Callable[[str, str], str] = lambda zh, en: zh,
        title: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._items = [dict(x or {}) for x in (items or [])]
        self._type_label = type_label or (lambda et: str(et or ""))
        self._picked: Optional[dict] = None

        self.setWindowTitle(title or self._t("选择设备档案", "Pick a device archive"))
        self.setModal(True)
        self.resize(560, 460)
        self.setMinimumSize(420, 340)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        top = QtWidgets.QHBoxLayout()
        top.setContentsMargins(0, 0, 0, 0)
        top.setSpacing(GAP_SM)
        self._search = QtWidgets.QLineEdit()
        self._search.setObjectName(theme.FORM_INPUT)
        self._search.setPlaceholderText(self._t("搜索档案名称", "Search archives"))
        self._search.setFixedHeight(32)
        self._search.addAction(
            nav_icon("search", size=14), QtWidgets.QLineEdit.ActionPosition.LeadingPosition
        )
        self._search.textChanged.connect(lambda _t: self._render())
        top.addWidget(self._search, 1)
        lay.addLayout(top)

        self._table = QtWidgets.QTableWidget(0, 4)
        self._table.setObjectName(theme.CLOUD_TABLE)
        self._table.setHorizontalHeaderLabels(
            [
                self._t("名称", "Name"),
                self._t("类型", "Type"),
                self._t("文件数", "Files"),
                self._t("更新时间", "Updated"),
            ]
        )
        self._table.verticalHeader().setVisible(False)
        self._table.setShowGrid(False)
        self._table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        self._table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        self._table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        hdr = self._table.horizontalHeader()
        hdr.setSectionResizeMode(self.COL_NAME, QtWidgets.QHeaderView.ResizeMode.Stretch)
        for col, width in ((self.COL_TYPE, 110), (self.COL_FILES, 70), (self.COL_UPDATED, 140)):
            hdr.setSectionResizeMode(col, QtWidgets.QHeaderView.ResizeMode.Interactive)
            self._table.setColumnWidth(col, width)
        self._table.itemDoubleClicked.connect(lambda _i: self._accept())
        lay.addWidget(self._table, 1)

        self._empty = QtWidgets.QLabel(
            self._t("还没有设备档案，请先在文件图谱里创建", "No device archives yet. Create one in the file graph first.")
        )
        self._empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._empty.setStyleSheet("color:#6B7280; font-size:12px;")
        self._empty.setWordWrap(True)
        lay.addWidget(self._empty)

        self._detail = QtWidgets.QLabel("")
        self._detail.setObjectName(theme.PANE_EMPTY_HINT)
        self._detail.setWordWrap(True)
        lay.addWidget(self._detail)

        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(GAP_SM)
        btns.addStretch(1)
        cancel = QtWidgets.QPushButton(self._t("取消", "Cancel"))
        cancel.setObjectName(theme.BTN_GHOST)
        cancel.setFixedHeight(32)
        cancel.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        self._ok = QtWidgets.QPushButton(self._t("分享", "Share"))
        self._ok.setObjectName(theme.BTN_PRIMARY)
        self._ok.setFixedHeight(32)
        self._ok.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._ok.clicked.connect(self._accept)
        btns.addWidget(self._ok)
        lay.addLayout(btns)

        self._table.itemSelectionChanged.connect(self._sync_ok)
        self._render()

    def _visible_items(self) -> List[dict]:
        query = self._search.text().strip().lower()
        if not query:
            return list(self._items)
        return [
            it
            for it in self._items
            if query in str(it.get("name") or "").lower()
            or query in str(it.get("note") or "").lower()
            or query in str(it.get("type") or "").lower()
        ]

    def _render(self) -> None:
        rows = self._visible_items()
        self._table.setRowCount(0)
        for it in rows:
            r = self._table.rowCount()
            self._table.insertRow(r)
            name_item = QtWidgets.QTableWidgetItem(str(it.get("name") or it.get("id") or "?"))
            name_item.setData(QtCore.Qt.ItemDataRole.UserRole, it)
            self._table.setItem(r, self.COL_NAME, name_item)
            self._table.setItem(
                r, self.COL_TYPE, QtWidgets.QTableWidgetItem(self._type_label(str(it.get("type") or "")))
            )
            files_item = QtWidgets.QTableWidgetItem(str(int(it.get("file_count") or 0)))
            files_item.setTextAlignment(
                QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
            )
            self._table.setItem(r, self.COL_FILES, files_item)
            self._table.setItem(
                r, self.COL_UPDATED, QtWidgets.QTableWidgetItem(_short_time(str(it.get("updated_at") or "")))
            )
        self._table.setVisible(bool(rows))
        self._empty.setVisible(not rows)
        self._sync_ok()

    def _selected(self) -> Optional[dict]:
        model = self._table.selectionModel()
        for idx in model.selectedRows() if model else []:
            cell = self._table.item(idx.row(), self.COL_NAME)
            if cell is not None:
                data = cell.data(QtCore.Qt.ItemDataRole.UserRole)
                if isinstance(data, dict):
                    return data
        return None

    def _sync_ok(self) -> None:
        picked = self._selected()
        self._ok.setEnabled(picked is not None)
        if not picked:
            self._detail.setText("")
            return
        bits = [str(picked.get("name") or picked.get("id") or "?")]
        bits.append(self._type_label(str(picked.get("type") or "")))
        bits.append(
            self._t(
                f"{int(picked.get('file_count') or 0)} 个文件",
                f"{int(picked.get('file_count') or 0)} files",
            )
        )
        updated = _short_time(str(picked.get("updated_at") or ""))
        if updated and updated != "—":
            bits.append(updated)
        note = str(picked.get("note") or "").strip()
        if note:
            bits.append(note)
        self._detail.setText(" · ".join(b for b in bits if b))

    def _accept(self) -> None:
        picked = self._selected()
        if picked is None:
            return
        self._picked = picked
        self.accept()

    # ----- 对外 -----
    def selected(self) -> Optional[dict]:
        return dict(self._picked) if self._picked else None


def pick_device_archive(
    host: Optional[QtWidgets.QWidget],
    *,
    items: List[dict],
    type_label: Optional[Callable[[str], str]] = None,
    t_fn: Callable[[str, str], str] = lambda zh, en: zh,
    title: str = "",
) -> Optional[dict]:
    """同步弹出设备档案选择器，返回选中的档案（取消返回 None）。"""
    dlg = DevicePickDialog(
        items=items,
        type_label=type_label,
        t_fn=t_fn,
        title=title,
        parent=host,
    )
    if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
        return None
    return dlg.selected()
