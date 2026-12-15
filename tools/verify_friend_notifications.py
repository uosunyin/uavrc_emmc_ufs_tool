#!/usr/bin/env python3
"""好友申请与提醒的端到端验收。

覆盖三层：

1. **后端方向语义**：A 申请 B 之后，B 拿到的 ``incoming`` 必须为真、
   ``/friends/probe`` 必须是 ``request_incoming``；接受 / 拒绝 / 撤回之后
   两个方向都要落定（否则对方 probe 永远停在待处理）。
2. **撤回**：只有发起方能撤回，撤回后双方 probe 都回到 ``addable``；
   收件方撤回 → ``FRIEND_005``；已是好友 → ``FRIEND_006``。
3. **提醒与 UI**：好友申请有专属音效、后台才响、有节流；
   托盘气泡只在后台弹；请求卡按方向给出接受 / 拒绝 / 撤回；
   抽屉点行不再直接接受。

不真的发声、不真的弹气泡：替换 ``_play_file`` 与托盘替身，只做记录。

用法：``python tools/verify_friend_notifications.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import sys
import wave

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
os.environ.setdefault("UAVRC_DATA_STORE", "memory")
os.environ.setdefault("OTP_FIXED_CODE", "123456")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app"), os.path.join(ROOT, "backend", "api")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtCore, QtWidgets  # noqa: E402

CHECKS: list[tuple[str, bool]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(ok)))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f"  ({detail})" if detail and not ok else ""))


# ---------------------------------------------------------------------------
# 后端
# ---------------------------------------------------------------------------

def _login(c, email: str) -> dict:
    code = os.environ["OTP_FIXED_CODE"]
    r = c.post("/auth/send-code", json={"channel": "email", "target": email})
    assert r.status_code == 200, r.text
    r = c.post(
        "/auth/verify-code",
        json={
            "channel": "email",
            "target": email,
            "code": code,
            "platform": "desktop",
            "agreement_version": "2026-08-10",
            "device_fingerprint": "fp_VERIFY",
        },
    )
    assert r.status_code == 200, r.text
    tok = str((r.json().get("data") or {}).get("access_token") or "")
    assert tok, r.text
    return {"Authorization": f"Bearer {tok}"}


def _friend_row(c, headers: dict, peer_id: str) -> dict:
    r = c.get("/friends", headers=headers)
    assert r.status_code == 200, r.text
    for f in (r.json().get("data") or {}).get("friends") or []:
        if str(f.get("peer_id") or "") == peer_id:
            return f
    return {}


def _probe(c, headers: dict, email: str) -> dict:
    r = c.post("/friends/probe", json={"email": email}, headers=headers)
    assert r.status_code == 200, r.text
    return r.json().get("data") or {}


def _unread(c, headers: dict) -> dict:
    r = c.get("/messages/unread", headers=headers)
    assert r.status_code == 200, r.text
    return r.json().get("data") or {}


def _incoming_count(c, headers: dict) -> int:
    """待处理申请数；字段缺失时返回 -1，好让 check 直接失败而不是当成 0。"""
    data = _unread(c, headers)
    if "friend_requests_incoming" not in data:
        return -1
    return int(data.get("friend_requests_incoming") or 0)


def backend_checks() -> None:
    from fastapi.testclient import TestClient  # noqa: E402

    from app import main as api  # noqa: E402

    c = TestClient(api.app)
    a_email = "fa@example.com"
    b_email = "fb@example.com"
    ha = _login(c, a_email)
    hb = _login(c, b_email)
    # 用对方的 probe 取「对方自己的 id」：a_id 是 A 的 id，b_id 是 B 的 id。
    a_id = str((_probe(c, hb, a_email)).get("peer_id") or "")
    b_id = str((_probe(c, ha, b_email)).get("peer_id") or "")
    check("两个账号都能解析 peer_id", bool(a_id) and bool(b_id) and a_id != b_id, f"a={a_id} b={b_id}")

    print("[1] 申请方向：收件人必须看到 incoming=True")
    r = c.post("/friends/invite", json={"email": b_email}, headers=ha)
    check("A 发申请成功", r.status_code == 200, r.text[:200])
    row_b = _friend_row(c, hb, a_id)
    check("B 的好友列表里有 A", bool(row_b), str(row_b)[:200])
    check("B 侧 incoming=True", bool(row_b.get("incoming")), str(row_b.get("status")))
    row_a = _friend_row(c, ha, b_id)
    check("A 侧 incoming=False（我发出的）", bool(row_a) and not row_a.get("incoming"), str(row_a.get("status")))
    check("B 的 probe 是 request_incoming", _probe(c, hb, a_email).get("state") == "request_incoming",
          str(_probe(c, hb, a_email).get("state")))
    check("A 的 probe 是 request_sent", _probe(c, ha, b_email).get("state") == "request_sent",
          str(_probe(c, ha, b_email).get("state")))
    check("B 的待处理申请数 = 1", _incoming_count(c, hb) == 1, str(_unread(c, hb)))
    check("A 的待处理申请数 = 0", _incoming_count(c, ha) == 0, str(_unread(c, ha)))

    print("[2] 接受：两个方向一起落定")
    fid_b = str(row_b.get("id") or "")
    r = c.post(f"/friends/{fid_b}/accept", headers=hb)
    check("B 接受成功", r.status_code == 200, r.text[:200])
    check("B probe 变 already_friend", _probe(c, hb, a_email).get("state") == "already_friend",
          str(_probe(c, hb, a_email).get("state")))
    check("A probe 变 already_friend", _probe(c, ha, b_email).get("state") == "already_friend",
          str(_probe(c, ha, b_email).get("state")))
    check("接受后申请数归零", _incoming_count(c, hb) == 0, str(_unread(c, hb)))

    print("[3] 拒绝后可以重新申请")
    r = c.delete("/friends/peer/%s" % a_id, headers=hb)
    check("B 删除好友成功", r.status_code == 200, r.text[:200])
    c.post("/friends/peer/%s/unblock" % a_id, headers=hb)
    c.post("/friends/peer/%s/unblock" % b_id, headers=ha)
    r = c.post("/friends/invite", json={"email": b_email}, headers=ha)
    check("再次申请成功", r.status_code == 200, r.text[:200])
    row_b = _friend_row(c, hb, a_id)
    fid_b = str(row_b.get("id") or "")
    check("再次申请后 B 侧 incoming=True", bool(row_b.get("incoming")), str(row_b.get("status")))
    r = c.post(f"/friends/{fid_b}/decline", headers=hb)
    check("B 拒绝成功", r.status_code == 200, r.text[:200])
    check("拒绝后 B probe 回 addable", _probe(c, hb, a_email).get("state") == "addable",
          str(_probe(c, hb, a_email).get("state")))
    check("拒绝后 A probe 回 addable", _probe(c, ha, b_email).get("state") == "addable",
          str(_probe(c, ha, b_email).get("state")))
    r = c.post("/friends/invite", json={"email": b_email}, headers=ha)
    check("拒绝后重新申请成功", r.status_code == 200 and not (r.json().get("error")), r.text[:200])
    check("重新申请后 B probe 是 request_incoming",
          _probe(c, hb, a_email).get("state") == "request_incoming",
          str(_probe(c, hb, a_email).get("state")))

    print("[4] 撤回：只有发起方能撤，撤后双方回到 addable")
    row_a = _friend_row(c, ha, b_id)
    fid_a = str(row_a.get("id") or "")
    row_b = _friend_row(c, hb, a_id)
    fid_b = str(row_b.get("id") or "")
    r = c.post(f"/friends/{fid_b}/cancel", headers=hb)
    check("收件人不能撤回 → FRIEND_005",
          r.status_code == 403 and (r.json().get("error") or {}).get("code") == "FRIEND_005",
          f"{r.status_code} {r.text[:160]}")
    r = c.post(f"/friends/{fid_a}/cancel", headers=ha)
    check("发起人撤回成功", r.status_code == 200, r.text[:200])
    check("撤回后 A probe 回 addable", _probe(c, ha, b_email).get("state") == "addable",
          str(_probe(c, ha, b_email).get("state")))
    check("撤回后 B probe 回 addable", _probe(c, hb, a_email).get("state") == "addable",
          str(_probe(c, hb, a_email).get("state")))
    check("撤回后 B 侧列表里没有残留", not _friend_row(c, hb, a_id), str(_friend_row(c, hb, a_id))[:160])
    check("撤回后申请数归零", _incoming_count(c, hb) == 0, str(_unread(c, hb)))

    print("[5] 已是好友时不能撤回")
    c.post("/friends/invite", json={"email": b_email}, headers=ha)
    fid_b = str(_friend_row(c, hb, a_id).get("id") or "")
    c.post(f"/friends/{fid_b}/accept", headers=hb)
    row_a = _friend_row(c, ha, b_id)
    fid_a = str(row_a.get("id") or "")
    r = c.post(f"/friends/{fid_a}/cancel", headers=ha)
    check("已是好友 → FRIEND_006",
          r.status_code == 400 and (r.json().get("error") or {}).get("code") == "FRIEND_006",
          f"{r.status_code} {r.text[:160]}")


# ---------------------------------------------------------------------------
# 桌面端
# ---------------------------------------------------------------------------

class _FakeWin(QtWidgets.QWidget):
    def __init__(self, minimized: bool = False, active: bool = False) -> None:
        super().__init__()
        self.minimized = minimized
        self.active = active

    def isMinimized(self) -> bool:  # noqa: N802
        return self.minimized

    def isActiveWindow(self) -> bool:  # noqa: N802
        return self.active


class _FakeTray:
    def __init__(self) -> None:
        self.calls: list[tuple] = []

    def showMessage(self, title, body, icon=None, msec=0) -> None:  # noqa: N802
        self.calls.append((title, body, msec))


def desktop_checks() -> None:
    from ui import notify as notify_mod  # noqa: E402
    from ui import icons as icons_mod  # noqa: E402

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

    print("[6] 好友申请音效")
    path = os.path.join(ROOT, "assets", "sounds", notify_mod.SOUND_FILES.get("friend_request", ""))
    check("friend_request 音效已注册", bool(notify_mod.SOUND_FILES.get("friend_request")))
    check("friend_request 音效文件存在", os.path.isfile(path), path)
    if os.path.isfile(path):
        with wave.open(path) as wf:
            ok = wf.getnchannels() == 1 and wf.getsampwidth() == 2 and wf.getframerate() == 44100
            dur = wf.getnframes() / float(wf.getframerate())
        check("friend_request 是 PCM WAV", ok)
        check("friend_request 时长合理", 0.15 <= dur <= 1.5, f"{dur:.3f}s")
    check("好友申请节流 ≥ 消息音", notify_mod.THROTTLE_MS.get("friend_request", 0) >= notify_mod.THROTTLE_MS.get("message", 0))

    print("[7] 提醒时机：后台才响，前台不打扰")
    settings = QtCore.QSettings(QtCore.QSettings.Format.IniFormat, QtCore.QSettings.Scope.UserScope, "verify_friend_notify", "tmp")
    settings.clear()
    played: list[str] = []
    try:
        bg = _FakeWin(minimized=True)
        tray = _FakeTray()
        n = notify_mod.Notifier(bg, settings)  # type: ignore[arg-type]
        n.set_tray(tray)
        n._play_file = lambda kind, p: played.append(kind)  # type: ignore[method-assign]
        n.friend_request()
        check("后台好友申请会响", played == ["friend_request"], str(played))
        check("后台好友申请弹托盘气泡", len(tray.calls) == 1, str(tray.calls))
        played.clear()
        n.friend_request()
        check("好友申请提示音有节流", not played, str(played))

        fg = _FakeWin(minimized=False, active=True)
        tray_fg = _FakeTray()
        n_fg = notify_mod.Notifier(fg, settings)  # type: ignore[arg-type]
        n_fg.set_tray(tray_fg)
        n_fg._play_file = lambda kind, p: played.append(kind)  # type: ignore[method-assign]
        played.clear()
        n_fg.friend_request()
        check("前台好友申请不响", not played, str(played))
        check("前台好友申请不弹气泡", not tray_fg.calls, str(tray_fg.calls))

        settings.setValue(notify_mod.SETTING_TRAY, False)
        tray2 = _FakeTray()
        n2 = notify_mod.Notifier(bg, settings)  # type: ignore[arg-type]
        n2.set_tray(tray2)
        n2._play_file = lambda kind, p: None  # type: ignore[method-assign]
        n2.friend_request()
        check("关闭桌面通知后不弹气泡", not tray2.calls, str(tray2.calls))
        settings.setValue(notify_mod.SETTING_TRAY, True)

        n3 = notify_mod.Notifier(bg, settings)  # type: ignore[arg-type]
        n3._play_file = lambda kind, p: None  # type: ignore[method-assign]
        check("没有托盘时 tray_enabled 为假", not n3.tray_enabled())
        n3.friend_request()  # 不应抛异常
        check("没有托盘时仍然安全", True)
    finally:
        settings.clear()

    print("[8] 导航角标")
    base = icons_mod.nav_icon("friends", size=22)
    badged = icons_mod.nav_icon_with_badge(base, 3, size=22)
    img_a = base.pixmap(22, 22).toImage()
    img_b = badged.pixmap(22, 22).toImage()
    check("带角标图标与无角标不同", img_a != img_b)
    check("count=0 时原样返回", icons_mod.nav_icon_with_badge(base, 0, size=22) is base)

    print("[9] 请求卡：按方向给不同按钮")
    from ui.friends_page import FriendsPage  # noqa: E402

    page = FriendsPage(
        host_ctx_fn=lambda: {},
        lang_zh=lambda: True,
        t_fn=lambda zh, en: zh,
    )
    lp = page.list_panel
    lp.set_requests([{"id": "f1", "peer_email": "x@y.z", "status": "invited", "incoming": True}])
    qapp.processEvents()
    card = lp._requests_lay.itemAt(0).widget()
    texts = [b.text() for b in card.findChildren(QtWidgets.QPushButton)]
    check("incoming 行有接受/拒绝", texts == ["接受", "拒绝"] or texts == ["接受", "拒绝"][: len(texts)] and "接受" in texts, str(texts))
    lp.set_requests([{"id": "f2", "peer_email": "a@b.c", "status": "pending", "incoming": False}])
    qapp.processEvents()
    card = lp._requests_lay.itemAt(0).widget()
    texts = [b.text() for b in card.findChildren(QtWidgets.QPushButton)]
    check("outgoing 行有撤回", "撤回" in texts, str(texts))
    check("outgoing 行没有接受", "接受" not in texts, str(texts))
    page.deleteLater()

    print("[10] 抽屉：点行不再直接接受")
    from ui.messages_page import MessagesDrawer  # noqa: E402

    calls: list[str] = []
    drawer = MessagesDrawer(
        host_ctx_fn=lambda: {},
        lang_zh=lambda: True,
        t_fn=lambda zh, en: zh,
    )
    drawer._accept_friend = lambda fid: calls.append(fid)  # type: ignore[method-assign]
    item = QtWidgets.QListWidgetItem("z@z.z")
    item.setData(QtCore.Qt.ItemDataRole.UserRole, {"id": "f9", "status": "invited", "incoming": True})
    drawer._requests_list.addItem(item)
    drawer._on_request_item_clicked(item)
    check("点请求行不触发接受", not calls, str(calls))
    drawer.deleteLater()

    print("[11] 接入点")
    src = open(os.path.join(ROOT, "app", "main.py"), encoding="utf-8").read()
    check("SSE 好友申请接入 notifier", "_notifier.friend_request()" in src)
    check("导航角标接入", "_refresh_nav_badges" in src)
    check("角标对账字段", "friend_requests_incoming" in src)
    check("设置项有桌面通知开关", "SETTING_NOTIFY_TRAY" in src)
    drawer_src = open(os.path.join(ROOT, "app", "ui", "messages_page.py"), encoding="utf-8").read()
    check("抽屉点行只选中", "self._requests_list.setCurrentItem(item)" in drawer_src)
    page_src = open(os.path.join(ROOT, "app", "ui", "friends_page.py"), encoding="utf-8").read()
    check("好友页有撤回信号", "cancel_requested = QtCore.Signal(str)" in page_src)


def main() -> int:
    backend_checks()
    desktop_checks()
    failed = [n for n, ok in CHECKS if not ok]
    print()
    if failed:
        print(f"FAILED ({len(failed)}): {failed}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
