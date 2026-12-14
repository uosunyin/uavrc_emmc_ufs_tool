"""商城入口的验收（离屏，跑在真实 MainWindow 上）。

覆盖本轮新增的三个入口，都容易被后续改动弄丢：

1. 「工具」菜单里的「工具商店…」打开商城首页；
2. 读取设备页空状态的「购买烧录器」打开 EMMC U3 PLUS 产品页；
3. 设备摘要卡的购买链接只在品牌盘（U3 / ISP PLUS）时出现。

不真的打开浏览器：拦截 ``QDesktopServices.openUrl`` 只记录 URL。

用法：``python tools/verify_shop_entries.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtCore, QtGui, QtWidgets  # noqa: E402

import main as app_main  # noqa: E402
from disk_backend.common import DiskInfo  # noqa: E402

CHECKS = []


def check(name: str, cond: bool, detail: str = "") -> None:
    CHECKS.append((name, bool(cond)))
    mark = "ok  " if cond else "FAIL"
    print(f"  {mark} {name}" + (f"  ({detail})" if detail and not cond else ""))


def make_disk(number: int, family: str = "generic", channel: str = "") -> DiskInfo:
    return DiskInfo(
        number=number,
        friendly_name=f"Disk {number}",
        size_bytes=8 * (1024**3),
        bus_type="USB",
        model="m",
        reader_family=family,
        u3_channel=channel,
    )


def main() -> int:
    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    win = app_main.MainWindow()
    win.resize(1240, 860)
    win.show()
    qapp.processEvents()

    opened = []
    real_open = QtGui.QDesktopServices.openUrl
    QtGui.QDesktopServices.openUrl = staticmethod(lambda url: opened.append(url.toString()))  # type: ignore[assignment]
    try:
        # 1. 工具菜单
        check("工具菜单有工具商店动作", hasattr(win, "act_tool_shop"))
        actions = [a.text() for a in win.menu_tools.actions()]
        check("工具商店在工具菜单里", any("工具商店" in t or "Tool Shop" in t for t in actions), str(actions))
        opened.clear()
        win.act_tool_shop.trigger()
        qapp.processEvents()
        check("工具商店打开商城首页", opened == [app_main.SHOP_HOME_URL], str(opened))

        # 2. 空状态购买按钮
        check("空状态有购买按钮", hasattr(win, "btn_empty_buy"))
        opened.clear()
        win.btn_empty_buy.click()
        qapp.processEvents()
        check("购买按钮打开 U3 PLUS 产品页", opened == [app_main.SHOP_EMMC_U3_PLUS_URL], str(opened))

        # 3. 摘要卡链接只对品牌盘可见
        win._disks = [make_disk(101)]
        win._suppress_disk_changed = True
        win.combo_disk.clear()
        win.combo_disk.addItem(win._disks[0].display)
        win._suppress_disk_changed = False
        win._refresh_device_summary_card()
        qapp.processEvents()
        check("普通盘不显示购买链接", win.device_buy_row.isVisible() is False)

        win._disks = [make_disk(102, "emmc_u3_plus", "driver1")]
        win._suppress_disk_changed = True
        win.combo_disk.clear()
        win.combo_disk.addItem(win._disks[0].display)
        win._suppress_disk_changed = False
        win._refresh_device_summary_card()
        qapp.processEvents()
        check("品牌盘显示购买链接", win.device_buy_row.isVisible() is True)
        check("链接文案含产品名", app_main.EMMC_U3_PLUS_NAME in win.btn_device_buy.text(), win.btn_device_buy.text())
        opened.clear()
        win.btn_device_buy.click()
        qapp.processEvents()
        check("摘要卡链接打开产品页", opened == [app_main.SHOP_EMMC_U3_PLUS_URL], str(opened))

        # 4. 中英往返
        zh_text = win.btn_device_buy.text()
        win._set_language(app_main.LANG_EN, save=False)
        qapp.processEvents()
        en_text = win.btn_device_buy.text()
        check("英文模式无汉字残留", not any("\u4e00" <= ch <= "\u9fff" for ch in en_text), en_text)
        check("英文模式购买链接仍在", win.device_buy_row.isVisible() is True)
        check("英文菜单项已翻译", "Tool Shop" in win.act_tool_shop.text(), win.act_tool_shop.text())
        win._set_language(app_main.LANG_ZH, save=False)
        qapp.processEvents()
        check("切回中文文案还原", win.btn_device_buy.text() == zh_text, win.btn_device_buy.text())

        # 4. U3 PLUS 固件升级弹窗也要有购买入口（这是 U3 专属页面）。
        captured = []
        real_exec = QtWidgets.QDialog.exec
        QtWidgets.QDialog.exec = lambda self: captured.append(self)  # type: ignore[assignment]
        try:
            win._open_gl3224_upgrade_dialog()
        except Exception as e:  # noqa: BLE001
            captured.append(e)
        finally:
            QtWidgets.QDialog.exec = real_exec  # type: ignore[assignment]
        dlg = captured[0] if captured and not isinstance(captured[0], Exception) else None
        if dlg is None:
            check("升级弹窗可构造", False, str(captured))
        else:
            shop_btns = [b for b in dlg.findChildren(QtWidgets.QPushButton) if b.objectName() == "EmmcU3ShopButton"]
            check("升级弹窗有购买按钮", len(shop_btns) == 1, str(len(shop_btns)))
            if shop_btns:
                opened.clear()
                shop_btns[0].click()
                qapp.processEvents()
                check("弹窗购买按钮打开产品页", opened == [app_main.SHOP_EMMC_U3_PLUS_URL], str(opened))
            dlg.deleteLater()
    finally:
        QtGui.QDesktopServices.openUrl = real_open  # type: ignore[assignment]

    win.close()
    qapp.processEvents()

    failed = [n for n, ok in CHECKS if not ok]
    print()
    if failed:
        print(f"FAILED ({len(failed)}): {failed}")
        return 1
    print(f"ALL PASSED ({len(CHECKS)} checks)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
