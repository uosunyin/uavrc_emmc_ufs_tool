"""保存好友分享对象时的目标选择：作为单独文件，还是挂到自己的某个设备档案下。

为什么单独一个弹层：同名文件在「我的云端」里本来就难区分，保存时再默默按分享者
的设备归位，用户根本不知道副本去了哪儿。这里让接收方自己决定：
默认单独文件（不污染任何设备档案的文件清单），需要时才选一个设备档案。

注意「设备」指文件图谱中的**设备档案**（entity），不是此刻插着的物理磁盘。
"""
from __future__ import annotations

from typing import Callable, Dict, Optional

from PySide6 import QtCore, QtWidgets

from ui import theme

GAP_SM = 8
GAP_MD = 12
GAP_LG = 16


class SaveTargetDialog(QtWidgets.QDialog):
    """单选「单独文件 / 关联设备档案」+ 设备档案下拉；``target()`` 返回选择结果。

    ``archive_mode`` 是给「好友分享了一整个设备档案」用的：对方默认要把整份档案
    变成自己的一个档案，所以默认项从「单独文件」换成「新建档案」，并多一个可改的
    档案名输入框（默认填分享来的档案名）。
    """

    def __init__(
        self,
        *,
        entity_names: Optional[Dict[str, str]] = None,
        t_fn: Callable[[str, str], str] = lambda zh, en: zh,
        title: str = "",
        archive_mode: bool = False,
        default_name: str = "",
        parent=None,
    ) -> None:
        super().__init__(parent)
        self._t = t_fn
        self._entity_names = dict(entity_names or {})
        self._archive_mode = bool(archive_mode)
        self.setModal(True)
        self.setWindowTitle(
            self._t("另存设备档案", "Save the device archive")
            if self._archive_mode
            else self._t("保存到我的云盘", "Save to my cloud")
        )
        self.setMinimumWidth(420)

        lay = QtWidgets.QVBoxLayout(self)
        lay.setContentsMargins(GAP_LG, GAP_LG, GAP_LG, GAP_LG)
        lay.setSpacing(GAP_MD)

        head = QtWidgets.QLabel(title or self._t("选择保存方式", "Choose how to save"))
        head.setObjectName(theme.PAGE_TITLE)
        head.setWordWrap(True)
        lay.addWidget(head)

        self._standalone = QtWidgets.QRadioButton(
            self._t("新建设备档案（推荐）", "Create a new device archive (recommended)")
            if self._archive_mode
            else self._t(
                "作为单独文件保存（不关联设备档案）",
                "Save as a standalone file (no device archive)",
            )
        )
        self._standalone.setChecked(True)
        lay.addWidget(self._standalone)

        # 档案名：只有「新建」时才用得上，并入已有档案时由那个档案的名字决定。
        name_row = QtWidgets.QHBoxLayout()
        name_row.setContentsMargins(0, 0, 0, 0)
        name_row.setSpacing(GAP_SM)
        name_lbl = QtWidgets.QLabel(self._t("档案名称", "Archive name"))
        name_lbl.setObjectName(theme.FORM_LABEL)
        name_row.addWidget(name_lbl)
        self._name_edit = QtWidgets.QLineEdit(str(default_name or ""))
        self._name_edit.setObjectName(theme.FORM_INPUT)
        self._name_edit.setFixedHeight(32)
        self._name_edit.setPlaceholderText(
            self._t("留空则沿用分享来的档案名", "Leave empty to reuse the shared name")
        )
        name_row.addWidget(self._name_edit, 1)
        lay.addLayout(name_row)
        name_lbl.setVisible(self._archive_mode)
        self._name_edit.setVisible(self._archive_mode)

        self._device = QtWidgets.QRadioButton(
            self._t("并入我的已有设备档案", "Merge into one of my device archives")
            if self._archive_mode
            else self._t("关联到我的设备档案", "Link to one of my device archives")
        )
        lay.addWidget(self._device)

        self._combo = QtWidgets.QComboBox()
        self._combo.setObjectName(theme.FORM_INPUT)
        self._combo.setFixedHeight(32)
        for eid, name in self._entity_names.items():
            self._combo.addItem(str(name or eid), str(eid))
        self._combo.setEnabled(False)
        lay.addWidget(self._combo)

        hint = QtWidgets.QLabel(
            self._t(
                "关联设备档案后，文件会出现在该档案的云端清单里；单独文件只在我的云盘中。",
                "Linked files show up under that device archive's cloud list; standalone files stay in My Cloud only.",
            )
        )
        hint.setObjectName(theme.PAGE_DESC)
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self._no_device = QtWidgets.QLabel(
            self._t(
                "还没有可关联的设备档案（文件图谱里还没有设备）",
                "No device archive to link yet (none in the file graph)",
            )
        )
        self._no_device.setObjectName(theme.PANE_EMPTY_HINT)
        lay.addWidget(self._no_device)

        btns = QtWidgets.QHBoxLayout()
        btns.setContentsMargins(0, 0, 0, 0)
        btns.setSpacing(GAP_SM)
        btns.addStretch(1)
        cancel = QtWidgets.QPushButton(self._t("取消", "Cancel"))
        cancel.setObjectName(theme.BTN_GHOST)
        cancel.setFixedHeight(32)
        cancel.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        cancel.clicked.connect(self.reject)
        btns.addWidget(cancel)
        ok = QtWidgets.QPushButton(self._t("保存", "Save"))
        ok.setObjectName(theme.BTN_PRIMARY)
        ok.setFixedHeight(32)
        ok.setCursor(QtCore.Qt.CursorShape.PointingHandCursor)
        ok.clicked.connect(self.accept)
        btns.addWidget(ok)
        lay.addLayout(btns)

        self._device.toggled.connect(self._combo.setEnabled)
        # 档案模式下「新建」与「并入」互斥：只有新建时档案名才生效。
        self._device.toggled.connect(self._name_edit.setDisabled)
        has_devices = self._combo.count() > 0
        self._device.setEnabled(has_devices)
        self._no_device.setVisible(not has_devices)

    def archive_name(self) -> str:
        """新建档案时用的名字（并入时返回空串）。"""
        if self._device.isChecked() and self._combo.count() > 0:
            return ""
        return str(self._name_edit.text() or "").strip()

    def target(self) -> Dict[str, str]:
        if self._device.isChecked() and self._combo.count() > 0:
            return {"target_entity_id": str(self._combo.currentData() or ""), "name": ""}
        return {"target_entity_id": "", "name": self.archive_name()}


def ask_save_target(
    host: Optional[QtWidgets.QWidget],
    *,
    entity_names: Optional[Dict[str, str]] = None,
    t_fn: Callable[[str, str], str] = lambda zh, en: zh,
    title: str = "",
    archive_mode: bool = False,
    default_name: str = "",
) -> Optional[Dict[str, str]]:
    """弹出保存方式选择；返回 ``{"target_entity_id", "name"}``，取消返回 None。"""
    dlg = SaveTargetDialog(
        entity_names=entity_names,
        t_fn=t_fn,
        title=title,
        archive_mode=archive_mode,
        default_name=default_name,
        parent=host,
    )
    if dlg.exec() != QtWidgets.QDialog.DialogCode.Accepted:
        return None
    return dlg.target()
