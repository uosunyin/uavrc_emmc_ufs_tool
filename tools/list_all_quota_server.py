#!/usr/bin/env python3
import json, os, sys
from datetime import datetime, timezone
from pathlib import Path
import pymysql
sys.path.insert(0, "/opt/emmc-ufs-tool/api")
from app import user_cloud

ENV = Path("/opt/emmc-ufs-tool/deploy/.env")

def load_env(p):
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ[k] = v

def lic_status(lic):
    if str(lic.get("status")) == "revoked":
        return "revoked"
    exp_raw = lic.get("expire_at")
    if exp_raw is None or str(exp_raw).strip() in {"", "null", "None"}:
        return "active"
    now = datetime.now(timezone.utc)
    try:
        exp = datetime.fromisoformat(str(exp_raw))
        if exp.tzinfo is None:
            exp = exp.replace(tzinfo=timezone.utc)
    except Exception:
        return "expired"
    return "active" if exp > now else "expired"

load_env(ENV)
conn = pymysql.connect(
    host=os.environ["RDS_HOST"],
    port=int(os.environ.get("RDS_PORT", "3306")),
    user=os.environ["RDS_USER"],
    password=os.environ["RDS_PASSWORD"],
    database=os.environ["RDS_DB"],
    charset="utf8mb4",
)
with conn.cursor() as cur:
    cur.execute("SELECT user_id, payload_json FROM app_licenses")
    rows = cur.fetchall()
conn.close()
for uid, pj in rows:
    lic = json.loads(pj)
    active = bool(lic) and lic_status(lic) == "active"
    cq = lic.get("cloud_quota_bytes")
    card_q = int(cq) if cq is not None else None
    r = user_cloud.resolve_quota_limit(
        membership_plan=str(lic.get("membership_plan") or "none"),
        license_source=str(lic.get("source") or "") or None,
        license_active=active,
        card_quota_bytes=card_q,
        user_id=str(uid),
    )
    print(str(uid), lic.get("source"), lic.get("membership_plan"), lic_status(lic), r)
