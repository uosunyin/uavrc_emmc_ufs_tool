#!/usr/bin/env python3
"""
一键：递增版本号 → 同步桌面/安装包版本文件 → 归档 CHANGELOG「未发布」→ 可选 SSH 部署（Docker 或 systemd）。

部署依赖（本机）：
  - OpenSSH 客户端：`ssh` / `scp`（Windows 10+ 可选功能，或 Git Bash）
  - 远端已安装 Docker 与 Compose，目录结构为：
      $UAVRC_DEPLOY_PATH/api/
      $UAVRC_DEPLOY_PATH/deploy/   （含 docker-compose.prod.yml 与服务器上的 .env，勿提交）

环境变量（部署时必填）：
  UAVRC_DEPLOY_HOST   例如 uavrc.uosun.cn 或 IP
  UAVRC_DEPLOY_USER   例如 root
  UAVRC_DEPLOY_PATH   解压后包含 api/、deploy/ 的父目录
                        Docker 示例：/opt/uavrc
                        systemd 示例（见 deploy/systemd）：/opt/emmc-ufs-tool

  UAVRC_DEPLOY_MODE   可选：docker（默认）| systemd | auto
                        auto：SSH 到服务器自动判断（优先看 :8000 监听进程、容器名、systemd 单元）
  UAVRC_SYSTEMD_SERVICE  systemd 模式下的单元名，默认 emmc-ufs-api

  预发（staging，与生产隔离）：
  UAVRC_STAGING_DEPLOY_PATH   必填，例如 /opt/uavrc-staging（与生产目录不同）
  UAVRC_STAGING_DEPLOY_HOST   可选，默认同 UAVRC_DEPLOY_HOST
  UAVRC_STAGING_DEPLOY_USER   可选，默认同 UAVRC_DEPLOY_USER
  UAVRC_STAGING_PUBLIC_BASE   可选，部署完成日志中的验收 URL，默认 https://staging.uavrc.uosun.cn/api

用法：
  python tools/release_and_deploy.py              # 仅升版 + 更新文件（不部署）
  python tools/release_and_deploy.py --deploy     # 升版后打包上传并重建 api 容器
  python tools/release_and_deploy.py --deploy-only --auto  # 推荐：自动探测 docker/systemd 与代码目录
  python tools/release_and_deploy.py --deploy-only  # 不升版，仅重试部署（当前目录代码）
  python tools/release_and_deploy.py --deploy-only --target staging  # 仅部署预发（须 UAVRC_STAGING_DEPLOY_PATH）
  python tools/release_and_deploy.py --bump minor --deploy --dry-run

可选环境变量：
  UAVRC_DEPLOY_SSH_BATCH=1  # 为 1 时 ssh/scp 加 BatchMode=yes（仅密钥登录，无密钥则立刻失败，适合 CI）
  UAVRC_DEPLOY_IDENTITY=路径  # SSH 私钥 .pem；不设则若存在 backend/aliyun/uavrc-uosun-aliyun.pem 会自动使用

详见 docs/RELEASE_PROCESS.md
"""

from __future__ import annotations

import argparse
import datetime as dt
import os
import re
import shlex
import subprocess
import tempfile
import urllib.request
import urllib.error
from pathlib import Path


ROOT = Path(__file__).resolve().parent.parent
DEFAULT_SSH_IDENTITY = ROOT / "backend" / "aliyun" / "uavrc-uosun-aliyun.pem"
APP_MAIN = ROOT / "app" / "main.py"
VERSION_INFO = ROOT / "version_info.txt"
API_VERSION_FILE = ROOT / "backend" / "api" / "VERSION"
CHANGELOG = ROOT / "docs" / "CHANGELOG.md"
BACKEND = ROOT / "backend"
DEPLOY_LOG = ROOT / "backend" / "deploy" / "logs" / "DEPLOYMENTS.md"


def log(msg: str) -> None:
    print(msg, flush=True)


