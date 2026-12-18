"""串口 IO 线程。

设计要点（都是为了「高速收发不卡 UI」）：
- 打开/关闭/读/写/定时发送全部在一个后台线程里完成，UI 线程永不碰
  pyserial 的阻塞调用（Windows 上打开串口、write 都可能阻塞几百毫秒）。
- 读取采用「攒批」策略：连续读进本地 bytearray，攒到 16KB 或过了 6ms
  才投递一帧给 UI，把上千次小读合并成一次跨线程投递。
- 定时发送的节拍器也在本线程，用 monotonic 时钟算绝对 deadline，
  UI 的 QTimer 抖动不会传导成发送间隔抖动。
- 与 UI 只通过 queue 通信，不用信号槽跨线程，避免高频率信号排队。
"""

from __future__ import annotations

import os
import queue
import re
import threading
import time
from dataclasses import asdict, dataclass
from typing import Any

import serial
from serial.tools import list_ports

RX_FLUSH_BYTES = 16 * 1024     # 攒够这么多字节立即投递
RX_FLUSH_SECONDS = 0.05        # 兜底：再慢也至少 50ms 投递一次
# 分帧间隔：最后一个字节之后静默这么久才认为「一帧收完」。
# USB 转串口（CH340/CP210x 等）常把同一帧拆成两个 URB 送达（例如先来 1 字节
# 帧头 FF，其余字节 1ms 后再到），不设间隔就会被切成两包、显示成两行。
DEFAULT_FRAME_GAP = 0.004
READ_TIMEOUT_IDLE = 0.002      # 空闲时的读超时，保证能及时察觉「静默」
READ_CHUNK_LIMIT = 64 * 1024   # 单次 read 上限
RX_QUEUE_MAX_CHUNKS = 4000     # UI 侧积压上限，超过则丢帧（计入 dropped）
TX_ECHO_MAX = 2048             # 回显队列上限
MAX_CMD_PER_LOOP = 32
MAX_CATCHUP_SENDS = 32

BAUD_PRESETS = [
    300, 600, 1200, 2400, 4800, 9600, 14400, 19200, 38400, 57600,
    115200, 128000, 230400, 256000, 460800, 500000, 576000, 921600,
    1000000, 1500000, 2000000, 3000000, 4000000,
]


@dataclass
class SerialConfig:
    port: str = ""
    baudrate: int = 115200
    bytesize: int = 8
    parity: str = "N"
    stopbits: float = 1
    rtscts: bool = False
    dsrdtr: bool = False
    xonxoff: bool = False

    def to_kwargs(self) -> dict[str, Any]:
        return {
            "port": self.port,
            "baudrate": int(self.baudrate),
            "bytesize": int(self.bytesize),
            "parity": self.parity,
            "stopbits": float(self.stopbits),
            "rtscts": bool(self.rtscts),
            "dsrdtr": bool(self.dsrdtr),
            "xonxoff": bool(self.xonxoff),
        }

    def as_dict(self) -> dict[str, Any]:
        return asdict(self)

    @classmethod
    def from_dict(cls, d: dict[str, Any]) -> "SerialConfig":
        fields = cls.__dataclass_fields__
        return cls(**{k: v for k, v in (d or {}).items() if k in fields})


@dataclass
class PortInfo:
    device: str
    description: str = ""
    hwid: str = ""

    @property
    def label(self) -> str:
        desc = self.description.strip()
        if not desc or desc.lower() in {"n/a", "none"}:
            return self.device
        if desc.upper().startswith(self.device.upper()):
            return desc
        return f"{self.device} · {desc}"


def _natural_key(text: str) -> list[Any]:
    return [int(t) if t.isdigit() else t.lower() for t in re.split(r"(\d+)", text)]


def list_serial_ports() -> list[PortInfo]:
    ports = []
    for p in list_ports.comports():
        ports.append(PortInfo(p.device, p.description or "", p.hwid or ""))
    ports.sort(key=lambda x: _natural_key(x.device))
    return ports


def _friendly_open_error(cfg: SerialConfig, exc: BaseException) -> str:
    msg = str(exc)
    low = msg.lower()
    if "permission" in low or "拒绝访问" in msg or "access is denied" in low:
        return f"{cfg.port} 打开失败：端口被其他程序占用，或当前用户权限不足"
    if "filenotfound" in low or "系统找不到" in msg or "cannot find" in low:
        return f"{cfg.port} 不存在，可能已被拔出"
    return f"{cfg.port} 打开失败：{msg}"


