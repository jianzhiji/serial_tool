"""暗色主题：调色板 + 全局 QSS。

用 string.Template 而不是 f-string，因为 QSS 里全是 ``{}`` 规则块。
"""

from __future__ import annotations

import ctypes
import re
import sys
from string import Template

from PySide6.QtCore import QRectF, Qt
from PySide6.QtGui import QColor, QFont, QIcon, QPainter, QPainterPath, QPalette, QPixmap
from PySide6.QtWidgets import QApplication

from ..paths import ui_asset

C = {
    "bg": "#0E1116",
    "panel": "#161A20",
    "panel_alt": "#1D222A",
    "console": "#0A0D11",
    "border": "#262C35",
    "border_light": "#343D4A",
    "text": "#D7DDE6",
    "text_dim": "#8A94A3",
    "text_faint": "#5D6675",
    "accent": "#4C8DFF",
    "accent_hover": "#6EA4FF",
    "accent_dim": "#2B4C82",
    "ok": "#3DDC97",
    "warn": "#F0B44C",
    "error": "#FF6B6B",
    "rx": "#BCCDE2",
    "tx": "#7FE3B0",
}

# ---------------------------------------------------------------- 界面缩放
# QSS 里所有尺寸都用 px 写死，缩放时统一乘系数即可整体放大/缩小；
# 代码里 setFixedWidth 的那些值走 px() 换算，保证两边同步。
DEFAULT_UI_SCALE = 1.0
SCALE_MIN, SCALE_MAX = 0.5, 2.0
_SCALE = DEFAULT_UI_SCALE


def scale() -> float:
    return _SCALE


def set_scale(value: float) -> None:
    global _SCALE
    _SCALE = max(SCALE_MIN, min(SCALE_MAX, float(value)))


def px(n: float) -> int:
    """把设计稿尺寸换算成当前缩放下的像素。"""
    return max(1, int(round(n * _SCALE)))


_PX_RE = re.compile(r"(?<![\d.])(\d+(?:\.\d+)?)px")


def _scale_px(text: str) -> str:
    if abs(_SCALE - 1.0) < 1e-6:
        return text
    return _PX_RE.sub(lambda m: f"{max(1, round(float(m.group(1)) * _SCALE))}px", text)


MONO_FAMILIES = ["Cascadia Mono", "JetBrains Mono", "Consolas", "DejaVu Sans Mono", "monospace"]
UI_FAMILIES = ["Microsoft YaHei UI", "Microsoft YaHei", "PingFang SC", "Segoe UI", "sans-serif"]

