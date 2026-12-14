"""Root-side macOS disk helper: Unix-socket protocol, runs gpt_tool as root.

Launched by app/disk_backend/macos_priv.py via osascript (administrator privileges)
with UAVRC_DISK_HELPER=1. The GUI process stays unprivileged.

Protocol: 4-byte big-endian length + UTF-8 JSON object. Every request includes
``token``. Commands: ping, run_gpt, unmount, abort, quit.
"""

from __future__ import annotations

import importlib.util
import json
import os
import plistlib
import re
import select
import signal
import socket
import struct
import subprocess
import sys
import time
import traceback
from typing import Any, Dict, List, Optional

_HDR = struct.Struct(">I")
_MAX_MSG = 16 * 1024 * 1024
_ALLOWED_CMDS = frozenset({"list", "dump", "dump-range", "write", "write-test"})
_DISK_RE = re.compile(r"^/dev/r?disk(\d+)$")
_BSD_RE = re.compile(r"^disk(\d+)$")
_OUTPUT_FLAGS = frozenset({"--json", "--out", "--backup-out"})

_CHILD_PID: Optional[int] = None
_GPT_MOD = None


class HelperError(RuntimeError):
    pass


def _send(sock: socket.socket, obj: Dict[str, Any]) -> None:
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
    if len(data) > _MAX_MSG:
        raise HelperError("message too large")
    sock.sendall(_HDR.pack(len(data)) + data)


def _recv_exact(sock: socket.socket, n: int) -> bytes:
    buf = bytearray()
    while len(buf) < n:
        chunk = sock.recv(n - len(buf))
        if not chunk:
            raise EOFError("connection closed")
        buf.extend(chunk)
    return bytes(buf)


def _recv(sock: socket.socket) -> Dict[str, Any]:
    raw_len = _recv_exact(sock, 4)
    (n,) = _HDR.unpack(raw_len)
    if n <= 0 or n > _MAX_MSG:
        raise HelperError("invalid message length")
    raw = _recv_exact(sock, n)
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict):
        raise HelperError("request must be object")
    return obj


def _pid_alive(pid: int) -> bool:
    if pid <= 0:
        return False
    try:
        os.kill(pid, 0)
        return True
    except ProcessLookupError:
        return False
    except PermissionError:
        return True
    except OSError:
        return False


def _hide_from_dock() -> None:
    """Best-effort: avoid a second Dock icon for the root helper process."""
    try:
        import ctypes
        import ctypes.util

        lib_name = ctypes.util.find_library("ApplicationServices")
        if not lib_name:
            return
        lib = ctypes.cdll.LoadLibrary(lib_name)

        class _PSN(ctypes.Structure):
            _fields_ = [("high", ctypes.c_uint32), ("low", ctypes.c_uint32)]

        psn = _PSN(0, 2)  # kCurrentProcess
        k_bg = 2  # kProcessTransformToBackgroundApplication
        lib.TransformProcessType(ctypes.byref(psn), ctypes.c_int(k_bg))
    except Exception:
        pass


