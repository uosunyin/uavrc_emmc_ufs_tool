#!/usr/bin/env python3
"""
将运营后台 dash 的构建产物（dash/dist）同步到服务器上的 Nginx 站点目录。

站点：dash.uavrc.uosun.cn（配置见 backend/deploy/nginx/conf.d/dash.uavrc.uosun.cn.conf）

环境变量：
  UAVRC_DEPLOY_HOST        必填，如 uavrc.uosun.cn
  UAVRC_DEPLOY_USER        必填，如 root
  UAVRC_DEPLOY_IDENTITY    可选，SSH 私钥；缺省用 backend/aliyun/uavrc-uosun-aliyun.pem
  UAVRC_DASH_REMOTE_ROOT   可选，默认 /var/www/uavrc/dash

用法：
  cd dash && npm run build
  python tools/sync_dash_dist.py --dry-run
  python tools/sync_dash_dist.py
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DIST_DIR = ROOT / "dash" / "dist"
DEFAULT_SSH_IDENTITY = ROOT / "backend" / "aliyun" / "uavrc-uosun-aliyun.pem"
DEFAULT_REMOTE_ROOT = "/var/www/uavrc/dash"


def log(msg: str) -> None:
    print(msg, flush=True)


def ssh_opts() -> list[str]:
    opts: list[str] = []
    raw = os.environ.get("UAVRC_DEPLOY_IDENTITY", "").strip()
    if not raw and DEFAULT_SSH_IDENTITY.is_file():
        raw = str(DEFAULT_SSH_IDENTITY)
    if raw:
        key_path = Path(raw).expanduser()
        if not key_path.is_file():
            raise SystemExit(f"SSH 私钥文件不存在: {key_path}")
        opts += ["-i", str(key_path.resolve())]
    opts += [
        "-o",
        "StrictHostKeyChecking=accept-new",
        "-o",
        "ConnectTimeout=45",
        "-o",
        "ServerAliveInterval=20",
    ]
    return opts


def run_cmd(cmd: list[str], *, dry_run: bool) -> None:
    log("+ " + " ".join(shlex.quote(c) for c in cmd))
    if not dry_run:
        subprocess.run(cmd, check=True)


def main() -> None:
    parser = argparse.ArgumentParser(description="同步 dash/dist 到 dash.uavrc.uosun.cn 站点目录")
    parser.add_argument("--dry-run", action="store_true", help="只打印将执行的命令")
    args = parser.parse_args()

    host = os.environ.get("UAVRC_DEPLOY_HOST", "").strip()
    user = os.environ.get("UAVRC_DEPLOY_USER", "").strip()
    remote_root = (os.environ.get("UAVRC_DASH_REMOTE_ROOT", "").strip() or DEFAULT_REMOTE_ROOT).rstrip("/")

    if not (host and user):
        raise SystemExit(
            "需要环境变量 UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER。\n"
            "示例（PowerShell）：\n"
            "  $env:UAVRC_DEPLOY_HOST='uavrc.uosun.cn'\n"
            "  $env:UAVRC_DEPLOY_USER='root'"
        )
    if not (DIST_DIR / "index.html").is_file():
        raise SystemExit(f"未找到构建产物 {DIST_DIR / 'index.html'}，请先在 dash/ 执行 npm run build")

    target = f"{user}@{host}"
    opts = ssh_opts()
    payload = [str(p) for p in sorted(DIST_DIR.iterdir())]
    log(f"上传 {len(payload)} 个条目到 {target}:{remote_root}/")

    # 先清空旧产物再上传，避免残留带哈希的历史 assets 越积越多
    run_cmd(
        ["ssh", *opts, target, f"mkdir -p {shlex.quote(remote_root)} && rm -rf {shlex.quote(remote_root)}/*"],
        dry_run=args.dry_run,
    )
    run_cmd(["scp", *opts, "-q", "-r", *payload, f"{target}:{remote_root}/"], dry_run=args.dry_run)
    run_cmd(["ssh", *opts, target, f"chown -R nginx:nginx {shlex.quote(remote_root)}"], dry_run=args.dry_run)

    if args.dry_run:
        log("[dry-run] 未实际执行。")
        return
    log(f"完成。验证：curl -sSI https://dash.uavrc.uosun.cn | head -n 1 应为 200。")


if __name__ == "__main__":
    try:
        main()
    except subprocess.CalledProcessError as e:
        sys.exit(e.returncode)
