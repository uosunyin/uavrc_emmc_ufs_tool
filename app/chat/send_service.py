"""发送消息的统一流程：先本地落库并上屏，服务端确认后按临时 id 就地替换。

内嵌会话面板（``friends_page._ChatPanel``）和弹窗（``messages_page.ChatDialog``）
以前各写一遍发送逻辑，于是「发送后整表重建、滚动跳回顶部」这类 bug 只修了一边。
这里只保留一份，并且不碰 Qt（``run`` 由调用方注入），可以脱离界面单测。
"""
from __future__ import annotations

import uuid
from datetime import datetime, timezone
from typing import Any, Callable, Dict, Optional

from chat.history_service import HistoryService


def send_with_local_echo(
    *,
    history: Optional[HistoryService],
    request: Callable[..., dict],
    run: Callable[[Callable, Callable], None],
    my_id: str,
    peer_id: str,
    kind: str,
    body: str,
    file_ref: str = "",
    extra: Optional[dict] = None,
    on_optimistic: Optional[Callable[[dict], None]] = None,
    on_confirmed: Optional[Callable[[str, dict], None]] = None,
) -> str:
    """返回乐观消息的临时 id。

    - ``request(method, path, payload)``：绑定好 host_ctx 的请求函数
    - ``run(work, done)``：把请求丢到后台线程并在主线程回调（``msg_api.run_thread``）
    - ``on_optimistic(msg)`` / ``on_confirmed(tmp_id, real)``：界面更新钩子
    """
    tmp_id = f"tmp_{peer_id}_{uuid.uuid4().hex[:12]}"
    optimistic = {
        "id": tmp_id,
        "peer_id": peer_id,
        "from_user": my_id,
        "to_user": peer_id,
        "kind": kind,
        "body": body,
        "file_ref": file_ref,
        "extra": dict(extra or {}),
        "created_at": datetime.now(timezone.utc).isoformat(),
        "pending": True,
    }
    if history is not None:
        try:
            optimistic = history.append(optimistic)
        except Exception:
            pass
    if on_optimistic is not None:
        on_optimistic(optimistic)

    payload: Dict[str, Any] = {"peer_id": peer_id, "kind": kind, "body": body}
    if file_ref:
        payload["file_ref"] = file_ref
    if extra:
        payload["extra"] = extra

    def work() -> dict:
        return request("POST", f"/messages/peer/{peer_id}", payload)

    def done(res, err, _th) -> None:
        ok = not err and res and not res.get("error")
        real = (((res or {}).get("data") or {}).get("message") or {}) if ok else {}
        if not real:
            # 失败也留在本地并标记 failed：用户能看到「这条没发出去」，而不是凭空消失
            real = {
                **optimistic,
                "pending": False,
                "extra": {**optimistic.get("extra", {}), "failed": True},
            }
        else:
            real = {**real, "peer_id": peer_id}
        if history is not None:
            try:
                history.replace_pending(tmp_id, real)
            except Exception:
                pass
        if on_confirmed is not None:
            on_confirmed(tmp_id, real)

    run(work, done)
    return tmp_id
