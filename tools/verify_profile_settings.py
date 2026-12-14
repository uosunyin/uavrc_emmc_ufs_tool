"""个人资料（昵称 / 头像）端到端自检：跑在 TestClient 上，无需真实 MySQL。

用法（在 backend/api 目录下）::

    python ../../tools/verify_profile_settings.py

覆盖：昵称校验与落库、头像上传（格式/大小/往返读取）、好友视图带 avatar_url、
未登录拒绝、旧头像清理、头像 URL 随内容变化。
"""
from __future__ import annotations

import io
import os
import sys
from pathlib import Path

API_DIR = Path(__file__).resolve().parent.parent / "backend" / "api"
sys.path.insert(0, str(API_DIR))

os.environ.setdefault("ENABLE_RDS_DATA", "0")
os.environ.setdefault("APP_ENV", "local")
os.environ.setdefault("JWT_SECRET", "profile_settings_test_secret")
os.environ.setdefault("OTP_FIXED_CODE", "123456")
os.environ.setdefault("UAVRC_USER_STORAGE_BACKEND", "local")

from fastapi.testclient import TestClient  # noqa: E402
from PIL import Image  # noqa: E402

from app import main as backend  # noqa: E402

FAILURES: list[str] = []


def check(label: str, cond: bool, extra: str = "") -> None:
    if cond:
        print(f"  PASS  {label}")
    else:
        print(f"  FAIL  {label}  {extra}")
        FAILURES.append(label)


def login(client: TestClient, email: str) -> tuple[str, str]:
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
            "device_fingerprint": f"profile-fp-{email}",
        },
    )
    if r.status_code >= 400:
        raise SystemExit(f"verify-code failed: {r.status_code} {r.text[:300]}")
    data = (r.json() or {}).get("data") or {}
    token = str(data.get("access_token") or "")
    uid = str((data.get("user") or {}).get("id") or "")
    if not token:
        raise SystemExit(f"no access_token in {str(r.json())[:400]}")
    return token, uid


def make_png(size: tuple[int, int] = (512, 300), color=(37, 99, 235)) -> bytes:
    buf = io.BytesIO()
    Image.new("RGB", size, color).save(buf, format="PNG")
    return buf.getvalue()


