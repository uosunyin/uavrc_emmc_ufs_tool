"""会话里的「云端 / 设备 / 链接」动作：内嵌面板与弹窗共用的一套实现。

为什么单独一个模块：``friends_page`` 与 ``messages_page`` 都要处理「选中云端对象
→ 发给好友」，各写一遍就会出现「弹窗里点了没反应」这类只在一边出现的 bug。
这里不依赖任何一个页面，只吃宿主给的回调。

宿主上下文（``host_ctx``）里用到的键：

- ``pick_cloud_objects() -> [ {ref_id, title, size_bytes, entity_id, ...} ]``
- ``cloud_entity_names``：``entity_id → 设备名``，可以是 dict，也可以是返回 dict 的函数
  （早期版本把方法直接塞进来，``dict(method)`` 会抛 TypeError）
- ``device_archives``：文件图谱里的设备档案列表（``FileGraphStore.list_entities``），
  可以直接给列表，也可以给返回列表的函数
- ``resolve_entity_share(kind, entity_id) -> (ref_id, title, extra)``：把档案解析成
  分享字段（档案下没有云端引用时 ``ref_id`` 为空）
- ``entity_type_label(type) -> str``：档案类型的显示名
"""
from __future__ import annotations

from typing import Any, Callable, Dict, List, Optional

from PySide6 import QtGui, QtWidgets

from ui.cloud_picker import pick_cloud_objects, pick_device_archive


def resolve_entity_names(host_ctx: Dict[str, Any]) -> Dict[str, str]:
    """``cloud_entity_names`` → dict（兼容「直接给 dict」与「给回调」两种形态）。"""
    raw = (host_ctx or {}).get("cloud_entity_names")
    try:
        value = raw() if callable(raw) else raw
    except Exception:
        return {}
    return dict(value) if isinstance(value, dict) else {}


def resolve_device_text(host_ctx: Dict[str, Any]) -> str:
    """``current_device_info`` → 设备档案摘要（兼容 callable 与字符串）。

    旧的「设备档案」按钮用它把全部档案拼成一段文字；现在改成选一个档案、按分享
    卡片发，所以宿主不再提供这个键。这里保留函数是为了兼容外部调用点。
    """
    raw = (host_ctx or {}).get("current_device_info")
    try:
        value = raw() if callable(raw) else raw
    except Exception:
        return ""
    if isinstance(value, dict):
        return " · ".join(f"{k}={v}" for k, v in value.items() if v not in (None, ""))
    return str(value or "")


def resolve_device_archives(host_ctx: Dict[str, Any]) -> List[dict]:
    """``device_archives`` → 设备档案列表（兼容「直接给列表」与「给回调」两种形态）。"""
    raw = (host_ctx or {}).get("device_archives")
    try:
        value = raw() if callable(raw) else raw
    except Exception:
        return []
    if not isinstance(value, (list, tuple)):
        return []
    return [dict(x) for x in value if isinstance(x, dict)]


def resolve_entity_share(
    host_ctx: Dict[str, Any], entity_id: str
) -> Dict[str, Any]:
    """把设备档案解析成分享要的 ``{file_ref, title, extra}``。

    宿主的 ``resolve_entity_share`` 负责「这个档案下有没有云端引用」：有就返回
    ``vault:<ref_id>``，没有就留空——档案可能一个文件都没上云，此时后端按
    ``extra.entity_id`` 授权，接收侧照样能看、能保存。
    """
    eid = str(entity_id or "")
    resolver = (host_ctx or {}).get("resolve_entity_share")
    if not eid or not callable(resolver):
        return {"file_ref": "", "title": "", "extra": {"entity_id": eid} if eid else {}}
    try:
        ref_id, title, extra = resolver("entity", eid)
    except Exception:
        return {"file_ref": "", "title": "", "extra": {"entity_id": eid}}
    merged: Dict[str, Any] = {"entity_id": eid}
    merged.update({k: v for k, v in dict(extra or {}).items() if v not in (None, "")})
    return {
        "file_ref": f"vault:{ref_id}" if ref_id else "",
        "title": str(title or ""),
        "extra": merged,
    }


