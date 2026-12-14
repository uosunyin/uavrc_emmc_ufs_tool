"""Cross-platform user data / cache paths for the desktop client."""

from __future__ import annotations

import os
import sys
from typing import Tuple

APP_DATA_FOLDER = "UAVRC_EMMC_UFS_Tool"
WORKSPACE_SUBDIRS = ("partition_io", "memory_io", "backups", "mipi_io", "downloads")


def is_windows() -> bool:
    return sys.platform.startswith("win")


def is_macos() -> bool:
    return sys.platform == "darwin"


def is_linux() -> bool:
    return sys.platform.startswith("linux")


def platform_id() -> str:
    """Stable platform label for API / device registry."""
    if is_windows():
        return "windows"
    if is_macos():
        return "macos"
    if is_linux():
        return "linux"
    return sys.platform or "unknown"


def cpu_arch() -> str:
    """Normalized CPU arch for update/download SKUs: arm64 | x86_64."""
    import platform

    m = (platform.machine() or "").strip().lower()
    if m in ("arm64", "aarch64"):
        return "arm64"
    if m in ("x86_64", "amd64", "x64"):
        return "x86_64"
    return m or "unknown"


UPDATE_CHANNEL_STABLE = "stable"
UPDATE_CHANNEL_BETA = "beta"
UPDATE_CHANNEL_LEGACY = "stable-legacy"
UPDATE_CHANNELS_MAINLINE = (UPDATE_CHANNEL_STABLE, UPDATE_CHANNEL_BETA)
UPDATE_CHANNELS_ALL = (UPDATE_CHANNEL_STABLE, UPDATE_CHANNEL_BETA, UPDATE_CHANNEL_LEGACY)


def macos_major_version() -> int:
    """Host macOS major version (11, 12, 13, …). 0 when not macOS or unknown."""
    if not is_macos():
        return 0
    override = (os.environ.get("UAVRC_MACOS_MAJOR") or "").strip()
    if override.isdigit():
        return int(override)
    import platform

    ver = (platform.mac_ver()[0] or "").strip()
    if not ver:
        return 0
    try:
        return int(ver.split(".", 1)[0])
    except (TypeError, ValueError):
        return 0


def is_macos_legacy_os() -> bool:
    """True on macOS 11–12 (the Legacy compatibility range)."""
    major = macos_major_version()
    return is_macos() and 0 < major < 13


def mac_sku() -> str:
    """Build SKU: macos11 (Legacy) or macos (13+ mainline)."""
    env = (os.environ.get("UAVRC_MAC_SKU") or "").strip().lower()
    if env in ("macos11", "legacy"):
        return "macos11"
    if getattr(sys, "frozen", False):
        candidates = []
        meipass = str(getattr(sys, "_MEIPASS", "") or "")
        if meipass:
            candidates.append(os.path.join(meipass, "packaging", "macos11.marker"))
        exe_dir = os.path.dirname(os.path.abspath(sys.executable))
        candidates.extend(
            (
                os.path.join(exe_dir, "packaging", "macos11.marker"),
                os.path.join(os.path.dirname(exe_dir), "Resources", "packaging", "macos11.marker"),
            )
        )
        for path in candidates:
            if path and os.path.isfile(path):
                return "macos11"
    return "macos"


def is_macos_legacy_build() -> bool:
    """True when this binary is the Intel macOS 11–12 Legacy SKU."""
    return is_macos() and mac_sku() == "macos11"


def update_channel_locked() -> bool:
    """macOS 11–12 cannot switch off the Legacy update channel."""
    return is_macos_legacy_os()


def allowed_update_channels() -> Tuple[str, ...]:
    if is_macos_legacy_os():
        return (UPDATE_CHANNEL_LEGACY,)
    if is_macos_legacy_build():
        return (UPDATE_CHANNEL_LEGACY, UPDATE_CHANNEL_STABLE, UPDATE_CHANNEL_BETA)
    return UPDATE_CHANNELS_MAINLINE


