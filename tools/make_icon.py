"""生成 exe 图标（build/app.ico）。

不依赖 Pillow：用 QPainter 渲染多尺寸 PNG，再按 ICO 容器格式拼装
（Vista 之后 Windows 支持 ICO 里直接放 PNG 数据）。

    python tools/make_icon.py [输出路径]
"""

from __future__ import annotations

import os
import struct
import sys

os.environ.pop("QT_QPA_PLATFORM", None)
sys.path.insert(0, os.path.dirname(os.path.dirname(os.path.abspath(__file__))))

from PySide6.QtCore import QBuffer, QByteArray, QRectF, Qt  # noqa: E402
from PySide6.QtGui import QColor, QFont, QLinearGradient, QPainter, QPainterPath, QPixmap  # noqa: E402
from PySide6.QtWidgets import QApplication  # noqa: E402

SIZES = (16, 24, 32, 48, 64, 128, 256)


def render(size: int) -> QPixmap:
    pm = QPixmap(size, size)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    p.setRenderHint(QPainter.RenderHint.TextAntialiasing, True)

    # 圆角底板 + 蓝色渐变，和界面主色一致
    path = QPainterPath()
    inset = size * 0.03
    path.addRoundedRect(QRectF(inset, inset, size - inset * 2, size - inset * 2), size * 0.22, size * 0.22)
    grad = QLinearGradient(0, 0, size, size)
    grad.setColorAt(0.0, QColor("#5B97FF"))
    grad.setColorAt(1.0, QColor("#2B5FC4"))
    p.fillPath(path, grad)

    # 底部的“数据流”三条短线，暗示串口波形
    p.setPen(Qt.PenStyle.NoPen)
    p.setBrush(QColor(255, 255, 255, 46))
    bar_w = size * 0.09
    gap = size * 0.14
    y = size * 0.70
    for i in range(3):
        p.drawRoundedRect(
            QRectF(size * 0.5 - gap + i * gap - bar_w / 2, y, bar_w, size * 0.09),
            bar_w / 2,
            bar_w / 2,
        )

    # 主字母 S
    p.setPen(QColor("#FFFFFF"))
    f = QFont("Consolas")
    f.setPixelSize(max(8, int(size * 0.56)))
    f.setBold(True)
    p.setFont(f)
    p.drawText(QRectF(0, -size * 0.06, size, size), Qt.AlignmentFlag.AlignCenter, "S")
    p.end()
    return pm


def to_png_bytes(pm: QPixmap) -> bytes:
    ba = QByteArray()
    buf = QBuffer(ba)
    buf.open(QBuffer.OpenModeFlag.WriteOnly)
    pm.save(buf, "PNG")
    buf.close()
    return bytes(ba)


def write_ico(path: str, sizes: tuple[int, ...] = SIZES) -> None:
    blobs = [(s, to_png_bytes(render(s))) for s in sizes]
    count = len(blobs)
    header = struct.pack("<HHH", 0, 1, count)
    offset = 6 + 16 * count
    entries = b""
    for size, data in blobs:
        dim = 0 if size >= 256 else size
        entries += struct.pack("<BBBBHHII", dim, dim, 0, 0, 1, 32, len(data), offset)
        offset += len(data)
    os.makedirs(os.path.dirname(os.path.abspath(path)), exist_ok=True)
    with open(path, "wb") as fh:
        fh.write(header + entries + b"".join(d for _, d in blobs))


def main() -> int:
    out = sys.argv[1] if len(sys.argv) > 1 else os.path.join("build", "app.ico")
    app = QApplication.instance() or QApplication(sys.argv[:1])
    write_ico(out)
    print(f"图标已生成：{out}（{os.path.getsize(out) / 1024:.1f} KB）")
    return 0


if __name__ == "__main__":
    sys.exit(main())
