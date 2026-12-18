"""通用数据视图：标题栏 + 工具区 + 只读等宽文本区。

性能相关的约定：
- 只提供「整块追加」接口，调用方负责按帧率聚合，视图本身不逐条刷新；
- 用 setMaximumBlockCount 把内存和排版开销封顶，超出的旧行自动出队；
- 文本区始终 NoWrap + 关闭撤销栈，避免长行换行排版的 O(n²) 行为。
"""

from __future__ import annotations

from PySide6.QtCore import Qt
from PySide6.QtGui import QAction, QGuiApplication
from PySide6.QtWidgets import (
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QLabel,
    QMenu,
    QPlainTextEdit,
    QVBoxLayout,
    QWidget,
)

from ..theme import C
from .textfeed import append_colored


class DataView(QFrame):
    def __init__(
        self,
        title: str,
        parent: QWidget | None = None,
        *,
        console_name: str = "console",
        placeholder: str = "",
        text_color: str | None = None,
        stamp_color: str | None = None,
    ) -> None:
        super().__init__(parent)
        self.setProperty("role", "panel")
        self._autoscroll = True
        self._at_line_start = True
        self._max_lines = 5000
        self._text_color = text_color or C["rx"]
        self._stamp_color = stamp_color or C["ok"]

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(8)

        head = QHBoxLayout()
        head.setSpacing(8)
        self.title = QLabel(title)
        self.title.setObjectName("viewTitle")
        head.addWidget(self.title)

        self.header = QHBoxLayout()
        self.header.setSpacing(8)
        head.addLayout(self.header)
        head.addStretch(1)

        # 右对齐工具区：调用方往里加按钮，不会把左侧控件挤变形
        self.tools = QHBoxLayout()
        self.tools.setSpacing(4)
        head.addLayout(self.tools)

        self.badge = QLabel("")
        self.badge.setProperty("role", "badge")
        self.badge.hide()
        head.addWidget(self.badge)
        outer.addLayout(head)

        self.console = QPlainTextEdit()
        self.console.setObjectName(console_name)
        self.console.setReadOnly(True)
        self.console.setUndoRedoEnabled(False)
        self.console.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.console.setMaximumBlockCount(self._max_lines)
        self.console.setFrameShape(QFrame.Shape.NoFrame)
        self.console.setCenterOnScroll(False)
        self.console.setPlaceholderText(placeholder)
        self.console.setContextMenuPolicy(Qt.ContextMenuPolicy.CustomContextMenu)
        self.console.customContextMenuRequested.connect(self._show_menu)
        outer.addWidget(self.console, 1)

    # ------------------------------------------------------------------ 追加
    def append_text(self, text: str, stamp: str = "") -> None:
        """追加一段文本；``stamp`` 是行首时间戳，用另一种颜色单独渲染。"""
        if not text and not stamp:
            return
        sb = self.console.verticalScrollBar()
        keep = sb.value()
        append_colored(self.console, text, self._text_color, stamp, self._stamp_color)
        self._at_line_start = (text or stamp).endswith("\n")
        if self._autoscroll:
            sb.setValue(sb.maximum())
        else:
            sb.setValue(keep)

    @property
    def at_line_start(self) -> bool:
        return self._at_line_start

    def insert_break_if_needed(self) -> None:
        if not self._at_line_start:
            self.append_text("\n")

    # ------------------------------------------------------------------ 设置
    def set_autoscroll(self, on: bool) -> None:
        self._autoscroll = on
        if on:
            sb = self.console.verticalScrollBar()
            sb.setValue(sb.maximum())

    def set_max_lines(self, lines: int) -> None:
        self._max_lines = max(100, int(lines))
        self.console.setMaximumBlockCount(self._max_lines)

    def set_badge(self, text: str) -> None:
        if text:
            self.badge.setText(text)
            self.badge.show()
        else:
            self.badge.hide()

    def clear(self) -> None:
        self.console.clear()
        self._at_line_start = True
        self.badge.hide()

    def text(self) -> str:
        return self.console.toPlainText()

    def line_count(self) -> int:
        return self.console.blockCount()

    # ------------------------------------------------------------------ 便捷操作
    def copy_all(self) -> None:
        QGuiApplication.clipboard().setText(self.console.toPlainText())

    def save_as(self, default_name: str = "output.txt", parent: QWidget | None = None) -> str | None:
        path, _ = QFileDialog.getSaveFileName(
            parent or self, "保存内容", default_name, "文本文件 (*.txt *.log);;所有文件 (*)"
        )
        if not path:
            return None
        try:
            with open(path, "w", encoding="utf-8", newline="\n") as fh:
                fh.write(self.console.toPlainText())
        except OSError as exc:
            self.set_badge(f"保存失败：{exc}")
            return None
        return path

    def _show_menu(self, pos) -> None:
        menu = QMenu(self)
        act_copy_sel = QAction("复制选中", menu)
        act_copy_sel.setEnabled(bool(self.console.textCursor().hasSelection()))
        act_copy_sel.triggered.connect(self.console.copy)
        menu.addAction(act_copy_sel)
        act_copy_all = QAction("复制全部", menu)
        act_copy_all.triggered.connect(self.copy_all)
        menu.addAction(act_copy_all)
        menu.addSeparator()
        act_save = QAction("另存为…", menu)
        act_save.triggered.connect(lambda: self.save_as("output.txt", self))
        menu.addAction(act_save)
        menu.addSeparator()
        act_clear = QAction("清空", menu)
        act_clear.triggered.connect(self.clear)
        menu.addAction(act_clear)
        menu.exec(self.console.mapToGlobal(pos))
