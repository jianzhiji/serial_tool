"""容量受限的字节环形缓冲。

用途：即使关闭「显示」甚至关闭「日志」，落进缓冲的接收数据依然能被
一次性导出成文件。用 deque 存分片、按总量淘汰最旧分片，追加是 O(1)，
不会像 bytearray 那样每次切片搬移整块内存。
"""

from __future__ import annotations

from collections import deque


class ByteRing:
    __slots__ = ("_chunks", "_size", "_cap", "total", "dropped")

    def __init__(self, capacity: int = 4 * 1024 * 1024) -> None:
        self._chunks: deque[bytes] = deque()
        self._size = 0
        self._cap = max(64 * 1024, int(capacity))
        self.total = 0      # 累计流入字节数（不受容量限制）
        self.dropped = 0    # 因超容量被淘汰的字节数

    def append(self, data: bytes) -> None:
        if not data:
            return
        self.total += len(data)
        self._chunks.append(data)
        self._size += len(data)
        while self._size > self._cap and len(self._chunks) > 1:
            old = self._chunks.popleft()
            self._size -= len(old)
            self.dropped += len(old)

    def snapshot(self) -> bytes:
        return b"".join(self._chunks)

    def clear(self) -> None:
        self._chunks.clear()
        self._size = 0
        self.total = 0
        self.dropped = 0

    @property
    def size(self) -> int:
        return self._size

    @property
    def capacity(self) -> int:
        return self._cap
