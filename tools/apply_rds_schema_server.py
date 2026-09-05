#!/usr/bin/env python3
"""
在 ECS 上执行：读取 /opt/emmc-ufs-tool/deploy/.env，连接 RDS，执行与 rds_core.ensure_schema 相同的建表语句
（CREATE TABLE IF NOT EXISTS，与 backend/api/sql/schema_rds.sql 一致）。

用法（在服务器上）：
  python3 /tmp/apply_rds_schema_server.py

或由发布机上传后执行：
  scp tools/apply_rds_schema_server.py root@HOST:/tmp/
  ssh root@HOST python3 /tmp/apply_rds_schema_server.py
"""

from __future__ import annotations

import os
import re
import sys
from pathlib import Path

REPO_API = Path("/opt/emmc-ufs-tool/api")
ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")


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
        if not k:
            continue
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ[k] = v


def main() -> int:
    if not ENV_FILE.is_file():
        print(f"missing env file: {ENV_FILE}", file=sys.stderr)
        return 2
    if not REPO_API.is_dir():
        print(f"missing api dir: {REPO_API}", file=sys.stderr)
        return 2
    load_env(ENV_FILE)
    sys.path.insert(0, str(REPO_API))
    from app import rds_core

    if not rds_core.mysql_creds_complete():
        print("MySQL 凭证未配全（RDS_* 或 LOCAL_MYSQL_*）", file=sys.stderr)
        return 3
    conn = rds_core.connect(connect_timeout=20, read_timeout=120, write_timeout=120)
    try:
        rds_core.ensure_schema(conn)
    finally:
        try:
            conn.close()
        except Exception:
            pass
    print("RDS_SCHEMA_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
