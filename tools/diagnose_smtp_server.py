#!/usr/bin/env python3
"""Run on ECS: diagnose SMTP readiness without printing secrets."""
from __future__ import annotations

import os
import smtplib
import socket
import sys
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
    mock = os.getenv("MOCK_EMAIL", "1").strip() not in {"0", "false", "False"}
    host = os.getenv("SMTP_HOST", "").strip()
    port = int(os.getenv("SMTP_PORT", "465"))
    user = os.getenv("SMTP_USER", "").strip()
    password = os.getenv("SMTP_PASS", "").strip()
    frm = os.getenv("SMTP_FROM", user).strip()
    placeholder = password.upper() in {"", "CHANGE_ME", "YOUR_PASSWORD", "xxx"}
    print("MOCK_EMAIL", mock)
    print("SMTP_HOST", host or "<empty>")
    print("SMTP_PORT", port)
    print("SMTP_USER", user or "<empty>")
    print("SMTP_FROM", frm or "<empty>")
    print("SMTP_PASS_set", bool(password))
    print("SMTP_PASS_placeholder", placeholder)
    print("SMTP_PASS_len", len(password))
    if not host or not user or not password or not frm:
        print("RESULT FAIL missing_smtp_fields")
        return 2
    if placeholder:
        print("RESULT FAIL smtp_pass_placeholder")
        return 3
    try:
        sock = socket.create_connection((host, port), timeout=10)
        sock.close()
        print("TCP_CONNECT OK")
    except Exception as e:
        print("TCP_CONNECT FAIL", type(e).__name__, str(e))
        print("RESULT FAIL tcp")
        return 4
    try:
        with smtplib.SMTP_SSL(host, port, timeout=15) as smtp:
            smtp.login(user, password)
            print("SMTP_LOGIN OK")
        print("RESULT OK")
        return 0
    except Exception as e:
        print("SMTP_LOGIN FAIL", type(e).__name__, str(e))
        print("RESULT FAIL smtp_auth_or_send")
        return 5


if __name__ == "__main__":
    raise SystemExit(main())