def ssh_identity_opts() -> list[str]:
    """-i 私钥；优先环境变量 UAVRC_DEPLOY_IDENTITY，否则使用仓库内默认 pem（若存在）。"""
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


def read_app_version() -> str:
    t = APP_MAIN.read_text(encoding="utf-8")
    m = re.search(r'APP_VERSION\s*=\s*"([^"]+)"', t)
    if not m:
        raise SystemExit("无法在 app/main.py 中找到 APP_VERSION")
    return m.group(1).strip()


def parse_semver(s: str) -> tuple[int, int, int]:
    s = s.lstrip("vV")
    parts = re.split(r"[.\-+]", s, maxsplit=3)
    nums: list[int] = []
    for p in parts[:3]:
        if not p.isdigit():
            break
        nums.append(int(p))
    while len(nums) < 3:
        nums.append(0)
    return nums[0], nums[1], nums[2]


def bump_semver(s: str, kind: str) -> str:
    a, b, c = parse_semver(s)
    if kind == "major":
        return f"{a + 1}.0.0"
    if kind == "minor":
        return f"{a}.{b + 1}.0"
    return f"{a}.{b}.{c + 1}"


def semver_to_win_quad(s: str) -> tuple[int, int, int, int]:
    a, b, c = parse_semver(s)
    return a, b, c, 0


def write_app_version(new_ver: str) -> None:
    t = APP_MAIN.read_text(encoding="utf-8")
    t2, n = re.subn(r'(APP_VERSION\s*=\s*")[^"]+(")', rf"\g<1>{new_ver}\g<2>", t, count=1)
    if n != 1:
        raise SystemExit("替换 APP_VERSION 失败")
    APP_MAIN.write_text(t2, encoding="utf-8", newline="\n")


def write_api_version(new_ver: str) -> None:
    API_VERSION_FILE.write_text(new_ver.strip() + "\n", encoding="utf-8", newline="\n")


def write_version_info_txt(new_ver: str) -> None:
    a, b, c, d = semver_to_win_quad(new_ver)
    w = f"{a}.{b}.{c}.{d}"
    t = VERSION_INFO.read_text(encoding="utf-8")
    t = re.sub(r"filevers=\([^)]+\)", f"filevers=({a}, {b}, {c}, {d})", t, count=1)
    t = re.sub(r"prodvers=\([^)]+\)", f"prodvers=({a}, {b}, {c}, {d})", t, count=1)
    t = re.sub(r"StringStruct\(u'FileVersion', u'[^']+'\)", f"StringStruct(u'FileVersion', u'{w}')", t, count=1)
    t = re.sub(
        r"StringStruct\(u'ProductVersion', u'[^']+'\)",
        f"StringStruct(u'ProductVersion', u'{w}')",
        t,
        count=1,
    )
    VERSION_INFO.write_text(t, encoding="utf-8", newline="\n")


def promote_changelog(new_ver: str, date_str: str) -> None:
    if not CHANGELOG.exists():
        print("CHANGELOG 不存在，跳过")
        return
    text = CHANGELOG.read_text(encoding="utf-8")
    m = re.search(r"(# 更新日志\n\n)## 未发布\n(.*?)(\n---\n\n)(?=## v)", text, flags=re.DOTALL)
    if not m:
        print("CHANGELOG：未匹配「未发布」块（直到下一节 ## v），跳过归档")
        return
    head, body, sep = m.group(1), m.group(2), m.group(3)
    rest = text[m.end() :]
    new_text = (
        f"{head}## 未发布\n\n"
        f"（下一版变更请写在此处；发布脚本会再升版并归档。）\n\n"
        f"---\n\n"
        f"## v{new_ver} - {date_str}\n"
        f"{body.strip()}\n\n"
        f"{sep}"
        f"{rest}"
    )
    CHANGELOG.write_text(new_text, encoding="utf-8", newline="\n")
    log(f"CHANGELOG：已归档为 v{new_ver} - {date_str}")


