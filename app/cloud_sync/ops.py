"""Helpers for cloud vault upload/restore selection and quota formatting."""

from __future__ import annotations

import os
from typing import Any, Callable, Dict, List, Literal, Optional, Sequence

from .client import CloudSyncClient, CloudSyncError

# Default: exclude huge full-disk images under memory_io unless user opts in.
LARGE_DEFAULT_EXCLUDE_BYTES = 512 * 1024 * 1024

ConflictAction = Literal["overwrite", "skip", "save_as"]
# conflict_cb(dest_path, ref) -> overwrite|skip|save_as
ConflictCb = Callable[[str, Dict[str, Any]], ConflictAction]


def format_bytes(n: int) -> str:
    try:
        v = float(int(n))
    except Exception:
        return "0 B"
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while v >= 1024 and i < len(units) - 1:
        v /= 1024.0
        i += 1
    if i == 0:
        return f"{int(v)} {units[i]}"
    return f"{v:.2f} {units[i]}"


def is_default_excluded(rel_path: str, size: int) -> bool:
    norm = (rel_path or "").replace("\\", "/").lower()
    if size <= LARGE_DEFAULT_EXCLUDE_BYTES:
        return False
    return "memory_io/" in norm or norm.startswith("memory_io") or "/memory_io" in norm


def unique_sibling_path(path: str) -> str:
    """Return path, or path with ' (n)' before extension if taken."""
    if not os.path.exists(path):
        return path
    base, ext = os.path.splitext(path)
    n = 1
    while True:
        cand = f"{base} ({n}){ext}"
        if not os.path.exists(cand):
            return cand
        n += 1


def collect_upload_candidates(
    store,
    *,
    entity_id: str = "",
    file_ids: Optional[Sequence[str]] = None,
    include_large: bool = False,
) -> Dict[str, Any]:
    """Return {upload:[], skipped_missing:[], skipped_large:[], total_bytes}."""
    wanted: Optional[set] = set(str(x) for x in file_ids) if file_ids is not None else None
    if entity_id:
        graph = store.get_graph(entity_id)
        files = list(graph.get("files") or [])
    else:
        files = store.list_files()
    upload: List[Dict[str, Any]] = []
    skipped_missing: List[Dict[str, Any]] = []
    skipped_large: List[Dict[str, Any]] = []
    total = 0
    for f in files:
        fid = str(f.get("id") or "")
        if wanted is not None and fid not in wanted:
            continue
        if f.get("missing"):
            skipped_missing.append(f)
            continue
        abs_p = f.get("abs_path") or store.resolve_path(f.get("path") or "")
        if not abs_p or not os.path.isfile(abs_p):
            skipped_missing.append(f)
            continue
        size = int(f.get("size") or 0) or int(os.path.getsize(abs_p))
        rel = str(f.get("path") or "")
        if (not include_large) and is_default_excluded(rel, size):
            skipped_large.append(f)
            continue
        item = dict(f)
        item["abs_path"] = abs_p
        item["size"] = size
        upload.append(item)
        total += size
    return {
        "upload": upload,
        "skipped_missing": skipped_missing,
        "skipped_large": skipped_large,
        "total_bytes": total,
    }


def _emit_progress(
    progress_cb: Optional[Callable[..., None]],
    done: int,
    total: int,
    name: str = "",
    bytes_done: int = 0,
    bytes_total: int = 0,
) -> None:
    if not progress_cb:
        return
    try:
        progress_cb(done, total, name, bytes_done, bytes_total)
    except TypeError:
        progress_cb(done, total, name)


def upload_candidates(
    client: CloudSyncClient,
    store,
    candidates: Sequence[Dict[str, Any]],
    *,
    entity_id: str = "",
    progress_cb: Optional[Callable[..., None]] = None,
) -> Dict[str, Any]:
    """Upload local files; progress_cb(done, total, name, bytes_done=0, bytes_total=0)."""
    items = list(candidates)
    ok = 0
    instant = 0
    errors: List[str] = []
    for i, f in enumerate(items):
        name = str(f.get("display_name") or f.get("path") or "")
        size = int(f.get("size") or 0)
        _emit_progress(progress_cb, i, len(items), name, 0, size)

        def _byte_cb(sent: int, total_b: int, _i=i, _n=name, _t=len(items)) -> None:
            _emit_progress(progress_cb, _i, _t, _n, sent, total_b)

        try:
            res = client.upload_file(
                str(f["abs_path"]),
                entity_id=entity_id or "",
                logical_path=str(f.get("path") or ""),
                display_name=name,
                fingerprint=str(f.get("fingerprint") or ""),
                progress_cb=_byte_cb,
            )
            ok += 1
            if res.get("instant"):
                instant += 1
            _emit_progress(progress_cb, i + 1, len(items), name, size or 1, size or 1)
        except CloudSyncError as e:
            errors.append(f"{name}: {e.code} {e.message}")
            if e.code == "CLOUD_QUOTA_001":
                break
        except Exception as e:
            errors.append(f"{name}: {e}")
    _emit_progress(progress_cb, len(items), len(items), "")
    return {"uploaded": ok, "instant": instant, "errors": errors, "total": len(items)}


