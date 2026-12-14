"""Platform disk scan / path / probe / write-prep."""

from __future__ import annotations

import sys
from typing import Dict, List, Tuple

from .common import DiskInfo, annotate_branded_readers, preferred_burner_disk_index, preferred_scanned_disk_index

__all__ = [
    "DiskInfo",
    "annotate_branded_readers",
    "preferred_burner_disk_index",
    "preferred_scanned_disk_index",
    "scan_disks",
    "probe_disk_online",
    "disk_device_path",
    "prepare_for_write",
    "disk_display_label",
    "hide_drive_letters",
    "restore_drive_letters",
    "hide_all_drive_letters",
    "list_partition_letters",
    "partition_counts",
    "is_admin",
    "disconnect_disk",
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


def preferred_burner_disk_index(disks: List[DiskInfo], gpt_ready: Dict[int, bool]) -> int:
    """Auto-select after hot-plug, weighing usable GPT first. -1 when nothing fits."""
    from .common import preferred_burner_disk_index as _pick

    return _pick(disks, gpt_ready)


def hide_drive_letters(disk: DiskInfo | int) -> Tuple[bool, str, List[str]]:
    """Hide drive letters for one disk only. Returns (ok, message, removed_letters)."""
    return _impl().hide_drive_letters(disk)


def restore_drive_letters(disk: DiskInfo | int, letters: List[str]) -> Tuple[bool, str]:
    return _impl().restore_drive_letters(disk, letters)


def hide_all_drive_letters(disk: DiskInfo | int) -> Tuple[bool, str, List[Tuple[int, str]]]:
    """Remove all access paths of one disk. Returns (ok, message, [(part, letter)])."""
    return _impl().hide_all_drive_letters(disk)


def list_partition_letters(disk_number: int) -> List[Tuple[int, str]]:
    return _impl().list_partition_letters(disk_number)


def partition_counts() -> Dict[int, int]:
    """Partitions per disk in one call; {} when unavailable."""
    return _impl().partition_counts()


def is_admin() -> bool:
    """True when the process may change partition access paths."""
    return _impl().is_admin()


def disconnect_disk(disk: DiskInfo | int) -> Tuple[bool, str]:
    """Safely detach one disk (flush cache, unmount volumes, offline/eject)."""
    return _impl().disconnect_disk(disk)
