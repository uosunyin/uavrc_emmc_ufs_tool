# 文件图谱（设备档案）开发维护说明

独立维护文档：描述桌面端「以设备为中心」的文件关联能力。云端同步细节见 [`REQUIREMENTS_CHANGES.md`](REQUIREMENTS_CHANGES.md) RC-2026-08-09-02 与 [`backend/docs/API_CONTRACT.md`](../backend/docs/API_CONTRACT.md)「用户云空间」。  
「在访达/资源管理器中显示」已支持 Windows / macOS（`open -R`）/ Linux；Mac 路径与打包见 [`MAC_CLIENT.md`](MAC_CLIENT.md)。

## 1. 目标与痛点

| 传统 workspace | 文件图谱 |
|----------------|----------|
| 仅有文件夹包含关系 | 设备实体为中心，文件为关联节点 |
| 复制/备份后难追溯所属设备 | `belongs_to` / `copy_of` / `backup_of` 等边 |
| 换机后路径与设备上下文丢失 | 可导出档案元数据；云同步后缺文件标 `missing` |

## 2. 模块结构

```text
app/file_graph/
├─ store.py      # SQLite：entities / files / links
├─ scanner.py    # QThread 扫描：指纹副本、备份命名、MiPi 目录
├─ page.py       # QWebEngineView + QWebChannel（fileGraphHost；仅本地资源，禁止访问远程 URL）
└─ web/
   ├─ index.html
   ├─ graph.js
   ├─ vis-network.min.js   # 离线
   └─ version.json         # 前端资源版本（改 UI 必 bump）
```

云同步客户端（非本模块核心，但衔接点）：`app/cloud_sync/`（profile 序列化、vault 上传下载）。

## 3. 数据模型

本地库：`{USER_DATA_DIR}/config/file_graph.db`（开发期常见为仓库旁 `config/file_graph.db`）。

| 表 | 要点 |
|----|------|
| `entities` | 设备中心；`type`；`match_keys_json`（盘序列号 / PNP / 机型 / MiPi 序列号等） |
| `files` | `path` 为相对 workspace 的逻辑路径；`fingerprint`；`missing` |
| `links` | `src/dst` + `relation` + `source` + `confidence`（含 `pending`） |

路径语义：`store.resolve_path` 将逻辑路径映射到当前 workspace 根；换机后只要相对布局一致即可回填。

指纹：快速抽样哈希（见 `store`），用于副本边与云端秒传（云端以完整 sha256 为准）。

## 4. 自动登记与扫描

- **钩子**：`MainWindow._file_graph_record` — 分区导出/批量、写前备份、全盘读、镜像提取/备份等落盘后调用 `store.record_output`。
- **扫描**：图谱页「立即扫描」→ `ScanController`；规则含指纹副本、`{name}_{timestamp}.ext` 备份名、MiPi `序列号+时间戳` 目录；新边可为 `pending`，用户确认后升为 `confirmed`。

## 5. UI

- 导航键 `graph`（stack index 5）；页脚（进度/日志）在图谱页隐藏。
- 左：设备列表；中：vis-network；右：节点详情（备注、关联、云同步按钮）。
- **首屏按需加载**：初次进入只返回/绘制设备档案节点，不查询文件、关系和 missing 状态，也不拉完整云文件索引；点左侧设备后才加载该设备文件及副本/备份/提取关系。「显示未关联」是用户明确触发的全量文件视图。
- **禁止**在 Qt WebEngine 中使用原生 `<select>`（会撑大页面）；使用自绘下拉（`version.json` ≥ 1.0.2）。
- 资源热更新：`version.json` + 资源 mtime 生成 stamp；`getWebAssetVersion` / `reloadWebUi`；进入导航时若 stamp 变化自动重载 HTML。打包态轮询 30s，开发态 8s（首屏懒加载见 `version.json` ≥ 1.0.15）。
- **绘制性能（macOS 尤甚）**：`belongs_to` 布局参数与 `smooth: continuous`、hover 高亮**均不得改动**。副本/备份/提取等文件间边必须进入 `get_graph`（沿 `copy_of` / `backup_of` / `extracted_from` / `modified_from` 把对端文件也纳入节点）；这些边用 `curvedCW`/`curvedCCW` 错开，避免叠在「属于」曲线上。直线边会把多重关联画成一条，禁止。静置后 `stopSimulation()` 与 GPU 光栅仍只做性能，不改数据裁剪。

## 6. 与云同步的衔接