def restore_vault_refs(
    client: CloudSyncClient,
    store,
    refs: Sequence[Dict[str, Any]],
    *,
    entity_id: str = "",
    progress_cb: Optional[Callable[..., None]] = None,
    conflict_cb: Optional[ConflictCb] = None,
) -> Dict[str, Any]:
    """Download vault refs into workspace paths and refresh store rows.

    conflict_cb: when dest exists, return overwrite|skip|save_as (save_as uses unique sibling name).
    """
    from file_graph.store import CONF_CONFIRMED, SOURCE_MANUAL

    items = list(refs)
    restored = 0
    skipped = 0
    errors: List[str] = []
    for i, ref in enumerate(items):
        logical = str(ref.get("logical_path") or ref.get("display_name") or "").strip()
        name = str(ref.get("display_name") or logical or ref.get("ref_id") or "")
        obj = ref.get("object") if isinstance(ref.get("object"), dict) else {}
        size = int(obj.get("size_bytes") or 0)
        _emit_progress(progress_cb, i, len(items), name, 0, size)
        if not logical:
            errors.append(f"{name}: missing logical_path")
            continue
        dest = store.resolve_path(logical)
        action: ConflictAction = "overwrite"
        if os.path.isfile(dest) and conflict_cb is not None:
            try:
                action = conflict_cb(dest, ref if isinstance(ref, dict) else {})
            except Exception as e:
                errors.append(f"{name}: conflict_cb {e}")
                continue
            if action not in ("overwrite", "skip", "save_as"):
                action = "overwrite"

        if action == "skip":
            try:
                frow = store.upsert_file(dest, display_name=name or None, compute_fp=True)
                if entity_id:
                    store.link_file_to_entity(
                        frow["id"],
                        entity_id,
                        source=SOURCE_MANUAL,
                        confidence=CONF_CONFIRMED,
                    )
            except Exception:
                pass
            skipped += 1
            _emit_progress(progress_cb, i + 1, len(items), name, size or 1, size or 1)
            continue

        if action == "save_as":
            dest = unique_sibling_path(dest)

        def _byte_cb(sent: int, total_b: int, _i=i, _n=name, _t=len(items)) -> None:
            _emit_progress(progress_cb, _i, _t, _n, sent, total_b)

        try:
            client.download_ref(str(ref["ref_id"]), dest, progress_cb=_byte_cb)
            frow = store.upsert_file(dest, display_name=name or None, compute_fp=True)
            if entity_id:
                store.link_file_to_entity(
                    frow["id"],
                    entity_id,
                    source=SOURCE_MANUAL,
                    confidence=CONF_CONFIRMED,
                )
            restored += 1
            _emit_progress(progress_cb, i + 1, len(items), name, size or 1, size or 1)
        except CloudSyncError as e:
            errors.append(f"{name}: {e.code} {e.message}")
        except Exception as e:
            errors.append(f"{name}: {e}")
    _emit_progress(progress_cb, len(items), len(items), "")
    return {
        "restored": restored,
        "skipped": skipped,
        "errors": errors,
        "total": len(items),
    }


def quota_hint(quota: Dict[str, Any]) -> str:
    used = int(quota.get("used_bytes") or 0)
    limit = int(quota.get("limit_bytes") or 0)
    plan = str(quota.get("plan_id") or "none")
    source = str(quota.get("source") or "")
    trash = int(quota.get("trash_bytes") or 0)
    if limit <= 0:
        return "当前无云空间配额（需有效会员或卡密）。"
    base = f"已用 {format_bytes(used)} / {format_bytes(limit)}（{plan} · {source}）"
    if trash > 0:
        base += f"；含回收站 {format_bytes(trash)}"
    return base
