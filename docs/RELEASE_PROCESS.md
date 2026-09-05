# 发布流程：升版与部署后端

## 目标

开发告一段落时，用一条命令完成：

1. **语义化升版**（默认 `patch`：`1.1.1` → `1.1.2`）
2. 同步 **`app/main.py`**、**`backend/api/VERSION`**（写入 `/health` 的 `api_version`）、**`version_info.txt`**（Windows 打包）
3. 将 **`docs/CHANGELOG.md`** 里「**未发布**」整段归档为 **`vX.Y.Z - 日期`**，并插入新的空「未发布」占位
4. 可选：**打包 `backend/api` + `backend/deploy`**，经 **SCP + SSH** 上传到服务器，在远端 **`docker compose` 重建 `api` 容器**

## 前置条件

### 本机

- Python 3.10+
- **OpenSSH**（`ssh`、`scp`）：Windows 可在「可选功能」中安装，或使用 Git Bash

### 服务器

- 已安装 **Docker** 与 **Compose 插件**（`docker compose`）
- 目录与仓库一致，例如：

```text
/opt/uavrc/
  api/                 # Dockerfile、VERSION、app/
  deploy/
    docker-compose.prod.yml
    .env               # 仅在服务器上配置，勿提交仓库
```

- 本机 SSH 公钥已加入远端 `authorized_keys`（免密登录）

**SSH 私钥**：将阿里云 `.pem` 放在 `backend/aliyun/`（默认 `uavrc-uosun-aliyun.pem`，见 `backend/aliyun/README.md`），或设置 `UAVRC_DEPLOY_IDENTITY`；`release_and_deploy.py` 会自动为 `ssh`/`scp` 加上 `-i`。

**重要**：`--deploy` / `--deploy-only` 须在**能读取该私钥**的本机执行。可设 `UAVRC_DEPLOY_SSH_BATCH=1` 在无可用密钥时立即失败，便于排查。

**云端不更新时**：优先使用 **`python tools/release_and_deploy.py --deploy-only --auto`**（仅需 `HOST`/`USER`，路径与 docker/systemd 由脚本 SSH 探测），详见 `backend/deploy/DEPLOY_TARGETS.md`。若手动指定模式，错用 systemd/Docker 或错误路径会导致进程未加载新代码。

## 环境变量（仅 `--deploy` / `--deploy-only` 时需要）

在运行脚本的 shell 中设置（PowerShell 示例）：

```powershell
$env:UAVRC_DEPLOY_HOST = "uavrc.uosun.cn"
$env:UAVRC_DEPLOY_USER = "root"
$env:UAVRC_DEPLOY_PATH = "/opt/uavrc"
```

可选（CI / 仅密钥登录）：

```powershell
$env:UAVRC_DEPLOY_SSH_BATCH = "1"
```

**systemd 模式**（与 `deploy/systemd/emmc-ufs-api.service` 一致，非 Docker）：

```powershell
$env:UAVRC_DEPLOY_PATH = "/opt/emmc-ufs-tool"
$env:UAVRC_DEPLOY_MODE = "systemd"
$env:UAVRC_SYSTEMD_SERVICE = "emmc-ufs-api"
```

## 命令

在项目根目录：

```bash
# 仅升版 + 更新文件（不连服务器）
python tools/release_and_deploy.py

# 升版 + 上传并重建 API 容器
python tools/release_and_deploy.py --deploy

# 已升版但部署失败：只重传代码并重建容器（不递增版本、不改 CHANGELOG）
python tools/release_and_deploy.py --deploy-only

# 同上，并同步本机 backend/deploy/.env 到远端（RDS/密钥等；确认 UAVRC_DEPLOY_HOST 无误）
python tools/release_and_deploy.py --deploy-only --auto --sync-env

# 次版本 / 主版本
python tools/release_and_deploy.py --bump minor --deploy
python tools/release_and_deploy.py --bump major --deploy

# 只预览部署将执行的步骤（不写文件、不执行 tar/scp/ssh）
python tools/release_and_deploy.py --dry-run --deploy

# 仅部署预发（须设置 UAVRC_STAGING_DEPLOY_PATH；勿与生产路径相同）
python tools/release_and_deploy.py --deploy-only --target staging

# 不改动 CHANGELOG（仅改版本号文件）
python tools/release_and_deploy.py --skip-changelog --deploy
```

