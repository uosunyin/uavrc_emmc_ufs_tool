"""macOS privileged disk session: osascript once, Unix-socket helper for the run."""

from __future__ import annotations

import json
import os
import secrets
import shutil
import socket
import struct
import subprocess
import sys
import tempfile
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Tuple

_HDR = struct.Struct(">I")
_MAX_MSG = 16 * 1024 * 1024
_START_WAIT_SEC = 15.0
_PROMPT_ZH = "UAVRC EMMC UFS Tool 需要管理员权限以访问存储设备。"

LineCb = Optional[Callable[[str], None]]


class MacOSPrivIOError(RuntimeError):
    pass


class MacOSPrivCancelled(MacOSPrivIOError):
    """User dismissed the macOS admin-password dialog."""


def _sh_quote(s: str) -> str:
    return "'" + str(s).replace("'", "'\\''") + "'"


def _as_quote(s: str) -> str:
    """AppleScript string literal.

    Not JSON: AppleScript has no ``\\uXXXX`` escape, so ``json.dumps`` on any
    non-ASCII text (the Chinese prompt) makes osascript fail with -2741.
    Keep UTF-8 literal and escape only backslash / quote / line breaks.
    """
    out = (
        str(s)
        .replace("\\", "\\\\")
        .replace('"', '\\"')
        .replace("\r", "\\r")
        .replace("\n", "\\n")
        .replace("\t", "\\t")
    )
    return '"' + out + '"'


def build_admin_script(launch_cmd: str, prompt: str) -> str:
    """AppleScript that runs ``launch_cmd`` as admin. Exposed for build checks."""
    return (
        f"do shell script {_as_quote(launch_cmd)} with administrator privileges "
        f"with prompt {_as_quote(prompt)}"
    )


def _send(sock: socket.socket, obj: Dict[str, Any]) -> None:
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) > _MAX_MSG:
        raise MacOSPrivIOError("message too large")
    sock.sendall(_HDR.pack(len(data)) + data)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("helper connection closed")
        buf.extend(chunk)
    return bytes(buf)


def _recv(sock: socket.socket) -> Dict[str, Any]:
    raw_len = _recv_exact(sock, 4)
    (n,) = _HDR.unpack(raw_len)
    if n <= 0 or n > _MAX_MSG:
        raise MacOSPrivIOError("invalid helper message length")
    raw = _recv_exact(sock, n)
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict):
        raise MacOSPrivIOError("helper response is not an object")
    return obj


def _parse_done(msg: Dict[str, Any]) -> Tuple[int, str]:
    """Parse a helper completion message without turning success 0 into 1."""
    raw_rc = msg.get("rc")
    rc = int(raw_rc) if raw_rc is not None else 1
    return rc, annotate_disk_oserror(str(msg.get("stderr") or ""))


def annotate_disk_oserror(stderr: str) -> str:
    """Explain Sequoia EPERM on /dev/rdisk after POSIX root is already granted."""
    text = str(stderr or "")
    if sys.platform != "darwin":
        return text
    low = text.lower()
    if "errno 1" not in low and "operation not permitted" not in low:
        return text
    hint = (
        "macOS 拒绝打开该存储设备（Errno 1 Operation not permitted）。"
        "管理员授权已经成功，但仍可能是：1) 分区仍挂在访达（请推出后重试）；"
        "2) 未授予「完全磁盘访问」。系统设置 → 隐私与安全性 → 完全磁盘访问，"
        "加入「UAVRC EMMC UFS Tool」后退出并重开应用。\n\n"
    )
    return hint + text if hint not in text else text


def gpt_args_need_priv(args: List[str]) -> bool:
    """True when this process cannot open the target raw device itself."""
    if sys.platform != "darwin":
        return False
    if "--image" in args:
        return False
    path = _device_path_from_args(args)
    if not path:
        return False
    cmd = args[0] if args else ""
    write_like = cmd in ("write", "write-test") and "--dry-run" not in args
    flag = os.O_RDWR if write_like else os.O_RDONLY
    try:
        fd = os.open(path, flag)
        os.close(fd)
        return False
    except OSError:
        return True


