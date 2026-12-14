# 需求变更记录（Requirements Change Log）

用于跟踪产品/交互需求的变更、原因、落地范围与验收要点，便于后续维护与版本回溯。  
发布级变更摘要仍以 [`CHANGELOG.md`](CHANGELOG.md) 为准；本文件侧重「需求为什么改、改了什么、怎么验」。

状态约定：`proposed` / `accepted` / `in_progress` / `done` / `deferred`

---

## RC-2026-11-20-02 — macOS 15 GPT 分析 Errno 1（挂载卷 / FSKit）

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | Sequoia 上特权 helper 已 root，分析外置读卡器仍 `open(/dev/rdiskN)` → `Errno 1 Operation not permitted` |
| 非目标 | LaunchDaemon / SMJobBless；把 FDA 当充分条件；改 Windows |
| 验收 | 读卡器分区在访达挂载时点「分析 GPT」能列出分区；helper 日志/进度含 unmount；不再把 traceback 当唯一提示 |
| 主要落地 | [`MAC_CLIENT.md`](MAC_CLIENT.md) §4 / §8、`macos_helper_main._unmount_disk`、`tools/gpt_tool.py` `open_raw_device` |

### 明细

- 与 Errno 13（非 root、不在 operator 组）不同：本机 helper pid 为 uid 0，用户进程才是 13。
- Sequoia 将 exFAT 等经 FSKit 挂上后，整盘 rdisk 对同进程也 EPERM。分析前卸载整盘；写路径原已卸载。
- FDA 仍不能替代 POSIX；Errno 1 在卸载后仍出现才引导完全磁盘访问。

---

## RC-2026-11-20-01 — macOS 15 WaitCursor 点按钮 SIGSEGV

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | macOS 15 Sequoia 上点击会 `setOverrideCursor(WaitCursor)` 的按钮（分区分析 / 镜像分析 / 云上传 / U3 探测）整窗 SIGSEGV |
| 非目标 | 改分析/上传业务；升级 PySide 大版本；Windows 光标 |
| 验收 | Sequoia 上点「分析 GPT」不退；诊断栈不再出现 `QImage::toCGImage` / `CGImageCreate` |
| 主要落地 | [`MAC_CLIENT.md`](MAC_CLIENT.md) §8、`app/ui/busy_cursor.py`、`app/main.py` `main()` 安装闸门 |

### 明细

- 诊断 `UAVRC EMMC UFS Tool-2026-11-20-212819.ips`：`QPushButton` 松开 → Qt 库存 WaitCursor pixmap → CoreGraphics `verify_image_parameters`。
- darwin 把 Wait/Busy 换成系统 ArrowCursor；自绘 pixmap 同样会 `CGImageCreate` 崩溃。

---

