"""字节流 <-> 显示文本的编解码。

三件事集中在这里：
1. 发送侧：十六进制文本解析、转义字符展开；
2. 显示侧：字节流增量格式化为文本，跨数据块保持「每行 N 字节」的列对齐
   与多字节字符（UTF-8/GBK）的完整性；
3. 性能：所有重活都交给 C 实现（binascii / str.translate / str.join），
   不出现逐字节的 Python 循环。
"""

from __future__ import annotations

import binascii
import codecs
import re

__all__ = [
    "parse_hex",
    "unescape",
    "to_hex",
    "StreamFormatter",
]

_SEPARATORS = re.compile(r"[\s,;:_\-]+")
_HEX_ONLY = re.compile(r"^[0-9A-Fa-f]+$")
_ESCAPE = re.compile(r"\\(x[0-9A-Fa-f]{2}|[rnt0\\s])")

_ESCAPE_MAP = {"r": "\r", "n": "\n", "t": "\t", "0": "\0", "\\": "\\", "s": " "}

# 文本模式下把不可见控制字符换成中圆点，避免渲染成空白造成误判
_CTRL_TABLE = {i: "\u00b7" for i in range(32) if i not in (9, 10)}
_CTRL_TABLE[0x7F] = "\u00b7"


def parse_hex(text: str) -> bytes:
    """解析十六进制文本。

    容忍空格、换行、逗号、分号、冒号、下划线、短横线作为分隔符，
    也容忍 ``0x`` 前缀；出现非法字符或半字节时抛出 ValueError（带定位信息）。
    """
    cleaned = _SEPARATORS.sub("", text)
    if "0" in cleaned and ("x" in cleaned or "X" in cleaned):
        cleaned = cleaned.replace("0x", "").replace("0X", "")
    if not cleaned:
        return b""
    if not _HEX_ONLY.match(cleaned):
        bad = next((c for c in cleaned if c not in "0123456789abcdefABCDEF"), "?")
        raise ValueError(f"非法十六进制字符 {bad!r}")
    if len(cleaned) % 2:
        raise ValueError("十六进制字符数为奇数，每个字节需要两位")
    return bytes.fromhex(cleaned)


def unescape(text: str) -> str:
    r"""展开 ``\r`` ``\n`` ``\t`` ``\0`` ``\s`` ``\\`` ``\xNN`` 等转义。"""

    def _repl(m: re.Match[str]) -> str:
        tok = m.group(1)
        if tok[0] in "xX" and len(tok) == 3:
            return chr(int(tok[1:], 16))
        return _ESCAPE_MAP.get(tok, "\\" + tok)

    return _ESCAPE.sub(_repl, text)


def to_hex(data: bytes, upper: bool = True) -> str:
    """字节 -> ``AA BB CC``（binascii 的 C 实现，带分隔符）。"""
    h = binascii.hexlify(data, b" ").decode("ascii")
    return h.upper() if upper else h


def _soft_wrap(text: str, col: int, limit: int) -> tuple[str, int]:
    """给超长行（无换行的二进制误当文本）加软换行，防止单行渲染拖垮视图。

    按行/段推进，循环次数与行数同阶，不做逐字符处理。
    """
    if limit <= 0:
        return text, 0
    out: list[str] = []
    i, n = 0, len(text)
    while i < n:
        room = limit - col
        if n - i <= room:
            out.append(text[i:])
            col += n - i
            break
        cut = text.find("\n", i, i + room)
        if cut >= 0:
            out.append(text[i : cut + 1])
            i = cut + 1
            col = 0
        else:
            out.append(text[i : i + room])
            out.append("\n")
            i += room
            col = 0
    return "".join(out), col


class StreamFormatter:
    """有状态的字节流格式化器，一个方向（RX / TX 回显）各持一个实例。

    状态包含：HEX 视图的当前列号、文本模式的增量解码器。这样即使一个
    多字节字符被 TCP/串口分片切成两块，也不会解出乱码。
    """

    __slots__ = ("_col", "_need_break", "_dec", "_enc", "_text_col")

    def __init__(self, encoding: str = "utf-8") -> None:
        self._col = 0
        self._need_break = False
        self._text_col = 0
        self._enc = encoding
        self._dec = codecs.getincrementaldecoder(encoding)(errors="replace")

    def reset(self, encoding: str | None = None) -> None:
        self._col = 0
        self._need_break = False
        self._text_col = 0
        if encoding:
            self._enc = encoding
        self._dec = codecs.getincrementaldecoder(self._enc)(errors="replace")

    def start_new_line(self) -> None:
        """强制下一段数据从新行开头开始（按包显示时使用）。

        不能只靠视图侧补换行：HEX 视图的列号是跨块延续的，上一包正好填满
        一行时 ``_need_break`` 为真，下一包会自己先吐一个 ``\\n``，于是
        「时间戳一行、数据另一行」。按包渲染前清掉列状态即可根治。
        """
        self._col = 0
        self._need_break = False
        self._text_col = 0

    @property
    def encoding(self) -> str:
        return self._enc

    def format(
        self,
        data: bytes,
        mode: str,
        *,
        hex_width: int = 16,
        upper: bool = True,
        sanitize: bool = True,
        encoding: str | None = None,
    ) -> str:
        if not data:
            return ""
        if mode == "hex":
            return self._format_hex(data, hex_width, upper)
        return self._format_text(data, sanitize, encoding)

    # ------------------------------------------------------------------ HEX
    def _format_hex(self, data: bytes, width: int, upper: bool) -> str:
        n = len(data)
        if width <= 0:
            # 「不换行」模式：仍然给一个很宽的安全上限，避免产生巨型文本块
            text = to_hex(data, upper)
            if self._col:
                text = " " + text
            text, col = _soft_wrap(text, self._text_col, 4096)
            self._text_col = col
            self._col = 1 if text and not text.endswith("\n") else 0
            return text

        parts: list[str] = []
        if self._need_break:
            parts.append("\n")
            self._need_break = False
            self._col = 0
        col = self._col

        i = 0
        while i < n:
            if col:
                # 本行已有字节，先补分隔空格（上一块末尾没有写空格）
                parts.append(" ")
            take = min(width - col, n - i)
            seg = binascii.hexlify(data[i : i + take], b" ")
            parts.append(seg.decode("ascii").upper() if upper else seg.decode("ascii"))
            i += take
            col += take
            if col >= width:
                col = 0
                if i < n:
                    parts.append("\n")
                else:
                    # 正好填满一行：下一块必须先换行
                    self._need_break = True
        self._col = col
        return "".join(parts)

    # ----------------------------------------------------------------- TEXT
    def _format_text(self, data: bytes, sanitize: bool, encoding: str | None) -> str:
        if encoding and encoding != self._enc:
            self._enc = encoding
            self._dec = codecs.getincrementaldecoder(encoding)(errors="replace")
        text = self._dec.decode(data)
        if not text:
            return ""
        if "\r" in text:
            text = text.replace("\r\n", "\n").replace("\r", "\n")
        if sanitize:
            text = text.translate(_CTRL_TABLE)
        text, self._text_col = _soft_wrap(text, self._text_col, 2048)
        return text
