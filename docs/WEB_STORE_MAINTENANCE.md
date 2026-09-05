# 应用商店维护手册（浏览器商店应用 + 规格卡密）

> 本文是**应用商店全链路的唯一维护入口**：应用上架、导航白名单、规格卡密商品、库存运维、卡密订单与补发、厂商取卡对接、故障排查。
> 接口字段以 [`backend/docs/API_CONTRACT.md`](../backend/docs/API_CONTRACT.md) §0.2 / §0.2.1 为准；客服话术见 [`ADMIN_SUPPORT.md`](../backend/docs/guides/ADMIN_SUPPORT.md) §5；发版动作见 [`OPS_RELEASE.md`](../backend/docs/guides/OPS_RELEASE.md) §3。

适用范围：**浏览器商店应用**（网页方产品，跑在桌面内嵌 WebView 里）。桌面核心工具的会员与授权卡密（`license_cards`）**不在本文范围**，两套语义完全独立。

---

## 1. 架构与数据流向

```
管理后台                        RDS app_kv_config / 新表                桌面客户端
─────────                       ────────────────────────                ──────────
POST /admin/store/apps  ──►  store_apps（含 specs 规格）  ──GET /store/manifest──►  config/web_store_cache.json
                             store_allowlist              ──同上（allowlist）───►  config/web_allowlist.json（与内置 merge）
导入/生成卡密          ──►  store_app_cards（库存）                                  ↓ 用户点「安装」
供货接口配置           ──►  app_kv_config.store_card_supply                   config/web_apps_user.json（已安装）
                             store_card_orders（卡密订单）  ◄──POST /store/card-orders──  「购买卡密」
```

三条要点：

1. **服务器是权威源**。商店应用与白名单持久化在 RDS `app_kv_config`（key `store_apps` / `store_allowlist`），进程启动加载。桌面本地 `config/web_store_cache.json`、`web_allowlist.json` 只是缓存，服务器数据丢失时可作重建参考（或用 `tools/restore_store_kv_server.py` 回写后重启）。
2. **同步 ≠ 安装**。进入应用管理会**自动静默同步** manifest（失败保留缓存并提示）；完整商店在主区浏览，侧栏「热门」可快速安装。用户还要点「安装」才写入 `config/web_apps_user.json`。
3. **真实统计**：安装成功上报 `POST /store/apps/{id}/install-event`（表 `store_app_installs`）；付费人数按该应用已发卡订单去重用户。
3. **白名单是并集**：后台显式条目 ∪ 已上架应用 `entry_url` 派生 ∪ 桌面内置兜底 `app/web_platform/data/web_allowlist.json`。桌面安装/导航都要命中 HTTPS `host` + `path_prefix`。

桌面本地文件清单见 [`app/web_platform/README.md`](../app/web_platform/README.md)。

---

## 2. 应用上架 / 更新 / 下架 SOP

入口：dash「应用与分发 → 应用商店」（推荐，`https://dash.uavrc.uosun.cn`），旧管理页 `/admin/ui`「应用商店」卡片为等价备用。写操作需**超级管理员** JWT。

dash 的商店运维分四个 Tab：**应用商店**（上架与规格）、**卡密库存**、**卡密订单**、**供货接口**；列表走 `GET /admin/store/apps`，含隐藏应用、完整规格与每规格剩余库存。

### 2.1 字段说明（`POST /admin/store/apps`）

