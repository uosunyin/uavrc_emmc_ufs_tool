"""会话过期的统一处理验收（离线，不需要后端）。

覆盖 `_cloud_api_request` 在 AUTH_006 后的两条路径：

1. 刷新**成功** → 重试原请求，不清登录、不提示；
2. 刷新**失败** → 清登录，且并发多个请求只提示**一次**（修前是每个请求各自失败）。

用法：``python tools/verify_session_expiry.py``（退出码 0 表示全部通过）。
"""

from __future__ import annotations

import os
import sys
import tempfile

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")

ROOT = os.path.dirname(os.path.dirname(os.path.abspath(__file__)))
for _p in (ROOT, os.path.join(ROOT, "app")):
    if _p not in sys.path:
        sys.path.insert(0, _p)

from PySide6 import QtCore, QtWidgets  # noqa: E402

RESULTS: list = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))
    print(f"  {'ok  ' if ok else 'FAIL'} {name}" + (f" — {detail}" if detail and not ok else ""))


def main() -> int:
    import main as app_main

    qapp = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])
    app_main.apply_app_theme(qapp)
    win = app_main.MainWindow()

    # 用临时 QSettings，避免污染本机真实登录状态
    tmp = os.path.join(tempfile.mkdtemp(prefix="session_check_"), "s.ini")
    win._settings = QtCore.QSettings(tmp, QtCore.QSettings.Format.IniFormat)

    warnings: list = []
    QtWidgets.QMessageBox.warning = staticmethod(lambda *a, **k: warnings.append(a) or QtWidgets.QMessageBox.StandardButton.Ok)

    print("[1] 刷新成功 → 重试原请求，不清登录")
    wins: list = []
    win._auth_access_token = "old-token"
    win._auth_refresh_token = "refresh-ok"
    win._session_expired_handled = False

    def _api_ok_refresh(method, path, payload=None, bearer_token=None, timeout=20):
        if bearer_token == "old-token":
            raise app_main.ApiHttpError("AUTH_006", "访问令牌过期")
        wins.append(path)
        return {"ok": True, "data": {"retried": True}}

    win._api_request = _api_ok_refresh
    win._try_refresh_access_token = lambda: (setattr(win, "_auth_access_token", "new-token"), True)[1]
    res = win._cloud_api_request("GET", "/user/cloud/quota", None, "old-token")
    qapp.processEvents()
    check("请求被重试", res.get("data", {}).get("retried") is True, str(res))
    check("重试用的是新令牌", wins == ["/user/cloud/quota"], str(wins))
    check("登录未被清除", win._auth_access_token == "new-token", win._auth_access_token)
    check("没有弹提示", not warnings, str(warnings))

    print("[2] 刷新失败 → 清登录，并发只提示一次")
    wins.clear()
    warnings.clear()
    win._auth_access_token = "dead-token"
    win._auth_refresh_token = "refresh-dead"
    win._session_expired_handled = False

    def _api_fail(method, path, payload=None, bearer_token=None, timeout=20):
        raise app_main.ApiHttpError("AUTH_006", "访问令牌过期")

    win._api_request = _api_fail
    win._try_refresh_access_token = lambda: False
    errors = 0
    for _ in range(3):  # 模拟启动时并行的 quota / vault / gift 请求
        try:
            win._cloud_api_request("GET", "/user/cloud/quota", None, "dead-token")
        except RuntimeError:
            errors += 1
    qapp.processEvents()
    check("三个请求都失败", errors == 3, str(errors))
    check("只提示一次", len(warnings) == 1, str(len(warnings)))
    check("死令牌已清除", win._auth_access_token == "", win._auth_access_token)
    check("刷新令牌已清除", win._auth_refresh_token == "", win._auth_refresh_token)

    print("[3] 重新登录后标记复位，下一次过期仍会提示")
    win._session_expired_handled = False
    win._auth_access_token = "dead-token-2"
    win._auth_refresh_token = "refresh-dead-2"
    warnings.clear()
    try:
        win._cloud_api_request("GET", "/user/cloud/quota", None, "dead-token-2")
    except RuntimeError:
        pass
    qapp.processEvents()
    check("新会话过期又提示了一次", len(warnings) == 1, str(len(warnings)))

    win.close()
    print()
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
