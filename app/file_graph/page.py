"""File graph page: QWebEngineView + QWebChannel bridge."""

from __future__ import annotations

import hashlib
import json
import os
import subprocess
import sys
from typing import Any, Callable, Dict, List, Optional, Sequence

from PySide6.QtCore import QObject, QUrl, Slot
from PySide6.QtWidgets import QLabel, QVBoxLayout, QWidget

try:
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineCore import QWebEnginePage, QWebEngineSettings
    from PySide6.QtWebEngineWidgets import QWebEngineView

    WEBENGINE_AVAILABLE = True
except Exception:
    WEBENGINE_AVAILABLE = False
    QWebChannel = object  # type: ignore
    QWebEnginePage = object  # type: ignore
    QWebEngineSettings = object  # type: ignore
    QWebEngineView = object  # type: ignore

from .scanner import ScanController
from .store import FileGraphStore


def _resolve_web_dir() -> str:
    here = os.path.dirname(os.path.abspath(__file__))
    candidates = [
        os.path.join(here, "web"),
    ]
    if getattr(sys, "frozen", False):
        meipass = getattr(sys, "_MEIPASS", "") or ""
        exe_dir = os.path.dirname(sys.executable)
        candidates.extend(
            [
                os.path.join(meipass, "file_graph", "web"),
                os.path.join(meipass, "app", "file_graph", "web"),
                os.path.join(exe_dir, "file_graph", "web"),
            ]
        )
    for c in candidates:
        if c and os.path.isfile(os.path.join(c, "index.html")):
            return c
    return os.path.join(here, "web")


_WEB_DIR = _resolve_web_dir()
_WEB_ASSET_NAMES = ("version.json", "index.html", "graph.js", "vis-network.min.js")


def web_dir() -> str:
    return _WEB_DIR


def read_web_version_meta(web_root: Optional[str] = None) -> Dict[str, Any]:
    """Read version.json (version / date / note). Missing file → empty defaults."""
    root = web_root or _WEB_DIR
    meta: Dict[str, Any] = {"version": "0.0.0", "date": "", "note": ""}
    path = os.path.join(root, "version.json")
    if not os.path.isfile(path):
        return meta
    try:
        with open(path, encoding="utf-8") as f:
            obj = json.load(f)
        if isinstance(obj, dict):
            meta["version"] = str(obj.get("version") or meta["version"]).strip() or meta["version"]
            meta["date"] = str(obj.get("date") or "").strip()
            meta["note"] = str(obj.get("note") or "").strip()
    except Exception:
        pass
    return meta


def compute_web_asset_stamp(web_root: Optional[str] = None) -> Dict[str, Any]:
    """
    Build a cache-busting stamp from version.json + file mtimes/sizes.
    Changing any web asset (or bumping version.json) yields a new stamp.
    """
    root = web_root or _WEB_DIR
    meta = read_web_version_meta(root)
    parts: List[str] = []
    max_mtime = 0.0
    for name in _WEB_ASSET_NAMES:
        path = os.path.join(root, name)
        try:
            st = os.stat(path)
            mtime = float(st.st_mtime)
            size = int(st.st_size)
            max_mtime = max(max_mtime, mtime)
            parts.append(f"{name}:{int(mtime)}:{size}")
        except OSError:
            parts.append(f"{name}:missing")

    digest = hashlib.sha1("|".join(parts).encode("utf-8")).hexdigest()[:12]
    version = str(meta.get("version") or "0.0.0")
    date = str(meta.get("date") or "")
    stamp = f"{version}-{date}-{digest}" if date else f"{version}-{digest}"
    return {
        "stamp": stamp,
        "version": version,
        "date": date,
        "note": str(meta.get("note") or ""),
        "mtime": max_mtime,
        "digest": digest,
    }


def _ok(data: Any = None) -> str:
    return json.dumps({"ok": True, "data": data}, ensure_ascii=False)


def _err(msg: str) -> str:
    return json.dumps({"ok": False, "error": str(msg)}, ensure_ascii=False)