def _load_gpt_tool(tools_dir: str):
    global _GPT_MOD
    if _GPT_MOD is not None:
        return _GPT_MOD
    gpt_path = os.path.join(tools_dir, "gpt_tool.py")
    if not os.path.isfile(gpt_path):
        raise HelperError(f"gpt_tool missing: {gpt_path}")
    spec = importlib.util.spec_from_file_location("uavrc_gpt_tool_helper", gpt_path)
    if spec is None or spec.loader is None:
        raise HelperError(f"cannot load gpt_tool: {gpt_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _GPT_MOD = mod
    return mod


def device_path_from_gpt_args(args: List[str]) -> str:
    """Resolve --disk/--device; empty string means --image or no device."""
    image = None
    device = None
    disk = None
    i = 1
    while i < len(args):
        a = args[i]
        if a == "--image" and i + 1 < len(args):
            image = args[i + 1]
            i += 2
            continue
        if a == "--device" and i + 1 < len(args):
            device = args[i + 1]
            i += 2
            continue
        if a == "--disk" and i + 1 < len(args):
            disk = args[i + 1]
            i += 2
            continue
        i += 1
    if image:
        return ""
    if device:
        dev = str(device).strip()
        if dev.startswith("/dev/"):
            return dev
        if dev.isdigit():
            n = int(dev)
            rpath = f"/dev/rdisk{n}"
            return rpath if os.path.exists(rpath) else f"/dev/disk{n}"
        if dev.startswith("rdisk"):
            return f"/dev/{dev}"
        if dev.startswith("disk"):
            rpath = f"/dev/r{dev}"
            return rpath if os.path.exists(rpath) else f"/dev/{dev}"
        return dev
    if disk is not None and str(disk).strip() != "":
        n = int(disk)
        rpath = f"/dev/rdisk{n}"
        return rpath if os.path.exists(rpath) else f"/dev/disk{n}"
    return ""


def output_paths_from_gpt_args(args: List[str]) -> List[str]:
    out: List[str] = []
    i = 0
    while i < len(args):
        if args[i] in _OUTPUT_FLAGS and i + 1 < len(args):
            out.append(args[i + 1])
            i += 2
            continue
        i += 1
    return out


def safe_device_path(path: str) -> str:
    p = os.path.realpath(str(path or ""))
    m = _DISK_RE.match(p)
    if not m:
        raise HelperError(f"refusing non-disk path: {path}")
    if int(m.group(1)) == 0:
        raise HelperError(f"refusing system disk: {path}")
    return p


def safe_bsd_name(bsd: str) -> str:
    name = os.path.basename(str(bsd or "").strip()).lstrip("r")
    if not _BSD_RE.match(name):
        raise HelperError(f"refusing bsd name: {bsd}")
    if name == "disk0":
        raise HelperError(f"refusing system disk: {bsd}")
    return name


def _unmount_disk(bsd: str) -> str:
    """Unmount slices so Sequoia FSKit volumes do not EPERM whole-disk open."""
    name = safe_bsd_name(bsd)
    last = ""
    for force in (False, True):
        argv = ["diskutil", "unmountDisk"]
        if force:
            argv.append("force")
        argv.append(name)
        try:
            r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
        except Exception as e:
            return f"unmount {name} failed: {e}"
        detail = ((r.stdout or "") + " " + (r.stderr or "")).strip()
        last = detail or f"exit={r.returncode}"
        low = last.lower()
        if r.returncode == 0 or "not mounted" in low or "was already" in low:
            return last or f"unmounted {name}"
    return last or f"unmount {name} failed"


def assert_external_disk(bsd: str) -> None:
    name = safe_bsd_name(bsd)
    try:
        raw = subprocess.check_output(
            ["diskutil", "info", "-plist", name],
            timeout=12,
        )
        info = plistlib.loads(raw) if raw else {}
    except Exception as e:
        raise HelperError(f"diskutil info failed for {name}: {e}") from e
    if not isinstance(info, dict):
        raise HelperError(f"diskutil info empty for {name}")
    if bool(info.get("Internal")):
        raise HelperError(f"refusing internal disk: {name}")


def assert_user_output_path(path: str, owner_uid: int, owner_home: str) -> str:
    ap = os.path.abspath(str(path or ""))
    if not ap or ap == os.sep:
        raise HelperError("refusing empty output path")
    home = os.path.realpath(owner_home) if owner_home else ""
    real_parent = os.path.realpath(os.path.dirname(ap))
    candidates = [ap]
    try:
        candidates.append(os.path.realpath(ap))
    except OSError:
        pass
    allowed_prefixes = []
    if home:
        allowed_prefixes.append(home + os.sep)
    allowed_prefixes.extend(("/tmp/", "/var/folders/", "/private/tmp/", "/private/var/folders/"))
    for cand in candidates:
        if any(cand.startswith(p) for p in allowed_prefixes):
            return ap
    if os.path.isdir(real_parent):
        try:
            if os.stat(real_parent).st_uid == owner_uid:
                return ap
        except OSError:
            pass
    raise HelperError(f"refusing output path: {path}")


def _chown_outputs(paths: List[str], owner_uid: int, owner_home: str) -> None:
    gid = -1
    try:
        import pwd

        gid = pwd.getpwuid(owner_uid).pw_gid
    except Exception:
        pass
    seen = set()
    for raw in paths:
        if not raw:
            continue
        try:
            ap = assert_user_output_path(str(raw), owner_uid, owner_home)
        except HelperError:
            continue
        if ap in seen:
            continue
        seen.add(ap)
        if not os.path.lexists(ap):
            continue
        try:
            os.chown(ap, owner_uid, gid)
        except OSError:
            pass


def _run_gpt_in_child(args: List[str], tools_dir: str) -> int:
    mod = _load_gpt_tool(tools_dir)
    old_argv = sys.argv[:]
    try:
        sys.argv = ["gpt_tool.py", *args]
        try:
            rc = mod.main()
            if rc is None:
                rc = 0
        except SystemExit as e:
            code = e.code
            if isinstance(code, int):
                rc = code
            elif code is None:
                rc = 0
            else:
                sys.stderr.write(str(code) + "\n")
                rc = 1
        except Exception:
            traceback.print_exc()
            rc = 1
        try:
            sys.stdout.flush()
            sys.stderr.flush()
        except Exception:
            pass
        return int(rc)
    finally:
        sys.argv = old_argv


class _HelperServer:
    def __init__(self) -> None:
        self.sock_path = os.environ.get("UAVRC_HELPER_SOCK") or ""
        self.token = os.environ.get("UAVRC_HELPER_TOKEN") or ""
        self.owner_uid = int(os.environ.get("UAVRC_HELPER_OWNER_UID") or "0")
        self.owner_pid = int(os.environ.get("UAVRC_HELPER_OWNER_PID") or "0")
        self.owner_home = os.environ.get("UAVRC_HELPER_OWNER_HOME") or ""
        self.tools_dir = os.environ.get("UAVRC_HELPER_TOOLS_DIR") or ""
        if not self.sock_path or not self.token:
            raise HelperError("missing UAVRC_HELPER_SOCK/TOKEN")
        if self.owner_uid <= 0 or self.owner_pid <= 0:
            raise HelperError("missing owner uid/pid")
        self._lsock: Optional[socket.socket] = None
        self._child_pid: Optional[int] = None
        self._child_out: Optional[int] = None
        self._child_err: Optional[int] = None
        self._active: Optional[socket.socket] = None
        self._out_buf = b""
        self._err_buf = b""
        self._chown_paths: List[str] = []
        self._last_activity = time.time()
        self._shutdown = False

    def _bind(self) -> None:
        if os.path.exists(self.sock_path):
            try:
                os.unlink(self.sock_path)
            except OSError:
                pass
        lsock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        lsock.bind(self.sock_path)
        try:
            os.chown(self.sock_path, self.owner_uid, -1)
        except OSError:
            pass
        os.chmod(self.sock_path, 0o600)
        lsock.listen(8)
        lsock.setblocking(False)
        self._lsock = lsock

    def _check_token(self, msg: Dict[str, Any]) -> None:
        if str(msg.get("token") or "") != self.token:
            raise HelperError("bad token")

    def _kill_child(self, sig: int = signal.SIGTERM) -> None:
        pid = self._child_pid
        if not pid:
            return
        try:
            os.kill(pid, sig)
        except OSError:
            pass

    def _close_child_fds(self) -> None:
        for fd in (self._child_out, self._child_err):
            if fd is not None:
                try:
                    os.close(fd)
                except OSError:
                    pass
        self._child_out = None
        self._child_err = None

    def _reap_status(self, status: int) -> int:
        if os.WIFEXITED(status):
            return os.WEXITSTATUS(status)
        if os.WIFSIGNALED(status):
            return 128 + os.WTERMSIG(status)
        return 1

    def _finish_child(self, rc: Optional[int] = None) -> None:
        stderr_text = self._err_buf.decode("utf-8", errors="replace")
        pid = self._child_pid
        if rc is None and pid:
            try:
                _wpid, status = os.waitpid(pid, 0)
                rc = self._reap_status(status)
            except OSError:
                rc = 1
        if rc is None:
            rc = 1
        self._child_pid = None
        global _CHILD_PID
        _CHILD_PID = None
        self._close_child_fds()
        leftover = self._out_buf.decode("utf-8", errors="replace")
        self._out_buf = b""
        self._err_buf = b""
        conn = self._active
        self._active = None
        paths = self._chown_paths
        self._chown_paths = []
        _chown_outputs(paths, self.owner_uid, self.owner_home)
        if conn is not None:
            try:
                if leftover.strip():
                    for line in leftover.splitlines():
                        _send(conn, {"t": "line", "s": line})
                _send(conn, {"t": "done", "rc": int(rc), "stderr": stderr_text})
            except Exception:
                pass
            try:
                conn.close()
            except Exception:
                pass

    def _spawn_gpt(self, conn: socket.socket, args: List[str], chown_paths: List[str]) -> None:
        if self._child_pid is not None:
            _send(conn, {"t": "error", "error": "helper busy"})
            conn.close()
            return
        if not args or args[0] not in _ALLOWED_CMDS:
            raise HelperError(f"command not allowed: {args[:1]}")
        device = device_path_from_gpt_args(args)
        if device:
            safe = safe_device_path(device)
            bsd = os.path.basename(safe).lstrip("r")
            assert_external_disk(bsd)
            try:
                detail = _unmount_disk(bsd)
                _send(conn, {"t": "line", "s": f"unmount {bsd}: {detail}"})
            except Exception as e:
                try:
                    _send(conn, {"t": "line", "s": f"unmount {bsd} skipped: {e}"})
                except Exception:
                    pass
        elif "--image" not in args:
            raise HelperError("run_gpt requires --disk, --device, or --image")
        combined = list(chown_paths) + output_paths_from_gpt_args(args)
        checked: List[str] = []
        for p in combined:
            checked.append(assert_user_output_path(p, self.owner_uid, self.owner_home))
        _load_gpt_tool(self.tools_dir)
        out_r, out_w = os.pipe()
        err_r, err_w = os.pipe()
        pid = os.fork()
        if pid == 0:
            try:
                os.close(out_r)
                os.close(err_r)
                if self._lsock is not None:
                    try:
                        self._lsock.close()
                    except Exception:
                        pass
                try:
                    conn.close()
                except Exception:
                    pass
                os.dup2(out_w, 1)
                os.dup2(err_w, 2)
                if out_w not in (1, 2):
                    os.close(out_w)
                if err_w not in (1, 2):
                    os.close(err_w)
                sys.stdout = os.fdopen(1, "w", buffering=1)
                sys.stderr = os.fdopen(2, "w", buffering=1)
                rc = _run_gpt_in_child(args, self.tools_dir)
            except Exception:
                try:
                    traceback.print_exc()
                except Exception:
                    pass
                rc = 1
            os._exit(int(rc) if isinstance(rc, int) else 1)
        os.close(out_w)
        os.close(err_w)
        os.set_blocking(out_r, False)
        os.set_blocking(err_r, False)
        self._child_pid = pid
        global _CHILD_PID
        _CHILD_PID = pid
        self._child_out = out_r
        self._child_err = err_r
        self._active = conn
        self._out_buf = b""
        self._err_buf = b""
        self._chown_paths = checked
        # Keep the GUI connection blocking so progress sends cannot raise BlockingIOError.

    def _drain_fd(self, fd: int, which: str) -> bool:
        """Read from child pipe. Returns False on EOF."""
        try:
            data = os.read(fd, 65536)
        except BlockingIOError:
            return True
        except OSError:
            return False
        if not data:
            return False
        if which == "out":
            self._out_buf += data
            while b"\n" in self._out_buf:
                line, self._out_buf = self._out_buf.split(b"\n", 1)
                text = line.decode("utf-8", errors="replace").rstrip("\r")
                if self._active is not None:
                    try:
                        _send(self._active, {"t": "line", "s": text})
                    except Exception:
                        self._kill_child()
        else:
            self._err_buf += data
        return True

    def _handle_request(self, conn: socket.socket, msg: Dict[str, Any]) -> None:
        self._check_token(msg)
        cmd = str(msg.get("cmd") or "").strip().lower()
        if cmd == "ping":
            _send(conn, {"ok": True, "t": "pong", "uid": os.geteuid(), "pid": os.getpid()})
            conn.close()
            return
        if cmd == "quit":
            _send(conn, {"ok": True, "t": "bye"})
            conn.close()
            self._kill_child()
            self._shutdown = True
            return
        if cmd == "abort":
            self._kill_child()
            _send(conn, {"ok": True, "t": "aborted"})
            conn.close()
            return
        if cmd == "unmount":
            bsd = safe_bsd_name(str(msg.get("bsd") or ""))
            assert_external_disk(bsd)
            force = bool(msg.get("force"))
            argv = ["diskutil", "unmountDisk"]
            if force:
                argv.append("force")
            argv.append(bsd)
            r = subprocess.run(argv, capture_output=True, text=True, timeout=60)
            detail = ((r.stdout or "") + " " + (r.stderr or "")).strip()
            ok = r.returncode == 0
            _send(conn, {"ok": ok, "t": "unmount", "detail": detail or f"exit={r.returncode}"})
            conn.close()
            return
        if cmd == "run_gpt":
            raw_args = msg.get("args") or []
            if not isinstance(raw_args, list) or not all(isinstance(x, str) for x in raw_args):
                raise HelperError("args must be string list")
            raw_paths = msg.get("chown_paths") or []
            if not isinstance(raw_paths, list):
                raw_paths = []
            paths = [str(x) for x in raw_paths]
            self._spawn_gpt(conn, [str(x) for x in raw_args], paths)
            return
        raise HelperError(f"unknown cmd: {cmd}")

    def serve(self) -> int:
        self._bind()
        assert self._lsock is not None
        try:
            while not self._shutdown:
                if not _pid_alive(self.owner_pid):
                    break
                rlist: List[Any] = [self._lsock]
                if self._child_out is not None:
                    rlist.append(self._child_out)
                if self._child_err is not None:
                    rlist.append(self._child_err)
                try:
                    readable, _, _ = select.select(rlist, [], [], 1.0)
                except (InterruptedError, OSError):
                    continue
                if self._lsock in readable:
                    try:
                        conn, _unused = self._lsock.accept()
                    except BlockingIOError:
                        conn = None
                    if conn is not None:
                        conn.setblocking(True)
                        conn.settimeout(30)
                        try:
                            msg = _recv(conn)
                            self._last_activity = time.time()
                            self._handle_request(conn, msg)
                        except Exception as e:
                            try:
                                _send(conn, {"t": "error", "error": str(e), "ok": False})
                            except Exception:
                                pass
                            try:
                                conn.close()
                            except Exception:
                                pass
                out_eof = False
                err_eof = False
                if self._child_out is not None and self._child_out in readable:
                    if not self._drain_fd(self._child_out, "out"):
                        out_eof = True
                if self._child_err is not None and self._child_err in readable:
                    if not self._drain_fd(self._child_err, "err"):
                        err_eof = True
                if self._child_pid is not None and (out_eof or err_eof):
                    # Wait until both pipes EOF or child has exited.
                    if self._child_out is not None and not out_eof:
                        if not self._drain_fd(self._child_out, "out"):
                            out_eof = True
                    if self._child_err is not None and not err_eof:
                        if not self._drain_fd(self._child_err, "err"):
                            err_eof = True
                    reaped_rc: Optional[int] = None
                    try:
                        waited, status = os.waitpid(self._child_pid, os.WNOHANG)
                        if waited:
                            reaped_rc = self._reap_status(status)
                    except OSError:
                        waited = self._child_pid
                        reaped_rc = 1
                    if waited or (out_eof and err_eof):
                        self._finish_child(reaped_rc)
                        self._last_activity = time.time()
        finally:
            self._kill_child(signal.SIGKILL)
            if self._child_pid:
                try:
                    os.waitpid(self._child_pid, 0)
                except OSError:
                    pass
            self._close_child_fds()
            if self._active is not None:
                try:
                    self._active.close()
                except Exception:
                    pass
            if self._lsock is not None:
                try:
                    self._lsock.close()
                except Exception:
                    pass
            try:
                if self.sock_path and os.path.exists(self.sock_path):
                    os.unlink(self.sock_path)
            except OSError:
                pass
        return 0


def main() -> int:
    if sys.platform != "darwin":
        sys.stderr.write("macos helper is darwin-only\n")
        return 2
    _hide_from_dock()
    try:
        os.chdir("/")
    except OSError:
        pass
    try:
        return _HelperServer().serve()
    except Exception:
        traceback.print_exc()
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
