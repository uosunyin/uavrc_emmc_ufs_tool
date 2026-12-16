"""HTTP client for /user/cloud/* using host-provided request callable."""

from __future__ import annotations

import hashlib
import os
import urllib.error
import urllib.parse
import urllib.request
from typing import Any, Callable, Dict, Optional


class CloudSyncError(RuntimeError):
    def __init__(self, code: str, message: str, detail: Optional[dict] = None):
        super().__init__(f"{code}: {message}")
        self.code = code
        self.message = message
        self.detail = detail or {}


ApiRequestFn = Callable[..., Dict[str, Any]]


class CloudSyncClient:
    def __init__(self, api_request: ApiRequestFn, bearer_token_fn: Callable[[], str]):
        self._api_request = api_request
        self._bearer_token_fn = bearer_token_fn

    def _token(self) -> str:
        tok = (self._bearer_token_fn() or "").strip()
        if not tok:
            raise CloudSyncError("AUTH_006", "未登录")
        return tok

    def _call(self, method: str, path: str, payload: Optional[dict] = None, timeout: int = 60) -> Dict[str, Any]:
        try:
            res = self._api_request(method, path, payload, self._token(), timeout=timeout)
        except TypeError:
            # Older callables without timeout kw
            res = self._api_request(method, path, payload, self._token(), timeout)
        except RuntimeError as e:
            msg = str(e)
            if ": " in msg:
                code, message = msg.split(": ", 1)
                raise CloudSyncError(code.strip() or "CLOUD_002", message.strip() or msg) from e
            raise CloudSyncError("CLOUD_002", msg) from e
        except Exception as e:
            raise CloudSyncError("CLOUD_002", str(e)) from e
        if not isinstance(res, dict):
            raise CloudSyncError("CLOUD_002", "接口返回异常")
        if res.get("ok") is False:
            err = res.get("error") or {}
            raise CloudSyncError(
                str(err.get("code") or "CLOUD_002"),
                str(err.get("message") or "请求失败"),
                err.get("detail") if isinstance(err.get("detail"), dict) else {},
            )
        data = res.get("data")
        return data if isinstance(data, dict) else {}

    def get_quota(self) -> Dict[str, Any]:
        return self._call("GET", "/user/cloud/quota", None, timeout=20)

    def get_profile(self) -> Dict[str, Any]:
        return self._call("GET", "/user/cloud/profile", None, timeout=30)

    def put_profile(self, payload: dict, version: Optional[int] = None) -> Dict[str, Any]:
        body: Dict[str, Any] = {"payload": payload}
        if version is not None:
            body["version"] = int(version)
        return self._call("PUT", "/user/cloud/profile", body, timeout=60)

    def list_vault(self, entity_id: str = "") -> Dict[str, Any]:
        q = f"?entity_id={urllib.parse.quote(entity_id)}" if entity_id else ""
        return self._call("GET", f"/user/cloud/vault{q}", None, timeout=30)

    def upload_file(
        self,
        path: str,
        *,
        entity_id: str = "",
        logical_path: str = "",
        display_name: str = "",
        fingerprint: str = "",
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> Dict[str, Any]:
        abs_path = os.path.abspath(path)
        if not os.path.isfile(abs_path):
            raise CloudSyncError("CLOUD_404", "本地文件不存在")
        size = os.path.getsize(abs_path)
        sha = fingerprint or _sha256_file(abs_path, progress_cb=None)
        presign = self._call(
            "POST",
            "/user/cloud/vault/presign-upload",
            {
                "sha256": sha,
                "size": int(size),
                "entity_id": entity_id or None,
                "logical_path": logical_path or None,
                "display_name": display_name or os.path.basename(abs_path),
                "fingerprint": fingerprint or sha,
            },
            timeout=60,
        )
        if presign.get("instant"):
            return presign
        upload_url = str(presign.get("upload_url") or "")
        headers = dict(presign.get("upload_headers") or {})
        mode = str(presign.get("mode") or "")
        object_key = str(presign.get("object_key") or "")
        if not upload_url:
            raise CloudSyncError("CLOUD_002", "未返回上传地址")
        _put_file_to_url(
            abs_path,
            upload_url,
            headers=headers,
            bearer=self._token() if mode == "local_api" else None,
            progress_cb=progress_cb,
        )
        return self._call(
            "POST",
            "/user/cloud/vault/complete",
            {
                "sha256": sha,
                "size": int(size),
                "object_key": object_key,
                "entity_id": entity_id or None,
                "logical_path": logical_path or None,
                "display_name": display_name or os.path.basename(abs_path),
                "fingerprint": fingerprint or sha,
            },
            timeout=60,
        )

    def download_ref(
        self,
        ref_id: str,
        dest_path: str,
        *,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        info = self._call("POST", "/user/cloud/vault/presign-download", {"ref_id": ref_id}, timeout=30)
        return self._download_from_info(info, dest_path, progress_cb=progress_cb)

    def download_shared_ref(
        self,
        ref_id: str,
        dest_path: str,
        *,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        """下载**好友分享给我**的对象。

        ``/user/cloud/vault/presign-download`` 只认自己名下的引用，好友的 ref
        会 404；这里走 ``/messages/share/presign-download``（按分享消息授权），
        不占接收方配额，也不产生副本。
        """
        info = self._call("POST", "/messages/share/presign-download", {"ref_id": ref_id}, timeout=30)
        return self._download_from_info(info, dest_path, progress_cb=progress_cb)

    def list_shared_archive_files(self, entity_id: str) -> Dict[str, Any]:
        """好友分享给我的设备档案里有哪些云端文件（下载到「下载/<档案名>/」用）。"""
        eid = str(entity_id or "")
        if not eid:
            return {"items": []}
        q = urllib.parse.quote(eid)
        return self._call("GET", f"/messages/share/archive-files?entity_id={q}", None, timeout=30)

    def report_share_receipt(self, message_id: str, action: str) -> Dict[str, Any]:
        """告诉服务端「我已下载 / 已保存」，发送方的卡片据此显示回执。

        只有收件人能上报（服务端校验），失败不影响本地已记录的状态。
        """
        mid = str(message_id or "")
        if not mid:
            return {}
        return self._call(
            "POST", f"/messages/{mid}/receipt", {"action": str(action or "download")}, timeout=20
        )

    def _download_from_info(
        self,
        info: Dict[str, Any],
        dest_path: str,
        *,
        progress_cb: Optional[Callable[[int, int], None]] = None,
    ) -> str:
        info = info or {}
        url = str(info.get("download_url") or "")
        mode = str(info.get("mode") or "")
        if not url:
            raise CloudSyncError("CLOUD_002", "未返回下载地址")
        os.makedirs(os.path.dirname(dest_path) or ".", exist_ok=True)
        _get_url_to_file(
            url,
            dest_path,
            bearer=self._token() if mode == "local_api" else None,
            progress_cb=progress_cb,
        )
        return dest_path

    def delete_ref(self, ref_id: str) -> Dict[str, Any]:
        """Soft-delete into recycle bin (default 30 days)."""
        return self._call("DELETE", f"/user/cloud/vault/{ref_id}", None, timeout=30)

    def copy_from_share(
        self,
        ref_id: str = "",
        entity_id: str = "",
        *,
        target_entity_id: str = "",
        display_name: str = "",
        logical_path: str = "",
    ) -> Dict[str, Any]:
        """把好友分享的对象复制进自己的云盘（服务端复制，客户端零流量）。

        ``target_entity_id`` 决定副本挂到自己的哪台设备上；留空即单独文件。
        """
        payload = {
            "ref_id": ref_id or "",
            "entity_id": entity_id or "",
            "target_entity_id": target_entity_id or "",
            "display_name": display_name or "",
            "logical_path": logical_path or "",
        }
        return self._call("POST", "/user/cloud/vault/copy-from-share", payload, timeout=120)

    def list_trash(self, entity_id: str = "") -> Dict[str, Any]:
        q = f"?entity_id={urllib.parse.quote(entity_id)}" if entity_id else ""
        return self._call("GET", f"/user/cloud/vault/trash{q}", None, timeout=30)

    def restore_trash(self, ref_id: str) -> Dict[str, Any]:
        return self._call("POST", f"/user/cloud/vault/trash/{ref_id}/restore", None, timeout=30)

    def purge_trash(self, ref_id: str) -> Dict[str, Any]:
        """Permanently delete a trash ref; may remove blob if orphaned."""
        return self._call("DELETE", f"/user/cloud/vault/trash/{ref_id}", None, timeout=30)

    def purge_expired_trash(self) -> Dict[str, Any]:
        return self._call("POST", "/user/cloud/vault/trash/purge-expired", None, timeout=60)

    def delete_profile_entity(self, entity_id: str, *, trash_refs: bool = True) -> Dict[str, Any]:
        q = "trash_refs=1" if trash_refs else "trash_refs=0"
        eid = urllib.parse.quote(str(entity_id or "").strip(), safe="")
        return self._call("DELETE", f"/user/cloud/profile/entities/{eid}?{q}", None, timeout=60)

    def get_device_snapshot(self, fingerprint: str) -> Dict[str, Any]:
        return self._call(
            "GET",
            f"/user/cloud/device-snapshot?fingerprint={urllib.parse.quote(fingerprint or '', safe='')}",
            None,
            timeout=30,
        )

    def put_device_snapshot(self, fingerprint: str, payload: dict) -> Dict[str, Any]:
        return self._call(
            "PUT",
            "/user/cloud/device-snapshot",
            {"fingerprint": fingerprint, "payload": payload},
            timeout=60,
        )


def _sha256_file(path: str, progress_cb: Optional[Callable[[int, int], None]] = None) -> str:
    h = hashlib.sha256()
    total = os.path.getsize(path)
    done = 0
    with open(path, "rb") as f:
        while True:
            chunk = f.read(1024 * 1024)
            if not chunk:
                break
            h.update(chunk)
            done += len(chunk)
            if progress_cb:
                progress_cb(done, total)
    return h.hexdigest()


def _put_file_to_url(
    path: str,
    url: str,
    *,
    headers: Dict[str, str],
    bearer: Optional[str],
    progress_cb: Optional[Callable[[int, int], None]],
) -> None:
    from http_ssl import urlopen_verified

    size = os.path.getsize(path)
    hdrs = dict(headers or {})
    if bearer:
        hdrs["Authorization"] = f"Bearer {bearer}"
    hdrs["Content-Length"] = str(size)

    class _SizedFile:
        def __init__(self, fp, total: int):
            self._fp = fp
            self._total = total
            self._sent = 0

        def read(self, n: int = -1):
            chunk = self._fp.read(n)
            if chunk and progress_cb:
                self._sent += len(chunk)
                progress_cb(self._sent, self._total)
            return chunk

        def __len__(self) -> int:
            return self._total

    with open(path, "rb") as fp:
        body = _SizedFile(fp, size)
        req = urllib.request.Request(url, data=body, headers=hdrs, method="PUT")
        try:
            with urlopen_verified(req, timeout=3600 * 6) as resp:
                resp.read()
        except urllib.error.HTTPError as e:
            body_txt = e.read().decode("utf-8", "ignore")
            raise CloudSyncError("CLOUD_002", f"上传失败 HTTP {e.code}: {body_txt or e.reason}")


def _get_url_to_file(
    url: str,
    dest: str,
    *,
    bearer: Optional[str],
    progress_cb: Optional[Callable[[int, int], None]],
) -> None:
    from http_ssl import urlopen_verified

    hdrs: Dict[str, str] = {}
    if bearer:
        hdrs["Authorization"] = f"Bearer {bearer}"
    req = urllib.request.Request(url, headers=hdrs, method="GET")
    tmp = dest + ".partial"
    try:
        with urlopen_verified(req, timeout=3600) as resp:
            total = int(resp.headers.get("Content-Length") or 0)
            done = 0
            with open(tmp, "wb") as f:
                while True:
                    chunk = resp.read(1024 * 1024)
                    if not chunk:
                        break
                    f.write(chunk)
                    done += len(chunk)
                    if progress_cb:
                        progress_cb(done, total or done)
        os.replace(tmp, dest)
    except Exception:
        try:
            if os.path.isfile(tmp):
                os.remove(tmp)
        except OSError:
            pass
        raise
