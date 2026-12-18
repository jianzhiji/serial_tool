"""端到端自测：用 pyserial 的 loop:// 虚拟串口验证完整收发链路。

覆盖：打开 / 写入 / 读回 / 计数 / 即时发送 / 定时发送节拍 / 停止 / 关闭。

    python tools/loopback_test.py
"""

from __future__ import annotations

import os
import statistics
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from serial_assistant.core.port_worker import SerialConfig, SerialWorker  # noqa: E402


def collect(worker: SerialWorker, timeout: float = 1.0) -> bytes:
    buf = bytearray()
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        buf += b"".join(worker.drain_rx())
        if buf:
            # 再多收一点，避免只拿到半个回环
            time.sleep(0.02)
            buf += b"".join(worker.drain_rx())
            break
        time.sleep(0.002)
    return bytes(buf)


def wait_event(worker: SerialWorker, kind: str, timeout: float = 2.0):
    end = time.monotonic() + timeout
    while time.monotonic() < end:
        for k, payload in worker.poll_events():
            if k == kind:
                return payload
            if k in ("open_error", "io_error"):
                raise AssertionError(f"{k}: {payload}")
        time.sleep(0.005)
    raise AssertionError(f"未收到事件 {kind}")


def main() -> int:
    worker = SerialWorker()
    worker.start()

    # 1. 打开回环端口
    worker.open_port(SerialConfig(port="loop://", baudrate=115200))
    print("✓ 打开 :", wait_event(worker, "opened"))

    # 2. 单次发送 + 回环读取
    worker.send(b"AT+INFO?\r\n")
    time.sleep(0.1)
    got = collect(worker)
    assert got == b"AT+INFO?\r\n", got
    print(f"✓ 收发 : {got!r}")

    # 3. 定时发送：100ms × 10 条，在 _write 上打点量「调度节拍」
    #    不测「到达时间」，因为测试线程自身抢 GIL 会污染测量
    worker.drain_rx()
    stamps: list[float] = []
    orig_write = worker._write

    def stamped_write(ser, payload):
        stamps.append(time.monotonic())
        return orig_write(ser, payload)

    worker._write = stamped_write
    worker.start_cycle(100, [b"X"], 10)
    end = time.monotonic() + 3.0
    while len(stamps) < 10 and time.monotonic() < end:
        time.sleep(0.02)
    worker._write = orig_write
    worker.stop_cycle()
    assert len(stamps) == 10, f"只发出 {len(stamps)} 条"
    gaps = [(b - a) * 1000 for a, b in zip(stamps, stamps[1:])]
    print(f"✓ 定时 : 10 条，周期 均值 {statistics.mean(gaps):.2f}ms "
          f"σ={statistics.pstdev(gaps):.2f}ms 最大 {max(gaps):.1f}ms")

    # 3b. 回环读取确认数据真的发出去了
    got = collect(worker, timeout=1.0)
    assert got.count(b"X") == 10, got

    # 4. 计数
    assert worker.rx_bytes == 10 + len(b"AT+INFO?\r\n"), worker.rx_bytes
    assert worker.tx_bytes == 10 + len(b"AT+INFO?\r\n")
    print(f"✓ 计数 : RX {worker.rx_bytes} B / TX {worker.tx_bytes} B / 写超时 {worker.write_timeouts}")

    # 5. 关闭
    worker.close_port()
    print("✓ 关闭 :", wait_event(worker, "closed"))
    assert not worker.is_open

    # 6. 打开不存在的端口应给出可读错误
    worker.open_port(SerialConfig(port="COM_DOES_NOT_EXIST"))
    err = wait_event(worker, "open_error")
    print("✓ 错误处理:", err)

    worker.shutdown()
    worker.join(timeout=1.0)
    print("\n全部通过")
    return 0


if __name__ == "__main__":
    sys.exit(main())
