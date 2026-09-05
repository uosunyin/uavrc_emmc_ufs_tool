# UAVRC EMMC/UFS Tool

面向 EMMC/UFS 的桌面读写工具（GUI），主发行为 **Windows**；另提供 **macOS** 客户端（Apple Silicon + Intel 双包，macOS 13+；另有 Intel macOS 11–12 Legacy 兼容通道；USB 读卡器 GPT 读写 + 账号/云/商店；U3 固件升级与 MiPi 仅 Windows）。Mac 维护入口：[`docs/MAC_CLIENT.md`](docs/MAC_CLIENT.md)。**现在**请在过渡分支 **`macos`** 上开发与 `git push origin macos`（三套 SKU 同一棵树，不要为 11/13 另开 Git 分支）；不要 `merge main`。终态将 Mac 合回 `main`，见该文 §10。

## 主要功能

- 磁盘扫描与 GPT 分区分析
- 分区导出（只读）
- 备份并写入（先备份后写入）
- 从备份恢复
- 全盘范围读写（offset + length）
- 速度模式（自动/保守/均衡/高速）
- 界面语言切换（中文 / English）
- 进度、速度、ETA、阶段实时展示
- 中止任务二次确认
- 设置中可配置并持久化：
  - 分区操作目录
  - 字库读写目录
  - 备份存储目录

## 环境要求

- **Windows**：Windows 10/11；建议管理员权限（物理盘访问）
- **macOS**：主线 macOS 13+ · Apple Silicon（arm64）或 Intel（x86_64）；Intel macOS 11–12 请用 Legacy 兼容包（`*_macos11_x86_64.dmg`，内测至 Big Sur 真机验收完成）；访问读卡器时按系统提示输入管理员密码（本次运行一次）；详见 [`docs/MAC_CLIENT.md`](docs/MAC_CLIENT.md)
- Python 3.10+（开发态；推荐 3.12。系统 3.9 不可用）

## 安装依赖

```powershell
python -m venv venv
.\venv\Scripts\activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

macOS（需 Python 3.10+，推荐 3.12；详见 [`docs/MAC_CLIENT.md`](docs/MAC_CLIENT.md) §5）：

```bash
python3.12 -m venv venv
source venv/bin/activate
python -m pip install --upgrade pip
python -m pip install -r requirements.txt
```

开发依赖（可选）：

```powershell
python -m pip install -r requirements-dev.txt
```

## 启动方式

```powershell
python app\main.py
```

```bash
python app/main.py
```

## 目录说明

- `app/`：GUI 主程序
- `tools/`：底层 GPT/读写工具
- `assets/`：图标与静态资源
- `analysis_results/`：历史分析与逆向产物
- `.cache/`：运行时临时缓存（可清理）
- `workspace/`：源码运行时的默认工作区（可在设置里修改路径）
  - `partition_io/`
  - `memory_io/`
  - `backups/`
- 打包发布的 exe：默认工作区与缓存在 `%LOCALAPPDATA%\UAVRC_EMMC_UFS_Tool\` 下（可在设置中改目录）。
- `docs/`：需求、更新日志、结构文档
- `tests/`：测试说明与后续自动化测试

更多结构说明见 `docs/PROJECT_STRUCTURE.md`。
发布前检查可参考 `docs/RELEASE_CHECKLIST.md`。

## 打包（PyInstaller）

### Windows

```powershell
.\build_windows.ps1
```

一键生成绿色版 + 安装包（需已安装 Inno Setup）：

```powershell
.\build_installer.ps1
```

打包产物默认在 `dist/`：
- 安装版：`UAVRC_EMMC_UFS_Tool_Setup_v{版本}.exe`（安装 **onedir** 目录，推荐）
- 绿色版：`UAVRC_EMMC_UFS_Tool_v{版本}_portable.zip`（解压后运行同名 exe）
- 构建目录：`dist/UAVRC_EMMC_UFS_Tool_v{版本}/`

版本号来自 `app/main.py` 的 `APP_VERSION`。若需旧版单文件 exe，构建前设置 `$env:UAVRC_ONEFILE=1`（冷启动更慢）。

### macOS（在目标架构的 Mac 上；不交叉编译）

```bash
./build_macos.sh
```

产物：`dist/UAVRC EMMC UFS Tool.app`、`dist/UAVRC_EMMC_UFS_Tool_v{版本}_macos_{arm64|x86_64}.dmg`。Intel 机构建 x86_64；Apple Silicon 或 GitHub Actions `macos-14` 构建 arm64（Intel 机远程打包见 [`docs/GITHUB_MACOS_ARM64.md`](docs/GITHUB_MACOS_ARM64.md)）。Intel macOS 11–12 Legacy：`./build_macos_legacy.sh` → `dist/macos11/v{版本}/*_macos11_x86_64.dmg`（见 [`docs/MAC_CLIENT.md`](docs/MAC_CLIENT.md) §6.3）。签名/公证与限制见同一文档。

## 发布流程建议

1. 更新版本号（`app/main.py` 中 `APP_VERSION`）。
2. 更新 `docs/CHANGELOG.md`。
3. 宣传站：同步 `landingpage/data/downloads.json`、`landingpage/data/app-releases.json`（对外抓取用更新清单），以及 `pages/software-download.js` 内 FALLBACK；部署见 [`landingpage/DEPLOY.md`](landingpage/DEPLOY.md)，**每次线上同步记台账** [`landingpage/MAINTENANCE.md`](landingpage/MAINTENANCE.md)。
4. 如需求变更，同步更新 `docs/REQUIREMENTS.md`。
5. 执行基础回归测试（扫描、分析、导出、dry-run 写入/恢复、全盘读写流程）。
6. 执行打包脚本并验证可执行文件。

完整发版与检查更新清单见 [`docs/RELEASE_PROCESS.md`](docs/RELEASE_PROCESS.md)。

发布记录可自动生成：

```powershell
python tools\new_release_note.py
```

可选指定版本与日期：

```powershell
python tools\new_release_note.py --version v1.1.2 --date 2026-04-11
```

## 安全提示

- 实盘写入前建议先 `dry-run`，并做好备份。
- “中止任务”只会停止当前操作，不会自动回滚已写入数据。
- 非必要不要在系统盘或未知设备上执行写入操作。
