"""断言脚本：日志区重构（镜像仪表）与十六进制查找/替换。

覆盖内容全部是可以在离屏（``QT_QPA_PLATFORM=offscreen``）跑的纯逻辑与控件级断言，
不触碰真实磁盘：

1. ``parse_hex_pattern`` / ``parse_ascii_pattern`` 的合法与非法输入；
2. ``find_all_offsets`` 的重叠命中、跨块边界命中、无命中；
3. ``replace_at_offsets`` 的等长校验与逐处覆写；
4. ``hex_span_for_offsets`` 的扇区对齐（命中落在首/末扇区）；
5. 镜像仪表：主仪表 ``setValue`` / ``setRange`` / ``setText`` / ``setEnabled``
   同步到页内镜像；
6. 底栏结构：``_task_footer`` 的直接子控件里不再有进度条 / 状态标签 / 中止按钮；
7. 文件模式的「全部匹配 → 全部替换」回读校验、备份文件存在、文件大小不变。

用法（仓库根目录）::

    python tools/verify_hex_search_meter.py
"""

from __future__ import annotations

import os
import sys
import tempfile
import traceback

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


def main() -> int:
    import main as app_main  # noqa: PLC0415  (needs sys.path set above)

    print("[1] 模式解析")
    expect_eq("hex: 'DE AD BE EF'", app_main.parse_hex_pattern("DE AD BE EF"), bytes([0xDE, 0xAD, 0xBE, 0xEF]))
    expect_eq("hex: 'deadbeef'", app_main.parse_hex_pattern("deadbeef"), bytes([0xDE, 0xAD, 0xBE, 0xEF]))
    expect_eq("hex: '0xDE,0xAD'", app_main.parse_hex_pattern("0xDE,0xAD"), bytes([0xDE, 0xAD]))
    expect_eq("hex: '0xDE 0xAD'", app_main.parse_hex_pattern("0xDE 0xAD"), bytes([0xDE, 0xAD]))
    expect_eq("hex: 'D E' 拒绝", app_main.parse_hex_pattern("D E"), None)
    expect_eq("hex: 空串", app_main.parse_hex_pattern("   "), None)
    expect_eq("hex: 奇数字节 'abc'", app_main.parse_hex_pattern("abc"), None)
    expect_eq("hex: 非法字符 'zz'", app_main.parse_hex_pattern("zz"), None)
    expect_eq("ascii: 'OK'", app_main.parse_ascii_pattern("OK"), b"OK")
    expect_eq("ascii: 忽略大小写", app_main.parse_ascii_pattern("OK", ignore_case=True), b"ok")

    print("[2] 查找（重叠 / 跨块 / 无命中）")
    expect_eq(
        "重叠命中 AA AA in AA AA AA",
        app_main.find_all_offsets(b"\xAA\xAA\xAA", b"\xAA\xAA"),
        [0, 1],
    )
    expect_eq("无命中", app_main.find_all_offsets(b"\x01\x02", b"\x09"), [])
    expect_eq("空模式", app_main.find_all_offsets(b"\x01", b""), [])
    expect_eq(
        "忽略大小写",
        app_main.find_all_offsets(b"abAB", b"AB", ignore_case=True),
        [0, 2],
    )
    # 跨块边界：模拟 4MB 块 + len-1 重叠窗口的扫描，命中横跨边界时仍要找到。
    block = 4 * 1024 * 1024
    needle = b"\xDE\xAD\xBE\xEF"
    blob = bytearray(block * 2)
    straddle = block - 2  # 起点在块尾，压进下一块
    blob[straddle : straddle + 4] = needle
    hits = []
    pos = 0
    total = len(blob)
    while pos < total:
        want = min(block + len(needle) - 1, total - pos)
        chunk = bytes(blob[pos : pos + want])
        for off in app_main.find_all_offsets(chunk, needle):
            if off < block:
                hits.append(pos + off)
        if len(chunk) < block:
            break
        pos += block
    expect_eq("跨块边界命中", hits, [straddle])

    print("[3] 等长替换")
    needle = bytes.fromhex("DEADBEEF")
    repl_bytes = bytes.fromhex("CAFEBABE")
    buf = b"\x00" + needle + b"\x00" + needle
    offs = app_main.find_all_offsets(buf, needle)
    expect_eq("命中两处", offs, [1, 6])
    new_buf, n = app_main.replace_at_offsets(buf, offs, needle, repl_bytes)
    expect_eq("替换计数", n, 2)
    expect_eq("替换结果", new_buf.count(repl_bytes), 2)
    expect_eq("长度不变", len(new_buf), len(buf))
    _, n_bad = app_main.replace_at_offsets(buf, offs, needle, b"\x00")
    expect_eq("不等长被拒绝", n_bad, 0)

    print("[4] 区间对齐")
    expect_eq(
        "首扇区命中",
        app_main.hex_span_for_offsets([0], 4),
        (0, 512),
    )
    expect_eq(
        "跨扇区命中",
        app_main.hex_span_for_offsets([510], 4),
        (0, 1024),
    )
    expect_eq(
        "单扇区内命中",
        app_main.hex_span_for_offsets([1000], 2),
        (512, 1024),
    )
    expect_eq(
        "末扇区命中",
        app_main.hex_span_for_offsets([1023], 2),
        (512, 1536),
    )
    expect_eq("无命中", app_main.hex_span_for_offsets([], 4), None)

    # --- 控件级断言 -------------------------------------------------
    from PySide6 import QtWidgets  # noqa: PLC0415

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

    print("[5] 镜像仪表")
    # 独立构一组主仪表 + 两个镜像，不依赖 MainWindow（构造会触发设备扫描）。
    class _Stub:
        _lang = app_main.LANG_ZH

        def _t(self, zh, en):
            return zh

        def on_abort_task(self):
            self.aborted = True

        def _current_task(self):
            return None

        def _task_running_now(self):
            return True

    stub = _Stub()
    app_main._METER_CHANNELS.pop("primary", None)
    primary_frame = app_main.TaskMeter(stub, mirror=False)
    mirror_a = app_main.TaskMeter(stub, mirror=True)
    mirror_b = app_main.TaskMeter(stub, mirror=True)
    primary_frame.progress.setValue(42)
    check("进度条同步 42", mirror_a.progress.value() == 42 and mirror_b.progress.value() == 42,
          f"{primary_frame.progress.value()}/{mirror_a.progress.value()}/{mirror_b.progress.value()}")
    primary_frame.progress.setRange(0, 0)
    check("范围同步 0..0", mirror_a.progress.maximum() == 0, f"max={mirror_a.progress.maximum()}")
    primary_frame.lb_text.setText("进度: 7%  速度: 1 MB/s")
    check("进度文本同步", mirror_b.lb_text.text() == "进度: 7%  速度: 1 MB/s", mirror_b.lb_text.text())
    primary_frame.lb_status.setText("状态: 运行中")
    check("状态文本同步", mirror_a.lb_status.text() == "状态: 运行中", mirror_a.lb_status.text())
    primary_frame.btn_abort.setEnabled(False)
    check("中止按钮同步禁用", not mirror_a.btn_abort.isEnabled() and not mirror_b.btn_abort.isEnabled())
    primary_frame.btn_abort.setEnabled(True)
    check("中止按钮同步启用", mirror_b.btn_abort.isEnabled())
    mirror_a.btn_abort.click()
    check("镜像中止按钮回调宿主", getattr(stub, "aborted", False))
    for w in (primary_frame, mirror_a, mirror_b):
        w.deleteLater()

    print("[6] 底栏结构（源码级）")
    src = open(os.path.join(APP_DIR, "main.py"), encoding="utf-8").read()
    check(
        "footer 内不再直接挂 progress",
        "task_footer_layout.addWidget(self.progress)" not in src,
    )
    check(
        "footer 内不再直接挂 status_label",
        "task_footer_layout.addWidget(self.status_label)" not in src,
    )
    check(
        "任务队列页签不再挂主仪表",
        "task_page_lay.addWidget(self._primary_meter)" not in src,
    )
    check(
        "任务队列页签只有列表",
        "task_page_lay.addWidget(self.task_queue_list, 1)" in src
        and "lb_task_queue_summary" not in src
        and "btn_clear_queue" not in src,
    )
    check(
        "任务队列行内显示名称/进度/结果",
        'row.findChild(QtWidgets.QProgressBar, "taskBar")' in src
        and '"state": row.findChild(QtWidgets.QLabel, "taskState")' in src,
    )
    check(
        "日志清空为图标按钮且挂在页签角上",
        "self.footer_tabs.setCornerWidget(self.btn_log_clear" in src
        and "QtCore.Qt.Corner.TopRightCorner" in src
        and "self.btn_log_clear.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonIconOnly)" in src,
    )
    check("清空日志回调存在", "def on_clear_log(self)" in src and "self.log.clear()" in src)
    for attr in ("mem_meter", "part_meter", "img_part_meter"):
        check(f"{attr} 已插入操作页", f"self.{attr} = TaskMeter(self, mirror=True)" in src)
    check("底栏最小高度 140", "self._task_footer.setMinimumHeight(140)" in src)

    print("[7] 文件模式全部替换往返")
    import shutil  # noqa: PLC0415

    tmpdir = tempfile.mkdtemp(prefix="hexverify_")
    try:
        path = os.path.join(tmpdir, "sample.bin")
        blob = bytearray(8192)
        needle = bytes.fromhex("DEADBEEF")
        for off in (100, 2000, 6000):
            blob[off : off + 4] = needle
        with open(path, "wb") as f:
            f.write(blob)
        with open(path, "rb") as f:
            data = f.read()
        hits = app_main.find_all_offsets(data, needle)
        expect_eq("文件模式命中 3 处", hits, [100, 2000, 6000])
        span = app_main.hex_span_for_offsets(hits, len(needle))
        expect_eq("区间按扇区对齐", span, (0, 6144))
        span_start, span_end = span
        original = data[span_start:span_end]
        new_data, n = app_main.replace_at_offsets(
            original, [o - span_start for o in hits], needle, bytes.fromhex("CAFEBABE")
        )
        expect_eq("替换 3 处", n, 3)
        backup = os.path.join(tmpdir, "backup.bin")
        with open(backup, "wb") as f:
            f.write(original)
        with open(path, "r+b") as f:
            f.seek(span_start)
            f.write(new_data)
            f.flush()
            os.fsync(f.fileno())
        with open(path, "rb") as f:
            check_data = f.read()
        expect_eq("回读一致", check_data, bytes(blob[:span_start]) + new_data + bytes(blob[span_end:]))
        expect_eq("文件大小不变", os.path.getsize(path), 8192)
        expect_eq("新值 3 处", check_data.count(bytes.fromhex("CAFEBABE")), 3)
        expect_eq("旧值已清空", check_data.count(needle), 0)
        check("备份文件存在", os.path.isfile(backup) and os.path.getsize(backup) == span_end - span_start)
    finally:
        shutil.rmtree(tmpdir, ignore_errors=True)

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
