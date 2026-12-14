"""好友/消息页共用的网络与线程辅助。

从 ``ui/messages_page.py`` 抽出，供新的三栏好友页（``ui/friends_page.py``）复用；
行为与原实现一致：一次请求跑在独立 ``QThread``，完成后回到调用方回调。

错误一律折叠成 ``{"error": {"code": ..., "message": ...}}``，调用方按 ``res.get("error")``
判断即可，不抛异常。
"""
from __future__ import annotations

import atexit
import json
import urllib.error
import urllib.request
from typing import Any, Callable, Dict, Optional

from PySide6 import QtCore


_ACTIVE_JOBS: list = []


def active_job_threads() -> list:
    """仍在运行的请求线程（供窗口关闭时等待，避免 QThread 被析构导致 abort）。"""
    return [j.get("thread") for j in list(_ACTIVE_JOBS) if j.get("thread") is not None]


def wait_for_active_jobs(timeout_ms: int = 5000) -> None:
    """等在跑的请求线程结束。

    进程退出时若还有运行中的 QThread 被析构，Qt 会 fail-fast 终止进程
    （Windows 上 0xC0000409 / 0xC0000005）。主窗口的 closeEvent 会显式等待，
    这里再挂一个 aboutToQuit 兜底，覆盖「页面没宿主窗口就被销毁」等路径。
    """
    for th in active_job_threads():
        try:
            if th.isRunning():
                th.quit()
                th.wait(timeout_ms)
        except Exception:
            pass


_jobs_guard_installed = False


def _install_jobs_guard() -> None:
    """首次起线程时挂上兜底等待（只挂一次）。

    两条路径都要覆盖：

    - 正常退出：事件循环结束会发 ``aboutToQuit``；
    - 解释器直接结束（还没进事件循环就退出、或异常退出）：靠 ``atexit``，
      它在模块与全局变量销毁**之前**执行，仍能等到线程结束。
    """
    global _jobs_guard_installed
    if _jobs_guard_installed:
        return
    _jobs_guard_installed = True
    app = QtCore.QCoreApplication.instance()
    if app is not None:
        app.aboutToQuit.connect(lambda: wait_for_active_jobs())
    atexit.register(wait_for_active_jobs)


def run_thread(parent: QtCore.QObject, fn: Callable, done_cb: Callable) -> None:
    """在独立线程里跑 ``fn``，完成后调用 ``done_cb(res, err, thread)``。

    生命周期注意：PySide6 对「连接 Python 绑定方法」只保留弱引用。旧实现里
    ``worker`` 是局部变量、``_Hop()`` 是临时对象，两者都会在回调前被 Python GC
    回收，于是 ``finished`` 打到已销毁的槽上直接段错误（Windows 上 0xC0000409，
    表现为「进入好友页闪退」）。这里用模块级列表 ``_ACTIVE_JOBS`` 同时持住
    worker 与 hop，回调结束后移除。

    另外 QThread **不能**以页面/窗口为父对象：请求还没返回时用户关掉窗口，
    父对象析构会连带销毁仍在运行的 QThread，Qt 直接 fail-fast 终止进程
    （同样是 0xC0000409）。所以线程不带父对象，改由 ``_ACTIVE_JOBS`` 持有。
    """
    th = QtCore.QThread()
    _install_jobs_guard()
    from worker import Worker  # type: ignore  # app/worker.py

    worker = Worker(fn)
    worker.moveToThread(th)

    job = {"thread": th, "worker": worker, "hop": None}
    _ACTIVE_JOBS.append(job)

    class _Hop(QtCore.QObject):
        @QtCore.Slot(object, object)
        def on_finished(self, res, err):
            try:
                done_cb(res, err, th)
            except Exception:
                import traceback

                traceback.print_exc()
            finally:
                try:
                    th.quit()
                    th.wait(2000)
                except Exception:
                    pass
                try:
                    _ACTIVE_JOBS.remove(job)
                except ValueError:
                    pass
                self.deleteLater()

    # hop 也不挂父对象：父对象（页面/窗口）先析构时，Qt 会销毁 hop 的 C++ 对象，
    # 而 worker.finished 仍连着它。生命周期统一由 _ACTIVE_JOBS 管。
    hop = _Hop()
    job["hop"] = hop

    th.started.connect(worker.run)
    worker.finished.connect(hop.on_finished)
    th.start()


def api_request(
    host_ctx: Dict[str, Any],
    method: str,
    path: str,
    payload: Optional[dict] = None,
    timeout: float = 12.0,
) -> dict:
    """带 Bearer 的后端请求。

    ``/auth/*`` 是不需要鉴权的接口（发码、验证码登录），以前这里因为
    "no token → return empty" 的早退，让发码请求被静默吞掉，表现为
    「点了发送验证码没反应、也没报错」。现在只对需要鉴权的路径做强校验。
    """
    base = str(host_ctx.get("backend_base_url") or "").rstrip("/")
    token = str(host_ctx.get("access_token") or "")
    public = str(path).startswith("/auth/") or str(path).startswith("/s/")
    if not base or (not token and not public):
        return {"data": {}}
    url = f"{base}{path}"
    headers = {"Content-Type": "application/json"}
    if token:
        headers["Authorization"] = f"Bearer {token}"
    data = json.dumps(payload).encode("utf-8") if payload is not None else None
    req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            text = resp.read().decode("utf-8", "ignore")
            return json.loads(text) if text else {}
    except urllib.error.HTTPError as e:
        detail = ""
        try:
            detail = e.read().decode("utf-8", "ignore")
        except Exception:
            pass
        return {
            "error": {
                "code": str(e.code),
                "message": e.reason,
                "detail": detail,
            }
        }
    except Exception as e:  # noqa: BLE001
        return {"error": {"code": "NET", "message": str(e)}}