def main() -> int:
    client = TestClient(backend.app)
    token, uid = login(client, "profile@uavrc.local")
    headers = {"Authorization": f"Bearer {token}"}
    print("uid:", uid)

    print("\n[A] 昵称：校验与落库")
    r = client.patch("/me/profile", json={"display_name": "  飞思达  "}, headers=headers)
    check("改昵称 200", r.status_code == 200, r.text[:200])
    prof = ((r.json().get("data") or {}).get("profile") or {})
    check("首尾空白被裁掉", prof.get("display_name") == "飞思达", str(prof.get("display_name")))
    check("无头像时 avatar_url 为空", prof.get("avatar_url") == "", str(prof.get("avatar_url")))

    r = client.patch("/me/profile", json={"display_name": "   "}, headers=headers)
    check("空昵称被拒 400", r.status_code == 400, str(r.status_code))
    r = client.patch("/me/profile", json={"display_name": "x" * 41}, headers=headers)
    check("超长昵称被拒", r.status_code in (400, 422), str(r.status_code))
    r = client.patch("/me/profile", json={"display_name": "abc"})
    check("未登录 401/403", r.status_code in (401, 403), str(r.status_code))

    print("\n[B] 头像：格式与大小")
    r = client.post("/me/avatar", content=b"not an image", headers=headers)
    check("非图片被拒 400", r.status_code == 400, str(r.status_code))
    check("错误码 PROFILE_003", "PROFILE_003" in r.text, r.text[:200])
    r = client.post("/me/avatar", content=b"\x89PNG\r\n\x1a\n" + b"0" * (600 * 1024), headers=headers)
    check("超过 512KB 被拒 413", r.status_code == 413, str(r.status_code))
    r = client.post("/me/avatar", content=b"", headers=headers)
    check("空内容被拒 400", r.status_code == 400, str(r.status_code))

    print("\n[C] 头像：上传与往返读取")
    png = make_png()
    r = client.post("/me/avatar", content=png, headers=headers)
    check("上传 200", r.status_code == 200, r.text[:300])
    prof = ((r.json().get("data") or {}).get("profile") or {})
    url1 = str(prof.get("avatar_url") or "")
    check("返回 avatar_url", url1.startswith(f"/avatars/{uid}"), url1)

    got = client.get("/me/avatar", headers=headers)
    check("本人头像 200", got.status_code == 200, str(got.status_code))
    check("返回 image/png", got.headers.get("content-type", "").startswith("image/png"),
          got.headers.get("content-type", ""))
    img = Image.open(io.BytesIO(got.content))
    check("归一成 256x256", img.size == (256, 256), str(img.size))

    other = client.get(f"/avatars/{uid}", headers=headers)
    check("按 id 取头像 200", other.status_code == 200, str(other.status_code))
    check("内容一致", other.content == got.content)

    no_auth = client.get(f"/avatars/{uid}")
    check("未登录取头像被拒", no_auth.status_code in (401, 403), str(no_auth.status_code))

    print("\n[D] 换头像：URL 变化且旧对象被清理")
    old_key = str(backend._find_user_by_id(uid)[1].get("avatar_key") or "")
    r = client.post("/me/avatar", content=make_png((300, 300), (220, 38, 38)), headers=headers)
    check("二次上传 200", r.status_code == 200, r.text[:200])
    url2 = str(((r.json().get("data") or {}).get("profile") or {}).get("avatar_url") or "")
    check("URL 随内容变化（缓存失效）", url1 != url2, f"{url1} vs {url2}")
    new_key = str(backend._find_user_by_id(uid)[1].get("avatar_key") or "")
    check("avatar_key 已更新", new_key != old_key, f"{old_key} -> {new_key}")
    try:
        backend.user_object_storage.get_bytes(old_key)
        old_gone = False
    except Exception:
        old_gone = True
    check("旧头像对象确实不存在", old_gone)

    print("\n[E] 好友视图带昵称与头像")
    token2, uid2 = login(client, "peer@uavrc.local")
    headers2 = {"Authorization": f"Bearer {token2}"}
    client.patch("/me/profile", json={"display_name": "对面"}, headers=headers2)
    r = client.post("/friends/invite", json={"email": "peer@uavrc.local"}, headers=headers)
    check("加好友 200", r.status_code == 200, r.text[:200])
    fid = str(((r.json().get("data") or {}).get("friendship") or {}).get("id") or "")
    if fid:
        client.post(f"/friends/{fid}/accept", headers=headers2)
    r = client.get("/friends", headers=headers)
    friends = ((r.json().get("data") or {}).get("friends") or [])
    peer_row = next((f for f in friends if f.get("peer_id") == uid2), {})
    check("好友行带 display_name", peer_row.get("display_name") == "对面", str(peer_row.get("display_name")))
    check("无头像时 avatar_url 为空串（字段存在）", "avatar_url" in peer_row, str(peer_row.get("avatar_url")))

    client.post("/me/avatar", content=make_png((128, 128)), headers=headers2)
    r = client.get("/friends", headers=headers)
    friends = ((r.json().get("data") or {}).get("friends") or [])
    peer_row = next((f for f in friends if f.get("peer_id") == uid2), {})
    check("对方设头像后 avatar_url 有值",
          str(peer_row.get("avatar_url") or "").startswith(f"/avatars/{uid2}"),
          str(peer_row.get("avatar_url")))

    print("\n[F] 登录响应带资料字段")
    r = client.post("/auth/send-code", json={"channel": "email", "target": "profile@uavrc.local"})
    r = client.post(
        "/auth/verify-code",
        json={
            "channel": "email",
            "target": "profile@uavrc.local",
            "code": "123456",
            "platform": "win",
            "device_fingerprint": "profile-fp-profile@uavrc.local",
        },
    )
    user = ((r.json().get("data") or {}).get("user") or {})
    check("user.display_name 存在", "display_name" in user, str(user))
    check("user.avatar_url 存在", "avatar_url" in user, str(user))

    print()
    if FAILURES:
        print(f"FAILED ({len(FAILURES)}): " + ", ".join(FAILURES))
        return 1
    print("ALL PROFILE CHECKS PASSED")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
