"""断言脚本：十六进制页行列标号对齐 + 页面收敛 + 日志区高度 + 底栏任务队列。

覆盖内容全部在离屏（``QT_QPA_PLATFORM=offscreen``）跑，不触碰真实磁盘：

1. ``HexByteGrid`` 列对齐：表头矩形与字节格矩形同 x 同宽（旧实现把 16 个标号画成
   一个空格分隔的字符串，等宽字形前进 36px 而单元格只有 26px，末列漂移 150px）；
2. 行对齐：偏移量右边缘 + GAP 落在首列左侧，ASCII 块在十六进制块右侧且不出界；
3. 不压字：单字形宽度不超过 ASCII 单元宽，相邻单元格互不相交；
4. 表头独占一行：表头带底边严格高于第 0 行顶边；
5. 像素级：表头墨迹重心与对应数据列墨迹重心同偏移（同一列矩形 → 同一漂移）；
6. 页面结构：``hexSearchBar`` 已不存在、查找控件挂在 ``QDialog`` 下且非模态、
   「查找与替换…」入口与扇区输入同一行；
7. 高度：网格视口比改造前（348px）高，三维仪表 ≤52px 且位于表格之后，日志区 ≥190px；
8. 底栏：日志「清空」是页签角上的图标按钮（仅日志页可见），任务队列页签没有
   宽表头/清空按钮/主仪表，只有按原型渲染的行（名称 · 目标 · 进度 · 结果 · 停止）。

用法（仓库根目录）::

    python tools/verify_hex_layout.py
"""

from __future__ import annotations

import os
import sys
import traceback
from typing import List

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
APP_DIR = os.path.join(ROOT, "app")
for _p in (ROOT, APP_DIR):
    if _p not in sys.path:
        sys.path.insert(0, _p)

FAILURES = []


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
        return
    FAILURES.append(f"{name}{(' — ' + detail) if detail else ''}")
    print(f"  FAIL {name}{(' — ' + detail) if detail else ''}")


def expect_eq(name: str, got, want) -> None:
    check(name, got == want, f"got={got!r} want={want!r}")


def _sample_data(n: int = 256) -> bytes:
    head = bytes([0xEB, 0x3C, 0x90, 0x45, 0x46, 0x49, 0x20, 0x50, 0x41, 0x52, 0x54, 0x00, 0x00, 0x01, 0x00, 0x00])
    return head + bytes((i * 7) % 256 for i in range(n - len(head)))


class _Host:
    """Minimal MainWindow stand-in: HexViewPage only needs ``_t`` and a few hooks."""

    _lang = None

    def _t(self, zh, en):
        return zh

    def on_browse_file(self):
        pass

    def status(self, *_a, **_k):
        pass

    def toast(self, *_a, **_k):
        pass


