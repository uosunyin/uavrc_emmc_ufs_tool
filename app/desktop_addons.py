"""Desktop addon on-demand install: manifest fetch, download, sha256, extract, local state."""

from __future__ import annotations

import hashlib
import json
import os
import shutil
import tempfile
import zipfile
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional, Tuple

from http_ssl import urlopen_verified

META_NAME = ".uavrc_addon.json"
MIPI_ADDON_ID = "mipi_tester_plus"
GL3224_ADDON_ID = "gl3224_upgrade"

# Current vendor packages are Windows PE / INF / SYS only.
WINDOWS_ONLY_ADDON_IDS = frozenset({MIPI_ADDON_ID, GL3224_ADDON_ID})


def addon_supported_on_platform(addon_id: str, platform: str = "") -> bool:
    """Return False for Windows-only hardware addons when not on Windows."""
    import sys

    plat = (platform or sys.platform or "").strip().lower()
    aid = (addon_id or "").strip().lower()
    if aid in WINDOWS_ONLY_ADDON_IDS:
        return plat.startswith("win")
    return True


def addons_install_root(user_data_dir: str) -> str:
    return os.path.join(user_data_dir, "addons")


def addon_install_dir(user_data_dir: str, addon_id: str) -> str:
    return os.path.join(addons_install_root(user_data_dir), addon_id.strip().lower())


def state_path(user_data_dir: str) -> str:
    return os.path.join(user_data_dir, "config", "desktop_addons_state.json")


def load_state(user_data_dir: str) -> Dict[str, Any]:
    path = state_path(user_data_dir)
    if not os.path.isfile(path):
        return {"addons": {}}
    try:
        with open(path, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict) and isinstance(raw.get("addons"), dict):
            return raw
    except Exception:
        pass
    return {"addons": {}}


def save_state(user_data_dir: str, state: Dict[str, Any]) -> None:
    path = state_path(user_data_dir)
    os.makedirs(os.path.dirname(path), exist_ok=True)
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(state, f, ensure_ascii=False, indent=2)
        f.write("\n")
    os.replace(tmp, path)


def get_installed(user_data_dir: str, addon_id: str) -> Optional[Dict[str, Any]]:
    st = load_state(user_data_dir)
    rec = (st.get("addons") or {}).get(addon_id.strip().lower())
    return dict(rec) if isinstance(rec, dict) else None


def set_installed(user_data_dir: str, addon_id: str, rec: Dict[str, Any]) -> None:
    st = load_state(user_data_dir)
    addons = st.setdefault("addons", {})
    if not isinstance(addons, dict):
        addons = {}
        st["addons"] = addons
    addons[addon_id.strip().lower()] = rec
    save_state(user_data_dir, st)


def clear_installed(user_data_dir: str, addon_id: str) -> None:
    st = load_state(user_data_dir)
    addons = st.get("addons")
    if isinstance(addons, dict):
        addons.pop(addon_id.strip().lower(), None)
        save_state(user_data_dir, st)


def stub_root(bundle_dir: str, addon_id: str = MIPI_ADDON_ID) -> Optional[str]:
    """Bundled detection stub (driver + meta, no official EXE)."""
    for cand in (
        os.path.join(bundle_dir, "app", "addons_stub", addon_id),
        os.path.join(bundle_dir, "addons_stub", addon_id),
    ):
        if os.path.isfile(os.path.join(cand, META_NAME)):
            return cand
    return None


def is_full_addon_root(root: str, exe_name: str) -> bool:
    return bool(root and os.path.isfile(os.path.join(root, exe_name)))


def resolve_business_root(extract_dir: str) -> str:
    entries = [e for e in os.listdir(extract_dir) if e not in {".", ".."}]
    if not entries:
        raise ValueError("zip is empty")
    if META_NAME in entries:
        return extract_dir
    if len(entries) == 1:
        only = os.path.join(extract_dir, entries[0])
        if os.path.isdir(only) and os.path.isfile(os.path.join(only, META_NAME)):
            return only
    raise ValueError("invalid addon zip layout")