def _device_path_from_args(args: List[str]) -> str:
    try:
        from .macos_helper_main import device_path_from_gpt_args

        return device_path_from_gpt_args(args)
    except Exception:
        return ""


def output_paths_from_gpt_args(args: List[str]) -> List[str]:
    try:
        from .macos_helper_main import output_paths_from_gpt_args as _fn

        return _fn(args)
    except Exception:
        return []


class MacOSPrivSession:
    """One elevated helper process reused for the GUI lifetime."""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._run_lock = threading.Lock()
        self._sock_path = ""
        self._token = ""
        self._log_path = ""
        self._started = False
        self._helper_pid = 0
        self._source_stage = ""

    def ensure_started(self) -> None:
        with self._lock:
            self._ensure_started_unlocked()

    def _alive(self) -> bool:
        if not self._started or not self._sock_path:
            return False
        if not os.path.exists(self._sock_path):
            return False
        try:
            resp = self._rpc({"cmd": "ping"}, timeout=3)
            return bool(resp.get("ok"))
        except Exception:
            return False

    def _ensure_started_unlocked(self) -> None:
        if self._alive():
            return
        self._started = False
        token = secrets.token_hex(32)
        sock_path = f"/tmp/uavrc-priv-{os.getpid()}-{token[:8]}.sock"
        log_path = f"/tmp/uavrc-priv-{os.getpid()}.log"
        try:
            if os.path.exists(sock_path):
                os.unlink(sock_path)
        except OSError:
            pass
        self._token = token
        self._sock_path = sock_path
        self._log_path = log_path
        source_helper = ""
        source_executable = ""
        tools_dir = _tools_dir()
        if not getattr(sys, "frozen", False):
            source_helper, tools_dir = self._stage_source_helper()
            source_executable = _source_helper_executable()
        env = {
            "UAVRC_DISK_HELPER": "1",
            "UAVRC_HELPER_SOCK": sock_path,
            "UAVRC_HELPER_TOKEN": token,
            "UAVRC_HELPER_OWNER_UID": str(os.getuid()),
            "UAVRC_HELPER_OWNER_PID": str(os.getpid()),
            "UAVRC_HELPER_OWNER_HOME": os.path.expanduser("~"),
            "UAVRC_HELPER_TOOLS_DIR": tools_dir,
            "PYTHONDONTWRITEBYTECODE": "1",
        }
        launch = _launch_shell_command(
            env,
            log_path,
            source_helper=source_helper,
            source_executable=source_executable,
        )
        ascript = build_admin_script(launch, _PROMPT_ZH)
        try:
            proc = subprocess.run(
                ["osascript", "-e", ascript],
                capture_output=True,
                text=True,
                timeout=180,
            )
        except subprocess.TimeoutExpired as e:
            raise MacOSPrivIOError("等待管理员授权超时") from e
        except FileNotFoundError as e:
            raise MacOSPrivIOError("osascript 不可用") from e
        combined = ((proc.stderr or "") + " " + (proc.stdout or "")).strip()
        if proc.returncode != 0:
            low = combined.lower()
            if proc.returncode == 1 and (
                "-128" in combined or "user canceled" in low or "用户已取消" in combined
            ):
                raise MacOSPrivCancelled("未授权管理员权限，无法访问存储设备")
            raise MacOSPrivIOError(f"管理员授权失败：{combined or f'exit={proc.returncode}'}")
        pid_txt = (proc.stdout or "").strip().splitlines()
        if pid_txt:
            try:
                self._helper_pid = int(pid_txt[-1].strip())
            except ValueError:
                self._helper_pid = 0
        deadline = time.time() + _START_WAIT_SEC
        last_err = "helper socket not ready"
        while time.time() < deadline:
            if os.path.exists(sock_path):
                try:
                    resp = self._rpc({"cmd": "ping"}, timeout=2)
                    if resp.get("ok"):
                        self._started = True
                        return
                    last_err = str(resp.get("error") or "ping failed")
                except Exception as e:
                    last_err = str(e)
            time.sleep(0.15)
        extra = ""
        try:
            if os.path.isfile(log_path):
                with open(log_path, "r", encoding="utf-8", errors="replace") as f:
                    extra = f.read()[-1500:]
        except OSError:
            pass
        raise MacOSPrivIOError(
            f"特权 helper 未能启动：{last_err}" + (f"\n{extra}" if extra else "")
        )

    def _stage_source_helper(self) -> Tuple[str, str]:
        """Copy the stdlib-only helper to /tmp so root is not blocked by TCC.

        A helper launched from a project under ~/Documents cannot even read the
        venv's pyvenv.cfg on current macOS, regardless of uid 0.
        """
        if self._source_stage and os.path.isdir(self._source_stage):
            return (
                os.path.join(self._source_stage, "macos_helper_main.py"),
                os.path.join(self._source_stage, "tools"),
            )
        stage = tempfile.mkdtemp(prefix=f"uavrc-helper-src-{os.getuid()}-", dir="/tmp")
        tools = os.path.join(stage, "tools")
        os.makedirs(tools, mode=0o700)
        helper_src = os.path.abspath(
            os.path.join(os.path.dirname(__file__), "macos_helper_main.py")
        )
        helper_dst = os.path.join(stage, "macos_helper_main.py")
        shutil.copy2(helper_src, helper_dst)
        shutil.copy2(os.path.join(_tools_dir(), "gpt_tool.py"), tools)
        os.chmod(stage, 0o700)
        os.chmod(helper_dst, 0o600)
        os.chmod(os.path.join(tools, "gpt_tool.py"), 0o600)
        self._source_stage = stage
        return helper_dst, tools

    def _connect(self, timeout: float) -> socket.socket:
        if not self._sock_path:
            raise MacOSPrivIOError("helper not started")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(timeout)
        sock.connect(self._sock_path)
        return sock

    def _rpc(self, payload: Dict[str, Any], timeout: float = 30) -> Dict[str, Any]:
        msg = dict(payload)
        msg["token"] = self._token
        sock = self._connect(timeout)
        try:
            _send(sock, msg)
            return _recv(sock)
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def run_gpt(
        self,
        args: List[str],
        *,
        line_cb: LineCb = None,
        chown_paths: Optional[List[str]] = None,
        timeout: float = 3600,
    ) -> Tuple[int, str]:
        self.ensure_started()
        payload = {
            "cmd": "run_gpt",
            "token": self._token,
            "args": list(args),
            "chown_paths": list(chown_paths or []),
        }
        with self._run_lock:
            return self._run_gpt_unlocked(payload, line_cb=line_cb, timeout=timeout)

    def _run_gpt_unlocked(
        self,
        payload: Dict[str, Any],
        *,
        line_cb: LineCb,
        timeout: float,
    ) -> Tuple[int, str]:
        sock = self._connect(min(30.0, timeout))
        deadline = time.time() + max(5.0, float(timeout))
        try:
            _send(sock, payload)
            while True:
                remaining = deadline - time.time()
                if remaining <= 0:
                    try:
                        self.abort()
                    except Exception:
                        pass
                    raise MacOSPrivIOError("磁盘操作超时")
                sock.settimeout(min(120.0, remaining))
                msg = _recv(sock)
                kind = str(msg.get("t") or "")
                if kind == "line":
                    if line_cb is not None:
                        line_cb(str(msg.get("s") or ""))
                    continue
                if kind == "done":
                    return _parse_done(msg)
                if kind == "error" or msg.get("ok") is False:
                    raise MacOSPrivIOError(str(msg.get("error") or "helper error"))
                raise MacOSPrivIOError(f"unexpected helper message: {kind or msg}")
        except MacOSPrivCancelled:
            raise
        except MacOSPrivIOError:
            raise
        except Exception as e:
            raise MacOSPrivIOError(f"helper I/O failed: {e}") from e
        finally:
            try:
                sock.close()
            except Exception:
                pass

    def unmount(self, bsd: str, *, force: bool = False) -> Tuple[bool, str]:
        self.ensure_started()
        resp = self._rpc({"cmd": "unmount", "bsd": bsd, "force": bool(force)}, timeout=90)
        detail = str(resp.get("detail") or "")
        if resp.get("ok"):
            return True, detail or "unmounted"
        return False, detail or str(resp.get("error") or "unmount failed")

    def abort(self) -> None:
        if not self._sock_path or not os.path.exists(self._sock_path):
            return
        try:
            self._rpc({"cmd": "abort"}, timeout=5)
        except Exception:
            pass

    def close(self) -> None:
        sock_path = ""
        source_stage = ""
        with self._lock:
            if self._sock_path and os.path.exists(self._sock_path):
                try:
                    self._rpc({"cmd": "quit"}, timeout=5)
                except Exception:
                    pass
            pid = self._helper_pid
            if pid:
                try:
                    os.kill(pid, 15)
                except OSError:
                    pass
            self._started = False
            self._helper_pid = 0
            sock_path = self._sock_path
            self._sock_path = ""
            self._token = ""
            source_stage = self._source_stage
            self._source_stage = ""
        if sock_path:
            try:
                os.unlink(sock_path)
            except OSError:
                pass
        if source_stage:
            shutil.rmtree(source_stage, ignore_errors=True)


