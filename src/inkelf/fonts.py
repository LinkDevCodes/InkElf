"""中文字体查找与文本绘制缓存。

pygame 自带的默认字体没有中文字形，所以这里优先按文件名直接加载系统
里的微软雅黑 / 等线 / 黑体等字体，找不到时再退回 ``font.match_font``，
最坏情况才退到 pygame 默认字体（此时中文会显示成方块）。"""

from __future__ import annotations

import os
from pathlib import Path
from typing import (
    Dict,
    List,
    Optional,
    Tuple,
)

import pygame

from .config import (
    FONT_CANDIDATES,
    INK,
)

from .utils import (
    clamp,
)

class FontBook:
    """中文字体管理：按需加载、按字号缓存。

    Pygame 自带的默认字体不含 CJK 字形，因此这里优先使用系统里的
    微软雅黑 / 黑体 / 思源黑体等；若全部找不到，则退回默认字体
    （此时中文会显示为方块，但游戏逻辑仍然完整）。
    """

    #: 需要尝试的字体文件（按优先级排列，仅用于直接读文件）
    FONT_FILES: Tuple[str, ...] = (
        "msyh.ttc", "msyhbd.ttc", "msyh.ttf",
        "Deng.ttf", "simhei.ttf", "simsun.ttc",
        "SourceHanSansCN-Regular.otf", "NotoSansCJK-Regular.ttc",
        "NotoSansSC-Regular.otf",
    )

    def __init__(self) -> None:
        self._font_path: Optional[str] = self._locate_font()
        self._cache: Dict[Tuple[str, int, bool], pygame.font.Font] = {}
        self._surface_cache: Dict[Tuple[str, int, Tuple[int, int, int], bool], pygame.Surface] = {}

    # ------------------------------------------------------------------ #
    # 字体定位
    # ------------------------------------------------------------------ #
    def _locate_font(self) -> Optional[str]:
        """在系统中寻找可用的中文字体文件。

        :return: 字体路径；找不到时返回 ``None``
        :rtype: Optional[str]
        """
        # 1) 交给 pygame 自己匹配字体族名称
        try:
            matched = pygame.font.match_font(",".join(FONT_CANDIDATES))
        except Exception:  # pragma: no cover - 不同 pygame 版本行为差异
            matched = None
        if matched and os.path.exists(matched):
            return matched

        # 2) 直接扫描常见字体目录
        candidates: List[Path] = []
        windir = os.environ.get("WINDIR")
        if windir:
            candidates.append(Path(windir) / "Fonts")
        candidates.append(Path.home() / "AppData" / "Local" / "Microsoft" / "Windows" / "Fonts")
        candidates.extend([
            Path("/System/Library/Fonts"),
            Path("/usr/share/fonts"),
            Path("/usr/local/share/fonts"),
        ])
        for folder in candidates:
            if not folder.is_dir():
                continue
            for name in self.FONT_FILES:
                direct = folder / name
                if direct.is_file():
                    return str(direct)
            try:
                for path in folder.rglob("*.tt[cf]"):
                    if any(key in path.name.lower() for key in ("msyh", "simhei", "simsun",
                                                                "notosans", "sourcehan")):
                        return str(path)
            except OSError:  # pragma: no cover - 权限异常时忽略
                continue
        return None

    # ------------------------------------------------------------------ #
    # 获取字体与渲染
    # ------------------------------------------------------------------ #
    def get(self, size: int, bold: bool = False) -> pygame.font.Font:
        """取得指定字号的字体对象（带缓存）。

        :param size: 字号（像素）
        :type size: int
        :param bold: 是否加粗
        :type bold: bool
        :return: 字体对象
        :rtype: pygame.font.Font
        """
        key = (self._font_path or "", int(size), bool(bold))
        font = self._cache.get(key)
        if font is None:
            if self._font_path:
                try:
                    font = pygame.font.Font(self._font_path, int(size))
                except (OSError, pygame.error):  # pragma: no cover
                    font = pygame.font.Font(None, int(size))
            else:
                font = pygame.font.Font(None, int(size))
            font.set_bold(bool(bold))
            self._cache[key] = font
        return font

    def render(
        self,
        text: str,
        size: int,
        color: Tuple[int, int, int] = INK,
        bold: bool = False,
    ) -> pygame.Surface:
        """把文字渲染成 Surface（结果会被缓存，适合 HUD 复用）。

        :param text: 文本内容
        :type text: str
        :param size: 字号
        :type size: int
        :param color: 文本颜色
        :type color: Tuple[int, int, int]
        :param bold: 是否加粗
        :type bold: bool
        :return: 渲染好的 Surface
        :rtype: pygame.Surface
        """
        key = (text, int(size), tuple(color), bool(bold))
        surf = self._surface_cache.get(key)
        if surf is None:
            surf = self.get(size, bold).render(text, True, color)
            self._surface_cache[key] = surf
        return surf

    def draw(
        self,
        target: pygame.Surface,
        text: str,
        pos: Tuple[float, float],
        size: int,
        color: Tuple[int, int, int] = INK,
        anchor: str = "topleft",
        bold: bool = False,
        alpha: int = 255,
    ) -> pygame.Rect:
        """把文字绘制到目标 Surface 上。

        :param target: 目标画布
        :type target: pygame.Surface
        :param text: 文本
        :type text: str
        :param pos: 位置
        :type pos: Tuple[float, float]
        :param size: 字号
        :type size: int
        :param color: 颜色
        :type color: Tuple[int, int, int]
        :param anchor: 对齐方式（topleft / center / midtop / midright ...）
        :type anchor: str
        :param bold: 是否加粗
        :type bold: bool
        :param alpha: 不透明度 0..255
        :type alpha: int
        :return: 文字占据的矩形
        :rtype: pygame.Rect
        """
        surf = self.render(text, size, color, bold)
        if alpha < 255:
            surf = surf.copy()
            surf.set_alpha(int(clamp(alpha, 0, 255)))
        rect = surf.get_rect(**{anchor: (int(pos[0]), int(pos[1]))})
        target.blit(surf, rect)
        return rect
