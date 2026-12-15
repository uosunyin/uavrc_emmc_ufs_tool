"""本地聊天历史服务：读写 chat.db，并在首次启动时把服务器上的旧记录导进来。

服务端从这一版起只做投递中转（离线短期暂存后清理），历史以本地为准。为了不让
老用户升级后「聊天记录全没了」，第一次运行时按 ``/messages/conversations`` 找出
所有对端，再分页拉 ``/messages/peer/{peer}`` 存进本地，完成后写一个时间戳标记，
之后永不再导。

导入刻意放在后台线程里跑（调用方传 ``request``，与 ``msg_api.api_request`` 同签名），
而且**失败不写标记**：网络断了下次启动会重试，而不是把用户的历史永久判死。
"""
from __future__ import annotations

import threading
import urllib.parse
from typing import Any, Callable, Dict, List, Optional

from chat.local_store import ChatStore, conversation_key

IMPORT_MARKER = "chat/imported_from_server_at"
PAGE_LIMIT = 100
MAX_PAGES = 50  # 每人最多 5000 条，够覆盖历史，也避免第一次启动无限拉


class HistoryService:
    """聊天历史的单一入口（线程安全，底层是 ``ChatStore``）。"""

    def __init__(self, store: ChatStore) -> None:
        self._store = store
        self._lock = threading.RLock()
        self._importing = False
        # 订阅者：本库被写入后通知各个视图（内嵌面板 / 弹窗），两端才能一致。
        self._subscribers: list[Callable[[str], None]] = []
        self._dispatch: Optional[Callable[[Callable, Any], None]] = None

    # ----- 订阅 -----
    def set_dispatch(self, dispatch: Optional[Callable[[Callable, Any], None]]) -> None:
        """设置把回调送回 UI 线程的方式（桌面端传 ``ui.qt_dispatch.to_ui_thread``）。"""
        self._dispatch = dispatch

    def subscribe(self, cb: Callable[[str], None]) -> Callable[[], None]:
        """订阅写入事件，``cb(conversation_key)``；返回取消订阅的函数。"""
        with self._lock:
            self._subscribers.append(cb)

        def _unsub() -> None:
            with self._lock:
                if cb in self._subscribers:
                    self._subscribers.remove(cb)

        return _unsub

    def _notify(self, conversation_key_value: str) -> None:
        with self._lock:
            subs = list(self._subscribers)
        for cb in subs:
            try:
                if self._dispatch is not None:
                    self._dispatch(cb, conversation_key_value)
                else:
                    cb(conversation_key_value)
            except Exception:
                pass

    # ----- 基本信息 -----
    def store(self) -> ChatStore:
        return self._store

    def imported(self) -> bool:
        return bool(self._store.get_meta(IMPORT_MARKER))

    # ----- 读写 -----
    def append(self, msg: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            row = self._store.append(msg)
        self._notify(str(row.get("conversation_key") or ""))
        return row

    def replace_pending(self, tmp_id: str, real: dict[str, Any]) -> dict[str, Any]:
        with self._lock:
            row = self._store.replace_pending(tmp_id, real)
        self._notify(str(row.get("conversation_key") or ""))
        return row

    def page(self, peer_id: str, my_id: str, *, before: str = "", limit: int = 50) -> List[dict[str, Any]]:
        return self._store.page(conversation_key(my_id, peer_id), before=before, limit=limit)

    def mark_read(self, peer_id: str, my_id: str) -> int:
        key = conversation_key(my_id, peer_id)
        n = self._store.mark_read(key, my_id)
        if n:
            self._notify(key)
        return n

    def recall(self, message_id: str) -> int:
        """本地把消息标记为已撤回，并通知订阅者（两端视图一起换成占位）。"""
        with self._lock:
            n = self._store.recall(message_id)
        if n:
            # 撤回事件只知道 id，不知道会话：从订阅者角度看，任何会话都值得刷新一次，
            # 但为了不误刷新，这里按行查回它的会话键。
            row = self._store.rows_by_ids([message_id]).get(message_id) or {}
            key = str(row.get("conversation_key") or "")
            if key:
                self._notify(key)
        return n

    def latest_per_peer(self, my_id: str) -> Dict[str, dict[str, Any]]:
        return self._store.latest_per_peer(my_id)

    def unread_by_peer(self, my_id: str) -> Dict[str, int]:
        return self._store.unread_by_peer(my_id)

    def add_receipt(self, message_id: str, action: str, peer_id: str = "", at: str = "") -> None:
        self._store.add_receipt(message_id, action, peer_id=peer_id, at=at)

    def receipts_for(self, ids: List[str]) -> Dict[str, List[str]]:
        return self._store.receipts_for(ids)

    def count(self, peer_id: str = "", my_id: str = "") -> int:
        key = conversation_key(my_id, peer_id) if peer_id and my_id else ""
        return self._store.count(key)

    def list_shares(self, my_id: str, *, limit: int = 200) -> List[dict[str, Any]]:
        """我发出的分享记录（按 ``file_ref`` 去重取最新一条）。"""
        return self._store.list_shares(my_id, limit=limit)

    # ----- 增量补收 -----
    def seed_from_server(self, rows: List[dict[str, Any]]) -> int:
        """把已知的服务端消息落到本地库（按 id 去重），并通知订阅者。"""
        with self._lock:
            added = self._store.seed_from_server(rows)
        if added:
            # 服务端行没有 conversation_key，按收发双方推出来，否则订阅者收不到通知。
            keys = {
                str((r or {}).get("conversation_key")
                    or conversation_key(str((r or {}).get("from_user") or ""),
                                        str((r or {}).get("to_user") or "")))
                for r in rows or []
            }
            for key in keys:
                if key and key != "|":
                    self._notify(key)
        return added

    def latest_at(self, peer_id: str, my_id: str) -> str:
        """当前会话本地最新一条的时间戳（作为补收游标）。"""
        rows = self.page(peer_id, my_id, limit=1)
        return str((rows[-1] or {}).get("created_at") or "") if rows else ""

    def sync_peer(
        self,
        request: Callable[..., dict],
        peer_id: str,
        my_id: str,
        *,
        on_done: Optional[Callable[[int], None]] = None,
        dispatch: Optional[Callable[[Callable, Any], None]] = None,
    ) -> bool:
        """从服务端把**这一会话**缺的消息补进本地库（后台线程）。

        服务端只保留短期暂存，但离线期间对方发来的消息还在那儿；本地库缺了它们
        就会出现「弹窗有、内嵌没有」这种不一致。用本地最新时间戳做游标，只拉增量。
        返回 True 表示这次真的发起了请求。
        """
        post = dispatch or self._dispatch or _hop
        cursor = self.latest_at(peer_id, my_id)

        def _work() -> None:
            added = 0
            try:
                path = f"/messages/peer/{peer_id}?limit={PAGE_LIMIT}"
                if cursor:
                    path += f"&cursor={urllib.parse.quote(cursor)}"
                res = request("GET", path)
                rows = ((res or {}).get("data") or {}).get("messages") or []
                if rows:
                    added = self._store.seed_from_server(rows)
            except Exception:  # noqa: BLE001
                if on_done is not None:
                    post(on_done, -1)
                return
            if added and on_done is not None:
                post(on_done, added)

        threading.Thread(target=_work, name="chat-sync-peer", daemon=True).start()
        return True

    # ----- 一次性导入 -----
    def import_from_server_once(
        self,
        request: Callable[..., dict],
        *,
        on_done: Optional[Callable[[int], None]] = None,
        on_error: Optional[Callable[[str], None]] = None,
        dispatch: Optional[Callable[[Callable, Any], None]] = None,
    ) -> bool:
        """把服务器上的历史导入本地（只成功一次）。

        ``request(method, path, payload=None)`` 与 ``msg_api.api_request`` 同签名，
        已绑定 host_ctx。``dispatch`` 负责把回调送回 UI 线程（桌面端传
        ``app/ui/qt_dispatch.py`` 里的实现）。返回 True 表示这次真的发起了导入。
        """
        post = dispatch or _hop
        if self.imported():
            return False
        with self._lock:
            if self._importing:
                return False
            self._importing = True

        def _work() -> None:
            total = 0
            try:
                conv = request("GET", "/messages/conversations")
                data = conv.get("data") or {} if isinstance(conv, dict) else {}
                peers = [
                    str(c.get("peer_id") or "")
                    for c in (data.get("conversations") or [])
                    if isinstance(c, dict)
                ]
                peers = [p for p in peers if p]
                for peer in peers:
                    cursor = ""
                    for _ in range(MAX_PAGES):
                        q = f"?limit={PAGE_LIMIT}" + (f"&cursor={cursor}" if cursor else "")
                        res = request("GET", f"/messages/peer/{peer}{q}")
                        if not isinstance(res, dict) or res.get("error"):
                            break
                        page = (res.get("data") or {}).get("messages") or []
                        if not page:
                            break
                        total += self._store.seed_from_server(page)
                        # 后端按时间倒序返回，next_cursor 指向本页最早的一条
                        cursor = str((res.get("data") or {}).get("next_cursor") or "")
                        if not cursor or len(page) < PAGE_LIMIT:
                            break
                from datetime import datetime, timezone

                self._store.set_meta(
                    IMPORT_MARKER, datetime.now(timezone.utc).isoformat()
                )
                if on_done is not None:
                    post(on_done, total)
            except Exception as e:  # noqa: BLE001
                # 不写标记：下次启动再试，历史不能因为一次断网就被判死。
                if on_error is not None:
                    post(on_error, str(e))
            finally:
                self._importing = False

        th = threading.Thread(target=_work, name="chat-history-import", daemon=True)
        th.start()
        return True


def _hop(cb: Callable, arg: Any) -> None:
    """默认回调方式：直接调用。

    需要回到 UI 线程时由调用方传入 ``dispatch``（见 ``app/ui/qt_dispatch.py``）：
    本模块刻意不依赖 Qt，才能脱离界面单测。之前这里用
    ``QTimer.singleShot``，但它在**工作线程**里调用时定时器挂到没有事件循环的
    线程上，回调永远不执行。
    """
    try:
        cb(arg)
    except Exception:
        pass
