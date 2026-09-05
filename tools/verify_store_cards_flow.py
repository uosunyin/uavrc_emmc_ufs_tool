#!/usr/bin/env python3
"""本地回归：商店应用卡密下单 → 发货 → 补发 → 厂商取卡 → 订单回调（内存模式，不连 RDS/不联网）。

用法（仓库任意目录）：

    python tools/verify_store_cards_flow.py

成功时最后一行输出 STORE_CARDS_FLOW_OK。脚本内起一个本地 HTTP 桩同时扮演厂商取卡接口与
网页方回调接收端，覆盖「已收款但取卡失败 → 补发闭环」「同 order_id 幂等」
「order.paid → 取卡 → order.delivered 顺序」「回调不可达不影响用户拿卡」几条最容易出事的路径。
配套人工验收清单见 backend/docs/guides/QA_ACCEPTANCE.md §4.0.2。
"""
from __future__ import annotations

import hashlib
import hmac
import json
import os
import sys
import threading
from http.server import BaseHTTPRequestHandler, HTTPServer
from pathlib import Path

REPO_ROOT = Path(__file__).resolve().parents[1]
os.environ.setdefault("PAYMENT_MOCK", "1")
os.environ.setdefault("UAVRC_DATA_STORE", "memory")
sys.path.insert(0, str(REPO_ROOT / "backend" / "api"))

from fastapi.testclient import TestClient  # noqa: E402

from app import main  # noqa: E402

VENDOR_SECRET = "sec_verify_123"
VENDOR_APP_KEY = "ak_verify"
APP = {
    "app_id": "verify_store_app",
    "title": "Verify Store App",
    "entry_url": "https://example.com/verify/",
    "download_url": "https://example.com/verify/pkg.zip",
    "version": "1.0.0",
    "status": "published",
}
_VENDOR_ISSUED: dict[str, str] = {}
# 网页方收到的回调，按到达顺序追加；元素为 (order_id, event, body)
_NOTIFY_LOG: list[tuple[str, str, dict]] = []


