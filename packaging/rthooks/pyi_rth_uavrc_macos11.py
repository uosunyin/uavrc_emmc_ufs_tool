"""PyInstaller runtime hook: mark this frozen binary as the macOS 11 Legacy SKU."""

import os

os.environ.setdefault("UAVRC_MAC_SKU", "macos11")
