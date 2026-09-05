"""Desktop app self-update: manifest fetch, download, sha256, progress UI helpers."""

from __future__ import annotations

import hashlib
import json
import os
import re
import urllib.error
import urllib.parse
import urllib.request
from dataclasses import dataclass
from typing import Any, Callable, Optional, Tuple
from urllib.parse import urlparse

import sys

from PySide6 import QtCore, QtGui, QtWidgets

from http_ssl import urlopen_verified

ProgressCb = Optional[Callable[[int, int], None]]  # done, total(-1 unknown)

MACOS_APP_IN_APPLICATIONS = "/Applications/UAVRC EMMC UFS Tool.app"


def _is_macos() -> bool:
    return sys.platform == "darwin"


def macos_installed_app_exists() -> bool:
    return os.path.isdir(MACOS_APP_IN_APPLICATIONS)


def macos_install_primary_label(lang_zh: bool) -> str:
    return "打开磁盘映像" if lang_zh else "Open disk image"


def macos_reveal_in_finder_label(lang_zh: bool) -> str:
    return "在访达中显示" if lang_zh else "Show in Finder"


def semver_tuple(ver: str) -> Tuple[int, int, int]:
    s = str(ver or "").strip()
    if not s:
        return (0, 0, 0)
    s = s.lstrip("vV")
    s = re.split(r"[-+]", s, maxsplit=1)[0]
    parts: list[int] = []
    for p in s.split("."):
        if p.isdigit():
            parts.append(int(p))
        else:
            m = re.match(r"^(\d+)", p)
            if m:
                parts.append(int(m.group(1)))
            else:
                break
    while len(parts) < 3:
        parts.append(0)
    return parts[0], parts[1], parts[2]


def manifest_url_for_channel(channel: str, *, platform: str = "") -> str:
    ch = (channel or "stable").strip().lower()
    plat = (platform or "").strip().lower()
    if plat == "macos":
        if ch == "stable-legacy":
            u = os.environ.get("UAVRC_UPDATE_MANIFEST_STABLE_LEGACY_MACOS_URL", "").strip()
            if u:
                return u
            return "https://uavrc.uosun.cn/releases/stable-legacy-macos.json"
        if ch == "beta":
            u = os.environ.get("UAVRC_UPDATE_MANIFEST_BETA_MACOS_URL", "").strip()
            if u:
                return u
            return "https://uavrc.uosun.cn/releases/beta-macos.json"
        u = os.environ.get("UAVRC_UPDATE_MANIFEST_STABLE_MACOS_URL", "").strip()
        if u:
            return u
        return "https://uavrc.uosun.cn/releases/stable-macos.json"
    if ch == "beta":
        u = os.environ.get("UAVRC_UPDATE_MANIFEST_BETA_URL", "").strip()
        if u:
            return u
        return "https://uavrc.uosun.cn/releases/beta.json"
    u = (
        os.environ.get("UAVRC_UPDATE_MANIFEST_STABLE_URL", "").strip()
        or os.environ.get("UAVRC_UPDATE_MANIFEST_URL", "").strip()
    )
    if u:
        return u
    return "https://uavrc.uosun.cn/releases/stable.json"


def _truthy(v: Any) -> bool:
    if isinstance(v, bool):
        return v
    s = str(v or "").strip().lower()
    return s in ("1", "true", "yes", "on")


@dataclass
class UpdateManifest:
    version: str
    download_url: str
    sha256: str = ""
    size: int = 0
    notes_zh: str = ""
    notes_en: str = ""
    force_update: bool = False
    enabled: bool = True
    channel: str = "stable"
    source: str = ""  # "api" | "static"
    raw: Optional[dict] = None

    def notes_for_lang(self, lang_zh: bool) -> str:
        if lang_zh:
            return (self.notes_zh or self.notes_en or "").strip()
        return (self.notes_en or self.notes_zh or "").strip()