def sha256_file(path: str, chunk: int = 1024 * 1024) -> str:
    h = hashlib.sha256()
    with open(path, "rb") as f:
        while True:
            b = f.read(chunk)
            if not b:
                break
            h.update(b)
    return h.hexdigest()


def fetch_manifest(api_base: str, timeout: int = 20) -> List[Dict[str, Any]]:
    import sys

    base = (api_base or "").rstrip("/")
    url = f"{base}/addons/manifest"
    with urlopen_verified(url, timeout=timeout) as resp:
        text = resp.read().decode("utf-8", "ignore")
    obj = json.loads(text) if text else {}
    if isinstance(obj, dict) and isinstance(obj.get("data"), dict):
        obj = obj["data"]
    items = obj.get("addons") if isinstance(obj, dict) else None
    if not isinstance(items, list):
        raise ValueError("invalid addons manifest")
    out: List[Dict[str, Any]] = []
    for x in items:
        if not isinstance(x, dict):
            continue
        aid = str(x.get("id") or "")
        # Prefer explicit supported_platforms from server; else local Windows-only table.
        plats = x.get("supported_platforms") or x.get("platforms")
        if isinstance(plats, list) and plats:
            plat = "windows" if sys.platform.startswith("win") else (
                "macos" if sys.platform == "darwin" else sys.platform
            )
            norm = {str(p).strip().lower() for p in plats}
            if plat not in norm and sys.platform not in norm:
                continue
        elif not addon_supported_on_platform(aid):
            continue
        out.append(x)
    return out


def find_manifest_item(items: List[Dict[str, Any]], addon_id: str) -> Optional[Dict[str, Any]]:
    aid = addon_id.strip().lower()
    for it in items:
        if str(it.get("id") or "").strip().lower() == aid:
            return it
    return None


ProgressCb = Optional[Callable[[int, int], None]]  # done_bytes, total_bytes (-1 if unknown)


def download_to_file(url: str, dest: str, *, expected_sha256: str, progress: ProgressCb = None, timeout: int = 600) -> str:
    """Stream download to dest; verify sha256. Returns digest."""
    expect = (expected_sha256 or "").strip().lower()
    if not expect or len(expect) != 64:
        raise ValueError("invalid expected sha256")
    os.makedirs(os.path.dirname(os.path.abspath(dest)) or ".", exist_ok=True)
    tmp = dest + ".partial"
    h = hashlib.sha256()
    done = 0
    with urlopen_verified(url, timeout=timeout) as resp:
        total = -1
        try:
            cl = resp.headers.get("Content-Length")
            if cl:
                total = int(cl)
        except Exception:
            total = -1
        with open(tmp, "wb") as f:
            while True:
                chunk = resp.read(256 * 1024)
                if not chunk:
                    break
                f.write(chunk)
                h.update(chunk)
                done += len(chunk)
                if progress:
                    progress(done, total)
    digest = h.hexdigest()
    if digest != expect:
        try:
            os.remove(tmp)
        except OSError:
            pass
        raise ValueError(f"sha256 mismatch: got {digest}, expected {expect}")
    os.replace(tmp, dest)
    return digest


def extract_addon_zip(zip_path: str, dest_dir: str) -> Dict[str, Any]:
    """Extract zip into dest_dir (replaced). Returns meta from .uavrc_addon.json."""
    staging_parent = tempfile.mkdtemp(prefix="uavrc_addon_x_")
    try:
        extract_dir = os.path.join(staging_parent, "x")
        os.makedirs(extract_dir, exist_ok=True)
        with zipfile.ZipFile(zip_path, "r") as zf:
            for info in zf.infolist():
                name = info.filename.replace("\\", "/")
                if name.startswith("/") or ".." in name.split("/"):
                    raise ValueError(f"unsafe zip path: {info.filename}")
            zf.extractall(extract_dir)
        root = resolve_business_root(extract_dir)
        meta_path = os.path.join(root, META_NAME)
        with open(meta_path, encoding="utf-8") as f:
            meta = json.load(f)
        if not isinstance(meta, dict):
            raise ValueError("invalid addon meta")
        if os.path.isdir(dest_dir):
            shutil.rmtree(dest_dir, ignore_errors=True)
        os.makedirs(os.path.dirname(os.path.abspath(dest_dir)) or ".", exist_ok=True)
        shutil.copytree(root, dest_dir)
        return meta
    finally:
        shutil.rmtree(staging_parent, ignore_errors=True)


