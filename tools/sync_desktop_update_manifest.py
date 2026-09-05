#!/usr/bin/env python3
"""
从 APP_VERSION + landingpage/data/downloads.json（或 dist/ 本地 Setup）生成桌面更新清单，
并可选上传到生产 Nginx：/var/www/uavrc/releases/{stable|beta}.json

环境变量（与 deploy_landingpage / release_and_deploy 一致）：
  UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER（上传时必填）
  UAVRC_DEPLOY_IDENTITY  可选
  UAVRC_RELEASES_REMOTE_DIR  可选，默认 /var/www/uavrc/releases
  UAVRC_DIST_PUBLIC_BASE     可选；OSS 模式未设时由 object_storage.dist_public_base() 推导
  UAVRC_STORAGE_BACKEND      可选，默认 oss（影响 dist 公开基址推导）

用法：
  python tools/sync_desktop_update_manifest.py
  python tools/sync_desktop_update_manifest.py --channel stable --upload
  python tools/sync_desktop_update_manifest.py --channel beta --upload --dry-run
  python tools/sync_desktop_update_manifest.py --sha256   # 对本地 Setup 计算 sha256 写入清单
  python tools/sync_desktop_update_manifest.py --push-api  # PUT /admin/desktop-update（需 ADMIN_API_TOKEN）
  python tools/sync_desktop_update_manifest.py --platform macos --arch x86_64 --sha256
  python tools/sync_desktop_update_manifest.py --platform macos --arch arm64 --upload --push-api
"""

from __future__ import annotations

import argparse
import hashlib
import json
import os
import re
import shlex
import subprocess
import sys
import urllib.error
import urllib.request
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
APP_MAIN = ROOT / "app" / "main.py"
DOWNLOADS_JSON = ROOT / "landingpage" / "data" / "downloads.json"
DIST_DIR = ROOT / "dist"
OUT_DIR = ROOT / "docs" / "releases"
DEFAULT_SSH_IDENTITY = ROOT / "backend" / "aliyun" / "uavrc-uosun-aliyun.pem"
DEFAULT_REMOTE_DIR = "/var/www/uavrc/releases"
DEFAULT_DIST_BASE = "https://tool.uavrc.uosun.cn/dist"

sys.path.insert(0, str(ROOT / "backend" / "api"))


def log(msg: str) -> None:
    print(msg, flush=True)


def read_app_version() -> str:
    t = APP_MAIN.read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', t)
    if not m:
        raise SystemExit("无法在 app/main.py 中找到 APP_VERSION")
    return m.group(1).strip()


def ssh_identity_opts() -> list[str]:
    raw = os.environ.get("UAVRC_DEPLOY_IDENTITY", "").strip()
    if not raw and DEFAULT_SSH_IDENTITY.is_file():
        raw = str(DEFAULT_SSH_IDENTITY)
    if not raw:
        return []
    key_path = Path(raw).expanduser()
    if not key_path.is_file():
        raise SystemExit(f"SSH 私钥文件不存在: {key_path}")
    return ["-i", str(key_path.resolve())]


def ssh_extra_opts() -> list[str]:
    opts: list[str] = [
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=45",
        "-o",
        "ServerAliveInterval=20",
        "-o",
        "ServerAliveCountMax=4",
    ]
    if os.environ.get("UAVRC_DEPLOY_SSH_BATCH", "").strip().lower() in ("1", "true", "yes", "on"):
        opts.extend(["-o", "BatchMode=yes"])
    return opts


def run_cmd(cmd: list[str]) -> None:
    log("+ " + " ".join(shlex.quote(c) for c in cmd))
    subprocess.run(cmd, check=True)


def resolve_local_dist_file(filename: str, *, version: str = "", sku: str = "") -> Path | None:
    """Find a package on disk. Legacy builds live in dist/macos11/v{ver}/."""
    name = Path(str(filename).replace("\\", "/")).name
    if not name:
        return None
    ver = (version or "").lstrip("vV")
    candidates: list[Path] = []
    if sku == "macos11" or "_macos11_" in name:
        if ver:
            candidates.append(DIST_DIR / "macos11" / f"v{ver}" / name)
        candidates.append(DIST_DIR / "macos11" / name)
    candidates.append(DIST_DIR / name)
    for path in candidates:
        if path.is_file():
            return path
    return None


