# 商店应用：第三方网页方接口文档

> 读者：**网页应用开发方**（在 UAVRC 桌面商店上架应用的一方）。
> 本文讲你们与我方服务端之间的 HTTP 接口（卡密取卡/回调、**发版记录拉取**），可直接照抄示例联调。
> 宿主桥接（WebView 内 JS）见 [`WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md)；我方内部运营口径见 [`WEB_STORE_MAINTENANCE.md`](WEB_STORE_MAINTENANCE.md)。

一句话背景：用户在 UAVRC 桌面客户端的应用商店里，可以按**时长 × 版本**矩阵选 SKU（最多 12 个可售格，例如「月卡·标准 / 年卡·专业」）扫码付款，付完当场拿到一张卡密，再拿这张卡到你们网页里激活。应用版本更新说明则由我方主动拉取你们提供的发版接口，写入商店 `releases` 并随 manifest 下发给桌面。

---

## 1. 你需要做什么：先看这张表

| 能力 | 你要实现的接口 | 典型场景 |
|------|----------------|----------|
| 库存池卡密 `inventory` | **无**（可选回调） | 卡密批量预生成 |
| 厂商取卡 `vendor_api` | **取卡**（§3，必做） | 按需发卡 |
| 订单回调（选做） | **回调**（§4） | 建单、对账、售后 |
| 发版记录（建议） | **发版拉取**（§5） | 商店详情「更新记录」、升级 notes |

> **交叉说明**：我方运营可用「营销礼包」向用户发放商店 SKU 领取权。库存规格领取时从库存池扣一张；厂商规格领取时走你们的取卡接口（与付费下单同一套 HMAC），**不是**改价/免支付旁路之外的第二种取卡协议。

三个概念先对齐：

| 名词 | 含义 |
|------|------|
| `app_id` | 你们这个网页应用在我方商店的唯一标识，例如 `camerasn_pro` |
| `spec_id` | **SKU / 矩阵一格**的标识，同一应用内唯一。建议稳定为 `{duration_id}_{edition_id}`（如 `month_standard`）；旧扁平规格如 `month` / `year` 仍可用 |
| `order_id` | 我方卡密订单号，**固定 `sc_` 前缀**，例如 `sc_1f2e3d4c5b6a7890...`，全局唯一且不复用 |

> **对接契约不变**：取卡与回调报文仍是 `app_id + spec_id + order_id`（回调另含 `event`）。发版拉取**不含** `spec_id` / `order_id`。后台可再配时长档（≤4）、版本档（≤3）与功能标签（1–9）供客户端对比展示——**功能标签不会出现在取卡/回调请求里**。

`app_key` / `secret` 由我方在管理后台配置（或你们提供给我方）。**取卡、回调与发版拉取可共用同一对密钥**（签名原文不同，互不可重放）。发版凭证配在「应用商店」应用级字段，不绑具体 SKU。

---

## 1.1 联调前你们必须提供的测试端口

我方服务器会从公网主动 POST 到你们的地址，因此：

| 要求 | 说明 |
|------|------|
| **可公网访问** | 提供预发/测试环境的 HTTPS URL。`localhost`、内网 IP、仅 VPN 可达地址**我方打不到** |
| 取卡 URL | `vendor_api` 规格必填，例如 `https://test.your-domain.com/api/uavrc/card` |
| 回调 URL | 选填，例如 `https://test.your-domain.com/api/uavrc/notify` |
| 发版 URL | 建议提供，例如 `https://test.your-domain.com/api/uavrc/releases` |
| 凭证 | 一对测试用 `app_key` / `secret`（可与生产分开；发版可与取卡共用） |

把以上项交给我方运营后，对方会在管理后台填入并点：

- **测试取卡** / **测试回调**（「供货与回调」）
- **测试拉取** / **同步发版**（「应用商店」编辑弹窗）

探针结果会当场显示成功/失败与响应摘要。联调通过后再换成生产地址。

### 我方提供的联调沙箱页（可选）

若你们接口还没就绪，可先打开我方沙箱自行摸契约：

- 页面：`{API基址}/vendor/sandbox`（生产示例 `https://uavrc.uosun.cn/api/vendor/sandbox`）
- 内置模拟取卡：`POST …/vendor/sandbox/card`
- 内置回调接收：`POST …/vendor/sandbox/notify`
- 内置发版拉取：`POST …/vendor/sandbox/releases`
- 收件箱、HMAC 计算器、一键复制 curl

运营也可在后台点「填入沙箱地址」自测整条探针链路，确认我方侧配置无误后再切到你们的测试端口。

> 正确沙箱地址必须带 **`/api`**：如 `https://uavrc.uosun.cn/api/vendor/sandbox/releases`。若填成 `https://uavrc.uosun.cn/vendor/sandbox/releases`（缺 `/api`），探针会报 `HTTP 404`。

---

## 2. 签名规则（多接口共用一套算法）

算法固定：**HMAC-SHA256，输出十六进制小写**。密钥是 `secret`，**永远不出现在报文里**。

区别只在拼接的原文：

| 场景 | 签名原文（直接字符串拼接，无分隔符） |
|------|--------------------------------------|
| 取卡请求（我方 → 你们） | `app_key + app_id + spec_id + order_id + ts + nonce` |
| 取卡响应（你们 → 我方，选填） | `card_key + ts + nonce` |
| 订单回调（我方 → 你们） | `app_key + event + order_id + ts + nonce` |
| 发版拉取请求（我方 → 你们） | `app_key + app_id + ts + nonce` |
| 发版拉取响应（你们 → 我方，选填） | `app_id + ts + nonce` |

> 各类报文签名原文刻意不同，一类报文的签名无法被拿去重放成另一类。

其它约定：

- `ts`：Unix 秒的**字符串**形式，如 `"1786000000"`。请校验与本地时间的偏差在 **±300 秒**内，超出直接拒绝。
- `nonce`：16 位随机十六进制字符串，用于防重放。建议按 `nonce` 做 5 分钟内去重。
- 传输一律 `Content-Type: application/json`，UTF-8。
- 生产环境请使用 HTTPS。

### 验签代码

Python：

```python
import hmac, hashlib, time

def check_sign(body: dict, secret: str) -> bool:
    raw = (
        str(body["app_key"]) + str(body["app_id"]) + str(body["spec_id"])
        + str(body["order_id"]) + str(body["ts"]) + str(body["nonce"])
    )
    expect = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, str(body.get("sign", "")).lower()):
        return False
    return abs(int(time.time()) - int(body["ts"])) <= 300
```

Node.js：

```js
const crypto = require("crypto");

function checkSign(body, secret) {
  const raw = `${body.app_key}${body.app_id}${body.spec_id}${body.order_id}${body.ts}${body.nonce}`;
  const expect = crypto.createHmac("sha256", secret).update(raw).digest("hex");
  const ok = crypto.timingSafeEqual(Buffer.from(expect), Buffer.from(String(body.sign || "").toLowerCase()));
  return ok && Math.abs(Math.floor(Date.now() / 1000) - Number(body.ts)) <= 300;
}
```

PHP：

```php
function check_sign(array $body, string $secret): bool {
    $raw = $body['app_key'] . $body['app_id'] . $body['spec_id']
         . $body['order_id'] . $body['ts'] . $body['nonce'];
    $expect = hash_hmac('sha256', $raw, $secret);
    return hash_equals($expect, strtolower($body['sign'] ?? ''))
        && abs(time() - (int)$body['ts']) <= 300;
}
```

---

## 3. 取卡接口（你们实现，我方调用）

仅当规格配置为 `supply_mode=vendor_api` 时使用。我方在**确认收款之后**调用，拿到卡密就展示给用户。

- 地址：由你们提供，我方填入管理后台的 `vendor_url`
- 方法：`POST`，JSON
- 超时：默认 **10 秒**（可按规格调为 3–60 秒），超时我方视为失败

### 3.1 请求（我方发出）

```json
{
  "app_key": "ak_7c1f9b2e",
  "app_id": "camerasn_pro",
  "spec_id": "month",
  "order_id": "sc_1f2e3d4c5b6a78901f2e3d4c5b6a7890",
  "ts": "1786000000",
  "nonce": "9f8e7d6c5b4a3210",
  "sign": "3b1f0c7d5e9a4c2b8f6d1e0a7c3b5d9f2e8a1c4b6d0f3e7a9c5b2d8f1e6a0c4b"
}
```

### 3.2 成功响应（你们返回）

```json
{
  "code": 200,
  "data": {
    "card_key": "ABCD1234EFGH5678",
    "expire_at": "2027-01-01T00:00:00Z"
  },
  "ts": "1786000001",
  "nonce": "9f8e7d6c5b4a3210",
  "sign": "7e2a9c1b5d3f8e0a4c6b2d9f1e7a3c5b8d0f2e6a9c4b1d7f3e5a8c0b2d6f9e1a"
}
```

| 字段 | 必填 | 说明 |
|------|------|------|
| `code` | 是 | `200` / `0` / `"success"` 均视为成功；其它一律失败 |
| `data.card_key` | 是 | 卡密明文，须匹配 `[A-Z0-9-]{8,64}`（大写字母、数字、短横线） |
| `data.expire_at` | 否 | 仅作记录，我方不做过期判断 |
| `ts` / `nonce` / `sign` | 否 | 回传则我方按 `card_key + ts + nonce` 验签；不回传就跳过校验 |

HTTP 状态码请用 `200`，业务结果放在 `code` 里。

### 3.3 失败响应

```json
{ "code": 4001, "message": "库存不足" }
```

我方会把 `code` 与 `message` 记进订单的 `last_error`，运营在后台看得到。**订单会停在「已收款、待发卡」，我方会自动重试并支持人工补发**（见 §3.5）。

### 3.4 三条硬性要求

1. **同一 `order_id` 必须永远返回同一张卡。** 我方在超时重试、用户轮询自愈、人工补发时都会用同一个 `order_id` 重放请求。不做幂等 = 同一笔订单发出多张卡，损失在你们这边。建议实现：以 `order_id` 为唯一索引落库，命中已有记录直接返回原卡。
2. **失败要显式返回错误码。** 不要返回 `code: 200` 但 `card_key` 为空，也不要返回 HTML 错误页；我方会报 `vendor_card_invalid` / `vendor_bad_json`，排查成本高。
3. **接口要快。** 用户正盯着支付成功页等卡密。超过超时时间我方就断开，虽然能补救，但体验是「支付成功，卡密发放中」。

### 3.5 我方的失败重试逻辑（你们需要知道）

```mermaid
sequenceDiagram
  participant U as User
  participant B as UAVRC_API
  participant V as VendorAPI

  U->>B: 支付成功
  B->>V: 取卡（第 1 次）
  V--xB: 超时 / 报错
  Note over B: 订单停在 paid，记录 last_error
  U->>B: 客户端每 2 秒轮询订单
  B->>V: 取卡（自动重试，同一 order_id）
  V-->>B: card_key
  B-->>U: status=delivered + card_key
```

如果一直失败，我方运营会在后台点「补发」，仍然是同一个 `order_id`。

### 3.6 用 curl 模拟我方请求

把下面脚本里的 `SECRET` / `APP_KEY` / `URL` 换成你们的，即可自测（包括幂等：跑两次应返回同一张卡）：

```bash
SECRET="your_secret"
APP_KEY="ak_7c1f9b2e"
APP_ID="camerasn_pro"
SPEC_ID="month"
ORDER_ID="sc_test_$(date +%s)"
TS=$(date +%s)
NONCE=$(openssl rand -hex 8)
SIGN=$(printf '%s' "${APP_KEY}${APP_ID}${SPEC_ID}${ORDER_ID}${TS}${NONCE}" \
  | openssl dgst -sha256 -hmac "$SECRET" -r | cut -d' ' -f1)

curl -sS -X POST https://vendor.example.com/api/uavrc/card \
  -H 'Content-Type: application/json' \
  -d "{\"app_key\":\"$APP_KEY\",\"app_id\":\"$APP_ID\",\"spec_id\":\"$SPEC_ID\",\"order_id\":\"$ORDER_ID\",\"ts\":\"$TS\",\"nonce\":\"$NONCE\",\"sign\":\"$SIGN\"}"
```

---

## 4. 订单回调（我方推送，你们接收）

**选做**。你们提供一个 `notify_url` 交给我方配置，之后订单收款与发卡时我方会主动 POST 通知。库存供货、厂商供货**都会推**。

用途：你们侧提前建单、做营收对账、给用户发短信/邮件、风控。**不要**把发卡逻辑依赖在回调上 —— 发卡的权威路径是 §3 的取卡接口。

### 4.1 两个事件

| `event` | 触发时机 | 是否含 `card_key` |
|---------|----------|-------------------|
| `order.paid` | 我方确认收款、**在取卡之前** | 否 |
| `order.delivered` | 卡密已发给用户 | 是 |

正常一笔订单你们会收到 2 条（`order.paid` → `order.delivered`）。若取卡失败过，`order.delivered` 会在自愈或人工补发成功后才到达，可能延后几分钟。

### 4.2 请求体

`order.paid`：

```json
{
  "event": "order.paid",
  "app_key": "ak_7c1f9b2e",
  "app_id": "camerasn_pro",
  "spec_id": "month",
  "spec_name": "月卡",
  "order_id": "sc_1f2e3d4c5b6a78901f2e3d4c5b6a7890",
  "amount_fen": 1000,
  "channel": "alipay",
  "status": "paid",
  "paid_at": "2026-08-10T07:20:31.482000+00:00",
  "provider_trade_no": "2026081022001440031234567890",
  "ts": "1786000010",
  "nonce": "1a2b3c4d5e6f7081",
  "sign": "d4c3b2a1908f7e6d5c4b3a2918f7e6d5c4b3a2918f7e6d5c4b3a2918f7e6d5c4"
}
```

`order.delivered`（在上面基础上多三个字段）：

```json
{
  "event": "order.delivered",
  "app_key": "ak_7c1f9b2e",
  "app_id": "camerasn_pro",
  "spec_id": "month",
  "spec_name": "月卡",
  "order_id": "sc_1f2e3d4c5b6a78901f2e3d4c5b6a7890",
  "amount_fen": 1000,
  "channel": "alipay",
  "status": "delivered",
  "paid_at": "2026-08-10T07:20:31.482000+00:00",
  "provider_trade_no": "2026081022001440031234567890",
  "card_key": "ABCD1234EFGH5678",
  "delivered_at": "2026-08-10T07:20:32.117000+00:00",
  "supply_mode": "vendor_api",
  "ts": "1786000012",
  "nonce": "0f1e2d3c4b5a6978",
  "sign": "a1b2c3d4e5f60718293a4b5c6d7e8f90a1b2c3d4e5f60718293a4b5c6d7e8f90"
}
```

字段说明：

| 字段 | 说明 |
|------|------|
| `event` | `order.paid` / `order.delivered` |
| `amount_fen` | 实付金额，**单位为分**（1000 = 10.00 元） |
| `channel` | `alipay` / `wechat` |
| `status` | 推送时刻的订单状态，与 `event` 对应 |
| `paid_at` / `delivered_at` | ISO 8601（UTC） |
| `provider_trade_no` | 支付渠道流水号，对账用；MOCK 环境为 `mock_xxx` |
| `card_key` | 仅 `order.delivered` 有 |
| `supply_mode` | 仅 `order.delivered` 有：`inventory` / `vendor_api` |
| `ts` / `nonce` / `sign` | 见 §2，签名原文是 `app_key + event + order_id + ts + nonce` |

### 4.3 你们该怎么应答

只要 HTTP `200` 即可，body 可以为空。若返回 JSON，我方按 `code` 判定：`200` / `0` / `success` 算成功，其它算失败。

```json
{ "code": 200 }
```

### 4.4 接收端参考实现

```python
import hmac, hashlib, time
from flask import Flask, request, jsonify

app = Flask(__name__)
SECRET = "your_secret"

@app.post("/api/uavrc/notify")
def uavrc_notify():
    body = request.get_json(force=True) or {}
    raw = f"{body.get('app_key')}{body.get('event')}{body.get('order_id')}{body.get('ts')}{body.get('nonce')}"
    expect = hmac.new(SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, str(body.get("sign", "")).lower()):
        return jsonify(code=403, message="bad sign"), 200
    if abs(int(time.time()) - int(body.get("ts", 0))) > 300:
        return jsonify(code=403, message="expired"), 200

    # 幂等：同一 (order_id, event) 只处理一次
    if already_handled(body["order_id"], body["event"]):
        return jsonify(code=200)

    if body["event"] == "order.paid":
        create_or_update_order(body)          # 建单/记应收
    elif body["event"] == "order.delivered":
        bind_card_to_order(body["order_id"], body["card_key"])

    mark_handled(body["order_id"], body["event"])
    return jsonify(code=200)
```

### 4.5 重要限制（务必知悉）

- **我方只推一次，不做自动重试队列。** 推送失败仅记录在订单的 `last_notify_error` 与审计日志里，运营在后台能看到「通知失败」。
- **回调失败不影响用户拿卡。** 用户侧照常显示卡密；受影响的只有你们的对账。
- **人工补发会重新推 `order.delivered`。** 所以你们的处理必须按 `(order_id, event)` 幂等，收到重复推送要能安全忽略。
- **不要用回调做发卡触发器。** `vendor_api` 模式下发卡靠 §3；`inventory` 模式下卡密本来就是你们给的。
- 回调超时 **5 秒**，请把重活丢进队列后立即返回。

---

## 5. 发版记录接口（你们实现，我方调用）

用于商店「更新记录」与桌面升级 notes。我方运营在 dash「应用商店」配置 `releases_url` 后点 **测试拉取 / 同步发版**；同步成功后按 `version` **合并**写入我方 `releases`（本地独有版本保留），并可更新应用头 `version` / `download_url` / `entry_url`。

- 地址：由你们提供，填入应用级 `releases_url`
- 方法：`POST`，JSON
- 超时：默认 **10 秒**
- 鉴权：HMAC-SHA256，签名原文 `app_key + app_id + ts + nonce`（**无** `spec_id` / `order_id`）
- 密钥：可与取卡共用同一对 `app_key` / `secret`

未实现本接口时，仍可把发版 JSON 材料交给运营手工录入（见 [`WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md) §1.4 备选）。

### 5.1 请求（我方发出）

```json
{
  "app_key": "ak_7c1f9b2e",
  "app_id": "camerasn_pro",
  "ts": "1786000000",
  "nonce": "9f8e7d6c5b4a3210",
  "sign": "3b1f0c7d5e9a4c2b8f6d1e0a7c3b5d9f2e8a1c4b6d0f3e7a9c5b2d8f1e6a0c4b"
}
```

请校验 `ts` 与本地时间偏差在 **±300 秒**内；`nonce` 建议 5 分钟内去重。

### 5.2 成功响应（你们返回）

```json
{
  "code": 200,
  "data": {
    "version": "1.2.0",
    "download_url": "https://example.com/app/",
    "entry_url": "https://example.com/app/",
    "sha256": "",
    "releases": [
      {
        "version": "1.2.0",
        "description_zh": "修复登录超时",
        "description_en": "Fix login timeout",
        "download_url": "https://example.com/app/1.2.0",
        "entry_url": "https://example.com/app/",
        "sha256": "",
        "published_at": "2026-08-12T00:00:00Z"
      }
    ]
  },
  "ts": "1786000001",
  "nonce": "9f8e7d6c5b4a3210",
  "sign": "…"
}
```

| 字段 | 必填 | 说明 |
|------|------|------|
| `code` | 是 | `200` / `0` / `"success"` 均视为成功 |
| `data.releases[]` | 是* | 发版列表；*若为空则须提供 `data.version` 且至少能归一出一条 |
| `releases[].version` | 是 | 应用内唯一 |
| `releases[].description_zh` / `description_en` | 至少一侧 | 各 ≤ 2000；桌面按界面语言展示 |
| `releases[].download_url` / `entry_url` | 否 | http(s)；缺省回填头字段或应用当前头 |
| `data.version` 等头字段 | 否 | 有则同步更新商店应用头版本 |
| `ts` / `nonce` / `sign` | 否 | 回传则我方按 `app_id + ts + nonce` 验签；不回传则跳过 |

HTTP 状态码请用 `200`，业务结果放在 `code` 里。公开 manifest 仅下发截断后的 `releases`（最多 20 条），**不会**把你们的 `releases_url` / 密钥发给客户端。

### 5.3 验签示例（Python）

```python
import hmac, hashlib, time

def check_releases_sign(body: dict, secret: str) -> bool:
    raw = str(body["app_key"]) + str(body["app_id"]) + str(body["ts"]) + str(body["nonce"])
    expect = hmac.new(secret.encode(), raw.encode(), hashlib.sha256).hexdigest()
    if not hmac.compare_digest(expect, str(body.get("sign", "")).lower()):
        return False
    return abs(int(time.time()) - int(body["ts"])) <= 300
```

### 5.4 沙箱自测

```bash
# 先算 sign：app_key + app_id + ts + nonce
curl -sS -X POST 'https://uavrc.uosun.cn/api/vendor/sandbox/releases' \
  -H 'Content-Type: application/json' \
  -d '{"app_key":"ak_sandbox","app_id":"demo","ts":"<unix>","nonce":"<16hex>","sign":"<hmac>"}'
```

---

## 6. 联调 checklist

按顺序跑一遍，全绿即可上线：

- [ ] 双方服务器时间偏差 < 60 秒（建议开 NTP）
- [ ] **已向我方提交可公网访问的测试 URL**（取卡；回调/发版若要用也一并提交），不是 localhost
- [ ] 打开我方沙箱页 `{API}/vendor/sandbox`（生产须为 `…/api/vendor/sandbox`），用 HMAC 计算器核对签名原文
- [ ] 确认取卡/回调/发版绝对 URL 含 `/api`；缺前缀时探针会 HTTP 404
- [ ] 用 §3.6 的 curl 脚本调你们取卡接口，返回结构正确
- [ ] 用 §5.4 或运营「测试拉取」验证发版接口
- [ ] **同一 `order_id` 连调两次，返回同一张卡密**
- [ ] 故意改错 `sign`，你们能拒绝
- [ ] 故意把 `ts` 改成 10 分钟前，你们能拒绝
- [ ] 返回的卡密匹配 `[A-Z0-9-]{8,64}`
- [ ] 我方运营在后台对你们的测试 URL 点「测试取卡」显示成功
- [ ] （若配了回调）后台点「测试回调 paid / delivered」均成功；你们侧按 `(order_id, event)` 幂等
- [ ] 你们故意延迟超过超时时间：我方订单停在 `paid`，恢复后自愈或补发能拿到卡（且还是同一张）
- [ ] 配好正式 `notify_url` 后，我方 MOCK 一笔订单，你们能依次收到 `order.paid` 与 `order.delivered` 且验签通过
- [ ] 桌面客户端走通一笔：选规格 → 扫码 → 拿到卡密 → 在你们网页激活成功

我方提供的联调支持：可在预发环境用 `PAYMENT_MOCK=1` 造单，不需要真实付款。请联系我方运营开通预发的 `app_key` / `secret` 与规格配置。

---

## 7. 密钥轮换

`secret` 泄露或定期更换时，按这个顺序做，全程不中断交易：

1. 你们侧**同时接受新旧两个 secret**（验签任一通过即可）
2. 通知我方，我方在管理后台填入新 `secret` 保存
3. 用一笔测试订单确认取卡与回调都正常
4. 你们下线旧 `secret`

密钥只存在双方服务端配置里，不进代码仓库、不进客户端。

---

## 8. 用户拿到卡密之后

桌面客户端在支付成功弹窗里除了展示卡密，还提供「填入网页应用」按钮：点了之后卡密会写进本机的登录绑定，你们的网页在 UAVRC 内嵌浏览器里打开时可以直接读到，实现免手输激活。

payload 形如：

```json
{
  "card_key": "ABCD1234EFGH5678",
  "card_code": "ABCD1234EFGH5678",
  "spec_id": "month",
  "spec_name": "月卡",
  "purchased_at": "2026-08-10T07:20:32+00:00",
  "source": "desktop_store_purchase"
}
```

读取方式（`UavrcHost.getLinkedLogin`）与完整桥接 SDK 见 **[`WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md) §5**。

要点：拿到的 payload 里如果只有 `card_key` 而没有你们自家的会话字段，说明这是**一张待激活的新卡**，应当走激活流程，激活成功后再调 `saveLinkedLogin` 写回完整会话。

---

## 9. 错误速查

我方记录在订单 `last_error` / `last_notify_error` 里的取值，报障时把它发给我方运营即可定位：

| 取值 | 含义 | 通常是谁的问题 |
|------|------|----------------|
| `vendor_not_configured` | 我方没配 `vendor_url` / `app_key` / `secret` | 我方 |
| `vendor_request_failed: ...` | 网络不通或超时 | 你们的服务或网络 |
| `vendor_bad_json` / `vendor_bad_body` | 返回的不是合法 JSON 对象（常见于返回了 HTML 错误页） | 你们 |
| `vendor_error code=... msg=...` | 你们显式返回了失败 | 你们（按 message 判断） |
| `vendor_card_invalid` | 卡密不符合 `[A-Z0-9-]{8,64}` 或为空 | 你们 |
| `vendor_sign_mismatch` | 你们回传了 `sign` 但校验不过 | 密钥不一致 |
| `notify_request_failed: ...` | 回调地址不通或超时 | 你们的服务或网络 |
| `notify_error code=... msg=...` | 你们回调接口返回了失败码 | 你们 |
| `notify_bad_json` / `notify_bad_body` | 回调应答不是合法 JSON 对象 | 你们 |
| `releases_not_configured` / `releases_url_invalid` | 我方未配发版 URL/密钥或 URL 非法 | 我方 |
| `vendor_releases_empty` / `vendor_releases_not_array` | 发版响应无可用 `releases` | 你们 |

用户侧可能看到的提示与对应错误码：

| 用户看到 | 错误码 | 含义 |
|----------|--------|------|
| 该规格暂时售罄 | `STORE_020` | 库存池空了（`inventory` 模式） |
| 支付成功，卡密发放中 | `STORE_021` | 已收款，取卡还没成功，正在重试 |
| 规格不可用 | `STORE_022` | 规格下架 / 未定价 |
| 供货接口未配置 | `STORE_023` | 我方没配 `vendor_url` |
| 发版拉取失败 | `STORE_030` | 同步发版时第三方接口失败 |

---

## 10. 相关文档

| 文档 | 内容 |
|------|------|
| [`backend/docs/API_CONTRACT.md`](../backend/docs/API_CONTRACT.md) §0.2 / §0.2.1 | 完整接口契约（含发版拉取管理端与卡密用户端） |
| [`WEB_HOST_BRIDGE_SDK.md`](WEB_HOST_BRIDGE_SDK.md) | 宿主桥接 SDK；§1.4 无发版接口时的材料备选 |
| [`WEB_STORE_MAINTENANCE.md`](WEB_STORE_MAINTENANCE.md) | 我方运营：配 URL → 测试 → 同步发版、库存、补发 |
| [`backend/docs/guides/DEV_INTEGRATION.md`](../backend/docs/guides/DEV_INTEGRATION.md) §6.1 | 联调入口速查 |
| `{API}/vendor/sandbox` | 联调沙箱页（HMAC、模拟取卡/回调/发版、收件箱） |
