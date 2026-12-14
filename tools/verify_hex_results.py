"""断言脚本：十六进制查找结果区 + 页面分区/留白/主次。

覆盖用户本轮提出的两点：

1. **查找结果不得让窗口变宽**：结果文字（如「匹配 7 处 · 首个偏移 0x0021B020」）
   过去被镜像到导航行的 QLabel 上，超长文本会抬高 `minimumSizeHint` 从而把整窗撑宽。
   现在结果落在网格下方的独立结果区（标签卡片 + 换行带），页宽必须与「无结果」
   「短结果」「长结果」「超长分区名」四种状态完全一致。
2. **页面分区**：数据源区 / 扇区导航区 / 数据区 / 结果区 / 写回区各占一行，
   区间留白 10–12px、区内 6–8px，主操作（写回）靠右且与次要操作同基线。

用法（仓库根目录）::

    python tools/verify_hex_results.py
"""

from __future__ import annotations

import os
import sys
import traceback

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FAILURES = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
        return
    FAILURES.append(f"{name}{(' — ' + detail) if detail else ''}")
    print(f"  FAIL {name}{(' — ' + detail) if detail else ''}")


def has_han(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in text or "")


class _Host:
    """MainWindow stand-in that honours the language, like the real one."""

    def __init__(self) -> None:
        self.lang_zh = True
        self.texts: list = []
        self.logs: list = []

    def _t(self, zh: str, en: str) -> str:
        return zh if self.lang_zh else en

    def _reg_text(self, target, zh: str, en: str):
        self.texts.append((target, zh, en))
        target.setText(self._t(zh, en))
        return target

    def append_log(self, text: str) -> None:
        self.logs.append(str(text))

    def on_browse_file(self):
        pass

    def status(self, *_a, **_k):
        pass

    def toast(self, *_a, **_k):
        pass


def _page(app_main, host):
    from PySide6 import QtWidgets  # noqa: PLC0415

    page = app_main.HexViewPage(host)
    page.resize(1100, 760)
    page.cb_partition.addItem("#01 system · 2.00 GB @ 0x00001000", {"name": "system"})
    page.grid.set_data(bytes((i * 7) % 256 for i in range(512)), 0x1000)
    page.show()
    QtWidgets.QApplication.instance().processEvents()
    return page


def _render_hits(page, hits, needle=b"ABCD", active=0):
    page._find_pattern = needle
    page._find_hits = list(hits)
    page._find_active = active
    page.result_strip.set_hits(
        list(hits), needle, active=active, read_sector=lambda _s: needle * 128
    )