_SESSION: Optional[MacOSPrivSession] = None
_SESSION_LOCK = threading.Lock()


def get_session() -> MacOSPrivSession:
    global _SESSION
    with _SESSION_LOCK:
        if _SESSION is None:
            _SESSION = MacOSPrivSession()
        return _SESSION


def shutdown_session() -> None:
    global _SESSION
    with _SESSION_LOCK:
        sess = _SESSION
        _SESSION = None
    if sess is not None:
        sess.close()


def abort_current() -> bool:
    sess = _SESSION
    if sess is None:
        return False
    if not sess._started or not sess._sock_path or not os.path.exists(sess._sock_path):
        return False
    sess.abort()
    return True


def _tools_dir() -> str:
    if getattr(sys, "frozen", False):
        base = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
        return os.path.join(base, "tools")
    app_dir = os.path.dirname(os.path.abspath(__file__))
    return os.path.abspath(os.path.join(app_dir, "..", "..", "tools"))


def _source_helper_executable() -> str:
    """Installed signed app used as the root host during source development."""
    override = (os.environ.get("UAVRC_DEV_HELPER_APP") or "").strip()
    candidates = [override] if override else []
    candidates.append(
        "/Applications/UAVRC EMMC UFS Tool.app/Contents/MacOS/"
        "UAVRC EMMC UFS Tool"
    )
    for raw in candidates:
        if not raw:
            continue
        path = os.path.abspath(os.path.expanduser(raw))
        if path.endswith(".app"):
            name = os.path.splitext(os.path.basename(path))[0]
            path = os.path.join(path, "Contents", "MacOS", name)
        if os.path.isfile(path) and os.access(path, os.X_OK):
            return path
    return ""


