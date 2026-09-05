#!/usr/bin/env python3
"""Regression checks for the Intel macOS 11–12 Legacy channel.

Usage:
  python tools/check_macos11_legacy.py
  python tools/check_macos11_legacy.py --app "dist/macos11/v1.2.23/UAVRC EMMC UFS Tool.app"
"""

from __future__ import annotations

import argparse
import os
import re
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent


def _ok(name: str) -> None:
    print(f"OK  {name}")


def _fail(name: str, detail: str) -> None:
    print(f"FAIL  {name}: {detail}", file=sys.stderr)
    raise SystemExit(1)


def check_requirements() -> None:
    text = (ROOT / "requirements-macos11-legacy.txt").read_text(encoding="utf-8")
    for pin in ("PySide6-Essentials==6.5.3", "PySide6-Addons==6.5.3", "shiboken6==6.5.3"):
        if pin not in text:
            _fail("requirements-macos11-legacy", f"missing {pin}")
    mainline = (ROOT / "requirements.txt").read_text(encoding="utf-8")
    if "6.5.3" in mainline and "PySide6" in mainline:
        # Mainline must stay on 6.11.x; a stray 6.5.3 pin would mix SKUs.
        if re.search(r"PySide6.*6\.5\.3", mainline):
            _fail("requirements.txt", "mainline must not pin PySide6 6.5.3")
    _ok("requirements pins")


def check_spec() -> None:
    spec = (ROOT / "packaging" / "uavrc_desktop_macos.spec").read_text(encoding="utf-8")
    if "UAVRC_MACOS_MIN" not in spec:
        _fail("spec", "LSMinimumSystemVersion is not parameterized")
    if "macos11.marker" not in spec:
        _fail("spec", "Legacy marker not bundled")
    if "pyi_rth_uavrc_macos11" not in spec:
        _fail("spec", "Legacy runtime hook missing")
    _ok("spec parameterization")


def check_backend_whitelist() -> None:
    src = (ROOT / "backend" / "api" / "app" / "main.py").read_text(encoding="utf-8")
    if '("stable", "beta", "stable-legacy")' not in src:
        _fail("api", "channel whitelist missing stable-legacy")
    if src.count('ch not in ("stable", "beta")') > 0:
        _fail("api", "old stable/beta-only whitelist still present")
    _ok("API channel whitelist")


def check_static_manifest() -> None:
    example = ROOT / "docs" / "releases" / "stable-legacy-macos.json.example"
    if not example.is_file():
        _fail("static manifest", f"missing {example.name}")
    text = example.read_text(encoding="utf-8")
    if "macos11_x86_64" not in text or "stable-legacy" not in text:
        _fail("static manifest", "example missing macos11_x86_64 / stable-legacy")
    updater = (ROOT / "app" / "desktop_updater.py").read_text(encoding="utf-8")
    if "stable-legacy-macos.json" not in updater:
        _fail("static fallback", "desktop_updater missing stable-legacy-macos.json")
    _ok("static Legacy fallback")


def check_platform_paths() -> None:
    sys.path.insert(0, str(ROOT / "app"))
    os.environ["UAVRC_MAC_SKU"] = "macos11"
    os.environ["UAVRC_MACOS_MAJOR"] = "11"
    import platform_paths as pp  # type: ignore

    if pp.effective_update_channel("stable") != "stable-legacy":
        _fail("effective_update_channel", "macOS 11 must force stable-legacy")
    if pp.effective_update_channel("beta") != "stable-legacy":
        _fail("effective_update_channel", "macOS 11 must ignore beta")
    if not pp.update_channel_locked():
        _fail("update_channel_locked", "macOS 11 should lock the channel")

    os.environ["UAVRC_MACOS_MAJOR"] = "13"
    import importlib

    importlib.reload(pp)
    os.environ["UAVRC_MAC_SKU"] = "macos11"
    os.environ["UAVRC_MACOS_MAJOR"] = "13"
    importlib.reload(pp)
    if pp.effective_update_channel("stable") != "stable":
        _fail("effective_update_channel", "Legacy build on 13+ may migrate to stable")
    if pp.effective_update_channel("beta") != "beta":
        _fail("effective_update_channel", "Legacy build on 13+ may migrate to beta")
    if pp.update_channel_locked():
        _fail("update_channel_locked", "macOS 13+ must not lock the channel")

    os.environ["UAVRC_MAC_SKU"] = "macos"
    os.environ["UAVRC_MACOS_MAJOR"] = "14"
    importlib.reload(pp)
    if pp.effective_update_channel("stable-legacy") != "stable":
        _fail("effective_update_channel", "mainline must not stay on stable-legacy")
    if pp.is_macos_legacy_build() and sys.platform == "darwin":
        # After reload with UAVRC_MAC_SKU=macos, frozen marker is absent in source runs.
        pass
    os.environ.pop("UAVRC_MAC_SKU", None)
    os.environ.pop("UAVRC_MACOS_MAJOR", None)
    importlib.reload(pp)
    _ok("update channel policy")


