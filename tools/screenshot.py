"""离屏渲染截图，用于检查界面外观（无硬件环境）。

    python tools/screenshot.py out.png [秒数] [text|hex]
"""

from __future__ import annotations

import os
import sys

# 用真实平台插件（offscreen 插件在 Windows 上没有字体，中文全变方框），
# 但把窗口标记为「不真正显示」，既拿到正确字体又不打扰桌面。
os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from serial_assistant.ui.main_window import MainWindow  # noqa: E402
from serial_assistant.ui.theme import apply_theme  # noqa: E402


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else "shot.png"
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 3.0
    mode = sys.argv[3] if len(sys.argv) > 3 else "text"

    app = QApplication(sys.argv[:1])
    apply_theme(app)
    win = MainWindow(demo=True)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    # 用窗口自身的默认尺寸，便于核对真实启动效果
    win.show()
    if mode == "hex":
        win.rx_mode.set_current("hex")
        win._on_rx_mode_changed("hex")
        win.send_panel.set_mode("hex")
    elif mode == "hero":
        win.rx_mode.set_current("text")
        win._on_rx_mode_changed("text")
        win.chk_ts.setChecked(True)
        win.send_panel.chk_progressive.setChecked(True)
        win.send_panel.input.setPlainText("AT+VER?\nAT+STATUS?")
        QTimer.singleShot(700, win._on_send_clicked)
        QTimer.singleShot(1400, win._on_send_clicked)
        QTimer.singleShot(2100, win._on_send_clicked)

    def grab() -> None:
        win.grab().save(out)
        print("saved", out, win.size())
        app.quit()

    QTimer.singleShot(int(seconds * 1000), grab)
    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
