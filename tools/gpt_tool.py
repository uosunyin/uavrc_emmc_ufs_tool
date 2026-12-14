import argparse
import errno
import hashlib
import json
import os
import struct
import sys
import time
import uuid
from dataclasses import dataclass
from typing import BinaryIO, List, Optional, Tuple


SECTOR_SIZE = 512
DEFAULT_CHUNK_SIZE = 1024 * 1024  # 1MB


def _darwin_disk_n(path: str) -> Optional[str]:
    name = os.path.basename(str(path or "").strip())
    if name.startswith("rdisk") and name[5:].isdigit():
        return name[5:]
    if name.startswith("disk") and name[4:].isdigit():
        return name[4:]
    return None


def device_open_candidates(path: str) -> List[str]:
    """Prefer raw rdisk, then buffered disk, on Darwin whole-disk nodes."""
    raw = (path or "").strip()
    if sys.platform != "darwin":
        return [raw] if raw else []
    n = _darwin_disk_n(raw)
    if n is None:
        return [raw] if raw else []
    rdisk, disk = f"/dev/rdisk{n}", f"/dev/disk{n}"
    requested = raw if raw.startswith("/dev/") else rdisk
    ordered = [requested, rdisk, disk]
    out: List[str] = []
    for cand in ordered:
        if cand in out:
            continue
        if os.path.exists(cand) or cand == requested:
            out.append(cand)
    return out or [raw]


def _authopen_fd(path: str, flags: int) -> Optional[int]:
    """Ask Apple's authopen for an fd (TCC-aware). Fail-soft."""
    authopen = "/usr/libexec/authopen"
    if sys.platform != "darwin" or not os.path.isfile(authopen):
        return None
    import array
    import socket
    import subprocess

    sp0 = sp1 = None
    proc = None
    try:
        sp0, sp1 = socket.socketpair(socket.AF_UNIX, socket.SOCK_STREAM)
        proc = subprocess.Popen(
            [authopen, "-o", str(int(flags)), path],
            stdin=subprocess.DEVNULL,
            stdout=sp1.fileno(),
            stderr=subprocess.DEVNULL,
            close_fds=True,
            pass_fds=(sp1.fileno(),),
        )
        sp1.close()
        sp1 = None
        _msg, anc, _flg, _addr = sp0.recvmsg(1, socket.CMSG_SPACE(array.array("i").itemsize))
        rc = proc.wait()
        proc = None
        if rc != 0:
            return None
        for level, typ, data in anc:
            if level == socket.SOL_SOCKET and typ == socket.SCM_RIGHTS:
                fds = array.array("i")
                fds.frombytes(data[: fds.itemsize])
                if fds:
                    return int(fds[0])
        return None
    except Exception:
        return None
    finally:
        if proc is not None:
            try:
                proc.kill()
            except Exception:
                pass
        for sock in (sp0, sp1):
            if sock is None:
                continue
            try:
                sock.close()
            except Exception:
                pass


def open_raw_device(path: str, mode: str = "rb"):
    """Open a whole-disk node. Darwin retries rdisk → disk, then authopen."""
    if sys.platform != "darwin":
        return open(path, mode, buffering=0)
    write = ("+" in mode) or (mode.startswith("w"))
    flags = os.O_RDWR if write else os.O_RDONLY
    last: Optional[OSError] = None
    for cand in device_open_candidates(path):
        try:
            fd = os.open(cand, flags)
            return os.fdopen(fd, mode, buffering=0)
        except OSError as e:
            last = e
    if last is not None and last.errno in (errno.EPERM, errno.EACCES, errno.EBUSY):
        fd = _authopen_fd(path, flags)
        if fd is not None:
            return os.fdopen(fd, mode, buffering=0)
        extra = (
            " macOS denied whole-disk open (Errno %s). Unmount the volume in Finder "
            "or grant Full Disk Access, then retry."
        ) % (last.errno,)
        raise OSError(last.errno, os.strerror(last.errno) + extra, path) from last
    if last is not None:
        raise last
    raise OSError(errno.ENOENT, "No such device", path)


def resolve_disk_device_path(disk: Optional[int] = None, device: Optional[str] = None) -> str:
    """Resolve --disk N / --device PATH to an OS device path."""
    dev = (device or "").strip()
    if dev:
        if os.name != "nt" and not (dev.startswith("/dev/") or os.path.exists(dev)):
            # Allow "disk4" / "rdisk4" / "4" on macOS/Linux
            if dev.isdigit():
                n = int(dev)
                rpath = f"/dev/rdisk{n}"
                return rpath if os.path.exists(rpath) else f"/dev/disk{n}"
            if dev.startswith("rdisk"):
                return f"/dev/{dev}"
            if dev.startswith("disk"):
                rpath = f"/dev/r{dev}"
                return rpath if os.path.exists(rpath) else f"/dev/{dev}"
        return dev
    if disk is None:
        raise ValueError("Provide --disk N or --device PATH")
    n = int(disk)
    if sys.platform == "darwin" or sys.platform.startswith("linux"):
        rpath = f"/dev/rdisk{n}" if sys.platform == "darwin" else f"/dev/sd"  # linux uses --device
        if sys.platform == "darwin":
            return rpath if os.path.exists(rpath) else f"/dev/disk{n}"
        # Linux: prefer explicit --device; fall back to /dev/sdX is unsafe — use loop numbering
        return f"/dev/disk{n}"
    return rf"\\.\PhysicalDrive{n}"


