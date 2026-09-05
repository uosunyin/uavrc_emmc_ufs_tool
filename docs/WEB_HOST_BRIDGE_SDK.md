# UAVRC Host Bridge SDK（网页应用开发文档）

面向在 **UAVRC 桌面工具内嵌 WebView** 中运行的 HTTPS 网页应用。宿主通过 Qt **QWebChannel** 暴露 `uavrcHost`；推荐使用仓库内 [`app/web_platform/static/uavrc_host_sdk.js`](../app/web_platform/static/uavrc_host_sdk.js) 封装为 `window.UavrcHost`。

| 项 | 值 |
|----|-----|
| Host API 版本 | `1.0.0`（`hostApiVersion()`） |
| 原生对象名 | `window.uavrcHost` |
| SDK 对象名 | `window.UavrcHost` |
| 就绪事件 | `uavrchostready` |
| 单块读上限 | 512 KiB（`524288` 字节） |
| 路径范围 | 仅相对工作区根 `WORKSPACE_DIR`，禁止 `..` |

---

## 1. 概述与接入

### 1.1 环境前提

- 仅在 UAVRC「应用管理」内嵌页中可用；普通 Chrome/Edge **没有** `qt.webChannelTransport`。
- 页面须为 **HTTPS**，且 URL 命中桌面端白名单（内置 `web_allowlist.json` ∪ 同步商店后的后台 `allowlist`）。
- 宿主会注入 `qrc:///qtwebchannel/qwebchannel.js` 并注册 `uavrcHost`；网页可再引入 SDK。

### 1.2 最小接入

```html
<script src="/path/to/uavrc_host_sdk.js"></script>
<script>
  UavrcHost.ready().then(function () {
    return UavrcHost.ping();
  }).then(function (r) {
    console.log(r); // { ok: true, pong: true }
  }).catch(function (e) {
    console.warn("not in UAVRC host", e);
  });
</script>
```

也可不依赖 SDK，直接监听：

```js
window.addEventListener("uavrchostready", function () {
  const host = window.uavrcHost;
  const raw = host.ping(); // JSON 字符串
  console.log(JSON.parse(raw));
});
```

### 1.3 安装与打开（桌面侧，与桥接无关）

- 桌面端 **不预装** 网页应用；需「同步商店」后点击「安装」，或「添加应用」。
- **同步 ≠ 安装**：同步只更新商店缓存。

### 1.4 上架与发版

**推荐**：实现服务端 **发版拉取 HMAC 接口**，由运营在 dash 配置 `releases_url` 后「同步发版」。完整契约、签名原文与沙箱见 **[`WEB_STORE_VENDOR_API.md`](WEB_STORE_VENDOR_API.md) §5**（与本节桥接脚本无关）。

卡密取卡 / 订单回调见同文档 §3 / §4。

#### 备选：无发版接口时交材料

若暂未实现 §5，可按下表准备 JSON，交给运营手工录入 `releases`：

| 字段 | 必填 | 说明 |
|------|------|------|
| `app_id` | 首发必填 | 小写唯一标识；上架后勿改 |
| `title` / `description` / `category` | 建议 | 广场展示；`description` ≤ 2000 |
| `version` | 每次发版 | 当前头版本（语义化）；桌面据此判断可更新 |
| `entry_url` / `download_url` | 是 | HTTPS |
| `sha256` | package 必填 | 64 位 hex；纯网页可空 |
| `releases[]` | 建议 | `version` + 中英说明至少一侧；可选 download/entry/published_at |

桌面「同步商店」后详情可见「更新记录」；升级弹窗展示本次 notes。公开 manifest 默认最多 **20** 条。运维见 [`WEB_STORE_MAINTENANCE.md`](WEB_STORE_MAINTENANCE.md) §2.1.2。

---

## 2. 通用响应约定

多数桥接方法返回 **JSON 字符串**。SDK 的 `callSlot` 会 `JSON.parse`；若解析失败返回 `{ ok: false, error: "invalid_json" }`。

**重要（QWebChannel）**：槽位返回值是**异步**的，原生用法为 `uavrcHost.ping(function (ret) { ... })`。仓库 SDK 已用 Promise 封装该回调；若网页自带旧 SDK 按同步 `JSON.parse(host.ping())` 取值，会出现 `invalid_json` / 页面显示「ping 异常」。桌面宿主会在页面加载后注入修复版 `uavrc_host_sdk.js` 覆盖。

