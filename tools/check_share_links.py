"""分享链接六种状态的端到端自检（跑在 TestClient 上，不需要真实 MySQL）。

用法（在 backend/api 目录下）::

    python ../../tools/check_share_links.py

覆盖：正常无密码 / 需要密码（错密码、对密码）/ 已过期 / 已撤回 / 次数用尽 / 链接不存在。
"""
from __future__ import annotations

import os
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parent.parent / "backend" / "api"
sys.path.insert(0, str(API_DIR))

os.environ.setdefault("ENABLE_RDS_DATA", "0")
os.environ.setdefault("APP_ENV", "local")
os.environ.setdefault("JWT_SECRET", "share_link_test_secret")
os.environ.setdefault("OTP_FIXED_CODE", "123456")

from fastapi.testclient import TestClient  # noqa: E402

from app import main as backend  # noqa: E402

FAILURES: list[str] = []


def check(label: str, cond: bool, extra: str = "") -> None:
    if cond:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {extra}")
        FAILURES.append(label)


def login(client: TestClient, email: str) -> str:
    r = client.post("/auth/send-code", json={"channel": "email", "target": email})
    if r.status_code >= 400:
        raise SystemExit(f"send-code failed: {r.status_code} {r.text[:300]}")
    r = client.post(
        "/auth/verify-code",
        json={
            "channel": "email",
            "target": email,
            "code": "123456",
            "platform": "win",
            "device_fingerprint": "share-link-test-fp",
        },
    )
    if r.status_code >= 400:
        raise SystemExit(f"verify-code failed: {r.status_code} {r.text[:300]}")
    body = r.json()
    data = body.get("data") or {}
    token = (
        data.get("access_token")
        or data.get("token")
        or (data.get("tokens") or {}).get("access_token")
        or ""
    )
    if not token:
        raise SystemExit(f"no access_token in {str(body)[:400]}")
    return token


def seed_vault_object(uid: str, ref_id: str) -> None:
    """直接塞一个内存里的 vault 引用，绕过对象存储上传。"""
    backend._SHARE_TEST_REFS = True  # type: ignore[attr-defined]
    try:
        from app import user_cloud

        user_cloud._REFS[ref_id] = {  # type: ignore[attr-defined]
            "ref_id": ref_id,
            "user_id": uid,
            "object_id": "obj_test",
            "entity_id": "",
            "logical_path": "test.bin",
            "display_name": "test.bin",
            "fingerprint": "",
            "created_at": "2026-01-01T00:00:00+00:00",
            "deleted_at": None,
            "purge_after": None,
        }
        user_cloud._OBJECTS["obj_test"] = {  # type: ignore[attr-defined]
            "object_id": "obj_test",
            "user_id": uid,
            "sha256": "0" * 64,
            "size_bytes": 4096,
            "object_key": "objects/obj_test",
            "mime": "application/octet-stream",
            "created_at": "2026-01-01T00:00:00+00:00",
        }
    except Exception as exc:  # pragma: no cover
        print("  warn: seed vault failed:", exc)


def seed_archive_refs(uid: str) -> None:
    """给 archive 分享塞两条同 entity 的引用，用于验证清单页。"""
    try:
        from app import user_cloud

        for idx, (ref_id, name, size) in enumerate(
            (("ref_arch_a", "system_a.img", 8 * 1024 * 1024), ("ref_arch_b", "boot_a.img", 64 * 1024))
        ):
            user_cloud._REFS[ref_id] = {  # type: ignore[attr-defined]
                "ref_id": ref_id,
                "user_id": uid,
                "object_id": f"obj_arch_{idx}",
                "entity_id": "ent_test_arch",
                "logical_path": name,
                "display_name": name,
                "fingerprint": "",
                "created_at": "2026-01-01T00:00:00+00:00",
                "deleted_at": None,
                "purge_after": None,
            }
            user_cloud._OBJECTS[f"obj_arch_{idx}"] = {  # type: ignore[attr-defined]
                "object_id": f"obj_arch_{idx}",
                "user_id": uid,
                "sha256": "0" * 64,
                "size_bytes": size,
                "object_key": f"objects/obj_arch_{idx}",
                "mime": "application/octet-stream",
                "created_at": "2026-01-01T00:00:00+00:00",
            }
    except Exception as exc:  # pragma: no cover
        print("  warn: seed archive failed:", exc)
    # 清单页的「下载」要真的能拿到字节，所以把内容写进本地对象存储
    try:
        from app import user_object_storage

        for idx in (0, 1):
            user_object_storage.put_bytes(
                f"objects/obj_arch_{idx}", b"UAVRC archive sample\n" * 64,
                content_type="application/octet-stream",
            )
    except Exception as exc:  # pragma: no cover
        print("  warn: seed archive blobs failed:", exc)


