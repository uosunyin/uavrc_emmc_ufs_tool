# 功能 / 问题 / 需求追踪

本文档按时间倒序记录与授权、登录、设备、联网策略相关的**需求背景**、**实现要点**与**涉及位置**，便于版本回溯与联调。发布层面的条目仍以 `docs/CHANGELOG.md` 为准。  
交互/产品需求变更的明细台账见 [`REQUIREMENTS_CHANGES.md`](REQUIREMENTS_CHANGES.md)。  
**macOS 客户端**维护入口：[`MAC_CLIENT.md`](MAC_CLIENT.md)。过渡分支 **`macos`** + 三套 SKU；勿 merge `main`；终态合回 `main`。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §10。

---

## 2026-12-16 — 吸收主线 1d7e29c（聊天 / 好友 / 云同步 UI）

### 背景 / 目标
`origin/main` 从 `91e779d` 前进到 `1d7e29c`（"Update chat, friends, cloud sync UI and release manifests"），49 个文件、+2939/−360。要求在不破坏 Mac 专属接线的前提下吸收进 `macos`，重打三套包。

### 已落地
- **依赖零变化**，无新增 app 模块，`packaging/` 未被主线触碰。
- 逐文件判定（基线 `91e779d..HEAD`）：15 个文件整取主线；`app/main.py`、`file_graph/web/graph.js`、`app.qss`、`friends_page.py` 三方合并；`landingpage/`、`docs/releases/`、`config/web_*.json` 保留本地或不合并。
- **`app/main.py`**：以主线为基底重放 22 个 Mac hunk（20 个自动）。手工补回 2 处：文件头 `UAVRC_DISK_HELPER` 早退、**`attach_bubble_filter` 导入**。hunk 3 只是版本号 1.2.27→1.2.28，已按主线 1.2.29 对齐，不重放。
- 重放后符号审计全通过（含 `_probe_inserted_disks_gpt` 内的 Legacy 跳过）。
- 版本 **1.2.29**（对齐主线）。

### 回归 / 坑
- **`NameError` 再次出现**：`attach_bubble_filter` 是 Mac 独有实现（主线 `ui/tooltips.py` 根本没有），调用点在 hunk 里、导入行却没跟上。`compileall` 抓不到，只有实际启动才暴露。这是同一种坑的第二次复现，说明**每次合并后都必须实跑 .app**。
- **测试脚本硬编码 Windows 路径**：`tools/verify_nav_dots.py`、`tools/verify_avatar_persist.py` 里 `ROOT = r"e:\BD课件\EMMC.DESIGN"`，Mac 上需外部注入 `PYTHONPATH`；主线同样如此。
- **Legacy 在 macOS 15 上的 SIGSEGV（既有）**：已定位到「后台 QThread + Qt 事件循环同时活跃」这一条件。禁用全部后台作业后存活 32 秒以上；保留时崩溃点漂移（`_probe_inserted_disks_gpt` 盘符解析、`_run_gpt_tool_inline` import、`run_gpt_list` makedirs），栈顶恒为 `PySide::GlobalReceiverV2::qt_metacall`。最小复现均不崩 → PySide6 6.5.3 的线程/信号生命周期缺陷，非业务错误。未在本轮重构。

---

## 2026-12-15 — 吸收主线 91e779d（聊天 / 分享 UI、好友在线状态）

### 背景 / 目标
`origin/main` 从 `3eb7d2c` 前进到 `91e779d`（"Add chat/shares UI, friend presence, and related docs"），桌面相关 33 个文件、+6896/−681 行。要求在不破坏 Mac 专属接线的前提下吸收进 `macos`，重打三套包并做好测试。

### 已落地
- **依赖零变化**：`requirements.txt` 与 `requirements-macos11-legacy.txt` 都没改，两个 venv 不动。
- 逐文件判定（以 `3eb7d2c..HEAD` 为准，而非 `origin/main...HEAD`，避免把主线新提交误算成本分支独有改动）：无 Mac 独有改动的 25 个文件整取主线版本；`app/main.py`、`file_graph/{page.py,graph.js}`、`app.qss`、`friends_page.py`、`verify_notify_alerts.py`、`config/ui_tooltips.json` 走三方合并。
- **`app/main.py`**：以主线为基底重放 20 个 Mac hunk，19 个自动落盘、1 个（文件头 helper 早退）手工补回；重放后跑符号审计，`UAVRC_DISK_HELPER`、`install_macos_wait_cursor_guard`、`_is_gpt_tool_cmd`、`macos_webengine`、`attach_bubble_filter`、`stable-legacy`、`is_macos_legacy_build` 全部在位。
- `landingpage/`、`docs/releases/` 主线未动，保留本地版本；`config/web_*.json` 是运行时状态，不合并。
- 版本升到 **1.2.28**。

### 回归 / 坑
- **Legacy 在 macOS 15 上 SIGSEGV（既有，非本轮引入）**：`dist/macos11/v1.2.25` 正常，`v1.2.27` 与 `v1.2.28` 启动即崩。崩溃栈落在后台 `Worker.run` 线程（`_probe_inserted_disks_gpt` 的 `_disk_backend_path`、`_run_gpt_tool_inline` 的 import）与 Qt 事件循环交互处。已给 `_probe_inserted_disks_gpt` 加 Legacy SKU 跳过，其余点仍需在 macOS 11/12 真机排查。Legacy 按 `MAC_CLIENT.md` §6.4 只承诺修阻断缺陷。

---

## 2026-12-14 — 吸收主线 v1.2.27（好友 / 消息 / 通知 / SSE / GPT 探测）

### 背景 / 目标
`origin/main` 推进到 `3eb7d2c`（v1.2.27），带来好友页、消息页、聊天组件、通知、SSE 客户端、`gpt_probe`、`worker`、文件图谱与主题更新。要求在不破坏 Mac 专属接线的前提下吸收进 `macos`，并重打三套包。

### 已落地
- **禁止整包 merge**：按 [`MAC_CLIENT.md`](MAC_CLIENT.md) §10 白名单逐文件 `git diff origin/macos...origin/main -- <path> | git apply --3way`，每个单元一次提交。
- **`app/main.py` 采用「以主线为基底 + 逐 hunk 重放 Mac 独有改动」**：主线版本作底，再逐个应用 `origin/main...origin/macos` 的 32 个 hunk（16 个干净落盘），其余手工审。这样每处 Mac 逻辑都重新过一遍眼，而不是在 26 处冲突里挑。
- 保留的 Mac 专属：`UAVRC_DISK_HELPER` 早退（Qt 初始化前）、`ui.busy_cursor` 闸门、`macos_webengine` 环境准备、`stable-legacy` 通道与锁定提示、DMG 拖拽安装指引、`quit_after=not is_macos()`、工作区根目录迁移、`_run_gpt_tool_inline` 的 helper 路由。
- 吸收主线：好友/消息/通知页面接线、`gpt_probe`、`worker`、`attach_bubble_filter` 气泡提示。

### 本轮抓到的回归
1. `_exec_cmd_with_progress` 在 darwin 上把所有命令都当作 gpt_tool 参数送进内联运行器 → 非 gpt 命令退出码与输出丢失。改为 `_is_gpt_tool_cmd(cmd)` 判定。由 `tools/verify_task_queue.py` 抓出（主线同一提交通过）。
2. `main()` 调用 `attach_bubble_filter` 未导入 → 冻结包启动 `NameError`。由启动实测抓出，非静态检查能发现。
3. `ui/friends_page.py` 缺 `import os`（发送文件路径）→ 主线自身缺陷，一并修。

### 教训
- `compileall` 与符号审计都抓不到「名字在运行时才解析」的问题；**必须实际启动 .app** 再判定。
- 合并后先跑 `tools/verify_*.py` 并与主线对照 worktree 的同一脚本结果比较，才能区分「本轮回归」与「主线既有失败」。

### 涉及位置
`app/main.py`、`app/platform_paths.py`、`app/disk_backend/macos.py`、`app/ui/*`、`app/gpt_probe.py`、`app/worker.py`、`packaging/uavrc_desktop_macos.spec`、`assets/sounds/`、`tools/verify_*.py`

---

## 2026-11-20 — macOS 15 分析 GPT Errno 1

### 背景 / 目标
1.2.26 闪退修复后，本机点分析弹出 `gpt_tool list failed (inline)`，`PermissionError: [Errno 1] … /dev/rdisk2`。helper 已是 root。

### 已落地
- 读卡器 `disk2s23` FSKit 挂载 `/Volumes/Untitled` 时整盘 rdisk 返回 EPERM。
- helper 跑 `gpt_tool` 前 `unmountDisk`；`open_raw_device` 回退 `/dev/diskN` / `authopen`。版本 **1.2.27**。见 RC-2026-11-20-02。

---

## 2026-11-20 — macOS 15 点分析按钮 SIGSEGV

### 背景 / 目标
本机升到 macOS 15.8.2 后，1.2.25 打包应用点按钮闪退。三次诊断均为 `setOverrideCursor(WaitCursor)` → `QImage::toCGImage` → `CGImageCreate`。

### 已落地
- `app/ui/busy_cursor.py`：darwin 上将 Wait/Busy 换成系统 ArrowCursor（pixmap 光标在 Sequoia 上均会崩）。
- `main()` 创建 `QApplication` 后安装闸门。
- 文档：[`MAC_CLIENT.md`](MAC_CLIENT.md) §8、RC-2026-11-20-01。版本 **1.2.26**。

---

## 2026-09-05 — GitHub 镜像清史（不含后台与宣传站）

### 背景 / 目标
GitHub CI 镜像曾带上 `backend/`、`dash/`、`landingpage/` 及旧提交历史。需要桌面精简树，并清掉线上旧历史；Codeup 主仓保持完整。

