#!/usr/bin/env python3
"""Apply /tmp/sandbox_env_patch.json to /opt/emmc-ufs-tool/deploy/.env on ECS."""
from __future__ import annotations

import json
import re
from pathlib import Path

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
PATCH_FILE = Path("/tmp/sandbox_env_patch.json")


def main() -> int:
    updates = json.loads(PATCH_FILE.read_text(encoding="utf-8"))
    text = ENV_FILE.read_text(encoding="utf-8")
    for key, value in updates.items():
        pat = re.compile(rf"^{re.escape(key)}=.*$", re.M)
        if pat.search(text):
            text = pat.sub(f"{key}={value}", text)
        else:
            text = text.rstrip() + f"\n{key}={value}\n"
    ENV_FILE.write_text(text, encoding="utf-8")
    print("PATCHED", ",".join(sorted(updates.keys())))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
