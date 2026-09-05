#!/usr/bin/env python3
"""macOS privileged-helper wiring + frozen-bundle smoke checks.

Usage:
  python tools/check_macos_helper_bundle.py              # source wiring only
  python tools/check_macos_helper_bundle.py --app PATH   # wiring + .app smoke
"""

from __future__ import annotations

import argparse
import json
import os
import re
import socket
import struct
import subprocess
import sys
import time
from pathlib import Path
from typing import Any, Dict, List, Optional

ROOT = Path(__file__).resolve().parent.parent
_HDR = struct.Struct(">I")
_ANCHORS = ("UAVRC_DISK_HELPER", "macos_priv", "_strip_gpt_invocation")
_CODE_GLOBS = (
    "app/**/*.py",
    "packaging/**/*",
    "tools/*.py",
    "tools/*.sh",
    "build_macos.sh",
    "build_macos_legacy.sh",
    ".github/workflows/*.yml",
)


class CheckError(RuntimeError):
    pass


def _fail(msg: str) -> None:
    raise CheckError(msg)


def check_wiring() -> None:
    main_py = ROOT / "app" / "main.py"
    spec = ROOT / "packaging" / "uavrc_desktop_macos.spec"
    helper = ROOT / "app" / "disk_backend" / "macos_helper_main.py"
    gpt = ROOT / "tools" / "gpt_tool.py"
    for p, label in (
        (main_py, "app/main.py"),
        (spec, "packaging/uavrc_desktop_macos.spec"),
        (helper, "app/disk_backend/macos_helper_main.py"),
        (gpt, "tools/gpt_tool.py"),
    ):
        if not p.is_file():
            _fail(f"missing {label}")

    main_text = main_py.read_text(encoding="utf-8")
    spec_text = spec.read_text(encoding="utf-8")
    for anchor in _ANCHORS:
        if anchor not in main_text:
            _fail(
                f"app/main.py missing privilege-helper anchor {anchor!r}. "
                "GPT/read/write on macOS will hit Errno 13. See docs/MAC_CLIENT.md §6."
            )

    helper_line = 0
    pyside_line = 10**9
    for i, line in enumerate(main_text.splitlines(), 1):
        if "UAVRC_DISK_HELPER" in line and helper_line == 0:
            helper_line = i
        if re.match(r"^from PySide6\b", line) or re.match(r"^import PySide6\b", line):
            pyside_line = min(pyside_line, i)
    if helper_line == 0 or helper_line >= pyside_line:
        _fail(
            f"UAVRC_DISK_HELPER early-exit must appear before PySide6 import "
            f"(helper line {helper_line}, PySide6 line {pyside_line}). "
            "If the branch is inside main(), a root helper will load Qt and "
            "may create root-owned files in the user home."
        )

    if "disk_backend.macos_helper_main" not in spec_text:
        _fail(
            "packaging/uavrc_desktop_macos.spec hiddenimports must include "
            "disk_backend.macos_helper_main (conditional import is not traced)."
        )
    if "macos_webengine" not in spec_text:
        _fail(
            "packaging/uavrc_desktop_macos.spec hiddenimports must include "
            "macos_webengine (frozen Mac must locate QtWebEngineProcess)."
        )
    if "tools" not in spec_text or "gpt_tool.py" not in spec_text:
        _fail(
            "packaging/uavrc_desktop_macos.spec datas must include tools/gpt_tool.py "
            "(helper loads it via importlib by path)."
        )

    stale: List[str] = []
    for pattern in _CODE_GLOBS:
        for path in ROOT.glob(pattern):
            if not path.is_file():
                continue
            if path.resolve() == Path(__file__).resolve():
                continue
            try:
                text = path.read_text(encoding="utf-8")
            except (OSError, UnicodeDecodeError):
                continue
            if "macos_disk_io_helper" in text:
                stale.append(str(path.relative_to(ROOT)))
    if stale:
        _fail(
            "stale macos_disk_io_helper references (helper is now "
            "disk_backend.macos_helper_main):\n  " + "\n  ".join(stale)
        )
    print("OK: privilege-helper wiring")


