"""InkElf 打包脚本 —— 使用 py2exe 把游戏打包成 Windows 可执行文件。

用法（在项目根目录、用项目自己的解释器执行）：
    .venv\\Scripts\\python.exe build.py             # 生成 release\\InkElf.exe（无控制台窗口）
    .venv\\Scripts\\python.exe build.py --console   # 生成带控制台窗口的调试版，便于查看报错
    .venv\\Scripts\\python.exe build.py --keep      # 不清空已有 release 目录，直接覆盖

输出目录 release\\ 每次都会先被清空（除非指定 --keep），其中：
    InkElf.exe            主程序
    library.zip           打包后的 Python 模块
    pygame\\              pygame 运行库（真实目录，连同其 DLL）
    *.pyd / *.dll         扩展模块与随包 DLL
    LICENSE*              许可证文本

注意：pygame 故意不放进 library.zip。pygame 导入时会调用
``os.add_dll_directory(os.path.dirname(pygame.__file__))``，zip 内的
路径并不存在，会让程序一启动就崩溃；放成真实目录才能正常工作。
"""

from __future__ import annotations

import argparse
import os
import shutil
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parent
SRC = ROOT / "src"
ENTRY = SRC / "main.py"
RELEASE = ROOT / "release"

APP_NAME = "InkElf"
APP_VERSION = "0.2.0"
APP_DESCRIPTION = "InkElf - 水墨风窗口化小游戏"

# 未被游戏使用、但可能被 py2exe 顺带扫描进来的模块；
# pygame 也不进 zip，理由见文件开头的说明。
EXCLUDES = ["tkinter", "pydoc_data", "pygame"]

VERSION_INFO = {
    "version": APP_VERSION,
    "description": APP_DESCRIPTION,
    "product_name": APP_NAME,
    "product_version": APP_VERSION,
    "internal_name": APP_NAME,
    "company_name": "InkElf contributors",
    "copyright": "Copyright (c) InkElf contributors, Apache-2.0",
    "comments": "由 py2exe 打包生成",
}


def _pygame_dir() -> Path:
    """pygame 包所在目录（其下的 DLL 需要手工随 exe 部署）。"""
    import pygame

    return Path(pygame.__file__).resolve().parent


def check_environment() -> None:
    """在开始打包前确认解释器、入口脚本和 py2exe 都可用。"""
    if sys.platform != "win32":
        raise SystemExit("py2exe 只能在 Windows 上运行。")
    if not ENTRY.is_file():
        raise SystemExit(f"找不到入口脚本：{ENTRY}")
    try:
        import py2exe  # noqa: F401
    except ImportError:
        raise SystemExit(
            "当前解释器没有安装 py2exe，请先执行：\n"
            r"    .venv\Scripts\python.exe -m pip install py2exe"
        )
    print(f"解释器：{sys.executable}")
    print(f"Python ：{sys.version.split()[0]}")
    print(f"pygame ：{_pygame_dir()}")


def clean_release() -> None:
    """清空 release 目录，且只允许清空项目根目录下的 release。"""
    if not RELEASE.exists():
        return
    target = RELEASE.resolve()
    if target == ROOT.resolve() or ROOT.resolve() not in target.parents:
        raise SystemExit(f"拒绝清空不安全的目录：{target}")
    shutil.rmtree(target)


def run_freeze(console: bool) -> None:
    """调用 py2exe 生成 exe。"""
    from py2exe import freeze

    target = {
        "script": str(ENTRY),
        "dest_base": APP_NAME,
        "version_info": VERSION_INFO,
    }
    options = {
        "dist_dir": str(RELEASE),
        # 3.12+ 只支持 bundle_files=3：扩展模块、python DLL 与其他 DLL 放到 exe 同目录。
        "bundle_files": 3,
        "compressed": 1,
        "optimize": 1,
        "excludes": EXCLUDES,
        "verbose": 1,
    }
    freeze(
        console=[target] if console else [],
        windows=[] if console else [target],
        options=options,
        version_info=VERSION_INFO,
    )


# pygame 包内这些目录与运行时无关，拷进 release 只会白占体积。
_PYGAME_SKIP = ("__pycache__", "tests", "examples", "docs", "__pyinstaller")


def copy_pygame_package() -> int:
    """把 pygame 作为真实目录放到 exe 旁边，并复制 DLL 与许可证。

    为什么不把 pygame 留在 library.zip 里：pygame 导入时会执行
    ``os.add_dll_directory(os.path.dirname(pygame.__file__))``，zip 内的
    模块路径（如 ``...\\library.zip\\pygame``）并不存在，该调用会抛出
    FileNotFoundError，程序一启动就崩溃。放成真实目录则 ``__file__``
    指向真实路径，DLL 也能从同目录加载。

    :return: 复制到 exe 同目录的 DLL 数量
    :rtype: int
    """
    source = _pygame_dir()
    target = RELEASE / "pygame"
    shutil.copytree(
        source,
        target,
        ignore=shutil.ignore_patterns(*_PYGAME_SKIP),
        dirs_exist_ok=True,
    )

    # 同时把 DLL 复制一份到 exe 同目录，作为 Windows 搜索路径的兜底。
    dll_count = 0
    for dll in sorted(target.glob("*.dll")):
        shutil.copy2(dll, RELEASE / dll.name)
        dll_count += 1

    # 随包附带许可证文本（pygame 为 LGPL 2.1，再分发时需要保留）。
    for name in ("LICENSE-PYGAME.txt", "LICENSE"):
        source_file = ROOT / name
        if source_file.is_file():
            shutil.copy2(source_file, RELEASE / name)
    return dll_count


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="用 py2exe 把 InkElf 打包到 release 目录")
    parser.add_argument("--console", action="store_true", help="生成带控制台窗口的调试版 exe")
    parser.add_argument("--keep", action="store_true", help="不清空已有的 release 目录")
    args = parser.parse_args(argv)

    os.chdir(ROOT)
    check_environment()
    sys.path.insert(0, str(SRC))  # 让 py2exe 能分析到 src\inkelf 包

    print(f"[1/4] 准备输出目录：{RELEASE}")
    if args.keep:
        RELEASE.mkdir(parents=True, exist_ok=True)
    else:
        clean_release()
        RELEASE.mkdir(parents=True, exist_ok=True)

    print("[2/4] py2exe 正在收集模块并生成 exe（可能需要一两分钟）……")
    run_freeze(console=args.console)

    print("[3/4] 复制 pygame 运行库（真实目录）、DLL 与许可证……")
    dll_count = copy_pygame_package()

    print("[4/4] 打包完成：")
    exe = RELEASE / f"{APP_NAME}.exe"
    if not exe.is_file():
        print("  [警告] 没有找到 InkElf.exe，请检查上面的 py2exe 输出。", file=sys.stderr)
        return 1
    total = sum(p.stat().st_size for p in RELEASE.rglob("*") if p.is_file())
    print(f"  可执行文件：{exe}（{exe.stat().st_size / 1024 / 1024:.1f} MB）")
    print(f"  目录总大小：{total / 1024 / 1024:.1f} MB")
    print(f"  随包 pygame：{RELEASE / 'pygame'}（含 {dll_count} 个 DLL）")
    print("  双击 InkElf.exe 即可运行；结果地图会导出到 release\\exports\\。")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
