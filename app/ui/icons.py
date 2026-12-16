"""SVG icon helpers for desktop shell (nav, status, etc.)."""

from __future__ import annotations

from PySide6 import QtCore, QtGui, QtWidgets

try:
    from PySide6.QtSvg import QSvgRenderer
except ImportError:
    QSvgRenderer = None  # type: ignore[misc, assignment]


def _dpr() -> float:
    app = QtWidgets.QApplication.instance()
    dpr = float(app.devicePixelRatio()) if app is not None else 1.0
    return max(1.0, dpr)


def icon_from_svg(svg: str, pixel_size: int = 22) -> QtGui.QIcon:
    dpr = _dpr()
    pw = max(1, int(round(pixel_size * dpr)))
    ph = max(1, int(round(pixel_size * dpr)))
    px = QtGui.QPixmap(pw, ph)
    px.fill(QtCore.Qt.transparent)
    if QSvgRenderer is not None:
        renderer = QSvgRenderer(QtCore.QByteArray(svg.encode("utf-8")))
        if renderer.isValid():
            p = QtGui.QPainter(px)
            p.setRenderHint(QtGui.QPainter.Antialiasing, True)
            renderer.render(p)
            p.end()
            px.setDevicePixelRatio(dpr)
            return QtGui.QIcon(px)
    # Fallback: empty transparent icon
    px.setDevicePixelRatio(dpr)
    return QtGui.QIcon(px)