def _load_macos_priv():
    import importlib.util

    path = ROOT / "app" / "disk_backend" / "macos_priv.py"
    spec = importlib.util.spec_from_file_location("_uavrc_macos_priv", path)
    if spec is None or spec.loader is None:
        _fail(f"cannot load {path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


def check_osascript() -> None:
    """The admin prompt is AppleScript source; a bad literal only fails at runtime.

    AppleScript has no \\uXXXX escape, so JSON-encoding the Chinese prompt made
    osascript abort with -2741 before any password dialog appeared.
    """
    mod = _load_macos_priv()
    build = getattr(mod, "build_admin_script", None)
    if build is None:
        _fail("app/disk_backend/macos_priv.py must expose build_admin_script()")
    parse_done = getattr(mod, "_parse_done", None)
    if parse_done is None or parse_done({"rc": 0, "stderr": ""}) != (0, ""):
        _fail("macos_priv must preserve helper success rc=0")

    launch = mod._launch_shell_command(
        {
            "UAVRC_DISK_HELPER": "1",
            "UAVRC_HELPER_SOCK": "/tmp/uavrc-priv-check.sock",
            "UAVRC_HELPER_TOKEN": "0" * 64,
            "UAVRC_HELPER_OWNER_UID": "501",
            "UAVRC_HELPER_OWNER_PID": "1234",
            "UAVRC_HELPER_OWNER_HOME": "/Users/some user",
            "UAVRC_HELPER_TOOLS_DIR": "/Applications/UAVRC EMMC UFS Tool.app/Contents/Frameworks/tools",
        },
        "/tmp/uavrc-priv-check.log",
    )
    if re.search(r"(^|\s)nohup(\s|$)", launch):
        _fail(
            "helper launch must not use BSD nohup; under `do shell script` it "
            "fails with 'can't detach from console: Inappropriate ioctl'."
        )
    if "trap '' HUP" not in launch or "</dev/null" not in launch:
        _fail("helper launch must ignore SIGHUP and redirect stdin")
    source_launch = mod._launch_shell_command(
        {"UAVRC_DISK_HELPER": "1"},
        "/tmp/uavrc-priv-check.log",
        source_helper="/tmp/uavrc-helper-src-check/macos_helper_main.py",
    )
    if "/usr/bin/python3 -B" not in source_launch:
        _fail(
            "source helper must use staged /tmp script with system Python; "
            "~/Documents venv is blocked by macOS TCC for the root process"
        )
    installed_launch = mod._launch_shell_command(
        {"UAVRC_DISK_HELPER": "1"},
        "/tmp/uavrc-priv-check.log",
        source_helper="/tmp/uavrc-helper-src-check/macos_helper_main.py",
        source_executable=(
            "/Applications/UAVRC EMMC UFS Tool.app/Contents/MacOS/"
            "UAVRC EMMC UFS Tool"
        ),
    )
    if "/Applications/UAVRC EMMC UFS Tool.app/Contents/MacOS/" not in installed_launch:
        _fail("source mode must prefer the installed signed app as helper host")
    script = build(launch, mod._PROMPT_ZH)
    if "\\u" in script:
        _fail(
            "admin AppleScript contains a \\uXXXX escape (JSON quoting?). "
            "AppleScript does not support it and fails with -2741."
        )
    if sys.platform != "darwin":
        print("OK: admin AppleScript literal (compile skipped: not macOS)")
        return

    import tempfile

    with tempfile.TemporaryDirectory() as td:
        out = os.path.join(td, "check.scpt")
        proc = subprocess.run(
            ["osacompile", "-o", out, "-e", script],
            capture_output=True,
            text=True,
        )
    if proc.returncode != 0:
        _fail(
            "admin AppleScript does not compile: "
            f"{(proc.stderr or proc.stdout or '').strip()}\nscript:\n{script}"
        )
    print("OK: admin AppleScript compiles")


def _send(sock: socket.socket, obj: Dict[str, Any]) -> None:
    data = json.dumps(obj, ensure_ascii=False).encode("utf-8")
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
    (n,) = _HDR.unpack(_recv_exact(sock, 4))
    raw = _recv_exact(sock, n)
    obj = json.loads(raw.decode("utf-8"))
    if not isinstance(obj, dict):
        raise CheckError("helper response is not an object")
    return obj


def _bundle_exe(app: Path) -> Path:
    macos = app / "Contents" / "MacOS"
    if not macos.is_dir():
        _fail(f"not a .app bundle: {app}")
    cands = [p for p in macos.iterdir() if p.is_file() and not p.name.startswith(".")]
    if not cands:
        _fail(f"no executable under {macos}")
    # Prefer the non-dot Mach-O whose name matches the .app stem.
    stem = app.stem
    for p in cands:
        if p.name == stem:
            return p
    return cands[0]


def _bundle_tools_dir(app: Path) -> Path:
    for rel in (
        Path("Contents") / "Frameworks" / "tools",
        Path("Contents") / "MacOS" / "_internal" / "tools",
        Path("Contents") / "Resources" / "tools",
    ):
        gpt = app / rel / "gpt_tool.py"
        if gpt.is_file():
            return gpt.parent
    _fail(
        f"tools/gpt_tool.py missing inside {app.name} "
        "(spec datas must bundle it; helper loads by path)."
    )
    raise AssertionError("unreachable")


def check_bundle(app: Path) -> None:
    app = app.resolve()
    if not app.is_dir() or app.suffix != ".app":
        _fail(f"expected a .app directory: {app}")
    exe = _bundle_exe(app)
    tools_dir = _bundle_tools_dir(app)
    print(f"OK: bundled gpt_tool at {tools_dir / 'gpt_tool.py'}")

    sys.path.insert(0, str(ROOT / "app"))
    try:
        from macos_webengine import WebEngineLayoutError, check_app_layout
    except ImportError as e:
        _fail(f"cannot import macos_webengine: {e}")
    try:
        layout = check_app_layout(app)
    except WebEngineLayoutError as e:
        _fail(str(e))
    print(f"OK: WebEngine process {layout.process.name}")
    print(f"OK: WebEngine resources {layout.resources}")

    sock_path = f"/tmp/uavrc-check-priv-{os.getpid()}.sock"
    log_path = f"/tmp/uavrc-check-priv-{os.getpid()}.log"
    token = f"check-{os.getpid()}-{int(time.time())}"
    try:
        os.unlink(sock_path)
    except OSError:
        pass
    env = os.environ.copy()
    env.update(
        {
            "UAVRC_DISK_HELPER": "1",
            "UAVRC_HELPER_SOCK": sock_path,
            "UAVRC_HELPER_TOKEN": token,
            "UAVRC_HELPER_OWNER_UID": str(os.getuid()),
            "UAVRC_HELPER_OWNER_PID": str(os.getpid()),
            "UAVRC_HELPER_OWNER_HOME": os.path.expanduser("~"),
            "UAVRC_HELPER_TOOLS_DIR": str(tools_dir),
        }
    )
    proc = subprocess.Popen(
        [str(exe)],
        env=env,
        stdout=subprocess.DEVNULL,
        stderr=open(log_path, "ab"),
        cwd="/",
    )
    try:
        # The first exec immediately after ad-hoc signing can be delayed while
        # macOS validates the large bundle. Subsequent starts are much faster.
        deadline = time.time() + 90
        last_note = "helper socket not created"
        while time.time() < deadline:
            if os.path.exists(sock_path):
                break
            if proc.poll() is not None:
                extra = ""
                try:
                    extra = Path(log_path).read_text(encoding="utf-8", errors="replace")[-1200:]
                except OSError:
                    pass
                _fail(
                    f"helper exited early rc={proc.returncode}. "
                    "Early-exit branch may be after Qt import. "
                    f"log:\n{extra}"
                )
            time.sleep(0.2)
        else:
            _fail(
                f"{last_note} within 90s (frozen helper failed to start). "
                "See docs/MAC_CLIENT.md §6.0."
            )

        def rpc(payload: Dict[str, Any], timeout: float = 5) -> Dict[str, Any]:
            sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
            sock.settimeout(timeout)
            sock.connect(sock_path)
            try:
                _send(sock, {**payload, "token": token})
                return _recv(sock)
            finally:
                sock.close()

        pong = rpc({"cmd": "ping"})
        if not pong.get("ok"):
            _fail(f"helper ping failed: {pong}")
        print(f"OK: helper ping uid={pong.get('uid')} pid={pong.get('pid')}")

        home_json = str(Path.home() / "Library" / "Caches" / "UAVRC_EMMC_UFS_Tool" / "uavrc-check-disk0.json")
        sock = socket.socket(socket.AF_UNIX, socket.SOCK_STREAM)
        sock.settimeout(8)
        sock.connect(sock_path)
        try:
            _send(
                sock,
                {
                    "cmd": "run_gpt",
                    "token": token,
                    "args": ["list", "--disk", "0", "--json", home_json],
                    "chown_paths": [],
                },
            )
            refused = _recv(sock)
        finally:
            sock.close()
        err = str(refused.get("error") or "")
        if "system disk" not in err and "disk0" not in err:
            _fail(f"helper did not refuse disk0: {refused}")
        print("OK: helper refuses disk0")

        bye = rpc({"cmd": "quit"})
        if not bye.get("ok"):
            _fail(f"helper quit failed: {bye}")
        try:
            proc.wait(timeout=5)
        except subprocess.TimeoutExpired:
            proc.kill()
            _fail("helper did not exit after quit")
        print("OK: helper quit")
    finally:
        if proc.poll() is None:
            proc.kill()
            try:
                proc.wait(timeout=3)
            except subprocess.TimeoutExpired:
                pass
        for p in (sock_path, log_path):
            try:
                os.unlink(p)
            except OSError:
                pass


def main(argv: Optional[List[str]] = None) -> int:
    ap = argparse.ArgumentParser(description="Check macOS privilege-helper wiring / bundle smoke")
    ap.add_argument("--app", help="path to UAVRC EMMC UFS Tool.app")
    args = ap.parse_args(argv)
    try:
        check_wiring()
        check_osascript()
        if args.app:
            check_bundle(Path(args.app))
    except CheckError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
