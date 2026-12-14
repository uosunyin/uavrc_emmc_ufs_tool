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


def is_admin() -> bool:
    """True when the process can change partition access paths."""
    if os.name != "nt":
        return True
    try:
        import ctypes

        return bool(ctypes.windll.shell32.IsUserAnAdmin())
    except Exception:
        return False


def list_partition_letters(disk_number: int) -> List[Tuple[int, str]]:
    """
    (partition_number, drive_letter) pairs currently mounted from one physical disk.

    Recording the partition number lets us restore the exact same mapping later,
    instead of guessing which letter belonged to which partition.
    """
    try:
        data = _ps_json(
            f"Get-Partition -DiskNumber {int(disk_number)} -ErrorAction SilentlyContinue | "
            "Where-Object { $_.DriveLetter } | "
            "Select-Object PartitionNumber,DriveLetter | ConvertTo-Json -Compress",
            timeout=15,
        )
    except Exception:
        return []
    if data is None:
        return []
    items = data if isinstance(data, list) else [data]
    out: List[Tuple[int, str]] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        letter = str(it.get("DriveLetter") or "").strip().upper()
        try:
            pn = int(it.get("PartitionNumber"))
        except (TypeError, ValueError):
            continue
        if letter:
            out.append((pn, letter))
    out.sort(key=lambda t: t[0])
    return out


def _disk_letters(disk_number: int) -> List[str]:
    """Drive letters currently mounted from this physical disk (e.g. ['F','G'])."""
    return [letter for _pn, letter in list_partition_letters(disk_number)]


def partition_counts() -> Dict[int, int]:
    """
    Number of partitions per physical disk, in one PowerShell call.

    Used to recognize multi-slot readers (many volumes) without relying on how many
    of them currently have a drive letter. Returns {} on failure.
    """
    try:
        data = _ps_json(
            "Get-Partition -ErrorAction SilentlyContinue | "
            "Group-Object DiskNumber | "
            "Select-Object @{n='Disk';e={[int]$_.Name}},@{n='Count';e={$_.Count}} | "
            "ConvertTo-Json -Compress",
            timeout=20,
        )
    except Exception:
        return {}
    if data is None:
        return {}
    items = data if isinstance(data, list) else [data]
    out: Dict[int, int] = {}
    for it in items:
        if not isinstance(it, dict):
            continue
        try:
            out[int(it.get("Disk"))] = int(it.get("Count"))
        except (TypeError, ValueError):
            continue
    return out


def _ps_batch_access_paths(action: str, disk_number: int, pairs: List[Tuple[int, str]]) -> Dict[str, str]:
    """
    Add or remove many access paths in ONE PowerShell process.

    Spawning one process per partition costs ~1.2s each, so a 20-slot reader
    blocked the UI for ~24s. Returns {letter: error_message} for failures only.
    """
    if not pairs:
        return {}
    items = ",".join(
        "@{P=%d;L='%s'}" % (int(pn), str(letter).strip().upper().replace("'", ""))
        for pn, letter in pairs
    )
    cmd = (
        f"$targets = @({items}); "
        f"foreach ($t in $targets) {{ "
        f"  try {{ "
        f"    {action} -DiskNumber {int(disk_number)} -PartitionNumber $t.P "
        f"      -AccessPath ($t.L + ':') -ErrorAction Stop; "
        f"    Write-Output ('OK ' + $t.L) "
        f"  }} catch {{ "
        f"    Write-Output ('ERR ' + $t.L + ' ' + $_.Exception.Message) "
        f"  }} "
        f"}}"
    )
    failures: Dict[str, str] = {}
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=180,
            **_subprocess_kwargs(),
        )
    except Exception as e:
        return {letter: str(e) for _pn, letter in pairs}
    for line in (r.stdout or "").splitlines():
        line = line.strip()
        if line.startswith("ERR "):
            rest = line[4:]
            letter, _, detail = rest.partition(" ")
            failures[letter.strip().upper()] = detail.strip() or "failed"
    if r.returncode != 0 and not failures:
        detail = ((r.stderr or "") + " " + (r.stdout or "")).strip()
        return {letter: detail or f"exit={r.returncode}" for _pn, letter in pairs}
    return failures


