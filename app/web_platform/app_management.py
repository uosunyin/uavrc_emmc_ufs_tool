from __future__ import annotations

import html
import json
import os
import re
import shutil
import urllib.error
import urllib.request

from http_ssl import urlopen_verified
from dataclasses import dataclass, field
from datetime import datetime, timezone
from typing import Any, Callable, Dict, List, Optional

import base64

from PySide6 import QtCore, QtGui, QtWidgets
from PySide6.QtCore import QUrl

from .allowlist import NavigationAllowlist
from .host_bridge import UavrcHostBridge

try:
    from ui.icons import browser_nav_icon, search_icon
    from ui.tooltips import apply_tip
    from ui.theme import (
        APPS_HOT_LIST,
        APPS_HOT_ROW,
        APPS_HOT_SUB,
        APPS_HOT_TITLE,
        APPS_NAV_LIST,
        APPS_SIDE_RAIL,
        BTN_DANGER_OUTLINE,
        BTN_GHOST,
        BTN_PRIMARY,
        STORE_APP_CARD,
        STORE_CARD_ICON,
        STORE_CATEGORY_BAR,
        STORE_PLAZA_SEARCH,
    )
except ImportError:
    from app.ui.icons import browser_nav_icon, search_icon  # type: ignore
    from app.ui.tooltips import apply_tip  # type: ignore
    from app.ui.theme import (  # type: ignore
        APPS_HOT_LIST,
        APPS_HOT_ROW,
        APPS_HOT_SUB,
        APPS_HOT_TITLE,
        APPS_NAV_LIST,
        APPS_SIDE_RAIL,
        BTN_DANGER_OUTLINE,
        BTN_GHOST,
        BTN_PRIMARY,
        STORE_APP_CARD,
        STORE_CARD_ICON,
        STORE_CATEGORY_BAR,
        STORE_PLAZA_SEARCH,
    )
try:
    from PySide6.QtWebChannel import QWebChannel
    from PySide6.QtWebEngineCore import (
        QWebEngineDownloadRequest,
        QWebEnginePage,
        QWebEngineProfile,
        QWebEngineScript,
    )
    from PySide6.QtWebEngineWidgets import QWebEngineView

    class RestrictedWebEnginePage(QWebEnginePage):
        """Blocks main-frame navigation to URLs outside the configured HTTPS allowlist."""

        def __init__(self, allowlist: NavigationAllowlist, profile, parent=None) -> None:
            super().__init__(profile, parent)
            self._allowlist = allowlist
            self.last_blocked_url: str = ""

        def _url_allowed(self, url: QUrl) -> bool:
            scheme = (url.scheme() or "").lower()
            # 宿主 setHtml / 空白页：勿拦截（Qt 常以 data: 或 about:blank 加载）
            if scheme in ("about", "data", "qrc", "blob"):
                return True
            return self._allowlist.allows(url)

        def acceptNavigationRequest(self, url, nav_type, is_main_frame):  # noqa: ANN001
            # 子帧（广告/嵌入）不按白名单硬拦，避免误杀主文档；主文档必须命中白名单
            if is_main_frame and not self._url_allowed(url):
                self.last_blocked_url = url.toString()
                return False
            return super().acceptNavigationRequest(url, nav_type, is_main_frame)

        def createWindow(self, _type):  # noqa: ANN001
            return None

    WEBENGINE_AVAILABLE = True
except ImportError:
    WEBENGINE_AVAILABLE = False

_BOOT_JS = r"""
(function(){
  if (window.__uavrcHostBoot) return;
  window.__uavrcHostBoot = 1;
  var el = document.createElement('script');
  el.src = 'qrc:///qtwebchannel/qwebchannel.js';
  el.onload = function() {
    try {
      if (typeof qt === 'undefined' || !qt.webChannelTransport) return;
      new QWebChannel(qt.webChannelTransport, function(channel) {
        window.uavrcHost = channel.objects.uavrcHost;
        window.dispatchEvent(new CustomEvent('uavrchostready'));
      });
    } catch (e) {}
  };
  (document.head || document.documentElement).appendChild(el);
})();
"""


def _load_json(path: str) -> Any:
    with open(path, encoding="utf-8-sig") as f:
        return json.load(f)


def _now_iso() -> str:
    return datetime.now(timezone.utc).isoformat()


_USER_APPS_SCHEMA_VERSION = 2
_RUNTIME_STATE_SCHEMA_VERSION = 1
_STORE_CACHE_SCHEMA_VERSION = 1
_STORE_HISTORY_SCHEMA_VERSION = 2
_STORE_RELEASES_CACHE_MAX = 20


def _atomic_write_json(path: str, payload: Dict[str, Any]) -> None:
    tmp = path + ".tmp"
    with open(tmp, "w", encoding="utf-8") as f:
        json.dump(payload, f, ensure_ascii=False, indent=2)
    os.replace(tmp, path)


def _is_https_url(url: str) -> bool:
    q = QtCore.QUrl(str(url or "").strip())
    return bool(q.isValid() and q.scheme().lower() == "https" and q.host())


def _is_valid_sha256(text: str) -> bool:
    v = str(text or "").strip().lower()
    return bool(re.fullmatch(r"[a-f0-9]{64}", v))


@dataclass
class AppRecord:
    app_id: str
    source_type: str
    title_zh: str
    title_en: str
    description: str
    icon: str
    entry_url: str
    version: str
    installed_at: str
    updated_at: str
    enabled: bool
    bridge_required: bool
    allowlist_policy_id: str
    auth_mode: str
    status: str

    @classmethod
    def from_json(cls, data: Dict[str, Any], source_type: str) -> Optional["AppRecord"]:
        app_id = str(data.get("id", "") or data.get("app_id", "")).strip()
        entry_url = str(data.get("entry_url", "")).strip()
        if not app_id or not entry_url:
            return None
        now = _now_iso()
        return cls(
            app_id=app_id,
            source_type=str(data.get("source_type", source_type)).strip() or source_type,
            title_zh=str(data.get("title_zh", "")).strip() or app_id,
            title_en=str(data.get("title_en", "")).strip() or str(data.get("title_zh", "")).strip() or app_id,
            description=str(data.get("description", "")).strip(),
            icon=str(data.get("icon", "")).strip(),
            entry_url=entry_url,
            version=str(data.get("version", "1.0.0")).strip() or "1.0.0",
            installed_at=str(data.get("installed_at", now)).strip() or now,
            updated_at=str(data.get("updated_at", now)).strip() or now,
            enabled=bool(data.get("enabled", True)),
            bridge_required=bool(data.get("bridge_required", True)),
            allowlist_policy_id=str(data.get("allowlist_policy_id", "default")).strip() or "default",
            auth_mode=str(data.get("auth_mode", "hybrid")).strip() or "hybrid",
            status=str(data.get("status", "ready")).strip() or "ready",
        )

    def to_json(self) -> Dict[str, Any]:
        return {
            "id": self.app_id,
            "source_type": self.source_type,
            "title_zh": self.title_zh,
            "title_en": self.title_en,
            "description": self.description,
            "icon": self.icon,
            "entry_url": self.entry_url,
            "version": self.version,
            "installed_at": self.installed_at,
            "updated_at": self.updated_at,
            "enabled": self.enabled,
            "bridge_required": self.bridge_required,
            "allowlist_policy_id": self.allowlist_policy_id,
            "auth_mode": self.auth_mode,
            "status": self.status,
        }


@dataclass
class AppRuntimeState:
    bridge_state: str = "disconnected"
    host_auth_state: str = "logged_out"
    app_login_state: str = "not_linked"
    last_error: str = ""
    last_heartbeat_at: str = ""

    @classmethod
    def from_json(cls, data: Dict[str, Any]) -> "AppRuntimeState":
        return cls(
            bridge_state=str(data.get("bridge_state", "disconnected")).strip() or "disconnected",
            host_auth_state=str(data.get("host_auth_state", "logged_out")).strip() or "logged_out",
            app_login_state=str(data.get("app_login_state", "not_linked")).strip() or "not_linked",
            last_error=str(data.get("last_error", "")).strip(),
            last_heartbeat_at=str(data.get("last_heartbeat_at", "")).strip(),
        )

    def to_json(self) -> Dict[str, Any]:
        return {
            "bridge_state": self.bridge_state,
            "host_auth_state": self.host_auth_state,
            "app_login_state": self.app_login_state,
            "last_error": self.last_error,
            "last_heartbeat_at": self.last_heartbeat_at,
        }


@dataclass
class StoreAppIndexItem:
    app_id: str
    title: str
    version: str
    entry_url: str
    download_url: str
    sha256: str
    min_host_version: str
    signature: str
    icon_url: str = ""
    category: str = ""
    description: str = ""
    app_kind: str = ""  # web | package
    pricing_mode: str = ""  # free | paid
    install_count: int = 0
    paid_user_count: int = 0
    specs: List[Dict[str, Any]] = field(default_factory=list)
    durations: List[Dict[str, Any]] = field(default_factory=list)
    editions: List[Dict[str, Any]] = field(default_factory=list)
    features: List[Dict[str, Any]] = field(default_factory=list)
    releases: List[Dict[str, Any]] = field(default_factory=list)

    def resolved_app_kind(self) -> str:
        kind = str(self.app_kind or "").strip().lower()
        if kind in ("web", "package"):
            return kind
        sha = str(self.sha256 or "").strip()
        if self.download_url == self.entry_url or not sha:
            return "web"
        return "package"

    def resolved_pricing_mode(self) -> str:
        mode = str(self.pricing_mode or "").strip().lower()
        if mode in ("free", "paid"):
            return mode
        if self.specs:
            return "paid"
        return "free"

    def is_package(self) -> bool:
        return self.resolved_app_kind() == "package"

    @staticmethod
    def _parse_specs(raw: Any) -> List[Dict[str, Any]]:
        """Keep well-formed, priced specs (server already filters to status=on). Max 12."""
        out: List[Dict[str, Any]] = []
        if not isinstance(raw, list):
            return out
        for rec in raw[:12]:
            if not isinstance(rec, dict):
                continue
            spec_id = str(rec.get("spec_id", "")).strip()
            name = str(rec.get("name", "")).strip()
            try:
                price_fen = int(rec.get("price_fen") or 0)
            except (TypeError, ValueError):
                continue
            if not spec_id or not name or price_fen <= 0:
                continue
            try:
                list_price_fen = int(rec.get("list_price_fen") or 0)
            except (TypeError, ValueError):
                list_price_fen = 0
            try:
                price_per_day_fen = int(rec.get("price_per_day_fen") or 0)
            except (TypeError, ValueError):
                price_per_day_fen = 0
            out.append(
                {
                    "spec_id": spec_id,
                    "name": name,
                    "price_fen": price_fen,
                    "list_price_fen": list_price_fen,
                    "price_per_day_fen": price_per_day_fen,
                    "description": str(rec.get("description", "")).strip(),
                    "duration_id": str(rec.get("duration_id", "")).strip(),
                    "edition_id": str(rec.get("edition_id", "")).strip(),
                    "in_stock": bool(rec.get("in_stock", True)),
                }
            )
        return out

    @staticmethod
    def _parse_list(raw: Any, *, keys: tuple[str, ...], limit: int) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not isinstance(raw, list):
            return out
        for rec in raw[:limit]:
            if not isinstance(rec, dict):
                continue
            item = {k: rec.get(k) for k in keys}
            out.append(item)
        return out

    @staticmethod
    def _parse_releases(raw: Any) -> List[Dict[str, Any]]:
        out: List[Dict[str, Any]] = []
        if not isinstance(raw, list):
            return out
        for rec in raw[:_STORE_RELEASES_CACHE_MAX]:
            if not isinstance(rec, dict):
                continue
            version = str(rec.get("version") or "").strip()
            zh = str(rec.get("description_zh") or "").strip()[:2000]
            en = str(rec.get("description_en") or "").strip()[:2000]
            if not version or (not zh and not en):
                continue
            out.append(
                {
                    "version": version,
                    "description_zh": zh,
                    "description_en": en,
                    "download_url": str(rec.get("download_url") or "").strip(),
                    "entry_url": str(rec.get("entry_url") or "").strip(),
                    "sha256": str(rec.get("sha256") or "").strip(),
                    "published_at": str(rec.get("published_at") or "").strip(),
                }
            )
        return out

    def release_for_version(self, version: str) -> Optional[Dict[str, Any]]:
        ver = str(version or "").strip()
        if not ver:
            return None
        for rel in self.releases:
            if str(rel.get("version") or "").strip() == ver:
                return rel
        return None

    def release_note(self, *, english: bool, version: str = "") -> str:
        rel = self.release_for_version(version or self.version) or (self.releases[0] if self.releases else None)
        if not rel:
            return ""
        zh = str(rel.get("description_zh") or "").strip()
        en = str(rel.get("description_en") or "").strip()
        if english:
            return en or zh
        return zh or en

    @classmethod
    def from_json(cls, data: Dict[str, Any]) -> Optional["StoreAppIndexItem"]:
        app_id = str(data.get("app_id", "") or data.get("id", "")).strip()
        version = str(data.get("version", "")).strip()
        download_url = str(data.get("download_url", "")).strip()
        entry_url = str(data.get("entry_url", "")).strip() or download_url
        if not app_id or not version or not download_url or not entry_url:
            return None
        title = str(data.get("title", "") or data.get("title_zh", "") or app_id).strip() or app_id
        icon_url = str(data.get("icon_url", "") or data.get("icon", "")).strip()
        desc = str(data.get("description", "")).strip()[:2000]
        try:
            install_count = int(data.get("install_count") or 0)
        except (TypeError, ValueError):
            install_count = 0
        try:
            paid_user_count = int(data.get("paid_user_count") or 0)
        except (TypeError, ValueError):
            paid_user_count = 0
        return cls(
            app_id=app_id,
            title=title,
            version=version,
            entry_url=entry_url,
            download_url=download_url,
            sha256=str(data.get("sha256", "")).strip(),
            min_host_version=str(data.get("min_host_version", "")).strip(),
            signature=str(data.get("signature", "")).strip(),
            icon_url=icon_url,
            category=str(data.get("category", "")).strip(),
            description=desc,
            app_kind=str(data.get("app_kind", "")).strip().lower(),
            pricing_mode=str(data.get("pricing_mode", "")).strip().lower(),
            install_count=max(0, install_count),
            paid_user_count=max(0, paid_user_count),
            specs=cls._parse_specs(data.get("specs")),
            durations=cls._parse_list(
                data.get("durations"), keys=("duration_id", "name", "days", "sort"), limit=4
            ),
            editions=cls._parse_list(
                data.get("editions"), keys=("edition_id", "name", "sort", "feature_values"), limit=3
            ),
            features=cls._parse_list(
                data.get("features"), keys=("feature_id", "label", "category", "value_type"), limit=9
            ),
            releases=cls._parse_releases(data.get("releases")),
        )

    def to_json(self) -> Dict[str, Any]:
        return {
            "app_id": self.app_id,
            "title": self.title,
            "version": self.version,
            "entry_url": self.entry_url,
            "download_url": self.download_url,
            "sha256": self.sha256,
            "min_host_version": self.min_host_version,
            "signature": self.signature,
            "icon_url": self.icon_url,
            "category": self.category,
            "description": self.description,
            "app_kind": self.app_kind,
            "pricing_mode": self.pricing_mode,
            "install_count": self.install_count,
            "paid_user_count": self.paid_user_count,
            "specs": list(self.specs),
            "durations": list(self.durations),
            "editions": list(self.editions),
            "features": list(self.features),
            "releases": list(self.releases),
        }


class _ClickableFrame(QtWidgets.QFrame):
    """Card/row that emits clicked on left press outside child buttons."""

    clicked = QtCore.Signal()

    def mousePressEvent(self, event: QtGui.QMouseEvent) -> None:  # noqa: N802
        if event.button() == QtCore.Qt.MouseButton.LeftButton:
            child = self.childAt(event.position().toPoint() if hasattr(event, "position") else event.pos())
            w = child
            while w is not None and w is not self:
                if isinstance(w, (QtWidgets.QAbstractButton,)):
                    super().mousePressEvent(event)
                    return
                w = w.parentWidget()
            self.clicked.emit()
            event.accept()
            return
        super().mousePressEvent(event)


class AppManagementPlaceholder(QtWidgets.QWidget):
    def __init__(self, parent=None) -> None:
        super().__init__(parent)
        lay = QtWidgets.QVBoxLayout(self)
        lay.addWidget(
            QtWidgets.QLabel(
                "应用管理需要 Qt WebEngine。\n请安装：pip install PySide6-Addons\n（版本需与 PySide6-Essentials 匹配）"
            )
        )
        lay.addStretch(1)


class _BrowserDetachWindow(QtWidgets.QMainWindow):
    """Floating shell that hosts the same QWebEngineView (reparented, not copied)."""

    def __init__(self, host: "AppManagementWidget") -> None:
        super().__init__(host.window())
        self._host = host
        self.setAttribute(QtCore.Qt.WidgetAttribute.WA_DeleteOnClose, False)
        self.setMinimumSize(900, 600)
        self.resize(1100, 720)
        self._body = QtWidgets.QWidget()
        self._body_lay = QtWidgets.QVBoxLayout(self._body)
        self._body_lay.setContentsMargins(10, 10, 10, 10)
        self._body_lay.setSpacing(10)
        self.setCentralWidget(self._body)

    def adopt(self, *widgets: QtWidgets.QWidget) -> None:
        while self._body_lay.count():
            item = self._body_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.setParent(None)
        for i, w in enumerate(widgets):
            self._body_lay.addWidget(w, 1 if i == len(widgets) - 1 else 0)

    def closeEvent(self, event: QtGui.QCloseEvent) -> None:  # noqa: N802
        if self._host is not None and self._host._is_browser_detached():
            self._host._dock_browser(from_close=True)
        event.accept()


