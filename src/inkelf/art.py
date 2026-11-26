"""程序化美术。

纸纹、墨团、光晕、朱砂印章全部在运行时用像素运算生成，仓库里不需要
任何 png/jpg。生成的贴图可以靠 ``python src/main.py --dump-assets``
落到 assets/art/ 里查看。"""

from __future__ import annotations

import math
import random
from pathlib import Path
from typing import (
    Dict,
    List,
    Optional,
    Tuple,
)

import pygame

from .config import (
    INK,
    PAPER,
    PAPER_DEEP,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    VERMILION,
)

from .utils import (
    blend,
    clamp,
)

from .fonts import (
    FontBook,
)

class ArtFactory:
    """程序化美术资源工厂。

    所有贴图都在启动时用代码画出来，因此项目里不需要任何 png/jpg 素材；
    ``--dump-assets`` 可以把它们导出到 ``assets/art/`` 供预览。
    """

    def __init__(self, rng: random.Random, fonts: FontBook) -> None:
        self.rng = rng
        self.fonts = fonts
        self.paper: Optional[pygame.Surface] = None      # 整张纸的背景
        self.seal: Optional[pygame.Surface] = None       # 结算印章
        self._blob_cache: Dict[Tuple[int, Tuple[int, int, int]], pygame.Surface] = {}
        self._soft_cache: Dict[Tuple[int, Tuple[int, int, int]], pygame.Surface] = {}

    # ------------------------------------------------------------------ #
    # 构建
    # ------------------------------------------------------------------ #
    def build(self) -> None:
        """一次性构建所有静态资源（在 ``pygame.display.set_mode`` 之后调用）。"""
        self.paper = self._build_paper()
        self.seal = self._build_seal()

    # ------------------------------------------------------------------ #
    # 纸纹
    # ------------------------------------------------------------------ #
    def _paper_tile(self, size: int = 256) -> pygame.Surface:
        """生成一张可平铺的纸纹小图。

        做法：先铺底色，再画细短的纤维，最后点上一批极淡的纸屑噪点。
        使用平铺而不是逐像素生成全屏，是为了把启动耗时压在几十毫秒内。

        :param size: 贴图边长
        :type size: int
        :return: 可平铺的纸纹 Surface
        :rtype: pygame.Surface
        """
        tile = pygame.Surface((size, size)).convert()
        tile.fill(PAPER)

        # ---- 纸纤维：方向随机、颜色比纸色略深 ----
        for _ in range(260):
            x = self.rng.randrange(size)
            y = self.rng.randrange(size)
            length = self.rng.randint(3, 12)
            angle = self.rng.uniform(0.0, math.pi)
            dx = math.cos(angle) * length
            dy = math.sin(angle) * length
            shade = self.rng.uniform(0.05, 0.16)
            color = blend(PAPER, PAPER_DEEP, shade)
            pygame.draw.line(tile, color, (x, y), (x + dx, y + dy), 1)

        # ---- 纸屑噪点：极淡的小点，制造「纤维感」 ----
        for _ in range(1400):
            x = self.rng.randrange(size)
            y = self.rng.randrange(size)
            shade = self.rng.uniform(0.03, 0.10)
            tile.set_at((x, y), blend(PAPER, PAPER_DEEP, shade))

        # ---- 少量更深的「杂点」，避免纹理太均匀 ----
        for _ in range(60):
            x = self.rng.randrange(size)
            y = self.rng.randrange(size)
            tile.set_at((x, y), blend(PAPER, (150, 140, 120), self.rng.uniform(0.12, 0.25)))
        return tile

    def _build_paper(self) -> pygame.Surface:
        """把纸纹平铺成整屏背景，并叠加几团极淡的水渍。

        :return: 整屏纸面
        :rtype: pygame.Surface
        """
        surface = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT)).convert()
        surface.fill(PAPER)
        tile = self._paper_tile()
        tw, th = tile.get_size()
        for y in range(0, SCREEN_HEIGHT, th):
            for x in range(0, SCREEN_WIDTH, tw):
                surface.blit(tile, (x, y))

        # ---- 两三团几乎看不见的水渍，让纸面不显得「数字」 ----
        wash = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
        for _ in range(3):
            cx = self.rng.uniform(0.1, 0.9) * SCREEN_WIDTH
            cy = self.rng.uniform(0.1, 0.9) * SCREEN_HEIGHT
            radius = self.rng.uniform(160, 320)
            color = blend(PAPER, PAPER_DEEP, self.rng.uniform(0.25, 0.45))
            pygame.draw.circle(wash, (*color, 12), (int(cx), int(cy)), int(radius))
        surface.blit(wash, (0, 0))
        return surface

    # ------------------------------------------------------------------ #
    # 墨点 / 光晕
    # ------------------------------------------------------------------ #
    def _radial(
        self,
        radius: float,
        color: Tuple[int, int, int],
        falloff: float = 1.7,
        irregular: float = 0.0,
        alpha_max: int = 255,
    ) -> pygame.Surface:
        """逐像素生成一个径向渐变圆（可带不规则边缘）。

        这里不用 ``pygame.draw.circle`` 叠圆，是为了得到平滑的渐变，
        避免墨点在放大后出现明显的色阶断层。

        :param radius: 半径（像素）
        :type radius: float
        :param color: RGB 颜色
        :type color: Tuple[int, int, int]
        :param falloff: 淡出指数，越大边缘越锐
        :type falloff: float
        :param irregular: 边缘不规则程度（0 为完美圆）
        :type irregular: float
        :param alpha_max: 中心最大不透明度
        :type alpha_max: int
        :return: RGBA 贴图
        :rtype: pygame.Surface
        """
        radius = max(2.0, float(radius))
        size = int(radius * 2.0) + 2
        data = bytearray(size * size * 4)
        cx = cy = size * 0.5
        r, g, b = color
        # 三个正弦相位，让边缘像被水轻轻推开
        phase1 = self.rng.uniform(0.0, math.tau)
        phase2 = self.rng.uniform(0.0, math.tau)
        for y in range(size):
            for x in range(size):
                dx = x + 0.5 - cx
                dy = y + 0.5 - cy
                dist = math.hypot(dx, dy)
                d = dist / radius
                if d >= 1.0:
                    continue
                if irregular > 0.0:
                    theta = math.atan2(dy, dx)
                    wobble = (1.0
                              + irregular * math.sin(3.0 * theta + phase1)
                              + irregular * 0.6 * math.sin(5.0 * theta + phase2))
                    d = clamp(d / max(0.55, wobble), 0.0, 1.0)
                a = int(alpha_max * (1.0 - d) ** falloff)
                if a <= 0:
                    continue
                idx = (y * size + x) * 4
                data[idx] = r
                data[idx + 1] = g
                data[idx + 2] = b
                data[idx + 3] = a
        surf = pygame.image.frombuffer(bytes(data), (size, size), "RGBA").copy()
        return surf.convert_alpha()

    def blob(self, radius: float, color: Tuple[int, int, int], irregular: float = 0.16) -> pygame.Surface:
        """取得一个柔边墨点（带缓存）。

        :param radius: 半径
        :type radius: float
        :param color: 颜色
        :type color: Tuple[int, int, int]
        :param irregular: 边缘不规则程度
        :type irregular: float
        :return: 贴图
        :rtype: pygame.Surface
        """
        key = (int(radius / 3) * 3, tuple(color))
        surf = self._blob_cache.get(key)
        if surf is None:
            surf = self._radial(key[0], color, falloff=1.5, irregular=irregular, alpha_max=235)
            self._blob_cache[key] = surf
        return surf

    def soft(self, radius: float, color: Tuple[int, int, int]) -> pygame.Surface:
        """取得一个非常柔和的圆形光晕（用于光点、朱砂、粒子）。

        :param radius: 半径
        :type radius: float
        :param color: 颜色
        :type color: Tuple[int, int, int]
        :return: 贴图
        :rtype: pygame.Surface
        """
        key = (int(radius / 4) * 4, tuple(color))
        surf = self._soft_cache.get(key)
        if surf is None:
            surf = self._radial(key[0], color, falloff=2.4, irregular=0.0, alpha_max=210)
            self._soft_cache[key] = surf
        return surf

    def draw_blob(
        self,
        target: pygame.Surface,
        pos: Tuple[float, float],
        radius: float,
        color: Tuple[int, int, int],
        alpha: int = 255,
        irregular: float = 0.16,
    ) -> None:
        """在目标画布上画一个柔边墨点。

        :param target: 目标画布
        :type target: pygame.Surface
        :param pos: 圆心
        :type pos: Tuple[float, float]
        :param radius: 半径
        :type radius: float
        :param color: 颜色
        :type color: Tuple[int, int, int]
        :param alpha: 不透明度
        :type alpha: int
        :param irregular: 边缘不规则程度
        :type irregular: float
        """
        surf = self.blob(radius, color, irregular)
        if alpha < 255:
            surf = surf.copy()
            surf.set_alpha(int(clamp(alpha, 0, 255)))
        rect = surf.get_rect(center=(int(pos[0]), int(pos[1])))
        target.blit(surf, rect)

    # ------------------------------------------------------------------ #
    # 印章
    # ------------------------------------------------------------------ #
    def _build_seal(self) -> pygame.Surface:
        """生成「墨生」朱文方印（带磨损边缘）。

        :return: 印章贴图（透明底）
        :rtype: pygame.Surface
        """
        size = 132
        seal = pygame.Surface((size, size), pygame.SRCALPHA)
        # 印面：略不规则的双层方框
        pygame.draw.rect(seal, (*VERMILION, 205), (6, 6, size - 12, size - 12), 5)
        pygame.draw.rect(seal, (*VERMILION, 90), (13, 13, size - 26, size - 26), 1)
        # 两个字竖排
        char_size = 52
        for index, char in enumerate("墨生"):
            glyph = self.fonts.render(char, char_size, VERMILION, bold=True)
            rect = glyph.get_rect(center=(size // 2, 42 + index * 48))
            seal.blit(glyph, rect)
        # 磨损：随机「挖掉」一些小点，让印泥显得不匀
        for _ in range(260):
            x = self.rng.randrange(size)
            y = self.rng.randrange(size)
            if seal.get_at((x, y)).a == 0:
                continue
            spot = pygame.Surface((3, 3), pygame.SRCALPHA)
            spot.fill((255, 255, 255, 0))
            seal.blit(spot, (x, y), special_flags=pygame.BLEND_RGBA_MULT)
        # 整体再压一层边缘淡出
        return seal.convert_alpha()

    # ------------------------------------------------------------------ #
    # 导出（--dump-assets 使用）
    # ------------------------------------------------------------------ #
    def dump(self, art_dir: Path) -> List[str]:
        """把当前资源导出成 png，返回写出的文件名列表。

        :param art_dir: 输出目录
        :type art_dir: Path
        :return: 已导出的文件名
        :rtype: List[str]
        """
        art_dir.mkdir(parents=True, exist_ok=True)
        written: List[str] = []
        if self.paper is not None:
            path = art_dir / "paper.png"
            pygame.image.save(self.paper, str(path))
            written.append(path.name)
        if self.seal is not None:
            path = art_dir / "seal.png"
            pygame.image.save(self.seal, str(path))
            written.append(path.name)
        for radius, color in ((48, INK), (18, VERMILION)):
            surf = self.blob(radius, color)
            path = art_dir / f"blot_{radius}_{color[0]}.png"
            pygame.image.save(surf, str(path))
            written.append(path.name)
        return written