**重要（`<select>`）**：Qt WebEngine 原生下拉弹层可能异常扩大；请使用或依赖宿主注入的 [`uavrc_webview_select.js`](../app/web_platform/static/uavrc_webview_select.js)，详见 [`WEB_WEBVIEW_SELECT.md`](WEB_WEBVIEW_SELECT.md)。

### 2.1 成功

```json
{ "ok": true }
```

或带数据字段，例如：

```json
{ "ok": true, "files": ["memory_io/a.bin"], "truncated": false }
```

### 2.2 失败

```json
{ "ok": false, "error": "not_a_directory" }
```

### 2.3 稳定错误码

| error | 含义 |
|-------|------|
| `invalid_relative_path` | 相对路径非法或含 `..` |
| `path_outside_workspace` | 解析后越出工作区 |
| `not_a_directory` | 目标不是目录 |
| `not_a_file` | 目标不是文件 |
| `negative_offset` | `offset < 0` |
| `length_out_of_range_1_524288` | `length` 不在 1～512KiB |
| `host_user_not_authorized` | 宿主未登录/无授权用户 ID |
| `empty_app_id` | `app_id` 为空 |
| `payload_not_object` | 登录 payload 不是 JSON 对象 |
| `invalid_json` | SDK 侧解析失败 |
| `missing_slot:*` | SDK 找不到宿主槽位（版本不匹配） |

其它异常可能直接把异常消息写入 `error`（字符串）。

### 2.4 特例：`hostApiVersion` / `getWorkspaceRoot`

这两个槽位返回 **纯字符串**（不是 JSON）。SDK：

- `UavrcHost.hostApiVersion()` → Promise\<string\>，例如 `"1.0.0"`
- `UavrcHost.getWorkspaceRoot()` → Promise\<string\>，例如 `"C:/Users/.../workspace"`

---

## 3. 能力探测

### 3.1 `ping()`

检测桥接是否可用。成功应为 `{ ok: true, pong: true }`。若页面显示「已连接（ping 异常）」而桌面工具栏桥接已连接，多为网页旧 SDK 未按 QWebChannel 回调取返回值。

**SDK**

```js
await UavrcHost.ping();
// => { ok: true, pong: true }
```

**成功**

```json
{ "ok": true, "pong": true }
```

### 3.2 `hostApiVersion()`

```js
const ver = await UavrcHost.hostApiVersion(); // "1.0.0"
```

### 3.3 `getHostContext()`

返回宿主上下文（磁盘、目录、授权摘要等）。字段随桌面版本可能扩展，网页应做可选读取。

**SDK**

```js
const r = await UavrcHost.getHostContext();
```

**成功示例**

```json
{
  "ok": true,
  "data": {
    "workspace_root": "C:/Users/Admin/AppData/Local/UAVRC_EMMC_UFS_Tool/workspace",
    "partition_io_dir": "C:/.../workspace/partition_io",
    "memory_io_dir": "C:/.../workspace/memory_io",
    "disk_number": 2,
    "webengine_available": true,
    "auth_user_id": "usr_xxx",
    "auth_user_name": "alice@example.com",
    "license_status": "active"
  }
}
```

**失败**

```json
{ "ok": false, "error": "..." }
```

### 3.4 `getWorkspaceRoot()`

```js
const root = await UavrcHost.getWorkspaceRoot();
```

---

## 4. 文件系统接口

所有路径均为 **相对工作区根** 的 POSIX 风格路径（正斜杠），例如 `memory_io/foo.bin`、`partition_io`。空字符串表示工作区根本身。

### 4.1 `listFiles(subdir)`

非递归列出目录下**文件**（不含子目录）。

**参数**

| 名 | 类型 | 说明 |
|----|------|------|
| `subdir` | string | 相对子目录，可 `""` |

**SDK**

```js
await UavrcHost.listFiles("partition_io");
```

**成功**

```json
{
  "ok": true,
  "files": ["partition_io/cali.bin", "partition_io/dump.bin"]
}
```

**失败**

```json
{ "ok": false, "error": "not_a_directory" }
```

