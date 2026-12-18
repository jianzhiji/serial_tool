"""核心层自检：编解码正确性 + 格式化吞吐。可直接运行：

    python tools/selftest.py
"""

from __future__ import annotations

import os
import random
import sys
import time

sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from serial_assistant.core.codec import StreamFormatter, parse_hex, unescape  # noqa: E402
from serial_assistant.core.ringbuffer import ByteRing  # noqa: E402
from serial_assistant.core.stats import RateMeter, human_bytes  # noqa: E402


def check_parse_hex() -> None:
    assert parse_hex("") == b""
    assert parse_hex("AA BB") == b"\xaa\xbb"
    assert parse_hex("aa,bb;cc") == b"\xaa\xbb\xcc"
    assert parse_hex("0xAA 0X0b") == b"\xaa\x0b"
    assert parse_hex("AABB\nCCDD") == b"\xaa\xbb\xcc\xdd"
    assert parse_hex(" 48 65 6C 6C 6F ") == b"Hello"
    for bad in ("AA B", "GG", "A"):
        try:
            parse_hex(bad)
        except ValueError:
            pass
        else:
            raise AssertionError(f"应当报错：{bad!r}")
    print("✓ parse_hex")


def check_unescape() -> None:
    assert unescape(r"a\r\nb") == "a\r\nb"
    assert unescape(r"AT\x0d\x0a") == "AT\r\n"
    assert unescape(r"\\n") == r"\n"
    print("✓ unescape")


def check_hex_wrap() -> None:
    f = StreamFormatter()
    out1 = f.format(bytes(range(10)), "hex", hex_width=16)
    assert out1 == "00 01 02 03 04 05 06 07 08 09", out1
    out2 = f.format(bytes(range(10, 20)), "hex", hex_width=16)
    assert out2.startswith(" 0A 0B"), repr(out2)
    # 拼起来后每行都必须正好 16 个字节
    joined = out1 + out2
    lines = [ln for ln in joined.split("\n") if ln]
    for ln in lines[:-1]:
        assert len(ln.split()) == 16, ln
    assert len(lines[-1].split()) == 4, lines[-1]
    # 恰好整行结束后的下一块必须以换行开头
    f2 = StreamFormatter()
    a = f2.format(bytes(16), "hex", hex_width=16)
    b = f2.format(bytes(range(1, 5)), "hex", hex_width=16)
    assert b.startswith("\n"), repr(b)
    print("✓ hex 16 字节换行（跨块对齐）")


def check_text_incremental() -> None:
    f = StreamFormatter()
    payload = "中文测试🙂".encode("utf-8")
    pieces = [payload[i : i + 3] for i in range(0, len(payload), 3)]
    out = "".join(f.format(p, "text") for p in pieces)
    assert out == "中文测试🙂", out
    # GBK
    f2 = StreamFormatter("gbk")
    g = "温度=25℃".encode("gbk")
    out2 = "".join(f2.format(g[i : i + 2], "text", encoding="gbk") for i in range(0, len(g), 2))
    assert out2 == "温度=25℃", out2
    print("✓ 文本增量解码（UTF-8 / GBK 跨块不乱码）")


def bench_format() -> None:
    data = bytes(random.getrandbits(8) for _ in range(64 * 1024))
    f = StreamFormatter()
    t0 = time.perf_counter()
    n = 0
    for _ in range(16):  # 1MB 数据
        f.format(data, "hex", hex_width=16)
        n += len(data)
    dt = time.perf_counter() - t0
    print(f"  HEX 格式化：{n / 1024 / 1024:.1f} MB / {dt * 1000:.0f} ms → {n / dt / 1024 / 1024:.1f} MB/s")

    f2 = StreamFormatter()
    text = ("NMEA sentence $GPGGA,123519,4807.038,N,01131.000,E,1,08,0.9,545.4,M,46.9,M,,*47\r\n" * 900).encode()
    t0 = time.perf_counter()
    f2.format(text, "text")
    dt = time.perf_counter() - t0
    print(f"  文本格式化：{len(text) / 1024:.0f} KB / {dt * 1000:.0f} ms")


def check_ring() -> None:
    r = ByteRing(64 * 1024)
    for _ in range(100):
        r.append(b"x" * 8192)
    assert r.size <= 64 * 1024
    assert r.total == 100 * 8192
    assert len(r.snapshot()) == r.size
    print(f"✓ ByteRing（total={human_bytes(r.total)}, 保留={human_bytes(r.size)}）")


def check_rate() -> None:
    m = RateMeter()
    t = 1000.0
    for i in range(20):
        m.update(i * 1000, now=t + i * 0.2)
    assert 4000 < m.current < 6000, m.current
    print(f"✓ RateMeter（{human_bytes(m.current)}/s）")


if __name__ == "__main__":
    check_parse_hex()
    check_unescape()
    check_hex_wrap()
    check_text_incremental()
    check_ring()
    check_rate()
    bench_format()
    print("全部通过")
