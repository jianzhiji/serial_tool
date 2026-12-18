"""异步日志写入。

磁盘 IO（尤其是 Windows 上杀软/网络盘）抖一下就能让 UI 卡半秒，所以
日志一定是「独立线程 + 队列」：UI 只负责往内存队列里塞已经格式化好的文本，
落盘节奏由后台线程控制（攒够 64KB 或 0.4s 刷一次）。
队列满时丢新数据并计数，绝不反过来阻塞采集线程。
"""

from __future__ import annotations

import queue
import threading
import time
from pathlib import Path


class AsyncLogWriter:
    def __init__(self, path: str | Path, *, max_queue: int = 20000) -> None:
        self.path = Path(path)
        self._q: queue.Queue[str] = queue.Queue(maxsize=max_queue)
        self._stop = threading.Event()
        self._thread: threading.Thread | None = None
        self._fh = None
        self.written_lines = 0
        self.dropped_lines = 0
        self.error: str = ""
        self._pending = 0

    # ------------------------------------------------------------------ 生命周期
    def start(self) -> bool:
        try:
            self.path.parent.mkdir(parents=True, exist_ok=True)
            self._fh = open(self.path, "a", encoding="utf-8", newline="\n", buffering=64 * 1024)
        except OSError as exc:
            self.error = f"无法创建日志文件：{exc}"
            return False
        self._thread = threading.Thread(target=self._run, name="log-writer", daemon=True)
        self._thread.start()
        return True

    def stop(self) -> None:
        self._stop.set()
        if self._thread is not None:
            self._thread.join(timeout=2.0)
        if self._fh is not None:
            try:
                self._fh.flush()
                self._fh.close()
            except OSError:
                pass
            self._fh = None

    # ------------------------------------------------------------------ 写入
    def write_block(self, direction: str, text: str) -> None:
        """写入一块已格式化的文本，仅在块首加时间戳与方向标记。"""
        if not text:
            return
        stamp = time.strftime("%H:%M:%S") + f".{int(time.time() * 1000) % 1000:03d}"
        body = f"[{stamp}] {direction}  {text}"
        if not body.endswith("\n"):
            body += "\n"
        try:
            self._q.put_nowait(body)
        except queue.Full:
            self.dropped_lines += 1

    def write_line(self, text: str) -> None:
        try:
            self._q.put_nowait(text.rstrip("\n") + "\n")
        except queue.Full:
            self.dropped_lines += 1

    # ------------------------------------------------------------------ 线程体
    def _run(self) -> None:
        buf: list[str] = []
        buf_bytes = 0
        last_flush = time.monotonic()
        while not self._stop.is_set() or not self._q.empty():
            try:
                item = self._q.get(timeout=0.15)
                buf.append(item)
                buf_bytes += len(item)
                # 一次尽量多取，减少锁竞争
                while buf_bytes < 256 * 1024:
                    try:
                        more = self._q.get_nowait()
                    except queue.Empty:
                        break
                    buf.append(more)
                    buf_bytes += len(more)
            except queue.Empty:
                pass

            now = time.monotonic()
            if buf and (buf_bytes >= 64 * 1024 or now - last_flush >= 0.4):
                self._flush(buf)
                buf.clear()
                buf_bytes = 0
                last_flush = now
        if buf:
            self._flush(buf)

    def _flush(self, buf: list[str]) -> None:
        if self._fh is None:
            return
        try:
            self._fh.write("".join(buf))
            self._fh.flush()
            self.written_lines += len(buf)
        except OSError as exc:
            self.error = f"写入日志失败：{exc}"

    @property
    def pending(self) -> int:
        return self._q.qsize()