def _archive_share_gate(
    host: QtWidgets.QWidget,
    host_ctx: Dict[str, Any],
    eid: str,
    t_fn: Callable[[str, str], str],
) -> bool:
    """分享前的两个前置条件：档案已上云、档案下有云端文件。

    分享的内容只包含云端文件，所以不满足时**拦住**而不是发一张空卡片；同时给出
    「现在上传」，用户不必先跑去文件图谱操作一遍再回来。
    没有 ``archive_share_check``（旧宿主）时直接放行，保持向后兼容。
    """
    checker = (host_ctx or {}).get("archive_share_check")
    if not callable(checker):
        return True
    try:
        check = checker(eid) or {}
    except Exception:  # noqa: BLE001
        return True
    if check.get("ok"):
        return True
    reason = str(check.get("reason") or "")
    if reason == "not_logged_in":
        _notice(host, t_fn("请先登录云账号再分享设备档案", "Sign in to your cloud account before sharing"))
        return False
    if reason not in {"not_uploaded", "no_cloud_files"}:
        return True

    text = (
        t_fn(
            "这个设备档案还没有上云，无法分享。请先把档案上传到云端。",
            "This device archive is not in the cloud yet. Upload it first.",
        )
        if reason == "not_uploaded"
        else t_fn(
            "这个设备档案下没有云端文件，无法分享。请先把档案里的文件上传到云端。",
            "This device archive has no cloud files. Upload its files first.",
        )
    )
    box = QtWidgets.QMessageBox(host)
    box.setWindowTitle(t_fn("无法分享", "Cannot share"))
    box.setText(text)
    box.setIcon(QtWidgets.QMessageBox.Icon.Information)
    upload_btn = box.addButton(t_fn("现在上传", "Upload now"), QtWidgets.QMessageBox.ButtonRole.AcceptRole)
    box.addButton(t_fn("取消", "Cancel"), QtWidgets.QMessageBox.ButtonRole.RejectRole)
    box.exec()
    if box.clickedButton() is not upload_btn:
        return False
    uploader = (host_ctx or {}).get("archive_upload_now")
    if not callable(uploader):
        return False
    try:
        ok = bool(uploader(eid))
    except Exception as e:  # noqa: BLE001
        _notice(host, t_fn(f"上传失败：{e}", f"Upload failed: {e}"))
        return False
    if not ok:
        return False
    # 上传完重新校验一次：可能只传了部分文件，或 profile 还没推上去。
    try:
        again = checker(eid) or {}
    except Exception:  # noqa: BLE001
        return False
    if not again.get("ok"):
        _notice(
            host,
            t_fn(
                "上传后仍缺少云端文件，请检查文件图谱里的上传结果",
                "Still no cloud files after uploading. Check the file graph upload result.",
            ),
        )
        return False
    return True


def pick_device_for_share(
    host: QtWidgets.QWidget,
    host_ctx: Dict[str, Any],
    t_fn: Callable[[str, str], str],
) -> Optional[dict]:
    """弹出设备档案选择器，返回选中的档案（含解析好的分享字段）。

    以前这个按钮把**全部**档案拼成一段文字发出去：好友收到一坨摘要，既分不清是
    哪一个，也没法下载。现在选一个，按分享卡片发。
    """
    archives = resolve_device_archives(host_ctx)
    if not archives:
        _notice(
            host,
            t_fn(
                "当前没有设备档案（文件图谱里还没有设备）",
                "No device archives yet (none in the file graph)",
            ),
        )
        return None
    type_label = (host_ctx or {}).get("entity_type_label")
    try:
        picked = pick_device_archive(
            host,
            items=archives,
            type_label=type_label if callable(type_label) else None,
            t_fn=t_fn,
            title=t_fn("分享设备档案", "Share a device archive"),
        )
    except Exception as e:  # noqa: BLE001
        _notice(host, t_fn(f"打开设备档案选择器失败：{e}", f"Could not open the archive picker: {e}"))
        return None
    if not picked:
        return None
    eid = str(picked.get("id") or "")
    if not _archive_share_gate(host, host_ctx, eid, t_fn):
        return None
    resolved = resolve_entity_share(host_ctx, eid)
    name = str(picked.get("name") or eid)
    extra = dict(resolved.get("extra") or {})
    extra["title"] = resolved.get("title") or name
    extra["entity_name"] = name
    # 文件数与大小全部来自解析器（云端清单）：分享只带云端文件，不能拿选择器
    # 里的本地全量文件数兜底，否则卡片会把没上云的文件也算进去。
    return {
        "entity_id": eid,
        "title": name,
        "file_ref": str(resolved.get("file_ref") or ""),
        "extra": extra,
    }


