"""断言脚本：整个目标查找在原始磁盘上不得因未对齐读取失败（本轮缺陷回归）。

故障现象：十六进制页把查找范围选成「整个目标」点「全部匹配」，对话框里刷出
``扫描失败: [Errno 22] Invalid argument``，栈顶是 ``_read_target_range`` 的
``f.read(length)``。

原因：Windows 原始设备（``\\\\.\\PhysicalDriveN``）只接受偏移与长度都是 512 字节
整数倍的读取，否则抛 ``OSError(22)``。``_scan_target_hits`` 为了抓住跨块边界的模式，
每块读 ``4 MB + len(needle) - 1`` 字节；ASCII 关键字几乎不会是 512 的整数倍
（示例 ``1TCLH1K03BJ5D6`` 是 15 字节 → 多读 14 字节），于是**第一块就读失败**。
分区起始偏移本身也可能不是扇区整数倍，会让偏移侧同样越界。

本脚本用真实文件 + 「拒绝未对齐读取」的包装器模拟原始设备（不碰真磁盘），覆盖：

1. 复现：未对齐读取确实会被包装器拒绝（证明测试本身有效）；
2. 修复：整目标扫描在严格对齐下能跑完并找到全部命中（含跨 4MB 块边界的命中）；
3. 精确性：非对齐起点/长度读回的字节与文件逐字节一致；
4. 分区起点非扇区对齐：相对偏移换算正确；
5. 边界：末尾读取不越过分区，也不因向上取整多要而报错；
6. 扇区视图：``reload_sector`` 走同一条读取路径，在对齐限制下不报错；
7. 文件模式：本地文件仍按字节精确读取（不被无谓地向上取整）。

用法（仓库根目录）::

    python tools/verify_hex_aligned_read.py
"""

from __future__ import annotations

import builtins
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
SECTOR = 512


def check(name: str, cond: bool, detail: str = "") -> None:
    if cond:
        print(f"  ok   {name}")
    else:
        print(f"  FAIL {name}" + (f" — {detail}" if detail else ""))
        FAILURES.append(name)


class _AlignedFile:
    """File wrapper that rejects unaligned I/O the way a raw Windows device does."""

    def __init__(self, fh, enforce: bool = True):
        self._fh = fh
        self._enforce = enforce

    def seek(self, offset, whence=0):
        if self._enforce and whence == 0 and offset % SECTOR:
            raise OSError(22, "Invalid argument")
        return self._fh.seek(offset, whence)

    def read(self, n=-1):
        if self._enforce and n is not None and 0 <= n and n % SECTOR:
            raise OSError(22, "Invalid argument")
        return self._fh.read(n)

    def __enter__(self):
        return self

    def __exit__(self, *a):
        self._fh.close()


