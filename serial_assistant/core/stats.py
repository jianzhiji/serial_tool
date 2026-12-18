"""速率统计。

只做一件事：根据「累计字节数 + 时间戳」算滑动窗口速率。
界面每 200ms 喂一次累计值，避免把计数逻辑分散到收发热路径上。
"""

from __future__ import annotations

import time
from collections import deque


class RateMeter:
    __slots__ = ("_window", "_samples", "current", "peak", "total")

    def __init__(self, window: float = 1.2) -> None:
        self._window = window
        self._samples: deque[tuple[float, int]] = deque(maxlen=64)
        self.current = 0.0
        self.peak = 0.0
        self.total = 0

    def update(self, total: int, now: float | None = None) -> float:
        now = time.monotonic() if now is None else now
        self.total = total
        self._samples.append((now, total))
        while len(self._samples) > 2 and now - self._samples[0][0] > self._window:
            self._samples.popleft()
        t0, b0 = self._samples[0]
        dt = now - t0
        if dt >= 0.05:
            # 窗口内平均值；乘以窗口长度做一点补偿，读数更接近瞬时值
            self.current = max(0.0, (total - b0) / dt)
        if self.current > self.peak:
            self.peak = self.current
        return self.current

    def reset(self) -> None:
        self._samples.clear()
        self.current = 0.0
        self.peak = 0.0
        self.total = 0


def human_bytes(n: float) -> str:
    """人类可读的字节数，固定 2 位小数，宽度稳定便于对齐。"""
    if n < 1024:
        return f"{n:.0f} B"
    for unit in ("KB", "MB", "GB"):
        n /= 1024.0
        if n < 1024 or unit == "GB":
            return f"{n:.1f} {unit}"
    return f"{n:.1f} GB"


def human_rate(n: float) -> str:
    return human_bytes(n) + "/s"