def parse_manifest(data: Any, *, channel: str = "stable", source: str = "") -> UpdateManifest:
    if not isinstance(data, dict):
        raise ValueError("manifest must be a JSON object")
    ver = str(data.get("version") or "").strip()
    if not ver:
        raise ValueError("manifest missing version")
    url = str(data.get("download_url") or "").strip()
    sha = str(data.get("sha256") or "").strip().lower()
    try:
        size = int(data.get("size") or 0)
    except (TypeError, ValueError):
        size = 0
    enabled = True if "enabled" not in data else _truthy(data.get("enabled"))
    return UpdateManifest(
        version=ver,
        download_url=url,
        sha256=sha,
        size=max(0, size),
        notes_zh=str(data.get("notes_zh") or "").strip(),
        notes_en=str(data.get("notes_en") or "").strip(),
        force_update=_truthy(data.get("force_update")),
        enabled=enabled,
        channel=(channel or "stable").strip().lower(),
        source=source,
        raw=dict(data),
    )


def format_bytes(n: int) -> str:
    try:
        v = int(n)
    except (TypeError, ValueError):
        return ""
    if v <= 0:
        return ""
    mb = v / (1024 * 1024)
    if mb >= 10:
        return f"{mb:.0f} MB"
    if mb >= 1:
        return f"{mb:.1f} MB"
    kb = v / 1024
    return f"{kb:.0f} KB"