def pick_cloud_for_share(
    host: QtWidgets.QWidget,
    host_ctx: Dict[str, Any],
    t_fn: Callable[[str, str], str],
) -> List[dict]:
    """弹出云端对象选择器；没有对象 / 用户取消 / 出错都返回空列表。

    出错时不静默：选择器打不开必须有可读提示，否则用户只看到「点了没反应」。
    """
    lister = (host_ctx or {}).get("pick_cloud_objects")
    if not callable(lister):
        _notice(host, t_fn("云端没有可分享的对象，请先在文件图谱上传",
                           "No cloud objects to share. Upload from the file graph first."))
        return []
    try:
        objs = lister() or []
    except Exception as e:  # noqa: BLE001
        _notice(host, t_fn(f"读取云端对象失败：{e}", f"Could not read cloud objects: {e}"))
        return []
    if not objs:
        _notice(host, t_fn("云端没有可分享的对象", "No cloud objects to share"))
        return []
    try:
        return pick_cloud_objects(
            host,
            items=objs,
            entity_names=resolve_entity_names(host_ctx),
            t_fn=t_fn,
            multi=True,
            title=t_fn("分享云端镜像", "Share a cloud image"),
        )
    except Exception as e:  # noqa: BLE001
        _notice(host, t_fn(f"打开云端选择器失败：{e}", f"Could not open the cloud picker: {e}"))
        return []


def share_extra_for(obj: dict) -> Dict[str, Any]:
    """分享消息的 ``extra``：大小 / 文件数 / 标题 / 所属设备。

    ``entity_id`` 必须带上：接收侧要显示「这个文件属于哪个设备档案」，
    「保存到我的云盘」也靠它按档案授权。
    """
    obj = obj or {}
    title = str(obj.get("title") or obj.get("ref_id") or "")
    extra: Dict[str, Any] = {
        "file_count": int(obj.get("file_count") or 1),
        "total_bytes": int(obj.get("size_bytes") or 0),
        "title": title,
    }
    entity_id = str(obj.get("entity_id") or "")
    if entity_id:
        extra["entity_id"] = entity_id
    return extra


def share_row_from_payload(payload: dict) -> Dict[str, Any]:
    """消息 payload → 云端动作要的行结构（ref_id / title / entity / raw）。

    内嵌面板与弹窗都用它，避免两处解析不一致（一处能存、一处说没有对象）。
    """
    payload = payload or {}
    ref = str(payload.get("file_ref") or "")
    extra = payload.get("extra") if isinstance(payload.get("extra"), dict) else {}
    ref_id = ref[6:] if ref.startswith("vault:") else ""
    return {
        "ref_id": ref_id,
        "title": str(extra.get("title") or payload.get("body") or ref_id),
        "size_text": "",
        "raw": extra,
        "entity_id": str(extra.get("entity_id") or ""),
        # 回执要按消息 id 记账（哪一条被下载 / 保存了），不是按 ref。
        "message_id": str(payload.get("id") or ""),
        "peer_id": str(
            extra.get("peer_id")
            or payload.get("from_user")
            or payload.get("peer_id")
            or ""
        ),
    }


def _notice(host: Optional[QtWidgets.QWidget], text: str) -> None:
    """在宿主窗口上给一句提示（没有宿主就退化成鼠标旁的气泡）。"""
    if isinstance(host, QtWidgets.QWidget) and host.isVisible():
        box = QtWidgets.QMessageBox(host)
        box.setText(text)
        box.setIcon(QtWidgets.QMessageBox.Icon.Information)
        box.exec()
        return
    QtWidgets.QToolTip.showText(QtGui.QCursor.pos(), text)
