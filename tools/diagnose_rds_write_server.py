#!/usr/bin/env python3
"""Run on ECS: check RDS read-only flags and write probe."""
from __future__ import annotations

import os
import sys
from pathlib import Path

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
REPO_API = Path("/opt/emmc-ufs-tool/api")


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
    load_env(ENV_FILE)
    sys.path.insert(0, str(REPO_API))
    from app import rds_core

    conn = rds_core.connect(connect_timeout=10, read_timeout=20, write_timeout=20)
    try:
        with conn.cursor() as cur:
            cur.execute("SELECT @@hostname AS host, @@read_only AS ro, @@super_read_only AS sro")
            print("read_flags", cur.fetchone())
            cur.execute(
                "CREATE TABLE IF NOT EXISTS __write_probe__ (id INT PRIMARY KEY) ENGINE=InnoDB"
            )
            cur.execute("INSERT INTO __write_probe__(id) VALUES (1) ON DUPLICATE KEY UPDATE id=id")
            print("write_probe OK")
    except Exception as e:
        print("write_probe FAIL", type(e).__name__, str(e))
        return 1
    finally:
        conn.close()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