## 发布后验收

推荐一键自检（含管理页 HTML 关键字、`/health`、`/config/client`）：

```bash
python tools/test_admin_release.py https://你的域名/api
# 已启用 MySQL/RDS 时校验 data_store：
python tools/test_admin_release.py https://你的域名/api rds_mysql
```

或手动：

```bash
curl -sS "https://你的域名/api/health"
```

响应 `data` 中应包含 **`api_version`**，与本次发布的 `backend/api/VERSION` 一致。

```bash
curl -sS "https://你的域名/api/config/client"
curl -sS "https://你的域名/api/store/manifest"
```

`store/manifest` 的 `data` 应含 **`apps`** 与 **`allowlist.entries`**（WebView 导航白名单，后台配置；桌面「同步商店」后写入本地）。运维步骤见 `backend/deploy/README_DEPLOY.md` §7.3、`backend/docs/guides/ADMIN_SUPPORT.md` §5。

`config/client` 的 `data.legal` 应含 **`version`** 与两个协议 URL，且两个 URL 均能打开。**若本次改了协议文本，务必先部署宣传站再提升 `LEGAL_VERSION`**，否则用户会被要求同意一份打不开的协议；提升版本会让所有桌面用户下次登录重新勾选同意，变更前请知会客服。判定与流程见 `docs/legal/README.md`、`backend/deploy/README_DEPLOY.md` §4.5。

### 宣传站软件下载（`dist/`）

桌面默认产物为 **onedir**（`dist/UAVRC_EMMC_UFS_Tool_v{ver}/`）+ **安装版 Setup**（安装整个目录）+ **绿色版 zip**（`*_portable.zip`）。勿再把「单文件 exe」当作推荐绿色版（`UAVRC_ONEFILE=1` 仅兼容旧形态，冷启动仍解压）。

**覆盖安装 / 在线更新**：`installer.iss` 若检测到客户端在运行，弹出与桌面规范一致的提示框（蓝主按钮「自动关闭客户端并安装」+ 描边「取消安装」）。客户端侧：已下载同版本 Setup 则跳过重下并提示已就绪；用户确认安装后启动 Setup 并自动退出本进程。发版验证：客户端仍打开时跑 Setup；第二次检查更新应不重下已缓存包。

若本次发版包含新的 Windows 安装包/绿色版，且已更新 `landingpage/data/downloads.json`、`landingpage/data/app-releases.json`（抓取用更新清单）与 `APP_VERSION` 一致，可在项目根执行 **`python tools/sync_landing_dist.py`**（需设置 `UAVRC_DEPLOY_HOST` / `UAVRC_DEPLOY_USER`），将仓库根目录 **`dist/`** 同步到 **`tool.uavrc.uosun.cn`** 对应的 **`/var/www/uavrc/landingpage/dist/`**。若同时要更新落地页静态文件，优先用一键脚本 **`python tools/deploy_landingpage.py`**（含静态站 + dist，见 `landingpage/DEPLOY.md` 第 3.1 节）。单独说明仍见同文档第 7 节。

