"""Shared disk models and branded-reader annotation (U3 / ISP PLUS)."""

from __future__ import annotations

import re
from dataclasses import dataclass, replace
from typing import Dict, List, Optional, Tuple

EMMC_U3_PLUS_NAME = "EMMC U3 PLUS"
EMMC_ISP_PLUS_NAME = "EMMC ISP PLUS"


@dataclass(frozen=True)
class DiskInfo:
    number: int
    friendly_name: str
    size_bytes: int
    bus_type: str
    model: str
    pnp_device_id: str = ""
    serial_number: str = ""
    reader_family: str = "generic"  # emmc_u3_plus | emmc_isp_plus | generic
    u3_channel: str = ""  # driver1 | driver2 | ""
    bsd_name: str = ""  # macOS: disk4
    protocol: str = ""  # USB / Thunderbolt / …
    internal: bool = False

    @property
    def display(self) -> str:
        gb = self.size_bytes / (1024**3)
        if self.bsd_name:
            base = f"{self.friendly_name} ({self.bsd_name})  {gb:.1f} GB  {self.bus_type}  {self.model}"
        else:
            base = (
                f"{self.friendly_name} (\\\\.\\PhysicalDrive{self.number})  "
                f"{gb:.1f} GB  {self.bus_type}  {self.model}"
            )
        if self.reader_family == "emmc_u3_plus" and self.u3_channel:
            tag = "Driver1" if self.u3_channel == "driver1" else "Driver2"
            return f"{base}  [{EMMC_U3_PLUS_NAME}/{tag}]"
        if self.reader_family == "emmc_isp_plus":
            return f"{base}  [{EMMC_ISP_PLUS_NAME}]"
        return base

    @property
    def short_title(self) -> str:
        name = (self.friendly_name or self.model or self.bsd_name or f"disk{self.number}").strip()
        gb = self.size_bytes / (1024**3)
        return f"{name} · {gb:.1f} GB"

    def is_emmc_u3_plus(self) -> bool:
        return self.reader_family == "emmc_u3_plus"

    def is_emmc_isp_plus(self) -> bool:
        return self.reader_family == "emmc_isp_plus"

    def is_branded_reader(self) -> bool:
        return self.reader_family in {"emmc_u3_plus", "emmc_isp_plus"}

    def product_label(self) -> str:
        if self.reader_family == "emmc_u3_plus":
            return EMMC_U3_PLUS_NAME
        if self.reader_family == "emmc_isp_plus":
            return EMMC_ISP_PLUS_NAME
        return ""


def parse_physicaldrive_number(device_id: str) -> Optional[int]:
    m = re.search(r"PHYSICALDRIVE(\d+)", str(device_id or ""), re.I)
    return int(m.group(1)) if m else None


def parse_u3_channel_index(pnp: str) -> Optional[int]:
    s = str(pnp or "").strip().upper()
    if not s:
        return None
    m = re.search(r"&MI_(\d+)", s)
    if m:
        return int(m.group(1))
    m = re.search(r"&LUN[_]?(\d+)", s)
    if m:
        return int(m.group(1))
    m = re.search(r"\\[^\\]+&(\d+)$", s)
    if m:
        return int(m.group(1))
    m = re.search(r"&(\d+)$", s)
    if m:
        return int(m.group(1))
    # macOS IOKit often exposes LUN as trailing digit on location id / BSD sibling
    m = re.search(r"LUN[:=]?(\d+)", s)
    if m:
        return int(m.group(1))
    return None


def looks_like_emmc_isp_plus_disk(
    *,
    pnp: str,
    friendly_name: str,
    model: str,
    bus_type: str,
) -> bool:
    pnp_u = str(pnp or "").upper().replace(" ", "")
    name_u = re.sub(r"\s+", " ", f"{friendly_name} {model}".upper()).strip()
    bus_u = str(bus_type or "").upper()
    if "VEN_MULTIPLE" in pnp_u and ("CARD__READER" in pnp_u or "CARD_READER" in pnp_u):
        return True
    if bus_u == "USB" and "MULTIPLE CARD" in name_u and "READER" in name_u:
        return True
    if bus_u == "USB" and re.search(r"\bCARD\s*READER\b", name_u) and "MULTIPLE" in name_u:
        return True
    # macOS USB: vendor/product in pnp string e.g. USB:058f:6366
    if "058F" in pnp_u and ("6366" in pnp_u or "CARD" in name_u):
        return True
    return False


def looks_like_emmc_u3_plus_disk(
    *,
    pnp: str,
    friendly_name: str,
    model: str,
    serial_number: str,
    bus_type: str,
) -> bool:
    if looks_like_emmc_isp_plus_disk(
        pnp=pnp, friendly_name=friendly_name, model=model, bus_type=bus_type
    ):
        return False
    pnp_u = str(pnp or "").upper()
    name_u = f"{friendly_name} {model}".upper()
    serial_u = str(serial_number or "").upper().replace(" ", "")
    bus_u = str(bus_type or "").upper()
    if "VID_05E3" in pnp_u or "05E3" in pnp_u:
        return True
    if "USBSTOR" in pnp_u and "MASSSTORAGECLASS" in pnp_u:
        return True
    if bus_u == "USB" and "MASSSTORAGECLASS" in name_u:
        if re.search(r"REV_\d{3,5}", pnp_u) or re.search(r"\d{4}", serial_u):
            return True
    if bus_u == "USB" and "GENERIC" in name_u and "MASS" in name_u:
        return True
    return False


