import os
import sys

# Privileged disk helper must start before Qt / ensure_runtime_dirs so a root
# process does not create root-owned files under the user home.
if os.environ.get("UAVRC_DISK_HELPER") == "1":
    from disk_backend.macos_helper_main import main as _helper_main

    raise SystemExit(_helper_main())

import json
import io
import base64
import ctypes
import re
import hashlib
import shutil
from itertools import zip_longest
import subprocess
import traceback
import html
import importlib.util
import ssl
import urllib.request
import urllib.error
import urllib.parse
from datetime import datetime, timezone
from dataclasses import dataclass
from typing import Any, Dict, List, Optional, Tuple
import time

from PySide6 import QtCore, QtGui, QtWidgets
try:
    from PySide6.QtSvg import QSvgRenderer
except ImportError:
    QSvgRenderer = None  # type: ignore[misc, assignment]
from dissect.extfs.extfs import ExtFS

from http_ssl import ssl_diag_snapshot, urlopen_verified
import desktop_addons as desktop_addons_client
import desktop_updater
import platform_paths
from disk_backend import (
    DiskInfo,
    disk_device_path as _disk_backend_path,
    disk_display_label as _disk_display_label,
    prepare_for_write as _disk_prepare_for_write,
    preferred_scanned_disk_index as _preferred_scanned_disk_index,
    probe_disk_online as _probe_disk_online_backend,
    scan_disks as _scan_disks_backend,
)
from disk_backend.common import (
    EMMC_ISP_PLUS_NAME as _DISK_EMMC_ISP_PLUS_NAME,
    EMMC_U3_PLUS_NAME as _DISK_EMMC_U3_PLUS_NAME,
)
from ui.icons import (
    device_action_icon,
    device_status_icon,
    disk_picker_chevron_icon,
    emmc_isp_plus_icon,
    emmc_u3_channel_icon,
    mipi_status_icon,
    nav_icon,
    nav_toggle_icon,
    platform_os_icon,
    success_check_icon,
)
from ui.boot import BootPipeline
from ui.splash import SplashWindow
from ui.theme import apply_app_theme
from ui.tooltips import apply_tip, attach_bubble_filter, install_tooltip_style, reapply_bound_tip, tip_text
# Deferred import: web_platform / file_graph.page pull QtWebEngine (heavy cold start).
WEBENGINE_AVAILABLE = False
from file_graph.store import LINK_BACKUP, LINK_EXTRACTED, FileGraphStore


class ApiHttpError(RuntimeError):
    """后端业务错误：保留 error.code / message / detail 供调用方分支处理。"""

    def __init__(self, code: str, message: str, detail: Optional[Dict[str, Any]] = None):
        super().__init__(f"{code}: {message}")
        self.code = str(code or "")
        self.message = str(message or "")
        self.detail: Dict[str, Any] = detail if isinstance(detail, dict) else {}
from cloud_sync import (
    CloudSyncClient,
    CloudSyncError,
    CloudTransferDialog,
    VaultManagerDialog,
    collect_upload_candidates,
    export_file_graph_profile,
    format_bytes as cloud_format_bytes,
    import_file_graph_profile,
    quota_hint as cloud_quota_hint,
    restore_vault_refs,
    upload_candidates,
)

_APP_DIR = os.path.dirname(os.path.abspath(__file__))
_WEBPLATFORM_DATA_DIR = os.path.join(_APP_DIR, "web_platform", "data")

if getattr(sys, "frozen", False):
    # PyInstaller: onefile unpacks under _MEIPASS each launch; onedir uses
    # _internal as _MEIPASS. User-writable data stays beside the executable.
    BUNDLE_DIR = getattr(sys, "_MEIPASS", os.path.dirname(sys.executable))
    ROOT_DIR = os.path.dirname(sys.executable)
    for _cand in (
        os.path.join(BUNDLE_DIR, "app", "web_platform", "data"),
        os.path.join(BUNDLE_DIR, "web_platform", "data"),
    ):
        if os.path.isfile(os.path.join(_cand, "web_apps.json")):
            _WEBPLATFORM_DATA_DIR = _cand
            break
else:
    BUNDLE_DIR = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
    ROOT_DIR = BUNDLE_DIR

TOOLS_DIR = os.path.join(BUNDLE_DIR, "tools")
APP_ICON_PATH = os.path.join(BUNDLE_DIR, "assets", "uavrc_logo.png")
MIPI_ICON_PATH = os.path.join(BUNDLE_DIR, "assets", "mipi_tester.ico")
EMMC_U3_ICON_PATH = os.path.join(BUNDLE_DIR, "assets", "emmc_u3_plus.png")
APP_NAME = "UAVRC EMMC UFS Tool"
APP_VERSION = "1.2.25"
# Must match installer.iss AppMutex (no Global\ prefix). Kept for Setup CloseApplications / AppMutex.
APP_MUTEX_NAME = "UAVRC_EMMC_UFS_Tool"
_APP_MUTEX_HANDLE: Optional[int] = None
APP_ORG = "物熵联盟 / UAVRC"


class _RoundedPill(QtWidgets.QLabel):
    """Paint a true antialiased pill; independent of Qt stylesheet clipping."""

    def __init__(self, parent: Optional[QtWidgets.QWidget] = None):
        super().__init__(parent)
        self.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self.setContentsMargins(13, 5, 13, 5)
        self.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Maximum,
            QtWidgets.QSizePolicy.Policy.Fixed,
        )
        font = self.font()
        font.setPointSize(9)
        font.setWeight(QtGui.QFont.Weight.DemiBold)
        self.setFont(font)

    def sizeHint(self) -> QtCore.QSize:
        fm = QtGui.QFontMetrics(self.font())
        margins = self.contentsMargins()
        return QtCore.QSize(
            fm.horizontalAdvance(self.text()) + margins.left() + margins.right(),
            max(28, fm.height() + margins.top() + margins.bottom()),
        )

    def paintEvent(self, event: QtGui.QPaintEvent) -> None:
        painter = QtGui.QPainter(self)
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        rect = QtCore.QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        radius = rect.height() / 2.0
        painter.setPen(QtGui.QPen(QtGui.QColor("#BFDBFE"), 1.0))
        painter.setBrush(QtGui.QColor("#DBEAFE"))
        painter.drawRoundedRect(rect, radius, radius)
        painter.setPen(QtGui.QColor("#2563EB"))
        painter.setFont(self.font())
        painter.drawText(self.rect(), int(QtCore.Qt.AlignmentFlag.AlignCenter), self.text())
# 正式构建勿设置；内测/CI 可设 UAVRC_BACKEND_API_BASE=https://staging.uavrc.uosun.cn/api
_PRODUCTION_BACKEND_BASE = "https://uavrc.uosun.cn/api"
BACKEND_DEFAULT_BASE = os.environ.get("UAVRC_BACKEND_API_BASE", "").strip() or _PRODUCTION_BACKEND_BASE
# 联网版策略默认值（与 GET /config/client 字段一致；拉取失败时使用）
CLIENT_SESSION_POLL_DEFAULT_SEC = 900
CLIENT_OFFLINE_GRACE_DEFAULT_SEC = 3 * 24 * 3600
# 用户协议/隐私政策：真源 docs/legal/，版本台账见 docs/legal/README.md。
# 服务端 GET /config/client 会下发 legal.version，与本地记录不一致时重新征得同意。
LEGAL_VERSION_FALLBACK = "2026-08-10"
LEGAL_USER_AGREEMENT_URL_FALLBACK = "https://tool.uavrc.uosun.cn/pages/user-agreement.html"
LEGAL_PRIVACY_POLICY_URL_FALLBACK = "https://tool.uavrc.uosun.cn/pages/privacy-policy.html"
USER_DATA_DIR, WORKSPACE_DIR, CACHE_DIR = platform_paths.resolve_runtime_dirs(
    ROOT_DIR, frozen=bool(getattr(sys, "frozen", False))
)
platform_paths.ensure_runtime_dirs(USER_DATA_DIR, WORKSPACE_DIR, CACHE_DIR)


def _copy_workspace_no_overwrite(source_root: str, target_root: str) -> Dict[str, Any]:
    """Copy a workspace tree without overwriting target files."""
    source = os.path.abspath(source_root)
    target = os.path.abspath(target_root)
    copied: List[str] = []
    skipped: List[str] = []
    created_dirs: List[str] = []
    source_dirs: List[str] = []
    for current, dirs, files in os.walk(source, topdown=True, followlinks=False):
        safe_dirs = []
        for name in dirs:
            path = os.path.join(current, name)
            rel = os.path.relpath(path, source)
            if os.path.islink(path):
                skipped.append(rel)
                continue
            safe_dirs.append(name)
            source_dirs.append(rel)
            dst_dir = os.path.join(target, rel)
            if not os.path.isdir(dst_dir):
                os.makedirs(dst_dir, exist_ok=True)
                created_dirs.append(rel)
        dirs[:] = safe_dirs
        for name in files:
            src = os.path.join(current, name)
            rel = os.path.relpath(src, source)
            dst = os.path.join(target, rel)
            if os.path.lexists(dst) or os.path.islink(src):
                skipped.append(rel)
                continue
            os.makedirs(os.path.dirname(dst), exist_ok=True)
            shutil.copy2(src, dst)
            copied.append(rel)
    return {
        "copied": copied,
        "skipped": skipped,
        "created_dirs": created_dirs,
        "source_dirs": source_dirs,
    }


def _delete_copied_workspace_entries(source_root: str, result: Dict[str, Any]) -> int:
    """Delete only source entries confirmed copied by _copy_workspace_no_overwrite."""
    source = os.path.abspath(source_root)
    removed = 0
    for rel in result.get("copied") or []:
        path = os.path.abspath(os.path.join(source, str(rel)))
        try:
            if os.path.commonpath([source, path]) != source:
                continue
        except ValueError:
            continue
        try:
            if os.path.isfile(path) or os.path.islink(path):
                os.remove(path)
                removed += 1
        except OSError:
            continue
    dirs = sorted(
        (str(v) for v in (result.get("source_dirs") or [])),
        key=lambda value: value.count(os.sep),
        reverse=True,
    )
    for rel in dirs:
        path = os.path.abspath(os.path.join(source, rel))
        try:
            if os.path.commonpath([source, path]) != source:
                continue
        except ValueError:
            continue
        try:
            os.rmdir(path)
        except OSError:
            pass
    try:
        os.rmdir(source)
    except OSError:
        pass
    return removed

# 授权功能位：桌面端「镜像提取」页（与 backend/docs/API_CONTRACT.md §7.2 一致）
LICENSE_FEATURE_IMAGE_PARTITION_READ = "image_partition_read"
LICENSE_FEATURE_IMAGE_BATCH_EXPORT = "image_batch_export"
LICENSE_FEATURE_IMAGE_PARTITION_WRITE = "image_partition_write"
LICENSE_FEATURE_IMAGE_BATCH_WRITE = "image_batch_write"


GL3224_ADDON_ID = desktop_addons_client.GL3224_ADDON_ID
GL3224_VENDOR_DIRNAME = "GL3224 update tool v1.0"
EMMC_U3_PLUS_NAME = _DISK_EMMC_U3_PLUS_NAME
EMMC_ISP_PLUS_NAME = _DISK_EMMC_ISP_PLUS_NAME
# Windows-only hardware addons (firmware upgrade / Cypress driver)
_WINDOWS_ONLY_ADDONS = platform_paths.is_windows()


def _gl3224_bridge_root() -> str:
    """含 tools/ 桥接脚本的根：源码为仓库根，frozen 为 PyInstaller 解包目录。"""
    return BUNDLE_DIR if getattr(sys, "frozen", False) else os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))


def _gl3224_find_vendor_source() -> Optional[str]:
    """完整拓展包根（含 FWUpgradeTool.exe）。按需更新 → vendor 物化 → 内置/开发 extend。"""
    candidates = [
        desktop_addons_client.addon_install_dir(USER_DATA_DIR, GL3224_ADDON_ID),
        os.path.join(USER_DATA_DIR, "vendor", GL3224_VENDOR_DIRNAME),
    ]
    if getattr(sys, "frozen", False):
        # onefile 默认打入 BUNDLE_DIR/extend/...
        candidates.append(os.path.join(BUNDLE_DIR, "extend", GL3224_VENDOR_DIRNAME))
        candidates.append(os.path.join(os.path.dirname(sys.executable), "extend", GL3224_VENDOR_DIRNAME))
    else:
        candidates.append(os.path.join(ROOT_DIR, "extend", GL3224_VENDOR_DIRNAME))
        candidates.append(os.path.join(_gl3224_bridge_root(), "extend", GL3224_VENDOR_DIRNAME))
    seen: set[str] = set()
    for c in candidates:
        key = os.path.normcase(os.path.abspath(c))
        if key in seen:
            continue
        seen.add(key)
        if os.path.isfile(os.path.join(c, "FWUpgradeTool.exe")) and os.path.isfile(os.path.join(c, "ustor.dll")):
            return os.path.abspath(c)
    return None


def _gl3224_config_dir(vendor_dir: str) -> str:
    return os.path.join(vendor_dir, "Config")


def _gl3224_list_config_bins(vendor_dir: str) -> List[str]:
    cfg_dir = _gl3224_config_dir(vendor_dir)
    bins: List[str] = []
    if os.path.isdir(cfg_dir):
        for name in os.listdir(cfg_dir):
            if name.lower().endswith(".bin") and os.path.isfile(os.path.join(cfg_dir, name)):
                bins.append(name)
    return sorted(bins, key=lambda s: s.lower())


def _gl3224_copy_file_resilient(src: str, dst: str) -> None:
    """Copy one file; skip if identical; tolerate WinError 32 when dest already exists."""
    try:
        if os.path.isfile(dst):
            s_stat = os.stat(src)
            d_stat = os.stat(dst)
            if s_stat.st_size == d_stat.st_size and int(s_stat.st_mtime) == int(d_stat.st_mtime):
                return
    except OSError:
        pass
    try:
        shutil.copy2(src, dst)
    except OSError as e:
        # WinError 32: file in use — keep existing dest if present.
        winerr = getattr(e, "winerror", None)
        if winerr == 32 and os.path.isfile(dst):
            return
        if isinstance(e, PermissionError) and os.path.isfile(dst):
            return
        raise


def _gl3224_materialize_vendor_dir(source_dir: Optional[str] = None) -> Optional[str]:
    """
    返回可写的厂商工具目录。
    - 开发态 extend/、用户 addons/vendor：直接使用，避免每次打开对话框整包复制触发 WinError 32。
    - frozen onedir（安装目录可写）：直接使用，避免打开对话框时整包复制卡 UI。
    - 仅当源在 frozen 只读 BUNDLE（_MEIPASS）时，才复制到用户 vendor。
    """
    src = source_dir or _gl3224_find_vendor_source()
    if not src or not os.path.isdir(src):
        return None
    src_abs = os.path.abspath(src)
    src_nc = os.path.normcase(src_abs)
    user_nc = os.path.normcase(os.path.abspath(USER_DATA_DIR))
    # Already under user data (on-demand install or previous materialize): use in place.
    if src_nc == user_nc or src_nc.startswith(user_nc + os.sep):
        return src_abs
    # Dev tree extend/: use in place.
    if not getattr(sys, "frozen", False) and src_nc.startswith(
        os.path.normcase(os.path.abspath(os.path.join(_gl3224_bridge_root(), "extend")))
    ):
        return src_abs
    # Packaged onedir / writable install tree: use in place (no UI-thread copy).
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", None)
        if meipass:
            mei_nc = os.path.normcase(os.path.abspath(str(meipass)))
            under_meipass = src_nc == mei_nc or src_nc.startswith(mei_nc + os.sep)
        else:
            under_meipass = False
        if not under_meipass:
            return src_abs

    dst = os.path.join(USER_DATA_DIR, "vendor", GL3224_VENDOR_DIRNAME)
    os.makedirs(dst, exist_ok=True)
    try:
        for name in os.listdir(src):
            s = os.path.join(src, name)
            d = os.path.join(dst, name)
            if name.lower() == "config" and os.path.isdir(s):
                os.makedirs(d, exist_ok=True)
                for fn in os.listdir(s):
                    ss = os.path.join(s, fn)
                    dd = os.path.join(d, fn)
                    if not os.path.isfile(ss):
                        continue
                    _gl3224_copy_file_resilient(ss, dd)
            elif os.path.isfile(s):
                _gl3224_copy_file_resilient(s, d)
            elif os.path.isdir(s):
                for root, _dirs, files in os.walk(s):
                    rel = os.path.relpath(root, s)
                    out_root = d if rel == "." else os.path.join(d, rel)
                    os.makedirs(out_root, exist_ok=True)
                    for fn in files:
                        _gl3224_copy_file_resilient(os.path.join(root, fn), os.path.join(out_root, fn))
    except OSError:
        # If dest already usable, prefer it over failing the dialog open.
        if os.path.isfile(os.path.join(dst, "FWUpgradeTool.exe")) and os.path.isfile(
            os.path.join(dst, "ustor.dll")
        ):
            return dst
        raise
    return dst


def _gl3224_subprocess_env(vendor_dir: Optional[str] = None) -> Dict[str, str]:
    """子进程环境：vendor 根 + frozen 时 x86 embed Python 缓存目录。"""
    env = dict(os.environ)
    vd = vendor_dir or _gl3224_find_vendor_source()
    if vd and os.path.isdir(vd):
        env["UAVRC_GL3224_VENDOR_ROOT"] = os.path.abspath(vd)
    if getattr(sys, "frozen", False):
        rd = os.path.join(USER_DATA_DIR, ".cache", "gl3224_x86_runtime")
        os.makedirs(rd, exist_ok=True)
        env["UAVRC_GL3224_RUNTIME_ROOT"] = rd
    return env


LANG_ZH = "zh"
LANG_EN = "en"


def _gl3224_vendor_required_paths(vendor_dir: str) -> List[str]:
    return [
        os.path.join(vendor_dir, "FWUpgradeTool.exe"),
        os.path.join(vendor_dir, "ustor.dll"),
        os.path.join(vendor_dir, "Config", "UpgradeTool.dno"),
        os.path.join(vendor_dir, "Config", "config.ini"),
        os.path.join(vendor_dir, "Config", "1209.bin"),
        os.path.join(vendor_dir, "Config", "1536.bin"),
        os.path.join(vendor_dir, "Config", "1539.bin"),
    ]


def _gl3224_bridge_required_paths(bridge_root: str) -> List[str]:
    return [
        os.path.join(bridge_root, "tools", "run_gl3224_bridge_x86.ps1"),
        os.path.join(bridge_root, "tools", "gl3224_bridge_x86.py"),
    ]


def _gl3224_required_paths(bridge_root: str, vendor_dir: Optional[str] = None) -> List[str]:
    out = list(_gl3224_bridge_required_paths(bridge_root))
    vd = vendor_dir or _gl3224_find_vendor_source()
    if vd:
        out.extend(_gl3224_vendor_required_paths(vd))
    return out


MIPI_ADDON_DIRNAME = "MiPiTester Plus"
MIPI_ADDON_ID = desktop_addons_client.MIPI_ADDON_ID
MIPI_EXE_NAME = "MiPiTester Plus.exe"
MIPI_USB_VID = "04B4"
MIPI_USB_PIDS = ("9136", "00F3")  # 正常 / BootLoader
MIPI_DRIVER_SERVICE = "CYUSB3"
MIPI_ADDON_BUNDLE_TAG = "20250707"


def _mipi_addon_candidate_roots(extra: Optional[str] = None) -> List[str]:
    """探测完整拓展根目录：用户按需安装目录 → 兼容 vendor/extend → 开发目录。"""
    roots: List[str] = []
    if extra and str(extra).strip():
        roots.append(os.path.abspath(str(extra).strip()))
    roots.extend(
        [
            desktop_addons_client.addon_install_dir(USER_DATA_DIR, MIPI_ADDON_ID),
            os.path.join(USER_DATA_DIR, "vendor", MIPI_ADDON_DIRNAME),
            os.path.join(ROOT_DIR, "extend", MIPI_ADDON_DIRNAME),
        ]
    )
    if getattr(sys, "frozen", False):
        roots.append(os.path.join(os.path.dirname(sys.executable), "extend", MIPI_ADDON_DIRNAME))
    else:
        roots.append(os.path.join(BUNDLE_DIR, "extend", MIPI_ADDON_DIRNAME))
    out: List[str] = []
    seen: set[str] = set()
    for r in roots:
        key = os.path.normcase(os.path.abspath(r))
        if key in seen:
            continue
        seen.add(key)
        out.append(r)
    return out


def _mipi_find_addon_root(extra: Optional[str] = None) -> Optional[str]:
    for root in _mipi_addon_candidate_roots(extra):
        if os.path.isfile(os.path.join(root, MIPI_EXE_NAME)):
            return root
    return None


def _mipi_stub_root() -> Optional[str]:
    return desktop_addons_client.stub_root(BUNDLE_DIR, MIPI_ADDON_ID)


def _mipi_driver_inf_path(addon_root: Optional[str] = None) -> Optional[str]:
    for root in (addon_root, _mipi_find_addon_root(), _mipi_stub_root()):
        if not root:
            continue
        inf = os.path.join(root, "MIPIPlus-drive", "MIPIPlus.Inf")
        if os.path.isfile(inf):
            return inf
    return None


def _mipi_required_paths(addon_root: str) -> List[str]:
    return [
        os.path.join(addon_root, MIPI_EXE_NAME),
        os.path.join(addon_root, "MIPIPlus-drive", "MIPIPlus.Inf"),
        os.path.join(addon_root, "MIPIPlus-drive", "cyusb3.Sys"),
    ]


def _mipi_default_io_dir() -> str:
    return os.path.join(WORKSPACE_DIR, "mipi_io")


def _mipi_resolve_io_dir(configured: Optional[str] = None) -> str:
    d = (configured or "").strip() or _mipi_default_io_dir()
    os.makedirs(d, exist_ok=True)
    return os.path.abspath(d)


def _mipi_load_icon() -> QtGui.QIcon:
    for p in (
        MIPI_ICON_PATH,
        os.path.join(ROOT_DIR, "assets", "mipi_tester.ico"),
        os.path.join(ROOT_DIR, "extend", MIPI_ADDON_DIRNAME, "res", "MipiTester.ico"),
        os.path.join(BUNDLE_DIR, "extend", MIPI_ADDON_DIRNAME, "res", "MipiTester.ico"),
    ):
        if os.path.isfile(p):
            return QtGui.QIcon(p)
    return QtGui.QIcon()


def _gl3224_load_icon() -> QtGui.QIcon:
    # Prefer processed transparent asset; fall back to vendor source art.
    for p in (
        EMMC_U3_ICON_PATH,
        os.path.join(ROOT_DIR, "assets", "emmc_u3_plus.png"),
        os.path.join(ROOT_DIR, "extend", GL3224_VENDOR_DIRNAME, "微信图片_20260808134415_61_2.png"),
        os.path.join(BUNDLE_DIR, "extend", GL3224_VENDOR_DIRNAME, "微信图片_20260808134415_61_2.png"),
        os.path.join(ROOT_DIR, "extend", GL3224_VENDOR_DIRNAME, "app_icon_3.png"),
        os.path.join(BUNDLE_DIR, "extend", GL3224_VENDOR_DIRNAME, "app_icon_3.png"),
    ):
        if os.path.isfile(p):
            return QtGui.QIcon(p)
    return QtGui.QIcon()


MIPI_DIALOG_QSS = """
QDialog#MiPiTesterDialog {
    background: #F5F6F8;
}
QFrame#MiPiAccentBar {
    background: #C62828;
    min-height: 3px;
    max-height: 3px;
    border: none;
}
QLabel#MiPiTitleLabel {
    color: #111827;
    font-size: 15px;
    font-weight: 700;
}
QTabWidget#MiPiTabs::pane {
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    background: #FFFFFF;
    top: -1px;
}
QTabWidget#MiPiTabs QTabBar::tab {
    background: transparent;
    color: #6B7280;
    padding: 8px 14px;
    margin-right: 2px;
    border: none;
    border-bottom: 2px solid transparent;
}
QTabWidget#MiPiTabs QTabBar::tab:selected {
    color: #C62828;
    background: #FFEBEE;
    border-bottom: 2px solid #C62828;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}
QPushButton#MiPiLaunchButton {
    background: #C62828;
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 8px 16px;
    font-weight: 600;
    min-height: 32px;
}
QPushButton#MiPiLaunchButton:hover {
    background: #B71C1C;
}
QPushButton#MiPiLaunchButton:pressed {
    background: #8E0000;
}
QPushButton#MiPiLaunchButton:disabled {
    background: #E5E7EB;
    color: #9CA3AF;
}
QFrame#MiPiStatusRow {
    background: #FAFAFA;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QLabel#MiPiStatusTitle {
    color: #111827;
    font-size: 13px;
    font-weight: 600;
}
QLabel#MiPiStatusDesc {
    color: #6B7280;
    font-size: 12px;
}
QLabel#MiPiStatusToneOk { color: #16A34A; font-size: 12px; font-weight: 600; }
QLabel#MiPiStatusToneWarn { color: #CA8A04; font-size: 12px; font-weight: 600; }
QLabel#MiPiStatusToneBad { color: #C62828; font-size: 12px; font-weight: 600; }
QLabel#MiPiStatusToneMute { color: #6B7280; font-size: 12px; font-weight: 600; }
"""

EMMC_U3_DIALOG_QSS = """
QDialog#EmmcU3PlusDialog {
    background: #F5F6F8;
}
QFrame#EmmcU3AccentBar {
    background: #2563EB;
    min-height: 3px;
    max-height: 3px;
    border: none;
}
QLabel#EmmcU3TitleLabel {
    color: #111827;
    font-size: 15px;
    font-weight: 700;
}
QTabWidget#EmmcU3Tabs::pane {
    border: 1px solid #E5E7EB;
    border-radius: 8px;
    background: #FFFFFF;
    top: -1px;
}
QTabWidget#EmmcU3Tabs QTabBar::tab {
    background: transparent;
    color: #6B7280;
    padding: 8px 14px;
    margin-right: 2px;
    border: none;
    border-bottom: 2px solid transparent;
}
QTabWidget#EmmcU3Tabs QTabBar::tab:selected {
    color: #2563EB;
    background: #EFF6FF;
    border-bottom: 2px solid #2563EB;
    border-top-left-radius: 8px;
    border-top-right-radius: 8px;
}
QPushButton#EmmcU3PrimaryButton {
    background: #2563EB;
    color: #FFFFFF;
    border: none;
    border-radius: 10px;
    padding: 8px 16px;
    font-weight: 600;
    min-height: 32px;
}
QPushButton#EmmcU3PrimaryButton:hover { background: #1D4ED8; }
QPushButton#EmmcU3PrimaryButton:pressed { background: #1E40AF; }
QPushButton#EmmcU3PrimaryButton:disabled {
    background: #E5E7EB;
    color: #9CA3AF;
}
QFrame#EmmcU3StatusRow {
    background: #FAFAFA;
    border: 1px solid #E5E7EB;
    border-radius: 10px;
}
QLabel#EmmcU3StatusTitle {
    color: #111827;
    font-size: 13px;
    font-weight: 600;
}
QLabel#EmmcU3StatusDesc {
    color: #6B7280;
    font-size: 12px;
}
QLabel#EmmcU3StatusToneOk { color: #16A34A; font-size: 12px; font-weight: 600; }
QLabel#EmmcU3StatusToneWarn { color: #CA8A04; font-size: 12px; font-weight: 600; }
QLabel#EmmcU3StatusToneBad { color: #DC2626; font-size: 12px; font-weight: 600; }
QLabel#EmmcU3StatusToneMute { color: #6B7280; font-size: 12px; font-weight: 600; }
"""


def _mipi_is_reparse_dir(path: str) -> bool:
    """目录联接/符号链接（Windows reparse point）。"""
    if not path or not os.path.isdir(path):
        return False
    try:
        if os.path.islink(path):
            return True
    except Exception:
        pass
    if os.name != "nt":
        return False
    try:
        attrs = ctypes.windll.kernel32.GetFileAttributesW(str(path))  # type: ignore[attr-defined]
        if attrs == -1:
            return False
        return bool(attrs & 0x400)  # FILE_ATTRIBUTE_REPARSE_POINT
    except Exception:
        return False


def _mipi_ensure_junction(link: str, target: str) -> Tuple[bool, str]:
    """
    确保 link 为指向 target 的目录联接（mklink /J，一般无需管理员）。
    若 link 已是普通目录则迁移内容到 target 后再建联接。
    """
    target = os.path.abspath(target)
    link = os.path.abspath(link)
    os.makedirs(target, exist_ok=True)
    if os.path.exists(link) or _mipi_is_reparse_dir(link):
        if _mipi_is_reparse_dir(link) or os.path.islink(link):
            try:
                cur = os.path.realpath(link)
                if os.path.normcase(cur) == os.path.normcase(target):
                    return True, "ok"
            except Exception:
                pass
            try:
                os.rmdir(link)
            except Exception:
                try:
                    subprocess.run(
                        ["cmd", "/c", "rmdir", link],
                        capture_output=True,
                        text=True,
                        timeout=15,
                        **_subprocess_kwargs(),
                    )
                except Exception as e:
                    return False, f"remove old link failed: {e}"
        elif os.path.isdir(link):
            # 迁移旧 Backups 等到工作区
            try:
                for name in os.listdir(link):
                    src = os.path.join(link, name)
                    dst = os.path.join(target, name)
                    if os.path.exists(dst):
                        continue
                    shutil.move(src, dst)
                shutil.rmtree(link, ignore_errors=True)
                if os.path.exists(link):
                    return False, "cannot replace existing directory"
            except Exception as e:
                return False, f"migrate failed: {e}"
        elif os.path.isfile(link):
            return False, "link path is a file"
    try:
        r = subprocess.run(
            ["cmd", "/c", "mklink", "/J", link, target],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=15,
            **_subprocess_kwargs(),
        )
        if r.returncode == 0 and (_mipi_is_reparse_dir(link) or os.path.isdir(link)):
            return True, "created"
        detail = ((r.stderr or "") + " " + (r.stdout or "")).strip() or f"exit={r.returncode}"
        return False, detail
    except Exception as e:
        return False, str(e)


def _mipi_prepare_workdir_bridge(addon_root: str, io_dir: Optional[str] = None) -> Dict[str, Any]:
    """
    将官方工具相对目录接到 UAVRC 工作区 mipi_io：
    - {addon}/Backups -> {mipi_io}/Backups（官方读取/安全备份落盘）
    - {addon}/UAVRC_mipi_io -> {mipi_io}（便于在官方文件对话框中就近选择）
    启动工作目录将设为 mipi_io，使「点击打开文件」更可能落到工作区。
    """
    io_dir = _mipi_resolve_io_dir(io_dir)
    backups_io = os.path.join(io_dir, "Backups")
    os.makedirs(backups_io, exist_ok=True)
    info: Dict[str, Any] = {"io_dir": io_dir, "backups_io": backups_io, "ok": True, "notes": []}
    if not addon_root or not os.path.isdir(addon_root):
        info["ok"] = False
        info["notes"].append("addon missing")
        return info
    for link_name, target in (
        ("Backups", backups_io),
        ("UAVRC_mipi_io", io_dir),
    ):
        link = os.path.join(addon_root, link_name)
        ok, msg = _mipi_ensure_junction(link, target)
        info["notes"].append(f"{link_name}:{msg}")
        if not ok:
            info["ok"] = False
    return info


def _mipi_probe_hw_driver(timeout_sec: float = 8.0) -> Dict[str, Any]:
    """
    探测 MiPi 编程器是否接入、CYUSB3/MiPi 驱动是否已安装。
    返回: device_present, device_ok, driver_installed, detail, error
    """
    result: Dict[str, Any] = {
        "device_present": False,
        "device_ok": False,
        "driver_installed": False,
        "service_cyusb3": False,
        "detail": "",
        "error": "",
    }
    if os.name != "nt":
        result["error"] = "non-windows"
        return result
    # 单次 PowerShell：PnP 设备 + CYUSB3 服务 + 驱动包枚举
    ps = r"""
$ErrorActionPreference = 'SilentlyContinue'
$patterns = @('VID_04B4&PID_9136','VID_04B4&PID_00F3')
$all = @(Get-PnpDevice)
$matched = @()
foreach ($d in $all) {
  $id = [string]$d.InstanceId
  foreach ($p in $patterns) {
    if ($id -like ("*" + $p + "*")) { $matched += $d; break }
  }
}
$present = @($matched | Where-Object { $_.Present -eq $true })
$ok = @($present | Where-Object { $_.Status -eq 'OK' })
$svc = Test-Path 'HKLM:\SYSTEM\CurrentControlSet\Services\CYUSB3'
$drvStore = $false
try {
  $enum = (& pnputil.exe /enum-drivers 2>$null | Out-String)
  if ($enum -match '(?i)cyusb3|mipitester\s*plus|mipi electronic') { $drvStore = $true }
} catch {}
$driver = [bool]($svc -or $drvStore -or ($ok.Count -gt 0))
$names = @($present | ForEach-Object { $_.FriendlyName } | Where-Object { $_ } | Select-Object -First 3) -join '; '
[pscustomobject]@{
  device_present = ($present.Count -gt 0)
  device_ok = ($ok.Count -gt 0)
  driver_installed = $driver
  service_cyusb3 = [bool]$svc
  driver_store = [bool]$drvStore
  present_count = $present.Count
  names = $names
} | ConvertTo-Json -Compress
"""
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
            capture_output=True,
            text=True,
            encoding="utf-8",
            errors="ignore",
            timeout=timeout_sec,
            **_subprocess_kwargs(),
        )
        text = (r.stdout or "").strip()
        if not text:
            result["error"] = (r.stderr or "").strip() or f"empty exit={r.returncode}"
            return result
        data = json.loads(text)
        result["device_present"] = bool(data.get("device_present"))
        result["device_ok"] = bool(data.get("device_ok"))
        result["driver_installed"] = bool(data.get("driver_installed"))
        result["service_cyusb3"] = bool(data.get("service_cyusb3"))
        names = str(data.get("names") or "").strip()
        parts = []
        if result["driver_installed"]:
            parts.append("driver=yes")
        else:
            parts.append("driver=no")
        if result["device_present"]:
            parts.append("device=yes" + (f"({names})" if names else ""))
            if not result["device_ok"]:
                parts.append("status!=OK")
        else:
            parts.append("device=no")
        result["detail"] = " ".join(parts)
    except subprocess.TimeoutExpired:
        result["error"] = "timeout"
    except Exception as e:
        result["error"] = str(e)
    return result


def _subprocess_kwargs() -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return kwargs


def _semver_tuple(ver: str) -> tuple[int, int, int]:
    return desktop_updater.semver_tuple(ver)


def _update_manifest_url_for_channel(channel: str) -> str:
    return desktop_updater.manifest_url_for_channel(channel)


_GPT_TOOL_MODULE = None


def _load_gpt_tool_module():
    global _GPT_TOOL_MODULE
    if _GPT_TOOL_MODULE is not None:
        return _GPT_TOOL_MODULE
    gpt_path = os.path.join(TOOLS_DIR, "gpt_tool.py")
    spec = importlib.util.spec_from_file_location("uavrc_gpt_tool_embedded", gpt_path)
    if spec is None or spec.loader is None:
        raise RuntimeError(f"无法加载 gpt_tool: {gpt_path}")
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    _GPT_TOOL_MODULE = mod
    return mod


class _LineWriter(io.TextIOBase):
    def __init__(self, line_cb):
        super().__init__()
        self._buf = ""
        self._line_cb = line_cb

    def write(self, s):
        if not s:
            return 0
        self._buf += str(s)
        while "\n" in self._buf:
            line, self._buf = self._buf.split("\n", 1)
            self._line_cb(line.rstrip("\r"))
        return len(s)

    def flush(self):
        if self._buf:
            self._line_cb(self._buf.rstrip("\r"))
            self._buf = ""


def _strip_gpt_invocation(cmd: List[str]) -> List[str]:
    args = list(cmd)
    if len(args) >= 3 and args[1].lower().endswith("gpt_tool.py"):
        return args[2:]
    if len(args) >= 2 and args[0].lower().endswith("gpt_tool.py"):
        return args[1:]
    return args


def _run_gpt_tool_inline(args: List[str], line_cb=None, timeout: float = 3600) -> tuple[int, str]:
    def _inline() -> tuple[int, str]:
        mod = _load_gpt_tool_module()
        old_argv = sys.argv[:]
        err_stream = io.StringIO()
        cb = line_cb if line_cb is not None else (lambda _s: None)
        out_writer = _LineWriter(cb)
        try:
            sys.argv = ["gpt_tool.py", *args]
            old_stdout = sys.stdout
            old_stderr = sys.stderr
            sys.stdout = out_writer
            sys.stderr = err_stream
            try:
                rc = mod.main()
                if rc is None:
                    rc = 0
            except SystemExit as e:
                code = e.code
                rc = int(code) if isinstance(code, int) else (0 if code is None else 1)
            finally:
                out_writer.flush()
                sys.stdout = old_stdout
                sys.stderr = old_stderr
            return int(rc), err_stream.getvalue()
        finally:
            sys.argv = old_argv

    if sys.platform != "darwin":
        return _inline()

    from disk_backend import macos_priv

    def _via_helper() -> tuple[int, str]:
        paths = macos_priv.output_paths_from_gpt_args(args)
        return macos_priv.get_session().run_gpt(
            args, line_cb=line_cb, chown_paths=paths, timeout=timeout
        )

    try:
        if macos_priv.gpt_args_need_priv(args):
            return _via_helper()
        return _inline()
    except macos_priv.MacOSPrivCancelled:
        raise RuntimeError("未授权管理员权限，无法访问存储设备。请在系统密码框中允许后重试。")
    except macos_priv.MacOSPrivIOError as e:
        raise RuntimeError(str(e)) from e
    except OSError as e:
        if getattr(e, "errno", None) == 13:
            try:
                return _via_helper()
            except macos_priv.MacOSPrivCancelled:
                raise RuntimeError("未授权管理员权限，无法访问存储设备。请在系统密码框中允许后重试。")
            except macos_priv.MacOSPrivIOError as he:
                raise RuntimeError(str(he)) from he
        raise


def fmt_hex(v: int) -> str:
    return f"0x{int(v):X}"


def fmt_size(v: int) -> str:
    n = float(v)
    units = ["B", "KB", "MB", "GB", "TB"]
    i = 0
    while n >= 1024 and i < len(units) - 1:
        n /= 1024.0
        i += 1
    if i == 0:
        return f"{int(n)} {units[i]}"
    return f"{n:.2f} {units[i]}"


# 与 tools/gpt_tool.py 的 SECTOR_SIZE 及分区表数组读取上限保持一致
DISK_SECTOR_SIZE = 512
GPT_PARTITION_ENTRY_ARRAY_CAP_BYTES = 8 * 1024 * 1024


@dataclass(frozen=True)
class FullDiskIoValidationResult:
    """全盘读写前置校验：hard_errors 非空时应阻止任务；info_lines 为风险提示（不阻止）。"""

    hard_errors: Tuple[str, ...]
    info_lines: Tuple[str, ...]
    info_html: str = ""
    crosses_gpt_metadata: bool = False


def _padded_write_length(data_bytes: int, align_sector: bool) -> int:
    if not align_sector or data_bytes <= 0:
        return data_bytes
    rem = data_bytes % DISK_SECTOR_SIZE
    if rem == 0:
        return data_bytes
    return data_bytes + (DISK_SECTOR_SIZE - rem)


def _ranges_overlap_half_open(a0: int, a1: int, b0: int, b1: int) -> bool:
    """[a0,a1) 与 [b0,b1) 是否相交（半开区间）。"""
    return a0 < b1 and b0 < a1


# Cross-platform disk model (Windows PhysicalDrive / macOS diskN)
PhysicalDriveInfo = DiskInfo


def _ps_json(cmd: str, timeout: int = 20) -> Any:
    if not platform_paths.is_windows():
        return None
    out = subprocess.check_output(
        ["powershell", "-NoProfile", "-Command", cmd],
        text=True,
        errors="ignore",
        timeout=timeout,
        **_subprocess_kwargs(),
    ).strip()
    if not out:
        return None
    return json.loads(out)


def _show_internal_disks_setting() -> bool:
    """macOS: optional show-all disks (default False). Windows ignores."""
    try:
        s = QtCore.QSettings(APP_ORG, "EMMC_UFS_TOOL")
        return bool(s.value("disks/show_internal", False, type=bool))
    except Exception:
        return False


def _u3_channel_labels(channel: str) -> Tuple[str, str]:
    if channel == "driver1":
        return "Driver1 · 测试座", "Driver1 · Test socket"
    if channel == "driver2":
        return "Driver2 · 飞线座", "Driver2 · Flying-wire"
    return "", ""


def _u3_channel_hint(channel: str) -> Tuple[str, str]:
    if channel == "driver1":
        return (
            "测试座：用于放置 eMMC 颗粒/模组进行读写。",
            "Test socket: place the eMMC package/module here for R/W.",
        )
    if channel == "driver2":
        return (
            "飞线座：用飞线接到主板上的 eMMC 硬盘。",
            "Flying-wire socket: wire to the eMMC on the mainboard.",
        )
    return "", ""


def _polish_dynamic_props(widget: QtWidgets.QWidget) -> None:
    sty = widget.style()
    if sty is not None:
        sty.unpolish(widget)
        sty.polish(widget)
    widget.update()


def _reader_badge_kind(d: PhysicalDriveInfo) -> str:
    if d.is_emmc_isp_plus():
        return "isp"
    if d.is_emmc_u3_plus() and d.u3_channel:
        return d.u3_channel
    return ""


def _reader_icon_for_disk(d: PhysicalDriveInfo, size: int = 22) -> QtGui.QIcon:
    if d.is_emmc_isp_plus():
        return emmc_isp_plus_icon(size)
    if d.is_emmc_u3_plus() and d.u3_channel:
        return emmc_u3_channel_icon(d.u3_channel, size=size)
    return QtGui.QIcon()


def _make_reader_badge(
    kind: str,
    text: str,
    *,
    object_name: str = "diskCardU3Badge",
    text_object_name: str = "diskCardU3BadgeText",
    icon_size: int = 18,
) -> QtWidgets.QFrame:
    """Reader badge: tinted label + outline SVG (card body stays neutral)."""
    frame = QtWidgets.QFrame()
    frame.setObjectName(object_name)
    frame.setProperty("channel", kind or "")
    lay = QtWidgets.QHBoxLayout(frame)
    lay.setContentsMargins(6, 3, 10, 3)
    lay.setSpacing(6)
    ic = QtWidgets.QLabel()
    ic.setObjectName("diskCardChannelIcon")
    ic.setFixedSize(icon_size, icon_size)
    ic.setScaledContents(False)
    if kind == "isp":
        ico = emmc_isp_plus_icon(icon_size)
    else:
        ico = emmc_u3_channel_icon(kind, size=icon_size)
    if not ico.isNull():
        ic.setPixmap(ico.pixmap(icon_size, icon_size))
    lb = QtWidgets.QLabel(text)
    lb.setObjectName(text_object_name)
    lb.setWordWrap(False)
    lay.addWidget(ic, 0, QtCore.Qt.AlignVCenter)
    lay.addWidget(lb, 0, QtCore.Qt.AlignVCenter)
    lay.addStretch(1)
    _polish_dynamic_props(frame)
    return frame


def _make_u3_channel_badge(
    channel: str,
    text: str,
    *,
    object_name: str = "diskCardU3Badge",
    text_object_name: str = "diskCardU3BadgeText",
    icon_size: int = 18,
) -> QtWidgets.QFrame:
    return _make_reader_badge(
        channel,
        text,
        object_name=object_name,
        text_object_name=text_object_name,
        icon_size=icon_size,
    )


def scan_disks() -> List[PhysicalDriveInfo]:
    return _scan_disks_backend(show_internal=_show_internal_disks_setting())


def preferred_scanned_disk_index(disks: List[PhysicalDriveInfo]) -> int:
    return _preferred_scanned_disk_index(disks)


def probe_disk_online(disk_number: int) -> Tuple[bool, int]:
    return _probe_disk_online_backend(int(disk_number))


def _device_path_for_disk(d: PhysicalDriveInfo) -> str:
    return _disk_backend_path(d)


def _prepare_disk_for_write(d: PhysicalDriveInfo) -> Tuple[bool, str]:
    return _disk_prepare_for_write(d)


def run_gpt_list(disk_number: int, *, device_path: str = "") -> Dict[str, Any]:
    # Call our CLI tool to keep behavior consistent.
    out_path = os.path.join(CACHE_DIR, f"gpt_partitions_gui_disk{disk_number}.json")
    os.makedirs(os.path.dirname(out_path), exist_ok=True)
    if device_path:
        args = ["list", "--device", device_path, "--json", out_path]
    else:
        args = [
            "list",
            "--disk",
            str(disk_number),
            "--json",
            out_path,
        ]
    if getattr(sys, "frozen", False) or sys.platform == "darwin":
        rc, stderr_text = _run_gpt_tool_inline(args, timeout=20)
        if rc != 0:
            raise RuntimeError(f"gpt_tool list failed (inline), rc={rc}\nstderr:\n{stderr_text}")
    else:
        cmd = [sys.executable, os.path.join(TOOLS_DIR, "gpt_tool.py"), *args]
        # Avoid "no response" when underlying call hangs; show a clear error.
        p = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            errors="ignore",
            timeout=20,
            **_subprocess_kwargs(),
        )
        if p.returncode != 0:
            raise RuntimeError(
                "gpt_tool list failed.\n"
                + "cmd=" + " ".join(cmd) + "\n"
                + "stdout:\n" + (p.stdout or "") + "\n"
                + "stderr:\n" + (p.stderr or "")
            )
    if not os.path.exists(out_path):
        raise RuntimeError(
            f"gpt_tool list did not produce JSON output: {out_path}"
        )
    with open(out_path, "r", encoding="utf-8") as f:
        return json.load(f)


def run_gpt_list_image(image_path: str) -> Dict[str, Any]:
    """对全盘镜像文件执行 gpt_tool list --image，返回与磁盘 list 相同结构的 JSON。"""
    ap = os.path.abspath(image_path)
    h = hashlib.sha256(ap.encode("utf-8", errors="ignore")).hexdigest()[:16]
    out_path = os.path.join(CACHE_DIR, f"gpt_partitions_gui_image_{h}.json")
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    args = [
        "list",
        "--image",
        ap,
        "--json",
        out_path,
    ]
    if getattr(sys, "frozen", False):
        rc, stderr_text = _run_gpt_tool_inline(args)
        if rc != 0:
            raise RuntimeError(f"gpt_tool list --image failed (inline), rc={rc}\nstderr:\n{stderr_text}")
    else:
        cmd = [sys.executable, os.path.join(TOOLS_DIR, "gpt_tool.py"), *args]
        p = subprocess.run(
            cmd,
            text=True,
            capture_output=True,
            errors="ignore",
            timeout=120,
            **_subprocess_kwargs(),
        )
        if p.returncode != 0:
            raise RuntimeError(
                "gpt_tool list --image failed.\n"
                + "cmd=" + " ".join(cmd) + "\n"
                + "stdout:\n" + (p.stdout or "") + "\n"
                + "stderr:\n" + (p.stderr or "")
            )
    if not os.path.exists(out_path):
        raise RuntimeError(f"gpt_tool list --image did not produce JSON: {out_path}")
    with open(out_path, "r", encoding="utf-8") as f:
        return json.load(f)


def load_mock_gpt() -> Dict[str, Any]:
    # Use an existing snapshot to validate UI without touching disks.
    candidates = [
        os.path.join(ROOT_DIR, "analysis_results", "gpt_partitions_physicaldrive2_via_tool.json"),
        os.path.join(ROOT_DIR, "analysis_results", "gpt_partitions_physicaldrive2.json"),
        os.path.join(BUNDLE_DIR, "analysis_results", "gpt_partitions_physicaldrive2_via_tool.json"),
        os.path.join(BUNDLE_DIR, "analysis_results", "gpt_partitions_physicaldrive2.json"),
    ]
    for p in candidates:
        if os.path.exists(p):
            with open(p, "r", encoding="utf-8") as f:
                return json.load(f)
    raise FileNotFoundError("No mock GPT json found in analysis_results/")


def get_disk_hw_info(disk_number: int) -> Dict[str, Any]:
    # Match PHYSICALDRIVEn case-insensitively; some hosts report mixed-case DeviceID.
    cmd = (
        "Get-CimInstance Win32_DiskDrive | "
        f"Where-Object {{ $_.DeviceID -and ($_.DeviceID.ToUpper() -eq '\\\\.\\PHYSICALDRIVE{disk_number}') }} | "
        "Select-Object DeviceID,Model,SerialNumber,FirmwareRevision,Size,InterfaceType,PNPDeviceID | "
        "ConvertTo-Json -Compress"
    )
    try:
        data = _ps_json(cmd, timeout=12)
    except Exception:
        return {}
    if data is None:
        return {}
    if isinstance(data, list):
        return data[0] if data else {}
    return data


class OffsetReader:
    """
    File-like wrapper mapping [base, base+length) into a virtual file.
    Used to parse ext4 directly from a partition range without dumping full image.
    """

    def __init__(self, fileobj, base: int, length: int):
        self._f = fileobj
        self._base = base
        self._length = length
        self._pos = 0

    def seek(self, offset: int, whence: int = 0):
        if whence == 0:
            new_pos = offset
        elif whence == 1:
            new_pos = self._pos + offset
        elif whence == 2:
            new_pos = self._length + offset
        else:
            raise ValueError("invalid whence")
        if new_pos < 0:
            new_pos = 0
        if new_pos > self._length:
            new_pos = self._length
        self._pos = new_pos
        return self._pos

    def tell(self):
        return self._pos

    def read(self, size: int = -1):
        if size is None or size < 0:
            size = self._length - self._pos
        if self._pos >= self._length:
            return b""
        size = min(size, self._length - self._pos)
        self._f.seek(self._base + self._pos)
        b = self._f.read(size)
        self._pos += len(b)
        return b


def _parse_prop_text(text: str) -> Dict[str, str]:
    out: Dict[str, str] = {}
    for ln in text.splitlines():
        s = ln.strip()
        if (not s) or s.startswith("#") or ("=" not in s):
            continue
        k, v = s.split("=", 1)
        out[k.strip()] = v.strip()
    return out


def read_android_info_from_gpt(disk_number: int, gpt: Dict[str, Any]) -> Dict[str, str]:
    """
    Try to extract Android-like device info from build.prop inside system partitions.
    Property keys aligned with legacy EMMC Tool V3.0 (readthephonemodel).
    Returns a best-effort dict.
    """
    parts = gpt.get("partitions") or []
    candidates = [p for p in parts if str(p.get("name", "")).lower() in {"system", "system_2", "system_a", "system_b"}]
    if not candidates:
        return {}

    disk_path = _disk_backend_path(int(disk_number))
    prop_paths = ["/build.prop", "/system/build.prop"]

    with open(disk_path, "rb", buffering=0) as raw:
        for p in candidates:
            base = int(p.get("start_offset_bytes", 0))
            length = int(p.get("size_bytes", 0))
            if length <= 0:
                continue
            try:
                view = OffsetReader(raw, base, length)
                fs = ExtFS(view)
                for pp in prop_paths:
                    try:
                        node = fs.get(pp)
                        with node.open() as f:
                            text = f.read().decode("utf-8", "ignore")
                        props = _parse_prop_text(text)
                        if props:
                            info: Dict[str, str] = {}
                            info["partition"] = str(p.get("name", ""))
                            info["phone_vendor"] = props.get("ro.product.manufacturer", "")
                            info["phone_model"] = (
                                props.get("ro.product.model")
                                or props.get("ro.oppo.market.name")
                                or props.get("ro.product.name")
                                or ""
                            )
                            info["android_version"] = props.get("ro.build.version.release", "")
                            info["rom_version"] = (
                                props.get("ro.build.display.id")
                                or props.get("ro.build.description")
                                or ""
                            )
                            # V3: CPU_型号 ← ro.board.platform；无值时回退 board
                            info["cpu_model"] = props.get("ro.board.platform") or props.get("ro.product.board") or ""
                            info["coloros"] = props.get("ro.build.version.opporom", "")
                            info["cpu_abi"] = props.get("ro.product.cpu.abi", "")
                            info["board"] = props.get("ro.product.board", "")
                            return info
                    except Exception:
                        continue
            except Exception:
                continue
    return {}


def collect_device_info(disk_number: int, gpt: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
    """
    Collect programmer HW (WMI) + Android props from system/build.prop.
    Safe to run off the UI thread. Each stage is isolated so one hang/failure
    still returns whatever was collected earlier.
    """
    hw: Dict[str, Any] = {}
    try:
        hw = get_disk_hw_info(disk_number) or {}
    except Exception:
        hw = {}
    gpt_data = gpt
    gpt_error = ""
    if gpt_data is None:
        try:
            gpt_data = run_gpt_list(disk_number)
        except Exception as e:
            gpt_data = None
            gpt_error = str(e)
    android: Dict[str, str] = {}
    if gpt_data:
        try:
            android = read_android_info_from_gpt(disk_number, gpt_data) or {}
        except Exception as e:
            gpt_error = gpt_error or str(e)
    return {"hw": hw or {}, "gpt": gpt_data, "android": android, "gpt_error": gpt_error}


class Worker(QtCore.QObject):
    finished = QtCore.Signal(object, object)  # (result, error)
    log = QtCore.Signal(str)

    def __init__(self, fn, *args, **kwargs):
        super().__init__()
        self._fn = fn
        self._args = args
        self._kwargs = kwargs

    @QtCore.Slot()
    def run(self):
        try:
            res = self._fn(*self._args, **self._kwargs)
            self.finished.emit(res, None)
        except Exception as e:
            # Attach traceback for UI display
            self.finished.emit(None, RuntimeError(str(e) + "\n" + traceback.format_exc()))


def _qprocess_exit_code_py(code, proc: QtCore.QProcess | None = None) -> int:
    """QProcess.finished exit code is usually int; fall back to proc.exitCode() if needed."""
    try:
        return int(code)
    except (TypeError, ValueError):
        if proc is not None:
            try:
                return int(proc.exitCode())
            except (TypeError, ValueError):
                pass
        return -1


def _qprocess_exit_status_str(status) -> str:
    """PySide6: finished() second arg is QProcess.ExitStatus — do not call int(status)."""
    if isinstance(status, int):
        return str(status)
    name = getattr(status, "name", None)
    if isinstance(name, str) and name:
        return name
    val = getattr(status, "value", None)
    if val is not None:
        return str(val)
    return repr(status)


def _main_nav_monochrome_icon(key: str, size: int = 22, selected: bool = False) -> QtGui.QIcon:
    """主导航图标（深色线框；选中为主题蓝强调）。"""
    return nav_icon(key, selected=selected, size=size)


def _nav_toggle_svg_icon(points_left: bool, pixel_size: int = 18, stroke_hex: str = "#1F2937") -> QtGui.QIcon:
    """主导航折叠按钮箭头。"""
    return nav_toggle_icon(points_left, pixel_size=pixel_size, stroke_hex=stroke_hex)


def _polish_popup_menu(menu: QtWidgets.QMenu) -> None:
    """Remove hard drop-shadow plate; keep soft frosted popup edge."""
    if menu is None:
        return
    # Attribute before flags: required for rounded translucent menus on Windows.
    menu.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
    menu.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
    flags = menu.windowFlags()
    menu.setWindowFlags(
        flags
        | QtCore.Qt.WindowType.FramelessWindowHint
        | QtCore.Qt.WindowType.NoDropShadowWindowHint
    )


class _MainNavIconDelegate(QtWidgets.QStyledItemDelegate):
    """Paint nav icons with true horizontal + vertical centering (esp. collapsed)."""

    @staticmethod
    def _is_collapsed(widget: QtWidgets.QWidget | None) -> bool:
        return bool(widget is not None and str(widget.property("collapsed") or "") == "true")

    @staticmethod
    def _logical_pixmap(icon: QtGui.QIcon, size: QtCore.QSize) -> tuple[QtGui.QPixmap, int, int]:
        pm = icon.pixmap(size)
        dpr = float(pm.devicePixelRatio() or 1.0)
        lw = max(1, int(round(pm.width() / dpr)))
        lh = max(1, int(round(pm.height() / dpr)))
        return pm, lw, lh

    def paint(self, painter: QtGui.QPainter, option: QtWidgets.QStyleOptionViewItem, index: QtCore.QModelIndex) -> None:
        widget = option.widget
        collapsed = self._is_collapsed(widget)
        opt = QtWidgets.QStyleOptionViewItem(option)
        self.initStyleOption(opt, index)
        painter.save()
        painter.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)

        bg = opt.rect.adjusted(3, 2, -3, -2)
        if opt.state & QtWidgets.QStyle.StateFlag.State_Selected:
            painter.setPen(QtGui.QPen(QtGui.QColor("#E5E7EB")))
            painter.setBrush(QtGui.QColor("#FFFFFF"))
            painter.drawRoundedRect(bg, 10, 10)
        elif opt.state & QtWidgets.QStyle.StateFlag.State_MouseOver:
            painter.setPen(QtCore.Qt.PenStyle.NoPen)
            painter.setBrush(QtGui.QColor("#E4E7EC"))
            painter.drawRoundedRect(bg, 10, 10)

        icon = index.data(QtCore.Qt.ItemDataRole.DecorationRole)
        text = str(index.data(QtCore.Qt.ItemDataRole.DisplayRole) or "")
        icon_sz = QtCore.QSize(22, 22)
        if isinstance(widget, QtWidgets.QListWidget) and widget.iconSize().isValid():
            icon_sz = widget.iconSize()

        pm = None
        lw = lh = 0
        if isinstance(icon, QtGui.QIcon) and not icon.isNull():
            pm, lw, lh = self._logical_pixmap(icon, icon_sz)

        if collapsed:
            # 折叠：图标在整格内水平 + 垂直居中
            if pm is not None:
                x = opt.rect.x() + (opt.rect.width() - lw) // 2
                y = opt.rect.y() + (opt.rect.height() - lh) // 2
                painter.drawPixmap(x, y, pm)
        else:
            # 展开：图标相对行高垂直居中，文字同步垂直居中
            left_pad = 10
            if pm is not None:
                x = opt.rect.x() + left_pad
                y = opt.rect.y() + (opt.rect.height() - lh) // 2
                painter.drawPixmap(x, y, pm)
            if text:
                tx = opt.rect.x() + left_pad + (lw + 8 if pm is not None else 0)
                text_rect = QtCore.QRect(tx, opt.rect.y(), max(0, opt.rect.right() - tx - 8), opt.rect.height())
                painter.setPen(QtGui.QColor("#111827"))
                font = painter.font()
                if opt.state & QtWidgets.QStyle.StateFlag.State_Selected:
                    font.setBold(True)
                painter.setFont(font)
                painter.drawText(
                    text_rect,
                    int(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft),
                    text,
                )
        painter.restore()

    def sizeHint(self, option: QtWidgets.QStyleOptionViewItem, index: QtCore.QModelIndex) -> QtCore.QSize:
        widget = option.widget
        icon_sz = option.decorationSize if option.decorationSize.isValid() else QtCore.QSize(22, 22)
        if isinstance(widget, QtWidgets.QListWidget) and widget.iconSize().isValid():
            icon_sz = widget.iconSize()
        if self._is_collapsed(widget):
            side = max(44, icon_sz.width() + 20)
            return QtCore.QSize(side, side)
        return QtCore.QSize(130, max(40, icon_sz.height() + 16))


class MainWindow(QtWidgets.QMainWindow):
    # Emitted from background worker; queued to GUI thread by Qt (receiver lives here).
    _device_info_bg_finished = QtCore.Signal(int, object, object)  # req_seq, result, error
    # Update check/download: always emit on MainWindow so UI runs on GUI thread.
    _update_check_finished = QtCore.Signal(object, object, bool)  # manifest|None, error|None, silent
    _update_dl_progress = QtCore.Signal(int, int)
    _update_dl_finished = QtCore.Signal(str, str)
    _update_dl_failed = QtCore.Signal(str)

    def __init__(self):
        super().__init__()
        self._lang = LANG_ZH
        self.setWindowTitle(APP_NAME)
        self.resize(1100, 720)
        self._settings = QtCore.QSettings("EMMC_UFS_TOOL", "MVP")
        self._update_check_finished.connect(self._on_update_check_finished)
        self._update_dl_progress.connect(self._on_update_dl_progress)
        self._update_dl_finished.connect(self._on_update_dl_finished)
        self._update_dl_failed.connect(self._on_update_dl_failed)
        self._build_menu()

        self._disks: List[PhysicalDriveInfo] = []
        self._gpt: Optional[Dict[str, Any]] = None
        self._image_gpt: Optional[Dict[str, Any]] = None
        self._image_batch_ops_mode = False
        self._image_write_session_target: Optional[str] = None
        self._suppress_image_path_event = False
        self._image_dirty = False
        self._progress_total = 0
        self._active_process: Optional[subprocess.Popen] = None
        self._abort_requested = False
        self._task_aborted = False
        self._auto_bench_speeds: Dict[int, int] = {}
        self._smoothed_speed_bps: Optional[float] = None
        self._eta_smooth_enabled = True
        self._batch_ops_mode = False
        self._backend_base_url = BACKEND_DEFAULT_BASE
        self._client_offline_grace_sec = CLIENT_OFFLINE_GRACE_DEFAULT_SEC
        self._client_session_poll_ms = CLIENT_SESSION_POLL_DEFAULT_SEC * 1000
        self._auth_access_token = ""
        self._auth_refresh_token = ""
        self._auth_user_id = ""
        self._auth_user_name = ""
        self._auth_login_email = ""
        self._license_status = "unlicensed"
        self._license_expire_at = ""
        self._license_features: List[str] = []
        self._membership_plan = "none"
        self._license_max_devices: Optional[int] = None
        self._license_device_count = 0
        self._license_source = ""
        self._license_is_permanent = False
        self._register_gift_granted = False
        self._device_bound = True
        self._device_online_state: Optional[bool] = None
        self._device_conn_busy = False
        self._device_conn_poll_active = True
        self._client_config_busy = False
        self._startup_session_busy = False
        self._mipi_hw_status: Dict[str, Any] = {
            "device_present": False,
            "device_ok": False,
            "driver_installed": False,
            "detail": "",
            "error": "",
        }
        self._mipi_status_busy = False
        self._device_info_sidebar_text = ""
        self._device_info_sidebar_disk: Optional[int] = None
        self._device_info_payload: Dict[str, Any] = {}
        self._device_info_busy = False
        self._gpt_detect_busy = False
        self._gpt_detect_req_seq = 0
        self._gpt_detect_disk: Optional[int] = None
        self._gpt_detect_ok: Optional[bool] = None
        self._gpt_detect_count = 0
        self._gpt_detect_error = ""
        self._file_graph_store: Optional[FileGraphStore] = None
        self._file_graph_page = None
        self._suppress_disk_changed = False
        self._device_info_req_seq = 0
        self._device_info_pending_disk: Optional[int] = None
        self._device_info_auto = False
        self._device_info_watchdog: Optional[QtCore.QTimer] = None
        self._device_info_thread: Optional[QtCore.QThread] = None
        self._device_info_worker: Optional[Worker] = None
        self._device_info_bg_finished.connect(self._on_device_info_bg_finished)
        self._update_check_thread: Optional[QtCore.QThread] = None
        self._update_check_worker: Optional[desktop_updater.ManifestCheckWorker] = None
        self._update_dl_thread: Optional[QtCore.QThread] = None
        self._update_dl_worker: Optional[desktop_updater.DownloadWorker] = None
        self._update_progress_dlg: Optional[desktop_updater.UpdateProgressDialog] = None
        self._update_available_dlg: Optional[desktop_updater.UpdateAvailableDialog] = None
        self._update_pending_manifest: Optional[desktop_updater.UpdateManifest] = None
        self._update_installer_path = ""
        self._update_busy = False
        self._update_check_silent = False
        self._bg_thread_jobs: list = []
        self.COL_CHECK = 0
        self.COL_INDEX = 1
        self.COL_NAME = 2
        self.COL_LBA_START = 3
        self.COL_LBA_END = 4
        self.COL_OFFSET = 5
        self.COL_SIZE = 6
        self.COL_TYPEGUID = 7
        self.COL_READ_STATUS = 8
        self.COL_FILE_PATH = 9
        self.COL_WRITE_STATUS = 10

        # Top bar: brand | device+scan | stretch | centered status | stretch | account
        top = QtWidgets.QWidget()
        top.setObjectName("topBar")
        top_layout = QtWidgets.QHBoxLayout(top)
        top_layout.setContentsMargins(12, 10, 12, 10)
        top_layout.setSpacing(10)

        self.lb_brand = QtWidgets.QLabel("UAVRC")
        self.lb_brand.setObjectName("brandLabel")

        self.combo_disk = QtWidgets.QComboBox()
        self.combo_disk.setMinimumWidth(180)
        self.combo_disk.setMaximumWidth(360)
        self.combo_disk.hide()  # kept for index sync; UI uses card picker
        self.btn_disk_picker = QtWidgets.QFrame()
        self.btn_disk_picker.setObjectName("diskPickerBtn")
        self.btn_disk_picker.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self.btn_disk_picker.setMinimumWidth(240)
        self.btn_disk_picker.setMaximumWidth(440)
        self.btn_disk_picker.setMinimumHeight(34)
        picker_lay = QtWidgets.QHBoxLayout(self.btn_disk_picker)
        picker_lay.setContentsMargins(8, 4, 6, 4)
        picker_lay.setSpacing(8)
        self.lb_disk_picker_icon = QtWidgets.QLabel()
        self.lb_disk_picker_icon.setObjectName("diskPickerIcon")
        self.lb_disk_picker_icon.setFixedSize(22, 22)
        self.lb_disk_picker_icon.hide()
        self.lb_disk_picker_text = QtWidgets.QLabel(self._t("未选择设备", "No device"))
        self.lb_disk_picker_text.setObjectName("diskPickerText")
        self.lb_disk_picker_text.setWordWrap(False)
        self.lb_disk_picker_chevron = QtWidgets.QLabel()
        self.lb_disk_picker_chevron.setObjectName("diskPickerChevron")
        self.lb_disk_picker_chevron.setFixedSize(20, 20)
        chev = disk_picker_chevron_icon(20)
        if not chev.isNull():
            self.lb_disk_picker_chevron.setPixmap(chev.pixmap(20, 20))
        for _w in (self.lb_disk_picker_icon, self.lb_disk_picker_text, self.lb_disk_picker_chevron):
            _w.setAttribute(QtCore.Qt.WidgetAttribute.WA_TransparentForMouseEvents, True)
        picker_lay.addWidget(self.lb_disk_picker_icon, 0, QtCore.Qt.AlignVCenter)
        picker_lay.addWidget(self.lb_disk_picker_text, 1, QtCore.Qt.AlignVCenter)
        picker_lay.addWidget(self.lb_disk_picker_chevron, 0, QtCore.Qt.AlignVCenter)
        self.btn_disk_picker.setToolTip(self._t("选择物理磁盘", "Select physical disk"))
        self._disk_picker_popup: Optional[QtWidgets.QFrame] = None
        self.btn_scan = QtWidgets.QPushButton("扫描")
        self.btn_scan.setObjectName("ghostBtn")
        self.btn_scan.setToolTip("扫描物理磁盘列表")
        self.lb_scan_status = QtWidgets.QLabel("等待扫描")
        self.lb_scan_status.setObjectName("scanStatus")
        self.lb_scan_status.setStyleSheet(
            "QLabel#scanStatus { color:#6B7280; background:transparent; border:none; }"
        )
        self.device_conn_status = QtWidgets.QWidget()
        self.device_conn_status.setObjectName("deviceConnStatus")
        conn_lay = QtWidgets.QHBoxLayout(self.device_conn_status)
        conn_lay.setContentsMargins(0, 0, 0, 0)
        conn_lay.setSpacing(6)
        self.lb_device_conn_icon = QtWidgets.QLabel()
        self.lb_device_conn_icon.setFixedSize(18, 18)
        self.lb_device_conn_icon.setScaledContents(True)
        self.lb_device_conn = QtWidgets.QLabel("未选择")
        self.lb_device_conn.setObjectName("deviceConnText")
        self.lb_device_conn.setAlignment(QtCore.Qt.AlignVCenter | QtCore.Qt.AlignLeft)
        conn_lay.addWidget(self.lb_device_conn_icon, 0, QtCore.Qt.AlignVCenter)
        conn_lay.addWidget(self.lb_device_conn, 0, QtCore.Qt.AlignVCenter)
        self.device_conn_status.setMinimumWidth(96)
        self.btn_analyze = QtWidgets.QPushButton("分析分区(GPT)")
        self.btn_analyze.setObjectName("primaryBtn")
        self.btn_analyze.setEnabled(False)
        self.cb_mock = QtWidgets.QCheckBox("模拟模式(不读物理盘)")
        self.cb_mock.setToolTip("勾选后不读取 PhysicalDrive，直接加载 analysis_results 下的 GPT json 用于回归测试 UI。")
        self.cb_mock.setParent(self)
        self.cb_mock.hide()
        self.combo_speed_mode = QtWidgets.QComboBox()
        self.combo_speed_mode.addItem("自动", "auto")
        self.combo_speed_mode.addItem("保守", "safe")
        self.combo_speed_mode.addItem("均衡", "balanced")
        self.combo_speed_mode.addItem("高速", "fast")
        self.combo_speed_mode.setCurrentIndex(2)  # 均衡
        self.btn_auth_center = QtWidgets.QPushButton("登录/授权")
        self.btn_auth_center.setObjectName("authBtn")
        self.btn_auth_center.setMinimumWidth(120)
        self.btn_auth_center.setMaximumWidth(320)

        self.lb_device = QtWidgets.QLabel("设备")
        self.lb_device.setStyleSheet("color:#6B7280;")
        self.lb_speed_mode = QtWidgets.QLabel("速度模式")
        self.lb_speed_mode.setStyleSheet("color:#6B7280;")
        top_layout.addWidget(self.lb_brand)
        top_layout.addSpacing(8)
        top_layout.addWidget(self.lb_device)
        top_layout.addWidget(self.combo_disk, 0)
        top_layout.addWidget(self.btn_disk_picker, 0)
        top_layout.addWidget(self.btn_scan)
        top_layout.addWidget(self.lb_scan_status)
        top_layout.addStretch(1)
        top_layout.addWidget(self.device_conn_status, 0, QtCore.Qt.AlignCenter)
        top_layout.addStretch(1)
        top_layout.addWidget(self.btn_auth_center)

        # Left nav (collapsible: icon-only / icon + text)
        self._nav_collapsed = False
        self.nav_container = QtWidgets.QWidget()
        self.nav_container.setObjectName("navContainer")
        nav_outer = QtWidgets.QVBoxLayout(self.nav_container)
        nav_outer.setContentsMargins(6, 8, 6, 8)
        nav_outer.setSpacing(4)
        self.btn_nav_toggle = QtWidgets.QToolButton()
        self.btn_nav_toggle.setObjectName("navToggle")
        self.btn_nav_toggle.setToolButtonStyle(QtCore.Qt.ToolButtonIconOnly)
        self.btn_nav_toggle.setIcon(_nav_toggle_svg_icon(points_left=True, pixel_size=18))
        self.btn_nav_toggle.setIconSize(QtCore.QSize(18, 18))
        self.btn_nav_toggle.setFixedSize(32, 32)
        self.btn_nav_toggle.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self.btn_nav_toggle.clicked.connect(self._toggle_main_nav_compact)
        self.nav = QtWidgets.QListWidget()
        self.nav.setObjectName("mainNav")
        self.nav.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.nav.setVerticalScrollBarPolicy(QtCore.Qt.ScrollBarAlwaysOff)
        self.nav.setIconSize(QtCore.QSize(22, 22))
        self.nav.setSpacing(2)
        self.nav.setUniformItemSizes(True)
        self._nav_icon_delegate = _MainNavIconDelegate(self.nav)
        self.nav.setItemDelegate(self._nav_icon_delegate)
        self._nav_width_anim: Optional[QtCore.QParallelAnimationGroup] = None
        self._rebuild_main_nav_items()
        self.nav.setCurrentRow(0)
        nav_outer.addWidget(self.btn_nav_toggle, 0, QtCore.Qt.AlignHCenter)
        nav_outer.addWidget(self.nav, 1)

        # Action bar (partition ops) — mode cards + primary actions + more menu
        self.btn_read_device_info = QtWidgets.QPushButton("读取设备信息")
        self.btn_read_device_info.setObjectName("primaryBtn")
        self.btn_detect_gpt = QtWidgets.QPushButton("分区检测")
        self.btn_detect_gpt.setObjectName("ghostBtn")
        self.lb_gpt_detect_status = QtWidgets.QLabel("")
        self.lb_gpt_detect_status.setObjectName("gptDetectStatus")
        self.lb_gpt_detect_status.setWordWrap(True)
        self.btn_mode_single = QtWidgets.QPushButton("单分区")
        self.btn_mode_single.setObjectName("modeCard")
        self.btn_mode_single.setCheckable(True)
        self.btn_mode_batch = QtWidgets.QPushButton("批量")
        self.btn_mode_batch.setObjectName("modeCard")
        self.btn_mode_batch.setCheckable(True)
        self.btn_check_all = QtWidgets.QPushButton("全选")
        self.btn_check_invert = QtWidgets.QPushButton("反选")
        self.btn_check_clear = QtWidgets.QPushButton("清空勾选")
        self.btn_dump = QtWidgets.QPushButton("导出分区")
        self.btn_dump_batch = QtWidgets.QPushButton("批量导出")
        self.btn_backup_write = QtWidgets.QPushButton("备份并写入")
        self.btn_backup_write.setObjectName("dangerBtn")
        self.btn_batch_write = QtWidgets.QPushButton("批量写入")
        self.btn_batch_write.setObjectName("dangerBtn")
        self.btn_restore_backup = QtWidgets.QPushButton("从备份恢复")
        self.btn_restore_backup.setObjectName("dangerBtn")
        self.btn_read_device_info.setEnabled(True)
        self._set_enabled_by_license(self.btn_dump, False, "partition_read")
        self.btn_dump_batch.setEnabled(False)
        self.btn_backup_write.setEnabled(False)
        self._set_enabled_by_license(self.btn_batch_write, False, "batch_write")
        self.btn_restore_backup.setEnabled(False)

        self.btn_part_more = QtWidgets.QToolButton()
        self.btn_part_more.setObjectName("moreBtn")
        self.btn_part_more.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_part_more.setText("更多")
        self._part_more_menu = QtWidgets.QMenu(self)
        _polish_popup_menu(self._part_more_menu)
        self._act_check_all = self._part_more_menu.addAction("全选")
        self._act_check_invert = self._part_more_menu.addAction("反选")
        self._act_check_clear = self._part_more_menu.addAction("清空勾选")
        self._part_more_menu.addSeparator()
        self._act_restore_backup = self._part_more_menu.addAction("从备份恢复")
        self.btn_part_more.setMenu(self._part_more_menu)
        self._act_check_all.triggered.connect(self.on_check_all_partitions)
        self._act_check_invert.triggered.connect(self.on_check_invert_partitions)
        self._act_check_clear.triggered.connect(self.on_check_clear_partitions)
        self._act_restore_backup.triggered.connect(self.on_restore_from_backup)
        # Keep legacy buttons for enable/state plumbing; hide from layout
        for _b in (self.btn_check_all, self.btn_check_invert, self.btn_check_clear, self.btn_restore_backup):
            _b.setVisible(False)
            _b.setParent(self)

        action_bar = QtWidgets.QWidget()
        action_layout = QtWidgets.QHBoxLayout(action_bar)
        action_layout.setContentsMargins(0, 0, 0, 0)
        action_layout.setSpacing(8)
        action_layout.addWidget(self.btn_mode_single)
        action_layout.addWidget(self.btn_mode_batch)
        action_layout.addSpacing(8)
        action_layout.addWidget(self.btn_dump)
        action_layout.addWidget(self.btn_dump_batch)
        action_layout.addWidget(self.btn_backup_write)
        action_layout.addWidget(self.btn_batch_write)
        action_layout.addWidget(self.btn_part_more)
        action_layout.addStretch(1)

        # Partition table
        self.table = QtWidgets.QTableWidget(0, 11)
        self.table.setHorizontalHeaderLabels(
            ["选", "#", "分区名称", "起始LBA(hex)", "结束LBA(hex)", "起始偏移(hex)", "大小", "TypeGUID", "读出状态", "文件路径", "写入状态"]
        )
        self.table.horizontalHeader().setStretchLastSection(True)
        self.table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.table.cellClicked.connect(self.on_partition_table_cell_clicked)
        self.table.setColumnWidth(self.COL_CHECK, 52)

        # Log view (dark console style; see QTextEdit#taskLogView in app.qss)
        self.log = QtWidgets.QTextEdit()
        self.log.setObjectName("taskLogView")
        self.log.setReadOnly(True)
        self.log.document().setMaximumBlockCount(5000)
        self.progress = QtWidgets.QProgressBar()
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress_label = QtWidgets.QLabel(self._t("进度: 0%  速度: 0 KB/s  预计剩余: --  阶段: -", "Progress: 0%  Speed: 0 KB/s  ETA: --  Stage: -"))
        self.status_label = QtWidgets.QLabel("状态: 空闲")
        self.btn_abort_task = QtWidgets.QPushButton("中止任务")
        self.btn_abort_task.setEnabled(False)

        # 全盘读写页面
        self.mem_page = QtWidgets.QWidget()
        mem_layout = QtWidgets.QVBoxLayout(self.mem_page)
        mem_layout.setContentsMargins(12, 12, 12, 12)
        mem_layout.setSpacing(12)
        mem_card = QtWidgets.QFrame()
        mem_card.setObjectName("contentCard")
        mem_card_lay = QtWidgets.QVBoxLayout(mem_card)
        mem_card_lay.setContentsMargins(16, 16, 16, 16)
        mem_card_lay.setSpacing(12)
        mem_title = QtWidgets.QLabel(self._t("全盘读写", "Full Disk I/O"))
        mem_title.setObjectName("cardTitle")
        mem_card_lay.addWidget(mem_title)
        mem_btn_row = QtWidgets.QHBoxLayout()
        self.btn_mem_read = QtWidgets.QPushButton("全盘读取")
        self.btn_mem_read.setObjectName("primaryBtn")
        self.btn_mem_write = QtWidgets.QPushButton("全盘写入")
        self.btn_mem_write.setObjectName("dangerBtn")
        self.btn_mem_read.setEnabled(False)
        self.btn_mem_write.setEnabled(False)
        mem_btn_row.addWidget(self.btn_mem_read)
        mem_btn_row.addWidget(self.btn_mem_write)
        mem_btn_row.addStretch(1)
        mem_card_lay.addLayout(mem_btn_row)

        form_mem = QtWidgets.QFormLayout()
        form_mem.setSpacing(10)
        # macOS Aqua defaults: form is HCenter + FieldsStayAtSizeHint, so the
        # block floats in the upper-right of the card. Force Windows-like fill.
        form_mem.setFieldGrowthPolicy(QtWidgets.QFormLayout.FieldGrowthPolicy.AllNonFixedFieldsGrow)
        form_mem.setFormAlignment(
            QtCore.Qt.AlignmentFlag.AlignLeft | QtCore.Qt.AlignmentFlag.AlignTop
        )
        form_mem.setLabelAlignment(
            QtCore.Qt.AlignmentFlag.AlignRight | QtCore.Qt.AlignmentFlag.AlignVCenter
        )
        file_wrap = QtWidgets.QWidget()
        row_file = QtWidgets.QHBoxLayout(file_wrap)
        row_file.setContentsMargins(0, 0, 0, 0)
        row_file.setSpacing(8)
        self.le_mem_file = QtWidgets.QLineEdit()
        self.le_mem_file.setSizePolicy(
            QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed
        )
        self.btn_mem_browse = QtWidgets.QPushButton("浏览文件")
        self.btn_mem_browse.setObjectName("ghostBtn")
        row_file.addWidget(self.le_mem_file, 1)
        row_file.addWidget(self.btn_mem_browse)
        form_mem.addRow("文件路径：", file_wrap)
        self.le_mem_offset = QtWidgets.QLineEdit("0x0")
        self.le_mem_length = QtWidgets.QLineEdit("0x0")
        for _le in (self.le_mem_offset, self.le_mem_length):
            _le.setSizePolicy(
                QtWidgets.QSizePolicy.Policy.Expanding, QtWidgets.QSizePolicy.Policy.Fixed
            )
        form_mem.addRow("起始地址(hex)：", self.le_mem_offset)
        form_mem.addRow("长度(hex)：", self.le_mem_length)
        self.cb_mem_verify = QtWidgets.QCheckBox("写后校验（SHA256）")
        self.cb_mem_dry = QtWidgets.QCheckBox("dry-run（只预演，不写盘）")
        self.cb_mem_dry.setChecked(True)
        form_mem.addRow("校验：", self.cb_mem_verify)
        form_mem.addRow("安全：", self.cb_mem_dry)
        mem_card_lay.addLayout(form_mem)
        mem_layout.addWidget(mem_card)
        mem_layout.addStretch(1)

        # 读取设备（独立整页，与分区表分离）
        self.device_page = QtWidgets.QWidget()
        device_layout = QtWidgets.QVBoxLayout(self.device_page)
        device_layout.setContentsMargins(12, 12, 12, 12)
        device_layout.setSpacing(12)

        self.device_summary_card = QtWidgets.QFrame()
        self.device_summary_card.setObjectName("contentCard")
        summary_lay = QtWidgets.QVBoxLayout(self.device_summary_card)
        summary_lay.setContentsMargins(16, 16, 16, 16)
        summary_lay.setSpacing(8)
        self.lb_device_summary_title = QtWidgets.QLabel("")
        self.lb_device_summary_title.setObjectName("cardTitle")
        self.lb_device_summary_sub = QtWidgets.QLabel("")
        self.lb_device_summary_sub.setObjectName("cardSubtitle")
        self.lb_device_summary_sub.setWordWrap(True)
        self.device_u3_badge_host = QtWidgets.QWidget()
        self.device_u3_badge_host.setObjectName("deviceU3BadgeHost")
        u3_badge_host_lay = QtWidgets.QHBoxLayout(self.device_u3_badge_host)
        u3_badge_host_lay.setContentsMargins(0, 0, 0, 0)
        u3_badge_host_lay.setSpacing(0)
        self._device_u3_badge_widget: Optional[QtWidgets.QFrame] = None
        self.device_u3_badge_host.setVisible(False)
        self.lb_device_page_intro = QtWidgets.QLabel("")
        self.lb_device_page_intro.setObjectName("cardSubtitle")
        self.lb_device_page_intro.setWordWrap(True)
        device_toolbar = QtWidgets.QHBoxLayout()
        device_toolbar.setContentsMargins(0, 4, 0, 0)
        device_toolbar.addWidget(self.btn_read_device_info)
        device_toolbar.addWidget(self.btn_detect_gpt)
        device_toolbar.addWidget(self.lb_gpt_detect_status, 1)
        device_toolbar.addStretch(1)
        summary_lay.addWidget(self.lb_device_summary_title)
        summary_lay.addWidget(self.lb_device_summary_sub)
        summary_lay.addWidget(self.device_u3_badge_host, 0, QtCore.Qt.AlignLeft)
        summary_lay.addWidget(self.lb_device_page_intro)
        summary_lay.addLayout(device_toolbar)

        self.device_detail_card = QtWidgets.QFrame()
        self.device_detail_card.setObjectName("contentCard")
        detail_lay = QtWidgets.QVBoxLayout(self.device_detail_card)
        detail_lay.setContentsMargins(16, 16, 16, 16)
        detail_lay.setSpacing(8)
        self.lb_device_detail_title = QtWidgets.QLabel(self._t("设备详情", "Device Details"))
        self.lb_device_detail_title.setObjectName("cardTitle")
        self.device_info_view = QtWidgets.QPlainTextEdit()
        self.device_info_view.setReadOnly(True)
        self.device_info_view.setPlaceholderText("")
        self.device_info_view.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        detail_lay.addWidget(self.lb_device_detail_title)
        detail_lay.addWidget(self.device_info_view, 1)

        device_layout.addWidget(self.device_summary_card)
        device_layout.addWidget(self.device_detail_card, 1)

        # 右侧堆叠区域：读取设备 / 分区操作 / 全盘读写 / 应用管理
        self.partition_page = QtWidgets.QWidget()
        part_layout = QtWidgets.QVBoxLayout(self.partition_page)
        part_layout.setContentsMargins(12, 12, 12, 12)
        part_layout.setSpacing(10)
        part_card = QtWidgets.QFrame()
        part_card.setObjectName("contentCard")
        part_card_lay = QtWidgets.QVBoxLayout(part_card)
        part_card_lay.setContentsMargins(12, 12, 12, 12)
        part_card_lay.setSpacing(8)
        part_toolbar = QtWidgets.QHBoxLayout()
        part_toolbar.setContentsMargins(0, 0, 0, 0)
        part_toolbar.addWidget(self.btn_analyze)
        part_toolbar.addWidget(self.lb_speed_mode)
        part_toolbar.addWidget(self.combo_speed_mode)
        part_toolbar.addStretch(1)
        part_card_lay.addLayout(part_toolbar)
        part_card_lay.addWidget(action_bar)
        part_card_lay.addWidget(self.table, 1)
        part_layout.addWidget(part_card, 1)

        # 镜像提取页：全盘镜像文件上的 GPT 分区分析与读写（独立于物理盘分区表）
        self.image_partition_page = QtWidgets.QWidget()
        img_part_layout = QtWidgets.QVBoxLayout(self.image_partition_page)
        img_part_layout.setContentsMargins(12, 12, 12, 12)
        img_part_layout.setSpacing(10)
        img_card = QtWidgets.QFrame()
        img_card.setObjectName("contentCard")
        img_card_lay = QtWidgets.QVBoxLayout(img_card)
        img_card_lay.setContentsMargins(12, 12, 12, 12)
        img_card_lay.setSpacing(8)
        img_top = QtWidgets.QHBoxLayout()
        img_top.setContentsMargins(0, 0, 0, 0)
        self.le_image_path = QtWidgets.QLineEdit()
        self.le_image_path.setPlaceholderText(self._t("选择全盘镜像文件 (.bin)", "Select full-disk image (.bin)"))
        self.btn_image_browse = QtWidgets.QPushButton(self._t("浏览…", "Browse…"))
        self.btn_image_browse.setObjectName("ghostBtn")
        self.btn_image_analyze = QtWidgets.QPushButton(self._t("分析镜像(GPT)", "Analyze Image (GPT)"))
        self.btn_image_analyze.setObjectName("primaryBtn")
        self.lb_image_size = QtWidgets.QLabel("")
        self.lb_image_size.setStyleSheet("color:#6B7280;")
        img_top.addWidget(self.le_image_path, 1)
        img_top.addWidget(self.btn_image_browse)
        img_top.addWidget(self.btn_image_analyze)
        img_top.addWidget(self.lb_image_size)
        img_card_lay.addLayout(img_top)

        self.btn_img_mode_single = QtWidgets.QPushButton(self._t("单分区", "Single"))
        self.btn_img_mode_single.setObjectName("modeCard")
        self.btn_img_mode_single.setCheckable(True)
        self.btn_img_mode_batch = QtWidgets.QPushButton(self._t("批量", "Batch"))
        self.btn_img_mode_batch.setObjectName("modeCard")
        self.btn_img_mode_batch.setCheckable(True)
        self.btn_img_check_all = QtWidgets.QPushButton(self._t("全选", "Select All"))
        self.btn_img_check_invert = QtWidgets.QPushButton(self._t("反选", "Invert"))
        self.btn_img_check_clear = QtWidgets.QPushButton(self._t("清空勾选", "Clear Checked"))
        self.btn_img_dump = QtWidgets.QPushButton(self._t("导出分区", "Export"))
        self.btn_img_dump_batch = QtWidgets.QPushButton(self._t("批量导出", "Batch Export"))
        self.btn_img_backup_write = QtWidgets.QPushButton(self._t("备份并写入", "Backup and Write"))
        self.btn_img_backup_write.setObjectName("dangerBtn")
        self.btn_img_batch_write = QtWidgets.QPushButton(self._t("批量写入", "Batch Write"))
        self.btn_img_batch_write.setObjectName("dangerBtn")
        self.btn_img_restore = QtWidgets.QPushButton(self._t("从备份恢复", "Restore Backup"))
        self.btn_img_restore.setObjectName("dangerBtn")
        self._set_enabled_by_license(self.btn_image_analyze, False, LICENSE_FEATURE_IMAGE_PARTITION_READ)
        self._set_enabled_by_license(self.btn_img_dump, False, LICENSE_FEATURE_IMAGE_PARTITION_READ)
        self._set_enabled_by_license(
            self.btn_img_dump_batch,
            False,
            LICENSE_FEATURE_IMAGE_PARTITION_READ,
            extra_feature=LICENSE_FEATURE_IMAGE_BATCH_EXPORT,
        )
        self._set_enabled_by_license(self.btn_img_backup_write, False, LICENSE_FEATURE_IMAGE_PARTITION_WRITE)
        self._set_enabled_by_license(self.btn_img_batch_write, False, LICENSE_FEATURE_IMAGE_BATCH_WRITE)
        self._set_enabled_by_license(self.btn_img_restore, False, LICENSE_FEATURE_IMAGE_PARTITION_WRITE)

        self.btn_img_more = QtWidgets.QToolButton()
        self.btn_img_more.setObjectName("moreBtn")
        self.btn_img_more.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_img_more.setText(self._t("更多", "More"))
        self._img_more_menu = QtWidgets.QMenu(self)
        _polish_popup_menu(self._img_more_menu)
        self._act_img_check_all = self._img_more_menu.addAction(self._t("全选", "Select All"))
        self._act_img_check_invert = self._img_more_menu.addAction(self._t("反选", "Invert"))
        self._act_img_check_clear = self._img_more_menu.addAction(self._t("清空勾选", "Clear Checked"))
        self._img_more_menu.addSeparator()
        self._act_img_restore = self._img_more_menu.addAction(self._t("从备份恢复", "Restore Backup"))
        self.btn_img_more.setMenu(self._img_more_menu)
        self._act_img_check_all.triggered.connect(self.on_image_check_all_partitions)
        self._act_img_check_invert.triggered.connect(self.on_image_check_invert_partitions)
        self._act_img_check_clear.triggered.connect(self.on_image_check_clear_partitions)
        self._act_img_restore.triggered.connect(self.on_image_restore_from_backup)
        for _b in (self.btn_img_check_all, self.btn_img_check_invert, self.btn_img_check_clear, self.btn_img_restore):
            _b.setVisible(False)
            _b.setParent(self)

        image_action_bar = QtWidgets.QWidget()
        image_action_layout = QtWidgets.QHBoxLayout(image_action_bar)
        image_action_layout.setContentsMargins(0, 0, 0, 0)
        image_action_layout.setSpacing(8)
        image_action_layout.addWidget(self.btn_img_mode_single)
        image_action_layout.addWidget(self.btn_img_mode_batch)
        image_action_layout.addSpacing(8)
        image_action_layout.addWidget(self.btn_img_dump)
        image_action_layout.addWidget(self.btn_img_dump_batch)
        image_action_layout.addWidget(self.btn_img_backup_write)
        image_action_layout.addWidget(self.btn_img_batch_write)
        image_action_layout.addWidget(self.btn_img_more)
        image_action_layout.addStretch(1)
        img_card_lay.addWidget(image_action_bar)

        self.image_table = QtWidgets.QTableWidget(0, 11)
        self.image_table.setHorizontalHeaderLabels(
            ["选", "#", "分区名称", "起始LBA(hex)", "结束LBA(hex)", "起始偏移(hex)", "大小", "TypeGUID", "读出状态", "文件路径", "写入状态"]
        )
        self.image_table.horizontalHeader().setStretchLastSection(True)
        self.image_table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        self.image_table.setSelectionMode(QtWidgets.QAbstractItemView.ExtendedSelection)
        self.image_table.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        self.image_table.cellClicked.connect(self.on_image_partition_table_cell_clicked)
        self.image_table.setColumnWidth(self.COL_CHECK, 52)
        self.image_table.setAlternatingRowColors(True)
        self.table.setAlternatingRowColors(True)
        img_card_lay.addWidget(self.image_table, 1)
        img_part_layout.addWidget(img_card, 1)

        self.stack = QtWidgets.QStackedWidget()
        self.stack.addWidget(self.device_page)  # index 0
        self.stack.addWidget(self.partition_page)  # index 1
        self.stack.addWidget(self.image_partition_page)  # index 2
        self.stack.addWidget(self.mem_page)  # index 3

        _user_cfg = os.path.join(USER_DATA_DIR, "config")

        def _host_ctx() -> Dict[str, Any]:
            d = self.current_disk()
            return {
                "workspace_root": self._workspace_root(),
                "partition_io_dir": self._partition_io_dir(),
                "memory_io_dir": self._memory_io_dir(),
                "backend_base_url": self._api_base(),
                "device_fingerprint": self._device_fp(),
                "disk_number": d.number if d else None,
                "webengine_available": WEBENGINE_AVAILABLE,
                "auth_user_id": self._auth_user_id,
                "auth_user_name": self._auth_user_name,
                "auth_login_email": self._auth_login_email,
                "license_status": self._license_status,
            }

        def _host_user_id() -> str:
            return str(self._auth_user_id or "")

        # Placeholders keep fixed stack indices 4/5; real WebEngine pages are prewarmed
        # after first paint so clicking nav only switches (no Chromium init flash).
        self._apps_panel = None
        self._apps_panel_placeholder = self._make_lazy_page_placeholder(
            "应用管理加载中…", "Loading App Management…"
        )
        self._webapps_build_args = (
            self._workspace_root,
            _WEBPLATFORM_DATA_DIR,
            _user_cfg,
            _host_ctx,
            _host_user_id,
            self._lang == LANG_ZH,
        )
        self.stack.addWidget(self._apps_panel_placeholder)  # index 4

        os.makedirs(_user_cfg, exist_ok=True)
        self._file_graph_store = FileGraphStore(
            os.path.join(_user_cfg, "file_graph.db"),
            self._workspace_root,
        )
        self._file_graph_page = None
        self._file_graph_placeholder = self._make_lazy_page_placeholder(
            "文件图谱加载中…", "Loading File Graph…"
        )
        self.stack.addWidget(self._file_graph_placeholder)  # index 5

        self._task_footer = QtWidgets.QWidget()
        self._task_footer.setObjectName("taskFooter")
        task_footer_layout = QtWidgets.QVBoxLayout(self._task_footer)
        task_footer_layout.setContentsMargins(12, 8, 12, 8)
        task_footer_layout.setSpacing(4)
        task_footer_layout.addWidget(self.progress)
        task_footer_layout.addWidget(self.progress_label)
        task_footer_layout.addWidget(self.status_label)
        self.btn_abort_task.setObjectName("dangerBtn")
        task_footer_layout.addWidget(self.btn_abort_task)
        self.lb_log = QtWidgets.QLabel(self._t("日志：", "Log:"))
        self.lb_log.setObjectName("taskLogLabel")
        self.lb_log.setStyleSheet("color:#9CA3AF;")
        task_footer_layout.addWidget(self.lb_log)
        task_footer_layout.addWidget(self.log, 1)

        self._right_splitter = QtWidgets.QSplitter(QtCore.Qt.Vertical)
        self._right_splitter.setChildrenCollapsible(False)
        self._right_splitter.addWidget(self.stack)
        self._right_splitter.addWidget(self._task_footer)
        self._right_splitter.setStretchFactor(0, 1)
        self._right_splitter.setStretchFactor(1, 0)
        self._right_splitter.setSizes([520, 200])

        right = QtWidgets.QWidget()
        right_layout = QtWidgets.QVBoxLayout(right)
        right_layout.setContentsMargins(0, 0, 0, 0)
        right_layout.addWidget(self._right_splitter, 1)
        self.stack.currentChanged.connect(self._on_stack_page_changed)

        center = QtWidgets.QWidget()
        center_layout = QtWidgets.QVBoxLayout(center)
        center_layout.setContentsMargins(0, 0, 0, 0)
        center_layout.addWidget(top)

        body = QtWidgets.QWidget()
        body_layout = QtWidgets.QHBoxLayout(body)
        body_layout.setContentsMargins(0, 0, 0, 0)
        body_layout.addWidget(self.nav_container)
        body_layout.addWidget(right, 1)
        center_layout.addWidget(body, 1)

        self.setCentralWidget(center)

        # Signals
        self.btn_scan.clicked.connect(self.on_scan)
        self.combo_disk.currentIndexChanged.connect(self.on_disk_changed)
        self.btn_disk_picker.mousePressEvent = self._on_disk_picker_press  # type: ignore[method-assign]
        self.btn_disk_picker.mouseReleaseEvent = self._on_disk_picker_release  # type: ignore[method-assign]
        self.btn_analyze.clicked.connect(self.on_analyze)
        self.btn_read_device_info.clicked.connect(self.on_read_device_info)
        self.btn_detect_gpt.clicked.connect(self.on_detect_gpt)
        self.btn_dump.clicked.connect(self.on_dump_partition)
        self.btn_dump_batch.clicked.connect(self.on_dump_partitions_batch)
        self.btn_backup_write.clicked.connect(self.on_backup_and_write)
        self.btn_batch_write.clicked.connect(self.on_batch_write_partitions)
        self.btn_restore_backup.clicked.connect(self.on_restore_from_backup)
        self.btn_mode_single.clicked.connect(self.on_mode_single_clicked)
        self.btn_mode_batch.clicked.connect(self.on_mode_batch_clicked)
        self.btn_check_all.clicked.connect(self.on_check_all_partitions)
        self.btn_check_invert.clicked.connect(self.on_check_invert_partitions)
        self.btn_check_clear.clicked.connect(self.on_check_clear_partitions)
        self.btn_image_browse.clicked.connect(self.on_image_browse)
        self.le_image_path.textChanged.connect(self._on_image_path_text_changed)
        self.btn_image_analyze.clicked.connect(self.on_image_analyze)
        self.btn_img_mode_single.clicked.connect(self.on_image_mode_single_clicked)
        self.btn_img_mode_batch.clicked.connect(self.on_image_mode_batch_clicked)
        self.btn_img_check_all.clicked.connect(self.on_image_check_all_partitions)
        self.btn_img_check_invert.clicked.connect(self.on_image_check_invert_partitions)
        self.btn_img_check_clear.clicked.connect(self.on_image_check_clear_partitions)
        self.btn_img_dump.clicked.connect(self.on_image_dump_partition)
        self.btn_img_dump_batch.clicked.connect(self.on_image_dump_partitions_batch)
        self.btn_img_backup_write.clicked.connect(self.on_image_backup_and_write)
        self.btn_img_batch_write.clicked.connect(self.on_image_batch_write_partitions)
        self.btn_img_restore.clicked.connect(self.on_image_restore_from_backup)
        self.btn_mem_browse.clicked.connect(self.on_mem_browse)
        self.btn_mem_read.clicked.connect(self.on_mem_read)
        self.btn_mem_write.clicked.connect(self.on_mem_write)
        self.nav.currentRowChanged.connect(self.on_nav_changed)
        self.btn_abort_task.clicked.connect(self.on_abort_task)
        self.btn_auth_center.clicked.connect(self.on_open_auth_center)
        self.combo_speed_mode.currentIndexChanged.connect(self._save_ui_preferences)
        self.cb_mock.toggled.connect(self._save_ui_preferences)
        self.cb_mem_verify.toggled.connect(self._save_ui_preferences)
        self.cb_mem_dry.toggled.connect(self._save_ui_preferences)

        self._load_ui_preferences()
        self._rebuild_main_nav_items()
        self._sync_main_nav_frame_width()
        self._apply_operation_mode_ui()
        self._apply_image_operation_mode_ui()
        self._apply_language_to_ui()
        self.on_nav_changed(self.nav.currentRow())
        # Startup scan / self-check / network are deferred off the cold path (see timers below).
        self._refresh_action_buttons_by_state()
        self._session_poll_timer = QtCore.QTimer(self)
        self._session_poll_timer.setInterval(self._client_session_poll_ms)
        self._session_poll_timer.timeout.connect(self._poll_online_session)
        self._session_poll_timer.start()
        self._device_conn_poll_timer = QtCore.QTimer(self)
        self._device_conn_poll_timer.setInterval(15000)
        self._device_conn_poll_timer.timeout.connect(self._poll_device_connection_state)
        self._device_conn_poll_timer.start()
        self._mipi_status_timer = QtCore.QTimer(self)
        self._mipi_status_timer.setInterval(45000)
        self._mipi_status_timer.timeout.connect(self._poll_mipi_hw_status)
        self._emmc_u3_status_timer = QtCore.QTimer(self)
        self._emmc_u3_status_timer.setInterval(60000)
        self._emmc_u3_status_timer.timeout.connect(self._apply_emmc_u3_menu_status)
        self._sync_hw_auto_probe_timers()
        # Disk scan / WebEngine prewarm / first config + tool status run in BootPipeline (splash).
        QtCore.QTimer.singleShot(2500, self.run_release_self_check)
        QtCore.QTimer.singleShot(1500, self._startup_revalidate_session)
        QtCore.QTimer.singleShot(3000, lambda: self._start_update_check(silent=True))
        # Protocol version: second pass after splash config pull may have raced.
        QtCore.QTimer.singleShot(2800, lambda: self._refresh_client_config_from_backend(timeout=5))

    def _prewarm_webengine_pages(self) -> None:
        """Create App Management / File Graph once after startup; nav click only switches."""
        try:
            self._ensure_apps_panel(activate=False)
        except Exception:
            traceback.print_exc()
        try:
            self._ensure_file_graph_page(activate=False)
        except Exception:
            traceback.print_exc()

    def _make_lazy_page_placeholder(self, zh: str, en: str) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QVBoxLayout(w)
        lay.setContentsMargins(24, 24, 24, 24)
        lb = QtWidgets.QLabel(self._t(zh, en))
        lb.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        lb.setStyleSheet("color:#6B7280; font-size:14px;")
        lay.addStretch(1)
        lay.addWidget(lb)
        lay.addStretch(1)
        return w

    def _swap_stack_page(
        self,
        old: QtWidgets.QWidget | None,
        new: QtWidgets.QWidget,
        *,
        activate: bool = False,
    ) -> None:
        """Replace a stack page. Default does not activate ``new`` (avoids nav flash).

        Never removeWidget(current) without inserting the replacement first — that jumps
        to a neighbor page and looks like 闪退.
        """
        if old is None:
            self.stack.addWidget(new)
            if activate:
                self.stack.setCurrentWidget(new)
            return
        idx = self.stack.indexOf(old)
        self.stack.blockSignals(True)
        try:
            if idx < 0:
                self.stack.addWidget(new)
            else:
                self.stack.insertWidget(idx, new)  # old shifts to idx+1
                if activate:
                    self.stack.setCurrentWidget(new)
                self.stack.removeWidget(old)
                old.deleteLater()
        finally:
            self.stack.blockSignals(False)
        if activate:
            self._on_stack_page_changed(self.stack.currentIndex())

    def _ensure_apps_panel(self, *, activate: bool = False) -> None:
        global WEBENGINE_AVAILABLE
        if self._apps_panel is not None:
            return
        from web_platform.app_management import WEBENGINE_AVAILABLE as _we
        from web_platform.app_management import build_app_management_panel

        WEBENGINE_AVAILABLE = bool(_we)
        ws, data_dir, user_cfg, host_ctx, host_uid, lang_zh = self._webapps_build_args
        panel = build_app_management_panel(
            ws,
            data_dir,
            user_cfg,
            host_ctx,
            host_uid,
            lang_zh,
            self,
            api_request_fn=self._cloud_api_request,
            access_token_fn=lambda: str(getattr(self, "_auth_access_token", "") or ""),
        )
        old = self._apps_panel_placeholder
        self._swap_stack_page(old, panel, activate=activate)
        self._apps_panel_placeholder = None  # type: ignore[assignment]
        self._apps_panel = panel

    def _ensure_file_graph_page(self, *, activate: bool = False) -> None:
        if self._file_graph_page is not None:
            return
        from file_graph.page import build_file_graph_page

        page = build_file_graph_page(
            self._file_graph_store,
            self._file_graph_scan_roots,
            self._lang == LANG_ZH,
            self,
            cloud_ops_fn=self._file_graph_cloud_action,
        )
        old = self._file_graph_placeholder
        self._swap_stack_page(old, page, activate=activate)
        self._file_graph_placeholder = None  # type: ignore[assignment]
        self._file_graph_page = page

    def changeEvent(self, event: QtCore.QEvent) -> None:
        super().changeEvent(event)
        if event.type() != QtCore.QEvent.Type.ActivationChange:
            return
        if not hasattr(self, "_device_conn_poll_timer"):
            return
        if self.isActiveWindow():
            self._device_conn_poll_active = True
            self._device_conn_poll_timer.setInterval(15000 if self.current_disk() else 30000)
            if not self._device_conn_poll_timer.isActive():
                self._device_conn_poll_timer.start()
        else:
            self._device_conn_poll_active = False
            self._device_conn_poll_timer.stop()

    def _build_menu(self):
        self.menu_settings = self.menuBar().addMenu("设置")
        self.act_settings = QtGui.QAction("首选项", self)
        self.act_settings.triggered.connect(
            self.on_open_settings, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_settings.addAction(self.act_settings)

        self.menu_tools = self.menuBar().addMenu("工具")
        self.menu_tools.aboutToShow.connect(self._on_tools_menu_about_to_show)
        self.act_gl3224_upgrade = QtGui.QAction("EMMC U3 PLUS 固件升级…", self)
        u3_ico = _gl3224_load_icon()
        if not u3_ico.isNull():
            self.act_gl3224_upgrade.setIcon(u3_ico)
        # QueuedConnection: frosted/translucent QMenu on Windows can drop DirectConnection clicks
        self.act_gl3224_upgrade.triggered.connect(
            self.on_gl3224_upgrade, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_tools.addAction(self.act_gl3224_upgrade)
        self.act_mipi_tester = QtGui.QAction("MiPiTester Plus…", self)
        self.act_mipi_tester.setIcon(_mipi_load_icon())
        self.act_mipi_tester.triggered.connect(
            self.on_mipi_tester_plus, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_tools.addAction(self.act_mipi_tester)

        self.menu_help = self.menuBar().addMenu("帮助")
        self.act_check_update = QtGui.QAction("检查更新", self)
        self.act_check_update.triggered.connect(
            self.on_check_for_updates, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_help.addAction(self.act_check_update)
        self.act_self_check = QtGui.QAction("运行发布自检", self)
        self.act_self_check.triggered.connect(
            self.run_release_self_check, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_help.addAction(self.act_self_check)
        self.menu_help.addSeparator()
        self.act_user_agreement = QtGui.QAction("用户协议", self)
        self.act_user_agreement.triggered.connect(
            lambda: self._open_legal_page("terms"), QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_help.addAction(self.act_user_agreement)
        self.act_privacy_policy = QtGui.QAction("隐私政策", self)
        self.act_privacy_policy.triggered.connect(
            lambda: self._open_legal_page("privacy"), QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_help.addAction(self.act_privacy_policy)
        self.menu_help.addSeparator()
        self.act_about = QtGui.QAction("关于", self)
        self.act_about.triggered.connect(
            self.on_about, QtCore.Qt.ConnectionType.QueuedConnection
        )
        self.menu_help.addAction(self.act_about)
        for m in (self.menu_settings, self.menu_tools, self.menu_help):
            _polish_popup_menu(m)

    def resizeEvent(self, event: QtGui.QResizeEvent) -> None:
        super().resizeEvent(event)
        if hasattr(self, "btn_auth_center") and self._auth_access_token:
            self._refresh_auth_account_button()

    @QtCore.Slot()
    def on_about(self):
        QtWidgets.QMessageBox.about(
            self,
            self._t("关于", "About"),
            self._t(
                f"{APP_NAME}\n版本: {APP_VERSION}\n团队: {APP_ORG}",
                f"{APP_NAME}\nVersion: {APP_VERSION}\nTeam: {APP_ORG}",
            ),
        )

    @QtCore.Slot()
    def on_check_for_updates(self):
        self._start_update_check(silent=False)

    def _update_channel(self) -> str:
        channel = str(self._settings.value("update/channel", "stable") or "stable").strip().lower()
        return platform_paths.effective_update_channel(channel)

    def _start_update_check(self, *, silent: bool) -> None:
        if self._update_busy:
            if silent:
                return
            if self._update_progress_dlg is not None:
                self._update_progress_dlg.showNormal()
                self._update_progress_dlg.raise_()
                self._update_progress_dlg.activateWindow()
                return
            if self._update_available_dlg is not None:
                self._update_available_dlg.raise_()
                self._update_available_dlg.activateWindow()
                return
            QtWidgets.QMessageBox.information(
                self,
                self._t("检查更新", "Check for Updates"),
                self._t("正在检查或下载更新，请稍候…", "Update check/download already in progress…"),
            )
            return
        channel = self._update_channel()
        self._update_busy = True
        self._update_check_silent = bool(silent)
        if not silent:
            self.statusBar().showMessage(self._t("正在检查更新…", "Checking for updates…"), 0)
        thread = QtCore.QThread(self)
        worker = desktop_updater.ManifestCheckWorker(
            channel,
            APP_VERSION,
            api_base=self._api_base(),
        )
        worker.moveToThread(thread)
        self._update_check_thread = thread
        self._update_check_worker = worker

        def _cleanup_check() -> None:
            self._update_check_worker = None
            if self._update_check_thread is not None:
                self._update_check_thread.deleteLater()
                self._update_check_thread = None

        def _bridge(manifest_obj, err_obj) -> None:
            # May run on worker thread; bounce to MainWindow signal (queued to GUI).
            self._update_check_finished.emit(manifest_obj, err_obj, bool(silent))
            thread.quit()

        thread.started.connect(worker.run)
        worker.finished.connect(_bridge)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(_cleanup_check)
        thread.start()

    @QtCore.Slot(object, object, bool)
    def _on_update_check_finished(self, manifest_obj, err_obj, silent: bool) -> None:
        self.statusBar().clearMessage()
        if err_obj is not None:
            self._update_busy = False
            if silent:
                return
            QtWidgets.QMessageBox.warning(
                self,
                self._t("检查更新", "Check for Updates"),
                self._t(
                    f"无法拉取更新清单：{err_obj}",
                    f"Could not fetch update manifest: {err_obj}",
                ),
            )
            return
        manifest = manifest_obj
        if not isinstance(manifest, desktop_updater.UpdateManifest):
            self._update_busy = False
            if not silent:
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("检查更新", "Check for Updates"),
                    self._t("更新清单格式无效。", "Invalid update manifest."),
                )
            return
        if _semver_tuple(manifest.version) <= _semver_tuple(APP_VERSION):
            self._update_busy = False
            if not silent:
                QtWidgets.QMessageBox.information(
                    self,
                    self._t("检查更新", "Check for Updates"),
                    self._t(
                        f"当前已是最新或更高版本。\n本地：{APP_VERSION}\n清单：{manifest.version}（{manifest.channel}）",
                        f"You are up to date.\nLocal: {APP_VERSION}\nManifest: {manifest.version} ({manifest.channel})",
                    ),
                )
            return

        snooze = str(self._settings.value("update/snooze_version", "") or "").strip()
        if silent and (not manifest.force_update) and snooze == str(manifest.version).strip():
            self._update_busy = False
            return

        self._show_update_available_dialog(manifest, silent=silent)

    def _show_update_available_dialog(self, manifest: desktop_updater.UpdateManifest, *, silent: bool) -> None:
        if self._update_available_dlg is not None:
            self._update_available_dlg.close()
            self._update_available_dlg = None
        self._update_pending_manifest = manifest
        cached = desktop_updater.cached_installer_path(USER_DATA_DIR, manifest) or ""
        dlg = desktop_updater.UpdateAvailableDialog(
            local_version=APP_VERSION,
            manifest=manifest,
            parent=self,
            lang_zh=self._lang == LANG_ZH,
            allow_snooze=True,
            installer_ready_path=cached,
        )
        self._update_available_dlg = dlg

        def _clear_dlg(*_args) -> None:
            if self._update_available_dlg is dlg:
                self._update_available_dlg = None
            # If user closed without choosing download, release busy unless download started.
            if self._update_progress_dlg is None:
                self._update_busy = False

        def _on_download() -> None:
            self._update_busy = True
            self._start_update_download(manifest)

        def _on_install() -> None:
            path = cached or desktop_updater.cached_installer_path(USER_DATA_DIR, manifest) or ""
            self._update_installer_path = path
            self._launch_update_installer(path, quit_after=not platform_paths.is_macos())

        def _on_later() -> None:
            self._update_busy = False

        def _on_snooze() -> None:
            if not manifest.force_update:
                self._settings.setValue("update/snooze_version", str(manifest.version).strip())
            self._update_busy = False

        dlg.download_requested.connect(_on_download)
        dlg.install_requested.connect(_on_install)
        dlg.later_requested.connect(_on_later)
        dlg.snooze_requested.connect(_on_snooze)
        dlg.finished.connect(_clear_dlg)
        self._update_busy = False  # dialog is interactive; allow reopen of same dialog
        dlg.open()

    def _start_update_download(self, manifest: desktop_updater.UpdateManifest) -> None:
        channel = manifest.channel or self._update_channel()
        dest = desktop_updater.installer_dest_path(USER_DATA_DIR, manifest)
        notes = manifest.notes_for_lang(self._lang == LANG_ZH)

        # Reuse verified local Setup — no network re-download.
        cached = desktop_updater.cached_installer_path(USER_DATA_DIR, manifest)
        if cached:
            self._update_installer_path = cached
            self._update_busy = False
            if platform_paths.is_macos():
                self._confirm_and_launch_update_installer(
                    cached, version=str(manifest.version or ""), from_cache=True
                )
            else:
                self._launch_update_installer(cached, quit_after=True)
            return

        dlg = desktop_updater.UpdateProgressDialog(
            title=self._t("下载更新", "Download Update"),
            subtitle=self._t(
                f"正在下载 {manifest.version}（通道：{channel}）…",
                f"Downloading {manifest.version} (channel: {channel})…",
            ),
            notes=notes[:200] + ("…" if len(notes) > 200 else ""),
            parent=self,
            lang_zh=self._lang == LANG_ZH,
        )
        self._update_progress_dlg = dlg
        self._update_installer_path = dest
        self._update_busy = True

        thread = QtCore.QThread(self)
        worker = desktop_updater.DownloadWorker(
            manifest.download_url,
            dest,
            expected_sha256=manifest.sha256,
            expected_size=manifest.size,
            user_agent=f"UAVRC-EMMC-Tool/{APP_VERSION}",
        )
        worker.moveToThread(thread)
        self._update_dl_thread = thread
        self._update_dl_worker = worker

        def _cleanup_dl() -> None:
            self._update_dl_worker = None
            if self._update_dl_thread is not None:
                self._update_dl_thread.deleteLater()
                self._update_dl_thread = None

        def _bridge_prog(done: int, total: int) -> None:
            self._update_dl_progress.emit(int(done), int(total))

        def _bridge_ok(path: str, sha: str) -> None:
            self._update_dl_finished.emit(path, sha)
            thread.quit()

        def _bridge_err(err: str) -> None:
            self._update_dl_failed.emit(err)
            thread.quit()

        worker.progress.connect(_bridge_prog)
        worker.finished.connect(_bridge_ok)
        worker.failed.connect(_bridge_err)
        worker.failed.connect(worker.deleteLater)
        worker.finished.connect(worker.deleteLater)
        thread.finished.connect(_cleanup_dl)
        dlg.cancel_requested.connect(self._on_update_dl_cancel)
        dlg.install_requested.connect(self._on_update_dl_install)
        dlg.open_folder_requested.connect(self._on_update_dl_open_folder)
        dlg.finished.connect(self._on_update_progress_dlg_closed)
        thread.started.connect(worker.run)
        dlg.show()
        thread.start()

    @QtCore.Slot(int, int)
    def _on_update_dl_progress(self, done: int, total: int) -> None:
        if self._update_progress_dlg is not None:
            self._update_progress_dlg.set_progress(done, total)

    @QtCore.Slot(str, str)
    def _on_update_dl_finished(self, path: str, _sha: str) -> None:
        self._update_busy = False
        self._update_installer_path = path
        # Clear snooze for this version after successful download
        snooze = str(self._settings.value("update/snooze_version", "") or "").strip()
        if self._update_pending_manifest and snooze == str(self._update_pending_manifest.version).strip():
            self._settings.setValue("update/snooze_version", "")
        if self._update_progress_dlg is not None:
            self._update_progress_dlg.mark_finished(path)
        ver = ""
        if self._update_pending_manifest is not None:
            ver = str(self._update_pending_manifest.version or "")
        self._confirm_and_launch_update_installer(path, version=ver, from_cache=False)

    @QtCore.Slot(str)
    def _on_update_dl_failed(self, err: str) -> None:
        self._update_busy = False
        if self._update_progress_dlg is not None:
            self._update_progress_dlg.mark_failed(err)
        else:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("下载更新", "Download Update"),
                self._t(f"下载失败：{err}", f"Download failed: {err}"),
            )

    @QtCore.Slot()
    def _on_update_dl_cancel(self) -> None:
        if self._update_dl_worker is not None:
            self._update_dl_worker.request_cancel()
        if self._update_progress_dlg is not None and not self._update_progress_dlg.btn_install.isEnabled():
            self._update_progress_dlg.lb_status.setText(self._t("正在取消…", "Cancelling…"))

    @QtCore.Slot()
    def _on_update_dl_install(self) -> None:
        self._launch_update_installer(self._update_installer_path, quit_after=not platform_paths.is_macos())

    @QtCore.Slot()
    def _on_update_dl_open_folder(self) -> None:
        path = self._update_installer_path
        if platform_paths.is_macos() and path and os.path.isfile(path):
            QtCore.QProcess.startDetached("open", ["-R", os.path.abspath(path)])
            return
        folder = os.path.dirname(os.path.abspath(path)) if path else desktop_updater.updates_dir(USER_DATA_DIR)
        QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder or "."))

    @QtCore.Slot()
    def _on_update_progress_dlg_closed(self) -> None:
        self._update_progress_dlg = None
        if self._update_dl_thread is None:
            self._update_busy = False

    def _confirm_and_launch_update_installer(
        self,
        path: str,
        *,
        version: str = "",
        from_cache: bool = False,
    ) -> None:
        p = (path or "").strip()
        if not p or not os.path.isfile(p):
            QtWidgets.QMessageBox.warning(
                self,
                self._t("安装更新", "Install Update"),
                self._t("安装包不存在或尚未下载完成。", "Installer file is missing or not ready."),
            )
            return
        dlg = desktop_updater.InstallConfirmDialog(
            path=p,
            version=version,
            parent=self,
            lang_zh=self._lang == LANG_ZH,
            from_cache=from_cache,
        )

        def _go() -> None:
            self._launch_update_installer(p, quit_after=not platform_paths.is_macos())

        dlg.install_requested.connect(_go)
        dlg.open()

    def _launch_update_installer(self, path: str, *, quit_after: bool = True) -> None:
        p = (path or "").strip()
        if not p or not os.path.isfile(p):
            QtWidgets.QMessageBox.warning(
                self,
                self._t("安装更新", "Install Update"),
                self._t("安装包不存在或尚未下载完成。", "Installer file is missing or not ready."),
            )
            return
        lower = p.lower()
        mac_image = platform_paths.is_macos() and lower.endswith((".dmg", ".pkg", ".app"))
        if mac_image:
            ok = QtCore.QProcess.startDetached("open", [p], os.path.dirname(p) or None)
            QtCore.QProcess.startDetached("open", ["-R", os.path.abspath(p)])
        elif platform_paths.is_macos():
            ok = QtCore.QProcess.startDetached("open", [p], os.path.dirname(p) or None)
        else:
            ok = QtCore.QProcess.startDetached(p, [], os.path.dirname(p) or None)
        if not ok:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("安装更新", "Install Update"),
                self._t(f"无法启动安装程序：\n{p}", f"Failed to launch installer:\n{p}"),
            )
            return
        if mac_image:
            extra = ""
            if desktop_updater.macos_installed_app_exists():
                extra = self._t(
                    "\n\n检测到「应用程序」中已有本应用。请将新版本拖入「应用程序」替换旧包；替换完成后再关闭本窗口。",
                    "\n\nAn existing copy was found in Applications. Drag the new app there to replace it, then quit this window.",
                )
            QtWidgets.QMessageBox.information(
                self,
                self._t("打开磁盘映像", "Open Disk Image"),
                self._t(
                    "已打开磁盘映像（并在访达中显示）。请将应用拖入「应用程序」完成更新；完成前请保持本窗口打开。",
                    "The disk image is open (and shown in Finder). Drag the app into Applications to finish updating; keep this window open until then.",
                )
                + extra,
            )
            self.statusBar().showMessage(
                self._t("已打开磁盘映像，请拖入应用程序完成更新。", "Disk image opened. Drag into Applications to finish."),
                8000,
            )
            return
        self.statusBar().showMessage(
            self._t("已启动安装程序，即将关闭本客户端…", "Installer launched; closing this app…"),
            5000,
        )
        if quit_after:
            app = QtWidgets.QApplication.instance()
            if app is not None:
                QtCore.QTimer.singleShot(600, app.quit)

    @QtCore.Slot()
    def on_gl3224_upgrade(self):
        if not _WINDOWS_ONLY_ADDONS:
            QtWidgets.QMessageBox.information(
                self,
                self._t("EMMC U3 PLUS", "EMMC U3 PLUS"),
                self._t(
                    "固件升级功能仅支持 Windows（依赖厂商 FWUpgradeTool / ustor.dll）。\n"
                    "若读卡器已在 macOS 上以 Mass Storage 枚举，请在顶栏选择磁盘后进行 GPT 分析与读写。\n"
                    "详见 docs/MAC_CLIENT.md。",
                    "Firmware upgrade is Windows-only (vendor FWUpgradeTool / ustor.dll).\n"
                    "If the reader enumerates as Mass Storage on macOS, select it in the top bar "
                    "for GPT analysis and R/W.\nSee docs/MAC_CLIENT.md.",
                ),
            )
            return
        try:
            self._open_gl3224_upgrade_dialog()
        except Exception as e:
            traceback.print_exc()
            QtWidgets.QMessageBox.critical(
                self,
                self._t("EMMC U3 PLUS", "EMMC U3 PLUS"),
                self._t(
                    f"无法打开升级对话框：\n{e}",
                    f"Failed to open upgrade dialog:\n{e}",
                ),
            )

    def _open_gl3224_upgrade_dialog(self) -> None:
        host = self
        repo_root = _gl3224_bridge_root()
        vendor_src = _gl3224_find_vendor_source()
        vendor_dir = _gl3224_materialize_vendor_dir(vendor_src) if vendor_src else None
        bridge_exe = os.path.join(repo_root, "dist", "gl3224_bridge_x86.exe")
        vendor_exe = os.path.join(vendor_dir, "FWUpgradeTool.exe") if vendor_dir else ""
        ps1_detect = os.path.join(repo_root, "tools", "run_gl3224_bridge_x86.ps1")
        if getattr(sys, "frozen", False):
            detect_cmd = [
                "powershell",
                "-NoProfile",
                "-ExecutionPolicy",
                "Bypass",
                "-File",
                ps1_detect,
                "gl3224-detect",
            ]
        else:
            detect_cmd = [
                sys.executable,
                os.path.join(repo_root, "tools", "gl3224_bridge_x86.py"),
                "--repo-root",
                repo_root,
                "gl3224-detect",
            ]

        class GL3224UpgradeDialog(QtWidgets.QDialog):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.setObjectName("EmmcU3PlusDialog")
                self.setWindowTitle(host._t("EMMC U3 PLUS 固件升级", "EMMC U3 PLUS Firmware Upgrade"))
                self.setMinimumSize(720, 520)
                self.resize(780, 560)
                self.setStyleSheet(EMMC_U3_DIALOG_QSS)
                self._repo_root = repo_root
                self._vendor_dir = vendor_dir
                self._cfg_dir = os.path.join(vendor_dir, "Config") if vendor_dir else ""
                self._bridge_exe = bridge_exe
                self._vendor_exe = vendor_exe
                self._detect_cmd = detect_cmd
                self._default_fw_bin = "1209.bin"
                self._remote_manifest_item: Optional[Dict[str, Any]] = None
                self._pkg_busy = False
                self._probe_busy = False
                self._detect_summary = ""
                self._preflight_summary = ""

                self.lb_status = QtWidgets.QLabel("")
                self.lb_status.setWordWrap(True)
                self.lb_status.setObjectName("SecondaryLabel")

                self.progress = QtWidgets.QProgressBar()
                self.progress.setRange(0, 100)
                self.progress.setValue(0)

                self.combo_bin = QtWidgets.QComboBox()
                self.combo_bin.setMinimumWidth(260)
                self._populating_bins = False

                self.txt = QtWidgets.QPlainTextEdit()
                self.txt.setReadOnly(True)
                self.txt.setMaximumBlockCount(3000)

                self.btn_detect = QtWidgets.QPushButton(host._t("重新检测并匹配", "Re-detect"))
                self.btn_detect.setObjectName("ghostBtn")
                self.btn_validate = QtWidgets.QPushButton(host._t("校验固件包（dry-run）", "Validate firmware (dry-run)"))
                self.btn_validate.setObjectName("ghostBtn")
                self.btn_preflight = QtWidgets.QPushButton(host._t("预检（设备+固件）", "Preflight"))
                self.btn_preflight.setObjectName("ghostBtn")
                self.btn_copy = QtWidgets.QPushButton(host._t("复制结果", "Copy Result"))
                self.btn_copy.setObjectName("ghostBtn")
                self.btn_open_vendor = QtWidgets.QPushButton(host._t("打开厂商升级工具", "Open Vendor Tool"))
                self.btn_open_vendor.setObjectName("ghostBtn")
                self.btn_upgrade = QtWidgets.QPushButton(host._t("开始升级（厂商工具）", "Start Upgrade (Vendor)"))
                self.btn_upgrade.setObjectName("EmmcU3PrimaryButton")
                self.btn_upgrade.setEnabled(False)
                self.btn_pkg_dl = QtWidgets.QPushButton(host._t("下载并安装", "Download & Install"))
                self.btn_pkg_dl.setObjectName("ghostBtn")
                self.btn_pkg_un = QtWidgets.QPushButton(host._t("卸载本地包", "Uninstall Local Package"))
                self.btn_pkg_un.setObjectName("ghostBtn")
                self.cb_native_flash = QtWidgets.QCheckBox(
                    host._t(
                        "高级：自研刷写（直连 ustor.dll，绕过厂商 EXE；高风险，可能变砖）",
                        "Advanced: native ustor flash (bypasses vendor EXE; high risk)",
                    )
                )
                self.cb_native_flash.setChecked(False)
                self.btn_upgrade_native = QtWidgets.QPushButton(host._t("开始升级（自研 ustor）", "Start Upgrade (ustor)"))
                self.btn_upgrade_native.setObjectName("ghostBtn")
                self.btn_upgrade_native.setEnabled(False)
                self.btn_upgrade_native.setToolTip(
                    host._t(
                        "需先预检通过，并勾选上方选项。将调用 UstorEraseExternalROM + UstorWriteExternalROM。",
                        "Requires successful preflight and the checkbox above.",
                )
                )
                self._gb_native_adv = QtWidgets.QGroupBox(host._t("自研刷写高级参数", "Native flash advanced"))
                self._gb_native_adv.setEnabled(False)
                self.spin_native_chunk = QtWidgets.QSpinBox()
                self.spin_native_chunk.setRange(256, 65536)
                self.spin_native_chunk.setSingleStep(256)
                self.spin_native_chunk.setValue(4096)
                self.cb_native_erase = QtWidgets.QCheckBox(host._t("刷写前擦除外部 ROM（UstorEraseExternalROM）", "Erase external ROM before write"))
                self.cb_native_erase.setChecked(True)
                self.cb_native_prep_boot = QtWidgets.QCheckBox(host._t("调用 UstorStartBootCode（遇 EEP 校验报错时可取消勾选）", "Call UstorStartBootCode"))
                self.cb_native_prep_boot.setChecked(True)
                self.cb_native_continue_erase = QtWidgets.QCheckBox(
                    host._t("擦除返回失败仍继续写入（--continue-on-erase-fail，高风险）", "Continue on erase fail (risky)")
                )
                self.cb_native_continue_erase.setChecked(False)
                self.cb_native_allow_verify_fail = QtWidgets.QCheckBox(
                    host._t("读回不一致仍退出码 0（--allow-verify-fail，用于实机观察）", "Allow verify fail (exit 0)")
                )
                self.cb_native_allow_verify_fail.setChecked(False)
                self.cb_native_verify = QtWidgets.QCheckBox(host._t("刷写后读回校验（--verify）", "Verify after write"))
                self.cb_native_verify.setChecked(True)
                _adv_form = QtWidgets.QFormLayout()
                _adv_form.addRow(host._t("块大小 (bytes)：", "Chunk size (bytes):"), self.spin_native_chunk)
                _adv_form.addRow(self.cb_native_erase)
                _adv_form.addRow(self.cb_native_prep_boot)
                _adv_form.addRow(self.cb_native_continue_erase)
                _adv_form.addRow(self.cb_native_allow_verify_fail)
                _adv_form.addRow(self.cb_native_verify)
                self._gb_native_adv.setLayout(_adv_form)
                self._preflight_data = {}
                self._gl3224_require_preflight_again = True
                self._native_proc = None
                self._native_out_buf = b""
                self._native_last_done = {}
                self._vendor_proc = None
                self._vendor_poll_timer = QtCore.QTimer(self)
                self._vendor_poll_timer.setInterval(200)
                self._vendor_poll_timer.timeout.connect(self._poll_vendor_progress)
                self._vendor_pid = 0
                self._vendor_progress_hwnd = 0
                self._vendor_progress_range = (0, 100)
                self._vendor_progress_pct = 0
                self._vendor_progress_100_since_ms = 0
                self._vendor_watch_timer = QtCore.QTimer(self)
                self._vendor_watch_timer.setInterval(500)
                self._vendor_watch_timer.timeout.connect(self._watch_vendor_liveness)

                self.btn_finalize = QtWidgets.QPushButton(host._t("结束并复检", "Finalize & recheck"))
                self.btn_finalize.setObjectName("ghostBtn")
                self.btn_finalize.setEnabled(False)

                self._dno_path = os.path.join(self._cfg_dir, "UpgradeTool.dno") if self._cfg_dir else ""
                self._dno_original_text = None
                self._ps1_bridge = os.path.join(self._repo_root, "tools", "run_gl3224_bridge_x86.ps1")
                self._upgrade_assets_ready = False
                self.le_vendor_path = QtWidgets.QLineEdit(self._vendor_dir or "")
                self.le_vendor_path.setReadOnly(True)

                def _make_status_row(kind: str, title: str):
                    row = QtWidgets.QFrame()
                    row.setObjectName("EmmcU3StatusRow")
                    lay = QtWidgets.QHBoxLayout(row)
                    lay.setContentsMargins(12, 10, 12, 10)
                    lay.setSpacing(12)
                    ic = QtWidgets.QLabel()
                    ic.setFixedSize(32, 32)
                    ic.setAlignment(QtCore.Qt.AlignCenter)
                    text_col = QtWidgets.QVBoxLayout()
                    text_col.setContentsMargins(0, 0, 0, 0)
                    text_col.setSpacing(2)
                    lb_title = QtWidgets.QLabel(title)
                    lb_title.setObjectName("EmmcU3StatusTitle")
                    lb_tone = QtWidgets.QLabel("")
                    lb_tone.setObjectName("EmmcU3StatusToneMute")
                    lb_desc = QtWidgets.QLabel("")
                    lb_desc.setObjectName("EmmcU3StatusDesc")
                    lb_desc.setWordWrap(True)
                    text_col.addWidget(lb_title)
                    text_col.addWidget(lb_tone)
                    text_col.addWidget(lb_desc)
                    lay.addWidget(ic, 0, QtCore.Qt.AlignTop)
                    lay.addLayout(text_col, 1)
                    return row, ic, lb_tone, lb_desc, kind

                accent = QtWidgets.QFrame()
                accent.setObjectName("EmmcU3AccentBar")
                u3_ico = _gl3224_load_icon()
                if not u3_ico.isNull():
                    self.setWindowIcon(u3_ico)
                title = QtWidgets.QLabel("EMMC U3 PLUS")
                title.setObjectName("EmmcU3TitleLabel")
                sub = QtWidgets.QLabel(
                    host._t(
                        "读卡器固件升级 · 主路径打开厂商工具；完整包按需下载",
                        "Reader firmware upgrade · primary path opens vendor tool; package on demand",
                    )
                )
                sub.setObjectName("SecondaryLabel")
                sub.setWordWrap(True)
                title_col = QtWidgets.QVBoxLayout()
                title_col.setSpacing(2)
                title_col.setContentsMargins(0, 0, 0, 0)
                title_col.addWidget(title)
                title_col.addWidget(sub)
                title_row = QtWidgets.QHBoxLayout()
                title_row.setSpacing(10)
                ic_lbl = QtWidgets.QLabel()
                if not u3_ico.isNull():
                    ic_lbl.setPixmap(u3_ico.pixmap(28, 28))
                title_row.addWidget(ic_lbl, 0, QtCore.Qt.AlignTop)
                title_row.addLayout(title_col, 1)

                tabs = QtWidgets.QTabWidget()
                tabs.setObjectName("EmmcU3Tabs")

                page_status = QtWidgets.QWidget()
                st_lay = QtWidgets.QVBoxLayout(page_status)
                st_lay.setContentsMargins(16, 16, 16, 16)
                st_lay.setSpacing(10)
                self._st_pkg = _make_status_row("addon", host._t("拓展包", "Addon package"))
                self._st_device = _make_status_row("device", host._t("设备探测", "Device probe"))
                self._st_preflight = _make_status_row("driver", host._t("预检", "Preflight"))
                st_lay.addWidget(self._st_pkg[0])
                st_lay.addWidget(self._st_device[0])
                st_lay.addWidget(self._st_preflight[0])
                self._pkg_progress = QtWidgets.QProgressBar()
                self._pkg_progress.setRange(0, 100)
                self._pkg_progress.setValue(0)
                self._pkg_progress.setVisible(False)
                st_lay.addWidget(self._pkg_progress)
                st_lay.addWidget(self.lb_status)
                st_lay.addWidget(self.progress)
                row_st = QtWidgets.QHBoxLayout()
                row_st.addWidget(self.btn_pkg_dl)
                row_st.addWidget(self.btn_pkg_un)
                row_st.addWidget(self.btn_detect)
                row_st.addWidget(self.btn_preflight)
                row_st.addStretch(1)
                st_lay.addLayout(row_st)
                st_lay.addStretch(1)

                page_fw = QtWidgets.QWidget()
                fw_lay = QtWidgets.QVBoxLayout(page_fw)
                fw_lay.setContentsMargins(16, 16, 16, 16)
                fw_lay.setSpacing(10)
                form = QtWidgets.QFormLayout()
                form.addRow(host._t("推荐固件包：", "Recommended firmware:"), self.combo_bin)
                fw_lay.addLayout(form)
                fw_tip = QtWidgets.QLabel(
                    host._t(
                        "选择后会同步 Config/UpgradeTool.dno 的 FWVersion，供厂商工具读取。",
                        "Selection syncs Config/UpgradeTool.dno FWVersion for the vendor tool.",
                    )
                )
                fw_tip.setObjectName("SecondaryLabel")
                fw_tip.setWordWrap(True)
                fw_lay.addWidget(fw_tip)
                row_fw = QtWidgets.QHBoxLayout()
                row_fw.addWidget(self.btn_validate)
                row_fw.addWidget(self.btn_copy)
                row_fw.addStretch(1)
                fw_lay.addLayout(row_fw)
                fw_lay.addWidget(self.txt, 1)

                page_up = QtWidgets.QWidget()
                up_lay = QtWidgets.QVBoxLayout(page_up)
                up_lay.setContentsMargins(16, 16, 16, 16)
                up_lay.setSpacing(10)
                up_tip = QtWidgets.QLabel(
                    host._t(
                        "「开始升级（厂商工具）」在拓展包就绪后即可使用（不必等检测/预检）。写入 dno 后启动 FWUpgradeTool，并监控进度与复检；检测/预检仅作状态参考。",
                        "Start Upgrade (Vendor) is available once the package is ready (no need to wait for detect/preflight). Writes dno, launches FWUpgradeTool, monitors progress; detect/preflight are advisory.",
                    )
                )
                up_tip.setWordWrap(True)
                up_tip.setObjectName("SecondaryLabel")
                up_lay.addWidget(up_tip)
                form_up = QtWidgets.QFormLayout()
                form_up.addRow(host._t("拓展路径", "Addon path"), self.le_vendor_path)
                up_lay.addLayout(form_up)
                row_up = QtWidgets.QHBoxLayout()
                row_up.addWidget(self.btn_open_vendor)
                row_up.addWidget(self.btn_finalize)
                row_up.addStretch(1)
                up_lay.addLayout(row_up)
                up_lay.addWidget(self.cb_native_flash)
                up_lay.addWidget(self._gb_native_adv)
                up_lay.addWidget(self.btn_upgrade_native, 0, QtCore.Qt.AlignLeft)
                up_lay.addStretch(1)

                tabs.addTab(page_status, host._t("状态", "Status"))
                tabs.addTab(page_fw, host._t("固件", "Firmware"))
                tabs.addTab(page_up, host._t("升级", "Upgrade"))

                btn_close = QtWidgets.QPushButton(host._t("关闭", "Close"))
                btn_close.setObjectName("ghostBtn")
                footer = QtWidgets.QHBoxLayout()
                footer.addStretch(1)
                footer.addWidget(btn_close)
                footer.addWidget(self.btn_upgrade)

                layout = QtWidgets.QVBoxLayout(self)
                layout.setContentsMargins(16, 12, 16, 12)
                layout.setSpacing(12)
                layout.addWidget(accent)
                layout.addLayout(title_row)
                layout.addWidget(tabs, 1)
                layout.addLayout(footer)

                self.btn_detect.clicked.connect(self.run_detect)
                self.btn_validate.clicked.connect(self.validate_selected_bin)
                self.btn_preflight.clicked.connect(self.run_preflight)
                self.btn_copy.clicked.connect(self.copy_result)
                self.btn_open_vendor.clicked.connect(self.open_vendor_tool)
                self.btn_upgrade.clicked.connect(self.start_upgrade_guided)
                self.btn_upgrade_native.clicked.connect(self.start_native_flash)
                self.btn_finalize.clicked.connect(self._finalize_vendor_and_postcheck)
                self.btn_pkg_dl.clicked.connect(self._download_install_pkg)
                self.btn_pkg_un.clicked.connect(self._uninstall_local_pkg)
                btn_close.clicked.connect(self.accept)
                self.combo_bin.currentIndexChanged.connect(self._on_bin_changed)
                self.cb_native_flash.toggled.connect(self._refresh_gl3224_upgrade_buttons)
                self.cb_native_flash.toggled.connect(self._gb_native_adv.setEnabled)
                self._upgrade_assets_ready = self._check_upgrade_assets(verbose=True)
                self._fill_combo_bins(self._list_local_bins(), preferred=self._default_fw_bin)
                self._apply_pkg_buttons()
                self._refresh_status_cards()
                # Vendor upgrade CTA: enable as soon as package assets exist (do not wait for detect/preflight).
                self._refresh_gl3224_upgrade_buttons()
                QtCore.QTimer.singleShot(80, self._refresh_pkg_status)
                if self._upgrade_assets_ready:
                    QtCore.QTimer.singleShot(200, self.run_detect)

            def closeEvent(self, event):
                try:
                    self._restore_upgrade_tool_dno()
                except Exception:
                    pass
                return super().closeEvent(event)

            def _env(self) -> Dict[str, str]:
                return _gl3224_subprocess_env(self._vendor_dir)

            def _reload_vendor_paths(self) -> None:
                src = _gl3224_find_vendor_source()
                self._vendor_dir = _gl3224_materialize_vendor_dir(src) if src else None
                self._cfg_dir = os.path.join(self._vendor_dir, "Config") if self._vendor_dir else ""
                self._vendor_exe = os.path.join(self._vendor_dir, "FWUpgradeTool.exe") if self._vendor_dir else ""
                self._dno_path = os.path.join(self._cfg_dir, "UpgradeTool.dno") if self._cfg_dir else ""
                self.le_vendor_path.setText(self._vendor_dir or "")

            def _set_status_row(self, row_tuple, *, state: str, tone: str, desc: str) -> None:
                _frame, ic, lb_tone, lb_desc, kind = row_tuple
                ic.setPixmap(mipi_status_icon(kind, state, size=28).pixmap(28, 28))
                lb_tone.setText(tone)
                if state == "ok":
                    tone_obj = "EmmcU3StatusToneOk"
                elif state == "warn":
                    tone_obj = "EmmcU3StatusToneWarn"
                elif state in ("error", "offline"):
                    tone_obj = "EmmcU3StatusToneBad"
                else:
                    tone_obj = "EmmcU3StatusToneMute"
                lb_tone.setObjectName(tone_obj)
                lb_tone.style().unpolish(lb_tone)
                lb_tone.style().polish(lb_tone)
                lb_desc.setText(desc)

            def _refresh_status_cards(self) -> None:
                code, ver = desktop_addons_client.package_status(
                    USER_DATA_DIR,
                    GL3224_ADDON_ID,
                    local_full_root=self._vendor_dir,
                    remote=self._remote_manifest_item,
                    exe="FWUpgradeTool.exe",
                )
                remote_ver = str((self._remote_manifest_item or {}).get("version") or "").strip()
                if code == "ready":
                    self._set_status_row(
                        self._st_pkg,
                        state="ok",
                        tone=host._t("已就绪", "Ready"),
                        desc=host._t(f"本地 v{ver}", f"Local v{ver}"),
                    )
                elif code == "update_available":
                    self._set_status_row(
                        self._st_pkg,
                        state="warn",
                        tone=host._t("可更新", "Update available"),
                        desc=host._t(f"本地 v{ver} → 清单 v{remote_ver}", f"Local v{ver} → manifest v{remote_ver}"),
                    )
                elif code == "local_dev":
                    self._set_status_row(
                        self._st_pkg,
                        state="ok",
                        tone=host._t("已就绪（本地）", "Ready (local)"),
                        desc=self._vendor_dir or "",
                    )
                else:
                    self._set_status_row(
                        self._st_pkg,
                        state="offline",
                        tone=host._t("未就绪", "Not ready"),
                        desc=host._t(
                            "未找到内置或已下载的拓展包",
                            "Bundled or downloaded package not found",
                        ),
                    )
                if self._detect_summary:
                    ok = "未检测" not in self._detect_summary and "失败" not in self._detect_summary
                    self._set_status_row(
                        self._st_device,
                        state="ok" if ok else "warn",
                        tone=host._t("已探测", "Probed") if ok else host._t("注意", "Notice"),
                        desc=self._detect_summary,
                    )
                else:
                    self._set_status_row(
                        self._st_device,
                        state="unknown",
                        tone=host._t("未探测", "Not probed"),
                        desc=host._t("点击「重新检测并匹配」", "Click Re-detect"),
                    )
                if bool((self._preflight_data or {}).get("ready")):
                    self._set_status_row(
                        self._st_preflight,
                        state="ok",
                        tone=host._t("通过", "Passed"),
                        desc=self._preflight_summary or host._t("设备与固件预检通过", "Device and firmware preflight OK"),
                    )
                elif self._preflight_summary:
                    self._set_status_row(
                        self._st_preflight,
                        state="warn",
                        tone=host._t("未通过", "Failed"),
                        desc=self._preflight_summary,
                    )
                else:
                    self._set_status_row(
                        self._st_preflight,
                        state="unknown",
                        tone=host._t("未预检", "Not run"),
                        desc=host._t(
                            "可选：自研刷写前建议预检；厂商升级不依赖预检",
                            "Optional: recommended before native flash; not required for vendor upgrade",
                        ),
                    )

            def _apply_pkg_buttons(self) -> None:
                code, _ver = desktop_addons_client.package_status(
                    USER_DATA_DIR,
                    GL3224_ADDON_ID,
                    local_full_root=self._vendor_dir,
                    remote=self._remote_manifest_item,
                    exe="FWUpgradeTool.exe",
                )
                if code == "update_available":
                    self.btn_pkg_dl.setText(host._t("下载更新", "Download Update"))
                elif code in ("ready", "local_dev"):
                    self.btn_pkg_dl.setText(host._t("从清单重装/更新", "Reinstall/Update from Manifest"))
                else:
                    self.btn_pkg_dl.setText(host._t("下载并安装", "Download & Install"))
                self.btn_pkg_dl.setEnabled(not self._pkg_busy)
                has_user = bool(desktop_addons_client.get_installed(USER_DATA_DIR, GL3224_ADDON_ID))
                self.btn_pkg_un.setEnabled(has_user and not self._pkg_busy)

            def _refresh_pkg_status(self) -> None:
                if self._pkg_busy:
                    return
                try:
                    items = desktop_addons_client.fetch_manifest(host._api_base(), timeout=12)
                    self._remote_manifest_item = desktop_addons_client.find_manifest_item(items, GL3224_ADDON_ID)
                except Exception as e:
                    self._append(host._t(f"[信息] 拓展清单暂不可用：{e}", f"[info] Addon manifest unavailable: {e}"))
                self._refresh_status_cards()
                self._apply_pkg_buttons()
                host._apply_emmc_u3_menu_status()

            def _download_install_pkg(self) -> None:
                if self._pkg_busy:
                    return
                self._pkg_busy = True
                self._apply_pkg_buttons()
                self._pkg_progress.setVisible(True)
                self._pkg_progress.setValue(0)
                try:
                    if not self._remote_manifest_item:
                        items = desktop_addons_client.fetch_manifest(host._api_base(), timeout=12)
                        self._remote_manifest_item = desktop_addons_client.find_manifest_item(items, GL3224_ADDON_ID)
                    item = self._remote_manifest_item
                    if not item:
                        raise RuntimeError(
                            host._t(
                                "公开清单中没有 gl3224_upgrade，请稍后重试或联系管理员上传。",
                                "gl3224_upgrade missing from public manifest.",
                            )
                        )

                    def _prog(done: int, total: int) -> None:
                        if total and total > 0:
                            self._pkg_progress.setValue(max(0, min(100, int(done * 100 / total))))
                        else:
                            self._pkg_progress.setRange(0, 0)
                        QtWidgets.QApplication.processEvents()

                    rec = desktop_addons_client.install_from_manifest_item(
                        USER_DATA_DIR, item, cache_dir=CACHE_DIR, progress=_prog
                    )
                    self._pkg_progress.setRange(0, 100)
                    self._pkg_progress.setValue(100)
                    self._reload_vendor_paths()
                    self._upgrade_assets_ready = self._check_upgrade_assets(verbose=True)
                    self._fill_combo_bins(self._list_local_bins(), preferred=self._default_fw_bin)
                    host.append_log(
                        host._t(
                            f"[EMMC U3 PLUS] 拓展包已安装：{rec.get('path')} v{rec.get('version')}",
                            f"[EMMC U3 PLUS] Addon installed: {rec.get('path')} v{rec.get('version')}",
                        )
                    )
                    QtWidgets.QMessageBox.information(
                        self,
                        host._t("完成", "Done"),
                        host._t(
                            f"已下载并校验安装 EMMC U3 PLUS v{rec.get('version')}。",
                            f"Downloaded and verified EMMC U3 PLUS v{rec.get('version')}.",
                        ),
                    )
                    if self._upgrade_assets_ready:
                        self.run_detect()
                except Exception as e:
                    QtWidgets.QMessageBox.warning(self, host._t("下载失败", "Download failed"), str(e))
                finally:
                    self._pkg_busy = False
                    self._pkg_progress.setVisible(False)
                    self._pkg_progress.setRange(0, 100)
                    self._refresh_pkg_status()
                    self._refresh_gl3224_upgrade_buttons()

            def _uninstall_local_pkg(self) -> None:
                if self._pkg_busy:
                    return
                if not desktop_addons_client.get_installed(USER_DATA_DIR, GL3224_ADDON_ID):
                    QtWidgets.QMessageBox.information(
                        self,
                        host._t("提示", "Notice"),
                        host._t("没有按需下载的本地包可卸载。", "No on-demand local package to uninstall."),
                    )
                    return
                reply = QtWidgets.QMessageBox.question(
                    self,
                    host._t("卸载本地包", "Uninstall Local Package"),
                    host._t(
                        "将删除用户目录下的完整拓展包。是否继续？",
                        "This removes the full package under the user data dir. Continue?",
                    ),
                )
                if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                    return
                try:
                    self._restore_upgrade_tool_dno()
                    desktop_addons_client.uninstall_local(USER_DATA_DIR, GL3224_ADDON_ID)
                    vdir = os.path.join(USER_DATA_DIR, "vendor", GL3224_VENDOR_DIRNAME)
                    if os.path.isdir(vdir):
                        shutil.rmtree(vdir, ignore_errors=True)
                except Exception as e:
                    QtWidgets.QMessageBox.warning(self, host._t("卸载失败", "Uninstall failed"), str(e))
                    return
                self._reload_vendor_paths()
                self._upgrade_assets_ready = self._check_upgrade_assets(verbose=True)
                self._fill_combo_bins(self._list_local_bins(), preferred=self._default_fw_bin)
                self._preflight_data = {}
                self._detect_summary = ""
                self._preflight_summary = ""
                self._refresh_pkg_status()
                self._refresh_gl3224_upgrade_buttons()

            def _list_local_bins(self) -> List[str]:
                names: set[str] = set()
                if self._vendor_dir:
                    names.update(_gl3224_list_config_bins(self._vendor_dir))
                if self._cfg_dir and os.path.isdir(self._cfg_dir):
                    for name in os.listdir(self._cfg_dir):
                        if name.lower().endswith(".bin") and os.path.isfile(os.path.join(self._cfg_dir, name)):
                            names.add(name)
                return sorted(names, key=lambda s: s.lower())

            def _fill_combo_bins(self, bins: List[str], *, preferred: str | None = None) -> None:
                bins = [str(b) for b in (bins or []) if str(b).strip()]
                if not bins:
                    bins = self._list_local_bins()
                self._populating_bins = True
                try:
                    self.combo_bin.clear()
                    for b in bins:
                        self.combo_bin.addItem(b, b)
                finally:
                    self._populating_bins = False
                pick = ""
                if preferred and self.combo_bin.findData(preferred) >= 0:
                    pick = preferred
                elif self.combo_bin.findData(self._default_fw_bin) >= 0:
                    pick = self._default_fw_bin
                elif self.combo_bin.count() > 0:
                    pick = str(self.combo_bin.itemData(0) or self.combo_bin.itemText(0) or "")
                if pick:
                    idx = self.combo_bin.findData(pick)
                    if idx >= 0:
                        self.combo_bin.setCurrentIndex(idx)
                        self._on_bin_changed()

            def _append(self, s: str):
                cur = self.txt.toPlainText()
                if cur:
                    self.txt.setPlainText(cur + "\n" + s)
                else:
                    self.txt.setPlainText(s)
                self.txt.verticalScrollBar().setValue(self.txt.verticalScrollBar().maximum())

            def _set_status(self, s: str):
                self.lb_status.setText(s)

            def _set_progress(self, value: int | None, *, busy: bool = False):
                if busy:
                    self.progress.setRange(0, 0)
                    return
                self.progress.setRange(0, 100)
                if value is not None:
                    self.progress.setValue(max(0, min(100, int(value))))

            def _check_upgrade_assets(self, *, verbose: bool = False) -> bool:
                missing: List[str] = [p for p in _gl3224_bridge_required_paths(self._repo_root) if not os.path.exists(p)]
                if self._vendor_dir:
                    missing.extend([p for p in _gl3224_vendor_required_paths(self._vendor_dir) if not os.path.exists(p)])
                else:
                    missing.append(host._t("（完整拓展包未下载）", "(full addon package not downloaded)"))
                ok = (
                    all(os.path.exists(p) for p in _gl3224_bridge_required_paths(self._repo_root))
                    and bool(self._vendor_dir)
                    and all(os.path.exists(p) for p in _gl3224_vendor_required_paths(self._vendor_dir))
                )
                self._upgrade_assets_ready = ok
                if verbose:
                    if ok:
                        self._append(host._t("[信息] EMMC U3 PLUS 升级资源完整。", "[info] EMMC U3 PLUS upgrade assets complete."))
                    else:
                        self._append(host._t("[错误] EMMC U3 PLUS 升级资源缺失：", "[error] EMMC U3 PLUS upgrade assets missing:"))
                        for p in missing:
                            self._append("  - " + str(p))
                        self._set_status(
                            host._t(
                                "升级资源不完整：请先「下载并安装」拓展包。",
                                "Upgrade assets incomplete: download & install the addon first.",
                            )
                        )
                return ok

            def _selected_fw_id(self) -> str:
                name = str(self.combo_bin.currentData() or self.combo_bin.currentText() or "").strip()
                if name.lower().endswith(".bin"):
                    return name[:-4]
                return name

            def _read_upgrade_tool_fwversion(self) -> str:
                try:
                    if not os.path.exists(self._dno_path):
                        return ""
                    with open(self._dno_path, "r", encoding="utf-8", errors="ignore") as f:
                        for line in f:
                            s = line.strip()
                            if s.lower().startswith("fwversion="):
                                return s.split("=", 1)[1].strip()
                except Exception:
                    return ""
                return ""

            def _ensure_upgrade_tool_dno_fwversion(self, fw_id: str):
                fw_id = str(fw_id or "").strip()
                if not fw_id:
                    raise ValueError("fw_id is empty")
                if not os.path.exists(self._dno_path):
                    raise FileNotFoundError(self._dno_path)
                with open(self._dno_path, "r", encoding="utf-8", errors="ignore") as f:
                    txt = f.read()
                if self._dno_original_text is None:
                    self._dno_original_text = txt
                lines = txt.splitlines()
                out = []
                changed = False
                for ln in lines:
                    if ln.strip().lower().startswith("fwversion="):
                        out.append("FWVersion=" + fw_id)
                        changed = True
                    else:
                        out.append(ln)
                if not changed:
                    out.append("FWVersion=" + fw_id)
                new_txt = "\n".join(out) + ("\n" if txt.endswith("\n") else "")
                with open(self._dno_path, "w", encoding="utf-8", errors="ignore") as f:
                    f.write(new_txt)

            def _restore_upgrade_tool_dno(self):
                if self._dno_original_text is None:
                    return
                if not os.path.exists(self._dno_path):
                    return
                with open(self._dno_path, "w", encoding="utf-8", errors="ignore") as f:
                    f.write(self._dno_original_text)
                self._dno_original_text = None

            def _refresh_gl3224_upgrade_buttons(self):
                if not self._upgrade_assets_ready:
                    self.btn_upgrade.setEnabled(False)
                    self.btn_upgrade_native.setEnabled(False)
                    self.btn_open_vendor.setEnabled(False)
                    return
                self.btn_open_vendor.setEnabled(True)
                # Vendor path: assets ready is enough (detect/preflight are advisory).
                # Native ustor path still requires a fresh successful preflight.
                preflight_ok = bool((self._preflight_data or {}).get("ready")) and not self._gl3224_require_preflight_again
                vp = self._vendor_proc
                np = self._native_proc
                running_v = vp is not None and vp.state() != QtCore.QProcess.NotRunning
                running_n = np is not None and np.state() != QtCore.QProcess.NotRunning
                if running_v or running_n:
                    self.btn_upgrade.setEnabled(False)
                    self.btn_upgrade_native.setEnabled(False)
                    return
                self.btn_upgrade.setEnabled(True)
                self.btn_upgrade_native.setEnabled(preflight_ok and self.cb_native_flash.isChecked())

            def _on_bin_changed(self):
                """
                Keep vendor tool config in sync with user's selection.
                Vendor tool uses Config/UpgradeTool.dno -> FWVersion to decide which firmware to flash.
                """
                if self._populating_bins:
                    return
                fw_id = self._selected_fw_id()
                if not fw_id:
                    return
                try:
                    self._ensure_upgrade_tool_dno_fwversion(fw_id)
                    cur_fw = self._read_upgrade_tool_fwversion()
                    self._append(self.tr(f"[信息] 已同步 UpgradeTool.dno: FWVersion={cur_fw}（来自下拉选择）"))
                    self._set_status(self.tr(f"已选固件={fw_id}，已同步 dno={cur_fw}"))
                except Exception as e:
                    self._append(self.tr(f"[警告] 同步 UpgradeTool.dno 失败：{e}"))
                    # Don't block UI; user can still use vendor tool manually.

            def _poll_vendor_progress(self):
                """
                Poll vendor tool progress bar (real flashing progress) via Win32 messages.
                Falls back silently if progress bar is not discoverable.
                """
                if not self._vendor_pid:
                    self._vendor_poll_timer.stop()
                    return
                try:
                    import ctypes
                    from ctypes import wintypes

                    user32 = ctypes.WinDLL("user32", use_last_error=True)

                    PBM_GETPOS = 0x0408
                    PBM_GETRANGE = 0x0407
                    WM_USER = 0x0400
                    # sanity: ensure constants consistent with commonctl
                    assert PBM_GETPOS >= WM_USER and PBM_GETRANGE >= WM_USER

                    class PBRANGE(ctypes.Structure):
                        _fields_ = [("iLow", ctypes.c_int), ("iHigh", ctypes.c_int)]

                    EnumWindowsProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)
                    EnumChildProc = ctypes.WINFUNCTYPE(wintypes.BOOL, wintypes.HWND, wintypes.LPARAM)

                    user32.EnumWindows.argtypes = [EnumWindowsProc, wintypes.LPARAM]
                    user32.EnumWindows.restype = wintypes.BOOL
                    user32.EnumChildWindows.argtypes = [wintypes.HWND, EnumChildProc, wintypes.LPARAM]
                    user32.EnumChildWindows.restype = wintypes.BOOL
                    user32.GetWindowThreadProcessId.argtypes = [wintypes.HWND, ctypes.POINTER(wintypes.DWORD)]
                    user32.GetWindowThreadProcessId.restype = wintypes.DWORD
                    user32.IsWindowVisible.argtypes = [wintypes.HWND]
                    user32.IsWindowVisible.restype = wintypes.BOOL
                    user32.GetClassNameW.argtypes = [wintypes.HWND, wintypes.LPWSTR, ctypes.c_int]
                    user32.GetClassNameW.restype = ctypes.c_int

                    if not hasattr(self, "_send_message_w"):
                        self._send_message_w = user32.SendMessageW
                        self._send_message_w.argtypes = [wintypes.HWND, wintypes.UINT, wintypes.WPARAM, wintypes.LPARAM]
                        self._send_message_w.restype = wintypes.LRESULT

                    pid = int(self._vendor_pid)

                    # Step 1: find any top-level window of this pid (cached progress hwnd if still valid).
                    top_hwnds: list[int] = []

                    def _enum_win(hwnd, lparam):
                        p = wintypes.DWORD(0)
                        user32.GetWindowThreadProcessId(hwnd, ctypes.byref(p))
                        if int(p.value) == pid and bool(user32.IsWindowVisible(hwnd)):
                            top_hwnds.append(int(hwnd))
                        return True

                    user32.EnumWindows(EnumWindowsProc(_enum_win), 0)
                    if not top_hwnds:
                        return

                    # Step 2: locate progress bar control.
                    if not self._vendor_progress_hwnd:
                        found = {"hwnd": 0}

                        def _enum_child(hwnd, lparam):
                            buf = ctypes.create_unicode_buffer(256)
                            user32.GetClassNameW(hwnd, buf, 256)
                            cls = buf.value or ""
                            if cls.lower() == "msctls_progress32":
                                found["hwnd"] = int(hwnd)
                                return False
                            return True

                        for th in top_hwnds:
                            user32.EnumChildWindows(wintypes.HWND(th), EnumChildProc(_enum_child), 0)
                            if found["hwnd"]:
                                break
                        if found["hwnd"]:
                            self._vendor_progress_hwnd = int(found["hwnd"])
                            # read range once
                            rng = PBRANGE()
                            self._send_message_w(wintypes.HWND(self._vendor_progress_hwnd), PBM_GETRANGE, 0, ctypes.addressof(rng))
                            lo, hi = int(rng.iLow), int(rng.iHigh)
                            if hi > lo:
                                self._vendor_progress_range = (lo, hi)
                                self._append(self.tr(f"[阶段] 已发现厂商进度条：range={lo}..{hi}"))

                    hwnd_pb = int(self._vendor_progress_hwnd or 0)
                    if not hwnd_pb:
                        return

                    pos = int(self._send_message_w(wintypes.HWND(hwnd_pb), PBM_GETPOS, 0, 0))
                    lo, hi = self._vendor_progress_range
                    if hi <= lo:
                        return
                    pct = int((max(lo, min(hi, pos)) - lo) * 100 / (hi - lo))
                    # map to 0-90 while vendor running; leave 90+ for post-check
                    pct = max(0, min(90, pct))
                    self._set_progress(pct)
                    self._vendor_progress_pct = pct
                    if pct >= 90:
                        now = QtCore.QDateTime.currentMSecsSinceEpoch()
                        if not self._vendor_progress_100_since_ms:
                            self._vendor_progress_100_since_ms = int(now)
                        # If we have been at ~100% (mapped to 90) for >2s, hint user.
                        if int(now) - int(self._vendor_progress_100_since_ms) > 2000:
                            self._set_status(self.tr("刷写进度已到 100%（来自厂商进度条）。请按厂商工具提示完成并关闭窗口，然后点“结束并复检”。"))
                except Exception:
                    # Do not spam UI; silently keep last known value.
                    return

            def _watch_vendor_liveness(self):
                # Avoid UI being stuck if vendor process finished but signals missed.
                proc = self._vendor_proc
                if not proc:
                    self._vendor_watch_timer.stop()
                    return
                if proc.state() == QtCore.QProcess.NotRunning and self.btn_finalize.isEnabled():
                    # Vendor tool already exited; finalize automatically.
                    self._finalize_vendor_and_postcheck()

            def _bridge_subprocess_work(self, cmd, *, timeout: float, cwd: Optional[str] = None):
                """Capture bridge stdout off the UI thread; never raise into Worker."""
                env = self._env()
                kw = _subprocess_kwargs()

                def _work():
                    try:
                        out = subprocess.check_output(
                            cmd,
                            stderr=subprocess.STDOUT,
                            timeout=timeout,
                            cwd=cwd,
                            env=env,
                            **kw,
                        )
                        raw = out.decode("utf-8", "ignore") if isinstance(out, (bytes, bytearray)) else str(out)
                        return {"ok": True, "raw": raw, "returncode": 0}
                    except subprocess.TimeoutExpired as e:
                        out = e.output or b""
                        raw = out.decode("utf-8", "ignore") if isinstance(out, (bytes, bytearray)) else str(out or "")
                        return {"ok": False, "raw": raw, "returncode": -1, "error": "timeout"}
                    except subprocess.CalledProcessError as e:
                        out = e.output or b""
                        raw = out.decode("utf-8", "ignore") if isinstance(out, (bytes, bytearray)) else str(out or "")
                        return {"ok": False, "raw": raw, "returncode": int(e.returncode), "error": str(e)}
                    except Exception as e:
                        return {"ok": False, "raw": "", "returncode": -1, "error": str(e)}

                return _work

            def _set_probe_busy(self, busy: bool) -> None:
                self._probe_busy = bool(busy)
                self.btn_detect.setEnabled(not busy)
                self.btn_preflight.setEnabled(not busy)
                if busy:
                    QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
                else:
                    QtWidgets.QApplication.restoreOverrideCursor()

            def run_detect(self):
                if self._probe_busy:
                    return
                if not self._check_upgrade_assets(verbose=True):
                    # 资源自检失败时仍尽量展示本地固件列表，便于用户对照
                    self._fill_combo_bins(self._list_local_bins(), preferred=self._default_fw_bin)
                    self._detect_summary = host._t("拓展包未就绪", "Addon package not ready")
                    self._refresh_status_cards()
                    self._refresh_gl3224_upgrade_buttons()
                    return
                self._set_status(self.tr("正在检测设备并匹配固件包…"))
                self._set_progress(5)
                self._set_probe_busy(True)
                # Frozen mode starts through PowerShell and may bootstrap
                # the x86 embedded runtime on first use.
                timeout = 60 if getattr(sys, "frozen", False) else 12
                work = self._bridge_subprocess_work(list(self._detect_cmd), timeout=timeout)

                def _done(res, err, th):
                    auto_preflight = False
                    try:
                        if err is not None:
                            self._append(str(err))
                            self._fill_combo_bins(self._list_local_bins(), preferred=self._default_fw_bin)
                            msg = self.tr(f"检测失败：{err}（已加载本地固件列表）")
                            self._set_status(msg)
                            self._detect_summary = msg
                            return
                        payload = res if isinstance(res, dict) else {}
                        raw = str(payload.get("raw") or "").strip()
                        if raw:
                            self.txt.setPlainText(raw)
                        if not payload.get("ok"):
                            self._fill_combo_bins(self._list_local_bins(), preferred=self._default_fw_bin)
                            rc = payload.get("returncode")
                            err_s = payload.get("error") or ""
                            if err_s == "timeout":
                                msg = self.tr("检测超时（已加载本地固件列表）")
                            elif rc not in (None, 0):
                                msg = self.tr(f"检测失败：exit_code={rc}（已加载本地固件列表）")
                            else:
                                msg = self.tr(f"检测失败：{err_s or 'unknown'}（已加载本地固件列表）")
                            self._set_status(msg)
                            self._detect_summary = msg
                            return

                        data = {}
                        try:
                            # Source mode prints pure JSON. Frozen mode uses the
                            # PowerShell wrapper, which prefixes helper lines such
                            # as "python_bits=32" and "Running: ...". Parse the
                            # final bridge JSON object instead of the whole output.
                            json_text = raw
                            for line in reversed(raw.splitlines()):
                                candidate = line.strip()
                                if candidate.startswith("{") and '"ok"' in candidate:
                                    json_text = candidate
                                    break
                            j = json.loads(json_text) if json_text else {}
                            data = (j.get("data") if isinstance(j, dict) else {}) or {}
                        except Exception:
                            data = {}

                        bins = list(data.get("config_bins") or [])
                        local_bins = self._list_local_bins()
                        if not bins:
                            bins = local_bins
                        else:
                            # 检测结果与本地目录取并集，避免包内有固件但 bridge 漏报
                            merged = []
                            seen = set()
                            for b in list(bins) + local_bins:
                                sb = str(b)
                                if sb and sb not in seen:
                                    seen.add(sb)
                                    merged.append(sb)
                            bins = merged
                        matches = list(data.get("matches") or [])

                        # Auto-select exact match when present; else default 1209.bin
                        exact = None
                        for m in matches:
                            if isinstance(m, dict) and m.get("match") == "exact" and m.get("bin"):
                                exact = str(m.get("bin"))
                                break
                        self._fill_combo_bins(bins, preferred=exact or self._default_fw_bin)

                        genesys = list(data.get("genesys_devices") or [])
                        tid = ""
                        if genesys and isinstance(genesys[0], dict):
                            tid = str(genesys[0].get("tail_id") or "")
                        if exact and tid:
                            msg = self.tr(f"检测到设备 tail_id={tid}，已匹配：{exact}")
                        elif tid:
                            msg = self.tr(
                                f"检测到设备 tail_id={tid}，未找到精确匹配固件包（已默认 {self._default_fw_bin}，可手动改选）"
                            )
                        else:
                            msg = self.tr(
                                f"未检测到 EMMC U3 PLUS / Genesys 设备（VID=05E3）。已加载本地固件列表，默认 {self._default_fw_bin}。"
                            )
                        self._set_status(msg)
                        self._detect_summary = msg
                        if bins:
                            self._append(self.tr(f"[信息] 可用固件包：{', '.join(bins)}"))
                        else:
                            self._append(self.tr("[错误] 未在 Config 目录找到任何 .bin 固件包。"))
                        cur_fw = self._read_upgrade_tool_fwversion()
                        if cur_fw:
                            self._append(self.tr(f"[信息] 当前 UpgradeTool.dno: FWVersion={cur_fw}"))
                        auto_preflight = True
                    finally:
                        self._set_probe_busy(False)
                        self._refresh_status_cards()
                        if auto_preflight:
                            # Auto preflight after a successful detect to unlock upgrade button.
                            QtCore.QTimer.singleShot(0, self.run_preflight)

                host._run_in_thread(work, _done)

            def copy_result(self):
                QtWidgets.QApplication.clipboard().setText(self.txt.toPlainText() or "")
                self._set_status(self.tr("已复制到剪贴板。"))

            def validate_selected_bin(self):
                name = str(self.combo_bin.currentData() or self.combo_bin.currentText() or "").strip()
                if not name:
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr("请先选择一个固件包（.bin）。"))
                    return
                cfg_dir = self._cfg_dir
                path = os.path.join(cfg_dir, name)
                if not os.path.exists(path):
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr(f"未找到固件包文件：{path}"))
                    return
                try:
                    import hashlib

                    size = os.path.getsize(path)
                    h = hashlib.sha256()
                    with open(path, "rb") as f:
                        while True:
                            chunk = f.read(1024 * 1024)
                            if not chunk:
                                break
                            h.update(chunk)
                    sha = h.hexdigest()
                    head = ""
                    with open(path, "rb") as f:
                        head = f.read(64).hex()
                    msg = self.tr(
                        f"固件包校验（dry-run，不写入设备）\n\n文件：{name}\n路径：{path}\n大小：{size} bytes\nSHA256：{sha}\n前64字节(hex)：{head}",
                    )
                    QtWidgets.QMessageBox.information(self, self.tr("校验结果"), msg)
                    fw_id = self._selected_fw_id()
                    cur_fw = self._read_upgrade_tool_fwversion()
                    self._set_status(self.tr("固件包校验完成（未写入设备）。") + self.tr(f"  选择={fw_id}  dno={cur_fw}"))
                except Exception as e:
                    QtWidgets.QMessageBox.warning(self, self.tr("校验失败"), str(e))

            def run_preflight(self):
                """
                Run x86 preflight via tools/run_gl3224_bridge_x86.ps1.
                This guarantees ustor.dll can be loaded and device can be opened.
                """
                if self._probe_busy:
                    return
                ps1 = os.path.join(self._repo_root, "tools", "run_gl3224_bridge_x86.ps1")
                if not os.path.exists(ps1):
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr("未找到 x86 运行脚本 tools/run_gl3224_bridge_x86.ps1"))
                    return
                self._set_status(self.tr("正在执行预检（x86）…"))
                # Keep vendor upgrade enabled during preflight; only gate native ustor.
                self.btn_upgrade_native.setEnabled(False)
                self._set_progress(15)
                self._set_probe_busy(True)
                cmd = [
                    "powershell",
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    ps1,
                    "gl3224-preflight",
                    "0",
                ]
                work = self._bridge_subprocess_work(cmd, timeout=60, cwd=self._repo_root)

                def _done(res, err, th):
                    try:
                        if err is not None:
                            self._append(str(err))
                            msg = self.tr(f"预检失败：{err}")
                            self._set_status(msg)
                            self._preflight_summary = msg
                            return
                        payload = res if isinstance(res, dict) else {}
                        out = str(payload.get("raw") or "")
                        if out.strip():
                            self.txt.setPlainText(out.strip())
                        if not payload.get("ok"):
                            rc = payload.get("returncode")
                            err_s = payload.get("error") or ""
                            if err_s == "timeout":
                                msg = self.tr("预检超时")
                            elif rc not in (None, 0):
                                msg = self.tr(f"预检失败：exit_code={rc}")
                            else:
                                msg = self.tr(f"预检失败：{err_s or 'unknown'}")
                            self._set_status(msg)
                            self._preflight_summary = msg
                            return
                        # The script prints some helper lines; last JSON line is the bridge output.
                        lines = [ln.strip() for ln in out.splitlines() if ln.strip()]
                        json_line = ""
                        for ln in reversed(lines):
                            if ln.startswith("{") and "\"ok\"" in ln:
                                json_line = ln
                                break
                        if not json_line:
                            self._set_status(self.tr("预检未返回有效 JSON。"))
                            return
                        j = json.loads(json_line)
                        data = (j.get("data") if isinstance(j, dict) else {}) or {}
                        self._preflight_data = data
                        ready = bool(data.get("ready"))
                        tail_id = str(data.get("tail_id") or "")
                        mbin = str(data.get("matched_bin") or "")
                        if ready:
                            msg = self.tr(f"预检通过：tail_id={tail_id}，固件包={mbin}，设备可打开。")
                            self._set_status(msg)
                            self._preflight_summary = msg
                            self._gl3224_require_preflight_again = False
                            self._set_progress(25)
                        else:
                            msg = self.tr("预检未通过：请查看详情输出。")
                            self._set_status(msg)
                            self._preflight_summary = msg
                            self._set_progress(0)
                    finally:
                        self._set_probe_busy(False)
                        self._refresh_status_cards()
                        self._refresh_gl3224_upgrade_buttons()

                host._run_in_thread(work, _done)

            def start_upgrade_guided(self):
                """
                Safe path: guide user to use vendor tool with selected .bin.
                Requires upgrade assets + firmware selection + confirmation; preflight is optional.
                """
                if not self._upgrade_assets_ready:
                    QtWidgets.QMessageBox.warning(
                        self,
                        self.tr("提示"),
                        self.tr("拓展包未就绪，请先下载/安装 EMMC U3 PLUS 资源。"),
                    )
                    return
                data = self._preflight_data or {}
                tail_id = str(data.get("tail_id") or "")
                # 以用户下拉框选择为准（预检里的 matched_bin 来自 USB tail_id，可能与“要刷的固件包”不同）
                sel_name = str(self.combo_bin.currentData() or self.combo_bin.currentText() or "").strip()
                if not sel_name.lower().endswith(".bin"):
                    sel_name = f"{sel_name}.bin" if sel_name else ""
                if not sel_name:
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr("请先在下拉框中选择固件包（.bin）。"))
                    return
                cfg_dir = self._cfg_dir
                bpath = os.path.join(cfg_dir, sel_name)
                if not os.path.exists(bpath):
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr(f"未找到固件文件：{bpath}"))
                    return
                fw_id = sel_name[:-4] if sel_name.lower().endswith(".bin") else sel_name

                phrase, ok = QtWidgets.QInputDialog.getText(
                    self,
                    self.tr("二次确认"),
                    self.tr("这是高风险操作，可能导致设备变砖。\n\n请输入确认短语：UPGRADE"),
                )
                if (not ok) or (str(phrase).strip().upper() != "UPGRADE"):
                    self._set_status(self.tr("已取消升级。"))
                    return

                if tail_id and fw_id != tail_id:
                    if (
                        QtWidgets.QMessageBox.question(
                            self,
                            self.tr("固件与设备标识不一致"),
                            self.tr(
                                f"当前设备 USB 尾号（tail_id）为 {tail_id}，您选择的固件为 {fw_id}。\n"
                                f"二者不一致时刷写可能失败或损坏设备。\n\n仍要继续吗？"
                            ),
                            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                            QtWidgets.QMessageBox.No,
                        )
                        != QtWidgets.QMessageBox.Yes
                    ):
                        self._set_status(self.tr("已取消升级。"))
                        return

                if (
                    QtWidgets.QMessageBox.question(
                        self,
                        self.tr("最后确认"),
                        self.tr(
                            f"确认继续？\n\n"
                            f"选中固件包：{sel_name}\n"
                            f"将写入 UpgradeTool.dno：FWVersion={fw_id}\n"
                            f"设备 USB tail_id（仅供参考）：{tail_id or '（未知）'}\n\n"
                            f"注意：请确保读卡器内无卡，升级过程中不要断电/拔插。"
                        ),
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                        QtWidgets.QMessageBox.No,
                    )
                    != QtWidgets.QMessageBox.Yes
                ):
                    self._set_status(self.tr("已取消升级。"))
                    return

                # Copy selected firmware path for convenience.
                QtWidgets.QApplication.clipboard().setText(bpath)
                self._set_status(self.tr(f"已复制固件包路径到剪贴板：{sel_name}"))
                self._append(self.tr(f"[阶段] 已确认升级，选中固件包={sel_name}，USB tail_id={tail_id or '?'}，路径={bpath}"))

                # Ensure vendor tool will flash the same firmware we selected by forcing UpgradeTool.dno FWVersion.
                try:
                    self._ensure_upgrade_tool_dno_fwversion(fw_id)
                    cur_fw = self._read_upgrade_tool_fwversion()
                    self._append(self.tr(f"[阶段] 已设置 UpgradeTool.dno: FWVersion={cur_fw}"))
                except Exception as e:
                    QtWidgets.QMessageBox.warning(
                        self,
                        self.tr("配置失败"),
                        self.tr("无法写入 UpgradeTool.dno 的 FWVersion，可能导致厂商工具刷写的固件与选择不一致。\n\n错误：") + str(e),
                    )
                    return

                # Record the intended firmware id for post-verify.
                self._fw_id_selected_at_start = fw_id
                self._fw_id_dno_at_start = self._read_upgrade_tool_fwversion()

                # Start vendor tool and monitor its exit as "process progress".
                if not os.path.exists(self._vendor_exe):
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr("未找到厂商升级工具，请检查 extend/ 目录是否完整。"))
                    return
                if self._vendor_proc and self._vendor_proc.state() != QtCore.QProcess.NotRunning:
                    QtWidgets.QMessageBox.information(self, self.tr("提示"), self.tr("厂商升级工具正在运行中。"))
                    return

                self._set_progress(None, busy=True)
                self.btn_upgrade.setEnabled(False)
                self.btn_upgrade_native.setEnabled(False)
                self.cb_native_flash.setEnabled(False)
                self.btn_open_vendor.setEnabled(False)
                self.btn_detect.setEnabled(False)
                self.btn_preflight.setEnabled(False)
                self.btn_validate.setEnabled(False)
                self.btn_finalize.setEnabled(True)
                self._vendor_progress_pct = 0
                self._vendor_progress_100_since_ms = 0

                self._append(self.tr("[阶段] 启动厂商升级工具…"))
                proc = QtCore.QProcess(self)
                proc.setProgram(self._vendor_exe)
                proc.setWorkingDirectory(os.path.dirname(self._vendor_exe))
                proc.setArguments([])

                def _on_started():
                    self._append(self.tr("[阶段] 厂商升级工具已启动，等待其完成…"))
                    self._set_status(self.tr("升级进行中（由厂商工具执行）。完成后将自动检测退出并复检。"))
                    try:
                        self._vendor_pid = int(proc.processId() or 0)
                    except Exception:
                        self._vendor_pid = 0
                    self._vendor_progress_hwnd = 0
                    self._vendor_progress_range = (0, 100)
                    self._vendor_poll_timer.start()
                    self._vendor_watch_timer.start()

                def _on_error(err):
                    self._append(self.tr(f"[错误] 启动/运行厂商工具失败：{err}"))
                    self._set_status(self.tr("升级失败：无法启动厂商工具。"))
                    self._set_progress(0)
                    self._vendor_poll_timer.stop()
                    self._vendor_watch_timer.stop()
                    self._vendor_pid = 0
                    self.btn_finalize.setEnabled(False)
                    self.btn_open_vendor.setEnabled(True)
                    self.btn_detect.setEnabled(True)
                    self.btn_preflight.setEnabled(True)
                    self.btn_validate.setEnabled(True)
                    self.cb_native_flash.setEnabled(True)
                    self._refresh_gl3224_upgrade_buttons()

                def _on_finished(code, status):
                    # Finalize through a single path so UI doesn't get stuck.
                    ec = _qprocess_exit_code_py(code, proc)
                    self._append(
                        self.tr(f"[阶段] 厂商工具已退出：exit_code={ec}, status={_qprocess_exit_status_str(status)}")
                    )
                    self._finalize_vendor_and_postcheck(exit_code=ec)

                proc.started.connect(_on_started)
                proc.errorOccurred.connect(_on_error)
                proc.finished.connect(_on_finished)
                proc.start()
                self._vendor_proc = proc

                QtWidgets.QMessageBox.information(
                    self,
                    self.tr("操作指引"),
                    self.tr(
                        "已启动厂商升级工具，并开始监控其退出作为“升级过程”。\n\n"
                        "请在厂商工具中完成升级操作。\n"
                        "完成后按厂商工具提示重新插拔设备。\n\n"
                        "本窗口会在厂商工具退出后自动执行复检并给出结果。"
                    ),
                )

            def start_native_flash(self):
                if not self.cb_native_flash.isChecked():
                    QtWidgets.QMessageBox.warning(
                        self,
                        self.tr("提示"),
                        self.tr("请先勾选“高级：自研刷写”以确认您了解直连 ustor.dll 的风险。"),
                    )
                    return
                data = self._preflight_data or {}
                if not bool(data.get("ready")) or self._gl3224_require_preflight_again:
                    QtWidgets.QMessageBox.warning(
                        self,
                        self.tr("提示"),
                        self.tr("请先执行“预检（设备+固件）”且通过；若刚完成一次升级，请重新预检后再试。"),
                    )
                    return
                if self._native_proc is not None and self._native_proc.state() != QtCore.QProcess.NotRunning:
                    QtWidgets.QMessageBox.information(self, self.tr("提示"), self.tr("自研刷写任务仍在运行中。"))
                    return
                if self._vendor_proc is not None and self._vendor_proc.state() != QtCore.QProcess.NotRunning:
                    QtWidgets.QMessageBox.information(self, self.tr("提示"), self.tr("请先关闭或结束厂商升级工具流程，再使用自研刷写。"))
                    return

                sel_name = str(self.combo_bin.currentData() or self.combo_bin.currentText() or "").strip()
                if not sel_name.lower().endswith(".bin"):
                    sel_name = f"{sel_name}.bin" if sel_name else ""
                if not sel_name:
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr("请先在下拉框中选择固件包（.bin）。"))
                    return
                cfg_dir = self._cfg_dir
                bpath = os.path.abspath(os.path.join(cfg_dir, sel_name))
                if not os.path.exists(bpath):
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr(f"未找到固件文件：{bpath}"))
                    return
                fw_id = sel_name[:-4] if sel_name.lower().endswith(".bin") else sel_name
                tail_id = str(data.get("tail_id") or "")

                phrase, ok = QtWidgets.QInputDialog.getText(
                    self,
                    self.tr("二次确认（自研刷写）"),
                    self.tr(
                        "自研刷写将调用 UstorEraseExternalROM / UstorWriteExternalROM，"
                        "绕过厂商 FWUpgradeTool.exe。\n"
                        "签名与调用约定为推测实现，错误可能导致设备变砖。\n\n"
                        "请输入确认短语：USTOR_FLASH"
                    ),
                )
                if (not ok) or (str(phrase).strip().upper() != "USTOR_FLASH"):
                    self._set_status(self.tr("已取消自研刷写。"))
                    return

                if (
                    QtWidgets.QMessageBox.question(
                        self,
                        self.tr("最后确认（自研）"),
                        self.tr(
                            f"即将写入外部 ROM：\n{bpath}\n\n"
                            f"设备 USB tail_id（仅供参考）：{tail_id or '（未知）'}\n"
                            f"所选固件标识：{fw_id}\n\n"
                            f"请确认读卡器内无卡，升级过程中不要断电或拔插。\n\n是否继续？"
                        ),
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                        QtWidgets.QMessageBox.No,
                    )
                    != QtWidgets.QMessageBox.Yes
                ):
                    self._set_status(self.tr("已取消自研刷写。"))
                    return

                if tail_id and fw_id != tail_id:
                    if (
                        QtWidgets.QMessageBox.question(
                            self,
                            self.tr("固件与设备标识不一致"),
                            self.tr(
                                f"当前设备 USB 尾号（tail_id）为 {tail_id}，您选择的固件为 {fw_id}。\n"
                                f"自研路径下错误固件风险更高。\n\n仍要继续吗？"
                            ),
                            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                            QtWidgets.QMessageBox.No,
                        )
                        != QtWidgets.QMessageBox.Yes
                    ):
                        self._set_status(self.tr("已取消自研刷写。"))
                        return

                ps1 = self._ps1_bridge
                if not os.path.exists(ps1):
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr("未找到 tools/run_gl3224_bridge_x86.ps1"))
                    return

                self._native_last_done = {}
                self._native_out_buf = b""
                self._fw_id_selected_at_start = fw_id
                sim_flash = os.environ.get("UAVRC_GL3224_SIMULATE_FLASH", "").strip().lower() in ("1", "true", "yes", "on")
                if sim_flash:
                    self._append(self.tr("[ustor] 模拟刷写：已设置 UAVRC_GL3224_SIMULATE_FLASH，不访问 ustor/USB。"))
                else:
                    self._append(self.tr(f"[ustor] 开始自研刷写：{bpath}"))
                ch = int(self.spin_native_chunk.value())
                er = self.cb_native_erase.isChecked()
                pr = self.cb_native_prep_boot.isChecked()
                ce = self.cb_native_continue_erase.isChecked()
                av = self.cb_native_allow_verify_fail.isChecked()
                vf = self.cb_native_verify.isChecked()
                self._append(
                    self.tr(
                        f"[ustor] 参数：chunk={ch}, erase={'1' if er else '0'}, prep_boot={'1' if pr else '0'}, "
                        f"continue_on_erase_fail={'1' if ce else '0'}, allow_verify_fail={'1' if av else '0'}, verify={'1' if vf else '0'}"
                    )
                )

                self._set_progress(0)
                self.btn_upgrade.setEnabled(False)
                self.btn_upgrade_native.setEnabled(False)
                self.cb_native_flash.setEnabled(False)
                self.btn_open_vendor.setEnabled(False)
                self.btn_detect.setEnabled(False)
                self.btn_preflight.setEnabled(False)
                self.btn_validate.setEnabled(False)
                self.btn_finalize.setEnabled(False)

                sim_tok = "simulate" if sim_flash else "nosim"
                flash_argv = [
                    "-NoProfile",
                    "-ExecutionPolicy",
                    "Bypass",
                    "-File",
                    ps1,
                    "ustor-write-external-rom",
                    "0",
                    bpath,
                    str(ch),
                    "1" if er else "0",
                    sim_tok,
                    "1" if pr else "0",
                    "1" if ce else "0",
                    "1" if av else "0",
                    "1" if vf else "0",
                ]

                proc = QtCore.QProcess(self)
                proc.setProgram("powershell.exe")
                proc.setArguments(flash_argv)
                proc.setWorkingDirectory(self._repo_root)
                _env = _gl3224_subprocess_env()
                proc.setEnvironment([f"{k}={v}" for k, v in _env.items()])
                proc.setProcessChannelMode(QtCore.QProcess.ProcessChannelMode.MergedChannels)

                def _on_ready_read():
                    self._native_out_buf += proc.readAllStandardOutput().data()
                    while b"\n" in self._native_out_buf:
                        line, self._native_out_buf = self._native_out_buf.split(b"\n", 1)
                        s = line.decode("utf-8", "replace").strip()
                        if not s.startswith("{"):
                            continue
                        try:
                            o = json.loads(s)
                        except json.JSONDecodeError:
                            continue
                        t = o.get("type")
                        if t == "progress":
                            p = int(o.get("pct") or 0)
                            self._set_progress(max(0, min(99, p)))
                        elif t == "done":
                            self._native_last_done = o
                        if t in ("event", "progress", "verify", "done", "error"):
                            self._append("[ustor] " + s)

                def _on_native_done(code, status):
                    ec = _qprocess_exit_code_py(code, proc)
                    self._append(
                        self.tr(f"[ustor] 子进程结束：exit_code={ec}, status={_qprocess_exit_status_str(status)}")
                    )
                    self._native_proc = None
                    self._gl3224_require_preflight_again = True
                    self.cb_native_flash.setEnabled(True)
                    self.btn_open_vendor.setEnabled(True)
                    self.btn_detect.setEnabled(True)
                    self.btn_preflight.setEnabled(True)
                    self.btn_validate.setEnabled(True)
                    self.btn_finalize.setEnabled(False)

                    ok_done = bool((self._native_last_done or {}).get("ok"))
                    if ec == 0 and ok_done:
                        self._set_progress(100)
                        if (self._native_last_done or {}).get("simulate_success"):
                            self._set_status(self.tr("自研刷写（模拟）：流程与 NDJSON 已跑通，未写入真实设备。"))
                        elif (self._native_last_done or {}).get("verify_relaxed"):
                            self._set_status(
                                self.tr("自研刷写：进程成功退出（已放宽读回校验）。请用厂商工具或再次预检确认设备状态。")
                            )
                        else:
                            self._set_status(self.tr("自研刷写：桥接报告成功。请按设备说明重新插拔，并建议再次预检。"))
                    else:
                        self._set_progress(0)
                        self._set_status(self.tr("自研刷写：失败或未完成（见日志中的 [ustor] JSON 行）。请检查设备连接后重新预检。"))

                    self._append(self.tr("[阶段] 正在执行升级后复检…"))
                    self._run_postcheck_async(log_only=True)

                proc.readyReadStandardOutput.connect(_on_ready_read)
                proc.finished.connect(_on_native_done)
                self._native_proc = proc
                proc.start()

            def _bg_detect_and_preflight_work(self, *, detect_timeout: float = 12.0, preflight_timeout: float = 60.0):
                detect_cmd = list(self._detect_cmd)
                env = self._env()
                repo = self._repo_root
                ps1 = os.path.join(repo, "tools", "run_gl3224_bridge_x86.ps1")
                kw = _subprocess_kwargs()

                def _work():
                    detect_raw = ""
                    preflight_raw = ""
                    ready = False
                    errors: List[str] = []
                    try:
                        out = subprocess.check_output(
                            detect_cmd,
                            stderr=subprocess.STDOUT,
                            timeout=detect_timeout,
                            env=env,
                            **kw,
                        )
                        detect_raw = out.decode("utf-8", "ignore").strip()
                    except Exception as e:
                        errors.append(f"detect:{e}")
                    try:
                        out = subprocess.check_output(
                            [
                                "powershell",
                                "-NoProfile",
                                "-ExecutionPolicy",
                                "Bypass",
                                "-File",
                                ps1,
                                "gl3224-preflight",
                                "0",
                            ],
                            stderr=subprocess.STDOUT,
                            timeout=preflight_timeout,
                            cwd=repo,
                            env=env,
                            **kw,
                        )
                        preflight_raw = out.decode("utf-8", "ignore")
                        lines = [ln.strip() for ln in preflight_raw.splitlines() if ln.strip()]
                        for ln in reversed(lines):
                            if ln.startswith("{") and '"ok"' in ln:
                                j = json.loads(ln)
                                data = (j.get("data") if isinstance(j, dict) else {}) or {}
                                ready = bool(data.get("ready"))
                                break
                    except Exception as e:
                        errors.append(f"preflight:{e}")
                    return {
                        "detect_raw": detect_raw,
                        "preflight_raw": preflight_raw,
                        "ready": ready,
                        "errors": errors,
                    }

                return _work

            def _run_postcheck_async(self, *, log_only: bool = False, exit_code: int | None = None) -> None:
                """Run detect+preflight off the UI thread (upgrade/native post-check)."""
                if self._probe_busy:
                    QtCore.QTimer.singleShot(
                        200,
                        lambda: self._run_postcheck_async(log_only=log_only, exit_code=exit_code),
                    )
                    return
                self._set_probe_busy(True)
                work = self._bg_detect_and_preflight_work()

                def _done(res, err, th):
                    try:
                        payload = res if isinstance(res, dict) else {}
                        if err is not None:
                            self._append(self.tr(f"[警告] 复检失败：{err}"))
                        for e in list(payload.get("errors") or []):
                            self._append(self.tr(f"[警告] 复检失败：{e}"))
                        raw = str(payload.get("detect_raw") or "").strip()
                        if raw:
                            self._append("[detect] " + raw)
                        preflight_raw = str(payload.get("preflight_raw") or "")
                        json_line = ""
                        for ln in reversed([x.strip() for x in preflight_raw.splitlines() if x.strip()]):
                            if ln.startswith("{") and '"ok"' in ln:
                                json_line = ln
                                break
                        if json_line:
                            self._append("[preflight] " + json_line)
                        if log_only:
                            return
                        ready = bool(payload.get("ready"))
                        selected_fw = getattr(self, "_fw_id_selected_at_start", "") or ""
                        dno_fw_start = getattr(self, "_fw_id_dno_at_start", "") or ""
                        dno_fw_now = self._read_upgrade_tool_fwversion()
                        fw_consistent = (
                            bool(selected_fw)
                            and (selected_fw == dno_fw_start)
                            and (selected_fw == dno_fw_now or not dno_fw_now)
                        )
                        if (exit_code is None or exit_code == 0) and ready and fw_consistent:
                            self._set_status(
                                self.tr(
                                    f"升级流程完成：厂商工具已退出、dno 与所选固件一致（FWVersion={selected_fw}）。"
                                    f" USB tail_id 通常不变，不等于刷写后固件编号；请以厂商工具显示为准。"
                                )
                            )
                            self._set_progress(100)
                        else:
                            reason = []
                            if exit_code not in (None, 0):
                                reason.append(self.tr(f"厂商工具退出码={exit_code}"))
                            if not ready:
                                reason.append(self.tr("复检未通过"))
                            if not fw_consistent:
                                reason.append(
                                    self.tr(
                                        f"FWVersion 不一致：选择={selected_fw} 启动前dno={dno_fw_start} 结束时dno={dno_fw_now}"
                                    )
                                )
                            self._set_status(
                                self.tr("升级流程结束：")
                                + "；".join(reason)
                                + self.tr("（建议重新插拔设备后再预检）。")
                            )
                            self._set_progress(95)
                    finally:
                        self._set_probe_busy(False)
                        self._gl3224_require_preflight_again = True
                        self.btn_open_vendor.setEnabled(True)
                        self.btn_detect.setEnabled(True)
                        self.btn_preflight.setEnabled(True)
                        self.btn_validate.setEnabled(True)
                        self.cb_native_flash.setEnabled(True)
                        self._refresh_gl3224_upgrade_buttons()
                        if not log_only:
                            try:
                                self._restore_upgrade_tool_dno()
                            except Exception:
                                pass

                host._run_in_thread(work, _done)

            def _finalize_vendor_and_postcheck(self, exit_code: int | None = None):
                """
                End upgrading state and run post-check. Safe to call multiple times.
                """
                # Stop timers and clear pid so polling stops.
                self._vendor_poll_timer.stop()
                self._vendor_watch_timer.stop()
                self._vendor_pid = 0
                self.btn_finalize.setEnabled(False)

                # Switch to determinate mode for post-check.
                self._set_progress(90)
                self._set_status(self.tr("正在执行升级后复检…"))

                # Post-check: rerun detect+preflight to confirm device still opens.
                self._append(self.tr("[阶段] 正在执行升级后复检…"))
                self._run_postcheck_async(log_only=False, exit_code=exit_code)

            def open_vendor_tool(self):
                if not os.path.exists(self._vendor_exe):
                    QtWidgets.QMessageBox.warning(self, self.tr("提示"), self.tr("未找到厂商升级工具，请检查 extend/ 目录是否完整。"))
                    return
                wd = os.path.dirname(os.path.abspath(self._vendor_exe))
                exe = os.path.abspath(self._vendor_exe)
                fw_id = self._selected_fw_id()
                if fw_id:
                    try:
                        self._ensure_upgrade_tool_dno_fwversion(fw_id)
                        cur_fw = self._read_upgrade_tool_fwversion()
                        self._append(self.tr(f"[信息] 打开厂商工具前已同步 UpgradeTool.dno: FWVersion={cur_fw}"))
                    except Exception as e:
                        QtWidgets.QMessageBox.warning(
                            self,
                            self.tr("配置失败"),
                            self.tr("无法写入 UpgradeTool.dno，厂商工具可能仍按旧 FWVersion 刷写。\n\n") + str(e),
                        )
                        return
                if (
                    QtWidgets.QMessageBox.question(
                        self,
                        self.tr("提示"),
                        self.tr("将启动厂商升级工具。请确保读卡器内无卡。\n\n是否继续？"),
                        QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                        QtWidgets.QMessageBox.Yes,
                    )
                    != QtWidgets.QMessageBox.Yes
                ):
                    return
                ok = QtCore.QProcess.startDetached(exe, [], wd)
                if not ok:
                    try:
                        subprocess.Popen([exe], cwd=wd, close_fds=True)
                    except Exception as e:
                        QtWidgets.QMessageBox.warning(self, self.tr("启动失败"), str(e))
                else:
                    self._append(self.tr(f"[信息] 已启动厂商工具：{exe}"))

        dlg = GL3224UpgradeDialog(self)
        dlg.exec()

    @QtCore.Slot()
    def on_mipi_tester_plus(self):
        """过渡期：可选拓展外启官方 MiPiTester + 宿主文件入口（设备协议自研另立项）。"""
        if not _WINDOWS_ONLY_ADDONS:
            QtWidgets.QMessageBox.information(
                self,
                self._t("MiPiTester Plus", "MiPiTester Plus"),
                self._t(
                    "MiPiTester Plus 需要 Windows 与 CYUSB3 驱动（官方 EXE），macOS 客户端不可用。\n"
                    "详见 docs/MAC_CLIENT.md。",
                    "MiPiTester Plus requires Windows and the CYUSB3 driver (official EXE); "
                    "unavailable on macOS.\nSee docs/MAC_CLIENT.md.",
                ),
            )
            return
        host = self

        class MiPiTesterDialog(QtWidgets.QDialog):
            def __init__(self, parent=None):
                super().__init__(parent)
                self.setObjectName("MiPiTesterDialog")
                self.setWindowTitle(host._t("MiPiTester Plus 拓展", "MiPiTester Plus Addon"))
                self.setMinimumSize(680, 480)
                self.resize(720, 500)
                self.setStyleSheet(MIPI_DIALOG_QSS)
                ico = _mipi_load_icon()
                if not ico.isNull():
                    self.setWindowIcon(ico)
                self._addon_root: Optional[str] = None
                self._imported_paths: List[str] = []

                accent = QtWidgets.QFrame()
                accent.setObjectName("MiPiAccentBar")

                title_row = QtWidgets.QHBoxLayout()
                title_row.setSpacing(10)
                ic_lbl = QtWidgets.QLabel()
                if not ico.isNull():
                    ic_lbl.setPixmap(ico.pixmap(24, 24))
                title = QtWidgets.QLabel("MiPiTester Plus")
                title.setObjectName("MiPiTitleLabel")
                sub = QtWidgets.QLabel(
                    host._t(
                        "官方编程器拓展 · 工作区读写辅助（无 SDK，分区路径需在官方工具中点选）",
                        "Official programmer addon · workspace helper (no SDK; pick paths in official UI)",
                    )
                )
                sub.setObjectName("SecondaryLabel")
                sub.setWordWrap(True)
                title_col = QtWidgets.QVBoxLayout()
                title_col.setSpacing(2)
                title_col.setContentsMargins(0, 0, 0, 0)
                title_col.addWidget(title)
                title_col.addWidget(sub)
                title_row.addWidget(ic_lbl, 0, QtCore.Qt.AlignTop)
                title_row.addLayout(title_col, 1)

                tabs = QtWidgets.QTabWidget()
                tabs.setObjectName("MiPiTabs")

                # —— 状态 ——
                page_status = QtWidgets.QWidget()
                st_lay = QtWidgets.QVBoxLayout(page_status)
                st_lay.setContentsMargins(16, 16, 16, 16)
                st_lay.setSpacing(10)

                def _make_status_row(kind: str, title: str):
                    row = QtWidgets.QFrame()
                    row.setObjectName("MiPiStatusRow")
                    lay = QtWidgets.QHBoxLayout(row)
                    lay.setContentsMargins(12, 10, 12, 10)
                    lay.setSpacing(12)
                    ic = QtWidgets.QLabel()
                    ic.setFixedSize(32, 32)
                    ic.setAlignment(QtCore.Qt.AlignCenter)
                    text_col = QtWidgets.QVBoxLayout()
                    text_col.setContentsMargins(0, 0, 0, 0)
                    text_col.setSpacing(2)
                    lb_title = QtWidgets.QLabel(title)
                    lb_title.setObjectName("MiPiStatusTitle")
                    lb_tone = QtWidgets.QLabel("")
                    lb_tone.setObjectName("MiPiStatusToneMute")
                    lb_desc = QtWidgets.QLabel("")
                    lb_desc.setObjectName("MiPiStatusDesc")
                    lb_desc.setWordWrap(True)
                    text_col.addWidget(lb_title)
                    text_col.addWidget(lb_tone)
                    text_col.addWidget(lb_desc)
                    lay.addWidget(ic, 0, QtCore.Qt.AlignTop)
                    lay.addLayout(text_col, 1)
                    return row, ic, lb_tone, lb_desc, kind

                self._st_addon = _make_status_row("addon", host._t("拓展资源", "Addon resources"))
                self._st_pkg = _make_status_row("addon", host._t("拓展包", "Addon package"))
                self._st_driver = _make_status_row("driver", host._t("USB 驱动", "USB driver"))
                self._st_device = _make_status_row("device", host._t("MIPI 编程器接入", "MIPI programmer link"))
                st_lay.addWidget(self._st_addon[0])
                st_lay.addWidget(self._st_pkg[0])
                st_lay.addWidget(self._st_driver[0])
                st_lay.addWidget(self._st_device[0])
                self._pkg_progress = QtWidgets.QProgressBar()
                self._pkg_progress.setRange(0, 100)
                self._pkg_progress.setValue(0)
                self._pkg_progress.setVisible(False)
                st_lay.addWidget(self._pkg_progress)
                row_st = QtWidgets.QHBoxLayout()
                btn_refresh_hw = QtWidgets.QPushButton(host._t("刷新硬件/驱动", "Refresh HW/Driver"))
                btn_refresh_hw.setObjectName("ghostBtn")
                btn_driver = QtWidgets.QPushButton(host._t("安装 USB 驱动…", "Install USB Driver…"))
                btn_driver.setObjectName("ghostBtn")
                self._btn_driver = btn_driver
                btn_dl = QtWidgets.QPushButton(host._t("下载并安装", "Download & Install"))
                btn_dl.setObjectName("ghostBtn")
                self._btn_pkg_dl = btn_dl
                btn_un = QtWidgets.QPushButton(host._t("卸载本地包", "Uninstall Local Package"))
                btn_un.setObjectName("ghostBtn")
                self._btn_pkg_un = btn_un
                row_st.addWidget(btn_refresh_hw)
                row_st.addWidget(btn_driver)
                row_st.addWidget(btn_dl)
                row_st.addWidget(btn_un)
                row_st.addStretch(1)
                st_lay.addLayout(row_st)
                st_lay.addStretch(1)
                self._remote_manifest_item: Optional[Dict[str, Any]] = None
                self._pkg_busy = False

                # —— 工作区 ——
                page_work = QtWidgets.QWidget()
                wk_lay = QtWidgets.QVBoxLayout(page_work)
                wk_lay.setContentsMargins(16, 16, 16, 16)
                wk_lay.setSpacing(10)
                self.le_workdir = QtWidgets.QLineEdit()
                self.le_workdir.setReadOnly(True)
                btn_copy_path = QtWidgets.QPushButton(host._t("复制路径", "Copy Path"))
                btn_copy_path.setObjectName("ghostBtn")
                self._btn_copy_path = btn_copy_path
                btn_open_io = QtWidgets.QPushButton(host._t("打开文件夹", "Open Folder"))
                btn_open_io.setObjectName("ghostBtn")
                path_row = QtWidgets.QHBoxLayout()
                path_row.addWidget(self.le_workdir, 1)
                path_row.addWidget(btn_copy_path)
                path_row.addWidget(btn_open_io)
                wk_lay.addWidget(QtWidgets.QLabel(host._t("工作区路径（可粘贴到官方文件对话框）", "Workspace path (paste into official file dialog)")))
                wk_lay.addLayout(path_row)
                hint = QtWidgets.QLabel(
                    host._t(
                        "可在「设置 → 路径 → MiPi 工作区目录」修改。导入的文件会复制到此目录。",
                        "Change under Settings → Paths → MiPi Workspace. Imports are copied here.",
                    )
                )
                hint.setObjectName("SecondaryLabel")
                hint.setWordWrap(True)
                wk_lay.addWidget(hint)
                self.list_files = QtWidgets.QListWidget()
                self.list_files.setMinimumHeight(160)
                wk_lay.addWidget(self.list_files, 1)
                self.lb_import_summary = QtWidgets.QLabel(host._t("已导入 0 个文件", "Imported 0 files"))
                self.lb_import_summary.setObjectName("SecondaryLabel")
                wk_lay.addWidget(self.lb_import_summary)
                row_wk = QtWidgets.QHBoxLayout()
                btn_import = QtWidgets.QPushButton(host._t("导入文件…", "Import Files…"))
                btn_import.setObjectName("ghostBtn")
                btn_clear_list = QtWidgets.QPushButton(host._t("清空列表", "Clear List"))
                btn_clear_list.setObjectName("ghostBtn")
                row_wk.addWidget(btn_import)
                row_wk.addWidget(btn_clear_list)
                row_wk.addStretch(1)
                wk_lay.addLayout(row_wk)

                # —— 启动 ——
                page_launch = QtWidgets.QWidget()
                ln_lay = QtWidgets.QVBoxLayout(page_launch)
                ln_lay.setContentsMargins(16, 16, 16, 16)
                ln_lay.setSpacing(10)
                launch_tip = QtWidgets.QLabel(
                    host._t(
                        "启动后以工作区为当前目录，并将官方 Backups 联接到工作区。"
                        "分区表「文件」列请粘贴工作区路径或选择 UAVRC_mipi_io。",
                        "Launch uses workspace as CWD and junctions official Backups. "
                        "For the File column, paste the workspace path or pick UAVRC_mipi_io.",
                    )
                )
                launch_tip.setWordWrap(True)
                launch_tip.setObjectName("SecondaryLabel")
                self.le_path = QtWidgets.QLineEdit()
                self.le_path.setReadOnly(True)
                btn_browse_addon = QtWidgets.QPushButton(host._t("指定拓展目录…", "Locate Addon…"))
                btn_browse_addon.setObjectName("ghostBtn")
                form_ln = QtWidgets.QFormLayout()
                form_ln.addRow(host._t("拓展路径", "Addon path"), self.le_path)
                ln_lay.addWidget(launch_tip)
                ln_lay.addLayout(form_ln)
                ln_lay.addWidget(btn_browse_addon, 0, QtCore.Qt.AlignLeft)
                ln_lay.addStretch(1)

                tabs.addTab(page_status, host._t("状态", "Status"))
                tabs.addTab(page_work, host._t("工作区", "Workspace"))
                tabs.addTab(page_launch, host._t("启动", "Launch"))

                btn_launch = QtWidgets.QPushButton(host._t("启动官方工具", "Launch Official Tool"))
                btn_launch.setObjectName("MiPiLaunchButton")
                btn_close = QtWidgets.QPushButton(host._t("关闭", "Close"))
                btn_close.setObjectName("ghostBtn")
                footer = QtWidgets.QHBoxLayout()
                footer.addStretch(1)
                footer.addWidget(btn_close)
                footer.addWidget(btn_launch)

                lay = QtWidgets.QVBoxLayout(self)
                lay.setContentsMargins(16, 12, 16, 12)
                lay.setSpacing(12)
                lay.addWidget(accent)
                lay.addLayout(title_row)
                lay.addWidget(tabs, 1)
                lay.addLayout(footer)

                btn_refresh_hw.clicked.connect(self._refresh_hw)
                btn_driver.clicked.connect(self._install_driver)
                btn_dl.clicked.connect(self._download_install_pkg)
                btn_un.clicked.connect(self._uninstall_local_pkg)
                btn_copy_path.clicked.connect(self._copy_workdir)
                btn_open_io.clicked.connect(self._open_io_dir)
                btn_import.clicked.connect(self._import_files)
                btn_clear_list.clicked.connect(self._clear_list)
                btn_browse_addon.clicked.connect(self._browse_addon)
                btn_launch.clicked.connect(self._launch)
                btn_close.clicked.connect(self.accept)

                self._refresh_workdir_field()
                self._refresh()
                self._apply_hw_labels(host._mipi_hw_status)
                QtCore.QTimer.singleShot(80, self._refresh_pkg_status)

            def _saved_extra(self) -> str:
                return str(host._settings.value("paths/mipi_addon_dir", "") or "").strip()

            def _io_dir(self) -> str:
                return host._mipi_io_dir()

            def _refresh_workdir_field(self) -> None:
                self.le_workdir.setText(self._io_dir())

            def _set_status_row(self, row_tuple, *, state: str, tone: str, desc: str) -> None:
                _frame, ic, lb_tone, lb_desc, kind = row_tuple
                ic.setPixmap(mipi_status_icon(kind, state, size=28).pixmap(28, 28))
                lb_tone.setText(tone)
                if state == "ok":
                    tone_obj = "MiPiStatusToneOk"
                elif state == "warn":
                    tone_obj = "MiPiStatusToneWarn"
                elif state in ("error", "offline"):
                    tone_obj = "MiPiStatusToneBad"
                else:
                    tone_obj = "MiPiStatusToneMute"
                lb_tone.setObjectName(tone_obj)
                lb_tone.style().unpolish(lb_tone)
                lb_tone.style().polish(lb_tone)
                lb_desc.setText(desc)

            def _apply_hw_labels(self, st: Dict[str, Any]) -> None:
                drv = bool(st.get("driver_installed"))
                dev = bool(st.get("device_present"))
                ok = bool(st.get("device_ok"))
                err = str(st.get("error") or "").strip()
                detail = str(st.get("detail") or "").strip()
                if err and not drv and not dev:
                    self._set_status_row(
                        self._st_driver,
                        state="error",
                        tone=host._t("探测失败", "Probe failed"),
                        desc=err,
                    )
                    self._set_status_row(
                        self._st_device,
                        state="unknown",
                        tone=host._t("未知", "Unknown"),
                        desc=host._t("无法确认 MIPI 编程器接入状态", "Unable to confirm MIPI programmer link"),
                    )
                else:
                    if drv:
                        self._set_status_row(
                            self._st_driver,
                            state="ok",
                            tone=host._t("已安装", "Installed"),
                            desc=host._t("CYUSB3 服务或驱动库可用", "CYUSB3 service or driver store available"),
                        )
                    else:
                        self._set_status_row(
                            self._st_driver,
                            state="error",
                            tone=host._t("未安装", "Not installed"),
                            desc=host._t("请点击下方安装 USB 驱动后重新插拔设备", "Install the USB driver below, then replug the device"),
                        )
                    if not dev:
                        self._set_status_row(
                            self._st_device,
                            state="offline",
                            tone=host._t("未接入", "Not linked"),
                            desc=host._t("未检测到编程器（VID_04B4 · PID_9136 / 00F3）", "No programmer detected (VID_04B4 · PID_9136 / 00F3)"),
                        )
                    elif ok:
                        name = ""
                        if "MiPiTester" in detail:
                            name = "MiPiTester Plus"
                        self._set_status_row(
                            self._st_device,
                            state="ok",
                            tone=host._t("已接入", "Linked"),
                            desc=host._t(
                                f"状态正常{(' · ' + name) if name else ''}",
                                f"Status OK{(' · ' + name) if name else ''}",
                            ),
                        )
                    else:
                        self._set_status_row(
                            self._st_device,
                            state="warn",
                            tone=host._t("已接入 · 异常", "Linked · abnormal"),
                            desc=host._t(
                                "设备已识别但状态异常，可能驱动未正确绑定",
                                "Device seen but status abnormal; driver may be unbound",
                            ),
                        )
                if hasattr(self, "_btn_driver"):
                    self._btn_driver.setText(
                        host._t("安装 USB 驱动…", "Install USB Driver…")
                        if not drv
                        else host._t("重新安装 USB 驱动…", "Reinstall USB Driver…")
                    )

            def _refresh_hw(self) -> None:
                self._set_status_row(
                    self._st_driver,
                    state="busy",
                    tone=host._t("检测中…", "Probing…"),
                    desc=host._t("正在查询驱动与设备", "Querying driver and device"),
                )
                self._set_status_row(
                    self._st_device,
                    state="busy",
                    tone=host._t("检测中…", "Probing…"),
                    desc=host._t("正在查询 MIPI 接入状态", "Querying MIPI link status"),
                )
                QtWidgets.QApplication.processEvents()
                st = _mipi_probe_hw_driver()
                host._mipi_hw_status = st
                host._apply_mipi_menu_status()
                self._apply_hw_labels(st)

            def _refresh(self) -> None:
                self._addon_root = _mipi_find_addon_root(self._saved_extra())
                self._refresh_workdir_field()
                installed = desktop_addons_client.get_installed(USER_DATA_DIR, MIPI_ADDON_ID)
                ver = str((installed or {}).get("version") or MIPI_ADDON_BUNDLE_TAG)
                ver_note = host._t(f"版本 {ver}", f"Version {ver}")
                if self._addon_root:
                    missing = [p for p in _mipi_required_paths(self._addon_root) if not os.path.isfile(p)]
                    self.le_path.setText(self._addon_root)
                    if missing:
                        self._set_status_row(
                            self._st_addon,
                            state="warn",
                            tone=host._t("不完整", "Incomplete"),
                            desc=host._t(
                                f"已找到目录，但仍缺 {len(missing)} 项 · {ver_note}",
                                f"Folder found but missing {len(missing)} items · {ver_note}",
                            ),
                        )
                    else:
                        self._set_status_row(
                            self._st_addon,
                            state="ok",
                            tone=host._t("已就绪", "Ready"),
                            desc=host._t(f"拓展文件完整 · {ver_note}", f"Addon files complete · {ver_note}"),
                        )
                else:
                    self.le_path.setText("")
                    stub = _mipi_stub_root()
                    stub_note = host._t("检测桩可用（驱动可装）", "Detection stub ready (driver installable)") if stub else ""
                    self._set_status_row(
                        self._st_addon,
                        state="offline",
                        tone=host._t("未下载", "Not downloaded"),
                        desc=host._t(
                            f"完整工具包未安装。可点「下载并安装」或指定本地目录。{(' · ' + stub_note) if stub_note else ''}",
                            f"Full package missing. Use Download & Install or locate a folder.{(' · ' + stub_note) if stub_note else ''}",
                        ),
                    )
                self._apply_pkg_buttons()

            def _apply_pkg_buttons(self) -> None:
                code, _ver = desktop_addons_client.package_status(
                    USER_DATA_DIR,
                    MIPI_ADDON_ID,
                    local_full_root=self._addon_root,
                    remote=self._remote_manifest_item,
                    exe=MIPI_EXE_NAME,
                )
                if hasattr(self, "_btn_pkg_dl"):
                    if code == "update_available":
                        self._btn_pkg_dl.setText(host._t("下载更新", "Download Update"))
                    elif code in ("ready", "local_dev"):
                        self._btn_pkg_dl.setText(host._t("重新下载", "Re-download"))
                    else:
                        self._btn_pkg_dl.setText(host._t("下载并安装", "Download & Install"))
                    self._btn_pkg_dl.setEnabled(not self._pkg_busy)
                if hasattr(self, "_btn_pkg_un"):
                    has_user = bool(desktop_addons_client.get_installed(USER_DATA_DIR, MIPI_ADDON_ID))
                    self._btn_pkg_un.setEnabled(has_user and not self._pkg_busy)

            def _refresh_pkg_status(self) -> None:
                if self._pkg_busy:
                    return
                self._set_status_row(
                    self._st_pkg,
                    state="busy",
                    tone=host._t("查询中…", "Checking…"),
                    desc=host._t("正在拉取公开拓展清单", "Fetching public addon manifest"),
                )
                QtWidgets.QApplication.processEvents()
                remote = None
                err = ""
                try:
                    items = desktop_addons_client.fetch_manifest(host._api_base(), timeout=12)
                    remote = desktop_addons_client.find_manifest_item(items, MIPI_ADDON_ID)
                    self._remote_manifest_item = remote
                except Exception as e:
                    err = str(e)
                code, local_ver = desktop_addons_client.package_status(
                    USER_DATA_DIR,
                    MIPI_ADDON_ID,
                    local_full_root=_mipi_find_addon_root(self._saved_extra()),
                    remote=remote,
                    exe=MIPI_EXE_NAME,
                )
                remote_ver = str((remote or {}).get("version") or "").strip()
                if code == "ready":
                    self._set_status_row(
                        self._st_pkg,
                        state="ok",
                        tone=host._t("已就绪", "Ready"),
                        desc=host._t(
                            f"本地已安装 v{local_ver}" + (f"；清单 v{remote_ver}" if remote_ver else ""),
                            f"Installed v{local_ver}" + (f"; manifest v{remote_ver}" if remote_ver else ""),
                        ),
                    )
                elif code == "update_available":
                    self._set_status_row(
                        self._st_pkg,
                        state="warn",
                        tone=host._t("可更新", "Update available"),
                        desc=host._t(
                            f"本地 v{local_ver} → 清单 v{remote_ver}",
                            f"Local v{local_ver} → manifest v{remote_ver}",
                        ),
                    )
                elif code == "local_dev":
                    self._set_status_row(
                        self._st_pkg,
                        state="ok",
                        tone=host._t("本地开发目录", "Local/dev folder"),
                        desc=host._t(
                            "已从 extend/ 或手动路径检测到完整包（未走按需下载状态）",
                            "Full package found under extend/ or custom path (not on-demand state)",
                        ),
                    )
                else:
                    desc = host._t("尚未下载完整工具包", "Full package not downloaded yet")
                    if remote_ver:
                        desc = host._t(
                            f"清单有 v{remote_ver}，可下载安装",
                            f"Manifest has v{remote_ver}; ready to download",
                        )
                    if err and not remote:
                        desc = host._t(f"清单不可用：{err}", f"Manifest unavailable: {err}")
                    self._set_status_row(
                        self._st_pkg,
                        state="offline" if not err else "warn",
                        tone=host._t("未下载", "Not downloaded"),
                        desc=desc,
                    )
                self._apply_pkg_buttons()

            def _download_install_pkg(self) -> None:
                if self._pkg_busy:
                    return
                self._pkg_busy = True
                self._apply_pkg_buttons()
                self._pkg_progress.setVisible(True)
                self._pkg_progress.setValue(0)
                try:
                    if not self._remote_manifest_item:
                        items = desktop_addons_client.fetch_manifest(host._api_base(), timeout=12)
                        self._remote_manifest_item = desktop_addons_client.find_manifest_item(items, MIPI_ADDON_ID)
                    item = self._remote_manifest_item
                    if not item:
                        raise RuntimeError(
                            host._t(
                                "公开清单中没有 mipi_tester_plus，请稍后重试或联系管理员上传。",
                                "mipi_tester_plus missing from public manifest; retry later or ask admin to upload.",
                            )
                        )

                    def _prog(done: int, total: int) -> None:
                        if total and total > 0:
                            self._pkg_progress.setValue(max(0, min(100, int(done * 100 / total))))
                        else:
                            self._pkg_progress.setRange(0, 0)
                        QtWidgets.QApplication.processEvents()

                    self._set_status_row(
                        self._st_pkg,
                        state="busy",
                        tone=host._t("下载中…", "Downloading…"),
                        desc=str(item.get("download_url") or ""),
                    )
                    rec = desktop_addons_client.install_from_manifest_item(
                        USER_DATA_DIR,
                        item,
                        cache_dir=CACHE_DIR,
                        progress=_prog,
                    )
                    self._pkg_progress.setRange(0, 100)
                    self._pkg_progress.setValue(100)
                    host.append_log(
                        host._t(
                            f"[MiPi] 拓展包已安装：{rec.get('path')} v{rec.get('version')}",
                            f"[MiPi] Addon installed: {rec.get('path')} v{rec.get('version')}",
                        )
                    )
                    QtWidgets.QMessageBox.information(
                        self,
                        host._t("完成", "Done"),
                        host._t(
                            f"已下载并校验安装 MiPiTester Plus v{rec.get('version')}。",
                            f"Downloaded and verified MiPiTester Plus v{rec.get('version')}.",
                        ),
                    )
                except Exception as e:
                    QtWidgets.QMessageBox.warning(self, host._t("下载失败", "Download failed"), str(e))
                finally:
                    self._pkg_busy = False
                    self._pkg_progress.setVisible(False)
                    self._pkg_progress.setRange(0, 100)
                    self._refresh()
                    self._refresh_pkg_status()
                    host._apply_mipi_menu_status()

            def _uninstall_local_pkg(self) -> None:
                if self._pkg_busy:
                    return
                if not desktop_addons_client.get_installed(USER_DATA_DIR, MIPI_ADDON_ID):
                    QtWidgets.QMessageBox.information(
                        self,
                        host._t("提示", "Notice"),
                        host._t("没有按需下载的本地包可卸载。", "No on-demand local package to uninstall."),
                    )
                    return
                reply = QtWidgets.QMessageBox.question(
                    self,
                    host._t("卸载本地包", "Uninstall Local Package"),
                    host._t(
                        "将删除用户目录下的完整拓展包（检测桩与驱动探测仍可用）。是否继续？",
                        "This removes the full package under the user data dir (stub/driver probe remain). Continue?",
                    ),
                )
                if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                    return
                try:
                    desktop_addons_client.uninstall_local(USER_DATA_DIR, MIPI_ADDON_ID)
                    host.append_log(host._t("[MiPi] 已卸载本地拓展包", "[MiPi] Local addon package uninstalled"))
                except Exception as e:
                    QtWidgets.QMessageBox.warning(self, host._t("卸载失败", "Uninstall failed"), str(e))
                    return
                self._refresh()
                self._refresh_pkg_status()
                host._apply_mipi_menu_status()

            def _browse_addon(self) -> None:
                start = self._addon_root or os.path.join(ROOT_DIR, "extend")
                d = QtWidgets.QFileDialog.getExistingDirectory(
                    self, host._t("选择 MiPiTester Plus 目录", "Select MiPiTester Plus folder"), start
                )
                if not d:
                    return
                exe = os.path.join(d, MIPI_EXE_NAME)
                if not os.path.isfile(exe):
                    QtWidgets.QMessageBox.warning(
                        self,
                        host._t("提示", "Notice"),
                        host._t(f"目录中未找到 {MIPI_EXE_NAME}", f"{MIPI_EXE_NAME} not found in folder"),
                    )
                    return
                host._settings.setValue("paths/mipi_addon_dir", d)
                self._refresh()

            def _copy_workdir(self) -> None:
                path = self._io_dir()
                QtWidgets.QApplication.clipboard().setText(path)
                self._btn_copy_path.setText(host._t("已复制", "Copied"))
                QtCore.QTimer.singleShot(1500, lambda: self._btn_copy_path.setText(host._t("复制路径", "Copy Path")))
                host.append_log(host._t(f"[MiPi] 已复制工作区路径：{path}", f"[MiPi] Copied workspace path: {path}"))

            def _import_files(self) -> None:
                start = self._io_dir()
                paths, _ = QtWidgets.QFileDialog.getOpenFileNames(
                    self,
                    host._t("选择镜像或描述文件（可多选）", "Select image/descriptor files (multi)"),
                    start,
                    host._t(
                        "镜像/描述 (*.bin *.xml *.ini);;所有文件 (*.*)",
                        "Image/descriptor (*.bin *.xml *.ini);;All files (*.*)",
                    ),
                )
                if not paths:
                    return
                dest_dir = self._io_dir()
                ok_n = 0
                for path in paths:
                    dest = host._build_nonconflict_path(os.path.join(dest_dir, os.path.basename(path)))
                    try:
                        if os.path.abspath(path) != os.path.abspath(dest):
                            shutil.copy2(path, dest)
                        else:
                            dest = path
                        self._imported_paths.append(dest)
                        self.list_files.addItem(os.path.basename(dest))
                        ok_n += 1
                        host.append_log(host._t(f"[MiPi] 已导入：{dest}", f"[MiPi] Imported: {dest}"))
                    except Exception as e:
                        host.append_log(host._t(f"[MiPi] 导入失败 {path}：{e}", f"[MiPi] Import failed {path}: {e}"))
                self.lb_import_summary.setText(
                    host._t(f"已导入 {len(self._imported_paths)} 个文件（本次 +{ok_n}）", f"Imported {len(self._imported_paths)} files (+{ok_n} this time)")
                )

            def _clear_list(self) -> None:
                self.list_files.clear()
                self._imported_paths.clear()
                self.lb_import_summary.setText(host._t("已导入 0 个文件", "Imported 0 files"))

            def _open_io_dir(self) -> None:
                QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(self._io_dir()))

            def _install_driver(self) -> None:
                if not self._addon_root:
                    self._refresh()
                inf = _mipi_driver_inf_path(self._addon_root)
                if not inf:
                    QtWidgets.QMessageBox.warning(
                        self,
                        host._t("提示", "Notice"),
                        host._t(
                            "未找到驱动 INF（完整包或安装包内检测桩）。",
                            "Driver INF not found (full package or bundled stub).",
                        ),
                    )
                    return
                reply = QtWidgets.QMessageBox.question(
                    self,
                    host._t("安装 USB 驱动", "Install USB Driver"),
                    host._t(
                        "将以管理员权限运行 pnputil 安装 Cypress/MiPi USB 驱动。是否继续？",
                        "This will run pnputil elevated to install the Cypress/MiPi USB driver. Continue?",
                    ),
                )
                if reply != QtWidgets.QMessageBox.StandardButton.Yes:
                    return
                inf_ps = inf.replace("'", "''")
                ps = (
                    f"$inf = '{inf_ps}'; "
                    "$p = Start-Process -FilePath pnputil.exe -ArgumentList "
                    "@('/add-driver', $inf, '/install') -Verb RunAs -Wait -PassThru; "
                    "if ($null -eq $p) { exit 1 }; exit $p.ExitCode"
                )
                try:
                    r = subprocess.run(
                        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", ps],
                        capture_output=True,
                        text=True,
                        encoding="utf-8",
                        errors="ignore",
                        timeout=180,
                    )
                    if r.returncode == 0:
                        QtWidgets.QMessageBox.information(
                            self,
                            host._t("完成", "Done"),
                            host._t("驱动安装命令已成功返回。请重新插拔编程器后查看设备管理器。", "Driver install returned success. Replug the programmer and check Device Manager."),
                        )
                        self._refresh_hw()
                    else:
                        detail = (r.stderr or r.stdout or "").strip() or f"exit={r.returncode}"
                        QtWidgets.QMessageBox.warning(
                            self,
                            host._t("安装未成功", "Install failed"),
                            host._t(
                                f"pnputil 返回 {r.returncode}。可手动在设备管理器中指定 INF：\n{inf}\n\n{detail[:500]}",
                                f"pnputil exited {r.returncode}. You can point Device Manager to:\n{inf}\n\n{detail[:500]}",
                            ),
                        )
                except Exception as e:
                    QtWidgets.QMessageBox.warning(self, host._t("启动失败", "Failed"), str(e))

            def _launch(self) -> None:
                if not self._addon_root:
                    self._refresh()
                if not self._addon_root:
                    QtWidgets.QMessageBox.warning(
                        self,
                        host._t("提示", "Notice"),
                        host._t("未找到拓展，无法启动。", "Addon not found; cannot launch."),
                    )
                    return
                exe = os.path.join(self._addon_root, MIPI_EXE_NAME)
                io_dir = self._io_dir()
                bridge = _mipi_prepare_workdir_bridge(self._addon_root, io_dir)
                wd = str(bridge.get("io_dir") or io_dir)
                for note in bridge.get("notes") or []:
                    host.append_log(host._t(f"[MiPi] 工作区桥接：{note}", f"[MiPi] Workdir bridge: {note}"))
                if not bridge.get("ok"):
                    wd = self._addon_root
                    host.append_log(
                        host._t(
                            "[MiPi] 工作区联接未完全成功，已回退以拓展目录启动。",
                            "[MiPi] Workdir junction incomplete; launched from addon dir.",
                        )
                    )
                if self._imported_paths:
                    host.append_log(
                        host._t(
                            f"[MiPi] 本次已导入 {len(self._imported_paths)} 个文件到工作区，请在官方工具中选择。",
                            f"[MiPi] {len(self._imported_paths)} files imported; select them in the official tool.",
                        )
                    )
                ok = QtCore.QProcess.startDetached(exe, [], wd)
                if not ok:
                    try:
                        subprocess.Popen([exe], cwd=wd, close_fds=True)
                    except Exception as e:
                        QtWidgets.QMessageBox.warning(self, host._t("启动失败", "Launch failed"), str(e))
                        return
                host.append_log(
                    host._t(
                        f"[MiPi] 已启动：{exe}\n工作目录：{wd}\n备份联接：{os.path.join(self._addon_root, 'Backups')} -> {bridge.get('backups_io')}",
                        f"[MiPi] Launched: {exe}\nCWD: {wd}\nBackups link: {os.path.join(self._addon_root, 'Backups')} -> {bridge.get('backups_io')}",
                    )
                )

        dlg = MiPiTesterDialog(self)
        dlg.exec()

    def _t(self, zh: str, en: str) -> str:
        return zh if self._lang == LANG_ZH else en

    def _lang_zh(self) -> bool:
        return self._lang == LANG_ZH

    def _apply_ui_tooltips(self) -> None:
        """Apply editable hover tips from config/ui_tooltips.json to main chrome controls."""
        zh = self._lang_zh()
        pairs = [
            (getattr(self, "combo_disk", None), "combo_disk"),
            (getattr(self, "btn_scan", None), "btn_scan"),
            (getattr(self, "cb_mock", None), "cb_mock"),
            (getattr(self, "btn_read_device_info", None), "btn_read_device_info"),
            (getattr(self, "btn_detect_gpt", None), "btn_detect_gpt"),
            (getattr(self, "btn_analyze", None), "btn_analyze"),
            (getattr(self, "combo_speed_mode", None), "combo_speed_mode"),
            (getattr(self, "btn_mode_single", None), "btn_mode_single"),
            (getattr(self, "btn_mode_batch", None), "btn_mode_batch"),
            (getattr(self, "btn_dump", None), "btn_dump"),
            (getattr(self, "btn_dump_batch", None), "btn_dump_batch"),
            (getattr(self, "btn_backup_write", None), "btn_backup_write"),
            (getattr(self, "btn_batch_write", None), "btn_batch_write"),
            (getattr(self, "btn_part_more", None), "btn_part_more"),
            (getattr(self, "_act_check_all", None), "act_check_all"),
            (getattr(self, "_act_check_invert", None), "act_check_invert"),
            (getattr(self, "_act_check_clear", None), "act_check_clear"),
            (getattr(self, "_act_restore_backup", None), "act_restore_backup"),
            (getattr(self, "btn_image_browse", None), "btn_image_browse"),
            (getattr(self, "btn_image_analyze", None), "btn_image_analyze"),
            (getattr(self, "btn_img_mode_single", None), "btn_img_mode_single"),
            (getattr(self, "btn_img_mode_batch", None), "btn_img_mode_batch"),
            (getattr(self, "btn_img_dump", None), "btn_img_dump"),
            (getattr(self, "btn_img_dump_batch", None), "btn_img_dump_batch"),
            (getattr(self, "btn_img_backup_write", None), "btn_img_backup_write"),
            (getattr(self, "btn_img_batch_write", None), "btn_img_batch_write"),
            (getattr(self, "btn_img_more", None), "btn_img_more"),
            (getattr(self, "_act_img_check_all", None), "act_img_check_all"),
            (getattr(self, "_act_img_check_invert", None), "act_img_check_invert"),
            (getattr(self, "_act_img_check_clear", None), "act_img_check_clear"),
            (getattr(self, "_act_img_restore", None), "act_img_restore"),
            (getattr(self, "btn_mem_read", None), "btn_mem_read"),
            (getattr(self, "btn_mem_write", None), "btn_mem_write"),
            (getattr(self, "btn_mem_browse", None), "btn_mem_browse"),
            (getattr(self, "cb_mem_verify", None), "cb_mem_verify"),
            (getattr(self, "cb_mem_dry", None), "cb_mem_dry"),
            (getattr(self, "btn_abort_task", None), "btn_abort_task"),
            (getattr(self, "act_settings", None), "act_settings"),
            (getattr(self, "act_gl3224_upgrade", None), "act_gl3224_upgrade"),
            (getattr(self, "act_check_update", None), "act_check_update"),
            (getattr(self, "act_self_check", None), "act_self_check"),
            (getattr(self, "act_about", None), "act_about"),
            (getattr(self, "btn_nav_toggle", None), "btn_nav_toggle"),
        ]
        # Unlicensed auth button keeps a static tip; licensed/logged-in uses dynamic tip from refresh.
        if not getattr(self, "_auth_access_token", ""):
            pairs.append((getattr(self, "btn_auth_center", None), "btn_auth_center"))
        for target, key in pairs:
            if target is not None:
                apply_tip(target, key, lang_zh=zh)
        # Nav toggle expand/collapse overrides catalog with state-specific wording.
        if hasattr(self, "btn_nav_toggle"):
            if getattr(self, "_nav_collapsed", False):
                self.btn_nav_toggle.setToolTip(self._t("展开导航", "Expand navigation"))
            else:
                self.btn_nav_toggle.setToolTip(self._t("收起导航", "Collapse navigation"))
        ap = getattr(self, "_apps_panel", None)
        if ap is not None and hasattr(ap, "apply_ui_tooltips"):
            ap.apply_ui_tooltips()
        # Re-assert license tips after catalog apply.
        self._refresh_action_buttons_by_state()

    def _apply_language_to_ui(self):
        self.setWindowTitle(self._t(APP_NAME, f"{APP_NAME} (English)"))
        if hasattr(self, "lb_brand"):
            self.lb_brand.setText("UAVRC")
        self.lb_device.setText(self._t("设备", "Device"))
        self.lb_speed_mode.setText(self._t("速度模式", "Speed"))
        self.btn_scan.setText(self._t("扫描", "Scan"))
        self._sync_disk_picker_button()
        self._refresh_device_connection_state()
        self.btn_analyze.setText(self._t("分析分区(GPT)", "Analyze GPT"))
        self.cb_mock.setText(self._t("模拟模式(不读物理盘)", "Mock Mode (No physical read)"))
        self._refresh_auth_account_button()
        self.btn_read_device_info.setText(self._t("读取设备信息", "Read Device Info"))
        if hasattr(self, "btn_detect_gpt"):
            self.btn_detect_gpt.setText(self._t("分区检测", "Detect GPT"))
        self._refresh_gpt_detect_status_label()
        self.btn_mode_single.setText(self._t("单分区", "Single"))
        self.btn_mode_batch.setText(self._t("批量", "Batch"))
        self.btn_mode_single.setChecked(not self._batch_ops_mode)
        self.btn_mode_batch.setChecked(self._batch_ops_mode)
        self.btn_check_all.setText(self._t("全选", "Select All"))
        self.btn_check_invert.setText(self._t("反选", "Invert"))
        self.btn_check_clear.setText(self._t("清空勾选", "Clear Checked"))
        self.btn_dump.setText(self._t("导出分区", "Export"))
        self.btn_dump_batch.setText(self._t("批量导出", "Batch Export"))
        self.btn_backup_write.setText(self._t("备份并写入", "Backup and Write"))
        self.btn_batch_write.setText(self._t("批量写入", "Batch Write"))
        self.btn_restore_backup.setText(self._t("从备份恢复", "Restore Backup"))
        if hasattr(self, "btn_part_more"):
            self.btn_part_more.setText(self._t("更多", "More"))
            self._act_check_all.setText(self._t("全选", "Select All"))
            self._act_check_invert.setText(self._t("反选", "Invert"))
            self._act_check_clear.setText(self._t("清空勾选", "Clear Checked"))
            self._act_restore_backup.setText(self._t("从备份恢复", "Restore Backup"))
        self.btn_mem_read.setText(self._t("全盘读取", "Disk Read"))
        self.btn_mem_write.setText(self._t("全盘写入", "Disk Write"))
        self.btn_abort_task.setText(self._t("中止任务", "Abort Task"))
        self.cb_mem_verify.setText(self._t("写后校验（SHA256）", "Verify after write (SHA256)"))
        self.cb_mem_dry.setText(self._t("dry-run（只预演，不写盘）", "dry-run (preview only)"))
        self.btn_mem_browse.setText(self._t("浏览文件", "Browse"))
        if hasattr(self, "lb_log"):
            self.lb_log.setText(self._t("日志：", "Log:"))
        self._refresh_speed_mode_labels()
        # Menu
        self.menu_settings.setTitle(self._t("设置", "Settings"))
        self.act_settings.setText(self._t("首选项", "Preferences"))
        self.menu_help.setTitle(self._t("帮助", "Help"))
        self.act_check_update.setText(self._t("检查更新", "Check for Updates"))
        self.act_self_check.setText(self._t("运行发布自检", "Run Release Self Check"))
        self.act_user_agreement.setText(self._t("用户协议", "User Agreement"))
        self.act_privacy_policy.setText(self._t("隐私政策", "Privacy Policy"))
        self.act_about.setText(self._t("关于", "About"))
        if hasattr(self, "menu_tools"):
            self.menu_tools.setTitle(self._t("工具", "Tools"))
        if hasattr(self, "act_gl3224_upgrade"):
            self._apply_emmc_u3_menu_status()
        if hasattr(self, "act_mipi_tester"):
            self._apply_mipi_menu_status()
        # Navigation
        self._rebuild_main_nav_items()
        ap = getattr(self, "_apps_panel", None)
        if ap is not None and hasattr(ap, "refresh_language"):
            ap.refresh_language(self._lang == LANG_ZH)
        fgp = getattr(self, "_file_graph_page", None)
        if fgp is not None and hasattr(fgp, "refresh_language"):
            fgp.refresh_language(self._lang == LANG_ZH)
        # Partition table headers
        self.table.setHorizontalHeaderLabels(
            [
                self._t("选", "Sel"),
                self._t("#", "#"),
                self._t("分区名称", "Partition"),
                self._t("起始LBA(hex)", "Start LBA (hex)"),
                self._t("结束LBA(hex)", "End LBA (hex)"),
                self._t("起始偏移(hex)", "Start Offset (hex)"),
                self._t("大小", "Size"),
                self._t("TypeGUID", "TypeGUID"),
                self._t("读出状态", "Read Status"),
                self._t("文件路径", "File Path"),
                self._t("写入状态", "Write Status"),
            ]
        )
        if hasattr(self, "image_table"):
            self.le_image_path.setPlaceholderText(self._t("选择全盘镜像文件 (.bin)", "Select full-disk image (.bin)"))
            self.btn_image_browse.setText(self._t("浏览…", "Browse…"))
            self.btn_image_analyze.setText(self._t("分析镜像(GPT)", "Analyze Image (GPT)"))
            self.btn_img_mode_single.setText(self._t("单分区", "Single"))
            self.btn_img_mode_batch.setText(self._t("批量", "Batch"))
            self.btn_img_mode_single.setChecked(not self._image_batch_ops_mode)
            self.btn_img_mode_batch.setChecked(self._image_batch_ops_mode)
            self.btn_img_check_all.setText(self._t("全选", "Select All"))
            self.btn_img_check_invert.setText(self._t("反选", "Invert"))
            self.btn_img_check_clear.setText(self._t("清空勾选", "Clear Checked"))
            self.btn_img_dump.setText(self._t("导出分区", "Export"))
            self.btn_img_dump_batch.setText(self._t("批量导出", "Batch Export"))
            self.btn_img_backup_write.setText(self._t("备份并写入", "Backup and Write"))
            self.btn_img_batch_write.setText(self._t("批量写入", "Batch Write"))
            self.btn_img_restore.setText(self._t("从备份恢复", "Restore Backup"))
            if hasattr(self, "btn_img_more"):
                self.btn_img_more.setText(self._t("更多", "More"))
                self._act_img_check_all.setText(self._t("全选", "Select All"))
                self._act_img_check_invert.setText(self._t("反选", "Invert"))
                self._act_img_check_clear.setText(self._t("清空勾选", "Clear Checked"))
                self._act_img_restore.setText(self._t("从备份恢复", "Restore Backup"))
            self.image_table.setHorizontalHeaderLabels(
                [
                    self._t("选", "Sel"),
                    self._t("#", "#"),
                    self._t("分区名称", "Partition"),
                    self._t("起始LBA(hex)", "Start LBA (hex)"),
                    self._t("结束LBA(hex)", "End LBA (hex)"),
                    self._t("起始偏移(hex)", "Start Offset (hex)"),
                    self._t("大小", "Size"),
                    self._t("TypeGUID", "TypeGUID"),
                    self._t("读出状态", "Read Status"),
                    self._t("文件路径", "File Path"),
                    self._t("写入状态", "Write Status"),
                ]
            )
        # Status text
        st = self.status_label.text().strip()
        status_map = {
            "状态: 空闲": "idle",
            "状态: 运行中": "running",
            "状态: 成功": "success",
            "状态: 失败": "failed",
            "状态: 已中止": "aborted",
            "Status: Idle": "idle",
            "Status: Running": "running",
            "Status: Success": "success",
            "Status: Failed": "failed",
            "Status: Aborted": "aborted",
        }
        self._set_status(status_map.get(st, "idle"))
        if hasattr(self, "lb_device_page_intro"):
            self.lb_device_page_intro.setText(
                self._t(
                    "读取硬件信息与系统属性。分区表请到「分区操作」。",
                    "Read hardware and system properties. Use Partition Ops for GPT.",
                )
            )
        if hasattr(self, "lb_device_detail_title"):
            self.lb_device_detail_title.setText(self._t("设备详情", "Device Details"))
        if hasattr(self, "device_info_view"):
            self._refresh_device_info_panel()
        self._apply_operation_mode_ui()
        self._apply_ui_tooltips()

    def _refresh_speed_mode_labels(self):
        current_data = self.combo_speed_mode.currentData()
        items = [
            (self._t("自动", "Auto"), "auto"),
            (self._t("保守", "Safe"), "safe"),
            (self._t("均衡", "Balanced"), "balanced"),
            (self._t("高速", "Fast"), "fast"),
        ]
        self.combo_speed_mode.blockSignals(True)
        self.combo_speed_mode.clear()
        for text, data in items:
            self.combo_speed_mode.addItem(text, data)
        idx = self.combo_speed_mode.findData(current_data)
        self.combo_speed_mode.setCurrentIndex(idx if idx >= 0 else 2)
        self.combo_speed_mode.blockSignals(False)

    def _set_language(self, lang: str, save: bool = True):
        self._lang = lang if lang in (LANG_ZH, LANG_EN) else LANG_ZH
        if save:
            self._save_ui_preferences()
        self._apply_language_to_ui()

    def _apply_operation_mode_ui(self):
        # Single mode: single-partition actions only
        # Batch mode: batch actions + check helpers (via More menu)
        is_batch = bool(self._batch_ops_mode)
        self.btn_check_all.setVisible(False)
        self.btn_check_invert.setVisible(False)
        self.btn_check_clear.setVisible(False)
        self.btn_restore_backup.setVisible(False)
        if hasattr(self, "_act_check_all"):
            self._act_check_all.setVisible(is_batch)
            self._act_check_invert.setVisible(is_batch)
            self._act_check_clear.setVisible(is_batch)
            self._act_restore_backup.setVisible(not is_batch)
        self.btn_dump_batch.setVisible(is_batch)
        self.btn_batch_write.setVisible(is_batch)

        self.btn_dump.setVisible(not is_batch)
        self.btn_backup_write.setVisible(not is_batch)

        # Batch-specific columns visibility
        self.table.setColumnHidden(self.COL_CHECK, not is_batch)
        self.table.setColumnHidden(self.COL_READ_STATUS, not is_batch)
        self.table.setColumnHidden(self.COL_FILE_PATH, not is_batch)
        self.table.setColumnHidden(self.COL_WRITE_STATUS, not is_batch)
        self._apply_image_operation_mode_ui()

    def _apply_image_operation_mode_ui(self) -> None:
        ib = bool(self._image_batch_ops_mode)
        self.btn_img_check_all.setVisible(False)
        self.btn_img_check_invert.setVisible(False)
        self.btn_img_check_clear.setVisible(False)
        self.btn_img_restore.setVisible(False)
        if hasattr(self, "_act_img_check_all"):
            self._act_img_check_all.setVisible(ib)
            self._act_img_check_invert.setVisible(ib)
            self._act_img_check_clear.setVisible(ib)
            self._act_img_restore.setVisible(not ib)
        self.btn_img_dump_batch.setVisible(ib)
        self.btn_img_batch_write.setVisible(ib)
        self.btn_img_dump.setVisible(not ib)
        self.btn_img_backup_write.setVisible(not ib)
        self.image_table.setColumnHidden(self.COL_CHECK, not ib)
        self.image_table.setColumnHidden(self.COL_READ_STATUS, not ib)
        self.image_table.setColumnHidden(self.COL_FILE_PATH, not ib)
        self.image_table.setColumnHidden(self.COL_WRITE_STATUS, not ib)

    def _status_text(self, key: str) -> str:
        if key == "running":
            return self._t("状态: 运行中", "Status: Running")
        if key == "success":
            return self._t("状态: 成功", "Status: Success")
        if key == "failed":
            return self._t("状态: 失败", "Status: Failed")
        if key == "aborted":
            return self._t("状态: 已中止", "Status: Aborted")
        return self._t("状态: 空闲", "Status: Idle")

    def _set_status(self, key: str):
        self.status_label.setText(self._status_text(key))

    def _begin_processing_hint(self, text_zh: str, text_en: str):
        self._set_status("running")
        self.append_log(self._t(text_zh, text_en))
        try:
            self._begin_prepare_progress()
            self._set_task_stage(text_zh, text_en, log=False)
        except Exception:
            pass
        QtWidgets.QApplication.processEvents()

    def _build_nonconflict_path(self, path: str) -> str:
        if not os.path.exists(path):
            return path
        base, ext = os.path.splitext(path)
        idx = 1
        while True:
            cand = f"{base}_dup{idx}{ext}"
            if not os.path.exists(cand):
                return cand
            idx += 1

    @QtCore.Slot()
    def run_release_self_check(self):
        self.append_log(self._t("发布自检开始…", "Release self-check started..."))
        mipi_addon_setting = str(self._settings.value("paths/mipi_addon_dir", "") or "")

        def _work():
            checks: List[tuple[str, bool, str]] = []
            checks.append(("运行模式", bool(getattr(sys, "frozen", False)) or True, "frozen" if getattr(sys, "frozen", False) else "source"))
            checks.append(("ROOT_DIR 存在", os.path.isdir(ROOT_DIR), ROOT_DIR))
            checks.append(("BUNDLE_DIR 存在", os.path.isdir(BUNDLE_DIR), BUNDLE_DIR))
            checks.append(("TOOLS_DIR 存在", os.path.isdir(TOOLS_DIR), TOOLS_DIR))
            gpt_tool_path = os.path.join(TOOLS_DIR, "gpt_tool.py")
            checks.append(("gpt_tool.py 存在", os.path.isfile(gpt_tool_path), gpt_tool_path))
            checks.append(("用户数据目录可写", os.path.isdir(USER_DATA_DIR), USER_DATA_DIR))
            checks.append(("缓存目录可写", os.path.isdir(CACHE_DIR), CACHE_DIR))
            checks.append(("工作目录可写", os.path.isdir(WORKSPACE_DIR), WORKSPACE_DIR))
            checks.append(("图标文件存在", os.path.isfile(APP_ICON_PATH), APP_ICON_PATH))
            if _WINDOWS_ONLY_ADDONS:
                bridge_root = _gl3224_bridge_root()
                for p in _gl3224_bridge_required_paths(bridge_root):
                    checks.append(("EMMC U3 PLUS bridge 脚本", os.path.isfile(p), p))
                u3_vendor = _gl3224_find_vendor_source()
                if u3_vendor:
                    for p in _gl3224_vendor_required_paths(u3_vendor):
                        checks.append(("EMMC U3 PLUS 拓展资源", os.path.isfile(p), p))
                else:
                    checks.append(
                        (
                            "EMMC U3 PLUS 拓展（应内置）",
                            False,
                            "Bundled package missing",
                        )
                    )
                mipi_root = _mipi_find_addon_root(mipi_addon_setting)
                if mipi_root:
                    for p in _mipi_required_paths(mipi_root):
                        checks.append(("MiPi 拓展资源存在", os.path.isfile(p), p))
                else:
                    stub = _mipi_stub_root()
                    checks.append(
                        (
                            "MiPi 拓展（可选·按需下载）",
                            True,
                            f"Full package not downloaded" + (f"; stub: {stub}" if stub else ""),
                        )
                    )
                ps_ok = False
                ps_detail = "powershell check skipped"
                try:
                    out = subprocess.check_output(
                        ["powershell", "-NoProfile", "-Command", "$PSVersionTable.PSVersion.ToString()"],
                        text=True,
                        errors="ignore",
                        timeout=5,
                        **_subprocess_kwargs(),
                    ).strip()
                    ps_ok = bool(out)
                    ps_detail = out or "empty"
                except Exception as e:
                    ps_detail = str(e)
                checks.append(("PowerShell 可用", ps_ok, ps_detail))
            else:
                checks.append(("平台", True, platform_paths.platform_id()))
                try:
                    from disk_backend import macos_helper_main as _macos_helper_main  # noqa: F401
                    helper_ok = True
                    helper_detail = (
                        sys.executable
                        if getattr(sys, "frozen", False)
                        else "disk_backend.macos_helper_main"
                    )
                except Exception as e:
                    helper_ok = False
                    helper_detail = str(e)
                checks.append(("macOS disk I/O helper", helper_ok, helper_detail))
                try:
                    subprocess.check_output(["diskutil", "list"], timeout=8, **_subprocess_kwargs())
                    checks.append(("diskutil 可用", True, "ok"))
                except Exception as e:
                    checks.append(("diskutil 可用", False, str(e)))
            return checks

        def _done(res, err, th):
            if err is not None:
                self.append_log(self._t(f"发布自检异常：{err}", f"Release self-check error: {err}"))
                return
            checks = res if isinstance(res, list) else []
            failed = 0
            for name, ok, detail in checks:
                if ok:
                    self.append_log(self._t(f"[自检通过] {name}: {detail}", f"[Self-check pass] {name}: {detail}"))
                else:
                    failed += 1
                    self.append_log(self._t(f"[自检失败] {name}: {detail}", f"[Self-check fail] {name}: {detail}"))
            if failed == 0:
                self.append_log(self._t("发布自检完成：全部通过。", "Release self-check finished: all checks passed."))
            else:
                self.append_log(
                    self._t(
                        f"发布自检完成：失败 {failed} 项，请根据日志修正。",
                        f"Release self-check finished: {failed} failed item(s), please fix according to logs.",
                    )
                )

        self._run_in_thread(_work, _done)

    def _load_ui_preferences(self):
        lang = str(self._settings.value("ui/language", LANG_ZH) or LANG_ZH)
        self._lang = lang if lang in (LANG_ZH, LANG_EN) else LANG_ZH
        speed_mode = str(self._settings.value("ui/speed_mode", "balanced"))
        eta_smooth_raw = self._settings.value("ui/eta_smooth", True)
        eta_smooth = str(eta_smooth_raw).lower() in ("1", "true", "yes", "on")
        mock_mode_raw = self._settings.value("ui/mock_mode", False)
        mock_mode = str(mock_mode_raw).lower() in ("1", "true", "yes", "on")
        mem_verify_raw = self._settings.value("ui/mem_verify_default", False)
        mem_verify = str(mem_verify_raw).lower() in ("1", "true", "yes", "on")
        mem_dry_raw = self._settings.value("ui/mem_dry_default", True)
        mem_dry = str(mem_dry_raw).lower() in ("1", "true", "yes", "on")
        batch_mode_raw = self._settings.value("ui/batch_ops_mode", False)
        self._batch_ops_mode = str(batch_mode_raw).lower() in ("1", "true", "yes", "on")
        self.btn_mode_single.setChecked(not self._batch_ops_mode)
        self.btn_mode_batch.setChecked(self._batch_ops_mode)
        img_batch_raw = self._settings.value("ui/image_batch_ops_mode", False)
        self._image_batch_ops_mode = str(img_batch_raw).lower() in ("1", "true", "yes", "on")
        self.btn_img_mode_single.setChecked(not self._image_batch_ops_mode)
        self.btn_img_mode_batch.setChecked(self._image_batch_ops_mode)
        idx = self.combo_speed_mode.findData(speed_mode)
        if idx >= 0:
            self.combo_speed_mode.setCurrentIndex(idx)
        self._eta_smooth_enabled = eta_smooth
        self.cb_mock.setChecked(mock_mode)
        self.cb_mem_verify.setChecked(mem_verify)
        self.cb_mem_dry.setChecked(mem_dry)
        nav_collapsed_raw = self._settings.value("ui/nav_collapsed", False)
        self._nav_collapsed = str(nav_collapsed_raw).lower() in ("1", "true", "yes", "on")
        # IO directory preferences. Existing installs did not have a root key;
        # derive it from their configured folders before falling back to WORKSPACE_DIR.
        workspace_root = str(self._settings.value("paths/workspace_root", "") or "").strip()
        if not workspace_root:
            workspace_root = self._legacy_workspace_root()
            self._settings.setValue("paths/workspace_root", workspace_root)
        workspace_root = platform_paths.ensure_workspace_layout(workspace_root)
        default_partition_dir = os.path.join(workspace_root, "partition_io")
        default_mem_dir = os.path.join(workspace_root, "memory_io")
        default_backup_dir = os.path.join(workspace_root, "backups")
        default_mipi_dir = os.path.join(workspace_root, "mipi_io")
        self._set_dir_if_missing("paths/partition_io_dir", default_partition_dir)
        self._set_dir_if_missing("paths/memory_io_dir", default_mem_dir)
        self._set_dir_if_missing("paths/backup_dir", default_backup_dir)
        self._set_dir_if_missing("paths/mipi_io_dir", default_mipi_dir)
        self._backend_base_url = str(self._settings.value("backend/base_url", BACKEND_DEFAULT_BASE) or BACKEND_DEFAULT_BASE).strip()
        self._auth_access_token = str(self._settings.value("auth/access_token", "") or "")
        self._auth_refresh_token = str(self._settings.value("auth/refresh_token", "") or "")
        self._auth_user_id = str(self._settings.value("auth/user_id", "") or "")
        self._auth_user_name = str(self._settings.value("auth/user_name", "") or "")
        self._auth_login_email = str(self._settings.value("auth/login_email", "") or "")
        self._license_status = str(self._settings.value("auth/license_status", "unlicensed") or "unlicensed")
        self._license_expire_at = str(self._settings.value("auth/license_expire_at", "") or "")
        self._legal_version = str(self._settings.value("legal/server_version", LEGAL_VERSION_FALLBACK) or LEGAL_VERSION_FALLBACK).strip()
        self._legal_user_agreement_url = str(
            self._settings.value("legal/user_agreement_url", LEGAL_USER_AGREEMENT_URL_FALLBACK) or LEGAL_USER_AGREEMENT_URL_FALLBACK
        ).strip()
        self._legal_privacy_policy_url = str(
            self._settings.value("legal/privacy_policy_url", LEGAL_PRIVACY_POLICY_URL_FALLBACK) or LEGAL_PRIVACY_POLICY_URL_FALLBACK
        ).strip()
        try:
            self._license_features = json.loads(str(self._settings.value("auth/license_features_json", "[]") or "[]"))
            if not isinstance(self._license_features, list):
                self._license_features = []
        except Exception:
            self._license_features = []
        # 升级兼容：已有令牌但从未写入联网校验时间时，从当前时刻起算离线宽限期，避免一升级就误判超时
        if self._auth_access_token:
            lo_raw = self._settings.value("auth/last_online_ok_at")
            if lo_raw is None or str(lo_raw).strip() == "":
                self._settings.setValue("auth/last_online_ok_at", float(time.time()))

    @QtCore.Slot()
    def _save_ui_preferences(self, *_args):
        self._settings.setValue("ui/language", self._lang)
        self._settings.setValue("ui/speed_mode", str(self.combo_speed_mode.currentData() or "balanced"))
        self._settings.setValue("ui/eta_smooth", bool(self._eta_smooth_enabled))
        self._settings.setValue("ui/mock_mode", bool(self.cb_mock.isChecked()))
        self._settings.setValue("ui/mem_verify_default", bool(self.cb_mem_verify.isChecked()))
        self._settings.setValue("ui/mem_dry_default", bool(self.cb_mem_dry.isChecked()))
        self._settings.setValue("ui/batch_ops_mode", bool(self._batch_ops_mode))
        self._settings.setValue("ui/image_batch_ops_mode", bool(self._image_batch_ops_mode))
        self._settings.setValue("ui/nav_collapsed", bool(self._nav_collapsed))
        self._settings.setValue("backend/base_url", self._backend_base_url.strip() or BACKEND_DEFAULT_BASE)

    def _set_dir_if_missing(self, key: str, default_path: str):
        p = str(self._settings.value(key, "") or "").strip()
        if not p:
            p = default_path
            self._settings.setValue(key, p)
        os.makedirs(p, exist_ok=True)

    def _get_dir(self, key: str, fallback: str) -> str:
        p = str(self._settings.value(key, fallback) or fallback).strip()
        if not p:
            p = fallback
        os.makedirs(p, exist_ok=True)
        return p

    def _legacy_workspace_root(self) -> str:
        """Infer the root used before paths/workspace_root existed."""
        configured = [
            str(self._settings.value("paths/partition_io_dir", "") or "").strip(),
            str(self._settings.value("paths/memory_io_dir", "") or "").strip(),
            str(self._settings.value("paths/backup_dir", "") or "").strip(),
        ]
        paths = [os.path.abspath(p) for p in configured if p]
        if len(paths) == 3:
            try:
                common = os.path.abspath(os.path.commonpath(paths))
                if common and os.path.dirname(common) != common:
                    return common
            except ValueError:
                pass
        part = paths[0] if paths else ""
        if part and os.path.basename(part).lower() == "partition_io":
            return os.path.dirname(part)
        return os.path.abspath(WORKSPACE_DIR)

    def _file_graph_scan_roots(self) -> List[str]:
        roots = [
            self._partition_io_dir(),
            self._memory_io_dir(),
            self._backup_dir(),
            self._mipi_io_dir(),
        ]
        out: List[str] = []
        seen = set()
        for r in roots:
            try:
                ap = os.path.abspath(r)
            except Exception:
                continue
            if not ap or ap in seen:
                continue
            seen.add(ap)
            out.append(ap)
        return out

    def _file_graph_device_ctx(self, *, prefer_android: bool = True) -> Dict[str, Any]:
        """Build match keys / display name for the currently selected disk."""
        d = self.current_disk()
        ctx: Dict[str, Any] = {"type": "storage"}
        keys: Dict[str, str] = {}
        if d is not None:
            if d.serial_number:
                keys["disk_serial"] = str(d.serial_number).strip()
            if d.pnp_device_id:
                keys["pnp_device_id"] = str(d.pnp_device_id).strip()
            if d.model:
                keys["disk_model"] = str(d.model).strip()
            ctx["name"] = (d.short_title or d.model or d.friendly_name or f"PhysicalDrive{d.number}").strip()
        payload = getattr(self, "_device_info_payload", None) or {}
        android = payload.get("android") if isinstance(payload, dict) else None
        if prefer_android and isinstance(android, dict):
            model = str(android.get("phone_model") or "").strip()
            vendor = str(android.get("phone_vendor") or "").strip()
            if model:
                keys["android_model"] = model
            if vendor:
                keys["android_vendor"] = vendor
            if model or vendor:
                ctx["name"] = " ".join(x for x in (vendor, model) if x).strip() or ctx.get("name")
                ctx["type"] = "phone_board"
        ctx["match_keys"] = keys
        return ctx

    def _file_graph_record(
        self,
        path: str,
        *,
        related_path: Optional[str] = None,
        file_relation: Optional[str] = None,
        note: str = "",
        device_ctx: Optional[Dict[str, Any]] = None,
        use_device: bool = True,
    ) -> None:
        store = getattr(self, "_file_graph_store", None)
        if store is None or not path:
            return
        try:
            ctx = device_ctx if device_ctx is not None else (self._file_graph_device_ctx() if use_device else None)
            store.record_output(
                path,
                ctx,
                related_path=related_path,
                file_relation=file_relation,
                note=note,
            )
        except Exception as e:
            try:
                self.append_log(self._t(f"文件图谱登记失败：{e}", f"File graph record failed: {e}"))
            except Exception:
                pass

    def _try_refresh_access_token(self) -> bool:
        """Refresh access JWT via refresh_token. Returns True if a new access token was stored."""
        if not getattr(self, "_auth_refresh_token", ""):
            return False
        try:
            r = self._api_request(
                "POST",
                "/auth/refresh",
                {"refresh_token": self._auth_refresh_token},
                timeout=15,
            )
            d = r.get("data") if isinstance(r, dict) else None
            if not isinstance(d, dict):
                return False
            tok = str(d.get("access_token") or "").strip()
            if not tok:
                return False
            self._auth_access_token = tok
            if d.get("refresh_token"):
                self._auth_refresh_token = str(d.get("refresh_token") or "")
            self._settings.setValue("auth/access_token", self._auth_access_token)
            if getattr(self, "_auth_refresh_token", ""):
                self._settings.setValue("auth/refresh_token", self._auth_refresh_token)
            return True
        except ApiHttpError as e:
            if e.code in {"LIC_003", "LIC_004"}:
                self._force_logout_device_unbound()
            return False
        except Exception:
            return False

    def _present_gift_entitlements(self, entitlements: list) -> None:
        """激活附赠礼包后提示；若应用管理面板已加载则刷新待领取。"""
        panel = getattr(self, "_apps_panel", None)
        if panel is not None and hasattr(panel, "present_gift_entitlements"):
            try:
                panel.present_gift_entitlements(entitlements)
                return
            except Exception:
                pass
        lines = []
        for e in entitlements or []:
            if not isinstance(e, dict):
                continue
            title = str(e.get("app_title") or e.get("app_id") or "")
            spec = str(e.get("spec_name") or e.get("spec_id") or "")
            lines.append(f"· {title} / {spec}")
        if not lines:
            return
        QtWidgets.QMessageBox.information(
            self,
            self._t("礼包已到账", "Gift pack granted"),
            self._t(
                "已获得以下领取权，请到「应用」商店点「领取」：\n" + "\n".join(lines),
                "Claim these in the Apps store:\n" + "\n".join(lines),
            ),
        )

    def _try_activate_gift_pack_card(self, card_key: str, set_hint, route_page) -> bool:
        """授权卡失败时尝试激活独立礼包卡；成功返回 True。"""
        try:
            res = self._api_request(
                "POST",
                "/store/gift-packs/activate",
                {"card_key": card_key},
                self._auth_access_token,
            )
            data = res.get("data") or {}
            ents = data.get("entitlements") if isinstance(data.get("entitlements"), list) else []
            self._present_gift_entitlements(ents)
            set_hint(
                f"礼包卡激活成功，可领取 {len(ents)} 项",
                f"Gift pack activated; {len(ents)} item(s) to claim",
            )
            route_page()
            return True
        except Exception:
            return False

    def _cloud_api_request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        bearer_token: Optional[str] = None,
        timeout: int = 20,
    ) -> Dict[str, Any]:
        """Like _api_request but auto-refresh once on AUTH_006（云同步 / 商店卡密购买等需登录接口）。"""
        try:
            return self._api_request(method, path, payload, bearer_token, timeout=timeout)
        except RuntimeError as e:
            msg = str(e)
            if "AUTH_006" in msg and self._try_refresh_access_token():
                return self._api_request(
                    method,
                    path,
                    payload,
                    getattr(self, "_auth_access_token", "") or "",
                    timeout=timeout,
                )
            raise

    def _cloud_client(self) -> CloudSyncClient:
        return CloudSyncClient(self._cloud_api_request, lambda: getattr(self, "_auth_access_token", "") or "")

    def _cloud_require_login(self) -> bool:
        if getattr(self, "_auth_access_token", ""):
            return True
        QtWidgets.QMessageBox.information(
            self,
            self._t("云同步", "Cloud Sync"),
            self._t("请先登录后再使用云同步。", "Please sign in before using cloud sync."),
        )
        return False

    def _cloud_run_with_progress(self, title: str, work_fn, *, mode: str = "upload"):
        """Run work_fn(progress_cb) with a styled transfer dialog and progress bar."""
        dlg = CloudTransferDialog(self, title=title, mode=mode)
        dlg.show()
        QtWidgets.QApplication.processEvents(QtCore.QEventLoop.ProcessEventsFlag.AllEvents, 50)

        def _progress(
            done: int,
            total: int,
            name: str = "",
            bytes_done: int = 0,
            bytes_total: int = 0,
        ) -> None:
            dlg.update_progress(done, total, name, bytes_done, bytes_total)

        try:
            return work_fn(_progress)
        finally:
            dlg.close()
            dlg.deleteLater()

    def _cloud_push_profile(self) -> Dict[str, Any]:
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            raise RuntimeError(self._t("文件图谱未初始化", "File graph not ready"))
        client = self._cloud_client()
        payload = export_file_graph_profile(store)
        ver_raw = self._settings.value("cloud/profile_version", 0)
        try:
            ver = int(ver_raw or 0)
        except Exception:
            ver = 0
        try:
            res = client.put_profile(payload, version=ver if ver > 0 else None)
        except CloudSyncError as e:
            if e.code == "CLOUD_003":
                # Conflict: pull then retry once with server version
                remote = client.get_profile()
                remote_ver = int(remote.get("version") or 0)
                res = client.put_profile(payload, version=remote_ver if remote_ver > 0 else None)
            else:
                raise
        new_ver = int(res.get("version") or 0)
        self._settings.setValue("cloud/profile_version", new_ver)
        self._settings.setValue("cloud/last_profile_sync_at", datetime.now().isoformat(timespec="seconds"))
        try:
            self._cloud_push_device_snapshot_silent()
        except Exception:
            pass
        return res

    def _cloud_entity_type_label(self, et: str) -> str:
        labels = {
            "drone": self._t("无人机", "Drone"),
            "phone_board": self._t("手机主板", "Phone board"),
            "robot_board": self._t("机器人主板", "Robot board"),
            "pc": self._t("电脑设备", "PC"),
            "storage": self._t("存储盘", "Storage"),
            "other": self._t("其他", "Other"),
        }
        return labels.get(str(et or "other"), str(et or ""))

    def _cloud_pick_cloud_entities_dialog(
        self,
        payload: Dict[str, Any],
        *,
        mode: str = "pull",
        vault_counts: Optional[Dict[str, int]] = None,
        extra_rows: Optional[List[Tuple[str, str]]] = None,
    ) -> Optional[List[str]]:
        """Multi-select cloud devices before merge. Returns selected ids, or None if cancelled."""
        entities = [e for e in (payload.get("entities") or []) if isinstance(e, dict) and e.get("id")]
        links = [lk for lk in (payload.get("links") or []) if isinstance(lk, dict)]
        file_count_by_eid: Dict[str, int] = {}
        for lk in links:
            sk, dk = str(lk.get("src_kind") or ""), str(lk.get("dst_kind") or "")
            sid, did = str(lk.get("src_id") or ""), str(lk.get("dst_id") or "")
            if sk == "file" and dk == "entity" and did:
                file_count_by_eid[did] = file_count_by_eid.get(did, 0) + 1
            elif dk == "file" and sk == "entity" and sid:
                file_count_by_eid[sid] = file_count_by_eid.get(sid, 0) + 1

        store = getattr(self, "_file_graph_store", None)
        local_ids = set()
        if store is not None:
            try:
                local_ids = {str(e.get("id")) for e in (store.list_entities() or []) if e.get("id")}
            except Exception:
                local_ids = set()

        is_restore = mode == "restore"
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(
            self._t("一键恢复 — 选择设备", "Restore wizard — devices")
            if is_restore
            else self._t("拉取档案 — 选择设备", "Pull profile — devices")
        )
        dlg.resize(480, 420)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)

        sub = QtWidgets.QLabel(
            self._t(
                "仅合并勾选设备；未勾选的本机档案保持不变。并下载所选设备的云文件。",
                "Only merge checked devices; unchecked local archives stay unchanged. Then download their cloud files.",
            )
            if is_restore
            else self._t(
                "仅合并勾选设备；未勾选的本机档案保持不变。本地不存在的文件会标记为缺失。",
                "Only merge checked devices; unchecked local archives stay unchanged. Missing local files are marked.",
            )
        )
        sub.setWordWrap(True)
        sub.setStyleSheet("color: #6B7280;")
        lay.addWidget(sub)

        tools = QtWidgets.QHBoxLayout()
        btn_all = QtWidgets.QPushButton(self._t("全选", "Select all"))
        btn_all.setObjectName("ghostBtn")
        btn_none = QtWidgets.QPushButton(self._t("全不选", "Select none"))
        btn_none.setObjectName("ghostBtn")
        lb_count = QtWidgets.QLabel("")
        lb_count.setStyleSheet("color: #6B7280;")
        tools.addWidget(btn_all)
        tools.addWidget(btn_none)
        tools.addStretch(1)
        tools.addWidget(lb_count)
        lay.addLayout(tools)

        lst = QtWidgets.QListWidget()
        vc = vault_counts or {}

        def _add_row(eid: str, label: str, checked: bool = True) -> None:
            item = QtWidgets.QListWidgetItem(label)
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, eid)
            lst.addItem(item)

        for ent in sorted(entities, key=lambda e: str(e.get("name") or "").lower()):
            eid = str(ent.get("id") or "")
            nm = str(ent.get("name") or eid[:8])
            typ = self._cloud_entity_type_label(str(ent.get("type") or "other"))
            n_files = int(ent.get("file_count") or file_count_by_eid.get(eid, 0) or 0)
            parts = [f"{nm}", f"{typ} · {n_files} {self._t('个文件', 'files')}"]
            if eid in vc:
                parts.append(self._t(f"云文件 {vc[eid]}", f"{vc[eid]} cloud"))
            if eid in local_ids:
                parts.append(self._t("本机已有", "on this PC"))
            _add_row(eid, " — ".join([parts[0], " · ".join(parts[1:])]))

        for eid, label in extra_rows or []:
            _add_row(str(eid), str(label), True)

        lay.addWidget(lst, 1)

        def _refresh_count() -> None:
            n = sum(
                1
                for i in range(lst.count())
                if lst.item(i).checkState() == QtCore.Qt.CheckState.Checked
            )
            lb_count.setText(self._t(f"已选 {n} / {lst.count()}", f"{n} / {lst.count()} selected"))

        def _set_all(checked: bool) -> None:
            st = QtCore.Qt.CheckState.Checked if checked else QtCore.Qt.CheckState.Unchecked
            for i in range(lst.count()):
                lst.item(i).setCheckState(st)
            _refresh_count()

        btn_all.clicked.connect(lambda: _set_all(True))
        btn_none.clicked.connect(lambda: _set_all(False))
        lst.itemChanged.connect(lambda *_: _refresh_count())
        _refresh_count()

        btn_row = QtWidgets.QHBoxLayout()
        btn_row.addStretch(1)
        btn_cancel = QtWidgets.QPushButton(self._t("取消", "Cancel"))
        btn_cancel.setObjectName("ghostBtn")
        btn_ok = QtWidgets.QPushButton(
            self._t("合并并下载", "Merge & download") if is_restore else self._t("拉取所选", "Pull selected")
        )
        btn_ok.setObjectName("primaryBtn")
        btn_ok.setDefault(True)
        btn_row.addWidget(btn_cancel)
        btn_row.addWidget(btn_ok)
        lay.addLayout(btn_row)

        selected_holder: List[Optional[List[str]]] = [None]

        def _on_ok() -> None:
            ids = [
                str(lst.item(i).data(QtCore.Qt.ItemDataRole.UserRole) or "")
                for i in range(lst.count())
                if lst.item(i).checkState() == QtCore.Qt.CheckState.Checked
            ]
            ids = [x for x in ids if x]
            if not ids:
                QtWidgets.QMessageBox.information(
                    dlg,
                    self._t("选择设备", "Select devices"),
                    self._t("请至少选择一台设备。", "Select at least one device."),
                )
                return
            selected_holder[0] = ids
            dlg.accept()

        btn_ok.clicked.connect(_on_ok)
        btn_cancel.clicked.connect(dlg.reject)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return None
        return selected_holder[0]

    def _cloud_pull_profile(self) -> Dict[str, Any]:
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            raise RuntimeError(self._t("文件图谱未初始化", "File graph not ready"))
        client = self._cloud_client()
        remote = client.get_profile()
        payload = remote.get("payload")
        if not payload or not isinstance(payload, dict):
            return {"empty": True, "version": int(remote.get("version") or 0)}
        ents = [e for e in (payload.get("entities") or []) if isinstance(e, dict) and e.get("id")]
        if not ents:
            return {"empty": True, "version": int(remote.get("version") or 0)}
        selected = self._cloud_pick_cloud_entities_dialog(payload, mode="pull")
        if selected is None:
            return {"cancelled": True, "version": int(remote.get("version") or 0)}
        stats = import_file_graph_profile(
            store, payload, mark_files_missing=True, entity_ids=selected
        )
        self._settings.setValue("cloud/profile_version", int(remote.get("version") or 0))
        self._settings.setValue("cloud/last_profile_sync_at", datetime.now().isoformat(timespec="seconds"))
        fgp = getattr(self, "_file_graph_page", None)
        if fgp is not None:
            try:
                fgp.reload_graph()
            except Exception:
                pass
        try:
            self._cloud_push_device_snapshot_silent()
        except Exception:
            pass
        return {
            "empty": False,
            "version": int(remote.get("version") or 0),
            "stats": stats,
            "selected_entity_ids": selected,
        }

    def _cloud_upload_files_flow(
        self,
        *,
        entity_id: str = "",
        file_ids: Optional[List[str]] = None,
        include_large: Optional[bool] = None,
    ) -> Dict[str, Any]:
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            raise RuntimeError(self._t("文件图谱未初始化", "File graph not ready"))
        client = self._cloud_client()
        try:
            quota = client.get_quota()
        except CloudSyncError as e:
            raise RuntimeError(f"{e.code}: {e.message}") from e
        if int(quota.get("limit_bytes") or 0) <= 0:
            raise CloudSyncError("CLOUD_QUOTA_001", self._t("当前权益无云空间配额", "No cloud quota on current plan"))

        cand = collect_upload_candidates(
            store,
            entity_id=entity_id,
            file_ids=file_ids,
            include_large=False,
        )
        if include_large is None and cand["skipped_large"]:
            names = "\n".join(
                f"- {x.get('display_name') or x.get('path')} ({cloud_format_bytes(int(x.get('size') or 0))})"
                for x in cand["skipped_large"][:8]
            )
            more = "" if len(cand["skipped_large"]) <= 8 else f"\n… (+{len(cand['skipped_large'])-8})"
            ans = QtWidgets.QMessageBox.question(
                self,
                self._t("大文件默认跳过", "Large files skipped"),
                self._t(
                    f"以下 memory_io 大文件（>512MB）默认不上传，是否一并上传？\n\n{names}{more}",
                    f"These large memory_io files (>512MB) are skipped by default. Upload them too?\n\n{names}{more}",
                ),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No | QtWidgets.QMessageBox.Cancel,
                QtWidgets.QMessageBox.No,
            )
            if ans == QtWidgets.QMessageBox.Cancel:
                return {"cancelled": True}
            include_large = ans == QtWidgets.QMessageBox.Yes
        if include_large:
            cand = collect_upload_candidates(
                store,
                entity_id=entity_id,
                file_ids=file_ids,
                include_large=True,
            )
        if not cand["upload"]:
            return {
                "uploaded": 0,
                "message": self._t("没有可上传的本地文件。", "No local files to upload."),
                "skipped_missing": len(cand["skipped_missing"]),
                "skipped_large": len(cand["skipped_large"]),
            }
        need = int(cand["total_bytes"])
        used = int(quota.get("used_bytes") or 0)
        limit = int(quota.get("limit_bytes") or 0)
        # Precheck is approximate (dedupe may reduce); still block obvious overages.
        if used + need > limit:
            raise CloudSyncError(
                "CLOUD_QUOTA_001",
                self._t(
                    f"云空间不足：还需约 {cloud_format_bytes(need)}，当前 {cloud_format_bytes(used)} / {cloud_format_bytes(limit)}。"
                    f"请升级会员或删除云端文件。",
                    f"Cloud quota exceeded: need ~{cloud_format_bytes(need)}, "
                    f"used {cloud_format_bytes(used)} / {cloud_format_bytes(limit)}.",
                ),
                {"used_bytes": used, "limit_bytes": limit, "need_bytes": need},
            )
        summary = self._t(
            f"将上传 {len(cand['upload'])} 个文件（约 {cloud_format_bytes(need)}）。\n{cloud_quota_hint(quota)}",
            f"Upload {len(cand['upload'])} files (~{cloud_format_bytes(need)}).\n{cloud_quota_hint(quota)}",
        )
        if (
            QtWidgets.QMessageBox.question(
                self,
                self._t("同步到云端", "Upload to cloud"),
                summary,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.Yes,
            )
            != QtWidgets.QMessageBox.Yes
        ):
            return {"cancelled": True}

        def _work(progress_cb):
            return upload_candidates(
                client,
                store,
                cand["upload"],
                entity_id=entity_id,
                progress_cb=progress_cb,
            )

        result = self._cloud_run_with_progress(
            self._t("上传到云端", "Upload to cloud"),
            _work,
            mode="upload",
        )
        # Keep profile metadata in sync after vault uploads
        try:
            self._cloud_push_profile()
        except Exception:
            pass
        return result

    def _cloud_restore_entity_flow(self, entity_id: str) -> Dict[str, Any]:
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            raise RuntimeError(self._t("文件图谱未初始化", "File graph not ready"))
        if not entity_id:
            raise RuntimeError(self._t("请先选择设备", "Select a device first"))
        client = self._cloud_client()
        vault = client.list_vault(entity_id)
        items = list(vault.get("items") or [])
        if not items:
            return {"restored": 0, "message": self._t("该设备暂无云端文件。", "No cloud files for this device.")}

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("从云端恢复", "Restore from cloud"))
        dlg.resize(480, 420)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(
            QtWidgets.QLabel(
                self._t("勾选要下载到本机 workspace 的文件：", "Select files to download into workspace:")
            )
        )
        lst = QtWidgets.QListWidget()
        for ref in items:
            obj = ref.get("object") or {}
            size = int(obj.get("size_bytes") or 0)
            label = f"{ref.get('display_name') or ref.get('logical_path')}  ({cloud_format_bytes(size)})"
            item = QtWidgets.QListWidgetItem(label)
            item.setFlags(item.flags() | QtCore.Qt.ItemFlag.ItemIsUserCheckable)
            item.setCheckState(QtCore.Qt.CheckState.Checked)
            item.setData(QtCore.Qt.ItemDataRole.UserRole, ref)
            lst.addItem(item)
        lay.addWidget(lst, 1)
        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        lay.addWidget(btns)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return {"cancelled": True}
        selected = []
        for i in range(lst.count()):
            it = lst.item(i)
            if it.checkState() == QtCore.Qt.CheckState.Checked:
                selected.append(it.data(QtCore.Qt.ItemDataRole.UserRole))
        if not selected:
            return {"cancelled": True}

        return self._cloud_restore_refs(
            selected,
            entity_id=entity_id,
            title=self._t("从云端恢复", "Restore from cloud"),
        )

    def _cloud_vault_status(self, entity_id: str = "") -> Dict[str, Any]:
        """Return vault index for graph badges. Empty if not logged in (no prompt)."""
        empty = {"by_fingerprint": {}, "by_path": {}, "items": [], "logged_in": False}
        if not getattr(self, "_auth_access_token", ""):
            return empty
        try:
            vault = self._cloud_client().list_vault(entity_id or "")
        except Exception:
            return empty
        items = list(vault.get("items") or [])
        by_fp: Dict[str, Any] = {}
        by_path: Dict[str, Any] = {}
        for ref in items:
            if not isinstance(ref, dict):
                continue
            obj = ref.get("object") if isinstance(ref.get("object"), dict) else {}
            meta = {
                "ref_id": str(ref.get("ref_id") or ""),
                "fingerprint": str(ref.get("fingerprint") or ""),
                "logical_path": str(ref.get("logical_path") or ""),
                "display_name": str(ref.get("display_name") or ""),
                "created_at": str(ref.get("created_at") or ""),
                "size_bytes": int(obj.get("size_bytes") or 0),
                "entity_id": str(ref.get("entity_id") or ""),
                "ref_count": int(ref.get("ref_count") or 1),
            }
            fp = (meta["fingerprint"] or "").strip().lower()
            if fp:
                prev = by_fp.get(fp)
                if (not prev) or str(meta["created_at"]) >= str(prev.get("created_at") or ""):
                    by_fp[fp] = meta
            path = (meta["logical_path"] or "").replace("\\", "/").strip().lower()
            if path:
                prev = by_path.get(path)
                if (not prev) or str(meta["created_at"]) >= str(prev.get("created_at") or ""):
                    by_path[path] = meta
        quota = vault.get("quota") if isinstance(vault.get("quota"), dict) else {}
        if not quota:
            try:
                quota = self._cloud_client().get_quota()
            except Exception:
                quota = {}
        return {
            "by_fingerprint": by_fp,
            "by_path": by_path,
            "items": items,
            "logged_in": True,
            "count": len(items),
            "quota": quota,
        }

    def _cloud_open_vault_manager(self, entity_id: str = "") -> Dict[str, Any]:
        if not self._cloud_require_login():
            return {"cancelled": True}
        dlg = VaultManagerDialog(
            self,
            client=self._cloud_client(),
            store=getattr(self, "_file_graph_store", None),
            t=self._t,
            on_expand_quota=lambda: self.on_open_auth_center(start_page="renew"),
            entity_id=entity_id or "",
        )
        dlg.exec()
        fgp = getattr(self, "_file_graph_page", None)
        if fgp is not None:
            try:
                fgp.reload_graph()
            except Exception:
                pass
        return {"ok": True}

    def _cloud_delete_file_ref(self, ref_id: str) -> Dict[str, Any]:
        """Soft-delete vault ref into recycle bin; show shared-refcount hint."""
        if not self._cloud_require_login():
            return {"cancelled": True}
        rid = (ref_id or "").strip()
        if not rid:
            raise CloudSyncError("CLOUD_404", self._t("缺少云端引用", "Missing cloud ref"))
        # Prefetch ref_count from vault list for messaging
        ref_count = 1
        try:
            vault = self._cloud_client().list_vault("")
            for item in vault.get("items") or []:
                if isinstance(item, dict) and str(item.get("ref_id")) == rid:
                    ref_count = int(item.get("ref_count") or 1)
                    break
        except Exception:
            pass
        if ref_count > 1:
            msg = self._t(
                "该内容仍被其他路径/设备引用。移入回收站仅移除本关联；"
                "恢复后仍共享同一份内容。不会立即删除云端文件。\n\n确认移入回收站？",
                "This content is still referenced elsewhere. Moving to trash only removes this link; "
                "after restore it still shares the same blob. Confirm?",
            )
        else:
            msg = self._t(
                "将移入云端回收站（默认 30 天可恢复）。回收站内仍占用配额；"
                "期满或清空且无其它引用后才删除文件并释放空间。\n\n确认？",
                "Move to cloud trash (default 30 days). Trash still counts toward quota; "
                "blob is removed only after purge with no remaining refs. Confirm?",
            )
        if (
            QtWidgets.QMessageBox.question(self, self._t("移入云端回收站", "Move to cloud trash"), msg)
            != QtWidgets.QMessageBox.Yes
        ):
            return {"cancelled": True}
        result = self._cloud_client().delete_ref(rid)
        shared = bool(result.get("shared")) or int(result.get("ref_count") or 0) > 0
        QtWidgets.QMessageBox.information(
            self,
            self._t("已移入回收站", "Moved to trash"),
            self._t(
                "已移入云端回收站。"
                + ("内容仍被其他引用共享。" if shared else "独享内容将在清空或到期后释放配额。"),
                "Moved to cloud trash."
                + (" Content remains shared." if shared else " Exclusive blob freed on purge/expiry."),
            ),
        )
        return result

    def _cloud_conflict_cb_factory(self) -> Any:
        """Per-file overwrite/skip/save_as dialog; optional apply-to-rest within one restore session."""
        state: Dict[str, Any] = {"apply": None}  # None | overwrite|skip|save_as

        def _ask(dest: str, ref: Dict[str, Any]) -> str:
            if state["apply"]:
                return str(state["apply"])
            name = str(ref.get("display_name") or ref.get("logical_path") or os.path.basename(dest))
            dlg = QtWidgets.QDialog(self)
            dlg.setWindowTitle(self._t("文件冲突", "File conflict"))
            dlg.resize(440, 220)
            lay = QtWidgets.QVBoxLayout(dlg)
            lay.addWidget(
                QtWidgets.QLabel(
                    self._t(
                        f"本地已存在同名文件：\n{dest}\n\n云端：{name}\n请选择处理方式：",
                        f"Local file already exists:\n{dest}\n\nCloud: {name}\nChoose:",
                    )
                )
            )
            cb_apply = QtWidgets.QCheckBox(
                self._t("对后续冲突沿用本次选择", "Apply this choice to remaining conflicts")
            )
            lay.addWidget(cb_apply)
            row = QtWidgets.QHBoxLayout()
            btn_over = QtWidgets.QPushButton(self._t("覆盖", "Overwrite"))
            btn_skip = QtWidgets.QPushButton(self._t("跳过", "Skip"))
            btn_as = QtWidgets.QPushButton(self._t("另存为", "Save as"))
            row.addWidget(btn_over)
            row.addWidget(btn_skip)
            row.addWidget(btn_as)
            lay.addLayout(row)
            chosen: Dict[str, str] = {"v": "skip"}

            def _pick(v: str):
                chosen["v"] = v
                if cb_apply.isChecked():
                    state["apply"] = v
                dlg.accept()

            btn_over.clicked.connect(lambda: _pick("overwrite"))
            btn_skip.clicked.connect(lambda: _pick("skip"))
            btn_as.clicked.connect(lambda: _pick("save_as"))
            if dlg.exec() != QtWidgets.QDialog.Accepted:
                return "skip"
            return chosen["v"]

        return _ask

    def _cloud_restore_refs(
        self,
        refs: List[Dict[str, Any]],
        *,
        entity_id: str = "",
        title: Optional[str] = None,
    ) -> Dict[str, Any]:
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            raise RuntimeError(self._t("文件图谱未初始化", "File graph not ready"))
        client = self._cloud_client()
        conflict_cb = self._cloud_conflict_cb_factory()

        def _work(progress_cb):
            return restore_vault_refs(
                client,
                store,
                refs,
                entity_id=entity_id,
                progress_cb=progress_cb,
                conflict_cb=conflict_cb,
            )

        result = self._cloud_run_with_progress(
            title or self._t("从云端恢复", "Restore from cloud"),
            _work,
            mode="download",
        )
        fgp = getattr(self, "_file_graph_page", None)
        if fgp is not None:
            try:
                fgp.reload_graph()
            except Exception:
                pass
        try:
            self._cloud_push_device_snapshot_silent()
        except Exception:
            pass
        return result

    def _cloud_maybe_prompt_restore_wizard(self) -> None:
        """After login: if remote profile newer than local, offer one-click restore wizard."""
        if not getattr(self, "_auth_access_token", ""):
            return
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            return
        try:
            client = self._cloud_client()
            remote = client.get_profile()
        except Exception:
            return
        remote_ver = int(remote.get("version") or 0)
        if remote_ver <= 0 or not remote.get("payload"):
            return
        try:
            local_ver = int(self._settings.value("cloud/profile_version", 0) or 0)
        except Exception:
            local_ver = 0
        try:
            dismissed = int(self._settings.value("cloud/restore_dismissed_version", 0) or 0)
        except Exception:
            dismissed = 0
        if remote_ver <= local_ver:
            return
        if remote_ver <= dismissed:
            return
        # Always prompt when cloud is newer (empty local or stale)
        ans = QtWidgets.QMessageBox.question(
            self,
            self._t("云端设备档案有更新", "Cloud archive updated"),
            self._t(
                f"检测到云端设备档案（版本 {remote_ver}）新于本机（版本 {local_ver}）。\n"
                f"是否打开「一键恢复」向导？可拉取档案并下载关联文件。",
                f"Cloud archive (v{remote_ver}) is newer than local (v{local_ver}).\n"
                f"Open the one-click restore wizard?",
            ),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.Yes,
        )
        if ans != QtWidgets.QMessageBox.Yes:
            self._settings.setValue("cloud/restore_dismissed_version", remote_ver)
            return
        self._cloud_run_restore_wizard(prefetched_profile=remote)

    def _cloud_run_restore_wizard(self, *, prefetched_profile: Optional[Dict[str, Any]] = None) -> Dict[str, Any]:
        """Pick devices → import selected profile subset → download vault with conflict prompts."""
        if not self._cloud_require_login():
            return {"cancelled": True}
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            raise RuntimeError(self._t("文件图谱未初始化", "File graph not ready"))
        client = self._cloud_client()

        try:
            remote = prefetched_profile if (prefetched_profile and prefetched_profile.get("payload")) else client.get_profile()
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._t("拉取档案失败", "Pull failed"), str(e))
            return {"error": str(e)}

        payload = remote.get("payload") if isinstance(remote, dict) else None
        if not payload or not isinstance(payload, dict):
            QtWidgets.QMessageBox.information(
                self,
                self._t("一键恢复", "Restore wizard"),
                self._t("云端暂无设备档案。", "No cloud archive yet."),
            )
            return {"empty": True, "version": int((remote or {}).get("version") or 0)}

        ents = [e for e in (payload.get("entities") or []) if isinstance(e, dict) and e.get("id")]
        if not ents:
            QtWidgets.QMessageBox.information(
                self,
                self._t("一键恢复", "Restore wizard"),
                self._t("云端暂无设备档案。", "No cloud archive yet."),
            )
            return {"empty": True, "version": int(remote.get("version") or 0)}

        by_entity: Dict[str, List[Dict[str, Any]]] = {}
        vault_counts: Dict[str, int] = {}
        try:
            vault = client.list_vault("")
            items = [x for x in (vault.get("items") or []) if isinstance(x, dict)]
            for ref in items:
                eid = str(ref.get("entity_id") or "") or "__none__"
                by_entity.setdefault(eid, []).append(ref)
            vault_counts = {k: len(v) for k, v in by_entity.items() if k != "__none__"}
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._t("列举云文件失败", "List vault failed"), str(e))
            return {"error": str(e)}

        extra_rows: List[Tuple[str, str]] = []
        if by_entity.get("__none__"):
            n = len(by_entity["__none__"])
            extra_rows.append(
                (
                    "__none__",
                    self._t(f"未关联设备 — 云文件 {n}", f"Unlinked — {n} cloud files"),
                )
            )

        selected = self._cloud_pick_cloud_entities_dialog(
            payload,
            mode="restore",
            vault_counts=vault_counts,
            extra_rows=extra_rows or None,
        )
        if selected is None:
            return {"cancelled": True}

        import_ids = [x for x in selected if x != "__none__"]
        try:
            stats = import_file_graph_profile(
                store, payload, mark_files_missing=True, entity_ids=import_ids
            )
            self._settings.setValue("cloud/profile_version", int(remote.get("version") or 0))
            self._settings.setValue("cloud/last_profile_sync_at", datetime.now().isoformat(timespec="seconds"))
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._t("拉取档案失败", "Pull failed"), str(e))
            return {"error": str(e)}

        fgp = getattr(self, "_file_graph_page", None)
        if fgp is not None:
            try:
                fgp.reload_graph()
            except Exception:
                pass

        selected_eids = list(selected)
        selected_refs: List[Dict[str, Any]] = []
        for eid in selected_eids:
            selected_refs.extend(by_entity.get(eid, []))

        if not selected_refs:
            QtWidgets.QMessageBox.information(
                self,
                self._t("恢复完成", "Restore done"),
                self._t(
                    f"档案已合并（设备 {stats.get('entities', 0)}）。所选设备暂无云端文件可下载。",
                    f"Archive merged ({stats.get('entities', 0)} devices). No cloud files to download for selection.",
                ),
            )
            try:
                self._cloud_push_device_snapshot_silent()
            except Exception:
                pass
            return {"pulled": True, "restored": 0, "stats": stats, "selected_entity_ids": selected}

        conflict_cb = self._cloud_conflict_cb_factory()

        def _work(progress_cb):
            all_items = []
            for eid in selected_eids:
                for ref in by_entity.get(eid, []):
                    r = dict(ref)
                    r["_restore_entity_id"] = "" if eid == "__none__" else eid
                    all_items.append(r)
            out = {"restored": 0, "skipped": 0, "errors": [], "total": len(all_items)}
            groups: Dict[str, List[Dict[str, Any]]] = {}
            for r in all_items:
                groups.setdefault(str(r.get("_restore_entity_id") or ""), []).append(r)
            done_base = 0

            def _wrap_cb(offset, total_all):
                def _inner(done, total, name="", bd=0, bt=0):
                    progress_cb(offset + done, total_all, name, bd, bt)

                return _inner

            for eid, refs_g in groups.items():
                part = restore_vault_refs(
                    client,
                    store,
                    refs_g,
                    entity_id=eid,
                    progress_cb=_wrap_cb(done_base, len(all_items)),
                    conflict_cb=conflict_cb,
                )
                out["restored"] += int(part.get("restored") or 0)
                out["skipped"] += int(part.get("skipped") or 0)
                out["errors"].extend(list(part.get("errors") or []))
                done_base += len(refs_g)
            return out

        result = self._cloud_run_with_progress(
            self._t("一键恢复 — 下载文件", "Restore wizard — download"),
            _work,
            mode="download",
        )
        if fgp is not None:
            try:
                fgp.reload_graph()
            except Exception:
                pass
        try:
            self._cloud_push_device_snapshot_silent()
        except Exception:
            pass
        QtWidgets.QMessageBox.information(
            self,
            self._t("恢复完成", "Restore done"),
            self._t(
                f"档案已同步。下载成功 {result.get('restored', 0)}，跳过 {result.get('skipped', 0)}。"
                + (f"\n失败：{len(result.get('errors') or [])}" if result.get("errors") else ""),
                f"Archive synced. Restored {result.get('restored', 0)}, skipped {result.get('skipped', 0)}."
                + (f"\nFailures: {len(result.get('errors') or [])}" if result.get("errors") else ""),
            ),
        )
        out = dict(result if isinstance(result, dict) else {})
        out["pulled"] = True
        out["stats"] = stats
        out["selected_entity_ids"] = selected
        return out

    def _cloud_delete_entity_flow(self, entity_id: str) -> Dict[str, Any]:
        """Delete local entity; optional cascade soft-delete of cloud vault refs + profile entity."""
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            raise RuntimeError(self._t("文件图谱未初始化", "File graph not ready"))
        eid = (entity_id or "").strip()
        if not eid:
            raise RuntimeError(self._t("缺少设备 id", "Missing entity id"))
        ent = store.get_entity(eid)
        name = str((ent or {}).get("name") or eid)

        cloud_n = 0
        if getattr(self, "_auth_access_token", ""):
            try:
                vault = self._cloud_client().list_vault(eid)
                cloud_n = len(vault.get("items") or [])
            except Exception:
                cloud_n = 0

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("删除设备档案", "Delete device archive"))
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.addWidget(
            QtWidgets.QLabel(
                self._t(
                    f"将删除本地设备「{name}」。关联边会解除，本地文件节点默认保留。",
                    f"Delete local device “{name}”. Links are removed; local file nodes are kept by default.",
                )
            )
        )
        cb = QtWidgets.QCheckBox(
            self._t(
                f"同时删除云端该设备档案，并将关联云文件移入回收站（约 {cloud_n} 项，默认 30 天可恢复）",
                f"Also remove cloud archive for this device and move ~{cloud_n} cloud file(s) to trash (≈30 days)",
            )
        )
        if not getattr(self, "_auth_access_token", ""):
            cb.setEnabled(False)
        lay.addWidget(cb)
        tip = QtWidgets.QLabel(
            self._t(
                "若内容仍被其他路径/设备引用，回收站仅移除本设备关联；共享 blob 不会被立刻删光。",
                "If content is shared elsewhere, only this device’s refs are trashed.",
            )
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("color:#6B7280;")
        lay.addWidget(tip)
        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        lay.addWidget(btns)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return {"cancelled": True}

        trash_cloud = bool(cb.isChecked())
        cloud_result: Dict[str, Any] = {}
        if trash_cloud:
            if not self._cloud_require_login():
                return {"cancelled": True}
            confirm = QtWidgets.QMessageBox.warning(
                self,
                self._t("确认删除云端", "Confirm cloud delete"),
                self._t(
                    f"将从云端档案移除设备「{name}」，并把约 {cloud_n} 个关联文件移入回收站。\n"
                    f"回收站内仍占用配额。确定继续？",
                    f"Remove device “{name}” from cloud archive and trash ~{cloud_n} file ref(s).\nContinue?",
                ),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.No,
            )
            if confirm != QtWidgets.QMessageBox.Yes:
                return {"cancelled": True}
            try:
                cloud_result = self._cloud_client().delete_profile_entity(eid, trash_refs=True)
            except CloudSyncError as e:
                QtWidgets.QMessageBox.warning(self, self._t("云端删除失败", "Cloud delete failed"), f"{e.code}: {e.message}")
                return {"error": e.code, "message": e.message}

        store.delete_entity(eid)
        fgp = getattr(self, "_file_graph_page", None)
        if fgp is not None:
            try:
                fgp.reload_graph()
            except Exception:
                pass
        try:
            self._cloud_push_device_snapshot_silent()
        except Exception:
            pass
        return {"ok": True, "local_deleted": True, "cloud": cloud_result, "trash_cloud": trash_cloud}

    def _cloud_graph_is_empty(self) -> bool:
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            return True
        try:
            return len(store.list_entities() or []) == 0 and len(store.list_files() or []) == 0
        except Exception:
            return True

    def _cloud_push_device_snapshot_silent(self) -> None:
        if not getattr(self, "_auth_access_token", ""):
            return
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            return
        try:
            q = self._cloud_client().get_quota()
            if int(q.get("limit_bytes") or 0) <= 0:
                return
        except Exception:
            return
        try:
            payload = export_file_graph_profile(store)
            self._cloud_client().put_device_snapshot(self._device_fp(), payload)
        except Exception:
            pass

    def _cloud_pull_device_snapshot_silent(self) -> bool:
        """If local graph empty, import this machine's silent snapshot. Returns True if imported."""
        if not getattr(self, "_auth_access_token", ""):
            return False
        if not self._cloud_graph_is_empty():
            return False
        store = getattr(self, "_file_graph_store", None)
        if store is None:
            return False
        try:
            row = self._cloud_client().get_device_snapshot(self._device_fp())
        except Exception:
            return False
        payload = row.get("payload") if isinstance(row, dict) else None
        if not isinstance(payload, dict) or not (payload.get("entities") or payload.get("files")):
            return False
        try:
            import_file_graph_profile(store, payload, mark_files_missing=True)
            fgp = getattr(self, "_file_graph_page", None)
            if fgp is not None:
                try:
                    fgp.reload_graph()
                except Exception:
                    pass
            return True
        except Exception:
            return False

    def _file_graph_cloud_action(self, action: str, payload: Dict[str, Any]) -> Dict[str, Any]:
        act = (action or "").strip()
        try:
            if act == "vault_status":
                return self._cloud_vault_status(str(payload.get("entity_id") or ""))
            if act == "quota":
                if not getattr(self, "_auth_access_token", ""):
                    return {"logged_in": False, "used_bytes": 0, "limit_bytes": 0}
                return {**self._cloud_client().get_quota(), "logged_in": True}
            if act == "open_vault_manager":
                return self._cloud_open_vault_manager(str(payload.get("entity_id") or ""))
            if act == "open_expand_quota":
                self.on_open_auth_center(start_page="renew")
                return {"ok": True}
            if act == "open_auth_center":
                self.on_open_auth_center()
                return {"ok": True}
            if act == "delete_cloud_for_file":
                return self._cloud_delete_file_ref(str(payload.get("ref_id") or ""))
            if act == "delete_entity":
                return self._cloud_delete_entity_flow(str(payload.get("entity_id") or ""))
            if act == "restore_wizard":
                if not self._cloud_require_login():
                    return {"cancelled": True}
                return self._cloud_run_restore_wizard()
            if act == "push_profile":
                if not self._cloud_require_login():
                    return {"cancelled": True}
                return self._cloud_push_profile()
            if act == "pull_profile":
                if not self._cloud_require_login():
                    return {"cancelled": True}
                res = self._cloud_pull_profile()
                if res.get("cancelled"):
                    return res
                if res.get("empty"):
                    msg = self._t("云端尚无档案。", "No cloud profile yet.")
                else:
                    st = res.get("stats") or {}
                    msg = self._t(
                        f"已拉取：设备 {st.get('entities', 0)}，文件 {st.get('files', 0)}，关联 {st.get('links', 0)}。",
                        f"Pulled: entities {st.get('entities', 0)}, files {st.get('files', 0)}, links {st.get('links', 0)}.",
                    )
                QtWidgets.QMessageBox.information(self, self._t("云同步", "Cloud Sync"), msg)
                return res
            if act == "upload_entity":
                if not self._cloud_require_login():
                    return {"cancelled": True}
                return self._cloud_upload_files_flow(entity_id=str(payload.get("entity_id") or ""))
            if act == "upload_files":
                if not self._cloud_require_login():
                    return {"cancelled": True}
                ids = payload.get("file_ids") or []
                if isinstance(ids, str):
                    ids = [ids]
                return self._cloud_upload_files_flow(
                    entity_id=str(payload.get("entity_id") or ""),
                    file_ids=[str(x) for x in ids],
                )
            if act == "restore_entity":
                if not self._cloud_require_login():
                    return {"cancelled": True}
                return self._cloud_restore_entity_flow(str(payload.get("entity_id") or ""))
            raise RuntimeError(f"unknown_cloud_action:{act}")
        except CloudSyncError as e:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("云同步", "Cloud Sync"),
                f"{e.code}: {e.message}",
            )
            return {"error": e.code, "message": e.message, "detail": e.detail}
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._t("云同步", "Cloud Sync"), str(e))
            return {"error": "CLOUD_002", "message": str(e)}

    def _partition_io_dir(self) -> str:
        return self._get_dir("paths/partition_io_dir", os.path.join(WORKSPACE_DIR, "partition_io"))

    def _mipi_io_dir(self) -> str:
        return _mipi_resolve_io_dir(str(self._settings.value("paths/mipi_io_dir", "") or ""))

    def _memory_io_dir(self) -> str:
        return self._get_dir("paths/memory_io_dir", os.path.join(WORKSPACE_DIR, "memory_io"))

    def _backup_dir(self) -> str:
        return self._get_dir("paths/backup_dir", os.path.join(WORKSPACE_DIR, "backups"))

    def _workspace_root(self) -> str:
        """Host-bridge workspace root: derived from Settings paths (live, not frozen at startup)."""
        configured_root = str(self._settings.value("paths/workspace_root", "") or "").strip()
        if configured_root:
            try:
                return platform_paths.ensure_workspace_layout(configured_root)
            except OSError:
                pass
        part = os.path.abspath(self._partition_io_dir())
        mem = os.path.abspath(self._memory_io_dir())
        backup = os.path.abspath(self._backup_dir())
        root = ""
        try:
            common = os.path.abspath(os.path.commonpath([part, mem, backup]))
            parent = os.path.dirname(common)
            # Reject drive/filesystem roots (too broad for the file sandbox).
            if common and parent and parent != common:
                root = common
        except ValueError:
            root = ""
        if not root and os.path.basename(part).lower() == "partition_io":
            root = os.path.dirname(part)
        if not root:
            root = os.path.abspath(WORKSPACE_DIR)
        try:
            return platform_paths.ensure_workspace_layout(root)
        except OSError:
            os.makedirs(root, exist_ok=True)
            return root

    def _default_settings_values(self) -> Dict[str, Any]:
        return {
            "workspace_root": os.path.abspath(WORKSPACE_DIR),
            "partition_dir": os.path.join(WORKSPACE_DIR, "partition_io"),
            "memory_dir": os.path.join(WORKSPACE_DIR, "memory_io"),
            "backup_dir": os.path.join(WORKSPACE_DIR, "backups"),
            "mipi_dir": _mipi_default_io_dir(),
            "speed_mode": "balanced",
            "eta_smooth": True,
            "mock_mode": False,
            "mem_verify": False,
            "mem_dry": True,
            "update_channel": "stable",
            # Background HW auto-probe off by default (manual / menu-open still works).
            "auto_probe_mipi": False,
            "auto_probe_emmc_u3": False,
        }

    @staticmethod
    def _settings_bool(raw: object, default: bool = False) -> bool:
        if raw is None:
            return bool(default)
        if isinstance(raw, bool):
            return raw
        return str(raw).strip().lower() in ("1", "true", "yes", "on")

    def _hw_auto_probe_mipi(self) -> bool:
        return self._settings_bool(self._settings.value("hw/auto_probe_mipi", False), False)

    def _hw_auto_probe_emmc_u3(self) -> bool:
        return self._settings_bool(self._settings.value("hw/auto_probe_emmc_u3", False), False)

    def _sync_hw_auto_probe_timers(self) -> None:
        """Start/stop background HW timers from settings. Manual refresh never blocked."""
        if hasattr(self, "_mipi_status_timer") and self._mipi_status_timer is not None:
            if self._hw_auto_probe_mipi():
                if not self._mipi_status_timer.isActive():
                    self._mipi_status_timer.start()
            else:
                self._mipi_status_timer.stop()
        if hasattr(self, "_emmc_u3_status_timer") and self._emmc_u3_status_timer is not None:
            if self._hw_auto_probe_emmc_u3():
                if not self._emmc_u3_status_timer.isActive():
                    self._emmc_u3_status_timer.start()
            else:
                self._emmc_u3_status_timer.stop()

    @QtCore.Slot()
    def _on_tools_menu_about_to_show(self) -> None:
        """One-shot status refresh when opening Tools (works even if auto-probe is off)."""
        self._apply_emmc_u3_menu_status()
        # MiPi probe is heavier; always allow one shot on menu open so status is not stale.
        self._poll_mipi_hw_status()

    @QtCore.Slot()
    def on_open_settings(self):
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("设置中心", "Settings Center"))
        dlg.resize(720, 520)
        outer = QtWidgets.QVBoxLayout(dlg)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)
        tabs = QtWidgets.QTabWidget()

        def _settings_row(title: str, desc: str, widget: QtWidgets.QWidget) -> QtWidgets.QWidget:
            row = QtWidgets.QWidget()
            lay = QtWidgets.QHBoxLayout(row)
            lay.setContentsMargins(0, 4, 0, 4)
            lay.setSpacing(12)
            left = QtWidgets.QWidget()
            left_lay = QtWidgets.QVBoxLayout(left)
            left_lay.setContentsMargins(0, 0, 0, 0)
            left_lay.setSpacing(2)
            t = QtWidgets.QLabel(title)
            t.setObjectName("cardTitle")
            d = QtWidgets.QLabel(desc)
            d.setObjectName("cardSubtitle")
            d.setWordWrap(True)
            left_lay.addWidget(t)
            left_lay.addWidget(d)
            lay.addWidget(left, 1)
            lay.addWidget(widget, 0, QtCore.Qt.AlignRight | QtCore.Qt.AlignVCenter)
            return row

        page_paths = QtWidgets.QWidget()
        paths_outer = QtWidgets.QVBoxLayout(page_paths)
        paths_outer.setContentsMargins(12, 12, 12, 12)
        paths_card = QtWidgets.QFrame()
        paths_card.setObjectName("contentCard")
        form_paths = QtWidgets.QVBoxLayout(paths_card)
        form_paths.setContentsMargins(16, 16, 16, 16)
        form_paths.setSpacing(8)

        le_workspace = QtWidgets.QLineEdit(self._workspace_root())
        le_part = QtWidgets.QLineEdit(self._partition_io_dir())
        le_mem = QtWidgets.QLineEdit(self._memory_io_dir())
        le_backup = QtWidgets.QLineEdit(self._backup_dir())
        le_mipi = QtWidgets.QLineEdit(self._mipi_io_dir())

        def _browse(le: QtWidgets.QLineEdit, title: str):
            p = QtWidgets.QFileDialog.getExistingDirectory(self, title, le.text().strip() or WORKSPACE_DIR)
            if p:
                le.setText(p)

        choose_dir_txt = self._t("选择目录", "Choose Folder")
        btn_workspace = QtWidgets.QPushButton(choose_dir_txt)
        btn_workspace.setObjectName("ghostBtn")
        btn_workspace_default = QtWidgets.QPushButton(self._t("恢复默认", "Use Default"))
        btn_workspace_default.setObjectName("ghostBtn")
        btn_part = QtWidgets.QPushButton(choose_dir_txt)
        btn_part.setObjectName("ghostBtn")
        btn_mem = QtWidgets.QPushButton(choose_dir_txt)
        btn_mem.setObjectName("ghostBtn")
        btn_backup = QtWidgets.QPushButton(choose_dir_txt)
        btn_backup.setObjectName("ghostBtn")
        btn_mipi = QtWidgets.QPushButton(choose_dir_txt)
        btn_mipi.setObjectName("ghostBtn")
        apply_tip(btn_part, "settings_btn_part_dir", lang_zh=self._lang_zh())
        apply_tip(btn_mem, "settings_btn_mem_dir", lang_zh=self._lang_zh())
        apply_tip(btn_backup, "settings_btn_backup_dir", lang_zh=self._lang_zh())

        def _set_workspace_root_text(new_root: str) -> None:
            old_root = os.path.abspath(le_workspace.text().strip() or WORKSPACE_DIR)
            new_root = os.path.abspath(new_root)
            for edit, name in (
                (le_part, "partition_io"),
                (le_mem, "memory_io"),
                (le_backup, "backups"),
                (le_mipi, "mipi_io"),
            ):
                current = os.path.normcase(os.path.abspath(edit.text().strip()))
                standard = os.path.normcase(os.path.join(old_root, name))
                if current == standard:
                    edit.setText(os.path.join(new_root, name))
            le_workspace.setText(new_root)

        def _browse_workspace() -> None:
            selected = QtWidgets.QFileDialog.getExistingDirectory(
                self,
                self._t("选择工作区根目录", "Select workspace root"),
                le_workspace.text().strip() or WORKSPACE_DIR,
            )
            if selected:
                _set_workspace_root_text(selected)

        btn_workspace.clicked.connect(_browse_workspace)
        btn_workspace_default.clicked.connect(lambda: _set_workspace_root_text(WORKSPACE_DIR))
        btn_part.clicked.connect(lambda: _browse(le_part, self._t("选择分区操作目录", "Select partition folder")))
        btn_mem.clicked.connect(lambda: _browse(le_mem, self._t("选择全盘读写目录", "Select full disk I/O folder")))
        btn_backup.clicked.connect(lambda: _browse(le_backup, self._t("选择备份目录", "Select backup folder")))
        btn_mipi.clicked.connect(lambda: _browse(le_mipi, self._t("选择 MiPi 工作区目录", "Select MiPi workspace folder")))

        def _path_control(le: QtWidgets.QLineEdit, *buttons: QtWidgets.QPushButton) -> QtWidgets.QWidget:
            w = QtWidgets.QWidget()
            lay = QtWidgets.QHBoxLayout(w)
            lay.setContentsMargins(0, 0, 0, 0)
            lay.setSpacing(6)
            le.setMinimumWidth(260)
            lay.addWidget(le, 1)
            for button in buttons:
                lay.addWidget(button)
            return w

        form_paths.addWidget(_settings_row(
            self._t("工作区根目录", "Workspace Root"),
            self._t(
                "切换时可迁移现有文件；缺少的标准子目录会自动创建",
                "Existing files can be migrated; missing standard folders are created automatically",
            ),
            _path_control(le_workspace, btn_workspace, btn_workspace_default),
        ))
        form_paths.addWidget(_settings_row(
            self._t("分区操作目录", "Partition I/O Folder"),
            self._t("分区导出与写入的默认目录", "Default folder for partition export/write"),
            _path_control(le_part, btn_part),
        ))
        form_paths.addWidget(_settings_row(
            self._t("全盘读写目录", "Full disk I/O folder"),
            self._t("全盘镜像读写默认目录", "Default folder for full-disk I/O"),
            _path_control(le_mem, btn_mem),
        ))
        form_paths.addWidget(_settings_row(
            self._t("备份存储目录", "Backup Folder"),
            self._t("写盘前备份文件存放位置", "Where pre-write backups are stored"),
            _path_control(le_backup, btn_backup),
        ))
        form_paths.addWidget(_settings_row(
            self._t("MiPi 工作区目录", "MiPi Workspace Folder"),
            self._t("MiPiTester Plus 官方工具读写/备份默认工作区（mipi_io）", "Default workspace for MiPiTester Plus read/write/backup (mipi_io)"),
            _path_control(le_mipi, btn_mipi),
        ))
        paths_outer.addWidget(paths_card)
        paths_outer.addStretch(1)

        page_prefs = QtWidgets.QWidget()
        prefs_outer = QtWidgets.QVBoxLayout(page_prefs)
        prefs_outer.setContentsMargins(12, 12, 12, 12)
        prefs_card = QtWidgets.QFrame()
        prefs_card.setObjectName("contentCard")
        form_prefs = QtWidgets.QVBoxLayout(prefs_card)
        form_prefs.setContentsMargins(16, 16, 16, 16)
        form_prefs.setSpacing(8)
        cb_eta = QtWidgets.QCheckBox()
        cb_eta.setChecked(self._eta_smooth_enabled)
        combo_lang = QtWidgets.QComboBox()
        combo_lang.addItem("中文", LANG_ZH)
        combo_lang.addItem("English", LANG_EN)
        lang_idx = combo_lang.findData(self._lang)
        combo_lang.setCurrentIndex(lang_idx if lang_idx >= 0 else 0)
        cb_mock = QtWidgets.QCheckBox()
        cb_mock.setChecked(self.cb_mock.isChecked())
        cb_mem_verify = QtWidgets.QCheckBox()
        cb_mem_verify.setChecked(self.cb_mem_verify.isChecked())
        cb_mem_dry = QtWidgets.QCheckBox()
        cb_mem_dry.setChecked(self.cb_mem_dry.isChecked())
        combo_speed = QtWidgets.QComboBox()
        combo_speed.addItem(self._t("自动", "Auto"), "auto")
        combo_speed.addItem(self._t("保守", "Safe"), "safe")
        combo_speed.addItem(self._t("均衡", "Balanced"), "balanced")
        combo_speed.addItem(self._t("高速", "Fast"), "fast")
        cur_idx = combo_speed.findData(self._selected_speed_mode())
        combo_speed.setCurrentIndex(cur_idx if cur_idx >= 0 else 2)
        combo_update_ch = QtWidgets.QComboBox()
        allowed_ch = platform_paths.allowed_update_channels()
        if platform_paths.UPDATE_CHANNEL_LEGACY in allowed_ch:
            combo_update_ch.addItem(
                self._t("兼容通道（stable-legacy）", "Compatibility (stable-legacy)"),
                platform_paths.UPDATE_CHANNEL_LEGACY,
            )
        if "stable" in allowed_ch:
            combo_update_ch.addItem(self._t("正式通道（stable）", "Stable channel"), "stable")
        if "beta" in allowed_ch:
            combo_update_ch.addItem(self._t("测试通道（beta）", "Beta channel"), "beta")
        cur_ch = platform_paths.effective_update_channel(
            str(self._settings.value("update/channel", "stable") or "stable")
        )
        idx_ch = combo_update_ch.findData(cur_ch)
        combo_update_ch.setCurrentIndex(idx_ch if idx_ch >= 0 else 0)
        if platform_paths.update_channel_locked():
            combo_update_ch.setEnabled(False)
            update_ch_hint = self._t(
                "当前系统为 macOS 11–12，仅可使用兼容更新通道",
                "macOS 11–12 can only use the compatibility update channel",
            )
        elif platform_paths.is_macos_legacy_build():
            update_ch_hint = self._t(
                "已检测到 macOS 13+，可将兼容包迁移到正式通道",
                "macOS 13+ detected; you may migrate from the compatibility build to stable",
            )
        else:
            update_ch_hint = self._t("检查更新时使用的通道", "Channel used when checking updates")
        form_prefs.addWidget(_settings_row(self._t("默认速度模式", "Default speed mode"), self._t("分区读写默认速度策略", "Default transfer speed profile"), combo_speed))
        form_prefs.addWidget(_settings_row(self._t("界面语言", "Language"), self._t("切换中文 / English", "Switch Chinese / English"), combo_lang))
        form_prefs.addWidget(_settings_row(self._t("软件更新通道", "Update channel"), update_ch_hint, combo_update_ch))
        form_prefs.addWidget(_settings_row(self._t("传输 ETA 平滑", "ETA smoothing"), self._t("平滑显示预计剩余时间", "Smooth remaining-time estimate"), cb_eta))
        form_prefs.addWidget(_settings_row(self._t("模拟模式", "Mock mode"), self._t("不读物理盘，用于 UI 回归", "Skip physical disk for UI testing"), cb_mock))
        cb_show_internal = QtWidgets.QCheckBox()
        cb_show_internal.setChecked(bool(self._settings.value("disks/show_internal", False, type=bool)))
        if platform_paths.is_macos():
            form_prefs.addWidget(
                _settings_row(
                    self._t("显示全部磁盘", "Show all disks"),
                    self._t(
                        "默认仅列出 USB/外置盘；开启后可显示内置盘（写入仍有二次确认）",
                        "Default lists USB/external only; enable to show internal disks (writes still confirm)",
                    ),
                    cb_show_internal,
                )
            )
        else:
            cb_show_internal.hide()
        form_prefs.addWidget(_settings_row(self._t("全盘写入校验", "Disk write verify"), self._t("写后默认 SHA256 校验", "SHA256 verify after write by default"), cb_mem_verify))
        form_prefs.addWidget(_settings_row(self._t("全盘写入 dry-run", "Disk write dry-run"), self._t("默认只预演不写盘", "Preview-only by default"), cb_mem_dry))
        cb_auto_mipi = QtWidgets.QCheckBox()
        cb_auto_mipi.setChecked(self._hw_auto_probe_mipi())
        cb_auto_u3 = QtWidgets.QCheckBox()
        cb_auto_u3.setChecked(self._hw_auto_probe_emmc_u3())
        form_prefs.addWidget(
            _settings_row(
                self._t("MiPi 后台自动检测", "MiPi background auto-detect"),
                self._t(
                    "开启后定时探测 USB 驱动/设备（较耗资源）。关闭后仍可在「工具」菜单打开时、或对话框内手动刷新。",
                    "When on, periodically probes USB driver/device (costly). When off, still refreshes on Tools menu open or manual refresh in the dialog.",
                ),
                cb_auto_mipi,
            )
        )
        form_prefs.addWidget(
            _settings_row(
                self._t("EMMC U3 PLUS 后台自动检测", "EMMC U3 PLUS background auto-detect"),
                self._t(
                    "开启后定时刷新菜单就绪状态。关闭后仍可在打开「工具」菜单或对话框时更新；磁盘通道识别仍靠顶部「扫描」。",
                    "When on, periodically refreshes menu readiness. When off, updates on Tools menu / dialog open; disk channel IDs still use top Scan.",
                ),
                cb_auto_u3,
            )
        )
        apply_tip(combo_speed, "settings_combo_speed", lang_zh=self._lang_zh())
        apply_tip(combo_lang, "settings_combo_lang", lang_zh=self._lang_zh())
        apply_tip(combo_update_ch, "settings_combo_update_channel", lang_zh=self._lang_zh())
        apply_tip(cb_eta, "settings_cb_eta", lang_zh=self._lang_zh())
        apply_tip(cb_mock, "settings_cb_mock", lang_zh=self._lang_zh())
        apply_tip(cb_mem_verify, "settings_cb_mem_verify", lang_zh=self._lang_zh())
        apply_tip(cb_mem_dry, "settings_cb_mem_dry", lang_zh=self._lang_zh())
        apply_tip(cb_auto_mipi, "settings_cb_auto_probe_mipi", lang_zh=self._lang_zh())
        apply_tip(cb_auto_u3, "settings_cb_auto_probe_emmc_u3", lang_zh=self._lang_zh())
        prefs_outer.addWidget(prefs_card)
        prefs_outer.addStretch(1)

        # --- Cloud sync tab ---
        page_cloud = QtWidgets.QWidget()
        cloud_outer = QtWidgets.QVBoxLayout(page_cloud)
        cloud_card = QtWidgets.QFrame()
        cloud_card.setObjectName("settingsCard")
        cloud_form = QtWidgets.QFormLayout(cloud_card)
        cloud_form.setContentsMargins(16, 16, 16, 16)
        cloud_form.setSpacing(12)
        lb_cloud_login = QtWidgets.QLabel(
            self._t("已登录", "Signed in")
            if getattr(self, "_auth_access_token", "")
            else self._t("未登录", "Not signed in")
        )
        cloud_form.addRow(self._t("账号状态", "Account"), lb_cloud_login)
        last_sync = str(self._settings.value("cloud/last_profile_sync_at", "") or "")
        lb_last_sync = QtWidgets.QLabel(last_sync or self._t("尚未同步", "Never synced"))
        cloud_form.addRow(self._t("上次档案同步", "Last profile sync"), lb_last_sync)
        lb_quota = QtWidgets.QLabel(self._t("加载中…", "Loading…") if self._auth_access_token else "—")
        cloud_form.addRow(self._t("云空间", "Cloud quota"), lb_quota)
        bar_quota = QtWidgets.QProgressBar()
        bar_quota.setRange(0, 100)
        bar_quota.setValue(0)
        bar_quota.setTextVisible(True)
        cloud_form.addRow("", bar_quota)
        row_cloud_btns = QtWidgets.QHBoxLayout()
        btn_cloud_refresh = QtWidgets.QPushButton(self._t("刷新配额", "Refresh quota"))
        btn_cloud_refresh.setObjectName("ghostBtn")
        btn_cloud_push = QtWidgets.QPushButton(self._t("上传档案", "Push profile"))
        btn_cloud_push.setObjectName("primaryBtn")
        btn_cloud_pull = QtWidgets.QPushButton(self._t("拉取档案", "Pull profile"))
        btn_cloud_pull.setObjectName("ghostBtn")
        btn_cloud_wizard = QtWidgets.QPushButton(self._t("一键恢复", "Restore wizard"))
        btn_cloud_wizard.setObjectName("ghostBtn")
        btn_cloud_wizard.setToolTip(
            self._t(
                "拉取云端档案并选择设备下载关联文件（换机推荐）",
                "Pull cloud archive and download files per device (recommended after PC switch)",
            )
        )
        btn_cloud_graph = QtWidgets.QPushButton(self._t("打开文件图谱", "Open file graph"))
        btn_cloud_graph.setObjectName("ghostBtn")
        row_cloud_btns.addWidget(btn_cloud_refresh)
        row_cloud_btns.addWidget(btn_cloud_push)
        row_cloud_btns.addWidget(btn_cloud_pull)
        row_cloud_btns.addWidget(btn_cloud_wizard)
        row_cloud_btns.addWidget(btn_cloud_graph)
        row_cloud_btns.addStretch(1)
        cloud_form.addRow(row_cloud_btns)
        tip_cloud = QtWidgets.QLabel(
            self._t(
                "档案同步只推送设备/文件元数据（体积小）。换机请用「一键恢复」。大文件在「文件图谱」按设备上传。"
                "容量：周 20GB / 月 100GB / 年 250GB / 永久 500GB；卡密默认 20GB。",
                "Profile sync pushes metadata only. Use Restore wizard after PC switch. "
                "Quota: weekly 20GB / monthly 100GB / yearly 250GB / lifetime 500GB.",
            )
        )
        tip_cloud.setWordWrap(True)
        tip_cloud.setObjectName("mutedLabel")
        cloud_form.addRow(tip_cloud)
        cloud_outer.addWidget(cloud_card)
        cloud_outer.addStretch(1)

        def _refresh_cloud_quota_ui():
            if not getattr(self, "_auth_access_token", ""):
                lb_quota.setText("—")
                bar_quota.setValue(0)
                bar_quota.setFormat(self._t("未登录", "Not signed in"))
                return
            try:
                q = self._cloud_client().get_quota()
                used = int(q.get("used_bytes") or 0)
                limit = int(q.get("limit_bytes") or 0)
                lb_quota.setText(cloud_quota_hint(q))
                if limit <= 0:
                    bar_quota.setValue(0)
                    bar_quota.setFormat(self._t("无配额", "No quota"))
                else:
                    pct = int(min(100, used * 100 / limit))
                    bar_quota.setValue(pct)
                    bar_quota.setFormat(f"{cloud_format_bytes(used)} / {cloud_format_bytes(limit)}")
            except Exception as e:
                lb_quota.setText(str(e))
                bar_quota.setFormat(self._t("获取失败", "Failed"))

        def _on_cloud_push():
            if not self._cloud_require_login():
                return
            try:
                QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.CursorShape.WaitCursor)
                res = self._cloud_push_profile()
                lb_last_sync.setText(str(self._settings.value("cloud/last_profile_sync_at", "") or ""))
                _refresh_cloud_quota_ui()
                QtWidgets.QMessageBox.information(
                    dlg,
                    self._t("云同步", "Cloud Sync"),
                    self._t(
                        f"档案已上传（version={res.get('version')}）。未下载的文件在换机后显示为缺失。",
                        f"Profile uploaded (version={res.get('version')}). Undownloaded files show as missing on other PCs.",
                    ),
                )
            except CloudSyncError as e:
                QtWidgets.QMessageBox.warning(dlg, self._t("上传失败", "Upload failed"), f"{e.code}: {e.message}")
            except Exception as e:
                QtWidgets.QMessageBox.critical(dlg, self._t("上传失败", "Upload failed"), str(e))
            finally:
                QtWidgets.QApplication.restoreOverrideCursor()

        def _on_cloud_pull():
            if not self._cloud_require_login():
                return
            try:
                res = self._cloud_pull_profile()
                lb_last_sync.setText(str(self._settings.value("cloud/last_profile_sync_at", "") or ""))
                if res.get("cancelled"):
                    return
                if res.get("empty"):
                    msg = self._t("云端尚无档案。", "No cloud profile yet.")
                else:
                    st = res.get("stats") or {}
                    msg = self._t(
                        f"已拉取：设备 {st.get('entities', 0)}，文件 {st.get('files', 0)}，关联 {st.get('links', 0)}。",
                        f"Pulled: entities {st.get('entities', 0)}, files {st.get('files', 0)}, links {st.get('links', 0)}.",
                    )
                QtWidgets.QMessageBox.information(dlg, self._t("云同步", "Cloud Sync"), msg)
            except CloudSyncError as e:
                QtWidgets.QMessageBox.warning(dlg, self._t("拉取失败", "Pull failed"), f"{e.code}: {e.message}")
            except Exception as e:
                QtWidgets.QMessageBox.critical(dlg, self._t("拉取失败", "Pull failed"), str(e))

        def _on_cloud_wizard():
            if not self._cloud_require_login():
                return
            try:
                self._cloud_run_restore_wizard()
                lb_last_sync.setText(str(self._settings.value("cloud/last_profile_sync_at", "") or ""))
                _refresh_cloud_quota_ui()
            except CloudSyncError as e:
                QtWidgets.QMessageBox.warning(dlg, self._t("恢复失败", "Restore failed"), f"{e.code}: {e.message}")
            except Exception as e:
                QtWidgets.QMessageBox.critical(dlg, self._t("恢复失败", "Restore failed"), str(e))

        def _on_open_graph():
            dlg.accept()
            try:
                for i in range(self.nav.count()):
                    it = self.nav.item(i)
                    if it is not None and it.data(QtCore.Qt.UserRole) == "graph":
                        self.nav.setCurrentRow(i)
                        break
            except Exception:
                pass

        btn_cloud_refresh.clicked.connect(_refresh_cloud_quota_ui)
        btn_cloud_push.clicked.connect(_on_cloud_push)
        btn_cloud_pull.clicked.connect(_on_cloud_pull)
        btn_cloud_wizard.clicked.connect(_on_cloud_wizard)
        btn_cloud_graph.clicked.connect(_on_open_graph)
        _refresh_cloud_quota_ui()

        tabs.addTab(page_paths, self._t("路径设置", "Paths"))
        tabs.addTab(page_prefs, self._t("首选项", "Preferences"))
        tabs.addTab(page_cloud, self._t("云同步", "Cloud Sync"))
        outer.addWidget(tabs)

        row_actions = QtWidgets.QHBoxLayout()
        btn_export = QtWidgets.QPushButton(self._t("导出设置", "Export Settings"))
        btn_export.setObjectName("ghostBtn")
        btn_import = QtWidgets.QPushButton(self._t("导入设置", "Import Settings"))
        btn_import.setObjectName("ghostBtn")
        btn_reset = QtWidgets.QPushButton(self._t("恢复默认设置", "Restore Defaults"))
        btn_reset.setObjectName("ghostBtn")
        apply_tip(btn_export, "settings_btn_export", lang_zh=self._lang_zh())
        apply_tip(btn_import, "settings_btn_import", lang_zh=self._lang_zh())
        apply_tip(btn_reset, "settings_btn_reset", lang_zh=self._lang_zh())
        row_actions.addWidget(btn_export)
        row_actions.addWidget(btn_import)
        row_actions.addWidget(btn_reset)
        row_actions.addStretch(1)
        outer.addLayout(row_actions)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        outer.addWidget(btns)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)

        def on_reset_defaults():
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("确认恢复默认", "Confirm Restore"),
                    self._t("确认恢复为默认设置吗？\n这会覆盖当前未保存的设置项。", "Restore default settings?\nThis will overwrite unsaved values."),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No,
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return
            defaults = self._default_settings_values()
            _set_workspace_root_text(defaults["workspace_root"])
            le_part.setText(defaults["partition_dir"])
            le_mem.setText(defaults["memory_dir"])
            le_backup.setText(defaults["backup_dir"])
            le_mipi.setText(defaults["mipi_dir"])
            idx = combo_speed.findData(defaults["speed_mode"])
            combo_speed.setCurrentIndex(idx if idx >= 0 else 2)
            cb_eta.setChecked(bool(defaults["eta_smooth"]))
            lang_idx2 = combo_lang.findData(LANG_ZH)
            combo_lang.setCurrentIndex(lang_idx2 if lang_idx2 >= 0 else 0)
            cb_mock.setChecked(bool(defaults["mock_mode"]))
            cb_mem_verify.setChecked(bool(defaults["mem_verify"]))
            cb_mem_dry.setChecked(bool(defaults["mem_dry"]))
            cb_auto_mipi.setChecked(bool(defaults.get("auto_probe_mipi", False)))
            cb_auto_u3.setChecked(bool(defaults.get("auto_probe_emmc_u3", False)))
            idx_def_ch = combo_update_ch.findData(defaults.get("update_channel", "stable"))
            combo_update_ch.setCurrentIndex(idx_def_ch if idx_def_ch >= 0 else 0)

        btn_reset.clicked.connect(on_reset_defaults)

        def _collect_settings_dict() -> Dict[str, Any]:
            return {
                "workspace_root": le_workspace.text().strip(),
                "partition_io_dir": le_part.text().strip(),
                "memory_io_dir": le_mem.text().strip(),
                "backup_dir": le_backup.text().strip(),
                "mipi_io_dir": le_mipi.text().strip(),
                "speed_mode": str(combo_speed.currentData() or "balanced"),
                "language": str(combo_lang.currentData() or LANG_ZH),
                "eta_smooth": bool(cb_eta.isChecked()),
                "mock_mode": bool(cb_mock.isChecked()),
                "mem_verify_default": bool(cb_mem_verify.isChecked()),
                "mem_dry_default": bool(cb_mem_dry.isChecked()),
                "update_channel": str(combo_update_ch.currentData() or "stable"),
                "auto_probe_mipi": bool(cb_auto_mipi.isChecked()),
                "auto_probe_emmc_u3": bool(cb_auto_u3.isChecked()),
            }

        def _apply_settings_dict(data: Dict[str, Any], apply_paths: bool = True, apply_prefs: bool = True):
            if apply_paths:
                imported_root = str(data.get("workspace_root", le_workspace.text().strip()) or le_workspace.text().strip())
                _set_workspace_root_text(imported_root)
                le_part.setText(str(data.get("partition_io_dir", le_part.text().strip()) or le_part.text().strip()))
                le_mem.setText(str(data.get("memory_io_dir", le_mem.text().strip()) or le_mem.text().strip()))
                le_backup.setText(str(data.get("backup_dir", le_backup.text().strip()) or le_backup.text().strip()))
                le_mipi.setText(str(data.get("mipi_io_dir", le_mipi.text().strip()) or le_mipi.text().strip()))
            if apply_prefs:
                mode = str(data.get("speed_mode", combo_speed.currentData() or "balanced"))
                idx2 = combo_speed.findData(mode)
                if idx2 >= 0:
                    combo_speed.setCurrentIndex(idx2)
                lang = str(data.get("language", combo_lang.currentData() or LANG_ZH))
                idx_lang = combo_lang.findData(lang)
                if idx_lang >= 0:
                    combo_lang.setCurrentIndex(idx_lang)
                cb_eta.setChecked(bool(data.get("eta_smooth", cb_eta.isChecked())))
                cb_mock.setChecked(bool(data.get("mock_mode", cb_mock.isChecked())))
                cb_mem_verify.setChecked(bool(data.get("mem_verify_default", cb_mem_verify.isChecked())))
                cb_mem_dry.setChecked(bool(data.get("mem_dry_default", cb_mem_dry.isChecked())))
                cb_auto_mipi.setChecked(bool(data.get("auto_probe_mipi", cb_auto_mipi.isChecked())))
                cb_auto_u3.setChecked(bool(data.get("auto_probe_emmc_u3", cb_auto_u3.isChecked())))
                uch = platform_paths.effective_update_channel(
                    str(data.get("update_channel", combo_update_ch.currentData() or "stable") or "stable")
                )
                ixu = combo_update_ch.findData(uch)
                if ixu >= 0:
                    combo_update_ch.setCurrentIndex(ixu)

        def on_export_settings():
            default_name = f"settings_{datetime.now().strftime('%Y%m%d_%H%M%S')}.json"
            default_path = os.path.join(WORKSPACE_DIR, default_name)
            out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                self._t("导出设置", "Export Settings"),
                default_path,
                "JSON (*.json);;All (*.*)",
            )
            if not out_path:
                return
            try:
                data = _collect_settings_dict()
                os.makedirs(os.path.dirname(out_path) or WORKSPACE_DIR, exist_ok=True)
                with open(out_path, "w", encoding="utf-8") as f:
                    json.dump(data, f, ensure_ascii=False, indent=2)
                self.append_log(self._t(f"设置已导出：{out_path}", f"Settings exported: {out_path}"))
            except Exception as e:
                QtWidgets.QMessageBox.critical(self, self._t("导出失败", "Export Failed"), str(e))

        def on_import_settings():
            in_path, _ = QtWidgets.QFileDialog.getOpenFileName(
                self,
                self._t("导入设置", "Import Settings"),
                WORKSPACE_DIR,
                "JSON (*.json);;All (*.*)",
            )
            if not in_path:
                return
            try:
                with open(in_path, "r", encoding="utf-8") as f:
                    data = json.load(f)
                if not isinstance(data, dict):
                    raise ValueError(self._t("设置文件格式错误：根节点必须是对象。", "Invalid settings file: root must be a JSON object."))
                options = [
                    self._t("全部导入", "Import All"),
                    self._t("仅导入目录设置", "Import Paths Only"),
                    self._t("仅导入首选项", "Import Preferences Only"),
                ]
                selected, ok = QtWidgets.QInputDialog.getItem(
                    self,
                    self._t("导入范围", "Import Scope"),
                    self._t("请选择导入范围：", "Choose import scope:"),
                    options,
                    0,
                    False,
                )
                if not ok:
                    return
                if selected == self._t("仅导入目录设置", "Import Paths Only"):
                    _apply_settings_dict(data, apply_paths=True, apply_prefs=False)
                elif selected == self._t("仅导入首选项", "Import Preferences Only"):
                    _apply_settings_dict(data, apply_paths=False, apply_prefs=True)
                else:
                    _apply_settings_dict(data, apply_paths=True, apply_prefs=True)
                self.append_log(self._t(f"设置已导入到当前窗口（{selected}）：{in_path}", f"Settings imported to dialog ({selected}): {in_path}"))
            except Exception as e:
                QtWidgets.QMessageBox.critical(self, self._t("导入失败", "Import Failed"), str(e))

        btn_export.clicked.connect(on_export_settings)
        btn_import.clicked.connect(on_import_settings)

        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        old_root = os.path.abspath(self._workspace_root())
        new_root = os.path.abspath(os.path.expanduser(le_workspace.text().strip()))
        part_dir = le_part.text().strip()
        mem_dir = le_mem.text().strip()
        backup_dir = le_backup.text().strip()
        mipi_dir = le_mipi.text().strip()
        if (not new_root) or (not part_dir) or (not mem_dir) or (not backup_dir) or (not mipi_dir):
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("目录不能为空。", "Folder path cannot be empty."))
            return

        path_values = {
            "partition_io": part_dir,
            "memory_io": mem_dir,
            "backups": backup_dir,
            "mipi_io": mipi_dir,
        }
        for name, current in list(path_values.items()):
            if os.path.normcase(os.path.abspath(current)) == os.path.normcase(os.path.join(old_root, name)):
                path_values[name] = os.path.join(new_root, name)
        part_dir = path_values["partition_io"]
        mem_dir = path_values["memory_io"]
        backup_dir = path_values["backups"]
        mipi_dir = path_values["mipi_io"]

        try:
            platform_paths.ensure_workspace_layout(new_root)
            for path in (part_dir, mem_dir, backup_dir, mipi_dir):
                os.makedirs(path, exist_ok=True)
        except Exception as e:
            QtWidgets.QMessageBox.critical(self, self._t("设置失败", "Settings Failed"), self._t(f"目录创建失败：{e}", f"Failed to create folder: {e}"))
            return

        def _finish_settings_save() -> None:
            self._settings.setValue("paths/workspace_root", new_root)
            self._settings.setValue("paths/partition_io_dir", part_dir)
            self._settings.setValue("paths/memory_io_dir", mem_dir)
            self._settings.setValue("paths/backup_dir", backup_dir)
            self._settings.setValue("paths/mipi_io_dir", mipi_dir)
            self.combo_speed_mode.setCurrentIndex(combo_speed.currentIndex())
            self._eta_smooth_enabled = cb_eta.isChecked()
            self._set_language(str(combo_lang.currentData() or LANG_ZH), save=False)
            self.cb_mock.setChecked(cb_mock.isChecked())
            self.cb_mem_verify.setChecked(cb_mem_verify.isChecked())
            self.cb_mem_dry.setChecked(cb_mem_dry.isChecked())
            self._settings.setValue(
                "update/channel",
                platform_paths.effective_update_channel(str(combo_update_ch.currentData() or "stable")),
            )
            self._settings.setValue("hw/auto_probe_mipi", bool(cb_auto_mipi.isChecked()))
            self._settings.setValue("hw/auto_probe_emmc_u3", bool(cb_auto_u3.isChecked()))
            self._settings.setValue("disks/show_internal", bool(cb_show_internal.isChecked()))
            self._sync_hw_auto_probe_timers()
            self._save_ui_preferences()
            self.append_log(
                self._t(
                    f"设置已保存：工作区={new_root}，分区目录={part_dir}，全盘读写目录={mem_dir}，备份目录={backup_dir}，MiPi工作区={mipi_dir}",
                    f"Settings saved: workspace={new_root}, partition={part_dir}, full_disk_io={mem_dir}, backup={backup_dir}, mipi={mipi_dir}",
                )
            )
            if getattr(self, "_file_graph_page", None) is not None:
                try:
                    self._file_graph_page.reload_graph()
                except Exception:
                    pass

        root_changed = os.path.normcase(old_root) != os.path.normcase(new_root)
        old_has_content = os.path.isdir(old_root) and bool(os.listdir(old_root))
        if not root_changed or not old_has_content:
            _finish_settings_save()
            return

        migrate = (
            QtWidgets.QMessageBox.question(
                self,
                self._t("迁移工作区", "Migrate Workspace"),
                self._t(
                    f"工作区已更改：\n{old_root}\n→\n{new_root}\n\n是否将旧工作区中的文件和文件夹复制到新工作区？\n新位置已有同名文件将跳过，不会覆盖。",
                    f"Workspace changed:\n{old_root}\n→\n{new_root}\n\nCopy files and folders from the old workspace?\nExisting target files will be skipped, not overwritten.",
                ),
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                QtWidgets.QMessageBox.Yes,
            )
            == QtWidgets.QMessageBox.Yes
        )
        if not migrate:
            _finish_settings_save()
            return

        try:
            common = os.path.normcase(os.path.commonpath([old_root, new_root]))
        except ValueError:
            common = ""
        if common in (os.path.normcase(old_root), os.path.normcase(new_root)):
            QtWidgets.QMessageBox.warning(
                self,
                self._t("无法迁移", "Cannot Migrate"),
                self._t(
                    "新旧工作区不能互为父子目录，请选择另一个位置。",
                    "The old and new workspaces cannot contain one another. Choose another location.",
                ),
            )
            return

        progress = QtWidgets.QProgressDialog(
            self._t("正在迁移工作区文件…", "Migrating workspace files…"),
            "",
            0,
            0,
            self,
        )
        progress.setCancelButton(None)
        progress.setWindowModality(QtCore.Qt.WindowModality.WindowModal)
        progress.setMinimumDuration(0)
        progress.show()

        def _work():
            return _copy_workspace_no_overwrite(old_root, new_root)

        def _done(result, err, _thread):
            progress.close()
            if err is not None:
                QtWidgets.QMessageBox.critical(
                    self,
                    self._t("迁移失败", "Migration Failed"),
                    str(err),
                )
                return
            stats = result if isinstance(result, dict) else {}
            copied = len(stats.get("copied") or [])
            skipped = len(stats.get("skipped") or [])
            self.append_log(
                self._t(
                    f"工作区迁移完成：复制 {copied} 个，跳过 {skipped} 个。",
                    f"Workspace migration complete: copied {copied}, skipped {skipped}.",
                )
            )
            delete_old = (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("删除原工作区", "Delete Old Workspace"),
                    self._t(
                        "迁移已完成。是否删除原工作区中已成功复制的内容？\n跳过或未复制的内容会保留。",
                        "Migration is complete. Delete successfully copied content from the old workspace?\nSkipped or uncopied content will remain.",
                    ),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No,
                )
                == QtWidgets.QMessageBox.Yes
            )
            if delete_old:
                removed = _delete_copied_workspace_entries(old_root, stats)
                self.append_log(
                    self._t(
                        f"已从原工作区删除 {removed} 个已迁移文件。",
                        f"Removed {removed} migrated files from the old workspace.",
                    )
                )
            _finish_settings_save()

        self._run_in_thread(_work, _done)

    def _save_auth_state(self):
        self._settings.setValue("auth/access_token", self._auth_access_token)
        self._settings.setValue("auth/refresh_token", self._auth_refresh_token)
        self._settings.setValue("auth/user_id", self._auth_user_id)
        self._settings.setValue("auth/user_name", self._auth_user_name)
        self._settings.setValue("auth/login_email", self._auth_login_email)
        self._settings.setValue("auth/license_status", self._license_status)
        self._settings.setValue("auth/license_expire_at", self._license_expire_at)
        self._settings.setValue("auth/license_features_json", json.dumps(self._license_features, ensure_ascii=False))
        self._settings.setValue("backend/base_url", self._backend_base_url.strip() or BACKEND_DEFAULT_BASE)

    def _clear_auth_state(self):
        self._auth_access_token = ""
        self._auth_refresh_token = ""
        self._auth_user_id = ""
        self._auth_user_name = ""
        self._auth_login_email = ""
        self._license_status = "unlicensed"
        self._license_expire_at = ""
        self._license_features = []
        self._membership_plan = "none"
        self._license_max_devices = None
        self._license_device_count = 0
        self._license_source = ""
        self._license_is_permanent = False
        self._register_gift_granted = False
        self._device_bound = True
        self._settings.remove("auth/last_online_ok_at")
        self._settings.remove("auth/login_email")
        self._save_auth_state()
        self._refresh_auth_account_button()
        self._refresh_action_buttons_by_state()

    def _record_online_session_ok(self) -> None:
        self._settings.setValue("auth/last_online_ok_at", float(time.time()))

    def _sync_license_from_api_data(self, data: Dict[str, Any]) -> None:
        self._license_status = str(data.get("status") or "unlicensed")
        exp = data.get("expire_at")
        self._license_expire_at = "" if exp is None else str(exp or "")
        feats = data.get("features") or []
        self._license_features = [str(x) for x in feats] if isinstance(feats, list) else []
        self._membership_plan = str(data.get("membership_plan") or "none")
        md = data.get("max_devices")
        try:
            self._license_max_devices = int(md) if md is not None else None
        except Exception:
            self._license_max_devices = None
        try:
            self._license_device_count = int(data.get("device_count") or 0)
        except Exception:
            self._license_device_count = 0
        self._license_source = str(data.get("license_source") or "")
        if "is_permanent" in data:
            self._license_is_permanent = bool(data.get("is_permanent"))
        else:
            self._license_is_permanent = bool(
                self._auth_is_licensed() and not self._license_expire_at
            )
        if "device_bound" in data:
            self._device_bound = bool(data.get("device_bound"))
        elif not hasattr(self, "_device_bound"):
            self._device_bound = True

    def _force_logout_device_unbound(self, reason: str = "") -> None:
        self._clear_auth_state()
        tip = reason or self._t(
            "本设备已从账号解绑或被其他登录顶替，本地登录已清除，请重新登录。",
            "This device was unbound or replaced; local login cleared. Please sign in again.",
        )
        self.append_log(tip)
        QtWidgets.QMessageBox.warning(
            self,
            self._t("设备已下线", "Device offline"),
            tip,
        )

    def _apply_login_success(self, data: Dict[str, Any], email: str = "") -> None:
        self._auth_access_token = str(data.get("access_token") or "")
        self._auth_refresh_token = str(data.get("refresh_token") or "")
        user = data.get("user") or {}
        self._auth_user_id = str(user.get("id") or "")
        self._auth_user_name = str(user.get("display_name") or "")
        if email:
            self._auth_login_email = email
        self._record_online_session_ok()
        self._save_auth_state()
        self._sync_license_silent()
        self._refresh_auth_account_button()
        self._refresh_action_buttons_by_state()
        self._register_gift_granted = bool(data.get("register_gift_granted"))

    def _prompt_complete_login_after_limit(
        self,
        parent: QtWidgets.QWidget,
        detail: Dict[str, Any],
        email: str = "",
    ) -> Optional[Dict[str, Any]]:
        """LIC_003 全锁：让用户选一台踢掉，再 complete-login。成功返回 data，取消返回 None。"""
        ticket = str(detail.get("login_ticket") or "").strip()
        devices = [d for d in (detail.get("devices") or []) if isinstance(d, dict)]
        if not ticket or not devices:
            raise RuntimeError(
                self._t(
                    "设备数已满且全部锁定，但未能获取可踢设备列表，请稍后重试。",
                    "Device slots full and locked, but no device list was returned. Please retry.",
                )
            )
        max_d = int(detail.get("max_devices") or 0)
        dlg = QtWidgets.QDialog(parent)
        dlg.setWindowTitle(self._t("设备数已满", "Device limit reached"))
        dlg.resize(480, 420)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.setContentsMargins(16, 16, 16, 16)
        lay.setSpacing(12)
        tip = QtWidgets.QLabel(
            self._t(
                f"当前账号设备位已满（{len(devices)}/{max_d or len(devices)}），且全部已锁定。\n"
                "请选择一台设备终止后，在本机继续登录（无需重新获取验证码）。",
                f"All device slots are full ({len(devices)}/{max_d or len(devices)}) and locked.\n"
                "Choose one device to terminate, then continue signing in on this PC (no new code needed).",
            )
        )
        tip.setWordWrap(True)
        tip.setStyleSheet("QLabel { color:#374151; }")
        lay.addWidget(tip)
        list_w = QtWidgets.QListWidget()
        list_w.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.SingleSelection)
        for d in devices:
            fp = str(d.get("device_fingerprint") or "")
            name = str(d.get("display_name") or fp)
            plat = str(d.get("platform") or "")
            locked = bool(d.get("locked"))
            last = str(d.get("last_seen_at") or "")[:19].replace("T", " ")
            lock_txt = self._t("已锁定", "Locked") if locked else self._t("未锁定", "Unlocked")
            item = QtWidgets.QListWidgetItem(
                f"{name}  ·  {plat}  ·  {lock_txt}\n{self._t('最近活跃', 'Last seen')}: {last or '—'}"
            )
            item.setData(QtCore.Qt.ItemDataRole.UserRole, fp)
            list_w.addItem(item)
        if list_w.count() > 0:
            list_w.setCurrentRow(0)
        lay.addWidget(list_w, 1)
        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText(
            self._t("终止并登录", "Terminate & sign in")
        )
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Cancel).setText(self._t("取消", "Cancel"))
        lay.addWidget(buttons)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return None
        cur = list_w.currentItem()
        revoke_fp = str(cur.data(QtCore.Qt.ItemDataRole.UserRole) if cur else "") or ""
        if not revoke_fp:
            raise RuntimeError(self._t("请选择要终止的设备。", "Please select a device to terminate."))
        try:
            res = self._api_request(
                "POST",
                "/auth/complete-login",
                {"login_ticket": ticket, "revoke_device_fingerprint": revoke_fp},
                timeout=20,
            )
        except ApiHttpError as ae:
            # ticket 可能已换发；若仍带 login_ticket 则再弹一次
            if ae.code in {"LIC_003", "LIC_004"} and ae.detail.get("login_ticket"):
                return self._prompt_complete_login_after_limit(parent, ae.detail, email=email)
            raise
        data = res.get("data") or {}
        if not isinstance(data, dict) or not data.get("access_token"):
            raise RuntimeError(self._t("完成登录失败，请重试。", "Failed to complete login. Please retry."))
        return data


    def _fetch_purchase_preview(self, plan_id: str) -> Dict[str, Any]:
        pid = urllib.parse.quote(str(plan_id or "").strip(), safe="")
        res = self._api_request(
            "GET",
            f"/membership/purchase-preview?plan_id={pid}",
            None,
            self._auth_access_token,
            timeout=15,
        )
        data = res.get("data") or {}
        return data if isinstance(data, dict) else {}

    def _confirm_purchase_risks(self, parent: QtWidgets.QWidget, preview: Dict[str, Any]) -> bool:
        """展示购买前后对比与风险；用户确认返回 True。"""
        before = preview.get("before") or {}
        after = preview.get("after") or {}
        risks = preview.get("risks") or []
        src = str(preview.get("license_source") or self._license_source or "")

        def _fmt_expire(v: Any) -> str:
            if v is None or str(v).strip() in {"", "null", "None"}:
                return self._t("永久", "Lifetime")
            return str(v)

        b_plan = str(before.get("membership_plan") or "none")
        a_plan = str(after.get("membership_plan") or "none")
        b_gb = self._cloud_quota_gb_for_plan(b_plan)
        a_gb = self._cloud_quota_gb_for_plan(a_plan)
        if a_gb > b_gb:
            cloud_line = self._t(
                f"云空间：{b_gb}GB → {a_gb}GB（+{a_gb - b_gb}GB）",
                f"Cloud: {b_gb}GB → {a_gb}GB (+{a_gb - b_gb}GB)",
            )
        elif a_gb < b_gb:
            cloud_line = self._t(
                f"云空间：{b_gb}GB → {a_gb}GB（{a_gb - b_gb}GB）",
                f"Cloud: {b_gb}GB → {a_gb}GB ({a_gb - b_gb}GB)",
            )
        else:
            cloud_line = self._t(f"云空间：{a_gb}GB", f"Cloud: {a_gb}GB")
        lines = [
            self._t("请确认购买后的权益变化：", "Please confirm entitlement changes after purchase:"),
            "",
            self._t(
                f"到期：{_fmt_expire(before.get('expire_at'))} → {_fmt_expire(after.get('expire_at'))}",
                f"Expiry: {_fmt_expire(before.get('expire_at'))} → {_fmt_expire(after.get('expire_at'))}",
            ),
            self._t(
                f"会员档：{self._membership_plan_label(b_plan)} → {self._membership_plan_label(a_plan)}",
                f"Plan: {self._membership_plan_label(b_plan)} → {self._membership_plan_label(a_plan)}",
            ),
            self._t(
                f"设备上限：{before.get('max_devices') or '—'} → {after.get('max_devices') or '—'}"
                f"（当前在册 {before.get('device_count') or 0} 台）",
                f"Device limit: {before.get('max_devices') or '—'} → {after.get('max_devices') or '—'}"
                f" (registered: {before.get('device_count') or 0})",
            ),
            cloud_line,
        ]
        if src == "card_key":
            lines.extend(
                [
                    "",
                    self._t(
                        "当前为卡密授权；购买会员将按套餐调整设备上限，时长在剩余授权上叠加。",
                        "Current license is card-key; membership will adjust device limit and stack remaining days.",
                    ),
                ]
            )
        if risks:
            lines.append("")
            lines.append(self._t("风险提示：", "Risks:"))
            for r in risks:
                if isinstance(r, dict):
                    lines.append(f"• {r.get('message') or r.get('code')}")
                else:
                    lines.append(f"• {r}")
        msg = "\n".join(lines)
        return (
            QtWidgets.QMessageBox.question(
                parent,
                self._t("确认购买", "Confirm purchase"),
                msg,
            )
            == QtWidgets.QMessageBox.StandardButton.Yes
        )

    def _device_fp(self) -> str:
        host = os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "pc"
        return f"fp_{host}"

    def _device_display_name(self) -> str:
        return os.environ.get("COMPUTERNAME") or os.environ.get("HOSTNAME") or "pc"

    def _membership_plan_label(self, plan_id: str) -> str:
        mapping = {
            "weekly": self._t("周会员", "Weekly"),
            "monthly": self._t("月会员", "Monthly"),
            "yearly": self._t("年会员", "Yearly"),
            "lifetime": self._t("永久版", "Lifetime"),
            "none": self._t("无", "None"),
        }
        return mapping.get(str(plan_id or "none").lower(), str(plan_id or "-"))

    @staticmethod
    def _cloud_quota_gb_for_plan(plan_id: str, plan_row: Optional[Dict[str, Any]] = None) -> int:
        """Membership cloud vault quota in GiB (defaults match backend)."""
        if isinstance(plan_row, dict) and plan_row.get("cloud_quota_gb") is not None:
            try:
                return max(0, int(plan_row.get("cloud_quota_gb")))
            except Exception:
                pass
        mapping = {"weekly": 20, "monthly": 100, "yearly": 250, "lifetime": 500, "none": 0}
        return int(mapping.get(str(plan_id or "none").lower(), 0))

    def _membership_snapshot(self) -> Dict[str, Any]:
        return {
            "membership_plan": str(self._membership_plan or "none"),
            "expire_at": str(self._license_expire_at or "").strip() or None,
            "is_permanent": bool(self._license_is_permanent),
            "max_devices": self._license_max_devices,
            "device_count": int(self._license_device_count or 0),
        }

    @staticmethod
    def _parse_license_expire(raw: Any) -> Optional[datetime]:
        s = str(raw or "").strip()
        if not s or s.lower() in {"null", "none"}:
            return None
        try:
            dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
            if dt.tzinfo is None:
                dt = dt.replace(tzinfo=timezone.utc)
            return dt
        except Exception:
            return None

    def _fmt_expire_display(self, snap: Dict[str, Any]) -> str:
        if snap.get("is_permanent") or not snap.get("expire_at"):
            if snap.get("is_permanent") or str(snap.get("membership_plan") or "").lower() == "lifetime":
                return self._t("永久", "Lifetime")
            return "—"
        dt = self._parse_license_expire(snap.get("expire_at"))
        if not dt:
            return str(snap.get("expire_at") or "—")
        local = dt.astimezone() if dt.tzinfo else dt
        return local.strftime("%Y-%m-%d")

    def _build_membership_change_rows(
        self, before: Dict[str, Any], after: Dict[str, Any]
    ) -> List[Tuple[str, str]]:
        """Human-readable entitlement deltas for success dialog."""
        rows: List[Tuple[str, str]] = []
        bp = str(before.get("membership_plan") or "none")
        ap = str(after.get("membership_plan") or "none")
        if bp != ap:
            rows.append(
                (
                    self._t("会员档位", "Plan"),
                    self._t(
                        f"{self._membership_plan_label(bp)} → {self._membership_plan_label(ap)}",
                        f"{self._membership_plan_label(bp)} → {self._membership_plan_label(ap)}",
                    ),
                )
            )
        else:
            rows.append(
                (
                    self._t("会员档位", "Plan"),
                    self._membership_plan_label(ap),
                )
            )

        b_perm = bool(before.get("is_permanent"))
        a_perm = bool(after.get("is_permanent"))
        b_exp = self._parse_license_expire(before.get("expire_at"))
        a_exp = self._parse_license_expire(after.get("expire_at"))
        if a_perm and not b_perm:
            rows.append(
                (
                    self._t("有效期", "Validity"),
                    self._t("已升级为永久授权", "Upgraded to lifetime"),
                )
            )
        elif a_perm and b_perm:
            rows.append(
                (
                    self._t("有效期", "Validity"),
                    self._t("永久授权（无变化）", "Lifetime (unchanged)"),
                )
            )
        else:
            now = datetime.now(timezone.utc)
            days_added: Optional[int] = None
            if a_exp and b_exp:
                days_added = max(0, int((a_exp - b_exp).total_seconds() // 86400))
            elif a_exp:
                base = b_exp if (b_exp and b_exp > now) else now
                days_added = max(0, int((a_exp - base).total_seconds() // 86400))
            until = self._fmt_expire_display(after)
            if days_added and days_added > 0:
                rows.append(
                    (
                        self._t("有效期", "Validity"),
                        self._t(
                            f"延长 {days_added} 天，至 {until}",
                            f"Extended by {days_added} days, until {until}",
                        ),
                    )
                )
            else:
                rows.append(
                    (
                        self._t("有效期", "Validity"),
                        self._t(f"有效至 {until}", f"Valid until {until}"),
                    )
                )

        try:
            b_md = int(before.get("max_devices") or 0)
        except Exception:
            b_md = 0
        try:
            a_md = int(after.get("max_devices") or 0)
        except Exception:
            a_md = 0
        if a_md and b_md and a_md != b_md:
            delta = a_md - b_md
            if delta > 0:
                detail = self._t(
                    f"{b_md} → {a_md} 台（+{delta}）",
                    f"{b_md} → {a_md} devices (+{delta})",
                )
            else:
                detail = self._t(
                    f"{b_md} → {a_md} 台（{delta}）",
                    f"{b_md} → {a_md} devices ({delta})",
                )
            rows.append((self._t("设备上限", "Device limit"), detail))
        elif a_md:
            rows.append(
                (
                    self._t("设备上限", "Device limit"),
                    self._t(f"{a_md} 台", f"{a_md} devices"),
                )
            )

        b_gb = self._cloud_quota_gb_for_plan(bp)
        a_gb = self._cloud_quota_gb_for_plan(ap)
        if a_gb or b_gb:
            if a_gb != b_gb:
                delta = a_gb - b_gb
                sign = f"+{delta}" if delta > 0 else str(delta)
                rows.append(
                    (
                        self._t("云空间", "Cloud storage"),
                        self._t(
                            f"{b_gb}GB → {a_gb}GB（{sign}GB）",
                            f"{b_gb}GB → {a_gb}GB ({sign}GB)",
                        ),
                    )
                )
            else:
                rows.append(
                    (
                        self._t("云空间", "Cloud storage"),
                        self._t(f"{a_gb}GB", f"{a_gb}GB"),
                    )
                )
        return rows

    def _show_membership_success_dialog(
        self,
        parent: QtWidgets.QWidget,
        before: Dict[str, Any],
        after: Dict[str, Any],
        *,
        plan_id: str = "",
    ) -> None:
        """Prominent success dialog with entitlement deltas + fade-in motion."""
        rows = self._build_membership_change_rows(before, after)
        plan_label = self._membership_plan_label(plan_id or str(after.get("membership_plan") or ""))

        dlg = QtWidgets.QDialog(parent)
        dlg.setWindowTitle(self._t("支付成功", "Payment successful"))
        dlg.setModal(True)
        dlg.setFixedWidth(420)
        dlg.setStyleSheet(
            "QDialog { background:#FFFFFF; }"
            "QLabel#paySuccessTitle { color:#111827; font-size:20px; font-weight:700; }"
            "QLabel#paySuccessSub { color:#6B7280; font-size:13px; }"
            "QFrame#paySuccessCard { background:#F9FAFB; border:1px solid #E5E7EB; border-radius:12px; }"
            "QLabel#paySuccessKey { color:#6B7280; font-size:12px; }"
            "QLabel#paySuccessVal { color:#111827; font-size:13px; font-weight:600; }"
            "QPushButton#paySuccessOk { background:#2563EB; color:#FFFFFF; border:none; "
            "border-radius:14px; padding:10px 20px; font-weight:600; min-height:20px; }"
            "QPushButton#paySuccessOk:hover { background:#1D4ED8; }"
        )

        root = QtWidgets.QVBoxLayout(dlg)
        root.setContentsMargins(28, 28, 28, 24)
        root.setSpacing(16)

        icon_wrap = QtWidgets.QLabel()
        icon_wrap.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        icon_wrap.setPixmap(success_check_icon(64).pixmap(64, 64))
        root.addWidget(icon_wrap)

        title = QtWidgets.QLabel(self._t("支付成功", "Payment successful"))
        title.setObjectName("paySuccessTitle")
        title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        root.addWidget(title)

        sub = QtWidgets.QLabel(
            self._t(
                f"「{plan_label}」权益已生效，变更如下",
                f"“{plan_label}” is active. Here’s what changed",
            )
        )
        sub.setObjectName("paySuccessSub")
        sub.setWordWrap(True)
        sub.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        root.addWidget(sub)

        card = QtWidgets.QFrame()
        card.setObjectName("paySuccessCard")
        card_lay = QtWidgets.QVBoxLayout(card)
        card_lay.setContentsMargins(16, 14, 16, 14)
        card_lay.setSpacing(12)
        for key, val in rows:
            row = QtWidgets.QHBoxLayout()
            row.setSpacing(12)
            lk = QtWidgets.QLabel(key)
            lk.setObjectName("paySuccessKey")
            lk.setMinimumWidth(72)
            lv = QtWidgets.QLabel(val)
            lv.setObjectName("paySuccessVal")
            lv.setWordWrap(True)
            row.addWidget(lk, 0, QtCore.Qt.AlignmentFlag.AlignTop)
            row.addWidget(lv, 1)
            card_lay.addLayout(row)
        root.addWidget(card)

        tip = QtWidgets.QLabel(
            self._t(
                "可在「登录/授权 → 账号」查看到期时间与设备管理。",
                "View expiry and devices under Sign-in / License → Account.",
            )
        )
        tip.setObjectName("paySuccessSub")
        tip.setWordWrap(True)
        tip.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        root.addWidget(tip)

        btn_ok = QtWidgets.QPushButton(self._t("知道了", "Got it"))
        btn_ok.setObjectName("paySuccessOk")
        btn_ok.setCursor(QtGui.QCursor(QtCore.Qt.CursorShape.PointingHandCursor))
        btn_ok.clicked.connect(dlg.accept)
        root.addWidget(btn_ok, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)

        # Fade-in + slight rise
        effect = QtWidgets.QGraphicsOpacityEffect(dlg)
        dlg.setGraphicsEffect(effect)
        effect.setOpacity(0.0)
        anim_op = QtCore.QPropertyAnimation(effect, b"opacity", dlg)
        anim_op.setDuration(280)
        anim_op.setStartValue(0.0)
        anim_op.setEndValue(1.0)
        anim_op.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)

        start_geo = {"done": False}

        def _start_motion():
            if start_geo["done"]:
                return
            start_geo["done"] = True
            g = dlg.geometry()
            anim_pos = QtCore.QPropertyAnimation(dlg, b"pos", dlg)
            anim_pos.setDuration(320)
            anim_pos.setStartValue(QtCore.QPoint(g.x(), g.y() + 16))
            anim_pos.setEndValue(g.topLeft())
            anim_pos.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)
            anim_op.start()
            anim_pos.start()
            # Keep refs alive for the dialog lifetime
            dlg._pay_success_anims = (anim_op, anim_pos, effect)  # type: ignore[attr-defined]

        QtCore.QTimer.singleShot(0, _start_motion)
        dlg.exec()

    def _show_membership_pay_dialog(
        self,
        parent: QtWidgets.QWidget,
        plan_id: str,
        channel: str,
        confirm_risks: bool = False,
    ) -> bool:
        """创建订单并展示二维码；MOCK 时可一键确认。成功返回 True。"""
        try:
            res = self._api_request(
                "POST",
                "/membership/orders",
                {
                    "plan_id": plan_id,
                    "channel": channel,
                    "device_fingerprint": self._device_fp(),
                    "display_name": self._device_display_name(),
                    "platform": platform_paths.platform_id(),
                    "confirm_risks": bool(confirm_risks),
                },
                self._auth_access_token,
                timeout=30,
            )
        except Exception as e:
            QtWidgets.QMessageBox.warning(parent, self._t("下单失败", "Order failed"), str(e))
            return False
        data = res.get("data") or {}
        order_id = str(data.get("order_id") or "")
        if not order_id:
            QtWidgets.QMessageBox.warning(parent, self._t("下单失败", "Order failed"), self._t("未返回订单号", "No order id"))
            return False

        pay_dlg = QtWidgets.QDialog(parent)
        pay_dlg.setWindowTitle(self._t("扫码支付", "Scan to pay"))
        pay_dlg.resize(360, 420)
        lay = QtWidgets.QVBoxLayout(pay_dlg)
        ch_label = "支付宝" if channel == "alipay" else "微信"
        lay.addWidget(QtWidgets.QLabel(self._t(f"请使用{ch_label}扫描二维码完成支付", f"Scan with {channel} to pay")))
        amt = int(data.get("amount_fen") or 0)
        lay.addWidget(QtWidgets.QLabel(self._t(f"金额：¥{amt/100:.2f}", f"Amount: ¥{amt/100:.2f}")))
        qr_lbl = QtWidgets.QLabel()
        qr_lbl.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        qr_lbl.setMinimumSize(220, 220)
        b64 = str(data.get("qr_image_base64") or "")
        if b64:
            pm = QtGui.QPixmap()
            pm.loadFromData(base64.b64decode(b64))
            qr_lbl.setPixmap(pm.scaled(220, 220, QtCore.Qt.AspectRatioMode.KeepAspectRatio, QtCore.Qt.TransformationMode.SmoothTransformation))
        else:
            qr_lbl.setText(str(data.get("code_url") or order_id))
            qr_lbl.setWordWrap(True)
        lay.addWidget(qr_lbl)
        status_lbl = QtWidgets.QLabel(self._t("等待支付…", "Waiting for payment…"))
        lay.addWidget(status_lbl)
        btn_row = QtWidgets.QHBoxLayout()
        btn_mock = QtWidgets.QPushButton(self._t("模拟支付成功", "Mock pay success"))
        btn_mock.setVisible(bool(data.get("mock")))
        btn_close = QtWidgets.QPushButton(self._t("关闭", "Close"))
        btn_row.addWidget(btn_mock)
        btn_row.addStretch(1)
        btn_row.addWidget(btn_close)
        lay.addLayout(btn_row)

        paid = {"ok": False}
        timer = QtCore.QTimer(pay_dlg)

        def _poll():
            try:
                r = self._api_request("GET", f"/membership/orders/{order_id}", None, self._auth_access_token, timeout=12)
                st = str((r.get("data") or {}).get("status") or "")
                if st == "paid":
                    paid["ok"] = True
                    status_lbl.setText(self._t("已确认收款，正在更新权益…", "Payment confirmed; updating benefits…"))
                    timer.stop()
                    self._sync_license_silent()
                    QtCore.QTimer.singleShot(350, pay_dlg.accept)
            except Exception:
                pass

        def _on_mock():
            try:
                self._api_request("POST", f"/membership/orders/{order_id}/mock-pay", {}, self._auth_access_token, timeout=15)
                paid["ok"] = True
                status_lbl.setText(self._t("已确认收款，正在更新权益…", "Payment confirmed; updating benefits…"))
                self._sync_license_silent()
                QtCore.QTimer.singleShot(350, pay_dlg.accept)
            except Exception as e:
                QtWidgets.QMessageBox.warning(pay_dlg, self._t("模拟支付失败", "Mock pay failed"), str(e))

        timer.timeout.connect(_poll)
        timer.start(2000)
        btn_mock.clicked.connect(_on_mock)
        btn_close.clicked.connect(pay_dlg.reject)
        pay_dlg.exec()
        timer.stop()
        return bool(paid["ok"])

    def _auth_is_licensed(self) -> bool:
        return bool(self._auth_access_token) and (self._license_status or "").lower() == "active"

    def closeEvent(self, event):  # noqa: N802
        try:
            self._cloud_push_device_snapshot_silent()
        except Exception:
            pass
        super().closeEvent(event)

    def _sync_license_silent(self) -> bool:
        """Pull /licenses/current; auto-refresh on AUTH_006. Returns True if still logged in."""
        if not self._auth_access_token:
            return False
        try:
            res = self._api_request("GET", "/licenses/current", None, self._auth_access_token, timeout=15)
            data = res.get("data", {}) or {}
            self._sync_license_from_api_data(data)
            if not self._check_device_bound_or_logout(data):
                return False
            self._record_online_session_ok()
            self._save_auth_state()
            self._refresh_auth_account_button()
            self._refresh_action_buttons_by_state()
            # Silent same-machine snapshot restore + optional cross-PC wizard
            try:
                self._cloud_pull_device_snapshot_silent()
            except Exception:
                pass
            try:
                QtCore.QTimer.singleShot(800, self._cloud_maybe_prompt_restore_wizard)
            except Exception:
                pass
            try:
                self._cloud_push_device_snapshot_silent()
            except Exception:
                pass
            return True
        except RuntimeError as e:
            if self._handle_license_http_error(e, allow_refresh=True):
                return bool(self._auth_access_token)
            return bool(self._auth_access_token)

    def _handle_license_http_error(self, e: Exception, allow_refresh: bool = True) -> bool:
        """处理带 Bearer 的接口错误：封禁则清登录；access 过期则尝试 refresh 后重试 licenses/current。返回 True 表示已处理（含清登录）。"""
        msg = str(e)
        code = getattr(e, "code", "") if isinstance(e, ApiHttpError) else ""
        if "AUTH_008" in msg or ("403" in msg and "禁用" in msg):
            self._clear_auth_state()
            self.append_log(
                self._t("账号已被禁用，已清除本地登录。", "Account disabled; local login cleared.")
            )
            QtWidgets.QMessageBox.warning(
                self,
                self._t("账号已禁用", "Account disabled"),
                self._t("你的账号已被禁用，本地登录已清除。", "Your account has been disabled; local login was cleared."),
            )
            return True
        if code == "LIC_004" or "LIC_004" in msg:
            self._force_logout_device_unbound()
            return True
        if allow_refresh and "AUTH_006" in msg and self._auth_refresh_token:
            try:
                r = self._api_request("POST", "/auth/refresh", {"refresh_token": self._auth_refresh_token}, timeout=15)
                d = r.get("data", {})
                self._auth_access_token = str(d.get("access_token") or "")
                self._auth_refresh_token = str(d.get("refresh_token") or self._auth_refresh_token)
                self._save_auth_state()
                res2 = self._api_request("GET", "/licenses/current", None, self._auth_access_token, timeout=15)
                data2 = res2.get("data", {}) or {}
                self._sync_license_from_api_data(data2)
                if not self._check_device_bound_or_logout(data2):
                    return True
                self._record_online_session_ok()
                self._save_auth_state()
                self._refresh_auth_account_button()
                self._refresh_action_buttons_by_state()
                return True
            except RuntimeError as e2:
                s2 = str(e2)
                c2 = getattr(e2, "code", "") if isinstance(e2, ApiHttpError) else ""
                if "AUTH_008" in s2 or ("403" in s2 and "禁用" in s2):
                    return self._handle_license_http_error(e2, allow_refresh=False)
                if "AUTH_004" in s2 or "AUTH_005" in s2:
                    self._clear_auth_state()
                    self.append_log(self._t("刷新令牌无效或已过期，已清除登录。", "Refresh token invalid or expired; login cleared."))
                    return True
                if c2 in {"LIC_003", "LIC_004"} or "LIC_003" in s2 or "LIC_004" in s2:
                    self._force_logout_device_unbound()
                    return True
                return False
        return False

    def _check_device_bound_or_logout(self, data: Optional[Dict[str, Any]] = None) -> bool:
        """若 device_bound=false 则强制登出。返回 True 表示仍保持登录。"""
        if isinstance(data, dict) and "device_bound" in data:
            self._device_bound = bool(data.get("device_bound"))
        if self._auth_access_token and self._device_bound is False:
            self._force_logout_device_unbound()
            return False
        return True

    @QtCore.Slot()
    def _poll_online_session(self):
        if not self._auth_access_token:
            return
        try:
            res = self._api_request("GET", "/licenses/current", None, self._auth_access_token, timeout=15)
            data = res.get("data", {}) or {}
            self._sync_license_from_api_data(data)
            if not self._check_device_bound_or_logout(data):
                return
            self._record_online_session_ok()
            self._save_auth_state()
            self._refresh_auth_account_button()
            self._refresh_action_buttons_by_state()
        except RuntimeError as e:
            if self._handle_license_http_error(e, allow_refresh=True):
                return
            # 网络异常：保留本地登录，等待下次轮询或用户手动查询

    def _startup_revalidate_session(self):
        if not self._auth_access_token:
            return
        if self._startup_session_busy:
            return
        try:
            last = float(self._settings.value("auth/last_online_ok_at", 0) or 0)
        except Exception:
            last = 0.0
        if time.time() - last <= self._client_offline_grace_sec:
            return
        self._startup_session_busy = True
        token = self._auth_access_token

        def _work():
            return self._api_request("GET", "/licenses/current", None, token, timeout=12)

        def _done(res, err, th):
            self._startup_session_busy = False
            if err is not None:
                msg = str(err)
                if msg.startswith("NETWORK:") or "NETWORK:" in msg:
                    self._clear_auth_state()
                    self.append_log(
                        self._t(
                            "已超过允许的离线时长且当前无法连接服务器，本地登录已清除，请联网后重新登录。",
                            "Offline longer than allowed and server unreachable; login cleared. Please reconnect and sign in again.",
                        )
                    )
                    QtWidgets.QMessageBox.warning(
                        self,
                        self._t("需重新登录", "Please sign in again"),
                        self._t(
                            "本地已超过 3 天未成功连接服务器校验账号，且当前仍无法联网。\n"
                            "为安全起见已清除登录，请联网后重新登录。",
                            "No successful server check for over 3 days and you are still offline.\n"
                            "Login was cleared for security. Please go online and sign in again.",
                        ),
                    )
                    return
                if self._handle_license_http_error(err if isinstance(err, Exception) else RuntimeError(msg), allow_refresh=True):
                    return
                if "AUTH_006" in msg:
                    self._clear_auth_state()
                    self.append_log(
                        self._t(
                            "访问令牌无效或已过期且未能自动刷新，已清除登录。",
                            "Access token invalid/expired and could not refresh; login cleared.",
                        )
                    )
                return
            if not isinstance(res, dict):
                return
            try:
                data = res.get("data", {}) or {}
                self._sync_license_from_api_data(data)
                if not self._check_device_bound_or_logout(data):
                    return
                self._record_online_session_ok()
                self._save_auth_state()
                self._refresh_auth_account_button()
                self._refresh_action_buttons_by_state()
            except Exception:
                pass

        self._run_in_thread(_work, _done)

    def _api_base(self) -> str:
        b = (self._backend_base_url or BACKEND_DEFAULT_BASE).strip()
        while b.endswith("/"):
            b = b[:-1]
        return b

    def _refresh_auth_account_button(self) -> None:
        """顶部仅保留一个账号按钮：未登录显示「登录/授权」，已登录显示邮箱/昵称与授权简态。"""
        if not self._auth_access_token:
            full = self._t("登录/授权", "Login / License")
            self.btn_auth_center.setText(full)
            apply_tip(self.btn_auth_center, "btn_auth_center", lang_zh=self._lang_zh())
            self.btn_auth_center.setStyleSheet(
                "QPushButton#authBtn { background:#F3F6FA; color:#51606F; border:1px solid #D7E0EA; border-radius:16px; padding:5px 14px; }"
                "QPushButton#authBtn:hover { background:#E9EFF6; }"
            )
            return
        ident = (self._auth_login_email or self._auth_user_name or self._auth_user_id or "-").strip()
        licensed = (self._license_status or "").lower() == "active"
        tag = self._t("已授权", "Licensed") if licensed else self._t("未授权", "Not licensed")
        full = f"{ident} ({tag})"
        tip_parts = [full]
        help_tip = tip_text("btn_auth_center", lang_zh=self._lang_zh())
        if help_tip:
            tip_parts.append(help_tip)
        if self._license_expire_at:
            tip_parts.append(self._t(f"到期: {self._license_expire_at}", f"Expires: {self._license_expire_at}"))
        self.btn_auth_center.setToolTip("\n".join(tip_parts))
        fm = QtGui.QFontMetrics(self.btn_auth_center.font())
        max_w = max(80, self.btn_auth_center.maximumWidth() - 16)
        self.btn_auth_center.setText(fm.elidedText(full, QtCore.Qt.ElideMiddle, max_w))
        if licensed:
            self.btn_auth_center.setStyleSheet(
                "QPushButton#authBtn { background:#EAF8F1; color:#177245; border:1px solid #9AD6B8; border-radius:16px; padding:5px 14px; }"
                "QPushButton#authBtn:hover { background:#DEF2E7; }"
            )
        else:
            self.btn_auth_center.setStyleSheet(
                "QPushButton#authBtn { background:#FFF4E8; color:#9A5B1E; border:1px solid #F0C79C; border-radius:16px; padding:5px 14px; }"
                "QPushButton#authBtn:hover { background:#FFE9D3; }"
            )

    def _set_device_connection_badge(self, state: str) -> None:
        st = (state or "unknown").lower()
        if st == "online":
            txt = self._t("已连接", "Connected")
            color = "#16A34A"
            tip = txt
        elif st == "warning":
            txt = self._t("已连接 · 无容量", "Connected · No capacity")
            color = "#CA8A04"
            tip = self._t(
                "设备已连接，但容量为 0，硬盘不可读写。请检查接线、供电或设备模式。",
                "Device is connected but capacity is 0; disk is not readable/writable. Check cable, power, or device mode.",
            )
        elif st == "offline":
            txt = self._t("已断开", "Disconnected")
            color = "#DC2626"
            tip = txt
        else:
            txt = self._t("未选择", "Not selected")
            color = "#6B7280"
            tip = txt
        self.lb_device_conn.setText(txt)
        self.lb_device_conn.setStyleSheet(f"QLabel#deviceConnText {{ color:{color}; font-weight:600; background:transparent; border:none; }}")
        icon = device_status_icon(st, size=18)
        self.lb_device_conn_icon.setPixmap(icon.pixmap(18, 18))
        if hasattr(self, "device_conn_status"):
            self.device_conn_status.setToolTip(tip)

    def _apply_device_online_ui(self, is_online: Optional[bool], size_bytes: int = 0) -> None:
        d = self.current_disk()
        if d is not None and is_online and size_bytes > 0:
            try:
                d.size_bytes = int(size_bytes)
            except Exception:
                pass
        self._device_online_state = None if is_online is None else bool(is_online)
        if is_online is None:
            self._set_device_connection_badge("unknown")
        elif is_online and size_bytes <= 0:
            self._set_device_connection_badge("warning")
        elif is_online:
            self._set_device_connection_badge("online")
        else:
            self._set_device_connection_badge("offline")
        self._refresh_action_buttons_by_state()
        self._refresh_device_summary_card()

    def _refresh_device_connection_from_list(self) -> None:
        """After a full scan: derive online state from in-memory disk list (no PowerShell)."""
        d = self.current_disk()
        if not d:
            self._apply_device_online_ui(None, 0)
            return
        matched = next((x for x in (self._disks or []) if int(x.number) == int(d.number)), None)
        if matched is None:
            self._apply_device_online_ui(False, 0)
            return
        size_bytes = int(getattr(matched, "size_bytes", 0) or 0)
        self._apply_device_online_ui(True, size_bytes)

    def _probe_device_connection_async(self) -> None:
        """Background lightweight Get-Disk -Number for the selected disk."""
        d = self.current_disk()
        if not d:
            self._apply_device_online_ui(None, 0)
            return
        if self._device_conn_busy:
            return
        self._device_conn_busy = True
        disk_num = int(d.number)

        def _work():
            return probe_disk_online(disk_num)

        def _done(res, err, th):
            self._device_conn_busy = False
            if err is not None:
                # Keep last selection usable if probe fails.
                size_bytes = int(getattr(self.current_disk(), "size_bytes", 0) or 0) if self.current_disk() else 0
                self._apply_device_online_ui(True, size_bytes)
                return
            is_online = False
            size_bytes = 0
            if isinstance(res, tuple) and len(res) >= 2:
                is_online = bool(res[0])
                size_bytes = int(res[1] or 0)
            self._apply_device_online_ui(is_online, size_bytes)

        self._run_in_thread(_work, _done)

    def _refresh_device_connection_state(self) -> None:
        """Compatibility entry: prefer list when available, else async probe."""
        d = self.current_disk()
        if not d:
            self._apply_device_online_ui(None, 0)
            return
        if any(int(x.number) == int(d.number) for x in (self._disks or [])):
            self._refresh_device_connection_from_list()
            return
        self._probe_device_connection_async()

    @QtCore.Slot()
    def _poll_device_connection_state(self) -> None:
        if not getattr(self, "_device_conn_poll_active", True):
            return
        if not self.current_disk():
            self._device_conn_poll_timer.setInterval(30000)
            self._apply_device_online_ui(None, 0)
            return
        self._device_conn_poll_timer.setInterval(15000)
        self._probe_device_connection_async()

    def _mipi_status_suffix(self, st: Optional[Dict[str, Any]] = None) -> Tuple[str, str, str, str]:
        """返回菜单短后缀 (zh, en) 与 tooltip (zh, en)。"""
        addon = _mipi_find_addon_root(str(self._settings.value("paths/mipi_addon_dir", "") or ""))
        st = st if st is not None else getattr(self, "_mipi_hw_status", {}) or {}
        drv = bool(st.get("driver_installed"))
        dev = bool(st.get("device_present"))
        err = str(st.get("error") or "").strip()
        if err and not drv and not dev:
            zh = "状态未知"
            en = "status unknown"
        else:
            zh_drv = "驱动已装" if drv else "驱动未装"
            en_drv = "driver OK" if drv else "no driver"
            zh_dev = "已接入" if dev else "未接入"
            en_dev = "device on" if dev else "no device"
            zh = f"{zh_drv} · {zh_dev}"
            en = f"{en_drv} · {en_dev}"
            if not addon:
                zh = f"未下载 · {zh}"
                en = f"not downloaded · {en}"
        tip_zh = f"MiPiTester Plus：{zh}"
        tip_en = f"MiPiTester Plus: {en}"
        if err:
            tip_zh += f"（探测：{err}）"
            tip_en += f" (probe: {err})"
        detail = str(st.get("detail") or "")
        if detail:
            tip_zh += f" [{detail}]"
            tip_en += f" [{detail}]"
        return zh, en, tip_zh, tip_en

    def _apply_mipi_menu_status(self) -> None:
        if not hasattr(self, "act_mipi_tester"):
            return
        if not _WINDOWS_ONLY_ADDONS:
            self.act_mipi_tester.setText(
                self._t("MiPiTester Plus（仅 Windows）…", "MiPiTester Plus (Windows only)…")
            )
            tip = self._t(
                "MiPiTester Plus 需要 Windows 与 CYUSB3 驱动，macOS 客户端不可用。",
                "MiPiTester Plus requires Windows and the CYUSB3 driver; unavailable on macOS.",
            )
            self.act_mipi_tester.setToolTip(tip)
            self.act_mipi_tester.setStatusTip(tip)
            return
        zh_s, en_s, tip_zh, tip_en = self._mipi_status_suffix()
        self.act_mipi_tester.setText(
            self._t(f"MiPiTester Plus（{zh_s}）…", f"MiPiTester Plus ({en_s})…")
        )
        self.act_mipi_tester.setToolTip(self._t(tip_zh, tip_en))
        self.act_mipi_tester.setStatusTip(self._t(tip_zh, tip_en))

    def _apply_emmc_u3_menu_status(self) -> None:
        if not hasattr(self, "act_gl3224_upgrade"):
            return
        if not _WINDOWS_ONLY_ADDONS:
            self.act_gl3224_upgrade.setText(
                self._t(
                    "EMMC U3 PLUS（固件升级仅 Windows）…",
                    "EMMC U3 PLUS (firmware: Windows only)…",
                )
            )
            tip = self._t(
                "固件升级仅 Windows。若读卡器已以 Mass Storage 枚举，请在顶栏选盘做 GPT 读写。",
                "Firmware upgrade is Windows-only. If the reader enumerates as Mass Storage, "
                "select it in the top bar for GPT R/W.",
            )
            self.act_gl3224_upgrade.setToolTip(tip)
            self.act_gl3224_upgrade.setStatusTip(tip)
            ico = _gl3224_load_icon()
            if not ico.isNull():
                self.act_gl3224_upgrade.setIcon(ico)
            return
        vendor = _gl3224_find_vendor_source()
        code, ver = desktop_addons_client.package_status(
            USER_DATA_DIR,
            GL3224_ADDON_ID,
            local_full_root=vendor,
            remote=None,
            exe="FWUpgradeTool.exe",
        )
        if code == "update_available":
            zh_s, en_s = "可更新", "update available"
            if ver:
                zh_s = f"可更新 · v{ver}"
                en_s = f"update · v{ver}"
        elif code in ("ready", "local_dev"):
            zh_s, en_s = "已就绪", "ready"
            if ver and ver not in ("dev", "bundled"):
                zh_s = f"已就绪 · v{ver}"
                en_s = f"ready · v{ver}"
        else:
            zh_s, en_s = "未就绪", "not ready"
        self.act_gl3224_upgrade.setText(
            self._t(f"EMMC U3 PLUS（{zh_s}）…", f"EMMC U3 PLUS ({en_s})…")
        )
        tip = self._t(
            "读卡器固件升级：安装包已内置工具；有新版时可从清单更新。升级前请确保读卡器内无卡。",
            "Reader firmware upgrade: tool is bundled; update from manifest when available. Remove any card first.",
        )
        self.act_gl3224_upgrade.setToolTip(tip)
        self.act_gl3224_upgrade.setStatusTip(tip)
        ico = _gl3224_load_icon()
        if not ico.isNull():
            self.act_gl3224_upgrade.setIcon(ico)

    @QtCore.Slot()
    def _poll_mipi_hw_status(self) -> None:
        if self._mipi_status_busy:
            return
        self._mipi_status_busy = True

        class _MipiProbeWorker(QtCore.QObject):
            finished = QtCore.Signal(object)

            @QtCore.Slot()
            def run(self) -> None:
                try:
                    self.finished.emit(_mipi_probe_hw_driver())
                except Exception as e:
                    self.finished.emit(
                        {
                            "device_present": False,
                            "device_ok": False,
                            "driver_installed": False,
                            "detail": "",
                            "error": str(e),
                        }
                    )

        th = QtCore.QThread(self)
        worker = _MipiProbeWorker()
        worker.moveToThread(th)
        self._mipi_probe_thread = th
        self._mipi_probe_worker = worker

        def _done(st: object) -> None:
            self._mipi_status_busy = False
            if isinstance(st, dict):
                self._mipi_hw_status = st
            self._apply_mipi_menu_status()
            try:
                th.quit()
                th.wait(1000)
            except Exception:
                pass

        th.started.connect(worker.run)
        worker.finished.connect(_done)
        th.start()

    def _refresh_device_summary_card(self) -> None:
        if not hasattr(self, "lb_device_summary_title"):
            return
        d = self.current_disk()
        if not d:
            self.lb_device_summary_title.setText(self._t("未选择设备", "No device selected"))
            self.lb_device_summary_sub.setText(
                self._t("请先在顶部扫描并选择物理磁盘。", "Scan and select a physical disk in the top bar.")
            )
            self._set_device_reader_badge(None)
            if hasattr(self, "lb_device_page_intro"):
                self.lb_device_page_intro.setText(
                    self._t(
                        "扫描后可在顶部卡片列表中选择磁盘；EMMC U3 PLUS 会标注测试座/飞线座，EMMC ISP PLUS 按产品识别。",
                        "After scanning, pick a disk from the top card list. EMMC U3 PLUS labels test/flying-wire; EMMC ISP PLUS is identified as a product.",
                    )
            )
            return
        online = self._device_online_state is True
        state_txt = self._t("在线", "Online") if online else (
            self._t("离线", "Offline") if self._device_online_state is False else self._t("未知", "Unknown")
        )
        self.lb_device_summary_title.setText(d.short_title or d.friendly_name or f"PhysicalDrive{d.number}")
        self.lb_device_summary_sub.setText(
            self._t(
                f"PhysicalDrive {d.number} · 状态 {state_txt} · {d.bus_type or '-'}",
                f"PhysicalDrive {d.number} · Status {state_txt} · {d.bus_type or '-'}",
            )
        )
        self._set_device_reader_badge(d)
        if hasattr(self, "lb_device_page_intro"):
            if d.is_emmc_u3_plus() and d.u3_channel:
                hint_zh, hint_en = _u3_channel_hint(d.u3_channel)
                self.lb_device_page_intro.setText(self._t(hint_zh, hint_en))
            elif d.is_emmc_isp_plus():
                self.lb_device_page_intro.setText(
                    self._t(
                        "EMMC ISP PLUS：读卡器类设备，不区分测试座/飞线座。",
                        "EMMC ISP PLUS: card-reader class device; no test/flying-wire split.",
                    )
                )
            else:
                self.lb_device_page_intro.setText(
                    self._t(
                        "点击「读取设备信息」可拉取更完整的硬件/分区摘要。",
                        "Click Read Device Info for a fuller hardware / partition summary.",
            )
        )

    def _refresh_device_info_panel(self) -> None:
        if not hasattr(self, "device_info_view"):
            return
        self._refresh_device_summary_card()
        d = self.current_disk()
        if not d:
            self.device_info_view.setPlainText(
                self._t(
                    "未选择物理磁盘。\n请先在上方点击「扫描」并选择设备。",
                    "No physical disk selected.\nUse Scan above, then pick a device.",
                )
            )
            return
        cur_n = d.number
        lines = [
            self._t("当前磁盘", "Current disk") + f": {d.short_title}",
            self._t("PhysicalDrive 编号", "PhysicalDrive index") + f": {cur_n}",
            self._t("友好名称", "Friendly name") + f": {d.friendly_name or '-'}",
            self._t("型号", "Model") + f": {d.model or '-'}",
            self._t("总线", "Bus") + f": {d.bus_type or '-'}",
        ]
        if d.is_emmc_u3_plus():
            zh, en = _u3_channel_labels(d.u3_channel)
            lines.append(self._t("设备族", "Device family") + f": {EMMC_U3_PLUS_NAME}")
            lines.append(self._t("驱动类型", "Channel type") + f": {self._t(zh, en)}")
            hint_zh, hint_en = _u3_channel_hint(d.u3_channel)
            if hint_zh:
                lines.append(self._t("通道说明", "Channel note") + f": {self._t(hint_zh, hint_en)}")
        elif d.is_emmc_isp_plus():
            lines.append(self._t("设备族", "Device family") + f": {EMMC_ISP_PLUS_NAME}")
            lines.append(
                self._t(
                    "通道说明: 不区分测试座/飞线座。",
                    "Channel note: no test/flying-wire split.",
                )
            )
        if d.serial_number:
            lines.append(self._t("序列号", "Serial") + f": {d.serial_number}")
        if d.pnp_device_id:
            lines.append(self._t("PNP 设备 ID", "PNP device ID") + f": {d.pnp_device_id}")
        lines.append(self._t("完整标识", "Full label") + f": {d.display}")
        if self._device_info_sidebar_disk == cur_n and (self._device_info_sidebar_text or "").strip():
            lines.append("")
            lines.append(self._t("最近一次读取设备信息：", "Last device info read:"))
            lines.append(self._device_info_sidebar_text.strip())
        else:
            lines.append("")
            lines.append(
                self._t(
                    "尚未读取本磁盘的设备详情。\n请在本页点击「读取设备信息」。",
                    "Device details for this disk were not read yet.\nClick Read Device Info on this page.",
                )
            )
        self.device_info_view.setPlainText("\n".join(lines))

    def _has_feature(self, feature: str) -> bool:
        return feature in set(str(x) for x in (self._license_features or []))

    def _license_allows(self, feature: str) -> bool:
        if not self._auth_access_token:
            return False
        if (self._license_status or "").lower() != "active":
            return False
        return self._has_feature(feature)

    def _set_enabled_by_license(self, btn: QtWidgets.QPushButton, desired_enabled: bool, feature: str, extra_feature: Optional[str] = None):
        allow = self._license_allows(feature)
        if extra_feature:
            allow = allow and self._has_feature(extra_feature)
        btn.setEnabled(bool(desired_enabled) and bool(allow))
        if (not bool(desired_enabled)) or allow:
            # Restore catalog tip (do not wipe helpful hover text).
            reapply_bound_tip(btn, lang_zh=self._lang_zh())
            return
        tip = self._t(
            f"当前授权不包含功能位：{feature}" + (f" + {extra_feature}" if extra_feature else ""),
            f"Current license is missing feature: {feature}" + (f" + {extra_feature}" if extra_feature else ""),
        )
        btn.setToolTip(tip)

    def _ensure_feature_or_warn(self, feature: str, action_zh: str, action_en: str, extra_feature: Optional[str] = None) -> bool:
        ok = self._license_allows(feature)
        if extra_feature:
            ok = ok and self._has_feature(extra_feature)
        if ok:
            return True
        missing = feature + (f", {extra_feature}" if extra_feature else "")
        msg = self._t(
            f"{action_zh} 需要授权功能位：{missing}\n请联系管理员开通权限。",
            f"{action_en} requires license feature(s): {missing}\nPlease contact administrator to enable the permission.",
        )
        self.append_log(
            self._t(
                f"操作被授权策略拦截：{action_zh}，缺少功能位 {missing}。请联系管理员开通权限。",
                f"Blocked by license policy: {action_en}, missing {missing}. Please contact administrator.",
            )
        )
        QtWidgets.QMessageBox.warning(self, self._t("授权不足", "Insufficient License"), msg)
        return False

    def _refresh_action_buttons_by_state(self):
        has_parts = bool(self._gpt and (self._gpt.get("partitions") or []))
        has_disk = self.current_disk() is not None
        d = self.current_disk()
        size_ok = bool(d is not None and int(getattr(d, "size_bytes", 0) or 0) > 0)
        disk_online = bool(has_disk and self._device_online_state is True and size_ok)
        # Device-info reads must remain available for every selected disk.  Some card
        # readers do not expose a matching WMI object, so an online-state probe is not
        # a valid prerequisite for this diagnostic action.
        self.btn_read_device_info.setEnabled(has_disk)
        if hasattr(self, "btn_detect_gpt"):
            self.btn_detect_gpt.setEnabled(has_disk and not self._gpt_detect_busy)
        self.btn_analyze.setEnabled(disk_online)
        if hasattr(self, "btn_read_device_info"):
            if self._device_info_busy:
                self.btn_read_device_info.setText(self._t("读取中…", "Reading…"))
                self.btn_read_device_info.setToolTip(
                    self._t("正在读取；再次点击可取消并重试。", "Reading; click again to cancel and retry.")
                )
            else:
                self.btn_read_device_info.setText(self._t("读取设备信息", "Read Device Info"))
                reapply_bound_tip(self.btn_read_device_info, lang_zh=self._lang_zh())
        self._set_enabled_by_license(self.btn_dump, has_parts and disk_online, "partition_read")
        self._set_enabled_by_license(self.btn_dump_batch, has_parts and disk_online, "partition_read", extra_feature="batch_export")
        self._set_enabled_by_license(self.btn_backup_write, has_parts and disk_online, "partition_write")
        self._set_enabled_by_license(self.btn_batch_write, has_parts and disk_online, "batch_write")
        self._set_enabled_by_license(self.btn_restore_backup, has_parts and disk_online, "partition_write")
        self._set_enabled_by_license(self.btn_mem_read, has_disk and disk_online, "full_disk_read")
        self._set_enabled_by_license(self.btn_mem_write, has_disk and disk_online, "full_disk_write")
        if hasattr(self, "_act_restore_backup"):
            self._act_restore_backup.setEnabled(self.btn_restore_backup.isEnabled())
            self._act_check_all.setEnabled(has_parts and disk_online)
            self._act_check_invert.setEnabled(has_parts and disk_online)
            self._act_check_clear.setEnabled(has_parts and disk_online)
        self._refresh_image_partition_buttons_state()

    def _refresh_image_partition_buttons_state(self) -> None:
        p = self._current_image_abs_path()
        has_file = bool(p and os.path.isfile(p))
        has_parts = bool(self._image_gpt and (self._image_gpt.get("partitions") or []))
        self.btn_image_browse.setEnabled(True)
        self._set_enabled_by_license(self.btn_image_analyze, has_file, LICENSE_FEATURE_IMAGE_PARTITION_READ)
        self._set_enabled_by_license(self.btn_img_dump, has_parts and has_file, LICENSE_FEATURE_IMAGE_PARTITION_READ)
        self._set_enabled_by_license(
            self.btn_img_dump_batch,
            has_parts and has_file,
            LICENSE_FEATURE_IMAGE_PARTITION_READ,
            extra_feature=LICENSE_FEATURE_IMAGE_BATCH_EXPORT,
        )
        self._set_enabled_by_license(self.btn_img_backup_write, has_parts and has_file, LICENSE_FEATURE_IMAGE_PARTITION_WRITE)
        self._set_enabled_by_license(self.btn_img_batch_write, has_parts and has_file, LICENSE_FEATURE_IMAGE_BATCH_WRITE)
        self._set_enabled_by_license(self.btn_img_restore, has_parts and has_file, LICENSE_FEATURE_IMAGE_PARTITION_WRITE)
        if hasattr(self, "_act_img_restore"):
            self._act_img_restore.setEnabled(self.btn_img_restore.isEnabled())
            self._act_img_check_all.setEnabled(has_parts and has_file)
            self._act_img_check_invert.setEnabled(has_parts and has_file)
            self._act_img_check_clear.setEnabled(has_parts and has_file)

    def _api_request(
        self,
        method: str,
        path: str,
        payload: Optional[Dict[str, Any]] = None,
        bearer_token: Optional[str] = None,
        timeout: int = 20,
    ) -> Dict[str, Any]:
        url = f"{self._api_base()}{path}"
        headers: Dict[str, str] = {"Content-Type": "application/json"}
        if bearer_token:
            headers["Authorization"] = f"Bearer {bearer_token}"
        req_id = f"gui_{int(time.time()*1000)}"
        headers["X-Request-Id"] = req_id
        data = None
        if payload is not None:
            data = json.dumps(payload, ensure_ascii=False).encode("utf-8")
        req = urllib.request.Request(url, data=data, headers=headers, method=method.upper())
        try:
            resp = urlopen_verified(req, timeout=timeout)
            text = resp.read().decode("utf-8", "ignore")
            obj = json.loads(text) if text else {}
            if isinstance(obj, dict):
                return obj
            raise RuntimeError(self._t("接口返回格式异常。", "Invalid API response format."))
        except urllib.error.HTTPError as e:
            body = e.read().decode("utf-8", "ignore")
            try:
                obj = json.loads(body) if body else {}
            except Exception:
                obj = {}
            if isinstance(obj, dict) and (not obj.get("ok", True)) and isinstance(obj.get("error"), dict):
                emsg = str(obj["error"].get("message") or body or e.reason)
                ecode = str(obj["error"].get("code") or e.code)
                detail = obj["error"].get("detail")
                if not isinstance(detail, dict):
                    detail = {}
                raise ApiHttpError(ecode, emsg, detail)
            raise RuntimeError(f"HTTP {e.code}: {body or e.reason}")
        except urllib.error.URLError as e:
            reason = getattr(e, "reason", e)
            extra = ""
            if isinstance(reason, ssl.SSLError) or "SSL" in str(reason).upper():
                extra = f" [{ssl_diag_snapshot()}]"
            raise RuntimeError(f"NETWORK: {reason}{extra}")
        except TimeoutError as e:
            raise RuntimeError(f"NETWORK: {e}")
        except ApiHttpError:
            raise
        except Exception as e:
            raise RuntimeError(str(e))

    def _refresh_client_config_from_backend(self, timeout: int = 8, *, sync: bool = False) -> None:
        """从服务端 GET /config/client 拉取轮询间隔、离线宽限期与协议版本；失败则保留当前值（含默认）。"""

        def _apply(res: dict) -> None:
            try:
                data = res.get("data") or {}
                poll = int(data.get("session_poll_interval_sec") or CLIENT_SESSION_POLL_DEFAULT_SEC)
                grace = int(data.get("offline_grace_sec") or CLIENT_OFFLINE_GRACE_DEFAULT_SEC)
                poll = max(60, min(86400, poll))
                grace = max(3600, min(7776000, grace))
                self._client_offline_grace_sec = grace
                self._client_session_poll_ms = poll * 1000
                if hasattr(self, "_session_poll_timer") and self._session_poll_timer is not None:
                    self._session_poll_timer.setInterval(self._client_session_poll_ms)
                self._apply_legal_config(data.get("legal"))
            except Exception:
                pass

        if sync:
            try:
                res = self._api_request("GET", "/config/client", None, None, timeout=timeout)
                if isinstance(res, dict):
                    _apply(res)
            except Exception:
                pass
            return

        if self._client_config_busy:
            return
        self._client_config_busy = True

        def _work():
            return self._api_request("GET", "/config/client", None, None, timeout=timeout)

        def _done(res, err, th):
            self._client_config_busy = False
            if err is not None or not isinstance(res, dict):
                return
            _apply(res)

        self._run_in_thread(_work, _done)

    def _apply_legal_config(self, legal: Any) -> None:
        """应用服务端下发的协议版本与地址；版本变化会使本地同意记录失效，登录时重新征询。"""
        if not isinstance(legal, dict):
            return
        version = str(legal.get("version") or "").strip()
        if version:
            self._legal_version = version
            self._settings.setValue("legal/server_version", version)
        ua_url = str(legal.get("user_agreement_url") or "").strip()
        if ua_url:
            self._legal_user_agreement_url = ua_url
            self._settings.setValue("legal/user_agreement_url", ua_url)
        pp_url = str(legal.get("privacy_policy_url") or "").strip()
        if pp_url:
            self._legal_privacy_policy_url = pp_url
            self._settings.setValue("legal/privacy_policy_url", pp_url)

    def _legal_consent_accepted(self) -> bool:
        """本地是否已同意当前版本的用户协议与隐私政策。"""
        agreed = str(self._settings.value("legal/agreed_version", "") or "").strip()
        return bool(agreed) and agreed == (self._legal_version or LEGAL_VERSION_FALLBACK)

    def _record_legal_consent(self) -> None:
        self._settings.setValue("legal/agreed_version", self._legal_version or LEGAL_VERSION_FALLBACK)
        self._settings.setValue("legal/agreed_at", datetime.now().astimezone().isoformat(timespec="seconds"))

    def _open_legal_page(self, kind: str) -> None:
        if kind == "privacy":
            url = getattr(self, "_legal_privacy_policy_url", "") or LEGAL_PRIVACY_POLICY_URL_FALLBACK
        else:
            url = getattr(self, "_legal_user_agreement_url", "") or LEGAL_USER_AGREEMENT_URL_FALLBACK
        QtGui.QDesktopServices.openUrl(QtCore.QUrl(url))

    @QtCore.Slot()
    def on_open_auth_center(self, start_page: str = ""):
        """分态引导：未登录 → 邮箱登录/注册；未授权 → 卡密；已授权 → 账号摘要。

        start_page: optional ``renew`` to open membership renew (扩充容量入口).
        """
        if not self._auth_access_token:
            # 登录页要按最新协议版本决定勾选框初值，短超时以免拖慢弹窗
            self._refresh_client_config_from_backend(timeout=3, sync=True)
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("登录与授权", "Login & License"))
        dlg.resize(560, 560)
        outer = QtWidgets.QVBoxLayout(dlg)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        _primary_ss = (
            "QPushButton { background:#2563EB; color:#fff; border:none; border-radius:10px; "
            "padding:8px 16px; font-weight:600; }"
            "QPushButton:hover { background:#1D4ED8; }"
            "QPushButton:disabled { background:#93C5FD; }"
        )
        _ghost_ss = (
            "QPushButton { background:#FFFFFF; color:#111827; border:1px solid #E5E7EB; "
            "border-radius:10px; padding:8px 14px; }"
            "QPushButton:hover { background:#F5F6F8; }"
            "QPushButton:disabled { color:#9CA3AF; background:#F9FAFB; border-color:#E5E7EB; }"
        )
        _danger_ss = (
            "QPushButton { background:#FFFFFF; color:#DC2626; border:1px solid #FECACA; "
            "border-radius:10px; padding:8px 14px; }"
            "QPushButton:hover { background:#FEF2F2; }"
        )
        _input_ss = (
            "QLineEdit { background:#FFFFFF; border:1px solid #E5E7EB; border-radius:8px; padding:8px 10px; }"
        )
        _card_ss = (
            "QFrame#authSummaryCard { background:#F9FAFB; border:1px solid #E5E7EB; border-radius:12px; }"
        )

        stack = QtWidgets.QStackedWidget()
        PAGE_LOGIN, PAGE_ACTIVATE, PAGE_ACCOUNT, PAGE_RENEW, PAGE_DEVICES = 0, 1, 2, 3, 4

        # ---- Login page ----
        page_login = QtWidgets.QWidget()
        login_lay = QtWidgets.QVBoxLayout(page_login)
        login_lay.setContentsMargins(0, 0, 0, 0)
        login_lay.setSpacing(10)
        lb_login_title = QtWidgets.QLabel(self._t("邮箱登录 / 注册", "Email sign-in / register"))
        lb_login_title.setStyleSheet("font-size:16px; font-weight:700; color:#111827;")
        lb_login_hint = QtWidgets.QLabel(
            self._t(
                "使用邮箱验证码登录；新账号自动注册并获赠 7 天周会员。也可登录后开通会员或使用卡密。",
                "Sign in with email code. New accounts get a free 7-day weekly membership. You can also subscribe or use a card key.",
            )
        )
        lb_login_hint.setWordWrap(True)
        lb_login_hint.setStyleSheet("color:#6B7280;")
        le_email = QtWidgets.QLineEdit()
        le_email.setPlaceholderText(self._t("邮箱地址", "Email address"))
        le_email.setStyleSheet(_input_ss)
        if self._auth_login_email:
            le_email.setText(self._auth_login_email)
        le_code = QtWidgets.QLineEdit()
        le_code.setPlaceholderText(self._t("邮箱验证码", "Email verification code"))
        le_code.setStyleSheet(_input_ss)
        cb_legal = QtWidgets.QCheckBox()
        cb_legal.setChecked(self._legal_consent_accepted())
        lb_legal = QtWidgets.QLabel(
            self._t(
                '我已阅读并同意 <a href="ua">《用户协议》</a> 和 <a href="pp">《隐私政策》</a>',
                'I have read and agree to the <a href="ua">User Agreement</a> and <a href="pp">Privacy Policy</a>',
            )
        )
        lb_legal.setWordWrap(True)
        lb_legal.setStyleSheet("color:#6B7280;")
        lb_legal.linkActivated.connect(lambda href: self._open_legal_page("privacy" if href == "pp" else "terms"))
        legal_row = QtWidgets.QHBoxLayout()
        legal_row.setSpacing(6)
        legal_row.setContentsMargins(0, 0, 0, 0)
        legal_row.addWidget(cb_legal, 0, QtCore.Qt.AlignmentFlag.AlignTop)
        legal_row.addWidget(lb_legal, 1)
        login_btns = QtWidgets.QHBoxLayout()
        login_btns.setSpacing(8)
        btn_send = QtWidgets.QPushButton(self._t("发送验证码", "Send code"))
        btn_send.setStyleSheet(_ghost_ss)
        btn_verify = QtWidgets.QPushButton(self._t("登录", "Sign in"))
        btn_verify.setStyleSheet(_primary_ss)
        btn_send.setEnabled(cb_legal.isChecked())
        btn_verify.setEnabled(cb_legal.isChecked())

        def _on_legal_toggled(checked: bool):
            btn_send.setEnabled(bool(checked))
            btn_verify.setEnabled(bool(checked))
            if checked:
                self._record_legal_consent()

        cb_legal.toggled.connect(_on_legal_toggled)
        login_btns.addWidget(btn_send)
        login_btns.addWidget(btn_verify)
        adv = QtWidgets.QToolButton()
        adv.setText(self._t("高级：后端地址", "Advanced: backend URL"))
        adv.setCheckable(True)
        adv.setStyleSheet("QToolButton { border:none; color:#6B7280; text-align:left; }")
        adv.setToolButtonStyle(QtCore.Qt.ToolButtonStyle.ToolButtonTextOnly)
        le_base = QtWidgets.QLineEdit(self._backend_base_url or BACKEND_DEFAULT_BASE)
        le_base.setStyleSheet(_input_ss)
        le_base.setVisible(False)
        adv.toggled.connect(le_base.setVisible)
        login_lay.addWidget(lb_login_title)
        login_lay.addWidget(lb_login_hint)
        login_lay.addWidget(le_email)
        login_lay.addWidget(le_code)
        login_lay.addLayout(legal_row)
        login_lay.addLayout(login_btns)
        login_lay.addWidget(adv)
        login_lay.addWidget(le_base)
        login_lay.addStretch(1)

        # ---- Activate page ----
        page_activate = QtWidgets.QWidget()
        act_lay = QtWidgets.QVBoxLayout(page_activate)
        act_lay.setContentsMargins(0, 0, 0, 0)
        act_lay.setSpacing(10)
        lb_act_title = QtWidgets.QLabel(self._t("开通会员", "Activate membership"))
        lb_act_title.setStyleSheet("font-size:16px; font-weight:700; color:#111827;")
        lb_act_email = QtWidgets.QLabel("")
        lb_act_email.setStyleSheet("color:#111827; font-weight:600;")
        lb_act_hint = QtWidgets.QLabel(
            self._t(
                "账号已登录，但尚未授权。可开通会员，或使用卡密激活。",
                "Signed in but not licensed. Subscribe or activate with a card key.",
            )
        )
        lb_act_hint.setWordWrap(True)
        lb_act_hint.setStyleSheet("color:#6B7280;")
        btn_go_renew_act = QtWidgets.QPushButton(self._t("开通会员", "Subscribe"))
        btn_go_renew_act.setStyleSheet(_primary_ss)
        le_card = QtWidgets.QLineEdit()
        le_card.setPlaceholderText(self._t("输入 16 位卡密（可选）", "Enter 16-char card key (optional)"))
        le_card.setStyleSheet(_input_ss)
        act_btns = QtWidgets.QHBoxLayout()
        act_btns.setSpacing(8)
        btn_card = QtWidgets.QPushButton(self._t("使用卡密授权", "Activate card key"))
        btn_card.setStyleSheet(_ghost_ss)
        btn_card_file = QtWidgets.QPushButton(self._t("导入卡密文件", "Import card file"))
        btn_card_file.setStyleSheet(_ghost_ss)
        act_btns.addWidget(btn_card)
        act_btns.addWidget(btn_card_file)
        btn_logout_act = QtWidgets.QPushButton(self._t("退出登录", "Sign out"))
        btn_logout_act.setStyleSheet(_danger_ss)
        act_lay.addWidget(lb_act_title)
        act_lay.addWidget(lb_act_email)
        act_lay.addWidget(lb_act_hint)
        act_lay.addWidget(btn_go_renew_act)
        act_lay.addWidget(le_card)
        act_lay.addLayout(act_btns)
        act_lay.addStretch(1)
        act_lay.addWidget(btn_logout_act, 0, QtCore.Qt.AlignmentFlag.AlignLeft)

        # ---- Account page ----
        page_account = QtWidgets.QWidget()
        acc_lay = QtWidgets.QVBoxLayout(page_account)
        acc_lay.setContentsMargins(0, 0, 0, 0)
        acc_lay.setSpacing(10)
        lb_acc_title = QtWidgets.QLabel(self._t("账号与授权", "Account & license"))
        lb_acc_title.setStyleSheet("font-size:16px; font-weight:700; color:#111827;")
        summary = QtWidgets.QFrame()
        summary.setObjectName("authSummaryCard")
        summary.setStyleSheet(_card_ss)
        sum_lay = QtWidgets.QVBoxLayout(summary)
        sum_lay.setContentsMargins(14, 12, 14, 12)
        sum_lay.setSpacing(6)
        lb_sum_email = QtWidgets.QLabel("")
        lb_sum_email.setStyleSheet("font-weight:700; color:#111827; font-size:14px;")
        lb_sum_status = QtWidgets.QLabel("")
        lb_sum_status.setStyleSheet("color:#177245; font-weight:600;")
        lb_sum_expire = QtWidgets.QLabel("")
        lb_sum_expire.setStyleSheet("color:#6B7280;")
        lb_sum_feats = QtWidgets.QLabel("")
        lb_sum_feats.setWordWrap(True)
        lb_sum_feats.setStyleSheet("color:#6B7280;")
        lb_sum_plan = QtWidgets.QLabel("")
        lb_sum_plan.setStyleSheet("color:#111827;")
        lb_sum_devices = QtWidgets.QLabel("")
        lb_sum_devices.setStyleSheet("color:#6B7280;")
        lb_sum_gift = QtWidgets.QLabel("")
        lb_sum_gift.setStyleSheet("color:#2563EB;")
        lb_sum_gift.setWordWrap(True)
        sum_lay.addWidget(lb_sum_email)
        sum_lay.addWidget(lb_sum_status)
        sum_lay.addWidget(lb_sum_plan)
        sum_lay.addWidget(lb_sum_expire)
        sum_lay.addWidget(lb_sum_devices)
        sum_lay.addWidget(lb_sum_gift)
        sum_lay.addWidget(lb_sum_feats)
        acc_btns = QtWidgets.QHBoxLayout()
        acc_btns.setSpacing(8)
        btn_renew = QtWidgets.QPushButton(self._t("续费会员", "Renew"))
        btn_renew.setStyleSheet(_primary_ss)
        btn_devices = QtWidgets.QPushButton(self._t("设备管理", "Devices"))
        btn_devices.setStyleSheet(_ghost_ss)
        btn_change_card = QtWidgets.QPushButton(self._t("更换卡密", "Change card key"))
        btn_change_card.setStyleSheet(_ghost_ss)
        btn_logout_acc = QtWidgets.QPushButton(self._t("退出登录", "Sign out"))
        btn_logout_acc.setStyleSheet(_danger_ss)
        acc_btns.addWidget(btn_renew)
        acc_btns.addWidget(btn_devices)
        acc_btns.addWidget(btn_change_card)
        acc_btns.addWidget(btn_logout_acc)
        acc_btns.addStretch(1)
        acc_lay.addWidget(lb_acc_title)
        acc_lay.addWidget(summary)
        acc_lay.addLayout(acc_btns)
        acc_lay.addStretch(1)

        # ---- Renew / membership page ----
        page_renew = QtWidgets.QWidget()
        renew_lay = QtWidgets.QVBoxLayout(page_renew)
        renew_lay.setContentsMargins(0, 0, 0, 0)
        renew_lay.setSpacing(10)
        lb_renew_banner = QtWidgets.QLabel("")
        lb_renew_banner.setStyleSheet(
            "background:#F3F4F6; color:#374151; border-radius:8px; padding:8px 10px;"
        )
        lb_renew_banner.setWordWrap(True)
        lb_renew_title = QtWidgets.QLabel(self._t("续费会员", "Renew membership"))
        lb_renew_title.setStyleSheet("font-size:18px; font-weight:700; color:#111827;")
        lb_renew_title.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        plan_tabs = QtWidgets.QButtonGroup(page_renew)
        plan_tabs_row = QtWidgets.QHBoxLayout()
        plan_tabs_row.setSpacing(6)
        plan_btn_map: Dict[str, QtWidgets.QPushButton] = {}
        _plan_tab_labels = {
            "weekly": self._t("周会员", "Weekly"),
            "monthly": self._t("月会员", "Monthly"),
            "yearly": self._t("年会员", "Yearly"),
            "lifetime": self._t("永久版", "Lifetime"),
        }
        for pid, label in _plan_tab_labels.items():
            gb0 = self._cloud_quota_gb_for_plan(pid)
            b = QtWidgets.QPushButton(self._t(f"{label}\n{gb0}GB", f"{label}\n{gb0}GB"))
            b.setCheckable(True)
            b.setMinimumHeight(48)
            b.setStyleSheet(
                "QPushButton { background:#F3F4F6; border:none; border-radius:8px; padding:6px 10px; "
                "text-align:center; }"
                "QPushButton:checked { background:#111827; color:#fff; font-weight:600; }"
            )
            plan_tabs.addButton(b)
            plan_btn_map[pid] = b
            plan_tabs_row.addWidget(b)
        plan_btn_map["yearly"].setChecked(True)
        plan_card = QtWidgets.QFrame()
        plan_card.setObjectName("authSummaryCard")
        plan_card.setStyleSheet(
            "QFrame#authSummaryCard { background:#FFFFFF; border:2px solid #111827; border-radius:12px; }"
        )
        pc_lay = QtWidgets.QVBoxLayout(plan_card)
        pc_lay.setContentsMargins(14, 12, 14, 12)
        lb_plan_badge = QtWidgets.QLabel(self._t("最受欢迎", "Most popular"))
        lb_plan_badge.setStyleSheet(
            "background:#111827; color:#fff; border-radius:6px; padding:2px 8px; font-size:11px;"
        )
        lb_plan_badge.setFixedWidth(72)
        lb_plan_price = QtWidgets.QLabel("")
        lb_plan_price.setStyleSheet("font-size:22px; font-weight:800; color:#111827;")
        lb_plan_meta = QtWidgets.QLabel("")
        lb_plan_meta.setStyleSheet("color:#6B7280;")
        lb_plan_meta.setWordWrap(True)
        # Custom-painted pill guarantees rounded ends on all Windows/Qt themes.
        plan_uplift = _RoundedPill()
        plan_uplift.setVisible(False)
        pay_ch_row = QtWidgets.QHBoxLayout()
        rb_alipay = QtWidgets.QRadioButton(self._t("支付宝", "Alipay"))
        rb_wechat = QtWidgets.QRadioButton(self._t("微信", "WeChat"))
        rb_alipay.setChecked(True)
        pay_ch_row.addWidget(rb_alipay)
        pay_ch_row.addWidget(rb_wechat)
        pay_ch_row.addStretch(1)
        btn_buy = QtWidgets.QPushButton(self._t("续费", "Renew"))
        btn_buy.setStyleSheet(_primary_ss)
        btn_renew_back = QtWidgets.QPushButton(self._t("返回", "Back"))
        btn_renew_back.setStyleSheet(_ghost_ss)
        pc_lay.addWidget(lb_plan_badge, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        pc_lay.addWidget(lb_plan_price)
        pc_lay.addWidget(lb_plan_meta)
        pc_lay.addWidget(plan_uplift, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        pc_lay.addLayout(pay_ch_row)
        pc_lay.addWidget(btn_buy)
        renew_lay.addWidget(lb_renew_banner)
        renew_lay.addWidget(lb_renew_title)
        renew_lay.addLayout(plan_tabs_row)
        renew_lay.addWidget(plan_card)
        renew_lay.addWidget(btn_renew_back, 0, QtCore.Qt.AlignmentFlag.AlignLeft)
        renew_lay.addStretch(1)
        _plans_cache: Dict[str, Dict[str, Any]] = {}

        # ---- Devices page（卡片列表，参考设备锁定页）----
        page_devices = QtWidgets.QWidget()
        page_devices.setObjectName("devicePage")
        page_devices.setStyleSheet("QWidget#devicePage { background:#F3F4F6; }")
        dev_lay = QtWidgets.QVBoxLayout(page_devices)
        dev_lay.setContentsMargins(0, 0, 0, 0)
        dev_lay.setSpacing(10)
        lb_dev_banner = QtWidgets.QLabel("")
        lb_dev_banner.setStyleSheet(
            "background:#FFFFFF; color:#111827; border:1px solid #E5E7EB; border-radius:10px; "
            "padding:10px 12px; font-weight:700; font-size:14px;"
        )
        lb_dev_hint = QtWidgets.QLabel("")
        lb_dev_hint.setWordWrap(True)
        lb_dev_hint.setStyleSheet("color:#6B7280; padding:0 2px;")
        dev_scroll = QtWidgets.QScrollArea()
        dev_scroll.setWidgetResizable(True)
        dev_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        dev_scroll.setStyleSheet("QScrollArea { background:transparent; border:none; }")
        dev_scroll_inner = QtWidgets.QWidget()
        dev_scroll_inner.setStyleSheet("background:transparent;")
        dev_cards_lay = QtWidgets.QVBoxLayout(dev_scroll_inner)
        dev_cards_lay.setContentsMargins(0, 0, 2, 0)
        dev_cards_lay.setSpacing(10)
        dev_cards_lay.addStretch(1)
        dev_scroll.setWidget(dev_scroll_inner)
        lb_dev_empty = QtWidgets.QLabel(self._t("暂无绑定设备", "No devices bound"))
        lb_dev_empty.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        lb_dev_empty.setStyleSheet("color:#9CA3AF; padding:24px;")
        lb_dev_empty.setVisible(False)
        dev_btn_row = QtWidgets.QHBoxLayout()
        btn_dev_back = QtWidgets.QPushButton(self._t("返回", "Back"))
        btn_dev_back.setStyleSheet(_ghost_ss)
        btn_dev_refresh = QtWidgets.QPushButton(self._t("刷新", "Refresh"))
        btn_dev_refresh.setStyleSheet(_ghost_ss)
        dev_btn_row.addStretch(1)
        dev_btn_row.addWidget(btn_dev_refresh)
        dev_btn_row.addWidget(btn_dev_back)
        dev_lay.addWidget(lb_dev_banner)
        dev_lay.addWidget(lb_dev_hint)
        dev_lay.addWidget(lb_dev_empty)
        dev_lay.addWidget(dev_scroll, 1)
        dev_lay.addLayout(dev_btn_row)

        stack.addWidget(page_login)
        stack.addWidget(page_activate)
        stack.addWidget(page_account)
        stack.addWidget(page_renew)
        stack.addWidget(page_devices)
        outer.addWidget(stack, 1)

        lb_action = QtWidgets.QLabel("")
        lb_action.setWordWrap(True)
        outer.addWidget(lb_action)

        btn_close = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.StandardButton.Close)
        btn_close.rejected.connect(dlg.reject)
        outer.addWidget(btn_close)

        def _set_action_hint(msg_zh: str, msg_en: str, is_error: bool = False):
            color = "#DC2626" if is_error else "#16A34A"
            lb_action.setText(f"<span style='color:{color}'>{self._t(msg_zh, msg_en)}</span>")

        def _sync_base_from_ui():
            self._backend_base_url = le_base.text().strip() or BACKEND_DEFAULT_BASE
            self._save_ui_preferences()
            self._refresh_client_config_from_backend()

        def _device_fp() -> str:
            return self._device_fp()

        def _license_status_label() -> str:
            st = (self._license_status or "unlicensed").lower()
            mapping = {
                "active": self._t("已授权", "Licensed"),
                "expired": self._t("已过期", "Expired"),
                "revoked": self._t("已吊销", "Revoked"),
                "unlicensed": self._t("未授权", "Not licensed"),
            }
            return mapping.get(st, self._license_status or "-")

        def _refresh_account_summary():
            email = (self._auth_login_email or self._auth_user_name or self._auth_user_id or "-").strip()
            lb_act_email.setText(self._t(f"当前账号：{email}", f"Account: {email}"))
            lb_sum_email.setText(email)
            lb_sum_status.setText(self._t(f"授权状态：{_license_status_label()}", f"License: {_license_status_label()}"))
            if self._auth_is_licensed():
                lb_sum_status.setStyleSheet("color:#177245; font-weight:600;")
            else:
                lb_sum_status.setStyleSheet("color:#9A5B1E; font-weight:600;")
            _acc_gb = self._cloud_quota_gb_for_plan(self._membership_plan or "none")
            if _acc_gb <= 0 and self._auth_is_licensed() and str(self._license_source or "") == "card_key":
                _acc_gb = 20
            lb_sum_plan.setText(
                self._t(
                    f"会员档：{self._membership_plan_label(self._membership_plan)}"
                    + (f" · 云空间 {_acc_gb}GB" if _acc_gb > 0 else ""),
                    f"Plan: {self._membership_plan_label(self._membership_plan)}"
                    + (f" · {_acc_gb}GB cloud" if _acc_gb > 0 else ""),
                )
            )
            if self._license_is_permanent or (
                (self._membership_plan or "").lower() == "lifetime" and not self._license_expire_at
            ):
                lb_sum_expire.setText(self._t("到期时间：永久", "Expires: lifetime"))
            elif self._license_expire_at:
                lb_sum_expire.setText(self._t(f"到期时间：{self._license_expire_at}", f"Expires: {self._license_expire_at}"))
            else:
                lb_sum_expire.setText(self._t("到期时间：—", "Expires: —"))
            md = self._license_max_devices
            dc = self._license_device_count
            if md is not None:
                lb_sum_devices.setText(self._t(f"设备：{dc} / {md}", f"Devices: {dc} / {md}"))
            else:
                lb_sum_devices.setText(self._t("设备：—", "Devices: —"))
            if self._register_gift_granted or (
                (self._membership_plan or "").lower() == "weekly"
                and self._auth_is_licensed()
            ):
                # 仅在本会话刚获赠时强调；其余情况不打扰
                if self._register_gift_granted:
                    lb_sum_gift.setText(self._t("已获赠 7 天周会员", "Free 7-day weekly membership granted"))
                else:
                    lb_sum_gift.setText("")
            else:
                lb_sum_gift.setText("")
            feats = ", ".join(self._license_features) if self._license_features else "—"
            lb_sum_feats.setText(self._t(f"功能：{feats}", f"Features: {feats}"))

        def _selected_plan_id() -> str:
            for pid, b in plan_btn_map.items():
                if b.isChecked():
                    return pid
            return "yearly"

        _preview_cache: Dict[str, Any] = {"data": None}

        def _set_renew_purchase_enabled(enabled: bool):
            btn_buy.setEnabled(enabled)
            rb_alipay.setEnabled(enabled)
            rb_wechat.setEnabled(enabled)
            for b in plan_btn_map.values():
                b.setEnabled(True)  # 仍可切换查看套餐；永久时买钮禁用
            if not enabled and self._license_is_permanent:
                for b in plan_btn_map.values():
                    b.setEnabled(False)

        def _refresh_renew_card():
            pid = _selected_plan_id()
            p = _plans_cache.get(pid) or {}
            fen = int(p.get("price_fen") or {"weekly": 990, "monthly": 2500, "yearly": 19900, "lifetime": 29900}.get(pid, 0))
            days = p.get("days")
            max_d = int(p.get("max_devices") or {"weekly": 1, "monthly": 3, "yearly": 3, "lifetime": 5}.get(pid, 1))
            cloud_gb = self._cloud_quota_gb_for_plan(pid, p)
            lb_plan_badge.setVisible(bool(p.get("recommended")) or pid == "yearly")
            lb_plan_price.setText(self._t(f"¥{fen/100:.2f}", f"¥{fen/100:.2f}"))
            if days is None:
                dur = self._t("永久有效", "Lifetime")
            else:
                dur = self._t(f"{days} 天", f"{days} days")
            lb_plan_meta.setText(
                self._t(
                    f"{self._membership_plan_label(pid)} · {dur} · {max_d} 台设备 · 云空间 {cloud_gb}GB",
                    f"{self._membership_plan_label(pid)} · {dur} · {max_d} devices · {cloud_gb}GB cloud",
                )
            )

            # One uplift pill only when capacity increases vs current
            cur_plan = str(self._membership_plan or "none").lower()
            if not self._auth_is_licensed():
                cur_plan = "none"
            cur_gb = self._cloud_quota_gb_for_plan(cur_plan)
            if cur_gb <= 0 and self._auth_is_licensed() and str(self._license_source or "") == "card_key":
                cur_gb = 20
            if cloud_gb > cur_gb:
                delta = cloud_gb - cur_gb
                plan_uplift.setText(self._t(f"+{delta}GB 云空间", f"+{delta}GB cloud"))
                plan_uplift.adjustSize()
                plan_uplift.setVisible(True)
            else:
                plan_uplift.clear()
                plan_uplift.setVisible(False)

            preview: Dict[str, Any] = {}
            if self._auth_access_token:
                try:
                    preview = self._fetch_purchase_preview(pid)
                    _preview_cache["data"] = preview
                except Exception:
                    preview = _preview_cache.get("data") or {}

            is_perm = bool(preview.get("is_permanent")) if preview else bool(self._license_is_permanent)
            if is_perm:
                self._license_is_permanent = True
            src = str(preview.get("license_source") or self._license_source or "")

            if is_perm:
                lb_renew_banner.setText(
                    self._t(
                        "当前为永久授权，无需再购买会员。",
                        "You already have a permanent license; purchase is not needed.",
                    )
                )
                _set_renew_purchase_enabled(False)
            else:
                parts: List[str] = []
                if self._license_expire_at and self._auth_is_licensed():
                    parts.append(
                        self._t(
                            f"当前授权到期：{self._license_expire_at}（购买将在剩余时长上叠加）",
                            f"Current license expires: {self._license_expire_at} (purchase stacks remaining days)",
                        )
                    )
                else:
                    parts.append(self._t("选择套餐开通或续费会员", "Choose a plan to subscribe or renew"))
                if src == "card_key":
                    parts.append(
                        self._t(
                            "当前为卡密授权；购买会员将按套餐调整设备上限与云空间。",
                            "Card-key license active; membership will adjust device limit and cloud quota.",
                        )
                    )
                risks = list(preview.get("risks") or []) if preview else []
                if risks:
                    parts.append(
                        self._t(
                            "所选套餐可能降低设备上限或档位展示，下单前将请您确认。",
                            "Selected plan may lower device limit or plan tier; you will confirm before paying.",
                        )
                    )
                lb_renew_banner.setText(" ".join(parts))
                _set_renew_purchase_enabled(True)

        def _load_plans():
            try:
                res = self._api_request("GET", "/membership/plans", None, timeout=15)
                plans = (res.get("data") or {}).get("plans") or []
                _plans_cache.clear()
                for p in plans:
                    if isinstance(p, dict) and p.get("plan_id"):
                        _plans_cache[str(p["plan_id"])] = p
            except Exception:
                pass
            for tab_pid, btn in plan_btn_map.items():
                label = _plan_tab_labels.get(tab_pid, tab_pid)
                gb = self._cloud_quota_gb_for_plan(tab_pid, _plans_cache.get(tab_pid))
                btn.setText(self._t(f"{label}\n{gb}GB", f"{label}\n{gb}GB"))
            _refresh_renew_card()

        def _fmt_device_time(raw: str) -> str:
            s = str(raw or "").strip()
            if not s:
                return "—"
            try:
                dt = datetime.fromisoformat(s.replace("Z", "+00:00"))
                return dt.strftime("%Y-%m-%d %H:%M")
            except Exception:
                return s[:16].replace("T", " ")

        def _platform_title(plat: str, display_name: str) -> str:
            p = (plat or "").strip().lower()
            mapping = {
                "windows": "Windows",
                "win": "Windows",
                "win32": "Windows",
                "win64": "Windows",
                "macos": "macOS",
                "mac": "macOS",
                "darwin": "macOS",
                "linux": "Linux",
            }
            title = mapping.get(p)
            if title:
                return title
            name = (display_name or "").strip()
            return name or (plat or self._t("未知设备", "Unknown"))

        def _clear_device_cards():
            while dev_cards_lay.count():
                item = dev_cards_lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.deleteLater()

        def _build_device_card(d: Dict[str, Any]) -> QtWidgets.QFrame:
            fp = str(d.get("device_fingerprint") or "")
            plat = str(d.get("platform") or "unknown")
            display_name = str(d.get("display_name") or fp)
            locked = bool(d.get("locked"))
            seen_raw = str(d.get("first_seen_at") or d.get("last_seen_at") or "")
            seen = _fmt_device_time(seen_raw)
            title = _platform_title(plat, display_name)

            # 注意：父控件 setStyleSheet 若无选择器，会作用到所有子控件并冲掉圆角。
            # 必须用 QFrame#id / QPushButton#id / QLabel#id 限定作用域。
            card = QtWidgets.QFrame()
            card.setObjectName("deviceLockCard")
            card.setStyleSheet(
                "QFrame#deviceLockCard {"
                "  background:#FFFFFF; border:1px solid #E5E7EB; border-radius:12px;"
                "}"
            )
            outer_c = QtWidgets.QVBoxLayout(card)
            outer_c.setContentsMargins(0, 0, 0, 0)
            outer_c.setSpacing(0)

            head = QtWidgets.QFrame()
            head.setObjectName("deviceCardHead")
            head.setStyleSheet(
                "QFrame#deviceCardHead {"
                "  background:#F3F4F6;"
                "  border-top-left-radius:12px; border-top-right-radius:12px;"
                "}"
            )
            head_lay = QtWidgets.QHBoxLayout(head)
            head_lay.setContentsMargins(12, 12, 12, 12)
            head_lay.setSpacing(12)

            icon_box = QtWidgets.QLabel()
            icon_box.setObjectName("deviceCardIcon")
            icon_box.setFixedSize(44, 44)
            icon_box.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            icon_box.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
            icon_box.setStyleSheet(
                "QLabel#deviceCardIcon {"
                "  background:#FFFFFF; border:1px solid #E5E7EB; border-radius:10px;"
                "}"
            )
            icon_box.setPixmap(platform_os_icon(plat, 26).pixmap(26, 26))
            head_lay.addWidget(icon_box, 0, QtCore.Qt.AlignmentFlag.AlignTop)

            info = QtWidgets.QVBoxLayout()
            info.setSpacing(4)
            title_row = QtWidgets.QHBoxLayout()
            title_row.setSpacing(8)
            lb_title = QtWidgets.QLabel(title)
            lb_title.setStyleSheet(
                "QLabel { font-weight:700; font-size:14px; color:#111827; background:transparent; border:none; }"
            )
            # 用 QFrame 画胶囊：QLabel 圆角在部分环境下不可靠；半径取高度一半（22→11）
            badge = QtWidgets.QFrame()
            badge.setObjectName("deviceLockBadgeMuted" if locked else "deviceLockBadge")
            badge.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
            badge_lay = QtWidgets.QHBoxLayout(badge)
            badge_lay.setContentsMargins(10, 0, 10, 0)
            badge_lay.setSpacing(0)
            badge_text = QtWidgets.QLabel(
                self._t("已锁定", "Locked") if locked else self._t("未锁定", "Unlocked")
            )
            badge_text.setObjectName("deviceLockBadgeText")
            badge_text.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
            badge_lay.addWidget(badge_text)
            title_row.addWidget(lb_title)
            title_row.addWidget(badge, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
            title_row.addStretch(1)
            lb_time = QtWidgets.QLabel(self._t(f"登入时间: {seen}", f"Signed in: {seen}"))
            lb_time.setStyleSheet(
                "QLabel { color:#6B7280; font-size:12px; background:transparent; border:none; }"
            )
            if locked:
                tip = self._t(
                    "已锁定：登录后自动锁定；新设备登录时不会被顶掉",
                    "Locked after sign-in — won't be bumped by a new login",
                )
            else:
                tip = self._t(
                    "未锁定：仍可继续使用，但设备位满时可能被新登录顶替；被终止会退出登录",
                    "Unlocked — still usable, but may be replaced when full; terminate forces sign-out",
                )
            lb_tip = QtWidgets.QLabel(tip)
            lb_tip.setWordWrap(True)
            lb_tip.setStyleSheet(
                "QLabel { color:#9CA3AF; font-size:12px; background:transparent; border:none; }"
            )
            lb_host = QtWidgets.QLabel(display_name if display_name != title else "")
            lb_host.setStyleSheet(
                "QLabel { color:#9CA3AF; font-size:11px; background:transparent; border:none; }"
            )
            lb_host.setVisible(bool(display_name) and display_name != title)
            info.addLayout(title_row)
            info.addWidget(lb_time)
            info.addWidget(lb_tip)
            if lb_host.isVisible():
                info.addWidget(lb_host)
            head_lay.addLayout(info, 1)
            outer_c.addWidget(head)

            foot = QtWidgets.QFrame()
            foot.setObjectName("deviceCardFoot")
            foot.setStyleSheet(
                "QFrame#deviceCardFoot {"
                "  background:#FFFFFF;"
                "  border-bottom-left-radius:12px; border-bottom-right-radius:12px;"
                "}"
            )
            foot_lay = QtWidgets.QHBoxLayout(foot)
            foot_lay.setContentsMargins(12, 10, 12, 10)
            foot_lay.setSpacing(8)
            foot_lay.addStretch(1)

            # 胶囊：固定高度 28 + radius 14（999px 在部分 Qt/Windows 上会被忽略成直角）
            _pill_btn_ss = (
                "QPushButton {{"
                "  background:{bg}; color:#111827; border:1px solid {bd};"
                "  border-radius:14px; padding:0px 16px; font-weight:600;"
                "  min-height:28px; max-height:28px;"
                "}}"
                "QPushButton:hover {{ background:{hv}; }}"
            )
            btn_toggle = QtWidgets.QPushButton(
                self._t("解锁", "Unlock") if locked else self._t("锁定", "Lock")
            )
            btn_toggle.setObjectName("devicePillBtn")
            btn_toggle.setIcon(device_action_icon("unlock" if locked else "lock", 14))
            btn_toggle.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn_toggle.setFixedHeight(28)
            btn_toggle.setStyleSheet(
                _pill_btn_ss.format(bg="#FFFFFF", bd="#111827", hv="#F9FAFB")
            )
            btn_term = QtWidgets.QPushButton(self._t("终止", "Terminate"))
            btn_term.setObjectName("devicePillBtnMute")
            btn_term.setIcon(device_action_icon("terminate", 14))
            btn_term.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn_term.setFixedHeight(28)
            btn_term.setStyleSheet(
                _pill_btn_ss.format(bg="#F3F4F6", bd="#E5E7EB", hv="#E5E7EB")
            )
            # 同步给徽章一个本地样式，避免仅依赖 app.qss（打包旧资源时仍可见胶囊）
            if locked:
                badge.setStyleSheet(
                    "QFrame#deviceLockBadgeMuted {"
                    "  background:#E5E7EB; border:1px solid #E5E7EB; border-radius:11px;"
                    "  min-height:22px; max-height:22px;"
                    "}"
                    "QLabel#deviceLockBadgeText { background:transparent; border:none; color:#4B5563;"
                    "  font-size:11px; font-weight:600; }"
                )
            else:
                badge.setStyleSheet(
                    "QFrame#deviceLockBadge {"
                    "  background:#DBEAFE; border:1px solid #BFDBFE; border-radius:11px;"
                    "  min-height:22px; max-height:22px;"
                    "}"
                    "QLabel#deviceLockBadgeText { background:transparent; border:none; color:#1D4ED8;"
                    "  font-size:11px; font-weight:600; }"
                )
            btn_toggle.clicked.connect(lambda _=False, f=fp, lk=locked: on_dev_set_locked(not lk, f))
            btn_term.clicked.connect(lambda _=False, f=fp: on_dev_terminate(f))
            foot_lay.addWidget(btn_toggle)
            foot_lay.addWidget(btn_term)
            outer_c.addWidget(foot)
            return card

        def _refresh_devices_page():
            try:
                res = self._api_request("GET", "/licenses/current/devices", None, self._auth_access_token, timeout=15)
                data = res.get("data") or {}
                max_d = int(data.get("max_devices") or 0)
                cnt = int(data.get("device_count") or 0)
                lb_dev_banner.setText(self._t(f"{cnt} / {max_d} 台设备", f"{cnt} / {max_d} devices"))
                if data.get("all_locked"):
                    lb_dev_hint.setText(
                        self._t(
                            "设备位已满且全部锁定。新设备登录时需选择一台终止；本机被终止后会退出登录。",
                            "Slots full and all locked. New sign-in must terminate one device; being terminated signs you out.",
                        )
                    )
                else:
                    lb_dev_hint.setText(
                        self._t(
                            "登录会自动锁定本机。解锁后仍可使用，但满员时可能被顶；被终止会退出登录。",
                            "Sign-in auto-locks this device. Unlock keeps you signed in but you may be bumped when full; terminate signs you out.",
                        )
                    )
                _clear_device_cards()
                devices = list(data.get("devices") or [])
                lb_dev_empty.setVisible(not devices)
                dev_scroll.setVisible(bool(devices))
                for d in devices:
                    if isinstance(d, dict):
                        dev_cards_lay.addWidget(_build_device_card(d))
                dev_cards_lay.addStretch(1)
                self._license_max_devices = max_d
                self._license_device_count = cnt
            except Exception as e:
                lb_dev_hint.setText(str(e))
                _clear_device_cards()
                dev_cards_lay.addStretch(1)
                lb_dev_empty.setVisible(True)
                dev_scroll.setVisible(False)

        def _route_page():
            if not self._auth_access_token:
                stack.setCurrentIndex(PAGE_LOGIN)
            elif self._auth_is_licensed():
                _refresh_account_summary()
                stack.setCurrentIndex(PAGE_ACCOUNT)
            else:
                _refresh_account_summary()
                stack.setCurrentIndex(PAGE_ACTIVATE)

        _send_cd = {"n": 0}
        _send_timer = QtCore.QTimer(dlg)

        def _tick_send_countdown():
            _send_cd["n"] -= 1
            if _send_cd["n"] <= 0:
                _send_timer.stop()
                btn_send.setEnabled(cb_legal.isChecked())
                btn_send.setText(self._t("发送验证码", "Send code"))
            else:
                btn_send.setText(
                    self._t(f"重新发送({_send_cd['n']}s)", f"Resend ({_send_cd['n']}s)")
                )

        _send_timer.timeout.connect(_tick_send_countdown)

        def _require_legal_consent():
            if not cb_legal.isChecked():
                raise RuntimeError(
                    self._t(
                        "请先阅读并勾选同意《用户协议》和《隐私政策》。",
                        "Please read and accept the User Agreement and Privacy Policy first.",
                    )
                )
            self._record_legal_consent()

        def on_send():
            try:
                _sync_base_from_ui()
                _require_legal_consent()
                email = le_email.text().strip()
                if not email:
                    raise RuntimeError(self._t("请先输入邮箱。", "Please enter email first."))
                if _send_cd["n"] > 0:
                    return
                res = self._api_request("POST", "/auth/send-code", {"channel": "email", "target": email})
                req_id = str(res.get("data", {}).get("request_id", ""))
                self.append_log(self._t(f"验证码已发送，请查收邮箱。request_id={req_id}", f"Code sent. request_id={req_id}"))
                _set_action_hint("验证码已发送，请查收邮箱。", "Verification code sent. Check your email.")
                _send_cd["n"] = 60
                btn_send.setEnabled(False)
                btn_send.setText(self._t("重新发送(60s)", "Resend (60s)"))
                _send_timer.start(1000)
            except Exception as e:
                _set_action_hint(f"发送失败：{e}", f"Send failed: {e}", is_error=True)
                QtWidgets.QMessageBox.warning(self, self._t("发送失败", "Send Failed"), str(e))

        def on_verify():
            try:
                _sync_base_from_ui()
                _require_legal_consent()
                email = le_email.text().strip()
                code = le_code.text().strip()
                if not email or not code:
                    raise RuntimeError(self._t("请输入邮箱和验证码。", "Please enter email and code."))
                try:
                    res = self._api_request(
                        "POST",
                        "/auth/verify-code",
                        {
                            "channel": "email",
                            "target": email,
                            "code": code,
                            "device_fingerprint": _device_fp(),
                            "agreement_version": self._legal_version or LEGAL_VERSION_FALLBACK,
                        },
                    )
                    data = res.get("data", {})
                except ApiHttpError as ae:
                    if ae.code == "LIC_003" and ae.detail.get("login_ticket"):
                        data = self._prompt_complete_login_after_limit(dlg, ae.detail, email=email)
                        if data is None:
                            _set_action_hint(
                                "已取消：设备位已满，未完成登录。",
                                "Cancelled: device limit reached; sign-in not completed.",
                                is_error=True,
                            )
                            return
                    else:
                        raise
                self._apply_login_success(data if isinstance(data, dict) else {}, email=email)
                gift_skipped = str((data or {}).get("register_gift_skipped") or "").strip()
                self.append_log(self._t("登录成功。", "Signed in successfully."))
                if self._register_gift_granted:
                    _set_action_hint("登录成功，已获赠 7 天周会员。", "Signed in; free weekly membership granted.")
                elif gift_skipped == "device_already_claimed":
                    _set_action_hint(
                        "登录成功。本设备已领取过体验会员，未再次赠送；可开通会员或使用卡密。",
                        "Signed in. This device already claimed a trial; subscribe or use a card key.",
                    )
                elif self._auth_is_licensed():
                    _set_action_hint("登录成功，已自动进入授权状态。", "Signed in; license already active.")
                else:
                    _set_action_hint("登录成功，请开通会员或使用卡密。", "Signed in; subscribe or activate a card key.")
                _route_page()
            except Exception as e:
                _set_action_hint(f"登录失败：{e}", f"Login failed: {e}", is_error=True)
                QtWidgets.QMessageBox.warning(self, self._t("登录失败", "Login Failed"), str(e))

        def on_activate_card():
            try:
                _sync_base_from_ui()
                if not self._auth_access_token:
                    raise RuntimeError(self._t("请先完成邮箱登录。", "Please login first."))
                ck = le_card.text().strip()
                if not ck:
                    raise RuntimeError(self._t("请输入16位卡密。", "Please enter a 16-char card key."))
                res = self._api_request(
                    "POST",
                    "/licenses/activations/card-key",
                    {"card_key": ck, "device_fingerprint": _device_fp()},
                    self._auth_access_token,
                )
                data = res.get("data", {})
                self._record_online_session_ok()
                self._license_status = "active"
                self._license_expire_at = str(data.get("expire_at") or "")
                feats = data.get("features") or []
                self._license_features = [str(x) for x in feats] if isinstance(feats, list) else []
                self._save_auth_state()
                self._sync_license_silent()
                self._refresh_auth_account_button()
                self._refresh_action_buttons_by_state()
                le_card.clear()
                ents = data.get("entitlements") if isinstance(data.get("entitlements"), list) else []
                gift_hint = ""
                if ents:
                    gift_hint = self._t(
                        f"；附赠 {len(ents)} 项可领取",
                        f"; {len(ents)} gift item(s) to claim",
                    )
                    self._present_gift_entitlements(ents)
                _set_action_hint(
                    f"卡密授权成功：到期 {self._license_expire_at or '—'}{gift_hint}",
                    f"Card activation success: expire {self._license_expire_at or '—'}{gift_hint}",
                )
                _route_page()
            except Exception as e:
                # 可能是独立礼包卡：尝试 gift-packs/activate
                ck = le_card.text().strip()
                if ck and self._auth_access_token and self._try_activate_gift_pack_card(ck, _set_action_hint, _route_page):
                    le_card.clear()
                    return
                _set_action_hint(f"卡密授权失败：{e}", f"Card activation failed: {e}", is_error=True)
                QtWidgets.QMessageBox.warning(self, self._t("卡密授权失败", "Card Activation Failed"), str(e))

        def on_activate_card_file():
            try:
                _sync_base_from_ui()
                if not self._auth_access_token:
                    raise RuntimeError(self._t("请先完成邮箱登录。", "Please login first."))
                fp, _ = QtWidgets.QFileDialog.getOpenFileName(
                    dlg,
                    self._t("选择卡密文本文件", "Choose card key text file"),
                    "",
                    self._t("文本文件 (*.txt *.csv);;所有文件 (*.*)", "Text files (*.txt *.csv);;All files (*.*)"),
                )
                if not fp:
                    return
                with open(fp, "rb") as f:
                    b64 = base64.b64encode(f.read()).decode("ascii")
                res = self._api_request(
                    "POST",
                    "/licenses/activations/card-file",
                    {"content_base64": b64, "device_fingerprint": _device_fp()},
                    self._auth_access_token,
                )
                data = res.get("data", {})
                self._record_online_session_ok()
                self._license_status = "active"
                self._license_expire_at = str(data.get("expire_at") or "")
                feats = data.get("features") or []
                self._license_features = [str(x) for x in feats] if isinstance(feats, list) else []
                self._save_auth_state()
                self._sync_license_silent()
                self._refresh_auth_account_button()
                self._refresh_action_buttons_by_state()
                ents = data.get("entitlements") if isinstance(data.get("entitlements"), list) else []
                gift_hint = ""
                if ents:
                    gift_hint = self._t(
                        f"；附赠 {len(ents)} 项可领取",
                        f"; {len(ents)} gift item(s) to claim",
                    )
                    self._present_gift_entitlements(ents)
                _set_action_hint(
                    f"文件卡密授权成功：命中 {data.get('matched_card_key')}{gift_hint}",
                    f"Card file activation success: matched {data.get('matched_card_key')}{gift_hint}",
                )
                _route_page()
            except Exception as e:
                _set_action_hint(f"文件卡密授权失败：{e}", f"Card file activation failed: {e}", is_error=True)
                QtWidgets.QMessageBox.warning(self, self._t("文件卡密授权失败", "Card File Activation Failed"), str(e))

        def on_logout():
            self._clear_auth_state()
            le_code.clear()
            le_card.clear()
            self.append_log(self._t("已退出登录。", "Signed out."))
            _set_action_hint("已退出登录。", "Signed out.")
            _route_page()

        def on_change_card():
            le_card.clear()
            stack.setCurrentIndex(PAGE_ACTIVATE)
            _set_action_hint("请输入新的卡密完成更换。", "Enter a new card key to switch license.")

        def on_go_renew():
            _load_plans()
            stack.setCurrentIndex(PAGE_RENEW)

        def on_go_devices():
            _refresh_devices_page()
            stack.setCurrentIndex(PAGE_DEVICES)

        def on_buy():
            if self._license_is_permanent:
                QtWidgets.QMessageBox.information(
                    dlg,
                    self._t("无需购买", "No purchase needed"),
                    self._t("当前为永久授权，无需再购买会员。", "You already have a permanent license."),
                )
                return
            pid = _selected_plan_id()
            ch = "alipay" if rb_alipay.isChecked() else "wechat"
            confirm_risks = False
            try:
                preview = self._fetch_purchase_preview(pid)
                _preview_cache["data"] = preview
            except Exception as e:
                QtWidgets.QMessageBox.warning(dlg, self._t("无法预览", "Preview failed"), str(e))
                return
            if not preview.get("can_purchase", True):
                QtWidgets.QMessageBox.information(
                    dlg,
                    self._t("无法购买", "Cannot purchase"),
                    str(preview.get("block_message") or self._t("当前不可购买该套餐", "This plan is not available")),
                )
                _refresh_renew_card()
                return
            risks = list(preview.get("risks") or [])
            if risks or str(preview.get("license_source") or "") == "card_key":
                if not self._confirm_purchase_risks(dlg, preview):
                    _set_action_hint("已取消购买。", "Purchase cancelled.", is_error=True)
                    return
                confirm_risks = True
            before_snap = self._membership_snapshot()
            if self._show_membership_pay_dialog(dlg, pid, ch, confirm_risks=confirm_risks):
                after_snap = self._membership_snapshot()
                # Prefer preview.after when sync fields lag; merge non-empty after
                prev_after = (_preview_cache.get("data") or {}).get("after") or {}
                if isinstance(prev_after, dict):
                    for k in ("membership_plan", "expire_at", "max_devices"):
                        if after_snap.get(k) in (None, "", "none") and prev_after.get(k) not in (None, ""):
                            after_snap[k] = prev_after.get(k)
                    if prev_after.get("expire_at") is None and str(prev_after.get("membership_plan") or "") == "lifetime":
                        after_snap["is_permanent"] = True
                        after_snap["expire_at"] = None
                self._show_membership_success_dialog(dlg, before_snap, after_snap, plan_id=pid)
                _set_action_hint(
                    "支付成功，会员权益已更新。",
                    "Payment successful; membership updated.",
                )
                _refresh_account_summary()
                _route_page()
            else:
                _set_action_hint("未完成支付。", "Payment not completed.", is_error=True)

        def on_dev_set_locked(locked: bool, fp: str = ""):
            target = str(fp or "").strip()
            if not target:
                QtWidgets.QMessageBox.information(dlg, self._t("提示", "Tip"), self._t("设备无效", "Invalid device"))
                return
            try:
                self._api_request(
                    "PATCH",
                    f"/licenses/current/devices/{target}",
                    {"locked": locked},
                    self._auth_access_token,
                    timeout=15,
                )
                _refresh_devices_page()
            except Exception as e:
                QtWidgets.QMessageBox.warning(dlg, self._t("操作失败", "Failed"), str(e))

        def on_dev_terminate(fp: str = ""):
            target = str(fp or "").strip()
            if not target:
                QtWidgets.QMessageBox.information(dlg, self._t("提示", "Tip"), self._t("设备无效", "Invalid device"))
                return
            is_self = target == _device_fp()
            confirm_msg = (
                self._t("确定终止本机登录？终止后将退出账号。", "Terminate this PC session? You will be signed out.")
                if is_self
                else self._t("确定终止该设备登录？对方将被强制退出。", "Terminate that device? It will be signed out.")
            )
            if QtWidgets.QMessageBox.question(
                dlg,
                self._t("确认终止", "Confirm"),
                confirm_msg,
            ) != QtWidgets.QMessageBox.StandardButton.Yes:
                return
            try:
                self._api_request(
                    "DELETE",
                    f"/licenses/current/devices/{target}",
                    None,
                    self._auth_access_token,
                    timeout=15,
                )
                if is_self:
                    dlg.accept()
                    self._force_logout_device_unbound(
                        self._t("本机设备已终止，本地登录已清除。", "This device was terminated; local login cleared.")
                    )
                    return
                _refresh_devices_page()
            except Exception as e:
                QtWidgets.QMessageBox.warning(dlg, self._t("操作失败", "Failed"), str(e))

        for _b in plan_btn_map.values():
            _b.clicked.connect(_refresh_renew_card)

        btn_send.clicked.connect(on_send)
        btn_verify.clicked.connect(on_verify)
        btn_card.clicked.connect(on_activate_card)
        btn_card_file.clicked.connect(on_activate_card_file)
        btn_logout_act.clicked.connect(on_logout)
        btn_logout_acc.clicked.connect(on_logout)
        btn_change_card.clicked.connect(on_change_card)
        btn_go_renew_act.clicked.connect(on_go_renew)
        btn_renew.clicked.connect(on_go_renew)
        btn_devices.clicked.connect(on_go_devices)
        btn_renew_back.clicked.connect(_route_page)
        btn_dev_back.clicked.connect(_route_page)
        btn_buy.clicked.connect(on_buy)
        btn_dev_refresh.clicked.connect(_refresh_devices_page)

        _zh = self._lang_zh()
        apply_tip(le_email, "auth_le_email", lang_zh=_zh)
        apply_tip(le_code, "auth_le_code", lang_zh=_zh)
        apply_tip(le_base, "auth_le_base", lang_zh=_zh)
        apply_tip(le_card, "auth_le_card", lang_zh=_zh)
        apply_tip(btn_send, "auth_btn_send", lang_zh=_zh)
        apply_tip(btn_verify, "auth_btn_verify", lang_zh=_zh)
        apply_tip(btn_card, "auth_btn_card", lang_zh=_zh)
        apply_tip(btn_card_file, "auth_btn_card_file", lang_zh=_zh)
        apply_tip(btn_change_card, "auth_btn_change_card", lang_zh=_zh)
        apply_tip(btn_logout_act, "auth_btn_logout", lang_zh=_zh)
        apply_tip(btn_logout_acc, "auth_btn_logout", lang_zh=_zh)

        if self._auth_access_token:
            self._sync_license_silent()
            if not self._auth_access_token:
                _set_action_hint("登录已失效，请重新登录。", "Session expired; please sign in again.", is_error=True)
            elif self._auth_is_licensed():
                _set_action_hint("已自动进入授权登录状态。", "Already licensed; showing account.")
            else:
                _set_action_hint("请完成卡密授权。", "Please activate a card key.")
        _route_page()
        if (start_page or "").strip().lower() == "renew" and self._auth_access_token:
            try:
                on_go_renew()
                _set_action_hint(
                    "续费可提升会员档位与云空间配额；后期将支持单独加购容量包。",
                    "Renew for a higher plan/quota; paid capacity packs coming later.",
                )
            except Exception:
                pass
        dlg.exec()

    def append_log(self, s: str):
        ts = datetime.now().strftime("%H:%M:%S")
        msg = str(s)
        msg_lower = msg.lower()
        # Colors tuned for dark #taskLogView background.
        if ("失败" in msg) or ("错误" in msg) or ("failed" in msg_lower) or ("error" in msg_lower):
            color = "#F87171"
        elif ("成功" in msg) or ("完成" in msg) or ("success" in msg_lower) or ("completed" in msg_lower):
            color = "#4ADE80"
        elif ("warning" in msg_lower) or ("中止" in msg) or ("abort" in msg_lower):
            color = "#FBBF24"
        elif ("开始" in msg) or ("执行" in msg) or ("start" in msg_lower) or ("run" in msg_lower):
            color = "#60A5FA"
        else:
            color = "#E5E7EB"
        line = (
            f"<span style='color:#9CA3AF'>[{ts}]</span> "
            f"<span style='color:{color}'>{html.escape(msg)}</span>"
        )
        self.log.append(line)
        cursor = self.log.textCursor()
        cursor.movePosition(QtGui.QTextCursor.MoveOperation.End)
        self.log.setTextCursor(cursor)
        self.log.ensureCursorVisible()
        sb = self.log.verticalScrollBar()
        if sb is not None:
            sb.setValue(sb.maximum())

    def _reset_progress(self):
        self.progress.setRange(0, 100)
        self.progress.setValue(0)
        self.progress_label.setText(self._t("进度: 0%  速度: 0 KB/s  预计剩余: --  阶段: -", "Progress: 0%  Speed: 0 KB/s  ETA: --  Stage: -"))
        self._set_status("running")
        self._progress_total = 0
        self._auto_bench_speeds = {}
        self._smoothed_speed_bps = None
        self._progress_determinate = True
        self._last_task_elapsed_sec = 0.0
        self._task_stage_key = ""

    def _fmt_duration(self, sec: float) -> str:
        try:
            s = int(max(0, round(float(sec))))
        except Exception:
            return "--"
        if s < 60:
            return self._t(f"{s} 秒", f"{s}s")
        m, r = divmod(s, 60)
        if m < 60:
            return self._t(f"{m} 分 {r} 秒", f"{m}m {r}s")
        h, m = divmod(m, 60)
        return self._t(f"{h} 时 {m} 分", f"{h}h {m}m")

    def _set_task_stage(self, zh: str, en: str, *, log: bool = False) -> None:
        """Update footer stage text during prepare / bench (before determinate PROGRESS)."""
        stage = self._t(zh, en)
        self._task_stage_key = stage
        if not getattr(self, "_progress_determinate", True):
            self.progress_label.setText(
                self._t(
                    f"进度: 准备中…  速度: --  预计剩余: --  阶段: {stage}",
                    f"Progress: preparing…  Speed: --  ETA: --  Stage: {stage}",
                )
            )
        else:
            # Keep percent line if already transferring; only refresh stage token when possible
            cur = self.progress_label.text()
            if "阶段:" in cur or "Stage:" in cur:
                cur2 = re.sub(r"(阶段|Stage):\s*.*$", rf"\1: {stage}", cur)
                self.progress_label.setText(cur2)
            else:
                self.progress_label.setText(
                    self._t(f"阶段: {stage}", f"Stage: {stage}")
                )
        if log:
            self.append_log(self._t(f"阶段：{stage}", f"Stage: {stage}"))
        QtWidgets.QApplication.processEvents()

    def _begin_prepare_progress(self) -> None:
        self.progress.setRange(0, 0)  # indeterminate
        self._progress_determinate = False
        self._set_task_stage("准备中：打开设备与校验…", "Preparing: open device & checks…", log=False)

    def _ensure_determinate_progress(self) -> None:
        if getattr(self, "_progress_determinate", True):
            return
        self.progress.setRange(0, 100)
        self._progress_determinate = True

    def _fmt_speed(self, bps: int) -> str:
        if bps >= 1024 * 1024:
            return f"{bps / (1024 * 1024):.2f} MB/s"
        if bps >= 1024:
            return f"{bps / 1024:.2f} KB/s"
        return f"{bps} B/s"

    def _fmt_eta(self, sec: Optional[float]) -> str:
        if sec is None:
            return "--"
        try:
            s = int(max(0, round(sec)))
        except Exception:
            return "--"
        if s < 3:
            return self._t("即将完成", "Almost done")
        if s < 60:
            return self._t(f"{s}秒", f"{s}s")
        m, r = divmod(s, 60)
        if m < 60:
            return self._t(f"{m}分{r}秒", f"{m}m {r}s")
        h, m = divmod(m, 60)
        if h < 24:
            return self._t(f"{h}时{m}分", f"{h}h {m}m")
        d, h = divmod(h, 24)
        return self._t(f"{d}天{h}时", f"{d}d {h}h")

    def _update_stage_from_line(self, line: str) -> bool:
        # STAGE name=prepare|gpt_parse|auto_bench|transfer|verify detail=...
        if not line.startswith("STAGE "):
            return False
        kv: Dict[str, str] = {}
        for part in line.split():
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k] = v
        name = (kv.get("name") or "prepare").strip().lower()
        mapping = {
            "prepare": ("准备中：打开设备与校验…", "Preparing: open device & checks…"),
            "gpt_parse": ("准备中：解析分区表…", "Preparing: parsing GPT…"),
            "auto_bench": ("准备中：自动测速…", "Preparing: auto speed probe…"),
            "transfer": ("传输中", "Transferring"),
            "verify": ("校验中（SHA256）…", "Verifying (SHA256)…"),
        }
        zh, en = mapping.get(name, (f"阶段: {name}", f"Stage: {name}"))
        if name == "transfer":
            self._ensure_determinate_progress()
        self._set_task_stage(zh, en, log=False)
        return True

    def _update_progress_from_line(self, line: str):
        # Expected format from gpt_tool:
        # PROGRESS kind=read done=... total=... percent=... speed_Bps=...
        if not line.startswith("PROGRESS "):
            return
        kv = {}
        for part in line.split():
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k] = v
        try:
            self._ensure_determinate_progress()
            pct = float(kv.get("percent", "0"))
            speed = int(kv.get("speed_Bps", "0"))
            kind = kv.get("kind", "op")
            done = int(kv.get("done", "0"))
            total = int(kv.get("total", "0"))
            eta_sec: Optional[float] = None
            eta_speed = float(speed)
            if self._eta_smooth_enabled and speed > 0:
                alpha = 0.25
                if self._smoothed_speed_bps is None:
                    self._smoothed_speed_bps = float(speed)
                else:
                    self._smoothed_speed_bps = (alpha * float(speed)) + ((1.0 - alpha) * self._smoothed_speed_bps)
                eta_speed = self._smoothed_speed_bps
            elif not self._eta_smooth_enabled:
                self._smoothed_speed_bps = None
            if total > 0 and eta_speed > 0 and done >= 0:
                remaining = max(0, total - done)
                eta_sec = remaining / eta_speed
            kind_map = {
                "read": self._t("读取", "read"),
                "write": self._t("写入", "write"),
                "backup": self._t("备份", "backup"),
                "restore": self._t("恢复", "restore"),
            }
            kind_label = kind_map.get(kind, kind)
            self.progress.setValue(max(0, min(100, int(round(pct)))))
            self.progress_label.setText(
                self._t(
                    f"进度: {pct:.2f}%  速度: {self._fmt_speed(speed)}  预计剩余: {self._fmt_eta(eta_sec)}  阶段: {kind_label}",
                    f"Progress: {pct:.2f}%  Speed: {self._fmt_speed(speed)}  ETA: {self._fmt_eta(eta_sec)}  Stage: {kind_label}",
                )
            )
            QtWidgets.QApplication.processEvents()
        except Exception:
            return

    def _update_auto_bench_from_line(self, line: str):
        # AUTO_BENCH chunk_size=... probe=... read=... elapsed_s=... speed_Bps=...
        # AUTO_BENCH selected_chunk_size=... speed_Bps=...
        if not line.startswith("AUTO_BENCH "):
            return
        self._set_task_stage("准备中：自动测速…", "Preparing: auto speed probe…", log=False)
        kv: Dict[str, str] = {}
        for part in line.split():
            if "=" in part:
                k, v = part.split("=", 1)
                kv[k] = v
        if "chunk_size" in kv and "speed_Bps" in kv:
            try:
                ch = int(kv["chunk_size"])
                sp = int(kv["speed_Bps"])
                self._auto_bench_speeds[ch] = sp
            except Exception:
                return
        if "selected_chunk_size" in kv:
            try:
                selected = int(kv["selected_chunk_size"])
                parts = []
                for ch in sorted(self._auto_bench_speeds.keys()):
                    sp = self._auto_bench_speeds[ch]
                    if sp >= 1024 * 1024:
                        speed_txt = f"{sp / (1024 * 1024):.2f}MB/s"
                    elif sp >= 1024:
                        speed_txt = f"{sp / 1024:.2f}KB/s"
                    else:
                        speed_txt = f"{sp}B/s"
                    if ch % (1024 * 1024) == 0:
                        ch_txt = f"{ch // (1024 * 1024)}MB"
                    else:
                        ch_txt = f"{ch // 1024}KB"
                    parts.append(f"{ch_txt}={speed_txt}")
                if selected % (1024 * 1024) == 0:
                    selected_txt = f"{selected // (1024 * 1024)}MB"
                else:
                    selected_txt = f"{selected // 1024}KB"
                summary = self._t(
                    "自动测速: " + ", ".join(parts) + f" -> 选 {selected_txt}",
                    "Auto benchmark: " + ", ".join(parts) + f" -> choose {selected_txt}",
                )
                self.append_log(summary)
            except Exception:
                return

    def _get_partition_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        if not self._gpt:
            return None
        for p in self._gpt.get("partitions") or []:
            if str(p.get("name", "")).lower() == name.lower():
                return p
        return None

    def _selected_speed_mode(self) -> str:
        data = self.combo_speed_mode.currentData()
        return str(data or "balanced")

    def _ensure_ready_for_disk_write(self, d: PhysicalDriveInfo, *, dry_run: bool = False) -> bool:
        """macOS: confirm + unmount before real writes. Windows: no-op."""
        if dry_run or not platform_paths.is_macos():
            return True
        label = _disk_display_label(d)
        if bool(getattr(d, "internal", False)):
            if (
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("内置磁盘警告", "Internal Disk Warning"),
                    self._t(
                        f"目标似乎是内置磁盘（{label}，{d.size_bytes / (1024**3):.1f} GB）。\n"
                        f"误写可能导致系统损坏。确认继续？",
                        f"Target appears to be an internal disk ({label}, "
                        f"{d.size_bytes / (1024**3):.1f} GB).\n"
                        f"Writing may damage the system. Continue?",
                    ),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No,
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return False
        ok, msg = _prepare_disk_for_write(d)
        if not ok:
            QtWidgets.QMessageBox.critical(
                self,
                self._t("无法准备磁盘", "Cannot Prepare Disk"),
                self._t(
                    f"写入前卸载失败（{label}）：\n{msg}\n\n"
                    f"请输入系统管理员密码以授权本应用访问存储设备；也可先在「访达」推出该卷。",
                    f"Unmount before write failed ({label}):\n{msg}\n\n"
                    f"Enter the macOS administrator password when prompted, or eject the volume in Finder.",
                ),
            )
            return False
        self.append_log(self._t(f"已卸载磁盘以写入：{label} ({msg})", f"Unmounted for write: {label} ({msg})"))
        return True

    def current_disk(self) -> Optional[PhysicalDriveInfo]:
        idx = self.combo_disk.currentIndex()
        if idx < 0 or idx >= len(self._disks):
            return None
        return self._disks[idx]

    def _disk_picker_button_text(self, d: Optional[PhysicalDriveInfo]) -> str:
        """Top-bar selection: name + capacity only; channel type is shown via icon."""
        if not d:
            return self._t("未选择设备", "No device")
        return d.short_title

    def _set_device_reader_badge(self, d: Optional[PhysicalDriveInfo]) -> None:
        if not hasattr(self, "device_u3_badge_host"):
            return
        lay = self.device_u3_badge_host.layout()
        if self._device_u3_badge_widget is not None:
            if lay is not None:
                lay.removeWidget(self._device_u3_badge_widget)
            self._device_u3_badge_widget.deleteLater()
            self._device_u3_badge_widget = None
        if not d or not d.is_branded_reader():
            self.device_u3_badge_host.setVisible(False)
            return
        kind = _reader_badge_kind(d)
        if d.is_emmc_isp_plus():
            text = EMMC_ISP_PLUS_NAME
        else:
            zh, en = _u3_channel_labels(d.u3_channel)
            text = self._t(f"{EMMC_U3_PLUS_NAME} · {zh}", f"{EMMC_U3_PLUS_NAME} · {en}")
        badge = _make_reader_badge(
            kind,
            text,
            object_name="deviceU3Badge",
            text_object_name="deviceU3BadgeText",
            icon_size=20,
        )
        if lay is not None:
            lay.addWidget(badge, 0, QtCore.Qt.AlignLeft)
        self._device_u3_badge_widget = badge
        self.device_u3_badge_host.setVisible(True)

    def _set_device_u3_badge(self, channel: Optional[str]) -> None:
        """Backward-compatible helper; prefer `_set_device_reader_badge`."""
        if not channel:
            self._set_device_reader_badge(None)
            return
        fake = PhysicalDriveInfo(
            number=-1,
            friendly_name="",
            size_bytes=0,
            bus_type="",
            model="",
            reader_family="emmc_u3_plus",
            u3_channel=channel,
        )
        self._set_device_reader_badge(fake)

    def _on_disk_picker_press(self, event) -> None:
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            self.btn_disk_picker.setProperty("pressed", True)
            _polish_dynamic_props(self.btn_disk_picker)
        event.accept()

    def _on_disk_picker_release(self, event) -> None:
        self.btn_disk_picker.setProperty("pressed", False)
        _polish_dynamic_props(self.btn_disk_picker)
        pos = event.position().toPoint() if hasattr(event, "position") else event.pos()
        if event.button() == QtCore.Qt.MouseButton.LeftButton and self.btn_disk_picker.rect().contains(pos):
            self._toggle_disk_picker_popup()
        event.accept()

    def _sync_disk_picker_button(self) -> None:
        if not hasattr(self, "btn_disk_picker"):
            return
        d = self.current_disk()
        self.lb_disk_picker_text.setText(self._disk_picker_button_text(d))
        if d and d.is_branded_reader():
            ico = _reader_icon_for_disk(d, size=22)
            if not ico.isNull():
                self.lb_disk_picker_icon.setPixmap(ico.pixmap(22, 22))
                self.lb_disk_picker_icon.show()
            else:
                self.lb_disk_picker_icon.hide()
            if d.is_emmc_isp_plus():
                tip = self._t(
                    f"{EMMC_ISP_PLUS_NAME}\n{d.display}",
                    f"{EMMC_ISP_PLUS_NAME}\n{d.display}",
                )
            else:
                zh, en = _u3_channel_labels(d.u3_channel)
                tip = self._t(
                    f"{EMMC_U3_PLUS_NAME} · {zh}\n{d.display}",
                    f"{EMMC_U3_PLUS_NAME} · {en}\n{d.display}",
                )
        else:
            self.lb_disk_picker_icon.clear()
            self.lb_disk_picker_icon.hide()
            tip = d.display if d else self._t("点击选择物理磁盘（卡片列表）", "Click to pick a physical disk (card list)")
        chev = disk_picker_chevron_icon(20)
        if not chev.isNull():
            self.lb_disk_picker_chevron.setPixmap(chev.pixmap(20, 20))
        self.btn_disk_picker.setToolTip(tip)

    def _close_disk_picker_popup(self) -> None:
        pop = getattr(self, "_disk_picker_popup", None)
        if pop is not None:
            try:
                pop.close()
            except Exception:
                pass
            self._disk_picker_popup = None

    @QtCore.Slot()
    def _toggle_disk_picker_popup(self) -> None:
        if self._disk_picker_popup is not None and self._disk_picker_popup.isVisible():
            self._close_disk_picker_popup()
            return
        self._open_disk_picker_popup()

    def _open_disk_picker_popup(self) -> None:
        self._close_disk_picker_popup()
        pop = QtWidgets.QFrame(None, QtCore.Qt.WindowType.Popup)
        pop.setObjectName("diskPickerPopup")
        # Match menu polish: no system drop-shadow plate / hard outer frame.
        flags = pop.windowFlags()
        pop.setWindowFlags(
            flags
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.NoDropShadowWindowHint
        )
        pop.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        pop.setMinimumWidth(max(320, self.btn_disk_picker.width() + 80))
        pop.setMaximumWidth(520)
        outer = QtWidgets.QVBoxLayout(pop)
        outer.setContentsMargins(0, 0, 0, 0)
        outer.setSpacing(0)
        panel = QtWidgets.QFrame(pop)
        panel.setObjectName("diskPickerPanel")
        lay = QtWidgets.QVBoxLayout(panel)
        lay.setContentsMargins(10, 10, 10, 10)
        lay.setSpacing(8)
        hdr = QtWidgets.QLabel(self._t("选择物理磁盘", "Select physical disk"))
        hdr.setObjectName("diskPickerHeader")
        lay.addWidget(hdr)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        scroll.setMaximumHeight(360)
        host = QtWidgets.QWidget()
        host_lay = QtWidgets.QVBoxLayout(host)
        host_lay.setContentsMargins(0, 0, 0, 0)
        host_lay.setSpacing(8)

        if not self._disks:
            empty = QtWidgets.QLabel(self._t("暂无磁盘，请先点击「扫描」。", "No disks yet. Click Scan first."))
            empty.setObjectName("diskPickerEmpty")
            empty.setWordWrap(True)
            host_lay.addWidget(empty)
        else:
            cur = self.combo_disk.currentIndex()
            for i, d in enumerate(self._disks):
                card = QtWidgets.QFrame()
                card.setObjectName("diskCard")
                card.setProperty("selected", i == cur)
                card.setProperty("u3", d.is_emmc_u3_plus())
                card.setProperty("isp", d.is_emmc_isp_plus())
                card.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                card_lay = QtWidgets.QVBoxLayout(card)
                card_lay.setContentsMargins(12, 10, 12, 10)
                card_lay.setSpacing(4)
                title_row = QtWidgets.QHBoxLayout()
                title_row.setContentsMargins(0, 0, 0, 0)
                title_row.setSpacing(8)
                if d.is_branded_reader():
                    ic_lbl = QtWidgets.QLabel()
                    ic_lbl.setObjectName("diskCardChannelIcon")
                    ic_lbl.setFixedSize(24, 24)
                    ico = _reader_icon_for_disk(d, size=24)
                    if not ico.isNull():
                        ic_lbl.setPixmap(ico.pixmap(24, 24))
                    title_row.addWidget(ic_lbl, 0, QtCore.Qt.AlignTop)
                title = QtWidgets.QLabel(d.short_title)
                title.setObjectName("diskCardTitle")
                title.setWordWrap(True)
                title_row.addWidget(title, 1)
                sub_bits = [
                    f"PhysicalDrive {d.number}",
                    f"{d.size_bytes / (1024**3):.1f} GB",
                ]
                if d.bus_type:
                    sub_bits.append(d.bus_type)
                if d.model and d.model != d.friendly_name:
                    sub_bits.append(d.model)
                sub = QtWidgets.QLabel(" · ".join(sub_bits))
                sub.setObjectName("diskCardSub")
                sub.setWordWrap(True)
                card_lay.addLayout(title_row)
                card_lay.addWidget(sub)
                if d.is_branded_reader():
                    kind = _reader_badge_kind(d)
                    if d.is_emmc_isp_plus():
                        badge_text = EMMC_ISP_PLUS_NAME
                        hint_zh = "EMMC ISP PLUS：读卡器类设备，不区分测试座/飞线座。"
                        hint_en = "EMMC ISP PLUS: card-reader class device; no test/flying-wire split."
                    else:
                        zh, en = _u3_channel_labels(d.u3_channel)
                        badge_text = self._t(f"{EMMC_U3_PLUS_NAME} · {zh}", f"{EMMC_U3_PLUS_NAME} · {en}")
                        hint_zh, hint_en = _u3_channel_hint(d.u3_channel)
                    badge = _make_reader_badge(kind, badge_text, icon_size=18)
                    card_lay.addWidget(badge)
                    if hint_zh:
                        hint = QtWidgets.QLabel(self._t(hint_zh, hint_en))
                        hint.setObjectName("diskCardHint")
                        hint.setWordWrap(True)
                        card_lay.addWidget(hint)

                def _make_pick(idx: int):
                    def _pick(_ev=None, _i=idx):
                        self._suppress_disk_changed = True
                        try:
                            self.combo_disk.setCurrentIndex(_i)
                        finally:
                            self._suppress_disk_changed = False
                        self._close_disk_picker_popup()
                        self.on_disk_changed()
                        self._sync_disk_picker_button()

                    return _pick

                card.mousePressEvent = _make_pick(i)  # type: ignore[method-assign]
                host_lay.addWidget(card)
                # re-polish for dynamic properties
                card.style().unpolish(card)
                card.style().polish(card)

        host_lay.addStretch(1)
        scroll.setWidget(host)
        lay.addWidget(scroll)
        outer.addWidget(panel)
        self._disk_picker_popup = pop
        pt = self.btn_disk_picker.mapToGlobal(QtCore.QPoint(0, self.btn_disk_picker.height() + 4))
        pop.move(pt)
        pop.adjustSize()
        pop.show()

    def _refresh_mem_defaults(self):
        d = self.current_disk()
        if not d:
            self.le_mem_offset.setText("0x0")
            self.le_mem_length.setText("0x0")
            self._set_enabled_by_license(self.btn_mem_read, False, "full_disk_read")
            self._set_enabled_by_license(self.btn_mem_write, False, "full_disk_write")
            return
        self.le_mem_offset.setText("0x0")
        self.le_mem_length.setText(hex(int(d.size_bytes)))
        self._set_enabled_by_license(self.btn_mem_read, True, "full_disk_read")
        self._set_enabled_by_license(self.btn_mem_write, True, "full_disk_write")

    def _gpt_disk_number_from_json(self, gpt: Optional[Dict[str, Any]]) -> Optional[int]:
        if not gpt:
            return None
        s = str(gpt.get("disk") or "")
        m = re.search(r"PhysicalDrive(\d+)", s, re.I)
        return int(m.group(1)) if m else None

    def _ensure_gpt_for_full_disk_io(self, d: PhysicalDriveInfo) -> Tuple[Optional[Dict[str, Any]], str]:
        """保证 self._gpt 对应当前磁盘；返回 (gpt 或 None, 不可读时的说明)。"""

        n = self._gpt_disk_number_from_json(self._gpt)
        if self._gpt is not None and n == d.number:
            return self._gpt, ""
        try:
            if self.cb_mock.isChecked():
                res = load_mock_gpt()
            else:
                res = run_gpt_list(d.number)
            self._gpt = res
            return res, ""
        except Exception as e:
            return None, self._t(
                "无法自动读取当前磁盘 GPT，分区/GPT 风险提示不可用：{err}",
                "Could not load GPT for this disk; partition/GPT risk notes unavailable: {err}",
            ).replace("{err}", str(e))

    def _validation_report_html(self, info_lines: Tuple[str, ...], compare_block: str) -> str:
        parts = [
            '<html><head><meta charset="utf-8"/></head><body style="font-size:13px;font-family:Segoe UI,Microsoft YaHei,sans-serif">',
            f"<p><b>{html.escape(self._t('提示与对比', 'Notes and comparison'))}</b></p>",
        ]
        for ln in info_lines:
            parts.append(f"<p style='margin:3px 0'>{html.escape(str(ln))}</p>")
        if compare_block:
            parts.append(compare_block)
        parts.append("</body></html>")
        return "".join(parts)

    def _html_disk_vs_image_partition_compare(
        self, disk_gpt: Dict[str, Any], image_path: str
    ) -> Tuple[str, List[str]]:
        """生成「当前磁盘 GPT vs 镜像文件开头 GPT」的 HTML 片段与纯文本日志行。"""
        green = "#1B5E20"
        red = "#B71C1C"
        plain: List[str] = []
        mod = _load_gpt_tool_module()
        try:
            im_hdr, im_parts = mod.parse_gpt_from_file(image_path, 0)
        except Exception as e:
            msg = self._t(
                f"镜像文件开头无法解析为 GPT，已跳过与磁盘逐项对比：{e}",
                f"Could not parse GPT from image; skipped per-partition compare: {e}",
            )
            plain.append(msg)
            return f"<p style='color:{red}'>{html.escape(msg)}</p>", plain

        disk_hdr = disk_gpt.get("gpt_header") or {}
        dg_disk = str(disk_hdr.get("disk_guid") or "")
        dg_image = str(im_hdr.disk_guid)
        guid_ok = dg_disk.lower() == dg_image.lower()
        plain.append(
            self._t(
                f"Disk GUID：{'一致' if guid_ok else '不一致'}（磁盘 {dg_disk} vs 镜像 {dg_image}）",
                f"Disk GUID: {'match' if guid_ok else 'differ'} (disk {dg_disk} vs image {dg_image})",
            )
        )

        def _sdp(p: Dict[str, Any]) -> Tuple[int, str]:
            return (int(p.get("start_offset_bytes", 0)), str(p.get("name", "")).lower())

        dp = sorted(
            [x for x in (disk_gpt.get("partitions") or []) if int(x.get("size_bytes", 0) or 0) > 0],
            key=_sdp,
        )
        ip_rows = [
            {
                "name": p.name,
                "start_offset_bytes": p.start_offset_bytes,
                "size_bytes": p.size_bytes,
                "type_guid": p.type_guid,
            }
            for p in im_parts
        ]
        ip_rows.sort(key=lambda x: (x["start_offset_bytes"], x["name"].lower()))

        nd, ni = len(dp), len(ip_rows)
        cnt_ok = nd == ni
        c_cnt = green if cnt_ok else red
        plain.append(
            self._t(
                f"非空分区数量：磁盘 {nd}，镜像 {ni}（{'一致' if cnt_ok else '不一致'}）",
                f"Non-empty partitions: disk {nd}, image {ni} ({'match' if cnt_ok else 'differ'})",
            )
        )

        html_parts: List[str] = []
        html_parts.append(
            f"<h4 style='margin:12px 0 6px 0'>{html.escape(self._t('磁盘 vs 镜像（文件偏移 0 处 GPT）', 'Disk vs image (GPT at file offset 0)'))}</h4>"
        )
        html_parts.append(
            "<p>"
            + html.escape(self._t("Disk GUID（磁盘）", "Disk GUID (disk)"))
            + f": <span style='color:{green if guid_ok else red}'>{html.escape(dg_disk or '(?)')}</span> &nbsp;|&nbsp; "
            + html.escape(self._t("镜像", "Image"))
            + f": <span style='color:{green if guid_ok else red}'>{html.escape(dg_image)}</span></p>"
        )
        html_parts.append(
            f"<p><b>{html.escape(self._t('非空分区数量', 'Non-empty partition count'))}</b>: "
            f"{html.escape(self._t('磁盘', 'Disk'))} <span style='color:{c_cnt}'><b>{nd}</b></span> "
            f"{html.escape(self._t('对照', 'vs'))} "
            f"{html.escape(self._t('镜像', 'Image'))} <span style='color:{c_cnt}'><b>{ni}</b></span></p>"
        )
        html_parts.append(
            "<table border='1' cellspacing='0' cellpadding='5' style='border-collapse:collapse;min-width:620px'>"
            "<tr style='background:#EEEEEE'>"
            f"<th>{html.escape(self._t('行', 'Row'))}</th>"
            f"<th>{html.escape(self._t('磁盘分区名', 'Disk name'))}</th>"
            f"<th>{html.escape(self._t('镜像分区名', 'Image name'))}</th>"
            f"<th>{html.escape(self._t('磁盘起始', 'Disk start'))}</th>"
            f"<th>{html.escape(self._t('镜像起始', 'Image start'))}</th>"
            f"<th>{html.escape(self._t('磁盘长度', 'Disk size'))}</th>"
            f"<th>{html.escape(self._t('镜像长度', 'Image size'))}</th>"
            f"<th>{html.escape(self._t('比对', 'Match'))}</th>"
            "</tr>"
        )

        for idx, (drow, irow) in enumerate(zip_longest(dp, ip_rows, fillvalue=None), start=1):
            if drow is None and irow is None:
                continue
            if drow is None:
                row_ok = False
                dn, inm = "—", str(irow["name"])
                d_st_s, i_st_s = "—", fmt_hex(int(irow["start_offset_bytes"]))
                d_sz_s, i_sz_s = "—", fmt_size(int(irow["size_bytes"]))
                plain.append(self._t(f"[不一致] 行{idx}: 磁盘无此项，镜像有 {inm}", f"[DIFF] row{idx}: absent on disk, image has {inm}"))
            elif irow is None:
                row_ok = False
                dn, inm = str(drow.get("name")), "—"
                d_st_s, i_st_s = fmt_hex(int(drow.get("start_offset_bytes", 0))), "—"
                d_sz_s, i_sz_s = fmt_size(int(drow.get("size_bytes", 0))), "—"
                plain.append(self._t(f"[不一致] 行{idx}: 镜像无此项，磁盘有 {dn}", f"[DIFF] row{idx}: absent on image, disk has {dn}"))
            else:
                dn = str(drow.get("name"))
                inm = str(irow["name"])
                d_st = int(drow.get("start_offset_bytes", 0))
                i_st = int(irow["start_offset_bytes"])
                d_sz = int(drow.get("size_bytes", 0))
                i_sz = int(irow["size_bytes"])
                nm_ok = dn.strip() == inm.strip()
                st_ok = d_st == i_st
                sz_ok = d_sz == i_sz
                row_ok = nm_ok and st_ok and sz_ok
                d_st_s, i_st_s = fmt_hex(d_st), fmt_hex(i_st)
                d_sz_s, i_sz_s = fmt_size(d_sz), fmt_size(i_sz)
                plain.append(
                    self._t(
                        f"[{'一致' if row_ok else '不一致'}] 行{idx}: 磁盘 {dn} / 镜像 {inm}；起始 {d_st_s} vs {i_st_s}；长度 {d_sz_s} vs {i_sz_s}",
                        f"[{'OK' if row_ok else 'DIFF'}] row{idx}: disk {dn} / image {inm}; start {d_st_s} vs {i_st_s}; size {d_sz_s} vs {i_sz_s}",
                    )
                )

            if drow and irow:
                nm_same = str(drow.get("name", "")).strip() == str(irow["name"]).strip()
                c_dn = green if nm_same else red
                c_in = c_dn
            else:
                c_dn = c_in = red
            c_st = green
            c_sz = green
            if drow and irow:
                if int(drow.get("start_offset_bytes", 0)) != int(irow["start_offset_bytes"]):
                    c_st = red
                if int(drow.get("size_bytes", 0)) != int(irow["size_bytes"]):
                    c_sz = red
            else:
                c_st = c_sz = red
            row_ok_cell = (drow and irow and str(drow.get("name", "")).strip() == str(irow["name"]).strip() and int(drow.get("start_offset_bytes", 0)) == int(irow["start_offset_bytes"]) and int(drow.get("size_bytes", 0)) == int(irow["size_bytes"]))
            c_row = green if row_ok_cell else red
            match_txt = html.escape(self._t("一致", "Match")) if row_ok_cell else html.escape(self._t("不一致", "Differ"))

            if drow is None:
                dn_esc, inm_esc = "—", html.escape(str(irow["name"]))
            elif irow is None:
                dn_esc, inm_esc = html.escape(str(drow.get("name"))), "—"
            else:
                dn_esc = html.escape(str(drow.get("name")))
                inm_esc = html.escape(str(irow["name"]))

            html_parts.append(
                "<tr>"
                f"<td>{idx}</td>"
                f"<td><span style='color:{c_dn}'>{dn_esc}</span></td>"
                f"<td><span style='color:{c_in}'>{inm_esc}</span></td>"
                f"<td><span style='color:{c_st}'>{html.escape(d_st_s)}</span></td>"
                f"<td><span style='color:{c_st}'>{html.escape(i_st_s)}</span></td>"
                f"<td><span style='color:{c_sz}'>{html.escape(d_sz_s)}</span></td>"
                f"<td><span style='color:{c_sz}'>{html.escape(i_sz_s)}</span></td>"
                f"<td><span style='color:{c_row};font-weight:bold'>{match_txt}</span></td>"
                "</tr>"
            )

        html_parts.append("</table>")
        return "".join(html_parts), plain

    def _validate_full_disk_io(
        self,
        d: PhysicalDriveInfo,
        offset: int,
        length: int,
        *,
        mode: str,
        in_path: Optional[str] = None,
        align_sector_for_write: bool = True,
    ) -> FullDiskIoValidationResult:
        hard: List[str] = []
        info: List[str] = []
        crosses_meta = False
        disk_cap = int(d.size_bytes)
        op0, op1 = offset, offset + length

        if offset < 0 or length <= 0:
            hard.append(self._t("起始地址或长度无效。", "Invalid offset or length."))
        if op0 > disk_cap:
            hard.append(
                self._t(
                    f"起始偏移超过磁盘容量：offset={fmt_hex(op0)}，磁盘={fmt_hex(disk_cap)}（{fmt_size(disk_cap)}）。",
                    f"Offset beyond disk: offset={fmt_hex(op0)}, disk={fmt_hex(disk_cap)} ({fmt_size(disk_cap)}).",
                )
            )
        if op1 > disk_cap:
            hard.append(
                self._t(
                    f"读写区间超出磁盘容量：offset+length={fmt_hex(op1)}，磁盘容量={fmt_hex(disk_cap)}（{fmt_size(disk_cap)}）。",
                    f"Range exceeds disk: end={fmt_hex(op1)}, disk_bytes={fmt_hex(disk_cap)} ({fmt_size(disk_cap)}).",
                )
            )

        if mode == "write" and in_path:
            try:
                fz = os.path.getsize(in_path)
            except OSError as e:
                hard.append(self._t(f"无法读取写入文件大小：{e}", f"Cannot stat input file: {e}"))
                fz = -1
            else:
                if fz != length:
                    hard.append(
                        self._t(
                            f"长度与镜像文件不一致：界面 length={fmt_hex(length)}（{fmt_size(length)}），文件大小={fmt_hex(fz)}（{fmt_size(fz)}）。请保持一致，否则只会写入文件前缀。",
                            f"Length does not match file: UI length={fmt_hex(length)} ({fmt_size(length)}), file={fmt_hex(fz)} ({fmt_size(fz)}). They must match.",
                        )
                    )
                if fz == length:
                    padded = _padded_write_length(length, align_sector_for_write)
                    if op0 + padded > disk_cap:
                        hard.append(
                            self._t(
                                f"写入经扇区对齐补齐后将越界：offset={fmt_hex(op0)}，数据={fmt_hex(length)}，补齐后={fmt_hex(padded)}，末端={fmt_hex(op0 + padded)} > 磁盘{fmt_hex(disk_cap)}。",
                                f"Sector-padded write exceeds disk: padded_end={fmt_hex(op0 + padded)} > disk_end={fmt_hex(disk_cap)}.",
                            )
                        )

        if mode == "write" and in_path and (offset % DISK_SECTOR_SIZE != 0):
            info.append(
                self._t(
                    f"起始偏移未按 {DISK_SECTOR_SIZE} 字节对齐（余数={offset % DISK_SECTOR_SIZE}），可能影响部分环境兼容性。",
                    f"Offset is not {DISK_SECTOR_SIZE}-byte aligned (mod={offset % DISK_SECTOR_SIZE}); may affect compatibility.",
                )
            )
        if mode == "write" and in_path and (length % DISK_SECTOR_SIZE != 0) and align_sector_for_write:
            pad = _padded_write_length(length, True) - length
            if pad > 0:
                info.append(
                    self._t(
                        f"写入长度非 {DISK_SECTOR_SIZE} 整数倍，gpt_tool 默认会补齐 {pad} 字节（0x00）到扇区边界。",
                        f"Write length is not a multiple of {DISK_SECTOR_SIZE}; gpt_tool will pad {pad} byte(s) (0x00) by default.",
                    )
                )

        if hard:
            return FullDiskIoValidationResult(
                hard_errors=tuple(hard),
                info_lines=tuple(info),
                info_html="",
                crosses_gpt_metadata=False,
            )

        gpt, gpt_warn = self._ensure_gpt_for_full_disk_io(d)
        if gpt_warn:
            info.append(gpt_warn)

        if gpt:
            sector = int(gpt.get("sector_size") or DISK_SECTOR_SIZE)
            if sector <= 0:
                sector = DISK_SECTOR_SIZE

            hdr = gpt.get("gpt_header") or {}
            try:
                last_usable = int(hdr.get("last_usable_lba", 0))
            except (TypeError, ValueError):
                last_usable = 0

            if disk_cap > 0:
                win_last_lba = (disk_cap + sector - 1) // sector - 1
                if last_usable > win_last_lba:
                    info.append(
                        self._t(
                            f"GPT last_usable_lba（{last_usable}）大于按 Windows 容量推算的最后 LBA（{win_last_lba}），分区表与报告容量可能不一致。",
                            f"GPT last_usable_lba ({last_usable}) exceeds disk-implied last LBA ({win_last_lba}); GPT vs reported capacity may disagree.",
                        )
                    )
                gpt_implied_end = (last_usable + 1) * sector
                if gpt_implied_end > disk_cap:
                    info.append(
                        self._t(
                            f"按 GPT last_usable 推算的可寻址范围（≈{fmt_size(gpt_implied_end)}）大于 Windows 报告磁盘容量（{fmt_size(disk_cap)}）。",
                            f"GPT implied span (~{fmt_size(gpt_implied_end)}) is larger than Windows-reported disk size ({fmt_size(disk_cap)}).",
                        )
                    )

            def _note_overlap(
                desc_zh: str, desc_en: str, r0: int, r1: int, *, is_gpt_metadata: bool = False
            ) -> None:
                nonlocal crosses_meta
                if _ranges_overlap_half_open(op0, op1, r0, r1):
                    if is_gpt_metadata:
                        crosses_meta = True
                    info.append(
                        self._t(
                            f"触及 {desc_zh}：{fmt_hex(r0)}..{fmt_hex(r1)}",
                            f"Touches {desc_en}: {fmt_hex(r0)}..{fmt_hex(r1)}",
                        )
                    )

            _note_overlap("MBR（LBA0）", "MBR (LBA0)", 0, DISK_SECTOR_SIZE, is_gpt_metadata=True)
            _note_overlap(
                "主 GPT Header（LBA1）",
                "Primary GPT header (LBA1)",
                DISK_SECTOR_SIZE,
                2 * DISK_SECTOR_SIZE,
                is_gpt_metadata=True,
            )

            try:
                part_lba = int(hdr.get("partition_entry_lba", 0))
                num_ent = int(hdr.get("num_partition_entries", 0))
                ent_sz = int(hdr.get("partition_entry_size", 0))
            except (TypeError, ValueError):
                part_lba, num_ent, ent_sz = 0, 0, 0
            arr_bytes = num_ent * ent_sz
            if arr_bytes > GPT_PARTITION_ENTRY_ARRAY_CAP_BYTES:
                arr_bytes = GPT_PARTITION_ENTRY_ARRAY_CAP_BYTES
            if num_ent > 0 and ent_sz > 0 and part_lba >= 0:
                r0 = part_lba * sector
                r1 = r0 + arr_bytes
                _note_overlap("GPT 分区项数组", "GPT partition entry array", r0, r1, is_gpt_metadata=True)

            try:
                backup_lba = int(hdr.get("backup_lba", 0))
                header_size = int(hdr.get("header_size", 0))
            except (TypeError, ValueError):
                backup_lba, header_size = 0, 0
            if backup_lba > 0:
                hs = header_size if header_size >= DISK_SECTOR_SIZE else DISK_SECTOR_SIZE
                r0 = backup_lba * sector
                r1 = r0 + hs
                _note_overlap("备份 GPT Header 区域", "Backup GPT header region", r0, r1, is_gpt_metadata=True)

            touched_lines: List[str] = []
            for p in gpt.get("partitions") or []:
                try:
                    ps = int(p.get("start_offset_bytes", 0))
                    psz = int(p.get("size_bytes", 0))
                except (TypeError, ValueError):
                    continue
                if psz <= 0:
                    continue
                pe = ps + psz
                if _ranges_overlap_half_open(op0, op1, ps, pe):
                    touched_lines.append(
                        self._t(
                            f"  - #{p.get('index')} {p.get('name')}: {fmt_hex(ps)}..{fmt_hex(pe)}",
                            f"  - #{p.get('index')} {p.get('name')}: {fmt_hex(ps)}..{fmt_hex(pe)}",
                        )
                    )
            if touched_lines:
                info.append(
                    self._t(
                        "下列 GPT 分区与本次区间相交（全盘镜像覆盖多个分区属常见情况）：",
                        "GPT partitions overlapping this range (normal for full-disk images):",
                    )
                )
                info.extend(touched_lines)
            else:
                info.append(
                    self._t(
                        "本次区间未与任何已解析 GPT 分区条目相交（可能落在保留区或未使用空间）。",
                        "Range does not intersect any parsed GPT partition entry.",
                    )
                )

        compare_block = ""
        extra_plain: List[str] = []
        if mode == "write" and in_path:
            if gpt and offset == 0:
                compare_block, extra_plain = self._html_disk_vs_image_partition_compare(gpt, in_path)
            elif gpt and offset != 0:
                extra_plain.append(
                    self._t(
                        "起始偏移非 0：已跳过「磁盘 vs 镜像」GPT 分区逐项对比（镜像内 GPT 仅在文件开头与物理 LBA0 对位可比）。",
                        "Offset != 0: skipped disk-vs-image GPT row compare (image GPT at file start only aligns with disk LBA0).",
                    )
                )
            else:
                extra_plain.append(
                    self._t(
                        "无法取得当前磁盘 GPT：已跳过「磁盘 vs 镜像」分区逐项对比。",
                        "No disk GPT loaded: skipped disk-vs-image partition compare.",
                    )
                )

        info_merged = list(info) + extra_plain
        info_html = ""
        if info_merged or (compare_block and compare_block.strip()):
            info_html = self._validation_report_html(tuple(info_merged), compare_block)

        return FullDiskIoValidationResult(
            hard_errors=tuple(hard),
            info_lines=tuple(info_merged),
            info_html=info_html,
            crosses_gpt_metadata=crosses_meta,
        )

    def _present_full_disk_io_validation(
        self, vr: FullDiskIoValidationResult, *, title: str, for_write: bool = False
    ) -> bool:
        """若有硬错误返回 False；若有提示则展示后继续返回 True。写入且触及 GPT 元数据时需二次确认。"""
        if vr.hard_errors:
            msg = "\n".join(vr.hard_errors)
            for ln in vr.hard_errors:
                self.append_log(ln)
            QtWidgets.QMessageBox.critical(self, title, msg)
            return False
        if vr.info_html.strip():
            dlg = QtWidgets.QDialog(self)
            dlg.setWindowTitle(title)
            dlg.resize(720, 520)
            v = QtWidgets.QVBoxLayout(dlg)
            br = QtWidgets.QTextBrowser()
            br.setReadOnly(True)
            br.setHtml(vr.info_html)
            v.addWidget(br, 1)
            btn = QtWidgets.QPushButton(self._t("确定", "OK"))
            btn.clicked.connect(dlg.accept)
            v.addWidget(btn)
            dlg.exec()
            for ln in vr.info_lines:
                self.append_log(ln)
        elif vr.info_lines:
            detail = "\n".join(vr.info_lines)
            for ln in vr.info_lines:
                self.append_log(ln)
            box = QtWidgets.QMessageBox(self)
            box.setIcon(QtWidgets.QMessageBox.Information)
            box.setWindowTitle(title)
            box.setText(
                self._t(
                    "已生成分区/GPT 风险提示（详见“详细信息”）。确认已知悉后可继续。",
                    "Partition/GPT risk notes were generated (see Details). Continue after you understand the risks.",
                )
            )
            box.setDetailedText(detail)
            box.setStandardButtons(QtWidgets.QMessageBox.Ok)
            box.exec()
        if for_write and vr.crosses_gpt_metadata:
            dlg2 = QtWidgets.QDialog(self)
            dlg2.setWindowTitle(self._t("二次确认：GPT 元数据区", "Second confirm: GPT metadata"))
            dlg2.setModal(True)
            lay2 = QtWidgets.QVBoxLayout(dlg2)
            lay2.setSpacing(10)
            body = QtWidgets.QLabel(
                self._t(
                    "本次写入区间与 MBR、主 GPT Header、分区项数组或备份 GPT 等区域重叠。\n"
                    "误写可能导致磁盘无法识别或分区丢失。\n\n"
                    "若继续，将按当前参数执行全盘写入流程（含 dry-run）。",
                    "The write range overlaps MBR, primary GPT header, partition entry array, or backup GPT.\n"
                    "Incorrect writes may make the disk unrecognizable or destroy partitions.\n\n"
                    "If you continue, the full-disk write flow (including dry-run) will run with current parameters.",
                )
            )
            body.setWordWrap(True)
            lay2.addWidget(body)
            warn_lbl = QtWidgets.QLabel(
                self._t(
                    "「强制写入」将无视上述风险提示直接继续，等同于确认自行承担全部后果。",
                    "\"Force write\" continues despite the risks above; you accept full responsibility.",
                )
            )
            warn_lbl.setWordWrap(True)
            warn_lbl.setStyleSheet("color:#B71C1C;font-weight:bold;")
            lay2.addWidget(warn_lbl)
            cb_risk = QtWidgets.QCheckBox(
                self._t("我已知全盘数据写入风险。", "I understand the risks of full-disk writing.")
            )
            lay2.addWidget(cb_risk)
            hint = QtWidgets.QLabel(
                self._t("请先勾选上述确认，方可点击「强制写入」。", "Check the box above to enable \"Force write\".")
            )
            hint.setStyleSheet("color:#555555;font-size:12px;")
            hint.setWordWrap(True)
            lay2.addWidget(hint)
            btn_row = QtWidgets.QHBoxLayout()
            btn_row.addStretch(1)
            btn_cancel = QtWidgets.QPushButton(self._t("取消写入", "Cancel write"))
            btn_force = QtWidgets.QPushButton(self._t("强制写入（继续）", "Force write (continue)"))
            btn_force.setEnabled(False)
            btn_force.setStyleSheet(
                "QPushButton:enabled { color:#B71C1C; font-weight:bold; border:2px solid #C62828; padding:8px 14px; border-radius:4px; background:#FFEBEE; }"
                "QPushButton:disabled { color:#9E9E9E; border:1px solid #CCCCCC; padding:8px 14px; border-radius:4px; }"
            )
            btn_cancel.setStyleSheet("padding:8px 14px;")
            btn_cancel.setDefault(True)
            btn_cancel.setAutoDefault(True)
            cb_risk.toggled.connect(btn_force.setEnabled)
            btn_cancel.clicked.connect(dlg2.reject)

            def _on_force_write():
                if not cb_risk.isChecked():
                    return
                dlg2.accept()

            btn_force.clicked.connect(_on_force_write)
            btn_row.addWidget(btn_cancel)
            btn_row.addWidget(btn_force)
            lay2.addLayout(btn_row)
            dlg2.resize(520, min(420, dlg2.sizeHint().height() + 40))
            if dlg2.exec() != QtWidgets.QDialog.Accepted:
                self.append_log(self._t("已取消写入（未勾选风险确认或点击取消写入）。", "Write cancelled (risk box not checked or Cancel write)."))
                return False
        return True

    def selected_partition_name(self) -> Optional[str]:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return None
        r = rows[0].row()
        name_item = self.table.item(r, self.COL_NAME)
        return name_item.text() if name_item else None

    def selected_partition_names(self) -> List[str]:
        rows = self.table.selectionModel().selectedRows()
        if not rows:
            return []
        names: List[str] = []
        for row_idx in sorted({r.row() for r in rows}):
            item = self.table.item(row_idx, self.COL_NAME)
            if item and item.text():
                names.append(item.text())
        return names

    def checked_partition_names(self) -> List[str]:
        out: List[str] = []
        for r in range(self.table.rowCount()):
            ck = self.table.item(r, self.COL_CHECK)
            if ck and ck.checkState() == QtCore.Qt.Checked:
                name_item = self.table.item(r, self.COL_NAME)
                if name_item and name_item.text():
                    out.append(name_item.text())
        return out

    def _row_by_partition_name(self, name: str) -> int:
        for r in range(self.table.rowCount()):
            it = self.table.item(r, self.COL_NAME)
            if it and it.text().lower() == name.lower():
                return r
        return -1

    def _set_partition_read_status(self, name: str, text: str):
        r = self._row_by_partition_name(name)
        if r >= 0:
            self.table.setItem(r, self.COL_READ_STATUS, QtWidgets.QTableWidgetItem(text))

    def _set_partition_write_status(self, name: str, text: str):
        r = self._row_by_partition_name(name)
        if r >= 0:
            self.table.setItem(r, self.COL_WRITE_STATUS, QtWidgets.QTableWidgetItem(text))

    def _set_partition_file_path(self, name: str, path: str):
        r = self._row_by_partition_name(name)
        if r >= 0:
            it = QtWidgets.QTableWidgetItem(path)
            it.setToolTip(path)
            self.table.setItem(r, self.COL_FILE_PATH, it)

    @QtCore.Slot()
    def on_check_all_partitions(self):
        for r in range(self.table.rowCount()):
            ck = self.table.item(r, self.COL_CHECK)
            if ck:
                ck.setCheckState(QtCore.Qt.Checked)

    @QtCore.Slot()
    def on_check_invert_partitions(self):
        for r in range(self.table.rowCount()):
            ck = self.table.item(r, self.COL_CHECK)
            if ck:
                ck.setCheckState(QtCore.Qt.Unchecked if ck.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked)

    @QtCore.Slot()
    def on_check_clear_partitions(self):
        for r in range(self.table.rowCount()):
            ck = self.table.item(r, self.COL_CHECK)
            if ck:
                ck.setCheckState(QtCore.Qt.Unchecked)

    @QtCore.Slot()
    def _set_operation_mode(self, is_batch: bool):
        self._batch_ops_mode = bool(is_batch)
        self._apply_operation_mode_ui()
        self._apply_language_to_ui()
        self._save_ui_preferences()

    @QtCore.Slot()
    def on_mode_single_clicked(self):
        self._set_operation_mode(False)

    @QtCore.Slot()
    def on_mode_batch_clicked(self):
        self._set_operation_mode(True)

    @QtCore.Slot(int, int)
    def on_partition_table_cell_clicked(self, row: int, col: int):
        if col == self.COL_CHECK:
            ck = self.table.item(row, self.COL_CHECK)
            if ck:
                ck.setCheckState(
                    QtCore.Qt.Unchecked if ck.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked
                )
            return
        if col != self.COL_FILE_PATH:
            return
        name_item = self.table.item(row, self.COL_NAME)
        if not name_item:
            return
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            self._t("选择分区写入文件", "Select Partition Input File"),
            self._partition_io_dir(),
            "BIN (*.bin);;All (*.*)",
        )
        if p:
            self._set_partition_file_path(name_item.text(), p)

    def _reset_gpt_detect_status(self) -> None:
        self._gpt_detect_req_seq += 1
        self._gpt_detect_busy = False
        self._gpt_detect_disk = None
        self._gpt_detect_ok = None
        self._gpt_detect_count = 0
        self._gpt_detect_error = ""
        self._refresh_gpt_detect_status_label()

    def _refresh_gpt_detect_status_label(self) -> None:
        if not hasattr(self, "lb_gpt_detect_status"):
            return
        tone = "idle"
        if self._gpt_detect_busy:
            text = self._t("正在检测 GPT 分区…", "Detecting GPT partitions…")
            tone = "busy"
        elif self._gpt_detect_ok is True:
            n = int(self._gpt_detect_count or 0)
            text = self._t(f"已识别 GPT，共 {n} 个分区", f"GPT recognized, {n} partition(s)")
            tone = "ok"
        elif self._gpt_detect_ok is False:
            err = (self._gpt_detect_error or "").strip()
            text = self._t("未识别到 GPT 分区", "No GPT partitions recognized")
            if err:
                self.lb_gpt_detect_status.setToolTip(err)
            else:
                self.lb_gpt_detect_status.setToolTip("")
            tone = "warn"
        else:
            text = self._t("尚未检测分区", "Partitions not checked yet")
            self.lb_gpt_detect_status.setToolTip("")
        if self._gpt_detect_ok is not False:
            self.lb_gpt_detect_status.setToolTip("")
        self.lb_gpt_detect_status.setText(text)
        self.lb_gpt_detect_status.setProperty("tone", tone)
        st = self.lb_gpt_detect_status.style()
        if st is not None:
            st.unpolish(self.lb_gpt_detect_status)
            st.polish(self.lb_gpt_detect_status)

    def _start_gpt_detect(self, *, auto: bool = False) -> None:
        d = self.current_disk()
        if not d and not self.cb_mock.isChecked():
            self._reset_gpt_detect_status()
            return
        if int(getattr(d, "size_bytes", 0) or 0) <= 0 and not self.cb_mock.isChecked():
            self._gpt_detect_busy = False
            self._gpt_detect_ok = False
            self._gpt_detect_count = 0
            self._gpt_detect_error = self._t("磁盘容量为 0，无法读取分区表。", "Disk capacity is 0; cannot read partition table.")
            self._refresh_gpt_detect_status_label()
            if hasattr(self, "btn_detect_gpt"):
                self.btn_detect_gpt.setEnabled(True)
            return
        self._gpt_detect_req_seq += 1
        seq = self._gpt_detect_req_seq
        disk_n = None if self.cb_mock.isChecked() else int(d.number)
        mock = bool(self.cb_mock.isChecked())
        self._gpt_detect_busy = True
        self._gpt_detect_disk = disk_n
        self._gpt_detect_ok = None
        self._gpt_detect_count = 0
        self._gpt_detect_error = ""
        if hasattr(self, "btn_detect_gpt"):
            self.btn_detect_gpt.setEnabled(False)
        self._refresh_gpt_detect_status_label()
        if not auto:
            self.append_log(self._t("开始分区检测…", "Starting partition detection…"))

        def _work():
            if mock:
                return load_mock_gpt()
            return run_gpt_list(int(disk_n))

        def _done(res, err, th):
            if seq != self._gpt_detect_req_seq:
                return
            self._gpt_detect_busy = False
            if err is not None:
                self._gpt_detect_ok = False
                self._gpt_detect_count = 0
                self._gpt_detect_error = str(err)
                if not auto:
                    self.append_log(self._t(f"分区检测失败：{err}", f"Partition detection failed: {err}"))
            else:
                parts = []
                if isinstance(res, dict):
                    parts = list(res.get("partitions") or [])
                n = len(parts)
                self._gpt_detect_ok = n > 0
                self._gpt_detect_count = n
                self._gpt_detect_error = "" if n > 0 else self._t("磁盘上没有可用的 GPT 分区项。", "No usable GPT partition entries on this disk.")
                if not auto:
                    if n > 0:
                        self.append_log(self._t(f"分区检测：识别到 GPT，共 {n} 个分区。", f"Partition detection: GPT recognized, {n} partition(s)."))
                    else:
                        self.append_log(self._t("分区检测：未识别到 GPT 分区。", "Partition detection: no GPT partitions recognized."))
            if hasattr(self, "btn_detect_gpt"):
                self.btn_detect_gpt.setEnabled(self.current_disk() is not None)
            self._refresh_gpt_detect_status_label()

        self._run_in_thread(_work, _done)

    @QtCore.Slot()
    def on_detect_gpt(self):
        if self._gpt_detect_busy:
            return
        self._start_gpt_detect(auto=False)

    def _apply_disk_scan_result(self, res, err) -> None:
        """Apply scan_disks() result to UI. Caller owns scan-button busy state."""
        if err is not None:
            self.append_log(self._t(f"扫描失败：{err}", f"Scan failed: {err}"))
            self.lb_scan_status.setText(self._t("扫描失败", "Scan failed"))
            self.lb_scan_status.setStyleSheet(
                "QLabel#scanStatus { color:#DC2626; font-weight:600; background:transparent; border:none; }"
            )
            return
        disks = res if isinstance(res, list) else []
        self._disks = disks
        self._suppress_disk_changed = True
        try:
            self.combo_disk.clear()
            for d in self._disks:
                self.combo_disk.addItem(d.display)
            pref = preferred_scanned_disk_index(self._disks)
            if 0 <= pref < self.combo_disk.count():
                self.combo_disk.setCurrentIndex(pref)
        finally:
            self._suppress_disk_changed = False
        self._gpt = None
        self.table.setRowCount(0)
        self._device_info_sidebar_text = ""
        self._device_info_sidebar_disk = None
        self._reset_gpt_detect_status()
        self._refresh_mem_defaults()
        self._sync_disk_picker_button()
        self.append_log(
            self._t(f"扫描完成：{len(self._disks)} 个磁盘。", f"Scan completed: {len(self._disks)} disk(s).")
        )
        u3_n = sum(1 for d in self._disks if d.is_emmc_u3_plus())
        isp_n = sum(1 for d in self._disks if d.is_emmc_isp_plus())
        if u3_n:
            self.append_log(
                self._t(
                    f"已识别 {u3_n} 个 {EMMC_U3_PLUS_NAME} 通道（测试座/飞线座）。",
                    f"Detected {u3_n} {EMMC_U3_PLUS_NAME} channel(s) (test / flying-wire).",
                )
            )
        if isp_n:
            self.append_log(
                self._t(
                    f"已识别 {isp_n} 个 {EMMC_ISP_PLUS_NAME} 设备。",
                    f"Detected {isp_n} {EMMC_ISP_PLUS_NAME} device(s).",
                )
            )
        sel = self.current_disk()
        if sel and sel.is_branded_reader():
            cap = f"{sel.size_bytes / (1024**3):.1f} GB" if int(sel.size_bytes or 0) > 0 else self._t("无容量", "no capacity")
            self.append_log(
                self._t(
                    f"已优先选中 {sel.product_label()}（PhysicalDrive {sel.number}，{cap}）。",
                    f"Preferred {sel.product_label()} (PhysicalDrive {sel.number}, {cap}).",
                )
            )
        self._refresh_device_connection_from_list()
        self._refresh_device_info_panel()
        self._refresh_action_buttons_by_state()
        self._start_gpt_detect(auto=True)
        if self._disks:
            self.lb_scan_status.setText(
                self._t(
                    f"扫描完成：发现 {len(self._disks)} 个磁盘",
                    f"Complete: {len(self._disks)} disk(s)",
                )
            )
            self.lb_scan_status.setStyleSheet(
                "QLabel#scanStatus { color:#16A34A; font-weight:600; background:transparent; border:none; }"
            )
        else:
            self.lb_scan_status.setText(self._t("扫描完成：未发现磁盘", "Complete: no disks found"))
            self.lb_scan_status.setStyleSheet(
                "QLabel#scanStatus { color:#DC2626; font-weight:600; background:transparent; border:none; }"
            )

    def boot_initial_scan(self, done_cb=None) -> None:
        """Async disk scan during splash; always invokes done_cb when finished."""
        self.lb_scan_status.setText(self._t("正在扫描设备…", "Scanning devices…"))
        self.lb_scan_status.setStyleSheet(
            "QLabel#scanStatus { color:#2563EB; font-weight:600; background:transparent; border:none; }"
        )
        self.append_log(self._t("开始扫描磁盘…", "Scanning disks..."))
        self.append_log(self._t("正在扫描编程器列表…", "Scanning programmer list..."))
        self._device_info_req_seq += 1
        self._device_info_busy = False

        def _work():
            return scan_disks()

        def _done(res, err, th):
            try:
                self._apply_disk_scan_result(res, err)
            finally:
                if callable(done_cb):
                    try:
                        done_cb()
                    except Exception:
                        traceback.print_exc()

        self._run_in_thread(_work, _done)

    @QtCore.Slot()
    def on_scan(self):
        if self.btn_scan.property("scan_running"):
            return
        self.btn_scan.setProperty("scan_running", True)
        self.btn_scan.setEnabled(False)
        self.btn_scan.setText(self._t("扫描中…", "Scanning…"))
        self.lb_scan_status.setText(self._t("正在扫描设备…", "Scanning devices…"))
        self.lb_scan_status.setStyleSheet(
            "QLabel#scanStatus { color:#2563EB; font-weight:600; background:transparent; border:none; }"
        )
        self.append_log(self._t("开始扫描磁盘…", "Scanning disks..."))
        self.append_log(self._t("正在扫描编程器列表…", "Scanning programmer list..."))
        self._device_info_req_seq += 1
        self._device_info_busy = False

        def _work():
            return scan_disks()

        def _done(res, err, th):
            try:
                self._apply_disk_scan_result(res, err)
            finally:
                self.btn_scan.setProperty("scan_running", False)
                self.btn_scan.setEnabled(True)
                self.btn_scan.setText(self._t("扫描", "Scan"))

        self._run_in_thread(_work, _done)

    @QtCore.Slot()
    def on_disk_changed(self):
        if self._suppress_disk_changed:
            return
        # Invalidate in-flight read for previous disk.
        self._device_info_req_seq += 1
        self._device_info_busy = False
        self._gpt = None
        self.table.setRowCount(0)
        self._device_online_state = None
        self._device_info_sidebar_text = ""
        self._device_info_sidebar_disk = None
        self._reset_gpt_detect_status()
        self._refresh_mem_defaults()
        self._sync_disk_picker_button()
        self._probe_device_connection_async()
        self._refresh_device_info_panel()
        self._refresh_action_buttons_by_state()
        self._start_gpt_detect(auto=True)

    @QtCore.Slot()
    def on_nav_changed(self, row: int):
        # 0 读取设备；1 分区操作；2 镜像提取；3 全盘读写；4 应用管理；5 文件图谱
        self._refresh_nav_icon_states()
        key = None
        if 0 <= row < self.nav.count():
            it = self.nav.item(row)
            if it is not None:
                key = it.data(QtCore.Qt.UserRole)
        idx_map = {
            "device": 0,
            "partition": 1,
            "image": 2,
            "memdisk": 3,
            "apps": 4,
            "graph": 5,
        }
        if key in idx_map:
            try:
                if key == "apps":
                    # Prefer prewarmed page; only build on-demand if user clicks very early.
                    if self._apps_panel is None:
                        self._ensure_apps_panel(activate=False)
                    target = self._apps_panel or self._apps_panel_placeholder
                    if target is not None:
                        self.stack.setCurrentWidget(target)
                    panel = getattr(self, "_apps_panel", None)
                    if panel is not None and hasattr(panel, "on_page_activated"):
                        try:
                            panel.on_page_activated()
                        except Exception:
                            pass
                elif key == "graph":
                    if self._file_graph_page is None:
                        self._ensure_file_graph_page(activate=False)
                    target = self._file_graph_page or self._file_graph_placeholder
                    if target is not None:
                        self.stack.setCurrentWidget(target)
                else:
                    self.stack.setCurrentIndex(idx_map[key])
            except Exception as e:
                traceback.print_exc()
                self.append_log(self._t(f"打开页面失败：{e}", f"Failed to open page: {e}"))
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("打开失败", "Open failed"),
                    self._t(f"无法打开该页面：\n{e}", f"Cannot open this page:\n{e}"),
                )
            if key == "device":
                self._refresh_device_info_panel()
            elif key == "graph" and self._file_graph_page is not None:
                try:
                    self._file_graph_page.reload_graph()
                except Exception:
                    pass
        else:
            # Fallback by row order matching _MAIN_NAV_KEYS
            self.stack.setCurrentIndex(row if 0 <= row < self.stack.count() else 0)

    @QtCore.Slot(int)
    def _on_stack_page_changed(self, idx: int) -> None:
        """应用管理 / 文件图谱页不显示进度条、中止任务与日志区。"""
        hide_footer = idx in (4, 5)
        self._task_footer.setVisible(not hide_footer)
        if hasattr(self, "_right_splitter") and self._right_splitter.count() >= 2:
            self._right_splitter.handle(1).setEnabled(not hide_footer)

    _MAIN_NAV_KEYS = ("device", "partition", "image", "memdisk", "apps", "graph")

    def _nav_label_for_key(self, key: str) -> str:
        labels = {
            "device": self._t("读取设备", "Read Device"),
            "partition": self._t("分区操作", "Partition Ops"),
            "image": self._t("镜像提取", "Image Extract"),
            "memdisk": self._t("全盘读写", "Full Disk I/O"),
            "apps": self._t("应用管理", "App Management"),
            "graph": self._t("文件图谱", "File Graph"),
        }
        return labels.get(key, key)

    def _nav_icon_for_key(self, key: str, selected: bool = False) -> QtGui.QIcon:
        return _main_nav_monochrome_icon(key, self.nav.iconSize().width(), selected=selected)

    def _selected_nav_key(self) -> Optional[str]:
        row = self.nav.currentRow()
        if 0 <= row < self.nav.count():
            it = self.nav.item(row)
            if it is not None:
                return it.data(QtCore.Qt.UserRole)
        return None

    def _rebuild_main_nav_items(self) -> None:
        cur_key: Optional[str] = None
        row = self.nav.currentRow()
        if 0 <= row < self.nav.count():
            it = self.nav.item(row)
            if it is not None:
                cur_key = it.data(QtCore.Qt.UserRole)
        self.nav.clear()
        self.nav.setProperty("collapsed", "true" if self._nav_collapsed else "false")
        self.nav.style().unpolish(self.nav)
        self.nav.style().polish(self.nav)
        self._apply_nav_chrome_margins()
        icon_sz = self.nav.iconSize().width()
        for key in self._MAIN_NAV_KEYS:
            it = QtWidgets.QListWidgetItem()
            it.setData(QtCore.Qt.UserRole, key)
            selected = bool(cur_key and cur_key == key)
            it.setIcon(self._nav_icon_for_key(key, selected=selected))
            label = self._nav_label_for_key(key)
            help_tip = tip_text(f"nav_{key}", lang_zh=self._lang_zh()) or label
            if self._nav_collapsed:
                it.setText("")
                it.setToolTip(help_tip)
                it.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                side = max(44, icon_sz + 20)
                it.setSizeHint(QtCore.QSize(side, side))
            else:
                it.setText(label)
                it.setToolTip(help_tip)
                it.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignVCenter | QtCore.Qt.AlignmentFlag.AlignLeft)
                it.setSizeHint(QtCore.QSize(130, max(40, icon_sz + 16)))
            self.nav.addItem(it)
        self.nav.viewport().update()
        n = self.nav.count()
        if n == 0:
            return
        if cur_key:
            for i in range(n):
                it = self.nav.item(i)
                if it is not None and it.data(QtCore.Qt.UserRole) == cur_key:
                    self.nav.setCurrentRow(i)
                    self._refresh_nav_icon_states()
                    return
        self.nav.setCurrentRow(0)
        self._refresh_nav_icon_states()

    def _refresh_nav_icon_states(self) -> None:
        cur = self._selected_nav_key()
        for i in range(self.nav.count()):
            it = self.nav.item(i)
            if it is None:
                continue
            key = it.data(QtCore.Qt.UserRole)
            it.setIcon(self._nav_icon_for_key(str(key), selected=(str(key) == str(cur))))

    def _nav_target_widths(self) -> tuple[int, int]:
        if self._nav_collapsed:
            # 折叠时列表与容器同宽，左右无额外 inset，图标才能相对侧栏居中
            w = max(56, self.nav.iconSize().width() + 32)
            return w, w
        return 148, 160

    def _apply_nav_chrome_margins(self) -> None:
        lay = self.nav_container.layout()
        if lay is None:
            return
        if self._nav_collapsed:
            lay.setContentsMargins(0, 8, 0, 8)
            lay.setAlignment(self.btn_nav_toggle, QtCore.Qt.AlignmentFlag.AlignHCenter)
        else:
            lay.setContentsMargins(6, 8, 6, 8)
            lay.setAlignment(self.btn_nav_toggle, QtCore.Qt.AlignmentFlag.AlignHCenter)

    def _sync_main_nav_frame_width(self, animate: bool = False) -> None:
        self._apply_nav_chrome_margins()
        nav_w, container_w = self._nav_target_widths()
        if self._nav_collapsed:
            self.btn_nav_toggle.setIcon(_nav_toggle_svg_icon(points_left=False, pixel_size=18))
            self.btn_nav_toggle.setToolTip(self._t("展开导航", "Expand navigation"))
        else:
            self.btn_nav_toggle.setIcon(_nav_toggle_svg_icon(points_left=True, pixel_size=18))
            self.btn_nav_toggle.setToolTip(self._t("收起导航", "Collapse navigation"))

        if not animate:
            self.nav.setFixedWidth(nav_w)
            self.nav_container.setMinimumWidth(container_w)
            self.nav_container.setMaximumWidth(container_w)
            self.nav_container.setFixedWidth(container_w)
            return

        if getattr(self, "_nav_width_anim", None) is not None:
            self._nav_width_anim.stop()
            self._nav_width_anim.deleteLater()

        self.nav_container.setMinimumWidth(0)
        self.nav_container.setMaximumWidth(16777215)
        start_w = max(self.nav_container.width(), 1)
        end_w = container_w

        anim_min = QtCore.QPropertyAnimation(self.nav_container, b"minimumWidth", self)
        anim_max = QtCore.QPropertyAnimation(self.nav_container, b"maximumWidth", self)
        for anim in (anim_min, anim_max):
            anim.setDuration(220)
            anim.setStartValue(start_w)
            anim.setEndValue(end_w)
            anim.setEasingCurve(QtCore.QEasingCurve.Type.OutCubic)

        group = QtCore.QParallelAnimationGroup(self)
        group.addAnimation(anim_min)
        group.addAnimation(anim_max)

        def _on_finished() -> None:
            self.nav.setFixedWidth(nav_w)
            self.nav_container.setFixedWidth(container_w)
            self._nav_width_anim = None

        group.finished.connect(_on_finished)
        self._nav_width_anim = group
        self.nav.setFixedWidth(nav_w)
        group.start()

    @QtCore.Slot()
    def _toggle_main_nav_compact(self) -> None:
        self._nav_collapsed = not self._nav_collapsed
        self._settings.setValue("ui/nav_collapsed", bool(self._nav_collapsed))
        self._rebuild_main_nav_items()
        self._sync_main_nav_frame_width(animate=True)

    def _run_in_thread(self, fn, done_cb):
        """Run ``fn`` on a worker thread; always invoke ``done_cb`` on the UI thread.

        Must retain worker/thread refs until finished (otherwise Python GC aborts the job,
        leaving UI stuck e.g. on「扫描中…»). Hop through a QObject Slot on ``self``.
        """
        th = QtCore.QThread(self)
        worker = Worker(fn)
        worker.moveToThread(th)

        host = self

        class _UiHop(QtCore.QObject):
            @QtCore.Slot(object, object)
            def on_finished(self, res, err) -> None:
                try:
                    done_cb(res, err, th)
                except Exception:
                    traceback.print_exc()
                finally:
                    try:
                        th.quit()
                        th.wait(5000)
                    except Exception:
                        pass
                    jobs = getattr(host, "_bg_thread_jobs", None)
                    if isinstance(jobs, list):
                        for i, j in enumerate(list(jobs)):
                            if j.get("thread") is th:
                                try:
                                    jobs.pop(i)
                                except Exception:
                                    pass
                                break
                    self.deleteLater()

        hop = _UiHop(self)
        if not hasattr(self, "_bg_thread_jobs") or self._bg_thread_jobs is None:
            self._bg_thread_jobs = []
        self._bg_thread_jobs.append({"thread": th, "worker": worker, "hop": hop})

        th.started.connect(worker.run)
        # AutoConnection: emitter on worker thread, receiver on UI → Queued.
        worker.finished.connect(hop.on_finished)
        worker.finished.connect(worker.deleteLater)
        th.finished.connect(th.deleteLater)
        th.start()

    @QtCore.Slot()
    def on_analyze(self):
        d = self.current_disk()
        if self._device_online_state is False:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("设备离线", "Device Offline"),
                self._t("当前设备已离线，请重新扫描并确认在线后再执行分析。", "Current device is offline. Re-scan and retry when online."),
            )
            return
        if not d and not self.cb_mock.isChecked():
            return
        if self.cb_mock.isChecked():
            self.append_log(self._t("模拟模式：加载 GPT JSON …", "Mock mode: loading GPT JSON ..."))
        else:
            self.append_log(self._t(f"分析 GPT：PhysicalDrive{d.number} …", f"Analyzing GPT: PhysicalDrive{d.number} ..."))
        # NOTE: 分区分析很快（调用一次 gpt_tool），先用同步方式保证“点了就有反应”。
        # 后续如果要做更复杂的深度识别，再切回后台线程。
        self.btn_analyze.setEnabled(False)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            if self.cb_mock.isChecked():
                res = load_mock_gpt()
            else:
                res = run_gpt_list(d.number)
            self._gpt = res
            parts = res.get("partitions") or []
            self.table.setRowCount(len(parts))
            for i, p in enumerate(parts):
                first_lba = int(p.get("first_lba"))
                last_lba = int(p.get("last_lba_inclusive"))
                start_off = int(p.get("start_offset_bytes"))
                size_b = int(p.get("size_bytes"))
                item_ck = QtWidgets.QTableWidgetItem("")
                item_ck.setFlags(item_ck.flags() | QtCore.Qt.ItemIsUserCheckable)
                item_ck.setCheckState(QtCore.Qt.Unchecked)
                item_ck.setTextAlignment(QtCore.Qt.AlignCenter)
                self.table.setItem(i, self.COL_CHECK, item_ck)
                self.table.setItem(i, self.COL_INDEX, QtWidgets.QTableWidgetItem(str(p.get("index"))))
                self.table.setItem(i, self.COL_NAME, QtWidgets.QTableWidgetItem(str(p.get("name"))))
                item_lba0 = QtWidgets.QTableWidgetItem(fmt_hex(first_lba))
                item_lba0.setToolTip(str(first_lba))
                self.table.setItem(i, self.COL_LBA_START, item_lba0)
                item_lba1 = QtWidgets.QTableWidgetItem(fmt_hex(last_lba))
                item_lba1.setToolTip(str(last_lba))
                self.table.setItem(i, self.COL_LBA_END, item_lba1)
                item_off = QtWidgets.QTableWidgetItem(fmt_hex(start_off))
                item_off.setToolTip(str(start_off))
                self.table.setItem(i, self.COL_OFFSET, item_off)
                item_size = QtWidgets.QTableWidgetItem(fmt_size(size_b))
                item_size.setToolTip(str(size_b))
                self.table.setItem(i, self.COL_SIZE, item_size)
                self.table.setItem(i, self.COL_TYPEGUID, QtWidgets.QTableWidgetItem(str(p.get("type_guid"))))
                self.table.setItem(i, self.COL_READ_STATUS, QtWidgets.QTableWidgetItem(self._t("未读出", "Not read")))
                self.table.setItem(i, self.COL_FILE_PATH, QtWidgets.QTableWidgetItem(""))
                self.table.setItem(i, self.COL_WRITE_STATUS, QtWidgets.QTableWidgetItem(self._t("未写入", "Not written")))
            self._refresh_action_buttons_by_state()
            self.append_log(self._t(f"分析完成：{len(parts)} 个分区。", f"Analyze completed: {len(parts)} partition(s)."))
        except Exception as e:
            self.append_log(self._t(f"分析失败：{e}", f"Analyze failed: {e}"))
            QtWidgets.QMessageBox.critical(self, self._t("分析失败", "Analyze Failed"), str(e))
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
            self._refresh_action_buttons_by_state()

    @QtCore.Slot()
    def on_read_device_info(self):
        # Manual click always starts a new request, even after a prior timeout.
        self._start_read_device_info(auto=False, force=True)

    def _stop_device_info_watchdog(self) -> None:
        t = self._device_info_watchdog
        self._device_info_watchdog = None
        if t is not None:
            try:
                t.stop()
                t.deleteLater()
            except Exception:
                pass

    def _arm_device_info_watchdog(self, req_seq: int, disk_number: int) -> None:
        self._stop_device_info_watchdog()
        t = QtCore.QTimer(self)
        t.setSingleShot(True)
        t.setInterval(15000)

        def _timeout():
            if req_seq != self._device_info_req_seq:
                return
            if not self._device_info_busy:
                return
            self.append_log(
                self._t(
                    f"读取设备信息超时（PhysicalDrive{disk_number}），已恢复按钮，可重试。",
                    f"Device info read timed out (PhysicalDrive{disk_number}); button restored, retry allowed.",
                )
            )
            self._device_info_busy = False
            self._device_info_req_seq += 1
            self._refresh_action_buttons_by_state()

        t.timeout.connect(_timeout)
        self._device_info_watchdog = t
        t.start()

    def _start_read_device_info(self, *, auto: bool = False, force: bool = False) -> None:
        d = self.current_disk()
        if not d:
            if not auto:
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("提示", "Notice"),
                    self._t("请先选择磁盘。", "Please select a disk first."),
                )
            return
        if self._device_info_busy and not force:
            return
        if self._device_info_busy and force:
            self.append_log(self._t("取消上一轮读取并重新开始…", "Cancel previous read and restart…"))

        disk_number = d.number
        gpt_snapshot = self._gpt
        self._device_info_busy = True
        self._device_info_req_seq += 1
        req_seq = self._device_info_req_seq
        self._device_info_pending_disk = disk_number
        self._device_info_auto = bool(auto)
        self._refresh_action_buttons_by_state()
        self._arm_device_info_watchdog(req_seq, disk_number)
        self.append_log(
            self._t(
                f"开始执行 -读取手机信息：PhysicalDrive{disk_number}",
                f"Start reading phone info: PhysicalDrive{disk_number}",
            )
        )

        th = QtCore.QThread(self)
        worker = Worker(collect_device_info, disk_number, gpt_snapshot)
        worker._req_seq = req_seq  # type: ignore[attr-defined]
        worker.moveToThread(th)
        self._device_info_thread = th
        # Keep a Python reference. Without it, PySide can collect the worker before
        # QThread.started is delivered, leaving the UI permanently at "读取中…".
        self._device_info_worker = worker
        th.started.connect(worker.run)
        # Receiver is MainWindow (GUI thread) → Qt queues this slot automatically.
        worker.finished.connect(self._forward_device_info_worker_finished)
        worker.finished.connect(th.quit)
        worker.finished.connect(worker.deleteLater)
        th.finished.connect(th.deleteLater)
        def _clear_worker_refs(th_ref=th, worker_ref=worker):
            if self._device_info_thread is th_ref:
                self._device_info_thread = None
            if self._device_info_worker is worker_ref:
                self._device_info_worker = None

        th.finished.connect(_clear_worker_refs)
        th.start()

    @QtCore.Slot(object, object)
    def _forward_device_info_worker_finished(self, res, err) -> None:
        sender = self.sender()
        seq = int(getattr(sender, "_req_seq", self._device_info_req_seq) or self._device_info_req_seq)
        self._device_info_bg_finished.emit(seq, res, err)

    @QtCore.Slot(int, object, object)
    def _on_device_info_bg_finished(self, req_seq: int, res, err) -> None:
        if req_seq != self._device_info_req_seq:
            return
        auto = bool(self._device_info_auto)
        disk_number = self._device_info_pending_disk
        try:
            cur = self.current_disk()
            if disk_number is None or not cur or cur.number != disk_number:
                return
            if err is not None:
                self.append_log(self._t(f"读取设备信息失败：{err}", f"Read device info failed: {err}"))
                if not auto:
                    QtWidgets.QMessageBox.critical(
                        self,
                        self._t("读取设备信息失败", "Read Device Info Failed"),
                        str(err),
                    )
                return
            self._apply_device_info_result(disk_number, res or {})
        except Exception as e:
            self.append_log(self._t(f"读取设备信息失败：{e}", f"Read device info failed: {e}"))
        finally:
            if req_seq == self._device_info_req_seq:
                self._stop_device_info_watchdog()
                self._device_info_busy = False
                self._refresh_action_buttons_by_state()

    def _apply_device_info_result(self, disk_number: int, payload: Dict[str, Any]) -> None:
        hw = payload.get("hw") or {}
        gpt = payload.get("gpt")
        info = payload.get("android") or {}
        gpt_error = str(payload.get("gpt_error") or "")
        self._device_info_payload = dict(payload or {})
        self._device_info_sidebar_disk = disk_number
        sidebar_lines: List[str] = []

        if gpt is not None:
            self._gpt = gpt

        if hw:
            model = str(hw.get("Model") or "")
            if model:
                self.append_log(model)
            self.append_log(
                self._t(
                    f"编程器—序列号：{hw.get('SerialNumber', '')}",
                    f"Programmer Serial: {hw.get('SerialNumber', '')}",
                )
            )
            self.append_log(
                self._t(
                    f"编程器固件版本：{hw.get('FirmwareRevision', '')}",
                    f"Programmer Firmware: {hw.get('FirmwareRevision', '')}",
                )
            )
            sidebar_lines.append(self._t("硬件摘要", "Hardware") + ":")
            sidebar_lines.append(f"  Model: {hw.get('Model', '')}")
            sidebar_lines.append(f"  S/N: {hw.get('SerialNumber', '')}")
            sidebar_lines.append(f"  FW: {hw.get('FirmwareRevision', '')}")
            sidebar_lines.append(f"  Bus: {hw.get('InterfaceType', '')}")
            try:
                sidebar_lines.append(f"  Size: {fmt_size(int(hw.get('Size') or 0))}")
            except Exception:
                pass
        else:
            self.append_log(
                self._t("未读取到 Win32_DiskDrive 硬件信息。", "No Win32_DiskDrive hardware information found.")
            )
            sidebar_lines.append(
                self._t("硬件信息：未读取到 Win32_DiskDrive 数据。", "Hardware: no Win32_DiskDrive data.")
            )

        if gpt is not None:
            if info:
                self.append_log(
                    self._t(
                        f"手机厂商:{info.get('phone_vendor', '')}",
                        f"Phone Vendor:{info.get('phone_vendor', '')}",
                    )
                )
                self.append_log(
                    self._t(
                        f"手机型号:{info.get('phone_model', '')}",
                        f"Phone Model:{info.get('phone_model', '')}",
                    )
                )
                self.append_log(f"CPU_型号:{info.get('cpu_model', '')}")
                self.append_log(f"ColorOS_:{info.get('coloros', '')}")
                self.append_log(
                    self._t(
                        f"ROM_版本:{info.get('rom_version', '')}",
                        f"ROM Version:{info.get('rom_version', '')}",
                    )
                )
                self.append_log(
                    self._t(
                        f"安卓版本:{info.get('android_version', '')}",
                        f"Android Version:{info.get('android_version', '')}",
                    )
                )
                self.append_log(self._t("读取手机信息成功", "Phone info read succeeded"))
                sidebar_lines.append("")
                sidebar_lines.append(self._t("系统属性（build.prop）", "System (build.prop)") + ":")
                sidebar_lines.append(f"  {self._t('手机厂商', 'Vendor')}: {info.get('phone_vendor', '')}")
                sidebar_lines.append(f"  {self._t('手机型号', 'Model')}: {info.get('phone_model', '')}")
                sidebar_lines.append(f"  CPU_型号: {info.get('cpu_model', '')}")
                sidebar_lines.append(f"  ColorOS_: {info.get('coloros', '')}")
                sidebar_lines.append(f"  ROM_版本: {info.get('rom_version', '')}")
                sidebar_lines.append(f"  {self._t('安卓版本', 'Android')}: {info.get('android_version', '')}")
                sidebar_lines.append(f"  {self._t('来源分区', 'Source partition')}: {info.get('partition', '')}")
            else:
                self.append_log(
                    self._t(
                        "未能识别系统信息（未从 system 解析到 build.prop）。",
                        "System info not recognized (build.prop not parsed from system).",
                    )
                )
                sidebar_lines.append("")
                sidebar_lines.append(
                    self._t(
                        "系统属性：未能从 system 解析 build.prop。",
                        "System: build.prop not parsed from system partition.",
                    )
                )
        else:
            msg = self._t("当前尚无 GPT 分区信息，跳过系统属性解析。", "No GPT information available, skip system property parsing.")
            if gpt_error:
                msg = self._t(f"GPT 解析失败，跳过系统属性：{gpt_error}", f"GPT parse failed, skip system props: {gpt_error}")
            self.append_log(msg)
            sidebar_lines.append("")
            sidebar_lines.append(self._t("系统属性：无 GPT，已跳过解析。", "System: skipped (no GPT)."))

        self.append_log(self._t("读取设备信息完成。", "Device info read completed."))
        self._device_info_sidebar_disk = disk_number
        self._device_info_sidebar_text = "\n".join(sidebar_lines)
        self._refresh_device_info_panel()
        # If GPT was filled as a side effect, refresh partition-dependent buttons.
        self._refresh_action_buttons_by_state()

    @QtCore.Slot()
    def on_dump_partition(self):
        if not self._ensure_feature_or_warn("partition_read", "导出分区", "Export partition"):
            return
        d = self.current_disk()
        name = self.selected_partition_name()
        if not d or not name:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择一个分区行。", "Please select a partition row first."))
            return
        suggested = os.path.join(self._partition_io_dir(), f"{name}.bin")
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            self._t("导出分区到文件", "Export Partition File"),
            suggested,
            "BIN (*.bin);;All (*.*)",
        )
        if not out_path:
            return
        self.append_log(self._t(f"导出分区 {name} -> {out_path}", f"Export partition {name} -> {out_path}"))
        self._set_partition_read_status(name, self._t("进行中", "Running"))
        self.btn_dump.setEnabled(False)
        self._reset_progress()
        try:
            cmd = [
                sys.executable,
                os.path.join(TOOLS_DIR, "gpt_tool.py"),
                "dump",
                "--disk",
                str(d.number),
                "--name",
                name,
                "--out",
                out_path,
                "--progress",
                "--speed-mode",
                self._selected_speed_mode(),
            ]
            rc = self._run_cmd_with_progress(cmd, timeout_sec=180)
            if self._task_aborted:
                self.append_log(self._t("导出任务已被用户中止。", "Export task aborted by user."))
                self._set_partition_read_status(name, self._t("已中止", "Aborted"))
                return
            if rc != 0:
                self._set_status("failed")
                self._set_partition_read_status(name, self._t("失败", "Failed"))
                raise RuntimeError(self._t(f"导出命令失败，exit_code={rc}", f"Export command failed, exit_code={rc}"))
            if (not os.path.exists(out_path)) or os.path.getsize(out_path) <= 0:
                self._set_status("failed")
                self._set_partition_read_status(name, self._t("失败", "Failed"))
                raise RuntimeError(self._t("导出完成但文件无效（不存在或大小为0）", "Export finished but output file is invalid (missing or zero size)"))
            self.append_log(self._t(f"导出完成：{out_path}  大小={fmt_size(os.path.getsize(out_path))}", f"Export completed: {out_path}  size={fmt_size(os.path.getsize(out_path))}"))
            self._set_partition_read_status(name, self._t("成功", "Success"))
            self.progress.setValue(100)
            self._set_status("success")
            self._file_graph_record(out_path, note=f"分区导出 {name}")
            self._present_io_done_dialog(
                title_zh="导出完成",
                title_en="Export completed",
                body_zh=f"分区 {name} 已导出到：\n{out_path}\n大小：{fmt_size(os.path.getsize(out_path))}",
                body_en=f"Partition {name} exported to:\n{out_path}\nSize: {fmt_size(os.path.getsize(out_path))}",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=out_path,
            )
        except Exception as e:
            self.append_log(self._t(f"导出失败：{e}", f"Export failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("导出失败", "Export Failed"), str(e))
        finally:
            self._set_enabled_by_license(self.btn_dump, True, "partition_read")

    @QtCore.Slot()
    def on_dump_partitions_batch(self):
        if not self._ensure_feature_or_warn("partition_read", "批量导出", "Batch export", extra_feature="batch_export"):
            return
        d = self.current_disk()
        names = self.checked_partition_names()
        if not d or not names:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("提示", "Notice"),
                self._t("请先勾选至少一个分区。", "Please check at least one partition first."),
            )
            return
        out_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            self._t("选择批量导出目录", "Select Batch Export Folder"),
            self._partition_io_dir(),
        )
        if not out_dir:
            return
        planned: Dict[str, str] = {}
        existing: List[str] = []
        for name in names:
            p = os.path.join(out_dir, f"{name}.bin")
            planned[name] = p
            if os.path.exists(p):
                existing.append(p)
        if existing:
            msg = self._t(
                f"目标目录存在 {len(existing)} 个同名文件。\n\n选择“是”=覆盖原文件\n选择“否”=自动重命名（_dupN）\n选择“取消”=停止本次批量导出",
                f"{len(existing)} target file(s) already exist.\n\nYes = overwrite\nNo = auto rename (_dupN)\nCancel = abort batch export",
            )
            ans = QtWidgets.QMessageBox.question(
                self,
                self._t("检测到同名文件", "Existing Files Detected"),
                msg,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No | QtWidgets.QMessageBox.Cancel,
                QtWidgets.QMessageBox.No,
            )
            if ans == QtWidgets.QMessageBox.Cancel:
                return
            if ans == QtWidgets.QMessageBox.No:
                for name in list(planned.keys()):
                    planned[name] = self._build_nonconflict_path(planned[name])

        self._begin_processing_hint(
            f"批量导出准备中，共 {len(names)} 个分区…",
            f"Preparing batch export, {len(names)} partition(s)...",
        )
        self._reset_progress()
        self._set_enabled_by_license(self.btn_dump_batch, False, "partition_read", extra_feature="batch_export")
        batch_t0 = time.time()
        try:
            total = len(names)
            for idx, name in enumerate(names, 1):
                out_path = planned[name]
                self.append_log(self._t(f"[{idx}/{total}] 导出分区 {name} -> {out_path}", f"[{idx}/{total}] Export partition {name} -> {out_path}"))
                cmd = [
                    sys.executable,
                    os.path.join(TOOLS_DIR, "gpt_tool.py"),
                    "dump",
                    "--disk",
                    str(d.number),
                    "--name",
                    name,
                    "--out",
                    out_path,
                    "--progress",
                    "--speed-mode",
                    self._selected_speed_mode(),
                ]
                rc = self._run_cmd_with_progress(cmd, timeout_sec=3600)
                if self._task_aborted:
                    self.append_log(self._t("批量导出已被用户中止。", "Batch export aborted by user."))
                    self._set_partition_read_status(name, self._t("已中止", "Aborted"))
                    return
                if rc != 0:
                    self._set_status("failed")
                    self._set_partition_read_status(name, self._t("失败", "Failed"))
                    raise RuntimeError(self._t(f"导出分区 {name} 失败，exit_code={rc}", f"Export partition {name} failed, exit_code={rc}"))
                if (not os.path.exists(out_path)) or os.path.getsize(out_path) <= 0:
                    self._set_status("failed")
                    self._set_partition_read_status(name, self._t("失败", "Failed"))
                    raise RuntimeError(self._t(f"导出分区 {name} 后文件无效。", f"Exported file for {name} is invalid."))
                self._set_partition_read_status(name, self._t("成功", "Success"))
                self._file_graph_record(out_path, note=f"批量导出 {name}")
            self.progress.setValue(100)
            self._set_status("success")
            self.append_log(self._t(f"批量导出完成，共 {total} 个分区。", f"Batch export completed, total {total} partition(s)."))
            self._present_io_done_dialog(
                title_zh="批量导出完成",
                title_en="Batch export completed",
                body_zh=f"已导出 {total} 个分区到：\n{out_dir}",
                body_en=f"Exported {total} partition(s) to:\n{out_dir}",
                elapsed_sec=max(0.0, time.time() - batch_t0),
                open_path=out_dir,
            )
        except Exception as e:
            self._set_status("failed")
            self.append_log(self._t(f"批量导出失败：{e}", f"Batch export failed: {e}"))
            QtWidgets.QMessageBox.critical(self, self._t("批量导出失败", "Batch Export Failed"), str(e))
        finally:
            self._set_enabled_by_license(self.btn_dump_batch, True, "partition_read", extra_feature="batch_export")

    @QtCore.Slot()
    def on_backup_and_write(self):
        if not self._ensure_feature_or_warn("partition_write", "备份并写入", "Backup and write"):
            return
        d = self.current_disk()
        name = self.selected_partition_name()
        if not d or not name:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择一个分区行。", "Please select a partition row first."))
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("备份并写入", "Backup and Write"))
        form = QtWidgets.QFormLayout(dlg)

        part = self._get_partition_by_name(name)
        part_size = int((part or {}).get("size_bytes", 0))
        lb_part = QtWidgets.QLabel(
            f"{name}  ({fmt_size(part_size)} / {part_size} bytes)" if part_size > 0 else name
        )
        form.addRow(self._t("当前分区：", "Current Partition:"), lb_part)

        le_in = QtWidgets.QLineEdit()
        btn_pick = QtWidgets.QPushButton(self._t("选择文件", "Choose File"))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(le_in, 1)
        row.addWidget(btn_pick)
        form.addRow(self._t("输入文件：", "Input File:"), row)
        lb_file_size = QtWidgets.QLabel(self._t("未选择文件", "No file selected"))
        form.addRow(self._t("文件大小：", "File Size:"), lb_file_size)

        cb_full = QtWidgets.QCheckBox(self._t("整分区写入（默认）", "Full Partition Write (default)"))
        cb_full.setChecked(True)
        form.addRow(self._t("模式：", "Mode:"), cb_full)

        cb_at_end = QtWidgets.QCheckBox(self._t("写到分区末尾", "Write to partition end"))
        cb_at_end.setChecked(False)
        form.addRow(self._t("定位：", "Position:"), cb_at_end)

        le_size = QtWidgets.QLineEdit(str(part_size if part_size > 0 else 512))
        form.addRow(self._t("size(字节)：", "size(bytes):"), le_size)

        cb_verify = QtWidgets.QCheckBox(self._t("写后校验（SHA256）", "Verify after write (SHA256)"))
        cb_verify.setChecked(True)
        form.addRow(self._t("校验：", "Verify:"), cb_verify)

        cb_dry = QtWidgets.QCheckBox(self._t("dry-run（只预演，不写盘）", "dry-run (preview only)"))
        cb_dry.setChecked(True)
        form.addRow(self._t("安全：", "Safety:"), cb_dry)
        lb_backup = QtWidgets.QLabel("")
        form.addRow(self._t("备份文件：", "Backup File:"), lb_backup)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(btns)

        def sync_mode():
            full = cb_full.isChecked()
            cb_at_end.setEnabled(not full)
            le_size.setEnabled(not full)
            if full and part_size > 0:
                le_size.setText(str(part_size))
            update_backup_path_label()

        def update_file_size_label():
            p = le_in.text().strip()
            if p and os.path.exists(p):
                sz = os.path.getsize(p)
                lb_file_size.setText(f"{fmt_size(sz)} / {sz} bytes")
            else:
                lb_file_size.setText(self._t("未选择文件", "No file selected"))

        def build_backup_path() -> str:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            base = self._backup_dir()
            os.makedirs(base, exist_ok=True)
            return os.path.join(base, f"{name}_{ts}.bin")

        def update_backup_path_label():
            lb_backup.setText(build_backup_path())

        cb_full.toggled.connect(sync_mode)
        le_in.textChanged.connect(update_file_size_label)
        sync_mode()
        update_backup_path_label()

        def pick():
            p, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, self._t("选择写入文件", "Select Input File"), self._partition_io_dir(), "All (*.*)"
            )
            if p:
                le_in.setText(p)
                update_file_size_label()

        btn_pick.clicked.connect(pick)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)

        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return

        in_path = le_in.text().strip()
        if not in_path or not os.path.exists(in_path):
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("输入文件不存在。", "Input file does not exist."))
            return

        size = le_size.text().strip()
        if not size:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请填写 size。", "Please input size."))
            return

        if cb_full.isChecked() and part_size > 0:
            in_size = os.path.getsize(in_path)
            if in_size != part_size:
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("文件大小不匹配", "File Size Mismatch"),
                    self._t(
                        f"整分区写入要求输入文件大小与分区大小一致。\n"
                        f"分区大小: {part_size} bytes ({fmt_size(part_size)})\n"
                        f"文件大小: {in_size} bytes ({fmt_size(in_size)})",
                        f"Full partition write requires input file size equal to partition size.\n"
                        f"Partition: {part_size} bytes ({fmt_size(part_size)})\n"
                        f"File: {in_size} bytes ({fmt_size(in_size)})",
                    ),
                )
                return

        backup_out = build_backup_path()
        if not cb_dry.isChecked():
            if not self._ensure_ready_for_disk_write(d, dry_run=False):
                return
        cmd_backup = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "dump",
            "--disk",
            str(d.number),
            "--name",
            name,
            "--out",
            backup_out,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        cmd_write = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "write",
            "--disk",
            str(d.number),
            "--name",
            name,
            "--size",
            size,
            "--in",
            in_path,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        if (not cb_full.isChecked()) and cb_at_end.isChecked():
            cmd_write.append("--at-end")
        if cb_verify.isChecked():
            cmd_write.append("--verify")
        if cb_dry.isChecked():
            cmd_write.append("--dry-run")
        else:
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("危险操作确认", "Dangerous Operation Confirmation"),
                    self._t(
                        f"即将对 PhysicalDrive{d.number} 分区 {name} 执行“备份并写入”。\n"
                        f"备份文件将保存为：\n{backup_out}\n\n确认继续？",
                        f"Backup-and-write will run on PhysicalDrive{d.number}, partition {name}.\n"
                        f"Backup file:\n{backup_out}\n\nContinue?",
                    ),
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return
            cmd_write.append("--i-know-what-im-doing")

        self.append_log(self._t("执行备份：", "Run backup:") + " " + " ".join(cmd_backup))
        self.append_log(self._t("执行写入：", "Run write:") + " " + " ".join(cmd_write))
        self._reset_progress()

        try:
            # 1) 先备份
            rc = self._run_cmd_with_progress(cmd_backup, timeout_sec=3600)
            if self._task_aborted:
                self.append_log(self._t("备份并写入已被用户中止（备份阶段）。", "Backup-and-write aborted by user (backup stage)."))
                return
            self.append_log(self._t(f"备份完成，exit_code={rc}", f"Backup completed, exit_code={rc}"))
            if rc != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"备份失败，exit_code={rc}", f"Backup failed, exit_code={rc}"))
            if (not os.path.exists(backup_out)) or os.path.getsize(backup_out) <= 0:
                self._set_status("failed")
                raise RuntimeError(self._t("备份文件无效（不存在或大小为0）", "Backup file is invalid (missing or zero size)"))
            self.append_log(self._t(f"备份文件：{backup_out}  大小={fmt_size(os.path.getsize(backup_out))}", f"Backup file: {backup_out}  size={fmt_size(os.path.getsize(backup_out))}"))
            related = None
            try:
                # Prefer currently known partition export path if present
                for cand in (
                    os.path.join(self._partition_io_dir(), f"{name}.bin"),
                    str(getattr(self, "_last_partition_file_path", "") or ""),
                ):
                    if cand and os.path.isfile(cand):
                        related = cand
                        break
            except Exception:
                related = None
            self._file_graph_record(
                backup_out,
                related_path=related,
                file_relation=LINK_BACKUP if related else None,
                note=f"写前备份 {name}",
            )

            # 2) 再写入
            rc2 = self._run_cmd_with_progress(cmd_write, timeout_sec=3600)
            if self._task_aborted:
                self.append_log(self._t("备份并写入已被用户中止（写入阶段）。", "Backup-and-write aborted by user (write stage)."))
                return
            self.append_log(self._t(f"写入完成，exit_code={rc2}", f"Write completed, exit_code={rc2}"))
            if rc2 != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"写入失败，exit_code={rc2}", f"Write failed, exit_code={rc2}"))
            self.progress.setValue(100)
            self._set_status("success")
            self._present_io_done_dialog(
                title_zh="备份并写入完成",
                title_en="Backup and write completed",
                body_zh=f"分区 {name} 已完成备份并写入。",
                body_en=f"Partition {name}: backup and write finished.",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=None,
            )
        except Exception as e:
            self.append_log(self._t(f"执行失败：{e}", f"Execution failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("执行失败", "Execution Failed"), str(e))

    @QtCore.Slot()
    def on_batch_write_partitions(self):
        if not self._ensure_feature_or_warn("batch_write", "批量写入", "Batch write"):
            return
        d = self.current_disk()
        names = self.checked_partition_names()
        if not d or not names:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("提示", "Notice"),
                self._t("请先勾选至少一个分区。", "Please check at least one partition first."),
            )
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("批量写入分区", "Batch Write Partitions"))
        form = QtWidgets.QFormLayout(dlg)
        lb_sel = QtWidgets.QLabel(", ".join(names))
        form.addRow(self._t("选中分区：", "Selected Partitions:"), lb_sel)

        le_files = QtWidgets.QLineEdit()
        le_files.setReadOnly(True)
        btn_pick = QtWidgets.QPushButton(self._t("加载多个文件", "Load Multiple Files"))
        row_files = QtWidgets.QHBoxLayout()
        row_files.addWidget(le_files, 1)
        row_files.addWidget(btn_pick)
        form.addRow(self._t("输入文件：", "Input Files:"), row_files)

        cb_backup = QtWidgets.QCheckBox(self._t("写入前自动备份每个分区", "Backup each partition before write"))
        cb_backup.setChecked(True)
        cb_verify = QtWidgets.QCheckBox(self._t("写后校验（SHA256）", "Verify after write (SHA256)"))
        cb_verify.setChecked(True)
        cb_dry = QtWidgets.QCheckBox(self._t("dry-run（只预演，不写盘）", "dry-run (preview only)"))
        cb_dry.setChecked(True)
        form.addRow(self._t("备份：", "Backup:"), cb_backup)
        form.addRow(self._t("校验：", "Verify:"), cb_verify)
        form.addRow(self._t("安全：", "Safety:"), cb_dry)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(btns)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        btn_ok = btns.button(QtWidgets.QDialogButtonBox.Ok)
        if btn_ok is not None:
            btn_ok.setEnabled(False)

        selected_files: List[str] = []
        preview = QtWidgets.QTableWidget(0, 5)
        preview.setHorizontalHeaderLabels(
            [
                self._t("分区", "Partition"),
                self._t("文件", "File"),
                self._t("分区大小", "Partition Size"),
                self._t("文件大小", "File Size"),
                self._t("状态", "Status"),
            ]
        )
        preview.horizontalHeader().setStretchLastSection(True)
        preview.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        preview.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        preview.setMinimumHeight(180)
        form.addRow(self._t("写入预览：", "Write Preview:"), preview)
        btn_export_csv = QtWidgets.QPushButton(self._t("导出映射清单(CSV)", "Export Mapping List (CSV)"))
        form.addRow("", btn_export_csv)

        def _rebuild_preview() -> tuple[List[tuple[str, str, int]], List[str], List[str]]:
            # returns (plans, missing_partitions, size_mismatch_partitions)
            file_map: Dict[str, str] = {}
            for fp in selected_files:
                stem = os.path.splitext(os.path.basename(fp))[0]
                file_map[stem.lower()] = fp
            # table mapping has higher priority for checked rows
            for nm in names:
                r0 = self._row_by_partition_name(nm)
                if r0 >= 0:
                    itp = self.table.item(r0, self.COL_FILE_PATH)
                    p0 = (itp.text().strip() if itp else "")
                    if p0:
                        file_map[nm.lower()] = p0
            plans: List[tuple[str, str, int]] = []
            missing: List[str] = []
            mismatch: List[str] = []
            preview.setRowCount(0)
            for name in names:
                part = self._get_partition_by_name(name)
                part_size = int((part or {}).get("size_bytes", 0))
                fp = file_map.get(name.lower())
                fsz = -1
                status = self._t("缺少文件", "Missing file")
                if fp and os.path.exists(fp):
                    fsz = os.path.getsize(fp)
                    if fsz == part_size:
                        status = self._t("通过", "OK")
                        plans.append((name, fp, part_size))
                    else:
                        status = self._t("大小不匹配", "Size mismatch")
                        mismatch.append(name)
                else:
                    missing.append(name)
                r = preview.rowCount()
                preview.insertRow(r)
                preview.setItem(r, 0, QtWidgets.QTableWidgetItem(name))
                preview.setItem(r, 1, QtWidgets.QTableWidgetItem(fp or "-"))
                preview.setItem(r, 2, QtWidgets.QTableWidgetItem(f"{part_size} ({fmt_size(part_size)})"))
                preview.setItem(r, 3, QtWidgets.QTableWidgetItem("-" if fsz < 0 else f"{fsz} ({fmt_size(fsz)})"))
                status_item = QtWidgets.QTableWidgetItem(status)
                if status == self._t("通过", "OK"):
                    status_item.setForeground(QtGui.QColor("#2d8a34"))
                elif status == self._t("大小不匹配", "Size mismatch"):
                    status_item.setForeground(QtGui.QColor("#cc3b3b"))
                else:
                    status_item.setForeground(QtGui.QColor("#c27b00"))
                preview.setItem(r, 4, status_item)
            if btn_ok is not None:
                btn_ok.setEnabled(len(plans) > 0 and not missing and not mismatch)
            return plans, missing, mismatch

        def _export_preview_csv():
            if preview.rowCount() <= 0:
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("提示", "Notice"),
                    self._t("当前没有可导出的预览数据。", "No preview data to export."),
                )
                return
            default_name = f"batch_write_mapping_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            default_path = os.path.join(self._partition_io_dir(), default_name)
            out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                self._t("导出映射清单", "Export Mapping List"),
                default_path,
                "CSV (*.csv);;All (*.*)",
            )
            if not out_path:
                return
            try:
                lines = [
                    "partition,file,partition_size,file_size,status",
                ]
                for r in range(preview.rowCount()):
                    vals = []
                    for c in range(5):
                        it = preview.item(r, c)
                        txt = (it.text() if it else "").replace('"', '""')
                        vals.append(f"\"{txt}\"")
                    lines.append(",".join(vals))
                os.makedirs(os.path.dirname(out_path) or self._partition_io_dir(), exist_ok=True)
                with open(out_path, "w", encoding="utf-8-sig") as f:
                    f.write("\n".join(lines) + "\n")
                self.append_log(self._t(f"映射清单已导出：{out_path}", f"Mapping list exported: {out_path}"))
            except Exception as e:
                QtWidgets.QMessageBox.critical(
                    self,
                    self._t("导出失败", "Export Failed"),
                    str(e),
                )

        def pick_files():
            nonlocal selected_files
            files, _ = QtWidgets.QFileDialog.getOpenFileNames(
                self,
                self._t("选择多个写入文件", "Select Multiple Input Files"),
                self._partition_io_dir(),
                "BIN (*.bin);;All (*.*)",
            )
            if files:
                selected_files = files
                le_files.setText(self._t(f"已加载 {len(files)} 个文件", f"{len(files)} file(s) loaded"))
                _rebuild_preview()

        btn_pick.clicked.connect(pick_files)
        btn_export_csv.clicked.connect(_export_preview_csv)
        _rebuild_preview()

        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        plans, missing, mismatch = _rebuild_preview()
        if not plans or missing or mismatch:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("预览校验未通过", "Preview Validation Failed"),
                self._t(
                    "请先在预览表中修复所有“缺少文件/大小不匹配”项后再执行。",
                    "Please fix all 'Missing file/Size mismatch' rows in preview before execution.",
                ),
            )
            return

        if (not cb_dry.isChecked()) and (
            QtWidgets.QMessageBox.question(
                self,
                self._t("危险操作确认", "Dangerous Operation Confirmation"),
                self._t(
                    f"即将批量写入 {len(plans)} 个分区，确认继续？",
                    f"About to batch write {len(plans)} partition(s), continue?",
                ),
            )
            != QtWidgets.QMessageBox.Yes
        ):
            return

        self._begin_processing_hint(
            f"批量写入准备中，共 {len(plans)} 个分区…",
            f"Preparing batch write, {len(plans)} partition(s)...",
        )
        self._reset_progress()
        self.btn_batch_write.setEnabled(False)
        try:
            total = len(plans)
            for idx, (name, fp, part_size) in enumerate(plans, 1):
                self.append_log(self._t(f"[{idx}/{total}] 批量写入分区 {name} <- {fp}", f"[{idx}/{total}] Batch write {name} <- {fp}"))
                self._set_partition_file_path(name, fp)
                if cb_backup.isChecked():
                    backup_out = os.path.join(self._backup_dir(), f"{name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.bin")
                    cmd_backup = [
                        sys.executable,
                        os.path.join(TOOLS_DIR, "gpt_tool.py"),
                        "dump",
                        "--disk",
                        str(d.number),
                        "--name",
                        name,
                        "--out",
                        backup_out,
                        "--progress",
                        "--speed-mode",
                        self._selected_speed_mode(),
                    ]
                    rc_b = self._run_cmd_with_progress(cmd_backup, timeout_sec=3600)
                    if self._task_aborted:
                        self.append_log(self._t("批量写入已被用户中止。", "Batch write aborted by user."))
                        self._set_partition_write_status(name, self._t("已中止", "Aborted"))
                        return
                    if rc_b != 0:
                        self._set_partition_write_status(name, self._t("失败", "Failed"))
                        raise RuntimeError(self._t(f"备份分区 {name} 失败，exit_code={rc_b}", f"Backup {name} failed, exit_code={rc_b}"))
                    self._file_graph_record(
                        backup_out,
                        related_path=fp if os.path.isfile(fp) else None,
                        file_relation=LINK_BACKUP if os.path.isfile(fp) else None,
                        note=f"批量写前备份 {name}",
                    )

                cmd_write = [
                    sys.executable,
                    os.path.join(TOOLS_DIR, "gpt_tool.py"),
                    "write",
                    "--disk",
                    str(d.number),
                    "--name",
                    name,
                    "--size",
                    str(part_size),
                    "--in",
                    fp,
                    "--progress",
                    "--speed-mode",
                    self._selected_speed_mode(),
                ]
                if cb_verify.isChecked():
                    cmd_write.append("--verify")
                if cb_dry.isChecked():
                    cmd_write.append("--dry-run")
                else:
                    cmd_write.append("--i-know-what-im-doing")
                rc_w = self._run_cmd_with_progress(cmd_write, timeout_sec=3600)
                if self._task_aborted:
                    self.append_log(self._t("批量写入已被用户中止。", "Batch write aborted by user."))
                    self._set_partition_write_status(name, self._t("已中止", "Aborted"))
                    return
                if rc_w != 0:
                    self._set_partition_write_status(name, self._t("失败", "Failed"))
                    raise RuntimeError(self._t(f"写入分区 {name} 失败，exit_code={rc_w}", f"Write {name} failed, exit_code={rc_w}"))
                self._set_partition_write_status(name, self._t("成功", "Success"))

            self.progress.setValue(100)
            self._set_status("success")
            self.append_log(self._t(f"批量写入完成，共 {total} 个分区。", f"Batch write completed, total {total} partition(s)."))
            self._present_io_done_dialog(
                title_zh="批量写入完成",
                title_en="Batch write completed",
                body_zh=f"已完成 {total} 个分区的写入。",
                body_en=f"Finished writing {total} partition(s).",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=None,
            )
        except Exception as e:
            self._set_status("failed")
            self.append_log(self._t(f"批量写入失败：{e}", f"Batch write failed: {e}"))
            QtWidgets.QMessageBox.critical(self, self._t("批量写入失败", "Batch Write Failed"), str(e))
        finally:
            self._set_enabled_by_license(self.btn_batch_write, True, "batch_write")

    @QtCore.Slot()
    def on_restore_from_backup(self):
        if not self._ensure_feature_or_warn("partition_write", "从备份恢复", "Restore from backup"):
            return
        d = self.current_disk()
        name = self.selected_partition_name()
        if not d or not name:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择一个分区行。", "Please select a partition row first."))
            return

        part = self._get_partition_by_name(name)
        part_size = int((part or {}).get("size_bytes", 0))
        backup_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            self._t("选择备份文件进行恢复", "Select Backup File to Restore"),
            self._backup_dir(),
            "BIN (*.bin);;All (*.*)",
        )
        if not backup_path:
            return
        if not os.path.exists(backup_path):
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("备份文件不存在。", "Backup file does not exist."))
            return
        backup_size = os.path.getsize(backup_path)
        if part_size > 0 and backup_size != part_size:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("备份文件大小不匹配", "Backup Size Mismatch"),
                self._t(
                    f"恢复要求备份文件大小与当前分区一致。\n"
                    f"当前分区: {name} ({fmt_size(part_size)} / {part_size} bytes)\n"
                    f"备份文件: {backup_path} ({fmt_size(backup_size)} / {backup_size} bytes)",
                    f"Restore requires backup file size to match current partition.\n"
                    f"Partition: {name} ({fmt_size(part_size)} / {part_size} bytes)\n"
                    f"Backup: {backup_path} ({fmt_size(backup_size)} / {backup_size} bytes)",
                ),
            )
            return

        verify = QtWidgets.QMessageBox.question(
            self,
            self._t("是否开启校验", "Enable Verify"),
            self._t("恢复后是否执行 SHA256 回读校验？（更慢但更安全）", "Run SHA256 readback verify after restore? (slower but safer)"),
        )
        use_verify = verify == QtWidgets.QMessageBox.Yes

        dry = QtWidgets.QMessageBox.question(
            self,
            self._t("dry-run 预演", "dry-run Preview"),
            self._t("是否先 dry-run 预演（不写盘）？", "Run dry-run first (no disk write)?"),
        )
        dry_run = dry == QtWidgets.QMessageBox.Yes

        cmd = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "write",
            "--disk",
            str(d.number),
            "--name",
            name,
            "--size",
            str(part_size),
            "--in",
            backup_path,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        if use_verify:
            cmd.append("--verify")
        if dry_run:
            cmd.append("--dry-run")
        else:
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("危险操作确认", "Dangerous Operation Confirmation"),
                    self._t(
                        f"即将把备份文件恢复到分区 {name}。\n\n文件：{backup_path}\n\n确认继续？",
                        f"Backup file will be restored to partition {name}.\n\nFile: {backup_path}\n\nContinue?",
                    ),
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return
            cmd.append("--i-know-what-im-doing")

        self.append_log(self._t("执行恢复：", "Run restore:") + " " + " ".join(cmd))
        self._reset_progress()
        try:
            rc = self._run_cmd_with_progress(cmd, timeout_sec=3600)
            if self._task_aborted:
                self.append_log(self._t("恢复任务已被用户中止。", "Restore task aborted by user."))
                return
            self.append_log(self._t(f"恢复完成，exit_code={rc}", f"Restore completed, exit_code={rc}"))
            if rc != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"恢复失败，exit_code={rc}", f"Restore failed, exit_code={rc}"))
            self.progress.setValue(100)
            self._set_status("success")
            self._present_io_done_dialog(
                title_zh="恢复完成",
                title_en="Restore completed",
                body_zh=f"分区 {name} 已从备份恢复。",
                body_en=f"Partition {name} restored from backup.",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=None,
            )
        except Exception as e:
            self.append_log(self._t(f"恢复失败：{e}", f"Restore failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("恢复失败", "Restore Failed"), str(e))

    def _current_image_abs_path(self) -> Optional[str]:
        raw = (self.le_image_path.text() or "").strip().strip('"')
        if not raw:
            return None
        return os.path.abspath(raw)

    @QtCore.Slot(str)
    def _on_image_path_text_changed(self, _text: str) -> None:
        p = self._current_image_abs_path()
        if not self._suppress_image_path_event:
            self._image_write_session_target = None
        if p and os.path.isfile(p):
            try:
                sz = os.path.getsize(p)
                self.lb_image_size.setText(self._t(f"大小: {fmt_size(sz)}", f"Size: {fmt_size(sz)}"))
            except OSError:
                self.lb_image_size.setText("")
        else:
            self.lb_image_size.setText("")
        if self._suppress_image_path_event:
            self._refresh_image_partition_buttons_state()
            return
        gdisk = os.path.abspath(str((self._image_gpt or {}).get("disk") or ""))
        if (not p) or (not gdisk) or (os.path.normcase(p) != os.path.normcase(gdisk)):
            self._image_gpt = None
            self.image_table.setRowCount(0)
        self._refresh_image_partition_buttons_state()

    def _image_resolve_write_target(self, mutating: bool) -> Optional[str]:
        """非 mutating：返回当前镜像路径；mutating：弹出覆盖 / 另存为 / 取消。"""
        p0 = self._current_image_abs_path()
        if not p0 or not os.path.isfile(p0):
            QtWidgets.QMessageBox.warning(
                self,
                self._t("提示", "Notice"),
                self._t("请先选择有效的镜像文件路径。", "Please select a valid image file path first."),
            )
            return None
        if not mutating:
            return p0
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Question)
        box.setWindowTitle(self._t("镜像写入方式", "Image write mode"))
        box.setText(
            self._t(
                "写入将修改镜像文件。请选择：\n"
                "· 覆盖当前路径下的镜像（原地写入）\n"
                "· 先完整复制到新的镜像文件，再对新文件写入（更安全，大文件可能较慢）",
                "Writing will modify an image file. Choose:\n"
                "· Overwrite the current path (in-place)\n"
                "· Full copy to a new image file, then write to the new file (safer; large files may take time)",
            )
        )
        b_over = box.addButton(self._t("覆盖当前镜像", "Overwrite current image"), QtWidgets.QMessageBox.YesRole)
        b_save = box.addButton(self._t("另存为新镜像后写入…", "Save as new image, then write…"), QtWidgets.QMessageBox.ActionRole)
        b_cancel = box.addButton(self._t("取消", "Cancel"), QtWidgets.QMessageBox.RejectRole)
        box.setDefaultButton(b_cancel)
        box.exec()
        clicked = box.clickedButton()
        if clicked is None or clicked == b_cancel:
            return None
        if clicked == b_over:
            try:
                with open(p0, "r+b"):
                    pass
            except OSError as e:
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("镜像不可写", "Image not writable"),
                    self._t(f"无法以读写方式打开镜像：{e}", f"Cannot open image for read/write: {e}"),
                )
                return None
            return p0
        # 另存为
        suggested = os.path.join(
            os.path.dirname(p0) or self._partition_io_dir(),
            os.path.splitext(os.path.basename(p0))[0] + "_copy.bin",
        )
        new_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            self._t("另存为新镜像文件", "Save New Image File"),
            suggested,
            "BIN (*.bin);;All (*.*)",
        )
        if not new_path:
            return None
        new_path = os.path.abspath(new_path)
        if os.path.normcase(new_path) == os.path.normcase(p0):
            return p0
        if os.path.exists(new_path):
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("文件已存在", "File Exists"),
                    self._t(
                        f"目标已存在：\n{new_path}\n\n是否覆盖该文件？",
                        f"Target already exists:\n{new_path}\n\nOverwrite it?",
                    ),
                    QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
                    QtWidgets.QMessageBox.No,
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return None
        self.append_log(self._t(f"正在复制镜像到：{new_path} …", f"Copying image to: {new_path} ..."))
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            shutil.copy2(p0, new_path)
        except Exception as e:
            QtWidgets.QApplication.restoreOverrideCursor()
            QtWidgets.QMessageBox.critical(self, self._t("复制失败", "Copy failed"), str(e))
            return None
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
        if self._image_gpt is not None:
            self._image_gpt = dict(self._image_gpt)
            self._image_gpt["disk"] = new_path
        self._suppress_image_path_event = True
        try:
            self.le_image_path.setText(new_path)
        finally:
            self._suppress_image_path_event = False
        self._image_write_session_target = new_path
        self.append_log(self._t(f"已切换到新镜像路径：{new_path}", f"Switched working image to: {new_path}"))
        self._refresh_image_partition_buttons_state()
        return new_path

    def _get_image_partition_by_name(self, name: str) -> Optional[Dict[str, Any]]:
        if not self._image_gpt:
            return None
        for p in self._image_gpt.get("partitions") or []:
            if str(p.get("name", "")).lower() == name.lower():
                return p
        return None

    def _row_by_image_partition_name(self, name: str) -> int:
        for r in range(self.image_table.rowCount()):
            it = self.image_table.item(r, self.COL_NAME)
            if it and it.text().lower() == name.lower():
                return r
        return -1

    def _set_image_partition_read_status(self, name: str, text: str) -> None:
        r = self._row_by_image_partition_name(name)
        if r >= 0:
            self.image_table.setItem(r, self.COL_READ_STATUS, QtWidgets.QTableWidgetItem(text))

    def _set_image_partition_write_status(self, name: str, text: str) -> None:
        r = self._row_by_image_partition_name(name)
        if r >= 0:
            self.image_table.setItem(r, self.COL_WRITE_STATUS, QtWidgets.QTableWidgetItem(text))

    def _set_image_partition_file_path(self, name: str, path: str) -> None:
        r = self._row_by_image_partition_name(name)
        if r >= 0:
            it = QtWidgets.QTableWidgetItem(path)
            it.setToolTip(path)
            self.image_table.setItem(r, self.COL_FILE_PATH, it)

    def selected_image_partition_name(self) -> Optional[str]:
        rows = self.image_table.selectionModel().selectedRows()
        if not rows:
            return None
        r = rows[0].row()
        name_item = self.image_table.item(r, self.COL_NAME)
        return name_item.text() if name_item else None

    def checked_image_partition_names(self) -> List[str]:
        out: List[str] = []
        for r in range(self.image_table.rowCount()):
            ck = self.image_table.item(r, self.COL_CHECK)
            if ck and ck.checkState() == QtCore.Qt.Checked:
                name_item = self.image_table.item(r, self.COL_NAME)
                if name_item and name_item.text():
                    out.append(name_item.text())
        return out

    @QtCore.Slot()
    def on_image_browse(self) -> None:
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            self._t("选择全盘镜像文件", "Select Full-disk Image"),
            self._partition_io_dir(),
            "BIN (*.bin);;All (*.*)",
        )
        if p:
            self.le_image_path.setText(os.path.abspath(p))

    def _set_image_operation_mode(self, is_batch: bool) -> None:
        self._image_batch_ops_mode = bool(is_batch)
        self._apply_image_operation_mode_ui()
        self._apply_language_to_ui()
        self._save_ui_preferences()

    @QtCore.Slot()
    def on_image_mode_single_clicked(self) -> None:
        self._set_image_operation_mode(False)

    @QtCore.Slot()
    def on_image_mode_batch_clicked(self) -> None:
        self._set_image_operation_mode(True)

    @QtCore.Slot()
    def on_image_check_all_partitions(self) -> None:
        for r in range(self.image_table.rowCount()):
            ck = self.image_table.item(r, self.COL_CHECK)
            if ck:
                ck.setCheckState(QtCore.Qt.Checked)

    @QtCore.Slot()
    def on_image_check_invert_partitions(self) -> None:
        for r in range(self.image_table.rowCount()):
            ck = self.image_table.item(r, self.COL_CHECK)
            if ck:
                ck.setCheckState(QtCore.Qt.Unchecked if ck.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked)

    @QtCore.Slot()
    def on_image_check_clear_partitions(self) -> None:
        for r in range(self.image_table.rowCount()):
            ck = self.image_table.item(r, self.COL_CHECK)
            if ck:
                ck.setCheckState(QtCore.Qt.Unchecked)

    @QtCore.Slot(int, int)
    def on_image_partition_table_cell_clicked(self, row: int, col: int) -> None:
        if col == self.COL_CHECK:
            ck = self.image_table.item(row, self.COL_CHECK)
            if ck:
                ck.setCheckState(
                    QtCore.Qt.Unchecked if ck.checkState() == QtCore.Qt.Checked else QtCore.Qt.Checked
                )
            return
        if col != self.COL_FILE_PATH:
            return
        name_item = self.image_table.item(row, self.COL_NAME)
        if not name_item:
            return
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            self._t("选择分区写入文件", "Select Partition Input File"),
            self._partition_io_dir(),
            "BIN (*.bin);;All (*.*)",
        )
        if p:
            self._set_image_partition_file_path(name_item.text(), p)

    @QtCore.Slot()
    def on_image_analyze(self) -> None:
        if not self._ensure_feature_or_warn(
            LICENSE_FEATURE_IMAGE_PARTITION_READ,
            self._t("分析镜像(GPT)", "Analyze image (GPT)"),
            "Analyze image (GPT)",
        ):
            return
        p = self._current_image_abs_path()
        if not p or not os.path.isfile(p):
            QtWidgets.QMessageBox.warning(
                self,
                self._t("提示", "Notice"),
                self._t("请先选择存在的镜像文件。", "Please choose an existing image file first."),
            )
            return
        self.append_log(self._t(f"分析镜像 GPT：{p} …", f"Analyzing GPT in image: {p} ..."))
        self.btn_image_analyze.setEnabled(False)
        QtWidgets.QApplication.setOverrideCursor(QtCore.Qt.WaitCursor)
        try:
            res = run_gpt_list_image(p)
            self._image_gpt = res
            parts = res.get("partitions") or []
            self.image_table.setRowCount(len(parts))
            for i, pt in enumerate(parts):
                first_lba = int(pt.get("first_lba"))
                last_lba = int(pt.get("last_lba_inclusive"))
                start_off = int(pt.get("start_offset_bytes"))
                size_b = int(pt.get("size_bytes"))
                item_ck = QtWidgets.QTableWidgetItem("")
                item_ck.setFlags(item_ck.flags() | QtCore.Qt.ItemIsUserCheckable)
                item_ck.setCheckState(QtCore.Qt.Unchecked)
                item_ck.setTextAlignment(QtCore.Qt.AlignCenter)
                self.image_table.setItem(i, self.COL_CHECK, item_ck)
                self.image_table.setItem(i, self.COL_INDEX, QtWidgets.QTableWidgetItem(str(pt.get("index"))))
                self.image_table.setItem(i, self.COL_NAME, QtWidgets.QTableWidgetItem(str(pt.get("name"))))
                item_lba0 = QtWidgets.QTableWidgetItem(fmt_hex(first_lba))
                item_lba0.setToolTip(str(first_lba))
                self.image_table.setItem(i, self.COL_LBA_START, item_lba0)
                item_lba1 = QtWidgets.QTableWidgetItem(fmt_hex(last_lba))
                item_lba1.setToolTip(str(last_lba))
                self.image_table.setItem(i, self.COL_LBA_END, item_lba1)
                item_off = QtWidgets.QTableWidgetItem(fmt_hex(start_off))
                item_off.setToolTip(str(start_off))
                self.image_table.setItem(i, self.COL_OFFSET, item_off)
                item_size = QtWidgets.QTableWidgetItem(fmt_size(size_b))
                item_size.setToolTip(str(size_b))
                self.image_table.setItem(i, self.COL_SIZE, item_size)
                self.image_table.setItem(i, self.COL_TYPEGUID, QtWidgets.QTableWidgetItem(str(pt.get("type_guid"))))
                self.image_table.setItem(i, self.COL_READ_STATUS, QtWidgets.QTableWidgetItem(self._t("未读出", "Not read")))
                self.image_table.setItem(i, self.COL_FILE_PATH, QtWidgets.QTableWidgetItem(""))
                self.image_table.setItem(i, self.COL_WRITE_STATUS, QtWidgets.QTableWidgetItem(self._t("未写入", "Not written")))
            self._refresh_image_partition_buttons_state()
            self.append_log(self._t(f"镜像分析完成：{len(parts)} 个分区。", f"Image analyze done: {len(parts)} partition(s)."))
        except Exception as e:
            self.append_log(self._t(f"镜像分析失败：{e}", f"Image analyze failed: {e}"))
            QtWidgets.QMessageBox.critical(self, self._t("分析失败", "Analyze Failed"), str(e))
        finally:
            QtWidgets.QApplication.restoreOverrideCursor()
            self._refresh_image_partition_buttons_state()

    @QtCore.Slot()
    def on_image_dump_partition(self) -> None:
        if not self._ensure_feature_or_warn(
            LICENSE_FEATURE_IMAGE_PARTITION_READ,
            self._t("导出分区", "Export partition"),
            "Export partition",
        ):
            return
        ip = self._current_image_abs_path()
        name = self.selected_image_partition_name()
        if (not ip) or (not os.path.isfile(ip)) or not name:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择一个分区行。", "Please select a partition row first."))
            return
        suggested = os.path.join(self._partition_io_dir(), f"{name}.bin")
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            self._t("导出分区到文件", "Export Partition File"),
            suggested,
            "BIN (*.bin);;All (*.*)",
        )
        if not out_path:
            return
        self.append_log(self._t(f"[镜像] 导出分区 {name} -> {out_path}", f"[Image] Export partition {name} -> {out_path}"))
        self._set_image_partition_read_status(name, self._t("进行中", "Running"))
        self.btn_img_dump.setEnabled(False)
        self._reset_progress()
        try:
            cmd = [
                sys.executable,
                os.path.join(TOOLS_DIR, "gpt_tool.py"),
                "dump",
                "--image",
                ip,
                "--name",
                name,
                "--out",
                out_path,
                "--progress",
                "--speed-mode",
                self._selected_speed_mode(),
            ]
            rc = self._run_cmd_with_progress(cmd, timeout_sec=180)
            if self._task_aborted:
                self.append_log(self._t("导出任务已被用户中止。", "Export task aborted by user."))
                self._set_image_partition_read_status(name, self._t("已中止", "Aborted"))
                return
            if rc != 0:
                self._set_status("failed")
                self._set_image_partition_read_status(name, self._t("失败", "Failed"))
                raise RuntimeError(self._t(f"导出命令失败，exit_code={rc}", f"Export command failed, exit_code={rc}"))
            if (not os.path.exists(out_path)) or os.path.getsize(out_path) <= 0:
                self._set_status("failed")
                self._set_image_partition_read_status(name, self._t("失败", "Failed"))
                raise RuntimeError(self._t("导出完成但文件无效（不存在或大小为0）", "Export finished but output file is invalid (missing or zero size)"))
            self.append_log(
                self._t(
                    f"导出完成：{out_path}  大小={fmt_size(os.path.getsize(out_path))}",
                    f"Export completed: {out_path}  size={fmt_size(os.path.getsize(out_path))}",
                )
            )
            self._set_image_partition_read_status(name, self._t("成功", "Success"))
            self.progress.setValue(100)
            self._set_status("success")
            img_src = self._current_image_abs_path()
            self._file_graph_record(
                out_path,
                related_path=img_src if img_src and os.path.isfile(img_src) else None,
                file_relation=LINK_EXTRACTED if img_src and os.path.isfile(img_src) else None,
                note=f"镜像提取 {name}",
                use_device=False,
            )
            self._present_io_done_dialog(
                title_zh="导出完成",
                title_en="Export completed",
                body_zh=f"分区 {name} 已从镜像导出到：\n{out_path}\n大小：{fmt_size(os.path.getsize(out_path))}",
                body_en=f"Partition {name} exported from image to:\n{out_path}\nSize: {fmt_size(os.path.getsize(out_path))}",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=out_path,
            )
        except Exception as e:
            self.append_log(self._t(f"导出失败：{e}", f"Export failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("导出失败", "Export Failed"), str(e))
        finally:
            self._set_enabled_by_license(self.btn_img_dump, True, LICENSE_FEATURE_IMAGE_PARTITION_READ)

    @QtCore.Slot()
    def on_image_dump_partitions_batch(self) -> None:
        if not self._ensure_feature_or_warn(
            LICENSE_FEATURE_IMAGE_PARTITION_READ,
            self._t("批量导出", "Batch export"),
            "Batch export",
            extra_feature=LICENSE_FEATURE_IMAGE_BATCH_EXPORT,
        ):
            return
        ip = self._current_image_abs_path()
        names = self.checked_image_partition_names()
        if (not ip) or (not os.path.isfile(ip)) or not names:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("提示", "Notice"),
                self._t("请先勾选至少一个分区。", "Please check at least one partition first."),
            )
            return
        out_dir = QtWidgets.QFileDialog.getExistingDirectory(
            self,
            self._t("选择批量导出目录", "Select Batch Export Folder"),
            self._partition_io_dir(),
        )
        if not out_dir:
            return
        planned: Dict[str, str] = {}
        existing: List[str] = []
        for nm in names:
            fp = os.path.join(out_dir, f"{nm}.bin")
            planned[nm] = fp
            if os.path.exists(fp):
                existing.append(fp)
        if existing:
            msg = self._t(
                f"目标目录存在 {len(existing)} 个同名文件。\n\n选择“是”=覆盖原文件\n选择“否”=自动重命名（_dupN）\n选择“取消”=停止本次批量导出",
                f"{len(existing)} target file(s) already exist.\n\nYes = overwrite\nNo = auto rename (_dupN)\nCancel = abort batch export",
            )
            ans = QtWidgets.QMessageBox.question(
                self,
                self._t("检测到同名文件", "Existing Files Detected"),
                msg,
                QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No | QtWidgets.QMessageBox.Cancel,
                QtWidgets.QMessageBox.No,
            )
            if ans == QtWidgets.QMessageBox.Cancel:
                return
            if ans == QtWidgets.QMessageBox.No:
                for nm in list(planned.keys()):
                    planned[nm] = self._build_nonconflict_path(planned[nm])

        self._begin_processing_hint(
            f"[镜像] 批量导出准备中，共 {len(names)} 个分区…",
            f"[Image] Preparing batch export, {len(names)} partition(s)...",
        )
        self._reset_progress()
        self._set_enabled_by_license(
            self.btn_img_dump_batch,
            False,
            LICENSE_FEATURE_IMAGE_PARTITION_READ,
            extra_feature=LICENSE_FEATURE_IMAGE_BATCH_EXPORT,
        )
        batch_t0 = time.time()
        try:
            total = len(names)
            for idx, nm in enumerate(names, 1):
                out_path = planned[nm]
                self.append_log(self._t(f"[{idx}/{total}] 导出分区 {nm} -> {out_path}", f"[{idx}/{total}] Export partition {nm} -> {out_path}"))
                cmd = [
                    sys.executable,
                    os.path.join(TOOLS_DIR, "gpt_tool.py"),
                    "dump",
                    "--image",
                    ip,
                    "--name",
                    nm,
                    "--out",
                    out_path,
                    "--progress",
                    "--speed-mode",
                    self._selected_speed_mode(),
                ]
                rc = self._run_cmd_with_progress(cmd, timeout_sec=3600)
                if self._task_aborted:
                    self.append_log(self._t("批量导出已被用户中止。", "Batch export aborted by user."))
                    self._set_image_partition_read_status(nm, self._t("已中止", "Aborted"))
                    return
                if rc != 0:
                    self._set_status("failed")
                    self._set_image_partition_read_status(nm, self._t("失败", "Failed"))
                    raise RuntimeError(self._t(f"导出分区 {nm} 失败，exit_code={rc}", f"Export partition {nm} failed, exit_code={rc}"))
                if (not os.path.exists(out_path)) or os.path.getsize(out_path) <= 0:
                    self._set_status("failed")
                    self._set_image_partition_read_status(nm, self._t("失败", "Failed"))
                    raise RuntimeError(self._t(f"导出分区 {nm} 后文件无效。", f"Exported file for {nm} is invalid."))
                self._set_image_partition_read_status(nm, self._t("成功", "Success"))
                self._file_graph_record(
                    out_path,
                    related_path=ip if os.path.isfile(ip) else None,
                    file_relation=LINK_EXTRACTED if os.path.isfile(ip) else None,
                    note=f"镜像批量提取 {nm}",
                    use_device=False,
                )
            self.progress.setValue(100)
            self._set_status("success")
            self.append_log(self._t(f"批量导出完成，共 {total} 个分区。", f"Batch export completed, total {total} partition(s)."))
            self._present_io_done_dialog(
                title_zh="批量导出完成",
                title_en="Batch export completed",
                body_zh=f"已从镜像导出 {total} 个分区到：\n{out_dir}",
                body_en=f"Exported {total} partition(s) from image to:\n{out_dir}",
                elapsed_sec=max(0.0, time.time() - batch_t0),
                open_path=out_dir,
            )
        except Exception as e:
            self._set_status("failed")
            self.append_log(self._t(f"批量导出失败：{e}", f"Batch export failed: {e}"))
            QtWidgets.QMessageBox.critical(self, self._t("批量导出失败", "Batch Export Failed"), str(e))
        finally:
            self._set_enabled_by_license(
                self.btn_img_dump_batch,
                True,
                LICENSE_FEATURE_IMAGE_PARTITION_READ,
                extra_feature=LICENSE_FEATURE_IMAGE_BATCH_EXPORT,
            )

    @QtCore.Slot()
    def on_image_backup_and_write(self) -> None:
        if not self._ensure_feature_or_warn(
            LICENSE_FEATURE_IMAGE_PARTITION_WRITE,
            self._t("备份并写入", "Backup and write"),
            "Backup and write",
        ):
            return
        ip0 = self._current_image_abs_path()
        name = self.selected_image_partition_name()
        if (not ip0) or (not os.path.isfile(ip0)) or not name:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择一个分区行。", "Please select a partition row first."))
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("备份并写入（镜像）", "Backup and Write (Image)"))
        form = QtWidgets.QFormLayout(dlg)

        part = self._get_image_partition_by_name(name)
        part_size = int((part or {}).get("size_bytes", 0))
        lb_part = QtWidgets.QLabel(
            f"{name}  ({fmt_size(part_size)} / {part_size} bytes)" if part_size > 0 else name
        )
        form.addRow(self._t("当前分区：", "Current Partition:"), lb_part)

        le_in = QtWidgets.QLineEdit()
        btn_pick = QtWidgets.QPushButton(self._t("选择文件", "Choose File"))
        row = QtWidgets.QHBoxLayout()
        row.addWidget(le_in, 1)
        row.addWidget(btn_pick)
        form.addRow(self._t("输入文件：", "Input File:"), row)
        lb_file_size = QtWidgets.QLabel(self._t("未选择文件", "No file selected"))
        form.addRow(self._t("文件大小：", "File Size:"), lb_file_size)

        cb_full = QtWidgets.QCheckBox(self._t("整分区写入（默认）", "Full Partition Write (default)"))
        cb_full.setChecked(True)
        form.addRow(self._t("模式：", "Mode:"), cb_full)

        cb_at_end = QtWidgets.QCheckBox(self._t("写到分区末尾", "Write to partition end"))
        cb_at_end.setChecked(False)
        form.addRow(self._t("定位：", "Position:"), cb_at_end)

        le_size = QtWidgets.QLineEdit(str(part_size if part_size > 0 else 512))
        form.addRow(self._t("size(字节)：", "size(bytes):"), le_size)

        cb_verify = QtWidgets.QCheckBox(self._t("写后校验（SHA256）", "Verify after write (SHA256)"))
        cb_verify.setChecked(True)
        form.addRow(self._t("校验：", "Verify:"), cb_verify)

        cb_dry = QtWidgets.QCheckBox(self._t("dry-run（只预演，不写盘）", "dry-run (preview only)"))
        cb_dry.setChecked(True)
        form.addRow(self._t("安全：", "Safety:"), cb_dry)
        lb_backup = QtWidgets.QLabel("")
        form.addRow(self._t("备份文件：", "Backup File:"), lb_backup)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(btns)

        def sync_mode():
            full = cb_full.isChecked()
            cb_at_end.setEnabled(not full)
            le_size.setEnabled(not full)
            if full and part_size > 0:
                le_size.setText(str(part_size))
            update_backup_path_label()

        def update_file_size_label():
            pth = le_in.text().strip()
            if pth and os.path.exists(pth):
                sz = os.path.getsize(pth)
                lb_file_size.setText(f"{fmt_size(sz)} / {sz} bytes")
            else:
                lb_file_size.setText(self._t("未选择文件", "No file selected"))

        def build_backup_path() -> str:
            ts = datetime.now().strftime("%Y%m%d_%H%M%S")
            base = self._backup_dir()
            os.makedirs(base, exist_ok=True)
            return os.path.join(base, f"img_{name}_{ts}.bin")

        def update_backup_path_label():
            lb_backup.setText(build_backup_path())

        cb_full.toggled.connect(sync_mode)
        le_in.textChanged.connect(update_file_size_label)
        sync_mode()
        update_backup_path_label()

        def pick():
            pth, _ = QtWidgets.QFileDialog.getOpenFileName(
                self, self._t("选择写入文件", "Select Input File"), self._partition_io_dir(), "All (*.*)"
            )
            if pth:
                le_in.setText(pth)
                update_file_size_label()

        btn_pick.clicked.connect(pick)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)

        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return

        in_path = le_in.text().strip()
        if not in_path or not os.path.exists(in_path):
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("输入文件不存在。", "Input file does not exist."))
            return

        size = le_size.text().strip()
        if not size:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请填写 size。", "Please input size."))
            return

        if cb_full.isChecked() and part_size > 0:
            in_size = os.path.getsize(in_path)
            if in_size != part_size:
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("文件大小不匹配", "File Size Mismatch"),
                    self._t(
                        f"整分区写入要求输入文件大小与分区大小一致。\n"
                        f"分区大小: {part_size} bytes ({fmt_size(part_size)})\n"
                        f"文件大小: {in_size} bytes ({fmt_size(in_size)})",
                        f"Full partition write requires input file size equal to partition size.\n"
                        f"Partition: {part_size} bytes ({fmt_size(part_size)})\n"
                        f"File: {in_size} bytes ({fmt_size(in_size)})",
                    ),
                )
                return

        img_media = ip0
        if not cb_dry.isChecked():
            wt = self._image_resolve_write_target(True)
            if wt is None:
                return
            img_media = wt

        backup_out = build_backup_path()
        cmd_backup = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "dump",
            "--image",
            img_media,
            "--name",
            name,
            "--out",
            backup_out,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        cmd_write = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "write",
            "--image",
            img_media,
            "--name",
            name,
            "--size",
            size,
            "--in",
            in_path,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        if (not cb_full.isChecked()) and cb_at_end.isChecked():
            cmd_write.append("--at-end")
        if cb_verify.isChecked():
            cmd_write.append("--verify")
        if cb_dry.isChecked():
            cmd_write.append("--dry-run")
        else:
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("危险操作确认", "Dangerous Operation Confirmation"),
                    self._t(
                        f"即将对镜像文件执行“备份并写入”。\n"
                        f"镜像：{img_media}\n分区：{name}\n"
                        f"备份文件将保存为：\n{backup_out}\n\n确认继续？",
                        f"Backup-and-write will run on image file.\n"
                        f"Image: {img_media}\nPartition: {name}\n"
                        f"Backup file:\n{backup_out}\n\nContinue?",
                    ),
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return
            cmd_write.append("--i-know-what-im-doing")

        self.append_log(self._t("执行备份：", "Run backup:") + " " + " ".join(cmd_backup))
        self.append_log(self._t("执行写入：", "Run write:") + " " + " ".join(cmd_write))
        self._reset_progress()

        try:
            rc = self._run_cmd_with_progress(cmd_backup, timeout_sec=3600)
            if self._task_aborted:
                self.append_log(self._t("备份并写入已被用户中止（备份阶段）。", "Backup-and-write aborted by user (backup stage)."))
                return
            self.append_log(self._t(f"备份完成，exit_code={rc}", f"Backup completed, exit_code={rc}"))
            if rc != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"备份失败，exit_code={rc}", f"Backup failed, exit_code={rc}"))
            if (not os.path.exists(backup_out)) or os.path.getsize(backup_out) <= 0:
                self._set_status("failed")
                raise RuntimeError(self._t("备份文件无效（不存在或大小为0）", "Backup file is invalid (missing or zero size)"))
            self.append_log(
                self._t(
                    f"备份文件：{backup_out}  大小={fmt_size(os.path.getsize(backup_out))}",
                    f"Backup file: {backup_out}  size={fmt_size(os.path.getsize(backup_out))}",
                )
            )
            related = os.path.join(self._partition_io_dir(), f"{name}.bin")
            self._file_graph_record(
                backup_out,
                related_path=related if os.path.isfile(related) else None,
                file_relation=LINK_BACKUP if os.path.isfile(related) else None,
                note=f"镜像写前备份 {name}",
                use_device=False,
            )

            rc2 = self._run_cmd_with_progress(cmd_write, timeout_sec=3600)
            if self._task_aborted:
                self.append_log(self._t("备份并写入已被用户中止（写入阶段）。", "Backup-and-write aborted by user (write stage)."))
                return
            self.append_log(self._t(f"写入完成，exit_code={rc2}", f"Write completed, exit_code={rc2}"))
            if rc2 != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"写入失败，exit_code={rc2}", f"Write failed, exit_code={rc2}"))
            self.progress.setValue(100)
            self._set_status("success")
            if not cb_dry.isChecked():
                self._image_dirty = True
            self._present_io_done_dialog(
                title_zh="备份并写入完成",
                title_en="Backup and write completed",
                body_zh=f"镜像分区 {name} 已完成备份并写入。",
                body_en=f"Image partition {name}: backup and write finished.",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=None,
            )
        except Exception as e:
            self.append_log(self._t(f"执行失败：{e}", f"Execution failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("执行失败", "Execution Failed"), str(e))

    @QtCore.Slot()
    def on_image_batch_write_partitions(self) -> None:
        if not self._ensure_feature_or_warn(
            LICENSE_FEATURE_IMAGE_BATCH_WRITE,
            self._t("批量写入", "Batch write"),
            "Batch write",
        ):
            return
        ip0 = self._current_image_abs_path()
        names = self.checked_image_partition_names()
        if (not ip0) or (not os.path.isfile(ip0)) or not names:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("提示", "Notice"),
                self._t("请先勾选至少一个分区。", "Please check at least one partition first."),
            )
            return

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t("批量写入分区（镜像）", "Batch Write Partitions (Image)"))
        form = QtWidgets.QFormLayout(dlg)
        lb_sel = QtWidgets.QLabel(", ".join(names))
        form.addRow(self._t("选中分区：", "Selected Partitions:"), lb_sel)

        le_files = QtWidgets.QLineEdit()
        le_files.setReadOnly(True)
        btn_pick = QtWidgets.QPushButton(self._t("加载多个文件", "Load Multiple Files"))
        row_files = QtWidgets.QHBoxLayout()
        row_files.addWidget(le_files, 1)
        row_files.addWidget(btn_pick)
        form.addRow(self._t("输入文件：", "Input Files:"), row_files)

        cb_backup = QtWidgets.QCheckBox(self._t("写入前自动备份每个分区", "Backup each partition before write"))
        cb_backup.setChecked(True)
        cb_verify = QtWidgets.QCheckBox(self._t("写后校验（SHA256）", "Verify after write (SHA256)"))
        cb_verify.setChecked(True)
        cb_dry = QtWidgets.QCheckBox(self._t("dry-run（只预演，不写盘）", "dry-run (preview only)"))
        cb_dry.setChecked(True)
        form.addRow(self._t("备份：", "Backup:"), cb_backup)
        form.addRow(self._t("校验：", "Verify:"), cb_verify)
        form.addRow(self._t("安全：", "Safety:"), cb_dry)

        btns = QtWidgets.QDialogButtonBox(QtWidgets.QDialogButtonBox.Ok | QtWidgets.QDialogButtonBox.Cancel)
        form.addRow(btns)
        btns.accepted.connect(dlg.accept)
        btns.rejected.connect(dlg.reject)
        btn_ok = btns.button(QtWidgets.QDialogButtonBox.Ok)
        if btn_ok is not None:
            btn_ok.setEnabled(False)

        selected_files: List[str] = []
        preview = QtWidgets.QTableWidget(0, 5)
        preview.setHorizontalHeaderLabels(
            [
                self._t("分区", "Partition"),
                self._t("文件", "File"),
                self._t("分区大小", "Partition Size"),
                self._t("文件大小", "File Size"),
                self._t("状态", "Status"),
            ]
        )
        preview.horizontalHeader().setStretchLastSection(True)
        preview.setEditTriggers(QtWidgets.QAbstractItemView.NoEditTriggers)
        preview.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectRows)
        preview.setMinimumHeight(180)
        form.addRow(self._t("写入预览：", "Write Preview:"), preview)
        btn_export_csv = QtWidgets.QPushButton(self._t("导出映射清单(CSV)", "Export Mapping List (CSV)"))
        form.addRow("", btn_export_csv)

        def _rebuild_preview() -> tuple[List[tuple[str, str, int]], List[str], List[str]]:
            file_map: Dict[str, str] = {}
            for fp in selected_files:
                stem = os.path.splitext(os.path.basename(fp))[0]
                file_map[stem.lower()] = fp
            for nm in names:
                r0 = self._row_by_image_partition_name(nm)
                if r0 >= 0:
                    itp = self.image_table.item(r0, self.COL_FILE_PATH)
                    p0 = (itp.text().strip() if itp else "")
                    if p0:
                        file_map[nm.lower()] = p0
            plans: List[tuple[str, str, int]] = []
            missing: List[str] = []
            mismatch: List[str] = []
            preview.setRowCount(0)
            for name in names:
                part = self._get_image_partition_by_name(name)
                part_size = int((part or {}).get("size_bytes", 0))
                fp = file_map.get(name.lower())
                fsz = -1
                status = self._t("缺少文件", "Missing file")
                if fp and os.path.exists(fp):
                    fsz = os.path.getsize(fp)
                    if fsz == part_size:
                        status = self._t("通过", "OK")
                        plans.append((name, fp, part_size))
                    else:
                        status = self._t("大小不匹配", "Size mismatch")
                        mismatch.append(name)
                else:
                    missing.append(name)
                r = preview.rowCount()
                preview.insertRow(r)
                preview.setItem(r, 0, QtWidgets.QTableWidgetItem(name))
                preview.setItem(r, 1, QtWidgets.QTableWidgetItem(fp or "-"))
                preview.setItem(r, 2, QtWidgets.QTableWidgetItem(f"{part_size} ({fmt_size(part_size)})"))
                preview.setItem(r, 3, QtWidgets.QTableWidgetItem("-" if fsz < 0 else f"{fsz} ({fmt_size(fsz)})"))
                status_item = QtWidgets.QTableWidgetItem(status)
                if status == self._t("通过", "OK"):
                    status_item.setForeground(QtGui.QColor("#2d8a34"))
                elif status == self._t("大小不匹配", "Size mismatch"):
                    status_item.setForeground(QtGui.QColor("#cc3b3b"))
                else:
                    status_item.setForeground(QtGui.QColor("#c27b00"))
                preview.setItem(r, 4, status_item)
            if btn_ok is not None:
                btn_ok.setEnabled(len(plans) > 0 and not missing and not mismatch)
            return plans, missing, mismatch

        def _export_preview_csv():
            if preview.rowCount() <= 0:
                QtWidgets.QMessageBox.warning(
                    self,
                    self._t("提示", "Notice"),
                    self._t("当前没有可导出的预览数据。", "No preview data to export."),
                )
                return
            default_name = f"batch_write_mapping_{datetime.now().strftime('%Y%m%d_%H%M%S')}.csv"
            default_path = os.path.join(self._partition_io_dir(), default_name)
            out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
                self,
                self._t("导出映射清单", "Export Mapping List"),
                default_path,
                "CSV (*.csv);;All (*.*)",
            )
            if not out_path:
                return
            try:
                lines = [
                    "partition,file,partition_size,file_size,status",
                ]
                for r in range(preview.rowCount()):
                    vals = []
                    for c in range(5):
                        it = preview.item(r, c)
                        txt = (it.text() if it else "").replace('"', '""')
                        vals.append(f"\"{txt}\"")
                    lines.append(",".join(vals))
                os.makedirs(os.path.dirname(out_path) or self._partition_io_dir(), exist_ok=True)
                with open(out_path, "w", encoding="utf-8-sig") as f:
                    f.write("\n".join(lines) + "\n")
                self.append_log(self._t(f"映射清单已导出：{out_path}", f"Mapping list exported: {out_path}"))
            except Exception as e:
                QtWidgets.QMessageBox.critical(
                    self,
                    self._t("导出失败", "Export Failed"),
                    str(e),
                )

        def pick_files():
            nonlocal selected_files
            files, _ = QtWidgets.QFileDialog.getOpenFileNames(
                self,
                self._t("选择多个写入文件", "Select Multiple Input Files"),
                self._partition_io_dir(),
                "BIN (*.bin);;All (*.*)",
            )
            if files:
                selected_files = files
                le_files.setText(self._t(f"已加载 {len(files)} 个文件", f"{len(files)} file(s) loaded"))
                _rebuild_preview()

        btn_pick.clicked.connect(pick_files)
        btn_export_csv.clicked.connect(_export_preview_csv)
        _rebuild_preview()

        if dlg.exec() != QtWidgets.QDialog.Accepted:
            return
        plans, missing, mismatch = _rebuild_preview()
        if not plans or missing or mismatch:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("预览校验未通过", "Preview Validation Failed"),
                self._t(
                    "请先在预览表中修复所有“缺少文件/大小不匹配”项后再执行。",
                    "Please fix all 'Missing file/Size mismatch' rows in preview before execution.",
                ),
            )
            return

        img_media = ip0
        if not cb_dry.isChecked():
            wt = self._image_resolve_write_target(True)
            if wt is None:
                return
            img_media = wt

        if (not cb_dry.isChecked()) and (
            QtWidgets.QMessageBox.question(
                self,
                self._t("危险操作确认", "Dangerous Operation Confirmation"),
                self._t(
                    f"即将向镜像批量写入 {len(plans)} 个分区。\n镜像：{img_media}\n\n确认继续？",
                    f"About to batch write {len(plans)} partition(s) to image.\nImage: {img_media}\n\nContinue?",
                ),
            )
            != QtWidgets.QMessageBox.Yes
        ):
            return

        self._begin_processing_hint(
            f"[镜像] 批量写入准备中，共 {len(plans)} 个分区…",
            f"[Image] Preparing batch write, {len(plans)} partition(s)...",
        )
        self._reset_progress()
        self.btn_img_batch_write.setEnabled(False)
        try:
            total = len(plans)
            for idx, (name, fp, part_size) in enumerate(plans, 1):
                self.append_log(self._t(f"[{idx}/{total}] 批量写入分区 {name} <- {fp}", f"[{idx}/{total}] Batch write {name} <- {fp}"))
                self._set_image_partition_file_path(name, fp)
                if cb_backup.isChecked():
                    backup_out = os.path.join(self._backup_dir(), f"img_{name}_{datetime.now().strftime('%Y%m%d_%H%M%S')}.bin")
                    cmd_backup = [
                        sys.executable,
                        os.path.join(TOOLS_DIR, "gpt_tool.py"),
                        "dump",
                        "--image",
                        img_media,
                        "--name",
                        name,
                        "--out",
                        backup_out,
                        "--progress",
                        "--speed-mode",
                        self._selected_speed_mode(),
                    ]
                    rc_b = self._run_cmd_with_progress(cmd_backup, timeout_sec=3600)
                    if self._task_aborted:
                        self.append_log(self._t("批量写入已被用户中止。", "Batch write aborted by user."))
                        self._set_image_partition_write_status(name, self._t("已中止", "Aborted"))
                        return
                    if rc_b != 0:
                        self._set_image_partition_write_status(name, self._t("失败", "Failed"))
                        raise RuntimeError(self._t(f"备份分区 {name} 失败，exit_code={rc_b}", f"Backup {name} failed, exit_code={rc_b}"))
                    self._file_graph_record(
                        backup_out,
                        related_path=fp if os.path.isfile(fp) else None,
                        file_relation=LINK_BACKUP if os.path.isfile(fp) else None,
                        note=f"镜像批量写前备份 {name}",
                        use_device=False,
                    )

                cmd_write = [
                    sys.executable,
                    os.path.join(TOOLS_DIR, "gpt_tool.py"),
                    "write",
                    "--image",
                    img_media,
                    "--name",
                    name,
                    "--size",
                    str(part_size),
                    "--in",
                    fp,
                    "--progress",
                    "--speed-mode",
                    self._selected_speed_mode(),
                ]
                if cb_verify.isChecked():
                    cmd_write.append("--verify")
                if cb_dry.isChecked():
                    cmd_write.append("--dry-run")
                else:
                    cmd_write.append("--i-know-what-im-doing")
                rc_w = self._run_cmd_with_progress(cmd_write, timeout_sec=3600)
                if self._task_aborted:
                    self.append_log(self._t("批量写入已被用户中止。", "Batch write aborted by user."))
                    self._set_image_partition_write_status(name, self._t("已中止", "Aborted"))
                    return
                if rc_w != 0:
                    self._set_image_partition_write_status(name, self._t("失败", "Failed"))
                    raise RuntimeError(self._t(f"写入分区 {name} 失败，exit_code={rc_w}", f"Write {name} failed, exit_code={rc_w}"))
                self._set_image_partition_write_status(name, self._t("成功", "Success"))

            self.progress.setValue(100)
            self._set_status("success")
            self.append_log(self._t(f"批量写入完成，共 {total} 个分区。", f"Batch write completed, total {total} partition(s)."))
            if not cb_dry.isChecked():
                self._image_dirty = True
            self._present_io_done_dialog(
                title_zh="批量写入完成",
                title_en="Batch write completed",
                body_zh=f"已完成镜像上 {total} 个分区的写入。",
                body_en=f"Finished writing {total} partition(s) on the image.",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=None,
            )
        except Exception as e:
            self._set_status("failed")
            self.append_log(self._t(f"批量写入失败：{e}", f"Batch write failed: {e}"))
            QtWidgets.QMessageBox.critical(self, self._t("批量写入失败", "Batch Write Failed"), str(e))
        finally:
            self._set_enabled_by_license(self.btn_img_batch_write, True, LICENSE_FEATURE_IMAGE_BATCH_WRITE)

    @QtCore.Slot()
    def on_image_restore_from_backup(self) -> None:
        if not self._ensure_feature_or_warn(
            LICENSE_FEATURE_IMAGE_PARTITION_WRITE,
            self._t("从备份恢复", "Restore from backup"),
            "Restore from backup",
        ):
            return
        ip0 = self._current_image_abs_path()
        name = self.selected_image_partition_name()
        if (not ip0) or (not os.path.isfile(ip0)) or not name:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择一个分区行。", "Please select a partition row first."))
            return

        part = self._get_image_partition_by_name(name)
        part_size = int((part or {}).get("size_bytes", 0))
        backup_path, _ = QtWidgets.QFileDialog.getOpenFileName(
            self,
            self._t("选择备份文件进行恢复", "Select Backup File to Restore"),
            self._backup_dir(),
            "BIN (*.bin);;All (*.*)",
        )
        if not backup_path:
            return
        if not os.path.exists(backup_path):
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("备份文件不存在。", "Backup file does not exist."))
            return
        backup_size = os.path.getsize(backup_path)
        if part_size > 0 and backup_size != part_size:
            QtWidgets.QMessageBox.warning(
                self,
                self._t("备份文件大小不匹配", "Backup Size Mismatch"),
                self._t(
                    f"恢复要求备份文件大小与当前分区一致。\n"
                    f"当前分区: {name} ({fmt_size(part_size)} / {part_size} bytes)\n"
                    f"备份文件: {backup_path} ({fmt_size(backup_size)} / {backup_size} bytes)",
                    f"Restore requires backup file size to match current partition.\n"
                    f"Partition: {name} ({fmt_size(part_size)} / {part_size} bytes)\n"
                    f"Backup: {backup_path} ({fmt_size(backup_size)} / {backup_size} bytes)",
                ),
            )
            return

        verify = QtWidgets.QMessageBox.question(
            self,
            self._t("是否开启校验", "Enable Verify"),
            self._t("恢复后是否执行 SHA256 回读校验？（更慢但更安全）", "Run SHA256 readback verify after restore? (slower but safer)"),
        )
        use_verify = verify == QtWidgets.QMessageBox.Yes

        dry = QtWidgets.QMessageBox.question(
            self,
            self._t("dry-run 预演", "dry-run Preview"),
            self._t("是否先 dry-run 预演（不写盘）？", "Run dry-run first (no disk write)?"),
        )
        dry_run = dry == QtWidgets.QMessageBox.Yes

        img_media = ip0
        if not dry_run:
            wt = self._image_resolve_write_target(True)
            if wt is None:
                return
            img_media = wt

        cmd = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "write",
            "--image",
            img_media,
            "--name",
            name,
            "--size",
            str(part_size),
            "--in",
            backup_path,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        if use_verify:
            cmd.append("--verify")
        if dry_run:
            cmd.append("--dry-run")
        else:
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("危险操作确认", "Dangerous Operation Confirmation"),
                    self._t(
                        f"即将把备份恢复到镜像分区 {name}。\n镜像：{img_media}\n\n文件：{backup_path}\n\n确认继续？",
                        f"Backup will be restored to partition {name} on image.\nImage: {img_media}\n\nFile: {backup_path}\n\nContinue?",
                    ),
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return
            cmd.append("--i-know-what-im-doing")

        self.append_log(self._t("执行恢复：", "Run restore:") + " " + " ".join(cmd))
        self._reset_progress()
        try:
            rc = self._run_cmd_with_progress(cmd, timeout_sec=3600)
            if self._task_aborted:
                self.append_log(self._t("恢复任务已被用户中止。", "Restore task aborted by user."))
                return
            self.append_log(self._t(f"恢复完成，exit_code={rc}", f"Restore completed, exit_code={rc}"))
            if rc != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"恢复失败，exit_code={rc}", f"Restore failed, exit_code={rc}"))
            self.progress.setValue(100)
            self._set_status("success")
            if not dry_run:
                self._image_dirty = True
            self._present_io_done_dialog(
                title_zh="恢复完成",
                title_en="Restore completed",
                body_zh=f"镜像分区 {name} 已从备份恢复。",
                body_en=f"Image partition {name} restored from backup.",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=None,
            )
        except Exception as e:
            self.append_log(self._t(f"恢复失败：{e}", f"Restore failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("恢复失败", "Restore Failed"), str(e))

    @QtCore.Slot()
    def on_mem_browse(self):
        p, _ = QtWidgets.QFileDialog.getOpenFileName(
            self, self._t("选择文件", "Select File"), self._memory_io_dir(), "BIN (*.bin);;All (*.*)"
        )
        if p:
            self.le_mem_file.setText(p)

    def _handle_progress_stdout_line(self, ln: str) -> None:
        if not ln:
            return
        if self._update_stage_from_line(ln):
            return
        self._update_auto_bench_from_line(ln)
        self._update_progress_from_line(ln)
        if (
            (not ln.startswith("PROGRESS "))
            and (not ln.startswith("AUTO_BENCH "))
            and (not ln.startswith("STAGE "))
        ):
            self.append_log(ln)

    def _present_io_done_dialog(
        self,
        *,
        title_zh: str,
        title_en: str,
        body_zh: str,
        body_en: str,
        elapsed_sec: float,
        open_path: Optional[str] = None,
    ) -> None:
        """Card-style completion dialog: duration + optional open-folder action."""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._t(title_zh, title_en))
        dlg.setMinimumWidth(420)
        outer = QtWidgets.QVBoxLayout(dlg)
        outer.setContentsMargins(16, 16, 16, 16)
        outer.setSpacing(12)

        card = QtWidgets.QFrame()
        card.setObjectName("contentCard")
        card_lay = QtWidgets.QVBoxLayout(card)
        card_lay.setContentsMargins(16, 16, 16, 16)
        card_lay.setSpacing(8)

        lb_title = QtWidgets.QLabel(self._t(title_zh, title_en))
        lb_title.setObjectName("cardTitle")
        lb_title.setStyleSheet("font-size:16px; font-weight:700; color:#111827;")
        lb_body = QtWidgets.QLabel(self._t(body_zh, body_en))
        lb_body.setObjectName("cardSubtitle")
        lb_body.setWordWrap(True)
        lb_body.setStyleSheet("color:#374151;")
        lb_elapsed = QtWidgets.QLabel(
            self._t(f"用时：{self._fmt_duration(elapsed_sec)}", f"Elapsed: {self._fmt_duration(elapsed_sec)}")
        )
        lb_elapsed.setStyleSheet("color:#2563EB; font-weight:600;")
        card_lay.addWidget(lb_title)
        card_lay.addWidget(lb_body)
        card_lay.addWidget(lb_elapsed)
        outer.addWidget(card)

        row = QtWidgets.QHBoxLayout()
        row.setSpacing(8)
        row.addStretch(1)
        btn_open = None
        folder = ""
        if open_path:
            folder = open_path if os.path.isdir(open_path) else os.path.dirname(os.path.abspath(open_path))
            if folder and os.path.isdir(folder):
                btn_open = QtWidgets.QPushButton(self._t("打开所在文件夹", "Open folder"))
                btn_open.setObjectName("primaryBtn")
                row.addWidget(btn_open)
        btn_ok = QtWidgets.QPushButton(self._t("完成", "Done"))
        btn_ok.setObjectName("ghostBtn" if btn_open is not None else "primaryBtn")
        row.addWidget(btn_ok)
        outer.addLayout(row)

        def _open_folder() -> None:
            if folder:
                QtGui.QDesktopServices.openUrl(QtCore.QUrl.fromLocalFile(folder))
            dlg.accept()

        btn_ok.clicked.connect(dlg.accept)
        if btn_open is not None:
            btn_open.clicked.connect(_open_folder)
        dlg.exec()

    def _run_cmd_with_progress(self, cmd: List[str], timeout_sec: int = 3600) -> int:
        self._reset_progress()
        self._begin_prepare_progress()
        self._abort_requested = False
        self._task_aborted = False
        self.btn_abort_task.setEnabled(True)
        self._set_status("running")
        t0 = time.time()
        try:
            if getattr(sys, "frozen", False) or sys.platform == "darwin":
                args = _strip_gpt_invocation(cmd)

                def _on_line(ln: str):
                    self._handle_progress_stdout_line(ln)

                rc, stderr_text = _run_gpt_tool_inline(args, line_cb=_on_line, timeout=timeout_sec)
                self.btn_abort_task.setEnabled(False)
                self._task_aborted = bool(self._abort_requested)
                if self._task_aborted:
                    self._set_status("aborted")
                if stderr_text:
                    for ln in stderr_text.splitlines():
                        self.append_log("[stderr] " + ln)
                return rc

            p = subprocess.Popen(
                cmd,
                text=True,
                stdout=subprocess.PIPE,
                stderr=subprocess.PIPE,
                errors="ignore",
                **_subprocess_kwargs(),
            )
            self._active_process = p
            assert p.stdout is not None
            for ln in p.stdout:
                ln = ln.rstrip("\r\n")
                if not ln:
                    continue
                self._handle_progress_stdout_line(ln)
                if self._abort_requested and p.poll() is None:
                    try:
                        p.terminate()
                    except Exception:
                        pass
            stderr_text = ""
            if p.stderr is not None:
                stderr_text = p.stderr.read()
            rc = p.wait(timeout=timeout_sec)
            self._active_process = None
            self.btn_abort_task.setEnabled(False)
            self._task_aborted = bool(self._abort_requested)
            if self._task_aborted:
                self._set_status("aborted")
            if stderr_text:
                for ln in stderr_text.splitlines():
                    self.append_log("[stderr] " + ln)
            return rc
        finally:
            self._last_task_elapsed_sec = max(0.0, time.time() - t0)
            self._ensure_determinate_progress()
            QtWidgets.QApplication.processEvents()

    @QtCore.Slot()
    def on_abort_task(self):
        reply = QtWidgets.QMessageBox.question(
            self,
            self._t("确认中止", "Confirm Abort"),
            self._t("确认要中止当前任务吗？\n中止后当前读写会停止，已写入的数据不会自动回滚。", "Abort current task?\nRead/Write will stop, written data will not auto-rollback."),
            QtWidgets.QMessageBox.Yes | QtWidgets.QMessageBox.No,
            QtWidgets.QMessageBox.No,
        )
        if reply != QtWidgets.QMessageBox.Yes:
            self.append_log(self._t("已取消中止操作。", "Abort action cancelled."))
            return
        self._abort_requested = True
        self._task_aborted = True
        helper_aborted = False
        if sys.platform == "darwin":
            try:
                from disk_backend import macos_priv as _macos_priv

                helper_aborted = bool(_macos_priv.abort_current())
            except Exception:
                helper_aborted = False
        p = self._active_process
        if p is None or p.poll() is not None:
            if helper_aborted:
                self.append_log(self._t("收到中止请求，正在尝试停止当前任务…", "Abort requested, trying to stop current task..."))
                self.append_log(self._t("任务已中止。", "Task aborted."))
                self._set_status("aborted")
                self.btn_abort_task.setEnabled(False)
                return
            self.append_log(self._t("当前没有可中止的任务。", "No running task to abort."))
            self.btn_abort_task.setEnabled(False)
            return
        self.append_log(self._t("收到中止请求，正在尝试停止当前任务…", "Abort requested, trying to stop current task..."))
        try:
            p.terminate()
            # give process a short grace period
            for _ in range(10):
                if p.poll() is not None:
                    break
                QtWidgets.QApplication.processEvents()
                time.sleep(0.1)
            if p.poll() is None:
                p.kill()
            self.append_log(self._t("任务已中止。", "Task aborted."))
            self._set_status("aborted")
        except Exception as e:
            self.append_log(self._t(f"中止任务失败：{e}", f"Abort task failed: {e}"))
            self._set_status("failed")
        finally:
            self.btn_abort_task.setEnabled(False)

    @QtCore.Slot()
    def on_mem_read(self):
        if not self._ensure_feature_or_warn("full_disk_read", "全盘读取", "Disk read"):
            return
        d = self.current_disk()
        if not d:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择磁盘。", "Please select a disk first."))
            return
        suggested = os.path.join(self._memory_io_dir(), f"PhysicalDrive{d.number}.bin")
        out_path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            self._t("保存全盘读取文件", "Save Disk Read File"),
            suggested,
            "BIN (*.bin);;All (*.*)",
        )
        if not out_path:
            return
        try:
            offset = int(self.le_mem_offset.text().strip(), 0)
            length = int(self.le_mem_length.text().strip(), 0)
        except Exception:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("起始地址/长度格式错误，请使用十进制或0x十六进制。", "Invalid offset/length format, use decimal or 0x hex."))
            return
        if offset < 0 or length <= 0:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("起始地址或长度无效。", "Invalid offset or length."))
            return
        vr = self._validate_full_disk_io(d, offset, length, mode="read", in_path=None)
        if not self._present_full_disk_io_validation(
            vr, title=self._t("全盘读取校验", "Full disk read checks")
        ):
            return
        self._set_task_stage("准备中：即将开始全盘读取…", "Preparing: starting full-disk read…", log=True)
        self.append_log(self._t(f"全盘读取: disk={d.number} off={fmt_hex(offset)} len={fmt_hex(length)} -> {out_path}", f"Disk read: disk={d.number} off={fmt_hex(offset)} len={fmt_hex(length)} -> {out_path}"))
        cmd = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "dump-range",
            "--disk",
            str(d.number),
            "--offset",
            str(offset),
            "--size",
            str(length),
            "--out",
            out_path,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        try:
            rc = self._run_cmd_with_progress(cmd, timeout_sec=3600 * 4)
            if self._task_aborted:
                self.append_log(self._t("全盘读取任务已被用户中止。", "Disk read task aborted by user."))
                return
            self.append_log(self._t(f"全盘读取完成，exit_code={rc}", f"Disk read completed, exit_code={rc}"))
            if rc != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"全盘读取失败，exit_code={rc}", f"Disk read failed, exit_code={rc}"))
            if (not os.path.exists(out_path)) or os.path.getsize(out_path) <= 0:
                self._set_status("failed")
                raise RuntimeError("读取输出文件无效（不存在或大小为0）")
            self.progress.setValue(100)
            self._set_status("success")
            self._file_graph_record(out_path, note="全盘读取")
            self._present_io_done_dialog(
                title_zh="全盘读取完成",
                title_en="Disk read completed",
                body_zh=f"已保存到：\n{out_path}\n大小：{fmt_size(os.path.getsize(out_path))}",
                body_en=f"Saved to:\n{out_path}\nSize: {fmt_size(os.path.getsize(out_path))}",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=out_path,
            )
        except Exception as e:
            self.append_log(self._t(f"全盘读取失败：{e}", f"Disk read failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("全盘读取失败", "Disk Read Failed"), str(e))

    @QtCore.Slot()
    def on_mem_write(self):
        if not self._ensure_feature_or_warn("full_disk_write", "全盘写入", "Disk write"):
            return
        d = self.current_disk()
        if not d:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择磁盘。", "Please select a disk first."))
            return
        in_path = self.le_mem_file.text().strip()
        if not in_path or not os.path.exists(in_path):
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("请先选择有效的写入文件。", "Please choose a valid input file first."))
            return
        try:
            offset = int(self.le_mem_offset.text().strip(), 0)
            length = int(self.le_mem_length.text().strip(), 0)
        except Exception:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("起始地址/长度格式错误，请使用十进制或0x十六进制。", "Invalid offset/length format, use decimal or 0x hex."))
            return
        if offset < 0 or length <= 0:
            QtWidgets.QMessageBox.warning(self, self._t("提示", "Notice"), self._t("起始地址或长度无效。", "Invalid offset or length."))
            return
        vr = self._validate_full_disk_io(
            d, offset, length, mode="write", in_path=in_path, align_sector_for_write=True
        )
        if not self._present_full_disk_io_validation(
            vr, title=self._t("全盘写入校验", "Full disk write checks"), for_write=True
        ):
            return
        cmd = [
            sys.executable,
            os.path.join(TOOLS_DIR, "gpt_tool.py"),
            "write",
            "--disk",
            str(d.number),
            "--offset",
            str(offset),
            "--size",
            str(length),
            "--in",
            in_path,
            "--progress",
            "--speed-mode",
            self._selected_speed_mode(),
        ]
        if self.cb_mem_verify.isChecked():
            cmd.append("--verify")
        if self.cb_mem_dry.isChecked():
            cmd.append("--dry-run")
        else:
            disk_label = _disk_display_label(d)
            if (
                QtWidgets.QMessageBox.question(
                    self,
                    self._t("危险操作确认", "Dangerous Operation Confirmation"),
                    self._t(
                        f"即将执行全盘写入。\n"
                        f"disk={disk_label}\n"
                        f"offset={fmt_hex(offset)}\n"
                        f"length={fmt_hex(length)} ({fmt_size(length)})\n"
                        f"file={in_path}\n\n确认继续？",
                        f"Disk write will run.\n"
                        f"disk={disk_label}\n"
                        f"offset={fmt_hex(offset)}\n"
                        f"length={fmt_hex(length)} ({fmt_size(length)})\n"
                        f"file={in_path}\n\nContinue?",
                    ),
                )
                != QtWidgets.QMessageBox.Yes
            ):
                return
            if not self._ensure_ready_for_disk_write(d, dry_run=False):
                return
            cmd.append("--i-know-what-im-doing")
        self._set_task_stage("准备中：即将开始全盘写入…", "Preparing: starting full-disk write…", log=True)
        self.append_log(self._t("全盘写入命令:", "Disk write command:") + " " + " ".join(cmd))
        try:
            rc = self._run_cmd_with_progress(cmd, timeout_sec=3600 * 4)
            if self._task_aborted:
                self.append_log(self._t("全盘写入任务已被用户中止。", "Disk write task aborted by user."))
                return
            self.append_log(self._t(f"全盘写入完成，exit_code={rc}", f"Disk write completed, exit_code={rc}"))
            if rc != 0:
                self._set_status("failed")
                raise RuntimeError(self._t(f"全盘写入失败，exit_code={rc}", f"Disk write failed, exit_code={rc}"))
            self.progress.setValue(100)
            self._set_status("success")
            self._present_io_done_dialog(
                title_zh="全盘写入完成",
                title_en="Disk write completed",
                body_zh=f"全盘写入已完成。\n目标：PhysicalDrive{d.number}\n源文件：{in_path}",
                body_en=f"Full-disk write finished.\nTarget: PhysicalDrive{d.number}\nSource: {in_path}",
                elapsed_sec=float(getattr(self, "_last_task_elapsed_sec", 0.0) or 0.0),
                open_path=None,
            )
        except Exception as e:
            self.append_log(self._t(f"全盘写入失败：{e}", f"Disk write failed: {e}"))
            self._set_status("failed")
            QtWidgets.QMessageBox.critical(self, self._t("全盘写入失败", "Disk Write Failed"), str(e))


def _acquire_app_mutex() -> Optional[int]:
    """Create a named Windows mutex so Inno Setup AppMutex can detect a running client.

    Does not enforce single-instance (multiple windows still allowed). Keep the returned
    handle alive for the process lifetime so the mutex stays signaled as present.
    """
    if sys.platform != "win32":
        return None
    try:
        handle = ctypes.windll.kernel32.CreateMutexW(None, False, APP_MUTEX_NAME)  # type: ignore[attr-defined]
        return int(handle) if handle else None
    except Exception:
        return None


def main():
    # Hold mutex handle on the function/module so GC does not CloseHandle early.
    global _APP_MUTEX_HANDLE  # noqa: PLW0603
    _APP_MUTEX_HANDLE = _acquire_app_mutex()

    if sys.platform == "darwin":
        # Frozen ad-hoc .app: Chromium sandbox often kills QtWebEngine at startup.
        os.environ.setdefault("QTWEBENGINE_DISABLE_SANDBOX", "1")
        os.environ.setdefault("QT_MAC_WANTS_LAYER", "1")
        # Intel Macs often blacklist GPU; file graph (vis-network canvas) then
        # software-rasters at Retina 2x and feels stuck. Merge, do not clobber.
        flags = os.environ.get("QTWEBENGINE_CHROMIUM_FLAGS", "").strip()
        for extra in ("--ignore-gpu-blocklist", "--enable-gpu-rasterization"):
            if extra not in flags:
                flags = (flags + " " + extra).strip()
        if flags:
            os.environ["QTWEBENGINE_CHROMIUM_FLAGS"] = flags
        # PyInstaller may leave QtWebEngineProcess / *.pak off Qt's default
        # search path; opening 应用商店 or 文件图谱 then QMessageLogger::fatal.
        try:
            from macos_webengine import prepare_env as _prepare_macos_webengine_env

            _prepare_macos_webengine_env(
                frozen=bool(getattr(sys, "frozen", False)),
                executable=sys.executable,
                meipass=getattr(sys, "_MEIPASS", None),
            )
        except Exception:
            traceback.print_exc()
    QtCore.QCoreApplication.setAttribute(
        QtCore.Qt.ApplicationAttribute.AA_ShareOpenGLContexts, True
    )

    app = QtWidgets.QApplication(sys.argv)
    if sys.platform == "darwin":
        def _shutdown_priv_session() -> None:
            try:
                from disk_backend import macos_priv as _macos_priv

                _macos_priv.shutdown_session()
            except Exception:
                pass

        app.aboutToQuit.connect(_shutdown_priv_session)
    apply_app_theme(app)
    install_tooltip_style(app)
    if os.path.exists(APP_ICON_PATH):
        app.setWindowIcon(QtGui.QIcon(APP_ICON_PATH))

    splash = SplashWindow(app_name=APP_NAME, app_version=APP_VERSION, icon_path=APP_ICON_PATH)
    attach_bubble_filter(splash)
    splash.show()
    app.processEvents()

    win = MainWindow()
    attach_bubble_filter(win)
    if os.path.exists(APP_ICON_PATH):
        win.setWindowIcon(QtGui.QIcon(APP_ICON_PATH))
    win.hide()

    boot = BootPipeline(splash, win, parent=win)

    def _on_boot_finished():
        win.show()
        win.raise_()
        win.activateWindow()
        splash.finish()

    boot.finished.connect(_on_boot_finished)
    boot.start()
    sys.exit(app.exec())


if __name__ == "__main__":
    main()