| 字段 | 必填 | 说明 |
|------|------|------|
| `app_id` | 是 | 小写唯一标识，**上架后不要改**（改了等于新应用，用户已装的那个会变孤儿） |
| `title` / `description` / `category` | 建议 | 广场卡片与详情；`description` 上限 2000；`category` 自由文本，客户端按已出现值聚合 Tab |
| `version` | 是 | 语义化版本（当前**头版本**）；桌面据此判断「可更新」 |
| `entry_url` | 是 | HTTPS 入口（≥ 8 字）；保存时**自动 upsert 导航白名单** |
| `download_url` | 是 | 整包 / zip 地址（≥ 8 字，接口层强校验）；纯网页应用没有安装包时填入口同址即可 |
| `icon_url` | 可选 | http/https 图片；桌面同步后缓存到 `config/web_app_icons/{app_id}.*`，未填显示占位图 |
| `app_kind` | 建议 | `web` \| `package`；空则按 download/entry/sha 推断 |
| `pricing_mode` | 建议 | `free` \| `paid`；空则按是否有上架正价 SKU 推断 |
| `sha256` / `signature` | 条件 | **package 必填**合法 64 位 hex `sha256`；web 可空。桌面仅对 package 强制校验格式；不验 signature |
| `min_host_version` | 可选 | 低于该桌面版本不允许安装 |
| `status` | 是 | `published` 上架 / `hidden` 隐藏（`PATCH /admin/store/apps/{app_id}/status` 也可单独切） |
| `releases` | 可选 | 发版历史数组（见 §2.1.2）。**不传时保留原有历史**；传则整体替换为规范化后的列表 |
| `release_description_zh` / `release_description_en` | 可选 | 改头 `version` 且该版本尚不在 `releases` 时，用于自动追加一条 notes（至少一侧非空更佳） |
| `releases_url` / `releases_app_key` / `releases_secret` | 可选 | 第三方发版拉取（应用级 HMAC）。**不传则保留**；`releases_secret` 空串保留旧值；`releases_url` 传空串可清空 URL。公开接口不下发这些字段 |
| `specs` | 可选 | 卡密 SKU 矩阵（见 §3）。**不传时保留原有规格**；`durations`/`editions`/`features` 同理不传则保留 |

### 2.1.2 发版记录（`releases`）与第三方拉取

嵌在 `store_apps` 每条应用上（无新表）。公开接口（manifest / apps）默认下发最近 **20** 条（新→旧）；管理端 `GET /admin/store/apps` 返回完整列表（密钥脱敏）。

**推荐流程（有第三方接口）**

1. 网页方按 [`WEB_STORE_VENDOR_API.md`](WEB_STORE_VENDOR_API.md) §5 实现 `POST releases_url`
2. dash 编辑弹窗填 `releases_url` / `app_key` / `secret`（可与取卡共用）→ **测试拉取**
3. **同步发版** → 服务端 merge 写入 `releases`，并可更新头 `version`/URL
4. 桌面同步商店后详情可见更新记录

也可先填沙箱 `…/api/vendor/sandbox/releases` 自测。