### 4.2 `listDirectories(subdir)`

非递归列出**子目录**。

**SDK**

```js
await UavrcHost.listDirectories("memory_io");
```

**成功**

```json
{
  "ok": true,
  "dirs": ["memory_io/disk0", "memory_io/exports"]
}
```

### 4.3 `listBinFilesRecursive(subdir)`

递归列出 `.bin`（无关键字过滤、无条数上限）。

**SDK**

```js
await UavrcHost.listBinFilesRecursive("memory_io");
```

**成功**

```json
{
  "ok": true,
  "files": ["memory_io/a.bin", "memory_io/sub/b.bin"]
}
```

### 4.4 `listBinFiles(subdir, containsKw, maxFiles)`

递归列出 `.bin`，可按路径关键字过滤并限制返回条数。

**参数**

| 名 | 类型 | 说明 |
|----|------|------|
| `subdir` | string | 起始子目录 |
| `containsKw` | string | 路径/文件名包含（忽略大小写）；空=不过滤 |
| `maxFiles` | number | 上限；无效时 SDK 默认 `1000`；宿主最大 `20000` |

**SDK**

```js
await UavrcHost.listBinFiles("memory_io", "cali", 2000);
```

**成功**

```json
{
  "ok": true,
  "files": ["memory_io/cali_main.bin"],
  "truncated": false
}
```

`truncated: true` 表示命中上限，结果可能不完整。

### 4.5 `readFileChunk(relPath, offset, length)`

按偏移分块读取文件，内容以 Base64 返回。

**参数**

| 名 | 类型 | 说明 |
|----|------|------|
| `relPath` | string | 相对路径 |
| `offset` | number | 起始字节，≥0 |
| `length` | number | 读取长度，1～524288 |

**SDK**

```js
const r = await UavrcHost.readFileChunk("partition_io/cali.bin", 0, 65536);
if (r.ok) {
  const bytes = Uint8Array.from(atob(r.b64), (c) => c.charCodeAt(0));
}
```

**成功**

```json
{
  "ok": true,
  "path": "partition_io/cali.bin",
  "offset": 0,
  "length": 65536,
  "file_size": 1048576,
  "b64": "SGVsbG8..."
}
```

**失败示例**

```json
{ "ok": false, "error": "length_out_of_range_1_524288" }
```

```json
{ "ok": false, "error": "not_a_file" }
```

流式扫描建议：循环 `offset += length`，直到 `offset >= file_size` 或 `length === 0`。

---

## 5. 登录绑定（与宿主授权账号关联）

按 `app_id + 宿主 auth_user_id` 隔离，保存在本机 `config/web_login_bindings.json`。

**语义（1.0.1+）**

| 操作 | 行为 |
|------|------|
| `saveLinkedLogin` | 写入/合并**最新**凭证，`active=true` |
| `getLinkedLogin` | 只要本地仍有 `payload` 即 `found=true`（含退出后），附带 `active` |
| `clearLinkedLogin` | **软退出**：`active=false`，**保留**最新凭证以便重连 |
| `forgetLinkedLogin` | **硬删除**：彻底忘记凭证（桌面「忘记登录凭证」） |

网页「退出登录」应继续调用 `clearLinkedLogin`（不要 `forget`），下次打开即可用 `getLinkedLogin` 自动重连。

**竞态注意（WebEngine）**：不要只在 `DOMContentLoaded` 里试一次。QWebChannel 往往晚于页面脚本就绪。推荐：

1. 启动时尝试 `getLinkedLogin` + 网页登录 API；
2. 监听 `uavrchostready` / 使用宿主注入的 `UavrcHostAuth.tryAutoLogin()` 再试；
3. 登录弹窗提供「使用本机宿主凭证登录」按钮（宿主注入助手会在 CameraSN 路径自动添加）。

可复用助手：[`app/web_platform/static/uavrc_host_auth.js`](../app/web_platform/static/uavrc_host_auth.js)（桌面端 Deferred 注入，与 SDK 一并覆盖进页面）。