def pick_macos_filename(version: str, arch: str, *, sku: str = "macos") -> tuple[str, Path | None]:
    ver = version.lstrip("vV")
    a = "x86_64" if arch in ("x86_64", "amd64", "x64", "intel") else "arm64"
    token = "macos11" if sku == "macos11" else "macos"
    preferred = f"UAVRC_EMMC_UFS_Tool_v{ver}_{token}_{a}.dmg"
    local = resolve_local_dist_file(preferred, version=ver, sku=sku)
    if local is not None:
        return preferred, local
    if DOWNLOADS_JSON.is_file():
        data = json.loads(DOWNLOADS_JSON.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list):
            want_id = f"{token}_{a}"
            for it in items:
                if not isinstance(it, dict):
                    continue
                if str(it.get("id") or "") == want_id:
                    fn = str(it.get("filename") or "").strip()
                    if fn:
                        p = resolve_local_dist_file(fn, version=ver, sku=sku)
                        return fn, p
    return preferred, None


def pick_setup_filename(version: str) -> tuple[str, Path | None]:
    """Return (filename, local_path_or_None) for Inno Setup package."""
    ver = version.lstrip("vV")
    preferred = f"UAVRC_EMMC_UFS_Tool_Setup_v{ver}.exe"
    local = DIST_DIR / preferred
    if local.is_file():
        return preferred, local

    if DOWNLOADS_JSON.is_file():
        data = json.loads(DOWNLOADS_JSON.read_text(encoding="utf-8"))
        items = data.get("items") if isinstance(data, dict) else None
        if isinstance(items, list):
            for it in items:
                if not isinstance(it, dict):
                    continue
                fn = str(it.get("filename") or "").strip()
                typ = str(it.get("type") or "")
                iv = str(it.get("version") or "").strip().lstrip("vV")
                if iv != ver:
                    continue
                if "Inno" in typ or "Setup" in fn or "安装" in typ:
                    p = DIST_DIR / fn
                    return fn, (p if p.is_file() else None)

    # Fall back to naming convention even if file missing locally
    return preferred, None


def sha256_file(path: Path) -> str:
    h = hashlib.sha256()
    with path.open("rb") as f:
        while True:
            b = f.read(1024 * 1024)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def http_ok(url: str, timeout: int = 20) -> bool:
    req = urllib.request.Request(url, method="HEAD", headers={"User-Agent": "UAVRC-manifest-sync"})
    try:
        with urllib.request.urlopen(req, timeout=timeout) as resp:
            return 200 <= int(getattr(resp, "status", 200) or 200) < 300
    except Exception:
        # Some hosts disallow HEAD; try Range GET
        req2 = urllib.request.Request(
            url,
            headers={"User-Agent": "UAVRC-manifest-sync", "Range": "bytes=0-0"},
        )
        try:
            with urllib.request.urlopen(req2, timeout=timeout) as resp:
                code = int(getattr(resp, "status", 200) or 200)
                return code in (200, 206)
        except Exception:
            return False


def resolve_dist_public_base() -> str:
    """Prefer explicit UAVRC_DIST_PUBLIC_BASE; else OSS-aware default from object_storage."""
    explicit = os.environ.get("UAVRC_DIST_PUBLIC_BASE", "").strip().rstrip("/")
    if explicit:
        return explicit
    try:
        from app import object_storage

        return object_storage.dist_public_base()
    except Exception:
        return DEFAULT_DIST_BASE


def build_manifest(
    *,
    version: str,
    channel: str,
    with_sha256: bool,
    notes_zh: str,
    notes_en: str,
    platform: str = "windows",
    arch: str = "",
    sku: str = "macos",
) -> dict:
    dist_base = resolve_dist_public_base()
    plat = (platform or "windows").strip().lower()
    if plat == "macos":
        filename, local = pick_macos_filename(version, arch or "arm64", sku=sku)
    else:
        filename, local = pick_setup_filename(version)
    download_url = f"{dist_base}/{filename}"
    size = int(local.stat().st_size) if local is not None else 0
    sha = ""
    if with_sha256:
        if local is None:
            raise SystemExit(f"--sha256 需要本地文件: {DIST_DIR / filename}")
        log(f"计算 sha256: {local}")
        sha = sha256_file(local)
    if channel == "beta" and not notes_zh:
        notes_zh = f"内测通道 {version}"
    if channel == "beta" and not notes_en:
        notes_en = f"Beta channel {version}"
    if channel == "stable" and not notes_zh:
        notes_zh = f"正式版 {version}：请下载安装包覆盖升级。"
    if channel == "stable" and not notes_en:
        notes_en = f"Stable {version}: download the installer to upgrade."
    if channel == "stable-legacy" and not notes_zh:
        notes_zh = f"macOS 11–12 Intel 兼容版 {version}：仅适用于 Intel Big Sur / Monterey。"
    if channel == "stable-legacy" and not notes_en:
        notes_en = f"macOS 11–12 Intel compatibility {version}: Intel Big Sur / Monterey only."
    out = {
        "version": version.lstrip("vV"),
        "download_url": download_url,
        "sha256": sha,
        "size": size,
        "notes_zh": notes_zh,
        "notes_en": notes_en,
        "force_update": False,
        "enabled": True,
    }
    if plat == "macos":
        a = "x86_64" if (arch or "arm64") in ("x86_64", "amd64", "x64", "intel") else "arm64"
        out["platform"] = "macos"
        out["arch"] = a
    return out


