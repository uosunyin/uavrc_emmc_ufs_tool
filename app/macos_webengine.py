"""Locate / repair Qt WebEngine files inside a macOS .app bundle.

PyInstaller 6 can collect QtWebEngineCore.framework with Helpers and *.pak
under Versions/Resources/ instead of Versions/A/. Qt then fatals in
QWebEnginePage construction (opening 应用商店 / 文件图谱 → SIGABRT).
"""

from __future__ import annotations

import os
import shutil
import sys
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, List, Optional, Sequence

_PROCESS_REL = Path("QtWebEngineProcess.app") / "Contents" / "MacOS" / "QtWebEngineProcess"
_PAK = "qtwebengine_resources.pak"
_ICU = "icudtl.dat"


@dataclass(frozen=True)
class WebEngineLayout:
    framework: Path
    helpers: Path
    process: Path
    resources: Path


class WebEngineLayoutError(RuntimeError):
    pass


def _framework_candidates(roots: Iterable[Path]) -> List[Path]:
    seen: set[str] = set()
    out: List[Path] = []
    rels = (
        Path("Frameworks") / "PySide6" / "Qt" / "lib" / "QtWebEngineCore.framework",
        Path("Frameworks") / "QtWebEngineCore.framework",
        Path("PySide6") / "Qt" / "lib" / "QtWebEngineCore.framework",
        Path("Qt") / "lib" / "QtWebEngineCore.framework",
        Path("QtWebEngineCore.framework"),
    )
    for root in roots:
        if root is None:
            continue
        try:
            root = root.resolve()
        except OSError:
            continue
        for rel in rels:
            fw = root / rel
            try:
                key = str(fw.resolve()) if fw.exists() else str(fw)
            except OSError:
                key = str(fw)
            if not fw.is_dir() or key in seen:
                continue
            seen.add(key)
            out.append(fw)
    return out


def _process_under(helpers_dir: Path) -> Optional[Path]:
    proc = helpers_dir / _PROCESS_REL
    return proc if proc.is_file() else None


def _helpers_dirs(fw: Path) -> List[Path]:
    return [
        fw / "Versions" / "A" / "Helpers",
        fw / "Helpers",
        fw / "Versions" / "Current" / "Helpers",
        fw / "Versions" / "Resources" / "Helpers",
    ]


def _resource_dirs(fw: Path) -> List[Path]:
    return [
        fw / "Versions" / "A" / "Resources",
        fw / "Resources",
        fw / "Versions" / "Current" / "Resources",
        fw / "Versions" / "Resources" / "Resources",
    ]


def discover_in_framework(fw: Path) -> Optional[WebEngineLayout]:
    process: Optional[Path] = None
    for helpers in _helpers_dirs(fw):
        process = _process_under(helpers)
        if process is not None:
            break
    resources: Optional[Path] = None
    for cand in _resource_dirs(fw):
        if (cand / _PAK).is_file() and (cand / _ICU).is_file():
            resources = cand
            break
    if process is None or resources is None:
        return None
    helpers = process.parents[3]  # .../Helpers/QtWebEngineProcess.app/Contents/MacOS/exe
    return WebEngineLayout(
        framework=fw,
        helpers=helpers,
        process=process,
        resources=resources,
    )


def discover_from_roots(roots: Sequence[Path]) -> Optional[WebEngineLayout]:
    for fw in _framework_candidates(roots):
        found = discover_in_framework(fw)
        if found is not None:
            return found
    return None


def canonical_process(fw: Path) -> Path:
    return fw / "Versions" / "A" / "Helpers" / _PROCESS_REL


def canonical_resources(fw: Path) -> Path:
    return fw / "Versions" / "A" / "Resources"


def layout_is_canonical(fw: Path) -> bool:
    proc = canonical_process(fw)
    res = canonical_resources(fw)
    helpers_root = fw / "Helpers"
    if helpers_root.is_symlink() and not helpers_root.exists():
        return False
    return (
        proc.is_file()
        and (res / _PAK).is_file()
        and (res / _ICU).is_file()
    )


def find_framework_in_app(app: Path) -> Path:
    contents = app / "Contents"
    fws = _framework_candidates(
        (
            contents,
            contents / "Frameworks",
            contents / "MacOS",
            contents / "Resources",
        )
    )
    if not fws:
        raise WebEngineLayoutError(
            f"QtWebEngineCore.framework missing in {app.name} "
            "(PySide6 WebEngine was not collected)."
        )
    return fws[0]


