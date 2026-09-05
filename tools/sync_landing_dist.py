#!/usr/bin/env python3
"""
当桌面应用发版（app/main.py 的 APP_VERSION 已更新）且与 landingpage/data/downloads.json 一致时，
将仓库根目录 dist/ 中的安装包同步到宣传站或阿里云 OSS。

存储后端（--storage / UAVRC_STORAGE_BACKEND，默认 oss）：
  local  SCP 到服务器 landingpage/dist/（站点路径 /dist/）
  oss    上传到 OSS key={prefix}dist/{filename}，公开 URL 见 UAVRC_OSS_PUBLIC_BASE / UAVRC_DIST_PUBLIC_BASE

前置条件：
  - landingpage/data/downloads.json 中各条目的 version（去掉 v 前缀）须与 APP_VERSION 完全一致；
  - dist/ 下须存在 JSON 中列出的全部 filename。

环境变量：
  local: UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER（必填）；UAVRC_DEPLOY_IDENTITY、UAVRC_LANDING_REMOTE_ROOT
  oss:   UAVRC_OSS_ENDPOINT、UAVRC_OSS_BUCKET、UAVRC_OSS_ACCESS_KEY_ID、UAVRC_OSS_ACCESS_KEY_SECRET、
         UAVRC_OSS_PUBLIC_BASE（推荐）、UAVRC_OSS_PREFIX（可选）

用法：
  python tools/sync_landing_dist.py                 # auto：读 env，默认 oss
  python tools/sync_landing_dist.py --storage local
  python tools/sync_landing_dist.py --storage oss --force
  python tools/sync_landing_dist.py --dry-run
"""

from __future__ import annotations

import argparse
import json
import os
import re
import shlex
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
APP_MAIN = ROOT / "app" / "main.py"
DOWNLOADS_JSON = ROOT / "landingpage" / "data" / "downloads.json"
DIST_DIR = ROOT / "dist"


def resolve_local_dist_file(filename: str, *, version: str = "") -> Path | None:
    """Locate a downloads.json filename. Legacy DMGs live in dist/macos11/v{ver}/."""
    name = Path(str(filename).replace("\\", "/")).name
    if not name:
        return None
    ver = (version or "").lstrip("vV")
    candidates: list[Path] = []
    if "_macos11_" in name:
        if ver:
            candidates.append(DIST_DIR / "macos11" / f"v{ver}" / name)
        candidates.append(DIST_DIR / "macos11" / name)
    candidates.append(DIST_DIR / name)
    for path in candidates:
        if path.is_file():
            return path
    return None
DEFAULT_SSH_IDENTITY = ROOT / "backend" / "aliyun" / "uavrc-uosun-aliyun.pem"
CACHE_DIR = ROOT / ".cache"
CACHE_FILE = CACHE_DIR / "landing_dist_deployed.txt"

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


def ssh_all_opts() -> list[str]:
    return ssh_identity_opts() + ssh_extra_opts()


def run_cmd(cmd: list[str]) -> None:
    log("+ " + " ".join(shlex.quote(c) for c in cmd))
    subprocess.run(cmd, check=True)


def load_downloads_versions_and_files() -> tuple[str, list[str], list[str]]:
    if not DOWNLOADS_JSON.is_file():
        raise SystemExit(f"缺少 {DOWNLOADS_JSON}")
    data = json.loads(DOWNLOADS_JSON.read_text(encoding="utf-8"))
    items = data.get("items")
    if not isinstance(items, list) or not items:
        raise SystemExit("downloads.json 中 items 无效或为空")
    versions: set[str] = set()
    required: list[str] = []
    optional: list[str] = []
    for it in items:
        if not isinstance(it, dict):
            continue
        v = str(it.get("version", "")).strip().lstrip("vV")
        fn = str(it.get("filename", "")).strip()
        if v:
            versions.add(v)
        if not fn:
            continue
        if it.get("optional") is True:
            optional.append(fn)
        else:
            required.append(fn)
    if len(versions) != 1:
        raise SystemExit("downloads.json 中各条目的 version 须一致（仅允许一个版本号）")
    if not required:
        raise SystemExit("downloads.json 中未找到任何必传 filename")
    return next(iter(versions)), required, optional


