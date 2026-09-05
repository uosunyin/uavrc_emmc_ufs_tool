# MiPiTester Plus 拓展模块

> **Windows-only**：官方 EXE + CYUSB3 驱动；无 macOS 官方工具。Mac 菜单禁用，见 [`MAC_CLIENT.md`](MAC_CLIENT.md)。

## 定位

- **可选拓展**：面向持有 MiPiTester Plus 编程器（Cypress USB `VID_04B4` / `PID_9136`、`PID_00F3`）的用户。
- **不替代** UAVRC 自有 eMMC/UFS 读写通路。
- 商务前提：代理商授权自研；原厂**无 SDK**。当前交付为**过渡期外启官方工具** + 宿主工作区辅助；自有协议/UI 另立项。
- **分发方式**：完整官方工具包走**桌面拓展按需下载**（见 [`DESKTOP_ADDONS.md`](DESKTOP_ADDONS.md)）；安装包仅含检测桩。

## 目录

### 仓库 / 开发完整包

```text
extend/MiPiTester Plus/
  .uavrc_addon.json
  MiPiTester Plus.exe
  MIPIPlus-drive/          # CYUSB3 INF/SYS/CAT
  Properties/
  res/
assets/mipi_tester.ico     # 菜单/对话框官方图标（常驻）
app/addons_stub/mipi_tester_plus/   # 检测桩（驱动 + stub meta，无 EXE）
```

### 用户本机（按需安装后）

```text
{USER_DATA_DIR}/addons/mipi_tester_plus/   # 解压后的完整包
{USER_DATA_DIR}/config/desktop_addons_state.json
```

宿主探测顺序（命中官方 EXE 即视为可启动）：

1. 设置键 `paths/mipi_addon_dir`（手动指定）
2. `{USER_DATA_DIR}/addons/mipi_tester_plus/`（按需下载）
3. `{USER_DATA_DIR}/vendor/MiPiTester Plus/`（兼容手动放置）
4. 开发态 / 旁路 `extend/MiPiTester Plus/`

未下载完整包时：检测桩仍可装驱动；菜单/状态页仍探测驱动与硬件。

## 打包策略

| 产物 | 内容 |
|------|------|
| 绿色版 onefile | **检测桩** `addons_stub` + `assets/mipi_tester.ico`；**无**官方 EXE（spec 过滤勿用 `"mipi_tester"` 子串，会误删二者） |
| Setup（Inno） | **不再**附带完整 MiPi 文件树；用户在桌面内「下载并安装」 |

运维上传：

```powershell
python tools/pack_desktop_addon.py
# 管理后台「桌面拓展」上传 dist/addons/mipi_tester_plus_20250707.zip
```

## 桌面入口

菜单：**工具 → MiPiTester Plus（未下载 · 驱动… / 驱动已装 · 已接入）…**

对话框三页签：

| 页签 | 内容 |
|------|------|
| 状态 | 拓展资源 / **拓展包（未下载·已就绪·可更新）** / USB 驱动 / MIPI 接入；下载并安装、卸载本地包、刷新、装驱动 |
| 工作区 | 路径展示、复制路径、打开文件夹、多文件导入 |
| 启动 | 指定拓展目录、启动说明 |

底栏「启动官方工具」与「关闭」。点缀色 `#C62828`。

### 工作区路径

- 设置键：`paths/mipi_io_dir`（**设置 → 路径 → MiPi 工作区目录**）
- 默认：`{WORKSPACE_DIR}/mipi_io`
- 启动时 CWD = 该目录；并创建联接  
  - `…/Backups` → `{mipi_io}/Backups`  
  - `…/UAVRC_mipi_io` → `{mipi_io}`  

当前完整包版本标签：`20250707`（来源 `analysis_results/mipi_tool/testMipiTester20250707`）。

## 授权归档（运维自填）

| 项 | 填写 |
|----|------|
| 授权协议编号 / 日期 | |
| 是否允许再分发官方 EXE | |
| 是否允许再分发 CYUSB3 驱动 | |
| 是否允许自研兼容上位机 | 是（代理商自研） |
| 商标使用限制 | |
| 金样官方工具版本 | |
| 测试硬件批次 | |

## 后续里程碑（协议自研）

1. USB 行为摸底与最小读/写闭环（对照金样官方工具）。
2. 通信层（可参考 GL3224 x86 子进程桥接形态）。
3. UAVRC 设计系统下的拓展 UI，默认路径切离官方 EXE。

详见 `docs/GL3224_INTEGRATION.md`（桥接形态参考，非同一 DLL）。
