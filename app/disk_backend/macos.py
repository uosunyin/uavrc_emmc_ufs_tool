"""macOS disk backend: diskutil + /dev/rdiskN (raw)."""

from __future__ import annotations

import os
import plistlib
import re
import subprocess
from typing import Any, Dict, List, Optional, Tuple, Union

from .common import DiskInfo, annotate_branded_readers


def _run_plist(args: List[str], timeout: int = 20) -> Any:
    out = subprocess.check_output(args, timeout=timeout)
    if not out:
        return None
    return plistlib.loads(out)


def _diskutil_list() -> List[Dict[str, Any]]:
    try:
        data = _run_plist(["diskutil", "list", "-plist"], timeout=25)
    except Exception:
        return []
    if not isinstance(data, dict):
        return []
    discs = data.get("AllDisksAndPartitions") or data.get("AllDisks") or []
    if not isinstance(discs, list):
        return []
    return [x for x in discs if isinstance(x, dict)]


def _diskutil_info(bsd: str) -> Dict[str, Any]:
    try:
        data = _run_plist(["diskutil", "info", "-plist", bsd], timeout=12)
    except Exception:
        return {}
    return data if isinstance(data, dict) else {}


def _bsd_number(bsd: str) -> Optional[int]:
    m = re.match(r"^disk(\d+)$", str(bsd or "").strip(), re.I)
    return int(m.group(1)) if m else None


def _is_whole_disk_entry(entry: Dict[str, Any]) -> bool:
    bsd = str(entry.get("DeviceIdentifier") or "").strip()
    if not re.match(r"^disk\d+$", bsd, re.I):
        return False
    # Skip APFS container synthetic disks when possible
    content = str(entry.get("Content") or entry.get("PartitionType") or "").upper()
    if "APPLE_APFS_CONTAINER" in content or content == "EFIFI":
        pass
    return True


def _protocol_and_internal(info: Dict[str, Any]) -> Tuple[str, bool, str]:
    protocol = str(
        info.get("BusProtocol")
        or info.get("IORegistryEntryName")
        or info.get("DeviceProtocol")
        or ""
    ).strip()
    internal = bool(info.get("Internal"))
    # Removable / external overrides
    if info.get("Removable") or info.get("RemovableMedia") or info.get("External"):
        internal = False
    bus = protocol or ("USB" if not internal else "Internal")
    return protocol, internal, bus


def _usb_pnp_hint(info: Dict[str, Any]) -> str:
    """Build a synthetic PNP-like string for branded-reader heuristics."""
    parts: List[str] = []
    for key in (
        "DeviceIdentifier",
        "IORegistryEntryName",
        "MediaName",
        "VolumeName",
        "USB Vendor Name",
        "USB Product Name",
        "DeviceVendor",
        "DeviceModel",
        "BusProtocol",
    ):
        v = info.get(key)
        if v:
            parts.append(str(v))
    # diskutil may expose parent details under nested keys
    for nest_key in ("IOKit", "ParentWholeDisk", "SolidState"):
        nest = info.get(nest_key)
        if isinstance(nest, dict):
            for v in nest.values():
                if isinstance(v, (str, int)):
                    parts.append(str(v))
    # Common USB vendor ids if present in any string field
    blob = " ".join(parts).upper()
    vid_pid = ""
    m = re.search(r"0X([0-9A-F]{4}).{0,24}0X([0-9A-F]{4})", blob)
    if m:
        vid_pid = f"USB:VID_{m.group(1)}&PID_{m.group(2)}"
    return " ".join(p for p in (vid_pid, blob) if p)


def scan_disks(*, show_internal: bool = False) -> List[DiskInfo]:
    entries = _diskutil_list()
    result: List[DiskInfo] = []
    seen: set[str] = set()
    for entry in entries:
        bsd = str(entry.get("DeviceIdentifier") or "").strip()
        if not _is_whole_disk_entry(entry):
            continue
        if bsd in seen:
            continue
        seen.add(bsd)
        n = _bsd_number(bsd)
        if n is None:
            continue
        info = _diskutil_info(bsd)
        protocol, internal, bus = _protocol_and_internal(info)
        if not show_internal and internal:
            # Always hide clearly internal system disks by default
            continue
        if not show_internal:
            # Also require USB / external / removable for default list
            prot_u = protocol.upper()
            if internal or (prot_u and prot_u not in {"USB", "USB 2.0", "USB 3.0", "USB 3.1", "THUNDERBOLT", "SECURE DIGITAL"}):
                # Allow empty protocol when External/Removable already cleared internal
                if internal:
                    continue
                if prot_u and prot_u not in {
                    "USB",
                    "USB 2.0",
                    "USB 3.0",
                    "USB 3.1",
                    "THUNDERBOLT",
                    "SECURE DIGITAL",
                    "SD",
                }:
                    # Keep unknown external disks (card readers often report USB)
                    if not (info.get("External") or info.get("Removable") or info.get("RemovableMedia")):
                        if prot_u not in {"", "USB"}:
                            continue
        size = int(info.get("TotalSize") or entry.get("Size") or 0)
        name = str(
            info.get("MediaName")
            or info.get("IORegistryEntryName")
            or info.get("VolumeName")
            or bsd
        ).strip()
        model = str(info.get("DeviceModel") or info.get("DiskModel") or name).strip()
        serial = str(info.get("DeviceSerialNumber") or info.get("SerialNumber") or "").strip()
        pnp = _usb_pnp_hint(info)
        result.append(
            DiskInfo(
                number=n,
                friendly_name=name or bsd,
                size_bytes=size,
                bus_type=bus,
                model=model or name,
                pnp_device_id=pnp,
                serial_number=serial,
                bsd_name=bsd,
                protocol=protocol or bus,
                internal=internal,
            )
        )
    result.sort(key=lambda d: d.number)
    return annotate_branded_readers(result)