class FileGraphBridge(QObject):
    """Exposed to JS as ``fileGraphHost``."""

    def __init__(
        self,
        store: FileGraphStore,
        roots_fn: Callable[[], Sequence[str]],
        parent: Optional[QObject] = None,
        pick_files_fn: Optional[Callable[[], List[str]]] = None,
        on_scan_done: Optional[Callable[[], None]] = None,
        reload_ui_fn: Optional[Callable[[], None]] = None,
        cloud_ops_fn: Optional[Callable[[str, Dict[str, Any]], str]] = None,
        share_ops_fn: Optional[Callable[[str, Dict[str, Any]], str]] = None,
        open_chat_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._roots_fn = roots_fn
        self._pick_files_fn = pick_files_fn
        self._on_scan_done = on_scan_done
        self._reload_ui_fn = reload_ui_fn
        self._cloud_ops_fn = cloud_ops_fn
        self._share_ops_fn = share_ops_fn
        self._open_chat_fn = open_chat_fn
        self._scanner = ScanController(self)
        self._scan_result: Optional[Dict[str, Any]] = None
        self._scan_error: Optional[str] = None
        self._scanning = False
        self._scanner.finished.connect(self._on_scan_finished)

    def _on_scan_finished(self, stats, error) -> None:
        self._scanning = False
        self._scan_result = stats if isinstance(stats, dict) else None
        self._scan_error = str(error) if error else None
        if self._on_scan_done:
            try:
                self._on_scan_done()
            except Exception:
                pass

    @Slot(str, result=str)
    def openChatWithPeer(self, peer_id: str) -> str:  # noqa: N802
        """跳转到某位好友的聊天窗口（分享完成后的「查看分享记录」）。

        返回空串表示成功，否则返回一句可读的错误（JS 侧直接显示）。
        """
        pid = str(peer_id or "").strip()
        if not pid:
            return "missing peer"
        if not self._open_chat_fn:
            return "chat unavailable"
        try:
            self._open_chat_fn(pid)
        except Exception as e:  # noqa: BLE001
            return str(e) or "chat failed"
        return ""

    @Slot(str, result=str)
    def listEntities(self, query: str = "") -> str:  # noqa: N802
        try:
            return _ok(self._store.list_entities(query or ""))
        except Exception as e:
            return _err(e)

    @Slot(str, bool, result=str)
    def getGraph(self, entity_id: str, include_orphans: bool = False) -> str:  # noqa: N802
        try:
            eid = (entity_id or "").strip() or None
            return _ok(self._store.get_graph(eid, include_orphans=bool(include_orphans)))
        except Exception as e:
            return _err(e)

    @Slot(str, str, str, result=str)
    def createEntity(self, name: str, entity_type: str, note: str) -> str:  # noqa: N802
        try:
            ent = self._store.create_entity(name, entity_type=entity_type or "other", note=note or "")
            return _ok(ent)
        except Exception as e:
            return _err(e)

    @Slot(str, str, str, str, result=str)
    def updateEntity(self, entity_id: str, name: str, entity_type: str, note: str) -> str:  # noqa: N802
        try:
            ent = self._store.update_entity(
                entity_id,
                name=name,
                entity_type=entity_type,
                note=note,
            )
            if not ent:
                return _err("not_found")
            return _ok(ent)
        except Exception as e:
            return _err(e)

    @Slot(str, result=str)
    def deleteEntity(self, entity_id: str) -> str:  # noqa: N802
        try:
            self._store.delete_entity(entity_id)
            return _ok(True)
        except Exception as e:
            return _err(e)

    @Slot(str, str, str, result=str)
    def updateFile(self, file_id: str, display_name: str, note: str) -> str:  # noqa: N802
        try:
            f = self._store.update_file(file_id, display_name=display_name, note=note)
            if not f:
                return _err("not_found")
            return _ok(f)
        except Exception as e:
            return _err(e)

    @Slot(str, result=str)
    def deleteFile(self, file_id: str) -> str:  # noqa: N802
        try:
            self._store.delete_file(file_id)
            return _ok(True)
        except Exception as e:
            return _err(e)

    @Slot(str, str, result=str)
    def linkFile(self, file_id: str, entity_id: str) -> str:  # noqa: N802
        try:
            from .store import CONF_CONFIRMED, SOURCE_MANUAL

            link = self._store.link_file_to_entity(
                file_id,
                entity_id,
                source=SOURCE_MANUAL,
                confidence=CONF_CONFIRMED,
            )
            return _ok(link)
        except Exception as e:
            return _err(e)

    @Slot(str, result=str)
    def unlinkFileEntity(self, file_id: str) -> str:  # noqa: N802
        try:
            from .store import LINK_BELONGS

            n = 0
            for lk in self._store.list_links():
                if (
                    lk["src_kind"] == "file"
                    and lk["src_id"] == file_id
                    and lk["relation"] == LINK_BELONGS
                    and lk["dst_kind"] == "entity"
                ):
                    self._store.delete_link(lk["id"])
                    n += 1
            return _ok({"removed": n})
        except Exception as e:
            return _err(e)

    @Slot(str, result=str)
    def confirmFileLinks(self, file_id: str) -> str:  # noqa: N802
        try:
            n = 0
            for lk in self._store.list_links():
                if lk["confidence"] != "pending":
                    continue
                if (lk["src_kind"] == "file" and lk["src_id"] == file_id) or (
                    lk["dst_kind"] == "file" and lk["dst_id"] == file_id
                ):
                    self._store.confirm_link(lk["id"])
                    n += 1
            return _ok({"confirmed": n})
        except Exception as e:
            return _err(e)

    @Slot(str, result=str)
    def openInExplorer(self, file_id: str) -> str:  # noqa: N802
        try:
            f = self._store.get_file(file_id)
            if not f:
                return _err("not_found")
            path = f.get("abs_path") or self._store.resolve_path(f["path"])
            if not path:
                return _err("no_path")
            folder = path if os.path.isdir(path) else os.path.dirname(path)
            if sys.platform.startswith("win"):
                if os.path.isfile(path):
                    subprocess.Popen(["explorer", "/select,", os.path.normpath(path)])
                else:
                    os.startfile(folder)  # type: ignore[attr-defined]
            elif sys.platform == "darwin":
                subprocess.Popen(["open", "-R" if os.path.isfile(path) else folder, path if os.path.isfile(path) else folder])
            else:
                subprocess.Popen(["xdg-open", folder])
            return _ok(True)
        except Exception as e:
            return _err(e)

    @Slot(str, result=str)
    def addExternalFile(self, entity_id: str) -> str:  # noqa: N802
        try:
            if not self._pick_files_fn:
                return _err("picker_unavailable")
            paths = self._pick_files_fn() or []
            if not paths:
                return _err("cancelled")
            from .store import CONF_CONFIRMED, SOURCE_MANUAL

            out = []
            for p in paths:
                if not os.path.isfile(p):
                    continue
                f = self._store.upsert_file(p, compute_fp=True)
                eid = (entity_id or "").strip()
                if eid:
                    self._store.link_file_to_entity(
                        f["id"],
                        eid,
                        source=SOURCE_MANUAL,
                        confidence=CONF_CONFIRMED,
                    )
                out.append(f)
            return _ok(out)
        except Exception as e:
            return _err(e)

    @Slot(result=str)
    def getWebAssetVersion(self) -> str:  # noqa: N802
        """Return current web asset stamp (version/date/mtime digest) for auto-reload."""
        try:
            return _ok(compute_web_asset_stamp(_WEB_DIR))
        except Exception as e:
            return _err(e)

    @Slot(result=str)
    def reloadWebUi(self) -> str:  # noqa: N802
        """Force rebuild/reload of the embedded graph page (cache-busted)."""
        try:
            if not self._reload_ui_fn:
                return _err("reload_unavailable")
            self._reload_ui_fn()
            return _ok(compute_web_asset_stamp(_WEB_DIR))
        except Exception as e:
            return _err(e)

    @Slot(str, result=str)
    def openExternalUrl(self, url: str) -> str:  # noqa: N802
        """用系统默认浏览器打开分享链接（分享弹层的「浏览器打开」按钮）。"""
        try:
            from PySide6 import QtCore as _QtCore
            from PySide6 import QtGui as _QtGui

            target = str(url or "").strip()
            if not target.lower().startswith(("http://", "https://")):
                return _err("url_not_allowed")
            _QtGui.QDesktopServices.openUrl(_QtCore.QUrl(target))
            return _ok({"opened": True})
        except Exception as e:
            return _err(e)

    @Slot(str, str, result=str)
    def cloudAction(self, action: str, payload_json: str = "{}") -> str:  # noqa: N802
        """Host-side cloud sync actions (upload/restore/quota)."""
        try:
            if not self._cloud_ops_fn:
                return _err("cloud_unavailable")
            try:
                payload = json.loads(payload_json or "{}")
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            result = self._cloud_ops_fn(str(action or ""), payload)
            if isinstance(result, str):
                return result
            return _ok(result)
        except Exception as e:
            return _err(e)

    @Slot(str, str, result=str)
    def shareAction(self, action: str, payload_json: str = "{}") -> str:  # noqa: N802
        """分享能力统一入口。

        ``action``：
        - ``friends``：列出可选好友，供弹层选择；
        - ``send``：把 file/entity 通过 peer 消息发给好友；
        - ``create_link``：生成公开分享链接（有效期/密码/次数）；
        - ``list_links`` / ``revoke_link``：管理已生成的链接。
        """
        try:
            if not self._share_ops_fn:
                return _err("share_unavailable")
            try:
                payload = json.loads(payload_json or "{}")
            except Exception:
                payload = {}
            if not isinstance(payload, dict):
                payload = {}
            result = self._share_ops_fn(str(action or ""), payload)
            if isinstance(result, str):
                return result
            return _ok(result)
        except Exception as e:
            return _err(e)

    @Slot(result=str)
    def scanNow(self) -> str:  # noqa: N802
        """Start async scan; returns immediately with started, poll via scanStatus."""
        try:
            if self._scanning:
                return _ok({"started": False, "busy": True})
            roots = list(self._roots_fn() or [])
            self._scan_result = None
            self._scan_error = None
            self._scanning = True
            ok = self._scanner.start(self._store, roots)
            if not ok:
                self._scanning = False
                return _err("scan_busy")
            # Block-ish wait loop is bad for UI; JS expects result.
            # Use a short synchronous wait with processEvents via Qt — instead return
            # after scan completes by spinning with QEventLoop in caller page.
            return self._wait_scan_result()
        except Exception as e:
            self._scanning = False
            return _err(e)

    def _wait_scan_result(self) -> str:
        from PySide6.QtCore import QEventLoop, QTimer

        loop = QEventLoop()
        timer = QTimer()
        timer.setInterval(100)

        def _tick():
            if not self._scanning:
                loop.quit()

        timer.timeout.connect(_tick)
        # Safety timeout 10 minutes
        QTimer.singleShot(600_000, loop.quit)
        timer.start()
        loop.exec()
        timer.stop()
        if self._scan_error:
            return _err(self._scan_error)
        return _ok(self._scan_result or {})


class FileGraphPage(QWidget):
    """Host widget embedding the local graph HTML."""

    def __init__(
        self,
        store: FileGraphStore,
        roots_fn: Callable[[], Sequence[str]],
        parent: Optional[QWidget] = None,
        lang_zh: bool = True,
        cloud_ops_fn: Optional[Callable[[str, Dict[str, Any]], str]] = None,
        share_ops_fn: Optional[Callable[[str, Dict[str, Any]], str]] = None,
        open_chat_fn: Optional[Callable[[str], None]] = None,
    ) -> None:
        super().__init__(parent)
        self._store = store
        self._roots_fn = roots_fn
        self._lang_zh = lang_zh
        self._cloud_ops_fn = cloud_ops_fn
        self._share_ops_fn = share_ops_fn
        self._open_chat_fn = open_chat_fn
        lay = QVBoxLayout(self)
        lay.setContentsMargins(0, 0, 0, 0)
        lay.setSpacing(0)

        if not WEBENGINE_AVAILABLE:
            tip = QLabel(
                "当前环境未启用 Qt WebEngine，无法显示文件图谱。\n"
                if lang_zh
                else "Qt WebEngine is unavailable; file graph UI disabled.\n"
            )
            tip.setStyleSheet("color:#6B7280;padding:24px;")
            tip.setWordWrap(True)
            lay.addWidget(tip)
            self._view = None
            self._bridge = None
            return

        self._view = QWebEngineView(self)
        self._loaded_stamp = ""
        settings = self._view.settings()
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessFileUrls, True)
        # Local graph only — never let the page fetch remote URLs (Legacy WebEngine included).
        settings.setAttribute(QWebEngineSettings.WebAttribute.LocalContentCanAccessRemoteUrls, False)
        settings.setAttribute(QWebEngineSettings.WebAttribute.JavascriptEnabled, True)
        # vis-network is canvas-heavy; keep GPU 2D/WebGL on (especially macOS Retina).
        for attr_name in ("Accelerated2dCanvasEnabled", "WebGLEnabled"):
            attr = getattr(QWebEngineSettings.WebAttribute, attr_name, None)
            if attr is not None:
                settings.setAttribute(attr, True)

        self._bridge = FileGraphBridge(
            store,
            roots_fn,
            parent=self,
            pick_files_fn=self._pick_files,
            reload_ui_fn=lambda: self._load(force=True),
            cloud_ops_fn=cloud_ops_fn,
            share_ops_fn=share_ops_fn,
            open_chat_fn=self._open_chat_fn,
        )
        self._channel = QWebChannel(self._view.page())
        self._channel.registerObject("fileGraphHost", self._bridge)
        self._view.page().setWebChannel(self._channel)

        lay.addWidget(self._view, 1)
        self._load(force=True)

    def _pick_files(self) -> List[str]:
        from PySide6.QtWidgets import QFileDialog

        paths, _ = QFileDialog.getOpenFileNames(
            self,
            "添加文件到图谱" if self._lang_zh else "Add files to graph",
            self._store.workspace_root() or "",
            "All (*.*);;BIN (*.bin);;IMG (*.img)",
        )
        return list(paths or [])

    def _load(self, *, force: bool = False) -> None:
        """Load graph HTML with cache-busted script URLs when asset stamp changes."""
        if self._view is None:
            return
        index = os.path.join(_WEB_DIR, "index.html")
        if not os.path.isfile(index):
            return
        info = compute_web_asset_stamp(_WEB_DIR)
        stamp = str(info.get("stamp") or "0")
        if not force and stamp == self._loaded_stamp and self._view.url().isValid():
            return
        self._loaded_stamp = stamp
        try:
            with open(index, encoding="utf-8") as f:
                html = f.read()
        except OSError:
            url = QUrl.fromLocalFile(index.replace("\\", "/"))
            url.setQuery(f"v={stamp}")
            self._view.load(url)
            return
        # Bust relative script caches inside Qt WebEngine
        html = html.replace('src="graph.js"', f'src="graph.js?v={stamp}"')
        html = html.replace('src="vis-network.min.js"', f'src="vis-network.min.js?v={stamp}"')
        # Inject boot stamp for JS poll comparison
        boot = (
            f"<script>window.__FG_ASSET_STAMP__={json.dumps(stamp)};"
            f"window.__FG_ASSET_META__={json.dumps(info, ensure_ascii=False)};"
            f"window.__FG_FROZEN__={json.dumps(bool(getattr(sys, 'frozen', False)))};</script>"
        )
        if "</head>" in html:
            html = html.replace("</head>", boot + "</head>", 1)
        else:
            html = boot + html
        base = QUrl.fromLocalFile((_WEB_DIR.rstrip("\\/") + "/").replace("\\", "/"))
        try:
            profile = self._view.page().profile()
            if profile is not None and hasattr(profile, "clearHttpCache"):
                profile.clearHttpCache()
        except Exception:
            pass
        self._view.setHtml(html, base)

    def refresh_language(self, lang_zh: bool) -> None:
        self._lang_zh = bool(lang_zh)

    def reload_graph(self) -> None:
        """Enter page: reload UI if web assets changed; otherwise refresh data only."""
        if self._view is None:
            return
        info = compute_web_asset_stamp(_WEB_DIR)
        stamp = str(info.get("stamp") or "")
        if stamp and stamp != self._loaded_stamp:
            self._load(force=True)
            return
        try:
            self._view.page().runJavaScript(
                "try{if(typeof window.__fgReloadData==='function'){window.__fgReloadData();}"
                "else if(typeof reloadAll==='function'){reloadAll();}else{location.reload();}}catch(e){}"
            )
        except Exception:
            self._load(force=True)

    def force_reload_ui(self) -> None:
        self._load(force=True)

    @property
    def store(self) -> FileGraphStore:
        return self._store

    @property
    def asset_stamp(self) -> str:
        return self._loaded_stamp


def build_file_graph_page(
    store: FileGraphStore,
    roots_fn: Callable[[], Sequence[str]],
    lang_zh: bool,
    parent: Optional[QWidget] = None,
    cloud_ops_fn: Optional[Callable[[str, Dict[str, Any]], str]] = None,
    share_ops_fn: Optional[Callable[[str, Dict[str, Any]], str]] = None,
    open_chat_fn: Optional[Callable[[str], None]] = None,
) -> FileGraphPage:
    return FileGraphPage(
        store,
        roots_fn,
        parent=parent,
        lang_zh=lang_zh,
        cloud_ops_fn=cloud_ops_fn,
        share_ops_fn=share_ops_fn,
        open_chat_fn=open_chat_fn,
    )
