"""Background workspace scanner: fingerprint copies + naming-rule inference."""

from __future__ import annotations

import os
import re
from typing import Any, Callable, Dict, List, Optional, Sequence

from PySide6.QtCore import QObject, QThread, Signal, Slot

from .store import (
    CONF_PENDING,
    LINK_BACKUP,
    LINK_BELONGS,
    LINK_COPY,
    SOURCE_SCAN,
    FileGraphStore,
    quick_fingerprint,
)

_SKIP_DIR_NAMES = {".git", "__pycache__", ".cache", "node_modules"}
_INTERESTING_EXT = {".bin", ".img", ".raw", ".xml", ".zip", ".gz", ".tar", ".hex", ".fw"}
_MIPI_DIR_RE = re.compile(r"^(?P<serial>[A-Za-z0-9]{4,})(?P<ts>\d{14})$")


def iter_workspace_files(roots: Sequence[str], *, max_files: int = 5000) -> List[str]:
    found: List[str] = []
    for root in roots:
        r = os.path.abspath(root or "")
        if not r or not os.path.isdir(r):
            continue
        for dirpath, dirnames, filenames in os.walk(r):
            dirnames[:] = [d for d in dirnames if d not in _SKIP_DIR_NAMES and not d.startswith(".")]
            for name in filenames:
                ext = os.path.splitext(name)[1].lower()
                if ext and ext not in _INTERESTING_EXT:
                    continue
                found.append(os.path.join(dirpath, name))
                if len(found) >= max_files:
                    return found
    return found


def scan_workspace(
    store: FileGraphStore,
    roots: Sequence[str],
    *,
    progress_cb: Optional[Callable[[int, int, str], None]] = None,
    max_files: int = 5000,
) -> Dict[str, Any]:
    """
    Scan roots, upsert files, infer:
    - MiPi serial directories → entity
    - backup naming `{name}_{YYYYMMDD_HHMMSS}.bin` → backup_of
    - same quick fingerprint → copy_of (+ inherit belongs_to as pending)
    """
    paths = iter_workspace_files(roots, max_files=max_files)
    total = len(paths)
    stats = {
        "scanned": 0,
        "upserted": 0,
        "entities_created": 0,
        "links_created": 0,
        "copies": 0,
        "backups": 0,
        "errors": 0,
    }

    # Index existing by basename for backup inference
    by_basename: Dict[str, List[Dict[str, Any]]] = {}

    for i, path in enumerate(paths):
        if progress_cb:
            try:
                progress_cb(i, total, path)
            except Exception:
                pass
        try:
            fp = quick_fingerprint(path)
            f = store.upsert_file(path, fingerprint=fp, compute_fp=False)
            stats["upserted"] += 1
            stats["scanned"] += 1

            # MiPi directory serial → entity
            parent = os.path.basename(os.path.dirname(path))
            m = _MIPI_DIR_RE.match(parent or "")
            if m:
                serial = m.group("serial")
                ent = store.ensure_entity_from_device_ctx(
                    {
                        "name": serial,
                        "type": "drone",
                        "match_keys": {"mipi_serial": serial},
                        "note": f"自动识别自目录 {parent}",
                    }
                )
                if ent:
                    # Count as created only if just appeared — approximate via upsert link
                    before = store.get_entity(ent["id"])
                    link = store.link_file_to_entity(
                        f["id"],
                        ent["id"],
                        source=SOURCE_SCAN,
                        confidence=CONF_PENDING,
                        note="扫描：MiPi 序列号目录",
                    )
                    stats["links_created"] += 1
                    if before and before.get("file_count", 0) == 0:
                        stats["entities_created"] += 1
                    _ = link

            # Backup naming
            base_name = store.infer_backup_base(os.path.basename(path))
            if base_name:
                # Look for sibling / partition_io file with base name
                candidates = []
                # Prefer same workspace known files
                for existing in store.list_files():
                    if (existing.get("display_name") or "").lower() == base_name.lower():
                        candidates.append(existing)
                if not candidates:
                    # Try nearby directories
                    for root in roots:
                        cand = os.path.join(root, base_name)
                        if os.path.isfile(cand):
                            candidates.append(store.upsert_file(cand, compute_fp=True))
                if candidates:
                    related = candidates[0]
                    store.upsert_link(
                        "file",
                        f["id"],
                        "file",
                        related["id"],
                        LINK_BACKUP,
                        source=SOURCE_SCAN,
                        confidence=CONF_PENDING,
                        note="扫描：文件名时间戳备份规则",
                    )
                    stats["backups"] += 1
                    stats["links_created"] += 1
                    # Inherit entity pending
                    for lk in store.list_links():
                        if (
                            lk["src_kind"] == "file"
                            and lk["src_id"] == related["id"]
                            and lk["relation"] == LINK_BELONGS
                            and lk["dst_kind"] == "entity"
                        ):
                            store.upsert_link(
                                "file",
                                f["id"],
                                "entity",
                                lk["dst_id"],
                                LINK_BELONGS,
                                source=SOURCE_SCAN,
                                confidence=CONF_PENDING,
                                note="扫描：继承备份源设备",
                            )
                            stats["links_created"] += 1
                            break

            # Fingerprint copies
            if fp:
                twins = store.find_files_by_fingerprint(fp, exclude_id=f["id"])
                for twin in twins:
                    store.upsert_link(
                        "file",
                        f["id"],
                        "file",
                        twin["id"],
                        LINK_COPY,
                        source=SOURCE_SCAN,
                        confidence=CONF_PENDING,
                        note="扫描：指纹相同",
                    )
                    stats["copies"] += 1
                    stats["links_created"] += 1
                    # Inherit entity from twin if this file has none
                    has_entity = False
                    for lk in store.list_links():
                        if (
                            lk["src_kind"] == "file"
                            and lk["src_id"] == f["id"]
                            and lk["relation"] == LINK_BELONGS
                        ):
                            has_entity = True
                            break
                    if not has_entity:
                        for lk in store.list_links():
                            if (
                                lk["src_kind"] == "file"
                                and lk["src_id"] == twin["id"]
                                and lk["relation"] == LINK_BELONGS
                                and lk["dst_kind"] == "entity"
                            ):
                                store.upsert_link(
                                    "file",
                                    f["id"],
                                    "entity",
                                    lk["dst_id"],
                                    LINK_BELONGS,
                                    source=SOURCE_SCAN,
                                    confidence=CONF_PENDING,
                                    note="扫描：副本继承设备",
                                )
                                stats["links_created"] += 1
                                break

            bn = (f.get("display_name") or "").lower()
            by_basename.setdefault(bn, []).append(f)
        except Exception:
            stats["errors"] += 1

    if progress_cb:
        try:
            progress_cb(total, total, "")
        except Exception:
            pass
    return stats