def read_cached_deployed_version() -> str:
    try:
        return CACHE_FILE.read_text(encoding="utf-8").strip()
    except OSError:
        return ""


def write_cached_deployed_version(v: str) -> None:
    CACHE_DIR.mkdir(parents=True, exist_ok=True)
    CACHE_FILE.write_text(v.strip() + "\n", encoding="utf-8", newline="\n")


def resolve_storage(cli: str) -> str:
    from app import object_storage

    if cli and cli != "auto":
        if cli not in ("local", "oss"):
            raise SystemExit("--storage 须为 auto|local|oss")
        os.environ["UAVRC_STORAGE_BACKEND"] = cli
        return cli
    try:
        return object_storage.get_storage_backend()
    except object_storage.StorageError as e:
        raise SystemExit(e.message) from e


def sync_local(filenames: list[str], *, app_ver: str, dry_run: bool, force: bool) -> None:
    host = os.environ.get("UAVRC_DEPLOY_HOST", "").strip()
    user = os.environ.get("UAVRC_DEPLOY_USER", "").strip()
    remote_root = os.environ.get("UAVRC_LANDING_REMOTE_ROOT", "").strip() or "/var/www/uavrc/landingpage"
    remote_root = remote_root.rstrip("/")
    remote_dist = f"{remote_root}/dist"

    if not (host and user):
        raise SystemExit(
            "local 存储需要环境变量 UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER。\n"
            "示例（PowerShell）：\n"
            "  $env:UAVRC_DEPLOY_HOST='uavrc.uosun.cn'\n"
            "  $env:UAVRC_DEPLOY_USER='root'"
        )

    cached = read_cached_deployed_version()
    ssh_target = f"{user}@{host}"

    if dry_run:
        log(f"[dry-run] storage=local APP_VERSION={app_ver}，目标 {ssh_target}:{remote_dist}/")
        if cached == app_ver and not force:
            log("[dry-run] 正式执行时若不加 --force，将因本地缓存记录跳过上传。")
        else:
            log("[dry-run] ssh mkdir + scp 各文件 + chown nginx:nginx")
            for fn in filenames:
                log(f"  scp ... {fn}")
        return

    if cached == app_ver and not force:
        log(f"当前 APP_VERSION={app_ver} 已与上次上传记录一致，跳过 dist 同步（可用 --force 重传）。")
        return

    ssh_opts = ssh_all_opts()
    if "-i" in ssh_opts:
        ki = ssh_opts.index("-i")
        log("SSH 私钥：" + Path(ssh_opts[ki + 1]).name)

    log(f"将上传 {len(filenames)} 个文件到 {ssh_target}:{remote_dist}/（APP_VERSION={app_ver}）")

    run_cmd(["ssh", *ssh_opts, ssh_target, f"mkdir -p {shlex.quote(remote_dist)}"])
    for fn in filenames:
        local = resolve_local_dist_file(fn, version=app_ver)
        if local is None:
            raise SystemExit(f"dist/ 中缺少文件: {fn}")
        run_cmd(["scp", *ssh_opts, "-q", str(local.resolve()), f"{ssh_target}:{remote_dist}/{fn}"])
    run_cmd(
        [
            "ssh",
            *ssh_opts,
            ssh_target,
            f"chown -R nginx:nginx {shlex.quote(remote_dist)}",
        ]
    )
    write_cached_deployed_version(app_ver)
    log("dist 同步完成（local/SCP）。验证：在浏览器打开软件下载页，点击下载链接应返回 200。")


