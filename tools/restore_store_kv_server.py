#!/usr/bin/env python3
"""在 ECS 上执行：把 /tmp/store_restore.json 写入 RDS app_kv_config（商店应用/白名单）。

JSON 格式：
{
  "apps": [ {app_id, title, ...}, ... ],
  "entries": [ {host, path_prefix, require_https, note?}, ... ]
}
"""
from __future__ import annotations

import json
import os
import sys
from pathlib import Path

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
REPO_API = Path("/opt/emmc-ufs-tool/api")
RESTORE_JSON = Path("/tmp/store_restore.json")


def load_env(p: Path) -> None:
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#"):
            continue
        if line.lower().startswith("export "):
            line = line[7:].strip()
        if "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ[k] = v


def main() -> int:
    if not RESTORE_JSON.is_file():
        print(f"missing {RESTORE_JSON}", file=sys.stderr)
        return 2
    data = json.loads(RESTORE_JSON.read_text(encoding="utf-8"))
    apps = data.get("apps") if isinstance(data, dict) else None
    entries = data.get("entries") if isinstance(data, dict) else None
    if not isinstance(apps, list) or not apps:
        print("apps empty", file=sys.stderr)
        return 3
    load_env(ENV_FILE)
    sys.path.insert(0, str(REPO_API))
    from app import rds_core

    if not rds_core.rds_data_enabled():
        print("rds_data not enabled", file=sys.stderr)
        return 4

    # normalize apps
    norm_apps = []
    for raw in apps:
        if not isinstance(raw, dict):
            continue
        aid = str(raw.get("app_id") or "").strip().lower()
        if not aid:
            continue
        rec = dict(raw)
        rec["app_id"] = aid
        if "status" not in rec:
            rec["status"] = "published"
        if "category" not in rec:
            rec["category"] = "tools"
        if "description" not in rec:
            rec["description"] = ""
        norm_apps.append(rec)

    norm_entries = []
    for raw in entries or []:
        if not isinstance(raw, dict):
            continue
        host = str(raw.get("host") or "").strip().lower()
        path = str(raw.get("path_prefix") or "").strip()
        if not host or not path.startswith("/"):
            continue
        if len(path) > 1 and path.endswith("/"):
            path = path.rstrip("/")
        norm_entries.append(
            {
                "host": host,
                "path_prefix": path,
                "require_https": bool(raw.get("require_https", True)),
                "note": str(raw.get("note") or "").strip()[:200],
            }
        )

    rds_core.upsert_kv_config("store_apps", {"apps": norm_apps})
    rds_core.upsert_kv_config("store_allowlist", {"entries": norm_entries})
    print(f"STORE_RESTORE_OK apps={len(norm_apps)} allowlist={len(norm_entries)}")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
