# 项目结构说明

## 推荐结构

```text
EMMC.DESIGN/
├─ app/                     # GUI 主程序
│  ├─ main.py
│  ├─ platform_paths.py     # 跨平台用户数据/缓存/字体栈
│  ├─ macos_webengine.py    # 冻结 Mac：修复/定位 QtWebEngineProcess 与 pak
│  ├─ disk_backend/         # 磁盘扫描与设备路径（win / darwin）
│  ├─ file_graph/           # 文件图谱（设备档案）：SQLite + 扫描 + 内嵌图谱页
│  │  ├─ store.py
│  │  ├─ scanner.py
│  │  ├─ page.py
│  │  └─ web/               # vis-network 离线前端（打包进 onedir/_internal）
│  ├─ cloud_sync/           # 用户云同步：档案推拉 + vault 客户端 + 文件管理/回收站
│  ├─ web_platform/         # 应用管理内嵌浏览器
│  └─ ui/                   # 主题 / 图标 / 提示 / 启动页 splash + boot；busy_cursor（macOS 15 WaitCursor）
├─ dash/                    # 运营管理后台前端（dash.uavrc.uosun.cn，React+TS+AntD5）
│  ├─ src/api/              # API client（Bearer + 统一信封）
│  ├─ src/auth/             # 管理员登录（邮箱 OTP / 口令）
│  └─ src/pages/            # 概览/用户/授权/卡密/会员/分发/云空间/审计/系统
├─ landingpage/             # 宣传站（tool.uavrc.uosun.cn；DEPLOY.md + MAINTENANCE.md）
├─ tools/                   # GPT/读写命令行工具
├─ assets/                  # 图标、静态资源
├─ analysis_results/        # 分析产物（原始/历史）
├─ docs/                    # 文档（需求、更新日志、结构说明）
│  └─ legal/                # 用户协议 / 隐私政策真源与版本台账
├─ tests/                   # 测试代码与测试说明
├─ workspace/               # 运行期用户文件（可配置）
│  ├─ partition_io/
│  ├─ memory_io/
│  ├─ backups/
│  └─ mipi_io/
├─ .cache/                  # 临时缓存（可清理）
├─ packaging/               # PyInstaller spec 等（含 macos/entitlements）
├─ build_windows.ps1        # Windows 打包脚本
├─ build_installer.ps1      # Windows 安装包脚本
├─ build_macos.sh           # macOS arm64 .app / DMG（须在 Mac 上执行）
├─ docs/MAC_CLIENT.md       # macOS 客户端唯一维护入口
├─ requirements.txt         # 运行依赖
└─ requirements-dev.txt     # 开发/测试依赖
```

