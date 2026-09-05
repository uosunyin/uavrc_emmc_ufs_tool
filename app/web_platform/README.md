# 应用管理（内嵌网页）

> 商店上架 SOP、规格卡密、库存与订单运维、厂商取卡对接、故障排查：**[docs/WEB_STORE_MAINTENANCE.md](../../docs/WEB_STORE_MAINTENANCE.md)**（应用商店全链路唯一维护入口）。  
> 桌面视觉与商店广场控件约定：**[docs/DESKTOP_UI_SPEC.md](../../docs/DESKTOP_UI_SPEC.md)**。

## 安装策略（重要）

- **无内置预装**：打包内 `data/web_apps.json` 的 `apps` 默认为空，全新安装后左侧「已安装」为空。
- **布局**：左侧栏上半「切换应用」、下半「热门」可一键安装；完整商店广场在**主区**（与浏览器同级切换），侧栏「应用商店」/热门「更多」进入。已装应用在广场点卡片或「打开」切回浏览器。广场浅画布 + 商店白卡；热门行灰底 `#F3F4F6`。
- **默认主区**：本机无「上次主区」记忆时（按账号/`local`）首次进入应用管理默认打开**应用商店**；用户切换浏览器/商店后写入 `QSettings`（`ui/apps_main_stack/...`），之后进入跟随该记忆；换账号无记忆时再默认商店。
- **同步 ≠ 安装**：进入应用管理会**自动静默同步** `GET /store/manifest`（失败保留 `config/web_store_cache.json`）；手动「同步商店」仍可用。用户须点 **安装**（广场或热门）才会写入 `config/web_apps_user.json`。
- **类型**：`app_kind=web` 可不填 sha256；`package` 须 64 位 hex，客户端仅对 package 强制校验格式。安装成功会上报 `install-event`（未登录则带设备指纹，失败不阻断安装）。
- CameraPro SN 等应用请通过商店同步后安装（或「添加应用」手动添加白名单内 HTTPS 入口）。

## 配置

- `data/web_allowlist.json`：打包内置兜底白名单（`host` + `path_prefix`，HTTPS）。
- **后台白名单（推荐）**：管理后台「应用商店 → 导航白名单」；上架应用时按 `entry_url` 自动写入。公开接口 `GET /store/manifest` 的 `allowlist.entries`（或 `GET /store/allowlist`）下发；桌面端「同步商店」写入 `config/web_allowlist.json` 并与内置合并。运维/部署见 `backend/docs/guides/ADMIN_SUPPORT.md` §5、`backend/deploy/README_DEPLOY.md` §7.3。
- `data/web_apps.json`：内置应用清单（当前默认同装为空）；若日后加入条目则作为 builtin 加载。
- `config/web_apps_user.json`：用户已安装应用（本地添加 / 商店安装）；含 `schema_version` 与 `updated_at`；`icon` 为本地图标路径。
- `config/web_app_icons/`：商店 `icon_url` 下载缓存与本地添加时复制的图标文件。
- `config/web_apps_runtime_state.json`：按应用缓存运行态（桥接状态、宿主登录状态、应用登录状态、最近错误/心跳时间）。
- `config/web_login_bindings.json`：按「应用 + 宿主用户」保存网页登录凭证；网页退出为软退出（保留最新凭证可重连），桌面「忘记登录凭证」才硬删除。
- `config/web_store_cache.json`：商店索引缓存（`source_url`、同步时间、应用列表；含 `icon_url`）。
- `config/web_store_history.json`：商店应用版本历史（用于回滚）。
- `config/web_allowlist.json`：同步商店后由后台下发覆盖写入（仍与内置文件 merge）。

## 购买卡密（商店应用 SKU 矩阵）

- 商店列表卡片与应用详情在应用带可售 `specs` 时显示「**购买卡密**」；详情另有「**购买记录**」。需先在「账户」登录宿主账号。
- **营销礼包**：商店广场顶栏「**激活礼包**」、侧栏「⋯」→「**激活礼包卡**」可输入独立礼包卡（需登录，不授桌面授权）；激活后拉取 `GET /store/gift-entitlements`，对待领取 SKU 在商店卡片 / 详情 / 浏览器顶栏显示「**领取**」。领取走 `POST /store/gift-entitlements/{id}/claim`，成功弹卡密并可填入网页；0 元订单进购买记录。账户中心激活带礼包的授权卡，或授权失败时自动尝试礼包卡，仍会提示赠品列表。
- 浏览器顶栏「更新记录」仅展示最新一条；完整历史与说明见顶栏「**应用详情**」（不展示下载网址）。
- 购买 UI：时长 Tab（≤4）→ 版本卡（划线价 / 元·天 / 节省% / 购买）→ 功能对比表（≤9）→ 确认层选支付宝/微信。
- 流程：`POST /store/card-orders` 取二维码 → 每 2 秒轮询 `GET /store/card-orders/{id}`（MOCK 可点「模拟支付成功」）→ 成功弹窗展示卡密，可复制或「填入网页应用」。
- 购买记录：`GET /store/card-orders`；发放中可刷新；已发卡可复制 / 填入网页（同 `saveLinkedLogin`）。
- 下单/轮询走宿主已登录会话；遇 `AUTH_006`（访问令牌过期）会自动用 refresh token 续期一次，仍失败则提示到「账户」重新登录。
- 「填入网页应用」经桥接 `saveLinkedLogin` 合并写入 `config/web_login_bindings.json`（`card_key` / `spec_id` / `purchased_at` / `source=desktop_store_purchase`），网页侧由 `uavrc_host_auth.js` 取用激活。
- 目录随商店索引缓存在 `config/web_store_cache.json`（含 `durations`/`editions`/`features`/`specs`）；改了后台后用户需重新「同步商店」。
- 运维与排障：[docs/WEB_STORE_MAINTENANCE.md](../../docs/WEB_STORE_MAINTENANCE.md)。

