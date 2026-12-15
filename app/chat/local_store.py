"""聊天记录的本地 SQLite 存储。

设计要点：

- **聊天记录默认只在本地**：服务端只做投递中转，历史从这里读。
- 一个连接 + ``_lock``（与 ``file_graph/store.py`` 同一套做法）：桌面端多个页签
  的请求线程会并发读写，``sqlite3`` 的 ``check_same_thread=False`` 只放开线程
  检查，真正的串行化由锁保证。
- ``conversation_key`` 是「双方 id 排序后拼接」，与谁先发无关：A↔B 的两个人
  永远落在同一个会话里，不会因为方向不同裂成两条。
- ``pending=1`` 表示本地已上屏、服务端还没确认；确认后按真实 ``id`` 回填。
"""
from __future__ import annotations

import json
import os
import sqlite3
import threading
from datetime import datetime, timezone
from typing import Any, Dict, Iterable, List, Optional

SCHEMA = """
CREATE TABLE IF NOT EXISTS peer_messages (
  id TEXT PRIMARY KEY,
  conversation_key TEXT NOT NULL,
  peer_id TEXT NOT NULL,
  from_user TEXT NOT NULL DEFAULT '',
  to_user TEXT NOT NULL DEFAULT '',
  kind TEXT NOT NULL DEFAULT 'text',
  body TEXT NOT NULL DEFAULT '',
  file_ref TEXT NOT NULL DEFAULT '',
  extra_json TEXT NOT NULL DEFAULT '{}',
  created_at TEXT NOT NULL,
  read_at TEXT,
  pending INTEGER NOT NULL DEFAULT 0
);
CREATE INDEX IF NOT EXISTS idx_chat_conversation ON peer_messages (conversation_key, created_at);
CREATE INDEX IF NOT EXISTS idx_chat_unread ON peer_messages (to_user, read_at);
-- 已下载 / 已保存回执。单独一张表而不是塞进 peer_messages.extra_json：
-- 每次从服务端同步都会整行覆盖 extra_json，回执会被抹掉。
CREATE TABLE IF NOT EXISTS message_receipts (
  message_id TEXT NOT NULL,
  action TEXT NOT NULL,
  peer_id TEXT NOT NULL DEFAULT '',
  at TEXT NOT NULL,
  PRIMARY KEY (message_id, action)
);
CREATE TABLE IF NOT EXISTS meta (
  key TEXT PRIMARY KEY,
  value TEXT NOT NULL DEFAULT ''
);
"""


def conversation_key(user_a: str, user_b: str) -> str:
    """两个人之间的会话键：排序后拼接，与方向无关。"""
    a = str(user_a or "").strip()
    b = str(user_b or "").strip()
    if not a or not b:
        return a or b
    lo, hi = sorted((a, b))
    return f"{lo}|{hi}"


def canonical_ts(raw: Any) -> str:
    """时间戳统一成**带 UTC 时区**的 ISO 字符串。

    为什么必须统一：同一批消息里会混进两种写法——
    ``2026-12-15T03:38:29.038000``（MySQL ``DATETIME`` 丢掉了偏移，其实是 UTC）
    和 ``2026-12-14T21:55:16.178357+00:00``（本地乐观上屏带时区）。
    按字符串排序时两者会交错，界面上同一时刻还会显示成两个钟点。
    裸时间一律按 UTC 解释（服务端存的就是 UTC）。
    """
    text = str(raw or "").strip()
    if not text:
        return ""
    try:
        dt = datetime.fromisoformat(text.replace("Z", "+00:00"))
    except Exception:
        return text
    if dt.tzinfo is None:
        dt = dt.replace(tzinfo=timezone.utc)
    return dt.astimezone(timezone.utc).isoformat()


def ts_sort_key(raw: Any) -> str:
    """排序键：规范化后的 ISO 字符串（同一天内也按字典序 = 时间序）。"""
    return canonical_ts(raw)