## RC-2026-09-03-01 — macOS 打包 WebEngine 布局（商店/图谱闪退）

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | 冻结 macOS 包打开应用管理/商店或文件图谱时 `QWebEnginePage` fatal / SIGABRT；构建修复 `QtWebEngineCore.framework` 布局并作为打包闸门 |
| 非目标 | 改商店/图谱业务；重开冻结 Mac 启动页 WebEngine 预热；公证/Developer ID |
| 验收 | 新包点商店与图谱不 abort；`repair_macos_webengine_bundle.py` 后 `Versions/A/Helpers/QtWebEngineProcess.app` 与 `icudtl.dat` / `qtwebengine_resources.pak` 存在；`check_macos_helper_bundle.py --app` 通过 |
| 主要落地 | [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.0 / §8、`app/macos_webengine.py`、`tools/repair_macos_webengine_bundle.py`、`build_macos.sh` / `build_macos_legacy.sh`、`check_macos_helper_bundle.py` |

### 明细

- 1.2.24 测试包诊断报告 `…-162906.ips`：点击侧栏即 `settings()` → page 构造 `fatal`。
- PyInstaller 6 把 Helpers / pak 收到 `Versions/Resources/`；根 `Helpers` 符号链接悬空。
- 已装旧包可对 `.app` 跑修复脚本后 ad-hoc 重签；发版以 **v1.2.25** 三套 SKU 为准。

---

## RC-2026-08-31-01 — macOS 会话级特权 helper（裸盘权限）

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | 外置硬件盘 `open(/dev/rdiskN)` 的 POSIX `Errno 13`；GPT / 读 / 写 / 卸载走同一会话 helper；打包闸门防止接线丢失仍能出包 |
| 非目标 | LaunchDaemon / SMJobBless；把 FDA 当作充分条件；允许操作 `disk0` / Internal 盘 |
| 验收 | 插入读卡器后 GPT 分析弹一次管理员密码即可列出分区；同一次运行内读/写不再弹；`check_macos_helper_bundle.py` 构建前/后通过；导出文件属主为当前用户 |
| 主要落地 | [`MAC_CLIENT.md`](MAC_CLIENT.md) §4 / §6.0、`app/main.py` 顶部早退 + `_run_gpt_tool_inline`、`macos_helper_main.py` / `macos_priv.py`、`tools/check_macos_helper_bundle.py`、`build_macos.sh` |

### 明细

- 根因：节点 `crw-r----- root operator`；FDA 只过 TCC。
- 打包事故：接线从 `main.py` 回退后仍能打出 DMG。闸门检查三锚点（`UAVRC_DISK_HELPER` / `macos_priv` / `_strip_gpt_invocation`）且早退行号小于 `from PySide6`。
- 授权可用性：AppleScript 字面量不得用 JSON `\uXXXX` 转义；BSD `nohup` 在 `do shell script` 环境会因 ENOTTY 退出。helper 改为忽略 SIGHUP + 完整重定向，并保持到 GUI 退出，确保同次运行只授权一次。
- 联调前移：helper 成功返回码 `0` 必须原样保留；打包前用 `tools/check_macos_disk_online.py --disk N --repeat 2` 在线读取真实盘两次，验收同次进程只授权一次且两次均返回分区。

---

## RC-2026-08-27-01 — macos 过渡分支（终态合回 main）

| 项 | 内容 |
|----|------|
| 状态 | `accepted` |
| 范围 | 阶段 A：日常在 `macos` 提交；`main` 只 fetch + 手工摘跨平台能力。多版本 Mac 用三套 SKU（13+ arm64 / 13+ x86_64 / 11–12 Legacy），不开按系统的 Git 分支。终态：门开后把 Mac **文件级**合入 `main` |
| 非目标 | 自动 `merge origin/main` 进 `macos`；苹果 WIP push 到 `main`；整包 `merge macos` → `main`；为 macOS 11/13 各开长期分支；本 RC 执行合入 |
| 验收 | `origin/macos` 存在；§10 含 SKU 矩阵、吸收命令、合 main 门；`origin/main` 不因文档任务前进 |
| 主要落地 | [`MAC_CLIENT.md`](MAC_CLIENT.md) §10 / §10.1 / §10.2、`docs/TRACKING.md`、本 RC、`README.md` |

### 明细

- 基线 `31ac07b`。对比：`git fetch origin` + `git log --oneline macos..origin/main` + `git diff --stat macos...origin/main -- app/`。
- 要移植：工作区/登录/商店/图谱/更新 API。不移植：appsite/appspa、闲鱼、U3 厂商免确认。
- 合 main 门：13+ DMG 路径可重复；`platform_paths` 同时有 SKU API 与 `ensure_workspace_layout`；人工审 `main.py`；不覆盖 Windows U3/MiPi。到时另开 `feat/mac-into-main`。
- 高冲突：`app/platform_paths.py`、`app/main.py`。结果记 `TRACKING.md` 吸收台账。

---

## RC-2026-08-18-01 — macOS 11 Legacy 独立通道

| 项 | 内容 |
|----|------|
| 状态 | `in_progress` |
| 范围 | Intel macOS 11–12 隔离构建（Python 3.11 / PySide6 6.5.3）；`stable-legacy` 更新通道；远程应用改系统浏览器；宣传站 Legacy 下载项 |
| 非目标 | 主线降到 macOS 12；Legacy arm64；把远程页载入旧 Chromium；未公证/未真机验收即正式发布 |
| 验收 | 见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.3 / §9；`python tools/check_macos11_legacy.py`；Mach-O minos ≤ 11.0；11–12 不能切主线；13+ 可迁移；主线 `stable|beta` 回归不变 |
| 主要落地 | `requirements-macos11-legacy.txt`、`build_macos_legacy.sh`、`platform_paths.py`、`desktop_updater.py`、`GET /desktop/update`、`downloads.json` `macos11_x86_64` |

### 明细

- 文件图谱继续本地 WebEngine，且 `LocalContentCanAccessRemoteUrls=False`。旧 WebEngine 仅用于本地图谱。
- Legacy 维护期限：无新 11/12 需求时仅修阻断缺陷；正式包须 Developer ID + 公证 + Intel Big Sur 真机。未验真机只标内测。

---

## RC-2026-08-16-01 — macOS 双包（arm64 + Intel x86_64）

| 项 | 内容 |
|----|------|
| 状态 | `in_progress` |
| 范围 | 更新通道 `arch`；`build_macos.sh` 按主机架构出包；宣传站 `macos_x86_64`；GHA `macos-14` 打 arm64 |
| 非目标 | 本机交叉编译 arm64；macOS 12 及以下；U3/MiPi Mac 对等 |
| 验收 | Intel 客户端请求 `platform=macos&arch=x86_64` 拿到 Intel DMG；arm64 同理；旧扁平 `macos` 仍当 arm64 |
| 主要落地 | [`MAC_CLIENT.md`](MAC_CLIENT.md)、[`GITHUB_MACOS_ARM64.md`](GITHUB_MACOS_ARM64.md)、`desktop_updater.py`、`GET /desktop/update`、`downloads.json`、`.github/workflows/macos-arm64.yml` |

### 明细

- 最低系统维持 macOS 13+（与 PySide6 6.11 wheel 一致）。
- 正式双包均需 Developer ID + 公证；无证书时仅 ad-hoc 本机测。

---

## RC-2026-08-13-02 — macOS 客户端 P0（双包 DMG）

| 项 | 内容 |
|----|------|
| 状态 | `in_progress` |
| 范围 | PySide6 同仓；`platform_paths` / `disk_backend`；gpt_tool `--device`；Mac 禁用 U3 升级与 MiPi；`build_macos.sh`；`GET /desktop/update?platform=`；宣传站 Mac DMG 项 |
| 非目标 | U3 固件升级 / MiPiTester 对等；Mac App Store；系统低于 13 |
| 验收 | 见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §9；真机扫盘/GPT/dry-run/写入；禁用文案清晰 |
| 主要落地 | [`docs/MAC_CLIENT.md`](MAC_CLIENT.md)（唯一维护入口）、`app/platform_paths.py`、`app/disk_backend/`、`packaging/uavrc_desktop_macos.spec`、`build_macos.sh`、后端 desktop update 分平台 |

### 明细

- 默认仅列 USB/外置盘；设置可「显示全部磁盘」；写入前 `diskutil unmountDisk`。
- 用户数据：`~/Library/Application Support/UAVRC_EMMC_UFS_Tool`；缓存：`~/Library/Caches/...`。
- 文档双向回链：README / PROJECT_STRUCTURE / ADDONS / GL3224 / MIPI / RELEASE / QA / ADMIN_SUPPORT / API_CONTRACT。

---

## RC-2026-08-13-01 — 扫描优选品牌读卡器 + 读取页 GPT 分区检测

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | 扫描后默认选盘；读取设备页分区检测按钮与状态文案 |
| 非目标 | 不自动填充分区操作表；不改变「分析分区(GPT)」完整分析流程 |
| 验收 | 接入 U3/ISP 且有容量时扫描后顶栏选中该盘；零容量品牌盘次于有容量者；读取页可见 GPT 是否识别及分区数 |

### 明细

- `preferred_scanned_disk_index`：品牌盘优先，有容量优先，容量相同时盘号较小者优先。
- 读取设备工具栏：`分区检测` + 状态标签；后台 `run_gpt_list`，不阻塞 UI。

---

## RC-2026-08-12-05 — EMMC U3 PLUS 厂商升级不依赖预检

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | `GL3224UpgradeDialog._refresh_gl3224_upgrade_buttons` / `start_upgrade_guided`；文案与文档 |
| 非目标 | 取消自研 ustor 的预检门控；取消升级确认短语 |
| 验收 | 资源就绪时打开对话框即可点「开始升级（厂商工具）」；检测/预检未完成或失败时按钮仍可用；自研刷写仍须预检通过 |

### 明细

- 厂商路径仅检查 `_upgrade_assets_ready` 与进程未占用；预检结果只影响状态卡与自研按钮。
- 文档：`GL3224_INTEGRATION`、`DESKTOP_ADDONS`、`QA_ACCEPTANCE`、`ADMIN_SUPPORT`、`CHANGELOG`。

---

## RC-2026-08-12-04 — EMMC U3 PLUS 探测/预检不阻塞 UI

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | `GL3224UpgradeDialog.run_detect` / `run_preflight` / 升级后复检；`_gl3224_materialize_vendor_dir` onedir 就地使用 |
| 非目标 | 改桥接协议或缩短 x86 运行时首次初始化本身耗时；MiPi 探测路径（已异步） |
| 验收 | 打开「工具 → EMMC U3 PLUS」后窗口可拖动/关闭；状态区显示「正在检测/预检…」且鼠标非永久假死；完成后结果回填；断设备时失败文案可见且不卡死 |

### 明细

- PowerShell / `gl3224-detect` / `gl3224-preflight` 经 `MainWindow._run_in_thread`；禁止 UI 线程 `subprocess.check_output`。
- frozen onedir 且源不在 `_MEIPASS`：厂商目录就地使用，打开对话框不做整包复制。
- 文档：`GL3224_INTEGRATION`、`DESKTOP_ADDONS`、`ADMIN_SUPPORT`、`QA_ACCEPTANCE`。

---

## RC-2026-08-12-03 — 品牌启动页（Splash）与启动流水线

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | `app/ui/splash.py`、`app/ui/boot.py`；`main()` 先 Splash 后主窗；扫盘/WebEngine 预热/工具状态/配置前移到启动页 |
| 非目标 | 升版打包；完整发布自检 / 检查更新 / 会话重校验挡在启动页；强制最短以外的网络硬超时卡死 |
| 验收 | 冷启动先见启动页进度再进主界面；主界面出现无明显再闪；断网仍可进入；应用管理/文件图谱首次点击不因冷初始化闪一下 |

### 明细

- 启动页最短约 0.9s；配置拉取失败不阻断。
- `MainWindow` 去掉 `__init__` 末尾的扫盘/预热定时器，改由 `BootPipeline` 显式调用。
- 文档：`DESKTOP_UI_SPEC` §8、`QA_ACCEPTANCE` §4.0.0a、`ADMIN_SUPPORT`（启动页话术）、`PROJECT_STRUCTURE`。

---

## RC-2026-08-12-02 — 第三方发版拉取 HMAC

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | Vendor API §5；`releases_url` + probe/sync；dash 测试/同步；沙箱 releases |
| 非目标 | 定时自动轮询；第三方主动推送 webhook |
| 验收 | 沙箱/真实 URL 测试拉取成功；同步后 manifest 含 releases；secret 空保留 |

### 明细

- API 1.4.10 / dash 1.2.6；签名原文 `app_key+app_id+ts+nonce`。

---

## RC-2026-08-12-01 — 商店应用发版记录（releases）

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | `store_apps.releases[]`；dash 发版表；桌面更新记录 / 升级 notes / history 快照；第三方材料备选 §1.4 |
| 非目标 | （拉取能力见 RC-2026-08-12-02） |
| 验收 | dash 追加后 manifest 可见；桌面详情中英说明；升级弹 notes；不传 `releases` 不清空 |

### 明细

- API 1.4.9：`store_releases.py`；公开截断 20；upsert 保留语义。
- dash 1.2.5：`StoreAppsTab` Form.List。
- 桌面：`StoreAppIndexItem.releases`；`web_store_history` schema 2。

---

## RC-2026-08-11-03 — 商店广场、应用类型与克隆商品

| 项 | 内容 |
|----|------|
| 状态 | `done` |
| 范围 | 桌面 UI 规范先行；`app_kind`/`pricing_mode`；真实安装/付费统计；管理端克隆；广场分类网格与详情 |
| 非目标 | 整客户端侧栏重做；综合排序算法；内容 hash / signature 校验；克隆供货密钥；预设分类 taxonomy |
| 验收 | 规范落盘；克隆改价不影响源；网页空 sha 可装、安装包缺 sha 拒；进店自动同步；分类可筛；重复安装不计次；发卡后付费人数增 |

### 明细

- UI：`docs/DESKTOP_UI_SPEC.md`；商店控件用 `#storePlazaSearch` / `#storeAppCard` / `#storeCategoryBar`。
- 后端：公开视图计数；`POST .../install-event`；`POST /admin/store/apps/clone`；表 `store_app_installs`（发版 schema）。
- 桌面：自动静默同步；仅 package 验 sha256；安装上报。
- dash：克隆按钮；web 折叠 sha；列表展示安装/付费人数。

---

## RC-2026-08-11-02 — 换机一键恢复、落盘冲突与云端删设备

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-11 |
| 动机 | 换机后图谱空白发现性差；恢复静默覆盖同名文件；删本地设备不级联云；重装丢本地库无保护 |
| 范围 | 登录后一键恢复向导；拉取/恢复写入前多选设备；逐文件覆盖/跳过/另存；删云端设备+回收站；同用户同机静默快照 |
| 主要落地 | `user_cloud*` entity delete / device-snapshot；`import_file_graph_profile(entity_ids=)`；`ops.restore_vault_refs` conflict_cb；`main.py` 选设备对话框与向导；图谱 1.0.11 |
| 验收 | B 机登录弹向导可先选设备再合并+下载；拉取只勾部分则其它本机不动；冲突可三选一；勾选删云端后 refs 进回收站；同机空库静默恢复快照 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 一键恢复 / 拉取选设备 | 写入前多选；一轮贯穿合并+下载；未勾选本机不动 | 「稍后」记 dismissed_version；全选/全不选 |
| B | 落盘冲突 | 覆盖/跳过/另存 + 会话沿用 | 另存为 `name (n).ext` |
| C | 删云端设备 | `DELETE …/profile/entities/{id}?trash_refs=1` | 二次确认；共享只解绑 |
| D | 本机快照 | PUT/GET device-snapshot；空库自动 import | 无用户管理入口 |

---

## RC-2026-08-11-01 — 登录自动锁定与超限选设备登录

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-11 |
| 动机 | 登录后设备未自动锁定，用户可不锁占用位；超限时静默顶人或仅报错，无法在登录态选设备踢除；被踢后 JWT 仍可用 |
| 范围 | 登录占位即 `locked=true`；满员有未锁定仍静默顶最旧；全锁 `LIC_003`+设备列表+`login_ticket`→`complete-login`；被踢/`device_bound=false`/`LIC_004` 强制登出；手动解锁不登出 |
| 边界 | 不改会员档位与支付；不改指纹算法；激活卡密写设备路径本轮不强制锁（以登录路径为准） |
| 主要落地 | `backend/api/app/main.py`（`_touch_device` / ticket / complete-login / `device_bound`）；`app/main.py`（选设备对话框、轮询登出）；API 1.4.7 |
| 验收 | `QA_ACCEPTANCE.md` 设备锁定用例；见本 RC 明细 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 登录自动锁 | `lock_on_touch=True` | 新登录设备 `locked=true` |
| B | 全锁选踢 | `LIC_003` detail + `POST /auth/complete-login` | 无需重发验证码即可登录 |
| C | 被踢登出 | `device_bound` + refresh `LIC_004` | 被顶/终止后清本地登录 |
| D | 手动解锁 | 保留会话 | 解锁后仍可用，满员可被顶 |

---

## RC-2026-08-10-04 — 卡密 SKU 矩阵、功能对比与购买记录

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-10 |
| 动机 | 扁平 3 规格无法表达「时长 × 版本」售卖与功能对比；用户也缺少购买记录入口 |
| 范围 | 时长≤4、版本≤3、功能≤9、可售 SKU≤12；公开目录字段；`GET /store/card-orders`；dash 矩阵编辑；桌面购买 UI + 购买记录；厂商契约不变 |
| 边界 | 不改支付渠道/会员套餐；不做退款自助；不做续费权益合并（「续费」可作文案） |
| 主要落地 | `store_cards.py` 归一化、`main.py` 公开视图与订单列表、`StoreAppsTab`、`app_management.py`、文档与 `verify_store_cards_flow.py` |
| 验收 | `QA_ACCEPTANCE.md` §4.0.2；`python tools/verify_store_cards_flow.py` |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 矩阵目录 | `durations/editions/features/specs`；旧 specs 兼容读入 | 公开视图含 features；SKU 截断至 12 |
| B | 用户订单列表 | `GET /store/card-orders` + paid 自愈 | 仅本人；另一用户不可见 |
| C | 管理端矩阵 | dash 三块编辑；库存/供货下拉「时长·版本」 | 保存未改目录不覆盖 |
| D | 桌面购买 / 记录 | 时长 Tab + 版本卡 + 对比表；购买记录复制/填入/刷新 | 见 QA §4.0.2 |

---

## RC-2026-08-10-03 — 商店应用规格卡密购买与发放

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-10 |
| 动机 | 浏览器商店应用（网页方产品）用卡密激活，此前卡密只能线下交易：用户在桌面里发现应用却无法当场购买，网页方也无法把不同规格（月/季/年）的定价挂到客户端 |
| 范围 | 商店应用对象扩展 `specs`（初版最多 3 个规格；后续见 RC-2026-08-10-04 升至矩阵 ≤12）；新增卡密库存与卡密订单两张表；下单/轮询/回调发货接口；厂商加密取卡接口；管理端库存与订单运维 UI；桌面端选规格→扫码→拿卡→写入网页绑定 |
| 边界 | 与会员支付**隔离**：卡密订单号 `sc_` 前缀、独立表 `store_card_orders`，不混用 `membership_orders`；库存表 `store_app_cards` 与桌面工具授权卡密 `license_cards` 语义无关 |
| 供货两模式 | `inventory`（我方/网页方预置卡池，支付后原子占用）与 `vendor_api`（支付后向网页方 HMAC 接口实时取卡，按 `order_id` 幂等） |
| 主要落地 | `backend/api/sql/schema_rds.sql`、`rds_core.py`（原子占用与 CRUD）、`app/store_cards.py`（规格/卡密/厂商签名）、`app/main.py`（下单与发货、管理端接口）、`static/admin.html`（三个子卡）、`dash/src/pages/distribution/*`（dash 1.2.0：规格编辑 + 卡密库存 / 订单 / 供货接口 3 个 Tab）、`app/web_platform/app_management.py`（购买流程）、`app/main.py`（注入 API 回调） |
| 验收 | 见 `backend/docs/guides/QA_ACCEPTANCE.md` §4.0.2 |
| 维护文档 | `docs/WEB_STORE_MAINTENANCE.md`（应用商店全链路唯一维护入口）；对外发给网页方的是 `docs/WEB_STORE_VENDOR_API.md` |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 卡密可有 1–3 种规格与各自价格、说明 | 商店应用 JSON 增 `specs[{spec_id,name,price_fen,description,status,supply_mode}]`，随 `POST /admin/store/apps` 编辑；公开接口只下发 `status=on` 的规格并附 `in_stock`，不暴露库存数与厂商密钥 | `GET /store/apps` 含 specs、无 stock/厂商字段 |
| B | 网页应用的卡密可导入定价，或走通用加密接口向厂商取卡 | 库存模式：`POST /admin/store/cards/import`（粘贴多行，重复自动跳过）；厂商模式：`store_card_supply` KV 配 `vendor_url/app_key/secret`，`POST` 体 `{app_key,app_id,spec_id,order_id,ts,nonce,sign}`，`sign=HMAC-SHA256`，±300 秒时间窗，同 `order_id` 幂等返回同一张卡 | 两种模式均能出卡；错配返回 `STORE_023` |
| C | 客户端内完成购买与激活，支付后返回卡密 | `POST /store/card-orders` 复用 `create_native_payment` 出二维码；回调按 `sc_` 前缀分流 `_fulfill_store_card_order`（占用库存或取厂商卡）；`GET /store/card-orders/{id}` 仅订单本人可见，`delivered` 时带 `card_key`；成功弹窗「填入网页应用」经 `saveLinkedLogin` 合并写入本机绑定 | MOCK 支付后当场拿卡并可激活 |
| D | 生产卡密时绑定商店应用与规格 | `POST /admin/store/cards/generate` 按应用+规格批量生成 16 位 `[A-Z0-9]` 并打 `batch_id`，`GET /admin/store/cards/export.csv` 导出交网页方入库；`PATCH /admin/store/cards/{card_key}/status` 禁用（已售出拒绝改） | 导出 CSV 含 app/spec/batch；`STORE_024` 生效 |
| E | 已收款未发卡的兜底 | 发货失败订单停在 `paid` 并记 `last_error` + `store_card_delivery_failed` 事件；轮询接口会自愈重试；管理端 `POST /admin/store/card-orders/{id}/redeliver` 手工补发（未支付订单拒绝） | 断厂商接口后补发可闭环 |
| F | 运维入口迁到新管理后台（dash 1.2.0） | dash「应用与分发」新增 卡密库存 / 卡密订单 / 供货接口 3 个 Tab，应用商店 Tab 补 `version`/描述/校验字段与规格编辑（未改动规格区则不提交 `specs`，由后端保留）；列表改用 `GET /admin/store/apps`（含隐藏应用、完整规格与库存） | 见 `QA_ACCEPTANCE.md` §4.3 商店相关行；与旧 `admin.html` 能力等价 |
| G | 网页方需要「用户在客户端支付成功」的服务端通知，以及可直接照抄的对接文档 | 供货配置增可选 `notify_url`：订单 `paid`（取卡前、不带卡密）与 `delivered`（带 `card_key`）时我方 POST 推送，签名 `HMAC-SHA256(secret, app_key+event+order_id+ts+nonce)`（与取卡原文不同，互不可重放），超时 5 秒（`STORE_CARD_NOTIFY_TIMEOUT_SEC`）；**两种供货方式都推**。失败仅记 `last_notify_error` + `store_card_notify_failed` 审计，不回滚订单、不阻断发货；补发（含对已发货订单）会再推一次 `order.delivered`，即运营手里的重推手段。新增网页方对接文档 `docs/WEB_STORE_VENDOR_API.md`（API 1.4.1） | 见 `QA_ACCEPTANCE.md` §4.0.2「订单回调」；不可达地址下用户仍能拿卡 |
| H | 回调配置入口不明显；联调缺「一键测对方接口」与可给第三方打开的测试页 | dash/旧管理页标签改为「供货与回调」，醒目标明 `notify_url` 即配置入口；新增 `POST /admin/store/card-supply/test` 探针与「填入沙箱」；公开 `{API}/vendor/sandbox`（HMAC / 模拟取卡与回调 / 收件箱）；文档 §1.1 要求网页方提供公网测试端口（API 1.4.2） | 探针成功；沙箱收件箱可见；对方 localhost 会被探针失败提示 |

**关键取舍**：回调定位为**对账辅助而非发卡通道**，因此选择「单次推送 + 审计留痕 + 补发时自然重推」，不做重试队列与「重推通知」按钮 —— 发卡的权威路径始终是取卡接口与客户端轮询，多一条异步链路只会增加双方状态不一致的排查面。代价是网页方必须自己做 `(order_id, event)` 幂等并容忍偶发漏收，已在对接文档 §4.5 显式约定。

**已知缺口（后续需求）**：退款仍为人工（渠道后台退款 + 手工禁用卡密），无 `POST /admin/store/card-orders/{id}/refund`；卡密以明文入库，未做列加密；回调无重试队列，网页方长时间不可用期间的 `order.paid` 会永久丢失（`order.delivered` 可靠补发触发）。

---

## RC-2026-08-10-02 — 用户协议与隐私政策及同意留痕

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-10 |
| 动机 | 产品已涉及账号注册、设备标识绑定、会员支付与用户云空间上传，但仓库内无任何对外协议文本，登录也未征得同意，不满足《个人信息保护法》告知同意与《网络安全法》相关要求 |
| 范围 | 新增协议真源文档与官网协议页；桌面登录页强制勾选同意并留痕；API 下发协议版本并记录同意；官网商务表单增加同意勾选；客服注销受理 SOP |
| 主体口径 | 签约与个人信息处理者为**苏州物熵信息科技有限公司**；UAVRC / 物熵联盟为其运营的产品品牌与销售渠道；官网 uosun.cn；投诉与权利行使邮箱 uavrc@uosun.cn |
| 版本机制 | 两份协议共用日期版本标识（首版 `2026-08-10`），由 API 环境变量 `LEGAL_VERSION` 下发；提升版本会使桌面端本地同意记录失效并重新征询 |
| 主要落地 | `docs/legal/`（真源 + 台账）、`landingpage/pages/{user-agreement,privacy-policy}.html` 与全站页脚、`app/main.py`（勾选/留痕/帮助菜单）、`backend/api/app/main.py`（`/config/client` 的 `legal`、`verify-code` 的 `agreement_version`、`landing-inquiry` 的 `consent_version`）、`.env.example` |
| 验收 | 见 `backend/docs/guides/QA_ACCEPTANCE.md` §4.0.1 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 协议文本真源 | `docs/legal/USER_AGREEMENT.md`、`PRIVACY_POLICY.md`、`README.md`（版本台账与变更流程） | 两份文本齐备；台账含首版记录 |
| B | 高风险条款 | 用户协议写入「目标介质合法权属或授权」义务、「写入/擦除不可逆」风险提示与备份义务、禁止用于破解他人设备 | 协议第五、六条 |
| C | 第三方个人信息 | 隐私政策第三条明确：维修镜像可能含设备原持有人信息，用户就该等数据为独立处理者，我方仅按指令存储、不主动访问 | 协议与官网页面均有醒目提示块 |
| D | 收集清单 | 按注册登录/授权设备/支付/云同步/更新下载/官网表单/审计日志分场景列字段与目的，并列明不收集与不上传项 | 隐私政策第二条 |
| E | 官网协议页 | 新建两个静态页（含目录锚点与版本标识）；首页与全部子页页脚追加链接 | 页面 200，页脚链接可达 |
| F | 桌面强制同意 | 登录页勾选框 + 内联协议链接；未勾选禁用「发送验证码」与「登录」；QSettings 记 `legal/agreed_version`、`legal/agreed_at` | 未勾选按钮灰态；勾选后可用 |
| G | 版本变更重新征询 | `/config/client` 下发 `legal.version`，与本地记录不一致时勾选框回到未勾选 | 改 `LEGAL_VERSION` 后重新弹出 |
| H | 服务端留痕 | `verify-code` 接收 `agreement_version`，仅在版本变化时写用户档案并记 `agreement_accepted` 事件 | 重复登录不重复写事件 |
| I | 官网表单同意 | `inquiry.html` 必选勾选；`consent_version` 随请求提交，写入事件 detail 与通知邮件 | 未勾选被拦截 |
| J | 注销权兑现 | 本轮以人工受理落地（`ADMIN_SUPPORT.md` §6.5.4），含身份核验、风险告知、执行步骤与法定保留项 | SOP 可照做闭环 |

**已知缺口（后续需求）**：尚无自助注销接口 `DELETE /user/account`（软删 + 清理 vault 对象），当前依赖人工受理，存在 15 个工作日时限的履约压力。

---

## RC-2026-08-10-01 — 体验会员按设备限领一次

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-10 |
| 动机 | 同一设备可用多个新邮箱反复领取首注周会员，存在刷体验漏洞 |
| 范围 | `POST /auth/verify-code` 赠礼逻辑；RDS 新表；桌面登录提示 |
| 策略 | 账号未领过 **且** 设备指纹未占用时可赠周会员；设备占用后同设备新账号不再赠礼（仍可登录） |
| 主要落地 | `rds_core` / `schema_rds.sql`（`register_gift_devices`）、`main.py`、`app/main.py`、契约与部署文档 |
| 验收 | 设备 A 领礼后，新邮箱在设备 A 登录 `register_gift_granted=false` 且 `register_gift_skipped=device_already_claimed`；干净设备仍可领一次 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 设备级限领 | `try_claim_register_gift_device` 原子 INSERT | 同 fingerprint 第二次失败 |
| B | 登录仍成功 | 跳过赠礼不阻断 JWT | 新账号可登录，无周会员 |
| C | 客户端提示 | 桌面识别 `register_gift_skipped` | 文案提示本设备已领过体验 |

---

## RC-2026-08-09-04 — 运营管理后台 `dash.uavrc.uosun.cn` 与运营数据分析

| 字段 | 内容 |
|------|------|
| 状态 | `done`（阶段 A+B+体验重构；阶段 C 旧页退役改下一发布周期执行） |
| 提出日期 | 2026-08-09 |
| 动机 | 运维面长期是挂在 API 上的单体 `admin.html`（用户/卡密/支付/商店/更新/拓展/事件堆在一页），缺少独立运营主机名、模块化权限视图与运营数据分析 |
| 范围 | 新建独立前端 `dash/`（React SPA）承载全部运维模块并新增概览看板；API 新增只读聚合 `/admin/analytics/*`；新增 Nginx 站点与部署脚本；旧 `/admin/ui` 加迁移横幅并规划退役；dash 1.1.0 体验重构与支付密钥回填 |
| 主要落地 | `dash/`（Vite+React+TS+AntD5）、`backend/api/app/admin_analytics.py`、`backend/api/app/main.py`（3 个 analytics 端点 + `ADMIN_DASH_ORIGINS`）、`backend/deploy/nginx/conf.d/dash.uavrc.uosun.cn*.conf`、`tools/sync_dash_dist.py` |
| 验收 | `https://dash.uavrc.uosun.cn` 可登录且 HTTPS 有效；超管可完成封禁/发卡/保存支付配置（含密钥留空不覆盖）/保存桌面更新；概览页 KPI；非超管只读；窄屏无页面级横滑；侧栏可折叠 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 独立域名与 SPA 壳 | `dash/` 工程；`api/client.ts` 统一 Bearer/错误信封/401 登出；顶栏环境角标与角色标签 | 刷新子路由 200；401 自动回登录页 |
| B | 模块化 IA | 10 个路由页：概览/用户/授权与模板/卡密/会员/支付设置/应用与分发/云空间/审计/系统 | 与旧 `admin.html` 能力等价，见 QA §4.3；会员与支付按频次拆分 |
| C | 权限可见性 | 沿用管理员 JWT `is_super`；口令登录固定只读，页面禁用写按钮并提示 | 非超管提交被后端 `AUTH_010` 拦截 |
| D | 运营分析 | `admin_analytics.py` 聚合内存快照 + 事件表有界查询，60s 进程内 TTL 缓存；`overview` / `timeseries` / `funnel` | 契约见 API_CONTRACT §18；`refresh=1` 绕过缓存 |
| E | 事件缺失降级 | `ENABLE_EVENT_DB=0` 或 JSON 函数不可用时回退进程内事件并标注 `source=memory` | 页面出现黄色提示，其余指标不受影响 |
| F | 部署与退役 | dash 站点 conf + bootstrap；`tools/sync_dash_dist.py`；旧管理页顶部迁移横幅 | `dash/DEPLOY.md`、README_DEPLOY §11 |
| G | 体验重构（1.1.0） | 固定可折叠侧栏、刘海 Toast、PageHint、左右登录、表格右钉 | 无页面级横滑；提示可关后由标题图标重开 |
| H | 运营 KPI（1.1.3） | 用户/卡密/会员可折叠数据卡片；色块 Toast；错误/警告驻留至离页 | KPI 可收拢为图标；错误提示离开路由后清除 |
| H | 支付密钥回填 | Membership 密钥/gateway/serial 留空不覆盖；套餐 `cloud_quota_gb`；补单 trade_no | 与旧 admin.html 等价，解除退役阻塞 |
| I | 白名单 effective | 导航白名单合并展示显式 + 应用派生 | 派生项不可删 |

---

## RC-2026-08-09-03 — 云容量展示、文件管理与安全删除

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-09 |
| 动机 | 用户需看见云配额；误删可恢复；共享指纹不可误删他人引用；同路径勿堆重复关联 |
| 范围 | 图谱配额条、文件管理/扩充容量、节点软删进回收站、同 path 复用 ref、瘦身（默认不删磁盘） |
| 主要落地 | `user_cloud*` 软删字段与 trash API；`app/cloud_sync/vault_manager.py`；`file_graph/web` 1.0.6 |
| 验收 | 工具栏可见已用/剩余（含回收站说明）；删云先进站 30 天可恢复；共享只动本 ref；同路径秒传不堆活跃 ref |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 配额条 | `vault_status.quota` + 工具栏 chip | 未登录引导授权；点击进文件管理/续费 |
| B | 文件管理 | Qt 双 Tab + 瘦身 + 扩充 | 列表/恢复/立即清空 |
| C | 软删 | `deleted_at`/`purge_after`；DELETE vault=软删 | 配额软删期不降；purge 后才降 |
| D | 共享保护 | 返回 `ref_count`/`shared`；禁止独享外立即删 blob | 删其一另一仍可下载 |
| E | 路径复用 | `add_file_ref` 复用活跃/恢复回收站 | 重复同步不堆活跃 ref |

---

## RC-2026-08-09-02 — 用户数据云端同步（OSS 设备档案库）

| 字段 | 内容 |
|------|------|
| 状态 | `done`（P0/P1；P2 管理端精细覆盖可后续增强） |
| 提出日期 | 2026-08-09 |
| 动机 | 换机后需恢复设备档案与关联文件，且大文件不宜整盘镜像；需与公开分发桶隔离的私有用户空间 |
| 范围 | 后端 `/user/cloud/*`、桶 `uavrc-user-space`（杭州内外网）、配额按会员档位、桌面设置「云同步」+ 图谱上传/恢复 |
| 主要落地 | `backend/api/app/user_object_storage.py`、`user_cloud*.py`、RDS 表、`app/cloud_sync/*`、`app/main.py` 设置 Tab、`app/file_graph/web` |
| 验收 | A 机同步档案 → B 机拉取后图谱恢复且文件缺失；按设备上传后 B 可下载回填；秒传不重复占额；配额周/月/年/永久 20/100/250/500GB |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 独立用户桶 | `UAVRC_USER_OSS_*`；服务端杭州内网、预签名公网 | 对象前缀 `users/{uid}/…`，不进公开 dist 桶 |
| B | 档案推拉 | `GET/PUT /user/cloud/profile` + 乐观锁 `version` | 设置中心上传/拉取；换机文件标 missing |
| C | Vault | presign-upload/complete/download；指纹秒传；引用计数删除 | 图谱按设备/逐文件上传下载 |
| D | 配额 | 会员档位映射；卡密 `cloud_quota_gb` 默认 20；取较大值；**已绑定卡密**即使用户 license 为 `register_gift` 或体验会员过期仍计 20GB（API ≥ 1.4.11） | `GET /user/cloud/quota`；超限 `CLOUD_QUOTA_001`；回填见 `backfill_card_cloud_quota_server.py` |
| E | 大文件默认规则 | `memory_io` 且 >512MB 默认跳过，可勾选上传 | 上传前确认与预检合计体积 |

---

## RC-2026-08-09-01 — 文件图谱（设备档案）

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-09 |
| 动机 | 传统文件夹只有包含关系；文件复制/备份/镜像提取后难以追溯所属设备，需要知识图谱式「设备中心 + 关联文件」管理 |
| 范围 | 桌面端 workspace 文件关联、导航新页、自动/手动关联、节点备注 |
| 主要落地 | `app/file_graph/*`、`app/main.py` 落盘钩子与导航、`packaging/uavrc_desktop.spec`；维护文档 [`FILE_GRAPH.md`](FILE_GRAPH.md) |
| 验收 | 导出/备份后图谱出现设备与文件节点；扫描能识别副本/备份（待确认）；节点可重命名与备注；删文件后节点标缺失 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 设备中心实体 | `entities` + 匹配键（盘序列号/PNP/机型/MiPi 序列号）合并 | 同一盘多次导出挂同一实体 |
| B | 操作时自动登记 | dump/backup/mem_read/image extract 调 `record_output` | 操作后无需扫描即可见 |
| C | 后台扫描 | 指纹副本 + `{name}_{ts}.bin` 备份规则 + MiPi 目录 | 「立即扫描」产生待确认边 |
| D | 图谱 UI | QWebEngineView + 本地 vis-network；左设备/中图/右详情 | 可选中节点编辑备注、手动关联 |
| E | 外部文件 | 「添加文件」纳入并可挂到当前设备 | 非 workspace 路径可登记 |

---

## RC-2026-08-08-10 — 会员支付成功显著反馈弹窗

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | 续费成功仅关支付窗，权益变化不明显，用户难感知时长/档位/设备变化 |
| 范围 | 桌面授权中心续费支付成功路径 |
| 主要落地 | `app/main.py`（快照对比 + 成功弹窗动效）、`app/ui/icons.py`（`success_check_icon`） |
| 验收 | 支付成功后弹出成功卡：展示档位变化、延长天数/永久、设备上限变化；淡入上移动效；文案与蓝/绿/灰桌面风格一致 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 显著成功弹窗 | `_show_membership_success_dialog`；对比 before/after 快照 | 关支付窗后必出成功卡 |
| B | 展示权益变化 | 档位 / 有效期延长天数或永久 / 设备上限增减 | 周→月、+N 天、设备数变化可读 |
| C | 动效与风格 | 绿色勾图标；淡入+上移；主色「知道了」pill | 与授权中心视觉一致 |

---

## RC-2026-08-08-09 — 下载链接随后台存储配置切换

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | 系统支持 local/OSS 切换后，宣传站与管理页不应写死 `tool…/dist` 或 OSS 域名 |
| 范围 | `GET /config/storage`、落地页下载页、管理后台桌面更新区 |
| 主要落地 | `object_storage.public_config`、`main.py`、`software-download.js`、`admin.html` |
| 验收 | 改 `UAVRC_STORAGE_BACKEND` + 重启 API 后，下载页链接基址与 `/config/storage` 一致；管理页可「按存储生成 URL」 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 公开 API | `GET /config/storage` | 无鉴权；无密钥 |
| B | 宣传站 | 拉 API + filename 拼链接 | local/OSS 切换后下载 200 |
| C | 管理页 | 展示基址 + 生成 download_url | 与 sync 脚本 env 一致 |

---

## RC-2026-08-08-08 — 后台本地/OSS 可切换存储（默认 OSS）

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | 拓展 zip / 安装包不宜长期绑 ECS 本地盘；需 OSS 与本地可切换，生产默认 OSS |
| 范围 | API 存储抽象、拓展上传、dist 同步脚本、env/文档；客户端下载协议不变 |
| 主要落地 | `backend/api/app/object_storage.py`、`desktop_addons.py`、`main.py`、`tools/sync_landing_dist.py`、`sync_desktop_update_manifest.py` |
| 验收 | `local` 落盘 STATIC_DIR 可下；`oss` 写入桶且 download_url 可匿名 GET；缺凭证 fail-fast；切换仅改 env+重启 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 默认 OSS | `UAVRC_STORAGE_BACKEND` 缺省 `oss` | 未设 env 时走 OSS 配置校验 |
| B | 可切 local | env=`local` 写 STATIC_DIR | 与旧行为一致 |
| C | 拓展上传 | `save_validated_zip` → `put_bytes` | manifest URL 正确 |
| D | dist 发布 | `sync_landing_dist --storage` | OSS put / local SCP |
| E | 运维可见 | `GET /admin/storage/info` | 无密钥字段 |

---

## RC-2026-08-08-07 — 检查更新说明页 + 软强制后台管理

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | 弹窗闪退；用户需先看更新说明再决定下载；需「不再提醒」与后台软强制 |
| 范围 | 主线程 UI、UpdateAvailableDialog、启动检查、API/管理页 desktop_update |
| 主要落地 | `app/desktop_updater.py`、`app/main.py`、`backend/api/app/main.py`、`admin.html`、`sync_desktop_update_manifest.py --push-api` |
| 验收 | 手动检查不闪退且可只看说明不下载；非强制 snooze 后启动不再弹；强制每次启动仍弹可关掉；管理页改 notes/force 后客户端能读到（或回退静态） |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 闪退修复 | MainWindow Signal/Slot 回主线程 | 弹窗可稳定停留 |
| B | 说明页 | notes + 下载/暂不/不再提醒 | 点下载才开始下 |
| C | 软强制 | `force_update` 忽略 snooze，可暂不更新 | 重启再弹 |
| D | 后台 | RDS + admin + `GET /desktop/update` | 超管可保存 |

---

## RC-2026-08-08-06 — 桌面检查更新：应用内下载安装

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | 线上清单仍为示例且仅打开浏览器，检查更新几乎总显示「已最新」、无法应用内安装 |
| 范围 | 清单字段/同步脚本、异步检查与下载、进度 UI、完成后启动 Setup |
| 主要落地 | `app/desktop_updater.py`、`app/main.py`、`app/ui/app.qss`、`tools/sync_desktop_update_manifest.py`、`docs/releases/*.json(.example)` |
| 验收 | 本地版本低于清单：可下载；进度/悬浮百分比可还原；完成后可安装；清单不高于本地：提示已最新；生产 stable.json 的 `download_url` 可 200 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 异步检查 | `ManifestCheckWorker` + semver 比较 | UI 不卡死；文案与通道一致 |
| B | 应用内下载 | `%LOCALAPPDATA%/…/updates/`；可选 sha256 | 取消删 partial；校验失败提示 |
| C | 进度 UI | 对话框进度条；缩小→右下角 `%` 胶囊 | 点击胶囊还原 |
| D | 安装 | 完成后询问；`QProcess.startDetached` Setup | 可不强制退出主程序 |
| E | 清单同步 | `sync_desktop_update_manifest.py` → `/var/www/uavrc/releases/` | 发版后 stable.json 非示例 |

---

## RC-2026-08-08-05 — EMMC U3 PLUS 图标 + 双盘卡片选择

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | 品牌图标统一；U3 常见双盘（测试座/飞线座）需可感知的卡片选择与读取页信息 |
| 范围 | 图标去底、菜单/对话框图标、扫描 PNP 标注、顶栏卡片选择器、读取设备摘要 |
| 主要落地 | `assets/emmc_u3_plus.png`、`tools/prepare_emmc_u3_icon.py`、`app/main.py`、`app/ui/app.qss` |
| 验收 | 菜单有 U3 图标；两盘分别标测试座/飞线座；卡片选择与读取页摘要一致；非 U3 盘无误标 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 专用图标 | PNG 去灰底 → assets；`_gl3224_load_icon` | 菜单/对话框可见透明图标 |
| B | 双盘标注 | USBSTOR `MASSSTORAGECLASS` 后缀 `&0/&1`（或 `VID_05E3`/MI/LUN） | Driver1=测试座，Driver2=飞线座 |
| C | 卡片选择 | 顶栏 ToolButton + Popup 卡片 | 替代纯文本下拉交互 |
| D | 读取页信息 | 摘要徽章 + 详情前置块 | 换盘即刷新，无需先读硬件 |

---

## RC-2026-08-08-04 — EMMC U3 PLUS 默认内置 + 清单可更新

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | U3 完整包约 1.2MB，默认打进安装包可离线即用；仍用清单通道热更新，无需发桌面主包。MiPi 仍仅按需 |
| 范围 | spec/build 恢复打入 GL3224；探测顺序含 BUNDLE extend；菜单「已就绪」；生产静态目录/env；发布两 zip |
| 主要落地 | `packaging/uavrc_desktop.spec`、`build_windows.ps1`、`app/main.py`、`app/desktop_addons.py`、生产 `landingpage/addons` + KV |
| 验收 | 新绿色版含 FWUpgradeTool/ustor；离线可开 U3；MiPi 主包无 ~40MB EXE；manifest 含两 id；U3 清单更高 version 时「可更新」 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | U3 默认内置 | datas 打入 `extend/GL3224…` | frozen 内含 EXE/DLL |
| B | 探测优先用户更新 | addons → vendor → BUNDLE extend → 开发 extend | 下载后用新版本 |
| C | 菜单状态 | 内置完整包 → 已就绪；可更新保留 | 不因未下载显示未就绪 |
| D | 生产分发 | 上传并 published 两 zip | 匿名 manifest + download_url 200 |
| E | MiPi 策略不变 | 仅 stub + 按需 | 主包无完整 MiPi EXE |

---

## RC-2026-08-08-03 — EMMC U3 PLUS（原 GL3224）改版与清单通道

| 字段 | 内容 |
|------|------|
| 状态 | `done`（打包策略由 RC-2026-08-08-04 改为默认内置；本 RC 保留更名/对话框/清单通道） |
| 提出日期 | 2026-08-08 |
| 动机 | 产品名改为 EMMC U3 PLUS；主路径引导厂商工具升级；建立 `gl3224_upgrade` 清单分发通道 |
| 范围 | addon 包、路径/bridge env、三页签蓝白灰 UI、文案更名 |
| 主要落地 | `extend/GL3224…/.uavrc_addon.json`、`app/addons_stub/gl3224_upgrade/`、`app/main.py`、`tools/gl3224_bridge_x86.py` |
| 验收 | 下载/更新后可厂商升级；开发 extend 仍可用；菜单不再显示「GL3224 固件升级」 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 清单通道 | id=`gl3224_upgrade`；`UAVRC_GL3224_VENDOR_ROOT` | 清单下载安装后路径可用 |
| B | 更名 | 菜单/对话框/tooltip → EMMC U3 PLUS | 无菜单级「GL3224 固件升级」 |
| C | 对话框改版 | 状态/固件/升级；蓝 `#2563EB` | 主 CTA 为厂商升级 |
| D | 打包（已修订） | 见 RC-04：默认内置完整包 | 新绿色版含厂商 EXE/DLL |
| E | 高级自研刷写 | 折叠保留 | 预检后仍可 ustor 刷写 |

---

## RC-2026-08-08-02 — 桌面拓展按需下载（Addon On-Demand）

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-08 |
| 动机 | 主安装包避免携带约 40MB 第三方 EXE；完整包由站点静态分发、桌面无鉴权按需下载 |
| 范围 | zip 规范、API/管理页、静态落盘、桌面下载校验解压、MiPi 对接、打包去完整树 |
| 主要落地 | `backend/api/app/desktop_addons.py`、`app/desktop_addons.py`、`app/addons_stub/`、`tools/pack_desktop_addon.py`、`admin.html`、`docs/DESKTOP_ADDONS.md` |
| 验收 | 合规 zip 上传得 URL+sha256；匿名 GET；桌面下载后可启动；同 version 不重复下；卸载后回未下载且检测桩可用 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 强制 zip 结构 | `.uavrc_addon.json` + exe + required_paths | 不合规拒收明确错误 |
| B | 公开清单 | `GET /addons/manifest` | 无需鉴权 |
| C | 管理上传 | `POST /admin/addons/upload` + 静态目录 + KV | 返回 URL/sha256 |
| D | 桌面安装 | sha256 + 解压到 `USER_DATA_DIR/addons/{id}` | 可启动；状态机就绪/可更新 |
| E | MiPi 样板 | 检测桩驱动；对话框下载/卸载 | 未下载仍可探驱动/硬件 |
| F | 打包瘦身 | spec 打 stub；Inno 去掉完整 MiPi | 主包无明显 40MB EXE |

---

## RC-2026-08-08-01 — MiPiTester Plus 可选拓展（过渡期）

| 字段 | 内容 |
|------|------|
| 状态 | `done`（分发方式由 RC-2026-08-08-02 改为按需下载） |
| 提出日期 | 2026-08-08 |
| 动机 | 代理商授权自研；原厂多版本/缺陷多且无 SDK；需可选安装第三方编程器工具，并为后续自有 UI/协议留文件入口 |
| 范围 | 桌面工具菜单、extend 资源、打包排除绿色版 EXE、工作区辅助 |
| 主要落地 | `app/main.py`、`extend/MiPiTester Plus/`、`packaging/uavrc_desktop.spec`、`docs/MIPI_TESTER_ADDON.md` |
| 验收 | 未装完整包主功能正常；按需下载或本地 extend 后可启动；驱动安装有反馈；onefile 体积不含 ~36MB 官方 EXE |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 可选安装 | 按需下载（见 RC-02）；绿色版不打入 EXE | 绿色版无该 EXE |
| B | 外启官方工具 | 菜单探测路径 + `startDetached` 工作目录=工作区 | 能打开官方 GUI |
| C | 宿主文件入口 | 选 `.bin/.xml/.ini` 复制到 `workspace/mipi_io/` | 路径就绪并提示在官方工具中选择 |
| D | 驱动助手 | 提升 `pnputil`；INF 可来自完整包或检测桩 | 成功/失败有明确提示 |
| E | 协议自研 UI | 后续里程碑（本 RC 不交付设备读写闭环） | 文档标明过渡期 |
| F | 驱动/硬件状态 | 菜单后缀 + 对话框显示；探测 VID/PID 与 CYUSB3 | 插拔/装驱动后状态可更新 |
| G | 资源包 20250707 | 同步 `testMipiTester20250707`；zip 上传分发 | 目录完整 |
| H | 读写落工作区 | 启动 CWD=`mipi_io`；`Backups`/`UAVRC_mipi_io` 目录联接 | 官方读取/备份进工作区 |
| I | 可配 mipi_io | 设置 `paths/mipi_io_dir` | 改路径后对话框/联接/启动一致 |
| J | 复制路径 | 工作区页一键复制 | 可粘贴到官方文件对话框 |
| K | 多文件导入 | `getOpenFileNames` + 列表；重名不覆盖 | 一次导入多个 bin/xml/ini |
| L | 三页签分层 | 状态 / 工作区 / 启动 | 不拥挤；底栏启动可达 |
| M | 官方品牌感知 | `assets/mipi_tester.ico`；局部 `#C62828` 点缀 | 菜单/窗体有 ico |

---

## RC-2026-08-07-01 — 登录验证码态 / 零容量警示 / 商店图标 / 添加应用表单

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-07 |
| 动机 | 验证码可重复连点；容量 0 仍显示绿色易误操作；商店无图标；添加本地应用字段限制不清晰且浏览按钮风格不一致 |
| 范围 | 桌面授权登录、设备连接徽章、应用管理本地/商店图标、管理后台商店表单 |
| 主要落地 | `app/main.py`、`app/ui/icons.py`、`app/web_platform/app_management.py`、`backend/api/app/main.py`、`admin.html` |
| 验收 | 发送验证码 60s 倒计时；容量 0 黄态且读写禁用；后台填 `icon_url` 后桌面可见图标；添加应用表单有限制说明且浏览按钮圆角 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 发送验证码后按钮态 | 成功后禁用 +「重新发送(Ns)」60s | 倒计时内不可连点 |
| B | 容量 0 警示 | badge=`warning` 黄态「已连接 · 无容量」；`size_bytes<=0` 禁用分析/读写 | 不显示纯绿色「已连接」 |
| C | 商店图标 | API/管理页 `icon_url`；桌面缓存 `config/web_app_icons/` | 同步/安装后列表显示图标 |
| D | 添加本地应用 | 字段占位+限制文案；浏览=`QPushButton` ghost 圆角；图标复制进缓存 | 与 OK/Cancel 风格一致 |

---

## RC-2026-08-06-03 — 会员 / 卡密授权冲突策略

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-06 |
| 动机 | 有限期应叠期；永久不可再买；卡密再买会员需权益对比与风险确认 |
| 范围 | 后端发货/预览/下单拦截；桌面续费页；契约与客服话术 |
| 策略 | 永久=`expire_at` 空且有效 → 禁购；有限期叠期；`max_devices` 随所购套餐；购前 `purchase-preview` + `confirm_risks` |
| 主要落地 | `membership_core.py`、`backend/api/app/main.py`、`app/main.py`、`API_CONTRACT` §7.0.5、`ADMIN_SUPPORT` |
| 验收 | 周→月叠期；永久 UI/API 禁购；卡密降设备上限有确认；未确认 `PAY_011` |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 有限期购买叠期 | `compute_stacked_expire_at` / `_grant_license_to_user` | 未过期再买，到期=原到期+套餐天 |
| B | 永久不可买 | `_is_permanent_license`；`PAY_010`；桌面灰按钮 | 续费页不可下单 |
| C | 卡密再买对比风险 | `GET /membership/purchase-preview`；桌面确认框；`confirm_risks` | 降设备上限需确认；未确认 `PAY_011` |

---

## RC-2026-08-06-02 — 支付回调稳定性 / 商店 RDS 持久化 / 管理页修复

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-06 |
| 动机 | 生产联调：已付未发货（notify 500）、发版丢商店、支付配置保存 JS 崩溃 |
| 范围 | API 依赖与回调、商店 KV、admin.html、运维/客服文档 |
| 主要落地 | `python-multipart`；`app_kv_config`（`store_apps`/`store_allowlist`）；`planLifeFen`；`PAYMENT_MERCHANT_APPLY` §7 等 |
| 验收 | notify 假表单不再 500（验签失败为 400）；重启后 `[STORE] loaded … from RDS`；管理页可保存含永久版价格 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 支付宝异步通知可用 | 安装 multipart；urlencoded 兜底；`[ALIPAY_NOTIFY]` 日志 | 真付后订单变 `paid`；桌面刷新会员 |
| B | 商店不因重启丢失 | 读写 `app_kv_config`；可选 `restore_store_kv_server.py` | 重启后 manifest 与管理页一致 |
| C | 支付配置可保存 | id=`planLifeFen`；`elVal`/`setElVal` 空安全 | 保存无 JS null；配置可再读出 |

---

## RC-2026-08-06-01 — 桌面核心工具会员订阅（周/月/年/永久）

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-06 |
| 动机 | 自助付费开通授权，替代纯卡密路径；按档位限制设备数并支持设备锁定管理 |
| 范围 | 仅桌面核心工具功能位；**不含**浏览器商店 WebView 应用 |
| 套餐 | 周 ¥9.9 / 月 ¥25 / 年 ¥199 / 永久 ¥299；设备 1/3/3/5；首注赠周会员 |
| 支付 | 支付宝/微信 Native（扫码）；后台可配商户信息；`PAYMENT_MOCK` 联调 |
| 设备 | 登录占位；锁定不被顶；满员全锁返回 `LIC_003` |
| 主要落地 | `backend/api/app/membership_core.py`、`main.py`、`rds_core.py`、`admin.html`、`app/main.py`、契约与 `.env.example` |
| 验收 | 新用户登录获赠周会员；续费扫码（MOCK）发货；设备列表锁定/终止；管理端改价与订单标记支付 |

---

## RC-2026-08-04-01 — 桌面端轻量极简视觉与交互减负

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-04 |
| 关联计划 | 桌面端视觉重设计（参考 365 类客户端） |
| 动机 | 原界面偏粗糙，顶栏/操作条控件过载，缺少统一主题 |
| 范围 | 设计 tokens + QSS 壳层、设备页卡片化、分区/镜像操作条重组、设置与应用管理对齐 |
| 主要落地 | `app/ui/theme.py`、`app/ui/app.qss`、`app/main.py`、`app/web_platform/app_management.py` |
| 验收 | 首屏无按钮墙；分区页首屏主路径可见按钮 ≤5；统一圆角/色板；无紫渐变 |

---

## RC-2026-08-04-02 — 壳层细节修正（菜单 / 连接态 / 导航图标与动效）

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-04 |
| 动机 | 视觉重设计后若干细节需修正，提升质感与辨识度 |
| 变更点 | 见下表 |
| 主要落地 | `app/ui/app.qss`、`app/ui/icons.py`、`app/main.py`、本文件 |
| 验收 | 见各变更点子验收 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 上方菜单去掉硬白边/方角阴影感，改为玻璃毛边 | `QMenu` 半透明底 + 柔边；`NoDropShadowWindowHint` + 圆角；选中项淡蓝底 | 弹出菜单无厚重白底板感，边缘柔和 |
| B | 「已连接」不用按钮式徽章 | SVG 设备状态图标 + 纯文字；无底框 | 顶栏中部看起来像状态指示，而非可点按钮 |
| C | 导航 SVG 深色重设计，选中高辨识 | `app/ui/icons.py` 深色线框；选中主题蓝描边/填充 | 五项导航一眼可辨；选中态明显 |
| D | 折叠/展开物理动效；折叠后图标居中 | 宽度 `OutCubic` 动画；折叠态自定义 Delegate 居中绘制图标 | 折叠过程顺滑；收起后图标水平居中 |

---

## RC-2026-08-04-03 — 导航选中色与应用管理卡片化

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-04 |
| 动机 | 导航选中图标蓝+近黑对比差；应用管理列表矮单行、工具栏拥挤，与壳层 contentCard / pill 语言不一致 |
| 范围 | 导航选中 SVG 配色；应用列表加高卡片；应用管理左右 contentCard 与浏览器 SVG 工具条疏朗化 |
| 主要落地 | `app/ui/icons.py`、`app/web_platform/app_management.py`、本文件 |
| 验收 | 见下表 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 导航选中态蓝+浅灰，无近黑强调 | `nav_icon(selected=True)`：主描边 `#2563EB`，次级线 `#9CA3AF`，填充 `rgba(37,99,235,0.12)` | 选中图标仅蓝与浅灰，一眼可辨 |
| B | 应用列表加高卡片 | 行高约 84；40px 圆角图标槽；标题+来源 pill；描述/桥接状态分行；选中描边 `#2563EB` | 每项分层清晰，不再挤成单行 |
| C | 应用管理左右卡片与工具栏疏朗 | 左/右 `contentCard`；浏览器按钮改用 `browser_nav_icon`；ghost/pill 统一；splitter 左宽约 240 | 留白清晰，按钮风格与设备/分区页一致；安装/卸载/桥接行为不变 |

---

## RC-2026-08-04-04 — 授权登录分态引导

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-04 |
| 动机 | 「登录与授权」七按钮混排、不区分登录态，用户认知负担高；已授权仍需手动查状态/刷新令牌 |
| 范围 | 授权中心三态分屏（登录 / 卡密授权 / 账号摘要）、打开与登录后静默同步授权、去掉手动刷新令牌与查询授权 |
| 主要落地 | `app/main.py`（`on_open_auth_center`、`_sync_license_silent`、`_clear_auth_state`）、本文件 |
| 验收 | 见下表 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 未登录引导邮箱登录/注册 | Login 页：邮箱+验证码；文案标明可自动注册；后端地址收入「高级」 | 未见刷新令牌/查授权/卡密混排 |
| B | 已授权自动进入授权态 | 打开对话框与登录成功后静默 `GET /licenses/current`；`active` → Account | 已授权用户点顶栏直接见账号摘要 |
| C | 已登录展示邮箱与授权；保留换卡密/退出 | Account 摘要卡；无手动刷新令牌；「更换卡密」「退出登录」 | 信息可读；换卡密回 Activate；退出回 Login |
| D | 登出不崩溃 | `_clear_auth_state` 改用 `_refresh_action_buttons_by_state` | 退出登录后顶栏与功能门控正常 |

---

## RC-2026-08-05-01 — 全应用可编辑悬停提示

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-05 |
| 动机 | 按钮/菜单缺少使用指引；文案需能在工程文件中随时修改 |
| 范围 | 顶栏、导航、分区/镜像/全盘、菜单、设置、授权中心、应用管理；中英双语悬停 tip |
| 主要落地 | `config/ui_tooltips.json`、`app/ui/tooltips.py`、`app/main.py`、`app/web_platform/app_management.py` |
| 验收 | 见下表 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 悬停提示文案可工程内编辑 | `config/ui_tooltips.json`（`zh`/`en`）；`_meta.wake_up_ms` / `show_ms` 可调延迟 | 改 JSON 后重启即可生效；键名不变只改正文 |
| B | 主界面与菜单全量挂载 | `MainWindow._apply_ui_tooltips`；语言切换重刷；缺授权 tip 优先于目录 tip | 鼠标停留后出现帮助文案 |
| C | 应用管理与对话框 | `apply_ui_tooltips`；设置/授权控件按 key 绑定 | 添加/更多/浏览器/商店按钮均有 tip |

---

## RC-2026-08-05-02 — WebView 导航白名单后台配置

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-05 |
| 动机 | 商店上架新域名/路径时改本地白名单不便；需运维在后台配置并随同步下发 |
| 范围 | 后端商店 API、管理页、桌面同步商店、部署/验收文档 |
| 主要落地 | `backend/api/app/main.py`、`admin.html`；`app/web_platform/app_management.py`、`allowlist.py`；`ADMIN_SUPPORT` / `API_CONTRACT` / `README_DEPLOY` §7.3 |
| 验收 | 见下表 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 后台可配白名单 | `_STORE_ALLOWLIST`；上架按 `entry_url` 自动写入；admin CRUD | 管理页「导航白名单」可增删 |
| B | 客户端同步生效 | `manifest.allowlist` → `config/web_allowlist.json` + reload | 同步后新 path 可安装/打开 |
| C | 部署文档可验收 | `README_DEPLOY` §7.3；`test_admin_release.py` 检查 manifest；商店清单持久化见 RC-2026-08-06-02 | 发版自检通过且 curl manifest 含 entries；重启不丢 |

---

## RC-2026-08-05-03 — 读写准备进度与完成提示

| 字段 | 内容 |
|------|------|
| 状态 | `done` |
| 提出日期 | 2026-08-05 |
| 动机 | 读写准备阶段无反馈易被误认为假死；完成后无用时与下一步引导 |
| 范围 | `gpt_tool` STAGE 输出；共享 `_run_cmd_with_progress` 不定进度/阶段；成功完成卡片（用时；读完可开目录） |
| 主要落地 | `tools/gpt_tool.py`、`app/main.py`、本文件 |
| 验收 | 见下表 |

### 变更明细

| ID | 需求 | 实现要点 | 验收 |
|----|------|----------|------|
| A | 准备阶段可见 | `STAGE` 行；进度条不定模式；阶段文案（准备/解析GPT/测速/传输/校验） | 首包 PROGRESS 前 footer 已在动、有文案 |
| B | 读完可开目录 | `_present_io_done_dialog` + 用时；导出/全盘读提供「打开所在文件夹」 | 成功弹窗含用时，可读完开目录 |
| C | 写完仅确认 | 写入/备份写入/恢复成功弹窗无打开目录 | 写成功有完成与用时，无多余下一步 |

---

## 如何新增一条变更

1. 复制上方模板，编号 `RC-YYYY-MM-DD-NN`。  
2. 写清动机、范围、落地文件、验收。  
3. 实现完成后把状态改为 `done`，并在 [`TRACKING.md`](TRACKING.md) 增加一条短索引（可选）。  
4. 若影响对外发布，同步摘要到 `CHANGELOG.md`。
