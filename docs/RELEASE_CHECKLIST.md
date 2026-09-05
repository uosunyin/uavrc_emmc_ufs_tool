# 发布核对清单（Release Checklist）

> 使用方式：每次发布新版本时复制一份本清单，逐项勾选并存档。

## A. 版本与文档

- [ ] 确认目标版本号（例如 `v1.1.2`）
- [ ] 更新 `app/main.py` 中 `APP_VERSION`
- [ ] 更新 `docs/CHANGELOG.md`（新增本次版本条目）
- [ ] 执行 `python tools\new_release_note.py` 生成本次发布记录
- [ ] 如需求变更，更新 `docs/REQUIREMENTS.md`
- [ ] 如目录/流程变更，更新 `README.md` 与 `docs/PROJECT_STRUCTURE.md`

## B. 代码与配置

- [ ] 代码可正常启动：`python app\main.py`
- [ ] 语法检查通过：`python -m py_compile app\main.py`
- [ ] 检查关键配置项是否可持久化（速度模式、ETA平滑、目录设置）
- [ ] 检查 `.gitignore` 是否覆盖新增缓存/输出目录

## C. 功能回归（最小集）

- [ ] 扫描磁盘正常
- [ ] 分析分区（GPT）正常
- [ ] 分区导出（只读）正常
- [ ] 备份并写入（dry-run）流程正常
- [ ] 从备份恢复（dry-run）流程正常
- [ ] 全盘读取流程正常
- [ ] 全盘写入（dry-run）流程正常
- [ ] 进度/速度/ETA/阶段显示正常
- [ ] 中止任务二次确认与中止行为正常

## D. 打包与产物验证（Windows）

- [ ] 执行打包：`.\build_windows.ps1` / `.\build_installer.ps1`（或确认产物已就绪）
- [ ] 产物生成于 `dist/` 且文件名正确（Setup + `*_portable.zip`）
- [ ] 目标机器可启动（无开发环境）验证通过
- [ ] 图标、版本信息、资源文件（`tools`/`assets`）打包完整

## D1. macOS 打包（有 Mac 发版时）

细节以 [`MAC_CLIENT.md`](MAC_CLIENT.md) 为准。

- [ ] 在对应架构机执行 `./build_macos.sh`（Intel → x86_64；M 系列或 GHA `macos-14` → arm64，步骤见 [`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)）
- [ ] 构建日志含 `OK: privilege-helper wiring`、WebEngine 布局修复、helper ping / 拒绝 disk0（`python tools/check_macos_helper_bundle.py --app "dist/UAVRC EMMC UFS Tool.app"`）
- [ ] 正式包：`UAVRC_CODESIGN_IDENTITY` + `UAVRC_NOTARIZE=1` 签名公证（两套 DMG 都要）
- [ ] 产物：`.app` + `UAVRC_EMMC_UFS_Tool_v*_macos_{arm64|x86_64}.dmg`（构建后历史主线 DMG 仍应在 `dist/`）
- [ ] 无 Developer ID 时明确为 ad-hoc 内部测试包（Gatekeeper 会拦截）
- [ ] 真机：扫 USB 盘 / GPT / dry-run；U3/MiPi 禁用文案；Gatekeeper 可开
- [ ]（仅发 Legacy 时）Intel 机 `./build_macos_legacy.sh` → `dist/macos11/v{ver}/*_macos11_x86_64.dmg`；`python tools/check_macos11_legacy.py --app "dist/macos11/v{ver}/UAVRC EMMC UFS Tool.app"`；Big Sur 未验则只标内测

## D2. 宣传站与检查更新（有桌面包发版时）

- [ ] `APP_VERSION` 与 `landingpage/data/downloads.json` / `app-releases.json` / FALLBACK 对齐（含 `macos_arm64` / `macos_x86_64`；若发 Legacy 另加 `macos11_x86_64`）
- [ ] 递增 `landingpage/version-config.js` 的 `__LP_ASSET_V__`
- [ ] 部署静态站 + OSS dist（见 [`landingpage/DEPLOY.md`](../landingpage/DEPLOY.md)）
- [ ] 同步 `stable.json`（及 Mac：`stable-macos.json` 的 arm64/x86_64；Legacy：`stable-legacy-macos.json`）；API/RDS `platform=windows|macos` + `arch` 与 Nginx 清单 sha 一致
- [ ] 在 [`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md) **追加同步台账**；新坑写入「已知坑」

## F. 后端 API 与管理页（有后端发版时）

- [ ] 本机启动 API（`backend/api` 下 `python -m uvicorn app.main:app --host 127.0.0.1 --port 8765`）
- [ ] 执行：`python tools/test_admin_release.py http://127.0.0.1:8765`（应全部 OK）
- [ ] 部署（推荐自动探测）：`$env:UAVRC_DEPLOY_HOST='域名'; $env:UAVRC_DEPLOY_USER='root'; python tools/release_and_deploy.py --deploy-only --auto`
- [ ] 部署后对**生产基址**再跑一次：`python tools/test_admin_release.py https://你的域名/api`（`/config/client` 与新版 HTML 均应 OK）
- [ ] 浏览器打开管理页后若仍像旧版：**硬刷新**（Ctrl+F5）或换无痕窗口；新版本响应头已带 `Cache-Control: no-store`（需先部署含该改动的镜像）

## E. 发布与归档

- [ ] 记录发布时间与发布人
- [ ] 归档本次安装包与校验信息（可选 SHA256）
- [ ] 归档本次清单与测试记录
- [ ] 通知使用方更新内容与风险说明

---

## 本次发布记录模板

- 版本号：
- 发布日期：
- 发布人：
- 主要变更：
- 已知问题：
- 备注：