def effective_update_channel(user_channel: str = "stable") -> str:
    """Resolve the channel the updater must request.

    - macOS 11–12: always stable-legacy (mainline packages are not offered).
    - Legacy build on macOS 13+: user may migrate to stable/beta.
    - Mainline: stable|beta only.
    """
    user = (user_channel or UPDATE_CHANNEL_STABLE).strip().lower()
    if is_macos_legacy_os():
        return UPDATE_CHANNEL_LEGACY
    if is_macos_legacy_build():
        if user in UPDATE_CHANNELS_MAINLINE:
            return user
        return UPDATE_CHANNEL_LEGACY
    if user in UPDATE_CHANNELS_MAINLINE:
        return user
    return UPDATE_CHANNEL_STABLE


def frozen_user_data_dir() -> str:
    """Writable app data root when packaged (PyInstaller / .app)."""
    if is_macos():
        base = os.path.expanduser("~/Library/Application Support")
        return os.path.join(base, APP_DATA_FOLDER)
    if is_windows():
        local = os.environ.get("LOCALAPPDATA") or os.path.expanduser("~")
        return os.path.join(local, APP_DATA_FOLDER)
    xdg = os.environ.get("XDG_DATA_HOME") or os.path.expanduser("~/.local/share")
    return os.path.join(xdg, APP_DATA_FOLDER)


def frozen_cache_dir(user_data_dir: str | None = None) -> str:
    """Cache directory; on macOS prefer Library/Caches."""
    if is_macos():
        return os.path.join(os.path.expanduser("~/Library/Caches"), APP_DATA_FOLDER)
    root = user_data_dir or frozen_user_data_dir()
    return os.path.join(root, ".cache")


def resolve_runtime_dirs(root_dir: str, *, frozen: bool) -> Tuple[str, str, str]:
    """
    Return (user_data_dir, workspace_dir, cache_dir).

    - Dev (not frozen): user_data = repo root; cache under root/.cache
    - Frozen: OS-specific Application Support / LocalAppData; Mac cache under Library/Caches
    """
    if frozen:
        user_data = frozen_user_data_dir()
        cache = frozen_cache_dir(user_data)
    else:
        user_data = root_dir
        cache = os.path.join(user_data, ".cache")
    workspace = os.path.join(user_data, "workspace")
    return user_data, workspace, cache


def ensure_runtime_dirs(user_data_dir: str, workspace_dir: str, cache_dir: str) -> None:
    ensure_workspace_layout(workspace_dir)
    os.makedirs(cache_dir, exist_ok=True)
    os.makedirs(os.path.join(user_data_dir, "config"), exist_ok=True)
    os.makedirs(os.path.join(user_data_dir, "updates"), exist_ok=True)


def ensure_workspace_layout(workspace_dir: str) -> str:
    """Create a workspace root and its standard operation folders."""
    raw = str(workspace_dir or "").strip()
    if not raw:
        raise ValueError("workspace_dir is empty")
    root = os.path.abspath(os.path.expanduser(raw))
    os.makedirs(root, exist_ok=True)
    for name in WORKSPACE_SUBDIRS:
        os.makedirs(os.path.join(root, name), exist_ok=True)
    return root


def ui_font_stack() -> str:
    if is_macos():
        return '-apple-system, "SF Pro Text", "PingFang SC", "Helvetica Neue", sans-serif'
    if is_windows():
        return '"Segoe UI", "Microsoft YaHei UI", "Microsoft YaHei", sans-serif'
    return '"Inter", "Noto Sans CJK SC", "Noto Sans", sans-serif'


def mono_font_stack() -> str:
    if is_macos():
        return 'Menlo, Monaco, "SF Mono", monospace'
    if is_windows():
        return 'Consolas, "Cascadia Mono", "Courier New", monospace'
    return '"DejaVu Sans Mono", "Noto Sans Mono", monospace'
