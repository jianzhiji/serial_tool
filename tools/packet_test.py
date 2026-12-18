"""按包断行的回归测试：验证「一包数据不会跨行、时间戳不会单独占一行」。

    python tools/packet_test.py

构造几组典型包长（正好填满 16 字节行 / 不足 / 超长），检查渲染出的每一行
都是 `[时间]收←◆数据` 且字节数与包长一致。
"""

from __future__ import annotations

import os
import re
import sys
import time

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import Qt  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

from serial_assistant.ui.main_window import MainWindow  # noqa: E402
from serial_assistant.ui.theme import apply_theme  # noqa: E402

LINE_RE = re.compile(r"^\[(\d{2}:\d{2}:\d{2}\.\d{3})\]收←◆(.*)$")


def pump(app: QApplication, seconds: float = 0.4) -> None:
    end = time.monotonic() + seconds
    while time.monotonic() < end:
        app.processEvents()
        time.sleep(0.01)


def main() -> int:
    app = QApplication(sys.argv[:1])
    apply_theme(app)
    win = MainWindow(demo=False)
    win.setAttribute(Qt.WidgetAttribute.WA_DontShowOnScreen, True)
    win.resize(1200, 800)
    win.show()

    win.rx_mode.set_current("hex")
    win._on_rx_mode_changed("hex")
    win.chk_ts.setChecked(True)
    win.rx_view.clear()
    pump(app, 0.2)

    # 关键组合：16 字节正好填满一行，紧接着的短包过去会被挤到下一行
    packets = [
        bytes(range(0x10)),
        bytes(range(0x07)),
        bytes(range(0x10)),
        bytes(range(0x03)),
        bytes(0x20),          # 超过一行的长包，应当按 16 字节折行
        b"\xff\x01\x00\x02\x11\x00\x14",
    ]
    for pkt in packets:
        win._worker.rx_queue.put(pkt)
        pump(app, 0.08)      # 每包间隔一帧，模拟真实到达节奏
    pump(app, 0.5)

    lines = [ln for ln in win.rx_view.text().splitlines() if ln.strip()]
    print(f"渲染出 {len(lines)} 行：")
    for ln in lines:
        print("  " + ln)

    problems = []
    # 以「带时间戳的行」为包起点，把后续无时间戳的续行归到同一包里
    groups: list[list[str]] = []
    for ln in lines:
        if ln.startswith("["):
            groups.append([ln])
        elif groups:
            groups[-1].append(ln)
        else:
            problems.append(f"开头出现无时间戳的行：{ln!r}")

    if len(groups) != len(packets):
        problems.append(f"包数 {len(groups)} ≠ 发出 {len(packets)}")

    for idx, group in enumerate(groups):
        head = group[0]
        m = LINE_RE.match(head)
        if not m:
            problems.append(f"第 {idx + 1} 包首行格式不符：{head!r}")
            continue
        body = m.group(2).strip()
        if not body:
            problems.append(f"第 {idx + 1} 包只有时间戳，没有数据")
        tokens = body.split() + [t for ln in group[1:] for t in ln.split()]
        if len(tokens) != len(packets[idx]):
            problems.append(
                f"第 {idx + 1} 包共 {len(tokens)} 字节 ≠ 发出 {len(packets[idx])} 字节（跨行拆分）"
            )
        # 续行必须整行都是 16 字节，不能出现半截
        for ln in group[1:]:
            if len(ln.split()) != 16:
                problems.append(f"第 {idx + 1} 包续行长度异常：{len(ln.split())} 字节")

    if problems:
        print()
        print("❌ 发现问题：")
        for msg in problems:
            print("  - " + msg)
        return 1
    # ---- 场景二：关闭时间戳时，数据应连续流动，包间不能丢分隔空格 ----
    win.chk_ts.setChecked(False)
    win.rx_view.clear()
    win._rx_fmt.reset()
    pump(app, 0.15)
    for pkt in (bytes(range(0x10)), bytes(range(0x10, 0x20))):
        win._worker.rx_queue.put(pkt)
        pump(app, 0.1)
    pump(app, 0.4)

    joined = win.rx_view.text().strip()
    expect_tokens = [f"{i:02X}" for i in range(0x20)]
    got_tokens = joined.split()
    print()
    print("关闭时间戳时的输出：")
    for ln in joined.splitlines():
        print("  " + ln)
    if got_tokens != expect_tokens:
        print()
        print("❌ 关闭时间戳后数据流被破坏：")
        print(f"  期望 {len(expect_tokens)} 个字节，实际 {len(got_tokens)} 个")
        return 1
    if "0F00" in joined or "1F20" in joined:
        print()
        print("❌ 跨包处丢了分隔空格")
        return 1

    print()
    print("✓ 按包断行正常：每包独立成行、时间戳与数据同行、长包按 16 字节折行")
    print("✓ 关闭时间戳时数据连续流动，跨包分隔正确")
    return 0


if __name__ == "__main__":
    sys.exit(main())