def _extra_json(value: Any) -> str:
    if isinstance(value, str):
        return value or "{}"
    try:
        return json.dumps(value or {}, ensure_ascii=False)
    except Exception:
        return "{}"


def _extra_obj(value: Any) -> Dict[str, Any]:
    if isinstance(value, dict):
        return value
    if isinstance(value, str) and value:
        try:
            obj = json.loads(value)
            return obj if isinstance(obj, dict) else {}
        except Exception:
            return {}
    return {}


class ChatStore:
    """``chat.db`` 的读写门面（线程安全）。"""

    def __init__(self, db_path: str) -> None:
        self._db_path = os.path.abspath(db_path)
        os.makedirs(os.path.dirname(self._db_path) or ".", exist_ok=True)
        self._lock = threading.RLock()
        self._conn = sqlite3.connect(self._db_path, check_same_thread=False)
        self._conn.row_factory = sqlite3.Row
        with self._lock:
            self._conn.executescript(SCHEMA)
            self._conn.commit()
        self._normalize_timestamps()

    def _normalize_timestamps(self) -> None:
        """一次性把历史行的时间戳统一成带时区的 ISO（老库里混着两种写法）。

        只做一次（用 meta 标记），之后由 ``append`` 保证写入即规范。不做的话，
        已经错位的历史记录会一直排错，用户看到的就是「时间线乱序」。
        """
        marker = "schema/ts_normalized_v1"
        if self.get_meta(marker):
            return
        with self._lock:
            rows = self._conn.execute(
                "SELECT id, created_at, read_at FROM peer_messages"
            ).fetchall()
            for row in rows:
                created = canonical_ts(row["created_at"])
                read_at = canonical_ts(row["read_at"]) if row["read_at"] else None
                if created == (row["created_at"] or "") and read_at == row["read_at"]:
                    continue
                self._conn.execute(
                    "UPDATE peer_messages SET created_at=?, read_at=? WHERE id=?",
                    (created, read_at, row["id"]),
                )
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (marker, datetime.now(timezone.utc).isoformat()),
            )
            self._conn.commit()

    # ----- 基础 -----
    def path(self) -> str:
        return self._db_path

    def close(self) -> None:
        with self._lock:
            try:
                self._conn.close()
            except Exception:
                pass

    def _fetchall(self, sql: str, params: Iterable[Any] = ()) -> List[sqlite3.Row]:
        with self._lock:
            cur = self._conn.execute(sql, tuple(params))
            return cur.fetchall()

    # ----- meta -----
    def get_meta(self, key: str, default: str = "") -> str:
        rows = self._fetchall("SELECT value FROM meta WHERE key=?", (key,))
        return str(rows[0]["value"]) if rows else default

    def set_meta(self, key: str, value: str) -> None:
        with self._lock:
            self._conn.execute(
                "INSERT INTO meta (key, value) VALUES (?, ?) "
                "ON CONFLICT(key) DO UPDATE SET value=excluded.value",
                (str(key), str(value)),
            )
            self._conn.commit()

    # ----- 写 -----
    def append(self, msg: dict[str, Any]) -> dict[str, Any]:
        """写入/覆盖一条消息，返回落库后的规范化字典。

        以 ``id`` 为主键：SSE 与 HTTP 回包可能带着同一条消息先后到达，覆盖写入
        保证只留一行（去重），``pending`` 也会在确认时被清零。
        """
        m = dict(msg or {})
        mid = str(m.get("id") or "")
        from_user = str(m.get("from_user") or "")
        to_user = str(m.get("to_user") or "")
        peer_id = str(m.get("peer_id") or "")
        if not peer_id:
            peer_id = to_user or from_user
        if not mid:
            # 没有 id 的消息（乐观上屏）用时间+会话造一个临时主键，确认后会被真实 id 覆盖。
            mid = f"tmp_{conversation_key(from_user, to_user)}_{m.get('created_at') or ''}"
            m["id"] = mid
        created_at = canonical_ts(m.get("created_at"))
        if not created_at:
            created_at = datetime.now(timezone.utc).isoformat()
        row = {
            "id": mid,
            "conversation_key": conversation_key(from_user, to_user),
            "peer_id": peer_id,
            "from_user": from_user,
            "to_user": to_user,
            "kind": str(m.get("kind") or "text"),
            "body": str(m.get("body") or ""),
            "file_ref": str(m.get("file_ref") or ""),
            "extra_json": _extra_json(m.get("extra")),
            "created_at": created_at,
            # 必须是 None 而不是 "": 未读查询用的是 ``read_at IS NULL``。
            "read_at": canonical_ts(m.get("read_at")) or None,
            "pending": 1 if m.get("pending") else 0,
        }
        with self._lock:
            self._conn.execute(
                "INSERT INTO peer_messages "
                "(id, conversation_key, peer_id, from_user, to_user, kind, body, file_ref, extra_json, created_at, read_at, pending) "
                "VALUES (:id, :conversation_key, :peer_id, :from_user, :to_user, :kind, :body, :file_ref, :extra_json, :created_at, :read_at, :pending) "
                "ON CONFLICT(id) DO UPDATE SET "
                "kind=excluded.kind, body=excluded.body, file_ref=excluded.file_ref, "
                # created_at 也要覆盖：乐观上屏用的是本机时间，服务端确认后才是权威时间；
                # 不更新会让同一条消息永远停在「发送时的那一秒」，时间线就越排越乱。
                "created_at=excluded.created_at, "
                "extra_json=excluded.extra_json, read_at=excluded.read_at, pending=excluded.pending",
                row,
            )
            self._conn.commit()
        return {
            **row,
            "extra": _extra_obj(row["extra_json"]),
            "pending": bool(row["pending"]),
        }

    def replace_pending(self, tmp_id: str, real: dict[str, Any]) -> dict[str, Any]:
        """把乐观气泡换成服务端确认后的真实消息（先删临时行再写入）。"""
        with self._lock:
            self._conn.execute("DELETE FROM peer_messages WHERE id=?", (str(tmp_id),))
            self._conn.commit()
        return self.append(real)

    def recall(self, message_id: str) -> int:
        """把一条消息标记为已撤回（本地即生效，离线也能撤回）。

        不删行：双方都保留一条「已撤回」占位。正文 / 引用清空，``extra`` 里打上
        ``recalled``，分享的下载与保存授权也随之失效。返回受影响行数。
        """
        mid = str(message_id or "")
        if not mid:
            return 0
        rows = self._fetchall("SELECT extra_json FROM peer_messages WHERE id=?", (mid,))
        if not rows:
            return 0
        extra = _extra_obj(rows[0]["extra_json"])
        extra["recalled"] = True
        with self._lock:
            cur = self._conn.execute(
                "UPDATE peer_messages SET kind='recalled', body='', file_ref='', "
                "extra_json=?, pending=0 WHERE id=?",
                (_extra_json(extra), mid),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    def mark_read(self, conversation_key_value: str, reader_id: str) -> int:
        """把会话里发给我的未读消息标为已读，返回条数。"""
        now = datetime.now(timezone.utc).isoformat()
        with self._lock:
            cur = self._conn.execute(
                "UPDATE peer_messages SET read_at=?, pending=0 "
                "WHERE conversation_key=? AND to_user=? AND read_at IS NULL",
                (now, str(conversation_key_value), str(reader_id)),
            )
            self._conn.commit()
            return int(cur.rowcount or 0)

    # ----- 读 -----
    @staticmethod
    def _row_to_msg(row: sqlite3.Row) -> dict[str, Any]:
        return {
            "id": row["id"],
            "conversation_key": row["conversation_key"],
            "peer_id": row["peer_id"],
            "from_user": row["from_user"],
            "to_user": row["to_user"],
            "kind": row["kind"],
            "body": row["body"],
            "file_ref": row["file_ref"],
            "extra": _extra_obj(row["extra_json"]),
            "created_at": row["created_at"],
            "read_at": row["read_at"],
            "pending": bool(row["pending"]),
        }

    def page(self, conversation_key_value: str, *, before: str = "", limit: int = 50) -> List[dict[str, Any]]:
        """按时间**正序**返回一页；``before`` 给游标用于加载更早。

        游标比较前先规范化：老库里混着裸 UTC 与带时区两种写法，
        直接按字符串比会把同一时刻判成「更早」或「更晚」，翻页就会漏消息。
        """
        limit = max(1, min(500, int(limit or 50)))
        cursor = canonical_ts(before)
        if cursor:
            rows = self._fetchall(
                "SELECT * FROM peer_messages WHERE conversation_key=? AND created_at<? "
                "ORDER BY created_at DESC LIMIT ?",
                (str(conversation_key_value), str(before), limit),
            )
        else:
            rows = self._fetchall(
                "SELECT * FROM peer_messages WHERE conversation_key=? "
                "ORDER BY created_at DESC LIMIT ?",
                (str(conversation_key_value), limit),
            )
        return [self._row_to_msg(r) for r in reversed(rows)]

    def count(self, conversation_key_value: str = "") -> int:
        if conversation_key_value:
            rows = self._fetchall(
                "SELECT COUNT(*) AS n FROM peer_messages WHERE conversation_key=?",
                (str(conversation_key_value),),
            )
        else:
            rows = self._fetchall("SELECT COUNT(*) AS n FROM peer_messages")
        return int(rows[0]["n"]) if rows else 0

    def latest_per_peer(self, user_id: str) -> Dict[str, dict[str, Any]]:
        """每个会话的最后一条，用于左栏预览。

        排序在 Python 里做（``ts_sort_key``）：SQL 的 ``ORDER BY created_at`` 是
        字符串比较，遇到「裸 UTC + 带时区」混排会把旧消息排到新消息前面。
        """
        rows = self._fetchall(
            "SELECT * FROM peer_messages WHERE from_user=? OR to_user=?",
            (str(user_id), str(user_id)),
        )
        ordered = sorted(rows, key=lambda r: ts_sort_key(r["created_at"]), reverse=True)
        out: Dict[str, dict[str, Any]] = {}
        for r in ordered:
            peer = r["to_user"] if r["from_user"] == user_id else r["from_user"]
            if peer and peer not in out:
                out[peer] = self._row_to_msg(r)
        return out

    def unread_by_peer(self, user_id: str) -> Dict[str, int]:
        rows = self._fetchall(
            "SELECT from_user AS peer, COUNT(*) AS n FROM peer_messages "
            "WHERE to_user=? AND read_at IS NULL GROUP BY from_user",
            (str(user_id),),
        )
        return {str(r["peer"]): int(r["n"]) for r in rows}

    # ----- 回执（已下载 / 已保存）-----
    def add_receipt(self, message_id: str, action: str, peer_id: str = "", at: str = "") -> None:
        """记下「这条消息我已经下载 / 保存过」，重复记录是幂等的。

        存在独立表里：``peer_messages.extra_json`` 每次同步都会被服务端整行覆盖，
        放在那里的话刷新一次回执就没了。
        """
        mid = str(message_id or "")
        act = str(action or "").strip().lower()
        if not mid or not act:
            return
        when = canonical_ts(at) or datetime.now(timezone.utc).isoformat()
        with self._lock:
            self._conn.execute(
                "INSERT INTO message_receipts (message_id, action, peer_id, at) VALUES (?,?,?,?) "
                "ON CONFLICT(message_id, action) DO UPDATE SET at=excluded.at",
                (mid, act, str(peer_id or ""), when),
            )
            self._conn.commit()

    def receipts_for(self, ids: Iterable[str]) -> Dict[str, List[str]]:
        """``message_id → [action, ...]``，一次查一批，避免每行都开一次查询。"""
        wanted = [str(i) for i in (ids or []) if str(i or "")]
        if not wanted:
            return {}
        marks = ",".join("?" for _ in wanted)
        rows = self._fetchall(
            f"SELECT message_id, action FROM message_receipts WHERE message_id IN ({marks})",
            wanted,
        )
        out: Dict[str, List[str]] = {}
        for r in rows:
            out.setdefault(str(r["message_id"]), []).append(str(r["action"]))
        return out

    def rows_by_ids(self, ids: Iterable[str]) -> Dict[str, dict[str, Any]]:
        """按 id 批量取行（撤回 / 回执更新后要知道这些消息属于哪个会话）。"""
        wanted = [str(i) for i in (ids or []) if str(i or "")]
        if not wanted:
            return {}
        marks = ",".join("?" for _ in wanted)
        rows = self._fetchall(f"SELECT * FROM peer_messages WHERE id IN ({marks})", wanted)
        return {str(r["id"]): self._row_to_msg(r) for r in rows}

    def has_id(self, message_id: str) -> bool:
        rows = self._fetchall("SELECT 1 FROM peer_messages WHERE id=? LIMIT 1", (str(message_id),))
        return bool(rows)

    def ids(self) -> set:
        return {str(r["id"]) for r in self._fetchall("SELECT id FROM peer_messages")}

    def seed_from_server(self, rows: Iterable[dict[str, Any]]) -> int:
        """把服务端历史导进本地（已存在的 id 跳过，可安全地反复调用）。

        最早是「只导一次」，但导入标记在 0 条或未登录失败时也会被写死，
        于是本地永远空着、弹窗却有内容。现在按会话做增量补收，靠 id 去重。
        重复导入不会产生重复行，也不会覆盖本地更新的 ``read_at``。
        """
        existing = self.ids()
        added = 0
        for r in rows or []:
            mid = str((r or {}).get("id") or "")
            if mid and mid in existing:
                continue
            self.append(r)
            if mid:
                existing.add(mid)
            added += 1
        return added

    def list_shares(self, my_id: str, *, limit: int = 200) -> List[dict[str, Any]]:
        """我发出的分享记录：按 ``file_ref`` 取最新一条，带上对方名称与时间。

        头栏「云端」按钮展示的就是这份清单——它回答「我分享过什么给谁」，
        与输入栏「选择云端数据发送」是两件事。
        """
        me = str(my_id or "")
        if not me:
            return []
        with self._lock:
            rows = self._fetchall(
                "SELECT * FROM peer_messages "
                "WHERE from_user = ? AND file_ref LIKE 'vault:%'",
                (me,),
            )
        # 时间排序放在 Python：混合格式下字符串排序不可靠（见 ts_sort_key）。
        rows = sorted(rows, key=lambda r: ts_sort_key(r["created_at"]), reverse=True)[
            : int(limit)
        ]
        seen: Dict[str, dict[str, Any]] = {}
        for r in rows:
            row = self._row_to_msg(r)
            ref = str(row.get("file_ref") or "")
            if ref and ref not in seen:
                seen[ref] = row
        return list(seen.values())


_STORES: Dict[str, ChatStore] = {}
_STORES_LOCK = threading.Lock()


def get_store(db_path: str) -> ChatStore:
    """按路径复用同一个连接（多个页面共享一份 sqlite 句柄）。"""
    key = os.path.abspath(str(db_path or ""))
    with _STORES_LOCK:
        store = _STORES.get(key)
        if store is None:
            store = ChatStore(key)
            _STORES[key] = store
        return store


def reset_stores() -> None:
    """测试用：关掉并清空缓存。"""
    with _STORES_LOCK:
        for s in _STORES.values():
            s.close()
        _STORES.clear()
