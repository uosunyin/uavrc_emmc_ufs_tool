# 桌面拓展按需下载（Addon On-Demand）

> 当前拓展 zip 内为 **Windows PE / INF / SYS**。macOS 客户端**不下载、不打包**这些拓展；菜单禁用说明见 [`MAC_CLIENT.md`](MAC_CLIENT.md)。

## 目标

可选或体积较大的桌面工具包走清单分发；体积小且常用的可默认打进安装包，仍保留清单更新通道。

1. **MiPiTester Plus**：安装包仅含**检测桩**（元数据、驱动 INF）；完整包按需下载
2. **EMMC U3 PLUS**（`gl3224_upgrade`，约 1.2MB）：**默认打进**绿色版/Setup；清单有新 version 时可下载覆盖
3. 管理端上传合规 zip → 按 `UAVRC_STORAGE_BACKEND`（默认 OSS，可切 local）写入 → 登记公开 URL + sha256
4. 桌面**无鉴权**拉取清单 →（需要时）下载 → sha256 校验 → 解压到用户目录后启用

## 压缩包规范

根目录（或唯一顶层文件夹剥开后）必须包含：

```text
.uavrc_addon.json
<exe 文件名>          # 与 JSON 中 exe 一致
# 其余按工具自有布局
```

| 字段 | 说明 |
|------|------|
| `id` | 稳定 ID，如 `mipi_tester_plus` / `gl3224_upgrade` |
| `name` | 展示名 |
| `version` | 语义化或日期标签 |
| `exe` | 相对 zip 根的可执行文件 |
| `kind` | 固定 `desktop_addon` |
| `required_paths` | 相对路径列表（完整性检查） |

本地打包：

```powershell
python tools/pack_desktop_addon.py --src "extend\MiPiTester Plus"
python tools/pack_desktop_addon.py --src "extend\GL3224 update tool v1.0"
# → dist/addons/{id}_{version}.zip
```

校验与落盘逻辑：`backend/api/app/desktop_addons.py`（单包默认上限 200MB，`UAVRC_ADDONS_MAX_ZIP_MB`）。

## 服务端

| 项 | 值 |
|----|-----|
| 存储切换 | `UAVRC_STORAGE_BACKEND`=`oss`（默认）\|`local`；模块 `object_storage.py` |
| OSS | `UAVRC_OSS_*`；key=`{prefix}/addons/{id}/{id}_{version}.zip`；生产公开基址 `https://oss.uavrc.uosun.cn`（见 `README_DEPLOY` §10.1） |
| local 目录 | `UAVRC_ADDONS_STATIC_DIR`（默认 `/var/www/uavrc/landingpage/addons`） |
| local 公开基址 | `UAVRC_ADDONS_PUBLIC_BASE`（默认 `https://tool.uavrc.uosun.cn/addons`） |
| 对象相对路径 | `{id}/{id}_{version}.zip`（同版本覆盖） |
| KV | `app_kv_config` key=`desktop_addons` |

| 接口 | 鉴权 | 作用 |
|------|------|------|
| `GET /addons/manifest` | 无 | 已发布列表 |
| `GET /admin/storage/info` | 超管 | 存储后端摘要 |
| `GET /admin/addons` | 管理员 | 含草稿/下架 |
| `POST /admin/addons/upload` | 超管 | multipart zip |
| `PATCH /admin/addons/{id}/status` | 超管 | `published` / `archived` |

管理页：`/admin/ui` →「桌面拓展」。

local 模式：API 进程需对静态目录可写；Nginx 须可下发 `.zip`。OSS 模式：桶公共读或 CDN；经 API 上传时注意 Nginx `client_max_body_size`。

## 桌面端

| 项 | 路径 |
|----|------|
| 检测桩 | 打包内 `app/addons_stub/{id}/` |
| 内置完整包（U3） | frozen：`BUNDLE_DIR/extend/GL3224 update tool v1.0/` |
| 用户完整包 | `{USER_DATA_DIR}/addons/{id}/`（下载更新后优先） |
| 状态 | `{USER_DATA_DIR}/config/desktop_addons_state.json` |

探测顺序（U3）：用户 `addons/gl3224_upgrade` → `vendor/` 物化目录 → **frozen 内置 `BUNDLE_DIR/extend/...`** → 开发 `ROOT/extend/...`。  
MiPi：用户 addons → vendor / extend 开发目录 → 否则「未下载」（主包无完整 EXE）。

**U3 厂商目录物化（`_gl3224_materialize_vendor_dir`）**

| 源位置 | 行为 |
|--------|------|
| 已在 `{USER_DATA_DIR}`（下载/历史物化） | 就地使用 |
| 开发态 `extend/` | 就地使用 |
| frozen **onedir** 可写安装树（非 `_MEIPASS`） | 就地使用（避免打开对话框时整包复制卡 UI） |
| frozen **onefile** / 只读 `_MEIPASS` | 复制到 `{USER_DATA_DIR}/vendor/GL3224…` |

**U3 对话框探测/预检**：须后台线程（见 [`GL3224_INTEGRATION.md`](GL3224_INTEGRATION.md)「UI 线程约束」）；打开后状态文案会短暂显示「正在检测/预检…」，界面应仍可响应，不应整窗假死。

**U3 厂商升级 CTA**：资源就绪（内置或已下载完整包）后「开始升级（厂商工具）」立即可用，不必等检测/预检；自研刷写仍须预检通过。

对话框共性：拓展包「未下载 / 已就绪 / 可更新」；「下载并安装」「卸载本地包」；进度条。  
有内置完整包时显示「已就绪」，不因未走下载而显示「未下载」；清单 version 更高时「可更新」。

实现：`app/desktop_addons.py` + `app/main.py`。

## 已登记 id

| id | 展示名 | 安装包策略 | 说明 |
|----|--------|------------|------|
| `mipi_tester_plus` | MiPiTester Plus | **仅按需**（主包 stub） | 见 [`MIPI_TESTER_ADDON.md`](MIPI_TESTER_ADDON.md)；桩含驱动 INF |
| `gl3224_upgrade` | EMMC U3 PLUS | **默认内置 + 可更新** | 见 [`GL3224_INTEGRATION.md`](GL3224_INTEGRATION.md)；源目录 `extend/GL3224 update tool v1.0` |