| 层 | 内容 | 入口 |
|----|------|------|
| A 档案 | entities/files/links JSON（文件默认标 missing） | 设置「上传/拉取档案」；左侧「设备档案」旁云下载图标；登录后「一键恢复」；**写入前多选设备**（未勾选本机不动） |
| B 本体 | workspace 大文件；指纹去重 | 图谱「同步到云端 / 从云端恢复」；向导按设备批量下载 |
| 落盘冲突 | 目标已存在 | 逐文件：**覆盖 / 跳过 / 另存为**（可勾选后续沿用） |
| 状态展示 | 已上云绿色线框；详情同步时间 | `vault_status` |
| 配额 / 文件管理 | 配额条、回收站 | 工具栏 / 「更多」 |
| 删云端设备 | 档案移除 + 关联 refs 软删进回收站 | 删设备时勾选并二次确认 |
| 本机静默快照 | `users/{uid}/devices/{fp}/graph_snapshot.json` | **不对用户开放**；同机重装空库自动导入 |

换机推荐路径：B 机登录 → 若云端档案更新则弹向导 → **勾选要恢复的设备** → 合并档案（missing）→ 下载所选 vault（冲突逐个确认）→ 节点可打开。  
拉取档案同样先选设备，只合并勾选子集。  
同机重装：登录后若本地图谱为空，静默导入本机 fingerprint 快照（不替代换机档案）。  
API 见 RC-2026-08-11-01 与 `/user/cloud/*`（含 `profile/entities`、`device-snapshot`、trash）。

## 7. 打包

`packaging/uavrc_desktop.spec`（Windows）与 `packaging/uavrc_desktop_macos.spec` 将 `app/file_graph/web` 打入 `file_graph/web`，并 `hiddenimports`：`file_graph*`、`cloud_sync*`。改 web 资源后务必 bump `version.json`。macOS 包须在 codesign 前修复 `QtWebEngineCore.framework` 布局（`tools/repair_macos_webengine_bundle.py`），否则一点图谱就会 SIGABRT；见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.0。

## 8. 验收清单

- [ ] 选中设备后，副本（灰「副本」）、备份（橙「备份自」）、提取（绿「提取自」）边可见；对端文件即使未直接「属于」该设备也会出现
- [ ] 初次进入只显示设备圆点，不加载文件/关系；点设备后才出现对应文件及文件间关联
- [ ] 「立即扫描」可产生副本/备份待确认边
- [ ] 节点可重命名/备注；删磁盘文件后标缺失
- [ ] 自绘下拉不撑大页面；改 `graph.js` 后进入页自动刷新
- [ ] Mac（尤其 Intel Retina）布局结束后图谱不再持续抖动；拖动/缩放可跟手
- [ ] 优化前后观感一致：节点配色/布局风格、曲线边、副本与备份多重关联仍分开可读、hover 高亮仍在
- [ ]（云）A 机上传档案 → B 机登录弹一键恢复 → 冲突可覆盖/跳过/另存 → 路径回填
- [ ] 删设备勾选删云端后，回收站可见关联 refs；未勾选则仅本地
- [ ] 同机清空本地库后登录，可静默恢复本机快照（无用户入口）

## 9. 常见问题

| 现象 | 处理 |
|------|------|
| 空白页 / WebEngine 不可用 | 安装完整 PySide6 WebEngine；打包勿排除 QtWebEngine |
| Mac 打包一点图谱就闪退 | `QtWebEngineCore.framework` 布局被 PyInstaller 打乱；请用 **v1.2.25+**，或对旧 `.app` 跑 `tools/repair_macos_webengine_bundle.py` 后重签。见 [`MAC_CLIENT.md`](MAC_CLIENT.md) §6.0 / §8 |
| Legacy 包远程页打不开 | 预期：兼容通道远程应用走系统浏览器；图谱仍用本地 WebEngine，且 `LocalContentCanAccessRemoteUrls=False` |
| 改了 JS 仍旧 UI | bump `version.json` 或点「刷新界面」 |
| Mac 图谱拖动/缩放卡顿 | 确认 web ≥ 1.0.15（首屏仅设备、静置后暂停求解器）；Intel 机需 GPU 光栅；点左侧设备后才看对应文件关系 |
| 副本/备份边叠成一条 | 说明 `edges.smooth` 被改成 `false`；必须保持 `{ type: "continuous" }` |
| 路径全 missing | 检查 Settings 中 partition/memory/backup 是否仍落在同一 workspace 根下 |
| 云上传被拒 `CLOUD_QUOTA_001` | 查配额条 / `GET /user/cloud/quota`；引导续费或文件管理清空回收站 |
| 卡密用户配额显示 0 | 退出重登；确认 API ≥ 1.4.11 且已跑卡密配额回填（见 `README_DEPLOY.md` §4.3.1） |
| 删云后配额未降 | 回收站仍占配额；立即清空或等 30 天，且无共享引用 |

维护入口：本文件 + [`PROJECT_STRUCTURE.md`](PROJECT_STRUCTURE.md) `app/file_graph`。
