#!/usr/bin/env python3
"""Restore QtWebEngineCore.framework to the layout Qt searches on macOS.

Usage:
  python tools/repair_macos_webengine_bundle.py "dist/UAVRC EMMC UFS Tool.app"
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from macos_webengine import WebEngineLayoutError, check_app_layout, repair_app  # noqa: E402


def main(argv: list[str] | None = None) -> int:
    ap = argparse.ArgumentParser(description="Repair Qt WebEngine framework layout in a .app")
    ap.add_argument("app", help="path to UAVRC EMMC UFS Tool.app")
    ap.add_argument(
        "--check-only",
        action="store_true",
        help="do not copy files; only assert canonical layout",
    )
    args = ap.parse_args(argv)
    app = Path(args.app)
    try:
        if args.check_only:
            layout = check_app_layout(app)
            print(f"OK: WebEngine process {layout.process}")
            print(f"OK: WebEngine resources {layout.resources}")
            return 0
        for line in repair_app(app):
            print(f"OK: {line}")
        layout = check_app_layout(app)
        print(f"OK: WebEngine process {layout.process}")
        print(f"OK: WebEngine resources {layout.resources}")
    except WebEngineLayoutError as e:
        print(f"ERROR: {e}", file=sys.stderr)
        return 1
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