def run_cmd(cmd: list[str]) -> None:
    log("+ " + shlex.join(cmd))
    subprocess.run(cmd, check=True)


def _read_git_head_short() -> str:
    try:
        r = subprocess.run(["git", "rev-parse", "--short", "HEAD"], cwd=str(ROOT), capture_output=True, text=True)
        if r.returncode != 0:
            return ""
        return (r.stdout or "").strip()
    except Exception:
        return ""


def _http_get_json(url: str, *, timeout: int = 12) -> dict:
    req = urllib.request.Request(url, headers={"Accept": "application/json", "User-Agent": "release_and_deploy.py"})
    with urllib.request.urlopen(req, timeout=timeout) as resp:
        raw = resp.read().decode("utf-8", "ignore")
    try:
        import json

        obj = json.loads(raw) if raw.strip() else {}
        return obj if isinstance(obj, dict) else {}
    except Exception:
        return {}


def append_deploy_log(
    *,
    deploy_target: str,
    host: str,
    mode: str,
    rpath: str,
    api_base: str,
    expected_ver: str,
    ok: bool,
    health_api_version: str = "",
    data_store: str = "",
) -> None:
    DEPLOY_LOG.parent.mkdir(parents=True, exist_ok=True)
    if not DEPLOY_LOG.exists():
        DEPLOY_LOG.write_text(
            "# 后台部署台账\n\n"
            "> 自动追加记录的入口：`tools/release_and_deploy.py`（部署成功后写入；不包含任何机密）。\n\n"
            "| 时间(本机) | 环境 | Host | 部署方式 | 代码路径 | 目标API_BASE | 期望版本 | /health.api_version | data_store | git | 结果 |\n"
            "|---|---|---|---|---|---|---:|---:|---|---|---|\n",
            encoding="utf-8",
            newline="\n",
        )
    ts = dt.datetime.now().strftime("%Y-%m-%d %H:%M:%S")
    git = _read_git_head_short()
    res = "OK" if ok else "FAIL"
    line = (
        f"| {ts} | {deploy_target} | {host} | {mode} | {rpath} | {api_base} | {expected_ver} | "
        f"{health_api_version or '-'} | {data_store or '-'} | {git or '-'} | {res} |\n"
    )
    with DEPLOY_LOG.open("a", encoding="utf-8", newline="\n") as f:
        f.write(line)


# 远端探测：不依赖本机路径猜测；PATH 优先从 systemd WorkingDirectory 推导
_SSH_DETECT_MODE = r"""
set +e
LINE=$(ss -tlnp 2>/dev/null | grep ':8000' | head -1 || true)
if echo "$LINE" | grep -q docker-proxy; then echo MODE=docker; exit 0; fi
if echo "$LINE" | grep -qE 'python|uvicorn'; then echo MODE=systemd; exit 0; fi
if command -v docker >/dev/null 2>&1; then
  if docker ps --format '{{.Names}}' 2>/dev/null | grep -qx emmc-ufs-api; then echo MODE=docker; exit 0; fi
fi
if systemctl is-active --quiet emmc-ufs-api 2>/dev/null; then echo MODE=systemd; exit 0; fi
if systemctl cat emmc-ufs-api.service >/dev/null 2>&1; then echo MODE=systemd; exit 0; fi
echo MODE=unknown
exit 0
"""

_SSH_DETECT_PATH = r"""
set +e
# FragmentPath 在部分系统会带换行，不 trim 会导致 [ -f "$UNIT" ] 失败，误走 for 循环落到 /opt/uavrc
UNIT=$(systemctl show -p FragmentPath --value emmc-ufs-api.service 2>/dev/null | tr -d '\r\n' | head -1)
if [ -n "$UNIT" ] && [ -f "$UNIT" ]; then
  WD=$(grep -E '^WorkingDirectory=' "$UNIT" 2>/dev/null | head -1 | cut -d= -f2- | tr -d '\r\n' | sed 's/^[[:space:]]*//;s/[[:space:]]*$//')
  if [ -n "$WD" ]; then
    PARENT=$(dirname "$WD")
    if [ -f "$PARENT/api/app/main.py" ]; then echo PATH="$PARENT"; exit 0; fi
  fi
fi
for p in /opt/emmc-ufs-tool /opt/uavrc /opt/uavrc-tool /srv/emmc-ufs-tool /root/uavrc; do
  if [ -f "$p/api/app/main.py" ]; then echo PATH="$p"; exit 0; fi
done
echo PATH=unknown
exit 0
"""