def _fetch_json(url: str, *, app_version: str, timeout: int) -> Any:
    req = urllib.request.Request(
        url,
        headers={
            "Accept": "application/json",
            "User-Agent": f"UAVRC-EMMC-Tool/{app_version}",
        },
    )
    with urlopen_verified(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    return json.loads(raw) if raw.strip() else {}


def client_platform() -> str:
    import sys

    if sys.platform.startswith("win"):
        return "windows"
    if sys.platform == "darwin":
        return "macos"
    return sys.platform or "unknown"


def client_arch() -> str:
    try:
        from platform_paths import cpu_arch
    except ImportError:
        from app.platform_paths import cpu_arch  # type: ignore
    return cpu_arch()


def _normalize_mac_arch(arch: str) -> str:
    a = (arch or "").strip().lower()
    if a in ("amd64", "x64", "intel"):
        return "x86_64"
    if a in ("aarch64", "arm", "m1", "m2", "apple"):
        return "arm64"
    if a in ("arm64", "x86_64"):
        return a
    return client_arch() if client_platform() == "macos" else "arm64"


def _unwrap_macos_arch(data: Any, arch: str) -> Any:
    """Pick arm64/x86_64 blob from nested static/API JSON; flat object is arm64."""
    if not isinstance(data, dict):
        return data
    a = _normalize_mac_arch(arch)
    nested = data.get(a)
    if isinstance(nested, dict) and nested.get("version"):
        return nested
    if "version" in data:
        return data
    fallback = data.get("arm64") or data.get("x86_64")
    return fallback if isinstance(fallback, dict) else data


def fetch_manifest_from_api(
    api_base: str,
    channel: str,
    *,
    app_version: str,
    timeout: int = 12,
    platform: str = "",
    arch: str = "",
) -> UpdateManifest:
    base = (api_base or "").strip().rstrip("/")
    if not base:
        raise ValueError("api_base empty")
    ch = (channel or "stable").strip().lower()
    plat = (platform or client_platform()).strip().lower() or "windows"
    params: dict[str, str] = {"channel": ch, "platform": plat}
    if plat == "macos":
        params["arch"] = _normalize_mac_arch(arch or client_arch())
    q = urllib.parse.urlencode(params)
    url = f"{base}/desktop/update?{q}"
    data = _fetch_json(url, app_version=app_version, timeout=timeout)
    if isinstance(data, dict) and data.get("ok") is True and isinstance(data.get("data"), dict):
        payload = data["data"]
    elif isinstance(data, dict) and data.get("version"):
        payload = data
    else:
        raise ValueError("api update payload invalid")
    m = parse_manifest(payload, channel=ch, source="api")
    if not m.enabled:
        raise ValueError("update channel disabled")
    return m


def fetch_manifest_from_static(
    channel: str,
    *,
    app_version: str,
    timeout: int = 15,
    platform: str = "",
    arch: str = "",
) -> UpdateManifest:
    ch = (channel or "stable").strip().lower()
    plat = (platform or client_platform()).strip().lower() or "windows"
    url = manifest_url_for_channel(ch, platform=plat)
    data = _fetch_json(url, app_version=app_version, timeout=timeout)
    # Nested platforms in static JSON: { "windows": {...}, "macos": {...} }
    if isinstance(data, dict) and plat in data and isinstance(data.get(plat), dict):
        data = data[plat]
    elif isinstance(data, dict) and "windows" in data and "version" not in data:
        data = data.get(plat) or data.get("windows") or data
    if plat == "macos":
        data = _unwrap_macos_arch(data, arch or client_arch())
    return parse_manifest(data, channel=ch, source="static")


def fetch_manifest(
    channel: str,
    *,
    app_version: str,
    api_base: str = "",
    timeout: int = 15,
    platform: str = "",
    arch: str = "",
) -> UpdateManifest:
    """Prefer backend /desktop/update; fall back to static releases JSON."""
    errors: list[str] = []
    plat = (platform or client_platform()).strip().lower() or "windows"
    mac_arch = _normalize_mac_arch(arch or client_arch()) if plat == "macos" else ""
    if (api_base or "").strip():
        try:
            return fetch_manifest_from_api(
                api_base,
                channel,
                app_version=app_version,
                timeout=min(12, timeout),
                platform=plat,
                arch=mac_arch,
            )
        except Exception as e:
            errors.append(f"api:{e}")
    try:
        return fetch_manifest_from_static(
            channel, app_version=app_version, timeout=timeout, platform=plat, arch=mac_arch
        )
    except Exception as e:
        errors.append(f"static:{e}")
        raise RuntimeError("; ".join(errors) or str(e)) from e


def updates_dir(user_data_dir: str) -> str:
    d = os.path.join(user_data_dir, "updates")
    os.makedirs(d, exist_ok=True)
    return d


def filename_from_url(url: str, version: str) -> str:
    path = urlparse(url).path
    name = os.path.basename(path) if path else ""
    if name and "." in name:
        lower = name.lower()
        if lower.endswith((".exe", ".dmg", ".pkg", ".zip")):
            return name
    safe = re.sub(r"[^\w.\-]+", "_", version) or "update"
    if client_platform() == "macos":
        try:
            from platform_paths import is_macos_legacy_build
        except ImportError:
            from app.platform_paths import is_macos_legacy_build  # type: ignore
        sku = "macos11" if (is_macos_legacy_build() or "macos11" in (url or "").lower()) else "macos"
        return f"UAVRC_EMMC_UFS_Tool_v{safe}_{sku}_{client_arch()}.dmg"
    return f"UAVRC_EMMC_UFS_Tool_Setup_v{safe}.exe"


def installer_dest_path(user_data_dir: str, manifest: "UpdateManifest") -> str:
    name = filename_from_url(manifest.download_url, manifest.version)
    return os.path.join(updates_dir(user_data_dir), name)


def verify_local_installer(
    path: str,
    *,
    expected_sha256: str = "",
    expected_size: int = 0,
) -> bool:
    """True if path exists and matches sha256 (preferred) or size when sha missing."""
    if not path or not os.path.isfile(path):
        return False
    expect_sha = (expected_sha256 or "").strip().lower()
    if expect_sha:
        try:
            return sha256_file(path).lower() == expect_sha
        except OSError:
            return False
    if expected_size and expected_size > 0:
        try:
            return os.path.getsize(path) == int(expected_size)
        except OSError:
            return False
    # No checksum/size from manifest: treat existing non-empty file as usable.
    try:
        return os.path.getsize(path) > 0
    except OSError:
        return False


def cached_installer_path(user_data_dir: str, manifest: "UpdateManifest") -> Optional[str]:
    """Return local Setup path if already downloaded and verified for this manifest."""
    if not (manifest.download_url or "").strip():
        return None
    dest = installer_dest_path(user_data_dir, manifest)
    if verify_local_installer(dest, expected_sha256=manifest.sha256, expected_size=manifest.size):
        return dest
    return None


def sha256_file(path: str, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def download_installer(
    url: str,
    dest: str,
    *,
    expected_sha256: str = "",
    expected_size: int = 0,
    timeout: int = 120,
    progress: ProgressCb = None,
    cancel_flag: Optional[Callable[[], bool]] = None,
    user_agent: str = "UAVRC-EMMC-Tool",
) -> str:
    """Stream download to dest; return sha256 hex. Raises on cancel/error/mismatch.

    If dest already exists and matches expected sha/size, skip network download.
    """
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    if verify_local_installer(dest, expected_sha256=expected_sha256, expected_size=expected_size):
        digest = ""
        expect = (expected_sha256 or "").strip().lower()
        if expect:
            digest = expect
        else:
            try:
                digest = sha256_file(dest)
            except OSError:
                digest = ""
        if progress:
            sz = expected_size if expected_size > 0 else 100
            try:
                sz = os.path.getsize(dest) or sz
            except OSError:
                pass
            progress(sz, sz)
        return digest

    tmp = dest + ".partial"
    h = hashlib.sha256()
    done = 0
    req = urllib.request.Request(url, headers={"User-Agent": user_agent})
    with urlopen_verified(req, timeout=timeout) as resp:
        total = expected_size if expected_size > 0 else -1
        try:
            cl = resp.headers.get("Content-Length")
            if cl:
                total = int(cl)
        except Exception:
            pass
        with open(tmp, "wb") as f:
            while True:
                if cancel_flag and cancel_flag():
                    try:
                        f.close()
                    except Exception:
                        pass
                    try:
                        os.remove(tmp)
                    except OSError:
                        pass
                    raise RuntimeError("download cancelled")
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    digest = h.hexdigest()
    expect = (expected_sha256 or "").strip().lower()
    if expect and digest != expect:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise ValueError(f"sha256 mismatch: got {digest}, expected {expect}")
    os.replace(tmp, dest)
    if progress:
        progress(done if done else (expected_size or 0), done if done else (expected_size or 0) or 100)
    return digest


class ManifestCheckWorker(QtCore.QObject):
    finished = QtCore.Signal(object, object)  # UpdateManifest|None, error|None

    def __init__(self, channel: str, app_version: str, api_base: str = ""):
        super().__init__()
        self._channel = channel
        self._app_version = app_version
        self._api_base = api_base

    @QtCore.Slot()
    def run(self) -> None:
        try:
            m = fetch_manifest(
                self._channel,
                app_version=self._app_version,
                api_base=self._api_base,
            )
            self.finished.emit(m, None)
        except Exception as e:
            self.finished.emit(None, e)


class DownloadWorker(QtCore.QObject):
    progress = QtCore.Signal(int, int)  # done, total
    finished = QtCore.Signal(str, str)  # path, sha256
    failed = QtCore.Signal(str)

    def __init__(
        self,
        url: str,
        dest: str,
        *,
        expected_sha256: str = "",
        expected_size: int = 0,
        user_agent: str = "UAVRC-EMMC-Tool",
    ):
        super().__init__()
        self._url = url
        self._dest = dest
        self._sha = expected_sha256
        self._size = expected_size
        self._ua = user_agent
        self._cancel = False

    def request_cancel(self) -> None:
        self._cancel = True

    @QtCore.Slot()
    def run(self) -> None:
        try:
            digest = download_installer(
                self._url,
                self._dest,
                expected_sha256=self._sha,
                expected_size=self._size,
                progress=lambda d, t: self.progress.emit(int(d), int(t)),
                cancel_flag=lambda: self._cancel,
                user_agent=self._ua,
            )
            self.finished.emit(self._dest, digest)
        except Exception as e:
            self.failed.emit(str(e))


class UpdateFloatBadge(QtWidgets.QFrame):
    """Always-on-top pill showing download percent; click restores parent dialog."""

    clicked = QtCore.Signal()

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(
            parent,
            QtCore.Qt.WindowType.Tool
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.WindowStaysOnTopHint
            | QtCore.Qt.WindowType.NoDropShadowWindowHint,
        )
        self.setObjectName("updateFloatBadge")
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        self.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        lay = QtWidgets.QHBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        self._panel = QtWidgets.QFrame()
        self._panel.setObjectName("updateFloatBadgePanel")
        pl = QtWidgets.QHBoxLayout(self._panel)
        pl.setContentsMargins(14, 8, 14, 8)
        pl.setSpacing(8)
        self._lb = QtWidgets.QLabel("0%")
        self._lb.setObjectName("updateFloatBadgeText")
        self._lb.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        pl.addWidget(self._lb)
        lay.addWidget(self._panel)
        self.setFixedHeight(40)
        self.setMinimumWidth(72)

    def set_percent(self, pct: int) -> None:
        self._lb.setText(f"{max(0, min(100, int(pct)))}%")

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.clicked.emit()
        super().mousePressEvent(event)

    def place_bottom_right(self, margin: int = 24) -> None:
        screen = QtGui.QGuiApplication.primaryScreen()
        if screen is None:
            return
        geo = screen.availableGeometry()
        self.adjustSize()
        x = geo.right() - self.width() - margin
        y = geo.bottom() - self.height() - margin
        self.move(max(geo.left(), x), max(geo.top(), y))


class UpdateAvailableDialog(QtWidgets.QDialog):
    """Show release notes; download or install-from-cache / later / snooze."""

    download_requested = QtCore.Signal()
    install_requested = QtCore.Signal()
    later_requested = QtCore.Signal()
    snooze_requested = QtCore.Signal()

    def __init__(
        self,
        *,
        local_version: str,
        manifest: UpdateManifest,
        parent: Optional[QtWidgets.QWidget] = None,
        lang_zh: bool = True,
        allow_snooze: bool = True,
        installer_ready_path: str = "",
    ):
        super().__init__(parent)
        self.setObjectName("updateAvailableDialog")
        self.setWindowTitle("检查更新" if lang_zh else "Check for Updates")
        self.setMinimumWidth(480)
        self.setMinimumHeight(360)
        self._lang_zh = lang_zh
        self.manifest = manifest
        self._ready_path = (installer_ready_path or "").strip()
        ready = bool(self._ready_path and os.path.isfile(self._ready_path))

        if ready:
            head = (
                f"新版本 {manifest.version} 安装包已准备好"
                if lang_zh
                else f"Installer for {manifest.version} is ready"
            )
        else:
            head = (
                f"发现新版本 {manifest.version}"
                if lang_zh
                else f"New version {manifest.version}"
            )
        self.lb_title = QtWidgets.QLabel(head)
        self.lb_title.setObjectName("cardTitle")
        self.lb_title.setWordWrap(True)

        meta_parts = [
            f"当前版本：{local_version}" if lang_zh else f"Current: {local_version}",
            f"通道：{manifest.channel}" if lang_zh else f"Channel: {manifest.channel}",
        ]
        sz = format_bytes(manifest.size)
        if sz:
            meta_parts.append(f"安装包大小：{sz}" if lang_zh else f"Size: {sz}")
        if ready:
            meta_parts.append("本地已缓存，无需重新下载" if lang_zh else "Cached locally — no re-download")
        self.lb_meta = QtWidgets.QLabel(" · ".join(meta_parts))
        self.lb_meta.setObjectName("cardSubtitle")
        self.lb_meta.setWordWrap(True)

        self.lb_force = QtWidgets.QLabel(
            "本版本为强制更新提醒：可暂时关闭继续使用，但下次启动仍会提示。"
            if lang_zh
            else "This is a required update reminder. You can dismiss it for now, but it will appear again on next launch."
        )
        self.lb_force.setObjectName("updateForceHint")
        self.lb_force.setWordWrap(True)
        self.lb_force.setVisible(bool(manifest.force_update))

        notes = manifest.notes_for_lang(lang_zh)
        if not notes:
            notes = (
                "（暂无详细更新说明，仍可下载安装包升级。）"
                if lang_zh
                else "(No release notes provided. You can still download the installer.)"
            )
        self.notes_view = QtWidgets.QPlainTextEdit()
        self.notes_view.setObjectName("updateNotesView")
        self.notes_view.setReadOnly(True)
        self.notes_view.setPlainText(notes)
        self.notes_view.setMinimumHeight(160)

        self.btn_download = QtWidgets.QPushButton("下载更新" if lang_zh else "Download update")
        self.btn_download.setObjectName("primaryBtn")
        if _is_macos():
            install_label = macos_install_primary_label(lang_zh)
            later_label = "稍后再说" if lang_zh else "Not now"
        else:
            install_label = "自动关闭客户端并安装" if lang_zh else "Close app and install"
            later_label = ("取消安装" if ready else "暂不更新") if lang_zh else ("Cancel install" if ready else "Not now")
        self.btn_install = QtWidgets.QPushButton(install_label)
        self.btn_install.setObjectName("primaryBtn")
        self.btn_later = QtWidgets.QPushButton(later_label)
        self.btn_later.setObjectName("ghostBtn")
        self.btn_snooze = QtWidgets.QPushButton("下次不再提醒" if lang_zh else "Don't remind again")
        self.btn_snooze.setObjectName("ghostBtn")
        self.btn_snooze.setVisible(bool(allow_snooze) and not manifest.force_update)
        if not (manifest.download_url or "").strip():
            self.btn_download.setEnabled(False)

        self.btn_download.setVisible(not ready)
        self.btn_install.setVisible(ready)

        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.btn_snooze)
        row.addStretch(1)
        row.addWidget(self.btn_later)
        row.addWidget(self.btn_download)
        row.addWidget(self.btn_install)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)
        lay.addWidget(self.lb_title)
        lay.addWidget(self.lb_meta)
        lay.addWidget(self.lb_force)
        lb_notes_h = QtWidgets.QLabel("更新说明" if lang_zh else "What's new")
        lb_notes_h.setObjectName("cardSubtitle")
        lay.addWidget(lb_notes_h)
        lay.addWidget(self.notes_view, 1)
        lay.addLayout(row)

        self.btn_download.clicked.connect(self._on_download)
        self.btn_install.clicked.connect(self._on_install)
        self.btn_later.clicked.connect(self._on_later)
        self.btn_snooze.clicked.connect(self._on_snooze)

    def _on_download(self) -> None:
        self.download_requested.emit()
        self.accept()

    def _on_install(self) -> None:
        self.install_requested.emit()
        self.accept()

    def _on_later(self) -> None:
        self.later_requested.emit()
        self.reject()

    def _on_snooze(self) -> None:
        self.snooze_requested.emit()
        self.reject()