def nav_icon(key: str, *, selected: bool = False, size: int = 22) -> QtGui.QIcon:
    """Nav icons: idle dark gray; selected = blue primary + light-gray secondary (no near-black)."""""
    if selected:
        stroke = "#2563EB"
        fill = "rgba(37,99,235,0.12)"
        secondary = "#9CA3AF"
        sw = "1.75"
    else:
        stroke = "#1F2937"
        fill = "none"
        secondary = "#1F2937"
        sw = "1.55"

    if key == "device":
        body = (
            f'<rect x="4" y="8" width="16" height="10" rx="2.2" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M8 8 V5.5 H10.2 V8 M13.8 8 V5.5 H16 V8" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<circle cx="12" cy="13" r="1.4" fill="{secondary}"/>'
        )
    elif key == "partition":
        body = (
            f'<rect x="3.5" y="4" width="17" height="16" rx="2" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M3.5 10 H20.5 M10.5 10 V20" fill="none" stroke="{secondary}" stroke-width="{sw}"/>'
            f'<path d="M3.5 15 H10.5" fill="none" stroke="{secondary}" stroke-width="{sw}" opacity="0.9"/>'
        )
    elif key == "image":
        body = (
            f'<rect x="5.5" y="5" width="13" height="10" rx="1.6" fill="{fill}" stroke="{secondary}" stroke-width="{sw}"/>'
            f'<rect x="3.5" y="8.5" width="13" height="10" rx="1.6" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M7 14.5 H13.5" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "memdisk":
        body = (
            f'<rect x="4" y="5" width="16" height="14" rx="2.2" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M7 9.2 H17 M7 12 H17 M7 14.8 H14" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<circle cx="17.2" cy="14.8" r="1.15" fill="{secondary}"/>'
        )
    elif key == "apps":
        cells = []
        for i, (x, y) in enumerate(((4.2, 4.2), (13.0, 4.2), (4.2, 13.0), (13.0, 13.0))):
            if selected:
                # First cell blue filled; others light-gray outline
                if i == 0:
                    f, s = "#2563EB", "#2563EB"
                else:
                    f, s = "none", secondary
            else:
                f, s = "none", stroke
            cells.append(
                f'<rect x="{x}" y="{y}" width="6.8" height="6.8" rx="1.6" fill="{f}" stroke="{s}" stroke-width="{sw}"/>'
            )
        body = "".join(cells)
    elif key == "graph":
        # Knowledge-graph style: center hub + satellite nodes
        hub = "#2563EB" if selected else stroke
        sat = secondary
        body = (
            f'<circle cx="12" cy="12" r="3.2" fill="{fill if selected else "none"}" stroke="{hub}" stroke-width="{sw}"/>'
            f'<circle cx="5.2" cy="7.2" r="2.1" fill="none" stroke="{sat}" stroke-width="{sw}"/>'
            f'<circle cx="18.8" cy="7.5" r="2.1" fill="none" stroke="{sat}" stroke-width="{sw}"/>'
            f'<circle cx="6.2" cy="17.5" r="2.1" fill="none" stroke="{sat}" stroke-width="{sw}"/>'
            f'<circle cx="18.2" cy="17.2" r="2.1" fill="none" stroke="{sat}" stroke-width="{sw}"/>'
            f'<path d="M9.4 10.2 L7 8.4 M14.6 10.3 L17 8.6 M9.6 13.8 L7.6 16 M14.4 13.7 L16.6 15.8" '
            f'fill="none" stroke="{sat}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "hex":
        # Hex viewer: bracketed byte grid
        body = (
            f'<rect x="3.5" y="5" width="17" height="14" rx="2" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M7 9.5 L5.6 12 L7 14.5 M11 9.5 L9.6 12 L11 14.5" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M14 9.5 H17.5 M14 12 H17.5 M14 14.5 H16.4" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "bell":
        # Bell only — 未读红点由顶栏 _msg_unread_label 承担。
        # 以前 SVG 里画死了一颗红点，未读为 0 时铃铛也一直「有提示」。
        body = (
            f'<path d="M6 16.5 V11 a6 6 0 0 1 12 0 V16.5 L20 18.5 H4 Z" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
            f'<path d="M10 21 a2 2 0 0 0 4 0" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "friends":
        # Two people (front figure + shoulder) — 左导航「好友」，造型对应产品原型 Icons.tsx
        body = (
            f'<circle cx="9" cy="8.2" r="3.3" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M3.2 19.6 a5.8 5.8 0 0 1 11.6 0" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<circle cx="17.2" cy="9.2" r="2.3" fill="none" stroke="{secondary}" stroke-width="{sw}"/>'
            f'<path d="M16.2 14.6 a4.6 4.6 0 0 1 4.6 4.4" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "messages":
        # 兼容旧调用点：样式与 bell 相同（红点同样交给宿主层）
        body = (
            f'<path d="M6 16.5 V11 a6 6 0 0 1 12 0 V16.5 L20 18.5 H4 Z" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
            f'<path d="M10 21 a2 2 0 0 0 4 0" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "chat_bubble":
        # Rounded chat bubble with tail at bottom-left
        body = (
            f'<path d="M5 6.5 a2.5 2.5 0 0 1 2.5-2.5 h9 a2.5 2.5 0 0 1 2.5 2.5 V14 a2.5 2.5 0 0 1 -2.5 2.5 H10 L7 19.5 V16.5 H7.5 a2.5 2.5 0 0 1 -2.5 -2.5 Z" '
            f'fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
        )
    elif key == "file_attachment":
        # Paperclip icon
        body = (
            f'<path d="M16.5 6.5 L9 14 a2.5 2.5 0 0 0 3.5 3.5 L19.5 10.5 a5 5 0 0 0 -7 -7 L5.5 10.5 a7.5 7.5 0 0 0 10.5 10.5 L19 18" '
            f'fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    elif key == "add_friend":
        # Person + plus
        body = (
            f'<circle cx="9" cy="8" r="3" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M3.5 18 c0-3 2.5-5 5.5-5 s5.5 2 5.5 5" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<path d="M17 9.5 V15 M13.7 12.25 H20.3" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "share":
        # Share: three nodes linked by two strokes (右上箭头形态)
        body = (
            f'<circle cx="17.5" cy="5.8" r="2.6" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<circle cx="6.5" cy="12" r="2.6" fill="none" stroke="{secondary}" stroke-width="{sw}"/>'
            f'<circle cx="17.5" cy="18.2" r="2.6" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M8.9 10.7 L15.1 7.1 M8.9 13.3 L15.1 16.9" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "copy":
        # Two stacked rounded rects
        body = (
            f'<rect x="8.5" y="8" width="10.5" height="12" rx="2" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M5.5 16 V6 a2 2 0 0 1 2-2 H15" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "download":
        # Tray + down arrow
        body = (
            f'<path d="M12 4 V14.5" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<path d="M8.4 11.2 L12 14.8 L15.6 11.2" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M4.5 17.5 V19 a1.5 1.5 0 0 0 1.5 1.5 H18 a1.5 1.5 0 0 0 1.5-1.5 V17.5" fill="none" stroke="{secondary}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "more":
        # 3 horizontal dots
        body = (
            f'<circle cx="6" cy="12" r="1.6" fill="{secondary}"/>'
            f'<circle cx="12" cy="12" r="1.6" fill="{secondary}"/>'
            f'<circle cx="18" cy="12" r="1.6" fill="{secondary}"/>'
        )
    elif key == "refresh":
        # Circular arrow (reload)
        body = (
            f'<path d="M20 12 a8 8 0 1 1 -2.6 -5.9" fill="none" stroke="{stroke}" '
            f'stroke-width="{sw}" stroke-linecap="round"/>'
            f'<path d="M20.2 4.2 V9.4 H15" fill="none" stroke="{stroke}" '
            f'stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    elif key == "folder":
        # Folder outline
        body = (
            f'<path d="M3.5 7.5 a1.8 1.8 0 0 1 1.8 -1.8 H9.4 L11.4 8 H18.7 '
            f'a1.8 1.8 0 0 1 1.8 1.8 V17 a1.8 1.8 0 0 1 -1.8 1.8 H5.3 '
            f'A1.8 1.8 0 0 1 3.5 17 Z" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw}" stroke-linejoin="round"/>'
        )
    elif key == "trash":
        # Trash can
        body = (
            f'<path d="M4.5 7 H19.5" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<path d="M9.5 7 V5.2 a1.2 1.2 0 0 1 1.2 -1.2 h2.6 a1.2 1.2 0 0 1 1.2 1.2 V7" '
            f'fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
            f'<path d="M6.4 7 L7.3 18.4 a1.8 1.8 0 0 0 1.8 1.6 h5.8 a1.8 1.8 0 0 0 1.8 -1.6 '
            f'L17.6 7" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
            f'<path d="M10.2 10.6 V16.6 M13.8 10.6 V16.6" fill="none" stroke="{secondary}" '
            f'stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "delete":
        # 兼容旧调用点：删除复用垃圾桶造型
        body = (
            f'<path d="M4.5 7 H19.5" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<path d="M9.5 7 V5.2 a1.2 1.2 0 0 1 1.2 -1.2 h2.6 a1.2 1.2 0 0 1 1.2 1.2 V7" '
            f'fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
            f'<path d="M6.4 7 L7.3 18.4 a1.8 1.8 0 0 0 1.8 1.6 h5.8 a1.8 1.8 0 0 0 1.8 -1.6 '
            f'L17.6 7" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
            f'<path d="M10.2 10.6 V16.6 M13.8 10.6 V16.6" fill="none" stroke="{secondary}" '
            f'stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "cloud":
        # Cloud outline
        body = (
            f'<path d="M7.2 18.5 a3.9 3.9 0 0 1 -0.4 -7.8 a5.1 5.1 0 0 1 9.9 -1.1 '
            f'a3.6 3.6 0 0 1 0.7 8.9 Z" fill="{fill}" stroke="{stroke}" '
            f'stroke-width="{sw}" stroke-linejoin="round"/>'
        )
    elif key == "close":
        body = (
            f'<path d="M6.5 6.5 L17.5 17.5 M17.5 6.5 L6.5 17.5" '
            f'fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "search":
        body = (
            f'<circle cx="11" cy="11" r="6" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M16 16 L20 20" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "avatar":
        # Generic user avatar
        body = (
            f'<circle cx="12" cy="9" r="3.5" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M5 19 c0-3.5 3.2-6 7-6 s7 2.5 7 6" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif key == "send":
        # Paper plane
        body = (
            f'<path d="M3 12 L21 4 L17 21 L11 14 L4 13 Z" fill="{fill}" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
        )
    else:
        body = f'<rect x="4" y="4" width="16" height="16" rx="2" fill="{fill}" stroke="{stroke}" stroke-width="{sw}"/>'

    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f"{body}"
        f"</svg>"
    )
    return icon_from_svg(svg, size)


def browser_nav_icon(action: str, *, enabled: bool = True, size: int = 18) -> QtGui.QIcon:
    """Browser chrome icons: back / forward / reload / home / detach / dock."""
    stroke = "#1F2937" if enabled else "#D1D5DB"
    sw = "1.7"
    act = (action or "").strip().lower()
    if act == "back":
        body = f'<path d="M14.5 6 L9 12 L14.5 18" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
    elif act == "forward":
        body = f'<path d="M9.5 6 L15 12 L9.5 18" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
    elif act == "reload":
        body = (
            f'<path d="M7.2 10.2 A5.2 5.2 0 1 1 8.4 16.6" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<path d="M6.2 6.8 L7.4 10.6 L10.8 9" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
        )
    elif act == "home":
        body = (
            f'<path d="M4.8 11.2 L12 5.2 L19.2 11.2" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M7.2 10.2 V18.2 H16.8 V10.2" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linejoin="round"/>'
        )
    elif act == "detach":
        body = (
            f'<rect x="4" y="8" width="12" height="10" rx="1.5" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M10 4 H19 V13" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
            f'<path d="M12.5 10.5 L19 4" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif act == "dock":
        body = (
            f'<rect x="5" y="5" width="14" height="14" rx="1.5" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M5 10 H19" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
        )
    else:
        body = f'<circle cx="12" cy="12" r="6" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def search_icon(*, size: int = 16, stroke_hex: str = "#9CA3AF") -> QtGui.QIcon:
    """Magnifier for plaza search field (muted gray)."""
    sw = "1.8"
    body = (
        f'<circle cx="10.5" cy="10.5" r="5.5" fill="none" stroke="{stroke_hex}" stroke-width="{sw}"/>'
        f'<path d="M15 15 L19.5 19.5" fill="none" stroke="{stroke_hex}" stroke-width="{sw}" '
        f'stroke-linecap="round"/>'
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def mipi_status_icon(kind: str, state: str, size: int = 28) -> QtGui.QIcon:
    """
    MiPi 拓展状态图标。
    kind: addon | driver | device
    state: ok | warn | error | offline | unknown | busy
    """
    st = (state or "unknown").lower()
    kd = (kind or "device").lower()
    if st == "ok":
        accent = "#16A34A"
        soft = "rgba(22,163,74,0.12)"
    elif st == "warn":
        accent = "#CA8A04"
        soft = "rgba(202,138,4,0.12)"
    elif st in {"error", "offline"}:
        accent = "#C62828" if kd == "device" else "#DC2626"
        soft = "rgba(198,40,40,0.10)"
    elif st == "busy":
        accent = "#6B7280"
        soft = "rgba(107,114,128,0.10)"
    else:
        accent = "#9CA3AF"
        soft = "rgba(156,163,175,0.12)"

    sw = "1.55"
    if kd == "addon":
        # 资源包 / 盒子
        body = (
            f'<rect x="4" y="7" width="16" height="12" rx="2" fill="{soft}" stroke="{accent}" stroke-width="{sw}"/>'
            f'<path d="M4 11 H20" fill="none" stroke="{accent}" stroke-width="{sw}"/>'
            f'<path d="M9 7 V5.2 H15 V7" fill="none" stroke="{accent}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    elif kd == "driver":
        # 驱动盾形
        shield = (
            f'<path d="M12 3.5 L18.5 6.2 V11.5 C18.5 15.8 15.6 19.2 12 20.5 C8.4 19.2 5.5 15.8 5.5 11.5 V6.2 Z" '
            f'fill="{soft}" stroke="{accent}" stroke-width="{sw}" stroke-linejoin="round"/>'
        )
        if st == "ok":
            mark = (
                f'<path d="M9.2 12.1 L11.1 14 L15 9.8" fill="none" stroke="{accent}" stroke-width="{sw}" '
                f'stroke-linecap="round" stroke-linejoin="round"/>'
            )
        else:
            mark = (
                f'<path d="M12 9 V13.2 M12 15.6 V15.8" fill="none" stroke="{accent}" stroke-width="{sw}" '
                f'stroke-linecap="round"/>'
            )
        body = shield + mark
    else:
        # MIPI / USB 编程器接入
        body = (
            f'<rect x="5" y="8" width="14" height="9" rx="2" fill="{soft}" stroke="{accent}" stroke-width="{sw}"/>'
            f'<path d="M9 8 V5.8 H11 V8 M13 8 V5.8 H15 V8" fill="none" stroke="{accent}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<circle cx="12" cy="12.5" r="1.6" fill="{accent}"/>'
            f'<path d="M8 17.5 H16" fill="none" stroke="{accent}" stroke-width="{sw}" stroke-linecap="round" opacity="0.7"/>'
        )
        if st == "busy":
            body += (
                f'<circle cx="18.2" cy="6.5" r="2.4" fill="#FFFFFF" stroke="{accent}" stroke-width="1.2"/>'
                f'<path d="M18.2 5.3 V6.5 L19 7.1" fill="none" stroke="{accent}" stroke-width="1.2" stroke-linecap="round"/>'
            )
        elif st == "ok":
            body += f'<circle cx="18.2" cy="6.5" r="2.6" fill="{accent}"/><path d="M17.1 6.5 L17.9 7.3 L19.4 5.7" fill="none" stroke="#FFFFFF" stroke-width="1.3" stroke-linecap="round" stroke-linejoin="round"/>'
        elif st in {"error", "offline"}:
            body += (
                f'<circle cx="18.2" cy="6.5" r="2.6" fill="{accent}"/>'
                f'<path d="M17.2 5.5 L19.2 7.5 M19.2 5.5 L17.2 7.5" fill="none" stroke="#FFFFFF" stroke-width="1.3" stroke-linecap="round"/>'
            )
        elif st == "warn":
            body += (
                f'<circle cx="18.2" cy="6.5" r="2.6" fill="{accent}"/>'
                f'<path d="M18.2 5.2 V6.8 M18.2 7.9 V8.1" fill="none" stroke="#FFFFFF" stroke-width="1.3" stroke-linecap="round"/>'
            )

    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def success_check_icon(size: int = 56) -> QtGui.QIcon:
    """Green success check in a soft circle — membership pay result, etc."""
    stroke = "#16A34A"
    fill = "rgba(22,163,74,0.12)"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 64 64">'
        f'<circle cx="32" cy="32" r="28" fill="{fill}" stroke="{stroke}" stroke-width="2.5"/>'
        f'<path d="M20 33.5 L28.5 41.5 L44.5 24" fill="none" stroke="{stroke}" '
        f'stroke-width="4.2" stroke-linecap="round" stroke-linejoin="round"/>'
        f"</svg>"
    )
    return icon_from_svg(svg, size)


def device_status_icon(state: str, size: int = 18) -> QtGui.QIcon:
    """Device link status: online / warning / offline / unknown."""
    st = (state or "unknown").lower()
    if st == "online":
        stroke = "#16A34A"
        fill = "rgba(22,163,74,0.12)"
        dot = "#16A34A"
        warn_mark = ""
    elif st in {"warning", "degraded", "nocapacity"}:
        stroke = "#CA8A04"
        fill = "rgba(202,138,4,0.12)"
        dot = "#CA8A04"
        # small alert triangle accent
        warn_mark = (
            f'<path d="M18.6 12.2 L20.3 15.6 H16.9 Z" fill="{dot}" stroke="{stroke}" stroke-width="0.6"/>'
            f'<circle cx="18.6" cy="16.85" r="0.55" fill="#FFFFFF"/>'
        )
    elif st == "offline":
        stroke = "#DC2626"
        fill = "rgba(220,38,38,0.10)"
        dot = "#DC2626"
        warn_mark = ""
    else:
        stroke = "#6B7280"
        fill = "rgba(107,114,128,0.10)"
        dot = "#9CA3AF"
        warn_mark = ""

    badge = (
        warn_mark
        if warn_mark
        else f'<circle cx="18.6" cy="16.4" r="1.55" fill="{dot}"/>'
    )
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<rect x="3.5" y="7" width="14.5" height="10" rx="2" fill="{fill}" stroke="{stroke}" stroke-width="1.6"/>'
        f'<path d="M7 7 V4.8 H9.2 V7 M12.3 7 V4.8 H14.5 V7" fill="none" stroke="{stroke}" stroke-width="1.5" stroke-linecap="round"/>'
        f'<circle cx="18.6" cy="16.4" r="3.1" fill="#FFFFFF" stroke="{stroke}" stroke-width="1.3"/>'
        f"{badge}"
        f"</svg>"
    )
    return icon_from_svg(svg, size)


def platform_os_icon(platform: str, size: int = 28) -> QtGui.QIcon:
    """OS mark for device cards: windows / macos / linux / unknown."""
    p = (platform or "").strip().lower()
    if p in {"windows", "win", "win32", "win64"}:
        # Four-pane window mark
        body = (
            '<rect x="3.5" y="3.5" width="7.5" height="7.5" rx="0.8" fill="#2563EB"/>'
            '<rect x="13" y="3.5" width="7.5" height="7.5" rx="0.8" fill="#2563EB" opacity="0.85"/>'
            '<rect x="3.5" y="13" width="7.5" height="7.5" rx="0.8" fill="#2563EB" opacity="0.85"/>'
            '<rect x="13" y="13" width="7.5" height="7.5" rx="0.8" fill="#2563EB" opacity="0.7"/>'
        )
    elif p in {"macos", "mac", "darwin", "osx", "apple"}:
        body = (
            '<path d="M14.8 7.2c-.9.5-1.9.5-2.7 0 .7-1.1 2-1.8 3.2-1.9.1 1.2-.4 2.3-.5 1.9z" fill="#111827"/>'
            '<path d="M16.6 12.2c-.2 2.4 2.1 3.2 2.1 3.2s-1.7 4.7-4 4.7c-1.1 0-1.5-.7-3-.7s-1.9.7-3 .7c-2.2 0-4.9-4-4.9-7.3 0-3.2 2.1-4.9 4-4.9 1.3 0 2.3.9 3.1.9.8 0 2-.9 3.4-.8 1.4.1 2.5.7 3.2 1.8-2.8 1.5-2.3 5.4-.9 2.4z" fill="#111827"/>'
        )
    elif p in {"linux", "ubuntu", "debian"}:
        body = (
            '<circle cx="12" cy="9" r="3.2" fill="none" stroke="#111827" stroke-width="1.5"/>'
            '<path d="M7.5 14.5 C8.5 12.5 10 11.5 12 11.5 C14 11.5 15.5 12.5 16.5 14.5" fill="none" stroke="#111827" stroke-width="1.5" stroke-linecap="round"/>'
            '<circle cx="10.2" cy="8.6" r="0.7" fill="#111827"/>'
            '<circle cx="13.8" cy="8.6" r="0.7" fill="#111827"/>'
            '<ellipse cx="12" cy="18" rx="5.2" ry="2.2" fill="none" stroke="#111827" stroke-width="1.4"/>'
        )
    else:
        body = (
            '<rect x="4" y="6" width="16" height="12" rx="2.2" fill="none" stroke="#6B7280" stroke-width="1.6"/>'
            '<path d="M8 6 V4.5 H10 V6 M14 6 V4.5 H16 V6" fill="none" stroke="#6B7280" stroke-width="1.4" stroke-linecap="round"/>'
            '<circle cx="12" cy="12" r="1.5" fill="#9CA3AF"/>'
        )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def device_action_icon(action: str, size: int = 14) -> QtGui.QIcon:
    """Small icons for unlock / lock / terminate on device cards."""
    act = (action or "").strip().lower()
    stroke = "#111827"
    sw = "1.7"
    if act == "unlock":
        body = (
            f'<rect x="6" y="11" width="12" height="9" rx="1.8" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M8.5 11 V8.2 A3.5 3.5 0 0 1 15.5 8.2" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<circle cx="12" cy="15.2" r="1.2" fill="{stroke}"/>'
        )
    elif act == "lock":
        body = (
            f'<rect x="6" y="11" width="12" height="9" rx="1.8" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M8.5 11 V8.2 A3.5 3.5 0 0 1 15.5 8.2 V11" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<circle cx="12" cy="15.2" r="1.2" fill="{stroke}"/>'
        )
    else:  # terminate / close
        body = (
            f'<circle cx="12" cy="12" r="8" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M9 9 L15 15 M15 9 L9 15" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
        )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def _svg_round_chip_bg(fill: str = "#F3F4F6", radius: float = 6.5) -> str:
    """Soft gray rounded plate behind outline glyphs."""
    return (
        f'<rect x="1.5" y="1.5" width="21" height="21" rx="{radius}" '
        f'fill="{fill}" stroke="#E5E7EB" stroke-width="0.9"/>'
    )


def emmc_u3_channel_icon(channel: str, size: int = 22) -> QtGui.QIcon:
    """
    EMMC U3 PLUS channel marks:
    - light gray rounded plate (shared)
    - channel-colored outline glyph (blue test socket / teal flying-wire)
    Badge keeps its own tinted background so icon and label stay visually separate.
    """
    ch = (channel or "").strip().lower()
    sw = "1.5"
    # Neutral plate — do not tint with channel color (avoids blending into the badge).
    bg = _svg_round_chip_bg("#F3F4F6", radius=6.5)
    if ch in {"driver1", "test", "socket", "test_socket"}:
        stroke = "#2563EB"
        body = bg + (
            f'<rect x="5.2" y="15.4" width="13.6" height="3.6" rx="1.3" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M8 15.4 V16.9 M12 15.4 V16.9 M16 15.4 V16.9" fill="none" stroke="{stroke}" stroke-width="1.25" stroke-linecap="round"/>'
            f'<rect x="7" y="6" width="10" height="7.4" rx="1.5" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<rect x="9.2" y="7.8" width="5.6" height="2.6" rx="0.6" fill="none" stroke="{stroke}" stroke-width="1.25"/>'
            f'<path d="M8.4 12.2 H9.4 M10.4 12.2 H11.4 M12.6 12.2 H13.6 M14.6 12.2 H15.6" fill="none" stroke="{stroke}" stroke-width="1.2" stroke-linecap="round"/>'
        )
    else:
        stroke = "#0F766E"
        body = bg + (
            f'<rect x="4.2" y="13.8" width="6.4" height="5" rx="1.1" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<circle cx="5.9" cy="16.3" r="0.7" fill="none" stroke="{stroke}" stroke-width="1.2"/>'
            f'<circle cx="8.3" cy="16.3" r="0.7" fill="none" stroke="{stroke}" stroke-width="1.2"/>'
            f'<rect x="12.4" y="4.6" width="7.4" height="5.8" rx="1.3" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
            f'<path d="M14 8.2 H15 M16 8.2 H17 M18 8.2 H19" fill="none" stroke="{stroke}" stroke-width="1.15" stroke-linecap="round"/>'
            f'<path d="M10.2 15.2 C12.4 14.1 13.4 11.4 14.8 9.4" fill="none" stroke="{stroke}" stroke-width="{sw}" stroke-linecap="round"/>'
            f'<path d="M9.2 17 C12.4 16.2 14.6 12.8 16.6 10.2" fill="none" stroke="{stroke}" stroke-width="1.4" stroke-linecap="round"/>'
        )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def emmc_isp_plus_icon(size: int = 22) -> QtGui.QIcon:
    """
    EMMC ISP PLUS: amber outline card-reader + chip on light gray rounded plate.
    No Driver1/Driver2 split — single product mark.
    """
    stroke = "#EA580C"
    sw = "1.5"
    bg = _svg_round_chip_bg("#F3F4F6", radius=6.5)
    body = bg + (
        # reader body
        f'<rect x="4.5" y="6.2" width="15" height="11.6" rx="2" fill="none" stroke="{stroke}" stroke-width="{sw}"/>'
        # slot
        f'<path d="M7 9.2 H17" fill="none" stroke="{stroke}" stroke-width="1.35" stroke-linecap="round"/>'
        # eMMC package in slot
        f'<rect x="8.2" y="10.4" width="7.6" height="5" rx="1.1" fill="none" stroke="{stroke}" stroke-width="1.35"/>'
        f'<path d="M9.4 13.6 H10.4 M11.4 13.6 H12.4 M13.4 13.6 H14.4" fill="none" stroke="{stroke}" stroke-width="1.15" stroke-linecap="round"/>'
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def disk_picker_chevron_icon(size: int = 18) -> QtGui.QIcon:
    """Soft gray rounded chip + rounded chevron for device picker."""
    stroke = "#6B7280"
    body = _svg_round_chip_bg("#F3F4F6", radius=7.0) + (
        '<path d="M8.2 10 L12 13.6 L15.8 10" fill="none" '
        f'stroke="{stroke}" stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>'
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def nav_icon_with_badge(base: QtGui.QIcon, count: int, *, size: int = 22) -> QtGui.QIcon:
    """在导航图标右上角叠一个数字红点（count<=0 时原样返回）。

    QListWidgetItem 只能带一个图标，没有独立的角标层；所以红点必须画进
    同一张 pixmap。数字用白字、最小 7px 直径的圆底，两位数时圆底自动变宽。
    """
    n = int(count or 0)
    if n <= 0:
        return base
    text = "99+" if n > 99 else str(n)
    dpr = _dpr()
    px = max(1, int(round(size * dpr)))
    canvas = QtGui.QPixmap(px, px)
    canvas.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(canvas)
    try:
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        base.paint(p, QtCore.QRect(0, 0, px, px))
        # 红点：直径随位数增长，右下角贴齐图标边
        dot_h = max(9.0, size * 0.42) * dpr
        dot_w = dot_h if len(text) == 1 else dot_h + (len(text) - 1) * dot_h * 0.5
        x = px - dot_w
        y = 0.0
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#DC2626"))
        p.drawRoundedRect(QtCore.QRectF(x, y, dot_w, dot_h), dot_h / 2.0, dot_h / 2.0)
        font = p.font()
        font.setPixelSize(max(6, int(dot_h * 0.72)))
        font.setBold(True)
        p.setFont(font)
        p.setPen(QtGui.QColor("#FFFFFF"))
        p.drawText(
            QtCore.QRectF(x, y, dot_w, dot_h),
            int(QtCore.Qt.AlignmentFlag.AlignCenter),
            text,
        )
    finally:
        p.end()
    canvas.setDevicePixelRatio(dpr)
    return QtGui.QIcon(canvas)


def nav_icon_with_dot(base: QtGui.QIcon, *, size: int = 22) -> QtGui.QIcon:
    """在导航图标右上角叠一个 8px 纯红圆点（不显示数字）。

    全局提示只需要回答「有没有新东西」，具体数量放在抽屉与 tooltip 里。
    保留 ``nav_icon_with_badge`` 供已有回归脚本与需要数字的场景使用。
    """
    dpr = _dpr()
    px = max(1, int(round(size * dpr)))
    canvas = QtGui.QPixmap(px, px)
    canvas.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(canvas)
    try:
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        base.paint(p, QtCore.QRect(0, 0, px, px))
        d = max(8.0, size * 0.34) * dpr
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor("#DC2626"))
        # 内缩 1px：贴边画时圆点的右上四分之一会被画布裁掉，看起来像个小月牙。
        p.drawEllipse(QtCore.QRectF(px - d - 1, 1.0, d, d))
    finally:
        p.end()
    canvas.setDevicePixelRatio(dpr)
    return QtGui.QIcon(canvas)


def dot_icon(*, size: int = 14, color_hex: str = "#DC2626") -> QtGui.QIcon:
    """一个纯圆点图标（无底图）。

    用于没有基础字形的位置，例如底部「任务队列」页签：只需要表达「有新结果」，
    不需要先画一个图标再叠点。
    """
    dpr = _dpr()
    px = max(1, int(round(size * dpr)))
    canvas = QtGui.QPixmap(px, px)
    canvas.fill(QtCore.Qt.transparent)
    p = QtGui.QPainter(canvas)
    try:
        p.setRenderHint(QtGui.QPainter.RenderHint.Antialiasing, True)
        d = max(6.0, size * 0.5) * dpr
        p.setPen(QtCore.Qt.PenStyle.NoPen)
        p.setBrush(QtGui.QColor(color_hex))
        p.drawEllipse(QtCore.QRectF((px - d) / 2.0, (px - d) / 2.0, d, d))
    finally:
        p.end()
    canvas.setDevicePixelRatio(dpr)
    return QtGui.QIcon(canvas)


def nav_toggle_icon(points_left: bool, pixel_size: int = 18, stroke_hex: str = "#1F2937") -> QtGui.QIcon:
    """主导航折叠按钮箭头。"""
    if points_left:
        path_d = "M14.2 6.2 L9.8 12 L14.2 17.8"
    else:
        path_d = "M9.8 6.2 L14.2 12 L9.8 17.8"
    svg = (
        f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">'
        f'<path d="{path_d}" fill="none" stroke="{stroke_hex}" '
        'stroke-width="1.7" stroke-linecap="round" stroke-linejoin="round"/>'
        f"</svg>"
    )
    return icon_from_svg(svg, pixel_size)


def trash_icon(*, size: int = 16, stroke_hex: str = "#6B7280") -> QtGui.QIcon:
    """垃圾桶：日志「清空」图标按钮（与页签同一行，不占文字宽度）。"""
    sw = "1.7"
    body = (
        f'<path d="M5 7.5 H19" fill="none" stroke="{stroke_hex}" stroke-width="{sw}" stroke-linecap="round"/>'
        f'<path d="M9.5 7.5 V5.4 H14.5 V7.5" fill="none" stroke="{stroke_hex}" '
        f'stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="M6.8 7.5 L7.7 18.6 A1.4 1.4 0 0 0 9.1 19.9 H14.9 '
        f'A1.4 1.4 0 0 0 16.3 18.6 L17.2 7.5" fill="none" stroke="{stroke_hex}" '
        f'stroke-width="{sw}" stroke-linecap="round" stroke-linejoin="round"/>'
        f'<path d="M10.5 10.8 V16.4 M13.5 10.8 V16.4" fill="none" stroke="{stroke_hex}" '
        f'stroke-width="{sw}" stroke-linecap="round"/>'
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)


def task_stop_icon(*, size: int = 12, stroke_hex: str = "#9CA3AF") -> QtGui.QIcon:
    """任务行尾部的「停止」方块（原型用实心小方块，禁用时淡出）。"""
    body = (
        f'<rect x="6.5" y="6.5" width="11" height="11" rx="2.6" '
        f'fill="none" stroke="{stroke_hex}" stroke-width="1.7"/>'
    )
    svg = f'<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 24 24">{body}</svg>'
    return icon_from_svg(svg, size)