def seed_peer_share(
    recipient_uid: str, sharer_uid: str, ref_id: str
) -> None:
    """塞一条「好友分享给我」的消息 + 分享者名下的 vault 引用。

    ``/messages/share/presign-download`` 的授权完全依赖这条消息，
    所以测试也必须从消息出发，而不是直接给 ref。
    """
    from app import user_cloud

    seed_vault_object(sharer_uid, ref_id)
    # 服务端复制要真的读到源字节，否则 server_side_copy 报 CLOUD_404。
    try:
        from app import user_object_storage

        user_object_storage.put_bytes(
            "objects/obj_test", b"UAVRC shared sample\n" * 32,
            content_type="application/octet-stream",
        )
    except Exception as exc:  # pragma: no cover
        print("  warn: seed shared blob failed:", exc)
    backend._PEER_MESSAGES.append(  # type: ignore[attr-defined]
        {
            "id": f"msg_share_{ref_id}",
            "from_user": sharer_uid,
            "to_user": recipient_uid,
            "peer_id": sharer_uid,
            "kind": "share_archive",
            "body": "shared.bin",
            "file_ref": f"vault:{ref_id}",
            "extra": {"title": "shared.bin", "entity_id": "ent_shared"},
            "created_at": "2026-05-01T00:00:00+00:00",
        }
    )


