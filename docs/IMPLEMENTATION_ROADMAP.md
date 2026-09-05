# 落实路线图（桌面端 + 后端 + 云端）

本文用于把前期开发阶段的建议与当前已落地内容整理为**可执行、可验收**的步骤清单。按本文逐项推进即可。

## 0. 当前已落地（基线）

### 0.1 云端访问基址（已验证）

- 域名：`uavrc.uosun.cn`
- 统一接口前缀：`/api/`
- 健康检查：`GET http://uavrc.uosun.cn/api/health` → `200`

### 0.2 后端运行形态（已验证）

- ECS：Alibaba Cloud Linux 3
- API：FastAPI + Uvicorn（监听 `127.0.0.1:8000`）
- Nginx：反代 `/api/` → `127.0.0.1:8000`
- RDS：MySQL 8.0（账号 **`uavrc_tool`** 已验证可从 ECS 登录）

### 0.3 代码/配置位置（本项目约定）

- 桌面端：`app/`、`tools/`、`analysis_results/`、`docs/`
- 后端：`backend/api/`（代码）、`backend/deploy/`（部署）
- 后端文档：`backend/docs/`

## 1. 总体原则（建议固化为“默认行为”）

- **安全优先**：任何写入动作都应默认提供（或强制执行）备份/校验/dry-run/二次确认。
- **只读优先**：逆向与分析阶段，尽量只做只读导出与结构化解析。
- **可中止**：所有长任务必须可中止；写入类任务中止策略需要明确（见第 2.4）。
- **可观测**：进度（百分比）、速度（KB/s/MB/s）、ETA、阶段必须清晰可见。
- **可回滚**：写入前备份、写入后校验、失败可恢复（备份恢复）。
- **双语一致**：新增 UI 文案、对话框、日志关键词必须同步中英文。
- **结构清晰**：输出、缓存、测试、文档分层，便于打包与发布。

## 2. 桌面端路线（EMMC/UFS 工具）

> 目标：在不依赖原工具的前提下，形成可用的 GUI 工具链：扫描磁盘 → 解析分区 → 导出 → 安全写入 → 全盘读写 → 批量操作。

### 2.1 设备与分区（基础能力）

- **输入**：Windows 物理盘 `\\.\PhysicalDriveX`
- **产出**：
  - 磁盘列表（容量、型号、序列号/PNPDeviceID 等）
  - GPT 分区表（名称、起始 LBA、扇区数、字节数、偏移等）
  - 结构化 JSON（用于复现与测试）
- **验收**：
  - 能正确识别 `PhysicalDrive2`（16GB）并展示 GPT 分区

### 2.2 分区导出（只读）

- **建议**：
  - 导出前检查目标文件是否同名：提示覆盖/自动改名
  - 批量导出支持：全选/反选/清空勾选
- **验收**：
  - 导出文件大小与分区大小一致（或按策略截断/填充并明确提示）

### 2.3 安全写入（先备份后写入）

- **拆分**：
  - **备份并写入**：备份文件名包含分区名与日期
  - **从备份恢复**：用户选择备份文件恢复
  - **写后校验**：建议默认开启（可配置）
  - **dry-run**：默认可选（用于演练流程）
- **验收**：
  - 写入前必有备份路径与文件大小提示
  - 写后能给出校验结果（成功/失败原因）

### 2.4 任务中止策略（建议落地规则）

- **读取**：中止=立即停止读（安全）
- **写入**：
  - 推荐策略：**中止=停止继续写入并标记“未完成/可能损坏”**，并引导用户“从备份恢复”
  - 不推荐“暂停/恢复”作为默认（实现复杂且容易造成误解）；如要做暂停恢复，需明确断点续写一致性与校验策略
- **验收**：
  - 中止按钮有二次确认
  - 中止后状态明确（running/aborted/success/failed）

### 2.5 全盘读写（字库读写）

- **能力**：按 offset+length 读写整盘范围
- **验收**：
  - 读写都有进度/速度/ETA
  - 写入支持 dry-run、写后校验、备份策略（按范围/整盘需要明确成本）

### 2.6 速度模式与 ETA

- **速度模式**：auto / conservative / balanced / high-speed
- **ETA**：建议使用平滑（如 EWMA）避免跳动；并持久化设置
- **验收**：
  - 速度单位自动切换 KB/s、MB/s
  - ETA < 3 秒显示“即将完成/finishing”

### 2.7 设置中心（持久化）

- **内容**：
  - 默认目录：分区操作、字库读写、备份存储
  - 首选项：默认速度、ETA 平滑、（可选）mock mode 等
- **验收**：
  - 重启后设置不丢失；所有文件对话框默认落到对应目录

### 2.8 批量读写（增强）

- **批量导出**：勾选多分区 → 一键导出
- **批量写入**：载入多文件 → 按名称匹配分区 → 预览确认表格 → 执行（备份/校验/dry-run）
- **验收**：
  - 预览表“全部 OK”才允许执行
  - 同名文件冲突有明确处理（覆盖/自动改名）

## 3. 后端路线（登录 + 授权 + 设备）

> 目标：为桌面端提供账号体系与授权校验能力，支持在线码/离线密钥、设备绑定、审计与风控。

### 3.1 路径约定（必须对齐 `/api`）