def probe_disk_online(disk_number: int) -> Tuple[bool, int]:
    bsd = f"disk{int(disk_number)}"
    info = _diskutil_info(bsd)
    if not info:
        return False, 0
    return True, int(info.get("TotalSize") or 0)


def disk_device_path(disk: Union[DiskInfo, int], *, bsd_name: str = "") -> str:
    if isinstance(disk, DiskInfo):
        bsd = (disk.bsd_name or bsd_name or f"disk{disk.number}").strip()
    else:
        bsd = (bsd_name or f"disk{int(disk)}").strip()
    if not bsd.startswith("disk"):
        bsd = f"disk{bsd}"
    # Prefer raw character device for sector I/O
    rpath = f"/dev/r{bsd}"
    if os.path.exists(rpath):
        return rpath
    return f"/dev/{bsd}"


def prepare_for_write(disk: Union[DiskInfo, int], *, bsd_name: str = "") -> Tuple[bool, str]:
    if isinstance(disk, DiskInfo):
        bsd = (disk.bsd_name or bsd_name or f"disk{disk.number}").strip()
        if disk.internal:
            return False, "refusing to write internal disk"
    else:
        bsd = (bsd_name or f"disk{int(disk)}").strip()
    if not bsd.startswith("disk"):
        bsd = f"disk{bsd}"
    try:
        r = subprocess.run(
            ["diskutil", "unmountDisk", bsd],
            capture_output=True,
            text=True,
            timeout=60,
        )
        # force if busy
        if r.returncode != 0:
            r2 = subprocess.run(
                ["diskutil", "unmountDisk", "force", bsd],
                capture_output=True,
                text=True,
                timeout=60,
            )
            if r2.returncode != 0:
                try:
                    from .macos_priv import MacOSPrivCancelled, get_session

                    sess = get_session()
                    ok, msg = sess.unmount(bsd, force=True)
                    if ok:
                        return True, msg or "unmounted via helper"
                    detail = msg or ((r2.stderr or "") + " " + (r2.stdout or "")).strip()
                    return False, f"unmountDisk failed: {detail}"
                except MacOSPrivCancelled:
                    return False, "未授权管理员权限，无法卸载磁盘"
                except Exception as e:
                    detail = ((r2.stderr or "") + " " + (r2.stdout or "")).strip() or f"exit={r2.returncode}"
                    return False, f"unmountDisk failed: {detail}; helper: {e}"
        return True, "unmounted"
    except Exception as e:
        return False, str(e)


def disk_display_label(disk: DiskInfo) -> str:
    return disk.bsd_name or f"disk{disk.number}"


def hide_drive_letters(disk: Union[DiskInfo, int]) -> Tuple[bool, str, List[str]]:
    """macOS has no drive letters; volumes are unmounted by prepare_for_write instead."""
    del disk
    return True, "not applicable on macOS", []


def restore_drive_letters(disk: Union[DiskInfo, int], letters: List[str]) -> Tuple[bool, str]:
    del disk, letters
    return True, "not applicable on macOS"


def is_admin() -> bool:
    return True


def list_partition_letters(disk_number: int) -> List[Tuple[int, str]]:
    del disk_number
    return []


def hide_all_drive_letters(disk: Union[DiskInfo, int]) -> Tuple[bool, str, List[Tuple[int, str]]]:
    del disk
    return True, "not applicable on macOS", []


def partition_counts() -> Dict[int, int]:
    return {}


def disconnect_disk(disk: Union[DiskInfo, int]) -> Tuple[bool, str]:
    """Eject one disk so it can be unplugged without losing cached writes."""
    if isinstance(disk, DiskInfo):
        bsd = (disk.bsd_name or f"disk{disk.number}").strip()
    else:
        bsd = f"disk{int(disk)}"
    try:
        r = subprocess.run(
            ["diskutil", "eject", bsd],
            capture_output=True,
            text=True,
            timeout=60,
        )
    except Exception as e:
        return False, str(e)
    if r.returncode != 0:
        detail = ((r.stderr or "") + " " + (r.stdout or "")).strip()
        return False, detail or f"exit={r.returncode}"
    return True, "ejected"
