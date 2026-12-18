"""发送面板：内容输入、编码方式、定时/循环发送、发送回显。

解析（文本编码、HEX 解析、行尾、逐行拆分）都放在这一层，主窗口只拿
最终字节序列去写串口，职责清晰。
"""

from __future__ import annotations

from PySide6.QtCore import Qt, QTimer, Signal
from PySide6.QtWidgets import (
    QCheckBox,
    QComboBox,
    QFrame,
    QHBoxLayout,
    QLabel,
    QPlainTextEdit,
    QPushButton,
    QSpinBox,
    QSplitter,
    QVBoxLayout,
    QWidget,
)

from ...core.codec import parse_hex, unescape
from ..theme import C, scale
from .segmented import SegmentedControl
from .textfeed import append_colored

ENCODINGS = [("utf-8", "UTF-8"), ("gbk", "GBK"), ("ascii", "ASCII"), ("latin-1", "Latin-1")]
ENDINGS = [("none", "无"), ("cr", "CR"), ("lf", "LF"), ("crlf", "CRLF")]
_ENDING_BYTES = {"none": b"", "cr": b"\r", "lf": b"\n", "crlf": b"\r\n"}


class SendPanel(QFrame):
    send_clicked = Signal()
    timer_toggled = Signal(bool)
    mode_changed = Signal(str)
    encoding_changed = Signal(str)
    cycle_params_changed = Signal()

    def __init__(self, parent: QWidget | None = None) -> None:
        super().__init__(parent)
        self.setProperty("role", "panel")
        self._running = False
        self._sized: list[tuple[object, str, int]] = []

        outer = QVBoxLayout(self)
        outer.setContentsMargins(10, 8, 10, 10)
        outer.setSpacing(8)

        # ---------------- 第一行：模式 / 行尾 / 转义 / 编码
        row1 = QHBoxLayout()
        row1.setSpacing(8)
        title = QLabel("发送")
        title.setObjectName("viewTitle")
        row1.addWidget(title)

        self.mode = SegmentedControl([("text", "文本"), ("hex", "HEX")], "text")
        self.mode.setToolTip("发送内容的解释方式")
        row1.addWidget(self.mode)

        lbl_end = QLabel("行尾")
        lbl_end.setProperty("role", "hint")
        row1.addWidget(lbl_end)
        self.cmb_ending = QComboBox()
        for key, label in ENDINGS:
            self.cmb_ending.addItem(label, key)
        self._fixw(self.cmb_ending, 64)
        self.cmb_ending.setToolTip("文本模式下追加到每条报文末尾的换行符")
        row1.addWidget(self.cmb_ending)

        self.chk_escape = QCheckBox("转义")
        self.chk_escape.setToolTip(r"识别 \r \n \t \xNN 等转义序列（仅文本模式）")
        row1.addWidget(self.chk_escape)

        row1.addStretch(1)

        lbl_enc = QLabel("编码")
        lbl_enc.setProperty("role", "hint")
        row1.addWidget(lbl_enc)
        self.cmb_encoding = QComboBox()
        for key, label in ENCODINGS:
            self.cmb_encoding.addItem(label, key)
        self._fixw(self.cmb_encoding, 76)
        self.cmb_encoding.setToolTip("文本收发使用的字符编码，同时影响接收区解码")
        row1.addWidget(self.cmb_encoding)

        self.lbl_bytes = QLabel("0 B")
        self.lbl_bytes.setProperty("role", "hint")
        self._minw(self.lbl_bytes, 68)
        self.lbl_bytes.setAlignment(Qt.AlignmentFlag.AlignRight | Qt.AlignmentFlag.AlignVCenter)
        row1.addWidget(self.lbl_bytes)

        self.btn_clear = QPushButton("清空")
        self.btn_clear.setProperty("variant", "ghost")
        row1.addWidget(self.btn_clear)
        outer.addLayout(row1)

        # ---------------- 第二行：定时 / 循环 / 发送
        row2 = QHBoxLayout()
        row2.setSpacing(8)
        self.chk_timer = QCheckBox("定时发送")
        self.chk_timer.setToolTip("按固定间隔重复发送（节拍由后台线程维持）")
        row2.addWidget(self.chk_timer)

        self.spin_interval = QSpinBox()
        self.spin_interval.setRange(1, 600000)
        self.spin_interval.setValue(100)
        self.spin_interval.setSuffix(" ms")
        self._fixw(self.spin_interval, 92)
        self.spin_interval.setToolTip("发送间隔，最小 1 ms")
        row2.addWidget(self.spin_interval)

        self.spin_count = QSpinBox()
        self.spin_count.setRange(0, 100_000_000)
        self.spin_count.setValue(0)
        self.spin_count.setSpecialValueText("次数不限")
        self._fixw(self.spin_count, 96)
        self.spin_count.setToolTip("本轮定时发送的总条数，0 表示一直发送直到手动停止")
        row2.addWidget(self.spin_count)

        self.chk_progressive = QCheckBox("逐行循环")
        self.chk_progressive.setToolTip("多行内容按行轮流发送，每行一条报文")
        row2.addWidget(self.chk_progressive)

        self.lbl_hint = QLabel("")
        self.lbl_hint.setProperty("role", "faint")
        row2.addWidget(self.lbl_hint)
        row2.addStretch(1)

        self.btn_send = QPushButton("发送")
        self.btn_send.setProperty("variant", "primary")
        self._minw(self.btn_send, 88)
        self.btn_send.setToolTip("Ctrl+Enter 发送；定时进行中时此按钮变为停止")
        row2.addWidget(self.btn_send)
        outer.addLayout(row2)

        # ---------------- 输入 + 回显
        split = QSplitter(Qt.Orientation.Vertical)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(6)

        self.input = QPlainTextEdit()
        self.input.setObjectName("sendInput")
        self.input.setPlaceholderText("在此输入待发送内容…  多行 + 「逐行循环」可做指令轮询")
        self._minh(self.input, 82)
        split.addWidget(self.input)

        echo_wrap = QWidget()
        echo_lay = QVBoxLayout(echo_wrap)
        echo_lay.setContentsMargins(0, 0, 0, 0)
        echo_lay.setSpacing(4)
        echo_head = QHBoxLayout()
        echo_head.setSpacing(6)
        echo_title = QLabel("发送记录")
        echo_title.setProperty("role", "faint")
        echo_head.addWidget(echo_title)
        echo_head.addStretch(1)
        self.lbl_echo_count = QLabel("")
        self.lbl_echo_count.setProperty("role", "faint")
        echo_head.addWidget(self.lbl_echo_count)
        self.btn_clear_echo = QPushButton("清空")
        self.btn_clear_echo.setProperty("variant", "ghost")
        echo_head.addWidget(self.btn_clear_echo)
        echo_lay.addLayout(echo_head)

        self.echo = QPlainTextEdit()
        self.echo.setObjectName("txConsole")
        self.echo.setReadOnly(True)
        self.echo.setUndoRedoEnabled(False)
        self.echo.setLineWrapMode(QPlainTextEdit.LineWrapMode.NoWrap)
        self.echo.setMaximumBlockCount(500)
        self.echo.setFrameShape(QFrame.Shape.NoFrame)
        self._minh(self.echo, 76)
        self.echo.setPlaceholderText("发出的数据会回显在这里")
        echo_lay.addWidget(self.echo, 1)
        split.addWidget(echo_wrap)
        split.setStretchFactor(0, 3)
        split.setStretchFactor(1, 2)
        split.setSizes([120, 105])
        outer.addWidget(split, 1)

        # ---------------- 信号
        self.mode.changed.connect(self._on_mode_changed)
        self.cmb_encoding.currentIndexChanged.connect(self._on_encoding_changed)
        self.btn_send.clicked.connect(self.send_clicked.emit)
        self.chk_timer.toggled.connect(self.timer_toggled.emit)
        self.btn_clear.clicked.connect(self.input.clear)
        self.btn_clear_echo.clicked.connect(self.clear_echo)
        for w in (self.spin_interval, self.spin_count):
            w.valueChanged.connect(self._on_cycle_param_changed)
        self.input.textChanged.connect(self._on_text_changed)

        self._debounce = QTimer(self)
        self._debounce.setSingleShot(True)
        self._debounce.setInterval(180)
        self._debounce.timeout.connect(self._refresh_byte_count)
        self._on_mode_changed("text")

    # ------------------------------------------------------------------ 缩放
    def _fixw(self, widget, base: int):
        self._sized.append((widget, "fix", base))
        widget.setFixedWidth(max(16, round(base * scale())))
        return widget

    def _minw(self, widget, base: int):
        self._sized.append((widget, "min", base))
        widget.setMinimumWidth(max(16, round(base * scale())))
        return widget

    def _minh(self, widget, base: int):
        self._sized.append((widget, "minh", base))
        widget.setMinimumHeight(max(12, round(base * scale())))
        return widget

    def apply_scale(self) -> None:
        for widget, kind, base in self._sized:
            if kind == "fix":
                widget.setFixedWidth(max(16, round(base * scale())))
            elif kind == "min":
                widget.setMinimumWidth(max(16, round(base * scale())))
            else:
                widget.setMinimumHeight(max(12, round(base * scale())))

    # ------------------------------------------------------------------ 状态
    @property
    def running(self) -> bool:
        return self._running

    def set_running(self, running: bool) -> None:
        self._running = running
        self.btn_send.setText("停止" if running else "发送")
        self.btn_send.setProperty("variant", "danger" if running else "primary")
        self.btn_send.style().unpolish(self.btn_send)
        self.btn_send.style().polish(self.btn_send)
        blocked = self.chk_timer.blockSignals(True)
        self.chk_timer.setChecked(running)
        self.chk_timer.blockSignals(blocked)
        # 间隔/次数保持可编辑：改了立刻按新参数重启节拍器（见 cycle_params_changed）

    def mode_value(self) -> str:
        return self.mode.current()

    def set_mode(self, key: str) -> None:
        self.mode.set_current(key)
        self._on_mode_changed(key)

    def encoding(self) -> str:
        return self.cmb_encoding.currentData() or "utf-8"

    def ending(self) -> bytes:
        return _ENDING_BYTES.get(self.cmb_ending.currentData() or "none", b"")

    def interval_ms(self) -> int:
        return int(self.spin_interval.value())

    def limit(self) -> int:
        return int(self.spin_count.value())

    def progressive(self) -> bool:
        return self.chk_progressive.isChecked()

    # ------------------------------------------------------------------ 内容
    def collect_payloads(self) -> list[bytes]:
        """把输入区内容解析成待发送的字节序列，失败时抛 ValueError。"""
        text = self.input.toPlainText()
        if not text.strip():
            raise ValueError("发送内容为空")

        mode = self.mode_value()
        ending = self.ending()
        lines = text.splitlines() if self.progressive() else [text]
        payloads: list[bytes] = []
        for raw in lines:
            if not raw.strip():
                continue
            if mode == "hex":
                data = parse_hex(raw)
            else:
                body = unescape(raw) if self.chk_escape.isChecked() else raw
                data = body.encode(self.encoding(), errors="replace")
            payloads.append(data + ending)
        payloads = [p for p in payloads if p]
        if not payloads:
            raise ValueError("没有可发送的有效内容")
        return payloads

    def append_echo(self, text: str, stamp: str = "") -> None:
        """追加发送回显；stamp 用暗色渲染，正文保持绿色，便于区分。"""
        if not text and not stamp:
            return
        sb = self.echo.verticalScrollBar()
        append_colored(self.echo, text, C["tx"], stamp, C["ok"])
        sb.setValue(sb.maximum())

    def clear_echo(self) -> None:
        self.echo.clear()
        self.lbl_echo_count.setText("")

    def set_echo_count(self, n: int) -> None:
        self.lbl_echo_count.setText(f"{n} 条" if n else "")

    # ------------------------------------------------------------------ 内部
    def _on_mode_changed(self, mode: str) -> None:
        self.chk_escape.setEnabled(mode == "text")
        self.input.setPlaceholderText(
            "HEX 模式：AA BB 0C 0D，支持空格/逗号/换行分隔与 0x 前缀"
            if mode == "hex"
            else "在此输入待发送内容…  多行 + 「逐行循环」可做指令轮询"
        )
        self._refresh_byte_count()
        self.mode_changed.emit(mode)

    def _on_encoding_changed(self, _index: int) -> None:
        self._refresh_byte_count()
        self.encoding_changed.emit(self.encoding())

    def _on_text_changed(self) -> None:
        self._debounce.start()

    def _on_cycle_param_changed(self) -> None:
        if self._running:
            self.cycle_params_changed.emit()

    def _refresh_byte_count(self) -> None:
        try:
            payloads = self.collect_payloads()
            total = sum(len(p) for p in payloads)
        except ValueError:
            self.lbl_bytes.setText("—")
            self.lbl_bytes.setToolTip("内容无法解析，请检查格式")
            return
        if self.progressive():
            self.lbl_bytes.setText(f"{len(payloads)} 行 / {total} B")
        else:
            self.lbl_bytes.setText(f"{total} B")
        self.lbl_bytes.setToolTip(f"当前内容共 {total} 字节")
