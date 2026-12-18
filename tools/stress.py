"""高压测试：往接收管线灌数据，测量 UI 线程的卡顿与吞吐。

    python tools/stress.py [MB/s] [秒数] [text|hex]

关注三个指标：
- 最大卡顿（心跳定时器的最大间隔）：直接反映「界面会不会卡住」；
- 单帧渲染耗时：每 25ms 一次渲染的耗时上限；
- 显示丢弃：限流生效情况（数据仍在缓冲/日志里）。
"""

from __future__ import annotations

import os
import sys
import threading
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt, QTimer  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from serial_assistant.ui.main_window import MainWindow  # noqa: E402
from serial_assistant.ui.theme import apply_theme  # noqa: E402


class Feeder(threading.Thread):
    """按目标速率匀速投递数据，模拟真实串口时序。"""

    def __init__(self, q, rate_bps: int, duration: float, chunk_size: int = 8192) -> None:
        super().__init__(daemon=True)
        self.q = q
        self.rate = rate_bps
        self.duration = duration
        self.chunk = bytes(range(256)) * (chunk_size // 256)
        self.produced = 0
        self._stop = threading.Event()

    def run(self) -> None:
        t0 = time.monotonic()
        sent = 0
        while not self._stop.is_set():
            target = (time.monotonic() - t0) * self.rate
            while sent < target:
                self.q.put(self.chunk)
                sent += len(self.chunk)
                self.produced += len(self.chunk)
            if time.monotonic() - t0 > self.duration:
                break
            time.sleep(0.002)


def main() -> int:
    rate_mb = float(sys.argv[1]) if len(sys.argv) > 1 else 2.0
    seconds = float(sys.argv[2]) if len(sys.argv) > 2 else 10.0
    mode = sys.argv[3] if len(sys.argv) > 3 else "hex"

    app = QApplication(sys.argv[:1])
    apply_theme(app)
    win = MainWindow(demo=False)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.resize(1400, 900)
    win.show()
    win.rx_mode.set_current(mode)
    win._on_rx_mode_changed(mode)

    # 统计渲染耗时
    tick = {"n": 0, "sum": 0.0, "max": 0.0}
    orig_tick = win._on_rx_tick

    def timed_tick() -> None:
        t0 = time.perf_counter()
        orig_tick()
        dt = time.perf_counter() - t0
        tick["n"] += 1
        tick["sum"] += dt
        tick["max"] = max(tick["max"], dt)

    win._rx_timer.timeout.disconnect()
    win._rx_timer.timeout.connect(timed_tick)

    # 统计实际渲染字符数
    rendered = {"chars": 0}
    orig_append = win.rx_view.append_text

    def counting_append(text: str, stamp: str = "") -> None:
        rendered["chars"] += len(text) + len(stamp)
        orig_append(text, stamp=stamp)

    win.rx_view.append_text = counting_append

    # 心跳：50ms 定时器，间隔被拉长即说明 UI 线程被阻塞
    beat = {"last": time.monotonic(), "max": 0.0, "n": 0, "gaps": []}

    def on_beat() -> None:
        now = time.monotonic()
        gap = now - beat["last"]
        beat["max"] = max(beat["max"], gap)
        beat["gaps"].append(gap)
        beat["last"] = now
        beat["n"] += 1

    hb = QTimer()
    hb.setTimerType(Qt.TimerType.PreciseTimer)
    hb.setInterval(50)
    hb.timeout.connect(on_beat)

    state = {"feeder": None, "cpu0": 0.0, "wall0": 0.0}

    def start_test() -> None:
        # 预热：等首次布局/绘制完成，避免把启动开销算进卡顿
        win._display_dropped = 0
        win._rx_total = 0
        win._rx_frames = 0
        beat["last"] = time.monotonic()
        hb.start()
        state["cpu0"] = time.process_time()
        state["wall0"] = time.monotonic()
        state["feeder"] = Feeder(win._worker.rx_queue, int(rate_mb * 1024 * 1024), seconds)
        state["feeder"].start()
        QTimer.singleShot(int(seconds * 1000) + 400, app.quit)

    QTimer.singleShot(800, start_test)
    app.exec()

    feeder = state["feeder"]
    wall = time.monotonic() - state["wall0"]
    cpu = time.process_time() - state["cpu0"]
    consumed = win._rx_total
    print(f"\n=== 压测结果（目标 {rate_mb} MB/s，{seconds:.0f}s，{mode} 模式）===")
    print(f"投递        : {feeder.produced / 1048576:.1f} MB")
    print(f"UI 消费     : {consumed / 1048576:.1f} MB  ({consumed / wall / 1048576:.2f} MB/s)")
    print(f"实际渲染    : {rendered['chars'] / 1048576:.1f} M 字符")
    print(f"显示丢弃    : {win._display_dropped / 1048576:.2f} MB（限流保护，数据仍在缓冲）")
    print(f"渲染帧数    : {tick['n']}，平均 {tick['sum'] / max(1, tick['n']) * 1000:.2f} ms/帧，"
          f"最大 {tick['max'] * 1000:.2f} ms")
    g = sorted(beat["gaps"]) or [0.0]
    p50 = g[len(g) // 2] * 1000
    p95 = g[min(len(g) - 1, int(len(g) * 0.95))] * 1000
    print(f"心跳间隔    : p50 {p50:.0f}ms / p95 {p95:.0f}ms / 最大 {beat['max'] * 1000:.0f}ms"
          f"（理想 50ms，>150ms 肉眼可感）")
    print(f"CPU 占用    : {cpu / wall * 100:.0f}%（含后台线程与格式化）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
