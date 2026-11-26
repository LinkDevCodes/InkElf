"""InkElf · 墨生 —— 程序入口。

本文件只做三件事：

1. 检查 ``pygame`` 是否安装，缺少依赖时给出友好提示；
2. 解析命令行参数（``--mute`` / ``--seed`` / ``--dump-assets`` / ``--dev``）；
3. 初始化窗口，把这一局游戏交给 :class:`inkelf.game.Game` 去跑。

游戏的其余部分都在同目录的 ``inkelf/`` 包里：

* :mod:`inkelf.config`   —— 常量与调参
* :mod:`inkelf.utils`    —— 纯数学 / 几何工具
* :mod:`inkelf.fonts`    —— 中文字体
* :mod:`inkelf.art`      —— 程序化美术
* :mod:`inkelf.sound`    —— 合成音效
* :mod:`inkelf.entities` —— 游戏实体
* :mod:`inkelf.devcmd`   —— ``/`` 调试指令系统（命令表见 command.md）
* :mod:`inkelf.game`     —— 游戏主体

运行方式（在项目根目录 InkElf/ 下）::

    python src/main.py                 # 正常开始游戏（窗口可自由拖动大小）
    python src/main.py --mute          # 静音运行
    python src/main.py --seed 42       # 固定随机种子，便于复现
    python src/main.py --dump-assets   # 把程序化资源导出到 assets/ 后退出
    python src/main.py --dev           # 打开 / 调试控制台（命令见 command.md）
    python src/main.py --console       # 额外在终端里接收调试命令并打印结果

依赖：``pygame``（LGPL 2.1，许可证全文见项目根目录 LICENSE-PYGAME.txt）。
代码许可见根目录 LICENSE（Apache License 2.0）；
assets/ 下的程序化产物以 CC BY 4.0 发布，见 assets/LICENSE-ASSETS.md。
"""

from __future__ import annotations

import argparse
import os
import random
import sys
from typing import Optional, Sequence

# --- 打包（py2exe）后的运行环境修正 --------------------------------------
# 冻结后 pygame 以真实目录形式放在 exe 旁边（见 build.py），而游戏自身在
# library.zip 里。这里把 exe 所在目录放到 sys.path 最前面，保证 import
# pygame 优先命中旁边那份拷贝——zip 里的 pygame 无法定位自己的 DLL。
if getattr(sys, "frozen", False):  # pragma: no cover - 仅在打包后执行
    _exe_dir = os.path.dirname(os.path.abspath(sys.executable))
    if _exe_dir and _exe_dir not in sys.path:
        sys.path.insert(0, _exe_dir)
    os.add_dll_directory(_exe_dir)
    del _exe_dir

try:  # pragma: no cover - 仅在缺少依赖时触发
    import pygame
except ImportError:  # pragma: no cover
    print(
        "[InkElf] 未找到 pygame。请先安装依赖：\n"
        "    python -m pip install pygame\n"
        "安装说明见 README.md。",
        file=sys.stderr,
    )
    raise SystemExit(1)

# 先确认 pygame 可用，再导入游戏包；这样缺依赖时不会抛一堆模块导入错误。
from inkelf.art import ArtFactory
from inkelf.config import (
    ART_DIR,
    AUDIO_DIR,
    CAPTION,
    DEV_MODE,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
)
from inkelf.fonts import FontBook
from inkelf.game import Game
from inkelf.sound import SoundBank


def main(argv: Optional[Sequence[str]] = None) -> int:
    """命令行入口。

    :param argv: 参数列表（默认取 ``sys.argv[1:]``）
    :type argv: Optional[Sequence[str]]
    :return: 进程退出码
    :rtype: int
    """
    parser = argparse.ArgumentParser(
        description="InkElf · 墨生 —— 一支笔，画出一只活着的墨灵。",
    )
    parser.add_argument("--mute", action="store_true", help="静音运行")
    parser.add_argument("--seed", type=int, default=None, help="固定随机种子，便于复现")
    parser.add_argument("--dump-assets", action="store_true",
                        help="把程序化生成的贴图与音效导出到 assets/ 后退出")
    parser.add_argument("--dev", action="store_true",
                        help="启用 / 调试指令系统（命令表见 command.md）")
    parser.add_argument("--console", action="store_true",
                        help="从终端读取调试命令并打印结果（与游戏窗口同时运行）")
    args = parser.parse_args(argv)

    # 在 pygame.init() 之前把混音参数定好：单声道 44.1kHz、2048 样本缓冲
    # （约 46 ms），比一帧 16.7 ms 宽裕，能显著减少低缓冲导致的爆音与卡顿。
    pygame.mixer.pre_init(44100, -16, 1, 2048)
    pygame.init()
    try:
        if args.dump_assets:
            pygame.display.set_mode((SCREEN_WIDTH, SCREEN_HEIGHT))
            pygame.display.set_caption(CAPTION)
            fonts = FontBook()
            seed = args.seed if args.seed is not None else 20240101
            art = ArtFactory(random.Random(seed), fonts)
            art.build()
            audio = SoundBank(enabled=True)
            art_files = art.dump(ART_DIR)
            audio_files = audio.dump(AUDIO_DIR)
            print(f"[InkElf] 已导出美术资源 {len(art_files)} 项到 {ART_DIR}：{', '.join(art_files)}")
            print(f"[InkElf] 已导出音效 {len(audio_files)} 项到 {AUDIO_DIR}：{', '.join(audio_files)}")
            return 0

        # 窗口的创建、缩放呈现与窗口大小自适应都交给 Game 处理
        # 源码运行（未打包）视为开发版，默认开启 / 控制台；py2exe 打包版默认关闭。
        dev_enabled = args.dev or args.console or DEV_MODE or not getattr(sys, "frozen", False)
        game = Game(seed=args.seed, mute=args.mute, dev=dev_enabled)
        if args.console:
            game.dev.attach_terminal()
        game.run()
        return 0
    finally:
        pygame.quit()


if __name__ == "__main__":  # pragma: no cover - 脚本入口
    raise SystemExit(main())