class AppManagementWidget(QtWidgets.QWidget):
    """Left: registered web apps; right: restricted QWebEngineView + QWebChannel."""

    def __init__(
        self,
        workspace_root: str | Callable[[], str],
        bundled_data_dir: str,
        user_config_dir: str,
        context_fn: Callable[[], Dict[str, Any]],
        auth_user_id_fn: Callable[[], str],
        lang_zh: bool,
        parent=None,
        api_request_fn: Optional[Callable[..., Dict[str, Any]]] = None,
        access_token_fn: Optional[Callable[[], str]] = None,
    ) -> None:
        super().__init__(parent)
        self._api_request_fn = api_request_fn
        self._access_token_fn = access_token_fn or (lambda: "")
        if callable(workspace_root):
            self._workspace_root_fn: Callable[[], str] = workspace_root
        else:
            fixed = os.path.abspath(str(workspace_root or ""))
            self._workspace_root_fn = lambda: fixed
        self._lang_zh = lang_zh
        self._bundled_data_dir = bundled_data_dir
        self._context_fn = context_fn
        self._auth_user_id_fn = auth_user_id_fn
        self._user_config_dir = user_config_dir
        self._user_apps_path = os.path.join(user_config_dir, "web_apps_user.json")
        self._runtime_state_path = os.path.join(user_config_dir, "web_apps_runtime_state.json")
        self._store_cache_path = os.path.join(user_config_dir, "web_store_cache.json")
        self._store_history_path = os.path.join(user_config_dir, "web_store_history.json")
        self._icons_dir = os.path.join(user_config_dir, "web_app_icons")
        self._apps: List[AppRecord] = []
        self._hidden_builtin_ids: set[str] = set()
        self._runtime_state: Dict[str, AppRuntimeState] = {}
        self._store_cache: List[StoreAppIndexItem] = []
        self._store_source_url: str = ""
        # app_id -> list of snapshots (dict) or legacy version strings
        self._store_history: Dict[str, List[Any]] = {}
        self._store_category_filter: str = ""
        self._store_auto_synced: bool = False
        self._store_syncing: bool = False
        self._bridge_probe_timer: Optional[QtCore.QTimer] = None
        self._bridge_watch_timer: Optional[QtCore.QTimer] = None
        self._detach_win: Optional[_BrowserDetachWindow] = None
        self._browser_detached: bool = False
        self._settings = QtCore.QSettings("EMMC_UFS_TOOL", "MVP")
        self._load_seq: int = 0
        self._load_seq_finished: int = 0
        self._pending_entry_url: str = ""
        self._pending_card_order: Dict[str, Any] = {}
        self._gift_entitlements: List[Dict[str, Any]] = []

        self._allow_bundled_path = os.path.join(bundled_data_dir, "web_allowlist.json")
        os.makedirs(user_config_dir, exist_ok=True)
        os.makedirs(self._icons_dir, exist_ok=True)
        self._allow_user_path = os.path.join(user_config_dir, "web_allowlist.json")
        self._allowlist = NavigationAllowlist.load_merged(
            self._allow_bundled_path,
            self._allow_user_path if os.path.isfile(self._allow_user_path) else None,
        )
        self._load_apps()

        outer = QtWidgets.QVBoxLayout(self)
        outer.setContentsMargins(12, 12, 12, 12)
        outer.setSpacing(10)

        _card_ss = (
            "QFrame#appsContentCard { background:#FFFFFF; border:1px solid #E5E7EB; border-radius:12px; }"
        )

        self._app_list = QtWidgets.QListWidget()
        self._app_list.setObjectName(APPS_NAV_LIST)
        self._app_list.setMinimumWidth(200)
        self._app_list.setMaximumWidth(260)
        self._app_list.setSpacing(2)
        self._app_list.setAlternatingRowColors(False)
        self._app_list.setFocusPolicy(QtCore.Qt.FocusPolicy.NoFocus)
        self._app_list.currentRowChanged.connect(self._on_app_row)
        self._refresh_list_items()

        self._apps_toolbar = QtWidgets.QWidget()
        top_tb = QtWidgets.QHBoxLayout(self._apps_toolbar)
        top_tb.setContentsMargins(0, 0, 0, 0)
        top_tb.setSpacing(6)
        self._btn_add_app = QtWidgets.QPushButton()
        self._btn_add_app.setObjectName("appsRailPrimary")
        self._btn_add_app.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._btn_add_app.clicked.connect(self._add_local_app)
        self._btn_open_store = QtWidgets.QPushButton()
        self._btn_open_store.setObjectName("appsRailGhost")
        self._btn_open_store.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._btn_open_store.clicked.connect(self._show_store_plaza)
        self._btn_more = QtWidgets.QToolButton()
        self._btn_more.setPopupMode(QtWidgets.QToolButton.ToolButtonPopupMode.InstantPopup)
        self._btn_more.setObjectName("appsRailGhost")
        self._btn_more.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._btn_more_menu = QtWidgets.QMenu(self)
        self._polish_popup_menu(self._btn_more_menu)
        self._act_manage_app = self._btn_more_menu.addAction("")
        self._act_manage_app.triggered.connect(self._remove_selected_app)
        self._act_show_hidden = self._btn_more_menu.addAction("")
        self._act_show_hidden.setCheckable(True)
        self._act_show_hidden.toggled.connect(self._on_hidden_filter_toggled)
        self._act_sync_store = self._btn_more_menu.addAction("")
        self._act_sync_store.triggered.connect(self._sync_store_index)
        self._act_activate_gift = self._btn_more_menu.addAction("")
        self._act_activate_gift.triggered.connect(self._prompt_activate_gift_pack_card)
        self._act_install_store = self._btn_more_menu.addAction("")
        self._act_install_store.triggered.connect(self._install_from_store)
        self._btn_more.setMenu(self._btn_more_menu)
        top_tb.addWidget(self._btn_add_app)
        top_tb.addWidget(self._btn_open_store)
        top_tb.addWidget(self._btn_more)
        top_tb.addStretch(1)

        self._apps_switch_title = QtWidgets.QLabel("")
        self._apps_switch_title.setObjectName("appsRailSectionTitle")

        # Hot apps (compact, Top 6 by install_count)
        self._hot_header = QtWidgets.QWidget()
        hot_h = QtWidgets.QHBoxLayout(self._hot_header)
        hot_h.setContentsMargins(0, 8, 0, 0)
        hot_h.setSpacing(6)
        self._hot_title = QtWidgets.QLabel("")
        self._hot_title.setObjectName("appsRailSectionTitle")
        self._btn_hot_more = QtWidgets.QPushButton()
        self._btn_hot_more.setObjectName("appsRailGhost")
        self._btn_hot_more.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._btn_hot_more.clicked.connect(self._show_store_plaza)
        hot_h.addWidget(self._hot_title, 0)
        hot_h.addStretch(1)
        hot_h.addWidget(self._btn_hot_more, 0)
        self._hot_scroll = QtWidgets.QScrollArea()
        self._hot_scroll.setObjectName(APPS_HOT_LIST)
        self._hot_scroll.setWidgetResizable(True)
        self._hot_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._hot_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._hot_scroll.setMaximumHeight(220)
        self._hot_host = QtWidgets.QWidget()
        self._hot_host.setObjectName("appsHotHost")
        self._hot_lay = QtWidgets.QVBoxLayout(self._hot_host)
        self._hot_lay.setContentsMargins(0, 0, 0, 0)
        self._hot_lay.setSpacing(4)
        self._hot_empty = QtWidgets.QLabel("")
        self._hot_empty.setObjectName("storeCardDesc")
        self._hot_empty.setWordWrap(True)
        self._hot_lay.addWidget(self._hot_empty)
        self._hot_lay.addStretch(1)
        self._hot_scroll.setWidget(self._hot_host)
        self._clear_scroll_area_fill(self._hot_scroll, self._hot_host)

        # Store plaza (main stack page — full area)
        self._store_section = QtWidgets.QFrame()
        self._store_section.setObjectName("storePlazaPage")
        store_lay = QtWidgets.QVBoxLayout(self._store_section)
        store_lay.setContentsMargins(16, 16, 16, 16)
        store_lay.setSpacing(12)
        head_row = QtWidgets.QHBoxLayout()
        head_row.setContentsMargins(0, 0, 0, 0)
        head_row.setSpacing(8)
        self._store_title = QtWidgets.QLabel("")
        self._store_title.setStyleSheet("font-weight:700; color:#111827; font-size:18px;")
        self._store_sync_hint = QtWidgets.QLabel("")
        self._store_sync_hint.setStyleSheet("color:#6B7280; font-size:12px;")
        self._store_sync_hint.setWordWrap(True)
        self._btn_store_back = QtWidgets.QPushButton()
        self._btn_store_back.setObjectName(BTN_GHOST)
        self._btn_store_back.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._btn_store_back.clicked.connect(self._show_browser_page)
        self._btn_activate_gift = QtWidgets.QPushButton()
        self._btn_activate_gift.setObjectName(BTN_PRIMARY)
        self._btn_activate_gift.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._btn_activate_gift.clicked.connect(self._prompt_activate_gift_pack_card)
        head_row.addWidget(self._store_title, 0)
        head_row.addWidget(self._store_sync_hint, 1)
        head_row.addWidget(self._btn_activate_gift, 0)
        head_row.addWidget(self._btn_store_back, 0)
        self._store_category_bar = QtWidgets.QFrame()
        self._store_category_bar.setObjectName(STORE_CATEGORY_BAR)
        self._store_category_lay = QtWidgets.QHBoxLayout(self._store_category_bar)
        self._store_category_lay.setContentsMargins(0, 0, 0, 0)
        self._store_category_lay.setSpacing(6)
        self._store_category_group = QtWidgets.QButtonGroup(self)
        self._store_category_group.setExclusive(True)
        search_wrap = QtWidgets.QWidget()
        search_lay = QtWidgets.QHBoxLayout(search_wrap)
        search_lay.setContentsMargins(0, 0, 0, 0)
        search_lay.setSpacing(0)
        self._store_search = QtWidgets.QLineEdit()
        self._store_search.setObjectName(STORE_PLAZA_SEARCH)
        self._store_search.setClearButtonEnabled(True)
        # LeadingPosition 由 Qt 垂直居中，避免手写 geometry 错位
        self._store_search.addAction(
            search_icon(size=16),
            QtWidgets.QLineEdit.ActionPosition.LeadingPosition,
        )
        search_lay.addWidget(self._store_search)
        self._store_scroll = QtWidgets.QScrollArea()
        self._store_scroll.setObjectName("storePlazaScroll")
        self._store_scroll.setWidgetResizable(True)
        self._store_scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        self._store_scroll.setHorizontalScrollBarPolicy(QtCore.Qt.ScrollBarPolicy.ScrollBarAlwaysOff)
        self._store_grid_host = QtWidgets.QWidget()
        self._store_grid_host.setObjectName("storePlazaHost")
        self._store_grid = QtWidgets.QGridLayout(self._store_grid_host)
        self._store_grid.setContentsMargins(0, 0, 4, 0)
        self._store_grid.setHorizontalSpacing(12)
        self._store_grid.setVerticalSpacing(12)
        self._store_scroll.setWidget(self._store_grid_host)
        self._clear_scroll_area_fill(self._store_scroll, self._store_grid_host, fill="#F5F6F8")
        self._store_list = None
        self._store_search.textChanged.connect(self._refresh_store_section)
        store_lay.addLayout(head_row)
        store_lay.addWidget(self._store_category_bar)
        store_lay.addWidget(search_wrap)
        store_lay.addWidget(self._store_scroll, 1)

        profile = QWebEngineProfile("uavrc-web-apps", self)
        scr = QWebEngineScript()
        scr.setName("uavrc_webchannel_boot")
        scr.setSourceCode(_BOOT_JS)
        scr.setInjectionPoint(QWebEngineScript.InjectionPoint.DocumentReady)
        scr.setRunsOnSubFrames(False)
        scr.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
        profile.scripts().insert(scr)
        # 用仓库内修复版 SDK 覆盖页面自带旧 SDK（QWebChannel 返回值必须走 callback）
        # 并用页内自定义下拉替换原生 <select> 弹出层（避免 Qt WebEngine 弹层异常扩大）
        static_dir = os.path.join(os.path.dirname(os.path.abspath(__file__)), "static")
        self._host_sdk_js = ""
        self._host_select_js = ""
        self._host_auth_js = ""
        sdk_path = os.path.join(static_dir, "uavrc_host_sdk.js")
        select_path = os.path.join(static_dir, "uavrc_webview_select.js")
        auth_path = os.path.join(static_dir, "uavrc_host_auth.js")
        if os.path.isfile(sdk_path):
            try:
                with open(sdk_path, encoding="utf-8") as f:
                    self._host_sdk_js = f.read()
            except OSError:
                self._host_sdk_js = ""
        if os.path.isfile(select_path):
            try:
                with open(select_path, encoding="utf-8") as f:
                    self._host_select_js = f.read()
            except OSError:
                self._host_select_js = ""
        if os.path.isfile(auth_path):
            try:
                with open(auth_path, encoding="utf-8") as f:
                    self._host_auth_js = f.read()
            except OSError:
                self._host_auth_js = ""
        for name, src in (
            ("uavrc_host_sdk_override", self._host_sdk_js),
            ("uavrc_webview_select", self._host_select_js),
            ("uavrc_host_auth_assist", self._host_auth_js),
        ):
            if not src:
                continue
            scr_extra = QWebEngineScript()
            scr_extra.setName(name)
            scr_extra.setSourceCode(src)
            scr_extra.setInjectionPoint(QWebEngineScript.InjectionPoint.Deferred)
            scr_extra.setRunsOnSubFrames(False)
            scr_extra.setWorldId(QWebEngineScript.ScriptWorldId.MainWorld)
            profile.scripts().insert(scr_extra)
        profile.downloadRequested.connect(self._on_download_requested)

        self._page = RestrictedWebEnginePage(self._allowlist, profile, self)
        self._view = QWebEngineView(self)
        self._view.setPage(self._page)
        self._page.loadStarted.connect(self._on_page_load_started)
        self._page.loadFinished.connect(self._on_page_load_finished)
        self._page.loadFinished.connect(lambda _ok: self._update_nav_buttons())
        self._view.urlChanged.connect(self._update_nav_buttons)

        self._channel = QWebChannel(self)
        self._bridge = UavrcHostBridge(self._workspace_root_fn, context_fn, auth_user_id_fn, user_config_dir, self)
        self._channel.registerObject("uavrcHost", self._bridge)
        self._page.setWebChannel(self._channel)

        self._browser_toolbar = QtWidgets.QWidget()
        tb = QtWidgets.QHBoxLayout(self._browser_toolbar)
        tb.setContentsMargins(0, 0, 0, 0)
        tb.setSpacing(8)

        def _nav_tool() -> QtWidgets.QToolButton:
            b = QtWidgets.QToolButton()
            b.setObjectName(BTN_GHOST)
            b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            return b

        def _action_btn(*, primary: bool = False) -> QtWidgets.QPushButton:
            # Text actions must be QPushButton. QToolButton on macOS Aqua picks
            # WA_MacSmallSize from a short size-hint, so 2-char labels render
            # smaller than 4–6-char labels in the same row.
            b = QtWidgets.QPushButton()
            b.setObjectName(BTN_PRIMARY if primary else BTN_GHOST)
            b.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            b.setAutoDefault(False)
            b.setDefault(False)
            return b

        self._btn_nav_back = _nav_tool()
        self._btn_nav_back.setIcon(browser_nav_icon("back"))
        self._btn_nav_back.setIconSize(QtCore.QSize(18, 18))
        self._btn_nav_back.clicked.connect(lambda: self._page.triggerAction(QWebEnginePage.WebAction.Back))
        self._btn_nav_fwd = _nav_tool()
        self._btn_nav_fwd.setIcon(browser_nav_icon("forward"))
        self._btn_nav_fwd.setIconSize(QtCore.QSize(18, 18))
        self._btn_nav_fwd.clicked.connect(lambda: self._page.triggerAction(QWebEnginePage.WebAction.Forward))
        self._btn_nav_reload = _nav_tool()
        self._btn_nav_reload.setIcon(browser_nav_icon("reload"))
        self._btn_nav_reload.setIconSize(QtCore.QSize(18, 18))
        self._btn_nav_reload.clicked.connect(lambda: self._page.triggerAction(QWebEnginePage.WebAction.Reload))
        self._btn_nav_home = _nav_tool()
        self._btn_nav_home.setIcon(browser_nav_icon("home"))
        self._btn_nav_home.setIconSize(QtCore.QSize(18, 18))
        self._btn_nav_home.clicked.connect(self._reload_current_app_entry)
        self._btn_detach = _nav_tool()
        self._btn_detach.setIcon(browser_nav_icon("detach"))
        self._btn_detach.setIconSize(QtCore.QSize(18, 18))
        self._btn_detach.clicked.connect(self._detach_browser)
        self._btn_dock = _nav_tool()
        self._btn_dock.setIcon(browser_nav_icon("dock"))
        self._btn_dock.setIconSize(QtCore.QSize(18, 18))
        self._btn_dock.clicked.connect(lambda: self._dock_browser(from_close=False))
        self._btn_dock.hide()
        self._bridge_status_label = QtWidgets.QLabel()
        self._bridge_status_label.setStyleSheet("color:#6B7280; font-weight:600;")
        tb.addWidget(self._btn_nav_back)
        tb.addWidget(self._btn_nav_fwd)
        tb.addWidget(self._btn_nav_reload)
        tb.addWidget(self._btn_nav_home)
        tb.addWidget(self._btn_detach)
        tb.addWidget(self._btn_dock)
        tb.addStretch(1)
        tb.addWidget(self._bridge_status_label)

        self._detail_panel = QtWidgets.QWidget()
        detail_layout = QtWidgets.QVBoxLayout(self._detail_panel)
        detail_layout.setContentsMargins(0, 0, 0, 0)
        detail_layout.setSpacing(8)
        self._detail_basic = QtWidgets.QLabel("")
        self._detail_runtime = QtWidgets.QLabel("")
        self._detail_releases = QtWidgets.QLabel("")
        self._detail_basic.setWordWrap(True)
        self._detail_runtime.setWordWrap(True)
        self._detail_releases.setWordWrap(True)
        self._detail_basic.setStyleSheet("color:#111827; font-weight:600;")
        self._detail_runtime.setStyleSheet("color:#6B7280;")
        self._detail_releases.setStyleSheet("color:#6B7280; font-size:12px;")
        self._detail_actions = QtWidgets.QWidget()
        detail_actions_lay = QtWidgets.QHBoxLayout(self._detail_actions)
        detail_actions_lay.setContentsMargins(0, 0, 0, 0)
        detail_actions_lay.setSpacing(8)
        self._btn_reconnect = _action_btn()
        self._btn_reconnect.clicked.connect(self._reload_current_app_entry)
        self._btn_clear_login = _action_btn()
        self._btn_clear_login.clicked.connect(self._clear_selected_app_login)
        self._btn_app_detail = _action_btn()
        self._btn_app_detail.clicked.connect(self._open_current_app_detail)
        self._btn_upgrade_store = _action_btn()
        self._btn_upgrade_store.clicked.connect(self._upgrade_selected_store_app)
        self._btn_rollback_store = _action_btn()
        self._btn_rollback_store.clicked.connect(self._rollback_selected_store_app)
        self._btn_buy_card = _action_btn(primary=True)
        self._btn_buy_card.clicked.connect(self._buy_card_for_selected_app)
        self._btn_claim_gift = _action_btn(primary=True)
        self._btn_claim_gift.setVisible(False)
        self._btn_claim_gift.clicked.connect(self._claim_gift_for_selected_app)
        self._btn_card_orders = _action_btn()
        self._btn_card_orders.clicked.connect(self._show_my_card_orders)
        detail_actions_lay.addWidget(self._btn_reconnect)
        detail_actions_lay.addWidget(self._btn_clear_login)
        detail_actions_lay.addWidget(self._btn_app_detail)
        detail_actions_lay.addWidget(self._btn_upgrade_store)
        detail_actions_lay.addWidget(self._btn_rollback_store)
        detail_actions_lay.addWidget(self._btn_buy_card)
        detail_actions_lay.addWidget(self._btn_claim_gift)
        detail_actions_lay.addWidget(self._btn_card_orders)
        detail_actions_lay.addStretch(1)
        detail_layout.addWidget(self._detail_basic)
        detail_layout.addWidget(self._detail_runtime)
        detail_layout.addWidget(self._detail_releases)
        detail_layout.addWidget(self._detail_actions)

        # Left rail: switch apps + hot apps
        self._left_card = QtWidgets.QFrame()
        self._left_card.setObjectName(APPS_SIDE_RAIL)
        lcol = QtWidgets.QVBoxLayout(self._left_card)
        lcol.setContentsMargins(12, 12, 12, 12)
        lcol.setSpacing(8)
        lcol.addWidget(self._apps_toolbar)
        lcol.addWidget(self._apps_switch_title)
        lcol.addWidget(self._app_list, 1)
        lcol.addWidget(self._hot_header)
        lcol.addWidget(self._hot_scroll, 0)

        # Browser page (stack index 0)
        self._right_header_card = QtWidgets.QFrame()
        self._right_header_card.setObjectName("appsContentCard")
        self._right_header_card.setStyleSheet(_card_ss)
        rh = QtWidgets.QVBoxLayout(self._right_header_card)
        rh.setContentsMargins(12, 12, 12, 12)
        rh.setSpacing(10)
        rh.addWidget(self._browser_toolbar)
        rh.addWidget(self._detail_panel)

        self._view_card = QtWidgets.QFrame()
        self._view_card.setObjectName("appsContentCard")
        self._view_card.setStyleSheet(_card_ss)
        vc = QtWidgets.QVBoxLayout(self._view_card)
        vc.setContentsMargins(8, 8, 8, 8)
        vc.setSpacing(0)
        vc.addWidget(self._view, 1)

        self._detach_placeholder = QtWidgets.QFrame()
        self._detach_placeholder.setObjectName("appsContentCard")
        self._detach_placeholder.setStyleSheet(_card_ss)
        ph_lay = QtWidgets.QVBoxLayout(self._detach_placeholder)
        ph_lay.setContentsMargins(24, 24, 24, 24)
        ph_lay.setSpacing(12)
        self._detach_placeholder_label = QtWidgets.QLabel("")
        self._detach_placeholder_label.setWordWrap(True)
        self._detach_placeholder_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        self._detach_placeholder_label.setStyleSheet("color:#6B7280; font-size:13px;")
        self._btn_placeholder_dock = QtWidgets.QToolButton()
        self._btn_placeholder_dock.setObjectName(BTN_PRIMARY)
        self._btn_placeholder_dock.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        self._btn_placeholder_dock.clicked.connect(lambda: self._dock_browser(from_close=False))
        ph_btn_row = QtWidgets.QHBoxLayout()
        ph_btn_row.addStretch(1)
        ph_btn_row.addWidget(self._btn_placeholder_dock)
        ph_btn_row.addStretch(1)
        ph_lay.addStretch(1)
        ph_lay.addWidget(self._detach_placeholder_label)
        ph_lay.addLayout(ph_btn_row)
        ph_lay.addStretch(1)
        self._detach_placeholder.hide()

        self._browser_page = QtWidgets.QWidget()
        bp = QtWidgets.QVBoxLayout(self._browser_page)
        bp.setContentsMargins(0, 0, 0, 0)
        bp.setSpacing(10)
        bp.addWidget(self._right_header_card)
        bp.addWidget(self._view_card, 1)
        bp.addWidget(self._detach_placeholder, 1)

        self._main_stack = QtWidgets.QStackedWidget()
        self._main_stack.addWidget(self._browser_page)  # 0
        self._main_stack.addWidget(self._store_section)  # 1

        self._browser_col = QtWidgets.QWidget()
        bcol = QtWidgets.QVBoxLayout(self._browser_col)
        bcol.setContentsMargins(0, 0, 0, 0)
        bcol.setSpacing(0)
        bcol.addWidget(self._main_stack, 1)

        self._left_col = self._left_card

        self._h_split = QtWidgets.QSplitter(QtCore.Qt.Horizontal)
        self._h_split.setChildrenCollapsible(False)
        self._h_split.addWidget(self._left_col)
        self._h_split.addWidget(self._browser_col)
        self._h_split.setStretchFactor(0, 0)
        self._h_split.setStretchFactor(1, 1)
        self._h_split.setSizes([248, 720])

        outer.addWidget(self._h_split, 1)

        self._apply_nav_toolbar_texts()
        self._refresh_hot_apps_section()

        if self._app_list.count() > 0:
            self._app_list.setCurrentRow(0)
        else:
            self._show_host_html(
                "<body style='font-family:system-ui;padding:16px;'>"
                "<p><b>尚未安装网页应用</b></p>"
                "<p>本工具不预装浏览器应用。请先打开左侧「应用商店」浏览并<strong>安装</strong>，或点热门区「安装」。</p>"
                "<p>也可使用「添加应用」手动添加已在白名单内的 HTTPS 入口。</p>"
                "</body>"
            )
        self._set_current_bridge_state("disconnected")
        self._update_nav_buttons()
        self._rebuild_store_category_bar()
        self._refresh_store_section()
        self._sync_detach_button_texts()
        prefer_detached = str(self._settings.value("ui/web_browser_detached", False)).lower() in (
            "1",
            "true",
            "yes",
            "on",
        )
        if prefer_detached and self._app_list.count() > 0:
            QtCore.QTimer.singleShot(0, self._detach_browser)
        QtCore.QTimer.singleShot(400, self._maybe_auto_sync_store)
        self._prefs_user_key = self._main_stack_user_key()
        # 初次（无记忆）默认商店；有记忆则恢复浏览器/商店
        QtCore.QTimer.singleShot(0, self._apply_initial_main_stack)

    def _tr(self, zh: str, en: str) -> str:
        return zh if self._lang_zh else en

    def _main_stack_user_key(self) -> str:
        uid = str(self._auth_user_id_fn() or "").strip() or "local"
        return "".join(c if (c.isalnum() or c in "-_@.") else "_" for c in uid)[:80] or "local"

    def _main_stack_settings_key(self) -> str:
        return f"ui/apps_main_stack/{self._main_stack_user_key()}"

    def _remember_main_stack(self, index: int) -> None:
        try:
            self._settings.setValue(self._main_stack_settings_key(), int(index))
        except Exception:
            pass

    def _apply_initial_main_stack(self) -> None:
        """无本机记忆 → 默认商店；有记忆 → 恢复上次主区。"""
        if not hasattr(self, "_main_stack"):
            return
        key = self._main_stack_settings_key()
        raw = self._settings.value(key, None)
        if raw is None:
            self._show_store_plaza()
            return
        try:
            idx = int(raw)
        except (TypeError, ValueError):
            idx = 1
        if idx == 1:
            self._show_store_plaza()
        else:
            self._show_browser_page()

    def on_page_activated(self) -> None:
        """主窗切到应用管理时调用：账号变化则按新账号记忆/默认商店。"""
        uid = self._main_stack_user_key()
        prev = getattr(self, "_prefs_user_key", None)
        if prev != uid:
            self._prefs_user_key = uid
            self._apply_initial_main_stack()

    def apply_ui_tooltips(self) -> None:
        """Apply editable hover tips from config/ui_tooltips.json."""
        zh = bool(self._lang_zh)
        pairs = [
            (getattr(self, "_btn_add_app", None), "apps_btn_add"),
            (getattr(self, "_btn_open_store", None), "apps_act_sync_store"),
            (getattr(self, "_btn_more", None), "apps_btn_more"),
            (getattr(self, "_act_manage_app", None), "apps_act_manage"),
            (getattr(self, "_act_show_hidden", None), "apps_act_show_hidden"),
            (getattr(self, "_act_sync_store", None), "apps_act_sync_store"),
            (getattr(self, "_act_activate_gift", None), "apps_act_activate_gift"),
            (getattr(self, "_act_install_store", None), "apps_act_install_store"),
            (getattr(self, "_btn_activate_gift", None), "apps_btn_activate_gift"),
            (getattr(self, "_btn_nav_back", None), "apps_btn_nav_back"),
            (getattr(self, "_btn_nav_fwd", None), "apps_btn_nav_fwd"),
            (getattr(self, "_btn_nav_reload", None), "apps_btn_nav_reload"),
            (getattr(self, "_btn_nav_home", None), "apps_btn_nav_home"),
            (getattr(self, "_btn_reconnect", None), "apps_btn_reconnect"),
            (getattr(self, "_btn_clear_login", None), "apps_btn_clear_login"),
            (getattr(self, "_btn_app_detail", None), "apps_btn_app_detail"),
            (getattr(self, "_btn_upgrade_store", None), "apps_btn_upgrade_store"),
            (getattr(self, "_btn_rollback_store", None), "apps_btn_rollback_store"),
            (getattr(self, "_store_search", None), "apps_store_search"),
            (getattr(self, "_btn_detach", None), "apps_btn_detach"),
            (getattr(self, "_btn_dock", None), "apps_btn_dock"),
            (getattr(self, "_btn_placeholder_dock", None), "apps_btn_dock"),
        ]
        for target, key in pairs:
            if target is not None:
                apply_tip(target, key, lang_zh=zh)
        self._sync_detach_button_texts()

    def _sync_detach_button_texts(self) -> None:
        if hasattr(self, "_btn_detach"):
            self._btn_detach.setToolTip(self._tr("独立窗口", "Open in separate window"))
        if hasattr(self, "_btn_dock"):
            self._btn_dock.setToolTip(self._tr("收回窗口", "Dock back to panel"))
        if hasattr(self, "_btn_placeholder_dock"):
            self._btn_placeholder_dock.setText(self._tr("收回窗口", "Dock window"))
        if hasattr(self, "_detach_placeholder_label"):
            self._detach_placeholder_label.setText(
                self._tr(
                    "浏览器已在独立窗口中打开。\n可最大化独立窗口以获得更大浏览区域，或点击下方按钮收回。",
                    "The browser is open in a separate window.\nMaximize it for more space, or dock it back below.",
                )
            )

    def _apply_nav_toolbar_texts(self) -> None:
        self._btn_add_app.setText(self._tr("添加应用", "Add App"))
        self._btn_more.setText("...")
        if hasattr(self, "_btn_open_store"):
            self._btn_open_store.setText(self._tr("应用商店", "App Store"))
        if hasattr(self, "_apps_switch_title"):
            self._apps_switch_title.setText(self._tr("切换应用", "Switch app"))
        if hasattr(self, "_hot_title"):
            self._hot_title.setText(self._tr("热门", "Hot"))
        if hasattr(self, "_btn_hot_more"):
            self._btn_hot_more.setText(self._tr("更多", "More"))
        if hasattr(self, "_btn_store_back"):
            self._btn_store_back.setText(self._tr("返回浏览器", "Back to browser"))
        if hasattr(self, "_hot_empty"):
            self._hot_empty.setText(self._tr("同步后显示热门", "Sync to see hot apps"))
        app = self._current_app()
        if app and app.source_type == "builtin":
            if app.enabled:
                self._act_manage_app.setText(self._tr("隐藏内置", "Hide built-in"))
            else:
                self._act_manage_app.setText(self._tr("显示内置", "Show built-in"))
        else:
            self._act_manage_app.setText(self._tr("卸载应用", "Uninstall"))
        self._act_show_hidden.setText(self._tr("显示已隐藏", "Show hidden"))
        self._act_sync_store.setText(self._tr("同步商店", "Sync store"))
        if hasattr(self, "_act_activate_gift"):
            self._act_activate_gift.setText(self._tr("激活礼包卡", "Activate gift card"))
        self._act_install_store.setText(self._tr("安装商店应用", "Install store app"))
        self._store_title.setText(self._tr("应用商店", "App Store"))
        if hasattr(self, "_btn_activate_gift"):
            self._btn_activate_gift.setText(self._tr("激活礼包", "Activate gift"))
        self._store_search.setPlaceholderText(self._tr("搜索应用（名称 / app_id）", "Search apps (title / app_id)"))
        self._rebuild_store_category_bar()
        self._refresh_hot_apps_section()
        if hasattr(self, "_btn_reconnect"):
            self._btn_reconnect.setText(self._tr("重连", "Reconnect"))
        if hasattr(self, "_btn_clear_login"):
            self._btn_clear_login.setText(self._tr("忘记登录凭证", "Forget credentials"))
        if hasattr(self, "_btn_app_detail"):
            self._btn_app_detail.setText(self._tr("应用详情", "App details"))
        if hasattr(self, "_btn_upgrade_store"):
            self._btn_upgrade_store.setText(self._tr("升级", "Upgrade"))
        if hasattr(self, "_btn_rollback_store"):
            self._btn_rollback_store.setText(self._tr("回滚", "Rollback"))
        if hasattr(self, "_btn_buy_card"):
            self._btn_buy_card.setText(self._tr("购买卡密", "Buy card key"))
        if hasattr(self, "_btn_claim_gift"):
            self._btn_claim_gift.setText(self._tr("领取", "Claim"))
        if hasattr(self, "_btn_card_orders"):
            self._btn_card_orders.setText(self._tr("购买记录", "Purchase history"))
        self._bridge_status_label.setText(self._bridge_state_text(self._current_bridge_state()))
        if hasattr(self, "_detail_basic"):
            self._refresh_detail_panel()
        self._sync_detach_button_texts()
        self.apply_ui_tooltips()
        self._refresh_store_section()
        self._update_detach_window_title()

    def _is_browser_detached(self) -> bool:
        return bool(self._browser_detached)

    def _update_detach_window_title(self) -> None:
        if self._detach_win is None:
            return
        app = self._current_app()
        if app:
            title = app.title_zh if self._lang_zh else app.title_en
            title = title or app.app_id
            self._detach_win.setWindowTitle(self._tr(f"{title} — 独立窗口", f"{title} — Detached"))
        else:
            self._detach_win.setWindowTitle(self._tr("网页应用 — 独立窗口", "Web App — Detached"))

    @QtCore.Slot()
    def _detach_browser(self) -> None:
        if self._browser_detached:
            if self._detach_win is not None:
                self._detach_win.raise_()
                self._detach_win.activateWindow()
            return
        if self._detach_win is None:
            self._detach_win = _BrowserDetachWindow(self)
        # Move toolbar + webview card into floating window; keep detail panel embedded.
        rh = self._right_header_card.layout()
        if rh is not None:
            rh.removeWidget(self._browser_toolbar)
        bp = self._browser_page.layout()
        if bp is not None:
            bp.removeWidget(self._view_card)
        self._detach_win.adopt(self._browser_toolbar, self._view_card)
        self._view_card.show()
        self._detach_placeholder.show()
        self._btn_detach.hide()
        self._btn_dock.show()
        self._browser_detached = True
        self._update_detach_window_title()
        # Center over main window when possible
        parent_win = self.window()
        if parent_win is not None:
            geo = parent_win.frameGeometry()
            self._detach_win.resize(max(900, int(geo.width() * 0.75)), max(600, int(geo.height() * 0.8)))
            fg = self._detach_win.frameGeometry()
            fg.moveCenter(geo.center())
            self._detach_win.move(fg.topLeft())
        self._detach_win.show()
        self._detach_win.raise_()
        self._detach_win.activateWindow()
        self._settings.setValue("ui/web_browser_detached", True)

    def _dock_browser(self, from_close: bool = False) -> None:
        if not self._browser_detached:
            return
        # Pull widgets back into embedded layout
        if self._detach_win is not None:
            body_lay = self._detach_win._body_lay
            while body_lay.count():
                item = body_lay.takeAt(0)
                w = item.widget()
                if w is not None:
                    w.setParent(None)
        rh = self._right_header_card.layout()
        if rh is not None:
            # toolbar first, then detail panel (already in layout)
            rh.insertWidget(0, self._browser_toolbar)
        bp = self._browser_page.layout()
        if bp is not None:
            # header(0), view(1), placeholder(2) — insert view before placeholder
            bp.insertWidget(1, self._view_card, 1)
        self._view_card.show()
        self._detach_placeholder.hide()
        self._btn_dock.hide()
        self._btn_detach.show()
        self._browser_detached = False
        if self._detach_win is not None:
            if not from_close:
                self._detach_win.hide()
            # if from_close, window is already closing
        self._settings.setValue("ui/web_browser_detached", False)

    def _uninstall_app_by_id(self, app_id: str) -> bool:
        app = self._find_app(app_id)
        if not app:
            return False
        if app.source_type == "builtin":
            return False
        self._apps = [a for a in self._apps if a.app_id != app_id]
        self._runtime_state.pop(app_id, None)
        self._save_user_apps()
        self._refresh_list_items()
        self._refresh_store_section()
        if self._app_list.count() > 0:
            self._app_list.setCurrentRow(0)
        else:
            self._set_current_bridge_state("disconnected")
        return True

    def _install_store_item_by_id(self, app_id: str) -> bool:
        item = next((i for i in self._store_cache if i.app_id == app_id), None)
        if not item:
            return False
        if not _is_https_url(item.entry_url) or not _is_https_url(item.download_url):
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("安装失败", "Install failed"),
                self._tr("商店应用入口或下载地址不是合法 HTTPS URL。", "Store app entry/download URL is not valid HTTPS URL."),
            )
            return False
        if item.is_package() and not _is_valid_sha256(item.sha256):
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("安装失败", "Install failed"),
                self._tr(
                    "安装包应用缺少有效 SHA256（64位十六进制），已拒绝安装。",
                    "Package app is missing valid SHA256 hash; installation denied.",
                ),
            )
            return False
        entry_url = self._normalize_entry_url(item.entry_url)
        entry_qurl = QtCore.QUrl(entry_url)
        if not self._allowlist.allows(entry_qurl):
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("安装失败", "Install failed"),
                self._tr("商店应用入口 URL 不在白名单内。", "Store app entry URL is not in allowlist."),
            )
            return False
        exist = self._find_app(item.app_id)
        now = _now_iso()
        local_icon = self._resolve_store_icon(item)
        if exist:
            if item.app_id not in self._store_history:
                self._store_history[item.app_id] = []
            self._store_history[item.app_id].append(self._history_snapshot_for_app(exist))
            exist.source_type = "store"
            exist.version = item.version
            exist.entry_url = entry_url
            if local_icon:
                exist.icon = local_icon
            exist.updated_at = now
            exist.enabled = True
        else:
            self._apps.append(
                AppRecord(
                    app_id=item.app_id,
                    source_type="store",
                    title_zh=item.title,
                    title_en=item.title,
                    description=item.description or "",
                    icon=local_icon,
                    entry_url=entry_url,
                    version=item.version,
                    installed_at=now,
                    updated_at=now,
                    enabled=True,
                    bridge_required=True,
                    allowlist_policy_id="default",
                    auth_mode="hybrid",
                    status="ready",
                )
            )
        self._save_store_history()
        self._save_user_apps()
        self._refresh_list_items()
        self._refresh_store_section()
        self._report_store_install_event(item)
        return True

    @staticmethod
    def _polish_popup_menu(menu: QtWidgets.QMenu) -> None:
        """Match shell menus: soft frosted edge, no hard white plate corners."""
        if menu is None:
            return
        menu.setAttribute(QtCore.Qt.WidgetAttribute.WA_TranslucentBackground, True)
        menu.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        flags = menu.windowFlags()
        menu.setWindowFlags(
            flags
            | QtCore.Qt.WindowType.FramelessWindowHint
            | QtCore.Qt.WindowType.NoDropShadowWindowHint
        )
        menu.setStyleSheet(
            "QMenu {"
            "  background-color: rgba(252, 253, 254, 0.94);"
            "  border: 1px solid rgba(229, 231, 235, 0.95);"
            "  border-radius: 12px;"
            "  padding: 6px;"
            "}"
            "QMenu::item {"
            "  padding: 7px 18px;"
            "  border-radius: 8px;"
            "  color: #111827;"
            "  background: transparent;"
            "}"
            "QMenu::item:selected {"
            "  background: rgba(37, 99, 235, 0.10);"
            "}"
            "QMenu::item:disabled { color: #9CA3AF; }"
            "QMenu::separator {"
            "  height: 1px;"
            "  background: rgba(17, 24, 39, 0.08);"
            "  margin: 5px 10px;"
            "}"
        )

    def _icons_cache_path(self, app_id: str, icon_url: str = "") -> str:
        ext = ".png"
        u = str(icon_url or "").strip().lower()
        for cand in (".png", ".jpg", ".jpeg", ".ico", ".webp", ".bmp", ".gif"):
            if cand in u.split("?")[0]:
                ext = cand if cand != ".jpeg" else ".jpg"
                break
        safe = re.sub(r"[^a-z0-9_\-]+", "_", str(app_id or "app").lower()).strip("_") or "app"
        return os.path.join(self._icons_dir, f"{safe}{ext}")

    def _download_icon_to_cache(self, app_id: str, icon_url: str) -> str:
        """Download remote icon into config/web_app_icons; return local path or ''."""
        url = str(icon_url or "").strip()
        if not url or not (url.lower().startswith("https://") or url.lower().startswith("http://")):
            return ""
        dest = self._icons_cache_path(app_id, url)
        try:
            if os.path.isfile(dest) and os.path.getsize(dest) > 0:
                return dest
            os.makedirs(self._icons_dir, exist_ok=True)
            req = urllib.request.Request(url, headers={"User-Agent": "UAVRC-Desktop/1.0"})
            with urlopen_verified(req, timeout=12) as resp:
                data = resp.read()
            if not data:
                return ""
            with open(dest, "wb") as f:
                f.write(data)
            return dest if os.path.isfile(dest) else ""
        except Exception:
            return ""

    def _resolve_store_icon(self, item: StoreAppIndexItem) -> str:
        return self._download_icon_to_cache(item.app_id, item.icon_url)

    def _pixmap_for_icon_path(self, path: str, fallback: QtWidgets.QStyle.StandardPixmap, size: int = 22) -> QtGui.QPixmap:
        pix = QtGui.QPixmap()
        p = str(path or "").strip()
        if p and os.path.isfile(p):
            pix = QtGui.QPixmap(p)
        if pix.isNull():
            pix = self.style().standardIcon(fallback).pixmap(size, size)
        return pix.scaled(
            size,
            size,
            QtCore.Qt.AspectRatioMode.KeepAspectRatio,
            QtCore.Qt.TransformationMode.SmoothTransformation,
        )

    def _store_filtered_items(self) -> List[StoreAppIndexItem]:
        kw = str(self._store_search.text() or "").strip().lower() if hasattr(self, "_store_search") else ""
        cat = str(self._store_category_filter or "").strip()
        items = list(self._store_cache)
        items.sort(key=lambda a: (-int(a.install_count or 0), str(a.title or "").lower()))
        out: List[StoreAppIndexItem] = []
        for it in items:
            if cat and str(it.category or "").strip() != cat:
                continue
            hay = f"{it.title} {it.app_id} {it.description} {it.category}".lower()
            if kw and kw not in hay:
                continue
            out.append(it)
        return out

    def _rebuild_store_category_bar(self) -> None:
        if not hasattr(self, "_store_category_lay"):
            return
        while self._store_category_lay.count():
            item = self._store_category_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                if isinstance(w, QtWidgets.QAbstractButton):
                    self._store_category_group.removeButton(w)
                w.deleteLater()
        cats = sorted({str(a.category or "").strip() for a in self._store_cache if str(a.category or "").strip()})
        labels = [("", self._tr("全部", "All"))] + [(c, c) for c in cats]

        def _add_tab(cat_id: str, label: str, checked: bool) -> None:
            btn = QtWidgets.QPushButton(label)
            btn.setCheckable(True)
            btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            btn.setObjectName("storeCategoryTab")
            btn.setProperty("store_category", cat_id)
            btn.setChecked(checked)
            btn.clicked.connect(lambda _=False, c=cat_id: self._on_store_category_selected(c))
            self._store_category_group.addButton(btn)
            self._store_category_lay.addWidget(btn)

        cur = str(self._store_category_filter or "")
        if cur and cur not in cats:
            self._store_category_filter = ""
            cur = ""
        for cid, lab in labels:
            _add_tab(cid, lab, cid == cur)
        self._store_category_lay.addStretch(1)

    def _on_store_category_selected(self, category: str) -> None:
        self._store_category_filter = str(category or "")
        self._refresh_store_section()

    def _clear_store_grid(self) -> None:
        if not hasattr(self, "_store_grid"):
            return
        while self._store_grid.count():
            item = self._store_grid.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _make_store_app_card(self, item: StoreAppIndexItem) -> QtWidgets.QFrame:
        card = _ClickableFrame()
        card.setObjectName(STORE_APP_CARD)
        card.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        card.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        card.setMinimumHeight(118)
        lay = QtWidgets.QVBoxLayout(card)
        lay.setContentsMargins(12, 10, 12, 10)
        lay.setSpacing(6)

        top = QtWidgets.QHBoxLayout()
        top.setSpacing(8)
        icon_slot = QtWidgets.QFrame()
        icon_slot.setObjectName(STORE_CARD_ICON)
        icon_slot.setFixedSize(40, 40)
        icon_slot.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        icon_lay = QtWidgets.QVBoxLayout(icon_slot)
        icon_lay.setContentsMargins(0, 0, 0, 0)
        icon_lay.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        icon_label = QtWidgets.QLabel()
        icon_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        local_icon = ""
        if item.icon_url:
            local_icon = self._icons_cache_path(item.app_id, item.icon_url)
            if not (local_icon and os.path.isfile(local_icon)):
                local_icon = self._download_icon_to_cache(item.app_id, item.icon_url)
        icon_label.setPixmap(
            self._pixmap_for_icon_path(
                local_icon,
                QtWidgets.QStyle.StandardPixmap.SP_ComputerIcon,
                22,
            )
        )
        icon_lay.addWidget(icon_label)
        title = QtWidgets.QLabel(item.title)
        title.setObjectName("storeCardTitle")
        title.setToolTip(f"{item.title} ({item.app_id})")
        fm = QtGui.QFontMetrics(title.font())
        title.setText(fm.elidedText(item.title, QtCore.Qt.TextElideMode.ElideRight, 140))
        top.addWidget(icon_slot, 0)
        top.addWidget(title, 1)

        desc_raw = (item.description or "").strip() or item.app_id
        desc = QtWidgets.QLabel(desc_raw)
        desc.setObjectName("storeCardDesc")
        desc.setWordWrap(True)
        desc.setMaximumHeight(36)
        desc.setText(fm.elidedText(desc_raw.replace("\n", " "), QtCore.Qt.TextElideMode.ElideRight, 220))

        pricing = item.resolved_pricing_mode()
        kind = item.resolved_app_kind()
        pricing_txt = self._tr("收费", "Paid") if pricing == "paid" else self._tr("免费", "Free")
        kind_txt = self._tr("安装包", "Package") if kind == "package" else self._tr("网页", "Web")
        meta_parts = [
            pricing_txt,
            kind_txt,
            self._tr(f"安装 {int(item.install_count or 0)}", f"Installs {int(item.install_count or 0)}"),
        ]
        if pricing == "paid":
            meta_parts.append(
                self._tr(f"付费 {int(item.paid_user_count or 0)}", f"Paid users {int(item.paid_user_count or 0)}")
            )
        meta = QtWidgets.QLabel(" · ".join(meta_parts))
        meta.setObjectName("storeCardMeta")

        actions = QtWidgets.QHBoxLayout()
        actions.setSpacing(6)
        detail_btn = QtWidgets.QPushButton(self._tr("详情", "Details"))
        detail_btn.setObjectName(BTN_GHOST)
        detail_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        detail_btn.clicked.connect(lambda _=False, aid=item.app_id: self._open_store_app_detail(aid))
        installed = self._find_app(item.app_id) is not None
        if installed:
            act = QtWidgets.QPushButton(self._tr("打开", "Open"))
            act.setObjectName(BTN_PRIMARY)
            act.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            act.clicked.connect(lambda _=False, aid=item.app_id: self._open_installed_store_app(aid))
        else:
            act = QtWidgets.QPushButton(self._tr("安装", "Install"))
            act.setObjectName(BTN_PRIMARY)
            act.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            act.clicked.connect(lambda _=False, aid=item.app_id: self._on_store_install_clicked(aid))
        actions.addWidget(detail_btn, 0)
        actions.addStretch(1)
        pending = self._pending_gifts_for_app(item.app_id)
        if pending:
            claim = QtWidgets.QPushButton(self._tr("领取", "Claim"))
            claim.setObjectName(BTN_PRIMARY)
            claim.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            claim.setToolTip(
                self._tr(
                    "免费领取礼包内卡密（不扣款）",
                    "Claim gift pack card key (free)",
                )
            )
            claim.clicked.connect(lambda _=False, aid=item.app_id: self._claim_gift_for_app(aid))
            actions.addWidget(claim, 0)
        actions.addWidget(act, 0)

        lay.addLayout(top)
        lay.addWidget(desc)
        lay.addWidget(meta)
        lay.addLayout(actions)

        def _on_card_clicked(aid: str = item.app_id) -> None:
            if self._find_app(aid) is not None:
                self._open_installed_store_app(aid)
            else:
                self._open_store_app_detail(aid)

        card.clicked.connect(_on_card_clicked)
        return card

    def _open_installed_store_app(self, app_id: str) -> None:
        """商店「打开」/已装卡：切到浏览器并加载入口（Legacy 兼容包走系统浏览器）。"""
        aid = str(app_id or "").strip()
        aid_l = aid.lower()

        def _row_for(app_key: str) -> int:
            key = app_key.lower()
            for i in range(self._app_list.count()):
                it = self._app_list.item(i)
                if it and str(it.data(QtCore.Qt.UserRole) or "").strip().lower() == key:
                    return i
            return -1

        target_row = _row_for(aid_l)
        if target_row < 0:
            self._refresh_list_items()
            target_row = _row_for(aid_l)
        if target_row < 0:
            return
        app = self._find_app(aid_l)
        if not app:
            return
        self._show_browser_page()
        if self._app_list.currentRow() != target_row:
            self._app_list.setCurrentRow(target_row)
            return
        if not app.enabled:
            hidden_msg = self._tr(
                '该内置应用已隐藏，点击“显示内置”可恢复。',
                'This built-in app is hidden. Click "Show built-in" to restore.',
            )
            self._show_host_html(
                "<body style='font-family:system-ui;padding:16px;'>"
                f"<p>{html.escape(hidden_msg)}</p>"
                "</body>",
                base_url=app.entry_url,
            )
            return
        self._navigate_to_entry(app.entry_url)

    @QtCore.Slot()
    def _open_current_app_detail(self) -> None:
        app = self._current_app()
        if not app:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("应用详情", "App details"),
                self._tr("请先选择应用。", "Please select an app first."),
            )
            return
        item = self._store_item_for_app_id(app.app_id)
        if not item:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("应用详情", "App details"),
                self._tr(
                    "商店缓存中没有该应用，请先同步商店。",
                    "App not found in store cache. Sync the store first.",
                ),
            )
            return
        self._open_store_app_detail(app.app_id)

    def _open_store_app_detail(self, app_id: str) -> None:
        item = self._store_item_for_app_id(app_id)
        if not item:
            return
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(item.title or app_id)
        dlg.setMinimumSize(480, 420)
        root = QtWidgets.QVBoxLayout(dlg)
        root.setSpacing(12)
        head = QtWidgets.QHBoxLayout()
        icon_label = QtWidgets.QLabel()
        icon_label.setFixedSize(48, 48)
        local_icon = self._resolve_store_icon(item) if item.icon_url else ""
        icon_label.setPixmap(
            self._pixmap_for_icon_path(local_icon, QtWidgets.QStyle.StandardPixmap.SP_ComputerIcon, 40)
        )
        titles = QtWidgets.QVBoxLayout()
        t = QtWidgets.QLabel(item.title)
        t.setStyleSheet("font-size:18px; font-weight:700; color:#111827;")
        sub = QtWidgets.QLabel(f"{item.app_id} · v{item.version}")
        sub.setStyleSheet("color:#6B7280; font-size:12px;")
        titles.addWidget(t)
        titles.addWidget(sub)
        head.addWidget(icon_label)
        head.addLayout(titles, 1)
        root.addLayout(head)

        pricing = item.resolved_pricing_mode()
        kind = item.resolved_app_kind()
        meta_bits = [
            self._tr("收费", "Paid") if pricing == "paid" else self._tr("免费", "Free"),
            self._tr("安装包", "Package") if kind == "package" else self._tr("网页", "Web"),
            self._tr(f"安装 {int(item.install_count or 0)} 次", f"{int(item.install_count or 0)} installs"),
        ]
        if pricing == "paid":
            meta_bits.append(
                self._tr(f"付费人数 {int(item.paid_user_count or 0)}", f"{int(item.paid_user_count or 0)} paid users")
            )
        if item.category:
            meta_bits.insert(0, item.category)
        meta = QtWidgets.QLabel(" · ".join(meta_bits))
        meta.setStyleSheet("color:#6B7280; font-size:12px;")
        root.addWidget(meta)

        desc = QtWidgets.QLabel(item.description or self._tr("暂无描述", "No description"))
        desc.setWordWrap(True)
        desc.setStyleSheet("color:#111827; font-size:13px;")
        desc.setAlignment(QtCore.Qt.AlignmentFlag.AlignTop | QtCore.Qt.AlignmentFlag.AlignLeft)
        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        wrap = QtWidgets.QWidget()
        wl = QtWidgets.QVBoxLayout(wrap)
        wl.setContentsMargins(0, 0, 0, 0)
        wl.setSpacing(10)
        wl.addWidget(desc)
        if item.releases:
            rel_title = QtWidgets.QLabel(self._tr("更新记录", "Release notes"))
            rel_title.setStyleSheet("font-weight:700; color:#111827; font-size:13px; margin-top:4px;")
            wl.addWidget(rel_title)
            english = not self._lang_zh
            for rel in item.releases[:12]:
                ver = str(rel.get("version") or "").strip()
                note = item.release_note(english=english, version=ver)
                # 详情弹窗不展示下载/入口网址，避免干扰阅读
                note = re.sub(r"https?://\S+", "", note or "").strip()
                note = re.sub(r"[ \t]{2,}", " ", note)
                published = str(rel.get("published_at") or "").strip()
                head_bits = [f"v{ver}"] if ver else []
                if published:
                    head_bits.append(published[:10] if len(published) >= 10 else published)
                block = QtWidgets.QLabel(
                    f"<b>{html.escape(' · '.join(head_bits) or '—')}</b><br/>"
                    f"{html.escape(note or self._tr('（无说明）', '(No notes)'))}"
                )
                block.setWordWrap(True)
                block.setTextFormat(QtCore.Qt.TextFormat.RichText)
                block.setStyleSheet(
                    "color:#111827; font-size:12px; padding:8px 10px; background:#F9FAFB;"
                    "border:1px solid #E5E7EB; border-radius:8px;"
                )
                wl.addWidget(block)
        wl.addStretch(1)
        scroll.setWidget(wrap)
        root.addWidget(scroll, 1)

        btns = QtWidgets.QHBoxLayout()
        close_btn = QtWidgets.QPushButton(self._tr("关闭", "Close"))
        close_btn.setObjectName(BTN_GHOST)
        close_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        close_btn.clicked.connect(dlg.reject)
        btns.addWidget(close_btn)
        btns.addStretch(1)
        if pricing == "paid" and item.specs:
            buy = QtWidgets.QPushButton(self._tr("购买套餐", "Buy plan"))
            buy.setObjectName(BTN_PRIMARY)
            buy.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            buy.clicked.connect(lambda: (dlg.accept(), self._on_store_buy_clicked(item.app_id)))
            btns.addWidget(buy)
        pending = self._pending_gifts_for_app(item.app_id)
        if pending:
            claim = QtWidgets.QPushButton(self._tr("领取礼包", "Claim gift"))
            claim.setObjectName(BTN_PRIMARY)
            claim.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            claim.clicked.connect(lambda: (dlg.accept(), self._claim_gift_for_app(item.app_id)))
            btns.addWidget(claim)
        installed = self._find_app(item.app_id) is not None
        if installed:
            open_btn = QtWidgets.QPushButton(self._tr("打开", "Open"))
            open_btn.setObjectName(BTN_PRIMARY)
            open_btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            open_btn.clicked.connect(lambda: (dlg.accept(), self._open_installed_store_app(item.app_id)))
            un = QtWidgets.QPushButton(self._tr("卸载", "Uninstall"))
            un.setObjectName(BTN_DANGER_OUTLINE)
            un.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            un.clicked.connect(lambda: (dlg.accept(), self._on_store_uninstall_clicked(item.app_id)))
            btns.addWidget(un)
            btns.addWidget(open_btn)
        else:
            inst = QtWidgets.QPushButton(
                self._tr("添加 / 安装", "Add / Install") if kind == "web" else self._tr("安装", "Install")
            )
            inst.setObjectName(BTN_PRIMARY)
            inst.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
            inst.clicked.connect(lambda: (dlg.accept(), self._on_store_install_clicked(item.app_id)))
            btns.addWidget(inst)
        root.addLayout(btns)
        dlg.exec()

    def _report_store_install_event(self, item: StoreAppIndexItem) -> None:
        if not callable(self._api_request_fn):
            return
        payload: Dict[str, Any] = {"version": item.version}
        try:
            ctx = self._context_fn() or {}
            fp = str(ctx.get("device_fingerprint") or "").strip()
            if fp:
                payload["device_fingerprint"] = fp
        except Exception:
            fp = ""
        token = str(self._access_token_fn() or "")
        if not token and not payload.get("device_fingerprint"):
            return
        try:
            self._api_request_fn(
                "POST",
                f"/store/apps/{item.app_id}/install-event",
                payload,
                token or None,
                timeout=12,
            )
        except Exception:
            # 上报失败不阻断安装
            return

    def _default_store_manifest_url(self) -> str:
        if self._store_source_url:
            return str(self._store_source_url)
        try:
            ctx = self._context_fn() or {}
            base = str(ctx.get("backend_base_url") or "").strip().rstrip("/")
            if base:
                return f"{base}/store/manifest"
        except Exception:
            pass
        return ""

    def _maybe_auto_sync_store(self) -> None:
        if self._store_auto_synced or self._store_syncing:
            return
        self._store_auto_synced = True
        url = self._default_store_manifest_url()
        if not url:
            if hasattr(self, "_store_sync_hint"):
                self._store_sync_hint.setText(
                    self._tr("未配置 API 基址，请手动同步商店", "No API base; sync store manually")
                )
            return
        if hasattr(self, "_store_sync_hint"):
            self._store_sync_hint.setText(self._tr("正在同步商店…", "Syncing store…"))
        ok, msg = self._apply_store_manifest_from_url(url, quiet=True)
        if hasattr(self, "_store_sync_hint"):
            self._store_sync_hint.setText(msg if not ok else self._tr("商店已同步", "Store synced"))

    def _apply_store_manifest_from_url(self, source_url: str, *, quiet: bool = False) -> tuple[bool, str]:
        source_url = str(source_url or "").strip()
        if not source_url:
            return False, self._tr("缺少商店索引 URL", "Missing store index URL")
        if self._store_syncing:
            return False, self._tr("同步进行中", "Sync in progress")
        self._store_syncing = True
        try:
            try:
                with urlopen_verified(source_url, timeout=15) as resp:
                    payload = resp.read().decode("utf-8")
                raw = json.loads(payload)
            except (urllib.error.URLError, TimeoutError, ValueError, OSError) as e:
                msg = self._tr(f"同步失败（已保留缓存）：{e}", f"Sync failed (cache kept): {e}")
                if not quiet:
                    QtWidgets.QMessageBox.warning(self, self._tr("同步失败", "Sync failed"), msg)
                return False, msg
            if isinstance(raw, dict) and isinstance(raw.get("data"), dict):
                raw = raw.get("data")
            if not isinstance(raw, dict) or not isinstance(raw.get("apps"), list):
                msg = self._tr("索引格式错误，缺少 apps 列表。", "Invalid index format: missing apps list.")
                if not quiet:
                    QtWidgets.QMessageBox.warning(self, self._tr("同步失败", "Sync failed"), msg)
                return False, msg
            out: List[StoreAppIndexItem] = []
            for it in raw.get("apps", []):
                if isinstance(it, dict):
                    rec = StoreAppIndexItem.from_json(it)
                    if rec:
                        out.append(rec)
            self._store_source_url = source_url
            self._store_cache = out
            self._save_store_cache()
            allow_n = 0
            if isinstance(raw.get("allowlist"), dict):
                allow_n = self._apply_remote_allowlist(raw.get("allowlist"))
            self._rebuild_store_category_bar()
            self._refresh_store_section()
            self._refresh_detail_panel()
            spec_apps = sum(1 for a in out if a.specs)
            msg = self._tr(
                f"已同步 {len(out)} 个应用（{spec_apps} 个可购卡密）；白名单 {allow_n} 条。",
                f"Synced {len(out)} apps ({spec_apps} with cards); allowlist {allow_n}.",
            )
            if not quiet:
                QtWidgets.QMessageBox.information(self, self._tr("同步完成", "Synced"), msg)
            self._refresh_gift_entitlements(quiet=True)
            return True, msg
        finally:
            self._store_syncing = False

    def _show_store_plaza(self) -> None:
        if hasattr(self, "_main_stack"):
            self._main_stack.setCurrentIndex(1)
        self._remember_main_stack(1)
        self._rebuild_store_category_bar()
        self._refresh_store_section()
        if not self._store_auto_synced:
            self._maybe_auto_sync_store()
        elif not self._store_cache:
            QtCore.QTimer.singleShot(0, lambda: self._apply_store_manifest_from_url(self._default_store_manifest_url(), quiet=True))

    @staticmethod
    def _clear_scroll_area_fill(
        scroll: QtWidgets.QScrollArea,
        host: QtWidgets.QWidget,
        *,
        fill: str = "#FFFFFF",
    ) -> None:
        """用 palette 铺底，禁止对 host/viewport 写 setStyleSheet。

        Qt 规则：父控件一旦 setStyleSheet，子控件会丢掉应用级 app.qss，
        表现为商店 primaryBtn 变浅描边、热门 #appsHotRow 灰底不生效。
        """
        color = QtGui.QColor(fill)
        for w in (scroll, scroll.viewport(), host):
            # 清掉可能残留的局部 stylesheet，恢复 app.qss 继承
            w.setStyleSheet("")
            w.setAutoFillBackground(True)
            w.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, False)
            pal = w.palette()
            pal.setColor(QtGui.QPalette.ColorRole.Window, color)
            pal.setColor(QtGui.QPalette.ColorRole.Base, color)
            w.setPalette(pal)

    def _show_browser_page(self) -> None:
        if hasattr(self, "_main_stack"):
            self._main_stack.setCurrentIndex(0)
        self._remember_main_stack(0)

    def _is_store_plaza_visible(self) -> bool:
        return bool(hasattr(self, "_main_stack") and self._main_stack.currentIndex() == 1)

    def _hot_store_items(self, limit: int = 6) -> List[StoreAppIndexItem]:
        installed = {str(a.app_id or "").strip().lower() for a in self._apps}
        items = [
            it
            for it in self._store_cache
            if str(it.app_id or "").strip().lower() not in installed
        ]
        items.sort(key=lambda a: (-int(a.install_count or 0), str(a.title or "").lower()))
        return items[:limit]

    def _clear_hot_list(self) -> None:
        if not hasattr(self, "_hot_lay"):
            return
        while self._hot_lay.count():
            item = self._hot_lay.takeAt(0)
            w = item.widget()
            if w is not None:
                w.deleteLater()

    def _make_hot_app_row(self, item: StoreAppIndexItem) -> QtWidgets.QFrame:
        row = _ClickableFrame()
        row.setObjectName(APPS_HOT_ROW)
        row.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        row.setAttribute(QtCore.Qt.WidgetAttribute.WA_StyledBackground, True)
        row.setAutoFillBackground(False)
        row.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        lay = QtWidgets.QHBoxLayout(row)
        lay.setContentsMargins(8, 6, 8, 6)
        lay.setSpacing(8)

        icon_label = QtWidgets.QLabel()
        icon_label.setFixedSize(28, 28)
        icon_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        local_icon = ""
        if item.icon_url:
            local_icon = self._icons_cache_path(item.app_id, item.icon_url)
            if not (local_icon and os.path.isfile(local_icon)):
                local_icon = self._download_icon_to_cache(item.app_id, item.icon_url)
        icon_label.setPixmap(
            self._pixmap_for_icon_path(local_icon, QtWidgets.QStyle.StandardPixmap.SP_ComputerIcon, 22)
        )

        mid = QtWidgets.QVBoxLayout()
        mid.setContentsMargins(0, 0, 0, 0)
        mid.setSpacing(0)
        title = QtWidgets.QLabel(item.title)
        title.setObjectName(APPS_HOT_TITLE)
        fm = QtGui.QFontMetrics(title.font())
        title.setText(fm.elidedText(item.title, QtCore.Qt.TextElideMode.ElideRight, 110))
        title.setToolTip(item.title)
        sub = QtWidgets.QLabel(
            self._tr(f"安装 {int(item.install_count or 0)}", f"{int(item.install_count or 0)} installs")
        )
        sub.setObjectName(APPS_HOT_SUB)
        mid.addWidget(title)
        mid.addWidget(sub)

        btn = QtWidgets.QToolButton()
        btn.setObjectName(BTN_PRIMARY)
        btn.setText(self._tr("安装", "Install"))
        btn.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn.setAutoRaise(False)
        btn.clicked.connect(lambda _=False, aid=item.app_id: self._on_store_install_clicked(aid))
        lay.addWidget(icon_label, 0)
        lay.addLayout(mid, 1)
        lay.addWidget(btn, 0)
        row.clicked.connect(lambda aid=item.app_id: self._open_store_app_detail(aid))
        return row

    def _refresh_hot_apps_section(self) -> None:
        if not hasattr(self, "_hot_lay"):
            return
        self._clear_hot_list()
        items = self._hot_store_items(6)
        if not items:
            self._hot_empty = QtWidgets.QLabel(
                self._tr("同步后显示热门", "Sync to see hot apps")
                if not self._store_cache
                else self._tr("暂无未安装热门", "No uninstalled hot apps")
            )
            self._hot_empty.setObjectName("storeCardDesc")
            self._hot_empty.setWordWrap(True)
            self._hot_lay.addWidget(self._hot_empty)
            self._hot_lay.addStretch(1)
            return
        for it in items:
            self._hot_lay.addWidget(self._make_hot_app_row(it))
        self._hot_lay.addStretch(1)

    def _make_store_item_widget(self, item: StoreAppIndexItem) -> QtWidgets.QWidget:
        return self._make_store_app_card(item)

    @QtCore.Slot()
    def _refresh_store_section(self) -> None:
        if not hasattr(self, "_store_grid"):
            return
        self._clear_store_grid()
        items = self._store_filtered_items()
        if not items:
            empty = QtWidgets.QLabel(
                self._tr(
                    "暂无商店应用。进入本页会自动同步，也可点「…」→ 同步商店。",
                    "No store apps. Auto-sync on enter, or use ⋯ → Sync store.",
                )
            )
            empty.setObjectName("storeCardDesc")
            empty.setWordWrap(True)
            self._store_grid.addWidget(empty, 0, 0, 1, 2)
            return
        cols = 3 if self.width() > 1100 else 2
        for idx, it in enumerate(items):
            r, c = divmod(idx, cols)
            self._store_grid.addWidget(self._make_store_app_card(it), r, c)
        self._store_grid.setRowStretch((len(items) + cols - 1) // cols, 1)
        self._refresh_hot_apps_section()

    @QtCore.Slot(str)
    def _on_store_install_clicked(self, app_id: str) -> None:
        if not self._install_store_item_by_id(app_id):
            QtWidgets.QMessageBox.warning(self, self._tr("安装失败", "Install failed"), self._tr("未找到商店应用。", "Store app not found."))

    @QtCore.Slot(str)
    def _on_store_uninstall_clicked(self, app_id: str) -> None:
        app = self._find_app(app_id)
        if not app:
            return
        ans = QtWidgets.QMessageBox.question(
            self,
            self._tr("确认卸载", "Confirm uninstall"),
            self._tr(f"确定卸载应用：{app.title_zh}？", f"Uninstall app: {app.title_en}?"),
        )
        if ans != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        if not self._uninstall_app_by_id(app_id):
            QtWidgets.QMessageBox.warning(self, self._tr("卸载失败", "Uninstall failed"), self._tr("应用不存在或不可卸载。", "App does not exist or cannot be uninstalled."))

    # ---- 卡密购买（商店应用规格商品） ----

    def _specs_for_app_id(self, app_id: str) -> List[Dict[str, Any]]:
        """规格来自最近一次「同步商店」缓存（web_store_cache.json）。"""
        aid = str(app_id or "").strip().lower()
        for it in self._store_cache:
            if str(it.app_id or "").strip().lower() == aid:
                return list(it.specs or [])
        return []

    def _store_item_for_app_id(self, app_id: str) -> Optional[StoreAppIndexItem]:
        aid = str(app_id or "").strip().lower()
        for it in self._store_cache:
            if str(it.app_id or "").strip().lower() == aid:
                return it
        return None

    def _card_api(self, method: str, path: str, payload: Optional[Dict[str, Any]] = None, timeout: int = 20) -> Dict[str, Any]:
        if not callable(self._api_request_fn):
            raise RuntimeError(self._tr("当前构建未接入后端接口。", "Backend API is not wired in this build."))
        token = str(self._access_token_fn() or "")
        if not token:
            raise RuntimeError(self._tr("请先在「账户」登录后再购买卡密。", "Please sign in first."))
        try:
            return self._api_request_fn(method, path, payload, token, timeout=timeout)
        except Exception as e:
            msg = str(e)
            # 宿主已做 AUTH_006 自动 refresh；仍失败则提示重新登录
            if "AUTH_006" in msg:
                raise RuntimeError(
                    self._tr(
                        "登录已过期，请到「账户」重新登录后再购买。",
                        "Session expired; sign in again under Account, then retry.",
                    )
                ) from e
            raise

    # ---- 营销礼包领取 ----

    def _refresh_gift_entitlements(self, *, quiet: bool = True) -> None:
        token = str(self._access_token_fn() or "")
        if not token or not callable(self._api_request_fn):
            self._gift_entitlements = []
            return
        try:
            res = self._card_api("GET", "/store/gift-entitlements?status=pending", None, timeout=15)
            data = res.get("data") if isinstance(res, dict) else None
            items = (data or {}).get("entitlements") if isinstance(data, dict) else None
            if items is None and isinstance(res, dict):
                items = res.get("entitlements")
            self._gift_entitlements = [x for x in (items or []) if isinstance(x, dict)]
        except Exception:
            if not quiet:
                raise
            # 保持旧缓存，避免网络抖动清掉领取按钮
            return
        if hasattr(self, "_store_grid"):
            self._refresh_store_section()
        self._refresh_detail_panel()

    def present_gift_entitlements(self, entitlements: Optional[List[Dict[str, Any]]] = None) -> None:
        """激活成功后由宿主调用：提示赠品并刷新待领取列表。"""
        ents = [x for x in (entitlements or []) if isinstance(x, dict)]
        if ents:
            lines = []
            for e in ents:
                title = str(e.get("app_title") or e.get("app_id") or "")
                spec = str(e.get("spec_name") or e.get("spec_id") or "")
                lines.append(f"· {title} / {spec}")
            QtWidgets.QMessageBox.information(
                self,
                self._tr("礼包已到账", "Gift pack granted"),
                self._tr(
                    "已获得以下领取权，请在应用商店点「领取」：\n" + "\n".join(lines),
                    "You can claim these in the App Store:\n" + "\n".join(lines),
                ),
            )
        self._refresh_gift_entitlements(quiet=True)

    def _pending_gifts_for_app(self, app_id: str) -> List[Dict[str, Any]]:
        aid = str(app_id or "").strip().lower()
        return [
            e
            for e in self._gift_entitlements
            if str(e.get("app_id") or "").strip().lower() == aid and str(e.get("status") or "") == "pending"
        ]

    @QtCore.Slot()
    def _claim_gift_for_selected_app(self) -> None:
        app = self._current_app()
        if app:
            self._claim_gift_for_app(app.app_id)

    def _claim_gift_for_app(self, app_id: str) -> None:
        pending = self._pending_gifts_for_app(app_id)
        if not pending:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("无可领取项", "Nothing to claim"),
                self._tr("该应用暂无待领取礼包。", "No pending gift for this app."),
            )
            return
        ent = pending[0]
        if len(pending) > 1:
            labels = [
                f"{e.get('spec_name') or e.get('spec_id')}（{e.get('pack_title') or e.get('pack_id') or ''}）"
                for e in pending
            ]
            choice, ok = QtWidgets.QInputDialog.getItem(
                self,
                self._tr("选择领取规格", "Choose SKU to claim"),
                self._tr("待领取规格", "Pending SKUs"),
                labels,
                0,
                False,
            )
            if not ok:
                return
            ent = pending[labels.index(choice)]
        self._do_claim_gift_entitlement(ent)

    def _do_claim_gift_entitlement(self, ent: Dict[str, Any]) -> None:
        eid = str(ent.get("id") or "").strip()
        if not eid:
            return
        try:
            res = self._card_api("POST", f"/store/gift-entitlements/{eid}/claim", {}, timeout=30)
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._tr("领取失败", "Claim failed"), str(e))
            return
        data = res.get("data") if isinstance(res, dict) else None
        if not isinstance(data, dict):
            data = res if isinstance(res, dict) else {}
        card_key = str(data.get("card_key") or "")
        app_id = str(data.get("app_id") or ent.get("app_id") or "")
        spec = {
            "spec_id": data.get("spec_id") or ent.get("spec_id"),
            "name": data.get("spec_name") or ent.get("spec_name") or "",
        }
        self._refresh_gift_entitlements(quiet=True)
        if card_key:
            self._show_card_result_dialog(app_id, spec, card_key)
        else:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("领取成功", "Claimed"),
                self._tr("已领取，请到「购买记录」查看。", "Claimed. Check Purchase history."),
            )

    def activate_gift_pack_card(self, card_key: str) -> Dict[str, Any]:
        """激活独立礼包卡（不授予桌面 license）。"""
        res = self._card_api("POST", "/store/gift-packs/activate", {"card_key": card_key}, timeout=30)
        data = res.get("data") if isinstance(res, dict) else None
        if not isinstance(data, dict):
            data = {}
        ents = data.get("entitlements") if isinstance(data.get("entitlements"), list) else []
        self.present_gift_entitlements(ents)
        return data

    @QtCore.Slot()
    def _prompt_activate_gift_pack_card(self) -> None:
        """商店广场 / ⋯ 菜单：输入礼包卡并激活。"""
        token = str(self._access_token_fn() or "")
        if not token:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("请先登录", "Sign in required"),
                self._tr(
                    "请先在「账户」登录后再激活礼包卡。",
                    "Please sign in under Account before activating a gift card.",
                ),
            )
            return
        text, ok = QtWidgets.QInputDialog.getText(
            self,
            self._tr("激活礼包", "Activate gift pack"),
            self._tr("请输入 16 位礼包卡密：", "Enter the 16-character gift card key:"),
            QtWidgets.QLineEdit.EchoMode.Normal,
            "",
        )
        if not ok:
            return
        ck = "".join(ch for ch in str(text or "").upper() if ch.isalnum())
        if len(ck) < 8:
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("卡密无效", "Invalid card"),
                self._tr("请输入有效的礼包卡密。", "Please enter a valid gift card key."),
            )
            return
        try:
            self.activate_gift_pack_card(ck)
        except Exception as e:
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("激活失败", "Activation failed"),
                str(e),
            )

    @QtCore.Slot(str)
    def _on_store_buy_clicked(self, app_id: str) -> None:
        self._start_card_purchase(app_id)

    @QtCore.Slot()
    def _buy_card_for_selected_app(self) -> None:
        app = self._current_app()
        if app:
            self._start_card_purchase(app.app_id)

    def _start_card_purchase(self, app_id: str) -> None:
        specs = self._specs_for_app_id(app_id)
        if not specs:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("暂无卡密商品", "No card products"),
                self._tr(
                    "该应用未配置卡密规格，或商店缓存过期，请先点「同步商店」。",
                    "This app has no card specs, or the store cache is stale — sync the store first.",
                ),
            )
            return
        picked = self._ask_spec_and_channel(app_id, specs)
        if not picked:
            return
        spec, channel = picked
        order_id = self._create_card_order(app_id, str(spec.get("spec_id") or ""), channel)
        if not order_id:
            return
        card_key = self._show_card_pay_dialog(order_id, spec, channel)
        if card_key:
            self._show_card_result_dialog(app_id, spec, card_key)

    def _ask_spec_and_channel(self, app_id: str, specs: List[Dict[str, Any]]) -> Optional[tuple[Dict[str, Any], str]]:
        """时长 Tab + 版本卡 + 功能对比；确认层选支付渠道。

        无矩阵目录的旧扁平 specs（仅 name/price）也会合成「每规格=一时长 × 标准版」，
        避免仍走旧 Radio 列表。完整矩阵需后台下发 durations/editions（同步商店后生效）。
        """
        item = self._store_item_for_app_id(app_id)
        title = item.title if item else app_id
        durations = list((item.durations if item else None) or [])
        editions = list((item.editions if item else None) or [])
        features = list((item.features if item else None) or [])

        # 工作副本：为匹配格子补齐 duration_id / edition_id
        work_specs: List[Dict[str, Any]] = []
        for s in specs:
            row = dict(s)
            did = str(row.get("duration_id") or "").strip()
            eid = str(row.get("edition_id") or "").strip()
            if not did and not eid:
                # 旧扁平：每条规格自成「时长」格，版本固定 standard
                sid = str(row.get("spec_id") or "").strip()
                row["duration_id"] = sid or f"d{len(work_specs)+1}"
                row["edition_id"] = "standard"
            else:
                row["duration_id"] = did or "_all"
                row["edition_id"] = eid or "standard"
            work_specs.append(row)
        specs = work_specs

        if not durations:
            seen_d: Dict[str, str] = {}
            for s in specs:
                did = str(s.get("duration_id") or "")
                if did and did not in seen_d:
                    seen_d[did] = str(s.get("name") or did)
            durations = [
                {"duration_id": k, "name": v or k, "days": 0} for k, v in list(seen_d.items())[:4]
            ]
        if not editions:
            seen_e: Dict[str, str] = {}
            for s in specs:
                eid = str(s.get("edition_id") or "")
                if eid and eid not in seen_e:
                    nm = str(s.get("name") or eid)
                    # 矩阵格子名常为「时长·版本」；纯扁平时 edition=standard 用固定文案
                    if eid == "standard" and not any(str(x.get("edition_id") or "") not in ("", "standard") for x in specs):
                        seen_e[eid] = self._tr("标准版", "Standard")
                    else:
                        seen_e[eid] = (nm.split("·")[-1].strip() if "·" in nm else nm) or eid
            editions = [
                {"edition_id": k, "name": v, "feature_values": {}} for k, v in list(seen_e.items())[:3]
            ]

        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._tr("购买卡密", "Buy card key"))
        dlg.setMinimumSize(560, 520)
        root = QtWidgets.QVBoxLayout(dlg)
        root.setSpacing(12)
        head = QtWidgets.QLabel(self._tr(f"续费 / 购买 — {title}", f"Renew / Buy — {title}"))
        head.setStyleSheet("font-weight:700; color:#111827; font-size:15px;")
        root.addWidget(head)

        # ---- 时长 Tab ----
        tab_bar = QtWidgets.QTabBar()
        tab_bar.setExpanding(False)
        tab_bar.setDrawBase(False)
        tab_bar.setStyleSheet(
            "QTabBar::tab { background:#F3F4F6; color:#374151; border:1px solid #E5E7EB; "
            "border-bottom:none; border-top-left-radius:8px; border-top-right-radius:8px; "
            "padding:8px 16px; margin-right:4px; }"
            "QTabBar::tab:selected { background:#FFFFFF; color:#2563EB; font-weight:600; "
            "border-color:#2563EB; }"
        )
        for d in durations[:4]:
            tab_bar.addTab(str(d.get("name") or d.get("duration_id") or ""))
        root.addWidget(tab_bar)

        scroll = QtWidgets.QScrollArea()
        scroll.setWidgetResizable(True)
        scroll.setFrameShape(QtWidgets.QFrame.Shape.NoFrame)
        scroll_body = QtWidgets.QWidget()
        scroll_lay = QtWidgets.QVBoxLayout(scroll_body)
        scroll_lay.setContentsMargins(0, 4, 0, 4)
        scroll_lay.setSpacing(10)
        cards_host = QtWidgets.QWidget()
        cards_lay = QtWidgets.QHBoxLayout(cards_host)
        cards_lay.setContentsMargins(0, 0, 0, 0)
        cards_lay.setSpacing(12)
        scroll_lay.addWidget(cards_host)

        compare_title = QtWidgets.QLabel(self._tr("比较所有功能", "Compare all features"))
        compare_title.setStyleSheet("font-weight:600; color:#111827; font-size:13px;")
        scroll_lay.addWidget(compare_title)
        compare_table = QtWidgets.QTableWidget(0, max(1, len(editions[:3]) + 1))
        compare_table.setHorizontalHeaderLabels(
            [self._tr("功能", "Feature")] + [str(e.get("name") or "") for e in editions[:3]]
        )
        compare_table.horizontalHeader().setStretchLastSection(True)
        compare_table.verticalHeader().setVisible(False)
        compare_table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        compare_table.setSelectionMode(QtWidgets.QAbstractItemView.SelectionMode.NoSelection)
        compare_table.setMinimumHeight(120)
        compare_table.setMaximumHeight(220)
        scroll_lay.addWidget(compare_table)
        scroll_lay.addStretch(1)
        scroll.setWidget(scroll_body)
        root.addWidget(scroll, 1)

        result: Dict[str, Any] = {"spec": None}

        def _days_for(duration_id: str) -> int:
            for d in durations:
                if str(d.get("duration_id") or "") == duration_id:
                    try:
                        return int(d.get("days") or 0)
                    except (TypeError, ValueError):
                        return 0
            return 0

        def _spec_for(duration_id: str, edition_id: str) -> Optional[Dict[str, Any]]:
            for s in specs:
                sd = str(s.get("duration_id") or "").strip()
                se = str(s.get("edition_id") or "").strip()
                if sd == duration_id and se == edition_id:
                    return s
            if len(specs) == 1:
                return specs[0]
            return None

        def _fmt_fen(fen: int) -> str:
            return f"¥{fen / 100:.2f}"

        def _rebuild_compare() -> None:
            compare_table.clearContents()
            n_ed = len(editions[:3])
            compare_table.setColumnCount(n_ed + 1)
            compare_table.setHorizontalHeaderLabels(
                [self._tr("功能", "Feature")] + [str(e.get("name") or "") for e in editions[:3]]
            )
            rows = features[:9] if features else []
            compare_table.setRowCount(len(rows))
            for r_i, feat in enumerate(rows):
                fid = str(feat.get("feature_id") or "")
                label = str(feat.get("label") or fid)
                cat = str(feat.get("category") or "").strip()
                cell = f"{cat} · {label}" if cat else label
                compare_table.setItem(r_i, 0, QtWidgets.QTableWidgetItem(cell))
                for c_i, ed in enumerate(editions[:3]):
                    fvs = ed.get("feature_values") if isinstance(ed.get("feature_values"), dict) else {}
                    val = fvs.get(fid)
                    if isinstance(val, bool):
                        text = "✓" if val else "—"
                    elif val is None or val == "":
                        text = "—"
                    else:
                        text = str(val)
                    it = QtWidgets.QTableWidgetItem(text)
                    it.setTextAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
                    compare_table.setItem(r_i, c_i + 1, it)
            compare_table.resizeColumnsToContents()
            compare_title.setVisible(bool(rows))
            compare_table.setVisible(bool(rows))

        def _clear_cards() -> None:
            while cards_lay.count():
                w = cards_lay.takeAt(0).widget()
                if w is not None:
                    w.deleteLater()

        def _pick_channel() -> Optional[str]:
            ch_dlg = QtWidgets.QDialog(dlg)
            ch_dlg.setWindowTitle(self._tr("选择支付方式", "Choose payment"))
            ch_dlg.setMinimumWidth(320)
            v = QtWidgets.QVBoxLayout(ch_dlg)
            v.addWidget(QtWidgets.QLabel(self._tr("请选择支付渠道后继续", "Pick a channel to continue")))
            combo = QtWidgets.QComboBox()
            combo.addItem(self._tr("支付宝", "Alipay"), "alipay")
            combo.addItem(self._tr("微信支付", "WeChat Pay"), "wechat")
            v.addWidget(combo)
            bb = QtWidgets.QDialogButtonBox(
                QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
            )
            bb.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText(self._tr("去支付", "Pay"))
            bb.accepted.connect(ch_dlg.accept)
            bb.rejected.connect(ch_dlg.reject)
            v.addWidget(bb)
            if ch_dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
                return None
            return str(combo.currentData() or "alipay")

        def _on_buy(spec: Dict[str, Any]) -> None:
            if not bool(spec.get("in_stock", True)):
                QtWidgets.QMessageBox.information(
                    dlg,
                    self._tr("暂时缺货", "Out of stock"),
                    self._tr("该规格暂时缺货，请稍后再试或换其他版本。", "This SKU is out of stock."),
                )
                return
            channel = _pick_channel()
            if not channel:
                return
            result["spec"] = spec
            result["channel"] = channel
            dlg.accept()

        def _rebuild_cards() -> None:
            _clear_cards()
            idx = tab_bar.currentIndex()
            if idx < 0 or idx >= len(durations):
                return
            dur = durations[idx]
            did = str(dur.get("duration_id") or "")
            days = _days_for(did)
            any_card = False
            for ed in editions[:3]:
                eid = str(ed.get("edition_id") or "")
                spec = _spec_for(did, eid)
                if not spec:
                    continue
                any_card = True
                price = int(spec.get("price_fen") or 0)
                list_p = int(spec.get("list_price_fen") or 0)
                ppd = int(spec.get("price_per_day_fen") or 0)
                if ppd <= 0 and days > 0 and price > 0:
                    ppd = max(1, (price + days - 1) // days)
                in_stock = bool(spec.get("in_stock", True))
                save_pct = 0
                if list_p > price > 0:
                    save_pct = int(round((list_p - price) * 100 / list_p))

                card = QtWidgets.QFrame()
                card.setObjectName("skuEditionCard")
                card.setStyleSheet(
                    "QFrame#skuEditionCard { background:#FFFFFF; border:1px solid #E5E7EB; "
                    "border-radius:12px; }"
                )
                card.setMinimumWidth(150)
                cv = QtWidgets.QVBoxLayout(card)
                cv.setContentsMargins(14, 14, 14, 14)
                cv.setSpacing(6)
                # 仅一版时优先展示规格名（旧扁平合成）；多版本时展示版本名
                card_title = (
                    str(spec.get("name") or ed.get("name") or "")
                    if len(editions) <= 1
                    else str(ed.get("name") or spec.get("name") or "")
                )
                name_lb = QtWidgets.QLabel(card_title)
                name_lb.setStyleSheet("font-weight:700; color:#111827; font-size:14px;")
                cv.addWidget(name_lb)
                if ppd > 0 and days > 0:
                    day_lb = QtWidgets.QLabel(self._tr(f"{_fmt_fen(ppd)} / 天", f"{_fmt_fen(ppd)} / day"))
                    day_lb.setStyleSheet("color:#6B7280; font-size:12px;")
                    cv.addWidget(day_lb)
                price_row = QtWidgets.QHBoxLayout()
                cur = QtWidgets.QLabel(_fmt_fen(price))
                cur.setStyleSheet("font-weight:700; color:#2563EB; font-size:18px;")
                price_row.addWidget(cur)
                if list_p > price:
                    old = QtWidgets.QLabel(_fmt_fen(list_p))
                    old.setStyleSheet("color:#9CA3AF; font-size:12px; text-decoration:line-through;")
                    price_row.addWidget(old)
                if save_pct > 0:
                    badge = QtWidgets.QLabel(self._tr(f"省 {save_pct}%", f"Save {save_pct}%"))
                    badge.setStyleSheet(
                        "background:#EFF6FF; color:#2563EB; border-radius:6px; "
                        "padding:2px 6px; font-size:11px; font-weight:600;"
                    )
                    price_row.addWidget(badge)
                price_row.addStretch(1)
                cv.addLayout(price_row)
                if not in_stock:
                    oos = QtWidgets.QLabel(self._tr("暂时缺货", "Out of stock"))
                    oos.setStyleSheet("color:#DC2626; font-size:12px;")
                    cv.addWidget(oos)
                btn_buy = QtWidgets.QPushButton(self._tr("购买", "Buy"))
                btn_buy.setObjectName(BTN_PRIMARY)
                btn_buy.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                btn_buy.setEnabled(in_stock)
                btn_buy.clicked.connect(lambda _=False, sp=spec: _on_buy(sp))
                cv.addWidget(btn_buy)
                btn_cmp = QtWidgets.QToolButton()
                btn_cmp.setText(self._tr("比较", "Compare"))
                btn_cmp.setObjectName(BTN_GHOST)
                btn_cmp.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
                btn_cmp.clicked.connect(lambda _=False: compare_table.setFocus())
                cv.addWidget(btn_cmp, 0, QtCore.Qt.AlignmentFlag.AlignHCenter)
                cv.addStretch(1)
                cards_lay.addWidget(card)
            if not any_card:
                empty = QtWidgets.QLabel(
                    self._tr("该时长暂无可售版本，请切换其他时长。", "No editions for this duration.")
                )
                empty.setStyleSheet("color:#6B7280;")
                cards_lay.addWidget(empty)
            cards_lay.addStretch(1)

        tab_bar.currentChanged.connect(lambda _i: _rebuild_cards())
        _rebuild_compare()
        _rebuild_cards()

        note = QtWidgets.QLabel(
            self._tr(
                "支付成功后卡密立即返回，可一键填入网页应用完成激活。",
                "The card key is returned right after payment and can be filled into the web app.",
            )
        )
        note.setStyleSheet("color:#6B7280; font-size:12px;")
        note.setWordWrap(True)
        root.addWidget(note)
        btn_cancel = QtWidgets.QPushButton(self._tr("取消", "Cancel"))
        btn_cancel.clicked.connect(dlg.reject)
        root.addWidget(btn_cancel, 0, QtCore.Qt.AlignmentFlag.AlignRight)

        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return None
        spec = result.get("spec")
        channel = str(result.get("channel") or "alipay")
        if not isinstance(spec, dict):
            return None
        return spec, channel

    def _ask_spec_and_channel_flat(
        self, app_id: str, specs: List[Dict[str, Any]], title: str
    ) -> Optional[tuple[Dict[str, Any], str]]:
        """无矩阵目录时的兼容选择（旧 ≤3 扁平规格）。"""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._tr("购买卡密", "Buy card key"))
        dlg.setMinimumWidth(420)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.setSpacing(10)
        head = QtWidgets.QLabel(self._tr(f"{title}：请选择规格", f"{title}: choose a spec"))
        head.setStyleSheet("font-weight:700; color:#111827; font-size:14px;")
        lay.addWidget(head)

        group = QtWidgets.QButtonGroup(dlg)
        first_enabled = -1
        for idx, spec in enumerate(specs):
            in_stock = bool(spec.get("in_stock", True))
            price = int(spec.get("price_fen") or 0) / 100
            text = f"{spec.get('name')} — ¥{price:.2f}"
            if spec.get("description"):
                text += f"（{spec.get('description')}）"
            if not in_stock:
                text += self._tr("  [暂时缺货]", "  [out of stock]")
            rb = QtWidgets.QRadioButton(text)
            rb.setEnabled(in_stock)
            group.addButton(rb, idx)
            lay.addWidget(rb)
            if in_stock and first_enabled < 0:
                first_enabled = idx
                rb.setChecked(True)
        if first_enabled < 0:
            lay.addWidget(QtWidgets.QLabel(self._tr("全部规格暂时缺货，请稍后再试。", "All specs are out of stock.")))

        ch_row = QtWidgets.QHBoxLayout()
        ch_row.addWidget(QtWidgets.QLabel(self._tr("支付方式", "Channel")))
        ch_combo = QtWidgets.QComboBox()
        ch_combo.addItem(self._tr("支付宝", "Alipay"), "alipay")
        ch_combo.addItem(self._tr("微信支付", "WeChat Pay"), "wechat")
        ch_row.addWidget(ch_combo, 1)
        lay.addLayout(ch_row)

        note = QtWidgets.QLabel(
            self._tr(
                "支付成功后卡密立即返回，可一键填入网页应用完成激活。",
                "The card key is returned right after payment and can be filled into the web app.",
            )
        )
        note.setStyleSheet("color:#6B7280; font-size:12px;")
        note.setWordWrap(True)
        lay.addWidget(note)

        buttons = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setText(self._tr("去支付", "Pay"))
        buttons.button(QtWidgets.QDialogButtonBox.StandardButton.Ok).setEnabled(first_enabled >= 0)
        buttons.accepted.connect(dlg.accept)
        buttons.rejected.connect(dlg.reject)
        lay.addWidget(buttons)

        if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
            return None
        picked_id = group.checkedId()
        if picked_id < 0:
            return None
        return specs[picked_id], str(ch_combo.currentData() or "alipay")

    @QtCore.Slot()
    def _show_my_card_orders(self) -> None:
        """当前用户卡密购买记录：复制 / 填入网页 / 刷新发放中。"""
        app = self._current_app()
        filter_app_id = app.app_id if app else ""
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._tr("购买记录", "Purchase history"))
        dlg.setMinimumSize(640, 420)
        lay = QtWidgets.QVBoxLayout(dlg)
        tip = QtWidgets.QLabel(
            self._tr(
                "显示本账号的卡密订单。发放中可点刷新；已发卡可复制或填入当前网页应用。",
                "Orders for this account. Refresh while issuing; copy or fill into the current web app when delivered.",
            )
        )
        tip.setStyleSheet("color:#6B7280; font-size:12px;")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        filter_row = QtWidgets.QHBoxLayout()
        only_current = QtWidgets.QCheckBox(self._tr("仅当前应用", "Current app only"))
        only_current.setChecked(bool(filter_app_id))
        only_current.setEnabled(bool(filter_app_id))
        btn_refresh = QtWidgets.QPushButton(self._tr("刷新", "Refresh"))
        filter_row.addWidget(only_current)
        filter_row.addStretch(1)
        filter_row.addWidget(btn_refresh)
        lay.addLayout(filter_row)

        table = QtWidgets.QTableWidget(0, 7)
        table.setHorizontalHeaderLabels(
            [
                self._tr("时间", "Time"),
                self._tr("应用", "App"),
                self._tr("规格", "SKU"),
                self._tr("金额", "Amount"),
                self._tr("状态", "Status"),
                self._tr("卡密", "Card key"),
                self._tr("操作", "Actions"),
            ]
        )
        table.horizontalHeader().setStretchLastSection(True)
        table.verticalHeader().setVisible(False)
        table.setSelectionBehavior(QtWidgets.QAbstractItemView.SelectionBehavior.SelectRows)
        table.setEditTriggers(QtWidgets.QAbstractItemView.EditTrigger.NoEditTriggers)
        lay.addWidget(table, 1)
        status_lb = QtWidgets.QLabel("")
        status_lb.setStyleSheet("color:#6B7280; font-size:12px;")
        lay.addWidget(status_lb)
        close_btn = QtWidgets.QPushButton(self._tr("关闭", "Close"))
        close_btn.clicked.connect(dlg.accept)
        lay.addWidget(close_btn, 0, QtCore.Qt.AlignmentFlag.AlignRight)

        def _status_label(st: str, has_key: bool) -> str:
            if st == "delivered" or (st == "paid" and has_key):
                return self._tr("已发放", "Delivered")
            if st == "paid":
                return self._tr("发放中", "Issuing")
            if st == "created" or st == "pending":
                return self._tr("待支付", "Pending pay")
            if st == "closed" or st == "cancelled":
                return self._tr("已关闭", "Closed")
            return st or "-"

        def _spec_label(row: Dict[str, Any]) -> str:
            dn = str(row.get("duration_name") or "").strip()
            en = str(row.get("edition_name") or "").strip()
            if dn and en:
                return f"{dn}·{en}"
            return str(row.get("spec_name") or row.get("spec_id") or "-")

        def _load() -> None:
            table.setRowCount(0)
            try:
                q_app = filter_app_id if only_current.isChecked() and filter_app_id else ""
                path = "/store/card-orders?page=1&page_size=50"
                if q_app:
                    path += f"&app_id={q_app}"
                res = self._card_api("GET", path, None, timeout=20)
            except Exception as e:
                status_lb.setStyleSheet("color:#DC2626; font-size:12px;")
                status_lb.setText(str(e))
                return
            data = res.get("data") or {}
            orders = data.get("orders") if isinstance(data, dict) else None
            if not isinstance(orders, list):
                orders = []
            status_lb.setStyleSheet("color:#6B7280; font-size:12px;")
            status_lb.setText(self._tr(f"共 {data.get('total', len(orders))} 笔", f"{data.get('total', len(orders))} orders"))
            for row in orders:
                if not isinstance(row, dict):
                    continue
                r = table.rowCount()
                table.insertRow(r)
                created = str(row.get("created_at") or "")[:19].replace("T", " ")
                app_id_row = str(row.get("app_id") or "")
                amount = int(row.get("amount_fen") or 0)
                st = str(row.get("status") or "")
                card_key = str(row.get("card_key") or "")
                table.setItem(r, 0, QtWidgets.QTableWidgetItem(created))
                table.setItem(r, 1, QtWidgets.QTableWidgetItem(app_id_row))
                table.setItem(r, 2, QtWidgets.QTableWidgetItem(_spec_label(row)))
                table.setItem(r, 3, QtWidgets.QTableWidgetItem(f"¥{amount / 100:.2f}"))
                table.setItem(r, 4, QtWidgets.QTableWidgetItem(_status_label(st, bool(card_key))))
                key_item = QtWidgets.QTableWidgetItem(card_key if card_key else (row.get("delivery_message") or "—"))
                table.setItem(r, 5, key_item)

                actions = QtWidgets.QWidget()
                al = QtWidgets.QHBoxLayout(actions)
                al.setContentsMargins(2, 2, 2, 2)
                al.setSpacing(4)
                if card_key:
                    b_copy = QtWidgets.QToolButton()
                    b_copy.setText(self._tr("复制", "Copy"))
                    b_copy.clicked.connect(
                        lambda _=False, k=card_key: (
                            QtWidgets.QApplication.clipboard().setText(k),
                            status_lb.setText(self._tr("已复制卡密", "Copied")),
                        )
                    )
                    al.addWidget(b_copy)
                    b_fill = QtWidgets.QToolButton()
                    b_fill.setText(self._tr("填入网页", "Fill"))
                    spec_snap = {
                        "spec_id": str(row.get("spec_id") or ""),
                        "name": _spec_label(row),
                    }

                    def _do_fill(_=False, aid=app_id_row, k=card_key, sp=spec_snap) -> None:
                        ok, msg = self._fill_card_into_web_app(aid, k, sp)
                        status_lb.setStyleSheet(
                            "color:#16A34A; font-size:12px;" if ok else "color:#DC2626; font-size:12px;"
                        )
                        status_lb.setText(msg)

                    b_fill.clicked.connect(_do_fill)
                    al.addWidget(b_fill)
                elif st == "paid":
                    b_rf = QtWidgets.QToolButton()
                    b_rf.setText(self._tr("刷新", "Refresh"))
                    oid = str(row.get("order_id") or "")

                    def _refresh_one(_=False, order_id=oid) -> None:
                        try:
                            self._card_api("GET", f"/store/card-orders/{order_id}", None, timeout=15)
                        except Exception as ex:
                            status_lb.setStyleSheet("color:#DC2626; font-size:12px;")
                            status_lb.setText(str(ex))
                            return
                        _load()

                    b_rf.clicked.connect(_refresh_one)
                    al.addWidget(b_rf)
                al.addStretch(1)
                table.setCellWidget(r, 6, actions)
            table.resizeColumnsToContents()

        btn_refresh.clicked.connect(_load)
        only_current.toggled.connect(lambda _c: _load())
        _load()
        dlg.exec()

    def _create_card_order(self, app_id: str, spec_id: str, channel: str) -> str:
        try:
            res = self._card_api(
                "POST",
                "/store/card-orders",
                {"app_id": app_id, "spec_id": spec_id, "channel": channel},
                timeout=30,
            )
        except Exception as e:
            QtWidgets.QMessageBox.warning(self, self._tr("下单失败", "Order failed"), str(e))
            return ""
        data = res.get("data") or {}
        order_id = str(data.get("order_id") or "")
        if not order_id:
            QtWidgets.QMessageBox.warning(self, self._tr("下单失败", "Order failed"), self._tr("未返回订单号。", "No order id returned."))
            return ""
        self._pending_card_order = data
        return order_id

    def _show_card_pay_dialog(self, order_id: str, spec: Dict[str, Any], channel: str) -> str:
        """二维码 + 2 秒轮询 + MOCK 一键确认。成功返回卡密，否则空串。"""
        data = dict(getattr(self, "_pending_card_order", {}) or {})
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._tr("扫码支付", "Scan to pay"))
        dlg.resize(360, 440)
        lay = QtWidgets.QVBoxLayout(dlg)
        ch_label = self._tr("支付宝", "Alipay") if channel == "alipay" else self._tr("微信", "WeChat")
        lay.addWidget(QtWidgets.QLabel(self._tr(f"请使用{ch_label}扫描二维码完成支付", f"Scan with {ch_label} to pay")))
        amount = int(data.get("amount_fen") or spec.get("price_fen") or 0)
        lay.addWidget(QtWidgets.QLabel(f"{spec.get('name')}  ¥{amount / 100:.2f}"))
        qr = QtWidgets.QLabel()
        qr.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        qr.setMinimumSize(220, 220)
        b64 = str(data.get("qr_image_base64") or "")
        if b64:
            pm = QtGui.QPixmap()
            pm.loadFromData(base64.b64decode(b64))
            qr.setPixmap(
                pm.scaled(
                    220,
                    220,
                    QtCore.Qt.AspectRatioMode.KeepAspectRatio,
                    QtCore.Qt.TransformationMode.SmoothTransformation,
                )
            )
        else:
            qr.setText(str(data.get("code_url") or order_id))
            qr.setWordWrap(True)
        lay.addWidget(qr)
        status = QtWidgets.QLabel(self._tr("等待支付…", "Waiting for payment…"))
        status.setWordWrap(True)
        lay.addWidget(status)

        row = QtWidgets.QHBoxLayout()
        btn_mock = QtWidgets.QPushButton(self._tr("模拟支付成功", "Mock pay success"))
        btn_mock.setVisible(bool(data.get("mock")))
        btn_close = QtWidgets.QPushButton(self._tr("关闭", "Close"))
        row.addWidget(btn_mock)
        row.addStretch(1)
        row.addWidget(btn_close)
        lay.addLayout(row)

        result = {"card_key": ""}
        timer = QtCore.QTimer(dlg)

        def _apply(payload: Dict[str, Any]) -> bool:
            st = str(payload.get("status") or "")
            ck = str(payload.get("card_key") or "")
            if ck:
                result["card_key"] = ck
                timer.stop()
                status.setText(self._tr("支付成功，卡密已发放。", "Paid. Card key issued."))
                QtCore.QTimer.singleShot(300, dlg.accept)
                return True
            if st == "paid":
                status.setText(
                    str(payload.get("delivery_message") or "")
                    or self._tr("支付成功，卡密发放中…", "Paid; issuing card key…")
                )
            return False

        def _poll() -> None:
            try:
                r = self._card_api("GET", f"/store/card-orders/{order_id}", None, timeout=12)
                _apply(r.get("data") or {})
            except Exception:
                pass

        def _on_mock() -> None:
            try:
                r = self._card_api("POST", f"/store/card-orders/{order_id}/mock-pay", {}, timeout=20)
                _apply(r.get("data") or {})
            except Exception as e:
                status.setText(str(e))

        timer.timeout.connect(_poll)
        timer.start(2000)
        btn_mock.clicked.connect(_on_mock)
        btn_close.clicked.connect(dlg.reject)
        dlg.exec()
        timer.stop()
        if not result["card_key"]:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("订单未完成", "Order not completed"),
                self._tr(
                    f"订单 {order_id} 未拿到卡密。若已完成支付，可稍后在应用详情再次点「购买卡密」查看，或联系客服补发。",
                    f"Order {order_id} has no card key yet. If you already paid, contact support for re-delivery.",
                ),
            )
        return result["card_key"]

    def _show_card_result_dialog(self, app_id: str, spec: Dict[str, Any], card_key: str) -> None:
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._tr("购买成功", "Purchase completed"))
        dlg.setMinimumWidth(420)
        lay = QtWidgets.QVBoxLayout(dlg)
        lay.setSpacing(10)
        head = QtWidgets.QLabel(self._tr(f"已购买：{spec.get('name')}", f"Purchased: {spec.get('name')}"))
        head.setStyleSheet("font-weight:700; color:#16A34A; font-size:14px;")
        lay.addWidget(head)
        key_edit = QtWidgets.QLineEdit(card_key)
        key_edit.setReadOnly(True)
        key_edit.setStyleSheet("font-family:Consolas,monospace; font-size:14px; padding:6px;")
        lay.addWidget(key_edit)
        tip = QtWidgets.QLabel(
            self._tr(
                "请妥善保存卡密。点「填入网页应用」会写入本机绑定，打开该应用时可直接激活/登录。",
                "Keep this card key safe. “Fill into web app” stores it locally for this app's activation.",
            )
        )
        tip.setStyleSheet("color:#6B7280; font-size:12px;")
        tip.setWordWrap(True)
        lay.addWidget(tip)

        row = QtWidgets.QHBoxLayout()
        btn_copy = QtWidgets.QPushButton(self._tr("复制卡密", "Copy"))
        btn_copy.setObjectName(BTN_GHOST)
        btn_copy.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn_fill = QtWidgets.QPushButton(self._tr("填入网页应用", "Fill into web app"))
        btn_fill.setObjectName(BTN_PRIMARY)
        btn_fill.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        btn_done = QtWidgets.QPushButton(self._tr("完成", "Done"))
        btn_done.setObjectName(BTN_GHOST)
        btn_done.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        row.addWidget(btn_copy)
        row.addWidget(btn_fill)
        row.addStretch(1)
        row.addWidget(btn_done)
        lay.addLayout(row)

        hint = QtWidgets.QLabel("")
        hint.setStyleSheet("color:#16A34A; font-size:12px;")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        def _copy() -> None:
            QtWidgets.QApplication.clipboard().setText(card_key)
            hint.setText(self._tr("已复制到剪贴板", "Copied to clipboard"))

        def _fill() -> None:
            ok, msg = self._fill_card_into_web_app(app_id, card_key, spec)
            hint.setStyleSheet("color:#16A34A; font-size:12px;" if ok else "color:#DC2626; font-size:12px;")
            hint.setText(msg)

        btn_copy.clicked.connect(_copy)
        btn_fill.clicked.connect(_fill)
        btn_done.clicked.connect(dlg.accept)
        dlg.exec()

    def _fill_card_into_web_app(self, app_id: str, card_key: str, spec: Dict[str, Any]) -> tuple[bool, str]:
        """写入本机登录绑定（saveLinkedLogin 为合并语义），网页侧由 uavrc_host_auth.js 取用。"""
        payload = {
            "card_key": card_key,
            "card_code": card_key,
            "spec_id": str(spec.get("spec_id") or ""),
            "spec_name": str(spec.get("name") or ""),
            "purchased_at": _now_iso(),
            "source": "desktop_store_purchase",
        }
        try:
            raw = self._bridge.saveLinkedLogin(app_id, json.dumps(payload, ensure_ascii=False))
            res = json.loads(raw) if raw else {}
        except Exception as e:
            return False, self._tr(f"写入失败：{e}", f"Save failed: {e}")
        if not isinstance(res, dict) or not res.get("ok"):
            err = str((res or {}).get("error") or "unknown")
            if err == "host_user_not_authorized":
                return False, self._tr(
                    "请先在「账户」登录宿主账号后再填入。",
                    "Sign in to the host account first.",
                )
            return False, self._tr(f"写入失败：{err}", f"Save failed: {err}")
        st = self._state_for_app(app_id)
        st.app_login_state = "linked"
        self._save_runtime_states()
        self._refresh_detail_panel()
        self._refresh_item_text_by_app_id(app_id)
        return True, self._tr(
            "已填入网页应用绑定，打开该应用即可激活/登录。",
            "Saved to the app binding; open the app to activate.",
        )

    def _bridge_state_text(self, state: str) -> str:
        if state == "connected":
            return self._tr("桥接: 已连接", "Bridge: Connected")
        if state == "connecting":
            return self._tr("桥接: 连接中", "Bridge: Connecting")
        if state == "error":
            return self._tr("桥接: 异常", "Bridge: Error")
        return self._tr("桥接: 断开", "Bridge: Disconnected")

    def _current_bridge_state(self) -> str:
        app = self._current_app()
        if not app:
            return "disconnected"
        return self._state_for_app(app.app_id).bridge_state

    def _set_current_bridge_state(self, state: str) -> None:
        app = self._current_app()
        if app:
            st = self._state_for_app(app.app_id)
            st.bridge_state = state
            st.last_heartbeat_at = _now_iso()
            if state != "error":
                st.last_error = ""
            self._refresh_item_text_by_app_id(app.app_id)
            self._save_runtime_states()
        self._bridge_status_label.setText(self._bridge_state_text(state))
        self._refresh_detail_panel()

    def _source_label(self, source_type: str) -> str:
        source_map_zh = {"builtin": "内置", "local": "本地", "store": "商店"}
        source_map_en = {"builtin": "Built-in", "local": "Local", "store": "Store"}
        return source_map_zh.get(source_type, source_type) if self._lang_zh else source_map_en.get(source_type, source_type)

    def _state_badge(self, app_id: str) -> str:
        state = self._state_for_app(app_id).bridge_state
        if state == "connected":
            return self._tr("已连接", "Connected")
        if state == "connecting":
            return self._tr("连接中", "Connecting")
        if state == "error":
            return self._tr("异常", "Error")
        return self._tr("断开", "Offline")

    def _display_title(self, app: AppRecord) -> str:
        title = app.title_zh if self._lang_zh else app.title_en
        if not app.enabled:
            return f"{title} [{self._source_label(app.source_type)}|{self._tr('已隐藏', 'Hidden')}]"
        return f"{title} [{self._source_label(app.source_type)}|{self._state_badge(app.app_id)}]"

    def _make_app_card_widget(self, app: AppRecord) -> QtWidgets.QWidget:
        w = QtWidgets.QWidget()
        lay = QtWidgets.QHBoxLayout(w)
        lay.setContentsMargins(10, 8, 10, 8)
        lay.setSpacing(10)

        icon_label = QtWidgets.QLabel()
        icon_label.setFixedSize(28, 28)
        icon_label.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        icon_label.setPixmap(
            self._pixmap_for_icon_path(
                app.icon,
                QtWidgets.QStyle.StandardPixmap.SP_FileIcon,
                22,
            )
        )

        right = QtWidgets.QWidget()
        rlay = QtWidgets.QVBoxLayout(right)
        rlay.setContentsMargins(0, 0, 0, 0)
        rlay.setSpacing(2)

        title = QtWidgets.QLabel(app.title_zh if self._lang_zh else app.title_en)
        title.setStyleSheet("font-weight:600; color:#111827; font-size:13px;")
        title.setWordWrap(False)
        elide = QtGui.QFontMetrics(title.font()).elidedText(
            title.text(), QtCore.Qt.TextElideMode.ElideRight, 140
        )
        title.setText(elide)
        title.setToolTip(app.title_zh if self._lang_zh else app.title_en)

        if not app.enabled:
            second_line = self._tr("已隐藏", "Hidden")
        else:
            second_line = f"v{app.version}" if app.version else self._state_badge(app.app_id)
        status = QtWidgets.QLabel(second_line)
        status.setStyleSheet("color:#6B7280; font-size:11px;")
        status.setWordWrap(False)

        rlay.addWidget(title)
        rlay.addWidget(status)

        lay.addWidget(icon_label, 0, QtCore.Qt.AlignmentFlag.AlignVCenter)
        lay.addWidget(right, 1)
        return w

    def _refresh_list_items(self) -> None:
        self._app_list.clear()
        show_hidden = bool(getattr(self, "_act_show_hidden", None) and self._act_show_hidden.isChecked())
        for app in self._apps:
            if (not app.enabled) and not (app.source_type == "builtin" and show_hidden):
                continue
            item = QtWidgets.QListWidgetItem()
            item.setData(QtCore.Qt.UserRole, app.app_id)
            item.setSizeHint(QtCore.QSize(200, 56))
            self._app_list.addItem(item)
            self._app_list.setItemWidget(item, self._make_app_card_widget(app))
        if hasattr(self, "_hot_lay"):
            self._refresh_hot_apps_section()

    def _refresh_item_text_by_app_id(self, app_id: str) -> None:
        for i in range(self._app_list.count()):
            item = self._app_list.item(i)
            if str(item.data(QtCore.Qt.UserRole)) != app_id:
                continue
            app = self._find_app(app_id)
            if app:
                self._app_list.setItemWidget(item, self._make_app_card_widget(app))
            break

    def _find_app(self, app_id: str) -> Optional[AppRecord]:
        aid = str(app_id or "").strip().lower()
        return next((a for a in self._apps if str(a.app_id or "").strip().lower() == aid), None)

    def _state_for_app(self, app_id: str) -> AppRuntimeState:
        state = self._runtime_state.get(app_id)
        if not state:
            state = AppRuntimeState()
            self._runtime_state[app_id] = state
        return state

    def _current_app(self) -> Optional[AppRecord]:
        row = self._app_list.currentRow()
        if row < 0 or row >= self._app_list.count():
            return None
        app_id = str(self._app_list.item(row).data(QtCore.Qt.UserRole) or "")
        return self._find_app(app_id)

    def _load_runtime_states(self) -> None:
        if not os.path.isfile(self._runtime_state_path):
            return
        try:
            raw = _load_json(self._runtime_state_path)
            if not isinstance(raw, dict):
                return
            obj = raw.get("states")
            if not isinstance(obj, dict):
                return
            for app_id, state_raw in obj.items():
                if isinstance(app_id, str) and isinstance(state_raw, dict):
                    self._runtime_state[app_id] = AppRuntimeState.from_json(state_raw)
        except Exception:
            return

    def _load_store_cache(self) -> None:
        self._store_cache = []
        self._store_source_url = ""
        if not os.path.isfile(self._store_cache_path):
            return
        try:
            raw = _load_json(self._store_cache_path)
            if not isinstance(raw, dict):
                return
            self._store_source_url = str(raw.get("source_url", "")).strip()
            items = raw.get("apps")
            if not isinstance(items, list):
                return
            for it in items:
                if isinstance(it, dict):
                    rec = StoreAppIndexItem.from_json(it)
                    if rec:
                        self._store_cache.append(rec)
        except Exception:
            return

    def _save_store_cache(self) -> None:
        raw = {
            "schema_version": _STORE_CACHE_SCHEMA_VERSION,
            "source_url": self._store_source_url,
            "synced_at": _now_iso(),
            "apps": [a.to_json() for a in self._store_cache],
        }
        _atomic_write_json(self._store_cache_path, raw)

    def _apply_remote_allowlist(self, allowlist_obj: Any) -> int:
        """将商店 manifest 下发的白名单写入用户配置并重载。返回写入条数；无效则 0。"""
        if not isinstance(allowlist_obj, dict):
            return 0
        entries_raw = allowlist_obj.get("entries")
        if not isinstance(entries_raw, list):
            return 0
        cleaned: List[Dict[str, Any]] = []
        seen: set[tuple[str, str]] = set()
        for it in entries_raw:
            if not isinstance(it, dict):
                continue
            host = str(it.get("host") or "").strip().lower()
            path_prefix = str(it.get("path_prefix") or "").strip()
            if not host or not path_prefix.startswith("/"):
                continue
            if len(path_prefix) > 1 and path_prefix.endswith("/"):
                path_prefix = path_prefix.rstrip("/")
            key = (host, path_prefix)
            if key in seen:
                continue
            seen.add(key)
            cleaned.append(
                {
                    "host": host,
                    "path_prefix": path_prefix,
                    "require_https": bool(it.get("require_https", True)),
                }
            )
        if not cleaned:
            return 0
        payload = {
            "schema_version": 1,
            "source": "store_manifest",
            "synced_at": _now_iso(),
            "entries": cleaned,
        }
        _atomic_write_json(self._allow_user_path, payload)
        self._allowlist.reload_merged(self._allow_bundled_path, self._allow_user_path)
        return len(cleaned)

    @staticmethod
    def _normalize_history_entry(raw: Any) -> Dict[str, str]:
        if isinstance(raw, str):
            ver = raw.strip()
            return {"version": ver} if ver else {}
        if not isinstance(raw, dict):
            return {}
        version = str(raw.get("version") or "").strip()
        if not version:
            return {}
        return {
            "version": version,
            "entry_url": str(raw.get("entry_url") or "").strip(),
            "download_url": str(raw.get("download_url") or "").strip(),
            "sha256": str(raw.get("sha256") or "").strip(),
            "title": str(raw.get("title") or "").strip(),
            "saved_at": str(raw.get("saved_at") or "").strip(),
        }

    def _history_snapshot_for_app(self, app: "AppRecord") -> Dict[str, str]:
        store = next((i for i in self._store_cache if i.app_id == app.app_id), None)
        return {
            "version": str(app.version or "").strip(),
            "entry_url": str(app.entry_url or "").strip(),
            "download_url": str(getattr(store, "download_url", "") or "").strip(),
            "sha256": str(getattr(store, "sha256", "") or "").strip(),
            "title": str(app.title_zh or app.title_en or "").strip(),
            "saved_at": _now_iso(),
        }

    def _load_store_history(self) -> None:
        self._store_history = {}
        if not os.path.isfile(self._store_history_path):
            return
        try:
            raw = _load_json(self._store_history_path)
            if not isinstance(raw, dict):
                return
            his = raw.get("history")
            if not isinstance(his, dict):
                return
            for app_id, versions in his.items():
                if not isinstance(app_id, str) or not isinstance(versions, list):
                    continue
                entries: List[Any] = []
                for v in versions:
                    snap = self._normalize_history_entry(v)
                    if snap.get("version"):
                        # Keep dict snapshots; legacy strings also normalized to dict on save.
                        entries.append(snap)
                if entries:
                    self._store_history[app_id] = entries
        except Exception:
            return

    def _save_store_history(self) -> None:
        cleaned: Dict[str, List[Dict[str, str]]] = {}
        for app_id, versions in self._store_history.items():
            if not isinstance(versions, list):
                continue
            rows: List[Dict[str, str]] = []
            for v in versions:
                snap = self._normalize_history_entry(v)
                if snap.get("version"):
                    rows.append(snap)
            if rows:
                cleaned[str(app_id)] = rows
        self._store_history = cleaned  # type: ignore[assignment]
        raw = {
            "schema_version": _STORE_HISTORY_SCHEMA_VERSION,
            "updated_at": _now_iso(),
            "history": cleaned,
        }
        _atomic_write_json(self._store_history_path, raw)

    def _save_runtime_states(self) -> None:
        raw = {
            "schema_version": _RUNTIME_STATE_SCHEMA_VERSION,
            "updated_at": _now_iso(),
            "states": {k: v.to_json() for k, v in self._runtime_state.items()},
        }
        _atomic_write_json(self._runtime_state_path, raw)

    def _refresh_detail_panel(self) -> None:
        app = self._current_app()
        if not app:
            self._detail_basic.setText(self._tr("未选择应用", "No app selected"))
            self._detail_runtime.setText("")
            self._detail_releases.setText("")
            self._btn_clear_login.setEnabled(False)
            if hasattr(self, "_btn_app_detail"):
                self._btn_app_detail.setEnabled(False)
            self._btn_upgrade_store.setEnabled(False)
            self._btn_rollback_store.setEnabled(False)
            self._btn_buy_card.setEnabled(False)
            self._btn_buy_card.setVisible(False)
            if hasattr(self, "_btn_claim_gift"):
                self._btn_claim_gift.setEnabled(False)
                self._btn_claim_gift.setVisible(False)
            if hasattr(self, "_btn_card_orders"):
                self._btn_card_orders.setEnabled(False)
            return
        st = self._state_for_app(app.app_id)
        host_auth = self._tr("已登录", "Logged in") if st.host_auth_state == "logged_in" else self._tr("未登录", "Logged out")
        app_login = self._tr("已绑定", "Linked") if st.app_login_state == "linked" else self._tr("未绑定", "Not linked")
        heartbeat = st.last_heartbeat_at or "-"
        self._detail_basic.setText(
            self._tr(
                f"应用: {app.title_zh} | 来源: {self._source_label(app.source_type)} | 版本: {app.version}"
                + (f" | 描述: {app.description}" if app.description else ""),
                f"App: {app.title_en} | Source: {self._source_label(app.source_type)} | Version: {app.version}"
                + (f" | Description: {app.description}" if app.description else ""),
            )
        )
        extra_err = f" | {self._tr('错误', 'Error')}: {st.last_error}" if st.last_error else ""
        self._detail_runtime.setText(
            self._tr(
                f"桥接: {self._state_badge(app.app_id)} | 最近心跳: {heartbeat} | 宿主: {host_auth} | 应用登录: {app_login}{extra_err}",
                f"Bridge: {self._state_badge(app.app_id)} | Last heartbeat: {heartbeat} | Host: {host_auth} | App login: {app_login}{extra_err}",
            )
        )
        store_item = next((i for i in self._store_cache if i.app_id == app.app_id), None)
        if store_item and store_item.releases:
            english = not self._lang_zh
            # 浏览器顶栏只展示最新一条，完整列表见「应用详情」
            rel = store_item.releases[0]
            ver = str(rel.get("version") or "").strip()
            note = store_item.release_note(english=english, version=ver)
            snippet = (note or "").replace("\n", " ").strip()
            snippet = re.sub(r"https?://\S+", "", snippet).strip()
            snippet = re.sub(r"[ \t]{2,}", " ", snippet)
            if len(snippet) > 80:
                snippet = snippet[:80] + "…"
            line = f"v{ver}" + (f" — {snippet}" if snippet else "") if ver else ""
            self._detail_releases.setText(
                (self._tr("更新记录：", "Release notes:") + (f"\n{line}" if line else "")).strip()
            )
        else:
            self._detail_releases.setText("")
        self._btn_clear_login.setEnabled(True)
        is_store = app.source_type == "store"
        if hasattr(self, "_btn_app_detail"):
            self._btn_app_detail.setEnabled(bool(store_item) or is_store)
        self._btn_upgrade_store.setEnabled(is_store)
        self._btn_rollback_store.setEnabled(is_store and bool(self._store_history.get(app.app_id)))
        specs = self._specs_for_app_id(app.app_id)
        self._btn_buy_card.setVisible(bool(specs))
        self._btn_buy_card.setEnabled(bool(specs))
        pending = self._pending_gifts_for_app(app.app_id)
        if hasattr(self, "_btn_claim_gift"):
            self._btn_claim_gift.setVisible(bool(pending))
            self._btn_claim_gift.setEnabled(bool(pending))
            if pending:
                self._btn_claim_gift.setToolTip(
                    self._tr(
                        "领取礼包卡密：" + " / ".join(str(e.get("spec_name") or e.get("spec_id") or "") for e in pending),
                        "Claim gift: " + " / ".join(str(e.get("spec_name") or e.get("spec_id") or "") for e in pending),
                    )
                )
        if hasattr(self, "_btn_card_orders"):
            self._btn_card_orders.setEnabled(True)
            self._btn_card_orders.setToolTip(
                self._tr("查看本账号的卡密购买记录", "View card-key purchase history for this account")
            )
        if specs:
            self._btn_buy_card.setToolTip(
                self._tr(
                    "购买该应用的卡密（" + " / ".join(str(s.get("name") or "") for s in specs) + "）",
                    "Buy a card key for this app (" + " / ".join(str(s.get("name") or "") for s in specs) + ")",
                )
            )

    @QtCore.Slot(bool)
    def _on_hidden_filter_toggled(self, _checked: bool) -> None:
        current_id = ""
        app = self._current_app()
        if app:
            current_id = app.app_id
        self._refresh_list_items()
        if current_id:
            for i in range(self._app_list.count()):
                if str(self._app_list.item(i).data(QtCore.Qt.UserRole)) == current_id:
                    self._app_list.setCurrentRow(i)
                    break
        self._apply_nav_toolbar_texts()

    def _read_user_apps(self) -> List[AppRecord]:
        self._hidden_builtin_ids = set()
        if not os.path.isfile(self._user_apps_path):
            return []
        try:
            raw = _load_json(self._user_apps_path)
        except Exception:
            return []
        if not isinstance(raw, dict):
            return []
        apps_raw = raw.get("apps")
        if apps_raw is None:
            apps_raw = raw.get("records")
        if not isinstance(apps_raw, list):
            return []
        hidden_ids = raw.get("hidden_builtin_ids")
        if isinstance(hidden_ids, list):
            self._hidden_builtin_ids = {str(i).strip() for i in hidden_ids if str(i).strip()}
        out: List[AppRecord] = []
        for it in apps_raw:
            if not isinstance(it, dict):
                continue
            rec = AppRecord.from_json(it, "local")
            if not rec:
                continue
            q = QtCore.QUrl(rec.entry_url)
            if not self._allowlist.allows(q):
                continue
            out.append(rec)
        return out

    def _save_user_apps(self) -> None:
        raw = {
            "schema_version": _USER_APPS_SCHEMA_VERSION,
            "updated_at": _now_iso(),
            "apps": [a.to_json() for a in self._apps if a.source_type != "builtin"],
            "hidden_builtin_ids": sorted(list(self._hidden_builtin_ids)),
        }
        _atomic_write_json(self._user_apps_path, raw)

    def _load_apps(self) -> None:
        self._apps = []
        self._load_runtime_states()
        self._load_store_cache()
        self._load_store_history()
        user_apps = self._read_user_apps()
        apps_path = os.path.join(self._bundled_data_dir, "web_apps.json")
        if os.path.isfile(apps_path):
            raw = _load_json(apps_path)
            if isinstance(raw, dict) and isinstance(raw.get("apps"), list):
                for a in raw["apps"]:
                    if not isinstance(a, dict):
                        continue
                    rec = AppRecord.from_json(a, "builtin")
                    if not rec:
                        continue
                    if rec.app_id in self._hidden_builtin_ids:
                        rec.enabled = False
                    q = QtCore.QUrl(rec.entry_url)
                    if not self._allowlist.allows(q):
                        continue
                    self._apps.append(rec)
        self._apps.extend(user_apps)
        app_ids = {a.app_id for a in self._apps}
        stale_ids = [aid for aid in self._runtime_state.keys() if aid not in app_ids]
        if stale_ids:
            for aid in stale_ids:
                self._runtime_state.pop(aid, None)
            self._save_runtime_states()
        for app in self._apps:
            st = self._state_for_app(app.app_id)
            st.host_auth_state = "logged_in" if bool((self._auth_user_id_fn() or "").strip()) else "logged_out"

    def _copy_icon_into_cache(self, app_id: str, src_path: str) -> str:
        """Copy local icon into web_app_icons so path remains stable."""
        src = str(src_path or "").strip()
        if not src or not os.path.isfile(src):
            return ""
        ext = os.path.splitext(src)[1].lower() or ".png"
        if ext not in {".png", ".jpg", ".jpeg", ".ico", ".bmp", ".webp", ".gif"}:
            ext = ".png"
        if ext == ".jpeg":
            ext = ".jpg"
        safe = re.sub(r"[^a-z0-9_\-]+", "_", str(app_id or "app").lower()).strip("_") or "app"
        dest = os.path.join(self._icons_dir, f"{safe}{ext}")
        try:
            os.makedirs(self._icons_dir, exist_ok=True)
            shutil.copy2(src, dest)
            return dest if os.path.isfile(dest) else src
        except Exception:
            return src

    @QtCore.Slot()
    def _add_local_app(self) -> None:
        dlg = QtWidgets.QDialog(self)
        dlg.setWindowTitle(self._tr("添加本地应用", "Add local app"))
        dlg.setMinimumWidth(480)
        form = QtWidgets.QFormLayout(dlg)
        form.setHorizontalSpacing(12)
        form.setVerticalSpacing(10)
        _field_ss = (
            "QLineEdit { background:#FFFFFF; border:1px solid #E5E7EB; border-radius:8px; padding:8px 10px; }"
        )
        _browse_ss = (
            "QPushButton { background:#FFFFFF; color:#111827; border:1px solid #E5E7EB; "
            "border-radius:8px; padding:8px 12px; min-height:20px; }"
            "QPushButton:hover { background:#F5F6F8; }"
        )
        icon_path_edit = QtWidgets.QLineEdit()
        icon_path_edit.setStyleSheet(_field_ss)
        icon_path_edit.setPlaceholderText(
            self._tr("可选；png/jpg/ico/webp 等本地图片", "Optional; local png/jpg/ico/webp")
        )
        icon_browse_btn = QtWidgets.QPushButton(self._tr("浏览", "Browse"))
        icon_browse_btn.setObjectName("ghostBtn")
        icon_browse_btn.setStyleSheet(_browse_ss)
        icon_browse_btn.setCursor(QtGui.QCursor(QtCore.Qt.CursorShape.PointingHandCursor))
        icon_preview = QtWidgets.QLabel()
        icon_preview.setFixedSize(36, 36)
        icon_preview.setAlignment(QtCore.Qt.AlignmentFlag.AlignCenter)
        icon_preview.setStyleSheet("border:1px solid #E5E7EB; border-radius:8px; background:#F9FAFB;")
        icon_row = QtWidgets.QWidget()
        icon_row_lay = QtWidgets.QHBoxLayout(icon_row)
        icon_row_lay.setContentsMargins(0, 0, 0, 0)
        icon_row_lay.setSpacing(8)
        icon_row_lay.addWidget(icon_path_edit, 1)
        icon_row_lay.addWidget(icon_browse_btn)
        icon_row_lay.addWidget(icon_preview)
        url_edit = QtWidgets.QLineEdit()
        url_edit.setStyleSheet(_field_ss)
        url_edit.setPlaceholderText(
            self._tr("必填；须 https 且在白名单内", "Required; https and allowlisted")
        )
        title_edit = QtWidgets.QLineEdit()
        title_edit.setStyleSheet(_field_ss)
        title_edit.setPlaceholderText(self._tr("可选；默认取域名", "Optional; defaults to host"))
        desc_edit = QtWidgets.QLineEdit()
        desc_edit.setStyleSheet(_field_ss)
        desc_edit.setPlaceholderText(self._tr("可选", "Optional"))
        hint = QtWidgets.QLabel(
            self._tr(
                "限制：入口 URL 必填且须为 https，并匹配导航白名单；同一入口不可重复。"
                "图标可选，须为本地存在的图片文件。",
                "Rules: Entry URL is required (https + allowlist); duplicates blocked. "
                "Icon is optional and must be an existing local image file.",
            )
        )
        hint.setWordWrap(True)
        hint.setStyleSheet("color:#6B7280; font-size:12px;")
        form.addRow(self._tr("应用图标", "Icon"), icon_row)
        form.addRow(self._tr("入口 URL", "Entry URL"), url_edit)
        form.addRow(self._tr("应用标题", "Title"), title_edit)
        form.addRow(self._tr("应用描述", "Description"), desc_edit)
        form.addRow(hint)
        btn_box = QtWidgets.QDialogButtonBox(
            QtWidgets.QDialogButtonBox.StandardButton.Ok | QtWidgets.QDialogButtonBox.StandardButton.Cancel
        )
        form.addRow(btn_box)
        btn_box.accepted.connect(dlg.accept)
        btn_box.rejected.connect(dlg.reject)

        def _render_icon_preview(path: str) -> None:
            icon_preview.setPixmap(
                self._pixmap_for_icon_path(
                    path,
                    QtWidgets.QStyle.StandardPixmap.SP_FileIcon,
                    28,
                )
            )

        def _pick_icon() -> None:
            path, _ = QtWidgets.QFileDialog.getOpenFileName(
                dlg,
                self._tr("选择图标", "Select icon"),
                "",
                self._tr("图片文件 (*.png *.jpg *.jpeg *.ico *.bmp *.webp)", "Image files (*.png *.jpg *.jpeg *.ico *.bmp *.webp)"),
            )
            if path:
                icon_path_edit.setText(path)
                _render_icon_preview(path)

        icon_browse_btn.clicked.connect(_pick_icon)
        icon_path_edit.textChanged.connect(_render_icon_preview)
        _render_icon_preview("")
        if dlg.exec() != int(QtWidgets.QDialog.DialogCode.Accepted):
            return

        entry_url = str(url_edit.text() or "").strip()
        q = QtCore.QUrl(entry_url)
        if not entry_url or q.scheme().lower() != "https" or not self._allowlist.allows(q):
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("添加失败", "Add failed"),
                self._tr(
                    "入口 URL 无效或不在允许域白名单内（须 https）。",
                    "Invalid entry URL or not in allowlist (https required).",
                ),
            )
            return
        for existing in self._apps:
            if str(existing.entry_url).strip().lower() == entry_url.lower():
                QtWidgets.QMessageBox.warning(
                    self,
                    self._tr("添加失败", "Add failed"),
                    self._tr("已存在相同入口 URL 的应用。", "An app with the same entry URL already exists."),
                )
                return

        title_default = q.host() or "Local App"
        title = str(title_edit.text() or "").strip() or title_default
        if len(title) > 120:
            title = title[:120]
        description = str(desc_edit.text() or "").strip()
        if len(description) > 500:
            description = description[:500]
        icon_path = str(icon_path_edit.text() or "").strip()
        if icon_path and not os.path.isfile(icon_path):
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("添加失败", "Add failed"),
                self._tr("图标文件不存在。", "Icon file does not exist."),
            )
            return
        base = re.sub(r"[^a-z0-9_]+", "_", title.lower()).strip("_") or "local_app"
        app_id = base
        used = {a.app_id for a in self._apps}
        seq = 1
        while app_id in used:
            seq += 1
            app_id = f"{base}_{seq}"
        if icon_path:
            icon_path = self._copy_icon_into_cache(app_id, icon_path) or icon_path
        now = _now_iso()
        rec = AppRecord(
            app_id=app_id,
            source_type="local",
            title_zh=title,
            title_en=title,
            description=description,
            icon=icon_path,
            entry_url=entry_url,
            version="1.0.0",
            installed_at=now,
            updated_at=now,
            enabled=True,
            bridge_required=True,
            allowlist_policy_id="default",
            auth_mode="hybrid",
            status="ready",
        )
        self._apps.append(rec)
        self._runtime_state[app_id] = AppRuntimeState()
        self._save_user_apps()
        self._refresh_list_items()
        self._refresh_store_section()
        for i in range(self._app_list.count()):
            if str(self._app_list.item(i).data(QtCore.Qt.UserRole)) == app_id:
                self._app_list.setCurrentRow(i)
                break

    @QtCore.Slot()
    def _remove_selected_app(self) -> None:
        app = self._current_app()
        if not app:
            return
        if app.source_type == "builtin":
            app.enabled = not app.enabled
            if app.enabled:
                self._hidden_builtin_ids.discard(app.app_id)
            else:
                self._hidden_builtin_ids.add(app.app_id)
            self._save_user_apps()
            self._refresh_list_items()
            if self._app_list.count() > 0:
                self._app_list.setCurrentRow(0)
            else:
                self._set_current_bridge_state("disconnected")
            self._apply_nav_toolbar_texts()
            return
        self._on_store_uninstall_clicked(app.app_id)
        self._apply_nav_toolbar_texts()

    @QtCore.Slot()
    def _clear_selected_app_login(self) -> None:
        app = self._current_app()
        if not app:
            return
        ans = QtWidgets.QMessageBox.question(
            self,
            self._tr("忘记登录凭证", "Forget login credentials"),
            self._tr(
                "网页退出登录会保留最新凭证以便重连。\n"
                "此操作将永久删除本机保存的该应用登录凭证，下次需重新手动登录。是否继续？",
                "Web logout keeps the latest credentials for reconnect.\n"
                "This will permanently delete saved credentials for this app; manual login will be required next time. Continue?",
            ),
        )
        if ans != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        forget = getattr(self._bridge, "forgetLinkedLogin", None)
        raw = forget(app.app_id) if callable(forget) else self._bridge.clearLinkedLogin(app.app_id)
        try:
            obj = json.loads(raw)
        except Exception:
            obj = {"ok": False, "error": "invalid_response"}
        st = self._state_for_app(app.app_id)
        if obj.get("ok"):
            st.app_login_state = "not_linked"
            self._save_runtime_states()
            self._refresh_detail_panel()
            QtWidgets.QMessageBox.information(
                self,
                self._tr("完成", "Done"),
                self._tr("已忘记该应用的登录凭证。", "Saved login credentials forgotten."),
            )
            return
        err = str(obj.get("error", "unknown_error"))
        st.last_error = err
        self._save_runtime_states()
        self._refresh_detail_panel()
        QtWidgets.QMessageBox.warning(self, self._tr("操作失败", "Failed"), self._tr(f"清除失败：{err}", f"Clear failed: {err}"))

    @QtCore.Slot()
    def _sync_store_index(self) -> None:
        default_source = self._default_store_manifest_url()
        url_text, ok = QtWidgets.QInputDialog.getText(
            self,
            self._tr("同步应用商店", "Sync app store"),
            self._tr("输入商店索引 URL（https:// 或 file:///）", "Input store index URL (https:// or file:///)"),
            text=default_source,
        )
        if not ok:
            return
        source_url = str(url_text or "").strip()
        if not source_url:
            return
        ok2, msg = self._apply_store_manifest_from_url(source_url, quiet=False)
        if hasattr(self, "_store_sync_hint"):
            self._store_sync_hint.setText(msg if ok2 else self._tr("同步失败，已保留缓存", "Sync failed; cache kept"))

    @QtCore.Slot()
    def _install_from_store(self) -> None:
        if not self._store_cache:
            QtWidgets.QMessageBox.information(
                self,
                self._tr("无可安装应用", "No store apps"),
                self._tr("请先执行“同步商店”。", "Please sync store index first."),
            )
            return
        labels = [f"{a.title} ({a.app_id}) v{a.version}" for a in self._store_cache]
        choice, ok = QtWidgets.QInputDialog.getItem(
            self,
            self._tr("安装商店应用", "Install store app"),
            self._tr("选择要安装的应用", "Select app to install"),
            labels,
            editable=False,
        )
        if not ok:
            return
        idx = labels.index(choice)
        item = self._store_cache[idx]
        self._install_store_item_by_id(item.app_id)

    @QtCore.Slot()
    def _upgrade_selected_store_app(self) -> None:
        app = self._current_app()
        if not app or app.source_type != "store":
            QtWidgets.QMessageBox.information(self, self._tr("无法升级", "Cannot upgrade"), self._tr("请先选择商店应用。", "Please select a store app."))
            return
        target = next((i for i in self._store_cache if i.app_id == app.app_id), None)
        if not target:
            QtWidgets.QMessageBox.information(self, self._tr("无法升级", "Cannot upgrade"), self._tr("商店缓存中没有该应用。", "App not found in store cache."))
            return
        if target.version == app.version:
            QtWidgets.QMessageBox.information(self, self._tr("已是最新", "Up to date"), self._tr("当前版本已是最新。", "Current version is latest."))
            return
        if target.is_package() and not _is_valid_sha256(target.sha256):
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("无法升级", "Cannot upgrade"),
                self._tr("目标版本缺少有效 SHA256（64位十六进制）。", "Target version is missing valid SHA256 hash."),
            )
            return
        if not _is_https_url(target.entry_url) or not self._allowlist.allows(QtCore.QUrl(target.entry_url)):
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("无法升级", "Cannot upgrade"),
                self._tr("目标版本入口 URL 非 HTTPS 或不在白名单内。", "Target entry URL is non-HTTPS or not in allowlist."),
            )
            return
        notes = target.release_note(english=not self._lang_zh, version=target.version)
        confirm_body = self._tr(
            f"将从 v{app.version} 升级到 v{target.version}。",
            f"Upgrade from v{app.version} to v{target.version}.",
        )
        if notes:
            confirm_body += "\n\n" + self._tr("本次更新说明：", "What's new:") + "\n" + notes
        reply = QtWidgets.QMessageBox.question(
            self,
            self._tr("确认升级", "Confirm upgrade"),
            confirm_body,
            QtWidgets.QMessageBox.StandardButton.Yes | QtWidgets.QMessageBox.StandardButton.No,
            QtWidgets.QMessageBox.StandardButton.Yes,
        )
        if reply != QtWidgets.QMessageBox.StandardButton.Yes:
            return
        self._store_history.setdefault(app.app_id, []).append(self._history_snapshot_for_app(app))
        app.version = target.version
        app.entry_url = target.entry_url
        local_icon = self._resolve_store_icon(target)
        if local_icon:
            app.icon = local_icon
        app.updated_at = _now_iso()
        self._save_store_history()
        self._save_user_apps()
        self._refresh_list_items()
        self._refresh_detail_panel()

    @QtCore.Slot()
    def _rollback_selected_store_app(self) -> None:
        app = self._current_app()
        if not app or app.source_type != "store":
            QtWidgets.QMessageBox.information(self, self._tr("无法回滚", "Cannot rollback"), self._tr("请先选择商店应用。", "Please select a store app."))
            return
        history = self._store_history.get(app.app_id, [])
        if not history:
            QtWidgets.QMessageBox.information(self, self._tr("无法回滚", "Cannot rollback"), self._tr("没有可回滚版本。", "No rollback version available."))
            return
        prev = self._normalize_history_entry(history.pop())
        ver = str(prev.get("version") or "").strip()
        if not ver:
            self._store_history[app.app_id] = history
            self._save_store_history()
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("无法回滚", "Cannot rollback"),
                self._tr("历史快照无效。", "Invalid history snapshot."),
            )
            return
        app.version = ver
        entry_url = str(prev.get("entry_url") or "").strip()
        if entry_url and _is_https_url(entry_url):
            app.entry_url = self._normalize_entry_url(entry_url)
        app.updated_at = _now_iso()
        self._store_history[app.app_id] = history
        self._save_store_history()
        self._save_user_apps()
        self._refresh_list_items()
        self._refresh_detail_panel()

    @QtCore.Slot()
    def _update_nav_buttons(self) -> None:
        h = self._page.history()
        can_back = h.canGoBack()
        can_fwd = h.canGoForward()
        self._btn_nav_back.setEnabled(can_back)
        self._btn_nav_fwd.setEnabled(can_fwd)
        self._btn_nav_back.setIcon(browser_nav_icon("back", enabled=can_back))
        self._btn_nav_fwd.setIcon(browser_nav_icon("forward", enabled=can_fwd))
        self._btn_nav_reload.setIcon(browser_nav_icon("reload", enabled=True))
        self._btn_nav_home.setIcon(browser_nav_icon("home", enabled=True))

    @QtCore.Slot()
    def _reload_current_app_entry(self) -> None:
        app = self._current_app()
        if app:
            self._navigate_to_entry(app.entry_url)

    def _normalize_entry_url(self, url: str) -> str:
        """补全目录型入口的尾斜杠，减少无斜杠→有斜杠重定向触发的取消加载。"""
        text = str(url or "").strip()
        if not text:
            return text
        q = QUrl(text)
        if q.scheme().lower() != "https" or not q.host():
            return text
        path = q.path() or "/"
        last = path.rsplit("/", 1)[-1] if path else ""
        # 无扩展名的路径视为目录入口
        if path != "/" and not path.endswith("/") and ("." not in last):
            q.setPath(path + "/")
            return q.toString()
        return text

    def _legacy_open_remote_in_system_browser(self) -> bool:
        try:
            from platform_paths import is_macos_legacy_build
        except ImportError:
            from app.platform_paths import is_macos_legacy_build  # type: ignore
        return bool(is_macos_legacy_build())

    def _navigate_to_entry(self, entry_url: str) -> None:
        target = self._normalize_entry_url(entry_url)
        q = QUrl(target)
        if self._legacy_open_remote_in_system_browser() and q.scheme().lower() in ("http", "https"):
            self._show_browser_page()
            QtGui.QDesktopServices.openUrl(q)
            title = self._tr("已在系统浏览器中打开", "Opened in the system browser")
            body = self._tr(
                "兼容版不在内置浏览器中加载远程应用，已使用系统默认浏览器打开。商店与本地管理仍留在本窗口。",
                "The compatibility build opens remote apps in the system browser instead of the bundled Chromium. The store and local management stay here.",
            )
            safe = html.escape(target)
            self._show_host_html(
                "<body style='font-family:system-ui;padding:16px;'>"
                f"<p><b>{html.escape(title)}</b></p>"
                f"<p>{html.escape(body)}</p>"
                f"<p><a href=\"{safe}\">{safe}</a></p>"
                "</body>"
            )
            return
        self._pending_entry_url = target
        self._load_seq += 1
        if hasattr(self._page, "last_blocked_url"):
            self._page.last_blocked_url = ""
        self._view.setUrl(QUrl(target))

    def _show_host_html(self, body_html: str, *, base_url: str = "") -> None:
        """展示宿主错误/提示页；带白名单内 baseUrl，避免 data: 被导航策略误杀。"""
        base = QUrl(self._normalize_entry_url(base_url)) if base_url else QUrl("about:blank")
        self._load_seq += 1
        self._pending_entry_url = ""
        self._view.setHtml(body_html, base)

    def refresh_language(self, lang_zh: bool) -> None:
        current_id = ""
        app = self._current_app()
        if app:
            current_id = app.app_id
        self._lang_zh = lang_zh
        self._refresh_list_items()
        if current_id:
            for i in range(self._app_list.count()):
                if str(self._app_list.item(i).data(QtCore.Qt.UserRole)) == current_id:
                    self._app_list.setCurrentRow(i)
                    break
        self._apply_nav_toolbar_texts()
        app = self._current_app()
        self._bridge_status_label.setText(self._bridge_state_text(self._state_for_app(app.app_id).bridge_state if app else "disconnected"))

    def _workspace_root(self) -> str:
        try:
            root = os.path.abspath(str(self._workspace_root_fn() or "").strip())
        except Exception:
            root = ""
        if root:
            os.makedirs(root, exist_ok=True)
        return root

    def _default_download_dir(self) -> str:
        try:
            ctx = self._context_fn()
            p = ctx.get("partition_io_dir")
            if isinstance(p, str) and p.strip():
                d = os.path.abspath(p.strip())
                os.makedirs(d, exist_ok=True)
                return d
        except Exception:
            pass
        d = os.path.join(self._workspace_root() or ".", "partition_io")
        os.makedirs(d, exist_ok=True)
        return d

    @QtCore.Slot(object)
    def _on_download_requested(self, download: QWebEngineDownloadRequest) -> None:
        name = (download.suggestedFileName() or download.downloadFileName() or "download").strip() or "download"
        base_dir = self._default_download_dir()
        start_path = os.path.join(base_dir, name)
        path, _ = QtWidgets.QFileDialog.getSaveFileName(
            self,
            self._tr("保存下载文件（建议保存到分区操作目录以便写回）", "Save download (save under partition folder to write back)"),
            start_path,
            self._tr("所有文件 (*.*)", "All files (*.*)"),
        )
        if not path:
            download.cancel()
            return
        ddir = os.path.normpath(os.path.dirname(path))
        dfile = os.path.basename(path)
        os.makedirs(ddir, exist_ok=True)
        download.setDownloadDirectory(ddir)
        download.setDownloadFileName(dfile)
        final_path = os.path.join(ddir, dfile)
        download.stateChanged.connect(lambda: self._on_download_state_changed(download, final_path))
        download.accept()

    def _on_download_state_changed(self, download: QWebEngineDownloadRequest, final_path: str) -> None:
        st = download.state()
        if st == QWebEngineDownloadRequest.DownloadState.DownloadInProgress:
            return
        if st == QWebEngineDownloadRequest.DownloadState.DownloadRequested:
            return
        try:
            download.stateChanged.disconnect()
        except TypeError:
            pass
        if st == QWebEngineDownloadRequest.DownloadState.DownloadCompleted:
            self._prompt_after_download(final_path)
        elif st == QWebEngineDownloadRequest.DownloadState.DownloadCancelled:
            return
        elif st == QWebEngineDownloadRequest.DownloadState.DownloadInterrupted:
            QtWidgets.QMessageBox.warning(
                self,
                self._tr("下载中断", "Download interrupted"),
                self._tr(
                    f"文件未能完整下载：\n{download.interruptReasonString()}",
                    f"Download interrupted:\n{download.interruptReasonString()}",
                ),
            )

    def _prompt_after_download(self, path: str) -> None:
        box = QtWidgets.QMessageBox(self)
        box.setIcon(QtWidgets.QMessageBox.Icon.Information)
        box.setWindowTitle(self._tr("下载完成", "Download finished"))
        box.setText(self._tr(f"已保存到：\n{path}", f"Saved to:\n{path}"))
        box.setInformativeText(
            self._tr(
                "写回设备：请切换到左侧「分区操作」，选中目标分区，使用「备份并写入」或「批量写入」将本文件写入对应分区（务必先备份）。",
                "To write back: switch to “Partition Ops”, select the target partition, then use “Backup and Write” or “Batch Write” (back up first).",
            )
        )
        open_btn = box.addButton(self._tr("打开所在文件夹", "Open folder"), QtWidgets.QMessageBox.ButtonRole.ActionRole)
        box.addButton(QtWidgets.QMessageBox.StandardButton.Ok)
        box.exec()
        if box.clickedButton() == open_btn:
            QtGui.QDesktopServices.openUrl(QUrl.fromLocalFile(os.path.dirname(os.path.abspath(path))))

    @QtCore.Slot(bool)
    def _on_page_load_finished(self, ok: bool) -> None:
        self._load_seq_finished = self._load_seq
        u = self._page.url()
        u_str = u.toString()
        scheme = (u.scheme() or "").lower()

        if ok:
            # 宿主提示页无需桥接探测
            if scheme in ("about", "data") or not self._pending_entry_url:
                return
            self._reinject_host_page_scripts()
            self._start_bridge_probe()
            return

        # 重定向/连续 setUrl 时，被取消的中间加载常带 ok=False，不能盖掉正在进行的导航
        if scheme in ("about", "") or u_str in ("about:blank", ""):
            return
        if self._page.isLoading():
            return

        blocked = ""
        if hasattr(self._page, "last_blocked_url"):
            blocked = str(self._page.last_blocked_url or "").strip()

        app = self._current_app()
        st = self._state_for_app(app.app_id) if app else None
        if st is not None:
            st.last_error = f"page_load_failed:{blocked or u_str}"[:300]
            self._save_runtime_states()
        self._set_current_bridge_state("error")

        reason = (
            self._tr(
                f"导航被白名单拦截：{blocked}",
                f"Navigation blocked by allowlist: {blocked}",
            )
            if blocked
            else self._tr(
                "请检查网络、HTTPS 证书，或该 URL 是否仍在白名单内。可尝试「同步商店」后重开。",
                "Check network/HTTPS certificate, or whether the URL is still allowlisted. Try syncing the store and reopen.",
            )
        )
        base = self._pending_entry_url or (app.entry_url if app else "")
        self._show_host_html(
            "<body style='font-family:system-ui;padding:16px;'>"
            f"<p><b>{html.escape(self._tr('页面加载失败', 'Page failed to load'))}</b></p>"
            f"<p>{html.escape(reason)}</p>"
            f"<p style='word-break:break-all;opacity:0.85;'>{html.escape(u_str)}</p>"
            "</body>",
            base_url=base,
        )
        self._update_nav_buttons()

    @QtCore.Slot()
    def _on_page_load_started(self) -> None:
        self._set_current_bridge_state("connecting")

    def _reinject_host_page_scripts(self) -> None:
        """页面自带 SDK/原生 select 在 WebEngine 下有兼容问题；加载完成后再次注入宿主修复脚本。"""
        chunks = [c for c in (self._host_sdk_js, self._host_select_js, self._host_auth_js) if c]
        if not chunks:
            return
        try:
            self._page.runJavaScript("\n;\n".join(chunks))
        except Exception:
            return

    def _start_bridge_probe(self) -> None:
        if self._bridge_probe_timer:
            self._bridge_probe_timer.stop()
            self._bridge_probe_timer.deleteLater()
        timer = QtCore.QTimer(self)
        timer.setSingleShot(True)
        timer.timeout.connect(self._mark_bridge_timeout)
        timer.start(5000)
        self._bridge_probe_timer = timer
        self._page.runJavaScript("typeof window.uavrcHost !== 'undefined'", self._on_bridge_probe_result)

    def _start_bridge_watchdog(self) -> None:
        if self._bridge_watch_timer:
            self._bridge_watch_timer.stop()
            self._bridge_watch_timer.deleteLater()
        timer = QtCore.QTimer(self)
        timer.setInterval(15000)
        timer.timeout.connect(self._tick_bridge_watchdog)
        timer.start()
        self._bridge_watch_timer = timer

    @QtCore.Slot()
    def _tick_bridge_watchdog(self) -> None:
        app = self._current_app()
        if not app or not app.enabled:
            return
        self._page.runJavaScript("typeof window.uavrcHost !== 'undefined'", self._on_bridge_watchdog_result)

    def _on_bridge_watchdog_result(self, ready: Any) -> None:
        app = self._current_app()
        if not app:
            return
        st = self._state_for_app(app.app_id)
        if bool(ready):
            if st.bridge_state != "connected":
                self._set_current_bridge_state("connected")
            else:
                st.last_heartbeat_at = _now_iso()
                self._save_runtime_states()
                self._refresh_detail_panel()
                self._refresh_item_text_by_app_id(app.app_id)
            return
        st.last_error = "bridge_watchdog_lost"
        self._save_runtime_states()
        self._set_current_bridge_state("error")

    def _on_bridge_probe_result(self, ready: Any) -> None:
        if bool(ready):
            if self._bridge_probe_timer:
                self._bridge_probe_timer.stop()
            self._set_current_bridge_state("connected")
            self._start_bridge_watchdog()
            return
        # QWebChannel 异步就绪：首次探测失败只保持 connecting，等超时或下次探测
        if self._bridge_probe_timer and self._bridge_probe_timer.isActive():
            QtCore.QTimer.singleShot(
                400,
                lambda: self._page.runJavaScript(
                    "typeof window.uavrcHost !== 'undefined'",
                    self._on_bridge_probe_result,
                ),
            )

    def _mark_bridge_timeout(self) -> None:
        # 超时前再探一次，避免刚注入完就误判
        self._page.runJavaScript("typeof window.uavrcHost !== 'undefined'", self._on_bridge_probe_timeout_result)

    def _on_bridge_probe_timeout_result(self, ready: Any) -> None:
        if bool(ready):
            if self._bridge_probe_timer:
                self._bridge_probe_timer.stop()
            self._set_current_bridge_state("connected")
            self._start_bridge_watchdog()
            return
        app = self._current_app()
        if app:
            st = self._state_for_app(app.app_id)
            st.last_error = "bridge_probe_timeout"
            self._save_runtime_states()
        self._set_current_bridge_state("error")

    @QtCore.Slot(int)
    def _on_app_row(self, row: int) -> None:
        if row < 0 or row >= self._app_list.count():
            return
        app = self._current_app()
        if not app:
            return
        self._show_browser_page()
        st = self._state_for_app(app.app_id)
        st.host_auth_state = "logged_in" if bool((self._auth_user_id_fn() or "").strip()) else "logged_out"
        if self._bridge_watch_timer:
            self._bridge_watch_timer.stop()
        login_raw = self._bridge.getLinkedLogin(app.app_id)
        try:
            login_obj = json.loads(login_raw)
            st.app_login_state = "linked" if bool(login_obj.get("ok")) and bool(login_obj.get("found")) else "not_linked"
        except Exception:
            st.app_login_state = "error"
        self._save_runtime_states()
        self._refresh_detail_panel()
        self._apply_nav_toolbar_texts()
        self._update_detach_window_title()
        if not app.enabled:
            hidden_msg = self._tr(
                '该内置应用已隐藏，点击“显示内置”可恢复。',
                'This built-in app is hidden. Click "Show built-in" to restore.',
            )
            self._show_host_html(
                "<body style='font-family:system-ui;padding:16px;'>"
                f"<p>{html.escape(hidden_msg)}</p>"
                "</body>",
                base_url=app.entry_url,
            )
            return
        self._navigate_to_entry(app.entry_url)


def build_app_management_panel(
    workspace_root: str | Callable[[], str],
    bundled_data_dir: str,
    user_config_dir: str,
    context_fn: Callable[[], Dict[str, Any]],
    auth_user_id_fn: Callable[[], str],
    lang_zh: bool,
    parent=None,
    api_request_fn: Optional[Callable[..., Dict[str, Any]]] = None,
    access_token_fn: Optional[Callable[[], str]] = None,
) -> QtWidgets.QWidget:
    if not WEBENGINE_AVAILABLE:
        return AppManagementPlaceholder(parent)
    return AppManagementWidget(
        workspace_root,
        bundled_data_dir,
        user_config_dir,
        context_fn,
        auth_user_id_fn,
        lang_zh,
        parent,
        api_request_fn=api_request_fn,
        access_token_fn=access_token_fn,
    )
