from __future__ import annotations

import base64
import json
import os
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

from PySide6.QtCore import QObject, Slot

HOST_API_VERSION = "1.0.1"
MAX_CHUNK_BYTES = 512 * 1024
MAX_SCAN_FILES = 20000


class UavrcHostBridge(QObject):
    """QWebChannel object registered as ``uavrcHost`` for embedded HTTPS tools."""

    def __init__(
        self,
        workspace_root: str | Callable[[], str],
        context_fn: Callable[[], Dict[str, Any]],
        auth_user_id_fn: Callable[[], str],
        user_config_dir: str,
        parent: QObject | None = None,
    ) -> None:
        super().__init__(parent)
        # Prefer a callable so packaged builds follow Settings path changes at runtime.
        if callable(workspace_root):
            self._workspace_root_fn: Callable[[], str] = workspace_root
        else:
            fixed = os.path.abspath(str(workspace_root or ""))
            self._workspace_root_fn = lambda: fixed
        self._context_fn = context_fn
        self._auth_user_id_fn = auth_user_id_fn
        self._user_config_dir = user_config_dir
        os.makedirs(self._user_config_dir, exist_ok=True)
        self._bindings_file = os.path.join(self._user_config_dir, "web_login_bindings.json")

    def _workspace_root(self) -> str:
        try:
            root = os.path.abspath(str(self._workspace_root_fn() or "").strip())
        except Exception:
            root = ""
        if not root:
            raise ValueError("workspace_root_unavailable")
        os.makedirs(root, exist_ok=True)
        return root

    def _load_bindings(self) -> Dict[str, Any]:
        if not os.path.isfile(self._bindings_file):
            return {"bindings": {}, "recent_dirs": {}}
        try:
            with open(self._bindings_file, encoding="utf-8") as f:
                obj = json.load(f)
            if not isinstance(obj, dict):
                return {"bindings": {}, "recent_dirs": {}}
            b = obj.get("bindings")
            if not isinstance(b, dict):
                obj["bindings"] = {}
            rd = obj.get("recent_dirs")
            if not isinstance(rd, dict):
                obj["recent_dirs"] = {}
            return obj
        except Exception:
            return {"bindings": {}, "recent_dirs": {}}

    def _save_bindings(self, obj: Dict[str, Any]) -> None:
        tmp = self._bindings_file + ".tmp"
        with open(tmp, "w", encoding="utf-8") as f:
            json.dump(obj, f, ensure_ascii=False, indent=2)
        os.replace(tmp, self._bindings_file)

    def _current_user_id(self) -> str:
        uid = (self._auth_user_id_fn() or "").strip()
        return uid

    def _binding_key(self, app_id: str, uid: str) -> str:
        return f"{app_id}::{uid}"

    def _recent_dir_key(self, app_id: str, uid: str) -> str:
        return f"{app_id}::{uid}"

    def _safe_resolve(self, rel_path: str) -> str:
        rel = (rel_path or "").replace("\\", "/").strip().lstrip("/")
        if not rel or ".." in rel.split("/"):
            raise ValueError("invalid_relative_path")
        ws = self._workspace_root()
        root = os.path.realpath(ws)
        full = os.path.realpath(os.path.join(ws, *rel.split("/")))
        if full != root and not full.startswith(root + os.sep):
            raise ValueError("path_outside_workspace")
        return full

    @Slot(result=str)
    def hostApiVersion(self) -> str:  # noqa: N802
        return HOST_API_VERSION

    @Slot(result=str)
    def getWorkspaceRoot(self) -> str:  # noqa: N802
        return self._workspace_root().replace("\\", "/")

    @Slot(result=str)
    def getHostContext(self) -> str:  # noqa: N802
        try:
            ctx = dict(self._context_fn() or {})
            # Always expose the live Settings-derived workspace (not a startup snapshot).
            ctx["workspace_root"] = self._workspace_root()
            return json.dumps({"ok": True, "data": ctx}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=str)
    def listFiles(self, subdir: str) -> str:  # noqa: N802
        try:
            sub = (subdir or "").replace("\\", "/").strip().strip("/")
            ws = self._workspace_root()
            base = self._safe_resolve(sub) if sub else ws
            if not os.path.isdir(base):
                return json.dumps({"ok": False, "error": "not_a_directory"}, ensure_ascii=False)
            names: List[str] = []
            for name in sorted(os.listdir(base)):
                p = os.path.join(base, name)
                if os.path.isfile(p):
                    rel = os.path.relpath(p, ws).replace("\\", "/")
                    names.append(rel)
            return json.dumps({"ok": True, "files": names}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=str)
    def listBinFilesRecursive(self, subdir: str) -> str:  # noqa: N802
        try:
            sub = (subdir or "").replace("\\", "/").strip().strip("/")
            ws = self._workspace_root()
            base = self._safe_resolve(sub) if sub else ws
            if not os.path.isdir(base):
                return json.dumps({"ok": False, "error": "not_a_directory"}, ensure_ascii=False)
            out: List[str] = []
            for root, _dirs, files in os.walk(base):
                for fn in files:
                    if not fn.lower().endswith(".bin"):
                        continue
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, ws).replace("\\", "/")
                    out.append(rel)
            out.sort()
            return json.dumps({"ok": True, "files": out}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=str)
    def listDirectories(self, subdir: str) -> str:  # noqa: N802
        """List child directories under workspace / subdir (non-recursive)."""
        try:
            sub = (subdir or "").replace("\\", "/").strip().strip("/")
            ws = self._workspace_root()
            base = self._safe_resolve(sub) if sub else ws
            if not os.path.isdir(base):
                return json.dumps({"ok": False, "error": "not_a_directory"}, ensure_ascii=False)
            dirs: List[str] = []
            for name in sorted(os.listdir(base)):
                p = os.path.join(base, name)
                if os.path.isdir(p):
                    rel = os.path.relpath(p, ws).replace("\\", "/")
                    dirs.append(rel)
            return json.dumps({"ok": True, "dirs": dirs}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, str, int, result=str)
    def listBinFiles(
        self,
        subdir: str,
        contains_kw: str,
        max_files: int,
    ) -> str:  # noqa: N802
        """
        Recursive .bin index under workspace / subdir with optional keyword filter.
        contains_kw: filename/path contains (case-insensitive), empty for no filter.
        max_files: hard upper bound to avoid huge scans; clamp to [1, MAX_SCAN_FILES].
        """
        try:
            sub = (subdir or "").replace("\\", "/").strip().strip("/")
            ws = self._workspace_root()
            base = self._safe_resolve(sub) if sub else ws
            if not os.path.isdir(base):
                return json.dumps({"ok": False, "error": "not_a_directory"}, ensure_ascii=False)

            kw = (contains_kw or "").strip().lower()
            limit = int(max_files) if int(max_files) > 0 else 1000
            if limit > MAX_SCAN_FILES:
                limit = MAX_SCAN_FILES

            out: List[str] = []
            truncated = False
            for root, _dirs, files in os.walk(base):
                for fn in files:
                    if not fn.lower().endswith(".bin"):
                        continue
                    full = os.path.join(root, fn)
                    rel = os.path.relpath(full, ws).replace("\\", "/")
                    if kw and kw not in rel.lower():
                        continue
                    out.append(rel)
                    if len(out) >= limit:
                        truncated = True
                        break
                if truncated:
                    break
            out.sort()
            return json.dumps({"ok": True, "files": out, "truncated": truncated}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, int, int, result=str)
    def readFileChunk(self, rel_path: str, offset: int, length: int) -> str:  # noqa: N802
        try:
            if length <= 0 or length > MAX_CHUNK_BYTES:
                return json.dumps(
                    {"ok": False, "error": f"length_out_of_range_1_{MAX_CHUNK_BYTES}"},
                    ensure_ascii=False,
                )
            if offset < 0:
                return json.dumps({"ok": False, "error": "negative_offset"}, ensure_ascii=False)
            full = self._safe_resolve(rel_path)
            if not os.path.isfile(full):
                return json.dumps({"ok": False, "error": "not_a_file"}, ensure_ascii=False)
            size = os.path.getsize(full)
            with open(full, "rb") as f:
                f.seek(offset)
                data = f.read(length)
            b64 = base64.b64encode(data).decode("ascii")
            return json.dumps(
                {
                    "ok": True,
                    "path": rel_path.replace("\\", "/"),
                    "offset": offset,
                    "length": len(data),
                    "file_size": size,
                    "b64": b64,
                },
                ensure_ascii=False,
            )
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(result=str)
    def ping(self) -> str:  # noqa: N802
        return json.dumps({"ok": True, "pong": True}, ensure_ascii=False)

    @Slot(str, str, result=str)
    def saveLinkedLogin(self, app_id: str, payload_json: str) -> str:  # noqa: N802
        """
        Save latest app login payload for current authorized user.
        payload_json should be a JSON object string (e.g. phone, card_code, refresh_token...).
        Overwrites previous payload and marks binding active.
        """
        try:
            aid = (app_id or "").strip()
            if not aid:
                return json.dumps({"ok": False, "error": "empty_app_id"}, ensure_ascii=False)
            uid = self._current_user_id()
            if not uid:
                return json.dumps({"ok": False, "error": "host_user_not_authorized"}, ensure_ascii=False)
            payload = json.loads(payload_json or "{}")
            if not isinstance(payload, dict):
                return json.dumps({"ok": False, "error": "payload_not_object"}, ensure_ascii=False)

            obj = self._load_bindings()
            bindings = obj.setdefault("bindings", {})
            key = self._binding_key(aid, uid)
            prev = bindings.get(key) if isinstance(bindings.get(key), dict) else {}
            # 合并保留旧字段，新登录字段覆盖，始终以最新为准
            merged = {}
            old_payload = prev.get("payload") if isinstance(prev.get("payload"), dict) else {}
            if isinstance(old_payload, dict):
                merged.update(old_payload)
            merged.update(payload)
            now = datetime.now(timezone.utc).isoformat()
            bindings[key] = {
                "app_id": aid,
                "user_id": uid,
                "payload": merged,
                "active": True,
                "updated_at": now,
            }
            self._save_bindings(obj)
            return json.dumps({"ok": True, "active": True}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=str)
    def getLinkedLogin(self, app_id: str) -> str:  # noqa: N802
        try:
            aid = (app_id or "").strip()
            if not aid:
                return json.dumps({"ok": False, "error": "empty_app_id"}, ensure_ascii=False)
            uid = self._current_user_id()
            if not uid:
                return json.dumps({"ok": False, "error": "host_user_not_authorized"}, ensure_ascii=False)
            obj = self._load_bindings()
            bindings = obj.get("bindings", {})
            if not isinstance(bindings, dict):
                return json.dumps({"ok": True, "found": False, "active": False}, ensure_ascii=False)
            key = self._binding_key(aid, uid)
            rec = bindings.get(key)
            if not isinstance(rec, dict):
                return json.dumps({"ok": True, "found": False, "active": False}, ensure_ascii=False)
            payload = rec.get("payload")
            if not isinstance(payload, dict) or not payload:
                return json.dumps({"ok": True, "found": False, "active": False}, ensure_ascii=False)
            # 退出登录后 active=false，但仍返回最新凭证供重新连接
            active = bool(rec.get("active", True))
            return json.dumps(
                {
                    "ok": True,
                    "found": True,
                    "active": active,
                    "payload": payload,
                    "updated_at": str(rec.get("updated_at") or ""),
                },
                ensure_ascii=False,
            )
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=str)
    def clearLinkedLogin(self, app_id: str) -> str:  # noqa: N802
        """Soft logout: keep latest credentials for reconnect; only mark inactive."""
        try:
            aid = (app_id or "").strip()
            if not aid:
                return json.dumps({"ok": False, "error": "empty_app_id"}, ensure_ascii=False)
            uid = self._current_user_id()
            if not uid:
                return json.dumps({"ok": False, "error": "host_user_not_authorized"}, ensure_ascii=False)
            obj = self._load_bindings()
            bindings = obj.get("bindings", {})
            if not isinstance(bindings, dict):
                return json.dumps({"ok": True, "cleared": False, "retained": False, "deleted": False}, ensure_ascii=False)
            key = self._binding_key(aid, uid)
            rec = bindings.get(key)
            if not isinstance(rec, dict):
                return json.dumps({"ok": True, "cleared": False, "retained": False, "deleted": False}, ensure_ascii=False)
            payload = rec.get("payload") if isinstance(rec.get("payload"), dict) else {}
            rec["active"] = False
            rec["updated_at"] = datetime.now(timezone.utc).isoformat()
            if isinstance(payload, dict):
                rec["payload"] = payload
            bindings[key] = rec
            obj["bindings"] = bindings
            self._save_bindings(obj)
            return json.dumps(
                {
                    "ok": True,
                    "cleared": True,
                    "retained": bool(payload),
                    "deleted": False,
                    "active": False,
                },
                ensure_ascii=False,
            )
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=str)
    def forgetLinkedLogin(self, app_id: str) -> str:  # noqa: N802
        """Hard delete saved credentials (explicit forget)."""
        try:
            aid = (app_id or "").strip()
            if not aid:
                return json.dumps({"ok": False, "error": "empty_app_id"}, ensure_ascii=False)
            uid = self._current_user_id()
            if not uid:
                return json.dumps({"ok": False, "error": "host_user_not_authorized"}, ensure_ascii=False)
            obj = self._load_bindings()
            bindings = obj.get("bindings", {})
            if not isinstance(bindings, dict):
                return json.dumps({"ok": True, "deleted": False}, ensure_ascii=False)
            key = self._binding_key(aid, uid)
            existed = key in bindings
            if existed:
                del bindings[key]
                obj["bindings"] = bindings
                self._save_bindings(obj)
            return json.dumps({"ok": True, "deleted": existed}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, str, result=str)
    def saveRecentDir(self, app_id: str, rel_dir: str) -> str:  # noqa: N802
        """Persist last selected subdir for app + current authorized host user."""
        try:
            aid = (app_id or "").strip()
            if not aid:
                return json.dumps({"ok": False, "error": "empty_app_id"}, ensure_ascii=False)
            uid = self._current_user_id()
            if not uid:
                return json.dumps({"ok": False, "error": "host_user_not_authorized"}, ensure_ascii=False)
            sub = (rel_dir or "").replace("\\", "/").strip().strip("/")
            # empty means workspace root
            if sub:
                full = self._safe_resolve(sub)
                if not os.path.isdir(full):
                    return json.dumps({"ok": False, "error": "not_a_directory"}, ensure_ascii=False)

            obj = self._load_bindings()
            recent = obj.setdefault("recent_dirs", {})
            key = self._recent_dir_key(aid, uid)
            recent[key] = sub
            obj["recent_dirs"] = recent
            self._save_bindings(obj)
            return json.dumps({"ok": True}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)

    @Slot(str, result=str)
    def getRecentDir(self, app_id: str) -> str:  # noqa: N802
        try:
            aid = (app_id or "").strip()
            if not aid:
                return json.dumps({"ok": False, "error": "empty_app_id"}, ensure_ascii=False)
            uid = self._current_user_id()
            if not uid:
                return json.dumps({"ok": False, "error": "host_user_not_authorized"}, ensure_ascii=False)
            obj = self._load_bindings()
            recent = obj.get("recent_dirs", {})
            if not isinstance(recent, dict):
                return json.dumps({"ok": True, "found": False}, ensure_ascii=False)
            key = self._recent_dir_key(aid, uid)
            sub = recent.get(key)
            if not isinstance(sub, str):
                return json.dumps({"ok": True, "found": False}, ensure_ascii=False)
            sub = sub.strip().strip("/")
            if sub:
                full = self._safe_resolve(sub)
                if not os.path.isdir(full):
                    return json.dumps({"ok": True, "found": False}, ensure_ascii=False)
            return json.dumps({"ok": True, "found": True, "dir": sub}, ensure_ascii=False)
        except Exception as e:
            return json.dumps({"ok": False, "error": str(e)}, ensure_ascii=False)
