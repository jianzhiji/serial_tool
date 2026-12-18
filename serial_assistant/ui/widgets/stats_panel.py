"""收发统计面板：速率曲线 + 计数明细。"""

from __future__ import annotations

from collections import deque

from PySide6.QtCore import QPointF, QRectF, Qt
from PySide6.QtGui import QColor, QLinearGradient, QPainter, QPainterPath, QPen
from PySide6.QtWidgets import (
    QFrame,
    QGridLayout,
    QHBoxLayout,
    QLabel,
    QPushButton,
    QSizePolicy,
    QVBoxLayout,
    QWidget,
)

from ...core.stats import human_bytes, human_rate
from ..theme import C


class Sparkline(QWidget):
    """极简速率曲线：只保留最近 90 个采样点，画线 + 渐变填充。"""

    def __init__(self, color: str = C["accent"], parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self._values: deque[float] = deque([0.0] * 90, maxlen=90)
        self._color = QColor(color)
        self.setMinimumHeight(56)
        self.setSizePolicy(QSizePolicy.Policy.Expanding, QSizePolicy.Policy.Fixed)

    def push(self, value: float) -> None:
        self._values.append(max(0.0, float(value)))
        self.update()

    def reset(self) -> None:
        self._values = deque([0.0] * 90, maxlen=90)
        self.update()

    def paintEvent(self, event) -> None:  # noqa: N802
        p = QPainter(self)
        p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
        rect = QRectF(self.rect()).adjusted(0.5, 0.5, -0.5, -0.5)
        p.fillRect(rect, QColor(C["console"]))
        p.setPen(QPen(QColor(C["border"]), 1))
        p.drawRoundedRect(rect, 6, 6)

        peak = max(self._values) or 1.0
        n = len(self._values)
        w = rect.width()
        h = rect.height()
        step = w / max(1, n - 1)

        path = QPainterPath()
        path.moveTo(rect.left(), rect.bottom())
        for i, v in enumerate(self._values):
            x = rect.left() + i * step
            y = rect.bottom() - (v / peak) * (h - 6) - 1
            if i == 0:
                path.lineTo(x, y)
            else:
                path.lineTo(x, y)
        path.lineTo(rect.right(), rect.bottom())
        path.closeSubpath()

        grad = QLinearGradient(0, rect.top(), 0, rect.bottom())
        c = QColor(self._color)
        c.setAlpha(90)
        grad.setColorAt(0.0, c)
        c2 = QColor(self._color)
        c2.setAlpha(0)
        grad.setColorAt(1.0, c2)
        p.fillPath(path, grad)

        line = QPainterPath()
        for i, v in enumerate(self._values):
            x = rect.left() + i * step
            y = rect.bottom() - (v / peak) * (h - 6) - 1
            if i == 0:
                line.moveTo(QPointF(x, y))
            else:
                line.lineTo(QPointF(x, y))
        p.setPen(QPen(self._color, 1.6))
        p.drawPath(line)
        p.end()


class StatsPanel(QWidget):
    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        lay = QVBoxLayout(self)
        lay.setContentsMargins(12, 12, 12, 12)
        lay.setSpacing(10)

        card = QFrame()
        card.setProperty("role", "card")
        cl = QVBoxLayout(card)
        cl.setContentsMargins(10, 10, 10, 10)
        cl.setSpacing(6)
        self.spark = Sparkline(C["accent"])
        cl.addWidget(self.spark)
        self.peak_label = QLabel("峰值速率 —")
        self.peak_label.setProperty("role", "faint")
        cl.addWidget(self.peak_label)
        lay.addWidget(card)

        grid = QGridLayout()
        grid.setHorizontalSpacing(18)
        grid.setVerticalSpacing(9)
        (w_rx_t, self.v_rx_total) = self._metric("RX 累计")
        (w_tx_t, self.v_tx_total) = self._metric("TX 累计")
        (w_rx_r, self.v_rx_rate) = self._metric("RX 速率")
        (w_tx_r, self.v_tx_rate) = self._metric("TX 速率")
        (w_frames, self.v_frames) = self._metric("数据块")
        (w_up, self.v_uptime) = self._metric("连接时长")
        (w_drop, self.v_drop) = self._metric("显示丢弃")
        (w_buf, self.v_buf) = self._metric("缓冲占用")
        (w_err, self.v_err) = self._metric("写超时")
        for i, w in enumerate((w_rx_t, w_rx_r, w_frames, w_drop, w_err)):
            grid.addWidget(w, i, 0)
        for i, w in enumerate((w_tx_t, w_tx_r, w_up, w_buf)):
            grid.addWidget(w, i, 1)
        grid.setColumnStretch(0, 1)
        grid.setColumnStretch(1, 1)
        lay.addLayout(grid)

        hint = QLabel("显示丢弃 = 界面限流跳过的字节；数据仍完整存在于接收缓冲与日志。")
        hint.setProperty("role", "faint")
        hint.setWordWrap(True)
        lay.addWidget(hint)
        lay.addStretch(1)

        row = QHBoxLayout()
        self.lbl_log = QLabel("")
        self.lbl_log.setProperty("role", "faint")
        row.addWidget(self.lbl_log)
        row.addStretch(1)
        self.btn_reset = QPushButton("重置计数")
        self.btn_reset.setProperty("variant", "ghost")
        row.addWidget(self.btn_reset)
        lay.addLayout(row)

    @staticmethod
    def _metric(label: str) -> tuple[QWidget, QLabel]:
        box = QWidget()
        h = QHBoxLayout(box)
        h.setContentsMargins(0, 0, 0, 0)
        h.setSpacing(8)
        lb = QLabel(label)
        lb.setProperty("role", "hint")
        val = QLabel("—")
        val.setProperty("role", "value")
        val.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        h.addWidget(lb)
        h.addStretch(1)
        h.addWidget(val)
        return box, val

    def update_values(
        self,
        *,
        rx_total: int,
        rx_rate: float,
        tx_total: int,
        tx_rate: float,
        frames: int,
        uptime: str,
        dropped: int,
        buffer_size: int,
        errors: int,
        peak: float,
    ) -> None:
        self.v_rx_total.setText(human_bytes(rx_total))
        self.v_rx_rate.setText(human_rate(rx_rate))
        self.v_tx_total.setText(human_bytes(tx_total))
        self.v_tx_rate.setText(human_rate(tx_rate))
        self.v_frames.setText(f"{frames:,}")
        self.v_uptime.setText(uptime)
        self.v_drop.setText(human_bytes(dropped))
        self.v_buf.setText(human_bytes(buffer_size))
        self.v_err.setText(str(errors))
        self.peak_label.setText(f"峰值速率 {human_rate(peak)}")
        self.spark.push(rx_rate)

    def reset(self) -> None:
        self.spark.reset()