def install_from_manifest_item(
    user_data_dir: str,
    item: Dict[str, Any],
    *,
    cache_dir: str,
    progress: ProgressCb = None,
) -> Dict[str, Any]:
    aid = str(item.get("id") or "").strip().lower()
    if not addon_supported_on_platform(aid):
        raise RuntimeError(f"addon {aid} is not supported on this platform")
    ver = str(item.get("version") or "").strip()
    url = str(item.get("download_url") or "").strip()
    sha = str(item.get("sha256") or "").strip().lower()
    if not aid or not ver or not url or not sha:
        raise ValueError("manifest item incomplete")
    zip_path = os.path.join(cache_dir, "addons", f"{aid}_{ver}.zip")
    os.makedirs(os.path.dirname(zip_path), exist_ok=True)
    digest = download_to_file(url, zip_path, expected_sha256=sha, progress=progress)
    dest = addon_install_dir(user_data_dir, aid)
    meta = extract_addon_zip(zip_path, dest)
    exe = str(meta.get("exe") or item.get("exe") or "").strip()
    if exe and not os.path.isfile(os.path.join(dest, exe)):
        raise ValueError(f"exe missing after extract: {exe}")
    rec = {
        "id": aid,
        "name": str(meta.get("name") or item.get("name") or aid),
        "version": str(meta.get("version") or ver),
        "exe": exe,
        "sha256": digest,
        "path": dest,
        "download_url": url,
        "installed_at": datetime.now(timezone.utc).isoformat(),
    }
    set_installed(user_data_dir, aid, rec)
    return rec


def uninstall_local(user_data_dir: str, addon_id: str) -> None:
    aid = addon_id.strip().lower()
    dest = addon_install_dir(user_data_dir, aid)
    if os.path.isdir(dest):
        shutil.rmtree(dest, ignore_errors=True)
    clear_installed(user_data_dir, aid)


def read_local_meta_version(root: Optional[str]) -> str:
    if not root or not os.path.isdir(root):
        return ""
    meta_path = os.path.join(root, META_NAME)
    if not os.path.isfile(meta_path):
        return ""
    try:
        with open(meta_path, encoding="utf-8") as f:
            raw = json.load(f)
        if isinstance(raw, dict):
            return str(raw.get("version") or "").strip()
    except Exception:
        pass
    return ""


def package_status(
    user_data_dir: str,
    addon_id: str,
    *,
    local_full_root: Optional[str],
    remote: Optional[Dict[str, Any]],
    exe: Optional[str] = None,
) -> Tuple[str, str]:
    """
    Returns (code, detail_version).
    code: ready | update_available | not_downloaded | local_dev
    """
    installed = get_installed(user_data_dir, addon_id)
    remote_ver = str((remote or {}).get("version") or "").strip()
    exe_name = str(exe or (remote or {}).get("exe") or "").strip()
    if installed and os.path.isdir(str(installed.get("path") or "")):
        local_ver = str(installed.get("version") or "").strip()
        if remote_ver and local_ver and remote_ver != local_ver:
            return "update_available", local_ver
        return "ready", local_ver or remote_ver
    if local_full_root and exe_name and is_full_addon_root(local_full_root, exe_name):
        local_ver = read_local_meta_version(local_full_root)
        if remote_ver and local_ver and remote_ver != local_ver:
            return "update_available", local_ver
        # 内置/开发完整包：视为已就绪（非「未下载」）
        return "ready", local_ver or remote_ver or "bundled"
    return "not_downloaded", remote_ver