## 目录职责
- `docs/legal`：对外协议文本的**唯一真源**（用户协议、隐私政策、版本台账）。官网 `landingpage/pages/{user-agreement,privacy-policy}.html` 与桌面端展示均由此转写，改协议须先改这里，流程见 [`docs/legal/README.md`](legal/README.md)。
- `analysis_results`：历史分析数据、逆向输出，不建议作为运行时缓存目录。
- `.cache`：运行时临时文件（如 GUI 的 GPT 临时 JSON），可随时清理。
- `workspace`：用户操作输出目录，默认用于导出、全盘读写、备份与 MiPi 工作区文件。
- `app/macos_webengine.py`：macOS 冻结包内 Qt WebEngine 框架布局发现/修复与启动环境变量；构建脚本调用 `tools/repair_macos_webengine_bundle.py`。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.0。
- `app/file_graph`：设备中心文件关联（元数据在 `{USER_DATA_DIR}/config/file_graph.db`，不替代 workspace 落盘）。维护说明：[`docs/FILE_GRAPH.md`](FILE_GRAPH.md)。
- `app/cloud_sync`：登录后档案/文件 vault 同步与文件管理对话框（私有桶 `uavrc-user-space`；见 RC-2026-08-09-02/03）。
- `app/web_platform`：内嵌 WebView 应用管理（商店同步、安装、宿主桥接、卡密购买）。商店全链路维护入口：[`docs/WEB_STORE_MAINTENANCE.md`](WEB_STORE_MAINTENANCE.md)。桌面 UI 规范：[`docs/DESKTOP_UI_SPEC.md`](DESKTOP_UI_SPEC.md)。
- `app/ui/theme.py` + `app/ui/app.qss`：桌面主题与商店广场 objectName；`splash.py` / `boot.py`：启动页与启动流水线；`busy_cursor.py`：macOS 15 WaitCursor 闸门。
- `dash`：独立静态站点，只托管前端，跨域直连 `uavrc.uosun.cn/api`；产物 `dash/dist` 由 `tools/sync_dash_dist.py` 发布（见 `dash/DEPLOY.md`）。
- `landingpage`：宣传站静态页与下载元数据；部署见 `landingpage/DEPLOY.md`，**每次线上同步台账与已知坑**见 [`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md)。
- `docs`：版本发布时必须同步更新。

## 打包建议
- **Windows** 默认 **onedir**：`build_windows.ps1` → `dist/UAVRC_EMMC_UFS_Tool_v{ver}/` + `*_portable.zip`；`build_installer.ps1` 安装整个目录（冷启动不每次解压）。
- **Setup 覆盖安装**：`installer.iss` 双文字按钮关闭客户端或取消；在线更新复用本地 Setup、装前客户端自退。
- 兼容旧单文件：环境变量 `UAVRC_ONEFILE=1`（启动仍解压到 TEMP，弱机更慢）。
- **macOS**：`build_macos.sh` → `.app` + `*_macos_{arm64|x86_64}.dmg`（不含 Windows 厂商二进制）；过渡分支 **`macos`**（勿 merge `main`；终态合回 `main`）；多版本靠 SKU 不是靠 Git 分支。入口 [`MAC_CLIENT.md`](MAC_CLIENT.md) §10。Intel 机打 arm64：[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)。
- 打包前清理：`build`、`dist`、`.cache` 临时内容。
- 将版本号与 `docs/CHANGELOG.md` 对齐。
- 发布前至少执行一次基础回归（磁盘扫描、分区分析、导出、dry-run 写入；冷启动 Splash；工具 → EMMC U3 PLUS 探测/预检不假死；**客户端仍打开时跑 Setup 覆盖安装**）。
- 卡顿排查：优先推荐安装版/本机 SSD；杀毒排除安装目录与（若仍用 onefile）`%TEMP%\_MEI*`；U3 探测卡死见 `GL3224_INTEGRATION` / `ADMIN_SUPPORT`。

---

## 后端（云端服务）目录与服务器配置入口（必看）

后端所有与“云端服务器部署/配置/验收”相关的信息集中在 `backend/`，其中最关键的是：

- **部署形态说明（Docker vs systemd）**：`backend/deploy/DEPLOY_TARGETS.md`
- **生产/预发 compose**：
  - 生产：`backend/deploy/docker-compose.prod.yml`
  - 预发：`backend/deploy/docker-compose.staging.yml`
- **环境变量模板（不要提交真实机密）**：
  - 生产模板：`backend/deploy/.env.example`
  - 预发模板：`backend/deploy/.env.staging.example`
  - 发布机环境变量模板：`backend/deploy/release.env.example`
- **Nginx 配置（仓库内模板，云端需拷贝到实际生效位置）**：
  - 生产：`backend/deploy/nginx/conf.d/uavrc.conf`
  - 预发子域：`backend/deploy/nginx/conf.d/staging.uavrc.uosun.cn.conf`
  - 运营后台：`backend/deploy/nginx/conf.d/dash.uavrc.uosun.cn.conf`（首次签证书用同名 `.bootstrap-http.conf`）
- **systemd 示例（若生产为 systemd 形态）**：`backend/deploy/systemd/emmc-ufs-api.service`
- **后端接口/数据库/状态机文档**：
  - 需求：`backend/docs/BACKEND_REQUIREMENTS.md`
  - OpenAPI：`backend/docs/OPENAPI.yaml`
  - 契约：`backend/docs/API_CONTRACT.md`
  - 数据库：`backend/docs/DB_SCHEMA.md`（表结构 SQL 在 `backend/api/sql/schema_rds.sql`）
  - 状态机：`backend/docs/STATE_MACHINE.md`

### 云端“真实配置文件”在服务器哪里？

仓库里只提供模板，**真实机密只放服务器**（且被 `.gitignore` 排除）：

- **生产**：服务器 `deploy/.env`（对应模板 `backend/deploy/.env.example`）
- **预发**：服务器 `deploy/.env.staging`（对应模板 `backend/deploy/.env.staging.example`）

发布脚本会打包上传 `backend/api` + `backend/deploy`，但会**排除**上述真实 `.env` 文件，因此服务器上需事先维护好 `.env`。

### 发布/部署入口（从项目根目录执行）

- **升版 +（可选）部署**脚本：`tools/release_and_deploy.py`
- **发布流程说明**：`docs/RELEASE_PROCESS.md`
- **发布验收脚本**：`tools/test_admin_release.py`

常用命令（概念记忆用，详见 `docs/RELEASE_PROCESS.md`）：

- 生产自动探测部署形态：
  - `python tools/release_and_deploy.py --deploy-only --auto`
- 预发仅部署（与生产隔离目录）：
  - `python tools/release_and_deploy.py --deploy-only --target staging`

### 预发子域（staging）与生产隔离要点

- **域名**：`staging.uavrc.uosun.cn`（Nginx 模板见 `backend/deploy/nginx/conf.d/staging.uavrc.uosun.cn.conf`）
- **数据库**：预发必须使用独立 `RDS_DB`（或独立实例），避免测试数据/迁移影响生产
- **网络（同机 Docker 双栈）**：生产 compose 会创建固定名网络 `uavrc_edge`；预发 API 通过该网络让 Nginx 能反代到预发容器名

---

## 桌面端“后端地址/更新通道”相关路径

- **桌面主程序**：`app/main.py` + `app/desktop_updater.py`
  - 默认后端地址：生产 `https://uavrc.uosun.cn/api`
  - 内测/联调用环境变量覆盖：`UAVRC_BACKEND_API_BASE=https://staging.uavrc.uosun.cn/api`
  - 更新清单（stable/beta）默认 URL：
    - `https://uavrc.uosun.cn/releases/stable.json`
    - `https://uavrc.uosun.cn/releases/beta.json`
  - 「检查更新」行为：优先 `GET {API}/desktop/update` → 失败回退静态 releases → 说明页（下载/暂不/不再提醒）→ 用户确认后下载到 `%LOCALAPPDATA%/UAVRC_EMMC_UFS_Tool/updates/` → 进度对话框 / 悬浮球 → 可选安装；`force_update` 软强制；`update/snooze_version` 本地不再提醒
- **更新清单 / 后台**：
  - 静态：`docs/releases/*.json(.example)`；`--upload` → `/var/www/uavrc/releases/`
  - API：RDS `desktop_update`；管理页「桌面版本」；`--push-api` 或超管保存
  - `download_url` 默认指向 OSS：Windows Setup `UAVRC_EMMC_UFS_Tool_Setup_v*.exe`；macOS DMG `*_macos_{arm64|x86_64}.dmg`（`GET /desktop/update?platform=macos&arch=`）；同步台账与坑见 [`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md)；Mac 客户端见 [`MAC_CLIENT.md`](MAC_CLIENT.md)
