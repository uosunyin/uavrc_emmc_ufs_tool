#!/usr/bin/env python3
"""Live test /user/cloud/quota against running API (in-memory licenses)."""
from __future__ import annotations

import json
import os
import time
import urllib.request
from datetime import datetime, timezone
from pathlib import Path

import jwt

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
API = "http://127.0.0.1:8000"


def load_env(p: Path) -> None:
    for raw in p.read_text(encoding="utf-8").splitlines():
        line = raw.strip()
        if not line or line.startswith("#") or "=" not in line:
            continue
        k, v = line.split("=", 1)
        k, v = k.strip(), v.strip()
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ[k] = v


def issue_token(user_id: str) -> str:
    secret = os.environ.get("JWT_SECRET") or "dev-change-me"
    now = int(time.time())
    payload = {"type": "access", "sub": user_id, "iat": now, "exp": now + 900}
    return jwt.encode(payload, secret, algorithm="HS256")


def get_quota(user_id: str) -> dict:
    token = issue_token(user_id)
    req = urllib.request.Request(
        f"{API}/user/cloud/quota",
        headers={"Authorization": f"Bearer {token}"},
    )
    with urllib.request.urlopen(req, timeout=15) as resp:
        body = json.loads(resp.read().decode("utf-8"))
    return body


def main() -> int:
    load_env(ENV_FILE)
    sample_ids = [
        "u_2207c30be160",  # card_key
        "u_45eb49e77b8c",  # register_gift + bound card
        "u_2215d12ac131",  # card_key no weekly plan
    ]
    for uid in sample_ids:
        try:
            body = get_quota(uid)
            print(uid, json.dumps(body, ensure_ascii=False))
        except Exception as e:
            print(uid, "ERR", e)
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
