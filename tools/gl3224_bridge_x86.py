import argparse
import hashlib
import json
import os
import re
import subprocess
import sys
import traceback
import ctypes
from ctypes import CDLL, WinDLL


USTOR_DLL_REL = os.path.join("extend", "GL3224 update tool v1.0", "ustor.dll")
VENDOR_DIRNAME = "GL3224 update tool v1.0"


def _vendor_root(repo_root: str) -> str:
    """Writable/on-demand vendor pack root; falls back to extend/ under repo."""
    env = (os.environ.get("UAVRC_GL3224_VENDOR_ROOT") or "").strip()
    if env and os.path.isdir(env):
        return os.path.abspath(env)
    return os.path.join(repo_root, "extend", VENDOR_DIRNAME)


def _ustor_dll_path(repo_root: str) -> str:
    root = _vendor_root(repo_root)
    direct = os.path.join(root, "ustor.dll")
    if os.path.isfile(direct):
        return direct
    return os.path.join(repo_root, USTOR_DLL_REL)


def _config_dir(repo_root: str) -> str:
    return os.path.join(_vendor_root(repo_root), "Config")


def _ok(data):
    # Avoid Windows console encoding issues (e.g. GBK) by forcing UTF-8 output.
    payload = json.dumps({"ok": True, "data": data}, ensure_ascii=False)
    try:
        sys.stdout.write(payload)
        sys.stdout.flush()
    except UnicodeEncodeError:
        sys.stdout.buffer.write(payload.encode("utf-8", "replace"))
        sys.stdout.flush()


def _err(msg, *, detail=None):
    payload = json.dumps({"ok": False, "error": msg, "detail": detail}, ensure_ascii=False)
    try:
        sys.stdout.write(payload)
        sys.stdout.flush()
    except UnicodeEncodeError:
        sys.stdout.buffer.write(payload.encode("utf-8", "replace"))
        sys.stdout.flush()


def _ndjson(obj: dict):
    """One JSON object per line (UTF-8). Used for streaming progress from risky flash commands."""
    line = json.dumps(obj, ensure_ascii=False) + "\n"
    try:
        sys.stdout.buffer.write(line.encode("utf-8", "replace"))
    except Exception:
        sys.stdout.write(line)
    sys.stdout.flush()


def _load_dll(repo_root: str):
    dll_path = _ustor_dll_path(repo_root)
    if not os.path.exists(dll_path):
        raise FileNotFoundError(dll_path)
    # IMPORTANT: This bridge must run under 32-bit Python to load 32-bit ustor.dll.
    # Calling convention is unknown (vendor DLL); try stdcall first, then cdecl.
    try:
        return WinDLL(dll_path)
    except OSError:
        return CDLL(dll_path)


def cmd_probe(repo_root: str):
    dll_path = _ustor_dll_path(repo_root)
    _ok(
        {
            "python_bits": 64 if sys.maxsize > 2**32 else 32,
            "ustor_dll": os.path.abspath(dll_path),
            "ustor_exists": os.path.exists(dll_path),
            "vendor_root": _vendor_root(repo_root),
        }
    )


def cmd_list_exports(repo_root: str, limit: int):
    """
    Lightweight sanity check: load DLL and list a few known symbols by name existence.
    We avoid dumping the full export table here to keep the bridge simple and stable.
    """
    dll = _load_dll(repo_root)
    symbols = [
        "?UstorCreateDeviceList@@YAPAXGG@Z",
        "?UstorOpenDevice@@YAHPAXE@Z",
        "?UstorCloseDevice@@YAHPAXE@Z",
        "?UstorGetLastErr@@YAKPAX@Z",
        "?UstorGetErrStr@@YAPADPAX@Z",
        "?UstorReadFlashID@@YAHPAXEPAEH@Z",
        "?UstorWriteFirmware@@YAHPAXEKPAE11H@Z",
        "?UstorWriteExternalROM@@YAHPAXEKKPAE11H@Z",
        "?UstorEraseExternalROM@@YAHPAXE@Z",
        "?UstorGetFirmwareSize@@YAHPAXEPAK1@Z",
    ]
    found = []
    missing = []
    for s in symbols[: max(0, int(limit))]:
        try:
            getattr(dll, s)
            found.append(s)
        except Exception:
            missing.append(s)
    _ok({"found": found, "missing": missing})


def _powershell_json(cmd: str, timeout_sec: int = 8):
    """
    Execute PowerShell and return parsed JSON.
    Keep this in the bridge so main app can stay simple.
    """
    out = subprocess.check_output(
        ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", cmd],
        stderr=subprocess.STDOUT,
        timeout=timeout_sec,
    ).decode("utf-8", "ignore")
    raw = out.strip()
    if not raw:
        return None
    return json.loads(raw)


def cmd_usb_scan(vid: str | None):
    """
    Enumerate present PnP devices and extract VID/PID from InstanceId when present.
    Works in both 32/64-bit Python (independent from ustor.dll bitness).
    """
    ps = (
        "Get-PnpDevice -PresentOnly | "
        "Select-Object -Property InstanceId,FriendlyName,Class,Status | "
        "ConvertTo-Json -Depth 3"
    )
    data = _powershell_json(ps, timeout_sec=12)
    if data is None:
        _ok({"devices": []})
        return
    devs = data if isinstance(data, list) else [data]
    pat = re.compile(r"VID_([0-9A-Fa-f]{4}).*PID_([0-9A-Fa-f]{4})")
    out = []
    want_vid = (vid or "").strip().upper()
    for d in devs:
        inst = str(d.get("InstanceId") or "")
        m = pat.search(inst)
        vid0 = m.group(1).upper() if m else ""
        pid0 = m.group(2).upper() if m else ""
        if want_vid and vid0 != want_vid:
            continue
        out.append(
            {
                "instance_id": inst,
                "friendly_name": str(d.get("FriendlyName") or ""),
                "class": str(d.get("Class") or ""),
                "status": str(d.get("Status") or ""),
                "vid": vid0,
                "pid": pid0,
            }
        )
    _ok({"devices": out, "filter_vid": want_vid})


def _list_gl3224_bins(repo_root: str):
    cfg_dir = _config_dir(repo_root)
    bins = []
    if os.path.isdir(cfg_dir):
        for name in os.listdir(cfg_dir):
            if name.lower().endswith(".bin"):
                bins.append(name)
    return sorted(bins)


def _extract_tail_4digits(s: str):
    # Examples seen: USB\VID_05E3&PID_0749\000000001209  -> 1209
    m = re.search(r"(\d{4})\s*$", s)
    return m.group(1) if m else ""