def sync_oss(filenames: list[str], *, app_ver: str, dry_run: bool, force: bool) -> None:
    from app import object_storage

    cached = read_cached_deployed_version()
    try:
        info = object_storage.storage_info()
        dist_base = object_storage.dist_public_base()
    except object_storage.StorageError as e:
        raise SystemExit(e.message) from e

    if dry_run:
        log(f"[dry-run] storage=oss APP_VERSION={app_ver} bucket={info.get('bucket')} base={dist_base}")
        if cached == app_ver and not force:
            log("[dry-run] 正式执行时若不加 --force，将因本地缓存记录跳过上传。")
        else:
            for fn in filenames:
                key = object_storage.dist_object_key(fn)
                log(f"  put {fn} -> {key} => {dist_base}/{fn}")
        return

    if cached == app_ver and not force:
        log(f"当前 APP_VERSION={app_ver} 已与上次上传记录一致，跳过 dist 同步（可用 --force 重传）。")
        return

    if not info.get("ok"):
        raise SystemExit(info.get("error") or "OSS 配置无效")

    log(f"将上传 {len(filenames)} 个文件到 OSS（APP_VERSION={app_ver}，base={dist_base}）")
    for fn in filenames:
        local = resolve_local_dist_file(fn, version=app_ver)
        if local is None:
            raise SystemExit(f"dist/ 中缺少文件: {fn}")
        key = object_storage.dist_object_key(fn)
        log(f"上传 {fn} -> {key}")
        try:
            obj = object_storage.put_file(key, str(local.resolve()), content_type="application/octet-stream")
        except object_storage.StorageError as e:
            raise SystemExit(e.message) from e
        log(f"  OK {obj.url} sha256={obj.sha256[:16]}… size={obj.size}")
    write_cached_deployed_version(app_ver)
    log("dist 同步完成（OSS）。请确认 downloads.json / 更新清单 download_url 指向 OSS/CDN 基址。")


def main() -> None:
    parser = argparse.ArgumentParser(description="将 dist/ 安装包同步到宣传站或 OSS")
    parser.add_argument("--dry-run", action="store_true", help="只打印将执行的步骤，不上传")
    parser.add_argument("--force", action="store_true", help="忽略本地缓存，强制上传当前版本")
    parser.add_argument(
        "--storage",
        choices=("auto", "local", "oss"),
        default="auto",
        help="存储后端：auto 读 UAVRC_STORAGE_BACKEND（默认 oss）",
    )
    args = parser.parse_args()

    backend = resolve_storage(args.storage)
    app_ver = read_app_version()
    json_ver, required, optional = load_downloads_versions_and_files()
    skipped_optional = [f for f in optional if resolve_local_dist_file(f, version=app_ver) is None]
    present_optional = [f for f in optional if resolve_local_dist_file(f, version=app_ver) is not None]
    if skipped_optional:
        log(f"跳过未构建的可选包: {skipped_optional}")
    filenames = required + present_optional

    if json_ver != app_ver:
        raise SystemExit(
            f"版本不一致：app/main.py APP_VERSION={app_ver!r}，"
            f"landingpage/data/downloads.json version（去 v）={json_ver!r}。\n"
            "请先更新 downloads.json 与 pages/software-download.js 中的 FALLBACK，再同步 dist。"
        )

    missing = [f for f in filenames if resolve_local_dist_file(f, version=app_ver) is None]
    if missing:
        raise SystemExit(
            f"dist/ 中缺少文件（主线在 dist/，Legacy 在 dist/macos11/v{{ver}}/）：{missing}"
        )

    log(f"storage={backend}")
    if backend == "oss":
        sync_oss(filenames, app_ver=app_ver, dry_run=bool(args.dry_run), force=bool(args.force))
    else:
        sync_local(filenames, app_ver=app_ver, dry_run=bool(args.dry_run), force=bool(args.force))


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        raise SystemExit(e.returncode) from e
