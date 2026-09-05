#!/usr/bin/env python3
"""本地回归：营销礼包 → 礼包卡激活 → 领取 → 0 元订单（库存 + 厂商两种供货）。

用法：

    python tools/verify_gift_pack_flow.py

成功时最后一行输出 GIFT_PACK_FLOW_OK。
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

VENDOR_SECRET = "sec_gift_verify"
VENDOR_APP_KEY = "ak_gift"
APP = {
    "app_id": "verify_gift_app",
    "title": "Verify Gift App",
    "entry_url": "https://example.com/gift/",
    "download_url": "https://example.com/gift/pkg.zip",
    "version": "1.0.0",
    "status": "published",
}
_VENDOR_ISSUED: dict[str, str] = {}


class _VendorHandler(BaseHTTPRequestHandler):
    def do_POST(self):  # noqa: N802
        n = int(self.headers.get("Content-Length") or 0)
        body = json.loads(self.rfile.read(n).decode("utf-8"))
        raw = (
            str(body["app_key"])
            + str(body["app_id"])
            + str(body["spec_id"])
            + str(body["order_id"])
            + str(body["ts"])
            + str(body["nonce"])
        )
        expect = hmac.new(VENDOR_SECRET.encode(), raw.encode(), hashlib.sha256).hexdigest()
        if expect != body["sign"]:
            out = {"code": 403, "message": "bad sign"}
        else:
            card = _VENDOR_ISSUED.setdefault(body["order_id"], "VGIFT" + body["order_id"][-8:].upper())
            out = {"code": 200, "data": {"card_key": card}}
        data = json.dumps(out).encode()
        self.send_response(200)
        self.send_header("Content-Type", "application/json")
        self.send_header("Content-Length", str(len(data)))
        self.end_headers()
        self.wfile.write(data)

    def log_message(self, *args):
        pass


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
    main._USERS["u_gift"] = {"id": "u_gift", "email": "gift@example.com", "status": "active"}
    buyer = {"Authorization": "Bearer " + main._issue_jwt("u_gift", "access", None, 3600)}
    aid = APP["app_id"]

    r = c.post(
        "/admin/store/apps",
        headers=admin,
        json={
            **APP,
            "specs": [
                {
                    "spec_id": "month",
                    "name": "月卡",
                    "price_fen": 1000,
                    "status": "on",
                    "supply_mode": "inventory",
                },
                {
                    "spec_id": "vendor",
                    "name": "厂商年卡",
                    "price_fen": 9900,
                    "status": "on",
                    "supply_mode": "vendor_api",
                },
            ],
        },
    )
    if r.status_code != 201:
        _fail(f"upsert app: {r.status_code} {r.text[:300]}")

    # vendor_api SKU 可进礼包（不要求库存）
    r = c.post(
        "/admin/marketing/gift-packs",
        headers=admin,
        json={
            "title": "厂商礼包",
            "status": "on",
            "items": [{"app_id": aid, "spec_id": "vendor"}],
        },
    )
    if r.status_code != 201:
        _fail(f"vendor pack should be accepted: {r.status_code} {r.text[:300]}")
    vpack = r.json()["data"]["pack"]
    if vpack["items"][0].get("supply_mode") != "vendor_api":
        _fail(f"vendor pack meta: {vpack}")

    # 未配置供货接口时领取失败
    vgck = c.post(
        "/admin/marketing/gift-cards/batch-issue",
        headers=admin,
        json={"pack_id": vpack["pack_id"], "count": 1},
    ).json()["data"]["cards"][0]
    vent = c.post("/store/gift-packs/activate", headers=buyer, json={"card_key": vgck}).json()["data"][
        "entitlements"
    ][0]
    r = c.post(f"/store/gift-entitlements/{vent['id']}/claim", headers=buyer)
    if r.status_code != 409 or r.json()["error"]["code"] != "STORE_023":
        _fail(f"expect STORE_023 without vendor cfg: {r.status_code} {r.text[:300]}")

    r = c.put(
        "/admin/store/card-supply",
        headers=admin,
        json={
            "app_id": aid,
            "spec_id": "vendor",
            "vendor_url": vendor_url,
            "vendor_app_key": VENDOR_APP_KEY,
            "vendor_secret": VENDOR_SECRET,
            "timeout_sec": 5,
        },
    )
    if r.status_code >= 300:
        _fail(f"put supply: {r.status_code} {r.text[:300]}")

    r = c.post(f"/store/gift-entitlements/{vent['id']}/claim", headers=buyer)
    if r.status_code != 201:
        _fail(f"vendor claim: {r.status_code} {r.text[:300]}")
    vclaim = r.json()["data"]
    if not str(vclaim.get("card_key") or "").startswith("VGIFT") or vclaim.get("supply_mode") != "vendor_api":
        _fail(f"vendor claim shape: {vclaim}")

    r = c.post(
        "/admin/marketing/gift-packs",
        headers=admin,
        json={
            "title": "新春礼包",
            "status": "on",
            "items": [{"app_id": aid, "spec_id": "month"}],
        },
    )
    if r.status_code != 201:
        _fail(f"create pack: {r.status_code} {r.text[:300]}")
    pack = r.json()["data"]["pack"]
    pack_id = pack["pack_id"]
    if pack.get("items", [{}])[0].get("stock", -1) != 0:
        _fail(f"stock preview before import: {pack}")

    r = c.post(
        "/admin/store/cards/import",
        headers=admin,
        json={"app_id": aid, "spec_id": "month", "cards_text": "GIFT1111AAAA2222\nGIFT3333BBBB4444"},
    )
    if r.status_code >= 300 or (r.json().get("data") or {}).get("inserted") != 2:
        _fail(f"import stock: {r.status_code} {r.text[:300]}")

    packs = c.get("/admin/marketing/gift-packs", headers=admin).json()["data"]["packs"]
    hit = next(p for p in packs if p["pack_id"] == pack_id)
    if hit["items"][0].get("stock") != 2:
        _fail(f"stock after import: {hit}")

    r = c.post(
        "/admin/marketing/gift-cards/batch-issue",
        headers=admin,
        json={"pack_id": pack_id, "count": 1},
    )
    if r.status_code != 201:
        _fail(f"issue gift cards: {r.status_code} {r.text[:300]}")
    gift_ck = r.json()["data"]["cards"][0]

    r = c.post("/store/gift-packs/activate", headers=buyer, json={"card_key": gift_ck})
    if r.status_code != 201:
        _fail(f"activate gift card: {r.status_code} {r.text[:300]}")
    ents = r.json()["data"]["entitlements"]
    if len(ents) != 1 or ents[0].get("status") != "pending":
        _fail(f"entitlements: {ents}")
    ent_id = ents[0]["id"]

    # 幂等再激活
    r2 = c.post("/store/gift-packs/activate", headers=buyer, json={"card_key": gift_ck})
    if r2.status_code != 201 or len(r2.json()["data"]["entitlements"]) != 1:
        _fail(f"re-activate: {r2.status_code} {r2.text[:300]}")

    listed = c.get("/store/gift-entitlements?status=pending", headers=buyer).json()["data"]["entitlements"]
    if len(listed) != 1 or listed[0]["id"] != ent_id:
        _fail(f"list pending: {listed}")

    r = c.post(f"/store/gift-entitlements/{ent_id}/claim", headers=buyer)
    if r.status_code != 201:
        _fail(f"claim: {r.status_code} {r.text[:300]}")
    claim = r.json()["data"]
    if not claim.get("card_key") or not str(claim.get("order_id") or "").startswith("sc_gf_"):
        _fail(f"claim shape: {claim}")
    oid = claim["order_id"]
    card_key = claim["card_key"]

    # 重复领取幂等
    again = c.post(f"/store/gift-entitlements/{ent_id}/claim", headers=buyer).json()["data"]
    if not again.get("already_claimed") or again.get("order_id") != oid:
        _fail(f"claim idempotent: {again}")

    orders = c.get("/store/card-orders?page=1&page_size=20", headers=buyer).json()["data"]["orders"]
    hit_o = next((o for o in orders if o.get("order_id") == oid), None)
    if not hit_o or hit_o.get("amount_fen") != 0 or hit_o.get("channel") != "gift":
        _fail(f"order list: {hit_o}")
    if hit_o.get("card_key") != card_key or hit_o.get("status") != "delivered":
        _fail(f"order delivered: {hit_o}")

    stock = c.get(f"/admin/store/cards?app_id={aid}&spec_id=month", headers=admin).json()["data"]
    if stock["stock_map"].get(f"{aid}::month") != 1:
        _fail(f"stock after claim: {stock['stock_map']}")

    # 授权卡绑礼包 → 激活发权益
    r = c.post(
        "/admin/cards/batch-issue",
        headers=admin,
        json={
            "count": 1,
            "template": "full",
            "validity_days": 30,
            "max_devices": 2,
            "allow_rebind": False,
            "rebind_limit": 0,
            "card_verify_days": 365,
            "cloud_quota_gb": 20,
            "gift_pack_id": pack_id,
        },
    )
    if r.status_code != 201:
        _fail(f"license batch: {r.status_code} {r.text[:300]}")
    lic_ck = r.json()["data"]["cards"][0]
    if r.json()["data"].get("gift_pack_id") != pack_id:
        _fail("batch gift_pack_id missing")

    main._USERS["u_gift2"] = {"id": "u_gift2", "email": "gift2@example.com", "status": "active"}
    buyer2 = {"Authorization": "Bearer " + main._issue_jwt("u_gift2", "access", None, 3600)}
    r = c.post(
        "/licenses/activations/card-key",
        headers=buyer2,
        json={"card_key": lic_ck, "device_fingerprint": "fp_gift_verify"},
    )
    if r.status_code != 201:
        _fail(f"activate license+gift: {r.status_code} {r.text[:300]}")
    data = r.json()["data"]
    if not data.get("gift_pack") or not data.get("entitlements"):
        _fail(f"license activate missing gift: {data}")

    # 礼包下架后新激活不再发权益；已 pending 仍可领
    c.patch(f"/admin/marketing/gift-packs/{pack_id}", headers=admin, json={"status": "off"})
    r = c.post(
        "/admin/marketing/gift-cards/batch-issue",
        headers=admin,
        json={"pack_id": pack_id, "count": 1},
    )
    if r.status_code < 400:
        _fail("issue on off pack should fail")

    # 已有 pending（buyer2）仍可 claim
    ents2 = c.get("/store/gift-entitlements?status=pending", headers=buyer2).json()["data"]["entitlements"]
    if not ents2:
        _fail("buyer2 pending missing")
    r = c.post(f"/store/gift-entitlements/{ents2[0]['id']}/claim", headers=buyer2)
    if r.status_code != 201:
        _fail(f"claim after pack off: {r.status_code} {r.text[:300]}")

    stock2 = c.get(f"/admin/store/cards?app_id={aid}&spec_id=month", headers=admin).json()["data"]
    if int(stock2["stock_map"].get(f"{aid}::month") or 0) != 0:
        _fail(f"stock after second claim: {stock2['stock_map']}")

    # 库存不足
    r = c.post(
        "/admin/marketing/gift-packs",
        headers=admin,
        json={
            "title": "空库存礼包",
            "status": "on",
            "items": [{"app_id": aid, "spec_id": "month"}],
        },
    )
    pid2 = r.json()["data"]["pack"]["pack_id"]
    gck = c.post(
        "/admin/marketing/gift-cards/batch-issue",
        headers=admin,
        json={"pack_id": pid2, "count": 1},
    ).json()["data"]["cards"][0]
    main._USERS["u_gift3"] = {"id": "u_gift3", "email": "gift3@example.com", "status": "active"}
    buyer3 = {"Authorization": "Bearer " + main._issue_jwt("u_gift3", "access", None, 3600)}
    ent3 = c.post("/store/gift-packs/activate", headers=buyer3, json={"card_key": gck}).json()["data"][
        "entitlements"
    ][0]
    r = c.post(f"/store/gift-entitlements/{ent3['id']}/claim", headers=buyer3)
    if r.status_code != 409 or r.json()["error"]["code"] != "STORE_020":
        _fail(f"expect STORE_020 on empty stock: {r.status_code} {r.text[:300]}")

    print("GIFT_PACK_FLOW_OK")
    return 0


if __name__ == "__main__":
    raise SystemExit(main_flow())
