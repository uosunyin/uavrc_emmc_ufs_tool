"""SQLite store for device-centric file graph (entities / files / links)."""

from __future__ import annotations

import hashlib
import json
import os
import re
import sqlite3
import threading
import time
import uuid
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional, Sequence, Tuple

ENTITY_TYPES = (
    "drone",
    "phone_board",
    "robot_board",
    "pc",
    "storage",
    "other",
)

LINK_BELONGS = "belongs_to"
LINK_COPY = "copy_of"
LINK_BACKUP = "backup_of"
LINK_EXTRACTED = "extracted_from"
LINK_MODIFIED = "modified_from"
_FILE_FILE_RELATIONS = frozenset({LINK_COPY, LINK_BACKUP, LINK_EXTRACTED, LINK_MODIFIED})

SOURCE_AUTO = "auto"
SOURCE_MANUAL = "manual"
SOURCE_SCAN = "scan"

CONF_CONFIRMED = "confirmed"
CONF_PENDING = "pending"

_FP_CHUNK = 1024 * 1024
_BACKUP_NAME_RE = re.compile(
    r"^(?P<base>.+?)_(?P<ts>\d{8}_\d{6})\.(?P<ext>bin|img|raw)$",
    re.IGNORECASE,
)
_MIPI_DIR_RE = re.compile(r"^(?P<serial>[A-Za-z0-9]{4,})(?P<ts>\d{14})$")


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


def _new_id(prefix: str = "") -> str:
    return f"{prefix}{uuid.uuid4().hex[:16]}" if prefix else uuid.uuid4().hex


def quick_fingerprint(path: str, chunk: int = _FP_CHUNK) -> str:
    """Fast fingerprint: size + sha256(head 1MB + tail 1MB). Safe for multi-GB images."""
    try:
        st = os.stat(path)
    except OSError:
        return ""
    size = int(st.st_size)
    h = hashlib.sha256()
    h.update(f"size:{size}\n".encode("utf-8"))
    try:
        with open(path, "rb") as f:
            head = f.read(chunk)
            h.update(head)
            if size > chunk:
                f.seek(max(0, size - chunk))
                h.update(f.read(chunk))
    except OSError:
        return f"size:{size}:unreadable"
    return h.hexdigest()


def normalize_match_keys(keys: Dict[str, Any] | None) -> Dict[str, str]:
    out: Dict[str, str] = {}
    if not keys:
        return out
    for k, v in keys.items():
        kk = str(k or "").strip()
        vv = str(v or "").strip()
        if kk and vv:
            out[kk] = vv
    return out


