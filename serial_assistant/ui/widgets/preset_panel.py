"""参数预设面板：把一组串口/显示/发送参数存成名字，一键复现。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import (
    QAbstractItemView,
    QHBoxLayout,
    QLabel,
    QListWidget,
    QListWidgetItem,
    QPushButton,
    QVBoxLayout,
    QWidget,
)


class PresetPanel(QWidget):
    apply_requested = Signal(str)
    delete_requested = Signal(str)
    save_requested = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        hint = QLabel("保存串口参数、显示方式与发送选项，换设备时一键还原。")
        hint.setProperty("role", "faint")
        hint.setWordWrap(True)
        lay.addWidget(hint)

        self.list = QListWidget()
        self.list.setSelectionMode(QAbstractItemView.SelectionMode.SingleSelection)
        self.list.setAlternatingRowColors(False)
        self.list.itemDoubleClicked.connect(self._on_double_click)
        lay.addWidget(self.list, 1)

        row = QHBoxLayout()
        row.setSpacing(8)
        self.btn_apply = QPushButton("应用")
        self.btn_apply.setProperty("variant", "primary")
        row.addWidget(self.btn_apply)
        self.btn_save = QPushButton("保存当前…")
        row.addWidget(self.btn_save)
        self.btn_delete = QPushButton("删除")
        self.btn_delete.setProperty("variant", "danger")
        row.addWidget(self.btn_delete)
        lay.addLayout(row)

        self.btn_apply.clicked.connect(self._emit_apply)
        self.btn_delete.clicked.connect(self._emit_delete)
        self.btn_save.clicked.connect(self.save_requested.emit)
        self.list.currentItemChanged.connect(self._update_buttons)

    def set_names(self, names: list[str], select: str | None = None) -> None:
        self.list.blockSignals(True)
        self.list.clear()
        for name in names:
            item = QListWidgetItem(name)
            item.setData(Qt.ItemDataRole.UserRole, name)
            self.list.addItem(item)
            if select and name == select:
                self.list.setCurrentItem(item)
        if self.list.currentItem() is None and names:
            self.list.setCurrentRow(0)
        self.list.blockSignals(False)
        self._update_buttons()

    def current_name(self) -> str | None:
        item = self.list.currentItem()
        return item.data(Qt.ItemDataRole.UserRole) if item else None

    def _update_buttons(self, *_args) -> None:
        has = self.current_name() is not None
        self.btn_apply.setEnabled(has)
        self.btn_delete.setEnabled(has)

    def _on_double_click(self, item: QListWidgetItem) -> None:
        name = item.data(Qt.ItemDataRole.UserRole)
        if name:
            self.apply_requested.emit(name)

    def _emit_apply(self) -> None:
        name = self.current_name()
        if name:
            self.apply_requested.emit(name)

    def _emit_delete(self) -> None:
        name = self.current_name()
        if name:
            self.delete_requested.emit(name)
