#!/usr/bin/env python3
"""Crop / de-background U3 menu icon → assets/emmc_u3_plus.png (transparent)."""
from __future__ import annotations

import argparse
from pathlib import Path

from PIL import Image

ROOT = Path(__file__).resolve().parents[1]
EXTEND = ROOT / "extend" / "GL3224 update tool v1.0"
DEFAULT_CANDIDATES = (
    EXTEND / "微信图片_20260808134415_61_2.png",
    EXTEND / "app_icon_3.png",
)
DST = ROOT / "assets" / "emmc_u3_plus.png"


def _near_bg(r: int, g: int, b: int, a: int) -> bool:
    if a < 8:
        return True
    # Light gray / off-white rounded plate behind the 3D artwork.
    if min(r, g, b) >= 220 and max(r, g, b) - min(r, g, b) <= 18:
        return True
    if min(r, g, b) >= 200 and abs(r - g) <= 12 and abs(g - b) <= 12 and abs(r - b) <= 12:
        # Soft shadow fringe near plate edge
        if (r + g + b) / 3 >= 210:
            return True
    return False


def _resolve_src(explicit: str | None) -> Path:
    if explicit:
        p = Path(explicit)
        if not p.is_file():
            raise SystemExit(f"missing source icon: {p}")
        return p
    for p in DEFAULT_CANDIDATES:
        if p.is_file():
            return p
    raise SystemExit("no source icon found under extend/GL3224 update tool v1.0/")


def main() -> None:
    ap = argparse.ArgumentParser()
    ap.add_argument("--src", default="", help="source PNG path")
    args = ap.parse_args()
    src = _resolve_src(args.src.strip() or None)
    img = Image.open(src).convert("RGBA")
    px = img.load()
    w, h = img.size
    for y in range(h):
        for x in range(w):
            r, g, b, a = px[x, y]
            if _near_bg(r, g, b, a):
                px[x, y] = (r, g, b, 0)

    alpha = img.split()[-1]
    bbox = alpha.getbbox()
    if bbox:
        # Small padding so soft shadows are not clipped harshly.
        pad = 8
        x0 = max(0, bbox[0] - pad)
        y0 = max(0, bbox[1] - pad)
        x1 = min(w, bbox[2] + pad)
        y1 = min(h, bbox[3] + pad)
        img = img.crop((x0, y0, x1, y1))

    DST.parent.mkdir(parents=True, exist_ok=True)
    img.save(DST, format="PNG")
    print(f"src={src.name}")
    print(f"wrote {DST} size={img.size}")


if __name__ == "__main__":
    main()