class _VendorHandler(BaseHTTPRequestHandler):
    """一个桩扮演网页方两个接口：POST /card 取卡，POST /notify 收订单回调。"""

    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        out = self._handle_notify(body) if self.path.startswith("/notify") else self._handle_card(body)
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def _handle_card(self, body: dict) -> dict:
        raw = (
            str(body["app_key"]) + str(body["app_id"]) + str(body["spec_id"])
            + str(body["order_id"]) + str(body["ts"]) + str(body["nonce"])
        )
        expect = hmac.new(VENDOR_SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if expect != body["sign"]:
            return {"code": 403, "message": "bad sign"}
        card = _VENDOR_ISSUED.setdefault(body["order_id"], "VERIFYCARD" + body["order_id"][-6:].upper())
        return {"code": 200, "data": {"card_key": card}}

    def _handle_notify(self, body: dict) -> dict:
        raw = (
            str(body.get("app_key")) + str(body.get("event"))
            + str(body.get("order_id")) + str(body.get("ts")) + str(body.get("nonce"))
        )
        expect = hmac.new(VENDOR_SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if expect != str(body.get("sign") or ""):
            return {"code": 403, "message": "bad sign"}
        _NOTIFY_LOG.append((str(body.get("order_id")), str(body.get("event")), body))
        return {"code": 200}

    def log_message(self, *args):
        pass


def _events_of(order_id: str) -> list[str]:
    return [e for oid, e, _ in _NOTIFY_LOG if oid == order_id]


def _last_notify(order_id: str, event: str) -> dict:
    for oid, ev, body in reversed(_NOTIFY_LOG):
        if oid == order_id and ev == event:
            return body
    return {}


def _fail(msg: str) -> None:
    print("FAIL:", msg)
    raise SystemExit(1)


def main_flow() -> int:
    srv = HTTPServer(("127.0.0.1", 0), _VendorHandler)
    port = srv.server_address[1]
    threading.Thread(target=srv.serve_forever, daemon=True).start()
    vendor_url = f"http://127.0.0.1:{port}/card"

    c = TestClient(main.app)
    admin = {"Authorization": "Bearer " + main._issue_admin_jwt("admin", "verify@example.com", True)}
    main._USERS["u_verify"] = {"id": "u_verify", "email": "verify@example.com", "status": "active"}
    buyer = {"Authorization": "Bearer " + main._issue_jwt("u_verify", "access", None, 3600)}
    aid = APP["app_id"]

    # 1) 上架应用 + 两个规格（库存 / 厂商）
    r = c.post(
        "/admin/store/apps",
        headers=admin,
        json={
            **APP,
            "specs": [
                {"spec_id": "month", "name": "月卡", "price_fen": 1000, "description": "30 天", "status": "on", "supply_mode": "inventory"},
                {"spec_id": "year", "name": "年卡", "price_fen": 9900, "status": "on", "supply_mode": "vendor_api"},
            ],
        },
    )
    if r.status_code != 201 or len(r.json()["data"]["app"]["specs"]) != 2:
        _fail(f"upsert app: {r.status_code} {r.text[:300]}")

    # 公开视图不得泄露 supply_mode / 库存数量
    pub_specs = [a for a in c.get("/store/apps").json()["data"]["apps"] if a["app_id"] == aid][0]["specs"]
    if any("supply_mode" in s or "stock" in s for s in pub_specs):
        _fail(f"public view leaks internals: {pub_specs}")
    if [s["spec_id"] for s in pub_specs] != ["month", "year"]:
        _fail(f"public specs: {pub_specs}")
    if pub_specs[0]["in_stock"] is not False:
        _fail("month should be out of stock before import")

    # 2) 库存为空时下单被拒
    r = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "month", "channel": "alipay"})
    if r.status_code != 409 or r.json()["error"]["code"] != "STORE_020":
        _fail(f"expect STORE_020: {r.status_code} {r.text[:300]}")

    # 3) 导入卡密：文本内重复只算一张；重跑整批全部跳过
    r = c.post(
        "/admin/store/cards/import",
        headers=admin,
        json={"app_id": aid, "spec_id": "month", "cards_text": "AAAA1111BBBB2222\nAAAA1111BBBB2222\nCCCC3333DDDD4444"},
    )
    d = r.json().get("data") or {}
    if r.status_code >= 300 or (d.get("parsed"), d.get("inserted"), d.get("skipped")) != (2, 2, 0):
        _fail(f"import: {r.status_code} {r.text[:300]}")
    d2 = c.post(
        "/admin/store/cards/import",
        headers=admin,
        json={"app_id": aid, "spec_id": "month", "cards_text": "AAAA1111BBBB2222\nCCCC3333DDDD4444"},
    ).json().get("data") or {}
    if (d2.get("inserted"), d2.get("skipped")) != (0, 2):
        _fail(f"re-import not idempotent: {d2}")

    # 4) 库存模式：下单 → mock-pay → 拿卡
    r = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "month", "channel": "alipay"})
    if r.status_code != 201:
        _fail(f"create order: {r.status_code} {r.text[:300]}")
    o1 = r.json()["data"]
    if not o1["order_id"].startswith("sc_") or o1["amount_fen"] != 1000:
        _fail(f"order shape: {o1}")
    paid = c.post(f"/store/card-orders/{o1['order_id']}/mock-pay", headers=buyer).json().get("data") or {}
    if paid.get("status") != "delivered" or not paid.get("card_key"):
        _fail(f"mock-pay: {paid}")
    card1 = paid["card_key"]

    # 轮询与补发都不该换卡、不该多扣库存
    if c.get(f"/store/card-orders/{o1['order_id']}", headers=buyer).json()["data"]["card_key"] != card1:
        _fail("poll changed card")
    r = c.post(f"/admin/store/card-orders/{o1['order_id']}/redeliver", headers=admin)
    if (r.json().get("data") or {}).get("card_key") != card1:
        _fail(f"redeliver not idempotent: {r.text[:300]}")
    stock = c.get(f"/admin/store/cards?app_id={aid}&spec_id=month", headers=admin).json()["data"]
    if stock["stock_map"].get(f"{aid}::month") != 1:
        _fail(f"stock after sale: {stock['stock_map']}")

    # 5) 订单仅本人可见
    other = {"Authorization": "Bearer " + main._issue_jwt("u_other", "access", None, 3600)}
    if c.get(f"/store/card-orders/{o1['order_id']}", headers=other).status_code != 404:
        _fail("order visible to other user")

    # 6) 已售出卡密不可改状态；未售出可禁用且不再计入库存
    if c.patch(f"/admin/store/cards/{card1}/status", headers=admin, json={"status": "disabled"}).json()["error"]["code"] != "STORE_024":
        _fail("sold card status changed")
    unused = [x["card_key"] for x in stock["cards"] if x["status"] == "unused"][0]
    if c.patch(f"/admin/store/cards/{unused}/status", headers=admin, json={"status": "disabled"}).status_code >= 300:
        _fail("disable unused failed")
    if c.get(f"/admin/store/cards?app_id={aid}&spec_id=month", headers=admin).json()["data"]["stock_map"].get(f"{aid}::month"):
        _fail("disabled card still counted as stock")

    # 7) 厂商模式：未配置供货接口 → STORE_023
    r = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "year", "channel": "wechat"})
    if r.status_code != 409 or r.json()["error"]["code"] != "STORE_023":
        _fail(f"expect STORE_023: {r.status_code} {r.text[:300]}")
    r = c.put(
        "/admin/store/card-supply",
        headers=admin,
        json={"app_id": aid, "spec_id": "year", "vendor_url": vendor_url, "vendor_app_key": VENDOR_APP_KEY, "vendor_secret": VENDOR_SECRET, "timeout_sec": 5},
    )
    if r.status_code >= 300:
        _fail(f"put supply: {r.status_code} {r.text[:300]}")
    sup = c.get("/admin/store/card-supply", headers=admin).json()["data"]["entries"]
    if f"{aid}::year" not in sup:
        _fail(f"supply key missing: {sup}")
    if VENDOR_SECRET in json.dumps(sup):
        _fail(f"secret leaked in read: {sup}")
    if not sup[f"{aid}::year"].get("has_secret"):
        _fail(f"has_secret missing: {sup}")

    o2 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "year", "channel": "wechat"}).json()["data"]["order_id"]
    got = c.post(f"/store/card-orders/{o2}/mock-pay", headers=buyer).json().get("data") or {}
    if got.get("status") != "delivered" or not str(got.get("card_key") or "").startswith("VERIFYCARD"):
        _fail(f"vendor deliver: {got}")

    # 只改备注（secret 留空）不该弄丢密钥
    c.put("/admin/store/card-supply", headers=admin, json={"app_id": aid, "spec_id": "year", "vendor_url": vendor_url, "vendor_app_key": VENDOR_APP_KEY, "note": "keep"})
    o3 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "year", "channel": "wechat"}).json()["data"]["order_id"]
    if not (c.post(f"/store/card-orders/{o3}/mock-pay", headers=buyer).json().get("data") or {}).get("card_key"):
        _fail("secret not preserved when vendor_secret left blank")

    # 8) 厂商不可达：已收款订单停在 paid，恢复后补发闭环且不重复发卡
    srv.shutdown()
    srv.server_close()
    o4 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "year", "channel": "wechat"}).json()["data"]["order_id"]
    r = c.post(f"/store/card-orders/{o4}/mock-pay", headers=buyer)
    if r.status_code != 409 or r.json()["error"]["code"] != "STORE_021":
        _fail(f"expect STORE_021: {r.status_code} {r.text[:300]}")
    cur = c.get(f"/store/card-orders/{o4}", headers=buyer).json()["data"]
    if cur["status"] != "paid" or cur.get("card_key") or not cur.get("delivery_message"):
        _fail(f"failed order shape: {cur}")
    bad = [x for x in c.get("/admin/store/card-orders", headers=admin).json()["data"]["orders"] if x["order_id"] == o4][0]
    if not bad.get("last_error"):
        _fail(f"last_error missing: {bad}")

    srv2 = HTTPServer(("127.0.0.1", port), _VendorHandler)
    threading.Thread(target=srv2.serve_forever, daemon=True).start()
    fixed = c.post(f"/admin/store/card-orders/{o4}/redeliver", headers=admin).json().get("data") or {}
    if fixed.get("status") != "delivered" or not fixed.get("card_key"):
        _fail(f"redeliver after outage: {fixed}")
    if _VENDOR_ISSUED[o4] != fixed["card_key"]:
        _fail("vendor idempotency broken")

    # 9) 未支付订单不可补发
    o5 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "year", "channel": "wechat"}).json()["data"]["order_id"]
    if c.post(f"/admin/store/card-orders/{o5}/redeliver", headers=admin).json()["error"]["code"] != "STORE_025":
        _fail("unpaid order redelivered")

    # 10) 生成 + 导出 CSV
    gen = c.post("/admin/store/cards/generate", headers=admin, json={"app_id": aid, "spec_id": "month", "count": 3}).json().get("data") or {}
    if len(gen.get("cards") or []) != 3:
        _fail(f"generate: {gen}")
    csv = c.get(f"/admin/store/cards/export.csv?app_id={aid}&spec_id=month", headers=admin)
    if csv.status_code != 200 or gen["cards"][0] not in csv.text:
        _fail(f"export csv: {csv.status_code} {csv.text[:200]}")

    # 11) 不传 specs 保存不清空规格；规格下架后不可购买
    c.post("/admin/store/apps", headers=admin, json={**APP, "title": "Verify Store App 2", "version": "1.0.1"})
    keep = [a for a in c.get("/admin/store/apps", headers=admin).json()["data"]["apps"] if a["app_id"] == aid][0]
    if len(keep["specs"]) != 2:
        _fail(f"specs dropped on partial save: {keep}")
    specs_off = [dict(s, status="off") if s["spec_id"] == "month" else s for s in keep["specs"]]
    c.post("/admin/store/apps", headers=admin, json={**APP, "version": "1.0.1", "specs": specs_off})
    r = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "month", "channel": "alipay"})
    if r.status_code != 400 or r.json()["error"]["code"] != "STORE_022":
        _fail(f"expect STORE_022: {r.status_code} {r.text[:300]}")

    # 12) 订单回调：厂商模式下必须是 order.paid（取卡前、无卡密）→ order.delivered（带卡密）
    notify_url = f"http://127.0.0.1:{port}/notify"
    c.put(
        "/admin/store/card-supply",
        headers=admin,
        json={"app_id": aid, "spec_id": "year", "vendor_url": vendor_url, "vendor_app_key": VENDOR_APP_KEY, "notify_url": notify_url, "timeout_sec": 5},
    )
    sup = c.get("/admin/store/card-supply", headers=admin).json()["data"]["entries"]
    if sup[f"{aid}::year"].get("notify_url") != notify_url:
        _fail(f"notify_url not persisted: {sup[f'{aid}::year']}")

    o6 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "year", "channel": "wechat"}).json()["data"]["order_id"]
    got = c.post(f"/store/card-orders/{o6}/mock-pay", headers=buyer).json().get("data") or {}
    if got.get("status") != "delivered":
        _fail(f"vendor order with notify: {got}")
    if _events_of(o6) != ["order.paid", "order.delivered"]:
        _fail(f"notify order/events wrong: {_events_of(o6)}")
    ev_paid = _last_notify(o6, "order.paid")
    if ev_paid.get("card_key") or ev_paid.get("status") != "paid":
        _fail(f"order.paid must not carry card_key: {ev_paid}")
    if ev_paid.get("amount_fen") != 9900 or ev_paid.get("channel") != "wechat":
        _fail(f"order.paid payload: {ev_paid}")
    ev_done = _last_notify(o6, "order.delivered")
    if ev_done.get("card_key") != got.get("card_key") or ev_done.get("supply_mode") != "vendor_api":
        _fail(f"order.delivered payload: {ev_done}")

    # 库存模式同样推送（只配 notify_url、不配 vendor_url）
    keep = [a for a in c.get("/admin/store/apps", headers=admin).json()["data"]["apps"] if a["app_id"] == aid][0]
    c.post("/admin/store/apps", headers=admin, json={**APP, "version": "1.0.1", "specs": [dict(s, status="on") for s in keep["specs"]]})
    r = c.put(
        "/admin/store/card-supply",
        headers=admin,
        json={"app_id": aid, "spec_id": "month", "vendor_app_key": VENDOR_APP_KEY, "vendor_secret": VENDOR_SECRET, "notify_url": notify_url},
    )
    if r.status_code >= 300:
        _fail(f"put notify-only supply: {r.status_code} {r.text[:300]}")
    o7 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "month", "channel": "alipay"}).json()["data"]["order_id"]
    got7 = c.post(f"/store/card-orders/{o7}/mock-pay", headers=buyer).json().get("data") or {}
    if got7.get("status") != "delivered":
        _fail(f"inventory order with notify: {got7}")
    if _events_of(o7) != ["order.paid", "order.delivered"]:
        _fail(f"inventory notify events: {_events_of(o7)}")
    if _last_notify(o7, "order.delivered").get("supply_mode") != "inventory":
        _fail(f"inventory supply_mode in notify: {_last_notify(o7, 'order.delivered')}")

    # 13) 回调不可达：用户照常拿卡，只记 last_notify_error；补发只重推 delivered
    srv2.shutdown()
    srv2.server_close()
    o8 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "month", "channel": "alipay"}).json()["data"]["order_id"]
    got8 = c.post(f"/store/card-orders/{o8}/mock-pay", headers=buyer).json().get("data") or {}
    if got8.get("status") != "delivered" or not got8.get("card_key"):
        _fail(f"notify outage blocked delivery: {got8}")
    row = [x for x in c.get("/admin/store/card-orders", headers=admin).json()["data"]["orders"] if x["order_id"] == o8][0]
    if not row.get("last_notify_error"):
        _fail(f"last_notify_error missing: {row}")
    if row.get("last_error"):
        _fail(f"notify failure must not be recorded as delivery failure: {row}")

    srv3 = HTTPServer(("127.0.0.1", port), _VendorHandler)
    threading.Thread(target=srv3.serve_forever, daemon=True).start()
    fixed = c.post(f"/admin/store/card-orders/{o8}/redeliver", headers=admin).json().get("data") or {}
    if fixed.get("card_key") != got8["card_key"]:
        _fail(f"redeliver changed card: {fixed}")
    if _events_of(o8) != ["order.delivered"]:
        _fail(f"redeliver should repush delivered only: {_events_of(o8)}")
    row = [x for x in c.get("/admin/store/card-orders", headers=admin).json()["data"]["orders"] if x["order_id"] == o8][0]
    if row.get("last_notify_error"):
        _fail(f"last_notify_error not cleared after repush: {row}")

    # 未配 notify_url 的规格不产生任何推送
    c.put("/admin/store/card-supply", headers=admin, json={"app_id": aid, "spec_id": "month", "vendor_app_key": VENDOR_APP_KEY, "notify_url": ""})
    o9 = c.post("/store/card-orders", headers=buyer, json={"app_id": aid, "spec_id": "month", "channel": "alipay"}).json()["data"]["order_id"]
    if (c.post(f"/store/card-orders/{o9}/mock-pay", headers=buyer).json().get("data") or {}).get("status") != "delivered":
        _fail("order without notify_url failed to deliver")
    if _events_of(o9):
        _fail(f"notify pushed without notify_url: {_events_of(o9)}")

    # 14) 管理端探针 + 沙箱：不建真实订单
    sb = c.get("/vendor/sandbox/config").json().get("data") or {}
    if not sb.get("app_key") or not sb.get("secret"):
        _fail(f"sandbox config: {sb}")
    if c.get("/vendor/sandbox").status_code != 200:
        _fail("sandbox html missing")

    probe_vendor = c.post(
        "/admin/store/card-supply/test",
        headers=admin,
        json={
            "app_id": aid,
            "spec_id": "year",
            "kind": "vendor",
            "vendor_url": f"http://127.0.0.1:{port}/card",
            "vendor_app_key": VENDOR_APP_KEY,
            "vendor_secret": VENDOR_SECRET,
            "timeout_sec": 5,
        },
    ).json().get("data") or {}
    if not probe_vendor.get("ok") or not str(probe_vendor.get("card_key") or "").startswith("VERIFYCARD"):
        _fail(f"admin vendor probe: {probe_vendor}")

    probe_paid = c.post(
        "/admin/store/card-supply/test",
        headers=admin,
        json={
            "app_id": aid,
            "spec_id": "year",
            "kind": "notify",
            "event": "order.paid",
            "notify_url": f"http://127.0.0.1:{port}/notify",
            "vendor_app_key": VENDOR_APP_KEY,
            "vendor_secret": VENDOR_SECRET,
        },
    ).json().get("data") or {}
    if not probe_paid.get("ok"):
        _fail(f"admin notify probe: {probe_paid}")
    probe_oid = str(probe_paid.get("order_id") or "")
    if not probe_oid.startswith("sc_test_") or "order.paid" not in _events_of(probe_oid):
        _fail(f"probe paid not recorded: oid={probe_oid} events={_events_of(probe_oid)}")

    # 直连沙箱取卡：同 order_id 幂等
    import time as _time
    from uuid import uuid4 as _uuid4
    from app import store_cards as sc

    ts = str(int(_time.time()))
    nonce = _uuid4().hex[:16]
    oid = "sc_test_sandbox_idem"
    sign = sc.vendor_sign(sb["secret"], sb["app_key"], aid, "year", oid, ts, nonce)
    body = {"app_key": sb["app_key"], "app_id": aid, "spec_id": "year", "order_id": oid, "ts": ts, "nonce": nonce, "sign": sign}
    r1 = c.post("/vendor/sandbox/card", json=body).json()
    r2 = c.post("/vendor/sandbox/card", json=body).json()
    if r1.get("code") != 200 or r1.get("data", {}).get("card_key") != r2.get("data", {}).get("card_key"):
        _fail(f"sandbox card idempotency: {r1} {r2}")
    inbox = c.get("/vendor/sandbox/inbox").json().get("data", {}).get("items") or []
    if not any(x.get("kind") == "card" and x.get("ok") for x in inbox):
        _fail(f"sandbox inbox empty: {inbox[:3]}")

    # 15) SKU 矩阵：4×3 截断、公开视图含 features、用户订单列表鉴权
    from app import store_cards as store_cards_mod

    durs = [{"duration_id": f"d{i}", "name": f"时长{i}", "days": 30 * i} for i in range(1, 6)]  # 5→截断 4
    eds = [{"edition_id": f"e{i}", "name": f"版{i}", "feature_values": {"f1": True}} for i in range(1, 5)]  # 4→3
    feats = [{"feature_id": f"f{i}", "label": f"功能{i}", "value_type": "bool"} for i in range(1, 12)]  # 11→9
    cells = []
    for d in durs:
        for e in eds:
            cells.append(
                {
                    "spec_id": f"{d['duration_id']}_{e['edition_id']}",
                    "name": "",
                    "price_fen": 1990,
                    "list_price_fen": 2990,
                    "status": "on",
                    "supply_mode": "inventory",
                    "duration_id": d["duration_id"],
                    "edition_id": e["edition_id"],
                }
            )
    # 额外塞几条超上限 SKU，验证截断到 12
    for i in range(5):
        cells.append(
            {
                "spec_id": f"extra_{i}",
                "name": f"额外{i}",
                "price_fen": 100,
                "status": "on",
                "supply_mode": "inventory",
                "duration_id": "d1",
                "edition_id": "e1",
            }
        )
    cat = store_cards_mod.normalize_catalog(durations=durs, editions=eds, features=feats, specs=cells)
    if len(cat["durations"]) != 4 or len(cat["editions"]) != 3 or len(cat["features"]) != 9:
        _fail(f"catalog truncate: d={len(cat['durations'])} e={len(cat['editions'])} f={len(cat['features'])}")
    if len(cat["specs"]) > 12:
        _fail(f"specs not capped: {len(cat['specs'])}")

    matrix_app = {
        "app_id": "verify_matrix_app",
        "title": "Matrix App",
        "entry_url": "https://example.com/matrix/",
        "download_url": "https://example.com/matrix/pkg.zip",
        "version": "1.0.0",
        "status": "published",
        "durations": cat["durations"],
        "editions": cat["editions"],
        "features": cat["features"],
        "specs": [
            {
                **s,
                "status": "on",
                "supply_mode": "inventory",
                "price_fen": 1500,
            }
            for s in cat["specs"][:2]
        ],
    }
    r = c.post("/admin/store/apps", headers=admin, json=matrix_app)
    if r.status_code != 201:
        _fail(f"matrix upsert: {r.status_code} {r.text[:300]}")
    pub = [a for a in c.get("/store/apps").json()["data"]["apps"] if a["app_id"] == "verify_matrix_app"][0]
    if not pub.get("features") or "supply_mode" in (pub.get("specs") or [{}])[0]:
        _fail(f"public catalog features/leak: {pub}")
    if not pub.get("durations") or not pub.get("editions"):
        _fail(f"public catalog missing durations/editions: {pub}")

    mid = pub["specs"][0]["spec_id"]
    c.post(
        "/admin/store/cards/import",
        headers=admin,
        json={"app_id": "verify_matrix_app", "spec_id": mid, "cards_text": "MATRIX1111AAAA2222"},
    )
    o_m = c.post(
        "/store/card-orders",
        headers=buyer,
        json={"app_id": "verify_matrix_app", "spec_id": mid, "channel": "alipay"},
    ).json()["data"]["order_id"]
    paid_m = c.post(f"/store/card-orders/{o_m}/mock-pay", headers=buyer).json().get("data") or {}
    if paid_m.get("status") != "delivered":
        _fail(f"matrix order deliver: {paid_m}")

    lst = c.get("/store/card-orders?page=1&page_size=20", headers=buyer).json().get("data") or {}
    if not any(x.get("order_id") == o_m for x in (lst.get("orders") or [])):
        _fail(f"buyer order list missing: {lst}")
    foreign = [
        x
        for x in (c.get("/store/card-orders", headers=other).json().get("data") or {}).get("orders") or []
        if x.get("order_id") == o_m
    ]
    if foreign:
        _fail("other user can see matrix order in list")
    anon = c.get("/store/card-orders")
    if anon.status_code < 400:
        _fail(f"anon list should be rejected: {anon.status_code}")

    srv3.shutdown()
    srv3.server_close()
    print("STORE_CARDS_FLOW_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_flow())
