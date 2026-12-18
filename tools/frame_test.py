"""分帧回归测试：验证「一帧被驱动拆成两次送达」时能合并成一包。

    python tools/frame_test.py

USB 转串口（CH340/CP210x 等）常把同一帧分成两个 URB：先来 1 字节帧头，
1ms 后再来剩余字节。只要分帧间隔设置得当，这些碎片应当合并成一帧。

注意：这里直接写底层串口对象，而不是走 worker.send() 队列 —— 走队列的话
两次 send 可能被工作线程合并成一次 write()，时序就不受测试控制了。
"""

from __future__ import annotations

import os
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from serial_assistant.core.port_worker import SerialConfig, SerialWorker  # noqa: E402

FRAME = b"\xff\x01\x00\x00\x00\x00\x01"


def wait_event(worker: SerialWorker, kind: str, timeout: float = 3.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for k, payload in worker.poll_events():
            if k == kind:
                return payload
            if k in ("open_error", "io_error"):
                raise AssertionError(f"{k}: {payload}")
        time.sleep(0.005)
    raise AssertionError(f"未收到事件 {kind}")


def send_split(port, delay: float) -> None:
    """模拟驱动拆包：先发帧头，隔 delay 再发其余字节。"""
    port.write(FRAME[:1])
    time.sleep(delay)
    port.write(FRAME[1:])
    time.sleep(0.15)   # 等接收线程把这一帧收完


def collect(worker: SerialWorker, wait: float = 0.25) -> list[bytes]:
    """收集一段时间内的所有投递块。"""
    chunks: list[bytes] = []
    end = time.monotonic() + wait
    while time.monotonic() < end:
        chunks.extend(worker.drain_rx())
        time.sleep(0.005)
    return chunks


def main() -> int:
    worker = SerialWorker()
    worker.start()
    worker.open_port(SerialConfig(port="loop://", baudrate=115200))
    wait_event(worker, "opened")
    port = worker._ser

    failures = []

    def case(title: str, gap_ms: int, delay_ms: int, expect: int) -> None:
        worker.frame_gap = gap_ms / 1000.0
        worker.drain_rx()
        time.sleep(0.05)              # 让上一轮的尾巴彻底排空
        send_split(port, delay_ms / 1000.0)
        chunks = collect(worker)
        shown = [c.hex(" ").upper() for c in chunks]
        print(f"{title}：分帧 {gap_ms}ms / 间隔 {delay_ms}ms → {len(chunks)} 块 {shown}")
        if len(chunks) != expect:
            failures.append(f"{title}：期望 {expect} 块，实际 {len(chunks)} 块")

    # 时间参数刻意留足余量：Windows 的定时器/读超时会被量化到 ~15.6ms，
    # 用 3ms / 12ms 这种临界值会让用例本身变得随机。
    # 1) 窗口远大于字节间隔 → 合并成一帧（用户遇到的驱动拆包场景）
    case("驱动拆包", 40, 3, 1)
    # 2) 关闭分帧 → 还原成两包，证明分帧逻辑确实生效
    case("关闭分帧", 0, 30, 2)
    # 3) 字节间隔远大于窗口 → 仍应是两帧，不能无限粘连
    case("超窗数据", 3, 80, 2)

    # 4) 两帧之间有明显间隔，不能粘成一包
    worker.frame_gap = 0.008
    worker.drain_rx()
    port.write(FRAME)
    time.sleep(0.03)
    port.write(FRAME)
    chunks = collect(worker)
    print(f"连续两帧：间隔 30ms → {len(chunks)} 帧")
    if len(chunks) != 2 or any(c != FRAME for c in chunks):
        failures.append("连续两帧被粘包或内容错误")

    worker.shutdown()
    worker.join(timeout=1.0)

    if failures:
        print()
        print("❌ 分帧测试失败：")
        for msg in failures:
            print("  - " + msg)
        return 1
    print()
    print("✓ 分帧正常：驱动拆包能合并、超窗数据不粘连、连续帧不粘包")
    return 0


if __name__ == "__main__":
    sys.exit(main())