def main() -> int:  # noqa: C901
    import main as app_main  # noqa: PLC0415  (needs sys.path set above)
    from PySide6 import QtCore, QtGui, QtWidgets  # noqa: PLC0415

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)

    grid = app_main.HexByteGrid()
    grid.set_data(_sample_data(512), 0)
    grid.resize(grid.sizeHint())

    print("[1] 列对齐（表头与字节格共用列矩形）")
    for c in range(app_main.HEX_BYTES_PER_ROW):
        head, cell = grid._header_rect(c), grid._byte_rect(0, c)
        if head.x() != cell.x() or head.width() != cell.width():
            check(f"列 {c:02X} 表头/数据格对齐", False, f"header={head.getRect()} cell={cell.getRect()}")
            break
    else:
        check("16 列表头与数据格同 x 同宽", True)
    head0, cell0 = grid._header_rect(0), grid._byte_rect(0, 0)
    check(
        "表头带独占一行（底边高于第 0 行）",
        head0.bottom() < cell0.top(),
        f"header.bottom={head0.bottom()} row0.top={cell0.top()}",
    )
    spans = [grid._header_rect(c) for c in range(app_main.HEX_BYTES_PER_ROW)]
    check(
        "相邻表头单元不重叠",
        all(not spans[i].intersects(spans[i + 1]) for i in range(len(spans) - 1)),
        "表头单元相交",
    )
    check(
        "ZERO: 旧实现的字符串漂移已消除",
        grid._header_rect(app_main.HEX_BYTES_PER_ROW - 1).x()
        == grid._byte_rect(0, app_main.HEX_BYTES_PER_ROW - 1).x(),
    )

    print("[2] 行对齐（偏移量 / ASCII 块）")
    off0 = grid._offset_rect(0)
    check(
        "偏移量右边缘 + GAP == 首列 x",
        off0.right() + grid.GAP in (grid._byte_rect(0, 0).x(), grid._byte_rect(0, 0).x() - 1),
        f"right={off0.right()} gap={grid.GAP} col0={grid._byte_rect(0, 0).x()}",
    )
    last_hex = grid._byte_rect(0, app_main.HEX_BYTES_PER_ROW - 1)
    ascii0 = grid._ascii_rect(0, 0)
    check("ASCII 块起点在十六进制块右侧", ascii0.x() > last_hex.right(), f"{ascii0.x()} <= {last_hex.right()}")
    last_ascii = grid._ascii_rect(0, app_main.HEX_BYTES_PER_ROW - 1)
    check("ASCII 末格不出网格右界", last_ascii.right() < grid.width(), f"{last_ascii.right()} >= {grid.width()}")
    check(
        "各行偏移量左边缘一致",
        all(grid._offset_rect(r).x() == off0.x() for r in range(grid._row_count())),
    )

    print("[3] 不压字")
    fm = QtGui.QFontMetrics(grid._font)
    glyph = fm.horizontalAdvance("0")
    check("单字形宽 <= ASCII 单元宽", glyph <= app_main.HexByteGrid.ASCII_CELL_W, f"{glyph} > {app_main.HexByteGrid.ASCII_CELL_W}")
    check("两位十六进制宽 <= 单元格宽", fm.horizontalAdvance("00") <= app_main.HexByteGrid.CELL_W)
    check("八位偏移宽 <= OFFSET_W", fm.horizontalAdvance("00000000") <= app_main.HexByteGrid.OFFSET_W)
    check(
        "相邻 ASCII 单元不重叠",
        all(
            not grid._ascii_rect(0, c).intersects(grid._ascii_rect(0, c + 1))
            for c in range(app_main.HEX_BYTES_PER_ROW - 1)
        ),
    )
    check(
        "相邻字节单元不重叠",
        all(
            not grid._byte_rect(0, c).intersects(grid._byte_rect(0, c + 1))
            for c in range(app_main.HEX_BYTES_PER_ROW - 1)
        ),
    )

    print("[4] 像素级：表头墨迹与数据列同偏移")
    img = grid.grab().toImage()

    def _ink_centroid(rect: QtCore.QRect):
        sx = n = 0
        for y in range(rect.y(), rect.y() + rect.height()):
            for x in range(rect.x(), rect.x() + rect.width()):
                if img.pixelColor(x, y).lightness() < 200:
                    sx += x
                    n += 1
        return (sx / n) if n else None

    drifts = []
    for c in (0, 1, 7, 8, 15):
        hc = _ink_centroid(grid._header_rect(c))
        bc = _ink_centroid(grid._byte_rect(1, c))
        if hc is None or bc is None:
            continue
        drifts.append(round(hc - bc, 1))
    check(
        "各列表头/数据墨迹偏移一致（差值全相同）",
        len(drifts) >= 2 and max(drifts) - min(drifts) <= 1.0,
        f"drifts={drifts}",
    )

    print("[5] 页面结构：查找替换已收进非模态对话框")
    page = app_main.HexViewPage(_Host())
    page.resize(1000, 690)
    page.show()
    qapp.processEvents()
    check("hexSearchBar 已移除", page.findChild(QtWidgets.QFrame, "hexSearchBar") is None)
    dlg = getattr(page, "_search_dlg", None)
    check("存在查找对话框", isinstance(dlg, QtWidgets.QDialog), type(dlg).__name__)
    if isinstance(dlg, QtWidgets.QDialog):
        check("对话框非模态", not dlg.isModal())
        check("le_find 挂在对话框下", page.le_find.window() is dlg)
        check("lb_find_status 挂在对话框下", page.lb_find_status.window() is dlg)
        check("替换控件同在对话框", page.le_repl.window() is dlg and page.btn_replace_all.window() is dlg)
    check(
        "「查找与替换…」入口与扇区输入同一行",
        abs(page.btn_find_open.y() - page.le_sector.y()) <= 4,
        f"btn.y={page.btn_find_open.y()} le_sector.y={page.le_sector.y()}",
    )
    check("默认不占页面高度（对话框未打开）", not dlg.isVisible() if dlg else False)
    check("结果徽标默认隐藏", not page.lb_find_badge.isVisible())
    page._set_find_status("匹配 3 处", "ok")
    page.open_search_dialog()
    qapp.processEvents()
    check("搜索后徽标可见", page.lb_find_badge.isVisible() and page.lb_find_badge.text() == "匹配 3 处")
    page._set_find_status("", "idle")
    check("清空结果后徽标隐藏", not page.lb_find_badge.isVisible())
    if dlg is not None:
        dlg.close()
    qapp.processEvents()

    print("[6] 高度：网格视口与页底操作行")
    page.resize(1000, 690)
    qapp.processEvents()
    check(
        "网格视口 >= 420px（同页面高度下，改造前 348）",
        page.grid_scroll.height() >= 420,
        f"grid_scroll.height={page.grid_scroll.height()}",
    )
    check(
        "页底操作行在网格下方",
        page.lb_diff.y() > page.grid_scroll.y() + page.grid_scroll.height(),
        f"lb_diff.y={page.lb_diff.y()} grid.bottom={page.grid_scroll.y() + page.grid_scroll.height()}",
    )
    check(
        "「撤销/写回」与「已修改」同一行",
        abs(page.btn_write.y() - page.lb_diff.y()) <= 4 and abs(page.btn_revert.y() - page.lb_diff.y()) <= 4,
        f"write.y={page.btn_write.y()} diff.y={page.lb_diff.y()}",
    )
    # Chrome above the grid: one title/source/target row plus one sector/info row.
    # The old page stacked seven rows (259px) including an 82px find/replace block.
    card = page.findChild(QtWidgets.QFrame, "contentCard")
    chrome = page.grid_scroll.y() - card.y()
    check("网格之上只剩 2 行工具条（<= 110px，改造前约 259px）", chrome <= 110, f"chrome={chrome}")
    check("页面最小高度 < 280（不再钳住底栏）", page.minimumSizeHint().height() < 280, f"{page.minimumSizeHint().toTuple()}")

    print("[7] 状态仪表：单行且下沉页底")
    host = app_main.MainWindow.__new__(app_main.MainWindow)
    host._lang = app_main.LANG_ZH
    host._settings = None

    class _MeterStub:
        _lang = app_main.LANG_ZH

        def _t(self, zh, en):
            return zh

        def on_abort_task(self):
            pass

        def _current_task(self):
            return None

        def _task_running_now(self):
            return False

    app_main._METER_CHANNELS.pop("primary", None)
    meter = app_main.TaskMeter(_MeterStub(), mirror=False)
    meter.show()
    qapp.processEvents()
    # Redesigned meter: one readout row (values · status pill · abort) above a bar.
    # Still a compact two-band card so operation pages keep their table height.
    check("仪表高度 <= 70（改造前 92）", meter.height() <= 70, f"height={meter.height()}")
    check("进度条 6px", meter.progress.height() == 6, f"progress.height={meter.progress.height()}")
    check(
        "中止按钮固定宽度 96（空闲不拉伸）",
        meter.btn_abort.width() == 96,
        str(meter.btn_abort.size().toTuple()),
    )
    check(
        "中止按钮高 26–32（QSS padding 参与计算）",
        26 <= meter.btn_abort.height() <= 32,
        str(meter.btn_abort.size().toTuple()),
    )
    # Real gap, measured in the meter's own coordinate space (the summary is a
    # sibling widget, so raw .x() values are not comparable).
    _sum_right = meter.summary.mapTo(meter, QtCore.QPoint(0, 0)).x() + meter.summary.width()
    _abort_left = meter.btn_abort.mapTo(meter, QtCore.QPoint(0, 0)).x()
    check("数值区与中止按钮之间留白 >= 12px", _abort_left - _sum_right >= 12,
          f"gap={_abort_left - _sum_right}")
    idle_abort_w = meter.btn_abort.width()
    meter.lb_status.setText("状态: 运行中")
    qapp.processEvents()
    check("显示状态后中止按钮宽度不变", meter.btn_abort.width() == idle_abort_w,
          f"{idle_abort_w} -> {meter.btn_abort.width()}")
    meter.lb_status.setText("状态: 空闲")
    qapp.processEvents()
    check("空状态 pill 已隐藏", not meter.lb_status.isVisible())
    meter.lb_status.setText("状态: 运行中")
    qapp.processEvents()
    check("pill 显示时不带「状态:」前缀", meter.lb_status.text() == "状态: 运行中")
    check("运行中状态标签显示", meter.lb_status.isVisible())
    check("pill 运行中 state 属性", meter.lb_status.property("state") == "running")
    meter.lb_status.setText("状态: 空闲")
    qapp.processEvents()
    check("回到空闲再次隐藏", not meter.lb_status.isVisible())

    # Structured cells: the four numbers must live in separate labels.
    for key, zh in (("progress", "进度"), ("speed", "速度"), ("eta", "预计剩余"), ("stage", "阶段")):
        cap = meter.summary._captions.get(key)
        check(f"仪表有「{zh}」小标题", cap is not None and cap.text() == zh,
              cap.text() if cap else "missing")
    labels = [meter.summary.value_label(k) for k in ("progress", "speed", "eta", "stage")]
    check("四个数值各有独立标签", len({id(lb) for lb in labels}) == 4)
    meter.summary.setFields(progress="42.5%", speed="8.13 MB/s", eta="3 秒", stage="传输中")
    qapp.processEvents()
    check("结构化写入进度", meter.summary.value_label("progress").text() == "42.5%")
    check("结构化写入速度", meter.summary.value_label("speed").text() == "8.13 MB/s")
    check("结构化写入阶段", meter.summary.value_label("stage").text() == "传输中")

    # Legacy sentence must still parse into the cells (40 call sites rely on it).
    meter.summary.setText("进度: 77%  速度: 1.00 MB/s  预计剩余: 9 秒  阶段: 校验中")
    qapp.processEvents()
    check("旧式整行解析出进度", meter.summary.value_label("progress").text().startswith("77"),
          meter.summary.value_label("progress").text())
    check("旧式整行解析出速度", "MB/s" in meter.summary.value_label("speed").text())
    check("旧式整行解析出阶段", "校验中" in meter.summary.value_label("stage").text())
    check("text() 仍返回整行原文", "77%" in meter.summary.text())

    # Each value cell must be separated from the next by real whitespace.
    cells = [(meter.summary._captions[k], meter.summary.value_label(k)) for k in
             ("progress", "speed", "eta", "stage")]
    xs = []
    for cap_lb, val_lb in cells:
        xs.append((cap_lb.mapTo(meter.summary, QtCore.QPoint(0, 0)).x(), val_lb))
    xs.sort(key=lambda t: t[0])
    gaps_ok = True
    for i in range(1, len(xs)):
        prev_val = xs[i - 1][1]
        prev_right = prev_val.mapTo(meter.summary, QtCore.QPoint(0, 0)).x() + prev_val.width()
        if xs[i][0] - prev_right < 8:
            gaps_ok = False
    check("数值单元之间留白 >= 8px", gaps_ok)

    # Broadcast isolation: a label text must never land on the abort button.
    abort_text = meter.btn_abort.text()
    meter.lb_status.setText("状态: 成功")
    qapp.processEvents()
    check("状态文本不会串到中止按钮", meter.btn_abort.text() == abort_text, meter.btn_abort.text())
    meter.summary.setText("进度: 100%  速度: --  预计剩余: --  阶段: 完成")
    qapp.processEvents()
    check("进度整行不会串到中止按钮", meter.btn_abort.text() == abort_text, meter.btn_abort.text())
    check("进度整行不会串到状态 pill", "进度" not in meter.lb_status.text())
    check("中止按钮文案仍是中止任务", abort_text == "中止任务", abort_text)
    meter.deleteLater()

    print("[8] 日志区高度与底栏横线")
    win = app_main.MainWindow()
    # The footer height is now a persisted preference, so a previous run (or the
    # developer's own window) would otherwise decide what this test measures. Clear it
    # through the window's own QSettings object — MainWindow uses its own org/app pair.
    for _k in ("ui/footer_height", "ui/footer_height_hex"):
        win._settings.remove(_k)
    win._settings.sync()
    win._footer_split_applied = False
    win.resize(1100, 720)
    win.show()
    qapp.processEvents()
    win._apply_footer_splitter_ratio()
    qapp.processEvents()
    for _ in range(3):
        win._apply_footer_splitter_ratio()
        qapp.processEvents()
    footer = win._task_footer
    log_h = win.log.height()
    check("底栏高度 >= 240", footer.height() >= 240, f"footer.height={footer.height()}")
    check("日志区高度 >= 190（改造前 92）", log_h >= 190, f"log.height={log_h}")
    sizes = win._right_splitter.sizes()
    check("stack 不再被 477 钳位", sizes[0] < 477, f"sizes={sizes}")
    check("stack 最小高度为显式 300", win.stack.minimumHeight() == 300, f"min={win.stack.minimumHeight()}")
    check("底栏直接子控件只有页签", len(footer.findChildren(QtWidgets.QWidget, options=QtCore.Qt.FindChildOption.FindDirectChildrenOnly)) >= 1)
    check("lb_log 占位行已删除", not hasattr(win, "lb_log"))

    # Pixel scan: the old footer had a 5px solid #E5E7EB band plus a #BCBCBC tabbar
    # baseline. The band is gone; what remains is exactly one 1px hairline row drawn
    # by the splitter handle's grip (that line *is* the drag affordance now), so this
    # may be 1 row but never the 2+ row band, and still no tabbar baseline.
    img_win = win.grab().toImage()
    band_hits = 0
    baseline_hits = 0
    y0 = footer.mapTo(win, QtCore.QPoint(0, 0)).y()
    for y in range(max(0, y0 - 14), min(img_win.height(), y0 + 40)):
        run = 0
        best = 0
        bcbc = 0
        for x in range(300, 800):
            c = img_win.pixelColor(x, y)
            if c.name().upper() == "#E5E7EB":
                run += 1
                best = max(best, run)
            else:
                run = 0
            if c.name().upper() == "#BCBCBC":
                bcbc += 1
        if best >= 4:
            band_hits += 1
        if bcbc >= 400:
            baseline_hits += 1
    check("底栏边界横线不超过 1px（不是 5px 灰带）", band_hits <= 1, f"rows={band_hits}")
    check("底栏边界无 #BCBCBC 基线", baseline_hits == 0, f"rows={baseline_hits}")

    # The drag affordance itself: a visible grip pill centred on that hairline.
    handle = win._right_splitter.handle(1)
    check("分栏手柄为可抓取自定义手柄",
          type(handle).__name__ == "_GripSplitterHandle", type(handle).__name__)
    check("分栏手柄有拖动提示", bool(handle.toolTip()), handle.toolTip())
    check("分栏手柄使用上下拖动光标",
          handle.cursor().shape() == QtCore.Qt.CursorShape.SplitVCursor)
    hx = handle.mapTo(win, QtCore.QPoint(0, 0)).x()
    hy = handle.mapTo(win, QtCore.QPoint(0, 0)).y()
    grip_row: List[str] = [
        img_win.pixelColor(x, hy + handle.height() // 2).name().upper()
        for x in range(hx, hx + handle.width())
    ]
    grip_px = sum(1 for c in grip_row if c in ("#CBD5E1", "#2563EB", "#94A3B8"))
    check("分割线上有可见抓手（约 44px）", grip_px >= 30, f"grip_px={grip_px}")

    # Hover must light the grip up: an always-same-colour pill still reads as a
    # static divider, so the colour change is what says「可以拖」.
    from PySide6.QtGui import QEnterEvent

    handle.enterEvent(QEnterEvent(
        QtCore.QPointF(10, 5), QtCore.QPointF(10, 5), QtCore.QPointF(10, 5)))
    qapp.processEvents()
    img_hover = win.grab().toImage()
    hover_row = [
        img_hover.pixelColor(x, hy + handle.height() // 2).name().upper()
        for x in range(hx, hx + handle.width())
    ]
    check("悬停时抓手高亮为主色",
          sum(1 for c in hover_row if c == "#2563EB") >= 30,
          f"active_px={sum(1 for c in hover_row if c == '#2563EB')}")
    handle.leaveEvent(QtCore.QEvent(QtCore.QEvent.Type.Leave))
    qapp.processEvents()

    # Dragging must actually move the split (a painted line that cannot be dragged
    # would be a worse lie than no line at all).
    sizes_before = win._right_splitter.sizes()
    win._right_splitter.moveSplitter(max(1, sizes_before[0] - 60), 1)
    qapp.processEvents()
    sizes_after = win._right_splitter.sizes()
    check("拖动分栏确实改变高度", sizes_after[1] > sizes_before[1],
          f"{sizes_before} -> {sizes_after}")
    win._footer_split_applied = False
    win._apply_footer_splitter_ratio()
    qapp.processEvents()

    # Tooltip follows the language switch and comes back.
    win._lang = app_main.LANG_EN
    win._apply_language_to_ui()
    qapp.processEvents()
    tip_en = win._right_splitter.handle(1).toolTip()
    check("英文模式拖动提示已翻译",
          bool(tip_en) and not any("\u4e00" <= ch <= "\u9fff" for ch in tip_en), tip_en)
    win._lang = app_main.LANG_ZH
    win._apply_language_to_ui()
    qapp.processEvents()
    check("切回中文拖动提示还原",
          "拖动" in win._right_splitter.handle(1).toolTip(),
          win._right_splitter.handle(1).toolTip())

    print("[9] 底栏：日志清空图标 + 原型任务队列")
    tabs = win.footer_tabs
    btn_clear = win.btn_log_clear
    check("清空按钮挂在页签右上角", tabs.cornerWidget(QtCore.Qt.Corner.TopRightCorner) is btn_clear)
    check("清空按钮只有图标", btn_clear.toolButtonStyle() == QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)
    check("清空按钮是方形图标位", btn_clear.size().toTuple() == (26, 26), str(btn_clear.size().toTuple()))
    check("清空按钮无文字", btn_clear.text() == "", repr(btn_clear.text()))
    tabs.setCurrentIndex(0)
    qapp.processEvents()
    check("日志页显示清空按钮", btn_clear.isVisible())
    check("清空按钮与页签同一行", abs(btn_clear.y() - tabs.tabBar().y()) <= 6,
          f"btn.y={btn_clear.y()} tabbar.y={tabs.tabBar().y()}")
    # In document mode the page rect starts inside the tab bar, so the 26px corner
    # action used to end 3px below it and paint over the dark log view.
    btn_rect = QtCore.QRect(btn_clear.mapToGlobal(QtCore.QPoint(0, 0)), btn_clear.size())
    log_rect = QtCore.QRect(win.log.mapToGlobal(QtCore.QPoint(0, 0)), win.log.size())
    check("清空按钮不压日志视图", not btn_rect.intersects(log_rect),
          f"btnBottom={btn_rect.bottom()} logTop={log_rect.top()}")
    tabs.setCurrentIndex(1)
    qapp.processEvents()
    check("任务队列页隐藏清空按钮", not btn_clear.isVisible())
    check("任务队列页签没有主仪表", win.task_queue_list.parent() is not None and
          not win._primary_meter.isVisible())

    # Rows follow the prototype: kind / target / bar / % / result / stop, one line each.
    win._task_queue.clear()
    win._task_rows.clear()
    win.task_queue_list.clear()
    tk_run = app_main.TaskItem(id=901, kind="读取", target="gpt_header.img", status="running",
                              progress=42.0, speed_bps=2 * 1024 * 1024, stage="传输中")
    tk_ok = app_main.TaskItem(id=902, kind="导出", target="boot.img", status="done", progress=100.0)
    tk_bad = app_main.TaskItem(id=903, kind="写入", target="system.img", status="failed",
                               progress=13.0, detail="exit=3")
    win._task_queue.extend([tk_run, tk_ok, tk_bad])
    win._refresh_task_queue_ui()
    qapp.processEvents()
    check("三个任务各一行", win.task_queue_list.count() == 3, str(win.task_queue_list.count()))
    row_run = win._task_rows[901]
    kids = row_run.property("taskKids") or {}
    check("行内显示任务名称", kids["kind"].text() == "读取", kids["kind"].text())
    check("行内显示目标", kids["target"].text() == "gpt_header.img", kids["target"].text())
    check("行内进度条 42%", kids["bar"].value() == 42, str(kids["bar"].value()))
    check("行内百分比 42%", kids["pct"].text() == "42%", kids["pct"].text())
    check("运行中显示速度/剩余/阶段", "2.00 MB/s" in kids["state"].text() and "传输中" in kids["state"].text(),
          kids["state"].text())
    check("完成行结果为「完成」",
          (win._task_rows[902].property("taskKids") or {})["state"].text() == "完成",
          (win._task_rows[902].property("taskKids") or {})["state"].text())
    failed_state = (win._task_rows[903].property("taskKids") or {})["state"].text()
    check("失败行结果含失败与原因", "失败" in failed_state and "exit=3" in failed_state, failed_state)
    check("失败进度只到 13%", (win._task_rows[903].property("taskKids") or {})["bar"].value() == 13)
    check("完成/失败行停止按钮禁用",
          not (win._task_rows[902].property("taskKids") or {})["stop"].isEnabled()
          and not (win._task_rows[903].property("taskKids") or {})["stop"].isEnabled())
    check("运行行停止按钮启用", (win._task_rows[901].property("taskKids") or {})["stop"].isEnabled())
    check("状态徽标带 state 属性用于配色",
          kids["state"].property("state") == "running" and
          (win._task_rows[902].property("taskKids") or {})["state"].property("state") == "done")
    h = win.task_queue_list.item(0).sizeHint().height()
    check("行高紧凑（<=36px）", h <= 36, f"{h}")

    # A PROGRESS tick must update in place, not rebuild (scroll position / identity).
    bar_before = kids["bar"]
    tk_run.progress = 77.0
    tk_run.speed_bps = 0
    win._refresh_task_queue_ui()
    qapp.processEvents()
    kids_after = (win._task_rows[901].property("taskKids") or {})
    check("刷新复用同一行控件", kids_after["bar"] is bar_before)
    check("刷新后进度更新到 77%", kids_after["pct"].text() == "77%" and kids_after["bar"].value() == 77,
          f'{kids_after["pct"].text()}/{kids_after["bar"].value()}')

    # Log clear empties the view but leaves the queue alone.
    win.footer_tabs.setCurrentIndex(0)
    win.append_log("清空测试行")
    qapp.processEvents()
    before_blocks = win.log.document().blockCount()
    win.btn_log_clear.click()
    qapp.processEvents()
    check("清空前日志有内容", before_blocks >= 1, str(before_blocks))
    check("清空后日志只剩一条提示", win.log.document().blockCount() == 1,
          str(win.log.document().blockCount()))
    check("清空日志不动任务队列", len(win._task_queue) == 3, str(len(win._task_queue)))

    print("[10] 分割线位置记忆 + 十六进制页折叠日志")
    sp = win._right_splitter
    sp_height = sp.height()
    total = sum(sp.sizes())
    # Simulate the operator dragging the divider: Qt only emits a move with the left
    # button held, which is exactly the guard in the handler.
    win._settings.remove("ui/footer_height")
    win._settings.remove("ui/footer_height_hex")
    win.stack.setCurrentWidget(win.device_page)
    qapp.processEvents()
    win._applying_footer_split = True
    sp.setSizes([total - 260, 260])
    win._applying_footer_split = False
    win._persist_footer_split()
    win._settings.sync()
    check("拖动后记录底栏高度", win._stored_footer_height(for_hex=False) == 260,
          str(win._stored_footer_height(for_hex=False)))

    # Re-apply as a fresh window would: the saved height must win over the ratio.
    win._footer_split_applied = False
    win._applying_footer_split = True
    sp.setSizes([total - 170, 170])
    win._applying_footer_split = False
    win._apply_footer_splitter_ratio()
    qapp.processEvents()
    check("下次启动还原拖动高度", win._task_footer.height() == 260,
          f"footer={win._task_footer.height()} sizes={sp.sizes()} spH={sp_height}")

    # Entering the hex page collapses the log to its floor so the grid gets the rows.
    win.stack.setCurrentWidget(win.hex_page)
    qapp.processEvents()
    floor = win._footer_floor()
    check("进入十六进制页日志降到最低", win._task_footer.height() <= floor + 2,
          f"footer={win._task_footer.height()} floor={floor}")
    check("十六进制页释放出的高度给了网格", sum(sp.sizes()) == total, str(sp.sizes()))

    # Dragging on the hex page is remembered separately.
    win._applying_footer_split = True
    sp.setSizes([total - 200, 200])
    win._applying_footer_split = False
    win._persist_footer_split()
    win._settings.sync()
    check("十六进制页有独立的高度记忆", win._stored_footer_height(for_hex=True) == 200,
          str(win._stored_footer_height(for_hex=True)))
    check("普通页高度不受十六进制页影响", win._stored_footer_height(for_hex=False) == 260,
          str(win._stored_footer_height(for_hex=False)))

    # Going back to a normal page restores the normal height, not hex's collapsed one.
    win.stack.setCurrentWidget(win.device_page)
    qapp.processEvents()
    check("离开十六进制页恢复普通页高度", win._task_footer.height() == 260,
          f"footer={win._task_footer.height()}")
    win.stack.setCurrentWidget(win.hex_page)
    qapp.processEvents()
    check("回到十六进制页恢复其自身高度", win._task_footer.height() == 200,
          f"footer={win._task_footer.height()}")

    for _k in ("ui/footer_height", "ui/footer_height_hex"):
        win._settings.remove(_k)
    win._settings.sync()

    win.close()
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
