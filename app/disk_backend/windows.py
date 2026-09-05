"""Windows disk backend: PowerShell Get-Disk + PhysicalDrive paths."""

from __future__ import annotations

import json
import os
import subprocess
from typing import Any, Dict, List, Tuple, Union

from .common import DiskInfo, annotate_branded_readers, parse_physicaldrive_number


def _subprocess_kwargs() -> Dict[str, Any]:
    kwargs: Dict[str, Any] = {}
    if os.name == "nt":
        kwargs["creationflags"] = getattr(subprocess, "CREATE_NO_WINDOW", 0)
    return kwargs


def _ps_json(cmd: str, timeout: int = 20) -> Any:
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


def _fetch_diskdrive_hw_map() -> Dict[int, Dict[str, str]]:
    try:
        data = _ps_json(
            "Get-CimInstance Win32_DiskDrive | "
            "Select-Object DeviceID,PNPDeviceID,SerialNumber,Model | "
            "ConvertTo-Json -Compress",
            timeout=15,
        )
    except Exception:
        return {}
    if data is None:
        return {}
    items = data if isinstance(data, list) else [data]
    out: Dict[int, Dict[str, str]] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        n = parse_physicaldrive_number(str(it.get("DeviceID") or ""))
        if n is None:
            continue
        out[n] = {
            "pnp_device_id": str(it.get("PNPDeviceID") or ""),
            "serial_number": str(it.get("SerialNumber") or "").strip(),
            "model": str(it.get("Model") or ""),
        }
    return out


def scan_disks(*, show_internal: bool = False) -> List[DiskInfo]:
    del show_internal  # Windows keeps historical full list; safety UX is Mac-focused
    try:
        data = _ps_json(
            "Get-Disk | Select-Object Number,FriendlyName,Size,BusType,Model | "
            "Sort-Object Number | ConvertTo-Json -Compress"
        )
    except Exception:
        return []
    if data is None:
        return []
    items = data if isinstance(data, list) else [data]
    hw_map = _fetch_diskdrive_hw_map()
    result: List[DiskInfo] = []
    for it in items:
        try:
            number = int(it.get("Number"))
        except (TypeError, ValueError):
            continue
        hw = hw_map.get(number) or {}
        bus = str(it.get("BusType") or "")
        result.append(
            DiskInfo(
                number=number,
                friendly_name=str(it.get("FriendlyName") or ""),
                size_bytes=int(it.get("Size") or 0),
                bus_type=bus,
                model=str(it.get("Model") or hw.get("model") or ""),
                pnp_device_id=str(hw.get("pnp_device_id") or ""),
                serial_number=str(hw.get("serial_number") or ""),
                protocol=bus,
                internal=False,
            )
        )
    return annotate_branded_readers(result)


def probe_disk_online(disk_number: int) -> Tuple[bool, int]:
    n = int(disk_number)
    try:
        data = _ps_json(
            f"$d = Get-Disk -Number {n} -ErrorAction SilentlyContinue; "
            "if ($null -eq $d) { ConvertTo-Json $null -Compress } "
            "else { @{ Number = $d.Number; Size = [int64]$d.Size } | ConvertTo-Json -Compress }",
            timeout=8,
        )
    except Exception:
        return False, 0
    if not isinstance(data, dict):
        return False, 0
    return True, int(data.get("Size") or 0)


def disk_device_path(disk: Union[DiskInfo, int], *, bsd_name: str = "") -> str:
    del bsd_name
    n = int(disk.number) if isinstance(disk, DiskInfo) else int(disk)
    return rf"\\.\PhysicalDrive{n}"


def prepare_for_write(disk: Union[DiskInfo, int], *, bsd_name: str = "") -> Tuple[bool, str]:
    del disk, bsd_name
    return True, "ok"


def disk_display_label(disk: DiskInfo) -> str:
    return f"PhysicalDrive{disk.number}"
