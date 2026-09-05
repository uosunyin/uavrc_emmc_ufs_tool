#!/usr/bin/env python3
"""Read-only macOS raw-disk check against current source code.

Uses an installed signed UAVRC app as the privileged process host, while the
client logic and gpt_tool come from the working tree. This avoids a full
PyInstaller rebuild for each GPT/client change.
"""

from __future__ import annotations

import argparse
import json
import os
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent.parent
sys.path.insert(0, str(ROOT / "app"))

from disk_backend import macos_priv  # noqa: E402


def main() -> int:
    ap = argparse.ArgumentParser(description="Online read-only GPT test on macOS")
    ap.add_argument("--disk", type=int, required=True, help="external whole disk number")
    ap.add_argument("--repeat", type=int, default=2, help="reads in one auth session")
    ap.add_argument("--app", help="installed signed .app or its executable")
    args = ap.parse_args()

    if sys.platform != "darwin":
        ap.error("this check is macOS-only")
    if args.disk <= 0:
        ap.error("disk0 is never allowed")
    if args.repeat <= 0:
        ap.error("--repeat must be positive")
    if args.app:
        os.environ["UAVRC_DEV_HELPER_APP"] = os.path.abspath(
            os.path.expanduser(args.app)
        )
    host = macos_priv._source_helper_executable()
    if not host:
        ap.error(
            "install one signed UAVRC app first, or pass --app; "
            "macOS blocks root /usr/bin/python3 from raw-disk access"
        )

    cache = Path.home() / "Library" / "Caches" / "UAVRC_EMMC_UFS_Tool"
    cache.mkdir(parents=True, exist_ok=True)
    session = macos_priv.get_session()
    try:
        for run in range(1, args.repeat + 1):
            out = cache / f"online_test_disk{args.disk}_{run}.json"
            gpt_args = [
                "list",
                "--disk",
                str(args.disk),
                "--json",
                str(out),
            ]
            rc, stderr = session.run_gpt(
                gpt_args,
                chown_paths=[str(out)],
                timeout=30,
            )
            if rc != 0:
                print(f"FAIL run={run} rc={rc}\n{stderr}", file=sys.stderr)
                return 1
            data = json.loads(out.read_text(encoding="utf-8"))
            count = int(data.get("count") or 0)
            print(f"OK run={run} rc=0 partitions={count} output={out}")
        return 0
    finally:
        macos_priv.shutdown_session()


if __name__ == "__main__":
    raise SystemExit(main())