_QSS = Template(
    """
QWidget {
    color: $text;
    font-family: "Microsoft YaHei UI", "Microsoft YaHei", "Segoe UI", sans-serif;
    font-size: 12px;
}
QMainWindow, QDialog { background: $bg; }
QWidget#root { background: $bg; }

QToolTip {
    background: $panel_alt; color: $text; border: 1px solid $border_light;
    padding: 5px 8px; border-radius: 6px;
}

/* ---------- 容器 ---------- */
QFrame#topBar {
    background: $panel; border: 1px solid $border; border-radius: 10px;
}
QFrame[role="panel"] {
    background: $panel; border: 1px solid $border; border-radius: 10px;
}
QFrame[role="card"] {
    background: $panel_alt; border: 1px solid $border; border-radius: 8px;
}
QFrame[role="hline"] { background: $border; max-height: 1px; border: none; }
QFrame[role="segwrap"] {
    background: $panel_alt; border: 1px solid $border; border-radius: 7px;
}

QLabel#viewTitle {
    color: $text_dim; font-size: 11px; font-weight: 600; letter-spacing: 1px;
}
QLabel[role="hint"] { color: $text_dim; background: transparent; }
QLabel[role="faint"] { color: $text_faint; background: transparent; }
QLabel[role="value"] {
    color: $text; font-family: "Cascadia Mono", "Consolas", monospace; font-size: 13px;
}
QLabel[role="bigvalue"] {
    color: $text; font-family: "Cascadia Mono", "Consolas", monospace;
    font-size: 15px; font-weight: 600;
}
QLabel[role="badge"] {
    color: $text_dim; background: $panel_alt; border: 1px solid $border;
    border-radius: 8px; padding: 2px 8px; font-size: 11px;
}

/* ---------- 输入控件 ---------- */
QComboBox, QSpinBox, QDoubleSpinBox, QLineEdit {
    background: $panel_alt; border: 1px solid $border; border-radius: 6px;
    padding: 4px 8px; min-height: 17px;
    selection-background-color: $accent_dim; selection-color: #FFFFFF;
}
QComboBox:hover, QSpinBox:hover, QLineEdit:hover { border-color: $border_light; }
QComboBox:focus, QSpinBox:focus, QLineEdit:focus { border-color: $accent; }
QComboBox:disabled, QSpinBox:disabled, QLineEdit:disabled {
    color: $text_faint; background: #171B21; border-color: #20252D;
}
QComboBox::drop-down {
    subcontrol-origin: padding; subcontrol-position: center right;
    width: 20px; border: none; background: transparent;
}
QComboBox::down-arrow { image: url("$asset_dir/chevron-down.svg"); width: 10px; height: 10px; }
QComboBox QAbstractItemView {
    background: $panel_alt; border: 1px solid $border_light; border-radius: 6px;
    padding: 4px; outline: 0; selection-background-color: $accent_dim;
    selection-color: #FFFFFF;
}
QSpinBox::up-button, QDoubleSpinBox::up-button {
    subcontrol-origin: border; subcontrol-position: top right;
    width: 16px; border: none; background: transparent; margin: 2px 2px 0 0;
}
QSpinBox::down-button, QDoubleSpinBox::down-button {
    subcontrol-origin: border; subcontrol-position: bottom right;
    width: 16px; border: none; background: transparent; margin: 0 2px 2px 0;
}
QSpinBox::up-arrow { image: url("$asset_dir/chevron-up.svg"); width: 8px; height: 8px; }
QSpinBox::down-arrow { image: url("$asset_dir/chevron-down.svg"); width: 8px; height: 8px; }
QSpinBox::up-arrow:disabled, QSpinBox::down-arrow:disabled { image: none; }

/* ---------- 按钮 ---------- */
QPushButton {
    background: $panel_alt; color: $text; border: 1px solid $border;
    border-radius: 6px; padding: 5px 13px; min-height: 18px;
}
QPushButton:hover { background: #232932; border-color: $border_light; }
QPushButton:pressed { background: #1A1F26; }
QPushButton:disabled { color: $text_faint; background: #171B21; border-color: #20252D; }
QPushButton[variant="primary"] {
    background: $accent; border-color: $accent; color: #FFFFFF; font-weight: 600;
}
QPushButton[variant="primary"]:hover { background: $accent_hover; border-color: $accent_hover; }
QPushButton[variant="primary"]:pressed { background: #3C79E6; }
QPushButton[variant="primary"]:disabled { background: #26303E; border-color: #26303E; color: #6C7788; }
QPushButton[variant="ghost"] {
    background: transparent; border: 1px solid transparent; color: $text_dim;
    padding: 3px 9px; min-height: 15px;
}
QPushButton[variant="ghost"]:hover { background: $panel_alt; color: $text; border-color: $border; }
QPushButton[variant="ghost"]:checked {
    background: rgba(76, 141, 255, 0.16); color: $accent; border-color: $accent_dim;
}
QPushButton[variant="danger"] {
    background: transparent; border: 1px solid #5E2A2A; color: $error;
}
QPushButton[variant="danger"]:hover { background: rgba(255, 107, 107, 0.12); }

QPushButton[variant="seg"] {
    background: transparent; border: 1px solid transparent; color: $text_dim;
    padding: 3px 12px; border-radius: 5px; min-height: 16px;
}
QPushButton[variant="seg"]:checked {
    background: $panel_alt; color: $text; border-color: $border_light;
}
QPushButton[variant="seg"]:hover:!checked { color: $text; }

/* ---------- 勾选 ---------- */
QCheckBox, QRadioButton { spacing: 6px; background: transparent; }
QCheckBox::indicator {
    width: 14px; height: 14px; border-radius: 4px;
    border: 1px solid $border_light; background: $panel_alt;
}
QCheckBox::indicator:hover { border-color: $accent; }
QCheckBox::indicator:checked {
    background: $accent; border-color: $accent; image: url("$asset_dir/check.svg");
}
QCheckBox::indicator:checked:hover { background: $accent_hover; }
QRadioButton::indicator {
    width: 13px; height: 13px; border-radius: 7px;
    border: 1px solid $border_light; background: $panel_alt;
}
QRadioButton::indicator:hover { border-color: $accent; }
QRadioButton::indicator:checked { border: 4px solid $accent; background: $bg; }

/* ---------- 文本区 ---------- */
QPlainTextEdit#console, QPlainTextEdit#txConsole {
    background: $console; border: 1px solid $border; border-radius: 6px;
    padding: 6px 8px; color: $rx;
    font-family: "Cascadia Mono", "Consolas", "DejaVu Sans Mono", monospace;
    font-size: 12px;
    selection-background-color: $accent_dim; selection-color: #FFFFFF;
}
QPlainTextEdit#console:focus, QPlainTextEdit#txConsole:focus { border-color: $border_light; }
QPlainTextEdit#txConsole { color: $tx; }
QPlainTextEdit#sendInput {
    background: $console; border: 1px solid $border; border-radius: 6px;
    padding: 6px 8px; color: $text;
    font-family: "Cascadia Mono", "Consolas", monospace; font-size: 13px;
    selection-background-color: $accent_dim;
}
QPlainTextEdit#sendInput:focus { border-color: $accent; }

/* ---------- 滚动条 ---------- */
QScrollBar:vertical { background: transparent; width: 10px; margin: 2px 2px 2px 0; }
QScrollBar::handle:vertical {
    background: #2E3641; min-height: 26px; border-radius: 3px;
}
QScrollBar::handle:vertical:hover { background: #3C4654; }
QScrollBar:horizontal { background: transparent; height: 10px; margin: 0 2px 2px 2px; }
QScrollBar::handle:horizontal { background: #2E3641; min-width: 26px; border-radius: 3px; }
QScrollBar::handle:horizontal:hover { background: #3C4654; }
QScrollBar::add-line, QScrollBar::sub-line { width: 0; height: 0; }
QScrollBar::add-page, QScrollBar::sub-page { background: transparent; }

/* ---------- 分割条 ---------- */
QSplitter::handle { background: transparent; }
QSplitter::handle:vertical { height: 7px; }
QSplitter::handle:horizontal { width: 7px; }
QSplitter::handle:hover { background: rgba(76, 141, 255, 0.35); border-radius: 3px; }

/* ---------- 标签页 ---------- */
QTabWidget::pane { border: none; background: transparent; }
QTabBar { background: transparent; }
QTabBar::tab {
    background: transparent; color: $text_dim; padding: 6px 14px;
    border: none; border-bottom: 2px solid transparent; margin-right: 2px;
}
QTabBar::tab:hover { color: $text; }
QTabBar::tab:selected { color: $text; border-bottom: 2px solid $accent; }

/* ---------- 列表 ---------- */
QListWidget {
    background: $console; border: 1px solid $border; border-radius: 6px;
    padding: 4px; outline: 0;
}
QListWidget::item { padding: 6px 8px; border-radius: 4px; color: $text_dim; }
QListWidget::item:hover { background: $panel_alt; color: $text; }
QListWidget::item:selected { background: $accent_dim; color: #FFFFFF; }

/* ---------- 菜单 ---------- */
QMenu {
    background: $panel_alt; border: 1px solid $border_light;
    border-radius: 6px; padding: 5px;
}
QMenu::item { padding: 6px 22px 6px 14px; border-radius: 4px; color: $text; }
QMenu::item:selected { background: $accent_dim; }
QMenu::separator { height: 1px; background: $border; margin: 4px 8px; }

/* ---------- 状态栏 ---------- */
QStatusBar {
    background: $panel; border-top: 1px solid $border; color: $text_dim;
    min-height: 26px;
}
QStatusBar::item { border: none; }
QStatusBar QLabel { color: $text_dim; padding: 0 4px; background: transparent; }
QStatusBar QLabel[role="value"] { color: $text; font-size: 12px; }
"""
)


