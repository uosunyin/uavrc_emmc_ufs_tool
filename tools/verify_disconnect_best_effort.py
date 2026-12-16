"""断开设备「尽力断开」判定的验收（离屏，不需要管理员权限或真实设备）。

背景：很多 USB 桥对 ``Set-Disk -IsOffline`` 回 ``Not Supported``，即使卷已经
全部卸载。旧实现把「离线成功」当成唯一成功标准，于是已经可以安全拔线的情况
仍弹「断开失败」。这里覆盖判定函数 ``classify_disconnect_output`` 的各种输出。

用法：``python tools/verify_disconnect_best_effort.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import sys

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from disk_backend.windows import classify_disconnect_output  # noqa: E402

CHECKS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond), detail))
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not cond else ""))


PAIRS = [(1, "E"), (2, "F")]


def test_offline_ok() -> None:
    out = "FLUSH E\nUNMOUNT E\nFLUSH F\nUNMOUNT F\nOFFLINE ok\n"
    ok, msg = classify_disconnect_output(out, PAIRS)
    check("全部成功时判成功", ok is True, msg)
    check("成功后消息说明已离线", "offline" in msg, msg)


def test_offline_not_supported() -> None:
    # 用户实际遇到的情况：卷卸载成功，但离线不被支持。
    out = (
        "FLUSH E\nUNMOUNT E\nFLUSH F\nUNMOUNT F\n"
        "OFFLINEFail Not Supported\n"
        "DISMOUNT E\nDISMOUNT F\n"
    )
    ok, msg = classify_disconnect_output(out, PAIRS)
    check("离线不支持但卷已释放时判成功", ok is True, msg)
    check("消息提示可安全拔线", "safe to unplug" in msg, msg)
    check("消息保留离线失败原因", "Not Supported" in msg, msg)


def test_offline_not_supported_dismount_ok() -> None:
    out = "UNMOUNT E\nOFFLINEFail Not Supported\nDISMOUNT F\n"
    ok, msg = classify_disconnect_output(out, PAIRS)
    check("dismount 补齐后也判成功", ok is True, msg)


def test_stuck_volume() -> None:
    out = "UNMOUNT E\nUNMOUNTFail F Access is denied\nOFFLINEFail Not Supported\n"
    ok, msg = classify_disconnect_output(out, PAIRS)
    check("仍有卷挂载时判失败", ok is False, msg)
    check("失败消息点出未释放的盘符", "F" in msg, msg)
    check("失败消息带原始错误", "Access is denied" in msg, msg)


def test_no_letters() -> None:
    ok, msg = classify_disconnect_output("OFFLINE ok\n", [])
    check("没有盘符时离线成功即成功", ok is True, msg)

    ok, msg = classify_disconnect_output("OFFLINEFail Not Supported\n", [])
    check("没有盘符且离线失败时判失败", ok is False, msg)


def test_case_insensitive_letter() -> None:
    out = "UNMOUNT E\nUNMOUNT F\nOFFLINEFail Not Supported\n"
    ok, _ = classify_disconnect_output(out, [(1, "e"), (2, "f")])
    check("盘符大小写不影响判定", ok is True)


VOL_A = "\\\\?\\Volume{aaaa-1111}\\"
VOL_B = "\\\\?\\Volume{bbbb-2222}\\"


def test_letterless_volumes() -> None:
    # 真实硬件的形态：烧录器 21 个分区都没有盘符，只有 Volume GUID 路径。
    out = (
        f"FLUSH {VOL_A}\nUNMOUNT {VOL_A}\n"
        f"FLUSH {VOL_B}\nUNMOUNT {VOL_B}\n"
        "OFFLINEFail Not Supported\n"
    )
    ok, msg = classify_disconnect_output(out, [], volumes=[VOL_A, VOL_B])
    check("无盘符卷全部释放后判成功", ok is True, msg)
    check("无盘符成功时提示可拔线", "safe to unplug" in msg, msg)

    out = f"UNMOUNT {VOL_A}\nUNMOUNTFail {VOL_B} fsutil exit=1\nOFFLINEFail Not Supported\n"
    ok, msg = classify_disconnect_output(out, [], volumes=[VOL_A, VOL_B])
    check("仍有卷未释放时判失败", ok is False, msg)
    check("失败消息含未释放的卷", "BBBB-2222" in msg.upper(), msg)


def test_removable_no_volume() -> None:
    # 可移动介质永远不能离线：没有卷可释放时不应报成失败。
    out = "OFFLINEFail Not Supported\nExtended information: Removable media cannot be set to offline.\n"
    ok, msg = classify_disconnect_output(out, [], volumes=[])
    check("可移动介质无卷时判成功", ok is True, msg)
    check("说明是可移动介质", "removable" in msg.lower(), msg)

    ok, msg = classify_disconnect_output("OFFLINEFail Access is denied\n", [], volumes=[])
    check("其他离线失败仍判失败", ok is False, msg)


def main() -> int:
    print("[断开判定]")
    test_offline_ok()
    test_offline_not_supported()
    test_offline_not_supported_dismount_ok()
    test_stuck_volume()
    test_no_letters()
    test_case_insensitive_letter()
    test_letterless_volumes()
    test_removable_no_volume()
    failed = [n for n, ok, _ in CHECKS if not ok]
    print()
    if failed:
        print(f"FAILED ({len(failed)}): {failed}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