## 商店图标（icon_url）

- 管理后台「应用商店」表单可填 **`icon_url`**（http/https 图片地址）；随 `POST /admin/store/apps` 写入并经 `GET /store/manifest` 下发。
- 桌面「同步商店」/安装/升级时下载到 `config/web_app_icons/{app_id}.*`，已安装列表与商店列表优先显示本地缓存。
- 未配置或下载失败时使用系统占位图标。

## 添加本地应用（字段限制）

| 字段 | 限制 |
|------|------|
| 入口 URL | **必填**；须 `https`；须命中导航白名单；不可与已有应用入口重复 |
| 应用标题 | 可选（默认取 URL host）；最长约 120 |
| 应用描述 | 可选；最长约 500 |
| 应用图标 | 可选；须本地存在的图片（png/jpg/ico/bmp/webp）；保存时复制到 `web_app_icons/` |

对话框「浏览」使用与壳层一致的圆角 ghost 按钮样式。

## 宿主桥接

完整契约（参数、响应 JSON、错误码、业务样例）见：

**[docs/WEB_HOST_BRIDGE_SDK.md](../../docs/WEB_HOST_BRIDGE_SDK.md)**

页面注入 `qwebchannel.js`；对象名 **`uavrcHost`**；SDK 入口 **`window.UavrcHost`**（`static/uavrc_host_sdk.js`，宿主在页面加载后会再注入一遍以覆盖站点旧版；槽位返回值走 QWebChannel 异步回调）。  
原生 `<select>` 在 WebEngine 下易弹层异常：宿主同时注入 `static/uavrc_webview_select.js`（页内自定义下拉，兼容原 `select` API）。说明见 [`docs/WEB_WEBVIEW_SELECT.md`](../../docs/WEB_WEBVIEW_SELECT.md)。  
登录绑定晚重试：宿主注入 `static/uavrc_host_auth.js`（`window.UavrcHostAuth`），在桥接就绪后自动/一点重连；任务见 [`docs/WEB_SSO_TASKS.md`](../../docs/WEB_SSO_TASKS.md)。

## 内嵌浏览器：导航与下载

- **macOS 11 Legacy**：兼容包不把远程 https 应用载入旧 Chromium，改为系统默认浏览器打开；商店/本地管理壳仍留在本窗口。文件图谱不走本模块，见 [`docs/FILE_GRAPH.md`](../../docs/FILE_GRAPH.md) / [`docs/MAC_CLIENT.md`](../../docs/MAC_CLIENT.md) §6.3。
- **工具栏**：后退、前进、刷新、回到当前应用入口 URL；**独立窗口 / 收回**（同一 `QWebEngineView` reparent，桥接与历史保留；偏好记入 `ui/web_browser_detached`）。
- **应用商店**：同步索引后逐项安装/卸载；安装前校验 HTTPS、白名单与 `sha256`。
- **导航策略**：仅拦截主框架越权跳转；允许 `about`/`data`/`qrc`（宿主提示页）；目录型入口自动补尾 `/`；忽略重定向取消导致的伪失败，避免空白页。
- **下载**：默认保存到 `partition_io_dir`，完成后提示回「分区操作」写回。

### 读 → 改 → 下载 → 写回

1. 网页经桥接读取工作区 `.bin`。
2. 分析修改后用浏览器下载；尽量保存到分区操作目录。
3. 切换到「分区操作」，选中分区后「备份并写入」（务必先备份）。

## 网页端最小接入

```html
<script src="/path/to/uavrc_host_sdk.js"></script>
<script>
  UavrcHost.ready().then(function () {
    return UavrcHost.ping();
  }).then(console.log);
</script>
```

仅在 UAVRC 内嵌 WebView 中可用；普通浏览器请做降级提示。详见 SDK 文档。

依赖：`pip install PySide6-Addons`（与 Essentials 版本一致）。macOS 打包后若一点「应用商店」就闪退，是 `QtWebEngineCore.framework` 布局问题，见 [`docs/MAC_CLIENT.md`](../../docs/MAC_CLIENT.md) §6.0。