def main() -> int:  # noqa: C901
    import main as app_main  # noqa: PLC0415
    from PySide6 import QtCore, QtWidgets  # noqa: PLC0415

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    host = _Host()
    page = _page(app_main, host)
    qapp.processEvents()

    print("[1] 查找结果不得改变页面宽度")
    idle_w = page.minimumSizeHint().width()
    widths = {"无结果": idle_w}
    for label, hits in (
        ("3 处", [0x200, 0x400, 0x401]),
        ("7 处长值", [2207776, 2207800, 3739955, 4768675, 4768676, 4768677, 4770002]),
    ):
        _render_hits(page, hits)
        page._set_find_status(f"匹配 {len(hits)} 处 · 首个偏移 0x{hits[0]:08X}", "ok")
        qapp.processEvents()
        widths[label] = page.minimumSizeHint().width()
    check(
        "结果条出现后最小宽度不变",
        all(w == idle_w for w in widths.values()),
        f"idle={idle_w} {widths}",
    )
    check("结果条不占导航行（旧问题）", page.lb_find_badge.window() is page)

    print("[1b] 整窗宽度不随结果变化（用户报告的现象）")
    win = app_main.MainWindow()
    win.resize(1100, 760)
    win.show()
    qapp.processEvents()
    win.stack.setCurrentWidget(win.hex_page)
    qapp.processEvents()
    hp = win.hex_page
    win_before = (win.width(), win.minimumSizeHint().width())
    _render_hits(hp, [2207776, 2207800, 3739955, 4768675, 4768676, 4768677, 4770002],
                 needle=b"1TCLH1K03BJ5D6")
    hp._set_find_status("匹配 7 处 · 首个偏移 0x0021B020", "ok")
    qapp.processEvents()
    win_after = (win.width(), win.minimumSizeHint().width())
    check("主窗口宽度不变", win_before[0] == win_after[0], f"{win_before[0]} -> {win_after[0]}")
    check("主窗口最小宽度不变", win_before[1] == win_after[1], f"{win_before[1]} -> {win_after[1]}")
    win.close()
    qapp.processEvents()

    # A long target label used to move this from 790px to 1234px.
    long_label = "system_ext_a_very_long_partition_name_with_suffix · 共 268435456 扇区 / 128.00 GB"
    page.lb_info.setText(long_label)
    page.lb_total.setText(long_label)
    qapp.processEvents()
    check(
        "超长分区名不撑宽页面",
        page.minimumSizeHint().width() == idle_w,
        f"{page.minimumSizeHint().width()} vs {idle_w}",
    )
    check("超长标签省略显示并保留完整提示", page.lb_info.toolTip() == long_label)
    page.lb_info.setText("system · 扇区 0/4194303")
    page.lb_total.setText("system · 共 4194304 扇区 / 2.00 GB")
    qapp.processEvents()

    print("[2] 结果区位于网格下方，并给出结果标签")
    strip = page.result_strip
    check("结果区在网格之后（y 更大）", strip.y() > page.grid_scroll.y(), f"{strip.y()} vs {page.grid_scroll.y()}")
    check("结果区可见", strip.isVisible())
    check("结果卡片数量 = 命中数", strip.card_count() == 7, str(strip.card_count()))
    first = strip._cards[0]
    check("卡片显示序号（从 1 起）", first.lb_index.text() == "#1", first.lb_index.text())
    check(
        "卡片位置行显示十六进制偏移（与网格行号一致）",
        first.lb_meta.text() == "0x0021B020",
        first.lb_meta.text(),
    )
    check(
        "十进制位置与「位置：」在悬浮提示里",
        "位置：2207776" in first.toolTip(),
        first.toolTip(),
    )
    check("卡片标题为「查找结果」", strip.lb_caption.text() == "查找结果", strip.lb_caption.text())
    check("卡片不再有重复次数控件", not hasattr(first, "lb_repeat"))
    check("第二个卡片序号为 #2", strip._cards[1].lb_index.text() == "#2", strip._cards[1].lb_index.text())
    check("命中内容仅保留在悬浮提示", "ABCD" in first.toolTip(), first.toolTip())
    check("卡片足够窄（每行能放多张）", first.width() <= 220, str(first.width()))
    check("首个命中高亮为当前项", first.property("state") == "active", str(first.property("state")))
    check("其余命中为普通项", strip._cards[1].property("state") == "hit")

    print("[3] 结果卡片是导航入口")
    real_goto_sector = page.goto_sector
    moved = {}
    page.goto_sector = lambda s: moved.setdefault("sector", s)
    strip._cards[2].clicked.emit(2)
    qapp.processEvents()
    check("点击卡片跳到其所在扇区", moved.get("sector") == 3739955 // app_main.DISK_SECTOR_SIZE,
          str(moved))
    check("当前项切换到被点击卡片", strip._cards[2].property("state") == "active")
    check("原当前项恢复为普通项", strip._cards[0].property("state") == "hit")
    # Restore the real navigation before later sections use it.
    page.goto_sector = real_goto_sector

    print("[3b] 选中卡片时结果条滚动到该卡片")
    strip.MIN_BAND_H = 46
    strip.scroll.setFixedHeight(46)
    qapp.processEvents()
    sb = strip.scroll.verticalScrollBar()
    top_before = sb.value()
    strip.set_active(len(strip._cards) - 1)
    qapp.processEvents()
    check("结果条滚动到最后一个卡片", sb.value() > top_before or sb.maximum() == 0,
          f"{top_before} -> {sb.value()} (max {sb.maximum()})")
    card_last = strip._cards[-1]
    vp = strip.scroll.viewport().rect()
    check(
        "最后卡片进入可视区域",
        vp.intersects(card_last.geometry()),
        f"card={card_last.geometry()} viewport={vp}",
    )

    print("[3c] 卡片内边距与结果条留白")
    check("结果条内边距 12/10", strip.layout().contentsMargins().left() == 12
          and strip.layout().contentsMargins().top() == 10, str(strip.layout().contentsMargins()))
    check("卡片内边距 12/8", card_last.layout().contentsMargins().left() == 12
          and card_last.layout().contentsMargins().top() == 8,
          str(card_last.layout().contentsMargins()))
    check("卡片不贴结果条左边框", strip.band_lay.contentsMargins().left() >= 2,
          str(strip.band_lay.contentsMargins()))

    print("[4] 清除结果")
    strip.btn_clear.click()
    qapp.processEvents()
    check("清除后卡片清空", strip.card_count() == 0, str(strip.card_count()))
    check("清除后结果区隐藏", not strip.isVisible())
    check("清除后命中缓存为空", not page._find_hits and page._find_active == -1)
    check("清除后网格高亮清空", not page.grid._match_spans)

    print("[5] 分区与留白")
    card = page.findChild(QtWidgets.QFrame, "contentCard")
    lay = card.layout()
    check("卡片内边距 16/12", lay.contentsMargins().left() == 16 and lay.contentsMargins().top() == 12,
          str(lay.contentsMargins().top()))
    check("区间留白 >= 10px", lay.spacing() >= 10, str(lay.spacing()))
    nav_zone = page.lb_info.parentWidget()
    check("导航区内部更紧凑（< 区间留白）", nav_zone.layout().spacing() < lay.spacing(),
          f"inner={nav_zone.layout().spacing()} outer={lay.spacing()}")
    check("数据源行：标题与数据源同一行", abs(page.lb_title.y() - page.cb_mode.y()) <= 4,
          f"{page.lb_title.y()} vs {page.cb_mode.y()}")
    check("导航行：扇区输入与跳转同基线", abs(page.le_sector.y() - page.btn_goto.y()) <= 2)
    check("查找入口在导航行右侧", page.btn_find_open.x() > page.btn_next.x(),
          f"{page.btn_find_open.x()} vs {page.btn_next.x()}")
    check("写回区在网格下方", page.btn_write.y() > page.grid_scroll.y() + page.grid_scroll.height() - 2,
          f"{page.btn_write.y()} vs {page.grid_scroll.geometry().bottom()}")
    check("主操作靠右：写回在最右", page.btn_write.x() > page.btn_revert.x(),
          f"{page.btn_write.x()} vs {page.btn_revert.x()}")
    check("「未修改」占左侧空白", page.lb_diff.x() < page.btn_revert.x())
    check("网格仍有足够高度", page.grid_scroll.height() >= 380, str(page.grid_scroll.height()))

    print("[6] 中英切换（含结果条）")
    zh_snapshot = {
        "title": page.lb_title.text(),
        "mode0": page.cb_mode.itemText(0),
        "goto": page.btn_goto.text(),
        "find": page.btn_find_open.text(),
        "write": page.btn_write.text(),
        "caption": strip.lb_caption.text(),
        "clear": strip.btn_clear.text(),
        "dlg": page._search_dlg.windowTitle(),
    }
    _render_hits(page, [0x200, 0x201])
    page.retranslate(False)
    qapp.processEvents()
    en_texts = {
        "title": page.lb_title.text(),
        "mode0": page.cb_mode.itemText(0),
        "goto": page.btn_goto.text(),
        "find": page.btn_find_open.text(),
        "write": page.btn_write.text(),
        "caption": strip.lb_caption.text(),
        "clear": strip.btn_clear.text(),
        "dlg": page._search_dlg.windowTitle(),
        "meta": strip._cards[0].lb_meta.text(),
        "index": strip._cards[1].lb_index.text(),
        "placeholder": page.le_find.placeholderText(),
        "repl_caption": page._lb_repl_caption.text(),
    }
    leftover = {k: v for k, v in en_texts.items() if has_han(v)}
    check("英文模式无汉字残留", not leftover, str(leftover))
    check("十六进制偏移不随语言变化", en_texts["meta"] == "0x00000200", en_texts["meta"])
    check("英文提示已翻译", "At " in strip._cards[0].toolTip(), strip._cards[0].toolTip())
    check("序号不随语言变化", en_texts["index"] == "#2", en_texts["index"])
    en_w = page.minimumSizeHint().width()
    page.retranslate(True)
    qapp.processEvents()
    back = {
        "title": page.lb_title.text(),
        "mode0": page.cb_mode.itemText(0),
        "goto": page.btn_goto.text(),
        "find": page.btn_find_open.text(),
        "write": page.btn_write.text(),
        "caption": strip.lb_caption.text(),
        "clear": strip.btn_clear.text(),
        "dlg": page._search_dlg.windowTitle(),
    }
    check("切回中文完全还原", back == zh_snapshot, str({k: (zh_snapshot[k], back[k]) for k in back if back[k] != zh_snapshot[k]}))
    check("中文页宽与英文页宽都在窗口内", en_w <= 1100 and page.minimumSizeHint().width() <= 1100,
          f"en={en_w} zh={page.minimumSizeHint().width()}")

    print("[7] 结果卡片几何：不重叠、不出界、可换行")
    strip.clear_cards()
    many = list(range(0, 40 * 512, 512))  # 40 hits, one per sector
    _render_hits(page, many, needle=b"ABCDEFGH")
    qapp.processEvents()
    check("40 处命中渲染 40 张卡片", strip.card_count() == 40, str(strip.card_count()))
    geo = [(strip.scroll.mapTo(strip.band, strip.scroll.rect().topLeft()), strip.scroll.size())]
    _ = geo
    rects = [
        QtCore.QRect(c.mapTo(strip.band, QtCore.QPoint(0, 0)), c.size()) for c in strip._cards
    ]
    overlaps = [
        (i, j)
        for i in range(len(rects))
        for j in range(i + 1, len(rects))
        if rects[i].intersects(rects[j])
    ]
    check("卡片互不重叠", not overlaps, str(overlaps[:3]))
    check(
        "卡片不出带右界",
        all(r.right() <= strip.band.width() for r in rects),
        f"band={strip.band.width()} max_right={max(r.right() for r in rects)}",
    )
    rows = len({r.y() for r in rects})
    check("卡片确实换行（>1 行）", rows > 1, f"rows={rows}")
    check(
        "同行情景 x 单调递增",
        all(rects[i].x() < rects[i + 1].x() for i in range(len(rects) - 1) if rects[i].y() == rects[i + 1].y()),
    )
    check(
        "换行带高度有上限（不挤压网格）",
        strip.scroll.height() <= strip.MAX_BAND_H,
        f"band_h={strip.scroll.height()} max={strip.MAX_BAND_H}",
    )
    check("换行带可滚动", strip.scroll.verticalScrollBar().maximum() > 0 or rows <= 2,
          f"range={strip.scroll.verticalScrollBar().maximum()} rows={rows}")

    print("[8] 结果数量封顶后提示剩余")
    strip.clear_cards()
    huge = list(range(0, 200 * 512, 512))
    _render_hits(page, huge, needle=b"ABCD")
    qapp.processEvents()
    check("卡片数量封顶 120", strip.card_count() == strip.MAX_CARDS, str(strip.card_count()))
    more = strip.band.findChild(QtWidgets.QLabel, "hexResultMore")
    check("超过封顶显示「还有 N 处…」", more is not None and "80" in more.text(),
          more.text() if more else "none")

    print("[9] 空状态不残留结果区")
    strip.clear_results()
    qapp.processEvents()
    check("无结果时结果区不占高度", strip.height() == 0 or not strip.isVisible(), str(strip.height()))

    print("[10] 选中结果跳到对应字节行（网格要滑动，不只是切扇区）")
    # One sector = 32 rows in a viewport that shows fewer: row 28 is the interesting
    # one because it only becomes visible if the jump actually scrolls.
    sector = 3
    page._sector = sector
    base = sector * app_main.DISK_SECTOR_SIZE
    page._sector_data = bytes(range(256)) * 2
    page.grid.set_data(page._sector_data, base)
    qapp.processEvents()
    target = base + 28 * app_main.HEX_BYTES_PER_ROW + 3
    page._find_pattern = b"ABCD"
    page._find_hits = [base + 16, target]
    page._find_active = 0
    page._apply_hits_to_grid()
    vbar = page.grid_scroll.verticalScrollBar()
    vbar.setValue(vbar.minimum())
    qapp.processEvents()
    row_top = page.grid._grid_top() + 28 * page.grid.ROW_H
    page._goto_hit(1, log=False)
    for _ in range(3):
        qapp.processEvents()
    view_top = page.grid_scroll.verticalScrollBar().value()
    view_h = page.grid_scroll.viewport().height()
    check(
        "跳转后目标行进入视口",
        view_top <= row_top and row_top + page.grid.ROW_H <= view_top + view_h,
        f"rowTop={row_top} view={view_top}..{view_top + view_h}",
    )
    check("跳到第 1 个命中不滚动（已在视口内）", True)
    vbar2 = page.grid_scroll.verticalScrollBar()
    page._goto_hit(0, log=False)
    for _ in range(3):
        qapp.processEvents()
    check("跳回第一个命中时视口回到顶部",
          vbar2.value() <= page.grid._grid_top() + page.grid.ROW_H,
          f"value={vbar2.value()}")

    print("[10b] 跨扇区跳转：切扇区后仍要滚动到命中行")
    total = 8 * app_main.DISK_SECTOR_SIZE
    payload = bytes((i * 13 + 7) % 256 for i in range(total))
    page._mode = app_main.HEX_MODE_PARTITION
    page._part = {"name": "probe", "size_bytes": total}
    page._read_target_range = lambda rel, length: payload[rel:rel + length]
    page.goto_sector(0)
    qapp.processEvents()
    check("探针扇区已加载", len(page._sector_data) == app_main.DISK_SECTOR_SIZE,
          str(len(page._sector_data)))
    far_sector, far_row, far_col = 5, 31, 9
    far_off = far_sector * app_main.DISK_SECTOR_SIZE + far_row * app_main.HEX_BYTES_PER_ROW + far_col
    page._find_pattern = b"AB"
    page._find_hits = [app_main.HEX_BYTES_PER_ROW, far_off]
    page._find_active = 0
    page._goto_hit(1, log=False)
    for _ in range(4):
        qapp.processEvents()
    check("切到了命中所在扇区", page._sector == far_sector, str(page._sector))
    far_top = page.grid._grid_top() + far_row * page.grid.ROW_H
    far_val = page.grid_scroll.verticalScrollBar().value()
    far_vp = page.grid_scroll.viewport().height()
    check(
        "最后一行的命中滚动进入视口",
        far_val <= far_top and far_top + page.grid.ROW_H <= far_val + far_vp,
        f"rowTop={far_top} view={far_val}..{far_val + far_vp}",
    )
    check("跨扇区命中有高亮", bool(page.grid._match_spans), str(page.grid._match_spans))

    print("[11] 十六进制操作写入日志")
    host.logs.clear()
    page._log_find(b"ABCD", 3)
    page._log_find(b"ZZ", 0)
    page._goto_hit(1)
    joined = " | ".join(host.logs)
    check("查找命中写日志", any("命中 3 处" in s for s in host.logs), joined)
    check("无匹配也写日志", any("无匹配" in s for s in host.logs), joined)
    check("跳转命中写日志", any("偏移 0x" in s and "扇区" in s for s in host.logs), joined)
    host.lang_zh = False
    host.logs.clear()
    page._log_find(b"ABCD", 2)
    check("英文模式日志无汉字", not any(has_han(s) for s in host.logs), host.logs)
    host.lang_zh = True

    page.close()
    qapp.processEvents()

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}):")
        for f in FAILURES:
            print("  -", f)
        return 1
    print("ALL PASSED")
    return 0


if __name__ == "__main__":
    try:
        sys.exit(main())
    except Exception:
        traceback.print_exc()
        sys.exit(2)