class InstallConfirmDialog(QtWidgets.QDialog):
    """Two clear text actions: close app and install, or cancel."""

    install_requested = QtCore.Signal()
    cancel_requested = QtCore.Signal()

    def __init__(
        self,
        *,
        path: str,
        version: str = "",
        parent: Optional[QtWidgets.QWidget] = None,
        lang_zh: bool = True,
        from_cache: bool = False,
    ):
        super().__init__(parent)
        self.setObjectName("updateInstallConfirmDialog")
        self.setWindowTitle("安装更新" if lang_zh else "Install Update")
        self.setMinimumWidth(420)
        self.setMinimumHeight(180)
        ver = (version or "").strip()
        mac = _is_macos()
        if from_cache:
            if lang_zh:
                title_text = "安装包已准备好"
                if mac:
                    body = (
                        f"新版本{(' ' + ver) if ver else ''}无需重新下载。\n"
                        f"{path}\n\n"
                        "将打开磁盘映像。请把应用拖入「应用程序」完成更新；完成前请保持本窗口打开。"
                    )
                else:
                    body = (
                        f"新版本{(' ' + ver) if ver else ''}无需重新下载。\n"
                        f"{path}\n\n"
                        "安装前需要关闭本客户端。"
                    )
            else:
                title_text = "Installer ready"
                if mac:
                    body = (
                        f"Version{(' ' + ver) if ver else ''} is ready (no re-download).\n"
                        f"{path}\n\n"
                        "The disk image will open. Drag the app into Applications to finish; keep this window open until then."
                    )
                else:
                    body = (
                        f"Version{(' ' + ver) if ver else ''} is ready (no re-download).\n"
                        f"{path}\n\n"
                        "This app must close before setup continues."
                    )
        else:
            if lang_zh:
                title_text = "安装包已下载完成"
                if mac:
                    body = (
                        f"{path}\n\n"
                        "将打开磁盘映像。请把应用拖入「应用程序」完成更新；完成前请保持本窗口打开。"
                    )
                else:
                    body = f"{path}\n\n安装前需要关闭本客户端。"
            else:
                title_text = "Download complete"
                if mac:
                    body = (
                        f"{path}\n\n"
                        "The disk image will open. Drag the app into Applications to finish; keep this window open until then."
                    )
                else:
                    body = f"{path}\n\nThis app must close before setup continues."

        title = QtWidgets.QLabel(title_text)
        title.setObjectName("cardTitle")
        lb = QtWidgets.QLabel(body)
        lb.setWordWrap(True)
        lb.setObjectName("cardSubtitle")
        lb.setTextInteractionFlags(QtCore.Qt.TextInteractionFlag.TextSelectableByMouse)

        btn_install = QtWidgets.QPushButton(
            macos_install_primary_label(lang_zh) if mac else ("自动关闭客户端并安装" if lang_zh else "Close app and install")
        )
        btn_install.setObjectName("primaryBtn")
        btn_install.setMinimumHeight(36)
        btn_cancel = QtWidgets.QPushButton("取消安装" if lang_zh else "Cancel install")
        btn_cancel.setObjectName("ghostBtn")
        btn_cancel.setMinimumHeight(36)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(12)
        row.addStretch(1)
        row.addWidget(btn_cancel)
        row.addWidget(btn_install)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(24, 24, 24, 20)
        lay.setSpacing(12)
        lay.addWidget(title)
        lay.addWidget(lb)
        lay.addStretch(1)
        lay.addLayout(row)

        btn_install.clicked.connect(self._on_install)
        btn_cancel.clicked.connect(self._on_cancel)

    def _on_install(self) -> None:
        self.install_requested.emit()
        self.accept()

    def _on_cancel(self) -> None:
        self.cancel_requested.emit()
        self.reject()