### 已落地
- [`tools/export_github_macos.sh`](../tools/export_github_macos.sh) 永久排除 `backend/` `dash/` `landingpage/`；`UAVRC_GITHUB_REWRITE=1` 仅用于孤儿重建。
- 对 `uosunyin/uavrc_emmc_ufs_tool` 的 `macos` 孤儿 force push；删除该镜像上多余 branch/tag。不删仓库（保留 Actions Secrets）。
- 操作真源：[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)。**未** force push 阿里云 `origin`。

---

## 2026-09-03 — 打包打开应用商店 / 文件图谱 SIGABRT

### 背景 / 目标
1.2.24 测试包点侧栏「应用管理/商店」或「文件图谱」整窗退出。崩溃为 `EXC_CRASH / SIGABRT`，栈在 `QWebEngineView.settings()` → `QWebEnginePage` 构造 `fatal`。源码 `python app/main.py` 的官方 PySide 框架布局是正常的。

### 已落地
- PyInstaller 收集的 `QtWebEngineCore.framework` 把 Helpers / pak 放到 `Versions/Resources/`，`Versions/A/Helpers` 不存在，根 `Helpers` 符号链接悬空；`A/Resources` 只剩 Info.plist。
- `app/macos_webengine.py` + `tools/repair_macos_webengine_bundle.py`：构建 codesign 前恢复 `Versions/A/` 规范布局。
- `check_macos_helper_bundle.py --app` 增加 WebEngine 布局闸门；冻结 `main()` 设置 `QTWEBENGINEPROCESS_PATH` / `QTWEBENGINE_RESOURCES_PATH`。
- 文档：[`MAC_CLIENT.md`](MAC_CLIENT.md) §6.0 / §8、[`FILE_GRAPH.md`](FILE_GRAPH.md) §9。
- **发版**：纳入 **v1.2.25**（2026-09-03）三套 ad-hoc 内部测试 DMG；GitHub Actions [run 33738167651](https://github.com/uosunyin/uavrc_emmc_ufs_tool/actions/runs/33738167651)。旧 1.2.24 包仍会闪退，须换新包或对旧 `.app` 跑修复脚本后重签。校验和见 [`CHANGELOG.md`](CHANGELOG.md) v1.2.25。

---

## 2026-08-31 — macOS 会话级特权 helper + 打包闸门

### 背景 / 目标
eMMC 烧录器能枚举，GPT 分析 `PermissionError: /dev/rdiskN`。helper 模块已有，但 `main.py` 接线回退后打包仍成功，装上继续失败。需要一次管理员授权覆盖分析/读/写，并让丢接线的源码打不出包。

### 已落地
- `_run_gpt_tool_inline` 内置 darwin 提权；早退分支在文件顶部。
- `tools/check_macos_helper_bundle.py`：构建前接线断言 + AppleScript `osacompile` + 构建后 `.app` 非 root 冒烟。
- 提权脚本用 `build_admin_script()` 生成；JSON 转义会让中文提示语在 osascript 编译期报 -2741，密码框根本不出现。
- helper 启动不使用 BSD `nohup`（AppleScript 环境会报 ENOTTY）；改为忽略 SIGHUP + 完整重定向，并保持到 GUI 退出，避免每次操作重复授权。
- helper 完成消息显式保留 `rc=0`，不再被 `or 1` 误判；`tools/check_macos_disk_online.py` 通过已安装签名应用宿主在线读取真实盘，打包前即可验证工作树的客户端 / GPT 逻辑。
- `build_macos.sh` 清理 `dist/` 时保留 `dist/macos11/` 与全部已有主线 DMG（含同架构旧版本与对端架构）。
- 文档：[`MAC_CLIENT.md`](MAC_CLIENT.md) §4 / §6.0 / §8。RC-2026-08-31-01。

---

## 2026-08-27 — Mac 过渡分支 + SKU 策略（不 merge）

### 背景 / 目标
多版本 Mac 与「是否合主线」易混。需要写清：现在在 `macos` 开发；11/13 用 SKU 不是 Git 分支；定期 fetch 吸收跨平台能力；择机把 Mac 合进 `main`。

### 已落地（仅文档）
- [`MAC_CLIENT.md`](MAC_CLIENT.md) §10：阶段 A 日常、SKU 矩阵、§10.1 吸收清单、§10.2 合 `main` 门、§10.3 禁止项。RC-2026-08-27-01 补终态。
- **未** merge。未开 `feat/mac-into-main`。

### 吸收台账（每次 `git fetch origin` 后补一行）

| 日期 | 主线尖端哈希 | 触及 app/ 或更新 API？ | 已吸收？ | 备注 |
|------|----------------|------------------------|----------|------|
| 2026-08-27 | `a42a5fd` | 是（工作区） | 是（手工，未整包 merge） | 未吸收 appsite/U3 免确认 |
| 2026-12-14 | `3eb7d2c` | 是（好友/消息/通知/SSE、`gpt_probe`、`worker`、文件图谱、主题） | 是（手工，未整包 merge） | 未吸收 appsite/appspa/android；见上条 2026-12-14 记录 |
| 2026-12-15 | `91e779d` | 是（聊天/分享 UI、好友在线状态、`app/chat/*`） | 是（手工，未整包 merge） | 依赖零变化；`main.py` 20 个 Mac hunk 重放；未移植 backend/appsite/appspa/android；Legacy 在 macOS 15 上的既有 SIGSEGV 已记录 |
| 2026-12-16 | `1d7e29c` | 是（聊天/好友/云同步 UI、`GptState`、静默退出） | 是（手工，未整包 merge） | 依赖零变化、无新增模块；`main.py` 22 个 Mac hunk 重放，手工补回 helper 早退与 `attach_bubble_filter` 导入；版本对齐 1.2.29；未移植 backend/appspa/installer.iss |
| （下次 fetch） | | | 否 | 按 §10.1 填 |

---

## 2026-08-27 — GitHub arm64 CI（无 Apple Silicon 打包）

### 背景 / 目标
Intel 开发机无法交叉编译 arm64；需用 GitHub Actions 产出 Apple Silicon DMG，且与阿里云 `origin/macos` 并行维护。

### 已落地
- 镜像仓库 `github` → `uosunyin/uavrc_emmc_ufs_tool`；workflow `macos-arm64.yml` 在 `macos-14` 构建，Artifacts 下载 DMG。
- 整仓 push 被 GitHub 大文件限制拒收；用 `tools/export_github_macos.sh` 精简导出。操作真源：[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)。
- Actions 升至 v6（Node.js 24）；`build_macos.sh` 打主线时保留 `dist/macos11/` 与全部已有主线 DMG。

---

## 2026-08-27 — 吸收主线工作区切换（未 merge）

### 背景 / 目标
`origin/main` `a42a5fd` 增加工作区根目录与迁移；`macos` 需要同等能力，但不能整包 merge（会冲掉 `mac_sku` / Legacy）。

### 已落地
- 手工并入 `WORKSPACE_SUBDIRS` / `ensure_workspace_layout`、设置页工作区根/恢复默认/迁移对话框；保留 `cpu_arch`/`mac_sku`/`stable-legacy`。
- 检查更新改为打开 DMG + 访达定位，不立刻退出；Applications 已有包时提示拖入替换。
- 文件图谱 web 1.0.15（首屏仅设备）随本分支入库。
- **未** merge `origin/main`。未吸收：appsite/appspa、U3 厂商工具免确认。

---

## 2026-08-27 — macos 分支独立维护

### 背景 / 目标
苹果客户端（双包 + Legacy）与 `origin/main` 上的 appsite/工作区布局等同批改动冲突（尤其 `platform_paths.py`、`main.py`）。需要远端单独保存苹果线，后期只 fetch 主线做分析对比。

### 已落地
- 分支 `macos` 从 `31ac07b` 拉出并推送 `origin/macos`；**不合入** `origin/main`。
- 维护约定与对比命令见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §10；RC-2026-08-27-01。
- 跟进主线：`git fetch origin` 后 `git log --oneline macos..origin/main` / `git diff macos...origin/main`（或旁路 worktree）。禁止 `merge origin/main` 进 `macos`，除非单独开手工合并任务。
- 合并前必看：`app/platform_paths.py`（`cpu_arch`/`mac_sku` vs `ensure_workspace_layout`）、`app/main.py`。
- 每次对比后在本文件追加条目：主线哈希、是否触及苹果路径、是否已吸收。

---

## 2026-08-18 — macOS 11 Legacy 独立通道

### 背景 / 目标
主线 PySide6 6.11 最低 macOS 13。需覆盖 Intel Big Sur / Monterey，但不能把主线降级或把远程页载入旧 Chromium。

### 已落地
- 隔离构建：Python 3.11 + PySide6 6.5.3；`stable-legacy`；远程应用走系统浏览器；图谱仍本地 WebEngine。
- 见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.3；RC-2026-08-18-01。未完成 Big Sur 真机验收前仅内测。

---

## 2026-08-18 — 文件图谱首屏按设备懒加载

### 背景 / 目标
全量文件关系恢复后，初次进入会一次查询和绘制所有文件，在大库下可能使 WebEngine 崩溃。参考原始交互，首屏只需设备档案。

### 已落地
- 无中心设备且未显式显示未关联文件时，`get_graph` 提前返回设备节点；不查询文件、关系及 missing。
- 首屏云端只取配额，不取完整 vault 索引；点设备后再加载该设备文件和文件间关系。`version.json` 1.0.15。

---

## 2026-08-18 — 文件图谱未呈现副本/引用

### 背景 / 目标
性能优化后图谱更流畅，但 `get_graph` 只下发 `belongs_to`，文件间 `copy_of` / `backup_of` / `extracted_from` 被裁掉；未选设备时连文件节点都没有。

### 已落地
- 沿文件间关系扩展节点；文件间边错开曲线。`version.json` 1.0.14。

---

## 2026-08-16 — 全盘读写页表单贴右（macOS）

### 背景 / 目标
Mac 上全盘读写卡片里路径/地址表单缩在右上，左侧大片空白。Aqua 默认 `QFormLayout` 居中 + `FieldsStayAtSizeHint`。

### 已落地
- `AllNonFixedFieldsGrow` + 左上对齐；文件行用 `QWidget` 包裹以便拉伸。

---

## 2026-08-16 — 打包 Mac 启动二次闪退

### 背景 / 目标
1.0.13 包启动约 5s 后 SIGSEGV：主线程在气泡 `eventFilter`，工作线程 `QObjectWrapper` 析构。`ChildEvent.child()` 把内部 QObject 包进 PySide。

### 已落地
- 过滤器不再读 `event.child()`；不挂状态栏 / WebEngine 子树。`tooltips.py`。

---

## 2026-08-16 — 应用管理浏览器操作按钮字号

### 背景 / 目标
Mac 上「重连 / 升级 / 回滚」比「忘记登录凭证 / 应用详情 / 购买卡密」字号明显更小。

### 已落地
- 详情操作行改为 `QPushButton`；`ghostBtn` / `primaryBtn` 锁定 13px。`QToolButton` 仅留图标导航。见 [`DESKTOP_UI_SPEC.md`](DESKTOP_UI_SPEC.md) §5。

---

## 2026-08-16 — macOS 文件图谱卡顿

### 背景 / 目标
Intel Mac 测试文件图谱拖动/缩放明显卡；主因 vis-network 物理常开、平滑曲线边、Retina 4× 像素，以及 Qt WebEngine 在 Intel 上常走软件光栅。

### 已落地
- 静置/超预算后 `stopSimulation()`；WebEngine GPU 2D + Chromium 忽略 GPU 黑名单；stamp 轮询降频。`version.json` 1.0.13。
- 首版曾改直线边 + barnesHut + 关 hover，改变了观感并让副本/备份多重关联叠在一起，已回退：观感相关配置属**不可改动**项。

---

## 2026-08-16 — macOS 双包（arm64 + x86_64）

### 背景 / 目标
本机为 Intel，官方仅 arm64 无法在本机构建；需双包与更新通道按 `arch` 分流。

### 已落地 / 进行中
- `cpu_arch()`、`build_macos.sh` 按主机架构出包、API `arch`、宣传站 Intel 项、GHA `macos-14`；[`MAC_CLIENT.md`](MAC_CLIENT.md)；RC-2026-08-16-01。

---

## 2026-08-13 — macOS 客户端 P0

### 背景 / 目标
仅有 Windows 客户端；需 macOS 版覆盖 USB 读卡器读写与账号/云/商店。

### 已落地 / 进行中
- 平台路径、disk_backend、gpt_tool `--device`、Mac 禁用 U3/MiPi、打包脚本、更新 API `platform`、[`MAC_CLIENT.md`](MAC_CLIENT.md)；RC-2026-08-13-02。

---

## 2026-08-13 — 扫描优选品牌读卡器与 GPT 分区检测

### 背景 / 目标
扫描后应默认落到 U3/ISP 且有容量的盘；读取设备页需一眼看到是否识别到 GPT 及分区数。

### 已落地
- 扫描优选 `preferred_scanned_disk_index`；读取页「分区检测」自动/手动；RC-2026-08-13-01。

---

## 2026-08-12 — EMMC U3 PLUS 厂商升级不依赖预检

### 背景 / 目标
用户希望资源就绪即可点「开始升级（厂商工具）」，不必等 detect/preflight。

### 已落地
- 厂商 CTA 仅门控 `_upgrade_assets_ready`；自研仍须预检；RC-2026-08-12-05 与相关文档已同步。

---

## 2026-08-12 — EMMC U3 PLUS 探测/预检去 UI 阻塞

### 背景 / 目标
工具菜单打开 U3 对话框后，detect/preflight 在 UI 线程跑 PowerShell，打包态尤其易卡死。

### 已落地
- `run_detect` / `run_preflight` / 升级后复检改后台线程；onedir 可写安装树就地使用 vendor，避免打开时整包复制。
- 文档：`CHANGELOG`「未发布」、RC-2026-08-12-04、`GL3224_INTEGRATION`、`DESKTOP_ADDONS`、`DESKTOP_UI_SPEC`、`ADMIN_SUPPORT`、`QA_ACCEPTANCE`。

---

## 2026-08-12 — 品牌启动页（Splash）

### 背景 / 目标
主窗口先 `show` 再预热 WebEngine / 扫盘时会「闪一下」；用启动页承接准备步骤，就绪后再进主界面。

### 已落地
- `app/ui/splash.py` + `app/ui/boot.py`；`main()` 启动页 → 隐藏构造 `MainWindow` → 流水线完成后再 `show`。
- 文档：`CHANGELOG`「未发布」、RC-2026-08-12-03、`PROJECT_STRUCTURE`、`DESKTOP_UI_SPEC`、`QA_ACCEPTANCE`、`ADMIN_SUPPORT`（启动页话术）。

---

## 2026-08-12 — 打包端性能（onedir + 轻量轮询 + WebEngine 懒加载）

**背景**  
打包后低配机卡顿、高配明显更好：主因 onefile 每次解压、启动双 WebEngine、UI 线程 5s 全量扫盘。

**当前结果**  
- 默认 onedir 安装 / `*_portable.zip`；可选 `UAVRC_ONEFILE=1`。  
- 设备轮询轻量异步；启动扫描/自检/配置去峰；应用管理与文件图谱懒加载 WebEngine。

**涉及位置**  
- `app/main.py`、`packaging/uavrc_desktop.spec`、`build_windows.ps1`、`installer.iss`  
- `CHANGELOG` v1.2.19、`RELEASE_PROCESS`、`ADMIN_SUPPORT` §5.2.1

---

## 2026-08-12 — 第三方发版拉取（HMAC）

**背景**  
手动录入不够；需第三方提供可抓取的发版接口，并在 Vendor API 文档给出开发指导（非桥接 SDK）。

**当前结果**  
- API 1.4.10：`releases_url`/密钥；probe/sync；merge；沙箱 `/vendor/sandbox/releases`。  
- dash 1.2.6：测试拉取 / 同步发版。  
- `WEB_STORE_VENDOR_API` §5 契约。

**涉及位置**  
- `store_releases.py`、`main.py`、`StoreAppsTab.tsx`、Vendor/Maintenance/API_CONTRACT

---

## 2026-08-12 — 商店应用发版记录（releases）

**背景**  
第三方发版需要可展示的中英文更新说明与历史下载地址；运营在 dash 维护，随 manifest 下发；桌面升级时应看到本次 notes。

**当前结果**  
- API 1.4.9：`store_releases` normalize；公开截断 20；upsert 不传 `releases` 保留。  
- dash 1.2.5：`StoreAppsTab` 发版表格 + 头版本自动追加说明。  
- 桌面：缓存 `releases`；详情「更新记录」；升级确认弹 notes；`web_store_history` schema 2 快照。

**涉及位置**  
- `backend/api/app/store_releases.py`、`main.py`；`StoreAppsTab.tsx`；`app_management.py`  
- `WEB_HOST_BRIDGE_SDK` §1.4、`WEB_STORE_MAINTENANCE` §2.1.2、`API_CONTRACT` §0.2

---

## 2026-08-11 — 商店白卡 / 热门灰底（仅整体背景）

**背景**  
只需区分列表/卡片底色：商店白卡、热门灰底；不改卡片内按钮与内部装饰。

**当前结果**  
- 广场画布 `#F5F6F8`，`#storeAppCard` 白底；`#appsHotRow` `#F3F4F6`。  
- 恢复常规 meta 文案与 `primaryBtn`/`ghostBtn`。

**涉及位置**  
- `app.qss`、`app_management.py`、`DESKTOP_UI_SPEC`

---

## 2026-08-11 — 应用管理：广场卡片切浏览器 / 去灰底 / SVG 搜索

**背景**  
右侧已装商店卡应切浏览器；热门与广场灰底显得脏、层级多；搜索用系统图标不统一。

**当前结果**  
- 已装卡/「打开」→ `_open_installed_store_app`（大小写不敏感 + 强制 `_on_app_row`）。  
- `#appsHotRow` / `#storeAppCard` 无灰 hover；搜索用 `search_icon` SVG。

**涉及位置**  
- `app_management.py`、`app.qss`、`icons.py`、`DESKTOP_UI_SPEC`

---

## 2026-08-11 — 应用管理：商店主区 + 侧栏切换/热门

**背景**  
商店塞在侧栏底部拥挤；需要随时切换已装应用并快速装热门。

**当前结果**  
- 主区 stack：浏览器 ↔ 商店广场。  
- 侧栏：上切换 / 下热门 Top6；软胶囊选中。  
- 规范 §8–9 已更新。

**涉及位置**  
- `app_management.py`、`app.qss`、`theme.py`、`DESKTOP_UI_SPEC`

---

## 2026-08-11 — 商店广场 / 应用类型 / 克隆 / 真实安装统计

**背景**  
广场需区分网页/安装包与免费/收费；管理端要能克隆类似商品；安装与付费人数要真实统计；改版前先定桌面 UI 规范。

**当前结果**  
- `DESKTOP_UI_SPEC.md` + `theme.py` / `app.qss` 商店选择器。  
- `app_kind` / `pricing_mode` + 公开计数；`store_app_installs` + install-event；admin clone。  
- dash 克隆与表单；桌面分类网格广场、自动同步、按 kind 校验与上报。

**涉及位置**  
- `store_cards.py`、`main.py`、`rds_core.py`、`schema_rds.sql`  
- `dash/.../StoreAppsTab.tsx`、`app_management.py`  
- RC-2026-08-11-03、`WEB_STORE_MAINTENANCE`、`API_CONTRACT` §0.2

---

## 2026-08-11 — 换机一键恢复 / 落盘冲突 / 云端删设备 / 本机快照

**背景**  
换机后图谱空白难发现；恢复静默覆盖；删设备不级联云；重装丢本地库。

**当前结果**  
- 登录后云档案更新 →「一键恢复」向导（拉档案→选设备→下载）。  
- 落盘冲突：覆盖 / 跳过 / 另存为（可会话沿用）。  
- `DELETE /user/cloud/profile/entities/{id}` + 软删 vault refs。  
- 本机静默 `device-snapshot`（空库自动导入，无用户入口）。

**涉及位置**  
- `user_cloud*.py`、`ops.py`、`main.py`、`file_graph/web` 1.0.7  
- RC-2026-08-11-02、`FILE_GRAPH.md`、`API_CONTRACT`、`ADMIN_SUPPORT`

---

## 2026-08-11 — 登录自动锁定与超限选设备登录

**背景**  
登录只占位不锁定；满员全锁仅报错；被踢后 JWT 仍可用。

**当前结果**  
- 登录/`complete-login` 占位即 `locked=true`；满员有未锁定仍静默顶最旧。  
- 全锁：`LIC_003` + `devices` + `login_ticket` → `POST /auth/complete-login`。  
- refresh 不重占已踢设备（`LIC_004`）；`GET /licenses/current.device_bound`；桌面轮询/终止本机强制登出；手动解锁不登出。  
- API **1.4.7**；RC-2026-08-11-01。

**涉及位置**  
- `backend/api/app/main.py`；`app/main.py`；`API_CONTRACT` §2/§3/§7；联调/验收/客服文档

---

## 2026-08-10 — 应用与分发运营数据卡片

**背景**  
用户/卡密/会员页已有可折叠 KPI，分发页缺少商店应用、卡密库存与履约风险的一眼水位。

**当前结果**  
- `overview.distribution` 增补 `store_apps_hidden`、`store_cards`、`store_orders`（含 `pending_fulfillment` / `notify_failed` / 区间成交额与转化率）。  
- RDS `store_app_card_stats`；dash「应用与分发」顶部 `KpiStrip` + 7d/30d/90d。  
- API **1.4.6** / dash **1.2.4**。

**涉及位置**  
- `admin_analytics.py` / `rds_core.py` / `main.py`；`Distribution.tsx`；`API_CONTRACT` §18

---

## 2026-08-10 — 沙箱探针绝对 URL 缺 `/api`（404）

**背景**  
管理端「填入沙箱地址」后「测试取卡」报 `vendor_request_failed: HTTP Error 404`，探针 `url` 为 `https://uavrc.uosun.cn/vendor/sandbox/card`（缺对外 `/api`）。根因是 `GET /vendor/sandbox/config` 拼绝对地址时 `PAY_NOTIFY_BASE_URL` 未设或误配为裸域名，且转发头未带 `X-Forwarded-Prefix`。

**当前结果**  
- `_public_api_base_url` / `_normalize_public_api_base`：裸域名自动补 `/api`；缺省推导默认挂 `/api`（与云空间公开基址一致）。  
- dash 供货 Tab 对 `uosun.cn` 且缺 `/api` 的 `vendor_url` 给出红字提示。  
- API **1.4.5**。已写入错误地址的配置需手改或重新填入沙箱。

**涉及位置**  
- `backend/api/app/main.py`、`user_cloud_api.py`；`StoreSupplyTab.tsx`；`VERSION`  
- `API_CONTRACT` §0.2.1、`ADMIN_SUPPORT` §5.4、`QA_ACCEPTANCE` §4.0.2、`DEV_INTEGRATION` §6.1、`WEB_STORE_VENDOR_API` §1.1、`WEB_STORE_MAINTENANCE` §8.2、`CHANGELOG`

---

## 2026-08-10 — 卡密 SKU 矩阵、功能对比与购买记录

**背景**  
扁平最多 3 规格无法表达「时长 × 版本」售卖与功能对比；用户缺少购买记录入口。

**当前结果**  
- 目录：`durations≤4` / `editions≤3` / `features≤9` / `specs≤12`；旧扁平 specs 兼容归一化。  
- 公开视图下发完整目录；订单快照补 `duration_*` / `edition_*`。  
- `GET /store/card-orders` 用户购买记录 + paid 自愈。  
- dash 矩阵编辑器；库存/供货/订单规格下拉「时长·版本」。  
- 桌面购买（时长 Tab + 版本卡 + 功能对比）与「购买记录」。  
- 厂商取卡/回调字段不变。API **1.4.4**。

**涉及位置**  
- `store_cards.py` / `main.py`；`StoreAppsTab` 等；`app_management.py`  
- `WEB_STORE_VENDOR_API` / `WEB_STORE_MAINTENANCE` / `API_CONTRACT` §0.2.1；RC-2026-08-10-04；`tools/verify_store_cards_flow.py`

---

## 2026-08-10 — dash 应用与分发优化（供货删除 / 增强补发 / 图标上传）

**背景**  
供货页规格下拉偶发为空、`app_key` 与密钥换行错位；改规格后旧供货配置无法删除；已收款未发卡订单只能「原路径重取」，缺货或厂商不可达时运营无法改规格出库或手工填卡；应用图标只能粘贴外链，缺少裁剪上传。

**当前结果**  
- `DELETE /admin/store/card-supply`；dash 供货 Tab 刷新、Row/Col 对齐、删除与「规格已失效」Tag。  
- `POST .../redeliver` 扩展 `mode=auto|inventory|manual`；`inventory`/`manual` 仅 `paid` 无卡（`STORE_026`）；delivered 走「重推回调」。  
- `POST /admin/store/apps/{id}/icon` → `object_storage.put_bytes`；dash `antd-img-crop` 圆角上传 + 列表缩略图。  

**涉及位置**  
- `main.py` / `rds_core.py` / `object_storage.py`；dash `StoreSupplyTab` / `StoreOrdersTab` / `StoreAppsTab` / `admin.ts`  
- `VERSION` 1.4.3、dash `1.2.2`；`API_CONTRACT` / `WEB_STORE_MAINTENANCE` / `ADMIN_SUPPORT` / `QA_ACCEPTANCE`

---

## 2026-08-10 — 供货与回调联调入口补齐（探针 + 沙箱页）

**背景**  
上一轮落地了 `notify_url` 与厂商文档，但运营反馈「后台回调接口没有配置入口」——字段其实在「供货接口」里，标签名与说明不够醒目；同时网页方联调时缺少「配置完立刻打一枪」的管理端探针，也缺少可公开打开的测试页；文档未硬性要求对方提供公网可测端口。

**当前结果**  
- dash 标签改名「供货与回调」，Alert 明确 `notify_url` 就是订单回调配置入口；旧管理页同区块标题同步。  
- `POST /admin/store/card-supply/test`：`kind=vendor|notify`，可用表单覆盖未保存值，返回结构化探针结果；订单号 `sc_test_…`，不建单不扣库存。  
- 公开沙箱：`GET /vendor/sandbox` + `/card` `/notify` `/inbox` `/config`；「填入沙箱地址」一键写入。  
- `WEB_STORE_VENDOR_API.md` §1.1 要求对方提供公网测试 URL；checklist 增加后台探针项。

**涉及位置**  
- `store_cards.py`（probe_* / sandbox_*）、`main.py`（test 与 sandbox 路由）、`static/vendor_sandbox.html`、`static/admin.html`  
- `dash/.../StoreSupplyTab.tsx`、`admin.ts` / `types.ts`、`Distribution.tsx`  
- 文档与 `tools/verify_store_cards_flow.py`、`VERSION` 1.4.2

---

## 2026-08-10 — 卡密订单回调（Webhook）与网页方对接文档

**背景**  
上一条把购买链路打通后，网页方提了两个诉求：一是要一份能直接照抄的接口文档（此前只有我方内部的维护手册与契约片段，对方要自己从 `API_CONTRACT` 里拼）；二是要知道「用户在客户端支付成功了」——现有链路只有 `vendor_api` 模式下的取卡请求算一次通知，`inventory` 模式下网页方完全感知不到成交，没法建单对账。

**当前结果**  
- 供货配置（`app_kv_config.store_card_supply`）新增可选 `notify_url`，与取卡共用同一对 `app_key` / `secret`。填了才推，留空不推也不记失败。  
- 两个事件：`order.paid`（`created→paid` 落库后、**取卡之前**推，不带卡密）与 `order.delivered`（发卡成功后推，带 `card_key` / `delivered_at` / `supply_mode`）。**库存模式与厂商模式都推**。  
- 签名 `HMAC-SHA256(secret, app_key + event + order_id + ts + nonce)`，与取卡的原文刻意不同（含 `event`、不含 `spec_id`），两类报文的签名无法互相重放。  
- 推送超时 5 秒（`STORE_CARD_NOTIFY_TIMEOUT_SEC`），比取卡短，避免拖慢用户轮询；异常在 `_notify_store_card_vendor` 内全部吞掉，绝不冒泡到发货主流程。  
- 失败写订单 `last_notify_error` / `last_notify_event` 并记审计 `store_card_notify_failed`（成功记 `store_card_notify_ok`），管理端订单列显示「通知失败」，措辞明确区别于发货失败。  
- 新建 `docs/WEB_STORE_VENDOR_API.md`：取卡与回调的完整请求/响应示例、Python/Node/PHP 验签片段、curl 自测脚本、幂等与时间窗硬要求、联调 checklist、密钥轮换、错误速查表，以及与宿主桥接 `saveLinkedLogin` 的关系（提醒网页方别以为只有服务端回调这一条路）。

**关键取舍**  
- 回调定位是**对账辅助，不是发卡通道**：所以只推一次、不做重试队列、不做「重推通知」按钮。发卡的权威路径仍是取卡接口 + 客户端轮询，多一条带状态的异步链路只会扩大双方不一致的排查面。  
- 代价是网页方必须按 `(order_id, event)` 幂等并容忍偶发漏收；补发成功会自然重推 `order.delivered`，等于给发货类事件留了一条人工可触发的补偿路径，而 `order.paid` 漏了就是漏了。  
- `notify_url` 按 `app_id::spec_id` 配、与供货配置同条存储，不做全局单一地址：同一网页方不同规格可能落在不同业务系统。

**遗留**  
无自动重试与重推按钮；网页方长时间不可用期间的 `order.paid` 会永久丢失（`order.delivered` 可靠补发触发）。回调失败没有告警，靠巡检审计事件 `store_card_notify_failed`。

**涉及位置**  
- `backend/api/app/store_cards.py`（`notify_sign` / `build_notify_payload` / `post_vendor_notify`、`normalize_supply_entry` 增 `notify_url`）、`backend/api/app/main.py`（`_notify_store_card_vendor` 与 fulfill 两处挂点、补发对已发货订单重推、`AdminStoreCardSupplyPutReq.notify_url`、订单列表暴露 `last_notify_error`）、`VERSION` 1.4.1  
- `backend/api/app/static/admin.html`、`dash/src/pages/distribution/{StoreSupplyTab,StoreOrdersTab}.tsx`、`dash/src/api/{admin,types}.ts`  
- `docs/WEB_STORE_VENDOR_API.md`（新增，发给网页方）、`docs/WEB_STORE_MAINTENANCE.md` §6  
- `API_CONTRACT` §0.2.1、`DB_SCHEMA`（`store_card_supply` 与审计事件）、`ADMIN_SUPPORT` §5.4、`QA_ACCEPTANCE` §4.0.2、`DEV_INTEGRATION` §6.1、`OPS_RELEASE` §3、`README_DEPLOY` §4.4、`.env{,.staging}.example`、RC-2026-08-10-03 明细 G  
- `tools/verify_store_cards_flow.py`（回调桩与 `paid → 取卡 → delivered` 顺序断言）

---

## 2026-08-10 — 商店应用规格卡密购买与发放

**背景**  
浏览器商店应用（网页方产品）靠卡密激活，但卡密只能线下交易：用户在桌面里发现了应用却无法当场购买，网页方也没法把月/季/年这类不同规格的定价挂到客户端。同时希望既支持「把卡密交给我们代售」，也支持「支付后向网页方接口实时取卡」两种供货方式。

**当前结果**  
- 商店应用对象新增 `specs`（**最多 3 个**规格：`spec_id/name/price_fen/description/status/supply_mode`），随 `store_apps` KV 存储，在应用表单里编辑；`POST /admin/store/apps` **不传 `specs` 时保留原有规格**，避免改别的字段误清空卡密商品。  
- 公开接口只下发 `status=on` 的规格与 `in_stock` 布尔，**不暴露** `supply_mode`、库存数量与厂商配置。  
- 新表 `store_app_cards`（卡密库存，`card_key` PK）与 `store_card_orders`（卡密订单，`sc_` 前缀）。库存占用参照 `register_gift_devices` 的写法做原子 `UPDATE ... WHERE status='unused' ... LIMIT 1`，随后按 `order_id` 反查，重复发货不会重复扣减。  
- 下单复用会员支付基建 `create_native_payment`（支付宝/微信 Native + MOCK + 二维码）；支付回调按订单号前缀分流，`sc_` 走卡密发货，其余走会员发货。**取卡失败时回调仍返回成功**（款已收到，不触发渠道重试风暴），订单停在 `paid` 并记 `last_error`。  
- 三层兜底：回调发货 → 轮询接口对 `paid` 且无卡的订单再试一次（厂商抖动可自愈）→ 管理端手工补发（幂等，不重复扣库存）。  
- 厂商取卡走 HMAC-SHA256 签名（不做全报文加密，密钥不出后端），±300 秒时间窗，按 `order_id` 幂等；配置按 `app_id::spec_id` 存 `app_kv_config.store_card_supply`，密钥写后脱敏读。  
- 管理页「应用商店」下新增三个子卡：**应用卡密库存**（导入/生成/导出 CSV/禁用/水位）、**卡密订单**（列表 + 补发）、**供货接口**（厂商地址与密钥）。  
- 桌面商店列表与详情在有规格时显示「购买卡密」：规格选择 → 二维码 + 2 秒轮询（MOCK 可点模拟支付）→ 成功弹窗展示卡密，可复制或「填入网页应用」（`saveLinkedLogin` 合并写入 `card_key`，网页侧由 `uavrc_host_auth.js` 取用激活）。

**关键取舍**  
- 卡密订单/库存用**独立表**，不混用 `membership_orders` / `license_cards`（后者语义是桌面工具授权）。  
- 规格随商店应用 JSON 存 KV（可读可改、随 manifest 下发），库存与订单入 RDS 表保证原子性。  
- 购买入口放在「应用管理」的商店/详情卡，不新开导航页。

**遗留**  
无退款接口（渠道后台退款 + 人工禁用卡密）；卡密明文入库未做列加密；库存水位无自动告警，靠人工巡检。

**涉及位置**  
- `backend/api/sql/schema_rds.sql`、`backend/api/app/rds_core.py`（两表 DDL + 原子占用与 CRUD）  
- `backend/api/app/store_cards.py`（规格归一化、卡密生成/校验、厂商 HMAC 客户端）、`backend/api/app/main.py`（下单/轮询/mock-pay、回调分流、发货与补发、管理端接口）、`VERSION` 1.4.0  
- `backend/api/app/static/admin.html`（规格编辑 + 三个卡密子卡，新 id 统一 `sc` 前缀避免冲突）  
- `app/web_platform/app_management.py`（`StoreAppIndexItem.specs`、购买流程与支付对话框、`_fill_card_into_web_app`）、`app/main.py`（注入 `api_request_fn` / `access_token_fn`）  
- `docs/WEB_STORE_MAINTENANCE.md`（新增，商店全链路维护入口）、`app/web_platform/README.md`、`docs/WEB_HOST_BRIDGE_SDK.md` §5  
- `API_CONTRACT` §0.2.1、`DB_SCHEMA` §10、`ADMIN_SUPPORT` §5.4、`QA_ACCEPTANCE` §4.0.2、`DEV_INTEGRATION` §6.1、`README_DEPLOY` §4.3/§4.4、`OPS_RELEASE` §3、`.env{,.staging}.example`、RC-2026-08-10-03

---

## 2026-08-10 — 用户协议与隐私政策及同意留痕

**背景**  
产品已经在做账号注册、设备标识绑定、会员支付与用户云空间上传，但仓库里没有任何对外协议文本，登录流程也从未征得用户同意，不满足《个人信息保护法》的告知同意要求；隐私政策要承诺的删除权也缺少兑现路径。

**当前结果**  
- 协议真源落在 `docs/legal/`：用户协议、隐私政策与版本台账。签约与个人信息处理者为**苏州物熵信息科技有限公司**，UAVRC / 物熵联盟为其运营品牌，联系邮箱 uavrc@uosun.cn。  
- 两份协议共用日期版本标识（首版 `2026-08-10`），由 API 环境变量 `LEGAL_VERSION` 下发；提升版本会让桌面端本地同意记录失效并重新征询。  
- 桌面登录页新增必选勾选，未勾选时「发送验证码」与「登录」禁用；勾选写 QSettings `legal/agreed_version`、`legal/agreed_at`；「帮助」菜单可随时打开两份协议。退出登录不清除同意记录。  
- 服务端在 `verify-code` 接收 `agreement_version`，仅在版本变化时写入用户档案并记 `agreement_accepted` 事件，避免每次登录重复写。  
- 官网新增两个协议页并在全站页脚加链接；商务表单新增隐私政策必选勾选与 `consent_version` 留痕。  
- 两处重点条款：目标介质的合法权属或授权义务、写入擦除不可逆的风险提示与备份义务；以及维修镜像可能包含设备原持有人个人信息时，用户为独立处理者、我方仅按指令存储不主动访问。  
- 账号注销本轮为**人工受理**（`ADMIN_SUPPORT.md` §6.5.4），含身份核验、风险告知、执行步骤与依法保留项。

**遗留**  
无自助注销接口 `DELETE /user/account`（软删 + 清理 vault 对象），当前依赖人工受理，隐私政策承诺 15 个工作日内完成，履约靠流程保障。

**涉及位置**  
- `docs/legal/{USER_AGREEMENT,PRIVACY_POLICY,README}.md`  
- `landingpage/pages/{user-agreement,privacy-policy}.html`、`common.css`、`inquiry.{html,js}`、`index.html` 与各子页页脚、`DEPLOY.md`  
- `app/main.py`（`LEGAL_*` 常量、`_apply_legal_config` / `_legal_consent_accepted` / `_record_legal_consent` / `_open_legal_page`、登录页勾选、帮助菜单）  
- `backend/api/app/main.py`（`LEGAL_*` 环境变量、`/config/client` 的 `legal`、`VerifyCodeReq.agreement_version`、`LandingInquiryReq.consent_version`、`_enrich_user`）、`VERSION` 1.3.3  
- `backend/deploy/.env{,.staging}.example`、`README_DEPLOY` §4.5、`OPS_RELEASE` §3.2、`API_CONTRACT` §0 / §0.0.2 / §2、`DB_SCHEMA` §10、`ADMIN_SUPPORT` §6.5、`QA_ACCEPTANCE` §4.0.1、`DEV_INTEGRATION` §7、RC-2026-08-10-02

---

## 2026-08-10 — 体验会员按设备限领一次

**背景**  
首注周会员仅按账号限制，同一设备换多个新邮箱可反复领体验，存在刷礼漏洞。

**当前结果**  
- 赠礼条件：账号未领过 + 设备指纹原子占用成功。  
- RDS 表 `register_gift_devices`；无 RDS 时进程内存字典。  
- 跳过时响应 `register_gift_skipped=device_already_claimed`；桌面友好提示。  
- 发版须跑 schema 同步。

**涉及位置**  
- `backend/api/app/rds_core.py`、`sql/schema_rds.sql`、`main.py`  
- `app/main.py`（登录提示）  
- `API_CONTRACT` §2、`DB_SCHEMA` §10、`README_DEPLOY` §4.3、RC-2026-08-10-01

---

## 2026-08-09 — 运营管理后台 dash 与运营数据分析

**背景**  
运维面一直是挂在 API 上的单页 `admin.html`，用户、卡密、支付、商店、桌面更新、拓展、事件全堆在一起；没有独立运营主机名，也没有任何聚合视图，客服要判断"最近发了多少卡、转化如何"只能逐表翻。

**当前结果**  
- 新站点 `dash.uavrc.uosun.cn`（React + TS + AntD5，源码 `dash/`）：9 个路由页覆盖旧管理页全部能力，并新增概览看板与云空间运营页。  
- 只读聚合 API `/admin/analytics/overview|timeseries|funnel`（API 1.3.0）：内存快照 + 事件表有界查询，60s 进程内 TTL 缓存，`refresh=1` 可强制重算；range 上限 90d。  
- 权限沿用管理员 JWT `is_super`：口令登录固定只读，前端禁用写按钮并提示，后端仍以 `AUTH_010` 兜底。  
- 事件表未启用（`ENABLE_EVENT_DB=0`）或 MySQL JSON 函数不可用时回退进程内事件，响应标注 `source=memory`，页面显式提示口径受限。  
- 旧 `/admin/ui` 顶部加迁移横幅；支付密钥已回填 dash，**下一发布周期**改为只读跳转。  
- dash 1.1.0：固定可折叠侧栏 + 页脚版本、刘海 Toast、可关闭 PageHint、左右登录、列表操作列右钉；Membership 密钥/云配额；白名单 effective。
- dash 1.1.3 / API 1.3.1：用户·卡密·会员可折叠 KPI；会员与支付拆菜单；色块 Toast（错误/警告驻留至离页）；overview 增补 `active_in_range` / `bound_in_range` / `batches`。
- dash 1.2.0：商店卡密运维迁入 dash（卡密库存 / 卡密订单 / 供货接口 3 个 Tab + 规格编辑）；应用列表改走 `GET /admin/store/apps`；旧 `/admin/ui` 退役前置条件清零。
- dash 1.2.1：前端 `version.json` + 自动硬刷新 + Nginx `no-store`，解决发布后浏览器缓存旧 chunk / 白屏。

**涉及位置**  
- `dash/`（`src/api`、`src/auth`、`src/layouts`、`src/components/toast.tsx`、`src/pages/*`、`README.md`、`DEPLOY.md`）  
- `backend/api/app/admin_analytics.py`、`main.py`（analytics 端点 + `ADMIN_DASH_ORIGINS`）、`static/admin.html`、`VERSION`  
- `backend/deploy/nginx/conf.d/dash.uavrc.uosun.cn{,.bootstrap-http}.conf`、`tools/sync_dash_dist.py`  
- RC-2026-08-09-04、`API_CONTRACT` §18、`README_DEPLOY` §11、`DEPLOY_TARGETS`、`ADMIN_SUPPORT`、`QA_ACCEPTANCE` §4.3

---

## 2026-08-09 — 云容量、文件管理与回收站

**背景**  
需展示配额并安全删除：误删可恢复；共享 blob 不可被单节点删光；回收站仍占配额直至彻底清除。

**当前结果**  
- 图谱工具栏配额条 +「文件管理 / 扩充容量」；`VaultManagerDialog`（云文件 + 回收站 + 瘦身）。  
- Vault 软删：`deleted_at` / `purge_after`（默认 30 天）；trash/restore/purge API；`trash_bytes`。  
- 同 path 复用活跃 ref；秒传可恢复回收站项。

**涉及位置**  
- `backend/api/app/user_cloud.py`、`user_cloud_api.py`、`schema_rds.sql` / `rds_core` migrations  
- `app/cloud_sync/vault_manager.py`、`client.py`、`app/main.py`、`app/file_graph/web`（≥1.0.6）  
- RC-2026-08-09-03、`API_CONTRACT`、`ADMIN_SUPPORT`、`FILE_GRAPH.md`

---

## 2026-08-09 — 用户数据云端同步（OSS 设备档案库）

**背景**  
换机需要恢复设备档案与关联文件；大文件不宜整盘同步；私有数据不能与公开 dist/addons 桶混用。

**当前结果**  
- 私有桶 `uavrc-user-space`（杭州）：服务端内网 endpoint、客户端预签名公网 endpoint。  
- `/user/cloud/profile|vault|quota`：档案乐观锁、指纹秒传、配额（周 20 / 月 100 / 年 250 / 永久 500 GB；卡密默认 20GB）。**API 1.4.11**：已绑定卡密即使用户 license 为体验会员过期仍计 20GB；登录不再用 `register_gift` 覆盖卡密；存量回填 `tools/backfill_card_cloud_quota_server.py`。  
- 桌面设置「云同步」Tab：配额条、档案推拉；图谱按设备/逐文件上传与恢复。  
- 维护文档：`docs/FILE_GRAPH.md`（图谱）+ 本条 / RC-02（云）。

**涉及位置**  
- `backend/api/app/user_object_storage.py`、`user_cloud.py`、`user_cloud_api.py`  
- `app/cloud_sync/`、`app/main.py`、`app/file_graph/web`  
- RC-2026-08-09-02、`API_CONTRACT`、`ADMIN_SUPPORT`、`CHANGELOG`「未发布」

---

## 2026-08-09 — 文件图谱 / 设备档案

**背景**  
workspace 仅有文件夹包含关系，文件经复制/备份/镜像提取后难以追溯所属设备（无人机/主板等），缺少「中心对象 + 关联文件」的管理视图。

**当前结果**  
- SQLite `config/file_graph.db` 记录 entities / files / links。  
- 分区导出、批量导出、写前备份、全盘读取、镜像提取等落盘点自动登记。  
- 后台扫描：快速指纹判副本、备份命名规则、MiPi `序列号+时间戳` 目录推断（待确认）。  
- 导航页「文件图谱」：QWebEngineView + vis-network 星型图谱，可重命名/备注/手动关联。

**涉及位置**  
- `app/file_graph/`（store / scanner / page / web）  
- `app/main.py`（导航、钩子、`_file_graph_record`）  
- `packaging/uavrc_desktop.spec`（打包 web 资源）  
- [`docs/FILE_GRAPH.md`](FILE_GRAPH.md)、RC-2026-08-09-01、`CHANGELOG`「未发布」

---

## 2026-08-10 — 体验会员按设备限领一次

**背景**  
首注周会员仅按账号限制，同一设备换多个新邮箱可反复领体验，存在刷礼漏洞。

**当前结果**  
- 赠礼条件：账号未领过 + 设备指纹原子占用成功。  
- RDS 表 `register_gift_devices`；无 RDS 时进程内存字典。  
- 跳过时响应 `register_gift_skipped=device_already_claimed`；桌面友好提示。  
- 发版须跑 schema 同步。

**涉及位置**  
- `backend/api/app/rds_core.py`、`sql/schema_rds.sql`、`main.py`  
- `app/main.py`（登录提示）  
- `API_CONTRACT` §2 / §7.0.5、`DB_SCHEMA` §10、`README_DEPLOY` §4.3、RC-2026-08-10-01

---

## 2026-08-08 — 会员支付成功显著反馈弹窗

**背景**  
续费成功仅关闭扫码窗，账号页状态变化不明显，用户难感知时长叠期、档位与设备上限变化。

**当前结果**  
- 支付确认后弹出成功卡（绿色勾 + 淡入上移）：展示会员档位、有效期延长天数/永久、设备上限增减。  
- 对比支付前快照与同步后授权；文案与桌面蓝/绿/灰风格一致。

**涉及位置**  
- `app/main.py`（`_membership_snapshot` / `_show_membership_success_dialog`）  
- `app/ui/icons.py`（`success_check_icon`）  
- `docs/REQUIREMENTS_CHANGES.md` RC-2026-08-08-10、`CHANGELOG`「未发布」、`QA_ACCEPTANCE` §4.1

---

## 2026-08-08 — 下载链接随 `/config/storage` 切换

**背景**  
local/OSS 存储可切换后，宣传站与管理页仍写死 `tool…/dist` 或 OSS 域名，切换 env 后链接不一致。

**当前结果**  
- 公开 `GET /config/storage`：`backend`、`dist_public_base`、`addons_public_base`（无密钥）。  
- 宣传站 `software-download.js` 拉 API 拼 filename；失败回退相对 `dist/`。  
- 管理页展示当前基址 +「按存储生成 URL」；`sync_desktop_update_manifest` 仍读 env `UAVRC_DIST_PUBLIC_BASE`。

**涉及位置**  
- `object_storage.public_config`、`main.py`、`software-download.js`、`admin.html`  
- RC-2026-08-08-09、`API_CONTRACT` §0.0.0、`landingpage/DEPLOY.md` §7、[`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md)

---

## 2026-08-08 — 后台本地/OSS 可切换存储

**背景**  
拓展 zip 与安装包落 ECS 本地盘，部署与扩容不便；需阿里云 OSS，并保留 local 回退，默认 OSS。

**当前结果**  
- `object_storage.py`：`local` / `oss`，缺省 `oss`；缺凭证 fail-fast。  
- 拓展上传经存储抽象写盘或 `put_object`；`GET /admin/storage/info`。  
- `sync_landing_dist.py --storage auto|local|oss`；清单 `download_url` 可跟 `UAVRC_DIST_PUBLIC_BASE` / OSS 基址。  
- 生产桶自定义域 `oss.uavrc.uosun.cn` + HTTPS；`README_DEPLOY` §10.1 含证书 DNS-01 续期与 systemd/`oss2`/drop-in 备忘。

**涉及位置**  
- `backend/api/app/object_storage.py`、`desktop_addons.py`、`main.py`、`admin.html`  
- `tools/sync_landing_dist.py`、`sync_desktop_update_manifest.py`  
- RC-2026-08-08-08、`API_CONTRACT` §0.3、`README_DEPLOY` §10.1、`DESKTOP_ADDONS`、[`landingpage/MAINTENANCE.md`](../landingpage/MAINTENANCE.md)

---

## 2026-08-08 — 检查更新说明页与软强制

**背景**  
弹窗闪退；用户需要看清更新内容再决定下载；需「下次不再提醒」与后台软强制。

**当前结果**  
- 检查/下载回调经 MainWindow Signal 回主线程。  
- `UpdateAvailableDialog`：说明、下载、暂不、不再提醒；启动静默检查尊重 snooze（非强制）。  
- API `GET /desktop/update` + 管理页「桌面版本」；`force_update` 软强制；静态 releases 回退。

**涉及位置**  
- `app/desktop_updater.py`、`app/main.py`、`backend/api/app/main.py`、`admin.html`  
- RC-2026-08-08-07、`API_CONTRACT` §0.0.1、`ADMIN_SUPPORT`、`RELEASE_PROCESS`

---

## 2026-08-08 — 桌面检查更新应用内下载

**背景**  
生产 `releases/stable.json` 长期为 1.1.1 示例，且客户端只 `openUrl`，无法应用内下载安装包。

**当前结果**  
- `app/desktop_updater.py`：清单拉取、流式下载、sha256、进度对话框与右下角百分比悬浮球。  
- `on_check_for_updates` 后台线程检查；确认后下载到 `USER_DATA_DIR/updates/`；完成后提醒并启动 Setup。  
- `tools/sync_desktop_update_manifest.py` 生成/上传 `/var/www/uavrc/releases/{stable\|beta}.json`；本地清单已对齐 Setup v1.2.10（上传生产需另行同步）。

**涉及位置**  
- `app/desktop_updater.py`、`app/main.py`、`app/ui/app.qss`  
- `tools/sync_desktop_update_manifest.py`、`docs/releases/`、RC-2026-08-08-06、`CHANGELOG`「未发布」、`RELEASE_PROCESS`

---

## 2026-08-08 — EMMC U3 PLUS 图标 + 双盘感知 UI

**背景**  
菜单需专用品牌图标；U3 接入时常出现两物理盘，需区分测试座与飞线座，并在选择/读取页可见。

**当前结果**  
- `assets/emmc_u3_plus.png`（`app_icon_3.png` 去底）挂到菜单与升级对话框。  
- 扫描补全 PNP；`VID_05E3` 标为 EMMC U3 PLUS；MI0/序第 1=Driver1 测试座，MI1/序第 2=Driver2 飞线座。  
- 顶栏卡片式磁盘选择；读取设备页摘要徽章与通道说明。

**涉及位置**  
- `app/main.py`、`app/ui/app.qss`、`tools/prepare_emmc_u3_icon.py`、`assets/emmc_u3_plus.png`  
- `docs/GL3224_INTEGRATION.md`、RC-2026-08-08-05、`CHANGELOG`「未发布」

---

## 2026-08-08 — EMMC U3 PLUS 默认内置 + 生产分发

**背景**  
U3 完整包体积小（约 1.2MB），应默认打进绿色版/Setup 以便离线使用；同时保留清单更新。MiPi 仍仅按需。

**当前结果**  
- spec/build 恢复打入 `extend/GL3224…`；探测：用户 addons → vendor → BUNDLE extend → 开发 extend。  
- 内置完整包菜单显示「已就绪」；清单更高 version 可更新。  
- 生产：`UAVRC_ADDONS_*` + `/var/www/uavrc/landingpage/addons`；manifest 已发布 `gl3224_upgrade@1.0`、`mipi_tester_plus@20250707`；download_url 匿名 200。

**涉及位置**  
- `packaging/uavrc_desktop.spec`、`build_windows.ps1`、`app/main.py`、`app/desktop_addons.py`  
- `docs/DESKTOP_ADDONS.md`、`GL3224_INTEGRATION.md`、RC-2026-08-08-04、`CHANGELOG`「未发布」

---

## 2026-08-08 — EMMC U3 PLUS（原 GL3224）改版与清单通道

**背景**  
读卡器固件升级需清单分发通道；产品展示名改为 EMMC U3 PLUS；主路径打开厂商工具。

**当前结果**  
- addon `gl3224_upgrade` + stub；bridge 支持 `UAVRC_GL3224_VENDOR_ROOT`。  
- 对话框三页签（状态/固件/升级）蓝白灰；下载/卸载；菜单文案 EMMC U3 PLUS。  
- 自研 ustor 刷写仍在高级区。打包策略见上条（默认内置）。

**涉及位置**  
- `app/main.py`、`app/addons_stub/gl3224_upgrade/`、`tools/gl3224_bridge_x86.py`  
- `docs/DESKTOP_ADDONS.md`、`GL3224_INTEGRATION.md`、RC-2026-08-08-03

---

## 2026-08-08 — 桌面拓展按需下载 + MiPi 样板

**背景**  
体积大的第三方完整工具包不宜打进主安装包；需管理端上传到现有静态站、桌面无鉴权按需下载并校验。

**当前结果**  
- zip 规范 + `tools/pack_desktop_addon.py`；API `GET /addons/manifest`、超管 upload/status；KV `desktop_addons`；管理页「桌面拓展」。  
- 桌面：`app/desktop_addons.py` 下载/sha256/解压；`addons_stub` 检测桩；**MiPi 仅按需**；U3 见「默认内置」条。  
- Setup 不再携带完整 MiPi；onefile 打 MiPi stub（+ U3 完整包，见 RC-04）。

**涉及位置**  
- `backend/api/app/desktop_addons.py`、`app/desktop_addons.py`、`app/addons_stub/`、`admin.html`、`installer.iss`、`packaging/uavrc_desktop.spec`  
- `docs/DESKTOP_ADDONS.md`、`MIPI_TESTER_ADDON.md`、RC-2026-08-08-02、`CHANGELOG`「未发布」

---

## 2026-08-08 — MiPiTester Plus 可选拓展（过渡期外启）

**背景**  
代理商授权可自研；原厂工具版本多、BUG 多且无 SDK。需先以可选拓展接入官方工具，并预留宿主文件入口；自有协议/UI 另立项。

**当前结果**  
- 资源落盘 `extend/MiPiTester Plus/`（包标签 `20250707`）；探测用户 addons / vendor / extend / 自定义路径。  
- 设置可配 `paths/mipi_io_dir`；对话框三页签；复制路径、多文件导入；官方 ico + 红点缀。  
- 菜单文案带驱动/硬件状态（约 10s 刷新）；启动 CWD=工作区 + 目录联接。  
- 完整包分发改为按需下载（见上条）。

**涉及位置**  
- `app/main.py`、`assets/mipi_tester.ico`、`extend/MiPiTester Plus/`  
- `docs/MIPI_TESTER_ADDON.md`、`REQUIREMENTS_CHANGES` RC-2026-08-08-01、`CHANGELOG`「未发布」

---

## 2026-08-07 — 登录验证码态 / 零容量警示 / 商店图标 / 添加应用表单

**背景**  
发送验证码可连点；磁盘容量 0 仍显示绿色「已连接」易误以为可读写；商店应用无图标同步；「添加本地应用」字段限制不清晰且「浏览」按钮风格突兀。

**当前结果**  
- 验证码发送成功后按钮 60s 倒计时禁用。  
- 容量 `size_bytes<=0`：顶栏黄态「已连接 · 无容量」，分析/分区/全盘读写禁用（仍可读取设备信息）。  
- 商店 `icon_url`：管理后台可配，manifest 下发；桌面缓存至 `config/web_app_icons/`，安装/列表展示。  
- 添加本地应用：限制说明 + ghost 圆角浏览按钮；本地图标复制进缓存。

**涉及位置**  
- `app/main.py`、`app/ui/icons.py`、`app/web_platform/app_management.py`、`README.md`  
- `backend/api/app/main.py`（`AdminStoreAppUpsertReq.icon_url`）、`static/admin.html`  
- `docs/REQUIREMENTS_CHANGES.md`（RC-2026-08-07-01）、`CHANGELOG`「未发布」  
- `API_CONTRACT` §0.2、`ADMIN_SUPPORT` §5、`QA_ACCEPTANCE`、`DEV_INTEGRATION`

---

## 2026-08-06 — 生产联调修复：支付回调 / 商店持久化 / 管理页

**背景**  
会员支付与商店上线联调中发现：支付宝能付款但桌面不刷新；发版/重启后商店清单丢失；管理页保存支付配置偶发 JS null。

**当前结果**  
- 根因：缺 `python-multipart` → `POST /payments/alipay/notify` **500**；商店仅内存；永久版输入框 id 误为 `planLifeen`。  
- 修复：`requirements.txt` + notify 解析兜底（API **1.3.2**）；`store_apps` / `store_allowlist` 写入 RDS `app_kv_config`；`planLifeFen` + 空值安全读写。  
- 文档：`PAYMENT_MERCHANT_APPLY` §7、`README_DEPLOY` §4.3/§9、`ADMIN_SUPPORT`、`OPS_RELEASE`、`DEPLOY_TARGETS`、`DB_SCHEMA` §10。

**涉及位置**  
- `backend/api/requirements.txt`、`main.py`（alipay_notify / store KV）、`static/admin.html`  
- `tools/restore_store_kv_server.py`  
- 上述运维/客服/schema 文档

---

## 2026-08-06 — 会员订阅 / Native 支付 / 设备锁定

**背景**  
需要自助会员（周/月/年/永久）与支付宝/微信扫码支付；四档设备上限 1/3/3/5；首注赠周会员；设备可锁定以防被顶。

**当前结果**  
- 套餐与订单、MOCK/真实 Native 支付、回调幂等发货接到现有 `_grant_license_to_user`。  
- 设备列表/锁定/终止 API；满员顶替未锁定设备。  
- 桌面授权中心：开通/续费页、支付二维码轮询、设备管理。  
- 管理后台：支付配置、套餐改价、订单列表与标记已支付。  
- RDS 新表：`membership_orders`、`app_kv_config`（部署后需 `apply_rds_schema_server.py`）。

**涉及位置**  
- `backend/api/app/membership_core.py`、`main.py`、`rds_core.py`、`sql/schema_rds.sql`、`static/admin.html`  
- `backend/deploy/.env.example`、`README_DEPLOY.md`（§4.3/§4.4/§7.4）、`DEPLOY_TARGETS.md`  
- `backend/docs/API_CONTRACT.md`、`guides/OPS_RELEASE.md` / `QA_ACCEPTANCE.md` / `ADMIN_SUPPORT.md` / `DEV_INTEGRATION.md`  
- `app/main.py`（授权中心）  
- `docs/REQUIREMENTS_CHANGES.md`（RC-2026-08-06-01）、`docs/RELEASE_PROCESS.md`

---

## 2026-08-05 — WebView 导航白名单改为后台配置

**背景**  
商店上架新域名/路径后，桌面端本地 `web_allowlist.json` 未更新会导致安装/导航被拒，运维不便。

**当前结果**  
- 后台维护 `_STORE_ALLOWLIST`；上架应用时按 `entry_url` 自动写入。  
- `GET /store/manifest` 增加 `allowlist.entries`；另提供 `GET /store/allowlist`。  
- 管理后台商店卡片可增删显式白名单。  
- 桌面「同步商店」写入 `config/web_allowlist.json` 并重载（与内置 merge）。

**涉及位置**  
- `backend/api/app/main.py`、`backend/api/app/static/admin.html`  
- `app/web_platform/app_management.py`、`allowlist.py`、`README.md`  
- `docs/WEB_HOST_BRIDGE_SDK.md`、`docs/REQUIREMENTS_CHANGES.md`（RC-2026-08-05-02）  
- 部署/运维：`backend/deploy/README_DEPLOY.md` §7.3、`backend/docs/guides/ADMIN_SUPPORT.md` §5、`API_CONTRACT.md` §0.2、`OPS_RELEASE.md`、`QA_ACCEPTANCE.md`、`docs/RELEASE_PROCESS.md`

---

## 2026-08-04 — 网页应用默认同装取消 + Host Bridge SDK 文档

**背景**  
内置 `web_apps.json` 预装导致未同步商店也显示应用；网页开发者缺少完整桥接契约文档。

**当前结果**  
- `app/web_platform/data/web_apps.json`：`apps` 置空；同步商店后用户安装才出现在已安装列表。  
- 权威开发文档：`docs/WEB_HOST_BRIDGE_SDK.md`（全量接口、JSON 示例、错误码、CameraPro 业务流）。  
- SDK JSDoc：`app/web_platform/static/uavrc_host_sdk.js`；`app/web_platform/README.md` 指向 SDK 文档。

**涉及位置**  
- `app/web_platform/data/web_apps.json`、`app_management.py`（空态文案）  
- `docs/WEB_HOST_BRIDGE_SDK.md`、`docs/WEB_SSO_TASKS.md`  
- `app/web_platform/static/uavrc_host_sdk.js`、`app/web_platform/README.md`

---

## 2026-08-04 — 桌面端视觉细节修正 + 需求变更台账

**背景**  
轻量极简重设计落地后，菜单阴影白边、连接态按钮感、导航图标辨识度与折叠居中等问题需修正；并建立可维护的需求变更文档。

**当前结果**  
- 菜单：玻璃毛边半透明弹出（去系统硬阴影板）。  
- 连接态：SVG 设备状态图标 + 文字。  
- 导航：深色 SVG + 选中蓝强调；折叠宽度动画；收起后图标居中。  
- 新增：`docs/REQUIREMENTS_CHANGES.md`（RC-2026-08-04-01 / 02 / 03 / 04，RC-2026-08-05-01 / 02 / 03）。

**涉及位置**  
- `app/ui/app.qss`、`app/ui/icons.py`、`app/main.py`  
- 文档：`docs/REQUIREMENTS_CHANGES.md`

---

## 2026-04-10 — 网页应用平台与自动登录任务清单

**背景**  
桌面端已引入「应用管理」与内嵌网页能力（白名单 + QWebChannel），并实现网页登录信息与宿主授权账号关联存储接口。为后续分阶段推进联调与安全增强，新增专门任务清单。

**当前结果**  
- 已新增任务文档：`docs/WEB_SSO_TASKS.md`。  
- 清单覆盖：  
  - 阶段 A：本地绑定自动登录联调（`saveLinkedLogin/getLinkedLogin/clearLinkedLogin`）  
  - 阶段 B：本地存储安全加固（最小化、加密、过期）  
  - 阶段 C：SSO Ticket 替代方案（后端换票 + 网页票据登录 + 灰度迁移）  
  - 发布前检查项（白名单、UI、性能、打包、文档一致性）

**涉及位置**  
- 文档：`docs/WEB_SSO_TASKS.md`  
- 相关实现：`app/web_platform/*`、`app/main.py`

---

## 2026-08-07 — 桥接自动登录晚重试（阶段 A）

**背景**  
CameraSN 等网页已调用 `saveLinkedLogin`/`getLinkedLogin`，但关闭再开时常因 QWebChannel 晚于 `DOMContentLoaded` 而错过自动登录，界面却显示「已保存本机登录凭证」。

**当前结果**  
- 新增并注入 `app/web_platform/static/uavrc_host_auth.js`：宿主就绪后晚重试；CameraSN 路径可一点「使用本机宿主凭证登录（桥接）」。  
- 更新 `docs/WEB_SSO_TASKS.md`、`docs/WEB_HOST_BRIDGE_SDK.md`、`app/web_platform/README.md`。

**涉及位置**  
- `app/web_platform/static/uavrc_host_auth.js`  
- `app/web_platform/app_management.py`  
- `docs/WEB_SSO_TASKS.md`

---

## 2026-03-28 — 一键升版与 SSH 部署后端

**需求**  
开发完成后自动递增版本，并将后端更新到服务器。

**实现**  
- 脚本：`tools/release_and_deploy.py`（默认 `patch` 升版；`--deploy` 时 tar + scp + ssh `docker compose build/up api`；`--deploy-only` 仅重传不重升版）。  
- 后端 `GET /health` 增加 `api_version`（来自 `backend/api/VERSION`，随脚本与桌面 `APP_VERSION` 同步递增）。  
- 流程说明：`docs/RELEASE_PROCESS.md`；部署用环境变量示例：`backend/deploy/release.env.example`。  
- **注意**：部署必须在已配置 SSH 免密的本机执行；自动化环境无私钥时无法替用户完成上线，请用 `python tools/test_admin_release.py https://域名/api` 验收。
- **auto**：`--deploy-only --auto`（或 `UAVRC_DEPLOY_MODE=auto`）在 SSH 上探测 `docker`/`systemd` 与代码父目录，避免人工猜路径。
- **生产路径**：`uavrc.uosun.cn` 上 systemd 工作目录为 `/opt/emmc-ufs-tool/api`；自动探测曾因 `FragmentPath` 含换行误判为 `/opt/uavrc`，已在脚本中 trim 后再判断。私钥通过 `backend/aliyun/uavrc-uosun-aliyun.pem` 或 `UAVRC_DEPLOY_IDENTITY` 传入 `ssh -i`。

---

## 2026-03-28 — 联网客户端策略后端可配置

**需求**  
将桌面端「定时校验间隔」「离线宽限期」改为由服务端配置下发，避免仅改客户端才能调整策略。

**实现**  
- 后端环境变量：`CLIENT_SESSION_POLL_INTERVAL_SEC`（默认 900）、`CLIENT_OFFLINE_GRACE_SEC`（默认 `259200`，即 3 天）。  
- 公开接口：`GET /config/client`（无需 Bearer），返回裁剪后的 `session_poll_interval_sec`、`offline_grace_sec`。  
- 桌面端启动约 200ms 后请求该接口，更新 `QTimer` 间隔与启动门控使用的宽限期；在「登录/授权」对话框同步后端地址后也会重新拉取。  
- 拉取失败时沿用客户端内置默认值（与上述默认一致）。

**文档 / 配置**  
- `backend/docs/API_CONTRACT.md` §0  
- `backend/deploy/.env.example`  

---

## 2026-03-28 — 设备数、账号封禁、离线滥用（首轮闭环）

**问题 / 需求**  
1. 用户邮箱验证码登录后，管理端「已绑设备数」不增加。  
2. 账号封禁后，旧 access token 仍在有效期内时，桌面端刷新授权仍能通过。  
3. 联网版需定时向服务端校验；长期断网后再打开应用时，若仍离线应使本地登录失效，若已联网则向服务端校验，有效则保持登录。

**实现要点**  
- **设备数**：`POST /auth/verify-code` 在用户已有 license 时写入/更新 `devices[device_fingerprint]`，并校验 `max_devices`（`LIC_003`）；`POST /auth/refresh` 在可能时补登记或更新 `last_seen_at`。  
- **封禁**：`_require_access_payload` 解码 access JWT 后查 `_USERS`，`banned` → `403 AUTH_008`；`GET /licenses/current`、在线/离线激活、撤销设备等均走该入口；`refresh` 在换发前同样查封禁。  
- **桌面联网策略**：本地 `auth/last_online_ok_at`；定时请求 `GET /licenses/current`；超过宽限期启动时若网络错误（`NETWORK:`）则清登录；`AUTH_008` 清登录并提示；`AUTH_006` 尝试 refresh 后重试。

**主要代码**  
- 后端：`backend/api/app/main.py`（`_require_access_payload`、`verify_code`、`refresh`、license 相关路由）  
- 桌面：`app/main.py`（`_poll_online_session`、`_startup_revalidate_session`、`_handle_license_http_error`、`_refresh_client_config_from_backend`）

---

## 维护说明

- 新增与「登录 / 授权 / 设备 / 客户端策略」相关的需求或缺陷修复，请在本文件顶部追加一节（日期 + 需求 + 实现 + 路径）。  
- 用户可见的版本说明、发版记录请同步更新 `docs/CHANGELOG.md`。  
- API 形状变更请同步 `backend/docs/API_CONTRACT.md`（及必要时 `backend/docs/STATE_MACHINE.md`）。