**备选**：无接口时用「发版记录」表格手工增删改；或收第三方 JSON 材料（[`WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md) §1.4）。未改动表格时保存**不提交** `releases`。

### 2.1.1 克隆类似商品

dash 行内「克隆」→ `POST /admin/store/apps/clone`：复制目录/SKU/描述等到新 `app_id`（可改标题）。**不复制** `store_card_supply` 密钥。改价不影响源应用。

### 2.2 常规动作

| 场景 | 做法 | 注意 |
|------|------|------|
| 新上架 | 填完字段 → 「保存到商店」→ 确认白名单里出现派生条目 → 桌面「同步商店」或进应用管理自动同步验证 | 入口非 HTTPS 或白名单未命中，用户点安装会失败 |
| 克隆类似商品 | 行内「克隆」换新 `app_id`/标题后保存调价 | 供货密钥需在新应用上重配 |
| 版本升级 | 优先「同步发版」；或改头 `version` + 维护 `releases`（表格/本次说明）后保存 | 公开 manifest 带截断后的 `releases`；桌面详情显示更新记录，升级弹窗展示本次 notes；本地 `web_store_history.json` 存快照（含旧 URL），用户可回滚 |
| 换图标 | dash 编辑弹窗「圆角裁剪上传」或粘贴 `icon_url` 后保存，让用户重新「同步商店」 | 上传走 `POST /admin/store/apps/{id}/icon` → 公开对象存储永久 HTTPS；桌面按 `app_id` 覆盖缓存；旧图标可能因缓存延后生效 |
| 下架 | `status=hidden` | **已安装用户不受影响**（本地仍可打开），只是商店列表不再出现；要彻底停用请让网页侧拒绝服务 |
| 白名单单独维护 | `GET/POST/PUT/DELETE /admin/store/allowlist` | `GET /admin/store/allowlist` 的 `effective` 含派生条目，排障看这个 |

### 2.3 上架后自检

1. `GET /store/apps` 能看到该应用，字段正确
2. `GET /store/allowlist` 含其 host + path_prefix
3. 桌面进「应用管理」自动同步（或手动「同步商店」）→ 广场出现（分类可筛、有图标）→ 安装 → 能打开且桥接就绪；网页空 sha 可装，安装包缺 sha 应被拒
4. 安装成功后 `install_count` 增加；同一账号/设备重复安装不计次；收费应用发卡后 `paid_user_count` 增加

---

## 3. 规格与卡密商品维护（SKU 矩阵）

一个应用先配 **时长档 ≤4** + **版本档 ≤3**（版本可挂 **1–9** 个功能标签供客户端对比）+ 交叉格子填价，可售 SKU **最多 12**。库存/订单/厂商取卡仍按 **`spec_id`**（建议 `{duration_id}_{edition_id}`），履约链路与旧扁平规格相同。

编辑位置：dash「应用商店」→ 编辑弹窗「卡密目录」（时长 / 版本+功能 / SKU 矩阵）；旧管理页为可增删行 + 矩阵表（完整矩阵以 dash 为准）。

dash 上**未改动目录区**时保存不提交 `durations`/`editions`/`features`/`specs`，由后端保留；一旦改过，本次保存以表单为准。

| 块 | 说明 |
|----|------|
| 时长档 | `duration_id`、名称、`days`（0=永久，仅展示元/天） |
| 版本档 | `edition_id`、名称；按功能勾选有/无或填文案 |
| 功能标签 | 1–9；`category` 用于对比表分组 |
| SKU 格子 | 勾选可售、售价/划线价、上下架、供货方式；`spec_id` 上线后不要改 |

规则与坑：

- 公开接口（`/store/apps`、`/store/manifest`）**只下发 `status=on` 的 SKU**，以及出现过的时长/版本与 `features`；只给 `in_stock` 布尔，不给库存数量、不给 `supply_mode`、绝不给厂商密钥。
- **改价只影响新订单**，已创建订单按下单时金额收款。
- **删规格不删卡密**：`store_app_cards` 里的记录保留（含已售出的），重新加回同一个 `spec_id` 即可续用旧库存。
- 切 `inventory` → `vendor_api` 前先在「供货接口」配好地址密钥，否则用户下单直接 `STORE_023`。
- 旧数据仅有扁平 `specs`（≤3）时启动归一化为「单时长 + 单版本」或逐条成格，已上架应用不断供。

桌面端：购买对话框为时长 Tab + 版本卡 + 功能对比；详情有「购买记录」调 `GET /store/card-orders`。
- 切 `vendor_api` → `inventory` 前先确认库存 > 0，否则变成 `STORE_020` 售罄。

---

## 4. 卡密库存运维

表 `store_app_cards`，状态机：

```
unused ──支付时原子占用──► sold（写入 order_id、sold_at）
   │
   └──管理端禁用──► disabled ──(可改回 unused)
```

已 `sold` 的卡密**不能改状态**（`STORE_024`），避免把已交付的卡回收。

入口：dash「应用与分发 → 卡密库存」（先选应用 + 规格；旧管理页为「应用卡密库存」子卡）。

| 操作 | 接口 | 用法与注意 |
|------|------|------------|
| 导入 | `POST /admin/store/cards/import` | 粘贴多行（也支持逗号分隔）。**重复卡密自动跳过**，返回 `inserted` / `skipped`，可放心重跑 |
| 生成 | `POST /admin/store/cards/generate` | 填数量（可选前缀）；生成 16 位大写字母数字、去掉易混字符（无 `I O 0 1`），**响应里返回明文**，务必当场导出 |
| 导出 | `GET /admin/store/cards/export.csv` | 支持按 `batch_id` 过滤；交给网页方入库用这个 |
| 查库存 | `GET /admin/store/cards` | 附 `stock_map`（`app_id::spec_id` → 剩余数） |
| 禁用 | `PATCH /admin/store/cards/{card_key}/status` | 卡密泄露、批次作废时用 |

卡密格式：`[A-Z0-9-]{8,64}`（比桌面工具卡密宽松，因为网页方可能自带格式）。

### 4.1 两种交付方向

| 方向 | 流程 |
|------|------|
| **网页方给卡**（常见） | 网页方按规格给一批卡密文本 → 我方「导入」→ 上架 |
| **我方生成卡** | 「生成」指定数量 → 「导出 CSV」→ 交网页方入库（他们在自己系统里认这批卡）→ 上架 |

两种都属 `supply_mode=inventory`。真正免维护库存的是 `vendor_api`（§6）。

### 4.2 库存水位巡检

- 每次上架新规格、每次大促前看一次 `stock_map`。
- 建议**低于近 7 天销量**就补货。库存为 0 时用户点购买直接被拒（`STORE_020`），是可见的转化损失。
- 事件 `admin_store_cards_imported` / `admin_store_cards_generated` 记录每次补货（含 `batch_id`），对账查这个。

---

## 5. 卡密订单与补发

表 `store_card_orders`，订单号 **`sc_` 前缀**（支付回调据此与会员订单分流）。

```
created ──用户支付 / 回调 / mock-pay──► paid ──发卡成功──► delivered
                                         │
                                         └─ 发卡失败：停在 paid，card_key 空，记 last_error
```

正常链路（桌面视角）：选规格 → 扫码 → 桌面每 2 秒轮询 `GET /store/card-orders/{id}` → `delivered` 后弹出卡密 → 点「填入网页应用」写入本机绑定（§7）。

### 5.1 已收款未发卡怎么办

判断：订单 `status=paid` 且 `card_key` 为空，`last_error` 是原因：

| `last_error` | 含义 |
|--------------|------|
| `out_of_stock` | 库存池已空（`inventory` 模式） |
| `vendor_not_configured` | 供货接口缺 `vendor_url` / `app_key` / `secret` |
| `vendor_request_failed: ...` | 网络不通或超时（异常类型附在后面） |
| `vendor_bad_json` / `vendor_bad_body` | 厂商返回不是合法 JSON 对象 |
| `vendor_error code=... msg=...` | 厂商显式返回失败 |
| `vendor_card_invalid` | 返回的卡密不满足 `[A-Z0-9-]{8,64}` |
| `vendor_sign_mismatch` | 厂商回传了 `sign` 但校验不过（密钥不一致） |

订单另有 `last_notify_error`（`notify_request_failed` / `notify_error code=...` / `notify_bad_json` 等），**只表示回调网页方失败，与发卡无关**，见 §6.3。

自愈与兜底三层：

1. **回调仍返回成功**（不让渠道重试风暴），但订单不置 `delivered`。
2. **轮询自愈**：用户或桌面每次 `GET /store/card-orders/{id}` 都会再试一次取卡；厂商接口抖动通常几秒内自己好，用户看到「支付成功，卡密发放中，请稍后刷新」。
3. **手工补发**：dash「卡密订单」→ 筛 `paid` → **补发**打开弹窗：
   - **原路径重取**（`mode=auto`）：按订单原规格/供货方式再走发货。库存模式**先补库存再补发**，否则还是 `out_of_stock`；厂商模式先确认 `vendor_url` 可达。**幂等**：已占用的卡按 `order_id` 反查，不会重复扣库存。
   - **改规格走库存**（`mode=inventory`）：改选规格后从该规格卡池占用一张（**不改实付金额**）；缺货仍 `STORE_020`。
   - **手工填卡密**（`mode=manual`）：线下拿到的卡直接发给用户；库存有则占用，无则登记 `admin_manual`。
   - 后两种**仅**「已收款未发卡」可用；已 `delivered` 不能改卡（`STORE_026`），点「重推回调」即可重发 `order.delivered`。
   - 未支付订单拒绝补发（`STORE_025`）。

审计事件：成功 `store_card_delivered`，失败 `store_card_delivery_failed`，补发 `admin_store_card_redeliver` / 强制履约 `admin_store_card_force_fulfilled`。**巡检就盯 `store_card_delivery_failed`**，它等于「用户付了钱没拿到货」。

### 5.2 退款（现阶段人工）

无退款接口。步骤：渠道商户后台退款 → 把该订单的 `card_key` 设为 `disabled`（已 `sold` 的卡不能改状态，需人工核对后在库表处理并留工单记录）→ 工单里记订单号、卡密、退款流水。是否收回卡密取决于网页方是否已激活，需与网页方确认。

---

## 6. 厂商取卡接口与订单回调（对接网页方）

> **给网页方开发者看的完整文档是 [`WEB_STORE_VENDOR_API.md`](WEB_STORE_VENDOR_API.md)**（含请求/响应示例、Python/Node/PHP 验签代码、curl 自测脚本、联调 checklist）。对接时直接把那份发给对方，本节只讲我方这侧怎么配、怎么排障。

两个方向，都用同一对 `app_key` / `secret`：

| 方向 | 字段 | 何时用 |
|------|------|--------|
| 取卡（我方 → 网页方） | `vendor_url` | 仅 `supply_mode=vendor_api`，用户付款后实时要一张卡 |
| 订单回调（我方 → 网页方） | `notify_url` | 选填；填了就在订单 `paid` / `delivered` 时推送，**两种供货方式都推** |

配置入口：dash「应用与分发 → **供货与回调**」（旧管理页「应用商店」卡片底部同名区块），按 **`app_id::spec_id`** 一条一条配，存在 `app_kv_config.store_card_supply`。页面有**刷新应用与规格**（避免规格下拉为空）、`app_key`/密钥同列栅格对齐；改过 specs 后旧 key 会标「规格已失效」，可 **删除**（`DELETE /admin/store/card-supply`）。

**订单回调 `notify_url` 就在这个入口里配置**——表单第二行「订单回调地址」，列表有「订单回调」列；留空 = 不推送。

| 字段 | 说明 |
|------|------|
| `vendor_url` | 取卡地址（HTTPS，须公网可达）。`vendor_api` 规格必填，否则用户下单 `STORE_023` |
| `notify_url` | **订单回调配置入口**（HTTPS）。留空 = 不推送，也不记失败 |
| `vendor_app_key` | 网页方分配的调用方标识 |
| `vendor_secret` | 签名密钥（取卡与回调共用）。**保存后只回显脱敏值**；`PUT` 时留空表示保留原密钥 |
| `timeout_sec` | 取卡超时 3–60，默认取 `STORE_CARD_VENDOR_TIMEOUT_SEC`（10）。回调超时固定取 `STORE_CARD_NOTIFY_TIMEOUT_SEC`（5） |
| `note` | 备注（联系人、对接群等） |

### 6.0 联调探针与沙箱（配置完立刻测）

网页方须先提供**可公网访问**的测试 URL（见 [`WEB_STORE_VENDOR_API.md`](WEB_STORE_VENDOR_API.md) §1.1）。运营在「供货与回调」：

1. 选应用 + 规格，填入对方测试 `vendor_url` / `notify_url` / `app_key` / `secret` 并保存
2. 点 **测试取卡** / **测试回调 paid** / **测试回调 delivered**（`POST /admin/store/card-supply/test`）
3. 看探针结果：成功会返回卡密或 `ok`；失败显示 `error` 与响应摘要。**探针不建订单、不扣库存**，订单号为 `sc_test_…`

若对方接口尚未就绪，可先点 **填入沙箱地址**，用我方 `{API}/vendor/sandbox` 自测整条链路；沙箱页含 HMAC 计算器与收件箱，可把链接发给网页方开发自测。

正确地址形如 `https://uavrc.uosun.cn/api/vendor/sandbox/card`（**必须含 `/api`**）。若探针报 `HTTP 404` 且 URL 为 `https://uavrc.uosun.cn/vendor/...`，说明基址缺前缀：改 URL 后保存重测，或部署 API ≥1.4.5 后重新「填入沙箱」。

沙箱密钥默认 `ak_sandbox` / `sandbox_secret_change_me`，可用环境变量 `STORE_CARD_SANDBOX_APP_KEY` / `STORE_CARD_SANDBOX_SECRET` 覆盖（仅联调，勿当生产密钥）。

### 6.1 契约要点

请求 `POST {vendor_url}`，JSON 体 `{app_key, app_id, spec_id, order_id, ts, nonce, sign}`：

```
sign = HMAC-SHA256(vendor_secret, app_key + app_id + spec_id + order_id + ts + nonce)   # hex 小写
```

响应 `{code: 200, data: {card_key, expire_at?}, ts?, nonce?, sign?}`。完整字段与错误语义见 `API_CONTRACT.md` §0.2.1「通用厂商加密取卡接口契约」。

三条硬要求：

1. **幂等**：同一 `order_id` 必须永远返回同一张卡。我方超时重试、轮询自愈、人工补发都会重放同一个 `order_id`；不幂等 = 重复发卡 = 网页方自己亏。
2. **时间窗**：`ts` 为 Unix 秒，厂商侧应拒绝偏差超 ±300 秒的请求（我方窗口由 `STORE_CARD_VENDOR_TS_WINDOW_SEC` 控制）。双方须对时（NTP）。
3. **失败要显式**：出错返回非 200 的 `code` + `message`，**不要**返回 200 空卡；我方会把 `code`/`message` 记进订单 `last_error`。

### 6.2 联调 checklist

- [ ] 双方服务器时间偏差 < 60 秒
- [ ] 用测试 `order_id` 调两次，返回**同一张**卡密
- [ ] 卡密符合 `[A-Z0-9-]{8,64}`（否则我方报 `vendor_card_invalid`）
- [ ] 错签名被拒（网页方校验生效）
- [ ] 超时场景：网页方故意延迟 > `timeout_sec`，确认订单停 `paid`、轮询能自愈、管理端补发能出卡
- [ ] 桌面走通一笔 MOCK：下单 → 支付 → 拿卡 → 「填入网页应用」→ 网页激活成功

对接说明同步给网页方开发：[`WEB_STORE_VENDOR_API.md`](WEB_STORE_VENDOR_API.md)（完整版）、[`DEV_INTEGRATION.md`](../backend/docs/guides/DEV_INTEGRATION.md) §6.1（速查）。

### 6.3 订单回调（`notify_url`）

配了就推，两个事件：`order.paid`（收款后、取卡前，不带卡密）与 `order.delivered`（已发卡，带 `card_key`）。签名原文是 `app_key + event + order_id + ts + nonce`，**和取卡不同**，两类报文互不可重放。

运维必须知道的三点：

1. **只推一次，没有重试队列。** 失败写进订单 `last_notify_error`，并记审计事件 `store_card_notify_failed`。
2. **回调失败不等于没发卡。** 订单页显示「通知失败」时用户手里已经有卡，受影响的只有网页方的对账。别当成发货故障去补发库存。
3. **补发会重推 `order.delivered`。** 网页方漏收了通知，让运营点一次「补发」即可（订单已 `delivered` 时补发是幂等的，返回原卡并重推）。

### 6.4 密钥轮换

1. 让网页方**同时接受新旧两个 secret**（灰度窗口）
2. 我方在「供货接口」填入新 `vendor_secret` 保存
3. 用测试订单验证取卡与回调都正常
4. 通知网页方下线旧 secret

轮换记事件 `admin_store_card_supply_updated`（只记 `vendor_url` / `notify_url` 与 `has_secret`，不落明文）。密钥**不进 `.env`、不进仓库**。

---

## 7. 购买后如何进入网页应用（登录绑定）

桌面拿到卡密后，成功弹窗有「填入网页应用」按钮：调宿主桥接 `saveLinkedLogin(app_id, payload)`（**合并语义**，不会冲掉已有凭证），payload 形如：

```json
{
  "card_key": "ABCD1234EFGH5678",
  "card_code": "ABCD1234EFGH5678",
  "spec_id": "month",
  "spec_name": "月卡",
  "purchased_at": "2026-08-10T03:00:00+00:00",
  "source": "desktop_store_purchase"
}
```

写入后落到本机 `config/web_login_bindings.json`（按「应用 + 宿主用户」隔离），网页侧由注入的 `uavrc_host_auth.js` 在桥接就绪时读取并激活/登录。

- 网页侧读取方式与字段：[`docs/WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md) §5
- 自动登录相关任务：[`docs/WEB_SSO_TASKS.md`](WEB_SSO_TASKS.md)
- 前置条件：用户必须**先在桌面「账户」登录宿主账号**，否则写入返回 `host_user_not_authorized`
- 用户也可以直接复制卡密，手工粘贴到网页的激活框（弹窗提供复制按钮）

---

## 8. 故障排查表

### 8.1 用户端报错

| 现象 / 错误码 | 定位 | 处置 |
|---------------|------|------|
| `STORE_020` 库存不足 | 该 `app_id::spec_id` 的 `unused` 为 0 | 导入或生成卡密；查 `stock_map` |
| `STORE_021` 卡密发放中 | 已收款，取卡失败；看订单 `last_error`（对照 §5.1 表） | 等轮询自愈；5 分钟不好就手工补发 |
| `STORE_022` 规格不可用 | 规格 `status=off` / `price_fen<=0` / `spec_id` 被删 | 恢复规格与价格；让用户重新同步商店 |
| `STORE_023` 供货接口未配置 | 规格选了 `vendor_api` 但 `vendor_url` 为空 | 补「供货接口」，或改回 `inventory` |
| `PAY_004` 订单不存在 | 订单号错，或**用别的账号查**（订单仅本人可见） | 核对登录账号与订单归属 |
| `PAY_005` 未启用 MOCK | 生产环境点了「模拟支付」 | 生产必须真实支付 |
| 「请先在「账户」登录后再购买卡密」 | 桌面没有 access token | 先登录宿主账号 |

### 8.2 客户端 / 后台异常

| 现象 | 优先排查 |
|------|----------|
| 桌面「同步商店」失败 | 网络与 API 域名可达；`GET /store/manifest` 是否 200；桌面设置里 API 基址是否指向对的环境 |
| 商店里看不到「购买卡密」按钮 | 该应用是否有 `status=on` 且价格 > 0 的规格；用户是否已重新「同步商店」（规格随缓存下发） |
| 「安装校验失败」 | 入口是否 HTTPS、是否命中白名单（看 `GET /admin/store/allowlist` 的 `effective`）；有 `download_url` 时 `sha256` 是否匹配；`min_host_version` 是否高于用户桌面版本 |
| 重启后台后商店应用全没了 | RDS 未连上（`GET /health` 的 `data_store` 应为 `rds_mysql`），数据只落了内存；用 `tools/restore_store_kv_server.py` 回写 |
| 下单 500 / 发货失败 | 新表未建：跑 `tools/apply_rds_schema_server.py` 直到 `RDS_SCHEMA_OK`（`README_DEPLOY.md` §4.3） |
| 付款成功但订单一直 `created` | 支付回调没进来：`PAY_NOTIFY_BASE_URL` 是否含 `/api`；支付宝回调缺 `python-multipart` 会 500（见 `README_DEPLOY.md` §4.3 说明） |
| 沙箱「测试取卡」探针 404 | 结果里 `url` 是否缺 `/api`（错例 `https://uavrc.uosun.cn/vendor/sandbox/card`，正解 `…/api/vendor/sandbox/card`）。手改 URL 保存重测；确认 `.env` 的 `PAY_NOTIFY_BASE_URL=https://…/api`；API ≥1.4.5 后重新「填入沙箱」会自动补前缀 |
| 卡密订单和会员订单串了 | 订单号前缀是判据：`sc_` 走卡密发货，其余走会员；分流逻辑在 `alipay_notify` / `wechat_notify` |
| 网页方说「没收到支付通知」 | 该规格是否配了 `notify_url`；订单 `last_notify_error` 是什么；对方接口是否 5 秒内应答。卡已发的前提下点「补发」可重推 `order.delivered` |
| 网页方说「收到两次通知」 | 正常现象：补发会重复投递，对方须按 `(order_id, event)` 幂等（已写进 `WEB_STORE_VENDOR_API.md` §4.5） |

### 8.3 改动后先跑本地回归

改过下单、发货、库存或厂商取卡逻辑后，先在本机跑一遍（内存模式、不连 RDS、不联网，脚本内起厂商接口桩）：

```powershell
python tools/verify_store_cards_flow.py     # 最后一行应为 STORE_CARDS_FLOW_OK
python tools/verify_gift_pack_flow.py       # 营销礼包：发卡→激活→领取→库存-1；GIFT_PACK_FLOW_OK
```

覆盖：售罄拦截、导入去重与重跑幂等、库存发卡、轮询/补发不换卡不多扣、订单越权可见性、已售卡不可改状态、厂商未配置拦截、密钥脱敏与留空保留、厂商不可达后补发闭环、未支付拒绝补发、生成与导出、规格下架拦截；回调部分覆盖 `order.paid`→取卡→`order.delivered` 顺序与字段、库存模式同样推送、回调不可达时用户照常拿卡且不误记发货失败、补发只重推 `delivered`、未配 `notify_url` 不推送。礼包脚本另覆盖 vendor SKU 拒绝、领取幂等、0 元 gift 订单、授权卡绑礼包、下架后 pending 可领、空库存 `STORE_020`。

### 8.3b 营销礼包 SOP（摘要）

1. dash「营销」新建礼包（库存或厂商 SKU）→ 库存规格看水位（发放前低于「发放量」时警告）；厂商规格依赖「供货与回调」配置。
2. 发礼包卡，或到「卡密」批量发放勾选礼包 / 对 unused 卡绑礼包。
3. 用户激活后桌面提示赠品；商店「领取」→ 购买记录可见 `channel=gift` 订单。
4. 礼包下架：`status=off`，停止新激活发权；已 pending 不回收。

### 8.4 巡检建议（每次发版后 + 每周）

1. `GET /health` → `data_store=rds_mysql`
2. dash「卡密库存」看各规格水位（规格下拉直接标注剩余量）
3. dash「卡密订单」筛 `paid` 且无卡密的订单（= 待补发）
4. 审计事件里搜 `store_card_delivery_failed`（已收款未发卡，**用户受影响**）与 `store_card_notify_failed`（回调网页方失败，仅影响对方对账）

---

## 9. 相关文件与文档

| 位置 | 内容 |
|------|------|
| [`WEB_STORE_VENDOR_API.md`](WEB_STORE_VENDOR_API.md) | **发给网页方的对接文档**：取卡与回调的示例、验签代码、联调 checklist、须提供公网测试端口 |
| `{API}/vendor/sandbox` | 公开联调沙箱页（HMAC、模拟端点、收件箱） |
| `backend/api/app/store_cards.py` | 规格归一化、卡密生成/校验、厂商 HMAC 取卡与回调推送、探针与沙箱 |
| `backend/api/app/main.py` | 商店与卡密接口、支付回调分流、发货与补发 |
| `backend/api/app/rds_core.py` | `store_app_cards` / `store_card_orders` CRUD 与原子占用 |
| `backend/api/sql/schema_rds.sql` | 建表脚本（权威） |
| `tools/verify_store_cards_flow.py` | 本地全链路回归（含厂商接口桩），见 §8.3 |
| `tools/verify_gift_pack_flow.py` | 营销礼包激活/领取回归，见 §8.3b |
| `backend/api/app/marketing_gifts.py` / `marketing_api.py` | 礼包归一化与路由 |
| `dash/src/pages/Marketing.tsx` | dash「营销」页 |
| `dash/src/pages/Distribution.tsx` | dash「应用与分发」页与 Tab 装配 |
| `dash/src/pages/distribution/StoreAppsTab.tsx` | 应用上架与卡密规格编辑 |
| `dash/src/pages/distribution/StoreCardsTab.tsx` | 卡密库存导入 / 生成 / 导出 / 禁用 |
| `dash/src/pages/distribution/StoreOrdersTab.tsx` | 卡密订单与补发 |
| `dash/src/pages/distribution/StoreSupplyTab.tsx` | 厂商取卡与订单回调配置、探针与沙箱 |
| `dash/src/api/admin.ts` | 管理端接口封装（`/admin/store/*`） |
| `backend/api/app/static/admin.html` | 旧管理页「应用商店」及三个卡密子卡（等价备用） |
| `app/web_platform/app_management.py` | 侧栏切换+热门；主区商店广场（与浏览器堆栈切换）；安装校验与上报、购买卡密 |
| `docs/DESKTOP_UI_SPEC.md` | 桌面 UI 设计规范（商店广场改版真源） |
| [`backend/docs/API_CONTRACT.md`](../backend/docs/API_CONTRACT.md) §0.2 / §0.2.1 | 接口契约与错误码 |
| [`backend/docs/DB_SCHEMA.md`](../backend/docs/DB_SCHEMA.md) | 表结构与 KV key |
| [`backend/docs/guides/ADMIN_SUPPORT.md`](../backend/docs/guides/ADMIN_SUPPORT.md) §5 | 客服话术与管理操作 |
| [`backend/docs/guides/QA_ACCEPTANCE.md`](../backend/docs/guides/QA_ACCEPTANCE.md) §4.0.2 | 验收清单 |
| [`app/web_platform/README.md`](../app/web_platform/README.md) | 桌面本地文件与安装策略 |
| [`docs/WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md) | 宿主桥接契约（含登录绑定） |
