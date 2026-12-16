"""好友三栏与分享链路的桌面端验收（离屏，跑在真实 FriendsPage 上）。

覆盖四类约束，都是本轮改造引入、以后容易被改坏的：

1. **三栏几何**：左 264 / 中自适应（最小 360）/ 右 240，栏间是 1px 竖线；
2. **间距档位**：`setSpacing` / `contentsMargins` 只出现 4 / 8 / 12 / 16；
3. **按钮规范**：页内每个 QPushButton 的 objectName 都能在 `app.qss` 找到；
4. **中英往返**：`zh → en → zh` 后三栏宽度与行高不变，英文模式无汉字残留。

分享链接的六种状态由 `tools/check_share_links.py`（后端 TestClient）负责，这里只验桌面侧。

用法：``python tools/verify_friends_share.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import io
import os
import re
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtCore, QtWidgets  # noqa: E402

from ui import theme  # noqa: E402
from ui.friends_page import (  # noqa: E402
    CHAT_MIN_W,
    GAP_LG,
    GAP_MD,
    GAP_SM,
    GAP_XS,
    LEFT_PANE_W,
    RIGHT_PANE_W,
    ROW_H,
    FriendsPage,
)
from ui import friends_page as friends_mod  # noqa: E402

RESULTS: list = []
ALLOWED_GAPS = {GAP_XS, GAP_SM, GAP_MD, GAP_LG}


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail and not ok else ""))


def has_han(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def _qss_object_names() -> set:
    """从 app.qss 抽出所有 `#xxx` 选择器名，用于校验按钮/容器都有样式。"""
    path = os.path.join(ROOT, "app", "ui", "app.qss")
    with io.open(path, encoding="utf-8") as f:
        css = f.read()
    return set(re.findall(r"#([A-Za-z][A-Za-z0-9_]*)", css))


def make_page(zh: bool = True) -> FriendsPage:
    lang = {"zh": zh}
    return FriendsPage(
        host_ctx_fn=lambda: {},
        lang_zh=lambda: lang["zh"],
        t_fn=lambda zh_s, en_s: zh_s if lang["zh"] else en_s,
        parent=None,
    )


def pane_widths(page: FriendsPage) -> tuple:
    return (page.list_panel.width(), page.chat_panel.width(), page.detail_panel.width())


def main() -> int:
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    qss_names = _qss_object_names()
    # 右栏开关现在是持久化的：几何段需要有右栏，先临时打开，末尾原样恢复。
    _settings = QtCore.QSettings("EMMC_UFS_TOOL", "MVP")
    _saved_detail = _settings.value("ui/friends_detail_open", None)
    _settings.setValue("ui/friends_detail_open", True)

    print("[1] 三栏几何：264 / 自适应 / 240，栏间 1px 竖线")
    page = make_page(True)
    page.resize(1180, 760)
    page.show()
    qapp.processEvents()

    split = page._splitter
    splits = [split.widget(i) for i in range(split.count())]
    dividers = [w for w in splits if w is not None and w.objectName() == theme.FRIEND_PANE_DIVIDER]
    check("三栏之间有 2 条 1px 竖线", len(dividers) == 2, f"found={len(dividers)}")
    check("竖线宽 1px", all(d.width() == 1 for d in dividers), str([d.width() for d in dividers]))

    # 详情栏内的「横线」以前也是 1px 宽的竖条（几乎不可见）：必须是真的水平 1px、横向铺开。
    _detail = friends_mod._FriendDetailPanel(t_fn=lambda zh, en: zh)
    _detail.resize(RIGHT_PANE_W, 600)
    _detail.show()
    qapp.processEvents()
    h_dividers = [
        w
        for w in _detail.findChildren(QtWidgets.QFrame, theme.FRIEND_PANE_DIVIDER)
        if str(w.property("orient") or "") == "h"
    ]
    check("详情栏有横向分隔线", len(h_dividers) >= 3, f"found={len(h_dividers)}")
    check("横向分隔线高 1px", all(h.height() == 1 for h in h_dividers), str([h.height() for h in h_dividers]))
    check(
        "横向分隔线横向铺满（不是 1px 竖条）",
        all(h.width() > 100 for h in h_dividers),
        str([h.width() for h in h_dividers]),
    )
    _detail.close()

    left_w, mid_w, right_w = pane_widths(page)
    check("左栏 264px", left_w == LEFT_PANE_W, f"w={left_w}")
    check("右栏 240px", right_w == RIGHT_PANE_W, f"w={right_w}")
    check("中栏 >= 最小 360px", mid_w >= CHAT_MIN_W, f"w={mid_w}")
    check("中栏吃掉剩余宽度", mid_w > left_w and mid_w > right_w, f"mid={mid_w}")

    print("[2] 会话行高 56 / 折叠右栏后中栏变宽")
    row = page.list_panel.findChild(QtWidgets.QFrame, theme.FRIEND_ROW)
    if row is None:
        page.list_panel.set_friends(
            [{"peer_id": "u_a", "peer_email": "a@x.local", "status": "accepted"}]
        )
        qapp.processEvents()
        row = page.list_panel.findChild(QtWidgets.QFrame, theme.FRIEND_ROW)
    check("会话行高度 56px", row is not None and row.height() == ROW_H,
          f"h={row.height() if row is not None else 'none'}")

    print("[2b] 未选好友时右栏收起，选中后才出现")
    check("未选好友时右栏不可见", page.detail_panel.isHidden())
    page.select_friend({"peer_id": "u_a", "peer_email": "a@x.local", "status": "accepted"})
    qapp.processEvents()
    check("选中好友后右栏出现", page.detail_panel.isVisible())

    before_mid = page.chat_panel.width()
    page.toggle_detail()
    qapp.processEvents()
    after_mid = page.chat_panel.width()
    check("折叠右栏后中栏变宽", after_mid > before_mid, f"{before_mid} → {after_mid}")
    check("折叠后右栏不可见", page.detail_panel.isHidden())
    page.toggle_detail()
    qapp.processEvents()
    check("再展开右栏宽度还原", page.detail_panel.width() == RIGHT_PANE_W,
          f"w={page.detail_panel.width()}")

    print("[2c] 右栏开关写入 QSettings，重启后按上次状态还原")
    check("展开后设置值为 True",
          str(_settings.value("ui/friends_detail_open", "")).lower() in ("1", "true", "yes", "on"),
          str(_settings.value("ui/friends_detail_open", "")))
    page.toggle_detail()
    qapp.processEvents()
    check("再次收起后设置值为 False",
          str(_settings.value("ui/friends_detail_open", "")).lower() in ("0", "false", "no", "off"),
          str(_settings.value("ui/friends_detail_open", "")))
    _reopened = make_page(True)
    check("新实例沿用上次的收起状态", _reopened._detail_open is False)
    _reopened.deleteLater()
    page.toggle_detail()
    qapp.processEvents()

    print("[3] 间距档位：只用 4 / 8 / 12 / 16")
    # QStackedWidget / QScrollArea 内部容器是 Qt 自带布局（margin 9 / spacing 6），
    # 不归本页控制，跳过；其余容器一律按四档校验。
    skip_types = (
        QtWidgets.QStackedWidget,
        QtWidgets.QScrollArea,
        QtWidgets.QTableWidget,
        QtWidgets.QAbstractScrollArea,
    )
    bad_gaps = []
    for w in page.findChildren(QtWidgets.QWidget):
        if isinstance(w, skip_types):
            continue
        if w.objectName() in ("qt_scrollarea_viewport", "qt_scrollarea_hcontainer", "qt_scrollarea_vcontainer"):
            continue
        lay = w.layout()
        if lay is None:
            continue
        sp = lay.spacing() if hasattr(lay, "spacing") else -1
        if sp > 0 and sp not in ALLOWED_GAPS:
            bad_gaps.append(f"{type(w).__name__}#{w.objectName() or '?'}.spacing={sp}")
        try:
            m = lay.contentsMargins()
        except Exception:
            continue
        for side, val in (("l", m.left()), ("t", m.top()), ("r", m.right()), ("b", m.bottom())):
            if val == 0 or val == 32:
                continue  # 0 = 紧贴；32 = 空态专用上下留白
            if val not in ALLOWED_GAPS:
                bad_gaps.append(f"{type(w).__name__}#{w.objectName() or '?'}.{side}={val}")
    check("无越档间距", not bad_gaps, "; ".join(bad_gaps[:8]))

    print("[4] 按钮规范：objectName 都在 app.qss 里")
    allowed_btn = {
        theme.BTN_PRIMARY,
        theme.BTN_GHOST,
        theme.BTN_DANGER_OUTLINE,
        theme.DANGER_TEXT_BTN,
        theme.SEG_TAB,
        theme.FRIEND_UNREAD_BADGE,
    }
    stray = []
    for btn in page.findChildren(QtWidgets.QPushButton):
        name = btn.objectName()
        if name in allowed_btn:
            continue
        if name and name in qss_names:
            continue
        stray.append(f"{name or '<空>'}:{btn.text()[:12]}")
    check("按钮全部走规范 objectName", not stray, "; ".join(stray[:8]))

    stray_qss = [n for n in allowed_btn if n not in qss_names]
    check("规范 objectName 在 app.qss 有定义", not stray_qss, str(stray_qss))

    print("[5] 分段：好友 / 云端数据往返")
    page._on_tab_changed(FriendsPage.TAB_CLOUD)
    qapp.processEvents()
    check("切到云端数据用云端面板", page._stack.currentWidget() is page.cloud_panel)
    page._on_tab_changed(FriendsPage.TAB_FRIENDS)
    qapp.processEvents()
    check("切回好友用三栏卡片", page._stack.currentWidget() is page._friends_card)

    print("[6] 中英往返：宽度与行高不变，英文无汉字残留")
    geom_zh = pane_widths(page)
    page._lang_zh = lambda: False
    page.retranslate()
    qapp.processEvents()
    geom_en = pane_widths(page)
    check("zh → en 三栏宽度不变", geom_zh == geom_en, f"{geom_zh} → {geom_en}")

    offenders = []
    for w in page.findChildren(QtWidgets.QLabel):
        if not w.isHidden() and has_han(w.text()):
            offenders.append(f"QLabel#{w.objectName() or '?'}:{w.text()[:18]}")
    for w in page.findChildren(QtWidgets.QPushButton):
        if not w.isHidden() and has_han(w.text()):
            offenders.append(f"QPushButton:{w.text()[:18]}")
    for w in page.findChildren(QtWidgets.QLineEdit):
        if not w.isHidden() and (has_han(w.placeholderText()) or has_han(w.text())):
            offenders.append(f"QLineEdit#{w.objectName() or '?'}:{w.placeholderText()[:18]}")
    check("英文模式无汉字残留（好友页签）", not offenders, "; ".join(offenders[:8]))

    page._on_tab_changed(FriendsPage.TAB_CLOUD)
    qapp.processEvents()
    cloud_offenders = []
    for w in page.cloud_panel.findChildren(QtWidgets.QLabel):
        if not w.isHidden() and has_han(w.text()):
            cloud_offenders.append(f"QLabel#{w.objectName() or '?'}:{w.text()[:18]}")
    for w in page.cloud_panel.findChildren(QtWidgets.QPushButton):
        if not w.isHidden() and has_han(w.text()):
            cloud_offenders.append(f"QPushButton:{w.text()[:18]}")
    hdr = page.cloud_panel._table.horizontalHeaderItem
    for i in range(page.cloud_panel._table.columnCount()):
        it = hdr(i)
        if it is not None and has_han(it.text()):
            cloud_offenders.append(f"header:{it.text()}")
    check("英文模式无汉字残留（云端页签）", not cloud_offenders, "; ".join(cloud_offenders[:8]))
    page._on_tab_changed(FriendsPage.TAB_FRIENDS)
    qapp.processEvents()

    page._lang_zh = lambda: True
    page.retranslate()
    qapp.processEvents()
    check("en → zh 三栏宽度还原", pane_widths(page) == geom_zh, str(pane_widths(page)))
    zh_title = page._title.text()
    check("中文标题还原", has_han(zh_title), zh_title)

    print("[7] 窄窗口不横向溢出")
    for width in (1100, 1040, 940):
        page.resize(width, 760)
        qapp.processEvents()
        lw, mw, rw = pane_widths(page)
        total = lw + mw + rw
        check(f"@{width} 三栏总宽不超出可用宽度", total <= page.width(),
              f"total={total} page={page.width()} requested={width}")
        check(f"@{width} 中栏不塌陷", mw >= 120, f"mid={mw}")

    print("[9] 左栏分段互斥：好友 · N / 请求 · N")
    lp = page.list_panel
    lp.set_friends(
        [
            {"peer_id": "u_b", "peer_email": "b@x.local", "status": "accepted", "presence": "online"},
            {"peer_id": "u_c", "peer_email": "c@x.local", "status": "accepted", "presence": "offline"},
        ]
    )
    lp.set_requests(
        [{"id": "fs_1", "peer_email": "d@x.local", "status": "invited"}]
    )
    qapp.processEvents()
    friends_label = lp._seg.buttons["friends"].text()  # type: ignore[attr-defined]
    requests_label = lp._seg.buttons["requests"].text()  # type: ignore[attr-defined]
    check("好友分段带计数", "2" in friends_label, friends_label)
    check("请求分段带计数", "1" in requests_label, requests_label)

    lp.show_segment("friends")
    qapp.processEvents()
    check("好友段只看好友页", lp._stack.currentIndex() == 0)
    first_row_y = next(
        (r.y() for r in lp._rows if r.isVisible()), None
    )
    lp.show_segment("requests")
    qapp.processEvents()
    check("请求段只看请求页", lp._stack.currentIndex() == 1)
    lp.show_segment("friends")
    qapp.processEvents()
    after_row_y = next((r.y() for r in lp._rows if r.isVisible()), None)
    check(
        "来回切分段后好友行位置不漂移",
        first_row_y == after_row_y,
        f"{first_row_y} → {after_row_y}",
    )
    check("请求不再插在好友列表上方", lp._requests_host.parent() is lp._requests_page)

    print("[10] 状态文案：不泄漏原始 status 枚举")
    page.select_friend({"peer_id": "u_b", "peer_email": "b@x.local", "status": "accepted", "presence": "online"})
    qapp.processEvents()
    state_text = page.chat_panel._peer_state.text()
    check("会话头不出现 accepted", "accepted" not in state_text, state_text)
    check("会话头显示在线（中）", state_text in {"在线", "Online"}, state_text)
    sub_text = page.detail_panel._sub.text()
    check("右栏不出现 accepted", "accepted" not in sub_text, sub_text)

    page.select_friend({"peer_id": "u_c", "peer_email": "c@x.local", "status": "accepted", "presence": "offline"})
    qapp.processEvents()
    offline_text = page.chat_panel._peer_state.text()
    check("离线好友显示离线而非在线", offline_text in {"离线", "Offline"}, offline_text)

    page.select_friend({"peer_id": "u_d", "peer_email": "d@x.local", "status": "accepted"})
    qapp.processEvents()
    no_presence = page.chat_panel._peer_state.text()
    check("没有 presence 时不冒充在线", "在线" not in no_presence and "Online" not in no_presence, no_presence)
    check("没有 presence 时显示关系状态", no_presence in {"好友", "Friend"}, no_presence)

    print("[11] 最近传输：由会话消息派生，不再恒空")
    from ui.friends_page import _FriendDetailPanel, _derive_transfers  # noqa: E402

    msgs = [
        {"kind": "text", "body": "hi", "created_at": "2026-01-01T10:00:00"},
        {
            "kind": "share_archive",
            "body": "system_a",
            "file_ref": "vault:ref_1",
            "extra": {"total_bytes": 8192, "file_count": 3},
            "created_at": "2026-01-02T11:00:00",
        },
        {
            "kind": "file",
            "body": "boot.img",
            "file_ref": "vault:ref_2",
            "created_at": "2026-01-03T12:00:00",
        },
    ]
    derived = _derive_transfers(msgs)
    check("只保留 file / share_archive / share_link", len(derived) == 2, str(len(derived)))
    check("按时间倒序", derived[0]["title"] == "boot.img", str(derived[0]))
    check("archive 带上大小", any(d.get("size_text") == "8.0 KB" for d in derived), str(derived))
    check("文本消息不进入传输记录", all(d["kind"] != "text" for d in derived))

    # 直接在右栏上验渲染（走 select_friend 会触发异步拉消息，覆盖手写数据）
    dp = _FriendDetailPanel(t_fn=page._t)
    dp.set_peer({"peer_id": "u_e", "peer_email": "e@x.local"}, derived)
    qapp.processEvents()
    check("右栏传输计数已更新", dp._transfer_count.text() == "2",
          dp._transfer_count.text())
    check("右栏铺了 2 行传输记录", dp._transfer_lay.count() == 2, str(dp._transfer_lay.count()))
    dp.set_peer({"peer_id": "u_f", "peer_email": "f@x.local"}, [])
    qapp.processEvents()
    check("切换好友后传输记录清空", dp._transfer_count.text() == "0", dp._transfer_count.text())
    dp.close()

    print("[12] 加好友弹层：三态与按钮可用性")
    from ui.friends_page import _AddFriendDialog  # noqa: E402

    dlg = _AddFriendDialog(t_fn=page._t, parent=page)
    dlg._input.setText("nobody@x.local")  # noqa: SLF001
    qapp.processEvents()
    dlg.on_probe_result("not_found")
    check("未注册态显示说明", "注册" in dlg._card_title.text() or "registered" in dlg._card_title.text(),
          dlg._card_title.text())
    check("未注册态不能发送", not dlg._primary_btn.isEnabled())

    dlg.on_probe_result("addable")
    check("可添加态可以发送", dlg._primary_btn.isEnabled(), dlg._primary_btn.text())

    dlg.on_probe_result("already_friend")
    check("已是好友态不可重复发送", not dlg._primary_btn.isEnabled())
    check("已是好友态有文案", bool(dlg._card_title.text()))

    dlg.on_probe_result("request_sent")
    check("已发送态可重发", dlg._primary_btn.isEnabled(), dlg._primary_btn.text())
    dlg.close()

    print("[13] 云端分享多选：一次勾多位好友")
    from ui.friends_page import _ShareTargetsDialog  # noqa: E402

    peers = [
        {"peer_id": "u_b", "peer_email": "b@x.local", "display_name": "Bob"},
        {"peer_id": "u_c", "peer_email": "c@x.local", "display_name": "Carol"},
        {"peer_id": "u_d", "peer_email": "d@x.local", "display_name": "Dave"},
    ]
    sd = _ShareTargetsDialog(t_fn=page._t, peers=peers, preselected="u_c", parent=page)
    check("默认勾选当前会话好友", sd.selected_keys() == ["u_c"], str(sd.selected_keys()))
    for i in range(sd._list.count()):  # noqa: SLF001
        sd._list.item(i).setCheckState(QtCore.Qt.CheckState.Checked)  # noqa: SLF001
    qapp.processEvents()
    check("可勾选多位好友", len(sd.selected_keys()) == 3, str(sd.selected_keys()))
    for i in range(sd._list.count()):  # noqa: SLF001
        sd._list.item(i).setCheckState(QtCore.Qt.CheckState.Unchecked)  # noqa: SLF001
    qapp.processEvents()
    check("全不选时发送按钮禁用", not sd._ok.isEnabled())
    sd.close()

    page.close()

    print("[8] 图标分离：导航「好友」是双人，顶栏「消息」是铃铛")
    from ui.icons import nav_icon  # noqa: E402

    def _px(key: str) -> bytes:
        pm = nav_icon(key, selected=False, size=22).pixmap(22, 22)
        img = pm.toImage()
        buf = bytearray()
        for y in range(img.height()):
            for x in range(img.width()):
                c = img.pixelColor(x, y)
                buf += bytes((c.red(), c.green(), c.blue(), c.alpha()))
        return bytes(buf)

    friends_px = _px("friends")
    bell_px = _px("bell")
    legacy_px = _px("messages")
    check("friends 与 bell 图形不同", friends_px != bell_px)
    check("messages 仍等同 bell（旧调用点兼容）", legacy_px == bell_px)
    # 铃铛不再自带红点：未读只由顶栏的 _msg_unread_label 表达，
    # 图标里画死红点会让未读为 0 时也一直「有提示」。
    def _has_red(raw: bytes) -> bool:
        for i in range(0, len(raw), 4):
            r, g, b, a = raw[i], raw[i + 1], raw[i + 2], raw[i + 3]
            if a > 200 and r > 180 and g < 80 and b < 80:
                return True
        return False

    check("bell 不自带红点（未读交给角标）", not _has_red(bell_px))
    check("messages 兼容 key 同样不带红点", not _has_red(legacy_px))
    check("friends 无红点（不与铃铛撞形）", not _has_red(friends_px))

    print()
    print("[9] 图标完整性：每个 key 都画出真实图形（不是默认方框）")
    fb_img = nav_icon("__unknown_key__", size=24).pixmap(24, 24).toImage()
    for probe_key in ("delete", "trash", "refresh", "folder", "cloud", "download", "share", "copy"):
        img = nav_icon(probe_key, size=24).pixmap(24, 24).toImage()
        check(f"{probe_key} 有专属图形", (not img.isNull()) and img != fb_img)

    print()
    print("[10] 线程生命周期：请求未完成时退出不能 abort 进程")
    _src = open(os.path.join(ROOT, "app", "ui", "msg_api.py"), encoding="utf-8").read()
    check(
        "QThread 不挂在页面/窗口父对象上",
        "QtCore.QThread(parent)" not in _src and "QtCore.QThread()" in _src,
    )
    check("_ACTIVE_JOBS 持有 worker 与 hop", "_ACTIVE_JOBS.append(job)" in _src)
    check("挂了 atexit 兜底等待", "atexit.register(wait_for_active_jobs)" in _src)
    _main_src = open(os.path.join(ROOT, "app", "main.py"), encoding="utf-8").read()
    check(
        "主窗口关闭时等待好友页线程",
        "active_job_threads()" in _main_src,
    )
    # 宿主自己的后台线程以前以窗口为父对象：请求卡在 socket 上时关窗，
    # 父对象析构连带销毁运行中的 QThread → 先卡 8 秒再 0xC0000409。
    check(
        "宿主后台线程不挂在窗口上",
        "th = QtCore.QThread(self)" not in _main_src and "_HOST_BG_JOBS.append(job)" in _main_src,
    )
    check("宿主后台线程由模块级列表持有", "_HOST_BG_JOBS: List[Dict[str, Any]] = []" in _main_src)
    check("退出前有兜底等待", "wait_for_host_bg_jobs(1200)" in _main_src)
    check("等不到线程就干净退出", "os._exit(0)" in _main_src)

    print()
    print("[11] 好友页云端动作已接上主窗口回调")
    _ctx_src = _main_src[_main_src.find("def _host_ctx_for_messages") :][:2200]
    for cb in (
        "cloud_download",
        "cloud_upload",
        "cloud_delete",
        "cloud_copy_from_share",
        "pick_cloud_objects",
        "upload_file",
        "share_download",
        "device_archives",
        "resolve_entity_share",
        "entity_type_label",
        "show_my_shares",
    ):
        check(f"host_ctx 提供 {cb}", f'"{cb}"' in _ctx_src)

    # 两个云端按钮必须各司其职：头栏回看分享记录，输入栏选数据发送。
    from ui.chat_view import ChatView as _ChatView
    from ui.chat_components import ChatInputBar as _InputBar

    _cv = _ChatView(t_fn=lambda zh, en: zh, host={})
    _cv.set_peer({"peer_id": "u_b"})
    _bar = _InputBar(True)
    check(
        "头栏云端 = 我的分享记录",
        "分享记录" in _cv._cloud_btn.toolTip(),
        _cv._cloud_btn.toolTip(),
    )
    check(
        "输入栏云端 = 选择云端数据",
        "选择云端数据" in _bar._cloud_btn.toolTip(),
        _bar._cloud_btn.toolTip(),
    )
    check("两个云端按钮提示不同", _cv._cloud_btn.toolTip() != _bar._cloud_btn.toolTip())
    _hdr_sig: list = []
    _inp_sig: list = []
    _cv.shares_requested.connect(lambda: _hdr_sig.append(1))
    _cv.cloud_requested.connect(lambda: _inp_sig.append(1))
    _cv._cloud_btn.click()
    check("头栏点的是 shares_requested", _hdr_sig == [1] and _inp_sig == [], f"{_hdr_sig}/{_inp_sig}")

    print()
    print("[13] 接收侧分享：后端可授权下载、保存可指定目标设备")
    _be_src = io.open(
        os.path.join(ROOT, "backend", "api", "app", "main.py"), encoding="utf-8"
    ).read()
    check("后端有 /messages/share/presign-download", '"/messages/share/presign-download"' in _be_src)
    check(
        "下载授权复用分享消息校验",
        "_shared_vault_messages" in _be_src,
    )
    _copy_req = _be_src[_be_src.find("class CopyFromShareReq") :][:600]
    check("CopyFromShareReq 支持 target_entity_id", "target_entity_id" in _copy_req)
    check("CopyFromShareReq 支持 display_name", "display_name" in _copy_req)
    _client_src = io.open(
        os.path.join(ROOT, "app", "cloud_sync", "client.py"), encoding="utf-8"
    ).read()
    check("客户端有 download_shared_ref", "def download_shared_ref" in _client_src)
    check("copy_from_share 传目标设备", '"target_entity_id": target_entity_id' in _client_src)

    # 分享完成后要能「查看分享记录」：桥上有槽，主窗口能跳到好友会话。
    _page_src = io.open(os.path.join(ROOT, "app", "file_graph", "page.py"), encoding="utf-8").read()
    _js_src = io.open(os.path.join(ROOT, "app", "file_graph", "web", "graph.js"), encoding="utf-8").read()
    _html_src = io.open(
        os.path.join(ROOT, "app", "file_graph", "web", "index.html"), encoding="utf-8"
    ).read()
    check("桥上有 openChatWithPeer 槽", "def openChatWithPeer" in _page_src)
    check("建页时能传入 open_chat_fn", "open_chat_fn" in _page_src)
    check("主窗口接上跳转回调", "open_chat_fn=self._open_chat_with_peer" in _main_src)
    check("主窗口有 _open_chat_with_peer", "def _open_chat_with_peer" in _main_src)
    check("分享完成后有两个动作", 'id="shareFriendDone"' in _html_src)
    check("动作一：关闭", 'id="btnShareFriendDoneClose"' in _html_src)
    check("动作二：查看分享记录", 'id="btnShareFriendDoneChat"' in _html_src)
    check("JS 记住分享给谁", "lastSharedPeerId" in _js_src)
    check("JS 调用跳转槽", 'call("openChatWithPeer"' in _js_src)
    # 成功后不能再直接关窗：那就没有「查看分享记录」的机会了。
    _ok_block = _js_src[_js_src.find("shareAction(\"send\"") :][:2000]
    check(
        "成功后不直接关窗（改为显示两个动作）",
        'shareFriendModal").classList.remove("show")' not in _ok_block,
        _ok_block[:200],
    )
    check("成功后显示完成动作", 'doneRow.style.display = ""' in _ok_block)

    print()
    print("[14] 「设备」= 文件图谱的设备档案，不是物理磁盘")
    # 曾经这里取 current_disk()（PhysicalDrive 号 + 总线）：那是本机硬件，
    # 好友收到既认不出也复现不了；实体名又读 graph["nodes"]（get_graph 从不返回该键），
    # 于是「按设备筛选」永远是空的。两条都要钉住。
    import tempfile  # noqa: E402

    import main as app_main  # noqa: E402
    from file_graph.store import FileGraphStore  # noqa: E402

    _dev_src = _main_src[
        _main_src.find("def _friends_device_entities") : _main_src.find("def _friends_upload_file")
    ]
    check("设备摘要不再读物理磁盘", "self.current_disk(" not in _dev_src)
    check("设备摘要走 list_entities", "list_entities" in _dev_src)
    # 分享按钮改成「选一个档案」：旧的「把全部档案拼成文字」的发法必须彻底消失。
    _chat_share_src = io.open(
        os.path.join(ROOT, "app", "ui", "chat_share.py"), encoding="utf-8"
    ).read()
    check("有单档案选择器", "def pick_device_for_share" in _chat_share_src)
    check(
        "内嵌面板按 share_archive 发档案",
        'kind="share_archive"' in io.open(
            os.path.join(ROOT, "app", "ui", "friends_page.py"), encoding="utf-8"
        ).read(),
    )
    check(
        "弹窗按 share_archive 发档案",
        'kind="share_archive"' in io.open(
            os.path.join(ROOT, "app", "ui", "messages_page.py"), encoding="utf-8"
        ).read(),
    )

    _mw = app_main.MainWindow.__new__(app_main.MainWindow)
    _mw._lang = app_main.LANG_ZH
    _mw._file_graph_store = FileGraphStore(
        os.path.join(tempfile.mkdtemp(), "dev.db"), lambda: tempfile.gettempdir()
    )
    check("没有档案时实体名为空表", _mw._friends_entity_names() == {})
    check("没有档案时档案列表为空", _mw._friends_device_entities() == [])
    _ent = _mw._file_graph_store.create_entity("Mi11 主板A", entity_type="phone_board")
    _names = _mw._friends_entity_names()
    check("设备档案出现在实体名表里", _names.get(_ent["id"]) == "Mi11 主板A", str(_names))
    _archives = _mw._friends_device_entities()
    check("档案列表带名称与文件数", _archives and _archives[0]["name"] == "Mi11 主板A", str(_archives))
    _zh_type = _mw._cloud_entity_type_label(str(_archives[0]["type"]))
    check("档案类型标签（中文）", _zh_type == "手机主板", _zh_type)
    _mw._lang = app_main.LANG_EN
    _en_type = _mw._cloud_entity_type_label(str(_archives[0]["type"]))
    check("档案类型标签（英文无汉字）", _en_type == "Phone board", _en_type)

    print()
    print("[15] 云端数据表：所属设备档案列（没有就留空）")
    from ui.friends_page import _CloudSharePanel as _CSP  # noqa: E402
    from ui.friends_page import _vault_rows as _vr  # noqa: E402

    _csp = _CSP(t_fn=lambda zh, en: zh, entity_names=lambda: {"e_a": "Mi11 主板A"})
    _tbl = _csp._table
    _hdrs = [_tbl.horizontalHeaderItem(i).text() for i in range(_tbl.columnCount())]
    check("表头含设备档案列", "设备档案" in _hdrs, str(_hdrs))
    check("设备档案在名称之后", _hdrs.index("设备档案") == _hdrs.index("名称") + 1, str(_hdrs))
    _csp.set_rows(
        _vr(
            {
                "items": [
                    {"ref_id": "r1", "entity_id": "e_a", "display_name": "a.bin"},
                    {"ref_id": "r2", "entity_id": "", "display_name": "orphan.bin"},
                    {"ref_id": "r3", "entity_id": "e_unknown", "display_name": "c.bin"},
                ]
            }
        ),
        [],
    )
    _dev = [_tbl.item(r, _CSP.COL_DEVICE).text() for r in range(_tbl.rowCount())]
    check("有关联显示档案名", _dev[0] == "Mi11 主板A", str(_dev))
    check("没有关联就留空", _dev[1] == "", str(_dev))
    check("名字未知时退回短 id", _dev[2] == "e_unknown"[:8], str(_dev))
    check("大小列没被挤错位", _tbl.item(0, _CSP.COL_SIZE) is not None)
    _csp.retranslate(lambda zh, en: en)
    _en_hdrs = [_tbl.horizontalHeaderItem(i).text() for i in range(_tbl.columnCount())]
    check("英文表头", "Device archive" in _en_hdrs, str(_en_hdrs))
    check(
        "英文表头无汉字",
        not any(has_han(h) for h in _en_hdrs),
        str(_en_hdrs),
    )
    check(
        "行数在重译后不变",
        _tbl.rowCount() == 3,
        str(_tbl.rowCount()),
    )

    print()
    print("[12] 默认下载目录：可在路径设置里配置，下载按它起步")
    import platform_paths  # noqa: E402

    check("workspace 含 downloads 子目录", "downloads" in platform_paths.WORKSPACE_SUBDIRS)
    check("_download_dir() 读 paths/download_dir", 'def _download_dir' in _main_src and '"paths/download_dir"' in _main_src)
    check("启动时写入默认值", '_set_dir_if_missing("paths/download_dir"' in _main_src)
    check("路径页签有输入框", "le_download = QtWidgets.QLineEdit(self._download_dir())" in _main_src)
    check("保存时落盘", 'self._settings.setValue("paths/download_dir", download_dir)' in _main_src)
    check(
        "下载对话框从该目录起步",
        "start_dir = self._download_dir()" in _main_src,
    )
    check("同名文件不覆盖", "dest = _unique_path(" in _main_src)

    print()
    print("[16] 档案分享：先校验「已上云 + 有云端文件」，只发云端文件")
    check("有前置校验方法", "def _friends_archive_share_check" in _main_src)
    check("有「现在上传」方法", "def _friends_archive_upload_now" in _main_src)
    check("有只统计云端文件的解析", "def _friends_resolve_archive_share" in _main_src)
    check(
        "host_ctx 接上校验与上传",
        '"archive_share_check"' in _main_src and '"archive_upload_now"' in _main_src,
    )
    check(
        "host_ctx 的 resolve_entity_share 指向新解析",
        '"resolve_entity_share": self._friends_resolve_archive_share' in _main_src,
    )
    check(
        "解析只统计云端清单",
        "_cloud_vault_status(entity_id)" in _main_src
        and "file_count" in _main_src,
    )
    check("选择器先过闸门", "_archive_share_gate(host, host_ctx, eid, t_fn)" in _chat_share_src)
    check(
        "闸门给「现在上传」",
        "现在上传" in _chat_share_src and "archive_upload_now" in _chat_share_src,
    )
    check(
        "不再用本地全量文件数兜底",
        'extra.setdefault("file_count"' not in _chat_share_src,
    )

    print()
    print("[17] 接收侧：默认另存为设备档案（可重命名 / 可并入），下载按档案名建目录")
    from ui.save_target import SaveTargetDialog  # noqa: E402

    _st = SaveTargetDialog(
        entity_names={"e_mine": "我的主板"},
        t_fn=lambda zh, en: zh,
        archive_mode=True,
        default_name="分享来的档案",
    )
    check("档案模式默认新建", _st._standalone.isChecked())
    check("档案名默认填分享来的名字", _st._name_edit.text() == "分享来的档案")
    check("新建时返回名字", _st.target().get("name") == "分享来的档案", str(_st.target()))
    _st._device.setChecked(True)
    check("并入时返回目标 id", _st.target().get("target_entity_id") == "e_mine", str(_st.target()))
    check("并入时不再带名字", _st.target().get("name") == "")
    check("有建档案的方法", "def _friends_create_archive_for_share" in _main_src)
    check("按档案名建下载目录", "_safe_folder_name(name)" in _main_src)
    check(
        "档案下载走云端清单",
        "list_shared_archive_files" in _main_src and "def _friends_share_download_archive" in _main_src,
    )
    check(
        "后端提供档案文件清单",
        "/messages/share/archive-files"
        in io.open(os.path.join(ROOT, "backend", "api", "app", "main.py"), encoding="utf-8").read(),
    )
    _cc_src = io.open(os.path.join(ROOT, "app", "cloud_sync", "client.py"), encoding="utf-8").read()
    check("客户端有档案清单接口", "def list_shared_archive_files" in _cc_src)
    check("档案名做目录名时清理非法字符", app_main._safe_folder_name('a/b:c*?') == "a_b_c__")

    print()
    print("[18] 图谱分享：与聊天窗同一套限制，完成后有「关闭 / 查看分享记录」")
    _gs_src = _main_src[
        _main_src.find("def _file_graph_share_action") : _main_src.find("def _graph_create_link", _main_src.find("def _file_graph_share_action"))
    ]
    if not _gs_src:
        _gs_src = _main_src[_main_src.find("def _file_graph_share_action") :][:9000]
    check("图谱分享也校验档案上云", "_friends_archive_share_check(node_id)" in _gs_src)
    check("图谱分享按云端清单统计", "_friends_resolve_archive_share(kind, node_id)" in _gs_src)
    _graph_js = io.open(
        os.path.join(ROOT, "app", "file_graph", "web", "graph.js"), encoding="utf-8"
    ).read()
    check(
        "完成后显示关闭 / 查看记录",
        'doneRow.style.display = ""' in _graph_js
        and 'id="btnShareFriendDoneClose"' in io.open(
            os.path.join(ROOT, "app", "file_graph", "web", "index.html"), encoding="utf-8"
        ).read(),
    )
    check(
        "完成后不残留旧发送区",
        'form.closest(".actions").style.display = "none"' in _graph_js,
    )
    # 注释吞掉下一行声明：`// ... var form = ...` 让 if (form) 抛 ReferenceError，
    # 结果就是分享成功了却什么都不显示（用户看到的就是「没有关闭 / 查看记录」）。
    _swallowed = [
        ln
        for ln in _graph_js.splitlines()
        if ln.strip().startswith("//") and re.search(r"\bvar\s+\w+\s*=", ln)
    ]
    check("注释没有吞掉声明", not _swallowed, str(_swallowed[:2]))

    print()
    if _saved_detail is None:
        _settings.remove("ui/friends_detail_open")
    else:
        _settings.setValue("ui/friends_detail_open", _saved_detail)
    failed = [r for r in RESULTS if not r[1]]
    if failed:
        print(f"FAILED ({len(failed)}):")
        for name, _ok, detail in failed:
            print(f"  - {name}" + (f" — {detail}" if detail else ""))
        return 1
    print(f"ALL PASSED ({len(RESULTS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
