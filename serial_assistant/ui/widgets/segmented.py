"""分段选择控件（文本 / HEX 这类二选一）。"""

from __future__ import annotations

from PySide6.QtCore import Qt, Signal
from PySide6.QtWidgets import QButtonGroup, QFrame, QHBoxLayout, QPushButton, QWidget


class SegmentedControl(QFrame):
    changed = Signal(str)

    def __init__(
        self,
        options: list[tuple[str, str]],
        current: str | None = None,
        parent: QWidget | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("role", "segwrap")
        lay = QHBoxLayout(self)
        lay.setContentsMargins(2, 2, 2, 2)
        lay.setSpacing(2)
        self._group = QButtonGroup(self)
        self._group.setExclusive(True)
        self._buttons: dict[str, QPushButton] = {}
        for key, label in options:
            btn = QPushButton(label)
            btn.setCheckable(True)
            btn.setProperty("variant", "seg")
            btn.setCursor(Qt.CursorShape.PointingHandCursor)
            btn.clicked.connect(lambda _=False, k=key: self._select(k, emit=True))
            self._group.addButton(btn)
            lay.addWidget(btn)
            self._buttons[key] = btn
        self._current = ""
        self._select(current or options[0][0], emit=False)

    def _select(self, key: str, emit: bool) -> None:
        btn = self._buttons.get(key)
        if btn is None or key == self._current:
            return
        self._current = key
        btn.setChecked(True)
        if emit:
            self.changed.emit(key)

    def current(self) -> str:
        return self._current

    def set_current(self, key: str) -> None:
        self._select(key, emit=False)
