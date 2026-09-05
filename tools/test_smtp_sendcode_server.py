#!/usr/bin/env python3
"""Run on ECS: hit local API send-code endpoints using .env (no secrets printed)."""
from __future__ import annotations

import json
import os
import urllib.error
import urllib.request
from pathlib import Path

ENV_FILE = Path("/opt/emmc-ufs-tool/deploy/.env")
BASE = "http://127.0.0.1:8000"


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


def post(path: str, body: dict) -> tuple[int, dict]:
    req = urllib.request.Request(
        BASE + path,
        data=json.dumps(body).encode("utf-8"),
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            raw = resp.read().decode("utf-8", "ignore")
            return resp.status, json.loads(raw) if raw else {}
    except urllib.error.HTTPError as e:
        raw = e.read().decode("utf-8", "ignore")
        try:
            return e.code, json.loads(raw) if raw else {}
        except json.JSONDecodeError:
            return e.code, {"raw": raw[:200]}


def main() -> int:
    load_env(ENV_FILE)
    token = os.getenv("ADMIN_API_TOKEN", "").strip()
    otp_target = os.getenv("ADMIN_OTP_TARGET", "").strip()
    allowed = [x.strip() for x in os.getenv("ADMIN_ALLOWED_EMAILS", "").split(",") if x.strip()]
    email = allowed[0] if allowed else otp_target
    print("otp_target_domain", otp_target.split("@")[-1] if "@" in otp_target else "<empty>")
    print("admin_email_domain", email.split("@")[-1] if "@" in email else "<empty>")

    code, body = post("/auth/send-code", {"channel": "email", "target": otp_target or email})
    print("USER_SEND", code, body.get("ok"), (body.get("error") or {}).get("code"), (body.get("data") or {}).get("request_id") or (body.get("error") or {}).get("detail", {}).get("request_id"))

    code, body = post("/auth/admin/send-code", {"admin_token": token})
    print("ADMIN_SEND", code, body.get("ok"), (body.get("error") or {}).get("code"), (body.get("data") or {}).get("request_id") or (body.get("error") or {}).get("detail", {}).get("request_id"))

    code, body = post("/auth/admin/email/send-code", {"email": email})
    print("ADMIN_EMAIL_SEND", code, body.get("ok"), (body.get("error") or {}).get("code"), (body.get("data") or {}).get("request_id") or (body.get("error") or {}).get("detail", {}).get("request_id"))
    return 0 if all(x.startswith(("USER_SEND 200", "ADMIN_SEND 200", "ADMIN_EMAIL_SEND 200")) for x in []) else 0


if __name__ == "__main__":
    raise SystemExit(main())
