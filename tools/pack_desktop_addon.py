#!/usr/bin/env python3
"""Pack a desktop addon folder into a structure-compliant zip for admin upload."""

from __future__ import annotations

import argparse
import json
import os
import sys

ROOT = os.path.abspath(os.path.join(os.path.dirname(__file__), ".."))
sys.path.insert(0, os.path.join(ROOT, "backend", "api"))

from app.desktop_addons import pack_directory_to_zip, sha256_file  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Pack UAVRC desktop addon zip")
    ap.add_argument(
        "--src",
        default=os.path.join(ROOT, "extend", "MiPiTester Plus"),
        help="Source folder containing .uavrc_addon.json",
    )
    ap.add_argument(
        "--out",
        default="",
        help="Output zip path (default: dist/addons/{id}_{version}.zip)",
    )
    ap.add_argument("--version", default="", help="Override version in meta")
    args = ap.parse_args()
    overrides = {}
    if args.version.strip():
        overrides["version"] = args.version.strip()
    # Peek id/version for default out path
    meta_path = os.path.join(args.src, ".uavrc_addon.json")
    with open(meta_path, encoding="utf-8") as f:
        peek = json.load(f)
    aid = str(peek.get("id") or "addon").strip().lower()
    ver = str(overrides.get("version") or peek.get("version") or "0").strip()
    out = args.out.strip() or os.path.join(ROOT, "dist", "addons", f"{aid}_{ver}.zip")
    meta = pack_directory_to_zip(args.src, out, meta_overrides=overrides or None)
    digest = sha256_file(out)
    size = os.path.getsize(out)
    print(json.dumps({"ok": True, "zip": out, "sha256": digest, "size": size, "meta": meta}, ensure_ascii=False, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
