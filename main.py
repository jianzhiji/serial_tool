#!/usr/bin/env python3
"""串口助手入口。

    python main.py          正常启动
    python main.py --demo   无硬件演示模式（内置数据源，用于看界面/压界面）
    python main.py --check  环境自检（只导入、不起窗口），供 run.bat 启动前校验

考虑到可能被 pythonw.exe（无控制台）拉起，这里对 stdout/stderr 缺失、
启动期异常都做了兜底：错误写进 %APPDATA%\\SerialAssistant\\crash.log，
并尽量弹一个系统消息框，避免「双击没反应 / 闪退」时查不到原因。
"""

from __future__ import annotations

import argparse
import os
import sys
import time
import traceback

EXIT_OK = 0
EXIT_FAILED = 1
EXIT_NO_DEP = 2


def _fix_streams() -> None:
    """pythonw.exe 下 sys.stdout/stderr 为 None，print 会直接抛异常。"""
    if sys.stdout is None:
        sys.stdout = open(os.devnull, "w", encoding="utf-8")
    if sys.stderr is None:
        sys.stderr = open(os.devnull, "w", encoding="utf-8")


def _crash_log_path() -> str:
    base = os.environ.get("APPDATA") or os.path.expanduser("~")
    folder = os.path.join(base, "SerialAssistant")
    try:
        os.makedirs(folder, exist_ok=True)
    except OSError:
        return os.devnull
    return os.path.join(folder, "crash.log")


def _write_crash(text: str) -> str:
    path = _crash_log_path()
    try:
        with open(path, "a", encoding="utf-8") as fh:
            fh.write(f"\n===== {time.strftime('%Y-%m-%d %H:%M:%S')} =====\n{text}\n")
    except OSError:
        pass
    return path


def _show_error(text: str, title: str = "串口助手 · 启动失败") -> None:
    """用系统 API 弹框，不依赖 Qt（Qt 没起来时也能提示）。"""
    try:
        import ctypes

        ctypes.windll.user32.MessageBoxW(None, text[-1800:], title, 0x10)
    except Exception:
        pass


def _install_excepthook() -> None:
    """运行期未捕获异常：写日志 + 弹窗，不静默吞掉。"""

    def hook(exc_type, exc, tb) -> None:
        text = "".join(traceback.format_exception(exc_type, exc, tb))
        sys.stderr.write(text)
        path = _write_crash(text)
        try:
            from PySide6.QtWidgets import QMessageBox

            QMessageBox.critical(None, "程序异常", f"{text[-1500:]}\n\n详细信息已写入：\n{path}")
        except Exception:
            _show_error(text, "串口助手 · 运行异常")

    sys.excepthook = hook


def _check() -> int:
    """启动前自检：依赖能否导入、Qt 平台插件是否可用。"""
    try:
        import serial
        import PySide6
        from PySide6.QtWidgets import QApplication
    except ImportError as exc:
        print(f"[x] 依赖缺失：{exc}")
        print("    请执行：.venv\\Scripts\\python.exe -m pip install -r requirements.txt")
        return EXIT_NO_DEP

    print(f"Python   : {sys.version.split()[0]}  ({sys.executable})")
    print(f"PySide6  : {PySide6.__version__}")
    print(f"pyserial : {serial.__version__}")

    app = QApplication.instance() or QApplication([])
    print(f"Qt 平台  : {app.platformName()}")

    from serial_assistant.ui.main_window import MainWindow  # noqa: F401
    from serial_assistant.ui.theme import apply_theme

    apply_theme(app)
    print("OK")
    return EXIT_OK


def _run(args: argparse.Namespace) -> int:
    if args.check:
        return _check()

    from PySide6.QtCore import Qt
    from PySide6.QtGui import QGuiApplication
    from PySide6.QtWidgets import QApplication

    QGuiApplication.setHighDpiScaleFactorRoundingPolicy(
        Qt.HighDpiScaleFactorRoundingPolicy.PassThrough
    )
    app = QApplication(sys.argv)
    app.setApplicationName("串口助手")
    # 不再设置 displayName：Qt 会把它拼到标题后面，变成「… - 串口助手」的重复尾巴

    from serial_assistant.core.presets import SettingsStore
    from serial_assistant.ui import theme
    from serial_assistant.ui.main_window import MainWindow
    from serial_assistant.ui.theme import apply_theme

    # 界面缩放在建窗口之前就要定下来，否则首帧会闪一下默认尺寸
    saved_scale = theme.DEFAULT_UI_SCALE
    try:
        ui_cfg = SettingsStore().get("ui", {}) or {}
        saved_scale = float(ui_cfg.get("ui_scale", saved_scale))
    except (TypeError, ValueError, AttributeError):
        pass
    theme.set_scale(saved_scale)

    apply_theme(app)
    _install_excepthook()

    win = MainWindow(demo=args.demo)
    win.show()
    return app.exec()


def main() -> int:
    _fix_streams()
    parser = argparse.ArgumentParser(prog="串口助手", description="串口调试助手")
    parser.add_argument("--demo", action="store_true", help="启动内置数据源演示模式")
    parser.add_argument("--check", action="store_true", help="仅做环境自检后退出")
    args = parser.parse_args()

    try:
        return _run(args)
    except SystemExit:
        raise
    except BaseException:  # noqa: BLE001 - 启动期任何异常都要有可见反馈
        text = traceback.format_exc()
        sys.stderr.write(text)
        path = _write_crash(text)
        if not args.check:
            _show_error(f"{text[-1500:]}\n\n详细信息已写入：\n{path}")
        return EXIT_FAILED


if __name__ == "__main__":
    sys.exit(main())