def admin_login_jwt(api_base: str, admin_token: str) -> str:
    base = api_base.rstrip("/")
    body = json.dumps({"admin_token": admin_token, "otp_code": None}).encode("utf-8")
    req = urllib.request.Request(
        f"{base}/auth/admin/token",
        data=body,
        headers={"Content-Type": "application/json", "Accept": "application/json"},
        method="POST",
    )
    with urllib.request.urlopen(req, timeout=30) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
    if not data.get("ok"):
        raise SystemExit(f"admin login failed: {data}")
    jwt = str((data.get("data") or {}).get("access_token") or "").strip()
    if not jwt:
        raise SystemExit("admin login: missing access_token")
    return jwt


def push_api(
    manifest: dict,
    *,
    channel: str,
    force_update: bool,
    enabled: bool,
    dry_run: bool,
    platform: str = "windows",
    arch: str = "",
) -> None:
    api_base = (
        os.environ.get("UAVRC_BACKEND_API_BASE", "").strip()
        or os.environ.get("UAVRC_API_BASE", "").strip()
        or "https://uavrc.uosun.cn/api"
    )
    admin_token = os.environ.get("ADMIN_API_TOKEN", "").strip()
    if not admin_token:
        raise SystemExit("--push-api 需要环境变量 ADMIN_API_TOKEN（超管口令）")
    body = {
        "channel": channel,
        "platform": (platform or "windows").strip().lower() or "windows",
        "version": manifest.get("version") or "",
        "download_url": manifest.get("download_url") or "",
        "sha256": manifest.get("sha256") or "",
        "size": int(manifest.get("size") or 0),
        "notes_zh": manifest.get("notes_zh") or "",
        "notes_en": manifest.get("notes_en") or "",
        "force_update": bool(force_update),
        "enabled": bool(enabled),
    }
    if body["platform"] == "macos":
        body["arch"] = (arch or manifest.get("arch") or "arm64")
    if dry_run:
        log(f"[dry-run] PUT {api_base.rstrip('/')}/admin/desktop-update\n{json.dumps(body, ensure_ascii=False, indent=2)}")
        return
    jwt = admin_login_jwt(api_base, admin_token)
    raw = json.dumps(body).encode("utf-8")
    req = urllib.request.Request(
        f"{api_base.rstrip('/')}/admin/desktop-update",
        data=raw,
        headers={
            "Content-Type": "application/json",
            "Accept": "application/json",
            "Authorization": f"Bearer {jwt}",
        },
        method="PUT",
    )
    with urllib.request.urlopen(req, timeout=45) as resp:
        data = json.loads(resp.read().decode("utf-8", "ignore") or "{}")
    if not data.get("ok"):
        raise SystemExit(f"push-api failed: {data}")
    log(f"已 PUT /admin/desktop-update channel={channel} version={body['version']}")


