"""桌面端后台 SSE 客户端。

启动一个常驻 QThread，连接 ``/events/stream``；断线退避重连。
桌面只关心 ``message`` / ``system`` / ``friend_request`` / ``friend_accepted`` 事件。

令牌失效（HTTP 401）不是「网络抖动」：继续退避重试只会每秒打一次必败的请求，
日志刷满 401 而用户毫不知情。此时发 ``auth_expired`` 并退出循环，由 UI 线程决定
是刷新令牌后重启，还是清除登录并提示重新登录。
"""
from __future__ import annotations

import json
import socket
import threading
import time
import urllib.error
import urllib.request
from typing import Any, Callable, Optional
from urllib.parse import urlencode

from PySide6 import QtCore

# 读超时：必须大于后端心跳（15s）。读超时会让 http.client 直接关掉连接
# （之后再读只会抛 OSError: cannot read from timed out object），所以超时短于此
# 等于每隔一个超时就断线重连。关闭窗口时的阻塞读由 stop() 主动 close 连接打断。
_READ_TIMEOUT_SEC = 45.0


class SSEClient(QtCore.QObject):
    message_received = QtCore.Signal(dict)  # {"event": str, "data": dict}
    presence_changed = QtCore.Signal(dict)  # {"user_id": str, "presence": str}
    state_changed = QtCore.Signal(str)  # "connected" | "reconnecting" | "stopped" | "auth_expired"

    def __init__(self, base_url: str = "", get_token: Optional[Callable[[], str]] = None, parent=None):
        super().__init__(parent)
        self._base_url = base_url
        self._get_token = get_token or (lambda: "")
        self._thread: QtCore.QThread | None = None
        self._worker: "_SseWorker | None" = None
        self._stop = False

    def update_base_url(self, base_url: str) -> None:
        self._base_url = base_url

    def is_running(self) -> bool:
        return self._worker is not None and not self._stop

    def start(self) -> None:
        if self._worker is not None and not self._stop:
            return
        self._stop = False
        self._worker = _SseWorker(self._base_url, self._get_token, self)
        self._thread = QtCore.QThread(self)
        self._worker.moveToThread(self._thread)
        self._worker.event.connect(self._on_event)
        self._worker.state.connect(self._on_state)
        self._thread.started.connect(self._worker.run)
        self._thread.start()

    def stop(self) -> None:
        self._stop = True
        if self._worker is not None:
            self._worker.request_stop()
        th = self._thread
        if th is not None:
            try:
                th.quit()
                # 必须等到线程真正退出：QThread 是 SSEClient 的子对象，随窗口销毁，
                # 若此时 worker 还卡在 socket 读上，Qt 会在析构时 fail-fast 终止进程。
                if not th.wait(8000):
                    print("[sse] worker thread did not stop within 8s", flush=True)
            except Exception:
                pass
        self._worker = None
        self._thread = None

    def _on_event(self, payload: dict) -> None:
        self.message_received.emit(payload)
        # presence 单独一条信号：好友页要就地更新状态点，而不是当成聊天消息。
        if str((payload or {}).get("event") or "") == "presence":
            data = (payload or {}).get("data") or {}
            if isinstance(data, dict) and data.get("user_id"):
                self.presence_changed.emit(data)

    def _on_state(self, state: str) -> None:
        if state in {"stopped", "auth_expired"}:
            # worker 的 run() 已经结束：回收线程并清引用，否则 is_running() 一直为真，
            # 之后 _start_sse_client() 因 `_worker is not None` 直接 return，再也连不上。
            # 此时 run() 已返回，wait() 只需毫秒级；QThread 仍由本对象持有，随窗口销毁。
            self._stop = True
            th = self._thread
            self._thread = None
            self._worker = None
            if th is not None:
                th.quit()
                if th.wait(3000):
                    # 线程已真正结束，可以安全回收；否则多次重连会不断累积 QThread 对象
                    th.deleteLater()
                else:
                    print("[sse] worker thread did not finish within 3s", flush=True)
        self.state_changed.emit(state)