def _guid_from_le_bytes(b16: bytes) -> str:
    # GPT stores GUID in little-endian mixed fields (first 3 fields LE, last 8 bytes as-is)
    d1, d2, d3, d4 = struct.unpack("<IHH8s", b16)
    hex4 = d4.hex()
    g = f"{d1:08x}-{d2:04x}-{d3:04x}-{hex4[0:4]}-{hex4[4:]}"
    return str(uuid.UUID(g))


def _u16le_str(b: bytes) -> str:
    return b.decode("utf-16le", "ignore").rstrip("\x00")


@dataclass(frozen=True)
class GptHeader:
    revision: str
    header_size: int
    current_lba: int
    backup_lba: int
    first_usable_lba: int
    last_usable_lba: int
    disk_guid: str
    partition_entry_lba: int
    num_partition_entries: int
    partition_entry_size: int
    partition_array_crc32: int


@dataclass(frozen=True)
class GptPartition:
    index: int
    name: str
    type_guid: str
    unique_guid: str
    first_lba: int
    last_lba_inclusive: int
    attrs: int

    @property
    def sector_count(self) -> int:
        return self.last_lba_inclusive - self.first_lba + 1

    @property
    def start_offset_bytes(self) -> int:
        return self.first_lba * SECTOR_SIZE

    @property
    def size_bytes(self) -> int:
        return self.sector_count * SECTOR_SIZE


def _read_at(f: BinaryIO, offset: int, size: int) -> bytes:
    f.seek(offset)
    b = f.read(size)
    if len(b) != size:
        raise IOError(f"Short read at offset={offset} size={size} got={len(b)}")
    return b


def _parse_gpt_from_stream_at(f: BinaryIO, base: int) -> Tuple[GptHeader, List[GptPartition]]:
    """从可定位的二进制流解析 GPT；数据区从字节偏移 base 起视为 LBA0。"""
    mbr = _read_at(f, base + 0, SECTOR_SIZE)
    if mbr[510:512] != b"\x55\xAA":
        raise ValueError("Missing MBR signature 0x55AA at LBA0")

    hdr = _read_at(f, base + SECTOR_SIZE, SECTOR_SIZE)  # GPT header at LBA1
    if hdr[0:8] != b"EFI PART":
        raise ValueError("No GPT header signature 'EFI PART' at LBA1")

    rev, hsz, _crc, _res = struct.unpack("<IIII", hdr[8:24])
    cur_lba, backup_lba, first_usable, last_usable = struct.unpack("<QQQQ", hdr[24:56])
    disk_guid = _guid_from_le_bytes(hdr[56:72])
    part_lba = struct.unpack("<Q", hdr[72:80])[0]
    num_entries = struct.unpack("<I", hdr[80:84])[0]
    entry_size = struct.unpack("<I", hdr[84:88])[0]
    part_crc = struct.unpack("<I", hdr[88:92])[0]

    header = GptHeader(
        revision=hex(rev),
        header_size=hsz,
        current_lba=cur_lba,
        backup_lba=backup_lba,
        first_usable_lba=first_usable,
        last_usable_lba=last_usable,
        disk_guid=disk_guid,
        partition_entry_lba=part_lba,
        num_partition_entries=num_entries,
        partition_entry_size=entry_size,
        partition_array_crc32=part_crc,
    )

    max_read = 8 * 1024 * 1024
    read_bytes = num_entries * entry_size
    if read_bytes > max_read:
        read_bytes = max_read

    arr = _read_at(f, base + part_lba * SECTOR_SIZE, read_bytes)

    parts: List[GptPartition] = []
    for i in range(0, len(arr), entry_size):
        ent = arr[i : i + entry_size]
        if len(ent) < entry_size:
            break
        ptype = ent[0:16]
        if ptype == b"\x00" * 16:
            continue
        uniq = ent[16:32]
        first_lba = struct.unpack("<Q", ent[32:40])[0]
        last_lba = struct.unpack("<Q", ent[40:48])[0]
        attrs = struct.unpack("<Q", ent[48:56])[0]
        name = _u16le_str(ent[56 : 56 + 72])  # 36 UTF-16LE chars
        parts.append(
            GptPartition(
                index=len(parts),
                name=name,
                type_guid=_guid_from_le_bytes(ptype),
                unique_guid=_guid_from_le_bytes(uniq),
                first_lba=first_lba,
                last_lba_inclusive=last_lba,
                attrs=attrs,
            )
        )

    return header, parts


def parse_gpt_from_physicaldrive(physicaldrive_number: int) -> Tuple[GptHeader, List[GptPartition]]:
    disk_path = resolve_disk_device_path(disk=int(physicaldrive_number))
    with open_raw_device(disk_path, "rb") as f:
        return _parse_gpt_from_stream_at(f, 0)


def parse_gpt_from_device(device_path: str) -> Tuple[GptHeader, List[GptPartition]]:
    disk_path = resolve_disk_device_path(device=device_path)
    with open_raw_device(disk_path, "rb") as f:
        return _parse_gpt_from_stream_at(f, 0)


