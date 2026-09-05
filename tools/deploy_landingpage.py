#!/usr/bin/env python3
"""
一键：打包上传 landingpage/ 到服务器，并调用 sync_landing_dist.py 同步 dist/ 安装包。

环境变量（与 release_and_deploy.py / sync_landing_dist.py 一致）：
  UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER（必填）
  UAVRC_DEPLOY_IDENTITY  可选
  UAVRC_LANDING_REMOTE_ROOT  可选，默认 /var/www/uavrc/landingpage

用法：
  python tools/deploy_landingpage.py
  python tools/deploy_landingpage.py --dist-force    # dist 强制重传（同版本也覆盖）
  python tools/deploy_landingpage.py --skip-dist     # 仅静态站，不传 dist
  python tools/deploy_landingpage.py --dry-run
"""

from __future__ import annotations

import argparse
import os
import shlex
import subprocess
import sys
import tempfile
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
LANDING = ROOT / "landingpage"
DEFAULT_SSH_IDENTITY = ROOT / "backend" / "aliyun" / "uavrc-uosun-aliyun.pem"
REMOTE_TGZ = "/tmp/landingpage_uavrc.tgz"


def log(msg: str) -> None:
    print(msg, flush=True)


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


def main() -> None:
    parser = argparse.ArgumentParser(description="部署宣传站 landingpage + 可选同步 dist/")
    parser.add_argument("--dry-run", action="store_true", help="只打印步骤；dist 步骤会传给 sync_landing_dist.py")
    parser.add_argument("--skip-dist", action="store_true", help="不同步 dist/（仅上传静态站）")
    parser.add_argument(
        "--dist-force",
        action="store_true",
        help="同步 dist 时加 --force（同 APP_VERSION 也重传 exe）",
    )
    args = parser.parse_args()

    host = os.environ.get("UAVRC_DEPLOY_HOST", "").strip()
    user = os.environ.get("UAVRC_DEPLOY_USER", "").strip()
    remote_root = os.environ.get("UAVRC_LANDING_REMOTE_ROOT", "").strip() or "/var/www/uavrc/landingpage"
    remote_root = remote_root.rstrip("/")

    if not (host and user):
        raise SystemExit(
            "请设置 UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER。\n"
            "示例：$env:UAVRC_DEPLOY_HOST='uavrc.uosun.cn'; $env:UAVRC_DEPLOY_USER='root'"
        )
    if not LANDING.is_dir():
        raise SystemExit(f"缺少目录 {LANDING}")

    ssh_target = f"{user}@{host}"
    ssh_opts = ssh_all_opts()

    tmpdir = Path(tempfile.mkdtemp(prefix="uavrc_landing_"))
    tgz = tmpdir / "landingpage_uavrc.tgz"
    try:
        log("步骤 1：本地打包 landingpage/ …")
        if args.dry_run:
            log(f"[dry-run] tar -czf … -> {REMOTE_TGZ}，排除 __MACOSX、*.pyc")
        else:
            run_cmd(
                [
                    "tar",
                    "-czf",
                    str(tgz),
                    "--exclude=__MACOSX",
                    "--exclude=*.pyc",
                    "-C",
                    str(LANDING),
                    ".",
                ]
            )

        log("步骤 2：上传并解压到服务器 …")
        if args.dry_run:
            log(f"[dry-run] scp -> {ssh_target}:{REMOTE_TGZ}")
            log(
                f"[dry-run] ssh：mkdir -p {remote_root} && rm -rf {remote_root}/* && "
                f"tar -xzf {REMOTE_TGZ} -C {remote_root} && mkdir -p {remote_root}/dist && chown nginx:nginx"
            )
        else:
            run_cmd(["scp", *ssh_opts, "-q", str(tgz), f"{ssh_target}:{REMOTE_TGZ}"])
            remote_script = (
                "set -e; "
                f"mkdir -p {shlex.quote(remote_root)}; "
                f"rm -rf {shlex.quote(remote_root)}/*; "
                f"tar -xzf {shlex.quote(REMOTE_TGZ)} -C {shlex.quote(remote_root)}; "
                f"rm -f {shlex.quote(REMOTE_TGZ)}; "
                f"mkdir -p {shlex.quote(remote_root + '/dist')}; "
                f"chown -R nginx:nginx {shlex.quote(remote_root)}; "
                "echo OK: landingpage extracted"
            )
            run_cmd(["ssh", *ssh_opts, ssh_target, remote_script])

        if not args.skip_dist:
            log("步骤 3：同步 dist/（sync_landing_dist.py）…")
            sync_py = ROOT / "tools" / "sync_landing_dist.py"
            cmd = [sys.executable, str(sync_py)]
            if args.dist_force:
                cmd.append("--force")
            if args.dry_run:
                cmd.append("--dry-run")
            log("+ " + " ".join(shlex.quote(c) for c in cmd))
            subprocess.run(cmd, check=True)
        else:
            log("已跳过 dist 同步（--skip-dist）。")

        log("完成。验收：https://tool.uavrc.uosun.cn/ 与软件下载页。")
    finally:
        try:
            if tgz.exists():
                tgz.unlink()
        except OSError:
            pass
        try:
            tmpdir.rmdir()
        except OSError:
            pass


if __name__ == "__main__":
    main()