class _SseWorker(QtCore.QObject):
    event = QtCore.Signal(dict)
    state = QtCore.Signal(str)

    def __init__(self, base_url: str, get_token: Callable[[], str], parent: SSEClient):
        super().__init__()
        self._base_url = base_url
        self._get_token = get_token
        self._stop = False
        self._parent = parent  # type: ignore[assignment]
        self._resp = None
        self._resp_lock = threading.Lock()

    def request_stop(self) -> None:
        self._stop = True
        # 阻塞在 readline 上时只能靠关连接唤醒；否则线程要等读超时才返回
        with self._resp_lock:
            resp = self._resp
        if resp is not None:
            try:
                resp.close()
            except Exception:
                pass

    def run(self) -> None:
        backoff = 1.0
        last_event_id = ""
        while not self._stop:
            token = self._get_token() or ""
            if not token or not self._base_url:
                # 未登录：每 30s 重试，避免空轮询（分段睡，便于 stop() 及时返回）
                self.state.emit("reconnecting")
                self._sleep(30)
                continue
            url = f"{self._base_url.rstrip('/')}/events/stream?{urlencode({'access_token': token})}"
            try:
                req = urllib.request.Request(url, headers={
                    "Accept": "text/event-stream",
                    "Cache-Control": "no-cache",
                })
                if last_event_id:
                    req.add_header("Last-Event-ID", last_event_id)
                # 读超时长于后端 15s 心跳：超时会关掉连接，不能靠它轮询 _stop；
                # 关闭窗口由 request_stop() 主动 close 连接来打断阻塞读。
                with urllib.request.urlopen(req, timeout=_READ_TIMEOUT_SEC) as resp:
                    with self._resp_lock:
                        self._resp = resp
                    self.state.emit("connected")
                    backoff = 1.0
                    buf = ""
                    while True:
                        if self._stop:
                            break
                        try:
                            raw = resp.readline()
                        except (socket.timeout, TimeoutError, OSError):
                            # 读超时 / 连接被关：退出内层循环，由外层决定重连或停止
                            break
                        if not raw:
                            break  # 服务端关闭
                        try:
                            line = raw.decode("utf-8", "ignore")
                        except Exception:
                            continue
                        if not line:
                            # 空行：事件边界
                            evt = self._parse_event(buf)
                            if evt is not None:
                                last_event_id = evt.get("id") or last_event_id
                                self.event.emit(evt)
                            buf = ""
                            continue
                        if line.startswith(":"):
                            continue
                        buf += line
            except socket.timeout:
                # 连不上或握手阶段超时：回到循环顶部重试。
                continue
            except urllib.error.HTTPError as e:
                if self._stop:
                    break
                if int(getattr(e, "code", 0) or 0) == 401:
                    # 令牌失效：重试必然继续 401。交给 UI 线程刷新或清登录。
                    self.state.emit("auth_expired")
                    break
                self.state.emit("reconnecting")
                self._sleep(min(30, backoff))
                backoff = min(30, backoff * 2)
            except Exception as e:  # noqa: BLE001
                if self._stop:
                    break
                self.state.emit("reconnecting")
                self._sleep(min(30, backoff))
                backoff = min(30, backoff * 2)
            finally:
                with self._resp_lock:
                    self._resp = None
            if self._stop:
                break
        self.state.emit("stopped")

    def _sleep(self, seconds: float) -> None:
        """Sleep in small slices so ``stop()`` can interrupt a backoff wait."""
        end = time.monotonic() + seconds
        while not self._stop and time.monotonic() < end:
            time.sleep(min(0.2, max(0.0, end - time.monotonic())))

    @staticmethod
    def _parse_event(buf: str) -> dict | None:
        if not buf:
            return None
        evt_name = "message"
        data_lines: list[str] = []
        event_id = ""
        for line in buf.splitlines():
            if line.startswith("event:"):
                evt_name = line[6:].strip() or "message"
            elif line.startswith("data:"):
                data_lines.append(line[5:].lstrip())
            elif line.startswith("id:"):
                event_id = line[3:].strip()
        if not data_lines:
            return None
        try:
            data = json.loads("\n".join(data_lines))
        except Exception:
            data = {"raw": "\n".join(data_lines)}
        return {"event": evt_name, "data": data, "id": event_id}