def stylesheet() -> str:
    mapping = dict(C)
    mapping["asset_dir"] = ui_asset("").rstrip("/")
    return _scale_px(_QSS.substitute(mapping))


def make_app_icon() -> QIcon:
    """用代码画一个 64x64 图标，省掉外部资源依赖。"""
    pm = QPixmap(64, 64)
    pm.fill(Qt.GlobalColor.transparent)
    p = QPainter(pm)
    p.setRenderHint(QPainter.RenderHint.Antialiasing, True)
    path = QPainterPath()
    path.addRoundedRect(QRectF(2, 2, 60, 60), 14, 14)
    p.fillPath(path, QColor(C["accent"]))
    p.setPen(QColor("#FFFFFF"))
    f = QFont("Consolas", 26, QFont.Weight.Bold)
    p.setFont(f)
    p.drawText(QRectF(2, 2, 60, 60), Qt.AlignmentFlag.AlignCenter, "S")
    p.end()
    return QIcon(pm)


def ui_font(base_pt: float = 9.0) -> QFont:
    f = QFont()
    f.setFamilies(UI_FAMILIES)
    f.setPointSizeF(max(5.0, base_pt * _SCALE))
    return f


def apply_theme(app: QApplication) -> None:
    app.setStyle("Fusion")
    app.setFont(ui_font())
    app.setStyleSheet(stylesheet())
    app.setWindowIcon(make_app_icon())

    pal = QPalette()
    pal.setColor(QPalette.ColorRole.Window, QColor(C["bg"]))
    pal.setColor(QPalette.ColorRole.WindowText, QColor(C["text"]))
    pal.setColor(QPalette.ColorRole.Base, QColor(C["console"]))
    pal.setColor(QPalette.ColorRole.AlternateBase, QColor(C["panel_alt"]))
    pal.setColor(QPalette.ColorRole.Text, QColor(C["text"]))
    pal.setColor(QPalette.ColorRole.Button, QColor(C["panel_alt"]))
    pal.setColor(QPalette.ColorRole.ButtonText, QColor(C["text"]))
    pal.setColor(QPalette.ColorRole.Highlight, QColor(C["accent_dim"]))
    pal.setColor(QPalette.ColorRole.HighlightedText, QColor("#FFFFFF"))
    pal.setColor(QPalette.ColorRole.ToolTipBase, QColor(C["panel_alt"]))
    pal.setColor(QPalette.ColorRole.ToolTipText, QColor(C["text"]))
    app.setPalette(pal)


