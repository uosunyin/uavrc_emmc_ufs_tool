# macOS 桌面客户端（唯一维护入口）

> 本文是 **macOS 桌面客户端的唯一维护入口**（范围、磁盘/提权、打包公证、双包、更新通道、Git 分支、已知限制与排障）。  
> Windows 行为仍以 [`README.md`](../README.md) / [`GL3224_INTEGRATION.md`](GL3224_INTEGRATION.md) / [`MIPI_TESTER_ADDON.md`](MIPI_TESTER_ADDON.md) 为准。  
> 需求变更记 [`REQUIREMENTS_CHANGES.md`](REQUIREMENTS_CHANGES.md)；发版摘要记 [`CHANGELOG.md`](CHANGELOG.md)。  
> **Git**：过渡分支 `macos` + 三套 SKU 兼容多版本；勿 merge `main`；终态合回 `main`。见 §10。Intel 机远程打 arm64：[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)。

## 1. 范围与非目标

| 阶段 | 内容 |
|------|------|
| **P0（当前）** | 登录/会员/云/商店/文件图谱/检查更新；USB 读卡器扫描、GPT、分区与全盘读写；**会话级特权 helper**（首次磁盘操作弹一次管理员密码） |
| **P0 分发** | **双包**：Apple Silicon `*_macos_arm64.dmg` + Intel `*_macos_x86_64.dmg`；最低系统 **macOS 13+** |
| **P0 Legacy（内测）** | 仅 Intel `*_macos11_x86_64.dmg`；系统范围 **macOS 11.7.11–12.x**；独立通道 `stable-legacy`。未完成 Big Sur 真机验收前不作为正式发布 |
| **P0 明确不做** | EMMC U3 PLUS **固件升级**、MiPiTester Plus（无官方 Mac 工具/驱动）；Mac App Store；把主线降到 macOS 12；Legacy 交叉编译 arm64；LaunchDaemon / SMJobBless 常驻特权服务 |
| **P1** | U3 双通道在 Mac USB 枚举下的识别强化；更新拖入 `/Applications` 的引导（打开 DMG + 访达定位已落地，不做静默覆盖安装） |
| **P2** | U3/MiPi 对等能力（依赖厂商 macOS SDK） |

分发：Developer ID 签名 + 公证的 **DMG**，拖入 `/Applications`。不上 Mac App Store。

不在本机交叉编译：Intel 机只出 x86_64；arm64 须在 Apple Silicon 或 CI（Apple Silicon runner，默认 `macos-15`）上构建。

## 2. 与 Windows 功能对照

| 能力 | Windows | macOS P0 |
|------|---------|----------|
| 磁盘扫描 | PowerShell `Get-Disk` + WMI | `diskutil` + IOKit 启发式；**默认仅 USB/外置** |
| 设备路径 | `\\.\PhysicalDriveN` | `/dev/rdiskN`（`--disk` / `--device`） |
| 写入前 | 直接写 | `diskutil unmountDisk`（失败则特权 helper 再卸）+ 二次确认（内置盘额外警告） |
| 裸盘权限 | 通常需管理员运行 | 真实硬件 `/dev/rdiskN` 为 `root:operator`；**会话级 root helper**（osascript 一次授权） |
| 用户数据 | `%LOCALAPPDATA%\UAVRC_EMMC_UFS_Tool` | `~/Library/Application Support/UAVRC_EMMC_UFS_Tool` |
| 工作区 | 设置可切换根目录并迁移 | 同左；默认 `{user_data}/workspace`，标准子目录 `partition_io` / `memory_io` / `backups` / `mipi_io`（吸收主线 a42a5fd，未 merge） |
| 缓存 | 用户数据下 `.cache` | `~/Library/Caches/UAVRC_EMMC_UFS_Tool` |
| U3 固件升级 | 内置 + 清单 | 菜单说明「仅 Windows」 |
| MiPiTester | 按需下载 EXE | 不可用 |
| 检查更新 | Setup `.exe` | 按 `arch` 打开对应 DMG（**不**立刻退出）；拖入 `/Applications` 替换；`platform=macos` |

## 3. 代码锚点

| 模块 | 路径 |
|------|------|
| 平台路径/字体/架构/SKU | [`app/platform_paths.py`](../app/platform_paths.py)（`cpu_arch()` / `mac_sku()` / `effective_update_channel()` / `ensure_workspace_layout()`） |
| 磁盘后端 | [`app/disk_backend/`](../app/disk_backend/)（`windows.py` / `macos.py` / `common.py`） |
| 特权 helper | [`app/disk_backend/macos_helper_main.py`](../app/disk_backend/macos_helper_main.py)、[`app/disk_backend/macos_priv.py`](../app/disk_backend/macos_priv.py) |
| GPT CLI | [`tools/gpt_tool.py`](../tools/gpt_tool.py)（`--device` / 跨平台 `--disk`） |
| 打包 | [`packaging/uavrc_desktop_macos.spec`](../packaging/uavrc_desktop_macos.spec)、[`build_macos.sh`](../build_macos.sh)、[`build_macos_legacy.sh`](../build_macos_legacy.sh) |
| WebEngine 布局 | [`app/macos_webengine.py`](../app/macos_webengine.py)、[`tools/repair_macos_webengine_bundle.py`](../tools/repair_macos_webengine_bundle.py) |
| macOS 15 等待光标 | [`app/ui/busy_cursor.py`](../app/ui/busy_cursor.py)（`install_macos_wait_cursor_guard`） |
| Entitlements | [`packaging/macos/entitlements.plist`](../packaging/macos/entitlements.plist) |
| 更新客户端 | [`app/desktop_updater.py`](../app/desktop_updater.py)（`platform` + `arch`） |
| arm64 CI | [`.github/workflows/macos-arm64.yml`](../.github/workflows/macos-arm64.yml)、[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)、[`tools/export_github_macos.sh`](../tools/export_github_macos.sh)、[`tools/fetch_macos_arm64_dmg.sh`](../tools/fetch_macos_arm64_dmg.sh) |