def _launch_shell_command(
    env: Dict[str, str],
    log_path: str,
    *,
    source_helper: str = "",
    source_executable: str = "",
) -> str:
    assignments = " ".join(f"{k}={_sh_quote(v)}" for k, v in env.items())
    exe = sys.executable or "python3"
    if getattr(sys, "frozen", False):
        child = f"{assignments} {_sh_quote(exe)}"
    elif source_executable:
        child = f"{assignments} {_sh_quote(source_executable)}"
    elif source_helper:
        child = f"{assignments} /usr/bin/python3 -B {_sh_quote(source_helper)}"
    else:
        script = os.path.abspath(os.path.join(os.path.dirname(__file__), "..", "main.py"))
        child = f"{assignments} {_sh_quote(exe)} {_sh_quote(script)}"
    # BSD nohup tries to detach from the AppleScript pseudo-console and fails
    # with ENOTTY. Ignore SIGHUP in the shell instead; redirect all three
    # standard streams so `do shell script` can return immediately.
    return (
        f"trap '' HUP; {child} </dev/null >/dev/null "
        f"2>>{_sh_quote(log_path)} & echo $!"
    )


def open_fda_settings() -> Tuple[bool, str]:
    """Open System Settings → Privacy → Full Disk Access (best-effort, secondary)."""
    try:
        subprocess.Popen(
            [
                "open",
                "x-apple.systempreferences:com.apple.preference.security?Privacy_AllFiles",
            ]
        )
        return True, "opened"
    except Exception as e:
        return False, str(e)