def _copy_drive(
    d: DiskInfo,
    *,
    reader_family: str,
    u3_channel: str = "",
) -> DiskInfo:
    return replace(d, reader_family=reader_family, u3_channel=u3_channel)


def annotate_emmc_u3_channels(disks: List[DiskInfo]) -> List[DiskInfo]:
    candidates: List[int] = []
    for i, d in enumerate(disks):
        if d.reader_family != "generic":
            continue
        if looks_like_emmc_u3_plus_disk(
            pnp=d.pnp_device_id,
            friendly_name=d.friendly_name,
            model=d.model,
            serial_number=d.serial_number,
            bus_type=d.bus_type,
        ):
            candidates.append(i)

    if not candidates:
        return list(disks)

    groups: Dict[str, List[int]] = {}
    for i in candidates:
        key = (disks[i].serial_number or "").strip().upper() or f"pnp:{disks[i].number}"
        groups.setdefault(key, []).append(i)

    enriched = list(disks)
    for _key, idxs in groups.items():
        keyed: List[Tuple[int, int, int]] = []
        for list_i in idxs:
            d = enriched[list_i]
            ch_idx = parse_u3_channel_index(d.pnp_device_id)
            sort_key = ch_idx if ch_idx is not None else (10_000 + int(d.number))
            keyed.append((sort_key, list_i, d.number))
        keyed.sort(key=lambda t: (t[0], t[2]))
        for rank, (_sort_key, list_i, _n) in enumerate(keyed):
            d = enriched[list_i]
            ch_idx = parse_u3_channel_index(d.pnp_device_id)
            if ch_idx == 0:
                channel = "driver1"
            elif ch_idx == 1:
                channel = "driver2"
            elif rank == 0:
                channel = "driver1"
            elif rank == 1:
                channel = "driver2"
            else:
                channel = "driver1" if rank % 2 == 0 else "driver2"
            enriched[list_i] = _copy_drive(d, reader_family="emmc_u3_plus", u3_channel=channel)
    return enriched


def annotate_emmc_isp_plus(disks: List[DiskInfo]) -> List[DiskInfo]:
    out: List[DiskInfo] = []
    for d in disks:
        if d.reader_family != "generic":
            out.append(d)
            continue
        if looks_like_emmc_isp_plus_disk(
            pnp=d.pnp_device_id,
            friendly_name=d.friendly_name,
            model=d.model,
            bus_type=d.bus_type,
        ):
            out.append(_copy_drive(d, reader_family="emmc_isp_plus", u3_channel=""))
        else:
            out.append(d)
    return out


def annotate_branded_readers(disks: List[DiskInfo]) -> List[DiskInfo]:
    return annotate_emmc_isp_plus(annotate_emmc_u3_channels(disks))


def preferred_scanned_disk_index(disks: List[DiskInfo]) -> int:
    if not disks:
        return -1
    branded = [(i, d) for i, d in enumerate(disks) if d.is_branded_reader()]
    if not branded:
        return 0
    with_cap = [(i, d) for i, d in branded if int(getattr(d, "size_bytes", 0) or 0) > 0]
    pool = with_cap or branded
    pool.sort(key=lambda t: (-int(t[1].size_bytes or 0), int(t[1].number), t[0]))
    return pool[0][0]


def preferred_burner_disk_index(disks: List[DiskInfo], gpt_ready: Dict[int, bool]) -> int:
    """热插拔后自动选中的磁盘下标；-1 表示没有可用磁盘。

    排序意图（越靠前越优先）：
    1. **有可用 GPT**：烧录器插上的若是有分区表的盘，它才是能直接干活的目标；
    2. 品牌盘（U3 / ISP PLUS）先于普通 U 盘；
    3. 有容量先于容量为 0（未就绪的读卡器常报 0）；
    4. 容量大的先于容量小的，再按盘号稳定排序。

    ``gpt_ready`` 以磁盘号为键；缺省视为「未知」，只排在「确定没有 GPT」之前。
    """
    if not disks:
        return -1

    def _rank(t: Tuple[int, DiskInfo]):
        i, d = t
        state = gpt_ready.get(int(d.number))
        gpt_key = 0 if state is True else (1 if state is None else 2)
        return (
            gpt_key,
            0 if d.is_branded_reader() else 1,
            0 if int(getattr(d, "size_bytes", 0) or 0) > 0 else 1,
            -int(d.size_bytes or 0),
            int(d.number),
            i,
        )

    return min(enumerate(disks), key=_rank)[0]