- 外部访问：`/api/...`
- 后端内部路由：建议仍按契约写 `/auth/...`、`/licenses/...` 等，由 Nginx 去掉 `/api/` 前缀转发

### 3.2 最小可用后端（MVP）

- **功能**：
  - `POST /auth/send-code`
  - `POST /auth/verify-code`
  - `POST /auth/refresh`
  - `POST /licenses/activations/online-code`
  - `POST /licenses/activations/offline-key`
  - `GET /licenses/current`
  - `DELETE /licenses/current/devices/{device_fingerprint}`
- **验收**：
  - 端到端：桌面端能完成登录 → 获取 token → 拉取授权状态

#### 当前进度（已完成）

- 已实现并联调通过：`uavrc.uosun.cn/api/auth/send-code`、`/api/auth/verify-code`、`/api/auth/refresh`
- 返回体格式：符合约定统一结构 `{ ok: true/false, data/error: ... }`
- MVP 存储方式：OTP / 用户信息使用进程内存（后续按 `backend/docs/DB_SCHEMA.md` 接 RDS 持久化）

### 3.3 数据库（RDS MySQL）

- **原则**：
  - 最小权限账号
  - 密码等机密从 `.env` 读取，不写入代码库
- **验收**：
  - ECS 可连接 RDS；服务启动后能正常建表/查询（迁移策略后续确定）

## 4. 云端部署路线（逐步增强）

### 4.1 现状：原生部署已跑通（推荐先用）

- 参考：`backend/docs/DEPLOYMENT_PLAN.md` 第 8 节
- **验收**：`uavrc.uosun.cn/api/health` 200

### 4.2 下一步增强（按优先级）

- **HTTPS**：申请/配置证书（80→443），强制跳转
- **Nginx 限制**：请求体大小、基础限流、日志脱敏
- **进程治理**：systemd 重启策略、日志落盘与轮转
- **可观测**：最小日志规范 + 错误码统计（后续再上指标系统）

### 4.3 容器化（可选，后续再做）

当前构建镜像会受 Docker Hub 网络影响；如果要继续容器化，建议：

- 使用国内镜像源/私有镜像仓库，或改用可访问的基础镜像源

## 5. 每周推进建议（可按实际调整）

### Week 1：后端 MVP 可用 + 桌面端对接

- 后端：完成登录/发码/验码/refresh 与 token 校验
- 桌面端：加上“登录/授权状态”入口与调用链（只做最小 UI）
- 验收：桌面端能展示“已登录/授权有效期/功能列表”

### Week 2：授权激活与设备绑定

- 后端：在线码激活、设备绑定上限、解绑
- 桌面端：激活入口、设备指纹上报
- 验收：激活后 `GET /licenses/current` 返回 features 并在 UI 解锁对应功能

当前进度：

- 后端接口已实现并上线：
  - `POST /licenses/activations/online-code`
  - `POST /licenses/activations/offline-key`
  - `GET /licenses/current`
  - `DELETE /licenses/current/devices/{device_fingerprint}`
- 已完成云端端到端联调：登录后可激活授权、查询授权状态、执行设备解绑

### Week 3：审计与风控（限频/错误码/日志）

- 后端：验证码限频、审计日志表、关键错误码闭环
- 验收：能从日志/表里定位“验证码错误/频繁请求/激活失败原因”

当前进度：

- 已在后端实现内存版审计与风控记录（后续可切换到 RDS）：
  - 登录事件：`send_code` / `verify_code` / `refresh`
  - 授权事件：`activate_online` / `activate_offline` / `revoke_device`
  - 安全事件：`otp_rate_limit` / `otp_verify_failed` / `email_send_failed`
- 新增联调查看接口：`GET /admin/events/summary`（当前为开发态未鉴权）
- 已验证可观测性：可看到验证码错误与刷新失败事件累计

M3 第二版（已完成）：

- `GET /admin/events/summary` 已加管理员鉴权：`X-Admin-Token`
- 事件落库已支持开关：
  - `ENABLE_EVENT_DB=1` 时，`security_events` 与 `license_events` 会尝试写入 RDS
  - 写入失败不影响主流程，失败次数可在摘要接口中查看 `event_db_fail_count`

M4（第一步，已完成）：

- 全局 `request_id` 已接入：
  - 支持客户端透传 `X-Request-Id`
  - 所有响应头回写 `X-Request-Id`
  - 错误响应与事件记录会携带 `request_id`，用于追踪
- 管理端鉴权已升级为管理员 JWT：
  - 新增 `POST /auth/admin/token`（用管理员口令兑换短期管理员 JWT）
  - `GET /admin/events/summary` 支持 `Authorization: Bearer <admin_jwt>`
  - 兼容保留 `X-Admin-Token` 过渡方式

M4（第二步，已完成）：

- 关键成功响应体已统一携带 `data.request_id`（不仅是响应头）
- 管理接口已下线旧兼容：
  - `GET /admin/events/summary` 现在仅接受管理员 JWT
  - 仅传 `X-Admin-Token` 会返回 `401`

## 6. 本文档与现有文档的关系

- 桌面端需求：`docs/REQUIREMENTS.md`
- 后端需求：`backend/docs/BACKEND_REQUIREMENTS.md`
- API 契约：`backend/docs/API_CONTRACT.md`
- DB 设计：`backend/docs/DB_SCHEMA.md`
- 部署方案：`backend/docs/DEPLOYMENT_PLAN.md`

