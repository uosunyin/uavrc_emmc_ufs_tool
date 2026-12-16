# 更新日志

## 未发布

### 桌面 — 吸收主线 1d7e29c（聊天 / 好友 / 云同步 UI）并发布 1.2.29
- 继续逐文件摘补丁，**未**整包 `merge origin/main`。整取主线版本：`app/cloud_sync/{client,vault_manager}.py`、`app/disk_backend/windows.py`、`app/ui/{chat_components,chat_share,icons,messages_page,save_target}.py`，以及 `tools/{verify_chat_realtime,verify_friends_share,verify_device_gpt_autoselect}.py` 与新增的 `verify_{avatar_persist,disconnect_best_effort,nav_dots,quiet_shutdown}.py`。
- `app/main.py` 以主线 `1d7e29c` 为基底重放 22 个 Mac 独有 hunk（20 个自动落盘）。手工补回两处：文件头 `UAVRC_DISK_HELPER` 早退，以及 **`attach_bubble_filter` 的导入**。
- **启动修复（上次同款坑）**：`attach_bubble_filter` 在 `main()` 里被调用，但 `from ui.tooltips import ...` 那行没带上它。`compileall` 抓不到这种运行时才解析的名字，冻结包启动即 `NameError`。已改为多行导入并补上该符号。
- 三方合并：`app/file_graph/web/graph.js`（含主线修掉的「注释吞掉 `var form = ...`」bug）、`app/ui/app.qss`、`app/ui/friends_page.py`，均干净应用。
- 版本对齐主线 **1.2.29**。
- 校验：两个解释器 `compileall`、全部 `ui.*` 与 `chat.*` 模块导入、`smoke_main_window`、`check_macos_helper_bundle`、`verify_device_gpt_autoselect`（61）、`verify_disconnect_best_effort`（19）、`verify_quiet_shutdown`（10）、`verify_task_queue`、`verify_notify_alerts`（31）、`verify_sse_auth`（9）、`verify_ui_responsiveness`（30）通过；`verify_nav_dots`（16/16）与 `verify_avatar_persist`（6/6）在注入 `PYTHONPATH` 后通过。
- **脚本自身缺陷（主线同样存在，非本轮回归）**：`tools/verify_nav_dots.py` 与 `tools/verify_avatar_persist.py` 硬编码了 Windows 开发路径 `ROOT = r"e:\BD课件\EMMC.DESIGN"`，在 Mac 上必须外部注入 `PYTHONPATH` 才能跑。`verify_chat_realtime`（6 项）与 `verify_friends_share`（5 项）的失败项全部只读 `backend/api/app/main.py`，本分支按策略不移植后台。
- **Legacy 崩溃排查结论（既有问题）**：在 macOS 15 上 Legacy 包启动即 SIGSEGV。已定位到根因范围——**只有后台 QThread 与 Qt 事件循环同时活跃时才崩**：把所有后台作业禁用后进程稳定存活 32 秒以上；保留后台线程时，崩溃点在不同轮次分别落在 `_probe_inserted_disks_gpt` 的盘符解析、`_run_gpt_tool_inline` 的 import、`run_gpt_list` 的 `makedirs`，栈顶固定在 `PySide::GlobalReceiverV2::qt_metacall`（主线程投递事件给 Python 对象）。最小复现（单纯 QThread + Worker、单纯 QMessageBox、单纯跨线程信号）均不崩，说明是 PySide6 6.5.3 在 macOS 15 上的线程/信号生命周期缺陷，而非某处业务逻辑错误。真正的修法是把 Legacy 的后台任务整体改成非 QThread 模型，风险高，本轮不做；Legacy 的目标系统是 macOS 11–12，本机是 15，属目标外环境。已保留的缓解：`_probe_inserted_disks_gpt` 在 Legacy SKU 下跳过。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §8。
- **分发（Git 产物，ad-hoc 内部测试，未公证）**：
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.29_macos_x86_64.dmg`（232 MB）SHA-256 `885f13591ac2a276c8858e68874772da3626b754276d9d1a977993bbf444491e`
  - `dist/macos11/v1.2.29/UAVRC_EMMC_UFS_Tool_v1.2.29_macos11_x86_64.dmg`（191 MB）SHA-256 `8b7fa45944849c063180ac9c1a861047bc4e608a2f16948bfd72ca6d5eb127ca`
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.29_macos_arm64.dmg`（226 MB，GitHub Actions [run 49792311949](https://github.com/uosunyin/uavrc_emmc_ufs_tool/actions/runs/49792311949)）SHA-256 `ac72f3adc9ed66197ce069d25bbfcc1f7403a3b2f2348a2b01a4e6246131c2d7`

### 桌面 — 吸收主线 91e779d（聊天 / 分享 UI、好友在线状态）
- 承接上一轮的逐文件摘补丁流程，**未**整包 `merge origin/main`：主线 `91e779d` 的新增模块 `app/chat/*`（`local_store` / `history_service` / `send_service`）、`app/ui/{chat_view,cloud_picker,peer_status,qt_dispatch,save_target,my_shares,chat_share}.py`，以及大改的好友页、消息页、聊天组件、通知、SSE 客户端、`msg_api`、图标与主题样式进入 `macos`。
- `app/main.py` 以主线为基底逐 hunk 重放 Mac 独有改动（20 个 hunk，19 个自动应用、1 个手工补回 helper 早退），重放后再跑符号审计确认 `UAVRC_DISK_HELPER` 早退、`ui.busy_cursor` 闸门、`macos_webengine` 环境准备、`_is_gpt_tool_cmd` 内联路由、`stable-legacy` 通道全部在位。
- 三方合并保持 Mac 侧措辞：`app/file_graph/{page.py,web/graph.js}`、`app/ui/app.qss`、`config/ui_tooltips.json`（吸收主线新增的提示音/闪烁/托盘三条提示）。
- `packaging/uavrc_desktop_macos.spec` 的 `hiddenimports` 加入 `chat.*` 与 `ui.{chat_share,chat_view,cloud_picker,my_shares,peer_status,qt_dispatch,save_target}`。
- `assets/sounds/*.wav` 由 `tools/make_notify_sounds.py` 生成后入库（spec 收集仓库根 `assets/`）。
- 校验：两个解释器的 `compileall`、新模块导入测试（3.12 与 3.11）、`smoke_main_window`、`check_macos_helper_bundle`、`verify_ui_responsiveness`、`verify_task_queue`、`verify_notify_alerts`、`verify_sse_auth` 通过。`verify_chat_realtime`（6 项）、`verify_friends_share`（4 项）与 `verify_friend_notifications` / `check_share_links` 的失败项只读 `backend/` 源码或依赖 fastapi；本分支按策略不移植后台，主线同一提交上这些脚本的通过与否取决于后台代码，不是本轮 Mac 回归。
- **已知问题（既有，非本轮引入）**：Legacy 包（PySide6 6.5.3）在 macOS 15 上启动即 SIGSEGV，`dist/macos11/v1.2.25` 正常、`v1.2.27` 起崩溃，崩溃栈落在后台 `Worker.run` 线程与 Qt 事件循环交互处（热插拔 GPT 自检、gpt_tool 内联 import 等多处）。已在 `_probe_inserted_disks_gpt` 加 Legacy SKU 跳过，但其余崩溃点仍需后续在 macOS 11/12 真机排查。Legacy 通道按 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.4 本就只承诺修阻断缺陷、不与主线同频。
- **分发（Git 产物，ad-hoc 内部测试，未公证）**：
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.28_macos_x86_64.dmg`（232 MB）SHA-256 `169c82d399ab0a3c4bc6328e9066652a6221321d5aab7e2721cb175e7ae95a6c`
  - `dist/macos11/v1.2.28/UAVRC_EMMC_UFS_Tool_v1.2.28_macos11_x86_64.dmg`（192 MB）SHA-256 `2a4d9af808d548f448cfee1f6e7962d11de42af7e03f29301d9c61c32ceaf21a`
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.28_macos_arm64.dmg`（221 MB，GitHub Actions [run 49467549230](https://github.com/uosunyin/uavrc_emmc_ufs_tool/actions/runs/49467549230)）SHA-256 `1cc8ed6936a1f871243671c8261ccdb2ad02290c99c807240daaf07433981f61`

### 桌面 — 吸收主线 v1.2.27 功能（好友 / 消息 / 通知 / SSE / GPT 探测）
- 按 [`MAC_CLIENT.md`](MAC_CLIENT.md) §10 白名单逐文件摘补丁，**未**整包 `merge origin/main`：主线 `3eb7d2c` 的好友页、消息页、聊天组件、通知、SSE 客户端、`msg_api`、`gpt_probe`、`worker`、文件图谱与主题样式进入 `macos`。
- 手工三方合并保持 Mac 专属接线：`UAVRC_DISK_HELPER` 早退（在 Qt 初始化前）、`ui.busy_cursor` 闸门、`macos_webengine` 环境准备、`stable-legacy` 通道、DMG 拖拽安装指引、工作区根目录迁移。
- **回归修复**：`_exec_cmd_with_progress` 在 darwin 上把所有命令都送进 gpt_tool 内联路径，导致非 gpt 命令退出码与输出丢失；改为仅 `gpt_tool.py` 调用走内联（`_is_gpt_tool_cmd`）。
- **启动修复**：`main()` 调用 `attach_bubble_filter` 但未导入，冻结包启动即 `NameError`；补导入。同时给 `ui/friends_page.py` 补 `import os`（发送文件路径会 `NameError`）。
- `packaging/uavrc_desktop_macos.spec` 的 `hiddenimports` 加入 `ui.*` 新页面、`gpt_probe`、`worker`；`assets/sounds/` 提示音入库。
- 校验：`compileall`（3.12 与 3.11）、`smoke_main_window`、`verify_task_queue`、`verify_notify_alerts`、`verify_sse_auth`、`verify_friends_share`、`verify_session_expiry`、`verify_hex_search_meter`、`verify_hex_aligned_read`、`verify_action_bar_i18n` 通过；`verify_hex_layout` / `verify_hex_results` / `verify_nav_icons` 在主线同一提交上也失败（脚本自身问题，非本轮回归）。
- **分发（Git 产物，ad-hoc 内部测试，未公证）**：
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.27_macos_x86_64.dmg`（228 MB）SHA-256 `36962573a34c91c842b0d127c7dc5d5d43274146636a5564bcfe790850603c04`
  - `dist/macos11/v1.2.27/UAVRC_EMMC_UFS_Tool_v1.2.27_macos11_x86_64.dmg`（189 MB）SHA-256 `66fc4f7f7a71ae1ef11728726a971037e5653d509b1c6c1c6afd9612a40d45f5`
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.27_macos_arm64.dmg`（222 MB，GitHub Actions [run 49341001719](https://github.com/uosunyin/uavrc_emmc_ufs_tool/actions/runs/49341001719)）SHA-256 `288ab8dacdaf4ab7e3f32a391fe545d5b36b0d14ecf8358f56a301c399697d53`

### 桌面 — macOS 15 分析 GPT 报 Operation not permitted
- 1.2.26 在 Sequoia 上点「分析」不再闪退，但 helper 已是 root 仍 `PermissionError: [Errno 1] Operation not permitted: '/dev/rdiskN'`。本机读卡器 `disk2s23` 以 **FSKit** 挂在 `/Volumes/Untitled`。
- POSIX Errno 13 走管理员 helper；**Errno 1** 是卷仍挂载时整盘 rdisk 被拒（不是缺密码）。helper 在 `gpt_tool` 前 `diskutil unmountDisk`（失败再 force）；`gpt_tool` 再试 `/dev/diskN`，必要时 `authopen`。
- 仍失败时提示推出卷或授予「完全磁盘访问」后重开应用。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §4 / §8。RC-2026-11-20-02。版本 **1.2.27**。

### 桌面 — macOS 15 点按钮闪退（WaitCursor）
- 诊断报告 `UAVRC EMMC UFS Tool-2026-11-20-212819.ips`（另两份同时段同类）：`QPushButton` 松开 → `QApplication.setOverrideCursor(WaitCursor)` → `QImage::toCGImage` → `CGImageCreate` / `verify_image_parameters` **SIGSEGV**。
- 根因：Qt 自带等待光标位图在 **macOS 15 Sequoia** 上颜色空间/参数被 CoreGraphics 拒绝。分区分析、镜像分析、云上传、U3 探测等点按钮即退。
- 启动后安装 `ui.busy_cursor` 闸门：darwin 上把 Wait/Busy 换成系统 `ArrowCursor`（NSCursor）。自绘 pixmap 同样会走 `CGImageCreate` 并崩溃。分析期间按钮仍会禁用。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §8。RC-2026-11-20-01。

### 工程 — GitHub 镜像清史（桌面精简树）
- GitHub `uosunyin/uavrc_emmc_ufs_tool` 以孤儿提交覆盖 `macos` 历史；树中不含 `backend/`、`dash/`、`landingpage/` 及大文件。阿里云 `origin` 不改写。日常仍 `export_github_macos.sh` clone + rsync，禁止整仓 push。见 [`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)。

### 工程 — Mac 过渡分支 + SKU 策略
- 文档约定：日常在 `macos` 开发；13+ 双包与 11–12 Legacy 为同一源码三套 SKU，不为系统版本开 Git 分支；`git fetch` 后按清单手工吸收主线跨平台能力；择机文件级合回 `main`。详见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §10。RC-2026-08-27-01。

### 工程 — GitHub arm64 CI 与双远端
- Intel 无 M 系列 Mac 时，经镜像 `git@github.com:uosunyin/uavrc_emmc_ufs_tool.git`（remote `github`）在 `macos-14` runner 打 `*_macos_arm64.dmg`。独立操作文档：[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)。
- 因历史含 >100MB 二进制，GitHub 须精简 rsync 导出（`tools/export_github_macos.sh`），不能整仓 `git push github`；日常开发仍 `git push origin macos`（阿里云）。
- `build_macos.sh` 清理 `dist/` 时保留 `dist/macos11/` **与全部已有主线 DMG**（含同架构旧版本与对端架构）。
- **`macos` 分支入库 Mac DMG**：`.gitignore` 例外跟踪 `dist/*_macos_*.dmg` 与 `dist/macos11/v*/*.dmg`；**Git LFS**（Codeup 单文件 200MB 限制）；arm64 用 `UAVRC_GITHUB_RUN_ID` + `tools/fetch_macos_arm64_dmg.sh` 取回。

---

## v1.2.25 - 2026-09-03
### 桌面 — macOS 打包打开应用商店 / 文件图谱闪退
- 诊断报告 `UAVRC EMMC UFS Tool-2026-09-03-162906.ips`：侧栏点击后 `QWebEngineView.settings()` → `QWebEnginePage` 构造 `QMessageLogger::fatal` / SIGABRT。
- 根因：PyInstaller 把 `QtWebEngineProcess` 与 `*.pak` 收到 `QtWebEngineCore.framework/Versions/Resources/`，而 Qt 只搜 `Versions/A/Helpers` 与 `Versions/A/Resources`（根上 `Helpers` 符号链接悬空）。
- 构建在 codesign 前运行 `tools/repair_macos_webengine_bundle.py`；闸门 `check_macos_helper_bundle.py --app` 校验规范布局；冻结启动仍设置 `QTWEBENGINEPROCESS_PATH` / `QTWEBENGINE_RESOURCES_PATH` 兜底。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.0 / §8。RC-2026-09-03-01。
- **分发（Git 产物）**：三套 **ad-hoc 内部测试** DMG（未公证，Gatekeeper 会拦截）。未同步 OSS / 下载页 / 更新 API。
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.25_macos_x86_64.dmg`（230 MB）SHA-256 `62b3fc635e80e8570cec295045e63dedce8035720db7004e39c614b544b97b05`
  - `dist/UAVRC_EMMC_UFS_Tool_v1.2.25_macos_arm64.dmg`（211 MB，GitHub Actions [run 33738167651](https://github.com/uosunyin/uavrc_emmc_ufs_tool/actions/runs/33738167651)）SHA-256 `f8083a45d3f75c9bf1632476dfd06a2a46b1d9e1a86af602f3306fb89d80fb0e`
  - `dist/macos11/v1.2.25/UAVRC_EMMC_UFS_Tool_v1.2.25_macos11_x86_64.dmg`（190 MB）SHA-256 `fb6fc1954cf72e4ac5ebcf8c8fca55d4f73a9791306561af4b5a72c139aa6df8`

---

## v1.2.24 - 2026-09-02
### 桌面 — macOS 会话级特权 helper（裸盘 Errno 13）
- 真实硬件 `/dev/rdiskN` 属主 `root:operator`，FDA 不能打开。`_run_gpt_tool_inline` 在 darwin 下预判不可读则走 helper；首次 GPT/读/写弹一次管理员密码，本次运行免密。
- `UAVRC_DISK_HELPER=1` 早退必须在 `app/main.py` 顶部（PySide6 / `ensure_runtime_dirs` 之前）。
- 修复提权对话框弹不出、直接报 `syntax error … (-2741)`：AppleScript 字面量不能用 JSON 转义（无 `\uXXXX`），中文提示语必然编译失败。改用 `macos_priv.build_admin_script()`。
- 修复每次磁盘操作都重复要求密码且仍无法识别分区：BSD `nohup` 在 AppleScript 伪终端下报 `can't detach from console`，helper 实际未启动；改用忽略 SIGHUP + 完整重定向。helper 现保持到 GUI 退出，不再因空闲超时重复授权。
- 修复 helper 已成功写出 20 个分区但 GUI 仍报 `rc=1`：`int(rc or 1)` 会把成功返回码 `0` 错改为 `1`，现改为显式解析 `None`。新增 `tools/check_macos_disk_online.py`，复用已安装签名应用作为特权宿主，直接用工作树代码在线读取真实盘，无需每次打包。
- **打包闸门**：`tools/check_macos_helper_bundle.py` 构建前校验三锚点 + spec + AppleScript `osacompile`；构建后对 `.app` 做非 root ping / 拒绝 disk0 冒烟。`build_macos.sh` / `build_macos_legacy.sh` / arm64 CI 调用。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.0。RC-2026-08-31-01。
- 删除独立脚本 `tools/macos_disk_io_helper.py`。GUI 通过 `osascript` 以 `UAVRC_DISK_HELPER=1` 拉起同一可执行文件，入口在 [`app/disk_backend/macos_helper_main.py`](../app/disk_backend/macos_helper_main.py)。
- **分发（Git 产物）**：三套 **ad-hoc 内部测试** DMG（未公证）：`*_macos_x86_64.dmg`、`*_macos_arm64.dmg`（GitHub Actions）、`dist/macos11/v1.2.24/*_macos11_x86_64.dmg`。Gatekeeper 会拦截未公证包。

### 桌面 — 吸收主线工作区切换（未 merge main）
- 手工并入 `origin/main` `a42a5fd` 的工作区根目录、标准子目录布局与可选迁移（同名不覆盖）；保留 `macos` 分支的 `cpu_arch` / `mac_sku` / `stable-legacy`。**未** `merge origin/main`。
- 检查更新：Mac 打开 DMG 并在访达中显示，不再 600ms 退出；文案为「打开磁盘映像」；若 `/Applications` 已有本应用则提示拖入替换后再关窗口。

### 工程 — macos 分支独立维护
- 苹果客户端改在 Git 分支 `macos`（`origin/macos`）上单独维护；主线 `main` 只 fetch 对比，默认不合入。约定见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §10。RC-2026-08-27-01。

### 桌面 — macOS 11 Legacy 独立通道
- 新增仅面向 Intel macOS 11–12 的隔离构建：`requirements-macos11-legacy.txt`（Python 3.11 + PySide6 6.5.3）、`build_macos_legacy.sh`，产物落在 `dist/macos11/v{ver}/`（`.app` + `*_macos11_x86_64.dmg`），与主线 `dist/` 及不同 Legacy 版本互不覆盖。主线 macOS 13+ / PySide6 6.11.1 不变。
- Legacy 远程应用改由系统浏览器打开；文件图谱仍用本地 WebEngine，且禁止本地页访问远程 URL。
- 修复 Legacy（Python 3.11）无法加载应用管理/应用商店：`app_management.py` f-string 含反斜杠导致 SyntaxError；商店「打开」与 Legacy 外链跳转逻辑同步修正。
- 更新通道 `stable-legacy`：11–12 强制该通道且不可切主线；系统升到 13+ 后允许迁移。静态回退 `stable-legacy-macos.json`。
- 宣传站增加「macOS 11–12 Intel」下载项，不推荐给 13+ 或 Apple Silicon。未完成 Intel Big Sur 真机验收前仅标内测。RC-2026-08-18-01。

### 桌面 — 文件图谱首屏按设备懒加载
- 初次进入只查询并绘制设备档案，不读取全量文件、关系、missing 状态或云文件索引，避免大库首屏导致 WebEngine 内存/绘制崩溃。
- 点左侧设备后才加载该设备文件以及副本/备份/提取/修改关系；显式打开「显示未关联」时才请求全量文件。`version.json` 1.0.15。

### 桌面 — 文件图谱呈现副本/备份/提取关系
- 选中设备后，`get_graph` 沿文件间边把副本/备份/提取关系的对端文件纳入，并画出全部可见端点之间的关联。
- 文件间边用错开的曲线（仍为曲线，不是直线），避免叠在「属于」上。`version.json` 1.0.14。

### 桌面 — 全盘读写页 macOS 表单贴右
- macOS Aqua 下 `QFormLayout` 默认居中且字段不拉伸，路径/地址表单缩在卡片右上。改为左对齐并让输入框随卡片变宽。

### 桌面 — 应用管理浏览器操作按钮字号
- 浏览器应用详情操作行（重连 / 忘记登录凭证 / 应用详情 / 升级 / 回滚 / 购买卡密 / 购买记录）改为 `QPushButton`，字号统一 13px。此前 `QToolButton` 在 macOS Aqua 下按字数切 small 字号，两字按钮明显偏小。

### 桌面 — macOS 文件图谱卡顿（保持原有观感）
- 布局静置或超过 8s 预算后暂停 vis-network 求解器，避免 Qt WebEngine 无休止重绘；`physics.enabled` 保持开启，拖动节点仍照常重新布局。
- WebEngine 开启 GPU 2D/WebGL；Mac 启动增加 Chromium `--ignore-gpu-blocklist` / `--enable-gpu-rasterization`（Intel 常被拉黑后走软件光栅，Retina 下更卡）。
- 打包态资源 stamp 轮询由 2.5s 放宽到 30s。
- 布局参数、曲线边与 hover 高亮保持不变：直线边会把副本/备份等多重关联叠成一条。`version.json` 1.0.13。

### 桌面 — 修复 macOS 打包闪退
- 崩溃为 `PySide::typeName` + 应用级 tooltip 过滤器碰到 `QWebEngineUrlRequestJob`（SIGSEGV）。气泡提示改为只挂在普通 QWidget 上；冻结 Mac 启动不再预热 WebEngine；`AA_ShareOpenGLContexts` + `QTWEBENGINE_DISABLE_SANDBOX`；spec 不再 `collect_all(PySide6)`。
- 二次崩溃（启动约 5s，`QObjectWrapper::~QObjectWrapper` 在工作线程）：过滤器不再对 `ChildEvent.child()` 做 PySide 包装，也不再挂到状态栏 / WebEngine 子树。诊断报告 `UAVRC EMMC UFS Tool-2026-08-16-100711.ips`。

### 桌面 — macOS 双包（Apple Silicon + Intel）
- `build_macos.sh` 按主机架构产出 `*_macos_arm64.dmg` 或 `*_macos_x86_64.dmg`；最低系统 13+；入库 `packaging/uavrc_desktop_macos.spec`。
- 检查更新：`GET /desktop/update?platform=macos&arch=arm64|x86_64`；静态 `*-macos.json` 嵌套两架构；旧扁平 `macos` 视为 arm64。
- 宣传站增加 `macos_x86_64`；arm64 可由 GitHub Actions `macos-14` 构建。RC-2026-08-16-01。

### 桌面 — macOS 客户端 P0
- 新增跨平台路径（`app/platform_paths.py`）与磁盘后端（`app/disk_backend/`：Windows PowerShell / macOS diskutil）。
- `gpt_tool` 支持 `--device`；Mac 默认仅列 USB/外置盘，写入前卸载；U3 固件升级与 MiPiTester 标为仅 Windows。
- 打包：`build_macos.sh` + spec → 主机架构 `.app` / DMG；更新 API `platform=macos`；宣传站 Mac DMG 项。
- **唯一维护文档**：[docs/MAC_CLIENT.md](MAC_CLIENT.md)（与 README / 发版 / ADDONS / API 等双向回链）。RC-2026-08-13-02。

### 桌面 — 应用管理默认商店
- 本机无上次主区记忆时，进入应用管理默认打开应用商店；切换浏览器/商店后按账号持久化，之后进入跟随用户操作；换账号无记忆时再默认商店。

### 桌面 — 磁盘扫描优选与分区检测
- 扫描完成后若存在 EMMC U3 PLUS / EMMC ISP PLUS，优先选中这些磁盘，并在其中优先有容量（size>0）的盘。
- 读取设备页在「读取设备信息」旁增加「分区检测」：告知是否识别到 GPT 及分区数量；扫描/换盘后自动检测。

### 文档 — 宣传站同步维护台账
- 新增 `landingpage/MAINTENANCE.md`：标准同步清单、已知坑（L-01…）、每次线上同步台账。
- 已与 `DEPLOY.md`、`README`、`RELEASE_PROCESS` / `RELEASE_CHECKLIST`、`README_DEPLOY` §7.3.1/§10、`OPS_RELEASE`、`ADMIN_SUPPORT` §5.2.1、`DEPLOYMENTS.md`、`legal/README`、`PROJECT_STRUCTURE`、`TRACKING` 互链，避免信息孤岛。

---

## v1.2.23 - 2026-08-12
### 桌面 — 在线更新 / Setup 安装 UX
- **Setup**：检测到客户端运行时用中文文字按钮「自动关闭客户端并安装 / 取消安装」（不再用是/否）；关闭成功后再继续安装。
- **检测排除 Setup 自身**：进程匹配仅 `UAVRC_EMMC_UFS_Tool_v*`，排除 `*_Setup_*`，避免安装程序把自己当成客户端导致无法安装。
- **本地包复用**：`updates/` 下已有且 sha/size 匹配的 Setup 不再重新下载；检查更新时提示「安装包已准备好」。
- **安装确认**：下载完成后双文字按钮；确认安装后启动 Setup 并延迟退出客户端，减少文件占用失败。
- **关闭客户端提示框 UI**：Setup 与客户端安装确认对齐 DESKTOP_UI_SPEC（画布 `#F5F6F8`、顶栏主色条、标题/说明分层；底栏白底 + 蓝主按钮 / 描边次按钮；Setup 约 440×260）。

---

## v1.2.22 - 2026-08-12
### 桌面 — 安装前提示关闭客户端（友好覆盖安装）
- **Inno Setup**（`installer.iss`）：启动时若检测到 `UAVRC_EMMC_UFS_Tool*` 在运行，弹窗提示先关闭再装；可选「自动关闭后继续」或取消。另用 `CloseApplications=yes` 列出占用文件的程序（默认勾选由安装程序关闭）。
- 客户端命名互斥体 `UAVRC_EMMC_UFS_Tool`（与 `AppMutex` 一致），便于识别运行中实例（不强制单开）。

### dash 1.2.10
- 顶栏：环境标签与业务 API 基址垂直对齐（去掉 Space wrap 错位）；侧栏菜单滚动条轨道改为与侧栏同色 `#ECEEF2`。

### API 1.4.13 / dash 1.2.9 — 运营台人员角色
- **RDS**：`admin_staff`（邮箱 / 角色 / 昵称 / 启停）；启动时 `ADMIN_SUPER_EMAILS` upsert 为超管。
- **RBAC**：固定角色 `super` / `ops` / `support` / `design`（口令登录 `readonly`）；JWT 带 `role`/`nickname`/`permissions`；管理写接口按 capability 鉴权。
- **API**：`GET|PATCH /admin/me`；`GET|POST|PATCH /admin/staff`（需 `staff.write`）。
- **dash**：菜单按权限过滤；顶栏角色与改昵称；「人员与角色」页；各页写按钮按 `can(perm)`。

### 桌面 — 礼包卡激活入口
- 应用商店广场顶栏「激活礼包」、侧栏「⋯」菜单「激活礼包卡」：输入独立礼包卡密并激活，成功后按礼包配置在商店点「领取」；账户中心自动识别礼包卡作为兜底保留。

### API — 礼包领取排障
- `vendor_api` 取卡时区分「条目缺失」与「URL/AppKey/Secret 不齐」：后者返回更明确的 `STORE_023` 文案（凭证不完整），避免误判为未配置接口。

### API 1.4.12 / dash 1.2.8
- **卡密列表**：绑定账号列加宽并可显示邮箱/`user_id`；RDS 加载时用列字段补齐 `bind_email`。
- **营销礼包**：SKU 支持 **inventory（领取需有库存）** 与 **vendor_api（走厂商取卡，不扣库存）**；发放前库存警告仅针对库存规格。

### API 1.4.11 / dash 1.2.7 — 营销工具包（礼包卡 + 授权卡捆绑领取）
- **RDS**：`marketing_gift_packs` / `marketing_gift_cards` / `marketing_gift_entitlements`；礼包最多 5 个商店 SKU。
- **管理端**：dash「营销」礼包 CRUD + 礼包卡批量发放；「卡密」批量发放可选礼包、unused 行内绑/解绑。
- **用户端**：激活礼包卡或带礼包授权卡发 pending 权益；`POST …/claim` 按规格供货方式取卡并写 0 元 `store_card_orders`（`channel=gift`，`sc_gf_`）。
- **桌面**：激活提示赠品列表；商店卡片/详情/浏览器顶栏「领取」；成功弹卡密并进购买记录。
- **回归**：`python tools/verify_gift_pack_flow.py` → `GIFT_PACK_FLOW_OK`。


---

## v1.2.21 - 2026-08-12
### 体验
- **主窗口操作日志深色控制台**：任务区 `#taskLogView` 深色底 + 浅色语义着色（成败/警告/进行中）；`append_log` 后强制滚到底，始终显示最新记录。


---

## v1.2.20 - 2026-08-12
### 新增 / 体验
- **品牌启动页（Splash）**：冷启动先显示无边框启动卡（进度条 + 状态文案 + 旋转动画）；`BootPipeline` 在启动页期间完成环境轻检、WebEngine 预热、磁盘扫描、工具状态与客户端配置拉取；全部就绪且最短展示约 0.9s 后再 `show` 主窗口，减轻「主界面先出来再闪一下」。
- 完整发布自检、静默检查更新、会话重校验仍放在主界面出现之后，避免启动页被网络长时间卡住；配置拉取失败不阻断进入。

### 体验
- **EMMC U3 PLUS 厂商升级**：拓展包资源就绪后「开始升级（厂商工具）」即可点击，**不必等待**检测/预检通过；检测与预检仅作状态参考。自研 ustor 刷写仍要求预检通过。

### 修复
- **EMMC U3 PLUS 探测/预检卡 UI**：`gl3224-detect` / `gl3224-preflight` 与升级后复检改为后台线程执行（经 `_run_in_thread` 回主线程更新 UI），避免打包后 PowerShell/x86 运行时启动时整窗假死；onedir 下可写安装目录不再为打开对话框整包复制厂商工具。
- 后台线程回调：`_run_in_thread` 改为经主线程 QObject Slot 回传（PySide6 对裸函数 QueuedConnection 不可靠），修复「一直扫描中」及依赖该路径的异步任务。
- 应用管理 / 文件图谱：启动后预热创建 WebEngine 页（不激活），点击导航只做 `setCurrentWidget`，避免点击瞬间初始化 Chromium / 换栈造成闪一下。

### 桌面 — 硬件自动检测进设置
- **设置 → 首选项**：新增「MiPi 后台自动检测」「EMMC U3 PLUS 后台自动检测」（默认关闭，降低低配机后台 PowerShell/PnP 开销）。
- 关闭后台轮询**不阻止**手动检测：打开「工具」菜单会一次性刷新状态；MiPi/U3 对话框内原有刷新仍可用。
- 磁盘通道识别仍依赖顶部「扫描」。

### API 1.4.11 — 卡密云空间配额修复

- **`GET /user/cloud/quota`**：已绑定桌面授权卡密（`license_cards.status=bound`）的用户，即使 license 的 `source` 仍为 `register_gift` 或体验会员已过期，仍按卡密默认 **20GB** 计配额（与会员档位取较大值）。
- **登录体验会员**：已有卡密授权或已绑定卡密的账号不再领取 `register_gift`，避免覆盖卡密权益。
- **运维**：历史数据回填脚本 `tools/backfill_card_cloud_quota_server.py`（`--dry-run` 预览）；执行后须 `systemctl restart emmc-ufs-api`。见 `README_DEPLOY.md` §4.3.1。


---

## v1.2.19 - 2026-08-12
### 修复 / 性能
- **打包改为 onedir**：安装版安装整个应用目录，不再嵌套 onefile（避免每次启动解压到 `%TEMP%\_MEI*`）；绿色版改为目录 zip（`*_portable.zip`）。可选 `UAVRC_ONEFILE=1` 打旧单文件。
- **设备在线轮询轻量化**：闲置轮询用后台 `Get-Disk -Number`，不再每 5s 在 UI 线程跑完整 `scan_disks()`；窗口失焦暂停；间隔约 15–30s。
- **启动去峰**：磁盘扫描 / 发布自检 / 拉取 client config / 会话重校验进后台线程。
- **WebEngine 懒加载**：首次进入「应用管理」「文件图谱」才创建 `QWebEngineView`，降低冷启动内存与 IO。
- **客服提示**：卡顿优先建议安装版 + 本机 SSD，并排除杀毒对 TEMP/安装目录的实时扫描。

---

## v1.2.18 - 2026-08-12
### 新增 / 功能
- **应用管理顶栏更新记录精简**：浏览器区只显示最新一条 notes；「应用详情」按钮可查阅完整更新记录；详情弹窗发版列表不再展示下载网址。
- **第三方发版拉取 HMAC（API 1.4.10 / dash 1.2.6）**：应用级 `releases_url` + `app_key`/`secret`；`POST …/releases/probe|sync` 按 version merge；沙箱 `/vendor/sandbox/releases`。契约见 `WEB_STORE_VENDOR_API` §5；dash 编辑区「测试拉取 / 同步发版」。
- **商店应用发版记录（API 1.4.9 / dash 1.2.5）**：`store_apps.releases[]`；公开截断 20；桌面详情/升级 notes；history 快照。手工材料备选见 `WEB_HOST_BRIDGE_SDK` §1.4。


---

## v1.2.17 - 2026-08-11
### 新增 / 功能
- **商店广场交互打磨**：搜索 SVG 改 `QLineEdit.addAction(LeadingPosition)` 垂直居中；分类 Tab 选中改为黑边黑字；已装卡/「打开」仅在切换**其他**应用时回浏览器，点当前已选中应用则留在商店。
- **商店/热门背景分层**：广场列表画布 `#F5F6F8` + 商店卡白底（按钮仍 `primaryBtn`/`ghostBtn`）；热门行灰底 `#F3F4F6`。滚动区改用 palette 铺底，避免父级 `setStyleSheet` 切断子控件 app.qss（否则主按钮变浅描边、热门灰底失效）。
- **应用商店交互与视觉打磨**：主区广场已装卡片/「打开」可靠切回浏览器（忽略 app_id 大小写、同行已选中也强制刷新）；`QScrollArea` host 防 Windows `#F0F0F0`；搜索框 SVG 放大镜。
- **应用商店按钮风格对齐登录框**：商店/侧栏/购买弹窗统一 `primaryBtn`/`ghostBtn`/`dangerBtn`（圆角 10、蓝主色/灰描边/红危险），补齐 hover/pressed；已安装卡片点击切到浏览器页。
- **应用管理布局（侧栏切换/热门 + 商店进主区）**：完整商店广场迁到主区（与浏览器 `QStackedWidget` 切换）；左侧栏上「切换应用」、下「热门」按安装量 Top6 可一键安装。选中态浅灰胶囊，符合 `DESKTOP_UI_SPEC`。
- **商店广场、应用类型与克隆（RC-2026-08-11-03，API 1.4.8）**：`store_apps` 增补 `app_kind`（web|package）/`pricing_mode`（free|paid），公开视图带 `install_count`/`paid_user_count`；`description` 上限 2000。新表 `store_app_installs` + `POST /store/apps/{app_id}/install-event`（用户或设备指纹幂等）；`POST /admin/store/apps/clone` 深拷贝目录不复制供货密钥。dash 表单区分类型/计价、行内克隆、只读安装/付费人数。桌面进店自动静默同步；广场按 DESKTOP_UI_SPEC：分类 Tab + 搜索 + 卡片网格 + 详情模态；仅 package 强制 SHA256；安装成功上报。UI 真源：`docs/DESKTOP_UI_SPEC.md`。


---

## v1.2.16 - 2026-08-11
### 新增 / 功能
- **换机档案一键恢复（RC-2026-08-11-02）**：登录后若云端设备档案版本新于本机，提示「一键恢复」向导；拉取档案与一键恢复均在写入前多选设备（全选/全不选；未勾选本机不动）。一键恢复一轮选择贯穿合并+下载。左侧「设备档案」旁云下载图标可只合并元数据。恢复落盘遇同名文件逐个询问覆盖/跳过/另存为（可勾选后续沿用）。
- **删云端设备档案**：删除设备时可勾选同时移除云端档案并将关联文件移入回收站（二次确认）；共享内容只解绑本设备。
- **本机静默图谱快照**：同用户+本机 fingerprint 写入 OSS（不对用户开放）；同机重装且本地库为空时自动导入，不替代换机档案路径。


---

## v1.2.15 - 2026-08-11
### 新增 / 功能
- **登录自动锁定与超限选设备（RC-2026-08-11-01，API 1.4.7）**：验证码登录成功后本机设备位自动 `locked=true`；满员且全部锁定时返回 `LIC_003`（含设备列表与 `login_ticket`），桌面可选一台终止后 `POST /auth/complete-login` 完成登录（无需重发验证码）。有未锁定设备时仍静默顶最旧。被踢/终止后 `device_bound=false` 或 refresh `LIC_004` 强制清本地登录；手动解锁不登出。


---

## v1.2.14 - 2026-08-10
### 新增 / 功能
- **商店卡密 SKU 矩阵与购买记录（RC-2026-08-10-04，API 1.4.4 / dash 1.2.3）**：卡密商品从「最多 3 条扁平规格」升级为「时长档 ≤4 × 版本档 ≤3 → 可售 SKU ≤12」；版本可挂 1–9 功能标签供客户端对比。公开目录下发 `durations`/`editions`/`features`/`specs`；履约仍按 `spec_id`（建议 `{duration_id}_{edition_id}`），厂商取卡/回调契约不变。新增用户侧 `GET /store/card-orders`（购买记录 + paid 自愈）。dash 矩阵编辑器与桌面购买 UI（时长 Tab + 版本卡 + 功能表）+「购买记录」。文档：`WEB_STORE_VENDOR_API` / `WEB_STORE_MAINTENANCE` / `API_CONTRACT` §0.2.1。
- **商店应用卡密商城（RC-2026-08-10-03，API 1.4.0）**：浏览器商店应用可挂 1–3 个**规格卡密商品**（名称/价格/说明，随 `POST /admin/store/apps` 编辑，公开接口只下发已上架规格与 `in_stock`）。桌面「应用管理」商店列表与详情新增**购买卡密**按钮：选规格 → 支付宝/微信扫码（复用会员支付基建，订单号 `sc_` 前缀）→ 支付成功当场展示卡密，可一键「填入网页应用」写入本机桥接绑定完成激活。供货两种模式：`inventory` 走后台卡池（支付后原子占用），`vendor_api` 支付后向网页方 HMAC-SHA256 加密接口实时取卡（按 `order_id` 幂等，±300 秒时间窗）。管理页「应用商店」下新增**应用卡密库存 / 卡密订单 / 供货接口**三个子卡：导入、按规格批量生成 16 位卡密、导出 CSV、禁用、查库存水位、失败订单补发。新表 `store_app_cards`、`store_card_orders`（**发版需 schema 同步**）。全链路维护文档：`docs/WEB_STORE_MAINTENANCE.md`。
- **卡密订单回调与网页方对接文档（RC-2026-08-10-03 增补，API 1.4.1 / 1.4.2）**：供货配置新增可选 `notify_url`，填了之后订单进入 `paid` / `delivered` 时我方主动 HMAC 推送给网页方（`order.paid` 不带卡密、`order.delivered` 带；库存与厂商两种供货方式都推），用于对方建单与对账。**只推一次、无重试队列**，失败仅记订单 `last_notify_error` 与审计 `store_card_notify_failed`，不回滚订单、不影响用户拿卡；人工补发成功会再推一次 `order.delivered`，故网页方须按 `(order_id, event)` 幂等。dash「**供货与回调**」与旧管理页可填该地址，并提供 **测试取卡 / 测试回调** 探针（`POST /admin/store/card-supply/test`，不建真实订单）与「填入沙箱地址」。公开联调沙箱页 `{API}/vendor/sandbox`（HMAC 计算器、模拟取卡/回调、收件箱）。文档要求网页方提供**可公网访问**的测试端口。对接文档 **`docs/WEB_STORE_VENDOR_API.md`**。
- **用户协议与隐私政策（合规闭环，RC-2026-08-10-02）**：新增协议真源 `docs/legal/`（主体为苏州物熵信息科技有限公司，UAVRC 为其运营品牌）与官网页面 `pages/user-agreement.html`、`pages/privacy-policy.html`，全站页脚可达；桌面登录页新增**必选同意勾选**，未勾选时「发送验证码」与「登录」禁用，「帮助」菜单可随时查阅；`GET /config/client` 下发 `legal.version` 与两个协议地址（`LEGAL_*` 环境变量，API 1.3.3），提升版本会让用户下次登录重新征得同意；`POST /auth/verify-code` 接收 `agreement_version` 并写入用户档案与 `agreement_accepted` 审计事件；官网商务表单新增隐私政策勾选与 `consent_version` 留痕。账号注销本轮为人工受理，SOP 见 `ADMIN_SUPPORT.md` §6.5.4。
- **体验会员设备限领**：同一 `device_fingerprint` 仅可领取一次周体验；多邮箱刷礼被拒（`register_gift_skipped=device_already_claimed`）；表 `register_gift_devices`（发版需 schema 同步，RC-2026-08-10-01）。
- **运营管理后台 `dash.uavrc.uosun.cn`**（源码 `dash/`，React + TS + Ant Design 5）：概览看板、用户与授权、卡密、会员、支付设置、应用与分发、云空间运营、审计与安全、系统共 10 个模块，覆盖旧单体管理页全部能力；顶栏环境角标（PROD/STAGING）与角色标识，非超管只读且写按钮禁用（RC-2026-08-09-04）。部署见 `dash/DEPLOY.md`。
- **运营数据分析 API（1.3.0 / 1.3.1）**：`GET /admin/analytics/overview|timeseries|funnel`，基于现有 RDS 聚合用户、授权、卡密、会员订单与事件指标；range 上限 90 天，进程内 60s TTL 缓存，`refresh=1` 强制重算。1.3.1 增补 `users.active_in_range`、`cards.bound_in_range`、`cards.batches`。契约见 `backend/docs/API_CONTRACT.md` §18。
- 云空间运营页接入 `GET /admin/storage/info` 与用户空间读写探测（旧管理页未覆盖）。

### 优化
- 商店卡密购买/购买记录遇 `AUTH_006` 时与云同步相同：自动 refresh access token 后重试一次；仍失败则提示到「账户」重新登录。
- **沙箱探针 URL（API 1.4.5）**：`GET /vendor/sandbox/config` 拼绝对地址时若 `PAY_NOTIFY_BASE_URL` 缺省或误配为裸域名，会补上 `/api`，避免「填入沙箱」写成 `https://host/vendor/sandbox/card` 导致探针 HTTP 404。
- 旧管理页 `/api/admin/ui` 顶部新增迁移横幅指向 dash；支付密钥已回填 dash 后，退役计划改为**下一发布周期**将旧页改为只读跳转。
- API CORS 固定放行 `https://dash.uavrc.uosun.cn` 与本地 `http://localhost:5173`，收紧 `PUBLIC_FORM_CORS_ORIGINS` 时不会连带挡掉管理后台。
- **dash 1.1.0 体验重构**：固定可折叠侧栏（头/尾固定，页脚显示 dash/API 版本）、主区防横滑、列表操作列右钉；刘海式下拉 Toast；长说明可关闭并收成标题旁图标；登录页左右品牌分栏；会员页补密钥/gateway/云配额与补单交易号；导航白名单展示生效（含应用派生）列表。
- **dash 1.1.3 运营数据与提示**：用户/卡密/会员页可折叠 KPI 数据卡片；会员与支付拆为独立菜单；Toast 改为色块+图标，错误/警告驻留至离开页面。
- **dash 1.2.0 浏览器商店补齐**：「应用与分发」新增 **卡密库存 / 卡密订单 / 供货接口** 三个标签页，应用商店 Tab 补齐 `version`/描述/校验字段与**卡密规格编辑**（最多 3 个，价格填元、库存只读、未改动规格不提交 `specs`），列表改用管理端 `GET /admin/store/apps`（含隐藏应用与库存），并支持关键字/分类/状态筛选与 manifest 预览。至此 API 1.4.0 的商店卡密商城运维在 dash 与旧管理页能力等价。
- **dash 1.2.1 前端版本控制**：每次构建写入站点根 `version.json`（`version` / `build_id` / `built_at`）并注入 HTML meta；打开中的后台每分钟、切页、回前台对照远端版本，发现新构建自动硬刷新；Vite 懒加载旧 chunk 失败（`vite:preloadError`）也会立即刷新，避免发布后白屏。Nginx 对 `index.html` / `version.json` / SPA 回退一律 `Cache-Control: no-store`，`/assets/` 仍按内容哈希长期缓存。
- **dash 1.2.2 / API 1.4.3 分发页优化**：供货与回调补刷新、`app_key`/密钥栅格对齐、删除配置与「规格已失效」Tag；卡密订单增强补发（`mode=auto|inventory|manual`，后两种仅 `paid` 未发卡，`STORE_026`）；应用图标圆角裁剪上传到公开对象存储并回写 `icon_url`。
- **dash 1.2.4 / API 1.4.6 分发运营 KPI**：`GET /admin/analytics/overview` 的 `distribution` 扩展商店卡密库存与订单履约指标；「应用与分发」页顶部可折叠数据卡片（7d/30d/90d），含待补发与回调失败水位。


---

## v1.2.13 - 2026-08-09
### 新增 / 功能
- **文件图谱（设备档案）**：左侧导航新增「文件图谱」页；以设备为中心关联 workspace 内导出/备份/提取文件，支持自动登记、后台指纹扫描、手动关联与节点备注；内嵌 vis-network 离线图谱（RC-2026-08-09-01）。维护文档：`docs/FILE_GRAPH.md`。
- **用户云同步（设备档案库）**：登录后可同步文件图谱元数据；按设备/逐文件上传下载私有 OSS（`uavrc-user-space`）；配额随会员档位（周 20GB / 月 100GB / 年 250GB / 永久 500GB，卡密默认 20GB）；设置中心「云同步」Tab 展示已用/上限（RC-2026-08-09-02）。
- **云容量与回收站**：图谱工具栏配额条（已用/剩余，含回收站占用说明）；「文件管理」对话框（云文件 + 设备回收站，默认 30 天可恢复）；节点「移入云端回收站」；共享引用按 refcount 保护；扩充容量跳转续费（RC-2026-08-09-03）。
- **会员续费页展示云容量**：各档标注 20/100/250/500GB；相对当前档位仅展示一枚「+xxGB 云空间」提升标签（主色 soft pill）；购前确认与支付成功弹窗同步展示云空间变化。

### 修复
- 文件图谱在 Qt WebEngine 中打开原生下拉框时页面持续变大：设备类型与关联设备选择改为网页内自绘下拉，不再调用系统原生下拉弹层。
- 云同步请求遇 `AUTH_006` 时自动 refresh access token，避免短时令牌过期导致上传/拉档案失败。
- JWT 校验增加 `JWT_LEEWAY_SECONDS`（默认 60s）时钟容差；`/health` 返回服务器 Unix/北京时间便于对时。
- 打包态 EMMC U3 PLUS 设备探测误报“未检测到”：从 PowerShell 包装器输出中提取桥接 JSON，并为首次初始化 x86 运行时放宽探测超时。

### 优化
- 文件图谱工具栏：主操作保留「新建设备 / 添加文件 / 同步到云端」，其余收入「更多」菜单（含文件管理、扩充容量）。
- 管理后台可设置显示时区（默认 Asia/Shanghai），并展示本机与服务器时钟偏差提示。
- 文件图谱：已上云文件以绿色线框/标签标注，详情显示同步时间；上传/下载改用统一风格进度对话框（含进度条与当前文件字节进度）。
- 云上传：同指纹秒传；同设备路径复用活跃 ref / 可从回收站恢复，避免堆重复关联。


---

## v1.2.12 - 2026-08-08
### 新增 / 功能
- 会员续费支付成功：显著成功弹窗（淡入动效），展示档位变化、有效期延长天数/永久、设备上限变化（RC-2026-08-08-10）。
- **存储配置公开 API**：`GET /config/storage` 下发 `backend` / `dist_public_base` / `addons_public_base`（无密钥）；宣传站下载页与管理后台桌面更新区随后台 local/OSS 切换。
- 帮助「检查更新」：优先 `GET /desktop/update`，失败回退 `releases/{stable|beta}.json`；说明页展示更新内容，由用户决定是否下载；进度条 + 右下角百分比悬浮球；完成后可选安装 Setup。
- 启动静默检查：非强制时可「下次不再提醒」（按远程版本号）；后台 `force_update` 为软强制（每次启动仍提醒，可暂时关掉继续用）。
- 管理后台「桌面版本 / 检查更新」：RDS `desktop_update`，可编辑 notes / 强制更新；公开 `GET /desktop/update`。
- **对象存储可切换**：`UAVRC_STORAGE_BACKEND` 默认 `oss`（阿里云），可切 `local`；拓展 zip 上传与 `sync_landing_dist` 共用 `object_storage`；超管 `GET /admin/storage/info`。

### 修复
- 检查更新弹窗闪退：检查/下载结果经主线程 Signal/Slot 再弹窗，避免跨线程 UI。
- 打包态打开 EMMC U3 PLUS 报 WinError 32：用户目录内已安装的拓展不再整包复制到 `vendor/`；仅从只读包内资源物化，且占用文件可跳过。

### 运维
- 发版后需同步静态 `releases/*.json`（`--upload`）及/或 API（`--push-api` / 管理页保存）。
- 生产默认 OSS：配置 `UAVRC_OSS_*` 并安装 `oss2`；本地开发无凭证时设 `UAVRC_STORAGE_BACKEND=local`。经 API 上传大 zip 须调大 Nginx `client_max_body_size`。
- 自定义域 `oss.uavrc.uosun.cn`：DNS-01 签 Let’s Encrypt RSA → 上传桶 HTTPS；续期与 systemd/`oss2`/drop-in 备忘见 `backend/deploy/README_DEPLOY.md` §10.1。


---

## v1.2.11 - 2026-08-08
### 修复
- 打包瘦身过滤误删 `assets/mipi_tester.ico` 与 `addons_stub/mipi_tester_plus`（规则含 `"mipi_tester"` 过宽）；菜单/对话框 MiPi 图标与检测桩恢复进包。

---

## v1.2.10 - 2026-08-08
### 修复
- 恢复菜单圆角毛玻璃（`FramelessWindowHint` + `WA_TranslucentBackground`），消除硬边角底板。
- 菜单栏动作改用 `QueuedConnection`，在保留原有菜单视觉的前提下保证打包后点击可靠；打开 EMMC U3 PLUS 对话框时捕获异常并弹窗提示。

---

## v1.2.9 - 2026-08-08
### 修复
- 工具菜单点击无反应：去掉 `QMenu` 上 `FramelessWindowHint` + 透明背景组合（Windows / 打包态会吞掉菜单项点击）；「工具 → EMMC U3 PLUS」等恢复可点。
- 打开 EMMC U3 PLUS 对话框时捕获异常并弹窗提示，避免静默失败。

---

## v1.2.8 - 2026-08-08
### 新增 / 功能
- MiPiTester Plus 可选拓展（过渡期）：菜单「工具 → MiPiTester Plus…」外启官方工具、工作区文件入口、USB 驱动安装助手；绿色版 onefile 不打入官方 EXE。
- **桌面拓展按需下载**：管理端上传合规 zip → 静态站 `/addons/` + KV `desktop_addons`；公开 `GET /addons/manifest`；桌面校验 sha256 后解压到用户目录。已支持 `mipi_tester_plus`、`gl3224_upgrade`。
- MiPi：安装包仅检测桩（驱动 INF）；对话框「拓展包」状态 +「下载并安装 / 卸载本地包」；Setup 不再附带完整 MiPi 文件树。
- MiPi 拓展资源包标签 `20250707`；菜单与对话框显示驱动/硬件接入（周期性探测）。
- MiPi 启动时将官方 `Backups` 联接到配置的 `mipi_io/Backups`，并以该目录为进程工作目录。
- MiPi 对话框体验：设置可配 `paths/mipi_io_dir`；状态/工作区/启动三页签；工作路径一键复制；多文件导入；官方 ico + 红色点缀。
- MiPi 状态页：SVG 状态图标分层（拓展资源、拓展包、USB 驱动、MIPI 接入）。
- **EMMC U3 PLUS**（原菜单 GL3224）：展示名与三页签蓝白灰对话框；主路径厂商工具升级；自研 ustor 保留高级区；addon id=`gl3224_upgrade`。
- **U3 默认内置 + 可更新**：onefile/Setup 再次打入 `extend/GL3224…`（约 1.2MB）；离线可用；清单更高 version 时提示可更新并下载覆盖。MiPi 仍仅按需。生产已发布两包 manifest（`tool.uavrc.uosun.cn/addons/...`）。
- **EMMC U3 PLUS 图标与双盘感知**：菜单/对话框使用 `assets/emmc_u3_plus.png`（由 `app_icon_3.png` 去底）；扫描按 USBSTOR `MASSSTORAGECLASS` 实例后缀 `&0/&1`（及 `VID_05E3`）标注 Driver1 测试座 / Driver2 飞线座；顶栏卡片选择器去掉系统硬阴影；「读取设备」页展示设备族与驱动类型。
- **U3 通道视觉区分**：磁盘卡片默认白底、悬停/选中灰色；通道图标与识别徽章仍按测试座（蓝）/飞线座（青）区分；顶栏下拉箭头为圆角灰底 chevron。
- **EMMC ISP PLUS 识别**：`VEN_MULTIPLE` / `CARD__READER`（如 Multiple Card Reader）标为 ISP PLUS，不区分测试座/飞线；橙色线框图标 + 浅橙徽章。

### 文档
- `docs/DESKTOP_ADDONS.md`、`MIPI_TESTER_ADDON.md`、`GL3224_INTEGRATION.md`、API_CONTRACT §0.3、ADMIN_SUPPORT §5.3、README_DEPLOY §10.1、`REQUIREMENTS_CHANGES` RC-2026-08-08-01～05、`TRACKING`。


---

## v1.2.7 - 2026-08-07
### 修复
- GL3224：固件下拉改为直接读取本地 `Config/*.bin`（不再依赖检测成功才显示）；默认优先 `1209.bin`；`UpgradeTool.dno` 默认 `FWVersion=1209`。
- frozen 下将厂商工具物化到用户目录可写副本，避免 `_MEIPASS` 只读导致改 dno/刷写路径异常。

---

## v1.2.6 - 2026-08-07
### 优化
- 设备信息读取改为后台 Worker，避免阻塞 UI；增加超时看门狗与请求序号防串台。
- Android `build.prop` 解析增强（OPPO 机型名、ColorOS、CPU 平台等字段）。
- 磁盘 WMI 匹配 `PHYSICALDRIVE` 大小写不敏感；PowerShell JSON 调用增加超时。
- 桌面启动统一 `apply_app_theme` 与 tooltip 样式。


---

## v1.2.5 - 2026-08-07
### 新增 / 功能
- 商店应用 `icon_url`：管理后台可配；桌面同步/安装后缓存图标显示。

### 优化
- 邮箱登录「发送验证码」成功后 60s 倒计时禁用。
- 磁盘容量为 0 时顶栏显示黄色「已连接 · 无容量」，并禁用读写类操作。
- 「添加本地应用」浏览按钮与表单风格统一，并标明字段限制。

### 文档
- `REQUIREMENTS_CHANGES` RC-2026-08-07-01、`TRACKING`、`app/web_platform/README`、`QA_ACCEPTANCE` §4.0、`DEV_INTEGRATION` / `ADMIN_SUPPORT`（`icon_url`）。


---

## v1.2.4 - 2026-08-06
### 新增 / 功能
- 会员/卡密授权冲突策略：永久禁购（`PAY_010`）；有限期叠期；购前 `GET /membership/purchase-preview` 与 `confirm_risks`（`PAY_011`）；桌面续费页灰态与权益对比确认。

### 文档
- `API_CONTRACT` §7.0.5、`REQUIREMENTS_CHANGES` RC-2026-08-06-03、`ADMIN_SUPPORT` 客服话术。


---

## v1.2.3 - 2026-08-06
### 新增 / 功能
- 桌面核心工具会员订阅：周/月/年/永久（¥9.9/25/199/299，设备 1/3/3/5）；首注赠周会员；支付宝/微信 Native 扫码（支持 MOCK）；设备列表锁定/终止；管理后台支付配置与订单。

### 文档 / 运维
- `API_CONTRACT` 会员/设备/支付章节；`.env.example` / `.env.staging.example` 支付变量；RDS 表 `membership_orders` / `app_kv_config`（部署后跑 schema 同步）。
- 部署 SOP：`README_DEPLOY.md` §4.3/§4.4/§7.4；`DEPLOY_TARGETS.md`；`OPS_RELEASE` / `QA_ACCEPTANCE` / `ADMIN_SUPPORT` / `DEV_INTEGRATION` 同步会员验收与客服说明。


---

## v1.2.2 - 2026-08-05

### 新增 / 功能
- WebView 导航白名单改为后台配置：`GET /store/manifest` 下发 `allowlist.entries`；管理页可维护；上架应用时按 `entry_url` 自动写入；桌面「同步商店」写入本地 `config/web_allowlist.json`。

### 优化
- 打包瘦身：改用 `packaging/uavrc_desktop.spec`；不再打入 `analysis_results` 大二进制与 `tools/innosetup_installer.exe` 等开发文件；剔除 WebEngine DevTools/debug 资源与多余 locale；排除未使用的 Qt 模块（Charts/3D/Pdf 等）。运行仍保留 GL3224 厂商工具、`gpt_tool` 与 bridge 脚本。

### 文档 / 运维
- 文档/部署：`ADMIN_SUPPORT` §5、`API_CONTRACT` §0.2、`README_DEPLOY` §7.3、`OPS_RELEASE` / `QA_ACCEPTANCE` / `RELEASE_PROCESS` 验收项；`test_admin_release.py` 校验 manifest 白名单与管理页标记。
- `release_and_deploy.py`：`--deploy-only`、SSH 保活与 `UAVRC_DEPLOY_SSH_BATCH`；`UAVRC_DEPLOY_MODE=auto`；Nginx 管理页禁缓存；生产路径对齐等。

---

## v1.2.1 - 2026-04-15

### 修复 / 优化
- 例行版本升级；打包产物与落地页 `downloads.json`、`app-releases.json`、静态资源版本号同步。

---

## v1.2.0 - 2026-04-14

### 新增
- 落地页 `landingpage/data/app-releases.json`：结构化「当前版本 + 历史发布说明」（中英条目），便于站点与自动化抓取；人类可读页 `landingpage/pages/app-changelog.html`。

### 修复 / 优化
- 打包：绿色版 exe 为 `UAVRC_EMMC_UFS_Tool_v{版本}.exe`（`build_windows.ps1` 读取 `APP_VERSION`）；`version_info.txt` 与安装程序 `MyAppExeName` 对齐；`build_installer.ps1` 传入 `/DMyAppExeName` 与绿色版一致；frozen 下 GL3224 资源根使用 `BUNDLE_DIR`、设备检测经 `run_gl3224_bridge_x86.ps1`；内嵌 `app/web_platform/data` 以恢复内置 Web 应用列表。

---

## v1.1.2 - 2026-04-11

### 新增
- 帮助 →「运行发布自检」：启动时自动执行一次，将路径、`gpt_tool`、用户数据目录可写性、PowerShell 可用性等检查结果写入日志；也可手动再次运行。
- 安装包输出文件名携带版本号：`UAVRC_EMMC_UFS_Tool_Setup_v{版本}.exe`（`installer.iss` 中 `MyAppVersion` 与程序一致）。

### 修复 / 优化
- 发布版（PyInstaller onefile）下，缓存与默认工作区使用 `%LOCALAPPDATA%\UAVRC_EMMC_UFS_Tool` 下的 `.cache` 与 `workspace`，避免写入开发工程路径或安装目录导致权限/路径错误。
- 打包态以内嵌方式调用 `gpt_tool` 逻辑，减少额外 Python 子进程与控制台窗口闪烁；磁盘扫描等子进程使用无窗口创建标志。
- `installer.iss` 中 `AppVersion` 与 `app/main.py` 的 `APP_VERSION`、`version_info.txt` 对齐（此前安装包版本号曾滞后）。

### 说明
- 若依赖包含 PySide6 WebEngine 等组件，单文件 `exe` 体积会显著增大，属正常现象。

---

## v1.1.1 - 2026-03-28
### 新增
- `tools/release_and_deploy.py`：一键语义化升版、同步 `VERSION`/`version_info.txt`、归档 CHANGELOG「未发布」，可选 SSH 部署 Docker API；`GET /health` 返回 `api_version`。
- 发布说明：`docs/RELEASE_PROCESS.md`；部署环境变量示例：`backend/deploy/release.env.example`。
- 后端 `GET /config/client`：下发联网桌面端轮询间隔与离线宽限期（环境变量可配置）。
- 桌面端启动后从服务端拉取上述策略并应用到定时器与启动校验；登录对话框修改后端地址后重新拉取。
- 文档 `docs/TRACKING.md`：汇总授权/设备/封禁/联网策略相关需求与实现位置，便于追溯。

### 修复 / 安全（延续近期迭代）
- 验证码登录登记设备指纹以更新管理端设备数；带 Bearer 的业务接口统一校验账号封禁状态。
- 联网版定时校验会话与离线宽限期门控（详见 `docs/TRACKING.md`）。


---

## v1.1.0 - 2026-03-27

### 新增
- 增加“设置”入口，可分别配置：
  - 分区操作默认目录
  - 字库读写默认目录
  - 备份存储目录
- 新增目录配置持久化，重启后自动恢复。
- 新增工程目录骨架：`docs`、`tests`、`.cache`、`workspace/*`。

### 优化
- 分区导出默认保存到“分区操作目录”。
- 备份并写入中的输入文件选择默认打开“分区操作目录”。
- 恢复备份默认打开“备份存储目录”。
- 字库读写文件选择与全盘读取默认保存到“字库读写目录”。
- `run_gpt_list` 的 GUI 临时输出改为写入 `.cache`，减少 `analysis_results` 污染。

### 既有功能延续
- 进度区支持速度、ETA、阶段展示。
- ETA < 3 秒时显示“即将完成”。
- 中止任务支持二次确认。
- ETA 平滑开关（默认开启）及其持久化。

---

## v1.0.1 - 2026-03-27

### 新增/优化
- 自动测速结果在日志展示。
- 状态与进度反馈增强（成功/失败/中止）。
- 分区读写与全盘读写流程稳定性修复。