**同步后请记台账**：踩坑、强制/非强制、同版本覆盖等写入 [`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md)，避免重复错误。

### 桌面「检查更新」清单（必做）

客户端优先 **`GET /api/desktop/update?channel=…&platform=windows|macos&arch=arm64|x86_64`**（缺省 windows；macOS 新客户端必须传 `arch`；RDS `desktop_update`，管理页「桌面版本 / 检查更新」可改 notes / 软强制）；失败再读静态 **`https://uavrc.uosun.cn/releases/{stable|beta}.json`**（macOS：`{channel}-macos.json`，内嵌两架构；Intel macOS 11–12：`channel=stable-legacy` → `stable-legacy-macos.json`）。字段见 `docs/releases/stable.json.example` / `stable-macos.json.example` / `stable-legacy-macos.json.example`。macOS 构建与公证见 [`MAC_CLIENT.md`](MAC_CLIENT.md)（Legacy 见 §6.3）。

发版并上传 `dist/` Setup 后，**必须**同步静态清单，并建议同步 API（否则仅依赖静态回退，管理页配置可能为空）：

```powershell
$env:UAVRC_DEPLOY_HOST = "uavrc.uosun.cn"
$env:UAVRC_DEPLOY_USER = "root"
# 先保证 Setup 已在 tool.uavrc…/dist/（见上一节）
python tools/sync_desktop_update_manifest.py --channel stable --upload
# 同步到 API（需 ADMIN_API_TOKEN；超管口令，OTP 关闭时可用）
$env:ADMIN_API_TOKEN = "…"
python tools/sync_desktop_update_manifest.py --channel stable --push-api
# 或在管理页填写 version / download_url / notes / 强制更新后保存
```

远端静态目录默认 **`/var/www/uavrc/releases/`**。仓库生成物：`docs/releases/stable.json`（可提交）。

## 「自动」触发方式（任选）

脚本不会自行监听 Git；要实现「开发完成即发布」，可选用：

- **本地习惯**：固定用上述一条命令收工
- **Git Hook**：在 `.git/hooks/post-commit` 或 CI 中调用（需谨慎，避免每次提交都部署）
- **计划任务**：定时在维护窗口执行带 `--deploy` 的脚本

## CHANGELOG 约定

发布前请在 **`docs/CHANGELOG.md`** 顶部 **`## 未发布`** 下写好本次变更要点；脚本会把该段**整体**挪到 **`## vX.Y.Z - YYYY-MM-DD`** 下，并保留新的「未发布」占位。

## 相关文件

| 路径 | 说明 |
|------|------|
| `tools/release_and_deploy.py` | 发布脚本 |
| `tools/sync_landing_dist.py` | 宣传站：按版本将 `dist/` 上传（OSS/local）；步骤与坑见 `landingpage/DEPLOY.md`、[`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md) |
| `tools/deploy_landingpage.py` | 宣传站：一键部署 `landingpage/` + 调用上述 dist 同步 |
| `tools/sync_desktop_update_manifest.py` | 桌面检查更新：生成 `/releases/*.json`，`--upload` 静态，`--push-api` 写 RDS |
| `landingpage/MAINTENANCE.md` | 宣传站线上同步台账与已知坑（与 `backend/deploy/logs/DEPLOYMENTS.md` 分工） |
| `docs/releases/stable.json.example` | 清单字段（version / download_url / sha256 / size / notes_* / force_update） |
| `backend/api/VERSION` | 后端镜像内版本，随脚本递增 |
| `backend/deploy/docker-compose.prod.yml` | 生产远端 compose 文件名需一致 |
| `backend/deploy/docker-compose.staging.yml` | 预发 API（与生产目录/库隔离） |
| `backend/deploy/.env.staging.example` | 预发环境变量模板（复制为 `.env.staging`） |
| `docs/CHANGELOG.md` | 用户可见变更记录 |
| `docs/TRACKING.md` | 需求/实现追溯 |
| `backend/deploy/README_DEPLOY.md` | 生产/预发部署与验收（商店白名单 §7.3；会员支付 §4.4 / §7.4；RDS schema §4.3） |
| `backend/deploy/DEPLOY_TARGETS.md` | 部署形态、MySQL/会员表、支付环境变量 |
| `backend/docs/guides/ADMIN_SUPPORT.md` | 管理后台：商店/白名单、会员支付与订单 |
| `backend/docs/API_CONTRACT.md` | API 契约（商店 allowlist、会员/支付/设备） |
