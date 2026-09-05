"""Serialize / restore file_graph store to cloud profile JSON."""

from __future__ import annotations

from datetime import datetime, timezone
from typing import Any, Collection, Dict, List, Optional, Set

PROFILE_SCHEMA = 1


def export_file_graph_profile(store, *, ui_prefs: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    entities = store.list_entities()
    files = store.list_files()
    links = store.list_links()
    return {
        "schema": PROFILE_SCHEMA,
        "exported_at": datetime.now(timezone.utc).isoformat(),
        "entities": entities,
        "files": [
            {
                "id": f.get("id"),
                "path": f.get("path"),
                "display_name": f.get("display_name"),
                "size": f.get("size"),
                "mtime": f.get("mtime"),
                "fingerprint": f.get("fingerprint"),
                "note": f.get("note"),
                "missing": True,  # remote restore marks missing until downloaded
            }
            for f in files
        ],
        "links": links,
        "ui_prefs": dict(ui_prefs or {}),
    }


def import_file_graph_profile(
    store,
    payload: Dict[str, Any],
    *,
    mark_files_missing: bool = True,
    entity_ids: Optional[Collection[str]] = None,
) -> Dict[str, Any]:
    """Merge remote profile into local store. Existing ids are updated when present.

    When ``entity_ids`` is set, only those entities (and their belongs-linked files/links)
    are imported; other local devices are left untouched.
    """
    if not isinstance(payload, dict):
        raise ValueError("invalid_payload")
    allow: Optional[Set[str]] = None
    if entity_ids is not None:
        allow = {str(x) for x in entity_ids if str(x).strip() and str(x) != "__none__"}

    entities = payload.get("entities") or []
    files = payload.get("files") or []
    links = payload.get("links") or []
    stats = {"entities": 0, "files": 0, "links": 0}

    if allow is not None:
        entities = [e for e in entities if isinstance(e, dict) and str(e.get("id") or "") in allow]
        filtered_links: List[Dict[str, Any]] = []
        file_ids_needed: Set[str] = set()
        for lk in links:
            if not isinstance(lk, dict):
                continue
            sk = str(lk.get("src_kind") or "")
            dk = str(lk.get("dst_kind") or "")
            sid = str(lk.get("src_id") or "")
            did = str(lk.get("dst_id") or "")
            ent_hit = (sk == "entity" and sid in allow) or (dk == "entity" and did in allow)
            if not ent_hit:
                continue
            filtered_links.append(lk)
            if sk == "file" and sid:
                file_ids_needed.add(sid)
            if dk == "file" and did:
                file_ids_needed.add(did)
        links = filtered_links
        files = [f for f in files if isinstance(f, dict) and str(f.get("id") or "") in file_ids_needed]

    # Map remote entity id -> local id (prefer keep same id via raw SQL upsert)
    for ent in entities:
        if not isinstance(ent, dict) or not ent.get("id"):
            continue
        eid = str(ent["id"])
        existing = store.get_entity(eid)
        keys = ent.get("match_keys") if isinstance(ent.get("match_keys"), dict) else {}
        if existing:
            store.update_entity(
                eid,
                name=str(ent.get("name") or existing.get("name") or "未命名设备"),
                entity_type=str(ent.get("type") or existing.get("type") or "other"),
                note=str(ent.get("note") or ""),
                match_keys=keys,
                merge_keys=True,
            )
        else:
            # Insert with preserved id
            _insert_entity_with_id(store, eid, ent)
        stats["entities"] += 1

    for f in files:
        if not isinstance(f, dict) or not f.get("id"):
            continue
        fid = str(f["id"])
        path = str(f.get("path") or "")
        if not path:
            continue
        existing = store.get_file(fid)
        # Prefer path-based upsert then force id if needed
        abs_try = store.resolve_path(path)
        import os

        exists_local = os.path.isfile(abs_try)
        note = str(f.get("note") or "")
        display = str(f.get("display_name") or "")
        if existing:
            store.update_file(fid, note=note, display_name=display or None)
            if mark_files_missing and not exists_local:
                store.mark_missing_if_gone(fid)
        else:
            _insert_file_with_id(store, fid, f, missing=(mark_files_missing and not exists_local))
        stats["files"] += 1

    for lk in links:
        if not isinstance(lk, dict):
            continue
        try:
            store.upsert_link(
                str(lk.get("src_kind") or ""),
                str(lk.get("src_id") or ""),
                str(lk.get("dst_kind") or ""),
                str(lk.get("dst_id") or ""),
                str(lk.get("relation") or ""),
                source=str(lk.get("source") or "manual"),
                confidence=str(lk.get("confidence") or "confirmed"),
                note=str(lk.get("note") or ""),
            )
            stats["links"] += 1
        except Exception:
            continue
    return stats


def _insert_entity_with_id(store, eid: str, ent: Dict[str, Any]) -> None:
    import json
    from datetime import datetime, timezone

    from file_graph.store import ENTITY_TYPES

    now = datetime.now(timezone.utc).isoformat()
    et = str(ent.get("type") or "other")
    if et not in ENTITY_TYPES:
        et = "other"
    keys = ent.get("match_keys") if isinstance(ent.get("match_keys"), dict) else {}
    with store._lock:
        store._exec(
            "INSERT OR REPLACE INTO entities(id, type, name, note, match_keys_json, created_at, updated_at) VALUES(?,?,?,?,?,?,?)",
            (
                eid,
                et,
                str(ent.get("name") or "未命名设备"),
                str(ent.get("note") or ""),
                json.dumps(keys, ensure_ascii=False),
                str(ent.get("created_at") or now),
                now,
            ),
        )
        store._conn.commit()


def _insert_file_with_id(store, fid: str, f: Dict[str, Any], *, missing: bool) -> None:
    from datetime import datetime, timezone

    now = datetime.now(timezone.utc).isoformat()
    path = str(f.get("path") or "")
    with store._lock:
        store._exec(
            """INSERT OR REPLACE INTO files(id, path, display_name, size, mtime, fingerprint, note, missing, created_at, updated_at)
               VALUES(?,?,?,?,?,?,?,?,?,?)""",
            (
                fid,
                path,
                str(f.get("display_name") or ""),
                int(f.get("size") or 0),
                float(f.get("mtime") or 0),
                str(f.get("fingerprint") or ""),
                str(f.get("note") or ""),
                1 if missing else 0,
                str(f.get("created_at") or now),
                now,
            ),
        )
        store._conn.commit()