**桌面内购卡密会预写绑定**：用户在桌面商店买到规格卡密并点「填入网页应用」后，宿主会以合并语义写入 `{card_key, card_code, spec_id, spec_name, purchased_at, source:"desktop_store_purchase"}`。网页侧 `getLinkedLogin` 拿到含 `card_key` 但**无自家会话字段**的 payload 时，应视为「有一张待激活的卡」，走激活流程而非直接登录，成功后再 `saveLinkedLogin` 写回完整会话。购买链路与运维见 [`docs/WEB_STORE_MAINTENANCE.md`](WEB_STORE_MAINTENANCE.md)。

```js
// 推荐网页侧最小闭环
const APP_ID = "camerasn_pro_v2";

async function onLoginSuccess(session) {
  await UavrcHost.saveLinkedLogin(APP_ID, {
    phone: session.phone,
    card_key: session.cardKey,
    expire_at: session.expireAt,
  });
}

async function tryAutoLogin() {
  await UavrcHost.ready();
  const r = await UavrcHost.getLinkedLogin(APP_ID);
  if (r.ok && r.found) {
    await yourWebLoginApi(r.payload); // 即使 r.active === false 也可重连
  }
}

window.addEventListener("uavrchostready", () => {
  tryAutoLogin().catch(console.warn);
});
```

### 5.1 `saveLinkedLogin(appId, payloadObj)`

**SDK**（对象会 `JSON.stringify` 后交给宿主）

```js
await UavrcHost.saveLinkedLogin("camerasn_pro_v2", {
  phone: "13800000000",
  card_key: "XXXX",
  card_code: "XXXX",
  expire_at: "2026-12-31T00:00:00Z"
});
```

**成功**

```json
{ "ok": true, "active": true }
```

**失败**

```json
{ "ok": false, "error": "host_user_not_authorized" }
```

### 5.2 `getLinkedLogin(appId)`

```js
const r = await UavrcHost.getLinkedLogin("camerasn_pro_v2");
if (r.ok && r.found) {
  // 用 r.payload 调网页自己的登录 API（即使 r.active === false 也可重连）
}
```

**有绑定（含软退出后）**

```json
{
  "ok": true,
  "found": true,
  "active": false,
  "payload": {
    "phone": "13800000000",
    "card_key": "XXXX"
  },
  "updated_at": "2026-08-05T10:00:00+00:00"
}
```

**无绑定**

```json
{ "ok": true, "found": false, "active": false }
```

### 5.3 `clearLinkedLogin(appId)`（软退出，保留凭证）

```js
await UavrcHost.clearLinkedLogin("camerasn_pro_v2");
```

**成功**

```json
{ "ok": true, "cleared": true, "retained": true, "deleted": false, "active": false }
```

### 5.4 `forgetLinkedLogin(appId)`（硬删除）

```js
await UavrcHost.forgetLinkedLogin("camerasn_pro_v2");
```

**成功**

```json
{ "ok": true, "deleted": true }
```

---

## 6. 最近目录记忆

同样按 `app_id + 宿主用户` 隔离。

### 6.1 `saveRecentDir(appId, relDir)`

```js
await UavrcHost.saveRecentDir("camerasn-pro", "memory_io/disk0");
```

空字符串表示工作区根。

**成功**

```json
{ "ok": true }
```

### 6.2 `getRecentDir(appId)`

```js
const r = await UavrcHost.getRecentDir("camerasn-pro");
// r.found && r.dir === "memory_io/disk0"
```

**成功（有记录）**

```json
{ "ok": true, "found": true, "dir": "memory_io/disk0" }
```

**无记录或目录已不存在**

```json
{ "ok": true, "found": false }
```

---

## 7. 典型业务流：CameraPro SN

```text
探测宿主 →（可选）自动登录 → getRecentDir
  → listDirectories / listBinFiles
  → readFileChunk 流式分析 / 修改
  → 浏览器「下载」导出到 partition_io_dir
  → 用户切回「分区操作」备份并写入
```

### 7.1 示例代码（骨架）

