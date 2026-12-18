"""主窗口：串口配置、接收/发送、统计、预设、日志的组装与调度。

线程模型：
    ┌──────────── UI 线程 ────────────┐        ┌──── serial-io 线程 ────┐
    │ QTimer 25ms: 抽 RX/TX 队列→渲染 │◀──queue──│ 读串口(攒批)/写串口     │
    │ QTimer 200ms: 刷新速率与计数     │──queue──▶│ 定时发送节拍器          │
    └─────────────────────────────────┘        └────────────────────────┘
UI 线程从不调用阻塞的串口 API，也不逐字节处理数据；渲染按固定 25ms 帧率
批量进行，帧内还有字符预算兜底，所以再快的数据也不会把界面拖死。
"""

from __future__ import annotations

import time
from typing import Any

from PySide6.QtCore import Qt, QTimer
from PySide6.QtGui import QActionGroup, QKeySequence, QShortcut
from PySide6.QtWidgets import (
    QApplication,
    QSizePolicy,
    QCheckBox,
    QComboBox,
    QFileDialog,
    QFrame,
    QHBoxLayout,
    QInputDialog,
    QLabel,
    QMainWindow,
    QMenu,
    QMessageBox,
    QPushButton,
    QSpinBox,
    QSplitter,
    QStatusBar,
    QTabWidget,
    QToolButton,
    QVBoxLayout,
    QWidget,
)

from ..core.codec import StreamFormatter
from ..core.logger import AsyncLogWriter
from ..core.port_worker import (
    BAUD_PRESETS,
    DEFAULT_FRAME_GAP,
    SerialConfig,
    SerialWorker,
    list_serial_ports,
)
from ..core.presets import PresetStore, SettingsStore
from ..core.ringbuffer import ByteRing
from ..core.stats import RateMeter, human_bytes, human_rate
from ..paths import default_log_dir
from .theme import C, apply_dark_titlebar, px, scale, set_scale, stylesheet, ui_font
from .widgets.data_view import DataView
from .widgets.preset_panel import PresetPanel
from .widgets.send_panel import SendPanel
from .widgets.segmented import SegmentedControl
from .widgets.stats_panel import StatsPanel

RX_TICK_MS = 25              # 渲染帧率（40fps），兼顾延迟与 CPU
STATS_TICK_MS = 200
SCAN_TICK_MS = 1500
# 每帧渲染字符预算：随帧间隔自适应。固定的大预算会让单帧插入变成几十毫秒，
# 反而更卡；小预算 + 高帧率才是流畅的关键。
BUDGET_MIN = 4 * 1024
BUDGET_MAX = 24 * 1024
BUDGET_START = 10 * 1024
MAX_BLOCKS_PER_TICK = 128   # 单帧最多逐包渲染多少块，超出则合并

# 时间戳前缀里的方向标记（与常见串口工具一致：收←◆ / 发→◇）
RX_MARK = "收←◆"
TX_MARK = "发→◇"
RING_CAPACITY = 4 * 1024 * 1024

PARITIES = [("N", "无校验"), ("E", "偶校验"), ("O", "奇校验"), ("M", "标记"), ("S", "空格")]
STOPBITS = [(1, "1"), (1.5, "1.5"), (2, "2")]
DATABITS = [5, 6, 7, 8]
FLOWS = [("none", "无流控"), ("rtscts", "RTS/CTS"), ("xonxoff", "XON/XOFF"), ("dsrdtr", "DSR/DTR")]
HEX_WIDTHS = [(8, "8 字节/行"), (16, "16 字节/行"), (24, "24 字节/行"), (32, "32 字节/行"), (0, "不换行")]