def _ssh_capture(ssh_opts: list[str], target: str, bash_script: str) -> str:
    r = subprocess.run(
        ["ssh", *ssh_opts, target, "bash", "-lc", bash_script],
        capture_output=True,
        text=True,
        timeout=120,
    )
    if r.returncode != 0:
        log(f"SSH 探测 stderr: {r.stderr.strip()[:500]}")
    return (r.stdout or "").strip()


def _parse_kv(output: str, key: str) -> str:
    prefix = key + "="
    for line in output.splitlines():
        line = line.strip()
        if line.startswith(prefix):
            return line[len(prefix) :].strip().strip('"').strip("'")
    return ""


def deploy_remote(dry_run: bool, *, sync_env: bool = False, deploy_target: str = "prod") -> None:
    deploy_target = (deploy_target or "prod").strip().lower()
    if deploy_target not in ("prod", "staging"):
        raise SystemExit(f"未知部署目标：{deploy_target}（仅支持 prod / staging）")

    if deploy_target == "staging":
        host = os.environ.get("UAVRC_STAGING_DEPLOY_HOST", "").strip() or os.environ.get("UAVRC_DEPLOY_HOST", "").strip()
        user = os.environ.get("UAVRC_STAGING_DEPLOY_USER", "").strip() or os.environ.get("UAVRC_DEPLOY_USER", "").strip()
        rpath = os.environ.get("UAVRC_STAGING_DEPLOY_PATH", "").strip()
        mode = "docker"
        if not rpath:
            raise SystemExit(
                "预发部署须设置 UAVRC_STAGING_DEPLOY_PATH（例如 /opt/uavrc-staging）。\n"
                "可选：UAVRC_STAGING_DEPLOY_HOST / UAVRC_STAGING_DEPLOY_USER（未设时回退到 UAVRC_DEPLOY_*）。\n"
                "预发仅支持 Docker（docker-compose.staging.yml），请勿使用 systemd 或 --auto。"
            )
        if os.environ.get("UAVRC_DEPLOY_MODE", "").strip().lower() == "auto":
            raise SystemExit("预发部署不支持 --auto / UAVRC_DEPLOY_MODE=auto，请显式设置 UAVRC_STAGING_DEPLOY_PATH。")
    else:
        host = os.environ.get("UAVRC_DEPLOY_HOST", "").strip()
        user = os.environ.get("UAVRC_DEPLOY_USER", "").strip()
        rpath = os.environ.get("UAVRC_DEPLOY_PATH", "").strip()
        mode = os.environ.get("UAVRC_DEPLOY_MODE", "docker").strip().lower() or "docker"
        if mode != "auto" and not rpath:
            raise SystemExit(
                "未设置 UAVRC_DEPLOY_PATH。\n"
                "若不清楚目录，请使用：UAVRC_DEPLOY_MODE=auto 或命令行加 --auto（需 SSH 能登录服务器）。"
            )

    if not (host and user):
        raise SystemExit(
            "部署需要环境变量：UAVRC_DEPLOY_HOST、UAVRC_DEPLOY_USER\n"
            "（预发可仅用 UAVRC_STAGING_DEPLOY_PATH + 回退的 HOST/USER）\n"
            "生产可选 UAVRC_DEPLOY_PATH；与 --auto 联用时路径可省略，由服务器探测。\n"
            "示例（PowerShell）：\n"
            "  $env:UAVRC_DEPLOY_HOST='uavrc.uosun.cn'\n"
            "  $env:UAVRC_DEPLOY_USER='root'\n"
            "  $env:UAVRC_DEPLOY_PATH='/opt/uavrc'\n"
        )
    compose_file = "docker-compose.staging.yml" if deploy_target == "staging" else "docker-compose.prod.yml"
    ssh_target = f"{user}@{host}"
    if dry_run:
        log("[dry-run] 将执行部署：")
        log(f"  环境：{deploy_target}  compose：{compose_file}")
        log(f"  SSH：{ssh_target}  路径：{rpath or '（auto 时将 SSH 探测）'}  模式：{mode}")
        log("  1) tar -czf（在 backend 下打包 api、deploy，排除 .env / .env.staging / __pycache__）")
        log(f"  2) scp -> {ssh_target}:/tmp/uavrc_api_bundle.tgz")
        if mode == "auto":
            log("  3) ssh：先探测 MODE/PATH，再解压并执行 docker compose 或 systemctl restart")
        elif mode == "systemd":
            log("  3) ssh：解压到 UAVRC_DEPLOY_PATH 后 systemctl restart")
        else:
            log(f"  3) ssh：解压后 docker compose -f {compose_file} build/up api")
        if sync_env:
            env_name = "backend/deploy/.env.staging -> deploy/.env.staging" if deploy_target == "staging" else "backend/deploy/.env -> deploy/.env"
            log(f"  4) scp 本机 {env_name} 并重启对应 API 容器")
        return

    ssh_opts = ssh_all_opts()
    if "-i" in ssh_opts:
        ki = ssh_opts.index("-i")
        log("SSH 私钥：" + Path(ssh_opts[ki + 1]).name)
    else:
        log("SSH：未使用 -i（未配置 UAVRC_DEPLOY_IDENTITY 且未找到默认 backend/aliyun/*.pem）")
    if mode == "auto":
        log("自动探测部署模式（SSH）…")
        raw_m = _ssh_capture(ssh_opts, ssh_target, _SSH_DETECT_MODE)
        mode = _parse_kv(raw_m, "MODE") or "unknown"
        log(f"探测结果：MODE={mode}")
        if mode not in ("docker", "systemd"):
            raise SystemExit(
                "无法自动判断部署方式（MODE=unknown）。\n"
                "请手动设置 UAVRC_DEPLOY_MODE=docker 或 systemd，并设置正确的 UAVRC_DEPLOY_PATH。"
            )
        if not rpath:
            log("自动探测代码父目录（SSH）…")
            raw_p = _ssh_capture(ssh_opts, ssh_target, _SSH_DETECT_PATH)
            rpath = _parse_kv(raw_p, "PATH") or ""
            log(f"探测结果：PATH={rpath or 'unknown'}")
            if not rpath or rpath == "unknown":
                raise SystemExit(
                    "无法自动探测 UAVRC_DEPLOY_PATH。\n"
                    "请在服务器上确认包含 api/app/main.py 的父目录，并手动设置 UAVRC_DEPLOY_PATH。"
                )
    svc = os.environ.get("UAVRC_SYSTEMD_SERVICE", "emmc-ufs-api").strip() or "emmc-ufs-api"
    tmp = Path(tempfile.mkdtemp(prefix="uavrc_release_"))
    tgz = tmp / "uavrc_api_bundle.tgz"
    try:
        log("步骤 1/3：本地打包 api + deploy …")
        run_cmd(
            [
                "tar",
                "-czf",
                str(tgz),
                "--exclude=__pycache__",
                "--exclude=*.pyc",
                "--exclude=.env",
                "--exclude=deploy/.env",
                "--exclude=deploy/.env.staging",
                "-C",
                str(BACKEND),
                "api",
                "deploy",
            ]
        )
        log("步骤 2/3：上传到服务器 /tmp …")
        run_cmd(["scp", *ssh_opts, "-q", str(tgz), f"{ssh_target}:/tmp/uavrc_api_bundle.tgz"])
        rq = rpath.replace("\\", "/").rstrip("/")
        if mode == "systemd":
            log(f"步骤 3/3：解压并 systemctl restart {svc}（systemd 模式）…")
            remote_script = (
                "set -e; "
                f"mkdir -p {shlex.quote(rq)}; "
                f"tar -xzf /tmp/uavrc_api_bundle.tgz -C {shlex.quote(rq)}; "
                "rm -f /tmp/uavrc_api_bundle.tgz; "
                f"systemctl restart {shlex.quote(svc)}; "
                f"systemctl is-active --quiet {shlex.quote(svc)} && echo OK: service active"
            )
        else:
            log("步骤 3/3：远端 docker compose build（--no-cache）/ up --force-recreate …")
            remote_script = (
                "set -e; "
                f"mkdir -p {shlex.quote(rq)}; "
                f"tar -xzf /tmp/uavrc_api_bundle.tgz -C {shlex.quote(rq)}; "
                "rm -f /tmp/uavrc_api_bundle.tgz; "
                f"cd {shlex.quote(rq + '/deploy')} && "
                f"docker compose -f {compose_file} build --pull --no-cache api && "
                f"docker compose -f {compose_file} up -d --force-recreate --no-deps api"
            )
        run_cmd(["ssh", *ssh_opts, ssh_target, remote_script])
        if sync_env:
            if deploy_target == "staging":
                env_local = ROOT / "backend" / "deploy" / ".env.staging"
                remote_env = f"{rq}/deploy/.env.staging"
                env_label = "backend/deploy/.env.staging"
            else:
                env_local = ROOT / "backend" / "deploy" / ".env"
                remote_env = f"{rq}/deploy/.env"
                env_label = "backend/deploy/.env"
            if not env_local.is_file():
                log(f"跳过同步：本地不存在 {env_label}")
            else:
                log(f"步骤 4/4：同步 {env_label} -> 远端（含 RDS 等机密，请确认目标为 {deploy_target}）…")
                run_cmd(["scp", *ssh_opts, "-q", str(env_local), f"{ssh_target}:{remote_env}"])
                if mode == "systemd":
                    run_cmd(
                        ["ssh", *ssh_opts, ssh_target, f"systemctl restart {shlex.quote(svc)}; systemctl is-active {shlex.quote(svc)}"]
                    )
                else:
                    run_cmd(
                        [
                            "ssh",
                            *ssh_opts,
                            ssh_target,
                            f"cd {shlex.quote(rq + '/deploy')} && docker compose -f {compose_file} up -d --force-recreate --no-deps api",
                        ]
                    )

        # 部署台账：部署成功后尽量获取 /health 信息并记录（不含机密）
        api_base = (
            (os.environ.get("UAVRC_STAGING_PUBLIC_BASE", "").strip() or "https://staging.uavrc.uosun.cn/api")
            if deploy_target == "staging"
            else f"https://{host}/api"
        )
        health_api_version = ""
        data_store = ""
        try:
            h = _http_get_json(api_base.rstrip("/") + "/health", timeout=12)
            data = h.get("data") if isinstance(h, dict) else {}
            if isinstance(data, dict):
                health_api_version = str(data.get("api_version") or "").strip()
                data_store = str(data.get("data_store") or "").strip()
        except Exception:
            pass
        append_deploy_log(
            deploy_target=deploy_target,
            host=host,
            mode=mode,
            rpath=rq,
            api_base=api_base,
            expected_ver=read_app_version(),
            ok=True,
            health_api_version=health_api_version,
            data_store=data_store,
        )
    finally:
        if tgz.exists():
            try:
                tgz.unlink()
            except OSError:
                pass
        try:
            tmp.rmdir()
        except OSError:
            pass