def parse_gpt_from_file(image_path: str, base_offset: int = 0) -> Tuple[GptHeader, List[GptPartition]]:
    """从镜像文件解析 GPT（例如全盘 dump 开头与物理盘布局一致）。"""
    if base_offset < 0:
        raise ValueError("base_offset must be non-negative")
    with open(image_path, "rb", buffering=0) as f:
        return _parse_gpt_from_stream_at(f, base_offset)


PROTECTED_ERASE_NAMES = frozenset({"gpt"})


def _is_protected_erase_name(name: str) -> bool:
    return (name or "").strip().lower() in PROTECTED_ERASE_NAMES


def _find_partition(parts: List[GptPartition], name: str) -> Optional[GptPartition]:
    name_l = name.lower()
    for p in parts:
        if p.name.lower() == name_l:
            return p
    return None


def _emit_stage(name: str, detail: str = "") -> None:
    """Emit a UI-facing stage line before PROGRESS starts (prepare / gpt / bench / transfer / verify)."""
    name = (name or "").strip() or "prepare"
    detail = (detail or "").replace("\n", " ").strip()
    if detail:
        print(f"STAGE name={name} detail={detail}", flush=True)
    else:
        print(f"STAGE name={name}", flush=True)


def _emit_progress(kind: str, done: int, total: int, start_ts: float) -> None:
    total_safe = total if total > 0 else 1
    pct = (done * 100.0) / total_safe
    elapsed = max(time.time() - start_ts, 1e-6)
    speed = done / elapsed
    print(
        f"PROGRESS kind={kind} done={done} total={total} percent={pct:.2f} speed_Bps={int(speed)}",
        flush=True,
    )


def _resolve_chunk_size(speed_mode: str, total_bytes: int, explicit_chunk: Optional[int]) -> int:
    """
    Resolve chunk size in bytes.
    Priority:
    1) explicit --chunk-size
    2) speed_mode mapping
    """
    if explicit_chunk is not None:
        if explicit_chunk <= 0:
            raise SystemExit("--chunk-size must be positive")
        return explicit_chunk

    mode = (speed_mode or "balanced").lower()
    if mode == "safe":
        return 256 * 1024
    if mode == "balanced":
        return 1024 * 1024
    if mode == "fast":
        return 4 * 1024 * 1024
    if mode == "auto":
        # Heuristic auto mode:
        # small jobs favor lower memory / stable IO,
        # large jobs favor bigger chunks for throughput.
        if total_bytes <= 64 * 1024 * 1024:
            return 256 * 1024
        if total_bytes <= 1024 * 1024 * 1024:
            return 1024 * 1024
        return 4 * 1024 * 1024
    raise SystemExit(f"Unsupported --speed-mode: {speed_mode}")


def _auto_benchmark_chunk_size(disk_path: str, offset: int, total_bytes: int) -> int:
    """
    Benchmark chunk sizes by reading a small probe window from target range.
    Returns the best chunk size.
    """
    _emit_stage("auto_bench", "start")
    candidates = [256 * 1024, 1024 * 1024, 4 * 1024 * 1024, 8 * 1024 * 1024]
    probe = min(total_bytes, 32 * 1024 * 1024)
    if probe <= 0:
        _emit_stage("auto_bench", "skip")
        return DEFAULT_CHUNK_SIZE

    best_chunk = DEFAULT_CHUNK_SIZE
    best_bps = -1.0

    with open_raw_device(disk_path, "rb") as f:
        for ch in candidates:
            start = time.time()
            remaining = probe
            f.seek(offset)
            read_ok = 0
            while remaining > 0:
                n = ch if remaining > ch else remaining
                b = f.read(n)
                if not b:
                    break
                read_ok += len(b)
                remaining -= len(b)
            elapsed = max(time.time() - start, 1e-6)
            bps = read_ok / elapsed
            print(
                f"AUTO_BENCH chunk_size={ch} probe={probe} read={read_ok} elapsed_s={elapsed:.4f} speed_Bps={int(bps)}",
                flush=True,
            )
            if bps > best_bps:
                best_bps = bps
                best_chunk = ch

    print(f"AUTO_BENCH selected_chunk_size={best_chunk} speed_Bps={int(best_bps)}", flush=True)
    _emit_stage("auto_bench", f"selected={best_chunk}")
    return best_chunk


def _add_speed_args(parser):
    parser.add_argument(
        "--speed-mode",
        default="balanced",
        choices=["auto", "safe", "balanced", "fast"],
        help="速度模式：auto/safe/balanced/fast（默认 balanced）",
    )
    parser.add_argument(
        "--chunk-size",
        help="块大小（字节，支持0x...或十进制）。设置后优先级高于 speed-mode",
    )


