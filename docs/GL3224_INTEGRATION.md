# EMMC U3 PLUS（GL3224）固件升级集成（ustor.dll 桥接）

> **Windows-only**：固件升级依赖 x86 `ustor.dll` 与厂商 `FWUpgradeTool.exe`。macOS 若设备以 Mass Storage 枚举，可走磁盘 GPT 读写，但**无固件升级**；见 [`MAC_CLIENT.md`](MAC_CLIENT.md)。

## 产品命名

- **用户可见名称**：EMMC U3 PLUS（菜单 / 对话框 / tooltip）
- **稳定 addon id**：`gl3224_upgrade`（默认内置 + 清单可更新，见 [`DESKTOP_ADDONS.md`](DESKTOP_ADDONS.md)）
- **仓库目录名**（兼容历史）：`extend/GL3224 update tool v1.0/`

## 分发与主路径

- **默认内置**：绿色版/Setup 打入 `extend/GL3224 update tool v1.0`（含 `FWUpgradeTool.exe` / `ustor.dll`，约 1.2MB），离线即可升级。
- **可更新**：管理端上传同 id 新 version zip；桌面清单发现更高版本时提示「可更新」，下载覆盖到 `{USER_DATA_DIR}/addons/gl3224_upgrade/`（优先于内置）。
- 仍保留检测桩 `app/addons_stub/gl3224_upgrade/`；运行时完整包探测优先于桩。
- 桥接通过环境变量 `UAVRC_GL3224_VENDOR_ROOT` 定位厂商目录。
- **主 CTA**：打开 / 引导厂商 `FWUpgradeTool.exe` 升级；自研 `ustor` 刷写保留为高级项。
- **厂商升级按钮门控**（RC-2026-08-12-05）：拓展包资源就绪（`FWUpgradeTool.exe` / `ustor.dll` / Config 等）即可点「开始升级（厂商工具）」；**不依赖** `gl3224-detect` / `gl3224-preflight` 通过。检测与预检仅更新状态卡与匹配建议；自研 ustor 仍须预检通过。
- 对话框：状态 / 固件 / 升级三页签，蓝白灰主题（`#2563EB`）。
- **品牌图标**：`assets/emmc_u3_plus.png`（由 `extend/.../app_icon_3.png` 去底生成，脚本 `tools/prepare_emmc_u3_icon.py`）；菜单「工具 → EMMC U3 PLUS…」与升级对话框共用。

## 双盘通道（测试座 / 飞线座）

接入 EMMC U3 PLUS 时，Windows 通常枚举出 **两个** `PhysicalDrive`。注意：磁盘级 `Win32_DiskDrive.PNPDeviceID` 多为 **USBSTOR**，**不一定**带 `VID_05E3`（VID 在父级 USB 复合设备上）。

打包态设备探测通过 `run_gl3224_bridge_x86.ps1` 启动 32 位桥接。包装器会在最终 JSON 前输出运行时诊断行，因此桌面端必须提取最后一条含 `ok` 的 JSON，而不能直接解析全部 stdout；首次下载/初始化 x86 运行时允许 60 秒。

**UI 线程约束**（RC-2026-08-12-04）：

| 调用点 | 要求 |
|--------|------|
| 「重新检测」`gl3224-detect` | 后台线程；UI 更新状态/combo/日志 |
| 「预检」`gl3224-preflight` | 同上；检测成功后自动预检亦不得回 UI 线程同步跑 |
| 升级后复检（厂商结束 / 自研结束） | 同上（`_run_postcheck_async`） |
| 厂商目录物化 | onedir 可写安装树就地使用；仅 `_MEIPASS` 只读源才复制到 `{USER_DATA_DIR}/vendor/` |

禁止在 UI 线程 `subprocess.check_output` 跑上述桥接；否则打包后首次拉起 x86 运行时会整窗卡死。客服话术见 `backend/docs/guides/ADMIN_SUPPORT.md`；验收见 `QA_ACCEPTANCE` §4.0.0b。

实机常见形态：

```text
USBSTOR\DISK&VEN_GENERIC&PROD_MASSSTORAGECLASS&REV_1209\000000001209&0   → Driver1
USBSTOR\DISK&VEN_GENERIC&PROD_MASSSTORAGECLASS&REV_1209\000000001209&1   → Driver2
```

| 通道 | 用户含义 | 识别规则 |
|------|----------|----------|
| **Driver1 · 测试座** | 放置 eMMC 颗粒/模组 | USBSTOR + `MASSSTORAGECLASS`（或 PNP 含 `VID_05E3`），实例后缀/`MI`/`LUN` 为 **0**；否则同序列号组内按盘号升序第 1 个 |
| **Driver2 · 飞线座** | 飞线接主板 eMMC | 同上，后缀/`MI`/`LUN` 为 **1**；或同组第 2 个 |

桌面扫描后：顶栏以**卡片列表**选择磁盘（展示设备名 + U3 通道徽章）；「读取设备」页摘要/详情同步显示设备族与驱动类型说明。非 U3 签名磁盘不贴标签。

视觉区分：卡片底白/灰；**图标**为通道色线框 + 浅灰圆角底；**识别徽章**为通道色浅底 + 色字（与图标分层，不融为一体）。

| 通道 | 图标 | 徽章 | 语义 |
|------|------|------|------|
| Driver1 测试座 | 蓝线 `#2563EB` + 灰底 `#F3F4F6` | 蓝底 `#DBEAFE` | 芯片坐落在测试座托架中 |
| Driver2 飞线座 | 青线 `#0F766E` + 灰底 `#F3F4F6` | 青底 `#CCFBF1` | 芯片经飞线接到主板焊盘 |