class ScanWorker(QObject):
    finished = Signal(object, object)  # stats, error
    progress = Signal(int, int, str)

    def __init__(self, store: FileGraphStore, roots: Sequence[str]):
        super().__init__()
        self._store = store
        self._roots = list(roots)

    @Slot()
    def run(self) -> None:
        try:
            stats = scan_workspace(
                self._store,
                self._roots,
                progress_cb=lambda c, t, p: self.progress.emit(c, t, p),
            )
            self.finished.emit(stats, None)
        except Exception as e:
            self.finished.emit(None, str(e))


class ScanController(QObject):
    """Owns QThread lifecycle for workspace scans."""

    progress = Signal(int, int, str)
    finished = Signal(object, object)

    def __init__(self, parent: Optional[QObject] = None):
        super().__init__(parent)
        self._thread: Optional[QThread] = None
        self._worker: Optional[ScanWorker] = None

    @property
    def busy(self) -> bool:
        return bool(self._thread and self._thread.isRunning())

    def start(self, store: FileGraphStore, roots: Sequence[str]) -> bool:
        if self.busy:
            return False
        thread = QThread(self)
        worker = ScanWorker(store, roots)
        worker.moveToThread(thread)
        thread.started.connect(worker.run)
        worker.progress.connect(self.progress.emit)
        worker.finished.connect(self._on_finished)
        worker.finished.connect(thread.quit)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(thread.deleteLater)
        self._thread = thread
        self._worker = worker
        thread.start()
        return True

    @Slot(object, object)
    def _on_finished(self, stats, error) -> None:
        self._thread = None
        self._worker = None
        self.finished.emit(stats, error)
