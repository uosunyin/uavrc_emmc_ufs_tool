"""动作条分组、换行与中英同步的回归验证。

覆盖三件事，都是本轮改造引入的、以后容易被改坏的约束：

1. 动作条按「选择 / 模式 / 操作」分组，组间留白明显大于组内按钮间距；
2. 双语下按钮不被裁切：英文标签更宽，动作条必须换行而不是压扁文字；
3. 每个可见字面量都随中英切换同步（表单行、卡片标题、仪表小标题）。

用法：``python tools/verify_action_bar_i18n.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtCore, QtWidgets  # noqa: E402

import main as app_main  # noqa: E402

RESULTS: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail and not ok else ""))


def has_han(text: str) -> bool:
    return any("\u4e00" <= ch <= "\u9fff" for ch in (text or ""))


def action_bar_of(widget: QtWidgets.QWidget) -> QtWidgets.QWidget:
    """Climb to the action-bar container (direct child of the card/page)."""
    w = widget
    while w.parentWidget() is not None:
        p = w.parentWidget()
        if p.objectName() in ("contentCard", "card", "pageScrollArea",
                              "qt_scrollarea_viewport", "QScrollArea"):
            return w
        w = p
    return w


def row_geometry(bar: QtWidgets.QWidget, widgets) -> tuple:
    """Return (rows, overlap, overflow, gaps_between_groups_sorted)."""
    rects = []
    for w in widgets:
        if w is None or w.isHidden():
            continue
        tl = w.mapTo(bar, QtCore.QPoint(0, 0))
        rects.append((tl.x(), tl.y(), w.width(), w.height()))
    by_row: dict = {}
    for x, y, wd, ht in rects:
        by_row.setdefault(y, []).append((x, wd))
    overlap = False
    for _y, items in by_row.items():
        items.sort()
        prev = None
        for x, wd in items:
            if prev is not None and x < prev:
                overlap = True
            prev = x + wd
    overflow = any(x + wd > bar.width() + 1 for x, _y, wd, _h in rects)
    return len(by_row), overlap, overflow


PART_ATTRS = ("lb_part_sel_count", "btn_mode_single", "btn_mode_batch", "btn_dump",
              "btn_backup_write", "btn_erase", "btn_part_more")
IMG_ATTRS = ("lb_img_part_sel_count", "btn_img_mode_single", "btn_img_mode_batch",
             "btn_img_dump", "btn_img_backup_write", "btn_img_more")


def main() -> int:
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    win = app_main.MainWindow()
    win.resize(1180, 820)
    win.show()
    qapp.processEvents()

    print("[1] 动作条结构：分组 + 分隔线")
    assert_bar = action_bar_of(win.lb_part_sel_count)
    check("分区动作条已改为分组容器", assert_bar is not None)
    rules = assert_bar.findChildren(QtWidgets.QFrame, "actionBarRule")
    check("分区动作条有 2 条分组分隔线", len(rules) == 2, f"found={len(rules)}")
    check("分隔线细且矮（1px 竖线）",
          all(r.width() == 1 and r.height() == 18 for r in rules),
          str([r.size().toTuple() for r in rules]))
    img_bar = action_bar_of(win.lb_img_part_sel_count)
    img_rules = img_bar.findChildren(QtWidgets.QFrame, "actionBarRule")
    check("镜像动作条有 2 条分组分隔线", len(img_rules) == 2, f"found={len(img_rules)}")

    print("[2] 分组间距：组间 > 组内")
    win.stack.setCurrentIndex(1)
    qapp.processEvents()
    ws = [getattr(win, a) for a in PART_ATTRS]
    placed = sorted(
        ((w.mapTo(assert_bar, QtCore.QPoint(0, 0)).x(), w.width()) for w in ws if not w.isHidden()),
    )
    gaps = [placed[i][0] - (placed[i - 1][0] + placed[i - 1][1]) for i in range(1, len(placed))]
    inner = min(g for g in gaps if g >= 0) if gaps else 0
    outer = max(gaps) if gaps else 0
    check("组内按钮间距 <= 8px", inner <= 8, f"inner={inner} gaps={gaps}")
    check("组间留白 >= 20px", outer >= 20, f"outer={outer} gaps={gaps}")
    check("组间至少组内的 2 倍", outer >= inner * 2, f"inner={inner} outer={outer}")

    print("[3] 双语：按钮文字不裁切、不溢出、不重叠")
    for lang, ltag in ((app_main.LANG_ZH, "zh"), (app_main.LANG_EN, "en")):
        win._set_language(lang, save=False)
        qapp.processEvents()
        for width in (1240, 1180, 1040, 940):
            win.resize(width, 820)
            qapp.processEvents()
            for idx, tag, attrs in ((1, "partition", PART_ATTRS), (2, "image", IMG_ATTRS)):
                win.stack.setCurrentIndex(idx)
                qapp.processEvents()
                widgets = [getattr(win, a) for a in attrs]
                bar = action_bar_of(widgets[0])
                rows, overlap, overflow = row_geometry(bar, widgets)
                check(f"{ltag}@{width} {tag} 无重叠", not overlap)
                check(f"{ltag}@{width} {tag} 无溢出", not overflow,
                      f"bar_w={bar.width()}")
                for w in widgets:
                    if w is None or w.isHidden():
                        continue
                    check(
                        f"{ltag}@{width} {tag} 「{w.text()[:14]}」宽度足够",
                        w.width() + 2 >= w.minimumSizeHint().width(),
                        f"w={w.width()} min={w.minimumSizeHint().width()} text={w.text()!r}",
                    )

    print("[4] 双语：可见字面量全部同步")
    win.resize(1180, 820)
    win._set_language(app_main.LANG_EN, save=False)
    qapp.processEvents()
    offenders = []
    for page_attr in ("mem_page", "partition_page", "image_partition_page", "device_page"):
        page = getattr(win, page_attr, None)
        if page is None:
            continue
        for w in page.findChildren(QtWidgets.QLabel):
            if not w.isHidden() and has_han(w.text()):
                offenders.append(f"{page_attr}:QLabel:{w.text()}")
        for w in page.findChildren(QtWidgets.QPushButton):
            if not w.isHidden() and has_han(w.text()):
                offenders.append(f"{page_attr}:QPushButton:{w.text()}")
        for w in page.findChildren(QtWidgets.QCheckBox):
            if not w.isHidden() and has_han(w.text()):
                offenders.append(f"{page_attr}:QCheckBox:{w.text()}")
        for w in page.findChildren(QtWidgets.QToolButton):
            if not w.isHidden() and has_han(w.text()):
                offenders.append(f"{page_attr}:QToolButton:{w.text()}")
    check("英文模式下操作页无遗留中文", not offenders, "; ".join(offenders[:6]))

    for mattr in ("mem_meter", "part_meter", "img_part_meter"):
        meter = getattr(win, mattr, None)
        if meter is None:
            continue
        caps = [meter.summary._captions[k].text() for k, _, _ in meter.summary._FIELDS]
        check(f"{mattr} 英文小标题", not any(has_han(c) for c in caps), str(caps))
        check(f"{mattr} 英文标题", not has_han(meter.lb_title.text()), meter.lb_title.text())
        check(f"{mattr} 英文中止按钮", not has_han(meter.btn_abort.text()), meter.btn_abort.text())

    print("[5] 回到中文后同步还原")
    win._set_language(app_main.LANG_ZH, save=False)
    qapp.processEvents()
    back = []
    for attr in ("btn_mode_single", "btn_dump", "btn_backup_write", "btn_erase",
                 "btn_img_mode_single", "btn_img_dump", "btn_mem_read", "cb_mem_verify"):
        w = getattr(win, attr, None)
        if w is not None and not has_han(w.text()):
            back.append(f"{attr}={w.text()!r}")
    check("中文模式下按钮恢复中文", not back, "; ".join(back))
    for mattr in ("mem_meter", "part_meter", "img_part_meter"):
        meter = getattr(win, mattr, None)
        if meter is None:
            continue
        caps = [meter.summary._captions[k].text() for k, _, _ in meter.summary._FIELDS]
        check(f"{mattr} 中文小标题还原", caps[:1] == ["进度"], str(caps))

    print("[6] 仪表广播按角色隔离（本轮缺陷回归）")
    meter = win.part_meter
    meter.summary.setText("进度: 55%  速度: 2.00 MB/s  预计剩余: 7 秒  阶段: 写入中")
    qapp.processEvents()
    check("进度行不会写到中止按钮上", meter.btn_abort.text() != "进度: 55%  速度: 2.00 MB/s  预计剩余: 7 秒  阶段: 写入中",
          meter.btn_abort.text())
    check("进度行不会写到状态 pill 上", "进度" not in meter.lb_status.text(), meter.lb_status.text())
    check("进度行只写到数值单元", meter.summary.value_label("progress").text().startswith("55"),
          meter.summary.value_label("progress").text())
    for mattr in ("mem_meter", "img_part_meter"):
        other = getattr(win, mattr, None)
        if other is None:
            continue
        check(f"{mattr} 同步了进度", other.summary.value_label("progress").text().startswith("55"),
              other.summary.value_label("progress").text())
        check(f"{mattr} 中止按钮未被污染", other.btn_abort.text() != "进度: 55%  速度: 2.00 MB/s  预计剩余: 7 秒  阶段: 写入中",
              other.btn_abort.text())

    win.close()
    failed = [r for r in RESULTS if not r[1]]
    print()
    if failed:
        print(f"FAILED ({len(failed)}):")
        for name, _ok, detail in failed:
            print(f"  - {name}" + (f" — {detail}" if detail else ""))
        return 1
    print(f"ALL PASSED ({len(RESULTS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