def main() -> int:  # noqa: C901
    from PySide6 import QtWidgets

    import main as app_main

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)

    needle = b"1TCLH1K03BJ5D6"  # 15 bytes: the exact pattern from the screenshot
    total = 6 * 1024 * 1024
    off_plain = 0x1234 + 3  # deliberately unaligned
    off_straddle = 4 * 1024 * 1024 - 5  # straddles the 4 MiB scan block

    tmpdir = tempfile.mkdtemp(prefix="hexaligned_")
    img = os.path.join(tmpdir, "part.img")
    try:
        buf = bytearray(total)
        buf[off_plain:off_plain + len(needle)] = needle
        buf[off_straddle:off_straddle + len(needle)] = needle
        with open(img, "wb") as f:
            f.write(bytes(buf))

        # -- 1. the harness itself must reject unaligned I/O ------------------
        print("[1] 模拟原始设备确实拒绝未对齐读取（测试有效性）")
        rejected = False
        with open(img, "rb", buffering=0) as raw:
            strict = _AlignedFile(raw)
            try:
                strict.seek(3)
                strict.read(SECTOR)
            except OSError as e:
                rejected = e.errno == 22
        check("未对齐 seek 抛 OSError 22", rejected)

        win = app_main.MainWindow()
        page = app_main.HexViewPage(win)

        # A fake disk pointing at our image, plus a strict open().
        class _FakeDisk:
            number = 0

        real_open = builtins.open
        real_path_fn = app_main._disk_backend_path
        page._disk = lambda: _FakeDisk()
        app_main._disk_backend_path = lambda _n: img

        def strict_open(path, mode="r", *a, **kw):
            fh = real_open(path, mode, *a, **kw)
            if str(path) == str(img) and "b" in mode:
                return _AlignedFile(fh, True)
            return fh

        orig_module_open = getattr(app_main, "open", real_open)

        def restore_open():
            builtins.open = real_open
            if orig_module_open is real_open:
                if "open" in app_main.__dict__:
                    del app_main.__dict__["open"]
            else:
                app_main.open = orig_module_open

        def strict():
            builtins.open = strict_open
            app_main.open = strict_open

        # -- 2. whole-target scan must survive strict alignment ---------------
        print("[2] 「整个目标」扫描在严格对齐下不再失败")
        page._mode = app_main.HEX_MODE_PARTITION
        page._file_path = ""
        page._part = {"name": "system", "start_offset_bytes": 0, "size_bytes": total}
        strict()
        try:
            err = None
            hits: list = []
            try:
                hits = page._scan_target_hits(needle, False, 0, page._find_seq)
            except OSError as e:
                err = e
        finally:
            restore_open()
        check("扫描不抛 OSError 22", err is None, repr(err))
        check("两个命中都找到（含跨块边界）", sorted(hits or []) == [off_plain, off_straddle],
              str(sorted(hits or [])))

        # -- 3. byte-exact reads at unaligned offsets ------------------------
        print("[3] 非对齐起点/长度读回的字节完全一致")
        strict()
        try:
            got = page._read_target_range(off_plain, len(needle))
        finally:
            restore_open()
        check("读回的正是关键字", got == needle, repr(got[:24]))

        # -- 4. partition whose start is not sector aligned ------------------
        print("[4] 分区起点非扇区对齐时相对偏移正确")
        part_start = SECTOR + 100
        marker_rel = 0x40
        want = b"MID-SECTOR-PARTITION"
        with open(img, "r+b") as f:
            f.seek(part_start + marker_rel)
            f.write(want)
        page._part = {"name": "x", "start_offset_bytes": part_start,
                      "size_bytes": total - part_start}
        strict()
        try:
            got2 = page._read_target_range(marker_rel, len(want))
        finally:
            restore_open()
        check("相对偏移换算正确", got2 == want, repr(got2[:24]))

        # -- 5. tail boundary ------------------------------------------------
        print("[5] 末尾读取不越过分区")
        page._part = {"name": "x", "start_offset_bytes": 0, "size_bytes": total}
        strict()
        try:
            tail = page._read_target_range(total - 10, 10)
            over = page._read_target_range(total - 10, 10 ** 6)
        finally:
            restore_open()
        check("末尾读 10 字节", len(tail) == 10, str(len(tail)))
        check("超长请求被裁到分区末尾", len(over) == 10, str(len(over)))

        # -- 6. sector view uses the same aligned path -----------------------
        print("[6] 扇区视图读取同样走对齐路径")
        page._sector = 3
        page._part = {"name": "x", "start_offset_bytes": part_start,
                      "size_bytes": total - part_start}
        strict()
        try:
            sector_err = None
            try:
                page.reload_sector()
            except OSError as e:
                sector_err = e
        finally:
            restore_open()
        check("reload_sector 不抛 OSError 22", sector_err is None, repr(sector_err))
        check("扇区视图读到数据", len(page._sector_data) > 0, str(len(page._sector_data)))

        # -- 7. file mode stays byte-exact -----------------------------------
        print("[7] 文件模式仍按字节精确读取")
        page._mode = app_main.HEX_MODE_FILE
        page._file_path = img
        page._part = None
        got3 = page._read_target_range(off_plain, len(needle))
        check("文件模式非对齐读取正确", got3 == needle, repr(got3[:24]))
        hits_file = page._scan_target_hits(needle, False, 0, page._find_seq)
        check("文件模式扫描命中一致",
              sorted(hits_file) == [off_plain, off_straddle], str(sorted(hits_file)))

        page.deleteLater()
        win.close()
        qapp.processEvents()
        app_main._disk_backend_path = real_path_fn
    finally:
        try:
            os.remove(img)
            os.rmdir(tmpdir)
        except OSError:
            pass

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
