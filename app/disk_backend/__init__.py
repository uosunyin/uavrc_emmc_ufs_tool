"""Platform disk scan / path / probe / write-prep."""

from __future__ import annotations

import sys
from typing import List, Tuple

from .common import DiskInfo, annotate_branded_readers, preferred_scanned_disk_index

__all__ = [
    "DiskInfo",
    "annotate_branded_readers",
    "preferred_scanned_disk_index",
    "scan_disks",
    "probe_disk_online",
    "disk_device_path",
    "prepare_for_write",
    "disk_display_label",
]


def _impl():
    if sys.platform.startswith("win"):
        from . import windows as m
    elif sys.platform == "darwin":
        from . import macos as m
    else:
        from . import macos as m  # fallback: diskutil-like stubs return empty
    return m


def scan_disks(*, show_internal: bool = False) -> List[DiskInfo]:
    return _impl().scan_disks(show_internal=show_internal)


def probe_disk_online(disk_number: int) -> Tuple[bool, int]:
    return _impl().probe_disk_online(int(disk_number))


def disk_device_path(disk: DiskInfo | int, *, bsd_name: str = "") -> str:
    return _impl().disk_device_path(disk, bsd_name=bsd_name)


def prepare_for_write(disk: DiskInfo | int, *, bsd_name: str = "") -> Tuple[bool, str]:
    """Unmount / prepare device before write. Returns (ok, message)."""
    return _impl().prepare_for_write(disk, bsd_name=bsd_name)


def disk_display_label(disk: DiskInfo) -> str:
    return _impl().disk_display_label(disk)