```js
const APP_ID = "camerasn_pro_v2";

async function boot() {
  if (typeof UavrcHost === "undefined") {
    showBanner("请在 UAVRC 桌面工具「应用管理」中打开本页");
    return;
  }

  await UavrcHost.ready();
  const ctx = await UavrcHost.getHostContext();
  if (!ctx.ok) throw new Error(ctx.error);

  // 自动登录（宿主也会注入 uavrc_host_auth.js 做晚重试）
  const login = await UavrcHost.getLinkedLogin(APP_ID);
  if (login.ok && login.found) {
    await yourWebLoginApi(login.payload);
  }

  let dir = "";
  const recent = await UavrcHost.getRecentDir(APP_ID);
  if (recent.ok && recent.found) dir = recent.dir;

  const bins = await UavrcHost.listBinFiles(dir || "partition_io", "cali", 500);
  if (!bins.ok) throw new Error(bins.error);

  // 用户选中 bins.files[i] 后：
  // const chunk = await UavrcHost.readFileChunk(rel, offset, 262144);
  // …分析 / 替换…
  // 完成后触发 <a download> 或 Blob 下载；宿主会引导保存到 partition_io
  // await UavrcHost.saveRecentDir(APP_ID, dir);
}

boot().catch(console.error);
```

### 7.2 手动登录成功后写回

```js
await UavrcHost.saveLinkedLogin(APP_ID, {
  phone: form.phone,
  card_code: form.card,
  token: session.token,
  expire_at: session.expireAt
});
```

### 7.3 退出（保留凭证以便重连）

```js
// 软退出：不删除 phone/card_key 等，下次 getLinkedLogin 仍可自动登录
await UavrcHost.clearLinkedLogin(APP_ID);

// 若需彻底忘记（少见）：
// await UavrcHost.forgetLinkedLogin(APP_ID);
```

---

## 8. 安全约束

- 导航仅允许白名单 HTTPS 域名/路径前缀。
- 文件 API 禁止任意绝对路径与 `..` 穿越。
- 大文件必须分块读；勿一次申请超过 512KiB。
- 登录绑定为本地明文 JSON（当前版本）；勿写入多余敏感字段；中长期见 `docs/WEB_SSO_TASKS.md`（加密 / SSO Ticket）。
- 下载写回设备须用户在「分区操作」显式确认，宿主不会自动写盘。

---

## 9. 非宿主降级模板

```js
function isUavrcHost() {
  return !!(window.qt && window.qt.webChannelTransport) || !!window.uavrcHost;
}

if (!isUavrcHost()) {
  document.getElementById("bridge-panel").innerHTML =
    "<p>桥接模式仅在 UAVRC 工具内可用。请改用本页「选择文件」手动上传。</p>";
}
```

---

## 10. 发布与版本对齐

| 产物 | 路径 |
|------|------|
| SDK | `app/web_platform/static/uavrc_host_sdk.js` |
| 登录绑定晚重试助手 | `app/web_platform/static/uavrc_host_auth.js`（`window.UavrcHostAuth`） |
| 宿主实现 | `app/web_platform/host_bridge.py`（`HOST_API_VERSION`） |
| 白名单 | 后台 `/store/manifest` → `allowlist`；桌面 `config/web_allowlist.json` ∪ 内置 `app/web_platform/data/web_allowlist.json` |

网页发布前请将 SDK 与桌面 `HOST_API_VERSION` 对齐；若宿主缺少槽位，SDK 会 `reject(missing_slot:...)`。

---

## 11. 接口速查表

| SDK 方法 | 原生槽位 | 返回形态 |
|----------|----------|----------|
| `ready` | — | Promise\<host\> |
| `ping` | `ping` | JSON |
| `hostApiVersion` | `hostApiVersion` | string |
| `getWorkspaceRoot` | `getWorkspaceRoot` | string |
| `getHostContext` | `getHostContext` | JSON |
| `listFiles` | `listFiles` | JSON |
| `listDirectories` | `listDirectories` | JSON |
| `listBinFilesRecursive` | `listBinFilesRecursive` | JSON |
| `listBinFiles` | `listBinFiles` | JSON |
| `readFileChunk` | `readFileChunk` | JSON |
| `saveLinkedLogin` | `saveLinkedLogin` | JSON |
| `getLinkedLogin` | `getLinkedLogin` | JSON |
| `clearLinkedLogin` | `clearLinkedLogin` | JSON（软退出，保留凭证） |
| `forgetLinkedLogin` | `forgetLinkedLogin` | JSON（硬删除） |
| `saveRecentDir` | `saveRecentDir` | JSON |
| `getRecentDir` | `getRecentDir` | JSON |