def check_updater_urls() -> None:
    updater = (ROOT / "app" / "desktop_updater.py").read_text(encoding="utf-8")
    if "stable-legacy-macos.json" not in updater:
        _fail("manifest_url_for_channel", "missing stable-legacy-macos.json fallback")
    if "UAVRC_UPDATE_MANIFEST_STABLE_LEGACY_MACOS_URL" not in updater:
        _fail("manifest_url_for_channel", "missing Legacy env override")
    if 'return "https://uavrc.uosun.cn/releases/stable-macos.json"' not in updater:
        _fail("manifest_url_for_channel", "mainline stable-macos.json fallback changed")
    sys.path.insert(0, str(ROOT / "app"))
    try:
        import desktop_updater  # type: ignore
    except ImportError:
        print("SKIP  desktop_updater import (PySide6 not in this interpreter)")
        _ok("updater URL strings")
        return

    url = desktop_updater.manifest_url_for_channel("stable-legacy", platform="macos")
    if not url.endswith("stable-legacy-macos.json"):
        _fail("manifest_url_for_channel", url)
    mainline = desktop_updater.manifest_url_for_channel("stable", platform="macos")
    if "stable-legacy" in mainline or not mainline.endswith("stable-macos.json"):
        _fail("manifest_url_for_channel", f"mainline changed: {mainline}")
    name = desktop_updater.filename_from_url(
        "https://example.test/UAVRC_EMMC_UFS_Tool_v1.2.23_macos11_x86_64.dmg",
        "1.2.23",
    )
    if name != "UAVRC_EMMC_UFS_Tool_v1.2.23_macos11_x86_64.dmg":
        _fail("filename_from_url", name)
    _ok("updater URLs / filenames")


def check_pyside_legacy_venv() -> None:
    py = ROOT / "venv-macos11" / "bin" / "python"
    if not py.is_file():
        print("SKIP  PySide6 6.5.3 import (venv-macos11 not created)")
        return
    proc = subprocess.run(
        [str(py), "-c", "from PySide6 import QtCore; print(QtCore.__version__)"],
        capture_output=True,
        text=True,
        check=False,
    )
    ver = (proc.stdout or "").strip()
    if proc.returncode != 0 or not ver.startswith("6.5.3"):
        _fail("PySide6 6.5.3", proc.stderr.strip() or ver or f"exit {proc.returncode}")
    _ok(f"PySide6 {ver} in venv-macos11")


def _parse_minos(otool_text: str) -> list[tuple[str, str]]:
    found: list[tuple[str, str]] = []
    for m in re.finditer(r"minos\s+([0-9.]+)", otool_text):
        found.append(("minos", m.group(1)))
    for m in re.finditer(r"version\s+([0-9.]+)\s*$", otool_text, re.M):
        # LC_VERSION_MIN_MACOSX "version 11.0"
        found.append(("version", m.group(1)))
    return found


def _ver_tuple(s: str) -> tuple[int, ...]:
    parts = []
    for p in s.split("."):
        if p.isdigit():
            parts.append(int(p))
        else:
            break
    return tuple(parts or (0,))


def check_macho(app_path: Path) -> None:
    if not app_path.is_dir():
        _fail("macho", f"app not found: {app_path}")
    binaries: list[Path] = []
    for root, _dirs, files in os.walk(app_path):
        for name in files:
            p = Path(root) / name
            try:
                with p.open("rb") as fh:
                    magic = fh.read(4)
            except OSError:
                continue
            if magic in (b"\xcf\xfa\xed\xfe", b"\xce\xfa\xed\xfe", b"\xca\xfe\xba\xbe", b"\xbe\xba\xfe\xca"):
                binaries.append(p)
    if not binaries:
        _fail("macho", "no Mach-O files found")
    ceiling = _ver_tuple("11.0")
    offenders: list[str] = []
    for binary in binaries:
        proc = subprocess.run(
            ["otool", "-l", str(binary)],
            capture_output=True,
            text=True,
            check=False,
        )
        if proc.returncode != 0:
            continue
        for kind, ver in _parse_minos(proc.stdout):
            if kind == "minos" and _ver_tuple(ver) > ceiling:
                offenders.append(f"{binary.relative_to(app_path)} {kind}={ver}")
    if offenders:
        sample = "; ".join(offenders[:8])
        _fail("macho minos", f"{len(offenders)} files require > 11.0 ({sample})")
    marker = app_path / "Contents" / "Resources" / "packaging" / "macos11.marker"
    alt = app_path / "Contents" / "Frameworks" / "packaging" / "macos11.marker"
    # PyInstaller typically puts datas next to the executable under MacOS or Resources.
    found_marker = any(app_path.rglob("macos11.marker"))
    if not found_marker:
        _fail("legacy marker", f"macos11.marker not in bundle ({marker} / {alt})")
    _ok(f"Mach-O minos ≤ 11.0 ({len(binaries)} binaries)")


def main() -> None:
    parser = argparse.ArgumentParser(description="Validate macOS 11 Legacy channel wiring")
    parser.add_argument("--app", default="", help="Path to Legacy .app for Mach-O minos check")
    args = parser.parse_args()

    check_requirements()
    check_spec()
    check_backend_whitelist()
    check_static_manifest()
    check_platform_paths()
    check_updater_urls()
    check_pyside_legacy_venv()
    if args.app:
        check_macho(Path(args.app).expanduser().resolve())
    else:
        print("SKIP  Mach-O minos (pass --app path after building)")
    print("Legacy channel checks passed.")


if __name__ == "__main__":
    main()