def main() -> int:
    client = TestClient(backend.app)
    token = login(client, "demo@uavrc.local")
    headers = {"Authorization": f"Bearer {token}"}

    me = client.get("/auth/me", headers=headers)
    uid = ""
    if me.status_code < 400:
        data = me.json().get("data") or {}
        uid = str(data.get("id") or (data.get("user") or {}).get("id") or "")
    if not uid:
        uid = str(
            (backend._decode_access_token(f"Bearer {token}") or {}).get("sub") or ""
        )
    print("uid:", uid)
    seed_vault_object(uid, "ref_test_001")

    print("\n[A] 无密码长期有效")
    r = client.post(
        "/share/links",
        json={"kind": "file", "ref_id": "ref_test_001", "title": "全盘镜像", "expire_hours": 0},
        headers=headers,
    )
    check("创建 200", r.status_code == 200, r.text[:200])
    share = (r.json().get("data") or {}).get("share") or {}
    tok = share.get("token") or ""
    check("返回 token", bool(tok))
    check("返回 url 且含 /s/", "/s/" in str(share.get("url") or ""), str(share.get("url")))
    check("state=active", share.get("state") == "active", str(share.get("state")))

    page = client.get(f"/s/{tok}")
    check("公开页 200", page.status_code == 200, str(page.status_code))
    check("公开页含下载按钮", "/download" in page.text)

    print("\n[B] 需要密码")
    r = client.post(
        "/share/links",
        json={"kind": "file", "ref_id": "ref_test_001", "title": "带密码", "expire_hours": 24, "password": "pw123"},
        headers=headers,
    )
    tok_pw = ((r.json().get("data") or {}).get("share") or {}).get("token") or ""
    check("创建 200", r.status_code == 200 and bool(tok_pw))
    page = client.get(f"/s/{tok_pw}")
    check("渲染密码表单", "type='password'" in page.text)
    check("不直接给下载链接", "/download" not in page.text.replace("/s/" + tok_pw + "/download'", ""))

    bad = client.post(f"/s/{tok_pw}/verify", content="password=wrong", follow_redirects=False,
                      headers={"Content-Type": "application/x-www-form-urlencoded"})
    check("错密码 303 回页面并带 err=1", bad.status_code == 303 and "err=1" in bad.headers.get("location", ""),
          str(bad.headers.get("location")))

    good = client.post(f"/s/{tok_pw}/verify", content="password=pw123", follow_redirects=False,
                       headers={"Content-Type": "application/x-www-form-urlencoded"})
    check("对密码 303 到下载", good.status_code == 303 and "/download?t=" in good.headers.get("location", ""),
          str(good.headers.get("location")))

    print("\n[C] 已过期")
    r = client.post(
        "/share/links",
        json={"kind": "file", "ref_id": "ref_test_001", "title": "过期样本", "expire_hours": 1},
        headers=headers,
    )
    tok_exp = ((r.json().get("data") or {}).get("share") or {}).get("token") or ""
    backend._SHARE_LINKS[tok_exp]["expire_at"] = "2020-01-01 00:00:00.000"
    page = client.get(f"/s/{tok_exp}")
    check("过期页 410", page.status_code == 410, str(page.status_code))
    check("提示过期", "过期" in page.text)

    print("\n[D] 已撤回")
    r = client.post(
        "/share/links",
        json={"kind": "file", "ref_id": "ref_test_001", "title": "撤回样本", "expire_hours": 0},
        headers=headers,
    )
    tok_rev = ((r.json().get("data") or {}).get("share") or {}).get("token") or ""
    d = client.delete(f"/share/links/{tok_rev}", headers=headers)
    check("撤回 200", d.status_code == 200, d.text[:200])
    page = client.get(f"/s/{tok_rev}")
    check("撤回页 410", page.status_code == 410, str(page.status_code))
    check("提示已撤回", "撤回" in page.text)

    print("\n[E] 次数用尽")
    r = client.post(
        "/share/links",
        json={"kind": "file", "ref_id": "ref_test_001", "title": "限一次", "max_downloads": 1},
        headers=headers,
    )
    tok_once = ((r.json().get("data") or {}).get("share") or {}).get("token") or ""
    backend._SHARE_LINKS[tok_once]["download_count"] = 1
    page = client.get(f"/s/{tok_once}")
    check("次数用尽 410", page.status_code == 410, str(page.status_code))
    check("提示已达上限", "上限" in page.text)

    print("\n[F] 不存在")
    page = client.get("/s/does-not-exist-token")
    check("不存在 404", page.status_code == 404, str(page.status_code))
    check("提示不存在", "不存在" in page.text)

    print("\n[G] 列表与鉴权")
    r = client.get("/share/links", headers=headers)
    check("列表 200", r.status_code == 200, r.text[:200])
    links = (r.json().get("data") or {}).get("links") or []
    check("列表含刚建的 5 条", len(links) >= 5, str(len(links)))
    check("列表含 revoked 状态", any(l.get("state") == "revoked" for l in links))

    no_auth = client.post("/share/links", json={"kind": "file", "ref_id": "x"})
    check("未登录 401/403", no_auth.status_code in (401, 403), str(no_auth.status_code))

    print("\n[H] 项目档案：清单页逐个下载")
    seed_archive_refs(uid)
    r = client.post(
        "/share/links",
        json={"kind": "archive", "entity_id": "ent_test_arch", "title": "iPhone13 全盘档案", "expire_hours": 0},
        headers=headers,
    )
    check("创建 archive 200", r.status_code == 200, r.text[:200])
    tok_arch = ((r.json().get("data") or {}).get("share") or {}).get("token") or ""
    page = client.get(f"/s/{tok_arch}")
    check("清单页 200", page.status_code == 200, str(page.status_code))
    check("列出档案内文件", "system_a.img" in page.text, page.text[:200])
    check("带每项下载链接", f"/s/{tok_arch}/download?ref=" in page.text)
    check("显示文件数与总大小", "2 files" in page.text, page.text[:300])

    one = client.get(f"/s/{tok_arch}/download?ref=ref_arch_a", follow_redirects=False)
    check("单项下载 200（本地直出）", one.status_code == 200, str(one.status_code))
    check("带附件头", "attachment" in one.headers.get("content-disposition", ""))

    print("\n[I] 线上前缀：经 /api 反代时页面链接必须带 /api")
    # 模拟 nginx：Host 为公网域名，且带 X-Forwarded-Proto
    online = {"Host": "uavrc.uosun.cn", "X-Forwarded-Proto": "https"}
    page = client.get(f"/s/{tok}", headers=online)
    check("线上公开页 200", page.status_code == 200, str(page.status_code))
    check("下载按钮带 /api 前缀", f"href='https://uavrc.uosun.cn/api/s/{tok}/download'" in page.text,
          page.text[:400])
    check("页面无裸 /s/ 绝对链接", "href='/s/" not in page.text and "action='/s/" not in page.text)

    page_pw = client.get(f"/s/{tok_pw}", headers=online)
    check("密码表单带 /api 前缀",
          f"action='https://uavrc.uosun.cn/api/s/{tok_pw}/verify'" in page_pw.text, page_pw.text[:400])
    bad = client.post(f"/s/{tok_pw}/verify", content="password=wrong", follow_redirects=False,
                      headers={**online, "Content-Type": "application/x-www-form-urlencoded"})
    check("错密码 303 目标带 /api 前缀",
          bad.headers.get("location", "") == f"https://uavrc.uosun.cn/api/s/{tok_pw}?err=1",
          str(bad.headers.get("location")))
    good = client.post(f"/s/{tok_pw}/verify", content="password=pw123", follow_redirects=False,
                       headers={**online, "Content-Type": "application/x-www-form-urlencoded"})
    check("对密码 303 目标带 /api 前缀",
          str(good.headers.get("location", "")).startswith(
              f"https://uavrc.uosun.cn/api/s/{tok_pw}/download?t="),
          str(good.headers.get("location")))

    page_arch = client.get(f"/s/{tok_arch}", headers=online)
    check("档案清单链接带 /api 前缀",
          f"/api/s/{tok_arch}/download?ref=" in page_arch.text, page_arch.text[:400])

    no_ticket = client.get(f"/s/{tok_pw}/download", follow_redirects=False, headers=online)
    check("缺 ticket 303 回带 /api 前缀的页面",
          no_ticket.headers.get("location", "") == f"https://uavrc.uosun.cn/api/s/{tok_pw}",
          str(no_ticket.headers.get("location")))

    print("\n[J] 好友分享的下载与保存（授权只看分享消息）")
    # 两个用户：分享者 sharer，接收者就是我（uid）。
    # peer 必须是真实用户：/messages/peer 先校验目标存在（MSG_002），否则测不到 MSG_004。
    sharer_uid = "u_sharer_test"
    peer_uid = "u_peer_probe"
    if not backend._find_user_by_id(peer_uid):  # type: ignore[attr-defined]
        backend._USERS["peer-probe@uavrc.local"] = {  # type: ignore[attr-defined]
            "id": peer_uid,
            "email": "peer-probe@uavrc.local",
            "status": "active",
        }
    check("对端用户就绪（分享用例需要）", bool(backend._find_user_by_id(peer_uid)), peer_uid)  # type: ignore[attr-defined]
    seed_peer_share(uid, sharer_uid, "ref_shared_001")
    r = client.post(
        "/messages/share/presign-download", json={"ref_id": "ref_shared_001"}, headers=headers
    )
    check("分享者可下载 200", r.status_code == 200, r.text[:300])
    dl = (r.json().get("data") or {}) if r.status_code == 200 else {}
    check("返回下载地址", bool(dl.get("download_url")), str(dl)[:200])
    check("返回 local_api 模式", dl.get("mode") == "local_api", str(dl.get("mode")))

    # 不是我名下的普通引用（没分享给我）→ 403，不能凭 ref_id 猜别人的对象
    seed_vault_object(sharer_uid, "ref_not_shared")
    r = client.post(
        "/messages/share/presign-download", json={"ref_id": "ref_not_shared"}, headers=headers
    )
    check("未分享的 ref 403", r.status_code == 403, str(r.status_code))
    check("错误码 CLOUD_403", "CLOUD_403" in r.text, r.text[:200])

    r = client.post("/messages/share/presign-download", json={"ref_id": ""}, headers=headers)
    check("空 ref_id 400", r.status_code == 400, str(r.status_code))

    r = client.post("/messages/share/presign-download", json={"ref_id": "ref_shared_001"})
    check("未登录 401/403", r.status_code in (401, 403), str(r.status_code))

    # 保存到我的云盘：可以指定挂到自己的设备，也可以单独文件
    r = client.post(
        "/user/cloud/vault/copy-from-share",
        json={"ref_id": "ref_shared_001", "target_entity_id": "ent_mine"},
        headers=headers,
    )
    check("save 到我的设备 200", r.status_code == 200, r.text[:300])
    r = client.post(
        "/user/cloud/vault/copy-from-share",
        json={"ref_id": "ref_shared_001", "target_entity_id": ""},
        headers=headers,
    )
    check("save 为单独文件 200", r.status_code == 200, r.text[:300])

    # 回归：设备档案分享可能没有单一 vault ref（档案下一个文件都没有，或都还没上云）。
    # 曾经这里 file_ref 为空 → 后端 MSG_004 直接 400，用户看到「之前还能分享，现在不行了」。
    r = client.post(
        f"/messages/peer/{peer_uid}",
        json={
            "kind": "share_archive",
            "body": "空档案",
            "file_ref": "",
            "extra": {"title": "空档案", "entity_id": "ent_empty", "file_count": 0},
        },
        headers=headers,
    )
    check("设备档案可只带 entity_id 分享", r.status_code == 200, r.text[:300])

    # 但 file / share_link 仍必须带 file_ref：放宽只针对档案。
    r = client.post(
        f"/messages/peer/{peer_uid}",
        json={"kind": "file", "body": "x.bin", "file_ref": ""},
        headers=headers,
    )
    check("普通文件仍要求 file_ref", r.status_code == 400, str(r.status_code))
    check("仍是 MSG_004", "MSG_004" in r.text, r.text[:200])
    r = client.post(
        f"/messages/peer/{peer_uid}",
        json={"kind": "share_archive", "body": "x", "file_ref": "", "extra": {}},
        headers=headers,
    )
    check("档案既无 ref 也无 entity_id 仍 400", r.status_code == 400, str(r.status_code))

    # 接收侧：没有 ref 的档案分享也要出现在「好友分享」里，并且能保存
    backend._PEER_MESSAGES.append(  # type: ignore[attr-defined]
        {
            "id": "msg_share_entonly",
            "from_user": sharer_uid,
            "to_user": uid,
            "peer_id": sharer_uid,
            "kind": "share_archive",
            "body": "空档案",
            "file_ref": "",
            "extra": {"title": "空档案", "entity_id": "ent_only_001"},
            "created_at": "2026-05-02T00:00:00+00:00",
        }
    )
    r = client.get("/messages/shares", headers=headers)
    items = ((r.json().get("data") or {}).get("items") or []) if r.status_code == 200 else []
    ent_rows = [it for it in items if str(it.get("entity_id") or "") == "ent_only_001"]
    check("无 ref 的档案分享出现在收件箱", len(ent_rows) == 1, str(items)[:400])
    r = client.post(
        "/user/cloud/vault/copy-from-share",
        json={"entity_id": "ent_only_001", "target_entity_id": ""},
        headers=headers,
    )
    check(
        "无 ref 的档案可保存（不是 CLOUD_403）",
        "CLOUD_403" not in r.text,
        r.text[:300],
    )

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): " + ", ".join(FAILURES))
        return 1
    print("ALL SHARE LINK CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