## 4. 磁盘与安全

- 默认列表：过滤 `Internal`；保留 USB / 可移动 / 外置。设置「显示全部磁盘」可放宽（`disks/show_internal`）。
- **POSIX 权限**：外置硬件盘节点通常是 `crw-r----- root operator`。控制台用户即使在 `admin` 组也**不在** `operator` 组，「完全磁盘访问（FDA）」只过 TCC、**不能**改属主，因此 `open("/dev/rdiskN")` 会 `Errno 13`。用户挂载的 DMG 可能是 `user:staff`，本进程能直接读，走快路径。
- **会话级特权 helper**：本进程打不开目标设备时，经 `osascript` 弹一次系统密码框，后台拉起 root helper（`UAVRC_DISK_HELPER=1` 早退，不进 Qt）。helper 与 GUI 用 Unix socket（`0600` + token）通信，在 helper 内 `fork` 执行整条 `gpt_tool`。同一 GUI 进程后续操作不再弹密码；helper 随 GUI 退出（也监测 GUI PID，异常退出后自动清理），不再因空闲超时重复要求密码。用户点「取消」则提示未授权，可重试。
- **macOS 15 挂载卷 / FSKit**：分区已挂在访达时，**即使 helper 为 root**，`open("/dev/rdiskN")` 也可能 `Errno 1 Operation not permitted`（与 Errno 13 不同）。GPT 分析/读/写在跑 `gpt_tool` 前由 helper `diskutil unmountDisk`（失败再 force）；打开设备时先 rdisk 再 disk，必要时 `authopen`。分析会推出该卷，属预期。
- 写入前：普通权限 `diskutil unmountDisk`；失败则经 helper 再卸。
- Helper 独立复核：子命令白名单；路径须匹配 `/dev/r?diskN`；拒绝 `disk0` 与 Internal 盘；输出文件须在用户 home / 临时目录 / 用户属主目录，完成后 `chown` 回启动用户。
- **不是** LaunchDaemon / SMJobBless。FDA 不是读写裸盘的充分条件；**也不能**单独解释 Errno 1（先卸载）。卸载后仍 EPERM 再查完全磁盘访问。

接线入口：`app/main.py` 顶部早退分支 + `_run_gpt_tool_inline`（darwin 下预判不可读则走 `macos_priv`）。打包闸门见 §6.0。

## 5. 开发环境