def hide_all_drive_letters(disk: Union[DiskInfo, int]) -> Tuple[bool, str, List[Tuple[int, str]]]:
    """
    Remove every drive letter of ONE physical disk (access paths only).

    Other disks are untouched, and the disk stays readable through
    \\\\.\\PhysicalDriveN. Requires administrator rights.
    Returns (ok, message, removed[(partition_number, letter)]).
    """
    n = int(disk.number) if isinstance(disk, DiskInfo) else int(disk)
    if not is_admin():
        return False, "administrator privileges required", []
    pairs = list_partition_letters(n)
    if not pairs:
        return True, "no drive letters", []
    failures = _ps_batch_access_paths("Remove-PartitionAccessPath", n, pairs)
    removed = [(pn, letter) for pn, letter in pairs if letter not in failures]
    errors = [f"{letter}: {failures[letter]}" for _pn, letter in pairs if letter in failures]
    if errors and not removed:
        return False, "; ".join(errors), []
    if errors:
        return True, "partial: " + "; ".join(errors), removed
    return True, "ok", removed


def restore_drive_letters(
    disk: Union[DiskInfo, int],
    saved: List[Tuple[int, str]],
) -> Tuple[bool, str]:
    """Re-attach the exact (partition, letter) access paths recorded earlier."""
    n = int(disk.number) if isinstance(disk, DiskInfo) else int(disk)
    pairs = [(int(pn), str(letter).strip().upper()) for pn, letter in (saved or []) if str(letter).strip()]
    if not pairs:
        return True, "nothing to restore"
    if not is_admin():
        return False, "administrator privileges required"
    failures = _ps_batch_access_paths("Add-PartitionAccessPath", n, pairs)
    if failures:
        return False, "; ".join(f"{letter}: {detail}" for letter, detail in failures.items())
    return True, "restored"


def hide_drive_letters(disk: Union[DiskInfo, int]) -> Tuple[bool, str, List[str]]:
    """Backward-compatible wrapper: returns the removed letters only."""
    ok, msg, removed = hide_all_drive_letters(disk)
    return ok, msg, [letter for _pn, letter in removed]


def disconnect_disk(disk: Union[DiskInfo, int]) -> Tuple[bool, str]:
    """
    Safely detach ONE physical disk instead of yanking the cable.

    Flushes the volume cache, removes the volume access paths and takes the disk
    offline, all in a single PowerShell process (one process per partition would
    take ~1.2s each). Requires administrator rights, like hiding letters.
    The disk stays visible to Get-Disk but is unusable until re-plugged or
    brought online again.
    """
    n = int(disk.number) if isinstance(disk, DiskInfo) else int(disk)
    if not is_admin():
        return False, "administrator privileges required"
    pairs = list_partition_letters(n)
    items = ",".join(
        "@{P=%d;L='%s'}" % (int(pn), str(letter).strip().upper().replace("'", ""))
        for pn, letter in pairs
    )
    cmd = (
        "$ErrorActionPreference = 'Continue'; "
        f"$targets = @({items}); "
        "foreach ($t in $targets) { "
        "  try { "
        f"    Write-VolumeCache -DriveLetter $t.L -ErrorAction Stop; "
        "    Write-Output ('FLUSH ' + $t.L) "
        "  } catch { Write-Output ('FLUSHFail ' + $t.L + ' ' + $_.Exception.Message) } "
        "  try { "
        f"    Remove-PartitionAccessPath -DiskNumber {n} -PartitionNumber $t.P "
        "      -AccessPath ($t.L + ':') -ErrorAction Stop; "
        "    Write-Output ('UNMOUNT ' + $t.L) "
        "  } catch { Write-Output ('UNMOUNTFail ' + $t.L + ' ' + $_.Exception.Message) } "
        "} "
        "try { "
        f"  Set-Disk -Number {n} -IsOffline $true -ErrorAction Stop; "
        "  Write-Output 'OFFLINE ok' "
        "} catch { Write-Output ('OFFLINEFail ' + $_.Exception.Message) }"
    )
    try:
        r = subprocess.run(
            ["powershell", "-NoProfile", "-Command", cmd],
            capture_output=True,
            text=True,
            timeout=180,
            **_subprocess_kwargs(),
        )
    except Exception as e:
        return False, str(e)
    out = (r.stdout or "") + "\n" + (r.stderr or "")
    errors = [
        ln.strip()
        for ln in out.splitlines()
        if ln.strip().startswith(("FLUSHFail", "UNMOUNTFail", "OFFLINEFail"))
    ]
    if "OFFLINE ok" not in out:
        if errors:
            return False, "; ".join(errors)
        return False, (r.stderr or r.stdout or f"exit={r.returncode}").strip()[:400]
    if errors:
        return True, "offline; " + "; ".join(errors)
    return True, "offline"