def cmd_gl3224_detect(repo_root: str):
    """
    High-level detection:
    - scan USB present devices for Genesys Logic VID=05E3
    - extract 4-digit tail id (e.g. 1209) from InstanceId when present
    - match against Config/*.bin names (e.g. 1209.bin)
    """
    scan = _powershell_json(
        "Get-PnpDevice -PresentOnly | Select-Object -Property InstanceId,FriendlyName,Class,Status | ConvertTo-Json -Depth 3",
        timeout_sec=12,
    )
    devs = scan if isinstance(scan, list) else ([scan] if scan else [])
    gl = []
    for d in devs:
        inst = str(d.get("InstanceId") or "")
        if "VID_05E3" not in inst.upper():
            continue
        tail = _extract_tail_4digits(inst)
        gl.append(
            {
                "instance_id": inst,
                "friendly_name": str(d.get("FriendlyName") or ""),
                "status": str(d.get("Status") or ""),
                "tail_id": tail,
            }
        )

    bins = _list_gl3224_bins(repo_root)
    bin_ids = sorted({re.sub(r"(?i)\.bin$", "", b) for b in bins})

    matches = []
    for item in gl:
        tid = item.get("tail_id") or ""
        if not tid:
            continue
        exact = f"{tid}.bin"
        if exact in bins:
            matches.append({"tail_id": tid, "bin": exact, "match": "exact"})
            continue
        # near match: same prefix (e.g. 1532 -> 1536)
        near = [b for b in bins if b.startswith(tid[:3])]
        if near:
            matches.append({"tail_id": tid, "bin_candidates": near, "match": "prefix"})

    _ok({"genesys_devices": gl, "config_bins": bins, "config_bin_ids": bin_ids, "matches": matches})


def cmd_gl3224_preflight(repo_root: str, index: int = 0):
    """
    Preflight checks before any risky operation:
    - tail_id detection and exact .bin match
    - .bin file existence and size sanity (expected 64KiB for this vendor set)
    - ustor.dll open/close smoke on given index (requires x86 runtime)
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")

    # Step 1: detection/match (no DLL required)
    scan = _powershell_json(
        "Get-PnpDevice -PresentOnly | Select-Object -Property InstanceId,FriendlyName,Class,Status | ConvertTo-Json -Depth 3",
        timeout_sec=12,
    )
    devs = scan if isinstance(scan, list) else ([scan] if scan else [])
    genesys = []
    tail_id = ""
    for d in devs:
        inst = str(d.get("InstanceId") or "")
        if "VID_05E3" not in inst.upper():
            continue
        tid = _extract_tail_4digits(inst)
        genesys.append(
            {
                "instance_id": inst,
                "friendly_name": str(d.get("FriendlyName") or ""),
                "status": str(d.get("Status") or ""),
                "tail_id": tid,
            }
        )
        if tid and not tail_id:
            tail_id = tid

    bins = _list_gl3224_bins(repo_root)
    matched_bin = f"{tail_id}.bin" if tail_id else ""
    bin_path = ""
    bin_size = None
    bin_ok = False
    if matched_bin and matched_bin in bins:
        cfg_dir = _config_dir(repo_root)
        bin_path = os.path.join(cfg_dir, matched_bin)
        if os.path.exists(bin_path):
            bin_size = os.path.getsize(bin_path)
            # This vendor set ships 64KiB images; keep it strict for safety.
            bin_ok = bin_size == 65536

    # Step 2: device open/close via ustor.dll (x86 required)
    open_ok = False
    open_detail = None
    try:
        dll = _load_dll(repo_root)
        fn_create, fn_destroy, fn_open, fn_close, fn_last_err, fn_err_str, *_rest = _ustor_bind_basic(dll)
        h = fn_create(0, 0)
        if h:
            try:
                rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
                last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
                err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
                err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
                open_ok = rc_open == 1
                open_detail = {"index": index, "open_rc": rc_open, "last_err": last_err, "err_str": err_str}
                if open_ok:
                    try:
                        fn_close(h, ctypes.c_ubyte(index))
                    except Exception:
                        pass
            finally:
                fn_destroy(h)
        else:
            open_detail = {"index": index, "open_rc": None, "last_err": None, "err_str": "CreateDeviceList failed"}
    except OSError as e:
        # Most likely WinError 193 under x64 Python.
        open_detail = {"index": index, "open_rc": None, "last_err": None, "err_str": str(e), "need_x86": True}

    ready = bool(genesys) and bool(tail_id) and bin_ok and open_ok
    _ok(
        {
            "ready": ready,
            "genesys_devices": genesys,
            "tail_id": tail_id,
            "matched_bin": matched_bin if (matched_bin in bins) else "",
            "bin_path": bin_path,
            "bin_size": bin_size,
            "bin_ok": bin_ok,
            "device_open_ok": open_ok,
            "device_open_detail": open_detail,
            "config_bins": bins,
        }
    )
def cmd_ustor_smoke(repo_root: str):
    """
    Smoke test that does not require any struct definitions:
    - load ustor.dll
    - call UstorCreateDeviceList(0,0)
    - call UstorDestroyDeviceList(handle)
    """
    dll = _load_dll(repo_root)

    create_name = "?UstorCreateDeviceList@@YAPAXGG@Z"
    destroy_name = "?UstorDestroyDeviceList@@YAXPAX@Z"
    try:
        fn_create = getattr(dll, create_name)
        fn_destroy = getattr(dll, destroy_name)
    except Exception as e:
        raise RuntimeError(f"Missing exports: {e}")

    # Signatures from mangling hints:
    #   UstorCreateDeviceList(unsigned short, unsigned short) -> void*
    #   UstorDestroyDeviceList(void*) -> void
    fn_create.restype = getattr(sys, "getobjects", None) and None  # keep pyright calm
    fn_create.restype = getattr(__import__("ctypes"), "c_void_p")
    fn_create.argtypes = [__import__("ctypes").c_ushort, __import__("ctypes").c_ushort]
    fn_destroy.restype = None
    fn_destroy.argtypes = [__import__("ctypes").c_void_p]

    h = fn_create(0, 0)
    ok = bool(h)
    if h:
        fn_destroy(h)
    _ok({"create_handle": int(h) if h else 0, "create_ok": ok})


def _ustor_bind_basic(dll):
    """
    Bind a minimal, struct-free subset.
    """
    fn_create = getattr(dll, "?UstorCreateDeviceList@@YAPAXGG@Z")
    fn_destroy = getattr(dll, "?UstorDestroyDeviceList@@YAXPAX@Z")
    fn_open = getattr(dll, "?UstorOpenDevice@@YAHPAXE@Z")
    fn_close = getattr(dll, "?UstorCloseDevice@@YAHPAXE@Z")
    fn_last_err = getattr(dll, "?UstorGetLastErr@@YAKPAXE@Z")
    fn_err_str = getattr(dll, "?UstorGetErrStr@@YAPADPAXE@Z")
    fn_read_flash_id = getattr(dll, "?UstorReadFlashID@@YAHPAXEPAEH@Z")
    fn_get_ufd_fw_info = getattr(dll, "?UstorGetUfdFwInfo@@YAHPAXEPAPAU_UFD_FW_INFO@@@Z")
    fn_get_boot_info = getattr(dll, "?UstorGetBootInfo@@YAHPAXEPAEG@Z")
    fn_read_cfg_eeprom = getattr(dll, "?UstorReadConfigFromEEPROM@@YAHPAXE@Z")
    fn_read_cfg_extrom = getattr(dll, "?UstorReadConfigFromExternalROM@@YAHPAXEHH@Z")
    fn_read_eep_extrom = getattr(dll, "?UstorReadEepDataFromExternalROM@@YAHPAXEKPAEH@Z")
    fn_get_serial = getattr(dll, "?UstorGetSerialNum@@YAHPAXEPAD@Z")

    fn_create.restype = ctypes.c_void_p
    fn_create.argtypes = [ctypes.c_ushort, ctypes.c_ushort]
    fn_destroy.restype = None
    fn_destroy.argtypes = [ctypes.c_void_p]

    fn_open.restype = ctypes.c_int
    fn_open.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]
    fn_close.restype = ctypes.c_int
    fn_close.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]

    fn_last_err.restype = ctypes.c_uint32
    fn_last_err.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]

    fn_err_str.restype = ctypes.c_char_p
    fn_err_str.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]

    fn_read_flash_id.restype = ctypes.c_int
    fn_read_flash_id.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_ushort]

    fn_get_ufd_fw_info.restype = ctypes.c_int
    fn_get_ufd_fw_info.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_void_p)]

    fn_get_boot_info.restype = ctypes.c_int
    fn_get_boot_info.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_ushort]

    fn_read_cfg_eeprom.restype = ctypes.c_int
    fn_read_cfg_eeprom.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]

    # Mangling shows EHH -> (uint8, int, int). Semantics unknown; we keep it optional.
    fn_read_cfg_extrom.restype = ctypes.c_int
    fn_read_cfg_extrom.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_int, ctypes.c_int]

    # (void* h, uint8 index, uint32 offset, uint8* out, int len) -> int
    fn_read_eep_extrom.restype = ctypes.c_int
    fn_read_eep_extrom.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int]

    # (void* h, uint8 index, char* out) -> int
    fn_get_serial.restype = ctypes.c_int
    fn_get_serial.argtypes = [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_char_p]

    return (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        fn_read_flash_id,
        fn_get_ufd_fw_info,
        fn_get_boot_info,
        fn_read_cfg_eeprom,
        fn_read_cfg_extrom,
        fn_read_eep_extrom,
        fn_get_serial,
    )


def cmd_ustor_open_close(repo_root: str, index: int):
    """
    Try opening a device by index in the created device list.
    This is the smallest actionable test once a GL3224 device is connected.
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        _fn_read_flash_id,
        _fn_get_ufd_fw_info,
        _fn_get_boot_info,
        _fn_read_cfg_eeprom,
        _fn_read_cfg_extrom,
    ) = _ustor_bind_basic(dll)

    h = fn_create(0, 0)
    if not h:
        _ok({"create_ok": False, "open_ok": False, "index": index, "last_err": None, "err_str": None})
        return
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
        try:
            err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
        except Exception:
            err_str = ""

        rc_close = None
        if rc_open == 1:
            rc_close = int(fn_close(h, ctypes.c_ubyte(index)))

        _ok(
            {
                "create_ok": True,
                "index": index,
                "open_rc": rc_open,
                "open_ok": rc_open == 1,
                "close_rc": rc_close,
                "last_err": last_err,
                "err_str": err_str,
            }
        )
    finally:
        fn_destroy(h)