- **运行/分发最低系统（主线）**：macOS 13+（与 PySide6 6.11 `macosx_13_0_universal2` wheel 一致）。主线不降到 12。
- **Legacy（另线）**：Intel macOS 11.7.11–12.x 使用独立 venv / 依赖，见 §6.3。勿把 `requirements-macos11-legacy.txt` 装进主线 `venv`。
- **开发 Python**：3.10+（推荐 3.12）。系统自带 3.9 **不能**跑本仓库（需 3.10 的类型注解语法）。Legacy 构建必须 Python **3.11**。
- **推荐**：Homebrew `brew install python@3.12` 后建 venv。无 sudo 时可用 [python-build-standalone](https://github.com/astral-sh/python-build-standalone) 装到 `~/.local/uavrc-python312`，再 `python3.12 -m venv venv`。
- 依赖：`pip install -r requirements.txt`（PySide6-Essentials / Addons / shiboken6 **同版本钉死**）。
- 启动：`python app/main.py`。对真实硬件盘做 GPT/读写时，系统会弹管理员密码（一次/本次运行）；不要用 `sudo python app/main.py`（会把用户目录建成 root 属主）。
- **源码在线测真实盘（无需重打包）**：先在 `/Applications` 保留一份已安装、可执行的签名应用作为特权宿主，然后执行 `./venv/bin/python tools/check_macos_disk_online.py --disk 4 --repeat 2`。当前工作树的 `macos_priv.py` 与 `gpt_tool.py` 会参与测试；同一进程两次读取只弹一次密码。macOS 会阻止 root `/usr/bin/python3` 读取 `~/Documents` venv 及裸设备，因此开发态会把纯 Python 工具暂存到 `/tmp`，并由已安装应用的可执行文件承载 helper。可用 `--app "/path/to/UAVRC EMMC UFS Tool.app"` 指定基准应用。
- 本机若为 **Intel**：可开发联调并打 x86_64 包；**不能**在本机产出原生 arm64。

```bash
python3.12 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
python app/main.py
```

## 6. 打包 / 签名 / 公证（双包）

**在目标架构的 Mac 上构建**（PyInstaller 不交叉编译）：

| 构建机 | 产物 |
|--------|------|
| Intel Mac | `dist/UAVRC_EMMC_UFS_Tool_v{ver}_macos_x86_64.dmg` |
| Apple Silicon / GHA Apple Silicon runner | `dist/UAVRC_EMMC_UFS_Tool_v{ver}_macos_arm64.dmg` |

```bash
./build_macos.sh
# 签名 + 公证（需 Apple Developer / Developer ID）：
UAVRC_CODESIGN_IDENTITY="Developer ID Application: Your Name (TEAMID)" \
UAVRC_NOTARY_PROFILE="uavrc-notary" \
UAVRC_NOTARIZE=1 \
./build_macos.sh
```

产物：

- `dist/UAVRC EMMC UFS Tool.app`
- `dist/UAVRC_EMMC_UFS_Tool_v{ver}_macos_{arm64|x86_64}.dmg`

最低系统：`LSMinimumSystemVersion` / `MACOSX_DEPLOYMENT_TARGET` = **13.0**。Bundle ID：`cn.uosun.uavrc.desktop`。  
**不打包** `extend/GL3224`、MiPi `.exe/.sys`。

未设 `UAVRC_CODESIGN_IDENTITY` 时为 **ad-hoc**，仅本机测试；Gatekeeper 会拦截未公证包。

Hardened Runtime：所有 `.dylib`/`.so` 需单独 codesign；见 `build_macos.sh`。

**同机双 SKU 本地构建**：`build_macos.sh` 清理 `dist/` 前会备份并恢复 `dist/macos11/`，以及 **`dist/` 下全部已有主线 DMG**（含同架构旧版本与对端架构，避免升版本时误删已入库包）。Legacy 仍用 `./build_macos_legacy.sh`。

### 6.0 打包必检项（特权 helper + WebEngine 布局）

接线丢了也能打出看似正常的 DMG，装上才发现 GPT 分析仍 `Errno 13`；WebEngine 框架布局错了则一点商店/图谱就 SIGABRT。`./build_macos.sh` / `./build_macos_legacy.sh` 现在有三道闸，**不要绕过**：

1. **构建前** `python tools/check_macos_helper_bundle.py`：`app/main.py` 必须命中 `UAVRC_DISK_HELPER`、`macos_priv`、`_strip_gpt_invocation`；`UAVRC_DISK_HELPER` 行号必须小于 `from PySide6`；spec 必须含 `disk_backend.macos_helper_main`（hiddenimports）与 `tools/gpt_tool.py`（datas）；提权用的 AppleScript 须经 `osacompile` 编译通过（拦 `\uXXXX` 一类字面量错误）。
2. **PyInstaller 之后、codesign 之前** `python tools/repair_macos_webengine_bundle.py "dist/UAVRC EMMC UFS Tool.app"`：把 `QtWebEngineProcess` 与 `*.pak` 拷回 `Versions/A/Helpers`、`Versions/A/Resources`。PyInstaller 6 常把它们收到 `Versions/Resources/`，Qt 找不到就会在打开应用商店/文件图谱时 `QWebEnginePage` `fatal` / SIGABRT。
3. **构建后、打 DMG 前** `python tools/check_macos_helper_bundle.py --app "dist/UAVRC EMMC UFS Tool.app"`：以 `UAVRC_DISK_HELPER=1` 拉起包内可执行文件（**不提权、不弹密码**），验证 ping、拒绝 `disk0`、`Frameworks/tools/gpt_tool.py` 存在，以及 WebEngine 规范布局（`Versions/A/Helpers/QtWebEngineProcess.app` + `icudtl.dat` / `qtwebengine_resources.pak`）。

四个易踩点：

- **早退分支必须在 `app/main.py` 顶部**。PyInstaller 以该文件为入口。分支若写在 `main()` 里，root helper 会先加载 Qt 并执行模块级 `ensure_runtime_dirs`，可能在用户目录留下 root 属主文件，helper 也起不来。
- **spec `hiddenimports` 必须含 `disk_backend.macos_helper_main`**。该模块只在顶部条件分支里被 import，漏了就不会进 PYZ，运行时 helper 直接失败。
- **`tools/gpt_tool.py` 必须保留为 datas**。helper 用 `importlib` 按路径加载，不是普通 import；删掉这条 data 会报 gpt_tool missing。
- **helper 复用主可执行文件**，不需要单独的 helper 二进制或额外 entitlement。hardened runtime 下 `do shell script` 无需声明。看到 `tools/macos_disk_io_helper.py` 的代码引用都是旧残留（构建闸会拒绝）。

| 现象 | 原因 | 处理 |
|------|------|------|
| 装上后分析仍 `Permission denied: /dev/rdiskN`，且不弹密码框 | `main.py` 接线丢失（未走 helper）或打的是旧包 | 确认源码三锚点；`./build_macos.sh` 重建；勿用接线丢失期间打的 DMG |
| Intel 打完 x86_64 后 `*_macos_arm64.dmg` 消失 | 旧构建脚本 `rm -rf dist/*` 误删对端包 | 从 Downloads / Git LFS 拷回；新脚本会自动保留对端 DMG |
| 点分析无密码框、日志 helper 模块找不到 | spec 漏了 `disk_backend.macos_helper_main` | 补 hiddenimports 后重建 |
| 密码框正常但报 gpt_tool missing | spec 漏了 `tools/gpt_tool.py` datas | 补 datas 后重建 |
| helper 起不来、`/tmp/uavrc-priv-*.log` 里是 Qt / `ensure_runtime_dirs` | 早退分支不在文件顶部 | 把 `UAVRC_DISK_HELPER` 分支移到所有其它 import 之前 |
| 不弹密码框，直接报 `管理员授权失败：… syntax error … (-2741)` | 提权用的 AppleScript 字面量被 JSON 转义；AppleScript 无 `\uXXXX`，中文提示语一律编译失败 | 只用 `macos_priv.build_admin_script()` 拼脚本（转义 `\` `"` 与换行，UTF-8 原样）；构建前检查含 `osacompile` 闸门 |
| 每次分析都弹密码，日志为 `nohup: can't detach from console: Inappropriate ioctl` | BSD `nohup` 无法从 AppleScript 伪终端分离，helper 从未成功启动 | 启动命令改用 `trap '' HUP`，并重定向 stdin/stdout/stderr；构建闸门禁止 `nohup` |
| JSON 已生成且有分区，但界面仍报 `gpt_tool list failed (inline), rc=1`、stderr 为空 | 客户端以 `int(rc or 1)` 解析返回码，把成功值 `0` 错改为 `1` | 使用 `_parse_done()` 显式区分 `None` 与 `0`；源码先跑在线真实盘测试 |
| 源码 helper 报读取 `venv/pyvenv.cfg` 或 `/dev/rdiskN` 为 `Operation not permitted` | macOS TCC / 设备访问限制阻止 root 系统 Python 从 Documents 工程直接运行 | 用 `check_macos_disk_online.py`，由 `/Applications` 内已安装签名应用承载 helper |
| 点应用商店 / 文件图谱立刻闪退（SIGABRT，`QWebEnginePage` fatal） | PyInstaller 把 `QtWebEngineProcess` / `*.pak` 收到 `Versions/Resources/`，Qt 默认搜 `Versions/A/` | 构建脚本已在 codesign 前修复；已有 `.app` 可跑 `repair_macos_webengine_bundle.py` 后重签 |

手工复跑：

```bash
python tools/check_macos_helper_bundle.py
python tools/repair_macos_webengine_bundle.py "dist/UAVRC EMMC UFS Tool.app"
python tools/check_macos_helper_bundle.py --app "dist/UAVRC EMMC UFS Tool.app"
```

### 6.1 无 Apple Silicon 时打 arm64（GitHub Actions）

Intel 开发机**不能**交叉编译原生 arm64。完整步骤、命令与踩坑见独立文档：

**[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)**（精简导出、`gh` 登录、artifact 取回、LFS 入库）

| 项 | 约定 |
|----|------|
| 镜像仓库 | `git@github.com:uosunyin/uavrc_emmc_ufs_tool.git`（remote 名 `github`，仅 CI；桌面精简树，无 backend/dash/landingpage） |
| 主仓库 | `origin` → 阿里云 Codeup |
| 导出 | `./tools/export_github_macos.sh` 后在临时目录 commit/push |
| 取回 | `UAVRC_GITHUB_RUN_ID=<id> ./tools/fetch_macos_arm64_dmg.sh`（需 `gh auth login`） |
| 产物 | Actions Artifact `macos-arm64-dmg`；无 Secrets 时为 ad-hoc |

**三件套入库 `origin/macos`**（DMG 走 Git LFS，不含 `.app`）：

| 文件 | 来源 |
|------|------|
| `dist/UAVRC_EMMC_UFS_Tool_v{ver}_macos_x86_64.dmg` | Intel 本机 `./build_macos.sh` |
| `dist/UAVRC_EMMC_UFS_Tool_v{ver}_macos_arm64.dmg` | GitHub Actions（上表） |
| `dist/macos11/v{ver}/UAVRC_EMMC_UFS_Tool_v{ver}_macos11_x86_64.dmg` | `./build_macos_legacy.sh` |

### 6.2 Developer ID / 公证（两套正式包都要）

本机若 `security find-identity -v -p codesigning` 为 **0 valid identities**，无法出可分发公证包。步骤：

1. 加入 [Apple Developer Program](https://developer.apple.com/programs/)。
2. 在钥匙串创建 **Developer ID Application** 证书（不是 Apple Development / Mac App Store）。
3. `xcrun notarytool store-credentials uavrc-notary`（Apple ID + app-specific password + Team ID）。
4. 构建时设置上文环境变量。
5. CI 打 arm64 时，把证书 p12 与 notary 资料放进 GitHub Secrets（见 workflow 注释）；未配置则只打 ad-hoc 产物供冒烟。

M 系列用户也可 Rosetta 运行 Intel DMG，仅作兜底，官网仍应提供原生 arm64。

### 6.3 其他 Mac 使用 / 分发方案

| 场景 | 方案 | 限制 |
|------|------|------|
| 本机开发与冒烟 | 当前架构 ad-hoc `.app` / DMG | 仅测试；不能作为公开发布包 |
| 少量可信 Intel Mac 内测 | 分发 `*_macos_x86_64.dmg`；用户右键应用「打开」 | Gatekeeper 可能拦截；不得引导全局关闭 Gatekeeper |
| 少量可信 Apple Silicon 内测 | 在 M 系列或 GHA 构建 `*_macos_arm64.dmg` | Intel 机不能交叉构建原生 arm64 |
| 正式分发（推荐） | 两个架构分别 Developer ID 签名、公证、staple；官网与更新 API 按 `arch` 分流 | 两套包都必须完成签名、公证与真机验收 |

其他机器首次运行：

1. 将应用拖入 `/Applications`；正式公证包应可直接打开。
2. 首次 GPT 分析 / 读取 / 烧录时，在系统密码框输入管理员密码（本次运行内只弹一次）。点取消则无法访问裸设备，可重试。
3. 文件图谱本地库不会随 DMG 迁移：原机器先上传档案/文件，新机器登录同一账号后「一键恢复 / 拉取档案」。
4. 文件图谱初次进入只显示设备档案（web ≥ 1.0.15）；点设备后才加载文件及副本/备份/提取关系，避免大库首屏崩溃。

不推荐仅向 M 系列用户分发 Intel 包依赖 Rosetta；它只能作为临时兜底，性能与 WebEngine 稳定性不作为正式验收基线。

### 6.4 macOS 11–12 Intel Legacy（独立通道）

首期**仅 Intel x86_64**。主线 13+ 双包、PySide6 6.11.1 与 `stable|beta` **完全不变**。

| 项 | 约定 |
|----|------|
| 系统 | macOS 11.7.11–12.x（Intel） |
| 运行时 | Python 3.11 + PySide6 Essentials/Addons/shiboken6 **6.5.3** |
| 依赖 | [`requirements-macos11-legacy.txt`](../requirements-macos11-legacy.txt)（独立 `venv-macos11`） |
| 构建 | [`build_macos_legacy.sh`](../build_macos_legacy.sh)；`MACOSX_DEPLOYMENT_TARGET=11.0` |
| 产物 | `dist/macos11/v{ver}/`：`.app` 与 `UAVRC_EMMC_UFS_Tool_v{ver}_macos11_x86_64.dmg`（按版本分目录，不覆盖主线 `dist/` 或其他 Legacy 版本） |
| Bundle ID | 仍为 `cn.uosun.uavrc.desktop`，便于系统升级后直接替换为主线包 |
| 更新通道 | **`stable-legacy`**。11–12 用户不能切到 `stable|beta`；升到 13+ 后设置页允许迁移 |
| 静态清单 | `https://uavrc.uosun.cn/releases/stable-legacy-macos.json`（模板 [`docs/releases/stable-legacy-macos.json.example`](releases/stable-legacy-macos.json.example)） |
| 远程应用 | `QDesktopServices.openUrl()` 打开系统浏览器，不把 https 载入旧 Chromium |
| 文件图谱 | 继续本地 WebEngine；`LocalContentCanAccessRemoteUrls=False`；首屏仍只加载设备 |
| 维护期限 | 旧 WebEngine **仅**服务本地图谱。Legacy 为兼容通道，不承诺与主线同频功能；无新 11/12 需求时仅修阻断缺陷 |

```bash
# 必须在 Intel Mac 上，使用 Python 3.11：
./build_macos_legacy.sh
python tools/check_macos11_legacy.py --app "dist/macos11/v1.2.25/UAVRC EMMC UFS Tool.app"
```

正式发布仍要求 Developer ID、公证、staple，以及 **Intel macOS 11.7.11 真机**验收（Gatekeeper、管理员授权弹窗、小范围读写、检查更新、系统浏览器跳转）。未完成真机验证前只标记内测。自托管构建说明见 [`.github/workflows/macos-intel-legacy.yml`](../.github/workflows/macos-intel-legacy.yml)（须 x86_64 runner）。

同步 Legacy 清单：

```bash
python tools/sync_desktop_update_manifest.py --channel stable-legacy --platform macos --arch x86_64 --sha256
```

## 7. 检查更新与官网

- API：`GET /desktop/update?channel=stable|beta|stable-legacy&platform=macos&arch=arm64|x86_64`  
  契约：[`backend/docs/API_CONTRACT.md`](../backend/docs/API_CONTRACT.md) §0.0.1  
  新客户端**必须传 `arch`**。缺省 `arch=arm64` 仅兼容旧扁平 `macos` 配置。
- RDS `desktop_update`：`{ windows: {…}, macos: { arm64: {…}, x86_64: {…} } }`；旧扁平 `macos` 视为 arm64。`stable-legacy` 与 `stable|beta` 并列存储，**无表迁移**。
- 静态：`https://uavrc.uosun.cn/releases/stable-macos.json`（嵌套两架构；模板 [`docs/releases/stable-macos.json.example`](releases/stable-macos.json.example)）；Legacy：`stable-legacy-macos.json`（仅 `x86_64`）。
- 同步：`python tools/sync_desktop_update_manifest.py --platform macos --arch arm64|x86_64 [--sha256] [--upload] [--push-api]`；Legacy 加 `--channel stable-legacy`。
- 宣传站：[`landingpage/data/downloads.json`](../landingpage/data/downloads.json) 项 `macos_arm64`、`macos_x86_64`、`macos11_x86_64`（标注「macOS 11–12 Intel」，勿推荐给 13+ / Apple Silicon）；同步台账 [`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md)

## 8. 客服与排障

| 现象 | 处理 |
|------|------|
| Gatekeeper「无法打开」 | 公证+staple 后应直接开；未公证可「仍要打开」 |
| Intel 机下到 arm64 包打不开 | 确认客户端已传 `arch=x86_64`；管理端是否配置了 `macos.x86_64` |
| 扫不到读卡器 | 确认 USB；关闭「显示全部」时只看外置；换口/线 |
| 写入 / GPT 分析 Permission denied（`/dev/rdiskN`） | 在系统密码框授权管理员；取消后可重试。FDA **不能**替代 POSIX 权限。仍 EBUSY 时先在访达推出卷 |
| 分析报 `Operation not permitted` / Errno 1（helper 已授权） | 分区仍挂载（Sequoia FSKit 常见）。**v1.2.27+** 分析前会卸载整盘。仍失败：访达推出该卷；系统设置 → 隐私与安全性 → 完全磁盘访问，加入本应用后重开 |
| 每次操作都弹密码 | 同一运行内应只弹一次；检查 `/tmp/uavrc-priv-*.log`。若有 `nohup: can't detach from console`，使用移除 `nohup` 的新包；仅退出并重开应用后才应再次授权 |
| 点密码框「取消」 | 提示未授权，不崩溃；再次分析/读写会重新弹出 |
| 新包装上仍 Errno 13 且不弹密码 | 接线丢失的旧包；按 §6.0 重建，确认 `check_macos_helper_bundle.py` 通过 |
| U3 升级 / MiPi 灰色或提示仅 Windows | 预期行为；读写请用顶栏选盘 |
| 检查更新拿到 Windows Setup | 确认客户端已传 `platform=macos`；管理端是否配置 macos 通道 |
| 检查更新打开 DMG 后客户端退出 | 新包应保持窗口打开并提示拖入「应用程序」；请用含 2026-08-27 更新体验的构建 |
| macOS 11–12 检查更新失败 / 下到 13+ 包 | 确认走 `stable-legacy` 且文件名含 `macos11_x86_64`；用户不能切主线通道 |
| Legacy 远程应用打不开 | 兼容包用系统浏览器打开 https；确认默认浏览器可用。文件图谱仍在应用内 |
| Legacy 包在 macOS 13+ 上启动即闪退（SIGSEGV） | **已知问题**：PySide6 6.5.3 在较新 macOS 上与后台线程 + Qt 事件循环交互会崩（`v1.2.27` 起，`v1.2.25` 正常）。已定位条件：禁用全部后台作业即稳定，栈顶恒为 `PySide::GlobalReceiverV2::qt_metacall`。Legacy 包请装在 macOS 11.7.11–12.x 上使用；在 13+ 请改用主线包（`stable` 通道） |
| 应用启动即 `NameError: attach_bubble_filter` | 合并主线时丢了 Mac 独有的导入行（`compileall` 抓不到）。按 §6.0 重装含修复的包 |
| 打包 .app 启动即闪退 | 气泡 tip 的 event filter 包装了 WebEngine / 状态栏内部 QObject；见 CHANGELOG「修复 macOS 打包闪退」。请用含该修复的包；本机可先 `python app/main.py` 对照 |
| 点应用商店或文件图谱立刻闪退（SIGABRT） | PyInstaller 打乱了 `QtWebEngineCore.framework` 布局，Chromium 进程/资源不在 Qt 搜索路径。请换 **v1.2.25+**（含 §6.0 WebEngine 修复）。旧 1.2.24 可对 `.app` 跑 `python tools/repair_macos_webengine_bundle.py <app>` 后 `codesign --force --deep --sign -`。源码启动对照：`python app/main.py` |
| macOS 15 点「分析」等按钮立刻闪退（SIGSEGV） | Qt 自带 `WaitCursor` 位图在 Sequoia 上 `CGImageCreate` 崩溃。请换含 `ui.busy_cursor` 闸门的包（**v1.2.26+**）。源码对照：`python app/main.py` 后再点分区分析 / 镜像分析 / 云上传 |
| 文件图谱首屏崩溃 / 节点过多 | 使用 web ≥ 1.0.15：首屏只显示设备；点设备后加载文件关系。「显示未关联」会显式请求全量文件 |
| 文件图谱拖动/缩放卡 | 求解器不停 + Retina/Intel 软件光栅；见 CHANGELOG「macOS 文件图谱卡顿」与 [`FILE_GRAPH.md`](FILE_GRAPH.md) §5/§9。请用含 web ≥ 1.0.15 的包复测；勿用改样式的方式提速 |
| 全盘读写表单缩在右上 | Aqua 的 `QFormLayout` 默认；见 CHANGELOG「全盘读写页 macOS 表单贴右」 |

短话术同步：[`backend/docs/guides/ADMIN_SUPPORT.md`](../backend/docs/guides/ADMIN_SUPPORT.md)。

## 9. 发版检查（Mac 特有）

完整清单见 [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md)。Mac 额外：

- [ ] 在对应架构机执行 `./build_macos.sh`（Intel → x86_64；M 系列或 **GitHub Actions `macos-arm64`** → arm64，见 [`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)）
- [ ] 构建日志含 `OK: privilege-helper wiring`、WebEngine 布局修复、`OK: helper ping` / `OK: helper refuses disk0`（`tools/check_macos_helper_bundle.py`）
- [ ] 签名 / 公证 / staple（若发正式包；两套 DMG 都要）
- [ ] 上传两个 DMG 到 OSS / dist
- [ ] 更新 `stable-macos.json` 的 `arm64`/`x86_64` 与 API `desktop_update`（`platform=macos&arch=`）
- [ ] 宣传站 `downloads.json` + FALLBACK（主线两项；若发 Legacy 另加 `macos11_x86_64`）
- [ ] 真机：扫盘 / GPT / dry-run / 小范围写入；U3/MiPi 禁用文案
- [ ] 文件图谱：首屏仅设备节点；点设备后副本/备份/提取边可见；大库首屏不崩溃
- [ ]（仅 Legacy）Intel 机 `./build_macos_legacy.sh` → `dist/macos11/v{ver}/`；`check_macos11_legacy.py --app`；Mach-O minos ≤ 11.0；同步 `stable-legacy`；**Big Sur 真机未验则只标内测**

## 10. Git 与多版本：过渡分支 `macos` + SKU（非按系统开分支）

两条轴不要混：

- **兼容多个 macOS**：同一棵源码树打三套包（§1 / §6），用 `mac_sku()` / `effective_update_channel()` 分流。禁止为 11 / 13 再开长期 Git 分支。
- **保护苹果 WIP**：过渡分支 **`macos`**。禁止 `git merge origin/main` 进 `macos`；禁止把苹果 WIP `git push origin main`。
- **终态**：Mac **合进 `main`**（阶段 B 门全开后再另开任务），不是把 `main` 合进 `macos`。RC-2026-08-27-01。

| 项 | 约定 |
|----|------|
| 主远端 | `origin` → 阿里云 Codeup；日常跟踪 `origin/macos` |
| CI 镜像 | `github` → `git@github.com:uosunyin/uavrc_emmc_ufs_tool.git`；**仅** arm64 Actions；桌面精简导出（无后台/宣传站）。见 [`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md) |
| 基线 | `macos` 从 `31ac07b` 拉出；默认不合入 `origin/main` |
| 日常（阶段 A） | `git checkout macos`；提交后只 `git push origin macos` |
| 跟进主线 | 只 `git fetch origin` 再对比/手工摘补丁；**禁止** `git pull origin main` / `git merge origin/main` |
| 合回方向 | 择机把 Mac SKU **文件级**合入 `main`；禁止整包 `merge macos` → `main` |

SKU 矩阵（同一提交，不是三条 Git 线）：

| 产物 | 系统 | 构建 | 依赖 | 更新通道 |
|------|------|------|------|----------|
| `*_macos_arm64.dmg` | 13+ Apple Silicon | 本机 M 系列或 GHA `macos-arm64` | [`requirements.txt`](../requirements.txt) PySide6 6.11 | `stable` / `beta` + `arch=arm64` |
| `*_macos_x86_64.dmg` | 13+ Intel | Intel 本机 `./build_macos.sh` | 同上 | `stable` / `beta` + `arch=x86_64` |
| `*_macos11_x86_64.dmg` | 11.7.11–12.x Intel | `./build_macos_legacy.sh` + Python 3.11 | [`requirements-macos11-legacy.txt`](../requirements-macos11-legacy.txt) 独立 `venv-macos11` | **仅** `stable-legacy` |

主线 venv 不装 Legacy 依赖；Legacy venv 不装 6.11。不把主线 PySide 降到 macOS 12 来少打一包。

### 10.1 吸收主线（每次开发前）

```bash
git fetch origin
git log --oneline macos..origin/main
git diff --stat macos...origin/main -- app/ docs/MAC_CLIENT.md backend/api/app/main.py
```

旁路 worktree 可指向干净的 `origin/main`（例如仓库旁的 `emmc.ufs.tool-remote-compare`），不要在脏工作区 checkout `main`。

| 要移植 | 不移植 |
|--------|--------|
| 跨平台桌面：路径/工作区、登录会员、商店、图谱、更新 API 字段 | `appsite/` `appspa/`、闲鱼、U3 厂商工具免确认、Windows Setup UX |

摘补丁时保留 `cpu_arch()` / `mac_sku()` / `stable-legacy`。高冲突：[`app/platform_paths.py`](../app/platform_paths.py)（已同时有 SKU API 与 `ensure_workspace_layout`，2026-08-27 吸收 `a42a5fd` 工作区）、[`app/main.py`](../app/main.py)（Legacy + 工作区迁移 vs 主线 U3/营销站）。

对比后在 [`TRACKING.md`](TRACKING.md) 追加日期条目：**主线提交哈希、是否触及苹果路径、是否已吸收**。未吸收则保持 `macos` 独立。已吸收：工作区切换（`a42a5fd`）、好友/消息/通知/SSE + `gpt_probe` + `worker`（`3eb7d2c`，2026-12-14）。未吸收：营销站整包。

**逐 hunk 重放法（2026-12-14，`3eb7d2c` 实践）**：`app/main.py` 冲突多时，不要在三方合并的几十处冲突里挑，而是**以主线版本为基底**，再把 `git diff origin/main...origin/macos -- app/main.py` 拆成单 hunk 逐个 `git apply --3way`。干净的自动落盘，冲突的逐个手工审。好处是每处 Mac 逻辑都必须被有意识地重新放回，不会被「取 theirs」整段丢掉。

合并后**必须实际启动 `.app`**：`compileall` 和符号审计抓不到运行时才解析的名字（本轮 `attach_bubble_filter` 未导入即属此类）。`tools/verify_*.py` 的失败要先在主线对照 worktree 里跑同一脚本，才能区分本轮回归与主线既有失败。

### 10.2 合回 `main` 的门（阶段 B，满足后再开任务；本文不执行 merge）

全部满足才把 Mac 合进 `main`：

- `macos` 上至少一条 13+ DMG 发版路径可重复（签字或 ad-hoc 冒烟；对照 [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) D1）
- [`app/platform_paths.py`](../app/platform_paths.py) 同时含 `cpu_arch` / `mac_sku` / `stable-legacy` **和** `ensure_workspace_layout`
- 合入 **不覆盖** Windows U3/MiPi；Mac 菜单仍「仅 Windows」
- 人工审 `git diff main...macos` 的 `app/main.py`，只带 Mac/跨平台 hunk
- 营销站继续只在 `main`，不要求 `macos` 带 `appspa`

手法：干净 worktree 从 `main` 拉 `feat/mac-into-main`，**文件级**合入打包脚本、spec、workflow、本文、updater、`disk_backend`；`main.py` / `platform_paths.py` 手工三方合并。禁止直接 `merge macos` 一次吃进全部历史。LFS 安装包默认仍走 OSS。合入后 `main` 为唯一开发线；`macos` 冻结或删除；短期只用 `feat/mac-*`。

### 10.3 禁止

- `git merge origin/main` 进 `macos`，或苹果 WIP `push origin main`
- 为 macOS 11 / 13 各开长期分支
- 主线 PySide 6.11 降到 12；Legacy 依赖装进主线 `venv`

## 11. 关联索引

| 文档 | 关系 |
|------|------|
| 本文 §10 | 过渡 `macos`、SKU 矩阵、吸收节奏、合 `main` 门、禁止项 |
| [`README.md`](../README.md) | 环境与打包入口；开发请在 `macos` 分支 |
| [`PROJECT_STRUCTURE.md`](PROJECT_STRUCTURE.md) | 目录树 |
| [`REQUIREMENTS_CHANGES.md`](REQUIREMENTS_CHANGES.md) | RC-2026-08-13-02 / RC-2026-08-16-01 / RC-2026-08-18-01 / RC-2026-08-27-01 / RC-2026-08-31-01 / RC-2026-09-03-01 / RC-2026-11-20-01 / RC-2026-11-20-02 |
| [`TRACKING.md`](TRACKING.md) / [`CHANGELOG.md`](CHANGELOG.md) | 追踪与发版摘要 |
| [`RELEASE_PROCESS.md`](RELEASE_PROCESS.md) / [`RELEASE_CHECKLIST.md`](RELEASE_CHECKLIST.md) | 双平台发版 |
| [`DESKTOP_ADDONS.md`](DESKTOP_ADDONS.md) / [`GL3224_INTEGRATION.md`](GL3224_INTEGRATION.md) / [`MIPI_TESTER_ADDON.md`](MIPI_TESTER_ADDON.md) | Windows 拓展；Mac 禁用说明回链本文 |
| [`DESKTOP_UI_SPEC.md`](DESKTOP_UI_SPEC.md) | 字体 / 禁用态 |
| [`FILE_GRAPH.md`](FILE_GRAPH.md) | `open -R` 已支持 darwin；Mac 图谱绘制性能见 §5/§9 |
| [`API_CONTRACT.md`](../backend/docs/API_CONTRACT.md) | `platform` / `arch` 字段真源 |
| [`QA_ACCEPTANCE.md`](../backend/docs/guides/QA_ACCEPTANCE.md) | Mac 验收用例 |
| [`ADMIN_SUPPORT.md`](../backend/docs/guides/ADMIN_SUPPORT.md) | 客服话术 |
| [`OPS_RELEASE.md`](../backend/docs/guides/OPS_RELEASE.md) | 运维发版 |
| [`landingpage/DEPLOY.md`](../landingpage/DEPLOY.md) | 宣传站同步 |
