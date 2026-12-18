"""QPlainTextEdit 追加性能微基准，用来校准渲染预算。

    python tools/bench_view.py
"""

from __future__ import annotations

import os
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtGui import QTextCursor  # noqa: E402
from PySide6.QtWidgets import QApplication, QPlainTextEdit  # noqa: E402

from serial_assistant.ui.theme import apply_theme  # noqa: E402

LINE = "AA BB CC DD EE FF 00 11 22 33 44 55 66 77 88 99\r\n"


def make_edit(max_blocks: int) -> QPlainTextEdit:
    e = QPlainTextEdit()
    e.setObjectName("console")
    e.setReadOnly(True)
    e.setUndoRedoEnabled(False)
    e.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
    e.setMaximumBlockCount(max_blocks)
    e.resize(900, 700)
    return e


def run(label: str, edit: QPlainTextEdit, chunk: str, rounds: int, use_append: bool) -> None:
    app = QApplication.instance()
    edit.show()
    app.processEvents()
    t0 = time.perf_counter()
    for _ in range(rounds):
        if use_append:
            edit.appendPlainText(chunk.rstrip("\r\n"))
        else:
            edit.moveCursor(QTextCursor.MoveOperation.End)
            edit.insertPlainText(chunk)
        sb = edit.verticalScrollBar()
        sb.setValue(sb.maximum())
        app.processEvents()  # 让排版/绘制真正发生，避免只测入队
    dt = time.perf_counter() - t0
    chars = len(chunk) * rounds
    print(f"{label:38s} {dt * 1000 / rounds:7.2f} ms/次   {chars / dt / 1024:7.0f} K字符/s")
    edit.hide()
    edit.deleteLater()


def main() -> int:
    app = QApplication(sys.argv[:1])
    apply_theme(app)

    for size_kb in (8, 32, 96):
        chunk_lines = size_kb * 1024 // len(LINE)
        chunk = LINE * chunk_lines
        rounds = 60
        print(f"--- 每次追加 {len(chunk) / 1024:.0f} KB（{chunk_lines} 行）---")
        run("insertPlainText, maxBlock=5000", make_edit(5000), chunk, rounds, False)
        run("appendPlainText, maxBlock=5000", make_edit(5000), chunk, rounds, True)
        run("insertPlainText, maxBlock=100000", make_edit(100000), chunk, rounds, False)
        print()
    return 0


if __name__ == "__main__":
    sys.exit(main())