def _dump_range(
    disk_path: str,
    offset: int,
    size: int,
    out_path: str,
    chunk_size: int = 1024 * 1024,
    *,
    show_progress: bool = False,
    progress_kind: str = "dump",
) -> None:
    os.makedirs(os.path.dirname(out_path) or ".", exist_ok=True)
    if show_progress:
        _emit_stage("transfer", progress_kind or "read")
    with open_raw_device(disk_path, "rb") as f, open(out_path, "wb") as w:
        f.seek(offset)
        remaining = size
        done = 0
        start_ts = time.time()
        while remaining > 0:
            n = chunk_size if remaining > chunk_size else remaining
            b = f.read(n)
            if not b:
                break
            w.write(b)
            remaining -= len(b)
            done += len(b)
            if show_progress:
                _emit_progress(progress_kind, done, size, start_ts)
        if remaining != 0:
            raise IOError(f"Short read while dumping range. remaining={remaining}")
        if show_progress:
            _emit_progress(progress_kind, size, size, start_ts)


def _sha256_of_file(path: str, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk_size)
            if not b:
                break
            h.update(b)
    return h.hexdigest().upper()


def _sha256_of_range(disk_path: str, offset: int, size: int, chunk_size: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open_raw_device(disk_path, "rb") as f:
        f.seek(offset)
        remaining = size
        while remaining > 0:
            n = chunk_size if remaining > chunk_size else remaining
            b = f.read(n)
            if not b:
                raise IOError(f"Short read while hashing range. remaining={remaining}")
            h.update(b)
            remaining -= len(b)
    return h.hexdigest().upper()


def _sha256_of_padded_input(in_path: str, size: int, pad_to: int, pad_byte: int, chunk_size: int = 1024 * 1024) -> str:
    """
    Hash the first `size` bytes of input, then append padding bytes until total is a multiple of `pad_to`.
    """
    if pad_to <= 0:
        raise ValueError("pad_to must be positive")
    h = hashlib.sha256()
    remaining = size
    with open(in_path, "rb") as f:
        while remaining > 0:
            n = chunk_size if remaining > chunk_size else remaining
            b = f.read(n)
            if not b:
                raise IOError("Short read hashing input")
            h.update(b)
            remaining -= len(b)

    total = size
    rem = total % pad_to
    if rem:
        pad_len = pad_to - rem
        h.update(bytes([pad_byte]) * pad_len)
    return h.hexdigest().upper()


def _write_range(
    disk_path: str,
    offset: int,
    in_path: str,
    *,
    max_bytes: Optional[int] = None,
    dry_run: bool = True,
    verify: bool = False,
    align_sector: bool = True,
    pad_byte: int = 0x00,
    chunk_size: int = 1024 * 1024,
    show_progress: bool = False,
    progress_kind: str = "write",
) -> None:
    in_size = os.path.getsize(in_path)
    write_size = in_size if max_bytes is None else min(in_size, max_bytes)

    if align_sector and (write_size % SECTOR_SIZE != 0):
        padded_size = write_size + (SECTOR_SIZE - (write_size % SECTOR_SIZE))
        if max_bytes is not None and padded_size > max_bytes:
            raise SystemExit(
                f"Refusing to pad beyond allowed range: write_size={write_size} padded_size={padded_size} max_bytes={max_bytes}"
            )
        pad_len = padded_size - write_size
    else:
        padded_size = write_size
        pad_len = 0

    if dry_run:
        msg = f"[dry-run] would write {write_size} bytes"
        if pad_len:
            msg += f" (+pad {pad_len} bytes, pad_byte=0x{pad_byte:02X}) => {padded_size} bytes"
        msg += f" from {in_path} to {disk_path} at offset={offset}"
        print(msg)
        if verify:
            print("[dry-run] verify requested (would hash before/after and compare).")
        return

    if show_progress:
        _emit_stage("transfer", progress_kind or "write")
    # Write and (optionally) verify.
    with open(in_path, "rb") as r, open_raw_device(disk_path, "r+b") as w:
        w.seek(offset)
        remaining = write_size
        done = 0
        total = padded_size
        start_ts = time.time()
        while remaining > 0:
            n = chunk_size if remaining > chunk_size else remaining
            b = r.read(n)
            if not b:
                raise IOError(f"Short read from input file; remaining={remaining}")
            w.write(b)
            remaining -= len(b)
            done += len(b)
            if show_progress:
                _emit_progress(progress_kind, done, total, start_ts)

        if pad_len:
            w.write(bytes([pad_byte]) * pad_len)
            done += pad_len
            if show_progress:
                _emit_progress(progress_kind, done, total, start_ts)
        if show_progress:
            _emit_progress(progress_kind, total, total, start_ts)

    if verify:
        if show_progress:
            _emit_stage("verify", "sha256")
        in_hash = _sha256_of_padded_input(
            in_path=in_path,
            size=write_size,
            pad_to=SECTOR_SIZE if align_sector else 1,
            pad_byte=pad_byte,
            chunk_size=chunk_size,
        )
        out_hash = _sha256_of_range(disk_path, offset, padded_size, chunk_size=chunk_size)
        if in_hash != out_hash:
            raise IOError(f"VERIFY FAILED: input SHA256={in_hash} disk_range SHA256={out_hash}")
        print(f"verify_ok SHA256={out_hash}")


def _erase_range(
    disk_path: str,
    offset: int,
    size: int,
    *,
    fill_byte: int = 0x00,
    dry_run: bool = True,
    chunk_size: int = 1024 * 1024,
    show_progress: bool = False,
    progress_kind: str = "erase",
) -> None:
    fill_byte = int(fill_byte) & 0xFF
    if size <= 0:
        raise SystemExit("erase size must be positive")
    if dry_run:
        print(
            f"[dry-run] would erase {size} bytes at offset={offset} "
            f"fill=0x{fill_byte:02X} on {disk_path}"
        )
        return
    if show_progress:
        _emit_stage("transfer", progress_kind or "erase")
    block = bytes([fill_byte]) * max(1, min(int(chunk_size), int(size)))
    with open(disk_path, "r+b", buffering=0) as w:
        w.seek(offset)
        remaining = size
        done = 0
        start_ts = time.time()
        while remaining > 0:
            n = chunk_size if remaining > chunk_size else remaining
            if n == len(block):
                w.write(block)
            else:
                w.write(bytes([fill_byte]) * n)
            remaining -= n
            done += n
            if show_progress:
                _emit_progress(progress_kind, done, size, start_ts)
        if show_progress:
            _emit_progress(progress_kind, size, size, start_ts)
    print(f"erased offset={offset} size={size} fill=0x{fill_byte:02X}")


def main() -> int:
    ap = argparse.ArgumentParser(
        description="GPT 分区识别/导出/安全写入工具。示例：python tools/gpt_tool.py list --disk 2"
    )
    sub = ap.add_subparsers(dest="cmd", required=True)

    def _add_disk_source(p: argparse.ArgumentParser, *, required: bool = True) -> None:
        g = p.add_mutually_exclusive_group(required=required)
        g.add_argument("--disk", type=int, help="盘号：Windows=PhysicalDriveN；macOS=diskN")
        g.add_argument("--device", help="设备路径，如 \\\\.\\PhysicalDrive2 或 /dev/rdisk4")
        g.add_argument("--image", help="全盘镜像文件路径")

    p_list = sub.add_parser("list", help="列出 GPT 分区表")
    _add_disk_source(p_list)
    p_list.add_argument("--json", dest="json_out", help="输出 JSON 到文件")

    p_dump = sub.add_parser("dump", help="按分区名导出原始镜像（只读）")
    _add_disk_source(p_dump)
    p_dump.add_argument("--name", required=True, help="分区名（GPT PartitionName），例如 system / vendor / cali")
    p_dump.add_argument("--out", required=True, help="输出文件路径，例如 analysis_results/system.bin")
    p_dump.add_argument("--progress", action="store_true", help="输出进度与速度")
    _add_speed_args(p_dump)

    p_dump_range = sub.add_parser("dump-range", help="按 offset/size 导出（只读）")
    _add_disk_source(p_dump_range)
    p_dump_range.add_argument("--offset", required=True, help="字节偏移，支持 0x... 或十进制")
    p_dump_range.add_argument("--size", required=True, help="长度（字节），支持 0x... 或十进制")
    p_dump_range.add_argument("--out", required=True)
    p_dump_range.add_argument("--progress", action="store_true", help="输出进度与速度")
    _add_speed_args(p_dump_range)

    p_write = sub.add_parser("write", help="安全写入（强制显式确认 + 分区边界检查）")
    _add_disk_source(p_write)
    p_write.add_argument("--name", help="分区名（GPT PartitionName）。与 --offset/--size 二选一")
    p_write.add_argument("--offset", help="字节偏移（0x... 或十进制）。与 --name 二选一")
    p_write.add_argument("--size", help="允许写入的最大字节数（0x... 或十进制）。仅在 --offset 写入时必填；--name 时可选（默认=分区大小）")
    p_write.add_argument(
        "--rel-offset",
        help="相对分区起点的字节偏移（0x... 或十进制）。仅在 --name 模式使用。与 --at-end 互斥",
    )
    p_write.add_argument(
        "--at-end",
        action="store_true",
        help="把写入定位到分区末尾（offset = partition_end - size）。仅在 --name 模式使用；通常需要配合 --size",
    )
    p_write.add_argument("--in", dest="in_path", required=True, help="输入文件路径（将被写入磁盘）")
    p_write.add_argument("--dry-run", action="store_true", help="只预演，不真正写入（建议默认先用）")
    p_write.add_argument("--verify", action="store_true", help="写入后回读校验 SHA256（会额外读取同等数据量）")
    p_write.add_argument(
        "--align-sector",
        action="store_true",
        help="把写入长度自动补齐到 512 的倍数（默认开启）。不想补齐可用 --no-align-sector",
    )
    p_write.add_argument(
        "--no-align-sector",
        dest="align_sector",
        action="store_false",
        help="关闭 512 扇区自动补齐（不推荐，除非你非常确定要写非对齐数据）",
    )
    p_write.set_defaults(align_sector=True)
    p_write.add_argument(
        "--pad-byte",
        default="0x00",
        help="补齐使用的字节值（十六进制或十进制），例如 0x00 / 0xFF。仅在开启 --align-sector 时生效",
    )
    p_write.add_argument("--i-know-what-im-doing", action="store_true", help="必须显式提供才允许真正写入")
    p_write.add_argument("--progress", action="store_true", help="输出进度与速度")
    _add_speed_args(p_write)

    p_write_test = sub.add_parser("write-test", help="写入测试闭环：备份→写入→校验→恢复（推荐）")
    g_wt = p_write_test.add_mutually_exclusive_group(required=True)
    g_wt.add_argument("--disk", type=int)
    g_wt.add_argument("--device", help="设备路径")
    p_write_test.add_argument("--name", required=True, help="分区名（GPT PartitionName），例如 blackbox / media")
    p_write_test.add_argument(
        "--rel-offset",
        help="相对分区起点的字节偏移（0x... 或十进制）。与 --at-end 互斥",
    )
    p_write_test.add_argument(
        "--at-end",
        action="store_true",
        help="定位到分区末尾（offset = partition_end - size）",
    )
    p_write_test.add_argument("--size", required=True, help="写入测试长度（字节，建议 512 或 0x200）")
    p_write_test.add_argument("--in", dest="in_path", required=True, help="输入文件路径（将被写入磁盘）")
    p_write_test.add_argument("--backup-out", help="备份扇区输出路径（默认自动生成到 analysis_results/）")
    p_write_test.add_argument("--dry-run", action="store_true", help="只预演，不真正写入/恢复（建议默认先用）")
    p_write_test.add_argument("--verify", action="store_true", help="写入后回读校验 SHA256（会额外读取同等数据量）")
    p_write_test.add_argument(
        "--align-sector",
        action="store_true",
        help="写入长度自动补齐到 512 的倍数（默认开启）。不想补齐可用 --no-align-sector",
    )
    p_write_test.add_argument(
        "--no-align-sector",
        dest="align_sector",
        action="store_false",
        help="关闭 512 扇区自动补齐（不推荐）",
    )
    p_write_test.set_defaults(align_sector=True)
    p_write_test.add_argument(
        "--pad-byte",
        default="0x00",
        help="补齐使用的字节值（十六进制或十进制），例如 0x00 / 0xFF。仅在开启 --align-sector 时生效",
    )
    p_write_test.add_argument("--i-know-what-im-doing", action="store_true", help="必须显式提供才允许真正写入/恢复")
    p_write_test.add_argument("--progress", action="store_true", help="输出进度与速度")
    _add_speed_args(p_write_test)

    p_erase = sub.add_parser("erase", help="擦除分区内容（填充字节，不改 GPT 表项）")
    _add_disk_source(p_erase)
    p_erase.add_argument("--name", required=True, help="分区名（GPT PartitionName）")
    p_erase.add_argument(
        "--fill",
        default="0x00",
        help="填充字节（十六进制或十进制），默认 0x00",
    )
    p_erase.add_argument("--dry-run", action="store_true", help="只预演，不真正擦除")
    p_erase.add_argument("--i-know-what-im-doing", action="store_true", help="必须显式提供才允许真正擦除")
    p_erase.add_argument("--progress", action="store_true", help="输出进度与速度")
    _add_speed_args(p_erase)

    args = ap.parse_args()
    want_progress = bool(getattr(args, "progress", False))
    if want_progress and args.cmd in ("dump", "dump-range", "write", "write-test", "erase"):
        _emit_stage("prepare", args.cmd)

    if args.cmd == "write-test":
        if want_progress:
            _emit_stage("gpt_parse", "start")
        disk_path = resolve_disk_device_path(
            disk=getattr(args, "disk", None),
            device=getattr(args, "device", None),
        )
        header, parts = parse_gpt_from_device(disk_path)
        if want_progress:
            _emit_stage("gpt_parse", "done")
    else:
        img = getattr(args, "image", None)
        disk_n = getattr(args, "disk", None)
        device = getattr(args, "device", None)
        if img:
            disk_path = os.path.abspath(str(img))
            if not os.path.isfile(disk_path):
                raise SystemExit(f"--image not a file: {disk_path}")
            if want_progress:
                _emit_stage("gpt_parse", "start")
            header, parts = parse_gpt_from_file(disk_path, 0)
            if want_progress:
                _emit_stage("gpt_parse", "done")
        elif disk_n is not None or device:
            disk_path = resolve_disk_device_path(disk=disk_n, device=device)
            if want_progress:
                _emit_stage("gpt_parse", "start")
            header, parts = parse_gpt_from_device(disk_path)
            if want_progress:
                _emit_stage("gpt_parse", "done")
        else:
            raise SystemExit("Provide --disk N, --device PATH, or --image PATH")

    if args.cmd == "list":
        out = {
            "disk": disk_path,
            "sector_size": SECTOR_SIZE,
            "gpt_header": header.__dict__,
            "count": len(parts),
            "partitions": [
                {
                    "index": p.index,
                    "name": p.name,
                    "type_guid": p.type_guid,
                    "unique_guid": p.unique_guid,
                    "first_lba": p.first_lba,
                    "last_lba_inclusive": p.last_lba_inclusive,
                    "sector_count": p.sector_count,
                    "start_offset_bytes": p.start_offset_bytes,
                    "size_bytes": p.size_bytes,
                    "attrs": p.attrs,
                }
                for p in parts
            ],
        }
        if args.json_out:
            os.makedirs(os.path.dirname(args.json_out) or ".", exist_ok=True)
            with open(args.json_out, "w", encoding="utf-8") as f:
                json.dump(out, f, ensure_ascii=False, indent=2)
            print(f"wrote {args.json_out} (count={len(parts)})")
        else:
            for p in parts:
                print(
                    f"{p.index:02d}  {p.name:12s}  off=0x{p.start_offset_bytes:08X}  size=0x{p.size_bytes:08X}  lba={p.first_lba}-{p.last_lba_inclusive}"
                )
        return 0

    if args.cmd == "dump":
        p = _find_partition(parts, args.name)
        if not p:
            raise SystemExit(f"Partition not found by name: {args.name}")
        explicit_chunk = int(args.chunk_size, 0) if args.chunk_size else None
        if explicit_chunk is None and args.speed_mode == "auto":
            chunk = _auto_benchmark_chunk_size(disk_path, p.start_offset_bytes, p.size_bytes)
        else:
            chunk = _resolve_chunk_size(args.speed_mode, p.size_bytes, explicit_chunk)
        print(f"speed_mode={args.speed_mode} chunk_size={chunk}")
        _dump_range(
            disk_path,
            p.start_offset_bytes,
            p.size_bytes,
            args.out,
            chunk_size=chunk,
            show_progress=args.progress,
            progress_kind="read",
        )
        print(f"dumped {p.name} -> {args.out} bytes={p.size_bytes}")
        return 0

    if args.cmd == "dump-range":
        offset = int(args.offset, 0)
        size = int(args.size, 0)
        # basic safety: align to sector if desired (not enforced)
        if offset < 0 or size <= 0:
            raise SystemExit("offset/size must be positive")
        explicit_chunk = int(args.chunk_size, 0) if args.chunk_size else None
        if explicit_chunk is None and args.speed_mode == "auto":
            chunk = _auto_benchmark_chunk_size(disk_path, offset, size)
        else:
            chunk = _resolve_chunk_size(args.speed_mode, size, explicit_chunk)
        print(f"speed_mode={args.speed_mode} chunk_size={chunk}")
        _dump_range(disk_path, offset, size, args.out, chunk_size=chunk, show_progress=args.progress, progress_kind="read")
        print(f"dumped range off={offset} size={size} -> {args.out}")
        return 0

    if args.cmd == "write":
        # Hard safety gate: never write without explicit acknowledgement.
        if not args.dry_run and not args.i_know_what_im_doing:
            raise SystemExit("Refusing to write without --i-know-what-im-doing. Use --dry-run first.")

        if bool(args.name) == bool(args.offset):
            raise SystemExit("Must provide exactly one of --name or --offset")

        if args.name:
            p = _find_partition(parts, args.name)
            if not p:
                raise SystemExit(f"Partition not found by name: {args.name}")
            if args.rel_offset is not None and args.at_end:
                raise SystemExit("--rel-offset and --at-end are mutually exclusive")

            max_bytes = p.size_bytes if args.size is None else int(args.size, 0)
            if max_bytes > p.size_bytes:
                raise SystemExit(f"size too large for partition: requested={max_bytes} partition_size={p.size_bytes}")

            if args.at_end:
                if args.size is None:
                    raise SystemExit("--size is required with --at-end (to compute end-aligned offset safely)")
                offset = p.start_offset_bytes + p.size_bytes - max_bytes
            elif args.rel_offset is not None:
                rel = int(args.rel_offset, 0)
                if rel < 0:
                    raise SystemExit("--rel-offset must be non-negative")
                if rel + max_bytes > p.size_bytes:
                    raise SystemExit(
                        f"rel-offset+size exceeds partition: rel={rel} size={max_bytes} partition_size={p.size_bytes}"
                    )
                offset = p.start_offset_bytes + rel
            else:
                offset = p.start_offset_bytes
        else:
            offset = int(args.offset, 0)
            if args.size is None:
                raise SystemExit("--size is required when using --offset")
            max_bytes = int(args.size, 0)
            if offset < 0 or max_bytes <= 0:
                raise SystemExit("offset/size must be positive")

        in_size = os.path.getsize(args.in_path)
        write_size = min(in_size, max_bytes)
        if write_size <= 0:
            raise SystemExit("Nothing to write (input file empty or max_bytes=0)")
        if in_size > max_bytes:
            print(f"note: input file larger than allowed range; will only write prefix {write_size}/{in_size} bytes")

        # Optional sector alignment notice (not a hard error).
        if offset % SECTOR_SIZE != 0:
            print(f"warning: offset not sector-aligned (offset % 512 = {offset % SECTOR_SIZE})")
        if (not args.align_sector) and (write_size % SECTOR_SIZE != 0):
            print(f"warning: write size not sector-aligned (size % 512 = {write_size % SECTOR_SIZE})")

        pad_byte = int(str(args.pad_byte), 0) & 0xFF
        explicit_chunk = int(args.chunk_size, 0) if args.chunk_size else None
        if explicit_chunk is None and args.speed_mode == "auto":
            chunk = _auto_benchmark_chunk_size(disk_path, offset, max_bytes)
        else:
            chunk = _resolve_chunk_size(args.speed_mode, max_bytes, explicit_chunk)
        print(f"speed_mode={args.speed_mode} chunk_size={chunk}")

        _write_range(
            disk_path,
            offset,
            args.in_path,
            max_bytes=max_bytes,
            dry_run=args.dry_run,
            verify=args.verify and (not args.dry_run),
            align_sector=bool(args.align_sector),
            pad_byte=pad_byte,
            chunk_size=chunk,
            show_progress=args.progress,
            progress_kind="write",
        )
        return 0

    if args.cmd == "write-test":
        if not args.dry_run and not args.i_know_what_im_doing:
            raise SystemExit("Refusing to write-test without --i-know-what-im-doing. Use --dry-run first.")

        disk_path = resolve_disk_device_path(
            disk=getattr(args, "disk", None),
            device=getattr(args, "device", None),
        )
        p = _find_partition(parts, args.name)
        if not p:
            raise SystemExit(f"Partition not found by name: {args.name}")

        if args.rel_offset is not None and args.at_end:
            raise SystemExit("--rel-offset and --at-end are mutually exclusive")

        max_bytes = int(args.size, 0)
        if max_bytes <= 0:
            raise SystemExit("--size must be positive")
        if max_bytes > p.size_bytes:
            raise SystemExit(f"size too large for partition: requested={max_bytes} partition_size={p.size_bytes}")

        if args.at_end:
            offset = p.start_offset_bytes + p.size_bytes - max_bytes
        elif args.rel_offset is not None:
            rel = int(args.rel_offset, 0)
            if rel < 0:
                raise SystemExit("--rel-offset must be non-negative")
            if rel + max_bytes > p.size_bytes:
                raise SystemExit(
                    f"rel-offset+size exceeds partition: rel={rel} size={max_bytes} partition_size={p.size_bytes}"
                )
            offset = p.start_offset_bytes + rel
        else:
            offset = p.start_offset_bytes

        pad_byte = int(str(args.pad_byte), 0) & 0xFF

        backup_out = args.backup_out
        if not backup_out:
            os.makedirs("analysis_results", exist_ok=True)
            backup_out = os.path.join(
                "analysis_results",
                f"backup_{args.name}_off{offset}_sz{max_bytes}.bin",
            )
        explicit_chunk = int(args.chunk_size, 0) if args.chunk_size else None
        if explicit_chunk is None and args.speed_mode == "auto":
            chunk = _auto_benchmark_chunk_size(disk_path, offset, max_bytes)
        else:
            chunk = _resolve_chunk_size(args.speed_mode, max_bytes, explicit_chunk)
        print(f"speed_mode={args.speed_mode} chunk_size={chunk}")

        # 1) backup
        if args.dry_run:
            print(f"[dry-run] would backup range off={offset} size={max_bytes} -> {backup_out}")
        else:
            _dump_range(
                disk_path,
                offset,
                max_bytes,
                backup_out,
                chunk_size=chunk,
                show_progress=args.progress,
                progress_kind="backup",
            )
            print(f"backed_up -> {backup_out} bytes={max_bytes}")

        # 2) write test data (optional verify)
        _write_range(
            disk_path,
            offset,
            args.in_path,
            max_bytes=max_bytes,
            dry_run=args.dry_run,
            verify=args.verify and (not args.dry_run),
            align_sector=bool(args.align_sector),
            pad_byte=pad_byte,
            chunk_size=chunk,
            show_progress=args.progress,
            progress_kind="write",
        )

        # 3) restore from backup (optional verify)
        if args.dry_run:
            print(f"[dry-run] would restore from backup {backup_out} to off={offset} size={max_bytes}")
        else:
            _write_range(
                disk_path,
                offset,
                backup_out,
                max_bytes=max_bytes,
                dry_run=False,
                verify=args.verify,
                align_sector=False,  # restore exactly what was backed up
                pad_byte=0x00,
                chunk_size=chunk,
                show_progress=args.progress,
                progress_kind="restore",
            )
            print("restored_ok")
        return 0

    if args.cmd == "erase":
        if not args.dry_run and not args.i_know_what_im_doing:
            raise SystemExit("Refusing to erase without --i-know-what-im-doing. Use --dry-run first.")
        if _is_protected_erase_name(args.name):
            raise SystemExit(
                f"Refusing to erase protected partition {args.name!r} "
                "(contains GPT / partition table)."
            )
        p = _find_partition(parts, args.name)
        if not p:
            raise SystemExit(f"Partition not found by name: {args.name}")
        fill_byte = int(str(args.fill), 0) & 0xFF
        explicit_chunk = int(args.chunk_size, 0) if args.chunk_size else None
        if explicit_chunk is None and args.speed_mode == "auto":
            chunk = _auto_benchmark_chunk_size(disk_path, p.start_offset_bytes, p.size_bytes)
        else:
            chunk = _resolve_chunk_size(args.speed_mode, p.size_bytes, explicit_chunk)
        print(f"speed_mode={args.speed_mode} chunk_size={chunk}")
        _erase_range(
            disk_path,
            p.start_offset_bytes,
            p.size_bytes,
            fill_byte=fill_byte,
            dry_run=args.dry_run,
            chunk_size=chunk,
            show_progress=args.progress,
            progress_kind="erase",
        )
        print(f"erased {p.name} fill=0x{fill_byte:02X} bytes={p.size_bytes}")
        return 0

    raise SystemExit("Unknown command")


if __name__ == "__main__":
    raise SystemExit(main())