class MainWindow(QMainWindow):
    def __init__(self, demo: bool = False) -> None:
        super().__init__()
        self.setWindowTitle("串口助手 · Serial Assistant")
        self._scale = scale()
        self._sized: list[tuple[object, str, int]] = []
        self._min_synced = False
        self.resize(px(886), px(606))
        self.setMinimumSize(px(560), px(420))

        self._settings = SettingsStore()
        self._presets = PresetStore()
        self._worker = SerialWorker()
        self._worker.start()

        self._ring = ByteRing(RING_CAPACITY)
        self._rx_fmt = StreamFormatter("utf-8")
        self._tx_fmt = StreamFormatter("utf-8")
        self._rx_meter = RateMeter()
        self._tx_meter = RateMeter()

        self._rx_total = 0
        self._tx_total = 0
        self._rx_frames = 0
        self._tx_echo_count = 0
        self._display_dropped = 0
        self._last_drop = 0.0
        self._display_used = 0
        self._budget = BUDGET_START
        self._last_tick = 0.0
        self._paused = False
        self._logged_paused = 0
        self._progressive_idx = 0
        self._rx_mode = "text"
        self._hex_width = 16
        self._ports_signature: tuple[tuple[str, str], ...] = ()
        self._log: AsyncLogWriter | None = None
        self._log_path = ""
        self._flash_seq = 0
        self._connected = False
        self._demo = demo
        self._demo_timer: QTimer | None = None
        self._demo_counter = 0

        self._build_ui()
        self._build_statusbar()
        self._wire()
        self._restore_state()

        self._rx_timer = QTimer(self)
        self._rx_timer.setTimerType(Qt.TimerType.PreciseTimer)
        self._rx_timer.setInterval(RX_TICK_MS)
        self._rx_timer.timeout.connect(self._on_rx_tick)
        self._rx_timer.start()

        self._stats_timer = QTimer(self)
        self._stats_timer.setInterval(STATS_TICK_MS)
        self._stats_timer.timeout.connect(self._on_stats_tick)
        self._stats_timer.start()

        self._scan_timer = QTimer(self)
        self._scan_timer.setInterval(SCAN_TICK_MS)
        self._scan_timer.timeout.connect(lambda: self._refresh_ports(silent=True))
        self._scan_timer.start()

        self._refresh_ports(silent=False)
        self._set_connected(False)

        if demo:
            self._start_demo()

    # ================================================================== 缩放
    ZOOM_CHOICES = (60, 65, 70, 75, 80, 90, 100, 110, 125, 150)

    def _fixw(self, widget, base: int):
        """按设计稿基准宽度设置固定宽度，并登记以便缩放时重设。"""
        self._sized.append((widget, "fix", base))
        widget.setFixedWidth(max(16, round(base * self._scale)))
        return widget

    def _minw(self, widget, base: int):
        self._sized.append((widget, "min", base))
        widget.setMinimumWidth(max(16, round(base * self._scale)))
        return widget

    def _maxw(self, widget, base: int):
        self._sized.append((widget, "max", base))
        widget.setMaximumWidth(max(16, round(base * self._scale)))
        return widget

    def _apply_sizes(self) -> None:
        for widget, kind, base in self._sized:
            value = max(16, round(base * self._scale))
            if kind == "fix":
                widget.setFixedWidth(value)
            elif kind == "min":
                widget.setMinimumWidth(value)
            else:
                widget.setMaximumWidth(value)

    def _set_scale(self, value: float, resize_window: bool = True) -> None:
        """切换界面缩放：QSS、字体、固定宽度、窗口尺寸一起走。"""
        value = round(float(value), 3)
        if abs(value - self._scale) < 1e-6:
            return
        # 先按当前缩放换算出「逻辑尺寸」，再套新比例。
        # 不能等换完样式表再读 self.width()：Qt 会因为最小尺寸变化先自动调整窗口，
        # 那样算出来会大一圈。
        logical_w = self.width() / self._scale if self.width() > 0 else 1090.0
        logical_h = self.height() / self._scale if self.height() > 0 else 730.0
        self._scale = value
        set_scale(value)

        app = QApplication.instance()
        if app is not None:
            app.setFont(ui_font())
            app.setStyleSheet(stylesheet())

        self._apply_sizes()
        self.send_panel.apply_scale()
        self._sync_minimum_size()
        if resize_window:
            # 缩放的目的是「同样内容占更小/更大的窗口」，所以窗口按比例跟着变
            self.resize(
                max(self.minimumWidth(), round(logical_w * value)),
                max(self.minimumHeight(), round(logical_h * value)),
            )

        idx = self.cmb_zoom.findData(value)
        if idx >= 0 and self.cmb_zoom.currentIndex() != idx:
            blocked = self.cmb_zoom.blockSignals(True)
            self.cmb_zoom.setCurrentIndex(idx)
            self.cmb_zoom.blockSignals(blocked)
        self.cmb_zoom.setFixedWidth(px(62))
        self._flash(f"界面缩放 {value:.0%}")

    def _sync_minimum_size(self) -> None:
        """用布局的真实最小需求作为窗口下限。

        字号和控件宽度不是等比缩放的（文本有最小可读宽度），所以 px(基准)
        算出来的下限会小于实际需求，窗口再被压缩就会出现顶栏文字重叠。
        """
        hint = self.minimumSizeHint()
        if hint.isValid() and hint.width() > 0:
            self.setMinimumSize(max(px(660), hint.width()), max(px(430), hint.height()))

    def _on_zoom_changed(self, index: int) -> None:
        value = self.cmb_zoom.itemData(index)
        if value:
            self._set_scale(float(value))

    # ================================================================== 构建
    def _build_ui(self) -> None:
        central = QWidget()
        central.setObjectName("root")
        self.setCentralWidget(central)
        root = QVBoxLayout(central)
        root.setContentsMargins(12, 12, 12, 8)
        root.setSpacing(10)
        root.addWidget(self._build_topbar())

        split = QSplitter(Qt.Orientation.Horizontal)
        split.setChildrenCollapsible(False)
        split.setHandleWidth(7)

        left = QSplitter(Qt.Orientation.Vertical)
        left.setChildrenCollapsible(False)
        left.setHandleWidth(7)
        left.addWidget(self._build_rx_panel())
        self.send_panel = SendPanel()
        left.addWidget(self.send_panel)
        left.setStretchFactor(0, 3)
        left.setStretchFactor(1, 2)
        left.setSizes([520, 330])
        split.addWidget(left)

        side = QFrame()
        side.setProperty("role", "panel")
        side_lay = QVBoxLayout(side)
        side_lay.setContentsMargins(6, 6, 6, 6)
        side_lay.setSpacing(0)
        self.tabs = QTabWidget()
        self.stats_panel = StatsPanel()
        self.preset_panel = PresetPanel()
        self.tabs.addTab(self.stats_panel, "统计")
        self.tabs.addTab(self.preset_panel, "预设")
        side_lay.addWidget(self.tabs)
        self._minw(side, 244)
        self._maxw(side, 400)
        split.addWidget(side)

        split.setStretchFactor(0, 1)
        split.setStretchFactor(1, 0)
        split.setSizes([980, 350])
        root.addWidget(split, 1)

    def _build_topbar(self) -> QWidget:
        bar = QFrame()
        bar.setObjectName("topBar")
        # 两行排布：串口/连接一行，参数一行。单行排下来要 1050px 以上，
        # 窗口就小不下去；拆两行后最小宽度降到 ~560。
        outer = QVBoxLayout(bar)
        outer.setContentsMargins(10, 6, 10, 6)
        outer.setSpacing(6)
        lay = QHBoxLayout()
        lay.setSpacing(6)
        outer.addLayout(lay)

        def hint(text: str) -> QLabel:
            lb = QLabel(text)
            lb.setProperty("role", "hint")
            return lb

        self.cmb_port = QComboBox()
        self._minw(self.cmb_port, 140)
        self.cmb_port.setSizeAdjustPolicy(QComboBox.SizeAdjustPolicy.AdjustToMinimumContentsLengthWithIcon)
        self.cmb_port.setToolTip("自动枚举当前系统可用串口，热插拔 1.5s 内自动刷新")
        lay.addWidget(self.cmb_port)

        self.btn_refresh = QPushButton("刷新")
        self.btn_refresh.setProperty("variant", "ghost")
        self.btn_refresh.setToolTip("立即重新枚举串口（F5）")
        lay.addWidget(self.btn_refresh)

        lay.addStretch(1)

        self.btn_open = QPushButton("打开串口")
        self.btn_open.setProperty("variant", "primary")
        self._minw(self.btn_open, 84)
        self.btn_open.setToolTip("打开/关闭串口（Ctrl+O）")
        lay.addWidget(self.btn_open)

        self.chk_dtr = QCheckBox("DTR")
        self.chk_dtr.setChecked(True)
        self.chk_dtr.setToolTip("数据终端就绪，某些开发板用它做复位")
        lay.addWidget(self.chk_dtr)
        self.chk_rts = QCheckBox("RTS")
        self.chk_rts.setChecked(True)
        self.chk_rts.setToolTip("请求发送")
        lay.addWidget(self.chk_rts)

        self.btn_log = QPushButton("记录日志")
        self.btn_log.setCheckable(True)
        self.btn_log.setProperty("variant", "ghost")
        self.btn_log.setToolTip("把收发的可读内容实时落盘（独立线程写，不阻塞界面）")
        lay.addWidget(self.btn_log)

        row2 = QHBoxLayout()
        row2.setSpacing(6)
        row2.setContentsMargins(0, 0, 0, 0)
        outer.addLayout(row2)

        row2.addWidget(hint("波特率"))
        self.cmb_baud = QComboBox()
        self.cmb_baud.setEditable(True)
        self._fixw(self.cmb_baud, 84)
        for b in BAUD_PRESETS:
            self.cmb_baud.addItem(str(b), b)
        self.cmb_baud.setCurrentText("115200")
        self.cmb_baud.setToolTip("可直接输入非标准波特率")
        row2.addWidget(self.cmb_baud)

        row2.addWidget(hint("数据"))
        self.cmb_databits = QComboBox()
        for n in DATABITS:
            self.cmb_databits.addItem(str(n), n)
        self.cmb_databits.setCurrentIndex(3)
        self._fixw(self.cmb_databits, 52)
        self.cmb_databits.setToolTip("数据位")
        row2.addWidget(self.cmb_databits)

        row2.addWidget(hint("停止"))
        self.cmb_stopbits = QComboBox()
        for n, label in STOPBITS:
            self.cmb_stopbits.addItem(label, n)
        self._fixw(self.cmb_stopbits, 54)
        self.cmb_stopbits.setToolTip("停止位")
        row2.addWidget(self.cmb_stopbits)

        row2.addWidget(hint("校验"))
        self.cmb_parity = QComboBox()
        for key, label in PARITIES:
            self.cmb_parity.addItem(label, key)
        self._fixw(self.cmb_parity, 78)
        self.cmb_parity.setToolTip("校验位")
        row2.addWidget(self.cmb_parity)

        row2.addWidget(hint("流控"))
        self.cmb_flow = QComboBox()
        for key, label in FLOWS:
            self.cmb_flow.addItem(label, key)
        self._fixw(self.cmb_flow, 88)
        self.cmb_flow.setToolTip("流控方式")
        row2.addWidget(self.cmb_flow)

        row2.addStretch(1)
        return bar

    def _build_rx_panel(self) -> QWidget:
        self.rx_view = DataView("接收", placeholder="打开串口后，收到的数据会显示在这里")
        head = self.rx_view.header
        tools = self.rx_view.tools

        self.rx_mode = SegmentedControl([("text", "文本"), ("hex", "HEX")], "text")
        head.addWidget(self.rx_mode)

        # 这几个选项改一次就基本不动，收进「显示」菜单，给标题栏腾出宽度
        self.cmb_hexwidth = QComboBox(self)
        self.cmb_hexwidth.hide()
        for w, label in HEX_WIDTHS:
            self.cmb_hexwidth.addItem(label, w)
        self.cmb_hexwidth.setCurrentIndex(1)
        self.cmb_hexwidth.setToolTip("HEX 显示时每行多少字节")

        self.chk_ts = QCheckBox("时间戳")
        self.chk_ts.setToolTip("每帧前加上到达时刻，并按帧断行")
        head.addWidget(self.chk_ts)

        lbl_gap = QLabel("分帧")
        lbl_gap.setProperty("role", "hint")
        lbl_gap.setToolTip("两个字节之间静默超过该时间就认为一帧结束")
        head.addWidget(lbl_gap)
        self.spin_gap = QSpinBox()
        self.spin_gap.setRange(0, 200)
        self.spin_gap.setValue(int(DEFAULT_FRAME_GAP * 1000))
        self.spin_gap.setSuffix(" ms")
        self._fixw(self.spin_gap, 80)
        self.spin_gap.setToolTip(
            "分帧间隔：最后一字节之后静默这么久才算一帧收完。"
            "USB 转串口常把一帧拆成两段送达（帧头先到、其余 1ms 后到），"
            "调大它可以合并成一行；0 = 收到即显示，不合并。"
            "低波特率（≤4800）时字节间隔大，建议调到 10ms 以上。"
        )
        head.addWidget(self.spin_gap)

        self.chk_scroll = QCheckBox("自动滚动", self)
        self.chk_scroll.setChecked(True)
        self.chk_scroll.hide()

        self.spin_lines = QSpinBox(self)
        self.spin_lines.hide()
        self.spin_lines.setRange(500, 200000)
        self.spin_lines.setSingleStep(1000)
        self.spin_lines.setValue(5000)
        self.spin_lines.setSuffix(" 行")
        self.spin_lines.setToolTip("接收区保留的最大行数，超出自动丢弃最旧内容（不影响缓冲与日志）")

        self.btn_display = QToolButton()
        self.btn_display.setText("显示")
        self.btn_display.setProperty("variant", "ghost")
        self.btn_display.setPopupMode(QToolButton.ToolButtonPopupMode.InstantPopup)
        self.btn_display.setToolTip("显示选项：每行字节数、自动滚动、保留行数")
        self._display_menu = QMenu(self)
        self.btn_display.setMenu(self._display_menu)
        self._display_menu.aboutToShow.connect(self._refresh_display_menu)
        self._build_display_menu()
        tools.addWidget(self.btn_display)

        self.btn_pause = QPushButton("暂停")
        self.btn_pause.setCheckable(True)
        self.btn_pause.setProperty("variant", "ghost")
        self.btn_pause.setToolTip("暂停界面刷新，数据继续计数、写缓冲与日志")
        tools.addWidget(self.btn_pause)

        self.btn_clear_rx = QPushButton("清空")
        self.btn_clear_rx.setProperty("variant", "ghost")
        tools.addWidget(self.btn_clear_rx)

        self.btn_save_rx = QPushButton("保存")
        self.btn_save_rx.setProperty("variant", "ghost")
        menu = QMenu(self)
        menu.addAction("显示内容为文本…", self._save_view_text)
        menu.addAction("接收缓冲为二进制…", lambda: self._save_ring(binary=True))
        menu.addAction("接收缓冲为文本…", lambda: self._save_ring(binary=False))
        self.btn_save_rx.setMenu(menu)
        tools.addWidget(self.btn_save_rx)
        return self.rx_view

    def _build_display_menu(self) -> None:
        """接收区「显示」菜单：把不常改的选项从标题栏挪进来，省出宽度。"""
        menu = self._display_menu
        menu.clear()

        width_menu = menu.addMenu("每行字节数")
        self._hex_actions = QActionGroup(self)
        self._hex_actions.setExclusive(True)
        for w, label in HEX_WIDTHS:
            act = width_menu.addAction(label)
            act.setCheckable(True)
            act.setData(w)
            act.setChecked(int(self.cmb_hexwidth.currentData()) == w)
            act.triggered.connect(lambda _=False, idx=w: self._pick_hex_width(idx))
            self._hex_actions.addAction(act)

        menu.addSeparator()
        act_scroll = menu.addAction("自动滚动")
        act_scroll.setCheckable(True)
        act_scroll.setChecked(self.chk_scroll.isChecked())
        act_scroll.toggled.connect(self.chk_scroll.setChecked)
        self.chk_scroll.toggled.connect(act_scroll.setChecked)

        lines_menu = menu.addMenu("保留行数")
        self._line_actions = QActionGroup(self)
        self._line_actions.setExclusive(True)
        for n in (1000, 5000, 20000, 50000):
            act = lines_menu.addAction(f"{n} 行")
            act.setCheckable(True)
            act.setChecked(self.spin_lines.value() == n)
            act.triggered.connect(lambda _=False, v=n: self.spin_lines.setValue(v))
            self._line_actions.addAction(act)

    def _refresh_display_menu(self) -> None:
        if not hasattr(self, "_hex_actions"):
            return
        for act in self._hex_actions.actions():
            act.setChecked(int(act.data()) == self._hex_width)
        for act in self._line_actions.actions():
            act.setChecked(int(act.text().split()[0]) == self.spin_lines.value())

    def _pick_hex_width(self, width: int) -> None:
        i = self.cmb_hexwidth.findData(width)
        if i >= 0:
            self.cmb_hexwidth.setCurrentIndex(i)

    def _build_statusbar(self) -> None:
        bar = QStatusBar()
        bar.setSizeGripEnabled(False)
        self.lbl_state = QLabel("● 未连接")
        self._minw(self.lbl_state, 128)
        bar.addWidget(self.lbl_state)

        self.lbl_tip = QLabel("")
        # 提示文字长度不定，不能让它把整条状态栏（进而整个窗口）的宽度撑开
        self.lbl_tip.setSizePolicy(QSizePolicy.Policy.Ignored, QSizePolicy.Policy.Preferred)
        self.lbl_tip.setMinimumWidth(1)
        bar.addWidget(self.lbl_tip, 1)

        self.lbl_rx = QLabel("RX 0 B")
        self.lbl_tx = QLabel("TX 0 B")
        self.lbl_rate = QLabel("0 B/s")
        self.lbl_buf = QLabel("")
        self.lbl_log_state = QLabel("")
        for w in (self.lbl_rx, self.lbl_tx, self.lbl_rate, self.lbl_buf, self.lbl_log_state):
            w.setProperty("role", "value")
            bar.addPermanentWidget(w)

        self.cmb_zoom = QComboBox()
        for pct in self.ZOOM_CHOICES:
            self.cmb_zoom.addItem(f"{pct}%", pct / 100.0)
        idx = self.cmb_zoom.findData(round(self._scale, 3))
        self.cmb_zoom.setCurrentIndex(max(0, idx))
        self.cmb_zoom.setFixedWidth(px(74))
        self.cmb_zoom.setToolTip(
            "整体缩放（字号也会跟着变），一般保持 100%；"
            "只是想改窗口大小，直接拖窗口边缘即可，布局会自适应。"
        )
        self.cmb_zoom.currentIndexChanged.connect(self._on_zoom_changed)
        bar.addPermanentWidget(self.cmb_zoom)
        self.setStatusBar(bar)

    # ================================================================== 连接
    def _wire(self) -> None:
        self.btn_open.clicked.connect(self._toggle_port)
        self.btn_refresh.clicked.connect(lambda: self._refresh_ports(silent=False))
        self.rx_mode.changed.connect(self._on_rx_mode_changed)
        self.cmb_hexwidth.currentIndexChanged.connect(self._on_hex_width_changed)
        self.chk_ts.toggled.connect(self._on_ts_toggled)
        self.chk_scroll.toggled.connect(self.rx_view.set_autoscroll)
        self.spin_lines.valueChanged.connect(self.rx_view.set_max_lines)
        self.btn_pause.toggled.connect(self._on_pause_toggled)
        self.btn_clear_rx.clicked.connect(self._clear_rx)
        self.btn_log.toggled.connect(self._toggle_log)
        self.spin_gap.valueChanged.connect(self._on_frame_gap_changed)
        self.chk_dtr.toggled.connect(lambda v: self._worker.set_lines(dtr=v))
        self.chk_rts.toggled.connect(lambda v: self._worker.set_lines(rts=v))

        self.send_panel.send_clicked.connect(self._on_send_clicked)
        self.send_panel.timer_toggled.connect(self._on_timer_toggled)
        self.send_panel.mode_changed.connect(self._on_tx_mode_changed)
        self.send_panel.encoding_changed.connect(self._on_encoding_changed)
        self.send_panel.cycle_params_changed.connect(self._on_cycle_params_changed)

        self.stats_panel.btn_reset.clicked.connect(self._reset_counters)
        self.preset_panel.apply_requested.connect(self._apply_preset)
        self.preset_panel.delete_requested.connect(self._delete_preset)
        self.preset_panel.save_requested.connect(self._save_preset)

        self._shortcuts = []
        for seq, slot in (
            ("Ctrl+Return", self._on_send_clicked),
            ("Ctrl+Enter", self._on_send_clicked),
            ("Ctrl+O", self._toggle_port),
            ("Ctrl+K", self._clear_rx),
            ("F5", lambda: self._refresh_ports(silent=False)),
        ):
            sc = QShortcut(QKeySequence(seq), self)
            sc.setContext(Qt.ShortcutContext.WindowShortcut)
            sc.activated.connect(slot)
            self._shortcuts.append(sc)

    def _refresh_ports(self, silent: bool) -> None:
        ports = list_serial_ports()
        signature = tuple((p.device, p.description) for p in ports)
        if silent and signature == self._ports_signature:
            return
        self._ports_signature = signature

        previous = self.cmb_port.currentData()
        self.cmb_port.blockSignals(True)
        self.cmb_port.clear()
        for p in ports:
            self.cmb_port.addItem(p.label, p.device)
            self.cmb_port.setItemData(self.cmb_port.count() - 1, p.hwid, Qt.ItemDataRole.ToolTipRole)
        if not ports:
            self.cmb_port.addItem("（未检测到串口）", "")
        if previous:
            idx = self.cmb_port.findData(previous)
            if idx >= 0:
                self.cmb_port.setCurrentIndex(idx)
        self.cmb_port.blockSignals(False)

        if not silent:
            self._flash(f"检测到 {len(ports)} 个串口")

    def _collect_config(self) -> SerialConfig:
        baud_text = self.cmb_baud.currentText().strip()
        try:
            baud = int(baud_text)
        except ValueError:
            raise ValueError(f"波特率非法：{baud_text!r}") from None
        flow = self.cmb_flow.currentData() or "none"
        return SerialConfig(
            port=self.cmb_port.currentData() or "",
            baudrate=baud,
            bytesize=int(self.cmb_databits.currentData() or 8),
            parity=self.cmb_parity.currentData() or "N",
            stopbits=float(self.cmb_stopbits.currentData() or 1),
            rtscts=(flow == "rtscts"),
            xonxoff=(flow == "xonxoff"),
            dsrdtr=(flow == "dsrdtr"),
        )

    def _apply_config(self, cfg: SerialConfig) -> None:
        idx = self.cmb_port.findData(cfg.port)
        if idx >= 0:
            self.cmb_port.setCurrentIndex(idx)
        self.cmb_baud.setCurrentText(str(cfg.baudrate))
        i = self.cmb_databits.findData(cfg.bytesize)
        if i >= 0:
            self.cmb_databits.setCurrentIndex(i)
        i = self.cmb_parity.findData(cfg.parity)
        if i >= 0:
            self.cmb_parity.setCurrentIndex(i)
        i = self.cmb_stopbits.findData(cfg.stopbits)
        if i >= 0:
            self.cmb_stopbits.setCurrentIndex(i)
        flow = "rtscts" if cfg.rtscts else "xonxoff" if cfg.xonxoff else "dsrdtr" if cfg.dsrdtr else "none"
        i = self.cmb_flow.findData(flow)
        if i >= 0:
            self.cmb_flow.setCurrentIndex(i)

    def _toggle_port(self) -> None:
        if self._demo:
            self._flash("演示模式不打开真实串口，去掉 --demo 参数即可正常使用")
            return
        if self._worker.is_open:
            self._worker.close_port()
            return
        try:
            cfg = self._collect_config()
        except ValueError as exc:
            self._flash(str(exc), error=True)
            return
        if not cfg.port:
            QMessageBox.warning(self, "无法打开", "没有选中可用的串口，请先插入设备并刷新。")
            return
        self.btn_open.setEnabled(False)
        self.btn_open.setText("打开中…")
        self._worker.open_port(cfg)

    def _set_connected(self, connected: bool) -> None:
        self._connected = connected
        for w in (
            self.cmb_port, self.cmb_baud, self.cmb_databits, self.cmb_stopbits,
            self.cmb_parity, self.cmb_flow, self.btn_refresh,
        ):
            w.setEnabled(not connected)
        self.btn_open.setEnabled(True)
        self.btn_open.setText("关闭串口" if connected else "打开串口")
        self.btn_open.setProperty("variant", "danger" if connected else "primary")
        self.btn_open.style().unpolish(self.btn_open)
        self.btn_open.style().polish(self.btn_open)
        if connected:
            cfg = self._worker.config
            name = cfg.port if cfg else ""
            baud = cfg.baudrate if cfg else ""
            self.lbl_state.setText(f'<span style="color:{C["ok"]}">●</span> {name} @ {baud}')
        else:
            self.lbl_state.setText(f'<span style="color:{C["text_faint"]}">●</span> 未连接')

    # ================================================================== 事件
    def _poll_events(self) -> None:
        for kind, payload in self._worker.poll_events():
            if kind == "opened":
                self._set_connected(True)
                self._flash(f"{payload} 已打开")
                self._rx_fmt.reset()
                self._tx_fmt.reset()
            elif kind == "open_error":
                self._set_connected(False)
                self._flash(str(payload), error=True)
                QMessageBox.critical(self, "打开失败", str(payload))
            elif kind == "closed":
                self._set_connected(False)
                if self.send_panel.running:
                    self.send_panel.set_running(False)
                self._flash(str(payload))
            elif kind == "io_error":
                self._flash(str(payload), error=True)
            elif kind == "warn":
                self._flash(str(payload), error=True)
            elif kind == "cycle_started":
                self._flash(f"定时发送中，间隔 {payload} ms")
            elif kind == "cycle_done":
                self.send_panel.set_running(False)
                self._flash(f"定时发送完成，共 {payload} 条")

    # ================================================================== 接收
    def _on_rx_tick(self) -> None:
        self._poll_events()

        # 自适应预算：用「上一帧到现在」的间隔判断事件循环是否吃紧。
        # 渲染跟不上就收缩每帧字符数（宁可少显示也不卡），宽裕时再放开。
        now = time.monotonic()
        if self._last_tick:
            gap = now - self._last_tick
            target = RX_TICK_MS / 1000.0
            if gap > target * 1.5:
                self._budget = max(BUDGET_MIN, int(self._budget * 0.75))
            elif gap < target * 1.25:
                self._budget = min(BUDGET_MAX, int(self._budget * 1.08))
        self._last_tick = now
        self._display_used = 0

        tx_chunks = self._worker.drain_tx_echo(max_items=128)
        if tx_chunks:
            self._render_tx(tx_chunks)

        chunks = self._worker.drain_rx(max_items=512, max_bytes=512 * 1024)
        if not chunks:
            return
        # 极端碎片化（每包 1~2 字节）时，逐包插入的开销会盖过收益，
        # 把超出的部分并成一块，保住帧率
        if len(chunks) > MAX_BLOCKS_PER_TICK:
            head = chunks[: MAX_BLOCKS_PER_TICK - 1]
            tail = b"".join(chunks[MAX_BLOCKS_PER_TICK - 1 :])
            chunks = head + [tail]
        self._render_rx(chunks)

    def _render_rx(self, chunks: list[bytes]) -> None:
        """按「一次接收事件」逐块渲染：每块单独一行、单独打时间戳。

        串口没有消息边界，但驱动一次读到的连续数据通常就是设备发来的一帧；
        按块断行能保证一包数据不会被 16 字节列宽切到两行去。
        """
        for data in chunks:
            if not data:
                continue
            self._ring.append(data)
            self._rx_total += len(data)
            self._rx_frames += 1

            # 本帧还剩多少「显示字符」预算；超出部分只记日志/缓冲，不渲染。
            budget = 0 if self._paused else max(0, self._budget - self._display_used)
            per_byte = 3 if self._rx_mode == "hex" else 1
            show_bytes = min(len(data), budget // per_byte)
            head = data[:show_bytes]
            tail = data[show_bytes:]

            # 开时间戳时按包断行：先清掉 HEX 列号再补换行，两者缺一不可
            #   · 不清列号：上一包正好填满 16 字节时，本包会自己先吐一个换行，
            #     变成「时间戳一行、数据另一行」（历史 bug）；
            #   · 不补换行：包与包会首尾相接粘在同一行。
            # 关时间戳时不打断，保持连续数据流（跨包按 16 字节自然折行）。
            ts_on = self.chk_ts.isChecked()
            if ts_on:
                self._rx_fmt.start_new_line()
                self.rx_view.insert_break_if_needed()

            if head:
                text = self._rx_fmt.format(
                    head,
                    self._rx_mode,
                    hex_width=self._hex_width,
                    encoding=self.send_panel.encoding(),
                )
                if text:
                    if self._log is not None:
                        self._log.write_block("RX", text)
                    stamp = self._timestamp() + RX_MARK if ts_on else ""
                    self.rx_view.append_text(text, stamp=stamp)
                    self._display_used += len(text) + len(stamp)

            if tail:
                self._display_dropped += len(tail)
                self._last_drop = time.monotonic()
                if self._paused:
                    self._logged_paused += len(tail)
                if self._log is not None:
                    # 仍然要格式化后落盘，保证日志是完整数据流
                    rest = self._rx_fmt.format(
                        tail,
                        self._rx_mode,
                        hex_width=self._hex_width,
                        encoding=self.send_panel.encoding(),
                    )
                    if rest:
                        self._log.write_block("RX", rest)

    def _render_tx(self, chunks: list[bytes]) -> None:
        ts_on = self.chk_ts.isChecked()
        for payload in chunks:
            if not payload:
                continue
            self._tx_echo_count += 1
            if ts_on:
                self._tx_fmt.start_new_line()
            text = self._tx_fmt.format(
                payload,
                self.send_panel.mode_value(),
                hex_width=self._hex_width,
                encoding=self.send_panel.encoding(),
            )
            if not text:
                continue
            stamp = self._timestamp() + TX_MARK if ts_on else ""
            self.send_panel.append_echo(text, stamp=stamp)
            if not text.endswith("\n"):
                self.send_panel.append_echo("\n")
        self.send_panel.set_echo_count(self._tx_echo_count)

    @staticmethod
    def _timestamp() -> str:
        """返回 [HH:MM:SS.mmm] 形式的时间前缀。"""
        now = time.time()
        clock = time.strftime("%H:%M:%S", time.localtime(now))
        return f"[{clock}.{int(now * 1000) % 1000:03d}]"

    def _on_rx_mode_changed(self, mode: str) -> None:
        self._rx_mode = mode
        self._rx_fmt.reset()
        self.rx_view.insert_break_if_needed()

    def _on_tx_mode_changed(self, _mode: str) -> None:
        self._tx_fmt.reset()

    def _on_hex_width_changed(self, _index: int) -> None:
        self._hex_width = int(self.cmb_hexwidth.currentData() or 16)
        self._rx_fmt.reset()
        self.rx_view.insert_break_if_needed()

    def _on_frame_gap_changed(self, ms: int) -> None:
        # 直接改属性即可：工作线程每个循环都会读它，float 赋值在 GIL 下是原子的
        self._worker.frame_gap = max(0, int(ms)) / 1000.0

    def _on_ts_toggled(self, on: bool) -> None:
        if on:
            self.rx_view.insert_break_if_needed()

    def _on_encoding_changed(self, enc: str) -> None:
        self._rx_fmt.reset(enc)
        self._tx_fmt.reset(enc)
        self.rx_view.insert_break_if_needed()

    def _on_pause_toggled(self, paused: bool) -> None:
        self._paused = paused
        if not paused:
            self._logged_paused = 0
        self.btn_pause.setText("继续" if paused else "暂停")

    def _clear_rx(self) -> None:
        self.rx_view.clear()
        self.rx_fmt_reset()

    def rx_fmt_reset(self) -> None:
        self._rx_fmt.reset()
        self._tx_fmt.reset()

    # ================================================================== 发送
    def _ensure_open(self) -> bool:
        if self._worker.is_open or self._demo:
            return True
        self._flash("串口未打开", error=True)
        return False

    def _on_send_clicked(self) -> None:
        if self.send_panel.running:
            self._stop_cycle("已停止定时发送")
            return
        if not self._ensure_open():
            return
        try:
            payloads = self.send_panel.collect_payloads()
        except ValueError as exc:
            self._flash(f"发送内容有误：{exc}", error=True)
            return
        if self.send_panel.progressive():
            idx = self._progressive_idx % len(payloads)
            self._progressive_idx += 1
            payload = payloads[idx]
        else:
            payload = payloads[0]
        self._worker.send(payload)
        if self._demo:
            self._demo_echo(payload)

    def _on_timer_toggled(self, on: bool) -> None:
        if on:
            self._start_cycle()
        else:
            self._stop_cycle("已停止定时发送")

    def _start_cycle(self) -> None:
        if not self._ensure_open():
            self.send_panel.set_running(False)
            return
        try:
            payloads = self.send_panel.collect_payloads()
        except ValueError as exc:
            self._flash(f"发送内容有误：{exc}", error=True)
            self.send_panel.set_running(False)
            return
        self._worker.start_cycle(
            self.send_panel.interval_ms(), payloads, self.send_panel.limit()
        )
        self.send_panel.set_running(True)

    def _stop_cycle(self, message: str = "") -> None:
        self._worker.stop_cycle()
        self.send_panel.set_running(False)
        if message:
            self._flash(message)

    def _on_cycle_params_changed(self) -> None:
        # 运行中改间隔/次数：立即按新参数重启节拍器
        if self.send_panel.running:
            self._start_cycle()

    def _demo_echo(self, payload: bytes) -> None:
        self._render_tx([payload])

    # ================================================================== 统计
    def _on_stats_tick(self) -> None:
        rx_rate = self._rx_meter.update(self._rx_total)
        self._tx_total = self._worker.tx_bytes
        tx_rate = self._tx_meter.update(self._tx_total)

        uptime = "--:--"
        if self._worker.connected_at:
            s = int(time.monotonic() - self._worker.connected_at)
            uptime = f"{s // 3600:02d}:{s % 3600 // 60:02d}:{s % 60:02d}"

        self.stats_panel.update_values(
            rx_total=self._rx_total,
            rx_rate=rx_rate,
            tx_total=self._tx_total,
            tx_rate=tx_rate,
            frames=self._rx_frames,
            uptime=uptime,
            dropped=self._display_dropped + self._worker.rx_dropped,
            buffer_size=self._ring.size,
            errors=self._worker.write_timeouts,
            peak=self._rx_meter.peak,
        )

        # 接收区角标：优先级 暂停 > 限流
        if self._paused:
            self.rx_view.set_badge(
                f"已暂停 · 期间收到 {human_bytes(self._logged_paused)}（仍计入统计与缓冲）"
            )
        elif self._last_drop and time.monotonic() - self._last_drop < 2.0:
            self.rx_view.set_badge(f"显示限流 · 已跳过 {human_bytes(self._display_dropped)}")
        else:
            self.rx_view.set_badge("")

        self.lbl_rx.setText(f"RX {human_bytes(self._rx_total)}")
        self.lbl_tx.setText(f"TX {human_bytes(self._tx_total)}")
        self.lbl_rate.setText(f"↓{human_rate(rx_rate)}  ↑{human_rate(tx_rate)}")
        self.lbl_buf.setText(f"缓冲 {human_bytes(self._ring.size)}")
        if self._log is not None:
            self.lbl_log_state.setText("● 记录中")
            self.lbl_log_state.setStyleSheet(f"color:{C['error']}")
        else:
            self.lbl_log_state.setText("")

    def _reset_counters(self) -> None:
        self._worker.reset_counters()
        self._rx_total = 0
        self._tx_total = 0
        self._rx_frames = 0
        self._display_dropped = 0
        self._tx_echo_count = 0
        self._rx_meter.reset()
        self._tx_meter.reset()
        self.stats_panel.reset()
        self._flash("计数已重置")

    # ================================================================== 保存
    def _save_view_text(self) -> None:
        path = self.rx_view.save_as(f"receive_{time.strftime('%Y%m%d_%H%M%S')}.txt", self)
        if path:
            self._flash(f"已保存到 {path}")

    def _save_ring(self, binary: bool) -> None:
        data = self._ring.snapshot()
        if not data:
            self._flash("接收缓冲为空", error=True)
            return
        stamp = time.strftime("%Y%m%d_%H%M%S")
        default = f"{default_log_dir()}/recv_{stamp}.{'bin' if binary else 'txt'}"
        filters = "二进制文件 (*.bin);;所有文件 (*)" if binary else "文本文件 (*.txt);;所有文件 (*)"
        path, _ = QFileDialog.getSaveFileName(self, "导出接收缓冲", default, filters)
        if not path:
            return
        try:
            if binary:
                with open(path, "wb") as fh:
                    fh.write(data)
            else:
                fmt = StreamFormatter(self.send_panel.encoding())
                text = fmt.format(
                    data, self._rx_mode, hex_width=self._hex_width,
                    encoding=self.send_panel.encoding(),
                )
                with open(path, "w", encoding="utf-8", newline="\n") as fh:
                    fh.write(text)
        except OSError as exc:
            self._flash(f"保存失败：{exc}", error=True)
            return
        self._flash(f"已导出 {human_bytes(len(data))} 到 {path}")

    def _toggle_log(self, on: bool) -> None:
        if not on:
            self._stop_log()
            return
        default = f"{default_log_dir()}/serial_{time.strftime('%Y%m%d_%H%M%S')}.log"
        path, _ = QFileDialog.getSaveFileName(self, "选择日志文件", default, "日志文件 (*.log *.txt)")
        if not path:
            self.btn_log.setChecked(False)
            return
        writer = AsyncLogWriter(path)
        if not writer.start():
            self._flash(writer.error, error=True)
            self.btn_log.setChecked(False)
            return
        self._log = writer
        self._log_path = path
        writer.write_line(f"# 串口助手日志 {time.strftime('%Y-%m-%d %H:%M:%S')}")
        self._flash(f"日志写入 {path}")

    def _stop_log(self) -> None:
        if self._log is not None:
            self._log.stop()
            self._log = None
            self._log_path = ""
            self._flash("日志已停止")
        self.btn_log.setChecked(False)

    # ================================================================== 预设
    def _preset_payload(self) -> dict[str, Any]:
        try:
            cfg = self._collect_config().as_dict()
        except ValueError:
            cfg = {}
        return {
            "config": cfg,
            "display": {
                "mode": self._rx_mode,
                "hex_width": self._hex_width,
                "timestamp": self.chk_ts.isChecked(),
                "max_lines": self.spin_lines.value(),
                "frame_gap": self.spin_gap.value(),
                "encoding": self.send_panel.encoding(),
            },
            "send": {
                "mode": self.send_panel.mode_value(),
                "ending": self.send_panel.cmb_ending.currentData(),
                "interval": self.send_panel.interval_ms(),
                "progressive": self.send_panel.progressive(),
            },
        }

    def _save_preset(self) -> None:
        name, ok = QInputDialog.getText(self, "保存预设", "预设名称：")
        name = (name or "").strip()
        if not ok or not name:
            return
        if self._presets.get(name) is not None:
            ret = QMessageBox.question(self, "覆盖预设", f"预设「{name}」已存在，是否覆盖？")
            if ret != QMessageBox.StandardButton.Yes:
                return
        self._presets.put(name, self._preset_payload())
        self._reload_preset_list(name)
        self._flash(f"预设「{name}」已保存")

    def _delete_preset(self, name: str) -> None:
        ret = QMessageBox.question(self, "删除预设", f"确定删除预设「{name}」？")
        if ret != QMessageBox.StandardButton.Yes:
            return
        self._presets.remove(name)
        self._reload_preset_list()
        self._flash(f"预设「{name}」已删除")

    def _apply_preset(self, name: str) -> None:
        payload = self._presets.get(name)
        if not payload:
            return
        cfg = payload.get("config")
        if cfg and not self._worker.is_open:
            self._apply_config(SerialConfig.from_dict(cfg))
        disp = payload.get("display", {})
        if disp.get("mode"):
            self.rx_mode.set_current(disp["mode"])
            self._on_rx_mode_changed(disp["mode"])
        if disp.get("hex_width") is not None:
            i = self.cmb_hexwidth.findData(disp["hex_width"])
            if i >= 0:
                self.cmb_hexwidth.setCurrentIndex(i)
        if disp.get("timestamp") is not None:
            self.chk_ts.setChecked(bool(disp["timestamp"]))
        if disp.get("max_lines"):
            self.spin_lines.setValue(int(disp["max_lines"]))
        if disp.get("frame_gap") is not None:
            self.spin_gap.setValue(int(disp["frame_gap"]))
        if disp.get("ui_scale"):
            self._set_scale(float(disp["ui_scale"]))
        if disp.get("encoding"):
            i = self.send_panel.cmb_encoding.findData(disp["encoding"])
            if i >= 0:
                self.send_panel.cmb_encoding.setCurrentIndex(i)
        send = payload.get("send", {})
        if send.get("mode"):
            self.send_panel.set_mode(send["mode"])
        if send.get("ending"):
            i = self.send_panel.cmb_ending.findData(send["ending"])
            if i >= 0:
                self.send_panel.cmb_ending.setCurrentIndex(i)
        if send.get("interval"):
            self.send_panel.spin_interval.setValue(int(send["interval"]))
        if send.get("progressive") is not None:
            self.send_panel.chk_progressive.setChecked(bool(send["progressive"]))
        self._flash(f"已应用预设「{name}」")

    def _reload_preset_list(self, select: str | None = None) -> None:
        self.preset_panel.set_names(self._presets.names(), select)

    # ================================================================== 提示
    def _flash(self, message: str, error: bool = False) -> None:
        if not message:
            return
        self.lbl_tip.setText(message)
        self.lbl_tip.setStyleSheet(f"color:{C['error'] if error else C['text_dim']}")
        self._flash_seq += 1
        seq = self._flash_seq
        # 只在期间没有新消息时清空，避免旧定时器把新提示吃掉
        QTimer.singleShot(5000, lambda: self.lbl_tip.setText("") if self._flash_seq == seq else None)

    # ================================================================== 演示
    def _start_demo(self) -> None:
        self.cmb_port.clear()
        self.cmb_port.addItem("DEMO · 虚拟数据源", "DEMO")
        self.btn_open.setEnabled(False)
        self.btn_open.setToolTip("演示模式下不占用真实串口")
        self.lbl_state.setText(f'<span style="color:{C["warn"]}">●</span> 演示模式（无硬件）')
        self.send_panel.input.setPlainText("AT+INFO?\nAT+VER?\nAT+STATUS?")
        self._demo_timer = QTimer(self)
        self._demo_timer.setInterval(60)
        self._demo_timer.timeout.connect(self._demo_tick)
        self._demo_timer.start()
        self._flash("演示模式：正在生成模拟数据，可用于验证界面与性能")

    def _demo_tick(self) -> None:
        self._demo_counter += 1
        n = self._demo_counter
        binary = self._rx_mode == "hex" and n % 3 == 0
        if binary:
            frame = bytes(
                [0xAA, 0x55, 0x10, n & 0xFF, (n * 7) & 0xFF, 0x00, 0x00, 0x00,
                 0x12, 0x34, 0x56, 0x78, 0x9A, 0xBC, 0xDE, 0xF0]
            )
        elif n % 3 == 0:
            frame = (
                f"$GNRMC,0245{n % 60:02d}.00,A,3112.3456,N,12128.7654,E,0.12,"
                f"182.3,031126,,,A*6C\r\n"
            ).encode()
        else:
            frame = (
                f"$GNGGA,0245{n % 60:02d}.00,3112.3456,N,12128.7654,E,1,12,0.8,"
                f"32.1,M,11.2,M,,*5F\r\n"
            ).encode()
        try:
            self._worker.rx_queue.put(frame)
        except Exception:
            pass

    # ================================================================== 状态存取
    def _restore_state(self) -> None:
        cfg = self._settings.get("config")
        if isinstance(cfg, dict):
            try:
                self._apply_config(SerialConfig.from_dict(cfg))
            except Exception:
                pass
        ui = self._settings.get("ui", {})
        saved_scale = None
        if isinstance(ui, dict):
            saved_scale = ui.get("ui_scale")
            if isinstance(saved_scale, (int, float)) and abs(float(saved_scale) - self._scale) > 1e-6:
                # 先切缩放（不调窗口），窗口尺寸稍后按保存的几何值决定
                self._set_scale(float(saved_scale), resize_window=False)
            if ui.get("rx_mode") in ("text", "hex"):
                self.rx_mode.set_current(ui["rx_mode"])
                self._on_rx_mode_changed(ui["rx_mode"])
            if ui.get("tx_mode") in ("text", "hex"):
                self.send_panel.set_mode(ui["tx_mode"])
            if ui.get("hex_width") is not None:
                i = self.cmb_hexwidth.findData(ui["hex_width"])
                if i >= 0:
                    self.cmb_hexwidth.setCurrentIndex(i)
            if ui.get("timestamp") is not None:
                self.chk_ts.setChecked(bool(ui["timestamp"]))
            if ui.get("max_lines"):
                self.spin_lines.setValue(int(ui["max_lines"]))
            if ui.get("frame_gap") is not None:
                self.spin_gap.setValue(int(ui["frame_gap"]))
            if ui.get("encoding"):
                i = self.send_panel.cmb_encoding.findData(ui["encoding"])
                if i >= 0:
                    self.send_panel.cmb_encoding.setCurrentIndex(i)
            if ui.get("interval"):
                self.send_panel.spin_interval.setValue(int(ui["interval"]))
            if ui.get("progressive") is not None:
                self.send_panel.chk_progressive.setChecked(bool(ui["progressive"]))
        geo = self._settings.get("geometry")
        if isinstance(geo, list) and len(geo) == 2:
            w, h = int(geo[0]), int(geo[1])
            if saved_scale is None:
                # 老版本没有缩放概念，几何值是 100% 下的尺寸，
                # 按新默认比例折算一下，升级后窗口不会反而变大
                w, h = int(w * self._scale), int(h * self._scale)
            self.resize(max(self.minimumWidth(), w), max(self.minimumHeight(), h))
        last_preset = self._settings.get("last_preset")
        self._reload_preset_list(last_preset if isinstance(last_preset, str) else None)

    def _save_state(self) -> None:
        try:
            self._settings.set("config", self._collect_config().as_dict())
        except ValueError:
            pass
        self._settings.set(
            "ui",
            {
                "rx_mode": self._rx_mode,
                "hex_width": self._hex_width,
                "timestamp": self.chk_ts.isChecked(),
                "max_lines": self.spin_lines.value(),
                "frame_gap": self.spin_gap.value(),
                "ui_scale": self._scale,
                "encoding": self.send_panel.encoding(),
                "tx_mode": self.send_panel.mode_value(),
                "interval": self.send_panel.interval_ms(),
                "progressive": self.send_panel.progressive(),
            },
        )
        self._settings.set("geometry", [self.width(), self.height()])
        cur = self.preset_panel.current_name()
        if cur:
            self._settings.set("last_preset", cur)
        self._settings.save()

    def showEvent(self, event) -> None:  # noqa: N802
        super().showEvent(event)
        if not self._min_synced:
            self._min_synced = True
            self._sync_minimum_size()
            # 必须在原生窗口创建之后再改，否则 hwnd 还拿不到
            apply_dark_titlebar(self)

    def closeEvent(self, event) -> None:  # noqa: N802
        self._rx_timer.stop()
        self._stats_timer.stop()
        self._scan_timer.stop()
        if self._demo_timer is not None:
            self._demo_timer.stop()
        self._save_state()
        if self._log is not None:
            self._log.stop()
            self._log = None
        self._worker.shutdown()
        self._worker.join(timeout=1.5)
        super().closeEvent(event)