class SerialWorker(threading.Thread):
    """独占串口的后台线程。所有跨线程交互都走 queue。"""

    def __init__(self) -> None:
        super().__init__(name="serial-io", daemon=True)
        self.rx_queue: queue.Queue[bytes] = queue.Queue()
        self.tx_queue: queue.Queue[bytes] = queue.Queue()
        self.event_queue: queue.Queue[tuple[str, Any]] = queue.Queue()
        self._cmd: queue.Queue[tuple] = queue.Queue()
        self._tx_now: queue.Queue[bytes] = queue.Queue()
        self._stop_evt = threading.Event()

        self._ser: serial.Serial | None = None
        self._cfg: SerialConfig | None = None
        self._timeout_cache = -1.0
        self.connected_at = 0.0
        # 分帧间隔（秒），UI 可改；0 表示收到即投递、不按帧合并
        self.frame_gap = DEFAULT_FRAME_GAP

        # 累计计数（只在工作线程写，UI 只读，int 读取在 GIL 下是原子的）
        self.rx_bytes = 0
        self.tx_bytes = 0
        self.rx_chunks = 0
        self.tx_packets = 0
        self.rx_dropped = 0
        self.tx_echo_dropped = 0
        self.write_timeouts = 0

        # 定时 / 循环发送状态
        self._interval = 0.0
        self._payloads: list[bytes] = []
        self._payload_idx = 0
        self._limit = 0
        self._sent_count = 0
        self._next_deadline = 0.0
        self._cycle_on = False
        self.cycle_missed = 0

    # ---------------------------------------------------------------- 对外接口
    @property
    def is_open(self) -> bool:
        return self._ser is not None

    @property
    def config(self) -> SerialConfig | None:
        return self._cfg

    @property
    def cycle_active(self) -> bool:
        return self._cycle_on

    def open_port(self, cfg: SerialConfig) -> None:
        self._cmd.put(("open", cfg))

    def close_port(self) -> None:
        self._cmd.put(("close",))

    def send(self, payload: bytes) -> None:
        if payload:
            self._tx_now.put(payload)

    def start_cycle(self, interval_ms: int, payloads: list[bytes], limit: int = 0) -> None:
        self._cmd.put(("cycle", max(1, int(interval_ms)), list(payloads), int(limit)))

    def stop_cycle(self) -> None:
        self._cmd.put(("cycle_stop",))

    def update_cycle_payloads(self, payloads: list[bytes]) -> None:
        self._cmd.put(("payloads", list(payloads)))

    def set_lines(self, dtr: bool | None = None, rts: bool | None = None) -> None:
        self._cmd.put(("lines", dtr, rts))

    def reset_counters(self) -> None:
        self._cmd.put(("reset",))

    def shutdown(self) -> None:
        self._stop_evt.set()
        self._cmd.put(("close",))

    def drain_rx(self, max_items: int = 256, max_bytes: int = 1 << 20) -> list[bytes]:
        out: list[bytes] = []
        total = 0
        q = self.rx_queue
        while len(out) < max_items and total < max_bytes:
            try:
                chunk = q.get_nowait()
            except queue.Empty:
                break
            out.append(chunk)
            total += len(chunk)
        return out

    def drain_tx_echo(self, max_items: int = 256) -> list[bytes]:
        out: list[bytes] = []
        q = self.tx_queue
        while len(out) < max_items:
            try:
                out.append(q.get_nowait())
            except queue.Empty:
                break
        return out

    def poll_events(self, max_items: int = 16) -> list[tuple[str, Any]]:
        out: list[tuple[str, Any]] = []
        while len(out) < max_items:
            try:
                out.append(self.event_queue.get_nowait())
            except queue.Empty:
                break
        return out

    # ---------------------------------------------------------------- 线程主体
    def run(self) -> None:
        acc = bytearray()
        acc_t0 = time.monotonic()
        idle_since = acc_t0

        while not self._stop_evt.is_set():
            if self._ser is None:
                acc.clear()
                try:
                    cmd = self._cmd.get(timeout=0.1)
                except queue.Empty:
                    continue
                self._process_cmd(cmd)
                continue

            # 1) 处理命令（限量，避免命令风暴饿死收发）
            for _ in range(MAX_CMD_PER_LOOP):
                try:
                    cmd = self._cmd.get_nowait()
                except queue.Empty:
                    break
                self._process_cmd(cmd)
            ser = self._ser
            if ser is None:
                continue

            # 2) 发送：手动队列 + 定时节拍
            self._wait_for_deadline(ser)
            self._service_sender(ser)
            ser = self._ser
            if ser is None:
                continue

            # 3) 读取（读超时与下一个发送 deadline 对齐）
            try:
                timeout = self._read_timeout()
                # timeout setter 会触发底层 SetCommTimeouts，务必去抖，否则每轮
                # 都是一次系统调用
                if abs(timeout - self._timeout_cache) > 0.0005:
                    ser.timeout = timeout
                    self._timeout_cache = timeout
                waiting = ser.in_waiting
                chunk = ser.read(min(waiting, READ_CHUNK_LIMIT)) if waiting else ser.read(1)
                pending = ser.in_waiting if chunk else 0
            except (serial.SerialException, OSError) as exc:
                self._handle_io_failure(f"读取失败：{exc}")
                acc.clear()
                continue

            now = time.monotonic()
            if chunk:
                if not acc:
                    # acc_t0 必须标记「本次积累的第一个字节」。
                    # 只在投递后更新的话，空闲一段时间后它就成了陈旧的起点，
                    # now - acc_t0 必然超过 50ms 兜底阈值，导致闲置后的第一帧
                    # 刚收到第一个字节就被投递出去（一帧被拆成两行）。
                    acc_t0 = now
                acc += chunk
                idle_since = now
                # 三个投递条件：攒满、兜底超时、或者「不分帧」模式下已无积压
                if (
                    len(acc) >= RX_FLUSH_BYTES
                    or now - acc_t0 >= RX_FLUSH_SECONDS
                    or (self.frame_gap <= 0 and pending == 0)
                ):
                    self._emit_rx(bytes(acc))
                    acc.clear()
                    acc_t0 = now
                    idle_since = now
            elif acc and now - idle_since >= self.frame_gap:
                # 静默够久 → 一帧结束，整包投递（驱动拆包的情况在这里被合并）
                self._emit_rx(bytes(acc))
                acc.clear()
                acc_t0 = now

        self._close_quiet()

    # ---------------------------------------------------------------- 收发实现
    def _emit_rx(self, data: bytes) -> None:
        self.rx_bytes += len(data)
        self.rx_chunks += 1
        if self.rx_queue.qsize() > RX_QUEUE_MAX_CHUNKS:
            self.rx_dropped += len(data)
            return
        self.rx_queue.put(data)

    def _write(self, ser: serial.Serial, payload: bytes) -> bool:
        try:
            ser.write(payload)
        except serial.SerialTimeoutException:
            self.write_timeouts += 1
            self.event_queue.put(("warn", "写入超时：对端流控生效或线路阻塞，本次数据可能未发出"))
            return False
        except (serial.SerialException, OSError) as exc:
            self._handle_io_failure(f"写入失败：{exc}")
            return False
        self.tx_bytes += len(payload)
        self.tx_packets += 1
        if self.tx_queue.qsize() < TX_ECHO_MAX:
            self.tx_queue.put(payload)
        else:
            self.tx_echo_dropped += len(payload)
        return True

    def _service_sender(self, ser: serial.Serial) -> None:
        for _ in range(64):
            try:
                payload = self._tx_now.get_nowait()
            except queue.Empty:
                break
            if not self._write(ser, payload):
                return

        if not self._cycle_on:
            return

        guard = 0
        now = time.monotonic()
        while self._cycle_on and now >= self._next_deadline and guard < MAX_CATCHUP_SENDS:
            guard += 1
            payload = self._payloads[self._payload_idx % len(self._payloads)]
            self._payload_idx += 1
            if not self._write(ser, payload):
                return
            self._sent_count += 1
            self._next_deadline += self._interval
            if self._limit and self._sent_count >= self._limit:
                self._stop_cycle(notify=True)
                return
            now = time.monotonic()
            # 落后过多（系统卡顿 / 对端流控）就放弃补发，重新对齐节拍，
            # 否则会瞬间喷出一大串补发数据把现象搞乱
            if now - self._next_deadline > max(0.2, 8 * self._interval):
                self._next_deadline = now + self._interval
                self.cycle_missed += 1
                break

    def _read_timeout(self) -> float:
        # 空闲时用短超时，才能在下一次 read 里及时判定「静默满一帧」；
        # 有定时发送任务时还要与发送 deadline 对齐。
        base = READ_TIMEOUT_IDLE
        if self._cycle_on:
            remain = self._next_deadline - time.monotonic()
            base = min(base, max(0.001, remain))
        return base

    def _wait_for_deadline(self, ser: serial.Serial) -> None:
        """发送前的高精度等待。

        串口 read 的 timeout 受驱动与系统时钟粒度限制（Windows 上经常被量化
        到十几毫秒），拿它当节拍器会有明显抖动。临近发送点时改用 time.sleep
        ——Python 3.11+ 在 Windows 上走高精度定时器，误差在 1ms 量级。
        有数据待读时不做等待，优先保证接收延迟。
        """
        if not self._cycle_on:
            return
        remain = self._next_deadline - time.monotonic()
        if 0 < remain <= 0.020 and not ser.in_waiting:
            time.sleep(remain)

    # ---------------------------------------------------------------- 命令处理
    def _process_cmd(self, cmd: tuple) -> None:
        kind = cmd[0]
        if kind == "open":
            self._open(cmd[1])
        elif kind == "close":
            self._close("已关闭串口")
        elif kind == "cycle":
            self._start_cycle(cmd[1], cmd[2], cmd[3])
        elif kind == "cycle_stop":
            self._stop_cycle(notify=False)
        elif kind == "payloads":
            if cmd[1]:
                self._payloads = cmd[1]
                self._payload_idx = 0
        elif kind == "lines":
            self._set_lines(cmd[1], cmd[2])
        elif kind == "reset":
            self.rx_bytes = self.tx_bytes = 0
            self.rx_chunks = self.tx_packets = 0
            self.rx_dropped = self.tx_echo_dropped = 0
            self.write_timeouts = 0
            self.cycle_missed = 0

    def _open(self, cfg: SerialConfig) -> None:
        self._close(None)
        kwargs = cfg.to_kwargs()
        url = kwargs.pop("port")
        if os.name == "posix" and "://" not in url:
            # 独占打开只在 POSIX 上有效，Windows 传了会直接抛异常
            kwargs["exclusive"] = True
        try:
            # 支持 pyserial 的 URL 形式端口（loop://、socket://、spy://），
            # 方便无硬件时做端到端自测
            if "://" in url:
                ser = serial.serial_for_url(url, timeout=0.01, write_timeout=1.0, **kwargs)
            else:
                ser = serial.Serial(port=url, timeout=0.01, write_timeout=1.0, **kwargs)
            try:
                ser.reset_input_buffer()
                ser.reset_output_buffer()
            except (serial.SerialException, OSError):
                pass
        except Exception as exc:  # noqa: BLE001 - 需要把任何驱动异常都转成提示
            self.event_queue.put(("open_error", _friendly_open_error(cfg, exc)))
            return
        self._ser = ser
        self._cfg = cfg
        self._timeout_cache = -1.0
        self.connected_at = time.monotonic()
        self.event_queue.put(("opened", cfg.port))

    def _close(self, reason: str | None) -> None:
        self._stop_cycle(notify=False)
        ser, self._ser = self._ser, None
        self._cfg = None
        self.connected_at = 0.0
        if ser is not None:
            try:
                ser.close()
            except (serial.SerialException, OSError):
                pass
        if reason:
            self.event_queue.put(("closed", reason))

    def _close_quiet(self) -> None:
        self._close(None)

    def _handle_io_failure(self, message: str) -> None:
        if self._ser is None:
            return
        self.event_queue.put(("io_error", message))
        self._close("串口连接已断开")

    def _start_cycle(self, interval_ms: int, payloads: list[bytes], limit: int) -> None:
        payloads = [p for p in payloads if p]
        if not payloads or interval_ms <= 0:
            self._stop_cycle(notify=False)
            return
        self._payloads = payloads
        self._payload_idx = 0
        self._interval = interval_ms / 1000.0
        self._limit = max(0, limit)
        self._sent_count = 0
        self._next_deadline = time.monotonic() + self._interval
        self._cycle_on = True
        self.event_queue.put(("cycle_started", interval_ms))

    def _stop_cycle(self, notify: bool) -> None:
        was_on = self._cycle_on
        self._cycle_on = False
        if notify and was_on:
            self.event_queue.put(("cycle_done", self._sent_count))

    def _set_lines(self, dtr: bool | None, rts: bool | None) -> None:
        ser = self._ser
        if ser is None:
            return
        try:
            if dtr is not None:
                ser.dtr = dtr
            if rts is not None:
                ser.rts = rts
        except (serial.SerialException, OSError) as exc:
            self.event_queue.put(("warn", f"设置 DTR/RTS 失败：{exc}"))
