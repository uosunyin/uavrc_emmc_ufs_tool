"""头像持久化自检：登录回调不清空、/me/profile 回填、上传后预览不回落。

跑法：
    python tools/verify_avatar_persist.py

覆盖：
1. ``_apply_login_success`` 收到不含 avatar_url 的 user 时保留原值（不再写成空串）。
2. 收到含 avatar_url 的 user 时正常覆盖。
3. ``_heal_avatar_url`` 从 ``GET /me/profile`` 回填，且失败时不动原值。
4. 上传成功后的缓存种入让预览立刻拿到图片（不退回首字母）。
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = r"e:\BD课件\EMMC.DESIGN"
sys.path[:0] = [ROOT, os.path.join(ROOT, "app")]

from PySide6 import QtGui, QtWidgets  # noqa: E402

_ = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

RESULTS: list[tuple[str, bool, str]] = []


def check(name: str, ok: bool, detail: str = "") -> None:
    RESULTS.append((name, bool(ok), detail))


def main() -> int:
    import main as app_main

    win = app_main.MainWindow()
    # 离线自检环境：授权校验 / SSE 都会因为没有后端而失败甚至清登录，
    # 这里只验证头像逻辑，把它们换成空实现。
    win._sync_license_silent = lambda *a, **k: None  # type: ignore[assignment]
    win._refresh_action_buttons_by_state = lambda *a, **k: None  # type: ignore[assignment]
    win._start_sse_client = lambda *a, **k: None  # type: ignore[assignment]
    win._sync_messages_unread = lambda *a, **k: None  # type: ignore[assignment]
    win._refresh_auth_account_button = lambda *a, **k: None  # type: ignore[assignment]
    win._refresh_local_avatars = lambda *a, **k: None  # type: ignore[assignment]

    # --- 1. 登录回调不覆盖缺失字段 --------------------------------------
    win._auth_avatar_url = "/avatars/u_1?v=abc"
    win._apply_login_success(
        {"access_token": "t", "refresh_token": "r", "user": {"id": "u_1", "display_name": "yin"}},
        email="yin@uosun.cn",
    )
    check("无 avatar_url 时保留原值", win._auth_avatar_url == "/avatars/u_1?v=abc", win._auth_avatar_url)

    # --- 2. 有值时才覆盖 ------------------------------------------------
    win._apply_login_success(
        {"access_token": "t", "refresh_token": "r", "user": {"id": "u_1", "avatar_url": "/avatars/u_1?v=new"}},
        email="yin@uosun.cn",
    )
    check("有 avatar_url 时覆盖", win._auth_avatar_url == "/avatars/u_1?v=new", win._auth_avatar_url)

    # --- 3. /me/profile 回填 -------------------------------------------
    calls: list[tuple] = []

    def fake_request(method, path, payload=None, token=None, timeout=None):
        calls.append((method, path))
        if path == "/me/profile":
            return {"data": {"profile": {"id": "u_1", "display_name": "yin2", "avatar_url": "/avatars/u_1?v=heal"}}}
        return {"data": {}}

    def fake_run(fn, done):
        # 与真实 _run_in_thread 一致：异常作为 err 交给回调，而不是抛穿。
        try:
            done(fn(), None, None)
        except Exception as e:  # noqa: BLE001
            done(None, e, None)

    win._api_request = fake_request  # type: ignore[assignment]
    win._run_in_thread = fake_run  # type: ignore[assignment]
    # 前面的登录回调已经触发过一次回填；这里复位，避免被 busy 标记挡住。
    win._avatar_heal_busy = False
    win._auth_avatar_url = ""
    win._heal_avatar_url()
    check("从 /me/profile 回填头像", win._auth_avatar_url == "/avatars/u_1?v=heal", win._auth_avatar_url)
    check("回填时同步昵称", win._auth_user_name == "yin2", win._auth_user_name)

    # 失败（未登录 / 断网）不得清空
    win._auth_avatar_url = "/avatars/u_1?v=keep"

    def failing_request(method, path, payload=None, token=None, timeout=None):
        raise RuntimeError("NETWORK: boom")

    win._api_request = failing_request  # type: ignore[assignment]
    win._heal_avatar_url()
    check("回填失败时保留原值", win._auth_avatar_url == "/avatars/u_1?v=keep", win._auth_avatar_url)

    # --- 4. 上传后缓存种入，预览不回落 ----------------------------------
    img = QtGui.QImage(64, 64, QtGui.QImage.Format.Format_ARGB32)
    img.fill(QtGui.QColor("#2563EB"))
    url = "/avatars/u_1?v=seed"
    win._seed_avatar_cache(url, img)
    loaded = win._avatar_image_for_url(url)
    check("种入缓存后能立刻读到", loaded is not None and not loaded.isNull())

    win.close()

    failed = [r for r in RESULTS if not r[1]]
    for name, ok, detail in RESULTS:
        print(("PASS " if ok else "FAIL ") + name + (f"  [{detail}]" if detail else ""))
    print()
    print(f"{len(RESULTS) - len(failed)}/{len(RESULTS)} passed")
    return 1 if failed else 0


if __name__ == "__main__":
    raise SystemExit(main())