## EMMC ISP PLUS（读卡器，无双通道）

另一类桌面读卡器识别为 **EMMC ISP PLUS**，**不**区分测试座/飞线座。

实机常见形态：

```text
USBSTOR\DISK&VEN_MULTIPLE&PROD_CARD__READER&REV_1.00\058F63666438&0
FriendlyName: Multiple Card  Reader
Model: Card  Reader
```

| 项 | 规则 |
|----|------|
| 识别 | USBSTOR 含 `VEN_MULTIPLE` + `CARD__READER` / `CARD_READER`；或友好名含 `Multiple Card` + `Reader` |
| 展示 | 产品名 `EMMC ISP PLUS`；橙色线框图标 + 浅橙徽章；顶栏仅显示设备名+容量 |

## 现状结论

`extend/GL3224 update tool v1.0/ustor.dll` 为 **32 位 (x86)** DLL（PE Machine=0x14c）。

因此：

- 64 位 Python/主程序进程 **无法直接 `ctypes.WinDLL()` 加载**，会报 `WinError 193`（位数不匹配）。
- 深度集成的可落地方式是：**x86 子进程桥接层**专门加载 DLL，对外提供稳定的 JSON CLI/IPC 接口；主程序通过 subprocess 调用。

## 目录与组件

- `extend/GL3224 update tool v1.0/`（开发 / 打 zip 源）
  - `.uavrc_addon.json`：`id=gl3224_upgrade`，`name=EMMC U3 PLUS`
  - `FWUpgradeTool.exe`：厂商 GUI 工具（主升级路径）
  - `ustor.dll`：核心升级/存储通信库（x86）
  - `Config/`：Flash/写入流程参数与固件资源
- `app/addons_stub/gl3224_upgrade/`：检测桩（无 EXE/DLL）
- `tools/gl3224_bridge_x86.py`
  - 需在 **32 位 Python** 下运行
  - 输出 JSON 到 stdout，便于主程序解析与展示
  - 支持 `UAVRC_GL3224_VENDOR_ROOT`

## 快速自检

在 32 位 Python 环境下：

```powershell
python tools\gl3224_bridge_x86.py probe --repo-root .
python tools\gl3224_bridge_x86.py list-exports --repo-root .
python tools\gl3224_bridge_x86.py ustor-smoke --repo-root .
python tools\gl3224_bridge_x86.py ustor-open-close --repo-root . --index 0
```

预期：

- `probe` 返回 `python_bits: 32`
- `list-exports` 中关键符号应大部分 `found`

## 打包为可分发的 x86 EXE

建议使用 **独立的 32 位 Python** 来打包，避免与主程序 64 位环境冲突。

```powershell
# 在 32 位 Python 环境中执行
powershell -ExecutionPolicy Bypass -File tools\build_gl3224_bridge_x86.ps1
```

成功后产物为：

- `dist/gl3224_bridge_x86.exe`

## 无需安装 32 位 Python：一键拉起 x86 运行时（推荐用于开发验证）

仓库已提供脚本会自动下载 **Python x86 embeddable** 到 `.cache/`，用于执行桥接层（不依赖 pip）。

```powershell
# 运行 x86 解释器执行桥接层
powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 -Cmd probe
powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 -Cmd ustor-smoke
powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 -Cmd ustor-open-close -Index 0
```

也可以读取 Flash ID（常用于确认 SPI Flash 型号/兼容性）：

```powershell
powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 ustor-read-flashid 0
```

## 识别 “1209/153x” 并匹配固件包

厂商 GUI 中出现的 `1209 / 1532 / 1536 / 1539` 这类字样，实践上常来自系统枚举的 InstanceId（例如 `...\\000000001209`），并用于选择 `Config/*.bin` 中同名固件包。

桥接层提供高层命令：

```powershell
python tools\gl3224_bridge_x86.py --repo-root . gl3224-detect
# 或 x86 runtime
powershell -ExecutionPolicy Bypass -File tools\run_gl3224_bridge_x86.ps1 gl3224-detect
```

输出 JSON 中：

- `genesys_devices[].tail_id`：提取到的 4 位尾号（如 `1209`）
- `config_bins`：仓库内可用的固件包（如 `1209.bin`）
- `matches`：自动匹配结果（如 `1209 -> 1209.bin`）

## 下一步（实现升级能力）

桥接层后续需要补齐以下能力（建议按这个顺序做）：

1. **设备枚举**
   - 基于 `UstorCreateDeviceList` / `USBVF_CreateDevList` 系列函数，找到 GL3224 对应设备
   - 当前已提供 `usb-scan`：可先用 USB VID/PID 粗筛（Genesys Logic 常见 VID=05E3）
2. **打开设备 + 读取信息**
   - `UstorOpenDevice` / `UstorGetUfdFwInfo` / `UstorReadFlashID` 等，确认“可升级”
3. **固件写入流程**
   - 以厂商 `Config/*.bin` 为固件输入
   - 调用 `UstorEraseExternalROM` / `UstorWriteFirmware` 等完成升级
4. **进度回传**
   - 若 DLL 提供进度回调则直接绑定；否则按块写入时主动回传阶段/百分比

主程序侧建议对接成一个“任务”（与现有读写任务一致）：显示阶段、速度、ETA（如适用）、可中止（中止需要桥接层支持）。

