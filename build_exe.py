"""把串口助手打包成 Windows 可执行文件（PyInstaller）。

    python build_exe.py                # 单文件版 dist/串口助手.exe（默认）
    python build_exe.py --onedir       # 目录版 dist/串口助手/（启动更快）
    python build_exe.py --console      # 带控制台，方便看报错
    python build_exe.py --name Foo     # 自定义名字

单文件版把 Qt 运行库压进一个 exe，启动时要解压到临时目录（慢几百毫秒到几秒）；
目录版是一个文件夹，启动快、也更容易排查缺文件。两者功能完全一样。
"""

from __future__ import annotations

import argparse
import subprocess
import sys
import time
from pathlib import Path

ROOT = Path(__file__).resolve().parent
BUILD = ROOT / "build"
DIST = ROOT / "dist"


def ensure_pyinstaller() -> None:
    try:
        import PyInstaller  # noqa: F401
    except ImportError:
        print("[1/4] 安装 PyInstaller ...")
        subprocess.check_call(
            [sys.executable, "-m", "pip", "install", "--disable-pip-version-check", "pyinstaller"]
        )
    else:
        print("[1/4] PyInstaller 已就绪")


def ensure_icon() -> Path:
    icon = BUILD / "app.ico"
    if not icon.exists():
        print("[2/4] 生成图标 ...")
        subprocess.check_call([sys.executable, str(ROOT / "tools" / "make_icon.py"), str(icon)])
    else:
        print(f"[2/4] 使用已有图标 {icon.relative_to(ROOT)}")
    return icon


def write_version_file() -> Path:
    """写入 exe 的版本资源（右键属性里能看到）。"""
    path = BUILD / "version_info.txt"
    text = """VSVersionInfo(
  ffi=FixedFileInfo(
    filevers=(1, 0, 0, 0),
    prodvers=(1, 0, 0, 0),
    mask=0x3f,
    flags=0x0,
    OS=0x40004,
    fileType=0x1,
    subtype=0x0,
    date=(0, 0),
  ),
  kids=[
    StringFileInfo([
      StringTable('080404b0', [
        StringStruct('CompanyName', ''),
        StringStruct('FileDescription', '串口助手 · Serial Assistant'),
        StringStruct('FileVersion', '1.0.0.0'),
        StringStruct('InternalName', 'SerialAssistant'),
        StringStruct('OriginalFilename', '串口助手.exe'),
        StringStruct('ProductName', '串口助手'),
        StringStruct('ProductVersion', '1.0.0.0'),
      ])
    ]),
    VarFileInfo([VarStruct('Translation', [2052, 1200])]),
  ],
)
"""
    path.parent.mkdir(parents=True, exist_ok=True)
    path.write_text(text, encoding="utf-8")
    return path


def clear_output(name: str, onefile: bool) -> None:
    """构建前先清掉旧产物。

    PyInstaller 的 COLLECT 步骤会用 shutil.rmtree 删掉 dist/<name>，文件一多
    （目录版约 190 个文件）就可能被防护/安全软件拦下，表现为构建到 99% 才失败。
    这里用系统命令先删干净，让 PyInstaller 无目录可删。
    """
    target = DIST / (f"{name}.exe" if onefile else name)
    if not target.exists():
        return
    if sys.platform == "win32":
        if onefile:
            subprocess.run(["cmd", "/c", "del", "/f", "/q", str(target)], check=False)
        else:
            subprocess.run(["cmd", "/c", "rmdir", "/s", "/q", str(target)], check=False)
    else:
        subprocess.run(["rm", "-rf", str(target)], check=False)
    print(f"      已清理旧产物 {target.name}")


def build(name: str, onefile: bool, console: bool) -> Path:
    icon = ensure_icon()
    version_file = write_version_file()
    clear_output(name, onefile)

    mode = "单文件" if onefile else "目录"
    print(f"[3/4] 开始打包（{mode}版）：{name} ...")
    cmd = [
        sys.executable,
        "-m",
        "PyInstaller",
        "--noconfirm",
        "--clean",
        "--name",
        name,
        "--icon",
        str(icon),
        "--version-file",
        str(version_file),
        "--distpath",
        str(DIST),
        "--workpath",
        str(BUILD / "pyinstaller"),
        "--specpath",
        str(BUILD),
        # QSS 里的箭头/勾选图标是 SVG，必须带上 Qt 的 svg 图片插件
        "--hidden-import",
        "PySide6.QtSvg",
        "--add-data",
        f"{ROOT / 'serial_assistant' / 'ui' / 'assets'}{';' if sys.platform == 'win32' else ':'}"
        f"serial_assistant/ui/assets",
        "--exclude-module",
        "tkinter",
        "--exclude-module",
        "_tkinter",
    ]
    cmd += ["--onefile"] if onefile else ["--onedir"]
    cmd += ["--console"] if console else ["--windowed"]
    cmd.append(str(ROOT / "main.py"))

    t0 = time.time()
    # 打包偶尔会因为上一轮 exe 还被占用、或杀软正在扫描 dist 而失败
    # （EndUpdateResourceW 拒绝访问）。等两秒重试一次即可，不必手工重跑。
    for attempt in range(1, 3):
        try:
            subprocess.check_call(cmd)
            break
        except subprocess.CalledProcessError:
            if attempt == 2:
                raise
            print("      打包失败，2 秒后重试（通常是 exe 被占用或杀软正在扫描）…")
            time.sleep(2)
    print(f"      打包完成，用时 {time.time() - t0:.0f}s")
    if onefile:
        return DIST / f"{name}.exe"
    return DIST / name / f"{name}.exe"


def check_bundle(exe: Path, onefile: bool) -> None:
    print("[4/4] 检查产物 ...")
    if not exe.exists():
        raise SystemExit(f"未找到产物：{exe}")
    size_mb = exe.stat().st_size / 1048576
    print(f"      可执行文件：{exe}（{size_mb:.1f} MB）")
    if not onefile:
        internal = exe.parent / "_internal"
        if internal.exists():
            total = sum(p.stat().st_size for p in internal.rglob("*") if p.is_file())
            print(f"      依赖目录  ：{internal.name}（{total / 1048576:.1f} MB）")
            qsvg = list(internal.glob("PySide6/plugins/imageformats/qsvg.dll"))
            print(f"      SVG 插件  ：{'已包含' if qsvg else '缺失（界面图标可能不显示）'}")
    print("\n直接用命令行验证：")
    print(f'  "{exe}" --demo')


def main() -> int:
    parser = argparse.ArgumentParser(description="打包串口助手为 exe")
    parser.add_argument("--onedir", action="store_true", help="目录版（启动更快）")
    parser.add_argument("--console", action="store_true", help="保留控制台窗口，便于调试")
    parser.add_argument("--name", default="串口助手", help="exe 名称")
    args = parser.parse_args()

    print("=== 打包串口助手 ===")
    ensure_pyinstaller()
    exe = build(args.name, onefile=not args.onedir, console=args.console)
    check_bundle(exe, onefile=not args.onedir)
    return 0


if __name__ == "__main__":
    sys.exit(main())