def cmd_ustor_read_flash_id(repo_root: str, index: int, length: int):
    """
    Read SPI Flash ID (and possibly extra bytes) from device.
    This does not require any complex struct definitions.
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")
    if length <= 0 or length > 256:
        raise ValueError("length must be 1..256")

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        fn_read_flash_id,
        *_unused_tail,
    ) = _ustor_bind_basic(dll)

    h = fn_create(0, 0)
    if not h:
        _ok({"create_ok": False, "index": index, "read_ok": False})
        return
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        if rc_open != 1:
            last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
            err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
            err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
            _ok({"create_ok": True, "index": index, "open_ok": False, "open_rc": rc_open, "last_err": last_err, "err_str": err_str})
            return

        buf = (ctypes.c_ubyte * length)()
        rc_read = int(fn_read_flash_id(h, ctypes.c_ubyte(index), buf, ctypes.c_ushort(length)))
        last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
        err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""

        data = bytes(buf)
        _ok(
            {
                "create_ok": True,
                "index": index,
                "open_ok": True,
                "read_rc": rc_read,
                "read_ok": rc_read == 1,
                "flash_id_hex": data.hex().upper(),
                "flash_id_bytes": list(data),
                "last_err": last_err,
                "err_str": err_str,
            }
        )
    finally:
        try:
            fn_close(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        fn_destroy(h)


def cmd_ustor_get_fwinfo_raw(repo_root: str, index: int, size: int):
    """
    Get firmware info struct pointer and dump raw bytes.
    We don't know the struct layout yet; this is for reverse-engineering safely.
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")
    if size <= 0 or size > 2048:
        raise ValueError("size must be 1..2048")

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        _unused_read_flash_id,
        fn_get_ufd_fw_info,
        *_unused_tail,
    ) = _ustor_bind_basic(dll)

    h = fn_create(0, 0)
    if not h:
        _ok({"create_ok": False, "index": index, "get_ok": False})
        return
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        if rc_open != 1:
            last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
            err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
            err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
            _ok({"create_ok": True, "index": index, "open_ok": False, "open_rc": rc_open, "last_err": last_err, "err_str": err_str})
            return

        # Try both calling styles (UFD_FW_INFO** and UFD_FW_INFO*), because the
        # export signature alone may be misleading.
        addr_fn = int(ctypes.cast(fn_get_ufd_fw_info, ctypes.c_void_p).value or 0)
        if not addr_fn:
            raise RuntimeError("Could not get function pointer for UstorGetUfdFwInfo")

        proto_pp = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_void_p))
        proto_p = ctypes.WINFUNCTYPE(ctypes.c_int, ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_void_p)
        call_pp = proto_pp(addr_fn)
        call_p = proto_p(addr_fn)

        buf_pp = ctypes.create_string_buffer(size)
        out_ptr = ctypes.c_void_p(ctypes.addressof(buf_pp))
        rc_pp = int(call_pp(h, ctypes.c_ubyte(index), ctypes.byref(out_ptr)))

        buf_p = ctypes.create_string_buffer(size)
        rc_p = int(call_p(h, ctypes.c_ubyte(index), ctypes.byref(buf_p)))
        last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
        err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""

        addr = int(out_ptr.value or 0)
        raw_pp = bytes(buf_pp)
        raw_p = bytes(buf_p)
        ascii_hint_pp = "".join(chr(b) if 32 <= b < 127 else "." for b in raw_pp[:256])
        ascii_hint_p = "".join(chr(b) if 32 <= b < 127 else "." for b in raw_p[:256])

        _ok(
            {
                "create_ok": True,
                "index": index,
                "open_ok": True,
                "get_rc_pp": rc_pp,
                "get_rc_p": rc_p,
                "get_ok": (rc_pp in (0, 1)) or (rc_p in (0, 1)),
                "ptr": addr,
                "raw_hex_pp": raw_pp.hex().upper(),
                "raw_hex_p": raw_p.hex().upper(),
                "ascii_hint_pp_256": ascii_hint_pp,
                "ascii_hint_p_256": ascii_hint_p,
                "last_err": last_err,
                "err_str": err_str,
            }
        )
    finally:
        try:
            fn_close(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        fn_destroy(h)


def _extract_ascii_strings(b: bytes, min_len: int = 5):
    out = []
    cur = bytearray()
    for x in b:
        if 32 <= x < 127:
            cur.append(x)
        else:
            if len(cur) >= min_len:
                out.append(cur.decode("ascii", "ignore"))
            cur.clear()
    if len(cur) >= min_len:
        out.append(cur.decode("ascii", "ignore"))
    seen = set()
    uniq = []
    for s in out:
        if s not in seen:
            seen.add(s)
            uniq.append(s)
    return uniq


def cmd_ustor_get_bootinfo_raw(repo_root: str, index: int, size: int):
    """
    Read boot info bytes and extract printable hints (often contains version/build id).
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")
    if size <= 0 or size > 4096:
        raise ValueError("size must be 1..4096")

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        _unused_read_flash_id,
        _unused_get_ufd,
        fn_get_boot_info,
        *_unused_tail,
    ) = _ustor_bind_basic(dll)

    h = fn_create(0, 0)
    if not h:
        _ok({"create_ok": False, "index": index, "read_ok": False})
        return
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        if rc_open != 1:
            last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
            err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
            err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
            _ok({"create_ok": True, "index": index, "open_ok": False, "open_rc": rc_open, "last_err": last_err, "err_str": err_str})
            return

        buf = (ctypes.c_ubyte * size)()
        rc = int(fn_get_boot_info(h, ctypes.c_ubyte(index), buf, ctypes.c_ushort(size)))
        last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
        err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""

        data = bytes(buf)
        strings = _extract_ascii_strings(data, min_len=5)
        _ok(
            {
                "create_ok": True,
                "index": index,
                "open_ok": True,
                "read_rc": rc,
                "read_ok": rc == 1,
                "bootinfo_hex": data.hex().upper(),
                "ascii_strings": strings[:80],
                "last_err": last_err,
                "err_str": err_str,
            }
        )
    finally:
        try:
            fn_close(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        fn_destroy(h)


def cmd_ustor_read_config(repo_root: str, index: int):
    """
    Attempt to load device config from EEPROM / external ROM.
    This is likely a prerequisite step performed by the vendor GUI before reading
    other metadata.
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        _unused_read_flash_id,
        _unused_get_ufd,
        _unused_get_boot,
        fn_read_cfg_eeprom,
        fn_read_cfg_extrom,
        *_unused_tail,
    ) = _ustor_bind_basic(dll)

    h = fn_create(0, 0)
    if not h:
        _ok({"create_ok": False, "index": index, "open_ok": False})
        return
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        if rc_open != 1:
            last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
            err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
            err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
            _ok({"create_ok": True, "index": index, "open_ok": False, "open_rc": rc_open, "last_err": last_err, "err_str": err_str})
            return

        rc_eep = int(fn_read_cfg_eeprom(h, ctypes.c_ubyte(index)))
        last_err1 = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw1 = fn_err_str(h, ctypes.c_ubyte(index))
        err_str1 = err_str_raw1.decode("utf-8", "ignore") if err_str_raw1 else ""

        # External ROM params unknown; try a safe default (0,0). If it crashes we'd see process exit.
        rc_ext = int(fn_read_cfg_extrom(h, ctypes.c_ubyte(index), 0, 0))
        last_err2 = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw2 = fn_err_str(h, ctypes.c_ubyte(index))
        err_str2 = err_str_raw2.decode("utf-8", "ignore") if err_str_raw2 else ""

        _ok(
            {
                "create_ok": True,
                "index": index,
                "open_ok": True,
                "rc_eeprom": rc_eep,
                "last_err_eeprom": last_err1,
                "err_str_eeprom": err_str1,
                "rc_extrom": rc_ext,
                "last_err_extrom": last_err2,
                "err_str_extrom": err_str2,
            }
        )
    finally:
        try:
            fn_close(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        fn_destroy(h)


def _find_patterns(raw: bytes, patterns: list[str]):
    hits = []
    upper_hex = raw.hex().upper()
    for p in patterns:
        p0 = str(p)
        # ASCII search
        try:
            b = p0.encode("ascii", "ignore")
        except Exception:
            b = b""
        if b and raw.find(b) >= 0:
            hits.append({"pattern": p0, "type": "ascii"})
            continue
        # Hex-digit search (e.g., 1209 -> 0x12 0x09 might appear as bytes)
        if p0.isdigit() and len(p0) == 4:
            try:
                v = int(p0, 16)
                b2 = bytes([(v >> 8) & 0xFF, v & 0xFF])
                if raw.find(b2) >= 0:
                    hits.append({"pattern": p0, "type": "u16be"})
            except Exception:
                pass
        # Also allow searching in hex string representation
        if p0.upper() in upper_hex:
            hits.append({"pattern": p0, "type": "hexstr"})
    return hits


def cmd_ustor_read_eepdata_extrom(repo_root: str, index: int, offset: int, length: int):
    """
    Read "EEP data" from External ROM (offset/len) and search for known IDs like 1209/1532.
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")
    if offset < 0 or offset > 0xFFFFFFFF:
        raise ValueError("offset out of range")
    if length <= 0 or length > 4096:
        raise ValueError("length must be 1..4096")

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        _fn_read_flash_id,
        _fn_get_ufd_fw_info,
        _fn_get_boot_info,
        _fn_read_cfg_eeprom,
        _fn_read_cfg_extrom,
        fn_read_eep_extrom,
        _fn_get_serial,
    ) = _ustor_bind_basic(dll)

    h = fn_create(0, 0)
    if not h:
        _ok({"create_ok": False, "index": index, "read_ok": False})
        return
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        if rc_open != 1:
            last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
            err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
            err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
            _ok({"create_ok": True, "index": index, "open_ok": False, "open_rc": rc_open, "last_err": last_err, "err_str": err_str})
            return

        buf = (ctypes.c_ubyte * length)()
        rc = int(fn_read_eep_extrom(h, ctypes.c_ubyte(index), ctypes.c_uint32(offset), buf, ctypes.c_int(length)))
        last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
        err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""

        data = bytes(buf)
        hits = _find_patterns(data, ["1209", "1532", "1536", "1539"])
        strings = _extract_ascii_strings(data, min_len=4)
        _ok(
            {
                "create_ok": True,
                "index": index,
                "open_ok": True,
                "read_rc": rc,
                "read_ok": rc == 1,
                "offset": offset,
                "len": length,
                "raw_hex": data.hex().upper(),
                "ascii_strings": strings[:120],
                "pattern_hits": hits,
                "last_err": last_err,
                "err_str": err_str,
            }
        )
    finally:
        try:
            fn_close(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        fn_destroy(h)


def cmd_ustor_get_serial(repo_root: str, index: int):
    """
    Read device serial number string (often includes 1209-like digits).
    """
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        _fn_read_flash_id,
        _fn_get_ufd_fw_info,
        _fn_get_boot_info,
        _fn_read_cfg_eeprom,
        _fn_read_cfg_extrom,
        _fn_read_eep_extrom,
        fn_get_serial,
    ) = _ustor_bind_basic(dll)

    h = fn_create(0, 0)
    if not h:
        _ok({"create_ok": False, "index": index, "read_ok": False})
        return
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        if rc_open != 1:
            last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
            err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
            err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
            _ok({"create_ok": True, "index": index, "open_ok": False, "open_rc": rc_open, "last_err": last_err, "err_str": err_str})
            return

        buf = ctypes.create_string_buffer(256)
        rc = int(fn_get_serial(h, ctypes.c_ubyte(index), ctypes.cast(buf, ctypes.c_char_p)))
        last_err = int(fn_last_err(h, ctypes.c_ubyte(index)))
        err_str_raw = fn_err_str(h, ctypes.c_ubyte(index))
        err_str = err_str_raw.decode("utf-8", "ignore") if err_str_raw else ""
        ser = buf.value.decode("ascii", "ignore")
        _ok(
            {
                "create_ok": True,
                "index": index,
                "open_ok": True,
                "read_rc": rc,
                "read_ok": rc == 1,
                "serial": ser,
                "serial_digits": "".join(ch for ch in ser if ch.isdigit())[:64],
                "last_err": last_err,
                "err_str": err_str,
            }
        )
    finally:
        try:
            fn_close(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        fn_destroy(h)


def _ustor_try_get_firmware_size(dll, h, idx: int) -> dict:
    """
    UstorGetFirmwareSize mangling: ?UstorGetFirmwareSize@@YAHPAXEPAK1@Z
    Try a few plausible prototypes; return diagnostic dict (never raises).
    """
    fn = getattr(dll, "?UstorGetFirmwareSize@@YAHPAXEPAK1@Z")
    fn.restype = ctypes.c_int
    out = {"export": "UstorGetFirmwareSize", "attempts": []}

    def _one(tag, argtypes, call):
        try:
            fn.argtypes = argtypes
            rc = int(call())
            out["attempts"].append({"tag": tag, "rc": rc, "ok": True})
            return rc
        except Exception as e:
            out["attempts"].append({"tag": tag, "ok": False, "error": str(e)})
            return None

    a = ctypes.c_uint32(0)
    b = ctypes.c_uint32(0)
    _one(
        "PAKx1",
        [ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_uint32)],
        lambda: fn(h, ctypes.c_ubyte(idx), ctypes.byref(a)),
    )
    _one(
        "PAKx2",
        [ctypes.c_void_p, ctypes.c_ubyte, ctypes.POINTER(ctypes.c_uint32), ctypes.POINTER(ctypes.c_uint32)],
        lambda: fn(h, ctypes.c_ubyte(idx), ctypes.byref(a), ctypes.byref(b)),
    )
    out["a"] = int(a.value)
    out["b"] = int(b.value)
    return out


def _ustor_erase_external_rom(dll, h, idx: int) -> int:
    fn = getattr(dll, "?UstorEraseExternalROM@@YAHPAXE@Z")
    fn.restype = ctypes.c_int
    fn.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]
    return int(fn(h, ctypes.c_ubyte(idx)))


def _ustor_start_boot_code(dll, h, idx: int) -> int:
    """?UstorStartBootCode@@YAHPAXE@Z — vendor may require this before external ROM erase/program."""
    fn = getattr(dll, "?UstorStartBootCode@@YAHPAXE@Z")
    fn.restype = ctypes.c_int
    fn.argtypes = [ctypes.c_void_p, ctypes.c_ubyte]
    return int(fn(h, ctypes.c_ubyte(idx)))


def _ustor_write_external_rom_chunk(dll, h, idx: int, offset: int, chunk: bytes) -> tuple[int, str]:
    """
    Try several ctypes signatures for ?UstorWriteExternalROM@@YAHPAXEKKPAE11H@Z.
    Returns (return_code, tag_used). Caller treats rc==1 as success (same convention as OpenDevice).
    """
    fn = getattr(dll, "?UstorWriteExternalROM@@YAHPAXEKKPAE11H@Z")
    fn.restype = ctypes.c_int
    n = len(chunk)
    if n <= 0:
        return 0, "empty"
    buf = (ctypes.c_ubyte * n)(*chunk)
    p = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))

    trials = [
        # Some builds use (length, flash_offset) instead of (offset, length) for the two DWORDs.
        (
            "KKPAEii_len_off",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int],
            lambda: fn(h, idx, n, offset, p, 0, 0),
        ),
        (
            "KKPAEii_0_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int],
            lambda: fn(h, idx, offset, n, p, 0, 0),
        ),
        (
            "KKPAEii_n_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int],
            lambda: fn(h, idx, offset, n, p, n, 0),
        ),
        (
            "KKPAEKK_0_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_uint32],
            lambda: fn(h, idx, offset, n, p, 0, 0),
        ),
        (
            "KKPAEKK_n_n",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_uint32],
            lambda: fn(h, idx, offset, n, p, n, n),
        ),
        (
            "KKPAEi_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int],
            lambda: fn(h, idx, offset, n, p, 0),
        ),
    ]

    last_rc = -999
    last_tag = "none"
    for tag, argtypes, call in trials:
        try:
            fn.argtypes = argtypes
            last_rc = int(call())
            last_tag = tag
            if last_rc == 1:
                return last_rc, tag
        except ctypes.ArgumentError:
            continue
        except Exception:
            continue
    return last_rc, last_tag


def _ustor_read_external_rom_chunk(dll, h, idx: int, offset: int, length: int) -> tuple[int, bytes, str]:
    """
    ?UstorReadExternalROM@@YAHPAXEKKPAE11H@Z — pair to WriteExternalROM; use for post-write verify.
    """
    fn = getattr(dll, "?UstorReadExternalROM@@YAHPAXEKKPAE11H@Z")
    fn.restype = ctypes.c_int
    if length <= 0:
        return 0, b"", "empty"
    buf = (ctypes.c_ubyte * length)()
    p = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    L = int(length)

    trials = [
        (
            "KKPAEii_len_off",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int],
            lambda: fn(h, idx, L, offset, p, 0, 0),
        ),
        (
            "KKPAEii_0_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int],
            lambda: fn(h, idx, offset, L, p, 0, 0),
        ),
        (
            "KKPAEii_n_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int, ctypes.c_int],
            lambda: fn(h, idx, offset, L, p, L, 0),
        ),
        (
            "KKPAEKK_0_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_uint32],
            lambda: fn(h, idx, offset, L, p, 0, 0),
        ),
        (
            "KKPAEKK_lo",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_uint32],
            lambda: fn(h, idx, L, offset, p, 0, 0),
        ),
        (
            "KKPAEi_0",
            [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int],
            lambda: fn(h, idx, offset, L, p, 0),
        ),
    ]

    last_rc = -999
    last_tag = "none"
    for tag, argtypes, call in trials:
        try:
            fn.argtypes = argtypes
            last_rc = int(call())
            last_tag = tag
            if last_rc == 1:
                return last_rc, bytes(buf), tag
        except ctypes.ArgumentError:
            continue
        except Exception:
            continue
    return last_rc, bytes(buf), last_tag


def _ustor_write_firmware_chunk(dll, h, idx: int, offset: int, chunk: bytes) -> tuple[int, str]:
    """Fallback: UstorWriteFirmware overloads (may target a different region than ExternalROM)."""
    names = [
        "?UstorWriteFirmware@@YAHPAXEKPAE11H@Z",
        "?UstorWriteFirmware@@YAHPAXEKPAEK11H@Z",
        "?UstorWriteFirmware@@YAHPAXEKPAEKK11H@Z",
    ]
    n = len(chunk)
    buf = (ctypes.c_ubyte * n)(*chunk)
    p = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    last_rc = -999
    last_tag = "none"

    trials = []
    for m in names:
        trials.append(
            (
                m + ":EKPAEK",
                m,
                [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32],
                lambda mm=m: getattr(dll, mm)(h, idx, offset, p, n),
            )
        )
        trials.append(
            (
                m + ":EKPAEKii",
                m,
                [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_int, ctypes.c_int],
                lambda mm=m: getattr(dll, mm)(h, idx, offset, p, n, 0, 0),
            )
        )
        trials.append(
            (
                m + ":EKPAEKKi",
                m,
                [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_uint32, ctypes.c_int],
                lambda mm=m: getattr(dll, mm)(h, idx, offset, p, n, n, 0),
            )
        )

    for tag, mname, argtypes, call in trials:
        try:
            fn = getattr(dll, mname)
            fn.restype = ctypes.c_int
            fn.argtypes = argtypes
            last_rc = int(call())
            last_tag = tag
            if last_rc == 1:
                return last_rc, tag
        except Exception:
            continue
    return last_rc, last_tag


def _ustor_read_firmware_chunk(dll, h, idx: int, offset: int, length: int) -> tuple[int, bytes, str]:
    """Best-effort read-back for verification."""
    names = [
        "?UstorReadFirmware@@YAHPAXEKPAE11H@Z",
        "?UstorReadFirmware@@YAHPAXEKPAEK11H@Z",
        "?UstorReadFirmware@@YAHPAXEKPAEKK11H@Z",
    ]
    buf = (ctypes.c_ubyte * length)()
    p = ctypes.cast(buf, ctypes.POINTER(ctypes.c_ubyte))
    last_rc = -999
    last_tag = "none"

    trials = []
    for m in names:
        trials.append(
            (m + ":5", m, [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_int], lambda mm=m: getattr(dll, mm)(h, idx, offset, p, length))
        )
        trials.append(
            (
                m + ":7",
                m,
                [ctypes.c_void_p, ctypes.c_ubyte, ctypes.c_uint32, ctypes.POINTER(ctypes.c_ubyte), ctypes.c_uint32, ctypes.c_int, ctypes.c_int],
                lambda mm=m: getattr(dll, mm)(h, idx, offset, p, length, length, 0),
            )
        )

    for tag, mname, argtypes, call in trials:
        try:
            fn = getattr(dll, mname)
            fn.restype = ctypes.c_int
            fn.argtypes = argtypes
            last_rc = int(call())
            last_tag = tag
            if last_rc == 1:
                return last_rc, bytes(buf), tag
        except Exception:
            continue
    return last_rc, bytes(buf), last_tag


def _verify_written_image_prefix(
    dll,
    h,
    idx: int,
    image: bytes,
    vlen: int,
    fn_read_eep_extrom,
) -> tuple[bool, dict]:
    """
    Prefer ReadExternalROM (same family as WriteExternalROM), then EEPROM extrom path, then ReadFirmware.
    """
    exp = image[:vlen]
    attempts: list[dict] = []

    rr, got, rtag = _ustor_read_external_rom_chunk(dll, h, idx, 0, vlen)
    ok = rr == 1 and got == exp
    attempts.append({"api": "ReadExternalROM", "read_rc": rr, "read_tag": rtag, "match": ok})
    if ok:
        return True, {"cmp_len": vlen, "attempts": attempts, "matched_via": "ReadExternalROM"}

    buf = (ctypes.c_ubyte * vlen)()
    rc = int(
        fn_read_eep_extrom(
            h,
            ctypes.c_ubyte(idx),
            ctypes.c_uint32(0),
            buf,
            ctypes.c_int(vlen),
        )
    )
    got2 = bytes(buf)
    ok2 = rc == 1 and got2 == exp
    attempts.append({"api": "ReadEepDataFromExternalROM", "read_rc": rc, "match": ok2})
    if ok2:
        return True, {"cmp_len": vlen, "attempts": attempts, "matched_via": "ReadEepDataFromExternalROM"}

    rr3, got3, rtag3 = _ustor_read_firmware_chunk(dll, h, idx, 0, vlen)
    ok3 = rr3 == 1 and got3 == exp
    attempts.append({"api": "ReadFirmware", "read_rc": rr3, "read_tag": rtag3, "match": ok3})
    if ok3:
        return True, {"cmp_len": vlen, "attempts": attempts, "matched_via": "ReadFirmware"}

    return False, {"cmp_len": vlen, "attempts": attempts}


def cmd_ustor_write_external_rom(
    repo_root: str,
    index: int,
    file_path: str,
    chunk_size: int,
    do_erase: bool,
    do_verify: bool,
    dry_run: bool,
    simulate_success: bool = False,
    prep_boot: bool = True,
    continue_on_erase_fail: bool = False,
    allow_verify_fail: bool = False,
):
    if index < 0 or index > 255:
        raise ValueError("index must be 0..255")
    fp = os.path.abspath(file_path)
    if not os.path.exists(fp):
        raise FileNotFoundError(fp)
    total = os.path.getsize(fp)
    if total <= 0 or total > 1024 * 1024:
        raise ValueError("unsupported firmware file size (expected <= 1MiB, typical 65536)")
    cs = max(256, min(65536, int(chunk_size)))

    with open(fp, "rb") as f:
        image = f.read()

    if simulate_success:
        _ndjson(
            {
                "type": "event",
                "phase": "start",
                "index": index,
                "file": fp,
                "total": total,
                "chunk": cs,
                "erase": do_erase,
                "verify": do_verify,
                "dry_run": False,
                "simulate_success": True,
                "note": "No ustor.dll / no USB; for automated UI or pipeline testing only.",
            }
        )
        _ndjson({"type": "event", "phase": "erase", "erase_rc": 1, "simulate_success": True})
        written = 0
        while written < total:
            n = min(cs, total - written)
            written += n
            pct = int(written * 100 / total) if total else 100
            _ndjson(
                {
                    "type": "progress",
                    "written": written,
                    "total": total,
                    "pct": pct,
                    "writer": "SIMULATE",
                    "tag": "simulate_success",
                }
            )
        if do_verify:
            vlen = min(512, total)
            _ndjson(
                {
                    "type": "verify",
                    "ok": True,
                    "detail": {
                        "simulate_success": True,
                        "cmp_len": vlen,
                        "match": True,
                        "sha256_prefix": hashlib.sha256(image).hexdigest()[:16],
                    },
                }
            )
        _ndjson(
            {
                "type": "done",
                "ok": True,
                "total": total,
                "erase_rc": 1,
                "writer": "SIMULATE",
                "verified": bool(do_verify),
                "verify_ok": True if do_verify else None,
                "simulate_success": True,
            }
        )
        return 0

    dll = _load_dll(repo_root)
    (
        fn_create,
        fn_destroy,
        fn_open,
        fn_close,
        fn_last_err,
        fn_err_str,
        _fn_read_flash_id,
        _fn_get_ufd_fw_info,
        _fn_get_boot_info,
        fn_read_cfg_eeprom,
        fn_read_cfg_extrom,
        fn_read_eep_extrom,
        _fn_get_serial,
    ) = _ustor_bind_basic(dll)

    def _err_str(i: int) -> str:
        raw = fn_err_str(h, ctypes.c_ubyte(i))
        try:
            return raw.decode("utf-8", "ignore") if raw else ""
        except Exception:
            return ""

    _ndjson(
        {
            "type": "event",
            "phase": "start",
            "index": index,
            "file": fp,
            "total": total,
            "chunk": cs,
            "erase": do_erase,
            "verify": do_verify,
            "dry_run": dry_run,
            "prep_boot": prep_boot,
            "continue_on_erase_fail": continue_on_erase_fail,
            "allow_verify_fail": allow_verify_fail,
        }
    )

    h = fn_create(0, 0)
    if not h:
        _ndjson({"type": "error", "message": "UstorCreateDeviceList failed"})
        return 2
    try:
        rc_open = int(fn_open(h, ctypes.c_ubyte(index)))
        if rc_open != 1:
            _ndjson(
                {
                    "type": "error",
                    "message": "UstorOpenDevice failed",
                    "open_rc": rc_open,
                    "last_err": int(fn_last_err(h, ctypes.c_ubyte(index))),
                    "err_str": _err_str(index),
                }
            )
            return 3

        sz_info = _ustor_try_get_firmware_size(dll, h, index)
        _ndjson({"type": "event", "phase": "firmware_size_probe", "detail": sz_info})

        # Same precondition sequence as vendor-oriented read-config path (best effort).
        try:
            fn_read_cfg_eeprom(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        try:
            fn_read_cfg_extrom(h, ctypes.c_ubyte(index), 0, 0)
        except Exception:
            pass

        if prep_boot:
            try:
                rc_sb = _ustor_start_boot_code(dll, h, index)
                le_sb = int(fn_last_err(h, ctypes.c_ubyte(index)))
                es_sb = _err_str(index)
                _ndjson(
                    {
                        "type": "event",
                        "phase": "start_boot_code",
                        "rc": rc_sb,
                        "last_err": le_sb,
                        "err_str": es_sb,
                    }
                )
            except Exception as e:
                _ndjson({"type": "event", "phase": "start_boot_code", "error": str(e)})

        if dry_run:
            _ndjson({"type": "done", "ok": True, "dry_run": True, "message": "Open + config pre-read OK; no erase/write performed."})
            return 0

        erase_rc = None
        if do_erase:
            erase_rc = _ustor_erase_external_rom(dll, h, index)
            le = int(fn_last_err(h, ctypes.c_ubyte(index)))
            es = _err_str(index)
            _ndjson({"type": "event", "phase": "erase", "erase_rc": erase_rc, "last_err": le, "err_str": es})
            if erase_rc != 1:
                if continue_on_erase_fail:
                    _ndjson(
                        {
                            "type": "event",
                            "phase": "erase_warning",
                            "erase_rc": erase_rc,
                            "message": "continue_on_erase_fail: proceeding to write despite erase_rc!=1",
                        }
                    )
                else:
                    _ndjson(
                        {
                            "type": "error",
                            "message": "UstorEraseExternalROM did not return success (rc!=1). Aborting write. Try --continue-on-erase-fail or --no-erase.",
                            "erase_rc": erase_rc,
                        }
                    )
                    return 4

        written = 0
        writer = "UstorWriteExternalROM"
        while written < total:
            n = min(cs, total - written)
            piece = image[written : written + n]
            rc_w, tag = _ustor_write_external_rom_chunk(dll, h, index, written, piece)
            if rc_w != 1:
                rc2, tag2 = _ustor_write_firmware_chunk(dll, h, index, written, piece)
                if rc2 == 1:
                    rc_w, tag = rc2, "fallback:" + tag2
                    writer = "UstorWriteFirmware"
                else:
                    _ndjson(
                        {
                            "type": "error",
                            "message": "Write chunk failed (ExternalROM and Firmware fallbacks)",
                            "offset": written,
                            "len": n,
                            "write_rc": rc_w,
                            "write_tag": tag,
                            "fallback_rc": rc2,
                            "fallback_tag": tag2,
                            "last_err": int(fn_last_err(h, ctypes.c_ubyte(index))),
                            "err_str": _err_str(index),
                        }
                    )
                    return 5

            written += n
            pct = int(written * 100 / total) if total else 100
            _ndjson({"type": "progress", "written": written, "total": total, "pct": pct, "writer": writer, "tag": tag})

        verify_ok = None
        verify_detail = None
        if do_verify:
            vlen = min(512, total)
            verify_ok, verify_detail = _verify_written_image_prefix(dll, h, index, image, vlen, fn_read_eep_extrom)
            _ndjson({"type": "verify", "ok": verify_ok, "detail": verify_detail})
            if not verify_ok:
                if allow_verify_fail:
                    _ndjson(
                        {
                            "type": "event",
                            "phase": "verify_failed_allowed",
                            "message": "Read-back mismatch but allow_verify_fail set; exit 0 if chunks reported success — confirm on device / vendor tool.",
                        }
                    )
                else:
                    _ndjson(
                        {
                            "type": "error",
                            "message": "Post-write verification failed. Try --allow-verify-fail to accept, or --no-verify to skip check.",
                            "hint": verify_detail.get("attempts"),
                        }
                    )
                    return 6

        _ndjson(
            {
                "type": "done",
                "ok": True,
                "total": total,
                "erase_rc": erase_rc,
                "writer": writer,
                "verified": bool(do_verify),
                "verify_ok": verify_ok,
                "verify_relaxed": bool(allow_verify_fail and do_verify and verify_ok is False),
            }
        )
        return 0
    finally:
        try:
            fn_close(h, ctypes.c_ubyte(index))
        except Exception:
            pass
        fn_destroy(h)


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--repo-root", default=os.getcwd())
    sub = ap.add_subparsers(dest="cmd", required=True)

    sub.add_parser("probe")

    p_exports = sub.add_parser("list-exports")
    p_exports.add_argument("--limit", type=int, default=9999)

    p_usb = sub.add_parser("usb-scan")
    p_usb.add_argument("--vid", default="")

    sub.add_parser("ustor-smoke")

    p_oc = sub.add_parser("ustor-open-close")
    p_oc.add_argument("--index", type=int, default=0)

    p_fid = sub.add_parser("ustor-read-flashid")
    p_fid.add_argument("--index", type=int, default=0)
    p_fid.add_argument("--len", type=int, default=8)

    p_fwraw = sub.add_parser("ustor-get-fwinfo-raw")
    p_fwraw.add_argument("--index", type=int, default=0)
    p_fwraw.add_argument("--size", type=int, default=256)

    p_boot = sub.add_parser("ustor-get-bootinfo-raw")
    p_boot.add_argument("--index", type=int, default=0)
    p_boot.add_argument("--size", type=int, default=512)

    p_cfg = sub.add_parser("ustor-read-config")
    p_cfg.add_argument("--index", type=int, default=0)

    p_eepx = sub.add_parser("ustor-read-eep-extrom")
    p_eepx.add_argument("--index", type=int, default=0)
    p_eepx.add_argument("--offset", type=int, default=0)
    p_eepx.add_argument("--len", type=int, default=512)

    p_ser = sub.add_parser("ustor-get-serial")
    p_ser.add_argument("--index", type=int, default=0)

    sub.add_parser("gl3224-detect")
    p_pf = sub.add_parser("gl3224-preflight")
    p_pf.add_argument("--index", type=int, default=0)

    p_wrom = sub.add_parser("ustor-write-external-rom")
    p_wrom.add_argument("--index", type=int, default=0)
    p_wrom.add_argument("--file", required=True, help="Firmware image path (.bin)")
    p_wrom.add_argument("--chunk", type=int, default=4096)
    p_wrom.add_argument("--erase", action=argparse.BooleanOptionalAction, default=True)
    p_wrom.add_argument("--verify", action=argparse.BooleanOptionalAction, default=True)
    p_wrom.add_argument("--dry-run", action="store_true")
    p_wrom.add_argument(
        "--simulate-success",
        action="store_true",
        help="Do not load DLL or touch USB; emit successful NDJSON (for CI / GUI pipe tests).",
    )
    p_wrom.add_argument("--prep-boot", action=argparse.BooleanOptionalAction, default=True, help="Call UstorStartBootCode before erase (default on).")
    p_wrom.add_argument(
        "--continue-on-erase-fail",
        action="store_true",
        help="If erase returns rc!=1, still attempt write (risky; for diagnosis).",
    )
    p_wrom.add_argument(
        "--allow-verify-fail",
        action="store_true",
        help="If all write chunks returned rc==1 but read-back mismatches, exit 0 anyway (check device).",
    )

    args = ap.parse_args()
    repo_root = os.path.abspath(args.repo_root)

    try:
        if args.cmd == "probe":
            cmd_probe(repo_root)
            return 0
        if args.cmd == "list-exports":
            cmd_list_exports(repo_root, args.limit)
            return 0
        if args.cmd == "usb-scan":
            cmd_usb_scan(str(args.vid or "").strip() or None)
            return 0
        if args.cmd == "ustor-smoke":
            cmd_ustor_smoke(repo_root)
            return 0
        if args.cmd == "ustor-open-close":
            cmd_ustor_open_close(repo_root, int(args.index))
            return 0
        if args.cmd == "ustor-read-flashid":
            cmd_ustor_read_flash_id(repo_root, int(args.index), int(args.len))
            return 0
        if args.cmd == "ustor-get-fwinfo-raw":
            cmd_ustor_get_fwinfo_raw(repo_root, int(args.index), int(args.size))
            return 0
        if args.cmd == "ustor-get-bootinfo-raw":
            cmd_ustor_get_bootinfo_raw(repo_root, int(args.index), int(args.size))
            return 0
        if args.cmd == "ustor-read-config":
            cmd_ustor_read_config(repo_root, int(args.index))
            return 0
        if args.cmd == "ustor-read-eep-extrom":
            cmd_ustor_read_eepdata_extrom(repo_root, int(args.index), int(args.offset), int(args.len))
            return 0
        if args.cmd == "ustor-get-serial":
            cmd_ustor_get_serial(repo_root, int(args.index))
            return 0
        if args.cmd == "gl3224-detect":
            cmd_gl3224_detect(repo_root)
            return 0
        if args.cmd == "gl3224-preflight":
            cmd_gl3224_preflight(repo_root, int(args.index))
            return 0
        if args.cmd == "ustor-write-external-rom":
            return int(
                cmd_ustor_write_external_rom(
                    repo_root,
                    int(args.index),
                    str(args.file),
                    int(args.chunk),
                    bool(args.erase),
                    bool(args.verify),
                    bool(args.dry_run),
                    bool(args.simulate_success),
                    bool(args.prep_boot),
                    bool(args.continue_on_erase_fail),
                    bool(args.allow_verify_fail),
                )
            )
        _err(f"unknown cmd: {args.cmd}")
        return 2
    except Exception as e:
        _err(str(e), detail=traceback.format_exc())
        return 1


if __name__ == "__main__":
    raise SystemExit(main())