class FileGraphStore:
    """Thread-safe SQLite backend for the file graph."""

    def __init__(self, db_path: str, workspace_root_fn) -> None:
        self._db_path = os.path.abspath(db_path)
        self._workspace_root_fn = workspace_root_fn
        os.makedirs(os.path.dirname(self._db_path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        self._conn.execute("PRAGMA foreign_keys = ON")
        self._init_schema()

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def workspace_root(self) -> str:
        try:
            root = os.path.abspath(str(self._workspace_root_fn() or "").strip())
        except Exception:
            root = ""
        if root:
            os.makedirs(root, exist_ok=True)
        return root

    def _init_schema(self) -> None:
        with self._lock:
            self._conn.executescript(
                """
                CREATE TABLE IF NOT EXISTS entities (
                    id TEXT PRIMARY KEY,
                    type TEXT NOT NULL DEFAULT 'other',
                    name TEXT NOT NULL,
                    note TEXT NOT NULL DEFAULT '',
                    match_keys_json TEXT NOT NULL DEFAULT '{}',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE TABLE IF NOT EXISTS files (
                    id TEXT PRIMARY KEY,
                    path TEXT NOT NULL UNIQUE,
                    display_name TEXT NOT NULL DEFAULT '',
                    size INTEGER NOT NULL DEFAULT 0,
                    mtime REAL NOT NULL DEFAULT 0,
                    fingerprint TEXT NOT NULL DEFAULT '',
                    note TEXT NOT NULL DEFAULT '',
                    missing INTEGER NOT NULL DEFAULT 0,
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL
                );
                CREATE INDEX IF NOT EXISTS idx_files_fp ON files(fingerprint);
                CREATE TABLE IF NOT EXISTS links (
                    id TEXT PRIMARY KEY,
                    src_kind TEXT NOT NULL,
                    src_id TEXT NOT NULL,
                    dst_kind TEXT NOT NULL,
                    dst_id TEXT NOT NULL,
                    relation TEXT NOT NULL,
                    source TEXT NOT NULL DEFAULT 'auto',
                    confidence TEXT NOT NULL DEFAULT 'confirmed',
                    note TEXT NOT NULL DEFAULT '',
                    created_at TEXT NOT NULL,
                    updated_at TEXT NOT NULL,
                    UNIQUE(src_kind, src_id, dst_kind, dst_id, relation)
                );
                CREATE INDEX IF NOT EXISTS idx_links_src ON links(src_kind, src_id);
                CREATE INDEX IF NOT EXISTS idx_links_dst ON links(dst_kind, dst_id);
                """
            )
            self._conn.commit()

    def _exec(self, sql: str, params: Sequence[Any] = ()) -> sqlite3.Cursor:
        return self._conn.execute(sql, params)

    def _fetchone(self, sql: str, params: Sequence[Any] = ()) -> Optional[sqlite3.Row]:
        cur = self._exec(sql, params)
        return cur.fetchone()

    def _fetchall(self, sql: str, params: Sequence[Any] = ()) -> List[sqlite3.Row]:
        cur = self._exec(sql, params)
        return list(cur.fetchall())

    # --- path helpers ---

    def to_store_path(self, path: str) -> str:
        """Prefer workspace-relative forward-slash path; else absolute normalized."""
        abs_path = os.path.abspath(os.path.normpath(path))
        root = self.workspace_root()
        if root:
            try:
                rel = os.path.relpath(abs_path, root)
                if not rel.startswith("..") and not os.path.isabs(rel):
                    return rel.replace("\\", "/")
            except ValueError:
                pass
        return abs_path.replace("\\", "/")

    def resolve_path(self, store_path: str) -> str:
        p = (store_path or "").replace("\\", "/").strip()
        if not p:
            return ""
        if os.path.isabs(p) or (len(p) >= 2 and p[1] == ":"):
            return os.path.abspath(p.replace("/", os.sep))
        root = self.workspace_root()
        return os.path.abspath(os.path.join(root, *p.split("/")))

    # --- entities ---

    def create_entity(
        self,
        name: str,
        entity_type: str = "other",
        note: str = "",
        match_keys: Dict[str, Any] | None = None,
    ) -> Dict[str, Any]:
        et = entity_type if entity_type in ENTITY_TYPES else "other"
        nm = (name or "").strip() or "未命名设备"
        keys = normalize_match_keys(match_keys)
        now = _now_iso()
        eid = _new_id("e_")
        with self._lock:
            self._exec(
                "INSERT INTO entities(id, type, name, note, match_keys_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
                (eid, et, nm, note or "", json.dumps(keys, ensure_ascii=False), now, now),
            )
            self._conn.commit()
        return self.get_entity(eid) or {"id": eid, "name": nm, "type": et}

    def get_entity(self, entity_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone("SELECT * FROM entities WHERE id=?", (entity_id,))
        return self._entity_row(row) if row else None

    def list_entities(self, query: str = "") -> List[Dict[str, Any]]:
        q = (query or "").strip().lower()
        with self._lock:
            rows = self._fetchall("SELECT * FROM entities ORDER BY updated_at DESC")
        out = [self._entity_row(r) for r in rows]
        if not q:
            return out
        return [
            e
            for e in out
            if q in (e.get("name") or "").lower()
            or q in (e.get("note") or "").lower()
            or q in json.dumps(e.get("match_keys") or {}, ensure_ascii=False).lower()
            or q in (e.get("type") or "").lower()
        ]

    def update_entity(
        self,
        entity_id: str,
        *,
        name: Optional[str] = None,
        entity_type: Optional[str] = None,
        note: Optional[str] = None,
        match_keys: Optional[Dict[str, Any]] = None,
        merge_keys: bool = True,
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone("SELECT * FROM entities WHERE id=?", (entity_id,))
            if not row:
                return None
            nm = (name if name is not None else row["name"]) or "未命名设备"
            et = entity_type if entity_type is not None else row["type"]
            if et not in ENTITY_TYPES:
                et = row["type"]
            nt = note if note is not None else row["note"]
            keys = json.loads(row["match_keys_json"] or "{}")
            if not isinstance(keys, dict):
                keys = {}
            if match_keys is not None:
                nk = normalize_match_keys(match_keys)
                keys = {**keys, **nk} if merge_keys else nk
            now = _now_iso()
            self._exec(
                "UPDATE entities SET name=?, type=?, note=?, match_keys_json=?, updated_at=? WHERE id=?",
                (nm, et, nt or "", json.dumps(keys, ensure_ascii=False), now, entity_id),
            )
            self._conn.commit()
        return self.get_entity(entity_id)

    def delete_entity(self, entity_id: str, *, unlink_files: bool = True) -> bool:
        with self._lock:
            if unlink_files:
                self._exec(
                    "DELETE FROM links WHERE (src_kind='entity' AND src_id=?) OR (dst_kind='entity' AND dst_id=?)",
                    (entity_id, entity_id),
                )
            self._exec("DELETE FROM entities WHERE id=?", (entity_id,))
            self._conn.commit()
            return True

    def find_entity_by_keys(self, match_keys: Dict[str, Any] | None) -> Optional[Dict[str, Any]]:
        keys = normalize_match_keys(match_keys)
        if not keys:
            return None
        with self._lock:
            rows = self._fetchall("SELECT * FROM entities")
        # Priority: disk_serial > pnp_device_id > mipi_serial > android_model
        priority = ("disk_serial", "pnp_device_id", "mipi_serial", "android_model", "android_device")
        for pk in priority:
            val = keys.get(pk)
            if not val:
                continue
            for row in rows:
                ek = json.loads(row["match_keys_json"] or "{}")
                if isinstance(ek, dict) and str(ek.get(pk) or "").strip() == val:
                    return self._entity_row(row)
        # Any overlapping key
        for row in rows:
            ek = json.loads(row["match_keys_json"] or "{}")
            if not isinstance(ek, dict):
                continue
            for k, v in keys.items():
                if str(ek.get(k) or "").strip() == v:
                    return self._entity_row(row)
        return None

    def ensure_entity_from_device_ctx(self, device_ctx: Dict[str, Any] | None) -> Optional[Dict[str, Any]]:
        """Find or create entity from disk/android context gathered at I/O time."""
        ctx = dict(device_ctx or {})
        keys = normalize_match_keys(ctx.get("match_keys") if isinstance(ctx.get("match_keys"), dict) else None)
        # Flatten common fields
        for k in ("disk_serial", "pnp_device_id", "mipi_serial", "android_model", "android_device", "disk_model"):
            if ctx.get(k):
                keys.setdefault(k, str(ctx[k]).strip())
        found = self.find_entity_by_keys(keys)
        if found:
            # Merge newly seen keys
            self.update_entity(found["id"], match_keys=keys, merge_keys=True)
            return self.get_entity(found["id"])
        name = (
            str(ctx.get("name") or "").strip()
            or str(keys.get("android_model") or "").strip()
            or str(keys.get("mipi_serial") or "").strip()
            or str(keys.get("disk_model") or "").strip()
            or str(keys.get("disk_serial") or "").strip()
            or "未命名设备"
        )
        et = str(ctx.get("type") or "storage")
        if et not in ENTITY_TYPES:
            et = "storage"
        note = str(ctx.get("note") or "")
        return self.create_entity(name, entity_type=et, note=note, match_keys=keys)

    def merge_entities(self, keep_id: str, drop_id: str) -> Optional[Dict[str, Any]]:
        if keep_id == drop_id:
            return self.get_entity(keep_id)
        with self._lock:
            keep = self._fetchone("SELECT * FROM entities WHERE id=?", (keep_id,))
            drop = self._fetchone("SELECT * FROM entities WHERE id=?", (drop_id,))
            if not keep or not drop:
                return None
            k1 = json.loads(keep["match_keys_json"] or "{}")
            k2 = json.loads(drop["match_keys_json"] or "{}")
            if not isinstance(k1, dict):
                k1 = {}
            if isinstance(k2, dict):
                k1.update({str(a): str(b) for a, b in k2.items() if a and b})
            now = _now_iso()
            self._exec(
                "UPDATE entities SET match_keys_json=?, updated_at=? WHERE id=?",
                (json.dumps(k1, ensure_ascii=False), now, keep_id),
            )
            # Repoint links
            self._exec(
                "UPDATE OR IGNORE links SET src_id=? WHERE src_kind='entity' AND src_id=?",
                (keep_id, drop_id),
            )
            self._exec(
                "UPDATE OR IGNORE links SET dst_id=? WHERE dst_kind='entity' AND dst_id=?",
                (keep_id, drop_id),
            )
            self._exec(
                "DELETE FROM links WHERE (src_kind='entity' AND src_id=?) OR (dst_kind='entity' AND dst_id=?)",
                (drop_id, drop_id),
            )
            self._exec("DELETE FROM entities WHERE id=?", (drop_id,))
            self._conn.commit()
        return self.get_entity(keep_id)

    def _entity_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        keys = {}
        try:
            keys = json.loads(row["match_keys_json"] or "{}")
        except Exception:
            keys = {}
        if not isinstance(keys, dict):
            keys = {}
        with self._lock:
            cnt = self._fetchone(
                "SELECT COUNT(*) AS c FROM links WHERE relation=? AND dst_kind='entity' AND dst_id=?",
                (LINK_BELONGS, row["id"]),
            )
        return {
            "id": row["id"],
            "kind": "entity",
            "type": row["type"],
            "name": row["name"],
            "note": row["note"] or "",
            "match_keys": keys,
            "file_count": int(cnt["c"] if cnt else 0),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # --- files ---

    def upsert_file(
        self,
        path: str,
        *,
        fingerprint: Optional[str] = None,
        note: Optional[str] = None,
        display_name: Optional[str] = None,
        compute_fp: bool = True,
    ) -> Dict[str, Any]:
        abs_path = os.path.abspath(path)
        store_path = self.to_store_path(abs_path)
        size = 0
        mtime = 0.0
        missing = 0
        if os.path.isfile(abs_path):
            st = os.stat(abs_path)
            size = int(st.st_size)
            mtime = float(st.st_mtime)
        else:
            missing = 1
        fp = fingerprint
        if fp is None and compute_fp and not missing:
            fp = quick_fingerprint(abs_path)
        fp = fp or ""
        dname = display_name or os.path.basename(abs_path)
        now = _now_iso()
        with self._lock:
            existing = self._fetchone("SELECT * FROM files WHERE path=?", (store_path,))
            if existing:
                self._exec(
                    """UPDATE files SET display_name=?, size=?, mtime=?, fingerprint=CASE WHEN ?!='' THEN ? ELSE fingerprint END,
                       note=CASE WHEN ? IS NOT NULL THEN ? ELSE note END, missing=?, updated_at=? WHERE id=?""",
                    (
                        dname,
                        size,
                        mtime,
                        fp,
                        fp,
                        note,
                        note or "",
                        missing,
                        now,
                        existing["id"],
                    ),
                )
                fid = existing["id"]
            else:
                fid = _new_id("f_")
                self._exec(
                    """INSERT INTO files(id, path, display_name, size, mtime, fingerprint, note, missing, created_at, updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?)""",
                    (fid, store_path, dname, size, mtime, fp, note or "", missing, now, now),
                )
            self._conn.commit()
        return self.get_file(fid) or {"id": fid, "path": store_path}

    def get_file(self, file_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone("SELECT * FROM files WHERE id=?", (file_id,))
        return self._file_row(row) if row else None

    def get_file_by_path(self, path: str) -> Optional[Dict[str, Any]]:
        store_path = self.to_store_path(path)
        with self._lock:
            row = self._fetchone("SELECT * FROM files WHERE path=?", (store_path,))
            if row:
                return self._file_row(row)
            # Also try absolute form
            abs_p = os.path.abspath(path).replace("\\", "/")
            row = self._fetchone("SELECT * FROM files WHERE path=?", (abs_p,))
        return self._file_row(row) if row else None

    def list_files(self, *, missing_only: bool = False) -> List[Dict[str, Any]]:
        with self._lock:
            if missing_only:
                rows = self._fetchall("SELECT * FROM files WHERE missing=1 ORDER BY updated_at DESC")
            else:
                rows = self._fetchall("SELECT * FROM files ORDER BY updated_at DESC")
        return [self._file_row(r) for r in rows]

    def update_file(
        self,
        file_id: str,
        *,
        note: Optional[str] = None,
        display_name: Optional[str] = None,
    ) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone("SELECT * FROM files WHERE id=?", (file_id,))
            if not row:
                return None
            dn = display_name if display_name is not None else row["display_name"]
            nt = note if note is not None else row["note"]
            now = _now_iso()
            self._exec(
                "UPDATE files SET display_name=?, note=?, updated_at=? WHERE id=?",
                (dn or "", nt or "", now, file_id),
            )
            self._conn.commit()
        return self.get_file(file_id)

    def delete_file(self, file_id: str, *, remove_links: bool = True) -> bool:
        with self._lock:
            if remove_links:
                self._exec(
                    "DELETE FROM links WHERE (src_kind='file' AND src_id=?) OR (dst_kind='file' AND dst_id=?)",
                    (file_id, file_id),
                )
            self._exec("DELETE FROM files WHERE id=?", (file_id,))
            self._conn.commit()
            return True

    def mark_missing_if_gone(self, file_id: str) -> Optional[Dict[str, Any]]:
        f = self.get_file(file_id)
        if not f:
            return None
        abs_p = self.resolve_path(f["path"])
        missing = 0 if os.path.isfile(abs_p) else 1
        with self._lock:
            self._exec(
                "UPDATE files SET missing=?, updated_at=? WHERE id=?",
                (missing, _now_iso(), file_id),
            )
            self._conn.commit()
        return self.get_file(file_id)

    def find_files_by_fingerprint(self, fingerprint: str, *, exclude_id: str = "") -> List[Dict[str, Any]]:
        if not fingerprint:
            return []
        with self._lock:
            rows = self._fetchall(
                "SELECT * FROM files WHERE fingerprint=? AND id!=?",
                (fingerprint, exclude_id or ""),
            )
        return [self._file_row(r) for r in rows]

    def _file_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        abs_path = self.resolve_path(row["path"])
        return {
            "id": row["id"],
            "kind": "file",
            "path": row["path"],
            "abs_path": abs_path,
            "display_name": row["display_name"] or os.path.basename(row["path"]),
            "size": int(row["size"] or 0),
            "mtime": float(row["mtime"] or 0),
            "fingerprint": row["fingerprint"] or "",
            "note": row["note"] or "",
            "missing": bool(row["missing"]),
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # --- links ---

    def upsert_link(
        self,
        src_kind: str,
        src_id: str,
        dst_kind: str,
        dst_id: str,
        relation: str,
        *,
        source: str = SOURCE_AUTO,
        confidence: str = CONF_CONFIRMED,
        note: str = "",
    ) -> Dict[str, Any]:
        now = _now_iso()
        with self._lock:
            existing = self._fetchone(
                "SELECT * FROM links WHERE src_kind=? AND src_id=? AND dst_kind=? AND dst_id=? AND relation=?",
                (src_kind, src_id, dst_kind, dst_id, relation),
            )
            if existing:
                # Manual / confirmed upgrades pending
                conf = existing["confidence"]
                if confidence == CONF_CONFIRMED or source == SOURCE_MANUAL:
                    conf = CONF_CONFIRMED
                src_val = SOURCE_MANUAL if source == SOURCE_MANUAL else existing["source"]
                self._exec(
                    "UPDATE links SET source=?, confidence=?, note=CASE WHEN ?!='' THEN ? ELSE note END, updated_at=? WHERE id=?",
                    (src_val, conf, note, note, now, existing["id"]),
                )
                lid = existing["id"]
            else:
                lid = _new_id("l_")
                self._exec(
                    """INSERT INTO links(id, src_kind, src_id, dst_kind, dst_id, relation, source, confidence, note, created_at, updated_at)
                       VALUES(?,?,?,?,?,?,?,?,?,?,?)""",
                    (lid, src_kind, src_id, dst_kind, dst_id, relation, source, confidence, note or "", now, now),
                )
            self._conn.commit()
        return self.get_link(lid) or {"id": lid}

    def get_link(self, link_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            row = self._fetchone("SELECT * FROM links WHERE id=?", (link_id,))
        return self._link_row(row) if row else None

    def delete_link(self, link_id: str) -> bool:
        with self._lock:
            self._exec("DELETE FROM links WHERE id=?", (link_id,))
            self._conn.commit()
            return True

    def unlink(
        self,
        src_kind: str,
        src_id: str,
        dst_kind: str,
        dst_id: str,
        relation: Optional[str] = None,
    ) -> int:
        with self._lock:
            if relation:
                cur = self._exec(
                    "DELETE FROM links WHERE src_kind=? AND src_id=? AND dst_kind=? AND dst_id=? AND relation=?",
                    (src_kind, src_id, dst_kind, dst_id, relation),
                )
            else:
                cur = self._exec(
                    "DELETE FROM links WHERE src_kind=? AND src_id=? AND dst_kind=? AND dst_id=?",
                    (src_kind, src_id, dst_kind, dst_id),
                )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def confirm_link(self, link_id: str) -> Optional[Dict[str, Any]]:
        with self._lock:
            self._exec(
                "UPDATE links SET confidence=?, source=?, updated_at=? WHERE id=?",
                (CONF_CONFIRMED, SOURCE_MANUAL, _now_iso(), link_id),
            )
            self._conn.commit()
        return self.get_link(link_id)

    def list_links(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._fetchall("SELECT * FROM links ORDER BY updated_at DESC")
        return [self._link_row(r) for r in rows]

    def _link_row(self, row: sqlite3.Row) -> Dict[str, Any]:
        return {
            "id": row["id"],
            "src_kind": row["src_kind"],
            "src_id": row["src_id"],
            "dst_kind": row["dst_kind"],
            "dst_id": row["dst_id"],
            "relation": row["relation"],
            "source": row["source"],
            "confidence": row["confidence"],
            "note": row["note"] or "",
            "created_at": row["created_at"],
            "updated_at": row["updated_at"],
        }

    # --- high-level record API (hooks) ---

    def record_output(
        self,
        path: str,
        device_ctx: Dict[str, Any] | None = None,
        *,
        relation: str = LINK_BELONGS,
        related_path: Optional[str] = None,
        file_relation: Optional[str] = None,
        note: str = "",
        source: str = SOURCE_AUTO,
        confidence: str = CONF_CONFIRMED,
    ) -> Dict[str, Any]:
        """Register a newly written file and optionally link to entity / related file."""
        f = self.upsert_file(path, note=note or None, compute_fp=True)
        result: Dict[str, Any] = {"file": f, "entity": None, "links": []}
        ent = None
        if device_ctx:
            ent = self.ensure_entity_from_device_ctx(device_ctx)
            result["entity"] = ent
        if ent and relation == LINK_BELONGS:
            link = self.upsert_link(
                "file",
                f["id"],
                "entity",
                ent["id"],
                LINK_BELONGS,
                source=source,
                confidence=confidence,
            )
            result["links"].append(link)
        if related_path and file_relation:
            related = self.get_file_by_path(related_path) or self.upsert_file(related_path, compute_fp=True)
            link2 = self.upsert_link(
                "file",
                f["id"],
                "file",
                related["id"],
                file_relation,
                source=source,
                confidence=confidence,
            )
            result["links"].append(link2)
            # Inherit entity from related if not set
            if not ent:
                with self._lock:
                    bel = self._fetchone(
                        "SELECT * FROM links WHERE src_kind='file' AND src_id=? AND relation=? AND dst_kind='entity'",
                        (related["id"], LINK_BELONGS),
                    )
                if bel:
                    link3 = self.upsert_link(
                        "file",
                        f["id"],
                        "entity",
                        bel["dst_id"],
                        LINK_BELONGS,
                        source=source,
                        confidence=confidence,
                    )
                    result["links"].append(link3)
                    result["entity"] = self.get_entity(bel["dst_id"])
        return result

    def link_file_to_entity(
        self,
        file_id: str,
        entity_id: str,
        *,
        source: str = SOURCE_MANUAL,
        confidence: str = CONF_CONFIRMED,
        note: str = "",
    ) -> Dict[str, Any]:
        return self.upsert_link(
            "file",
            file_id,
            "entity",
            entity_id,
            LINK_BELONGS,
            source=source,
            confidence=confidence,
            note=note,
        )

    def unlinked_files(self) -> List[Dict[str, Any]]:
        with self._lock:
            rows = self._fetchall(
                """
                SELECT f.* FROM files f
                WHERE NOT EXISTS (
                    SELECT 1 FROM links l
                    WHERE l.src_kind='file' AND l.src_id=f.id AND l.relation=? AND l.dst_kind='entity'
                )
                ORDER BY f.updated_at DESC
                """,
                (LINK_BELONGS,),
            )
        return [self._file_row(r) for r in rows]

    @staticmethod
    def _expand_related_file_ids(seed: set, links: List[Dict[str, Any]]) -> set:
        """Include files reachable via copy/backup/extract/modify from seed."""
        found = set(seed)
        changed = True
        while changed:
            changed = False
            for lk in links:
                if lk.get("src_kind") != "file" or lk.get("dst_kind") != "file":
                    continue
                if lk.get("relation") not in _FILE_FILE_RELATIONS:
                    continue
                src, dst = lk.get("src_id"), lk.get("dst_id")
                if src in found and dst not in found:
                    found.add(dst)
                    changed = True
                elif dst in found and src not in found:
                    found.add(src)
                    changed = True
        return found

    def get_graph(self, entity_id: Optional[str] = None, *, include_orphans: bool = False) -> Dict[str, Any]:
        """Return nodes+edges for visualization. If entity_id set, center on that entity."""
        entities = self.list_entities()

        # Initial overview is intentionally entity-only. Loading every file,
        # relation and filesystem missing flag here can freeze/crash WebEngine
        # before the user has selected a device. The explicit orphan toggle is
        # the only overview action that requests all files.
        if not entity_id and not include_orphans:
            return {
                "center_entity_id": None,
                "entities": entities,
                "files": [],
                "links": [],
                "orphan_files": [],
                "all_entities": entities,
                "overview_only": True,
            }

        files = self.list_files()
        links = self.list_links()

        # Refresh missing flags lightly (path existence only, no re-hash)
        for f in files:
            abs_p = f.get("abs_path") or ""
            is_miss = not (abs_p and os.path.isfile(abs_p))
            if bool(f.get("missing")) != is_miss:
                with self._lock:
                    self._exec(
                        "UPDATE files SET missing=?, updated_at=? WHERE id=?",
                        (1 if is_miss else 0, _now_iso(), f["id"]),
                    )
                f["missing"] = is_miss
        with self._lock:
            self._conn.commit()

        file_by_id = {f["id"]: f for f in files}
        ent_by_id = {e["id"]: e for e in entities}

        if entity_id:
            seed = {
                lk["src_id"]
                for lk in links
                if lk["relation"] == LINK_BELONGS
                and lk["dst_kind"] == "entity"
                and lk["dst_id"] == entity_id
                and lk["src_kind"] == "file"
            }
            file_ids = self._expand_related_file_ids(seed, links)
            if include_orphans:
                linked = {
                    lk["src_id"]
                    for lk in links
                    if lk["relation"] == LINK_BELONGS and lk["src_kind"] == "file"
                }
                file_ids.update(f["id"] for f in files if f["id"] not in linked)
            ent_ids = {entity_id}
            for lk in links:
                if (
                    lk["relation"] == LINK_BELONGS
                    and lk["src_kind"] == "file"
                    and lk["src_id"] in file_ids
                    and lk["dst_kind"] == "entity"
                ):
                    ent_ids.add(lk["dst_id"])
        else:
            seed = {
                lk["src_id"]
                for lk in links
                if lk["relation"] == LINK_BELONGS and lk["src_kind"] == "file" and lk["dst_kind"] == "entity"
            }
            file_ids = self._expand_related_file_ids(seed, links)
            # Files that only have file-file links (no belongs_to) still belong on the map.
            for lk in links:
                if lk.get("relation") in _FILE_FILE_RELATIONS and lk.get("src_kind") == "file" and lk.get("dst_kind") == "file":
                    file_ids.add(lk["src_id"])
                    file_ids.add(lk["dst_id"])
            if include_orphans:
                file_ids.update(f["id"] for f in files)
            ent_ids = {e["id"] for e in entities}

        file_nodes = [file_by_id[i] for i in file_ids if i in file_by_id]
        ent_nodes = [ent_by_id[i] for i in ent_ids if i in ent_by_id]

        def _end_visible(kind: str, nid: str) -> bool:
            if kind == "file":
                return nid in file_ids
            if kind == "entity":
                return nid in ent_ids
            return False

        edge_list = [
            lk
            for lk in links
            if _end_visible(lk.get("src_kind") or "", lk.get("src_id") or "")
            and _end_visible(lk.get("dst_kind") or "", lk.get("dst_id") or "")
        ]

        return {
            "center_entity_id": entity_id,
            "entities": ent_nodes,
            "files": file_nodes,
            "links": edge_list,
            "orphan_files": self.unlinked_files() if include_orphans else [],
            "all_entities": entities,
        }

    def suggest_entity_name_from_path(self, path: str) -> Tuple[Optional[str], Dict[str, str]]:
        """Infer MiPi serial from parent dir name like AJTD4R20260808090032."""
        abs_p = os.path.abspath(path)
        parent = os.path.basename(os.path.dirname(abs_p))
        m = _MIPI_DIR_RE.match(parent or "")
        if m:
            serial = m.group("serial")
            return serial, {"mipi_serial": serial}
        return None, {}

    def infer_backup_base(self, filename: str) -> Optional[str]:
        m = _BACKUP_NAME_RE.match(filename or "")
        if not m:
            return None
        return f"{m.group('base')}.{m.group('ext')}"
