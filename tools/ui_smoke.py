"""界面冒烟测试：用 loop:// 回环端口把整条链路跑一遍（无需硬件）。

    python tools/ui_smoke.py

覆盖：打开 → 发送 → 回显 → 定时发送 → 自动停止 → 关闭。
"""

from __future__ import annotations

import os
import sys

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from serial_assistant.ui.main_window import MainWindow  # noqa: E402
from serial_assistant.ui.theme import apply_theme  # noqa: E402


def main() -> int:
    app = QApplication(sys.argv[:1])
    apply_theme(app)
    win = MainWindow(demo=False)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.resize(1400, 900)
    win.show()

    # 固定显示模式，避免被上次会话保存的设置影响
    win.rx_mode.set_current("text")
    win._on_rx_mode_changed("text")
    win.chk_ts.setChecked(False)

    # 注入回环端口（正常使用时不显示）
    win.cmb_port.addItem("loop:// · 回环测试", "loop://")
    win.cmb_port.setCurrentIndex(win.cmb_port.count() - 1)
    win.cmb_baud.setCurrentText("115200")

    steps: list[str] = []
    state = {"t": 0}

    def check_opened() -> None:
        assert win._worker.is_open, "串口未打开"
        assert win._connected, "界面未进入已连接状态"
        assert win.btn_open.text() == "关闭串口", win.btn_open.text()
        steps.append("打开串口")
        win.send_panel.input.setPlainText("AT+LOOP?")
        win._on_send_clicked()

    def check_echo() -> None:
        echo = win.send_panel.echo.toPlainText()
        assert "AT+LOOP?" in echo, f"发送回显缺失：{echo!r}"
        rx = win.rx_view.text()
        assert "AT+LOOP?" in rx, f"接收区没有回环数据：{rx!r}"
        assert win._rx_total >= len("AT+LOOP?"), win._rx_total
        steps.append(f"收发回环（RX {win._rx_total} B）")
        # 定时发送 5 条
        win.send_panel.chk_timer.setChecked(True)

    def check_cycle() -> None:
        assert win.send_panel.running, "定时发送未启动"
        steps.append("定时发送启动")

    def check_cycle_done() -> None:
        assert not win.send_panel.running, "定时发送未自动停止"
        assert win._worker.tx_bytes >= len("AT+LOOP?") + 5, win._worker.tx_bytes
        steps.append(f"定时结束（TX {win._worker.tx_bytes} B）")
        win._toggle_port()

    def check_closed() -> None:
        assert not win._worker.is_open, "串口未关闭"
        assert not win._connected
        steps.append("关闭串口")
        print("✓ " + "\n✓ ".join(steps))
        print("\n界面冒烟测试通过")
        app.quit()

    win.send_panel.spin_interval.setValue(50)
    win.send_panel.spin_count.setValue(5)

    QTimer.singleShot(100, win._toggle_port)
    QTimer.singleShot(500, check_opened)
    QTimer.singleShot(1000, check_echo)
    QTimer.singleShot(1200, check_cycle)
    QTimer.singleShot(2200, check_cycle_done)
    QTimer.singleShot(2800, check_closed)
    QTimer.singleShot(6000, app.quit)  # 兜底，防止断言失败后挂死

    return app.exec()


if __name__ == "__main__":
    sys.exit(main())