def main() -> None:
    parser = argparse.ArgumentParser(description="同步桌面检查更新清单 stable/beta/stable-legacy.json")
    parser.add_argument("--channel", choices=("stable", "beta", "stable-legacy"), default="stable")
    parser.add_argument("--platform", choices=("windows", "macos"), default="windows")
    parser.add_argument(
        "--sku",
        choices=("macos", "macos11"),
        default="",
        help="macOS 产物名：macos（13+）或 macos11（Legacy）。stable-legacy 默认 macos11",
    )
    parser.add_argument(
        "--arch",
        choices=("arm64", "x86_64"),
        default="arm64",
        help="仅 macos：产物架构（默认 arm64）",
    )
    parser.add_argument("--version", default="", help="覆盖版本（默认 APP_VERSION）")
    parser.add_argument("--upload", action="store_true", help="scp 到生产 releases 目录")
    parser.add_argument("--push-api", action="store_true", help="同步到 API RDS（PUT /admin/desktop-update）")
    parser.add_argument("--force-update", action="store_true", help="写入 force_update=true（软强制）")
    parser.add_argument("--disabled", action="store_true", help="写入 enabled=false")
    parser.add_argument("--dry-run", action="store_true")
    parser.add_argument("--sha256", action="store_true", help="写入本地 Setup 的 sha256")
    parser.add_argument("--notes-zh", default="")
    parser.add_argument("--notes-en", default="")
    parser.add_argument(
        "--skip-url-check",
        action="store_true",
        help="上传前不检查 download_url 是否可访问",
    )
    args = parser.parse_args()
    sku = (args.sku or "").strip().lower()
    if not sku:
        sku = "macos11" if args.channel == "stable-legacy" else "macos"
    if args.channel == "stable-legacy":
        if args.platform != "macos":
            raise SystemExit("stable-legacy 仅用于 macOS（请加 --platform macos）")
        if args.arch != "x86_64":
            raise SystemExit("stable-legacy 首期仅支持 Intel x86_64（请加 --arch x86_64）")
        sku = "macos11"

    version = (args.version or read_app_version()).strip().lstrip("vV")
    manifest = build_manifest(
        version=version,
        channel=args.channel,
        with_sha256=bool(args.sha256),
        notes_zh=args.notes_zh.strip(),
        notes_en=args.notes_en.strip(),
        platform=args.platform,
        arch=args.arch,
        sku=sku,
    )
    manifest["force_update"] = bool(args.force_update)
    manifest["enabled"] = not bool(args.disabled)
    OUT_DIR.mkdir(parents=True, exist_ok=True)
    if args.platform == "macos":
        out_path = OUT_DIR / f"{args.channel}-macos.json"
        existing: dict = {}
        if out_path.is_file():
            try:
                existing = json.loads(out_path.read_text(encoding="utf-8"))
            except Exception:
                existing = {}
        nested: dict = {}
        if isinstance(existing, dict):
            for key in ("arm64", "x86_64"):
                blob = existing.get(key)
                if isinstance(blob, dict) and blob.get("version"):
                    nested[key] = blob
            if "version" in existing and "arm64" not in nested:
                nested["arm64"] = {k: v for k, v in existing.items() if k not in ("arm64", "x86_64")}
        nested[args.arch] = manifest
        text = json.dumps(nested, ensure_ascii=False, indent=2) + "\n"
    else:
        out_path = OUT_DIR / f"{args.channel}.json"
        text = json.dumps(manifest, ensure_ascii=False, indent=2) + "\n"
    if args.dry_run:
        log(f"[dry-run] would write {out_path}:\n{text}")
    else:
        out_path.write_text(text, encoding="utf-8")
        log(f"已写入 {out_path}")

    url = str(manifest.get("download_url") or "")
    if not args.skip_url_check and url:
        ok = http_ok(url)
        log(f"download_url 可达性: {'OK' if ok else 'FAIL'}  {url}")
        if (args.upload or args.push_api) and not ok:
            raise SystemExit(
                "download_url 不可访问。请先 python tools/sync_landing_dist.py --force 上传 Setup，"
                "或使用 --skip-url-check（不推荐）。"
            )

    if args.push_api:
        push_api(
            manifest,
            channel=args.channel,
            force_update=bool(args.force_update),
            enabled=not bool(args.disabled),
            dry_run=bool(args.dry_run),
            platform=args.platform,
            arch=args.arch,
        )

    if not args.upload:
        return

    host = os.environ.get("UAVRC_DEPLOY_HOST", "").strip()
    user = os.environ.get("UAVRC_DEPLOY_USER", "").strip()
    remote_dir = (
        os.environ.get("UAVRC_RELEASES_REMOTE_DIR", "").strip() or DEFAULT_REMOTE_DIR
    ).rstrip("/")
    if not (host and user):
        raise SystemExit(
            "上传需要 UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER。\n"
            "示例：$env:UAVRC_DEPLOY_HOST='uavrc.uosun.cn'; $env:UAVRC_DEPLOY_USER='root'"
        )
    remote_name = f"{args.channel}-macos.json" if args.platform == "macos" else f"{args.channel}.json"
    remote_path = f"{remote_dir}/{remote_name}"
    ssh_target = f"{user}@{host}"
    ssh_opts = ssh_identity_opts() + ssh_extra_opts()
    if args.dry_run:
        log(f"[dry-run] scp {out_path} -> {ssh_target}:{remote_path}")
        return
    run_cmd(["ssh", *ssh_opts, ssh_target, f"mkdir -p {shlex.quote(remote_dir)}"])
    run_cmd(["scp", *ssh_opts, "-q", str(out_path), f"{ssh_target}:{remote_path}"])
    log(f"已上传 https://uavrc.uosun.cn/releases/{remote_name}")


if __name__ == "__main__":
    try:
        main()
    except urllib.error.HTTPError as e:
        detail = e.read().decode("utf-8", "ignore")
        raise SystemExit(f"HTTP {e.code}: {detail}") from e
    except subprocess.CalledProcessError as e:
        raise SystemExit(e.returncode) from e