def _colorref(hex_color: str) -> int:
    """Qt 颜色 → Windows COLORREF（0x00BBGGRR）。"""
    c = QColor(hex_color)
    return c.red() | (c.green() << 8) | (c.blue() << 16)


def apply_dark_titlebar(window) -> bool:
    """把 Windows 原生标题栏改成暗色，避免白条和暗色主题打架。

    Win10 1809+ 用 DWM 的「沉浸式暗色」；Win11 22H2+ 还能直接指定
    标题栏/边框/文字颜色，做到和界面完全同色。非 Windows 或调用失败时静默跳过。
    """
    if sys.platform != "win32":
        return False
    try:
        hwnd = int(window.winId())
        dwm = ctypes.windll.dwmapi
    except Exception:
        return False

    enabled = False
    flag = ctypes.c_int(1)
    # 20 = Win10 2004+ / Win11；19 = Win10 1809~1909 的旧编号
    for attr in (20, 19):
        if dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(flag), ctypes.sizeof(flag)) == 0:
            enabled = True
            break

    # 35 = DWMWA_CAPTION_COLOR, 36 = DWMWA_TEXT_COLOR, 34 = DWMWA_BORDER_COLOR
    # Win10 上这几个属性不存在，调用会返回失败，忽略即可
    for attr, color in ((35, C["bg"]), (36, C["text"]), (34, C["border"])):
        value = ctypes.c_int(_colorref(color))
        dwm.DwmSetWindowAttribute(hwnd, attr, ctypes.byref(value), ctypes.sizeof(value))
    return enabled


def mono_font(size: int = 12) -> QFont:
    f = QFont()
    f.setFamilies(MONO_FAMILIES)
    f.setPointSizeF(max(5.0, size * _SCALE))
    f.setStyleHint(QFont.StyleHint.Monospace)
    return f
