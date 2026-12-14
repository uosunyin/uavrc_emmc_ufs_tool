"""图标自检：nav_icon 的每个 key 都要画出真实图形，不能退化成默认方框。

默认分支是「一个圆角方框」，也就是用户看到的「按钮没有图标」。
这里对每个 key 渲染出 SVG，和默认分支的 SVG 比对，相同即判定为缺失。
"""

from __future__ import annotations

import os
import sys

os.environ.setdefault("QT_QPA_PLATFORM", "offscreen")
ROOT = r"e:\BD课件\EMMC.DESIGN"
sys.path[:0] = [ROOT, os.path.join(ROOT, "app")]

from PySide6 import QtWidgets  # noqa: E402

_ = QtWidgets.QApplication.instance() or QtWidgets.QApplication(sys.argv[:1])

from ui.icons import icon_from_svg, nav_icon  # noqa: E402

REQUIRED = [
    # 导航
    "device", "partition", "image", "memdisk", "apps", "graph", "hex",
    "bell", "friends", "messages",
    # 动作
    "add_friend", "share", "copy", "download", "more", "close", "search",
    "avatar", "send", "chat_bubble", "file_attachment",
    # 本轮补的
    "delete", "trash", "refresh", "folder", "cloud",
]

# 默认分支的图形（未知 key 落到这里）
fallback_paths = []


def _keys_in_nav_icon() -> list[str]:
    import ast

    src = open(os.path.join(ROOT, "app", "ui", "icons.py"), encoding="utf-8").read()
    tree = ast.parse(src)
    fn = next(n for n in ast.walk(tree) if isinstance(n, ast.FunctionDef) and n.name == "nav_icon")
    out = []
    for n in ast.walk(fn):
        if isinstance(n, ast.Compare) and isinstance(n.left, ast.Name) and n.left.id == "key":
            for c in n.comparators:
                if isinstance(c, ast.Constant) and isinstance(c.value, str):
                    out.append(c.value)
    return sorted(set(out))


def main() -> int:
    unknown_key = "__definitely_not_a_known_key__"
    fb = nav_icon(unknown_key, size=24)
    fb_img = fb.pixmap(24, 24).toImage()

    fails = []
    for k in _keys_in_nav_icon():
        img = nav_icon(k, size=24).pixmap(24, 24).toImage()
        if img.isNull():
            fails.append((k, "null icon"))
        elif img == fb_img:
            fails.append((k, "renders as fallback box"))

    for k in REQUIRED:
        if k not in _keys_in_nav_icon():
            fails.append((k, "key has no branch in nav_icon"))

    if fails:
        for k, why in fails:
            print(f"FAIL {k}: {why}")
        return 1
    print(f"ALL PASSED ({len(_keys_in_nav_icon())} nav_icon keys render distinct glyphs)")
    return 0


if __name__ == "__main__":
    sys.exit(main())
