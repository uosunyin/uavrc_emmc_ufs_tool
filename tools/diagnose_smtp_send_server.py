#!/usr/bin/env python3
"""Run on ECS: SMTP login + send probe (no secrets printed)."""
from __future__ import annotations

import os
import smtplib
import sys
from email.message import EmailMessage
from pathlib import Path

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
        if len(v) >= 2 and v[0] == v[-1] and v[0] in "\"'":
            v = v[1:-1]
        os.environ[k] = v


def main() -> int:
    load_env(ENV_FILE)
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "465"))
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASS", "").strip()
    if len(password) >= 2 and password[0] == password[-1] and password[0] in "\"'":
        password = password[1:-1].strip()
    frm = os.getenv("SMTP_FROM", user).strip()
    to_addr = (os.getenv("ADMIN_OTP_TARGET") or frm).strip()
    print("to_domain", to_addr.split("@")[-1] if "@" in to_addr else "<invalid>")
    msg = EmailMessage()
    msg["Subject"] = "UAVRC SMTP probe"
    msg["From"] = f"UAVRC <{frm}>"
    msg["To"] = to_addr
    msg.set_content("SMTP probe ok. You can ignore this message.")
    try:
        with smtplib.SMTP_SSL(host, port, timeout=20) as smtp:
            smtp.login(user, password)
            print("SMTP_LOGIN OK")
            refused = smtp.send_message(msg)
            print("SMTP_SEND OK", "refused=", refused or {})
        print("RESULT OK")
        return 0
    except Exception as e:
        print("SMTP_SEND FAIL", type(e).__name__, str(e))
        print("RESULT FAIL")
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
