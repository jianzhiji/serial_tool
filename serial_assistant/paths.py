"""运行期路径约定。

配置、预设、日志默认放用户目录（打包成 exe 后程序目录往往只读）；
在 exe 同级目录放一个 portable.txt，则改为写到同级的 data 子目录，
做成可以拷来拷去的绿色版。
"""

from __future__ import annotations

import os
import sys
from pathlib import Path

APP_DIR_NAME = "SerialAssistant"
PORTABLE_MARKER = "portable.txt"


def _base_dir() -> Path:
    """exe 所在目录；源码运行时是项目根目录。"""
    if getattr(sys, "frozen", False):
        return Path(sys.executable).resolve().parent
    return Path(__file__).resolve().parent.parent


def is_portable() -> bool:
    return (_base_dir() / PORTABLE_MARKER).exists()


def app_data_dir() -> Path:
    """返回数据目录，必要时创建。"""
    if is_portable():
        portable = _base_dir() / "data"
        try:
            portable.mkdir(parents=True, exist_ok=True)
            return portable
        except OSError:
            pass  # 目录只读（例如装在 Program Files）就退回用户目录
    base = os.environ.get("APPDATA") or os.environ.get("XDG_CONFIG_HOME")
    root = Path(base) / APP_DIR_NAME if base else Path.home() / ".serial_assistant"
    root.mkdir(parents=True, exist_ok=True)
    return root


def presets_path() -> Path:
    return app_data_dir() / "presets.json"


def settings_path() -> Path:
    return app_data_dir() / "settings.json"


def default_log_dir() -> Path:
    d = app_data_dir() / "logs"
    d.mkdir(parents=True, exist_ok=True)
    return d


def resource_root() -> Path:
    """资源根目录。

    PyInstaller 单文件版会把资源解压到 sys._MEIPASS；虽然 6.x 会给冻结模块
    设置正确的 __file__，这里仍做一层兜底，避免换打包方式后图标突然消失。
    """
    meipass = getattr(sys, "_MEIPASS", None)
    if meipass:
        return Path(meipass)
    return Path(__file__).resolve().parent.parent


def ui_asset(name: str) -> str:
    """返回 QSS 可用的资源路径（正斜杠，绝对路径）。"""
    p = resource_root() / "serial_assistant" / "ui" / "assets" / name
    if not p.exists():
        p = Path(__file__).resolve().parent / "ui" / "assets" / name
    return p.as_posix()
