"""好友关系状态 / presence 的展示映射（会话头、右栏、弹窗共用一份）。

为什么单独一个模块：``friends_page`` 和 ``chat_view`` 互相不能 import 对方
（friends_page 要 import chat_view），但两处都需要把同一份数据翻译成同一句话。
放在这里就没有循环依赖，也不会出现「一处说好友、一处说离线」的分歧。
"""
from __future__ import annotations

from typing import Callable, Dict, Tuple

# 后端 status 枚举 → 界面文案。后端把内部状态直接回给前端，
# 之前会话头把 "accepted" 原样显示在中文界面里，这里统一收口。
#
# 注意：``accepted`` 只代表「好友关系已成立」，不代表人在线。
# 把它映射成「在线」等于换了个说法的假绿点，真正的在线与否一律看 ``presence``。
STATUS_TEXT: Dict[str, Tuple[str, str]] = {
    "accepted": ("好友", "Friend"),
    "active": ("好友", "Friend"),
    "pending": ("待接受", "Pending"),
    "requested": ("待接受", "Pending"),
    "invited": ("待你确认", "Awaiting you"),
    "blocked": ("已拉黑", "Blocked"),
    "declined": ("已拒绝", "Declined"),
}

# presence → 会话头副标题。offline 不显示具体时间，只说「离线」。
PRESENCE_TEXT: Dict[str, Tuple[str, str]] = {
    "online": ("在线", "Online"),
    "busy": ("忙碌", "Busy"),
    "away": ("最近活跃", "Recently active"),
    "offline": ("离线", "Offline"),
}


def status_text(t_fn: Callable[[str, str], str], peer: dict) -> str:
    """把 peer 的 presence / status 折成一行副标题。

    优先用 ``presence``（后端新给的），没有再退回 ``status`` 映射；
    两者都没有才用「离线」，绝不再兜底成「在线」。
    """
    presence = str((peer or {}).get("presence") or "").strip().lower()
    if presence in PRESENCE_TEXT:
        zh, en = PRESENCE_TEXT[presence]
        return t_fn(zh, en)
    status = str((peer or {}).get("status") or "").strip().lower()
    if status in STATUS_TEXT:
        zh, en = STATUS_TEXT[status]
        return t_fn(zh, en)
    return t_fn("离线", "Offline")


def presence_pill(
    t_fn: Callable[[str, str], str], peer: dict
) -> Tuple[str, str]:
    """会话头药丸：(文案, 属性值)。

    属性值给 QSS 上色，只有拿到真实 presence 时才标 online/away；
    关系状态（好友/待接受/已拉黑）走中性灰，不能伪装成在线。
    """
    presence = str((peer or {}).get("presence") or "").strip().lower()
    if presence in PRESENCE_TEXT:
        zh, en = PRESENCE_TEXT[presence]
        attr = presence if presence in {"online", "busy", "away"} else "offline"
        return t_fn(zh, en), attr
    status = str((peer or {}).get("status") or "").strip().lower()
    if status in STATUS_TEXT:
        zh, en = STATUS_TEXT[status]
        return t_fn(zh, en), "neutral"
    return t_fn("离线", "Offline"), "offline"
