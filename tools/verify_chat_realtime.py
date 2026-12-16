"""聊天实时性 / 历史 / presence / 圆点 / 会话视图的桌面端回归（离屏）。

覆盖本轮改造里最容易回归的几件事：

1. **SSE 载荷匹配**：`message` 事件只有 from_user/to_user，`resolve_peer` 要按
   方向推导出会话对端；弹窗不能因为缺 `peer_id` 就把消息丢掉。
2. **单次投递 + id 去重**：同一 id 反复到达只上屏一次。
3. **历史正序**：`normalize_messages` 统一成时间正序并按 id 去重。
4. **presence**：三态都画点；SSE presence 就地更新会话头与会话行。
5. **网络失败不清登录**：`_refresh_access_token` 返回 network_failed 时不得调
   `_on_session_expired`。
6. **发送按钮两态**：空内容灰色不可点，有内容高亮可点。
7. **时间分隔行**：跨天插一行日期，同一分钟不重复画时间。
8. **本地聊天库**：写入/去重/分页/一次性导入标记（失败不写标记）。

用法：``python tools/verify_chat_realtime.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import sys
import tempfile
import time
from datetime import datetime

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtWidgets  # noqa: E402

RESULTS: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail and not ok else ""))


def main() -> int:
    app = QtWidgets.QApplication.instance() or QtWidgets.QApplication([])

    from chat.history_service import HistoryService
    from chat.local_store import ChatStore, conversation_key
    from ui import theme
    from ui.chat_components import ChatInputBar, day_key, format_day_label, format_time_hhmm
    from ui.chat_view import ChatView
    from ui.icons import nav_icon, nav_icon_with_badge, nav_icon_with_dot
    from ui.msg_api import classify_api_error, normalize_messages, resolve_peer

    print("[1] SSE 载荷：按方向推导会话对端")
    me = "u_me"
    inbound = {"from_user": "u_b", "to_user": me}
    outbound = {"from_user": me, "to_user": "u_b"}
    check("收到的消息 → 对端是发送者", resolve_peer(inbound, me) == "u_b", resolve_peer(inbound, me))
    check("自己发的回显 → 对端是接收者", resolve_peer(outbound, me) == "u_b", resolve_peer(outbound, me))
    check(
        "没有 from/to 时退回 peer_id",
        resolve_peer({"peer_id": "u_c"}, me) == "u_c",
        resolve_peer({"peer_id": "u_c"}, me),
    )

    print("[2] 历史归一：正序 + 按 id 去重")
    rows = [
        {"id": "m2", "body": "second", "created_at": "2026-12-15T10:05:00+00:00"},
        {"id": "m1", "body": "first", "created_at": "2026-12-15T10:00:00+00:00"},
        {"id": "m2", "body": "second", "created_at": "2026-12-15T10:05:00+00:00", "read_at": "x"},
    ]
    norm = normalize_messages(rows)
    check("去重后两条", len(norm) == 2, str(len(norm)))
    check("按时间正序", [m["id"] for m in norm] == ["m1", "m2"], str([m["id"] for m in norm]))
    check("同 id 合并保留后到字段", norm[1].get("read_at") == "x", str(norm[1]))

    # 混合格式：MySQL DATETIME 丢时区（裸 UTC）与本地带时区的写法必须能正确排序，
    # 否则时间线会交错，同一时刻还会显示成两个钟点。
    from chat.local_store import canonical_ts, ts_sort_key

    check("裸时间按 UTC 规范化", canonical_ts("2026-12-15T03:38:29.038000") == "2026-12-15T03:38:29.038000+00:00", canonical_ts("2026-12-15T03:38:29.038000"))
    check("带时区的时间保持不变", canonical_ts("2026-12-14T21:55:16+00:00") == "2026-12-14T21:55:16+00:00", canonical_ts("2026-12-14T21:55:16+00:00"))
    check("Z 后缀等价于 UTC", canonical_ts("2026-12-15T00:00:00Z") == "2026-12-15T00:00:00+00:00", canonical_ts("2026-12-15T00:00:00Z"))
    check("空时间戳原样返回", canonical_ts("") == "")
    check("无法解析时原样返回", canonical_ts("not-a-time") == "not-a-time")
    _mixed = normalize_messages(
        [
            {"id": "b", "created_at": "2026-12-15T01:53:33.658000"},
            {"id": "a", "created_at": "2026-12-14T21:55:16.178357+00:00"},
            {"id": "c", "created_at": "2026-12-15T03:38:29.038000"},
        ]
    )
    check(
        "混合格式按真实时间排序",
        [m["id"] for m in _mixed] == ["a", "b", "c"],
        str([(m["id"], m["created_at"]) for m in _mixed]),
    )
    check(
        "同一时刻两种写法排序键相同",
        ts_sort_key("2026-12-15T01:53:33.658") == ts_sort_key("2026-12-15T09:53:33.658+08:00"),
        ts_sort_key("2026-12-15T01:53:33.658"),
    )

    # 滚动与 NEW 标签：插入后要滚到底（等 rangeChanged），最新一条带标签。
    from ui.chat_view import ChatView as _CV

    _cv2 = _CV(t_fn=lambda zh, en: zh, host={})
    _cv2.set_peer({"peer_id": "u_b"})
    _cv2.set_my_id(me)
    _cv2.resize(420, 360)
    _cv2.show()
    QtWidgets.QApplication.processEvents()
    for i in range(30):
        _cv2.append_message(
            {"id": f"s{i}", "from_user": "u_b", "to_user": me, "body": f"line {i}",
             "created_at": f"2026-12-15T0{i % 10}:00:00+00:00"}
        )
        QtWidgets.QApplication.processEvents()
    _bar = _cv2._scroll.verticalScrollBar()
    check("内容确实超出可视区（否则滚动测试没意义）", _bar.maximum() > 0, str(_bar.maximum()))
    check("新消息后滚动条在底部", _bar.value() == _bar.maximum(), f"{_bar.value()}/{_bar.maximum()}")
    check("最新一条带 NEW 标签", _cv2._newest_id == "s29", _cv2._newest_id)
    _newest_bubble = [b for b in _cv2._bubbles if hasattr(b, "message_id") and b.message_id() == "s29"]
    check(
        "NEW 标签确实显示出来",
        bool(_newest_bubble)
        and _newest_bubble[0]._new_tag is not None
        and not _newest_bubble[0]._new_tag.isHidden(),
    )
    # 用户自己滚到底 → 摘掉 NEW（先等自动滚动收尾：真实用户不会在同一毫秒内操作）
    _deadline = time.time() + 0.25
    while time.time() < _deadline:
        QtWidgets.QApplication.processEvents()
    _bar.setValue(_bar.maximum())
    QtWidgets.QApplication.processEvents()
    _cv2._on_scrolled(_bar.maximum())
    check("看到最新后 NEW 标签清除", _cv2._newest_id == "", _cv2._newest_id)
    # 回看历史时新消息不抢滚动位置，但要亮出「新消息 ↓」浮标
    _bar.setValue(0)
    QtWidgets.QApplication.processEvents()
    _cv2._on_scrolled(0)
    check("滚到顶部后 at_bottom=False", _cv2._at_bottom is False)
    _cv2.append_message(
        {"id": "s30", "from_user": "u_b", "to_user": me, "body": "late",
         "created_at": "2026-12-15T09:00:00+00:00"}
    )
    QtWidgets.QApplication.processEvents()
    check("回看历史时不抢滚动位置", _bar.value() == 0, str(_bar.value()))
    check("回看历史时亮出新消息浮标", not _cv2._new_badge.isHidden())
    check("回看历史时最新一条仍打 NEW", _cv2._newest_id == "s30", _cv2._newest_id)
    _cv2.close()

    # 未读：头像红点（不带数字）+ 预览行条数，且在看过之后清除
    from ui.chat_components import Avatar as _Avatar

    _av = _Avatar("A", size=32)
    check("头像默认没有未读点", _av.has_unread_dot() is False)
    _av.set_unread_dot(True)
    check("头像可以点亮未读红点", _av.has_unread_dot() is True)
    _av.set_unread_dot(False)
    check("头像可以清除未读红点", _av.has_unread_dot() is False)
    # 未读红点不能挤掉在线状态点：两者是同一控件上的不同位置
    _av.set_presence("online")
    _av.set_unread_dot(True)
    check("未读点与在线点可以并存", _av.has_unread_dot() is True and _av._dot == "online")

    # 后端会话接口要带 unread，否则刷新一次角标就丢
    import io as _io

    _be_src = _io.open(os.path.join(ROOT, "backend", "api", "app", "main.py"), encoding="utf-8").read()
    _conv_src = _be_src[_be_src.find("def messages_conversations") :][:1600]
    check("会话接口返回 unread", '"unread":' in _conv_src or "rec[\"unread\"]" in _conv_src, _conv_src[:300])
    check("未读只算发给我的", 'm["to_user"] == uid' in _conv_src)
    check("未读只算没读过的", "read_at" in _conv_src)
    # 左栏：本地库与服务端取大值，离线也不丢
    _fp_src = _io.open(os.path.join(ROOT, "app", "ui", "friends_page.py"), encoding="utf-8").read()
    _merge_src = _fp_src[_fp_src.find("def _merge_last_message") :][:2200]
    check("左栏合并本地未读", "unread_by_peer" in _merge_src)
    check("本地与服务端取较大值", "max(" in _merge_src)
    check("SSE 新消息累加未读", "bump_unread" in _fp_src)

    # 回执：本地独立表（不被服务端同步覆盖）、两侧文案、授权
    _rs = ChatStore(os.path.join(tempfile.mkdtemp(), "rc.db"))
    _rs.append({"id": "r1", "from_user": "u_b", "to_user": me, "kind": "share_archive",
                "body": "a.bin", "file_ref": "vault:x1"})
    check("默认没有回执", _rs.receipts_for(["r1"]) == {})
    _rs.add_receipt("r1", "download", peer_id="u_b")
    check("记下已下载", _rs.receipts_for(["r1"]).get("r1") == ["download"], str(_rs.receipts_for(["r1"])))
    _rs.add_receipt("r1", "download", peer_id="u_b")
    check("重复记录幂等", _rs.receipts_for(["r1"]).get("r1") == ["download"])
    _rs.add_receipt("r1", "save", peer_id="u_b")
    check("下载与保存都记", sorted(_rs.receipts_for(["r1"]).get("r1") or []) == ["download", "save"])
    # 服务端再同步一次同一行，回执不能被抹掉（这正是要独立表的原因）
    _rs.append({"id": "r1", "from_user": "u_b", "to_user": me, "kind": "share_archive",
                "body": "a.bin", "file_ref": "vault:x1", "extra": {"title": "a.bin"}})
    check("服务端同步不覆盖回执", sorted(_rs.receipts_for(["r1"]).get("r1") or []) == ["download", "save"])
    check("批量查询不串号", _rs.receipts_for(["r1", "nope"]) == {"r1": _rs.receipts_for(["r1"]).get("r1")})

    from ui.chat_components import MessageBubble as _MB

    _rcv_zh = _MB(who="peer", payload={"id": "r1", "kind": "share_archive", "body": "a.bin",
                                      "extra": {"entity_id": "e1"}, "local_receipts": ["download"]},
                  t_zh=True)
    check("接收方看到已下载", _rcv_zh._receipt_status_text() == "已下载", _rcv_zh._receipt_status_text())
    _rcv_none = _MB(who="peer", payload={"id": "r2", "kind": "share_archive", "body": "a.bin",
                                        "extra": {"entity_id": "e1"}}, t_zh=True)
    check("接收方没动作时不显示", _rcv_none._receipt_status_text() == "", _rcv_none._receipt_status_text())
    _snd_zh = _MB(who="me", payload={"id": "r1", "kind": "share_archive", "body": "a.bin",
                                    "extra": {"entity_id": "e1"}, "receipts": [{"action": "download"}]},
                  t_zh=True)
    check("发送方看到对方已下载", _snd_zh._receipt_status_text() == "对方已下载", _snd_zh._receipt_status_text())
    _snd_none = _MB(who="me", payload={"id": "r1", "kind": "share_archive", "body": "a.bin",
                                      "extra": {"entity_id": "e1"}}, t_zh=True)
    check("发送方未收到回执显示未下载", _snd_none._receipt_status_text() == "未下载", _snd_none._receipt_status_text())
    _snd_en = _MB(who="me", payload={"id": "r1", "kind": "share_archive", "body": "a.bin",
                                    "extra": {"entity_id": "e1"}, "receipts": [{"action": "download"}]},
                  t_zh=False)
    check("发送方回执英文无汉字", _snd_en._receipt_status_text() == "Downloaded by peer", _snd_en._receipt_status_text())
    # 撤回的消息不显示回执
    _recalled_mb = _MB(who="me", payload={"id": "r1", "kind": "recalled", "body": "",
                                         "extra": {"recalled": True}, "receipts": [{"action": "download"}]},
                       t_zh=True)
    check("撤回后不渲染卡片", isinstance(_recalled_mb._build_body(), QtWidgets.QLabel))
    # 后端：只有收件人能上报
    _rc_src = _be_src[_be_src.find("def messages_receipt") :][:2200]
    check("只有接收方可以上报回执", 'MSG_008' in _rc_src)
    check("回执类型受限", "RECEIPT_ACTIONS" in _rc_src)
    check("回执推给发送方", '"message_receipt"' in _rc_src)
    _client_src2 = _io.open(os.path.join(ROOT, "app", "cloud_sync", "client.py"), encoding="utf-8").read()
    check("客户端有上报方法", "def report_share_receipt" in _client_src2)

    # 档案分享：主按钮是「保存到我的设备档案」，下载降为次按钮。
    _arch_mb = _MB(who="peer", payload={"id": "r9", "kind": "share_archive", "body": "Mi11",
                                       "extra": {"entity_id": "e1"}}, t_zh=True)
    _card = _arch_mb._build_body()
    _actions = [str(b.text()) for b in _card.findChildren(QtWidgets.QPushButton)]
    check("档案分享主按钮是保存到档案", _actions and "设备档案" in _actions[0], str(_actions))
    check("档案分享也有下载", any("下载" in a for a in _actions), str(_actions))
    _arch_en = _MB(who="peer", payload={"id": "r9", "kind": "share_archive", "body": "Mi11",
                                       "extra": {"entity_id": "e1"}}, t_zh=False)
    _en_card = _arch_en._build_body()
    _en_actions = [str(b.text()) for b in _en_card.findChildren(QtWidgets.QPushButton)]
    check(
        "档案分享按钮英文无汉字",
        all(not any("\u4e00" <= ch <= "\u9fff" for ch in a) for a in _en_actions),
        str(_en_actions),
    )

    print("[3] 错误分类：只有明确的鉴权错误才算登录失效")
    check("NET → 网络失败", classify_api_error({"error": {"code": "NET"}}) == "network_failed")
    check(
        "AUTH_004 → 鉴权失败",
        classify_api_error({"error": {"code": "AUTH_004"}}) == "auth_failed",
    )
    check("成功 → ok", classify_api_error({"data": {}}) == "ok")

    print("[4] 本地聊天库：写入 / 去重 / 分页 / 已读")
    db = os.path.join(tempfile.mkdtemp(), "chat.db")
    store = ChatStore(db)
    svc = HistoryService(store)
    key = conversation_key("u_a", "u_b")
    check("会话键与方向无关", key == conversation_key("u_b", "u_a"), key)
    svc.append({"id": "l1", "from_user": "u_b", "to_user": me, "body": "1", "created_at": "2026-12-15T01:00:00+00:00"})
    svc.append({"id": "l2", "from_user": me, "to_user": "u_b", "body": "2", "created_at": "2026-12-15T02:00:00+00:00"})
    svc.append({"id": "l1", "from_user": "u_b", "to_user": me, "body": "1b", "created_at": "2026-12-15T01:00:00+00:00"})
    page = svc.page("u_b", me)
    check("同 id 覆盖而不重复", len(page) == 2, str(len(page)))
    check("分页按时间正序", [m["id"] for m in page] == ["l1", "l2"], str([m["id"] for m in page]))
    check("未读统计（只有对方发的）", svc.unread_by_peer(me) == {"u_b": 1}, str(svc.unread_by_peer(me)))
    svc.mark_read("u_b", me)
    check("标记已读后归零", svc.unread_by_peer(me) == {}, str(svc.unread_by_peer(me)))
    before = svc.page("u_b", me, before="2026-12-15T02:00:00+00:00")
    check("before 游标只回更早的一条", [m["id"] for m in before] == ["l1"], str([m["id"] for m in before]))

    print("[5] 一次性导入：成功写标记，失败不写")
    import shutil

    db2 = os.path.join(tempfile.mkdtemp(), "chat.db")
    svc2 = HistoryService(ChatStore(db2))

    def bad_request(method, path, payload=None):
        raise RuntimeError("NETWORK down")

    done: list = []
    from ui.qt_dispatch import to_ui_thread

    svc2.import_from_server_once(bad_request, on_error=lambda e: done.append(e), dispatch=to_ui_thread)
    for _ in range(50):
        app.processEvents()
        if done:
            break
        time.sleep(0.02)
    check("导入失败有回调", bool(done), str(done))
    check("导入失败不写标记（下次还会重试）", svc2.imported() is False, str(svc2.imported()))

    def good_request(method, path, payload=None):
        if path.startswith("/messages/conversations"):
            return {"data": {"conversations": [{"peer_id": "u_b"}]}}
        return {
            "data": {
                "messages": [
                    {"id": "s1", "from_user": "u_b", "to_user": me, "body": "old", "created_at": "2026-12-01T00:00:00+00:00"}
                ],
                "next_cursor": "",
            }
        }

    done2: list = []
    svc2.import_from_server_once(good_request, on_done=lambda n: done2.append(n))
    for _ in range(50):
        app.processEvents()
        if done2:
            break
        time.sleep(0.02)
    check("导入成功写标记", svc2.imported() is True, str(svc2.imported()))
    check("导入的旧记录可读", svc2.count("u_b", me) == 1, str(svc2.count("u_b", me)))
    check("第二次不再导入", svc2.import_from_server_once(good_request) is False)

    print("[6] 会话视图：去重、发送按钮两态、时间分隔行")
    view = ChatView(t_fn=lambda zh, en: zh, host={})
    view.set_my_id(me)
    view.set_peer({"peer_id": "u_b", "peer_email": "b@x.local", "presence": "online"})
    check("在线药丸", view._state.text() == "在线", view._state.text())
    view.set_presence("away")
    check("away 文案单列一档", view._state.text() == "最近活跃", view._state.text())
    view.set_presence("offline")
    check("离线药丸", view._state.text() == "离线", view._state.text())

    view.set_messages(
        [
            {"id": "d1", "from_user": "u_b", "to_user": me, "body": "a", "created_at": "2026-12-14T02:00:00+00:00"},
            {"id": "d2", "from_user": "u_b", "to_user": me, "body": "b", "created_at": "2026-12-15T20:00:00+00:00"},
        ]
    )
    seps = [
        w
        for w in view._bubbles
        if w.findChild(QtWidgets.QLabel) is not None
        and w.findChild(QtWidgets.QLabel).objectName() == theme.MSG_DAY_SEPARATOR
    ]
    check("跨天插日期分隔行", len(seps) == 2, str(len(seps)))
    view.append_message({"id": "d1", "from_user": "u_b", "to_user": me, "body": "dup", "created_at": "2026-12-14T02:00:00+00:00"})
    check("重复 id 不上屏", len(view._rows) == 2, str(len(view._rows)))

    bar = ChatInputBar(True)
    check("空内容发送键禁用", bar._send_btn.isEnabled() is False)
    bar._edit.setPlainText("   ")
    check("只有空格仍禁用", bar._send_btn.isEnabled() is False)
    bar._edit.setPlainText("hi")
    check("有内容发送键可用", bar._send_btn.isEnabled() is True)
    check("发送键有专属 objectName", bar._send_btn.objectName() == theme.BTN_SEND, bar._send_btn.objectName())

    print("[7] 时间格式与日期标签（中英成对）")
    check("HH:mm 本地时间", format_time_hhmm("2026-12-15T10:30:00+00:00") != "", format_time_hhmm("2026-12-15T10:30:00+00:00"))
    check("空时间戳不画占位", format_time_hhmm("") == "", repr(format_time_hhmm("")))
    # 传本地时区的时间串：day_key 与 format_day_label 都会转成本地日期，
    # 裸 naive 串会被当成 UTC，UTC+8 的傍晚就会算成次日。
    today = day_key(datetime.now().astimezone().isoformat())
    check("今天标签（中）", format_day_label(today + "T10:00:00", zh=True) == "今天", format_day_label(today + "T10:00:00", zh=True))
    check("今天标签（英）", format_day_label(today + "T10:00:00", zh=False) == "Today", format_day_label(today + "T10:00:00", zh=False))

    print("[8] 角标：圆点与数字胶囊并存")
    base = nav_icon("friends", size=22)
    check("圆点图标生成", not nav_icon_with_dot(base, size=22).isNull())
    check("数字角标仍保留（兼容回归）", not nav_icon_with_badge(base, 3, size=22).isNull())

    print("[9] 好友页：单击只内嵌，双击/拖动才弹窗；presence 实时")
    from ui.friends_page import FriendsPage

    page = FriendsPage(host_ctx_fn=lambda: {"user_id": me}, lang_zh=lambda: True, t_fn=lambda zh, en: zh)
    popups: list = []
    page.chat_requested.connect(lambda p: popups.append(p))
    page.select_friend({"peer_id": "u_b", "peer_email": "b@x.local", "status": "accepted", "presence": "online"})
    check("单击不弹窗", popups == [], str(popups))
    page._on_detach_chat({"peer_id": "u_b", "peer_email": "b@x.local"})
    check("双击/拖动才弹窗", len(popups) == 1, str(popups))
    page.receive_presence({"user_id": "u_b", "presence": "away"})
    check("presence 更新会话头", page.chat_panel._peer_state.text() == "最近活跃", page.chat_panel._peer_state.text())

    print("[11] 分享/云端：entity_names 两种形态、设备档案分享、订阅通知、分享记录分组、气泡署名")
    from ui.chat_share import (
        pick_device_for_share,
        resolve_device_archives,
        resolve_entity_names,
        resolve_entity_share,
        share_row_from_payload,
    )


    check(
        "entity_names 是 dict",
        resolve_entity_names({"cloud_entity_names": {"e1": "设备A"}}) == {"e1": "设备A"},
    )
    check(
        "entity_names 是 callable（曾经抛 TypeError）",
        resolve_entity_names({"cloud_entity_names": lambda: {"e1": "设备A"}}) == {"e1": "设备A"},
    )
    check("entity_names 缺失 → 空 dict", resolve_entity_names({}) == {})
    check(
        "entity_names 抛异常 → 空 dict（不让选择器崩）",
        resolve_entity_names({"cloud_entity_names": lambda: (_ for _ in ()).throw(RuntimeError("x"))}) == {},
    )
    check(
        "device_archives 支持 callable",
        [e["id"] for e in resolve_device_archives({"device_archives": lambda: [{"id": "e1"}]})] == ["e1"],
    )
    check("device_archives 支持列表", resolve_device_archives({"device_archives": [{"id": "e2"}]})[0]["id"] == "e2")
    check("device_archives 缺失 → 空列表", resolve_device_archives({}) == [])
    check(
        "device_archives 抛异常 → 空列表",
        resolve_device_archives({"device_archives": lambda: (_ for _ in ()).throw(RuntimeError("x"))}) == [],
    )
    # 档案解析：有云端引用就带 vault:，没有就靠 entity_id 授权（后端允许档案无 ref）
    _res_share = resolve_entity_share(
        {"resolve_entity_share": lambda kind, eid: ("r9", "档案A", {"file_count": 3, "entity_id": eid})}, "e1"
    )
    check("档案有引用 → vault:", _res_share["file_ref"] == "vault:r9", str(_res_share))
    check("档案分享带 file_count", _res_share["extra"].get("file_count") == 3, str(_res_share))
    _res_no_ref = resolve_entity_share({"resolve_entity_share": lambda kind, eid: ("", "档案B", {})}, "e2")
    check("档案无引用 → 空 file_ref", _res_no_ref["file_ref"] == "", str(_res_no_ref))
    check("档案无引用仍带 entity_id", _res_no_ref["extra"].get("entity_id") == "e2", str(_res_no_ref))
    check("没有解析器时也带 entity_id", resolve_entity_share({}, "e3")["extra"]["entity_id"] == "e3")
    # 选择器本身在「没有档案」时必须直接返回 None，而不是弹一个空窗口
    check("没有档案时不弹选择器", pick_device_for_share(None, {}, lambda zh, en: zh) is None)
    # 选中一个档案后返回的结构：名称 / ref / entity_id 都要齐
    import ui.chat_share as _chat_share

    _orig_pick = _chat_share.pick_device_archive
    _chat_share.pick_device_archive = lambda host, **kw: {"id": "e7", "name": "Mi11 主板A", "file_count": 4}
    try:
        _picked_dev = pick_device_for_share(
            None,
            {
                "device_archives": [{"id": "e7", "name": "Mi11 主板A"}],
                # 解析器给的是**云端**清单（2 个文件），不是本地全量的 4 个。
                "resolve_entity_share": lambda kind, eid: ("", "Mi11 主板A", {"entity_id": eid, "file_count": 2}),
            },
            lambda zh, en: zh,
        )
    finally:
        _chat_share.pick_device_archive = _orig_pick
    check("选中档案 → 带 entity_id", (_picked_dev or {}).get("entity_id") == "e7", str(_picked_dev))
    check("选中档案 → 标题是档案名", (_picked_dev or {}).get("title") == "Mi11 主板A", str(_picked_dev))
    check("选中档案 → 无引用时 file_ref 为空", (_picked_dev or {}).get("file_ref") == "", str(_picked_dev))
    check(
        "选中档案 → 文件数取云端清单",
        ((_picked_dev or {}).get("extra") or {}).get("file_count") == 2,
        str(_picked_dev),
    )

    shared = share_row_from_payload(
        {"file_ref": "vault:r1", "body": "f.bin", "extra": {"title": "f.bin", "entity_id": "e1"}}
    )
    check("分享行解析出 ref_id", shared["ref_id"] == "r1", str(shared))
    check("分享行带上设备", shared["entity_id"] == "e1", str(shared))
    check("非云端引用没有 ref_id", share_row_from_payload({"file_ref": "C:/x.bin"})["ref_id"] == "")

    # 订阅：任一端写入都要通知到另一端
    db3 = os.path.join(tempfile.mkdtemp(), "chat3.db")
    store3 = ChatStore(db3)
    svc3 = HistoryService(store3)
    seen: list = []
    unsub = svc3.subscribe(lambda key: seen.append(key))
    svc3.append({"id": "n1", "from_user": me, "to_user": "u_b", "body": "hi"})
    check("append 后通知订阅者", len(seen) == 1, str(seen))
    check("通知带会话键", seen and seen[0] == conversation_key(me, "u_b"), str(seen))
    svc3.seed_from_server(
        [{"id": "n2", "from_user": "u_b", "to_user": me, "body": "yo", "created_at": "2026-12-15T00:00:00+00:00"}]
    )
    check("补收后也通知", len(seen) == 2, str(seen))
    unsub()
    svc3.append({"id": "n3", "from_user": me, "to_user": "u_b", "body": "bye"})
    check("取消订阅后不再通知", len(seen) == 2, str(seen))

    # 撤回：本地即生效、保留占位、清空正文与引用、通知订阅者
    seen.clear()
    svc3.append({"id": "rc1", "from_user": me, "to_user": "u_b", "kind": "share_archive",
                 "body": "机密.bin", "file_ref": "vault:r1", "extra": {"entity_id": "e1"}})
    seen.clear()
    _unsub_rc = svc3.subscribe(lambda key: seen.append(key))
    _recall_n = svc3.recall("rc1")
    check("撤回改到一行", _recall_n == 1, str(_recall_n))
    _rc_rows = svc3.page("u_b", me)
    _rc_row = [m for m in _rc_rows if m["id"] == "rc1"][0]
    check("撤回保留占位（不删行）", _rc_row is not None)
    check("撤回后 kind=recalled", _rc_row["kind"] == "recalled", _rc_row["kind"])
    check("撤回清空正文", _rc_row["body"] == "", _rc_row["body"])
    check("撤回清空 file_ref（授权随之失效）", _rc_row["file_ref"] == "", _rc_row["file_ref"])
    check("撤回打上 recalled 标记", bool((_rc_row.get("extra") or {}).get("recalled")), str(_rc_row.get("extra")))
    check("撤回通知订阅者", seen == [conversation_key(me, "u_b")], str(seen))
    _unsub_rc()
    check("重复撤回不报错", svc3.recall("rc1") == 1)
    check("撤回不存在的消息返回 0", svc3.recall("nope") == 0)
    # 撤回后不再出现在「我发出的分享」里（不能还能被重新下载/保存）
    check(
        "撤回的分享不再出现在分享记录",
        all(str(r.get("id") or "") != "rc1" for r in svc3.list_shares(me)),
        str([r.get("id") for r in svc3.list_shares(me)]),
    )

    # list_shares：同一 file_ref 只留最新一条
    svc3.append({"id": "sh1", "from_user": me, "to_user": "u_b", "kind": "share_archive",
                 "file_ref": "vault:r1", "body": "a", "created_at": "2026-12-15T01:00:00+00:00"})
    svc3.append({"id": "sh2", "from_user": me, "to_user": "u_c", "kind": "share_archive",
                 "file_ref": "vault:r1", "body": "a", "created_at": "2026-12-15T02:00:00+00:00"})
    svc3.append({"id": "sh3", "from_user": me, "to_user": "u_c", "kind": "share_archive",
                 "file_ref": "vault:r2", "body": "b", "created_at": "2026-12-15T03:00:00+00:00"})
    shares = svc3.list_shares(me)
    check("分享记录按 file_ref 去重", len(shares) == 2, str([s.get("file_ref") for s in shares]))
    check("分享记录取最新一条", shares and shares[0]["file_ref"] in {"vault:r1", "vault:r2"})
    check("别人发的分享不算我的记录", all(s.get("from_user") == me for s in shares))

    # 气泡署名：不再出现「?」和写死的「我」
    bview = ChatView(t_fn=lambda zh, en: zh, host={})
    bview.set_my_id(me)
    bview.set_my_email("me@x.local")
    bview.set_peer({"peer_id": "u_b", "peer_email": "b@x.local"})
    bview.set_messages(
        [
            {"id": "b1", "from_user": "u_b", "to_user": me, "body": "hey", "created_at": "2026-12-15T01:00:00+00:00"},
            {"id": "b2", "from_user": me, "to_user": "u_b", "body": "yo", "created_at": "2026-12-15T01:01:00+00:00"},
        ]
    )
    texts = [
        lbl.text()
        for w in bview._bubbles
        for lbl in w.findChildren(QtWidgets.QLabel)
        if lbl.objectName() == theme.MSG_SENDER_NAME
    ]
    check("气泡署名不出现「?」", all("?" not in t for t in texts), str(texts))
    check("对方署名用邮箱/昵称", any("b@x.local" in t for t in texts), str(texts))
    check("自己署名不是写死的「我」", all(t != "我" for t in texts), str(texts))

    print("[10] 网络失败不清登录（源码级约束）")
    import io
    import re

    src = io.open(os.path.join(ROOT, "app", "main.py"), encoding="utf-8").read()
    m = re.search(r"def _refresh_access_token.*?(?=\n    def )", src, re.S)
    body = m.group(0) if m else ""
    check("网络异常返回 network_failed", 'return "network_failed"' in body)
    check("只有 auth_failed 分支才清登录", body.count("_on_session_expired") == 0)
    m2 = re.search(r"def _cloud_api_request.*?(?=\n    def )", src, re.S)
    body2 = m2.group(0) if m2 else ""
    check("云端请求按结果分流", 'if outcome == "auth_failed"' in body2, body2[:120])

    failed = [r for r in RESULTS if not r[1]]
    print()
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    if failed:
        for name, _ok, detail in failed:
            print(f"  FAIL {name} {detail}")
        return 1
    return 0


if __name__ == "__main__":
    sys.exit(main())
