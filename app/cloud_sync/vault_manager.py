"""Qt dialog: cloud vault file manager + device recycle bin."""

from __future__ import annotations

from collections import defaultdict
from typing import Any, Callable, Dict, List, Optional

from PySide6 import QtCore, QtWidgets

from .client import CloudSyncClient, CloudSyncError
from .ops import format_bytes, quota_hint


class VaultManagerDialog(QtWidgets.QDialog):
    """Tabs: active cloud files / recycle bin. Slim + expand capacity."""

    def __init__(
        self,
        parent: QtWidgets.QWidget,
        *,
        client: CloudSyncClient,
        store=None,
        t: Optional[Callable[[str, str], str]] = None,
        on_expand_quota: Optional[Callable[[], None]] = None,
        entity_id: str = "",
    ):
        super().__init__(parent)
        self._client = client
        self._store = store
        self._t = t or (lambda zh, en: zh)
        self._on_expand = on_expand_quota
        self._entity_filter = entity_id or ""
        self._quota: Dict[str, Any] = {}
        self.setWindowTitle(self._t("云端文件管理", "Cloud File Manager"))
        self.resize(780, 520)
        self._build()
        self.refresh_all()

    def _build(self) -> None:
        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        self.lb_quota = QtWidgets.QLabel("—")
        self.lb_quota.setWordWrap(True)
        self.bar = QtWidgets.QProgressBar()
        self.bar.setRange(0, 100)
        self.bar.setTextVisible(True)
        lay.addWidget(self.lb_quota)
        lay.addWidget(self.bar)

        filt = QtWidgets.QHBoxLayout()
        filt.addWidget(QtWidgets.QLabel(self._t("设备过滤", "Entity filter")))
        self.cmb_entity = QtWidgets.QComboBox()
        self.cmb_entity.setMinimumWidth(220)
        self.cmb_entity.addItem(self._t("全部设备", "All devices"), "")
        if self._store is not None:
            try:
                for e in self._store.list_entities() or []:
                    self.cmb_entity.addItem(str(e.get("name") or e.get("id")), str(e.get("id") or ""))
            except Exception:
                pass
        if self._entity_filter:
            idx = self.cmb_entity.findData(self._entity_filter)
            if idx >= 0:
                self.cmb_entity.setCurrentIndex(idx)
        self.cmb_entity.currentIndexChanged.connect(lambda *_: self.refresh_all())
        filt.addWidget(self.cmb_entity, 1)
        btn_refresh = QtWidgets.QPushButton(self._t("刷新", "Refresh"))
        btn_refresh.clicked.connect(self.refresh_all)
        filt.addWidget(btn_refresh)
        lay.addLayout(filt)

        self.tabs = QtWidgets.QTabWidget()
        self.tbl_active = self._make_table(
            [
                self._t("名称", "Name"),
                self._t("路径", "Path"),
                self._t("大小", "Size"),
                self._t("引用数", "Refs"),
                self._t("设备", "Entity"),
                self._t("同步时间", "Synced"),
            ]
        )
        self.tbl_trash = self._make_table(
            [
                self._t("名称", "Name"),
                self._t("路径", "Path"),
                self._t("大小", "Size"),
                self._t("设备", "Entity"),
                self._t("删除时间", "Deleted"),
                self._t("剩余天", "Days left"),
            ]
        )
        self.tabs.addTab(self._wrap_table(self.tbl_active, active=True), self._t("云文件", "Cloud files"))
        self.tabs.addTab(self._wrap_table(self.tbl_trash, active=False), self._t("回收站", "Recycle bin"))
        lay.addWidget(self.tabs, 1)

        bottom = QtWidgets.QHBoxLayout()
        self.btn_slim = QtWidgets.QPushButton(self._t("瘦身…", "Slim…"))
        self.btn_slim.setToolTip(
            self._t(
                "清理云端多余引用与本地图谱副本节点（默认不删磁盘文件）",
                "Remove extra cloud refs and local graph copy nodes (disk files kept by default)",
            )
        )
        self.btn_slim.clicked.connect(self._on_slim)
        bottom.addWidget(self.btn_slim)
        bottom.addStretch(1)
        self.btn_expand = QtWidgets.QPushButton(self._t("扩充容量", "Expand capacity"))
        self.btn_expand.setToolTip(
            self._t(
                "前往会员续费；后期将支持付费加购容量包",
                "Open membership renew; paid capacity packs later",
            )
        )
        self.btn_expand.clicked.connect(self._expand)
        bottom.addWidget(self.btn_expand)
        btn_close = QtWidgets.QPushButton(self._t("关闭", "Close"))
        btn_close.clicked.connect(self.accept)
        bottom.addWidget(btn_close)
        lay.addLayout(bottom)

    def _make_table(self, headers: List[str]) -> QtWidgets.QTableWidget:
        t = QtWidgets.QTableWidget(0, len(headers))
        t.setHorizontalHeaderLabels(headers)
        t.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        t.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        t.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        t.horizontalHeader().setStretchLastSection(True)
        t.horizontalHeader().setSectionResizeMode(QtWidgets.QHeaderView.Interactive)
        t.setAlternatingRowColors(True)
        return t

    def _wrap_table(self, table: QtWidgets.QTableWidget, *, active: bool) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        v = QtWidgets.QVBoxLayout(w)
        v.setContentsMargins(0, 8, 0, 0)
        v.addWidget(table, 1)
        row = QtWidgets.QHBoxLayout()
        if active:
            b1 = QtWidgets.QPushButton(self._t("移入回收站", "Move to trash"))
            b1.clicked.connect(self._trash_selected)
            row.addWidget(b1)
        else:
            b1 = QtWidgets.QPushButton(self._t("恢复", "Restore"))
            b1.clicked.connect(self._restore_selected)
            row.addWidget(b1)
            b2 = QtWidgets.QPushButton(self._t("立即清空", "Purge now"))
            b2.clicked.connect(self._purge_selected)
            row.addWidget(b2)
            b3 = QtWidgets.QPushButton(self._t("清理过期", "Purge expired"))
            b3.clicked.connect(self._purge_expired)
            row.addWidget(b3)
        row.addStretch(1)
        v.addLayout(row)
        return w

    def _entity_id(self) -> str:
        return str(self.cmb_entity.currentData() or "")

    def _entity_name(self, eid: str) -> str:
        if not eid:
            return self._t("未关联", "Unlinked")
        if self._store is None:
            return eid[:8]
        try:
            e = self._store.get_entity(eid)
            if e:
                return str(e.get("name") or eid[:8])
        except Exception:
            pass
        return eid[:8] if eid else self._t("未关联", "Unlinked")

    def _apply_quota(self, q: Dict[str, Any]) -> None:
        self._quota = q or {}
        used = int(self._quota.get("used_bytes") or 0)
        limit = int(self._quota.get("limit_bytes") or 0)
        trash = int(self._quota.get("trash_bytes") or 0)
        days = int(self._quota.get("trash_days") or 30)
        self.lb_quota.setText(
            quota_hint(self._quota)
            + self._t(f"；回收站保留 {days} 天", f"; trash kept {days} days")
        )
        if limit <= 0:
            self.bar.setValue(0)
            self.bar.setFormat(self._t("无配额", "No quota"))
        else:
            pct = min(100, int(used * 100 / limit))
            self.bar.setValue(pct)
            rem = max(0, limit - used)
            fmt = f"{format_bytes(used)} / {format_bytes(limit)} · {self._t('剩余', 'left')} {format_bytes(rem)}"
            if trash > 0:
                fmt += f" · {self._t('含回收站', 'incl. trash')} {format_bytes(trash)}"
            self.bar.setFormat(fmt)

    def refresh_all(self) -> None:
        eid = self._entity_id()
        try:
            vault = self._client.list_vault(eid)
            trash = self._client.list_trash(eid)
        except CloudSyncError as e:
            QtWidgets.QMessageBox.warning(self, self._t("云同步", "Cloud Sync"), f"{e.code}: {e.message}")
            return
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._t("云同步", "Cloud Sync"), str(e))
            return
        q = vault.get("quota") if isinstance(vault.get("quota"), dict) else {}
        if not q and isinstance(trash.get("quota"), dict):
            q = trash["quota"]
        if not q:
            try:
                q = self._client.get_quota()
            except Exception:
                q = {}
        self._apply_quota(q)
        self._fill_active(list(vault.get("items") or []))
        self._fill_trash(list(trash.get("items") or []))

    def _fill_active(self, items: List[dict]) -> None:
        self.tbl_active.setRowCount(0)
        for ref in items:
            if not isinstance(ref, dict):
                continue
            obj = ref.get("object") if isinstance(ref.get("object"), dict) else {}
            r = self.tbl_active.rowCount()
            self.tbl_active.insertRow(r)
            vals = [
                str(ref.get("display_name") or ""),
                str(ref.get("logical_path") or ""),
                format_bytes(int(obj.get("size_bytes") or 0)),
                str(int(ref.get("ref_count") or 1)),
                self._entity_name(str(ref.get("entity_id") or "")),
                str(ref.get("created_at") or "")[:19].replace("T", " "),
            ]
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                if c == 0:
                    it.setData(QtCore.Qt.UserRole, str(ref.get("ref_id") or ""))
                    it.setData(QtCore.Qt.UserRole + 1, int(ref.get("ref_count") or 1))
                self.tbl_active.setItem(r, c, it)

    def _fill_trash(self, items: List[dict]) -> None:
        self.tbl_trash.setRowCount(0)
        # Group display by entity: sort unlinked last
        items = sorted(
            [x for x in items if isinstance(x, dict)],
            key=lambda r: (str(r.get("entity_id") or "~~~~"), str(r.get("deleted_at") or "")),
        )
        for ref in items:
            obj = ref.get("object") if isinstance(ref.get("object"), dict) else {}
            r = self.tbl_trash.rowCount()
            self.tbl_trash.insertRow(r)
            days = ref.get("days_left")
            vals = [
                str(ref.get("display_name") or ""),
                str(ref.get("logical_path") or ""),
                format_bytes(int(obj.get("size_bytes") or 0)),
                self._entity_name(str(ref.get("entity_id") or "")),
                str(ref.get("deleted_at") or "")[:19].replace("T", " "),
                "—" if days is None else str(days),
            ]
            for c, v in enumerate(vals):
                it = QtWidgets.QTableWidgetItem(v)
                if c == 0:
                    it.setData(QtCore.Qt.UserRole, str(ref.get("ref_id") or ""))
                self.tbl_trash.setItem(r, c, it)

    def _selected_ref_ids(self, table: QtWidgets.QTableWidget) -> List[str]:
        ids: List[str] = []
        for idx in table.selectionModel().selectedRows():
            it = table.item(idx.row(), 0)
            if not it:
                continue
            rid = str(it.data(QtCore.Qt.UserRole) or "")
            if rid:
                ids.append(rid)
        return ids

    def _trash_selected(self) -> None:
        ids = self._selected_ref_ids(self.tbl_active)
        if not ids:
            return
        shared_n = 0
        for idx in self.tbl_active.selectionModel().selectedRows():
            it = self.tbl_active.item(idx.row(), 0)
            if it and int(it.data(QtCore.Qt.UserRole + 1) or 1) > 1:
                shared_n += 1
        msg = self._t(
            f"将 {len(ids)} 项移入云端回收站？\n回收站内仍占用配额；默认 30 天后彻底清除。",
            f"Move {len(ids)} item(s) to cloud trash?\nTrash still counts toward quota; purged after ~30 days.",
        )
        if shared_n:
            msg += self._t(
                f"\n其中 {shared_n} 项内容仍被其他路径/设备引用，仅移除本关联。",
                f"\n{shared_n} item(s) are shared; only this ref will be removed.",
            )
        if (
            QtWidgets.QMessageBox.question(self, self._t("移入回收站", "Move to trash"), msg)
            != QtWidgets.QMessageBox.Yes
        ):
            return
        err = 0
        for rid in ids:
            try:
                self._client.delete_ref(rid)
            except Exception:
                err += 1
        if err:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("部分失败", "Partial failure"),
                self._t(f"{err} 项未能移入回收站", f"{err} item(s) failed"),
            )
        self.refresh_all()

    def _restore_selected(self) -> None:
        ids = self._selected_ref_ids(self.tbl_trash)
        if not ids:
            return
        err = 0
        for rid in ids:
            try:
                self._client.restore_trash(rid)
            except Exception:
                err += 1
        if err:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("部分失败", "Partial failure"),
                self._t(f"{err} 项恢复失败", f"{err} restore(s) failed"),
            )
        self.refresh_all()

    def _purge_selected(self) -> None:
        ids = self._selected_ref_ids(self.tbl_trash)
        if not ids:
            return
        if (
            QtWidgets.QMessageBox.warning(
                self,
                self._t("立即清空", "Purge now"),
                self._t(
                    f"彻底删除选中的 {len(ids)} 项？\n若内容无其他引用，将删除云端文件并释放配额，不可恢复。",
                    f"Permanently delete {len(ids)} item(s)?\nIf no other refs remain, the blob is removed and quota is freed.",
                ),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No,
            )
            != QtWidgets.QMessageBox.Yes
        ):
            return
        err = 0
        for rid in ids:
            try:
                self._client.purge_trash(rid)
            except Exception:
                err += 1
        if err:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("部分失败", "Partial failure"),
                self._t(f"{err} 项清空失败", f"{err} purge(s) failed"),
            )
        self.refresh_all()

    def _purge_expired(self) -> None:
        try:
            r = self._client.purge_expired_trash()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._t("清理失败", "Purge failed"), str(e))
            return
        QtWidgets.QMessageBox.information(
            self,
            self._t("清理完成", "Done"),
            self._t(
                f"已清理过期引用 {r.get('purged_refs', 0)}，对象 {r.get('purged_objects', 0)}；"
                f"另回收无引用对象 {r.get('reclaimed_objects', 0)}（{format_bytes(int(r.get('reclaimed_bytes') or 0))}）。",
                f"Purged refs {r.get('purged_refs', 0)}, objects {r.get('purged_objects', 0)}; "
                f"reclaimed {r.get('reclaimed_objects', 0)} orphan object(s) "
                f"({format_bytes(int(r.get('reclaimed_bytes') or 0))}).",
            ),
        )
        self.refresh_all()

    def _on_slim(self) -> None:
        """Remove extra cloud refs (same object) + local copy_of graph nodes (no disk delete)."""
        cloud_extra = 0
        local_copies = 0
        try:
            vault = self._client.list_vault("")
            items = [x for x in (vault.get("items") or []) if isinstance(x, dict)]
            by_obj: Dict[str, List[dict]] = defaultdict(list)
            for ref in items:
                by_obj[str(ref.get("object_id") or "")].append(ref)
            to_trash: List[str] = []
            for oid, refs in by_obj.items():
                if not oid or len(refs) <= 1:
                    continue
                # Keep newest created_at; soft-delete the rest
                refs_sorted = sorted(refs, key=lambda r: str(r.get("created_at") or ""), reverse=True)
                for extra in refs_sorted[1:]:
                    rid = str(extra.get("ref_id") or "")
                    if rid:
                        to_trash.append(rid)
            cloud_extra = len(to_trash)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._t("瘦身", "Slim"), str(e))
            return

        copy_file_ids: List[str] = []
        if self._store is not None:
            try:
                from file_graph.store import LINK_COPY

                for lk in self._store.list_links() or []:
                    if lk.get("rel") != LINK_COPY:
                        continue
                    # Prefer removing the "src" copy node when src is file
                    if lk.get("src_kind") == "file" and lk.get("src_id"):
                        copy_file_ids.append(str(lk["src_id"]))
                copy_file_ids = sorted(set(copy_file_ids))
                local_copies = len(copy_file_ids)
            except Exception:
                local_copies = 0

        if cloud_extra == 0 and local_copies == 0:
            QtWidgets.QMessageBox.information(
                self,
                self._t("瘦身", "Slim"),
                self._t("未发现可清理的多余云引用或本地副本节点。", "Nothing to slim."),
            )
            return

        msg = self._t(
            f"将移入回收站的多余云引用：{cloud_extra}\n"
            f"将从图谱移除的本地副本节点：{local_copies}\n"
            f"（不删除磁盘文件；共享内容仍保留一份活跃关联）",
            f"Extra cloud refs → trash: {cloud_extra}\n"
            f"Local copy nodes to remove: {local_copies}\n"
            f"(Disk files are kept; one active cloud ref remains per object)",
        )
        if (
            QtWidgets.QMessageBox.question(self, self._t("瘦身", "Slim"), msg)
            != QtWidgets.QMessageBox.Yes
        ):
            return

        cloud_ok = 0
        err = 0
        for rid in to_trash:
            try:
                self._client.delete_ref(rid)
                cloud_ok += 1
            except Exception:
                err += 1
        removed_local = 0
        if self._store is not None and copy_file_ids:
            for fid in copy_file_ids:
                try:
                    if self._store.delete_file(fid):
                        removed_local += 1
                except Exception:
                    err += 1
        QtWidgets.QMessageBox.information(
            self,
            self._t("瘦身完成", "Slim done"),
            self._t(
                f"云引用进站 {cloud_ok}；本地节点移除 {removed_local}。"
                + (f"\n部分失败：{err}" if err else ""),
                f"Cloud refs trashed: {cloud_ok}; local nodes removed: {removed_local}."
                + (f"\nFailures: {err}" if err else ""),
            ),
        )
        self.refresh_all()

    def _expand(self) -> None:
        if self._on_expand:
            self.accept()
            QtCore.QTimer.singleShot(0, self._on_expand)
        else:
            QtWidgets.QMessageBox.information(
                self,
                self._t("扩充容量", "Expand capacity"),
                self._t(
                    "请在授权中心续费会员以获得更高云空间配额。后期将支持付费加购容量包。",
                    "Renew membership in Auth Center for a higher quota. Paid capacity packs coming later.",
                ),
            )