def check_app_layout(app: Path) -> WebEngineLayout:
    fw = find_framework_in_app(app)
    if not layout_is_canonical(fw):
        found = discover_in_framework(fw)
        hint = ""
        if found is not None:
            hint = (
                f" Files exist at non-canonical paths "
                f"(process={found.process}, resources={found.resources}). "
                "Run tools/repair_macos_webengine_bundle.py before codesign."
            )
        raise WebEngineLayoutError(
            "QtWebEngineCore.framework layout is broken: "
            "Versions/A/Helpers/QtWebEngineProcess.app or "
            "Versions/A/Resources/{icudtl.dat,qtwebengine_resources.pak} "
            f"missing.{hint} Opening 应用商店 / 文件图谱 will SIGABRT."
        )
    layout = discover_in_framework(fw)
    if layout is None:
        raise WebEngineLayoutError(f"WebEngine files unreadable in {fw}")
    return layout


def _replace_tree(src: Path, dest: Path) -> None:
    if dest.is_symlink() or dest.exists():
        if dest.is_symlink() or dest.is_file():
            dest.unlink()
        else:
            shutil.rmtree(dest)
    dest.parent.mkdir(parents=True, exist_ok=True)
    shutil.copytree(src, dest, symlinks=True)


def _merge_dir(src: Path, dest: Path) -> None:
    dest.mkdir(parents=True, exist_ok=True)
    for item in src.iterdir():
        dst = dest / item.name
        if dst.exists() or dst.is_symlink():
            continue
        if item.is_dir() and not item.is_symlink():
            shutil.copytree(item, dst, symlinks=True)
        else:
            shutil.copy2(item, dst, follow_symlinks=False)


def repair_app(app: Path) -> List[str]:
    """Copy Helpers / pak files into Versions/A so Qt's default search works."""
    fw = find_framework_in_app(app)
    found = discover_in_framework(fw)
    if found is None:
        raise WebEngineLayoutError(
            f"cannot repair {app.name}: QtWebEngineProcess or pak files not found anywhere"
        )
    log: List[str] = []
    dest_helpers = fw / "Versions" / "A" / "Helpers"
    src_helpers = found.helpers
    if _process_under(dest_helpers) is None:
        _replace_tree(src_helpers, dest_helpers)
        log.append(f"copied Helpers -> {dest_helpers}")
    dest_res = canonical_resources(fw)
    if not ((dest_res / _PAK).is_file() and (dest_res / _ICU).is_file()):
        _merge_dir(found.resources, dest_res)
        log.append(f"merged Resources -> {dest_res}")

    bogus = fw / "Versions" / "Resources"
    # Sibling "version" created by PyInstaller; official Qt has no such dir.
    if bogus.is_dir() and not bogus.is_symlink():
        helpers_ok = _process_under(dest_helpers) is not None
        paks_ok = (dest_res / _PAK).is_file()
        if helpers_ok and paks_ok:
            shutil.rmtree(bogus)
            log.append(f"removed misplaced {bogus}")

    if not layout_is_canonical(fw):
        raise WebEngineLayoutError(
            f"repair left a non-canonical layout in {fw}; "
            f"process={canonical_process(fw).is_file()} "
            f"pak={(dest_res / _PAK).is_file()}"
        )
    if not log:
        log.append("layout already canonical")
    return log


def bundle_search_roots(*, frozen: bool, executable: str, meipass: Optional[str]) -> List[Path]:
    roots: List[Path] = []
    exe = Path(executable).resolve()
    if frozen:
        macos_dir = exe.parent
        contents = macos_dir.parent
        if contents.name == "Contents":
            roots.append(contents)
            roots.append(contents / "Frameworks")
        roots.append(macos_dir)
        if meipass:
            roots.append(Path(meipass))
    return roots


def prepare_env(*, frozen: bool = False, executable: Optional[str] = None, meipass: Optional[str] = None) -> None:
    """Point Qt at the bundled Chromium helper / pak files before QApplication."""
    if sys.platform != "darwin":
        return
    roots = bundle_search_roots(
        frozen=frozen,
        executable=executable or sys.executable,
        meipass=meipass,
    )
    layout = discover_from_roots(roots)
    if layout is None:
        return
    os.environ.setdefault("QTWEBENGINEPROCESS_PATH", str(layout.process))
    os.environ.setdefault("QTWEBENGINE_RESOURCES_PATH", str(layout.resources))
    locales = layout.resources / "qtwebengine_locales"
    if locales.is_dir():
        os.environ.setdefault("QTWEBENGINE_LOCALES_PATH", str(locales))
