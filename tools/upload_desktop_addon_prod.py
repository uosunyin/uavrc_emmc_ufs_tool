#!/usr/bin/env python3
"""Upload a desktop addon zip to production admin API (super admin via admin_token)."""

from __future__ import annotations

import argparse
import json
import os
import sys
import urllib.error
import urllib.request


def main() -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--base", default=os.environ.get("UAVRC_API_BASE", "https://uavrc.uosun.cn/api"))
    ap.add_argument("--admin-token", default=os.environ.get("ADMIN_API_TOKEN", ""))
    ap.add_argument("--zip", required=True)
    args = ap.parse_args()
    base = args.base.rstrip("/")
    token = (args.admin_token or "").strip()
    if not token:
        print("ADMIN_API_TOKEN required", file=sys.stderr)
        return 2
    zpath = os.path.abspath(args.zip)
    if not os.path.isfile(zpath):
        print(f"zip not found: {zpath}", file=sys.stderr)
        return 2

    # 1) admin JWT
    body = json.dumps({"admin_token": token, "otp_code": None}).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/auth/admin/token",
        data=body,
        headers={"Content-Type": "application/json", "X-Request-Id": "upload_addon_cli"},
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=30) as resp:
            j = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"admin token failed: {e.read().decode('utf-8', 'ignore')}", file=sys.stderr)
        return 1
    jwt = ((j.get("data") or {}).get("access_token") or "").strip()
    if not jwt:
        print(f"no access_token: {j}", file=sys.stderr)
        return 1

    # 2) multipart upload
    boundary = "----UAVRCAddonBoundary7MA4YWxkTrZu0gW"
    filename = os.path.basename(zpath)
    with open(zpath, "rb") as f:
        raw = f.read()
    parts = []
    parts.append(f"--{boundary}\r\n".encode())
    parts.append(
        f'Content-Disposition: form-data; name="file"; filename="{filename}"\r\n'
        f"Content-Type: application/zip\r\n\r\n".encode()
    )
    parts.append(raw)
    parts.append(f"\r\n--{boundary}--\r\n".encode())
    data = b"".join(parts)
    ureq = urllib.request.Request(
        f"{base}/admin/addons/upload",
        data=data,
        headers={
            "Authorization": f"Bearer {jwt}",
            "Content-Type": f"multipart/form-data; boundary={boundary}",
            "X-Request-Id": "upload_addon_cli",
        },
        method="POST",
    )
    try:
        with urllib.request.urlopen(ureq, timeout=300) as resp:
            out = json.loads(resp.read().decode("utf-8"))
    except urllib.error.HTTPError as e:
        print(f"upload failed: {e.read().decode('utf-8', 'ignore')}", file=sys.stderr)
        return 1
    print(json.dumps(out, ensure_ascii=False, indent=2))
    return 0 if out.get("ok") else 1


if __name__ == "__main__":
    raise SystemExit(main())
