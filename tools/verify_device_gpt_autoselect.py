"""设备插入自检与自动选盘的验收（离屏，跑在真实 MainWindow 上）。

覆盖三层，都是本轮新增、以后容易被改坏的：

1. **GPT 解析**（纯函数）：有效 GPT / 无签名 / 无 EFI PART / 空分区项 / 截断数组；
2. **自动选盘**：有可用 GPT 优先、品牌盘优先、有容量优先、稳定排序；
3. **接线**：热插拔探测完成后自动选中并在选择条与卡片上标注。

用法：``python tools/verify_device_gpt_autoselect.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import struct
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtWidgets  # noqa: E402

import gpt_probe  # noqa: E402
from disk_backend.common import DiskInfo, preferred_burner_disk_index  # noqa: E402

CHECKS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond), detail))
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not cond else ""))


def make_disk(number: int, size_gb: float = 8, family: str = "generic") -> DiskInfo:
    return DiskInfo(
        number=number,
        friendly_name=f"Disk {number}",
        size_bytes=int(size_gb * (1024**3)),
        bus_type="USB",
        model="m",
        reader_family=family,
    )


def build_gpt(entries=("boot", "system", "userdata"), *, entry_size=128, declared=None) -> tuple:
    """构造 (mbr, header, entries) 三个扇区块，用于解析测试。"""
    sector = 512
    mbr = bytearray(sector)
    mbr[510:512] = b"\x55\xAA"
    count = len(entries) if declared is None else declared
    array = bytearray(max(1, len(entries)) * entry_size)
    for i, name in enumerate(entries):
        off = i * entry_size
        array[off : off + 16] = bytes(range(1, 17))  # 非空类型 GUID
        enc = name.encode("utf-16-le")[:72]
        array[off + 56 : off + 56 + len(enc)] = enc
    header = bytearray(sector)
    header[0:8] = b"EFI PART"
    header[56:72] = bytes(range(16))
    struct.pack_into("<Q", header, 72, 2)  # 分区项数组的 LBA
    struct.pack_into("<II", header, 80, count, entry_size)
    return bytes(mbr), bytes(header), bytes(array)


def test_parse() -> None:
    mbr, hdr, ents = build_gpt()
    p = gpt_probe.parse_gpt(mbr, hdr, ents)
    check("有效 GPT 被识别", p.has_gpt and p.is_usable and p.partition_count == 3, str(p))
    check("分区名解析", p.names[:3] == ("boot", "system", "userdata"), str(p.names))
    check("bool 语义即可用", bool(p) is True)
    check("磁盘 GUID 有值", bool(p.disk_guid))

    bad_mbr = bytearray(mbr)
    bad_mbr[510:512] = b"\x00\x00"
    check("缺 0x55AA 被判否", not gpt_probe.parse_gpt(bytes(bad_mbr), hdr, ents))

    bad_hdr = bytearray(hdr)
    bad_hdr[0:8] = b"XXXXXXXX"
    check("缺 EFI PART 被判否", not gpt_probe.parse_gpt(mbr, bytes(bad_hdr), ents))

    empty = gpt_probe.parse_gpt(mbr, hdr, b"")
    check("只有表头没有分区项 → 有 GPT 但不可用", empty.has_gpt and not empty.is_usable, str(empty))

    truncated = gpt_probe.parse_gpt(mbr, hdr, ents[: 128 * 2])
    check("截断的数组只解析已读部分", truncated.partition_count == 2, str(truncated))

    insane = bytearray(hdr)
    struct.pack_into("<II", insane, 80, 999999, 0)
    check("entry_size=0 不崩溃", gpt_probe.parse_gpt(mbr, bytes(insane), ents).has_gpt)

    huge = bytearray(hdr)
    struct.pack_into("<II", huge, 80, 999999, 128)
    check("声明的条目数巨大时不越界", gpt_probe.parse_gpt(mbr, bytes(huge), ents).partition_count == 3)

    # 读不到 ≠ 没有 GPT：无权限时必须标记 readable=False，调用方按「未知」处理。
    unreadable = gpt_probe.read_gpt_probe(r"\\.\NoSuchDevice99")
    check("读不到设备时不抛异常", isinstance(unreadable, gpt_probe.GptProbe))
    check("读不到设备时标记为不可读", unreadable.readable is False, str(unreadable))
    check("不可读不等于无 GPT 的断言", not unreadable.is_usable and unreadable.has_gpt is False)


def test_autoselect() -> None:
    disks = [make_disk(4, 32), make_disk(2, 8, "emmc_u3_plus"), make_disk(7, 64)]
    idx = preferred_burner_disk_index(disks, {})
    check("无 GPT 信息时按品牌盘优先", idx == 1, f"idx={idx}")

    idx = preferred_burner_disk_index(disks, {7: True})
    check("有可用 GPT 时优先选它", idx == 2, f"idx={idx}")

    idx = preferred_burner_disk_index(disks, {7: False, 1: True})
    check("确认无 GPT 的让位给有 GPT 的", idx == 1, f"idx={idx}")

    same = [make_disk(5, 8), make_disk(3, 8)]
    idx = preferred_burner_disk_index(same, {})
    check("同等条件下按盘号稳定排序", idx == 1, f"idx={idx}")

    zero = [make_disk(9, 0), make_disk(8, 16)]
    idx = preferred_burner_disk_index(zero, {})
    check("容量为 0 的排在后面", idx == 1, f"idx={idx}")

    check("空列表返回 -1", preferred_burner_disk_index([], {}) == -1)


def test_wiring() -> None:
    import main as app_main
    from ui import theme

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    win = app_main.MainWindow()
    win.resize(1240, 860)
    win.show()
    qapp.processEvents()

    disks = [make_disk(11, 8, "emmc_u3_plus"), make_disk(12, 16)]
    win._disks = disks
    win._suppress_disk_changed = True
    win.combo_disk.clear()
    for d in disks:
        win.combo_disk.addItem(d.display)
    win._suppress_disk_changed = False

    # 模拟探测结果：盘 12 有可用 GPT，盘 11 没有 → 应自动选中 12。
    win._gpt_probe_by_disk = {
        11: gpt_probe.GptProbe(has_gpt=True, partition_count=0, reason="empty"),
        12: gpt_probe.GptProbe(has_gpt=True, partition_count=5, names=("a", "b")),
    }
    win._auto_select_burner_disk(announce=False)
    qapp.processEvents()
    cur = win.current_disk()
    check("探测后自动选中带 GPT 的磁盘", cur is not None and int(cur.number) == 12, str(cur))

    win._refresh_gpt_probe_hint()
    qapp.processEvents()
    check("选择条显示 GPT 提示", win.lb_disk_picker_gpt.isVisible() or not win.isVisible(), "label hidden")
    check("提示文案含分区数", "5" in win.lb_disk_picker_gpt.text(), win.lb_disk_picker_gpt.text())
    check("提示为 ok 语气", win.lb_disk_picker_gpt.property("tone") == "ok")

    # 卡片渲染必须带上选中框与 GPT 说明。
    win._open_disk_picker_popup()
    qapp.processEvents()
    pop = win._disk_picker_popup
    labels = pop.findChildren(QtWidgets.QLabel)
    check("卡片有选中框控件", any(l.objectName() == "diskCardCheck" for l in labels))
    check(
        "选中框只有一个被打勾",
        sum(1 for l in labels if l.objectName() == "diskCardCheck" and l.property("checked")) == 1,
    )
    check("卡片显示 GPT 说明", any(l.objectName() == "diskCardGpt" for l in labels))
    win._close_disk_picker_popup()
    qapp.processEvents()

    # 从未探测过的磁盘插入时，探测函数应把结果写回并触发自动选中。
    win._gpt_probe_by_disk = {}
    win._disks = [make_disk(21, 8)]
    called = {}
    real = win._run_in_thread

    def fake(fn, done_cb):
        called["ran"] = True
        # 与真实 Worker 一致：异常不抛出，而是作为 err 交给回调。
        try:
            res, err = fn(), None
        except Exception as e:  # noqa: BLE001
            res, err = None, e
        done_cb(res, err, None)

    win._run_in_thread = fake  # type: ignore[method-assign]
    try:
        win._probe_inserted_disks_gpt(win._disks)
    finally:
        win._run_in_thread = real  # type: ignore[method-assign]
    check("插入后触发 GPT 探测", called.get("ran") is True)
    check("探测结果被记录", 21 in win._gpt_probe_by_disk)

    # 不可读的探测不能进 ready map（否则被当成「没有 GPT」，永远选不中）。
    win._gpt_probe_by_disk = {
        51: gpt_probe.GptProbe(reason="Access denied", readable=False),
        52: gpt_probe.GptProbe(has_gpt=True, partition_count=2),
    }
    ready = win._gpt_probe_ready_map()
    check("不可读的磁盘不进 ready map", 51 not in ready, str(ready))
    check("可读的磁盘进 ready map", ready.get(52) is True, str(ready))

    # 扫描完成路径（非热插拔）也必须触发自检与自动选中。
    win._disks = [make_disk(61, 8, "emmc_u3_plus"), make_disk(62, 32)]
    win._gpt_probe_by_disk = {}
    probe_calls = []
    real_probe = win._probe_inserted_disks_gpt
    win._probe_inserted_disks_gpt = lambda disks=None: probe_calls.append(disks)  # type: ignore[method-assign]
    try:
        win._apply_disk_scan_result(list(win._disks), None)
    finally:
        win._probe_inserted_disks_gpt = real_probe  # type: ignore[method-assign]
    check("扫描完成后触发 GPT 自检", len(probe_calls) == 1, str(len(probe_calls)))

    # 拔出的磁盘缓存必须失效，否则同盘号重插会沿用旧结论。
    win._gpt_probe_by_disk = {71: gpt_probe.GptProbe(has_gpt=True, partition_count=1)}
    win._disks = [make_disk(72, 8)]
    win._run_in_thread = lambda fn, cb: None  # type: ignore[method-assign]
    try:
        win._probe_inserted_disks_gpt(win._disks)
    finally:
        win._run_in_thread = real  # type: ignore[method-assign]
    check("拔出的磁盘缓存被清除", 71 not in win._gpt_probe_by_disk, str(win._gpt_probe_by_disk))

    # 已有合格设备在用：新设备插入不应夺走选择，而是询问；拒绝后不再追问。
    win._gpt_probe_by_disk = {
        31: gpt_probe.GptProbe(has_gpt=True, partition_count=4),
        32: gpt_probe.GptProbe(has_gpt=True, partition_count=9),
    }
    win._switch_declined = set()
    win._disks = [make_disk(31, 8), make_disk(32, 64)]
    win._suppress_disk_changed = True
    win.combo_disk.clear()
    for d in win._disks:
        win.combo_disk.addItem(d.display)
    win.combo_disk.setCurrentIndex(0)
    win._suppress_disk_changed = False

    asked = []

    def decline(cur, target):
        asked.append((int(cur.number), int(target.number)))
        return False

    real_confirm = win._confirm_disk_switch
    win._confirm_disk_switch = decline  # type: ignore[method-assign]
    try:
        win._auto_select_burner_disk(announce=False)
        qapp.processEvents()
        cur = win.current_disk()
        check("已有合格设备时先询问", asked == [(31, 32)], str(asked))
        check("用户拒绝后保持原选择", cur is not None and int(cur.number) == 31, str(cur))
        check("拒绝被记住", 32 in win._switch_declined)

        asked.clear()
        win._auto_select_burner_disk(announce=False)
        qapp.processEvents()
        check("同一设备不再追问", asked == [], str(asked))

        win._switch_declined = set()
        win._confirm_disk_switch = lambda cur, target: True  # type: ignore[method-assign]
        win._auto_select_burner_disk(announce=False)
        qapp.processEvents()
        cur = win.current_disk()
        check("用户同意后切换", cur is not None and int(cur.number) == 32, str(cur))
    finally:
        win._confirm_disk_switch = real_confirm  # type: ignore[method-assign]

    # 当前设备没有可用 GPT 时，应当直接切换到有 GPT 的新设备（不问）。
    win._gpt_probe_by_disk = {41: gpt_probe.GptProbe(has_gpt=True, partition_count=0), 42: gpt_probe.GptProbe(has_gpt=True, partition_count=3)}
    win._disks = [make_disk(41, 8), make_disk(42, 16)]
    win._suppress_disk_changed = True
    win.combo_disk.clear()
    for d in win._disks:
        win.combo_disk.addItem(d.display)
    win.combo_disk.setCurrentIndex(0)
    win._suppress_disk_changed = False
    asked.clear()
    win._confirm_disk_switch = decline  # type: ignore[method-assign]
    try:
        win._auto_select_burner_disk(announce=False)
        qapp.processEvents()
        cur = win.current_disk()
        check("当前设备不合格时直接切换", cur is not None and int(cur.number) == 42, str(cur))
        check("这种情况下不弹窗", asked == [], str(asked))
    finally:
        win._confirm_disk_switch = real_confirm  # type: ignore[method-assign]

    # --- 结论一致性：选择条 / 卡片 / 信息区只能有一个 GPT 结论 ---
    # 不可读（无权限 / 离线）是「未知」，绝不能在选择条上显示成「无 GPT」。
    win._disks = [make_disk(81, 8, "emmc_u3_plus")]
    win._suppress_disk_changed = True
    win.combo_disk.clear()
    win.combo_disk.addItem(win._disks[0].display)
    win.combo_disk.setCurrentIndex(0)
    win._suppress_disk_changed = False
    win._reset_gpt_detect_status()
    win._gpt_probe_by_disk = {81: gpt_probe.GptProbe(reason="Access denied", readable=False)}
    win._refresh_gpt_probe_hint()
    qapp.processEvents()
    txt = win.lb_disk_picker_gpt.text()
    check("不可读时不显示「无 GPT」", "无 GPT" not in txt and "No GPT" not in txt, txt)
    check("不可读时显示为未知", win.lb_disk_picker_gpt.property("tone") == "busy", txt)

    # 分区检测完成后，选择条必须与检测计数一致（而不是沿用旧探测结论）。
    win._gpt_probe_by_disk = {81: gpt_probe.GptProbe(has_gpt=False, reason="stale")}
    win._gpt_detect_disk = 81
    win._gpt_detect_ok = True
    win._gpt_detect_count = 7
    win._gpt_detect_busy = False
    win._gpt_detect_unreadable = False
    win._gpt = {"gpt_header": {"disk_guid": "g-81"}, "partitions": [{"name": f"p{i}"} for i in range(7)]}
    win._refresh_gpt_probe_hint()
    qapp.processEvents()
    check("检测后选择条与检测计数一致", "7" in win.lb_disk_picker_gpt.text(), win.lb_disk_picker_gpt.text())
    check("检测后选择条为 ok 语气", win.lb_disk_picker_gpt.property("tone") == "ok")

    # 检测读失败：既不能报「无 GPT」，也不能把分区表当成空的。
    win._gpt_detect_ok = False
    win._gpt_detect_unreadable = True
    win._gpt_detect_error = "Access is denied"
    win._gpt = None
    win._refresh_gpt_detect_status_label()
    win._refresh_gpt_probe_hint()
    qapp.processEvents()
    check(
        "检测失败不报「未识别到 GPT 分区」",
        "未识别到 GPT 分区" not in win.lb_gpt_detect_status.text(),
        win.lb_gpt_detect_status.text(),
    )

    # --- 断开后重新同步 ---
    win._disks = [make_disk(91, 8), make_disk(92, 16)]
    win._suppress_disk_changed = True
    win.combo_disk.clear()
    for d in win._disks:
        win.combo_disk.addItem(d.display)
    win.combo_disk.setCurrentIndex(0)
    win._suppress_disk_changed = False
    win._gpt_probe_by_disk = {
        91: gpt_probe.GptProbe(has_gpt=True, partition_count=3),
        92: gpt_probe.GptProbe(has_gpt=True, partition_count=4),
    }
    win._gpt_detect_disk = 91
    win._gpt_detect_ok = True
    win._gpt_detect_count = 3
    win._gpt_detect_busy = False
    win._gpt = {"partitions": [{"name": "a"}]}
    win._auto_selected_disk = 91
    calls = []
    real_probe_conn = win._probe_device_connection_async
    real_start_detect = win._start_gpt_detect
    win._probe_device_connection_async = lambda: calls.append("online")  # type: ignore[method-assign]
    win._start_gpt_detect = lambda auto=False: calls.append(f"detect:{auto}")  # type: ignore[method-assign]
    try:
        win._remove_disk_from_list(91)
        qapp.processEvents()
    finally:
        win._probe_device_connection_async = real_probe_conn  # type: ignore[method-assign]
        win._start_gpt_detect = real_start_detect  # type: ignore[method-assign]
    check("断开后从列表移除", [int(d.number) for d in win._disks] == [92], str(win._disks))
    check("断开后选中剩余设备", win.current_disk() is not None and int(win.current_disk().number) == 92)
    check("断开后清空旧分区表", win._gpt is None and win.table.rowCount() == 0)
    check("断开后清除该盘的探测缓存", 91 not in win._gpt_probe_by_disk, str(win._gpt_probe_by_disk))
    check("断开后重新探测在线状态", "online" in calls, str(calls))
    check("断开后对新设备重跑分区检测", "detect:True" in calls, str(calls))

    # 全部断开：不能残留分区表或旧设备结论。
    win._remove_disk_from_list(92)
    qapp.processEvents()
    check("全部断开后列表为空", win._disks == [], str(win._disks))
    check("全部断开后无选中设备", win.current_disk() is None)

    win.close()
    qapp.processEvents()


def test_partition_identity() -> None:
    """类型 GUID 相同的分区必须仍能区分（真实 eMMC 的 21 个分区就是如此）。"""
    import main as app_main

    same_type = "ebd0a0a2-b9e5-4433-87c0-68b6b72699c7"
    label, _color = app_main.partition_type_label(same_type)
    check("已知类型显示短标签", label == "data", label)

    guids = [
        "ccc864d7-0000-4000-8000-00000000f3ea",
        "9b24b7a2-0000-4000-8000-0000000083d6",
    ]
    shorts = [app_main.short_guid(g) for g in guids]
    check("短 GUID 足够区分不同分区", shorts[0] != shorts[1], str(shorts))
    check("短 GUID 远短于完整 GUID", all(len(s) < 20 for s in shorts), str(shorts))
    check("空 GUID 有占位符", app_main.short_guid("") == "—")
    check("非标准格式不崩溃", bool(app_main.short_guid("abcdef")))

    # 表结构：两张表都要有「分区GUID」列，且列常量与表头一一对应。
    from PySide6 import QtWidgets as _QW

    qapp = _QW.QApplication.instance() or _QW.QApplication(sys.argv[:1])
    win = app_main.MainWindow()
    try:
        check("主表列数与表头一致", win.table.columnCount() == len(
            ["选", "#", "分区名称", "起始LBA(hex)", "结束LBA(hex)", "起始偏移(hex)", "大小", "TypeGUID", "分区GUID", "读出状态", "文件路径", "写入状态", "备份"]
        ), str(win.table.columnCount()))
        hdr = [win.table.horizontalHeaderItem(i).text() for i in range(win.table.columnCount())]
        check("主表有分区GUID列", hdr[win.COL_PART_GUID] in ("分区GUID", "Partition GUID"), str(hdr))
        check("主表备份列仍在最后", hdr[win.COL_BACKUP] in ("备份", "Backup"), str(hdr))
        check("镜像表容得下共享列常量", win.image_table.columnCount() > win.COL_WRITE_STATUS, str(win.image_table.columnCount()))
    finally:
        win.close()
        qapp.processEvents()


def main() -> int:
    print("[GPT 解析]")
    test_parse()
    print("[自动选盘]")
    test_autoselect()
    print("[界面接线]")
    test_wiring()
    print("[分区标识]")
    test_partition_identity()
    failed = [n for n, ok, _ in CHECKS if not ok]
    print()
    if failed:
        print(f"FAILED ({len(failed)}): {failed}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
