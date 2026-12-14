"""轻量 GPT 探测：判断插入的设备是否具备可用的分区表。

只读 LBA0、LBA1 与分区项数组（默认 512 字节扇区），因此可以在每次热插拔时
运行而不拖慢设备识别。解析部分是**纯函数**（bytes 进、dataclass 出），测试
不需要真实磁盘：见 ``tools/verify_device_gpt_autoselect.py``。
"""

from __future__ import annotations

import struct
from dataclasses import dataclass
from typing import Tuple

GPT_SECTOR_SIZE = 512
GPT_SIGNATURE = b"EFI PART"
MBR_SIGNATURE = b"\x55\xAA"
GPT_MIN_ENTRY_SIZE = 128
GPT_MAX_ENTRIES = 4096
# 分区项数组一次最多读 1 MiB：畸形头里的 num_entries 不能让我们读爆。
GPT_MAX_ENTRY_BYTES = 1024 * 1024


@dataclass(frozen=True)
class GptProbe:
    """一次 GPT 探测的结果。

    ``has_gpt`` 只表示「GPT 头有效」；``is_usable`` 还要求确实有分区项。
    布尔值取 ``is_usable``，所以 ``if probe:`` 就是「这个盘可以当烧录目标」。
    """

    has_gpt: bool = False
    partition_count: int = 0
    disk_guid: str = ""
    names: Tuple[str, ...] = ()
    reason: str = ""
    # False 表示「没能读」（无权限 / 设备离线 / 短读）：此时不能断言没有 GPT，
    # 排序与提示都应把它当「未知」而不是「不合格」。
    readable: bool = True

    @property
    def is_usable(self) -> bool:
        return bool(self.has_gpt and self.partition_count > 0)

    def __bool__(self) -> bool:
        return self.is_usable


def _guid_from_le_bytes(b: bytes) -> str:
    """混合端序的 GPT GUID → 常见字符串形式（与 gpt_tool 一致）。"""
    if len(b) < 16:
        return ""
    d1 = int.from_bytes(b[0:4], "little")
    d2 = int.from_bytes(b[4:6], "little")
    d3 = int.from_bytes(b[6:8], "little")
    d4 = b[8:10].hex()
    d5 = b[10:16].hex()
    return f"{d1:08x}-{d2:04x}-{d3:04x}-{d4}-{d5}"


def _entry_name(raw: bytes) -> str:
    text = raw.decode("utf-16-le", "ignore")
    return text.split("\x00", 1)[0].strip()


def parse_gpt(mbr: bytes, header: bytes, entries: bytes) -> GptProbe:
    """解析已读出的三个扇区块。

    ``entries`` 可以短于头里声明的长度：截断的数组只解析到实际读到的位置。
    """
    if len(mbr) < GPT_SECTOR_SIZE or mbr[GPT_SECTOR_SIZE - 2 : GPT_SECTOR_SIZE] != MBR_SIGNATURE:
        return GptProbe(reason="LBA0 缺少 0x55AA 引导签名 / missing 0x55AA at LBA0")
    if len(header) < 92 or header[:8] != GPT_SIGNATURE:
        return GptProbe(reason="LBA1 没有 GPT 头 'EFI PART' / no 'EFI PART' at LBA1")

    disk_guid = _guid_from_le_bytes(header[56:72])
    try:
        num_entries, entry_size = struct.unpack("<II", header[80:88])
    except struct.error:
        return GptProbe(reason="GPT 头字段不完整 / truncated GPT header")

    if entry_size < GPT_MIN_ENTRY_SIZE:
        return GptProbe(
            has_gpt=True,
            disk_guid=disk_guid,
            reason=f"分区项大小异常：{entry_size} / bad entry size: {entry_size}",
        )
    num_entries = min(int(num_entries), GPT_MAX_ENTRIES)

    names = []
    for i in range(num_entries):
        off = i * entry_size
        chunk = entries[off : off + entry_size]
        if len(chunk) < GPT_MIN_ENTRY_SIZE:
            break
        if not any(chunk[0:16]):
            continue  # 未使用的条目
        names.append(_entry_name(chunk[56:128]))

    return GptProbe(
        has_gpt=True,
        partition_count=len(names),
        disk_guid=disk_guid,
        names=tuple(names),
    )


def read_gpt_probe(path: str, *, sector_size: int = GPT_SECTOR_SIZE) -> GptProbe:
    """只读探测 ``path`` 上的 GPT。任何 I/O 失败都变成 ``reason``，不抛异常。

    读不到（无权限 / 设备离线）时 ``readable=False``：调用方必须把它当「未知」，
    不能当成「没有 GPT」，否则没管理员权限的用户永远等不到自动选中。
    """
    sector = max(GPT_SECTOR_SIZE, int(sector_size or GPT_SECTOR_SIZE))
    try:
        with open(path, "rb", buffering=0) as f:
            mbr = f.read(sector)
            header = f.read(sector)
            if len(header) < 92 or header[:8] != GPT_SIGNATURE:
                return parse_gpt(mbr, header, b"")
            try:
                entries_lba, = struct.unpack("<Q", header[72:80])
                num_entries, entry_size = struct.unpack("<II", header[80:88])
            except struct.error:
                return parse_gpt(mbr, header, b"")
            if entry_size < GPT_MIN_ENTRY_SIZE:
                return parse_gpt(mbr, header, b"")
            want = min(int(num_entries) * int(entry_size), GPT_MAX_ENTRY_BYTES)
            f.seek(int(entries_lba) * sector)
            entries = f.read(max(0, want))
    except Exception as e:  # 无权限 / 设备离线 / 短读
        return GptProbe(reason=f"{type(e).__name__}: {e}", readable=False)
    return parse_gpt(mbr, header, entries)
