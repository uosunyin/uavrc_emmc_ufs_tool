from __future__ import annotations

import json
import os
from dataclasses import dataclass
from typing import Any, List

from PySide6.QtCore import QUrl


@dataclass(frozen=True)
class AllowlistEntry:
    host: str
    path_prefix: str
    require_https: bool = True

    def matches(self, url: QUrl) -> bool:
        if not url.isValid():
            return False
        scheme = (url.scheme() or "").lower()
        if self.require_https and scheme != "https":
            return False
        host = (url.host() or "").lower()
        if host != self.host.lower():
            return False
        path = url.path() or "/"
        if not path.startswith(self.path_prefix):
            return False
        return True


class NavigationAllowlist:
    def __init__(self, entries: List[AllowlistEntry]):
        self._entries = tuple(entries)

    @classmethod
    def load_merged(cls, bundled_path: str, user_override_path: str | None = None) -> NavigationAllowlist:
        entries: List[AllowlistEntry] = []
        seen: set[tuple[str, str, bool]] = set()

        def add_from_obj(data: Any) -> None:
            if not isinstance(data, dict):
                return
            raw = data.get("entries")
            if not isinstance(raw, list):
                return
            for it in raw:
                if not isinstance(it, dict):
                    continue
                h = str(it.get("host", "")).strip().lower()
                p = str(it.get("path_prefix", "")).strip()
                if not h or not p.startswith("/"):
                    continue
                rh = bool(it.get("require_https", True))
                key = (h, p, rh)
                if key in seen:
                    continue
                seen.add(key)
                entries.append(AllowlistEntry(host=h, path_prefix=p, require_https=rh))

        if os.path.isfile(bundled_path):
            with open(bundled_path, encoding="utf-8-sig") as f:
                add_from_obj(json.load(f))
        if user_override_path and os.path.isfile(user_override_path):
            with open(user_override_path, encoding="utf-8-sig") as f:
                add_from_obj(json.load(f))

        return cls(entries)

    def reload_merged(self, bundled_path: str, user_override_path: str | None = None) -> int:
        """原地重载（保留同一对象引用，供 WebEnginePage 继续使用）。"""
        other = NavigationAllowlist.load_merged(bundled_path, user_override_path)
        self._entries = other._entries
        return len(self._entries)

    def allows(self, url: QUrl) -> bool:
        return any(e.matches(url) for e in self._entries)

    @property
    def entry_count(self) -> int:
        return len(self._entries)