def main() -> None:
    parser = argparse.ArgumentParser(description="升版并可部署后端 API 到远程 Docker")
    parser.add_argument("--bump", choices=("patch", "minor", "major"), default="patch", help="语义化版本递增方式")
    parser.add_argument("--deploy", action="store_true", help="通过 SSH 上传并 docker compose 重建 api")
    parser.add_argument(
        "--deploy-only",
        action="store_true",
        help="不升版、不改 CHANGELOG，仅打包部署（用于升版已成功但部署失败时的重试）",
    )
    parser.add_argument("--dry-run", action="store_true", help="只打印将要执行的命令，不写文件、不连接服务器")
    parser.add_argument("--skip-changelog", action="store_true", help="不将「未发布」归档到带版本号的章节")
    parser.add_argument(
        "--auto",
        action="store_true",
        help="部署时启用自动探测：等价于未设置时写入 UAVRC_DEPLOY_MODE=auto，可省略 UAVRC_DEPLOY_PATH",
    )
    parser.add_argument(
        "--sync-env",
        action="store_true",
        help="部署完成后将本机 backend/deploy/.env 上传到远端 deploy/.env 并重启 API（用于 RDS 等配置；勿传错主机）",
    )
    parser.add_argument(
        "--target",
        choices=("prod", "staging"),
        default="prod",
        help="部署目标：prod=生产（docker-compose.prod.yml）；staging=预发（docker-compose.staging.yml，须设置 UAVRC_STAGING_DEPLOY_PATH，不支持 --auto）",
    )
    args = parser.parse_args()

    if args.auto:
        os.environ["UAVRC_DEPLOY_MODE"] = os.environ.get("UAVRC_DEPLOY_MODE", "").strip() or "auto"

    if args.deploy_only:
        log(f"仅部署模式，当前版本：{read_app_version()}  目标：{args.target}")
        deploy_remote(args.dry_run, sync_env=args.sync_env, deploy_target=args.target)
        if not args.dry_run:
            log("\n部署完成。验证：")
            if args.target == "staging":
                api_base = os.environ.get("UAVRC_STAGING_PUBLIC_BASE", "").strip() or "https://staging.uavrc.uosun.cn/api"
            else:
                h = os.environ.get("UAVRC_DEPLOY_HOST", "你的域名")
                api_base = f"https://{h}/api"
            log(f"  python tools/test_admin_release.py {api_base}")
            log(f"  python tools/test_admin_release.py {api_base} rds_mysql  # 若已配置 RDS")
        return

    cur = read_app_version()
    new_ver = bump_semver(cur, args.bump)
    today = dt.date.today().isoformat()

    log(f"版本：{cur} -> {new_ver}  （{args.bump}）")

    if args.dry_run and not args.deploy:
        log("（dry-run：将跳过写文件；若需预览部署命令请加 --deploy）")

    if not args.dry_run:
        write_app_version(new_ver)
        write_api_version(new_ver)
        write_version_info_txt(new_ver)
        if not args.skip_changelog:
            promote_changelog(new_ver, today)
        log("已更新：app/main.py、backend/api/VERSION、version_info.txt")

    if args.deploy:
        deploy_remote(args.dry_run, sync_env=args.sync_env, deploy_target=args.target)
        if not args.dry_run:
            log("\n部署完成。验证：")
            if args.target == "staging":
                api_base = os.environ.get("UAVRC_STAGING_PUBLIC_BASE", "").strip() or "https://staging.uavrc.uosun.cn/api"
            else:
                h = os.environ.get("UAVRC_DEPLOY_HOST", "你的域名")
                api_base = f"https://{h}/api"
            log(f"  python tools/test_admin_release.py {api_base}")
            log(f"  python tools/test_admin_release.py {api_base} rds_mysql  # 若已配置 RDS")
    else:
        log("\n未执行部署。需要时设置 UAVRC_DEPLOY_* 后运行：")
        log("  python tools/release_and_deploy.py --deploy")
        log("或仅重试部署（不升版）：")
        log("  python tools/release_and_deploy.py --deploy-only")


if __name__ == "__main__":
    main()