class UpdateProgressDialog(QtWidgets.QDialog):
    """Download progress with minimize-to-float and install actions."""

    cancel_requested = QtCore.Signal()
    install_requested = QtCore.Signal()
    open_folder_requested = QtCore.Signal()

    def __init__(
        self,
        *,
        title: str,
        subtitle: str,
        notes: str,
        parent: Optional[QtWidgets.QWidget] = None,
        lang_zh: bool = True,
    ):
        super().__init__(parent)
        self.setObjectName("updateProgressDialog")
        self.setWindowTitle(title)
        self.setMinimumWidth(420)
        self.setMinimumHeight(220)
        self._lang_zh = lang_zh
        self._path = ""
        self._float: Optional[UpdateFloatBadge] = None
        self._download_done = False

        self.lb_sub = QtWidgets.QLabel(subtitle)
        self.lb_sub.setObjectName("cardSubtitle")
        self.lb_sub.setWordWrap(True)
        self.lb_notes = QtWidgets.QLabel(notes or "")
        self.lb_notes.setObjectName("cardSubtitle")
        self.lb_notes.setWordWrap(True)
        self.lb_notes.setVisible(bool(notes))
        self.progress = QtWidgets.QProgressBar()
        self.progress.setObjectName("updateProgressBar")
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.lb_status = QtWidgets.QLabel(
            "正在准备下载…" if lang_zh else "Preparing download…"
        )
        self.lb_status.setObjectName("cardSubtitle")
        self.lb_status.setWordWrap(True)

        self.btn_minimize = QtWidgets.QPushButton("缩小" if lang_zh else "Minimize")
        self.btn_minimize.setObjectName("ghostBtn")
        self.btn_cancel = QtWidgets.QPushButton("取消" if lang_zh else "Cancel")
        self.btn_cancel.setObjectName("ghostBtn")
        self.btn_install = QtWidgets.QPushButton(
            macos_install_primary_label(lang_zh) if _is_macos() else ("自动关闭客户端并安装" if lang_zh else "Close app and install")
        )
        self.btn_install.setObjectName("primaryBtn")
        self.btn_install.setEnabled(False)
        self.btn_folder = QtWidgets.QPushButton(
            macos_reveal_in_finder_label(lang_zh) if _is_macos() else ("打开目录" if lang_zh else "Open folder")
        )
        self.btn_folder.setObjectName("ghostBtn")
        self.btn_folder.setEnabled(False)
        self.btn_close = QtWidgets.QPushButton("关闭" if lang_zh else "Close")
        self.btn_close.setObjectName("ghostBtn")
        self.btn_close.hide()

        row = QtWidgets.QHBoxLayout()
        row.addWidget(self.btn_minimize)
        row.addStretch(1)
        row.addWidget(self.btn_folder)
        row.addWidget(self.btn_install)
        row.addWidget(self.btn_cancel)
        row.addWidget(self.btn_close)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(10)
        lay.addWidget(self.lb_sub)
        if notes:
            lay.addWidget(self.lb_notes)
        lay.addWidget(self.progress)
        lay.addWidget(self.lb_status)
        lay.addStretch(1)
        lay.addLayout(row)

        self.btn_minimize.clicked.connect(self._minimize_to_float)
        self.btn_cancel.clicked.connect(self._on_cancel_clicked)
        self.btn_install.clicked.connect(self.install_requested.emit)
        self.btn_folder.clicked.connect(self.open_folder_requested.emit)
        self.btn_close.clicked.connect(self.accept)

    def _on_cancel_clicked(self) -> None:
        if self._download_done:
            self.accept()
            return
        self.cancel_requested.emit()

    def set_progress(self, done: int, total: int) -> None:
        if total and total > 0:
            pct = max(0, min(100, int(done * 100 / total)))
            self.progress.setRange(0, 100)
            self.progress.setValue(pct)
            mb_d = done / (1024 * 1024)
            mb_t = total / (1024 * 1024)
            self.lb_status.setText(
                f"下载中… {pct}%（{mb_d:.1f} / {mb_t:.1f} MB）"
                if self._lang_zh
                else f"Downloading… {pct}% ({mb_d:.1f} / {mb_t:.1f} MB)"
            )
            if self._float is not None and self._float.isVisible():
                self._float.set_percent(pct)
        else:
            self.progress.setRange(0, 0)
            self.lb_status.setText("下载中…" if self._lang_zh else "Downloading…")

    def mark_finished(self, path: str) -> None:
        self._path = path
        self._download_done = True
        self.progress.setRange(0, 100)
        self.progress.setValue(100)
        if _is_macos():
            status = (
                "磁盘映像已就绪。打开后请拖入「应用程序」；完成前请保持本窗口打开。"
                if self._lang_zh
                else "Disk image ready. Open it and drag the app into Applications; keep this window open until then."
            )
        else:
            status = (
                "安装包已就绪，可自动关闭客户端并安装。"
                if self._lang_zh
                else "Installer ready. You can close the app and install."
            )
        self.lb_status.setText(status)
        self.btn_cancel.hide()
        self.btn_minimize.hide()
        self.btn_install.setEnabled(True)
        self.btn_folder.setEnabled(True)
        self.btn_close.show()
        self._close_float()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def mark_failed(self, err: str) -> None:
        self._download_done = True
        self.progress.setRange(0, 100)
        self.lb_status.setText(
            f"下载失败：{err}" if self._lang_zh else f"Download failed: {err}"
        )
        self.btn_minimize.hide()
        self.btn_cancel.setText("关闭" if self._lang_zh else "Close")
        self._close_float()
        self.showNormal()

    def _minimize_to_float(self) -> None:
        if self._float is None:
            self._float = UpdateFloatBadge()
            self._float.clicked.connect(self._restore_from_float)
        pct = self.progress.value() if self.progress.maximum() > 0 else 0
        self._float.set_percent(pct)
        self._float.place_bottom_right()
        self._float.show()
        self.hide()

    def _restore_from_float(self) -> None:
        self._close_float()
        self.showNormal()
        self.raise_()
        self.activateWindow()

    def _close_float(self) -> None:
        if self._float is not None:
            self._float.hide()
            self._float.deleteLater()
            self._float = None

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:
        if not self._download_done:
            self.cancel_requested.emit()
        self._close_float()
        super().closeEvent(event)
