# -*- mode: python ; coding: utf-8 -*-
"""PyInstaller spec for macOS .app (host arch: arm64 or x86_64)."""

from __future__ import annotations

import os
from pathlib import Path

from PyInstaller.utils.hooks import collect_data_files

# SPECPATH is the directory that contains this spec file (packaging/).
ROOT = Path(SPECPATH).resolve().parent
APP_NAME = os.environ.get("UAVRC_APP_NAME", "UAVRC EMMC UFS Tool")
BUNDLE_ID = os.environ.get("UAVRC_BUNDLE_ID", "cn.uosun.uavrc.desktop")
ICON_ICNS = os.environ.get("UAVRC_ICON_ICNS", "").strip()
MACOS_MIN = os.environ.get("UAVRC_MACOS_MIN", os.environ.get("MACOSX_DEPLOYMENT_TARGET", "13.0")).strip() or "13.0"
MAC_SKU = os.environ.get("UAVRC_MAC_SKU", "macos").strip().lower() or "macos"

datas = [
    (str(ROOT / "assets"), "assets"),
    (str(ROOT / "app" / "ui" / "app.qss"), "app/ui"),
    (str(ROOT / "app" / "ui" / "ui_tooltips.json"), "app/ui"),
    (str(ROOT / "app" / "file_graph" / "web"), "file_graph/web"),
    (str(ROOT / "app" / "web_platform" / "data"), "web_platform/data"),
    (str(ROOT / "app" / "web_platform" / "static"), "web_platform/static"),
    (str(ROOT / "app" / "addons_stub"), "app/addons_stub"),
    (str(ROOT / "tools" / "gpt_tool.py"), "tools"),
]
binaries: list = []
hiddenimports = [
    "platform_paths",
    "http_ssl",
    "desktop_updater",
    "desktop_addons",
    "disk_backend",
    "disk_backend.common",
    "disk_backend.macos",
    "disk_backend.macos_priv",
    "disk_backend.macos_helper_main",
    "macos_webengine",
    "file_graph",
    "file_graph.page",
    "file_graph.store",
    "file_graph.scanner",
    "cloud_sync",
    "cloud_sync.client",
    "cloud_sync.ops",
    "cloud_sync.profile",
    "cloud_sync.vault_manager",
    "cloud_sync.progress_dialog",
    "web_platform",
    "web_platform.app_management",
    "web_platform.host_bridge",
    "web_platform.allowlist",
    "ui.theme",
    "ui.busy_cursor",
    "ui.boot",
    "ui.splash",
    "ui.icons",
    "ui.tooltips",
    "ui.chat_components",
    "ui.chat_share",
    "ui.chat_view",
    "ui.cloud_picker",
    "ui.friends_page",
    "ui.messages_page",
    "ui.msg_api",
    "ui.my_shares",
    "ui.notify",
    "ui.peer_status",
    "ui.qt_dispatch",
    "ui.save_target",
    "ui.sse_client",
    "chat",
    "chat.history_service",
    "chat.local_store",
    "chat.send_service",
    "gpt_probe",
    "worker",
    "PySide6.QtWebEngineWidgets",
    "PySide6.QtWebEngineCore",
    "PySide6.QtWebChannel",
    "dissect.extfs",
    "certifi",
    "truststore",
]

# Do not collect_all(PySide6): it pulls Qt3D/Multimedia/etc. and inflates the
# bundle. Official PyInstaller hooks already collect WebEngine + QtQuick.
if MAC_SKU == "macos11":
    datas.append((str(ROOT / "packaging" / "macos11.marker"), "packaging"))

try:
    datas += collect_data_files("certifi")
except Exception:
    pass

block_cipher = None

a = Analysis(
    [str(ROOT / "app" / "main.py")],
    pathex=[str(ROOT / "app"), str(ROOT)],
    binaries=binaries,
    datas=datas,
    hiddenimports=hiddenimports,
    hookspath=[],
    hooksconfig={},
    runtime_hooks=(
        [str(ROOT / "packaging" / "rthooks" / "pyi_rth_uavrc_macos11.py")]
        if MAC_SKU == "macos11"
        else []
    ),
    excludes=[
        "tkinter",
        "matplotlib",
        "numpy.tests",
        "PySide6.Qt3DAnimation",
        "PySide6.Qt3DCore",
        "PySide6.Qt3DExtras",
        "PySide6.Qt3DInput",
        "PySide6.Qt3DLogic",
        "PySide6.Qt3DRender",
        "PySide6.QtBluetooth",
        "PySide6.QtCharts",
        "PySide6.QtDataVisualization",
        "PySide6.QtGraphs",
        "PySide6.QtMultimedia",
        "PySide6.QtMultimediaWidgets",
        "PySide6.QtRemoteObjects",
        "PySide6.QtSensors",
        "PySide6.QtSerialPort",
        "PySide6.QtSpatialAudio",
        "PySide6.QtTextToSpeech",
        "PySide6.scripts",
    ],
    cipher=block_cipher,
    noarchive=False,
)

# Never ship Windows vendor binaries in the Mac bundle.
a.datas = [
    d
    for d in a.datas
    if "extend/GL3224" not in str(d[0]).replace("\\", "/")
    and "MiPiTester" not in str(d[0])
    and not str(d[0]).lower().endswith((".exe", ".sys", ".inf"))
]

pyz = PYZ(a.pure, a.zipped_data, cipher=block_cipher)

exe = EXE(
    pyz,
    a.scripts,
    [],
    exclude_binaries=True,
    name=APP_NAME,
    debug=False,
    bootloader_ignore_signals=False,
    strip=False,
    upx=False,
    console=False,
    disable_windowed_traceback=False,
    argv_emulation=False,
    target_arch=None,
    codesign_identity=None,
    entitlements_file=str(ROOT / "packaging" / "macos" / "entitlements.plist"),
    icon=ICON_ICNS or None,
)

coll = COLLECT(
    exe,
    a.binaries,
    a.zipfiles,
    a.datas,
    strip=False,
    upx=False,
    upx_exclude=[],
    name=APP_NAME,
)

app = BUNDLE(
    coll,
    name=f"{APP_NAME}.app",
    icon=ICON_ICNS or None,
    bundle_identifier=BUNDLE_ID,
    info_plist={
        "CFBundleName": APP_NAME,
        "CFBundleDisplayName": APP_NAME,
        "CFBundleIdentifier": BUNDLE_ID,
        "CFBundlePackageType": "APPL",
        "CFBundleShortVersionString": os.environ.get("UAVRC_APP_VERSION", "0.0.0"),
        "CFBundleVersion": os.environ.get("UAVRC_APP_VERSION", "0.0.0"),
        "LSMinimumSystemVersion": MACOS_MIN,
        "NSHighResolutionCapable": True,
        "NSRequiresAquaSystemAppearance": False,
        "LSApplicationCategoryType": "public.app-category.utilities",
        "NSRemovableVolumesUsageDescription": (
            "需要读取外置存储设备的分区表以分析 GPT，并在您确认后进行读写。"
        ),
    },
)
