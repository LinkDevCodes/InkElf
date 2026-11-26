"""游戏主体。

一局游戏的状态机（标题 / 对局 / 演出 / 结算）、输入处理、实体调度、
交互结算、HUD 与结算生态图都在这里。程序入口在 ``src/main.py``。"""

from __future__ import annotations

import io
import math
import random
import struct
import time
from pathlib import Path
from typing import (
    Dict,
    List,
    Optional,
    Sequence,
    Tuple,
)

import pygame

from .config import (
    ASSET_DIR,
    BAIT_COST,
    BAIT_LIFETIME,
    BAIT_RADIUS,
    BARRIER_BOUNCE_COOLDOWN,
    BARRIER_CLOSED_DRAIN,
    BARRIER_CLOSED_HP,
    BARRIER_CLOSED_SLOW,
    BARRIER_COST_PER_PX,
    BARRIER_LIFETIME,
    BARRIER_OPEN_BREAK_CONTACTS,
    BRUSH_BAIT,
    BRUSH_BARRIER,
    BRUSH_IMP,
    BRUSH_KEYS,
    BRUSH_NAMES,
    CAPTION,
    DEV_MODE,
    ECO_CRITICAL,
    ECO_DECAY,
    ECO_MAX,
    EROSION_COLOR,
    EROSION_BOUNCE_LIMIT,
    EROSION_DRIP_CHANCE,
    EROSION_DRIP_START_TIME,
    EROSION_ECO_PENALTY,
    EROSION_FORM_DRIP,
    EROSION_FORM_SLOW,
    EROSION_INITIAL,
    EROSION_LIMIT,
    EROSION_MOTE_GROW,
    EROSION_SPAWN_INTERVAL,
    EROSION_SPAWN_MIN_DIST,
    EROSION_START_TIME,
    EVENT_CRACK,
    EVENT_CRACK_AFFECT_RADIUS,
    EVENT_CRACK_FAST,
    EVENT_CRACK_SLOW,
    EVENT_CRACK_WIDTH,
    EVENT_DURATION_MAX,
    EVENT_DURATION_MIN,
    EVENT_LURE,
    EVENT_LURE_RADIUS,
    EVENT_TIME_MAX,
    EVENT_TIME_MIN,
    EVENT_WARN_TIME,
    EXPORT_DIR,
    FPS,
    HINT_LIFETIME,
    IMP_CONTEST_PAUSE,
    IMP_COST_BASE,
    IMP_COST_EXTRA_MAX,
    IMP_COST_PER_PX,
    IMP_DEW_FLARE_RADIUS,
    IMP_DEW_FLARE_TIME,
    IMP_INK_MAX,
    IMP_LIMIT,
    IMP_MIN_STROKE_LEN,
    IMP_SEPARATION_DIST,
    IMP_SWIM_RADIUS,
    IMP_SWIM_STEER,
    IMP_SWIM_TIME,
    IMP_THORN_RESIST_TIME,
    INK,
    INK_DRY,
    INK_MAX,
    INK_REGEN,
    INK_START,
    MERGE_CHANCE_PER_SEC,
    MERGE_INK_THRESHOLD,
    MERGE_MOTE_RADIUS,
    MOTE_ECO,
    MOTE_IMP_INK,
    MOTE_LIMIT,
    MOTE_SCORE,
    MOTE_SPAWN_INTERVAL,
    PAPER,
    PAPER_DEEP,
    ROUND_TIME,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    STATE_PLAYING,
    STATE_RESULT,
    STATE_TITLE,
    STROKE_DEW,
    STROKE_THORN,
    STROKE_WANDER,
    VERMILION,
    VERSION,
    WIN_SCORE,
)

from .utils import (
    blend,
    clamp,
    classify_stroke,
    point_segment_distance,
    polyline_is_closed,
    polyline_length,
    resample_polyline,
    segment_intersection,
)

from .fonts import (
    FontBook,
)

from .art import (
    ArtFactory,
)

from .sound import (
    SoundBank,
)

from .entities import (
    Bait,
    Barrier,
    FloatingGlyph,
    Hint,
    IMP_STATE_CONFUSED,
    IMP_STATE_SEEK,
    InkErosion,
    InkImp,
    LightMote,
    Particle,
    Residue,
)

from .devcmd import (
    DevConsole,
)

class Game:
    """《墨生》的主控制器：状态机、输入、实体更新与全部绘制。

    一局的流程是 ``标题 → 对局 → 结算``；对局内再用时间推进节奏：
    0–10 秒安静开场，10–30 秒第一只墨灵，30 秒起墨蚀登场，
    120 秒后进入压力高潮，180 秒或 300 分获胜。
    """

    def __init__(self, seed: Optional[int] = None, mute: bool = False,
                 dev: Optional[bool] = None) -> None:
        """初始化窗口、字体、程序化资源与音频。

        :param seed: 随机种子；``None`` 表示每局随机
        :type seed: Optional[int]
        :param mute: 是否静音
        :type mute: bool
        :param dev: 是否启用 ``/`` 调试指令系统；``None`` 时取 ``config.DEV_MODE``
        :type dev: Optional[bool]
        """
        if dev is None:
            dev = DEV_MODE
        pygame.display.set_caption(CAPTION)
        #: 实际窗口画面；窗口可自由拖动大小，逻辑画面固定 1280×720 再等比缩放
        self.window: pygame.Surface = self._open_window()
        self.screen: pygame.Surface = pygame.Surface(
            (SCREEN_WIDTH, SCREEN_HEIGHT)).convert()
        #: 逻辑画面在窗口中的位置（窗口比例不符时居中留边，保持 16:9）
        self._view_rect: pygame.Rect = pygame.Rect(0, 0, SCREEN_WIDTH, SCREEN_HEIGHT)
        self._recompute_view()
        self.clock = pygame.time.Clock()
        #: 胜负演出的全屏色雾（首次使用时才分配，避免常驻显存）
        self._wash: Optional[pygame.Surface] = None
        self.rng = random.Random(seed if seed is not None else random.randrange(1 << 30))
        self.seed = seed
        self.mute = mute

        # ---- 资源 ----
        self.fonts = FontBook()
        self.art = ArtFactory(self.rng, self.fonts)
        self.art.build()
        self.sound = SoundBank(enabled=not mute)

        # ---- 纸面上的可活动区域（避开顶部 HUD 和底部笔栏） ----
        self.play_rect = pygame.Rect(36, 98, SCREEN_WIDTH - 72, SCREEN_HEIGHT - 98 - 158)

        # ---- 运行状态 ----
        self.running: bool = True
        self.state: str = STATE_TITLE
        self.title_age: float = 0.0
        self.cursor: Tuple[float, float] = (SCREEN_WIDTH / 2, SCREEN_HEIGHT - 132)
        self.mouse_down: bool = False

        # ---- 底部三支笔的点击热区 ----
        bar_y = SCREEN_HEIGHT - 74
        self.brush_rects: List[pygame.Rect] = [
            pygame.Rect(56 + index * 132, bar_y - 30, 122, 60) for index in range(3)
        ]

        # ---- 结算按钮热区（绘制时更新） ----
        self.result_buttons: Dict[str, pygame.Rect] = {}

        # ---- 本局数据 ----
        self.play_time: float = 0.0
        self.eco: float = ECO_MAX
        self.ink: float = INK_START
        self.score: int = 0
        self.brush: int = BRUSH_IMP
        self.imps: List[InkImp] = []
        self.motes: List[LightMote] = []
        self.baits: List[Bait] = []
        self.erosions: List[InkErosion] = []
        self.barriers: List[Barrier] = []
        self.particles: List[Particle] = []
        self.glyphs: List[FloatingGlyph] = []
        self.hint: Optional[Hint] = None
        self.stroke_points: List[Tuple[float, float]] = []
        self.stroke_brush: int = BRUSH_IMP
        self.stroke_started: float = 0.0
        self.mote_timer: float = MOTE_SPAWN_INTERVAL
        self.erosion_timer: float = 0.0
        self.erosion_started: bool = False
        self.used_hints: set = set()
        self.stats: Dict[str, float] = {
            "imps": 0, "motes": 0, "barrier_len": 0.0, "baits": 0,
        }
        # ---- 生态图素材（记录整局留下的痕迹） ----
        self.record_strokes: List[Tuple[List[Tuple[float, float]], int]] = []
        self.imp_records: List[List[Tuple[float, float]]] = []
        self.mote_points: List[Tuple[float, float]] = []
        self.residue: List[Tuple[float, float, float]] = []
        self.residue_timer: float = 0.0

        # ---- 遗墨、纸面事件与互动状态 ----
        #: 纸面上的遗墨（淡墨 / 紫黑污渍）
        self.residues: List[Residue] = []
        #: 本局的纸面事件：``EVENT_LURE``（落朱）或 ``EVENT_CRACK``（纸裂）
        self.event_kind: str = ""
        self.event_time: float = 0.0
        self.event_timer: float = 0.0
        self.event_duration: float = 0.0
        self.event_warned: bool = False
        self.event_active: bool = False
        #: 事件是否已经触发过（每局只触发一次）
        self.event_fired: bool = False
        #: 落朱的落点
        self.event_pos: Tuple[float, float] = (SCREEN_WIDTH / 2, SCREEN_HEIGHT / 2)
        #: 纸裂的折痕（一条从纸边到纸边的折线）
        self.crack_points: List[Tuple[float, float]] = []
        #: 合墨每局最多一次
        self.merge_used: bool = False
        #: 低生态心跳的当前强度（0..1）
        self.heart_level: float = 0.0
        #: 墨蚀被闭合屏障减速的音效冷却（避免每帧重放）
        self.slow_audio_cd: float = 0.0
        #: 露灵吃光时炸开的朱红余光（短暂吸引其他墨灵）
        self.flare_timer: float = 0.0
        self.flare_pos: Tuple[float, float] = (SCREEN_WIDTH / 2, SCREEN_HEIGHT / 2)
        #: 标题页的「开始」按钮热区（绘制时更新）
        self.start_button: pygame.Rect = pygame.Rect(0, 0, 0, 0)

        # ---- 胜负演出 ----
        self.outro_mode: Optional[str] = None
        self.outro_timer: float = 0.0
        self.result_map: Optional[pygame.Surface] = None
        self.result_title: str = ""
        self.result_reason: str = ""
        self.result_message: str = ""

        #: 调试指令系统（``/`` 控制台）；未启用时按 ``/`` 无反应
        self.dev = DevConsole(self, enabled=dev)

        pygame.mouse.set_visible(False)

    # ================================================================== #
    # 窗口与呈现
    # ================================================================== #
    def _open_window(self, size: Optional[Tuple[int, int]] = None) -> pygame.Surface:
        """创建（或重建）可自由缩放的游戏窗口。

        游戏内部一律按 1280×720 的逻辑分辨率绘制，再由 :meth:`_present`
        等比缩放贴到窗口上，所以拖动窗口边缘、最大化或全屏都不会拉伸变形。

        :param size: 窗口尺寸；``None`` 表示用 1280×720
        :type size: Optional[Tuple[int, int]]
        :return: 新的窗口画面
        :rtype: pygame.Surface
        """
        if size is None:
            size = (SCREEN_WIDTH, SCREEN_HEIGHT)
        surface = pygame.display.set_mode(size, pygame.RESIZABLE)
        # 每次重建窗口（拖动缩放、最大化）都重新挂一次图标，避免系统图标丢失
        self._apply_window_icon()
        return surface

    def _apply_window_icon(self) -> None:
        """把 ``assets/mo-sheng.ico`` 设为窗口与任务栏图标。

        pygame 的 ``image.load`` 不直接支持 ICO，但这份图标里每一帧都是
        PNG 编码；这里按 ICONDIR 找到最大的一帧，把内嵌 PNG 交给 pygame。
        找不到图标或解码失败时静默跳过，不影响游戏启动。
        """
        icon = self._load_ico_surface(ASSET_DIR / "mo-sheng.ico")
        if icon is None:
            icon = self._load_icon_fallback()
        if icon is None:
            return
        try:
            pygame.display.set_icon(icon)
        except pygame.error:  # pragma: no cover - 无显示设备等情况
            pass

    @staticmethod
    def _load_ico_surface(path: Path) -> Optional[pygame.Surface]:
        """从 ICO 文件里取出最大的一帧；内嵌 PNG 时直接交给 pygame 解码。

        :param path: ICO 文件路径
        :return: 解码后的图标，失败时返回 ``None``
        :rtype: Optional[pygame.Surface]
        """
        try:
            with open(path, "rb") as handle:
                data = handle.read()
            reserved, kind, count = struct.unpack_from("<HHH", data, 0)
            if reserved != 0 or kind != 1 or count <= 0:
                return None
            best_area, best_size, best_offset = 0, 0, 0
            for index in range(count):
                width, height, _colors, _res, _planes, _bpp, size, offset = (
                    struct.unpack_from("<BBBBHHII", data, 6 + index * 16))
                area = (width or 256) * (height or 256)
                if area > best_area:
                    best_area, best_size, best_offset = area, size, offset
            payload = data[best_offset:best_offset + best_size]
            if payload[:8] != b"\x89PNG\r\n\x1a\n":
                return None
            return pygame.image.load(io.BytesIO(payload))
        except (OSError, struct.error, ValueError, pygame.error):
            return None

    @staticmethod
    def _load_icon_fallback() -> Optional[pygame.Surface]:
        """ICO 解码失败时的备用图标（``assets/icon.png``）。"""
        fallback = ASSET_DIR / "icon.png"
        try:
            if fallback.is_file():
                return pygame.image.load(str(fallback))
        except (OSError, pygame.error):
            pass
        return None

    def _recompute_view(self) -> None:
        """根据当前窗口尺寸重算逻辑画面的缩放与居中位置。"""
        win_w, win_h = self.window.get_size()
        scale = min(win_w / SCREEN_WIDTH, win_h / SCREEN_HEIGHT)
        view_w = max(1, int(SCREEN_WIDTH * scale))
        view_h = max(1, int(SCREEN_HEIGHT * scale))
        left = (win_w - view_w) // 2
        top = (win_h - view_h) // 2
        self._view_rect = pygame.Rect(left, top, view_w, view_h)

    def _window_to_logical(self, pos: Tuple[int, int]) -> Tuple[int, int]:
        """把窗口坐标换算成 1280×720 的逻辑坐标。

        :param pos: 窗口内的鼠标坐标
        :type pos: Tuple[int, int]
        :return: 逻辑画面内的坐标（已夹在画面范围内）
        :rtype: Tuple[int, int]
        """
        rect = self._view_rect
        x = (pos[0] - rect.left) * SCREEN_WIDTH / max(1, rect.width)
        y = (pos[1] - rect.top) * SCREEN_HEIGHT / max(1, rect.height)
        return (
            int(clamp(x, 0, SCREEN_WIDTH - 1)),
            int(clamp(y, 0, SCREEN_HEIGHT - 1)),
        )

    def _present(self) -> None:
        """把 1280×720 的逻辑画面等比缩放后贴到窗口，并交换缓冲。"""
        rect = self._view_rect
        if rect.topleft != (0, 0) or rect.size != (SCREEN_WIDTH, SCREEN_HEIGHT):
            # 窗口比逻辑画面大或比例不同：先铺一层略深的纸色作留边，避免出现黑边
            self.window.fill(PAPER_DEEP)
        if rect.size == (SCREEN_WIDTH, SCREEN_HEIGHT):
            self.window.blit(self.screen, rect.topleft)
        else:
            scaled = pygame.transform.smoothscale(self.screen, rect.size)
            self.window.blit(scaled, rect.topleft)
        pygame.display.flip()

    # ================================================================== #
    # 生命周期
    # ================================================================== #
    def param(self, key: str, default: float) -> float:
        """读取一个可热改参数（调试系统未启用时即返回默认值）。

        :param key: 参数名，如 ``ink.max``
        :type key: str
        :param default: 默认值
        :type default: float
        :return: 当前参数值
        :rtype: float
        """
        return self.dev.param(key, default)

    def run(self) -> None:
        """游戏主循环：处理输入 → 推进逻辑 → 绘制 → 交换缓冲。"""
        while self.running:
            raw_dt = min(0.05, self.clock.tick(FPS) / 1000.0)
            self._handle_events()
            self.dev.update(raw_dt)
            if not self.dev.paused:
                self._update(raw_dt * self.dev.logic_scale())
            self._draw()
            self._present()
        self.sound.stop_swish()
        pygame.mouse.set_visible(True)

    def _reset_round(self) -> None:
        """清空上一局的所有实体与数值，准备新的一局。"""
        self.play_time = 0.0
        self.eco = min(self.param("eco.start", ECO_MAX), self.param("eco.max", ECO_MAX))
        self.ink = min(self.param("ink.start", INK_START), self.param("ink.max", INK_MAX))
        self.score = 0
        self.brush = BRUSH_IMP
        self.imps = []
        self.motes = []
        self.baits = []
        self.erosions = []
        self.barriers = []
        self.particles = []
        self.glyphs = []
        self.hint = None
        self.stroke_points = []
        self.mouse_down = False
        self.mote_timer = self.param("orb.interval", MOTE_SPAWN_INTERVAL)
        self.erosion_timer = 0.0
        self.erosion_started = False
        self.used_hints = set()
        self.stats = {"imps": 0, "motes": 0, "barrier_len": 0.0, "baits": 0}
        self.record_strokes = []
        self.imp_records = []
        self.mote_points = []
        self.residue = []
        self.residue_timer = 0.0
        self.residues = []
        self.event_kind = ""
        self.event_time = 0.0
        self.event_timer = 0.0
        self.event_duration = 0.0
        self.event_warned = False
        self.event_active = False
        self.event_fired = False
        self.crack_points = []
        self.merge_used = False
        self.heart_level = 0.0
        self.slow_audio_cd = 0.0
        self.flare_timer = 0.0
        self.outro_mode = None
        self.outro_timer = 0.0
        self.result_map = None
        self.result_title = ""
        self.result_reason = ""
        self.result_message = ""

    def _start_round(self) -> None:
        """开始新的一局，并把开场提示与中央三粒光点摆好。"""
        self._reset_round()
        self.state = STATE_PLAYING
        self._show_hint("intro", "画一笔，造一只墨灵。它自己会找光。")
        # 每局随机安排一个纸面事件：落朱（大朱砂）或纸裂（折痕）
        self.event_kind = self.rng.choice((EVENT_LURE, EVENT_CRACK))
        configured_time = self.param("event.time", 0.0)
        if configured_time > 0.0:
            self.event_time = configured_time
        else:
            self.event_time = self.rng.uniform(EVENT_TIME_MIN, EVENT_TIME_MAX)
        configured_duration = self.param("event.duration", 0.0)
        if configured_duration > 0.0:
            self.event_duration = configured_duration
        else:
            self.event_duration = self.rng.uniform(EVENT_DURATION_MIN, EVENT_DURATION_MAX)
        self.event_timer = 0.0
        self.event_warned = False
        self.event_active = False
        self.event_fired = False
        self.sound.update_heartbeat(0.0)
        center = pygame.math.Vector2(SCREEN_WIDTH / 2, SCREEN_HEIGHT / 2 - 20)
        opening = min(3, int(self.param("orb.max", MOTE_LIMIT)))
        for index in range(opening):
            angle = index * math.tau / 3.0 + math.pi / 6.0
            offset = pygame.math.Vector2(math.cos(angle), math.sin(angle)) * self.rng.uniform(46, 96)
            mote = LightMote((center.x + offset.x, center.y + offset.y), self.rng)
            self.dev.apply_spawn_params("orb", mote)
            self.motes.append(mote)
        self.sound.stop_swish()

    def _goto_title(self) -> None:
        """回到标题画面（同时清掉纸面上的残留）。"""
        self.state = STATE_TITLE
        self.title_age = 0.0
        self._reset_round()
        self.sound.stop_swish()

    # ================================================================== #
    # 输入
    # ================================================================== #
    def _handle_events(self) -> None:
        """分发 pygame 事件（鼠标坐标统一换算到 1280×720 的逻辑画面）。"""
        for event in pygame.event.get():
            # 调试控制台打开时会吞掉键盘/文本/鼠标事件，避免误落笔
            if self.dev.handle_event(event):
                continue
            if event.type == pygame.QUIT:
                self.running = False
            elif event.type == pygame.VIDEORESIZE:
                # 拖动窗口边缘、双击标题栏最大化时同步窗口画面尺寸
                surface = pygame.display.get_surface()
                if surface is not None:
                    self.window = surface
                if event.w > 0 and event.h > 0 and self.window.get_size() != (event.w, event.h):
                    self.window = self._open_window((event.w, event.h))
                self._recompute_view()
            elif event.type == pygame.KEYDOWN:
                # 未开启调试指令时也给一次可见反馈，而不是毫无反应
                if (not self.dev.enabled and "dev_off" not in self.used_hints
                        and (event.key in (pygame.K_SLASH, pygame.K_KP_DIVIDE)
                             or getattr(event, "unicode", "") in ("/", "／"))):
                    self.used_hints.add("dev_off")
                    self.dev.action(
                        "调试指令未启用：请用 --dev 启动，或把 config.DEV_MODE 改成 True。"
                    )
                self._handle_keydown(event)
            elif event.type == pygame.MOUSEMOTION:
                pos = self._window_to_logical(event.pos)
                self.cursor = pos
                if self.mouse_down and self.state == STATE_PLAYING:
                    self._append_stroke_point(pos)
            elif event.type == pygame.MOUSEBUTTONDOWN:
                pos = self._window_to_logical(event.pos)
                self.cursor = pos
                if event.button == 1:
                    self._on_left_down(pos)
                elif event.button == 3:
                    self._cancel_stroke()
            elif event.type == pygame.MOUSEBUTTONUP and event.button == 1:
                pos = self._window_to_logical(event.pos)
                self.cursor = pos
                self._on_left_up(pos)

    def _handle_keydown(self, event: pygame.event.Event) -> None:
        """处理键盘输入。

        :param event: 键盘事件
        :type event: pygame.event.Event
        """
        key = event.key
        if key == pygame.K_ESCAPE:
            if self.state == STATE_TITLE:
                self.running = False          # 标题页：退出程序
            else:
                self._goto_title()            # 对局/结算页：退回标题，不直接退出
            return

        if self.state == STATE_TITLE:
            # 标题页只响应「开始」按钮，键盘留给以后扩展功能键
            return

        if self.state == STATE_RESULT:
            if key in (pygame.K_SPACE, pygame.K_RETURN, pygame.K_r):
                self.sound.play("click", 0.6)
                self._start_round()
            elif key == pygame.K_s:
                self._export_result_map()
            return

        # ---- 对局中 ----
        if key in (pygame.K_1, pygame.K_2, pygame.K_3):
            self._switch_brush(key - pygame.K_1)
        elif key == pygame.K_r and self.outro_mode is not None:
            # 胜负演出途中允许跳过
            self._finish_outro()

    def _on_left_down(self, pos: Tuple[int, int]) -> None:
        """鼠标左键按下：标题开始、结算按钮、或落笔。

        :param pos: 鼠标位置（逻辑坐标）
        :type pos: Tuple[int, int]
        """
        if self.state == STATE_TITLE:
            # 只点「开始」按钮才进入对局；其余位置留给以后的功能入口
            if self.start_button.collidepoint(pos):
                self.sound.play("click", 0.6)
                self._start_round()
            return

        if self.state == STATE_RESULT:
            if self.result_buttons.get("restart") and self.result_buttons["restart"].collidepoint(pos):
                self.sound.play("click", 0.6)
                self._start_round()
            elif self.result_buttons.get("export") and self.result_buttons["export"].collidepoint(pos):
                self.sound.play("click", 0.6)
                self._export_result_map()
            return

        if self.outro_mode is not None:
            return

        # 底部笔栏
        for index, rect in enumerate(self.brush_rects):
            if rect.collidepoint(pos):
                self._switch_brush(index)
                return

        if not self.play_rect.collidepoint(pos):
            return

        self.mouse_down = True
        self.stroke_points = [self._clamp_to_play(pos)]
        self.stroke_started = self.play_time
        self.stroke_brush = self.brush

        if self.brush == BRUSH_BAIT:
            # 诱饵笔是「点」而不是「拖」，按下即落点
            self.mouse_down = False
            self._place_bait(self.stroke_points[0])
            self.stroke_points = []
        else:
            self.sound.start_swish()

    def _on_left_up(self, pos: Tuple[int, int]) -> None:
        """鼠标左键松开：结算这一笔。

        :param pos: 鼠标位置
        :type pos: Tuple[int, int]
        """
        if not self.mouse_down:
            return
        if len(self.stroke_points) == 1:
            # 只是点了一下：补上松手位置，「露灵」就是这样一个极短的点
            self.stroke_points.append(self._clamp_to_play(pos))
        else:
            self._append_stroke_point(pos)
        self.mouse_down = False
        self.sound.stop_swish()
        if self.stroke_brush == BRUSH_IMP:
            self._commit_imp_stroke()
        elif self.stroke_brush == BRUSH_BARRIER:
            self._commit_barrier_stroke()
        self.stroke_points = []

    def _cancel_stroke(self) -> None:
        """右键取消当前笔迹（不扣墨、不生成任何东西）。"""
        if not self.mouse_down:
            return
        self.mouse_down = False
        self.stroke_points = []
        self.sound.stop_swish()

    def _append_stroke_point(self, pos: Tuple[int, int]) -> None:
        """把鼠标位置加入当前笔迹，并按需实时扣墨（屏障笔）。

        :param pos: 鼠标位置
        :type pos: Tuple[int, int]
        """
        if not self.stroke_points:
            return
        point = self._clamp_to_play(pos)
        last = self.stroke_points[-1]
        segment = math.hypot(point[0] - last[0], point[1] - last[1])
        if segment < 2.0:
            return
        if self.stroke_brush == BRUSH_BARRIER:
            cost = segment * BARRIER_COST_PER_PX
            if self.ink <= cost:
                # 墨用完了，笔迹就此断掉（已画的部分照样保留）
                self.mouse_down = False
                self.sound.stop_swish()
                self._commit_barrier_stroke()
                self.stroke_points = []
                return
            self.ink -= cost
        # ---- 纸裂期间：屏障画不过折痕 ----
        if (self.stroke_brush == BRUSH_BARRIER and self.event_active
                and self.event_kind == EVENT_CRACK and self._segment_crosses_crack(last, point)):
            self.mouse_down = False
            self.sound.stop_swish()
            self._commit_barrier_stroke()
            self.stroke_points = []
            self._show_hint("crack_barrier", "折痕裂着，屏障画不过去。")
            return
        self.stroke_points.append(point)
        # 画线音效跟着笔速走；墨快干时音色发沙
        self.sound.update_swish(clamp(segment / 36.0, 0.15, 1.0), dry=self.ink < INK_DRY)
        # 防止极端情况下点数爆炸
        if len(self.stroke_points) > 640:
            self.mouse_down = False
            self._on_left_up(pos)

    def _segment_crosses_crack(self, a: Tuple[float, float], b: Tuple[float, float]) -> bool:
        """判断一段笔迹是否穿过了纸裂的折痕。

        :param a: 线段起点
        :type a: Tuple[float, float]
        :param b: 线段终点
        :type b: Tuple[float, float]
        :return: 是否与折痕相交
        :rtype: bool
        """
        for index in range(1, len(self.crack_points)):
            if segment_intersection(a, b, self.crack_points[index - 1], self.crack_points[index]):
                return True
        return False

    def _clamp_to_play(self, pos: Tuple[int, int]) -> Tuple[float, float]:
        """把坐标限制在纸面活动区域内。

        :param pos: 原始坐标
        :type pos: Tuple[int, int]
        :return: 限制后的坐标
        :rtype: Tuple[float, float]
        """
        x = clamp(pos[0], self.play_rect.left + 4, self.play_rect.right - 4)
        y = clamp(pos[1], self.play_rect.top + 4, self.play_rect.bottom - 4)
        return (x, y)

    def _switch_brush(self, brush: int) -> None:
        """切换当前画笔。

        :param brush: 画笔编号（0/1/2）
        :type brush: int
        """
        if brush not in (BRUSH_IMP, BRUSH_BARRIER, BRUSH_BAIT):
            return
        if self.brush != brush:
            self.brush = brush
            # 切换时给一声轻响，但过于频繁的点击不重复播放
            self.sound.play("click", 0.35)

    # ================================================================== #
    # 三支笔的落笔结算
    # ================================================================== #
    def _imp_cost(self, length: float) -> float:
        """计算一条笔迹造灵所需的墨量。

        :param length: 笔迹长度（像素）
        :type length: float
        :return: 消耗的墨量
        :rtype: float
        """
        return (self.param("ink.spirit.cost", IMP_COST_BASE)
                + min(IMP_COST_EXTRA_MAX, length * IMP_COST_PER_PX))

    def _commit_imp_stroke(self) -> None:
        """结算生灵笔：够长、有墨、未满员时，把笔迹变成墨灵。"""
        points = self.stroke_points
        if len(points) < 2:
            return
        length = polyline_length(points)
        kind = classify_stroke(points)
        # 露灵本就是「极短一点」，不受最短笔迹限制
        if kind != STROKE_DEW and length < IMP_MIN_STROKE_LEN:
            return
        if len(self.imps) >= int(self.param("spirit.max", IMP_LIMIT)):
            return
        cost = self._imp_cost(length)
        if cost > self.ink:
            return

        duration = max(0.05, self.play_time - self.stroke_started)
        imp = InkImp.from_stroke(points, duration, self.rng, kind=kind)
        imp.pos = pygame.math.Vector2(points[-1])
        self.dev.apply_spawn_params("spirit", imp)
        self.ink = max(0.0, self.ink - cost)
        self.imps.append(imp)
        self.stats["imps"] += 1
        self.record_strokes.append((list(points), BRUSH_IMP))
        imp.record = []  # type: ignore[attr-defined]  # 生态图用：墨灵走过的路径

        # 诞生演出：小墨字 + 一圈淡墨粒子
        self.glyphs.append(FloatingGlyph(imp.glyph, (imp.pos.x, imp.pos.y - imp.radius - 8.0), self.fonts))
        for _ in range(10):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(14.0, 46.0)
            self.particles.append(Particle(
                (imp.pos.x, imp.pos.y),
                (math.cos(angle) * speed, math.sin(angle) * speed),
                self.rng.uniform(2.0, 5.0),
                self.rng.uniform(0.35, 0.8),
                INK,
            ))
        self.sound.play("born", 0.8)
        self._show_hint("first_imp", "它饿了，会追朱红光点。")
        # 第一次画出非「游灵」的笔势时，轻轻告诉玩家笔势有分别
        if imp.kind != STROKE_WANDER:
            self._show_hint("stroke_kind", "不同的笔势，会造出不同的墨灵。")

    def _commit_barrier_stroke(self) -> None:
        """结算屏障笔：首尾相接画成圈，就是「笼」；没接上，就是「堤」。"""
        if len(self.stroke_points) < 2:
            return
        length = polyline_length(self.stroke_points)
        if length < 8.0:
            return
        points = resample_polyline(self.stroke_points, 9.0)
        if len(points) < 2:
            return
        closed = polyline_is_closed(points)
        barrier = Barrier(points, closed=closed)
        barrier.life = self.param("barrier.ttl", BARRIER_LIFETIME)
        if closed:
            barrier.hp = self.param("barrier.closed.hp", BARRIER_CLOSED_HP)
        self.dev.apply_spawn_params("barrier", barrier)
        self.barriers.append(barrier)
        self.stats["barrier_len"] += barrier.length
        self.record_strokes.append((list(self.stroke_points), BRUSH_BARRIER))
        if closed:
            self._show_hint("first_closed_barrier", "圈起来的墨蚀会慢下来，圈也会被它磨掉。")
        else:
            self._show_hint("first_open_barrier", "不闭合的线能把墨蚀弹开，撞两次就散了。")

    def _place_bait(self, pos: Tuple[float, float]) -> None:
        """放置一颗朱砂诱饵。

        :param pos: 落点坐标
        :type pos: Tuple[float, float]
        """
        cost = self.param("ink.decoy.cost", BAIT_COST)
        if self.ink < cost:
            return
        if len(self.baits) >= 6:
            return
        self.ink = max(0.0, self.ink - cost)
        bait = Bait(pos, life=self.param("decoy.ttl", BAIT_LIFETIME),
                    lure_radius=self.param("decoy.radius", BAIT_RADIUS))
        self.dev.apply_spawn_params("decoy", bait)
        self.baits.append(bait)
        self.stats["baits"] += 1
        self.sound.play("bait", 0.9)
        for _ in range(5):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(8.0, 26.0)
            self.particles.append(Particle(
                pos,
                (math.cos(angle) * speed, math.sin(angle) * speed),
                self.rng.uniform(1.2, 2.8),
                self.rng.uniform(0.25, 0.6),
                VERMILION,
            ))

    # ================================================================== #
    # 提示与生成
    # ================================================================== #
    def _show_hint(self, key: str, text: str, life: float = HINT_LIFETIME,
                   alpha_scale: float = 1.0) -> None:
        """显示一条只出现一次的新手提示。

        :param key: 提示标识（用于去重）
        :type key: str
        :param text: 提示内容
        :type text: str
        :param life: 存活时间（秒），用于纸面事件预兆这类更短的提示
        :type life: float
        :param alpha_scale: 透明度倍率，预兆提示会更淡
        :type alpha_scale: float
        """
        if key in self.used_hints:
            return
        self.used_hints.add(key)
        self.hint = Hint(text, self.fonts, life=life, alpha_scale=alpha_scale)

    def _spawn_mote(self, near: Optional[Tuple[float, float]] = None) -> None:
        """在纸面空白处生成一粒光点。

        :param near: 若给出，则在该点附近生成（用于开场三粒光点）
        :type near: Optional[Tuple[float, float]]
        """
        if len(self.motes) >= int(self.param("orb.max", MOTE_LIMIT)):
            return
        position = self._find_free_spot(near)
        if position is None:
            return
        mote = LightMote(position, self.rng)
        self.dev.apply_spawn_params("orb", mote)
        self.motes.append(mote)

    def _find_free_spot(self, near: Optional[Tuple[float, float]] = None) -> Optional[Tuple[float, float]]:
        """在活动区域内找一个尽量远离其它实体的点。

        :param near: 参考点；给出时在其周围 20..160 像素内取点
        :type near: Optional[Tuple[float, float]]
        :return: 坐标；找不到时返回 ``None``
        :rtype: Optional[Tuple[float, float]]
        """
        rect = self.play_rect.inflate(-80, -80)
        for _ in range(24):
            if near is not None:
                angle = self.rng.uniform(0.0, math.tau)
                radius = self.rng.uniform(20.0, 160.0)
                x = near[0] + math.cos(angle) * radius
                y = near[1] + math.sin(angle) * radius
                if not rect.collidepoint(x, y):
                    continue
            else:
                x = self.rng.uniform(rect.left, rect.right)
                y = self.rng.uniform(rect.top, rect.bottom)
            candidate = pygame.math.Vector2(x, y)
            if any(candidate.distance_to(m.pos) < 80.0 for m in self.motes):
                continue
            if any(candidate.distance_to(b.pos) < 70.0 for b in self.baits):
                continue
            if any(candidate.distance_to(i.pos) < 90.0 for i in self.imps):
                continue
            return (x, y)
        return None

    def _spawn_erosion(self) -> None:
        """在纸边生成一团墨蚀（滴蚀会从纸面上方滴落）。"""
        if len(self.erosions) >= int(self.param("corrosion.max", EROSION_LIMIT)):
            return
        pos = self._find_erosion_spot()
        if pos is None:
            return
        # 后期开始出现「滴蚀」：从纸上方滴下来，落地停一会儿再扩散
        form = EROSION_FORM_SLOW
        drop_ratio = self.param("corrosion.drop.ratio", EROSION_DRIP_CHANCE)
        if self.play_time >= EROSION_DRIP_START_TIME and self.rng.random() < drop_ratio:
            form = EROSION_FORM_DRIP
        radius = self.rng.uniform(self.param("corrosion.radius.min", 28.0),
                                  self.param("corrosion.radius.max", 46.0))
        erosion = InkErosion(pos, radius, self.rng, form, self.play_rect)
        self.dev.apply_spawn_params("corrosion", erosion)
        self.erosions.append(erosion)
        self.sound.play("erosion", 0.7)
        self._show_hint("first_erosion", "画线挡住墨蚀。")

    def _find_erosion_spot(self) -> Optional[Tuple[float, float]]:
        """在纸边找一处离墨灵足够远的落点，保证公平。

        墨蚀不会突然生成在墨灵脸上，至少隔开
        :data:`EROSION_SPAWN_MIN_DIST` 像素。

        :return: 坐标；多次尝试都太近时返回 ``None``
        :rtype: Optional[Tuple[float, float]]
        """
        margin = 30
        for _ in range(24):
            side = self.rng.randrange(4)
            if side == 0:      # 上
                pos = (self.rng.uniform(80, SCREEN_WIDTH - 80), self.play_rect.top - margin)
            elif side == 1:    # 下
                pos = (self.rng.uniform(80, SCREEN_WIDTH - 80), self.play_rect.bottom + margin)
            elif side == 2:    # 左
                pos = (self.play_rect.left - margin, self.rng.uniform(120, SCREEN_HEIGHT - 200))
            else:              # 右
                pos = (self.play_rect.right + margin, self.rng.uniform(120, SCREEN_HEIGHT - 200))
            candidate = pygame.math.Vector2(pos)
            if any(candidate.distance_to(imp.pos) < EROSION_SPAWN_MIN_DIST
                   for imp in self.imps if imp.alive):
                continue
            return pos
        return None

    # ================================================================== #
    # 每帧推进
    # ================================================================== #
    def _update(self, dt: float) -> None:
        """按当前状态推进逻辑。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        if self.state == STATE_PLAYING:
            self._update_playing(dt)
        else:
            self.title_age += dt

    def _update_playing(self, dt: float) -> None:
        """对局中的一帧：资源恢复、节奏生成、实体更新、胜负判定。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.play_time += dt
        # ---- 墨池自然恢复 ----
        self.ink = min(self.param("ink.max", INK_MAX),
                       self.ink + self.param("ink.regen", INK_REGEN) * dt)
        # ---- 生态值随时间缓慢流失 ----
        self.eco = max(0.0, self.eco - self.param("eco.decay", ECO_DECAY) * dt)
        self.slow_audio_cd = max(0.0, self.slow_audio_cd - dt)

        # ---- 胜负演出期间只更新演出 ----
        if self.outro_mode is not None:
            self.outro_timer -= dt
            self._update_outro(dt)
            if self.outro_timer <= 0.0:
                self._finish_outro()
            return

        # ---- 光点补充 ----
        self.mote_timer -= dt
        if self.mote_timer <= 0.0:
            self._spawn_mote()
            self.mote_timer = self.param("orb.interval", MOTE_SPAWN_INTERVAL) + self.rng.uniform(-0.3, 0.3)

        # ---- 墨蚀登场与后续增援 ----
        if not self.erosion_started:
            if self.play_time >= EROSION_START_TIME:
                self.erosion_started = True
                for _ in range(EROSION_INITIAL):
                    self._spawn_erosion()
                self.erosion_timer = EROSION_SPAWN_INTERVAL
        else:
            self.erosion_timer -= dt
            if self.erosion_timer <= 0.0 and len(self.erosions) < int(
                    self.param("corrosion.max", EROSION_LIMIT)):
                self._spawn_erosion()
                interval = self.param("corrosion.interval", EROSION_SPAWN_INTERVAL)
                if self.play_time >= 120.0:      # 压力高潮：增援更快
                    interval *= 0.65
                self.erosion_timer = interval

        # ---- 纸面事件：落朱 / 纸裂 ----
        self._update_event(dt)

        # ---- /freeze：实体不再移动、攻击或吸收 ----
        if self.dev.frozen:
            return

        # ---- 30 秒之后的第二句提示 ----
        if self.play_time >= 42.0:
            self._show_hint("bait_tip", "朱砂点可以引开墨灵。")

        # ---- 实体更新 ----
        for mote in self.motes:
            mote.update(dt)
        for bait in self.baits:
            # 圈里只要有墨灵在靠近，朱砂就不会自然熄灭，等它来碰
            has_imp = any(
                imp.alive and imp.fading is None and imp.pos.distance_to(bait.pos) < bait.lure_radius
                for imp in self.imps
            )
            bait.update(dt, has_imp=has_imp)
        for residue in self.residues:
            residue.update(dt)
        self.residues = [item for item in self.residues if item.alive]
        for erosion in self.erosions:
            erosion.update(dt, self.play_rect, self.motes, self.imps)
            self._apply_crack_to_erosion(erosion)
        for barrier in self.barriers:
            barrier.update(dt)

        lure = self._current_lure()
        trail_limit = 12 if self.eco < ECO_CRITICAL else 26
        for imp in list(self.imps):
            self._apply_crack_to_imp(imp)
            imp.trail_limit = trail_limit
            imp.update(dt, self.motes, self.baits, self.erosions, self.play_rect, lure)
            self._sample_imp_path(imp)

        self._resolve_bait_contacts()
        self._update_imp_interactions(dt)
        self._update_effects(dt)
        self._resolve_interactions(dt)
        self._update_heartbeat(dt)
        self._cleanup()
        self._record_residue(dt)

        # ---- 胜负判定 ----
        score_target = int(self.param("game.score.target", WIN_SCORE))
        round_time = self.param("game.time", ROUND_TIME)
        if self.eco <= 0.0:
            self._begin_outro("lose", "生态值归零")
        elif self.score >= score_target:
            self._begin_outro("win", f"得分达到 {score_target}")
        elif self.play_time >= round_time:
            self._begin_outro("win", "存活满 180 秒")

    def _update_outro(self, dt: float) -> None:
        """胜负定格演出：胜利时墨蚀退潮、墨灵归于纸心；失败时墨灵化墨。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self._update_effects(dt)
        for erosion in self.erosions:
            erosion.update(dt, self.play_rect)
        center = pygame.math.Vector2(SCREEN_WIDTH / 2.0, SCREEN_HEIGHT / 2.0 - 20.0)
        for imp in self.imps:
            if imp.fading is not None:
                imp.fading -= dt
                imp.pos += imp.vel * dt * 0.2
                if imp.fading <= 0.0:
                    imp.dead = True
                continue
            direction = center - imp.pos
            if direction.length_squared() > 4.0:
                imp.pos += direction.normalize() * min(42.0 * dt, direction.length())
                imp.vel *= 0.9
        self._cleanup()

    def _update_effects(self, dt: float) -> None:
        """推进粒子、浮字与提示。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        for particle in self.particles:
            particle.update(dt)
        self.particles = [p for p in self.particles if p.alive]
        for glyph in self.glyphs:
            glyph.update(dt)
        self.glyphs = [g for g in self.glyphs if g.alive]
        if self.hint is not None:
            self.hint.update(dt)
            if not self.hint.alive:
                self.hint = None
        # 露灵吃光留下的朱红余光，会短暂吸引其他墨灵
        self.flare_timer = max(0.0, self.flare_timer - dt)

    # ================================================================== #
    # 交互结算
    # ================================================================== #
    def _resolve_bait_contacts(self) -> None:
        """墨灵碰到朱砂诱饵：诱饵当场化作一小片朱红，消失不见。"""
        for bait in self.baits:
            if not bait.alive or not bait.consumable:
                continue
            for imp in self.imps:
                if not imp.alive or imp.eaten or imp.fading is not None:
                    continue
                if imp.pos.distance_to(bait.pos) < imp.radius + bait.radius + 2.0:
                    bait.alive = False
                    imp.target = None
                    imp.state = IMP_STATE_CONFUSED
                    imp.state_timer = 0.5
                    self.sound.play("swallow", 0.35)
                    for _ in range(6):
                        angle = self.rng.uniform(0.0, math.tau)
                        speed = self.rng.uniform(18.0, 52.0)
                        self.particles.append(Particle(
                            bait.pos,
                            (math.cos(angle) * speed, math.sin(angle) * speed),
                            self.rng.uniform(0.9, 2.0),
                            self.rng.uniform(0.25, 0.55),
                            VERMILION,
                        ))
                    break

    def _sample_imp_path(self, imp: InkImp) -> None:
        """按距离采样墨灵路径，供结算时的生态图使用。

        :param imp: 墨灵
        :type imp: InkImp
        """
        record: Optional[List[Tuple[float, float]]] = getattr(imp, "record", None)
        if record is None:
            return
        if not record or math.hypot(imp.pos.x - record[-1][0], imp.pos.y - record[-1][1]) > 16.0:
            record.append((imp.pos.x, imp.pos.y))

    def _resolve_interactions(self, dt: float) -> None:
        """处理「进食 / 屏障磨损 / 墨蚀吞灵」三类交互。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        # ---- 1. 墨灵吃到光点：得分、生态回复 ----
        for imp in self.imps:
            if not imp.ate_this_frame or imp.last_eaten_pos is None:
                continue
            self.score += int(self.param("orb.score", MOTE_SCORE))
            self.eco = min(self.param("eco.max", ECO_MAX),
                           self.eco + self.param("eco.orb.gain", MOTE_ECO))
            # 光点恢复的墨量可以在调试面板里改
            gain = self.param("orb.ink.gain", MOTE_IMP_INK)
            imp.ink = clamp(imp.ink + (gain - MOTE_IMP_INK), 0.0, IMP_INK_MAX)
            self.stats["motes"] += 1
            self.mote_points.append(imp.last_eaten_pos)
            self._spawn_eat_particles(imp.last_eaten_pos)
            self.sound.play_eat(0.55)
            # 争食：同一粒光点被抢时，慢一步的那只短暂愣住
            for other in self.imps:
                if other is imp or not other.alive or other.eaten:
                    continue
                if other.state == IMP_STATE_SEEK and other.pos.distance_to(imp.pos) < 70.0:
                    other.state = IMP_STATE_CONFUSED
                    other.state_timer = IMP_CONTEST_PAUSE
                    other.swim_timer = 0.0
                    break
            # 露灵吃光：炸开一小片朱红，短暂照亮并吸引其他墨灵
            if imp.flare_this_frame and imp.flare_pos is not None:
                self.flare_pos = imp.flare_pos
                self.flare_timer = IMP_DEW_FLARE_TIME
                self.sound.play("swallow", 0.5)
                for _ in range(8):
                    angle = self.rng.uniform(0.0, math.tau)
                    speed = self.rng.uniform(24.0, 68.0)
                    self.particles.append(Particle(
                        imp.flare_pos,
                        (math.cos(angle) * speed, math.sin(angle) * speed),
                        self.rng.uniform(1.2, 3.0),
                        self.rng.uniform(0.3, 0.7),
                        VERMILION,
                    ))
            imp.ate_this_frame = False
            imp.last_eaten_pos = None

        # ---- 2. 墨蚀与屏障：开放屏障反弹墨蚀，闭合屏障把墨蚀关慢并磨血 ----
        for barrier in list(self.barriers):
            if not barrier.alive:
                continue
            if barrier.closed:
                self._resolve_closed_barrier(barrier, dt)
            else:
                self._resolve_open_barrier(barrier)

        # ---- 3. 墨蚀吞光点、吞墨灵 ----
        for erosion in self.erosions:
            if erosion.retreating or not erosion.alive:
                continue
            # 吞光点：墨蚀会变大一圈
            for mote in self.motes:
                if not mote.alive:
                    continue
                if mote.pos.distance_to(erosion.pos) < erosion.radius * 0.8 + mote.radius:
                    mote.alive = False
                    erosion.grow()
                    self.sound.play("swallow", 0.45)
            # 吞墨灵
            for imp in list(self.imps):
                if imp.fading is not None or imp.dead:
                    continue
                if imp.pos.distance_to(erosion.pos) >= erosion.radius * 0.86 + imp.radius * 0.3:
                    continue
                # 棘灵被墨蚀碰到会抵抗一秒：这段时间里只会被推开，不会被吞掉
                if imp.kind == STROKE_THORN:
                    if imp.resist_timer <= 0.0:
                        imp.resist_timer = IMP_THORN_RESIST_TIME
                        self.sound.play("crack", 0.45)
                    push = imp.pos - erosion.pos
                    if push.length_squared() > 1e-6:
                        imp.pos += push.normalize() * 26.0
                    imp.vel *= 0.4
                    continue
                # 被吞：先进入 0.22 秒的紫黑包裹，爆墨动画等移除时再放
                imp.consume()
                self.eco = max(0.0, self.eco - self.param("eco.spirit.loss", EROSION_ECO_PENALTY))
                self.sound.play_spirit_kill(0.62)

    def _resolve_closed_barrier(self, barrier: Barrier, dt: float) -> None:
        """闭合屏障：圈内的墨蚀减速，并按「圈内墨蚀数量」磨掉屏障血量。

        一道闭合屏障有 100 点血；每有一团墨蚀待在圈里，每秒就被磨掉
        1.5 点。血量磨完，屏障散成墨屑。

        :param barrier: 闭合屏障
        :type barrier: Barrier
        :param dt: 帧间隔（秒）
        :type dt: float
        """
        inside = 0
        for erosion in self.erosions:
            if not erosion.alive or erosion.retreating:
                continue
            if not barrier.contains(erosion.pos):
                continue
            inside += 1
            # 下一帧的速度计算会读到这个计时，把圈内速度压到 55%
            was_slowed = erosion.slow_timer > 0.0
            erosion.slow_timer = 0.12
            # 只在「刚被圈住」的那一下给一声「慢」，持续圈着不重复播报
            if not was_slowed and self.slow_audio_cd <= 0.0:
                self.sound.play_slow(0.5)
                self.slow_audio_cd = 0.6
        if inside <= 0:
            return
        barrier.hp -= self.param("barrier.closed.drain", BARRIER_CLOSED_DRAIN) * inside * dt
        if barrier.hp <= 0.0:
            barrier.hp = 0.0
            barrier.alive = False
            self.sound.play("crack", 0.55)
            self._show_hint("closed_barrier_broken", "圈被磨穿了，墨蚀会散出来。")

    def _resolve_open_barrier(self, barrier: Barrier) -> None:
        """开放屏障：把撞上来的墨蚀弹开；线本身接触两次就碎。

        * 每弹开一次，墨蚀记一次「反弹」，累计 3 次直接消散；
        * 同一道线被墨蚀接触 2 次后碎成墨屑；
        * 用 0.35 秒的冷却，避免同一团墨蚀在同一处连续计数。

        :param barrier: 开放屏障
        :type barrier: Barrier
        """
        for erosion in list(self.erosions):
            if not barrier.alive:
                break
            if not erosion.alive or erosion.retreating or erosion.bounce_cd > 0.0:
                continue
            push = barrier.push_out(erosion.pos, erosion.radius)
            if push is None:
                continue
            # 推出去，再沿碰撞法线反弹；加一点随机偏转，免得来回弹得死板
            erosion.pos += push * 1.2
            normal = push.normalize() if push.length_squared() > 1e-9 else pygame.math.Vector2(0.0, -1.0)
            angle = self.rng.uniform(-0.5, 0.5)
            cosine, sine = math.cos(angle), math.sin(angle)
            erosion.heading = pygame.math.Vector2(
                normal.x * cosine - normal.y * sine,
                normal.x * sine + normal.y * cosine,
            )
            erosion.bounce_cd = self.param("barrier.open.cooldown", BARRIER_BOUNCE_COOLDOWN)
            erosion.bounces += 1
            barrier.contacts += 1
            self.sound.play_rebound(0.6)
            self._spawn_crumbs((erosion.pos.x, erosion.pos.y), 4)

            # 线被磨到极限：碎成墨屑（墨屑在 _cleanup 里统一补）
            if barrier.contacts >= int(self.param("barrier.open.hits",
                                                  BARRIER_OPEN_BREAK_CONTACTS)):
                barrier.alive = False
                self.sound.play("crack", 0.5)
                self._show_hint("open_barrier_shatter", "线碎了——再画一道，或者干脆画成一个圈。")
                break

            # 同一团墨蚀被弹开三次：直接消散，不扣生态
            if erosion.bounces >= int(self.param("bounce.count", EROSION_BOUNCE_LIMIT)):
                erosion.alive = False
                self._spawn_erosion_burst(erosion.pos)
                self.sound.play("swallow", 0.5)
                self._show_hint("erosion_bounced", "被弹开三次，墨蚀就散了。")

    def _cleanup(self) -> None:
        """移除本帧死亡的实体，并为它们的死亡补上演出与记录。"""
        self.motes = [mote for mote in self.motes if mote.alive]
        self.baits = [bait for bait in self.baits if bait.alive]
        self.erosions = [erosion for erosion in self.erosions if erosion.alive]

        for barrier in list(self.barriers):
            if not barrier.solid:
                self.barriers.remove(barrier)
                for point in barrier.points[::3]:
                    self._spawn_crumbs(point, 3)

        for imp in list(self.imps):
            if imp.expired_this_frame and imp.fading is not None:
                self._spawn_dissolve(imp.pos)
                # 自然消散：留一小片淡墨，屏障画在上面会更耐久
                self.residues.append(Residue(imp.pos, imp.radius * 1.3, "ink"))
                imp.expired_this_frame = False
            if not imp.alive:
                if imp.eaten:  # 紫黑包裹结束，这时才炸成墨点
                    self._spawn_erosion_burst(imp.pos)
                    # 被吞：留下紫黑污渍，比淡墨更久
                    self.residues.append(Residue(imp.pos, imp.radius * 1.5, "stain"))
                record: Optional[List[Tuple[float, float]]] = getattr(imp, "record", None)
                if record:
                    self.imp_records.append(list(record))
                self.imps.remove(imp)

    def _record_residue(self, dt: float) -> None:
        """每隔一小段把墨蚀的位置记进「侵蚀痕迹」，供生态图使用。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.residue_timer -= dt
        if self.residue_timer > 0.0:
            return
        self.residue_timer = 0.45
        for erosion in self.erosions:
            if not erosion.alive or len(self.residue) >= 200:
                continue
            self.residue.append((erosion.pos.x, erosion.pos.y, erosion.radius * 0.7))

    # ================================================================== #
    # 纸面事件与墨灵互动
    # ================================================================== #
    def _update_event(self, dt: float) -> None:
        """推进纸面事件：先有三秒预兆，随后落朱或纸裂生效一段时间。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        if not self.event_kind:
            return
        # /set event.enabled 0 可以在本局禁掉纸面事件
        if self.param("event.enabled", 1.0) <= 0.0:
            return
        if not self.event_active:
            if not self.event_warned and self.play_time >= self.event_time - EVENT_WARN_TIME:
                self.event_warned = True
                if self.event_kind == EVENT_LURE:
                    self._show_hint("warn_lure", "纸的边角，有一点朱红正在聚拢。", 4.0, 0.55)
                else:
                    self._show_hint("warn_crack", "纸面深处传来一声轻微的裂响。", 4.0, 0.55)
            # 每局只触发一次：触发过之后不再重来
            if not self.event_fired and self.play_time >= self.event_time:
                self.event_fired = True
                self._activate_event()
            return

        self.event_timer -= dt
        if self.event_timer <= 0.0:
            self.event_active = False

    def _activate_event(self) -> None:
        """让本局的纸面事件正式生效。"""
        self.event_active = True
        self.event_timer = self.event_duration
        self.sound.play("event", 0.8)
        if self.event_kind == EVENT_LURE:
            position = self._find_free_spot()
            if position is None:
                position = (SCREEN_WIDTH * 0.55, SCREEN_HEIGHT * 0.55)
            self.event_pos = position
            # 一颗大朱砂：吸引所有墨灵，墨蚀也会朝它漂
            self.baits.append(Bait(position, big=True, life=self.event_duration,
                                   lure_radius=EVENT_LURE_RADIUS))
            for _ in range(20):
                angle = self.rng.uniform(0.0, math.tau)
                speed = self.rng.uniform(20.0, 70.0)
                self.particles.append(Particle(
                    position,
                    (math.cos(angle) * speed, math.sin(angle) * speed),
                    self.rng.uniform(1.4, 3.6),
                    self.rng.uniform(0.4, 0.9),
                    VERMILION,
                ))
            self._show_hint("event_lure", "一大颗朱砂落在纸上，所有墨灵都看见了。", 6.0)
        else:
            self._build_crack()
            self.sound.play("crack", 0.9)
            self._show_hint("event_crack", "纸裂了——折痕那里，墨蚀走得更快。", 6.0)

    def _build_crack(self) -> None:
        """生成一条从纸边裂到另一边的折痕。"""
        rect = self.play_rect.inflate(-40, -40)
        y1 = self.rng.uniform(rect.top, rect.bottom)
        y2 = self.rng.uniform(rect.top, rect.bottom)
        if self.rng.random() < 0.62:
            start = (float(rect.left), y1)
            end = (float(rect.right), y2)
        else:
            x1 = self.rng.uniform(rect.left, rect.right)
            x2 = self.rng.uniform(rect.left, rect.right)
            start = (x1, float(rect.top))
            end = (x2, float(rect.bottom))
        # 在主线上抖动出几个折点，看起来像纸被折过
        points = [start]
        for index in range(1, 6):
            t = index / 6.0
            base = (start[0] + (end[0] - start[0]) * t,
                    start[1] + (end[1] - start[1]) * t)
            normal = pygame.math.Vector2(-(end[1] - start[1]), end[0] - start[0])
            if normal.length_squared() > 1e-6:
                normal = normal.normalize()
            offset = self.rng.uniform(-16.0, 16.0)
            points.append((base[0] + normal.x * offset, base[1] + normal.y * offset))
        points.append(end)
        self.crack_points = points

    def _current_lure(self) -> Optional[Tuple[pygame.math.Vector2, float]]:
        """当前正在吸引墨灵的大朱砂（落朱或露灵的余光）。

        :return: ``(位置, 吸引半径)``；没有时为 ``None``
        :rtype: Optional[Tuple[pygame.math.Vector2, float]]
        """
        if self.flare_timer > 0.0:
            return pygame.math.Vector2(self.flare_pos), IMP_DEW_FLARE_RADIUS
        if self.event_active and self.event_kind == EVENT_LURE:
            return pygame.math.Vector2(self.event_pos), EVENT_LURE_RADIUS
        return None

    def _crack_distance(self, pos: pygame.math.Vector2) -> float:
        """点到折痕的最短距离。

        :param pos: 位置
        :type pos: pygame.math.Vector2
        :return: 距离；没有折痕时返回无穷大
        :rtype: float
        """
        if not self.crack_points:
            return float("inf")
        best = float("inf")
        for index in range(1, len(self.crack_points)):
            dist = point_segment_distance((pos.x, pos.y),
                                          self.crack_points[index - 1],
                                          self.crack_points[index])
            best = min(best, dist)
        return best

    def _apply_crack_to_imp(self, imp: InkImp) -> None:
        """纸裂期间，穿过折痕的墨灵会慢下来。

        :param imp: 墨灵
        :type imp: InkImp
        """
        if self.event_active and self.event_kind == EVENT_CRACK and \
                self._crack_distance(imp.pos) < EVENT_CRACK_AFFECT_RADIUS:
            imp.speed = imp.base_speed * EVENT_CRACK_SLOW
        else:
            imp.speed = imp.base_speed

    def _apply_crack_to_erosion(self, erosion: InkErosion) -> None:
        """纸裂与闭合屏障会改变墨蚀的速度。

        纸裂期间沿折痕的墨蚀更快；待在闭合屏障圈里的墨蚀更慢。
        两者叠加时直接相乘。

        :param erosion: 墨蚀
        :type erosion: InkErosion
        """
        factor = 1.0
        if self.event_active and self.event_kind == EVENT_CRACK and \
                self._crack_distance(erosion.pos) < EVENT_CRACK_AFFECT_RADIUS * 2.0:
            factor *= EVENT_CRACK_FAST
        if erosion.slow_timer > 0.0:
            factor *= self.param("barrier.closed.slow", BARRIER_CLOSED_SLOW)
        erosion.speed = erosion.base_speed * factor

    def _update_heartbeat(self, dt: float) -> None:
        """生态值低时，让心跳低频跟着绷紧。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        target = clamp((ECO_CRITICAL - self.eco) / ECO_CRITICAL, 0.0, 1.0)
        self.heart_level += (target - self.heart_level) * clamp(dt * 2.0, 0.0, 1.0)
        self.sound.update_heartbeat(self.heart_level)

    def _update_imp_interactions(self, dt: float) -> None:
        """墨灵之间的互动：侧身避让、并游、合墨。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        imps = [imp for imp in self.imps if imp.alive and not imp.eaten]
        for index in range(len(imps)):
            for other_index in range(index + 1, len(imps)):
                first, second = imps[index], imps[other_index]
                if first not in self.imps or second not in self.imps:
                    continue
                delta = second.pos - first.pos
                dist = delta.length()
                # ---- 侧身避让：不重叠 ----
                if 1e-6 < dist < IMP_SEPARATION_DIST:
                    push = delta.normalize() * ((IMP_SEPARATION_DIST - dist) * 0.5
                                                * clamp(dt * 8.0, 0.0, 1.0))
                    first.pos -= push
                    second.pos += push
                # ---- 并游：同向靠近时尾迹交织几秒 ----
                if dist < IMP_SWIM_RADIUS and first.vel.length_squared() > 4.0 \
                        and second.vel.length_squared() > 4.0:
                    dot = first.vel.normalize().dot(second.vel.normalize())
                    if dot > 0.55:
                        first.swim_timer += dt
                        second.swim_timer += dt
                        if first.swim_timer < IMP_SWIM_TIME and second.swim_timer < IMP_SWIM_TIME:
                            steer = clamp(IMP_SWIM_STEER * dt, 0.0, 1.0)
                            second.vel += (first.vel - second.vel) * steer
                            first.vel += (second.vel - first.vel) * steer
                    else:
                        first.swim_timer = 0.0
                        second.swim_timer = 0.0
                # ---- 合墨：稀有，每局最多一次 ----
                self._try_merge(first, second, dt)

    def _try_merge(self, first: InkImp, second: InkImp, dt: float) -> None:
        """尝试让两只墨量充足的墨灵在光点附近合墨。

        :param first: 墨灵一
        :type first: InkImp
        :param second: 墨灵二
        :type second: InkImp
        :param dt: 帧间隔（秒）
        :type dt: float
        """
        if self.merge_used or first.ink < MERGE_INK_THRESHOLD or second.ink < MERGE_INK_THRESHOLD:
            return
        if self.param("merge.enabled", 1.0) <= 0.0:
            return
        if first.pos.distance_to(second.pos) > IMP_SWIM_RADIUS:
            return
        if not any(mote.alive and first.pos.distance_to(mote.pos) < MERGE_MOTE_RADIUS
                   for mote in self.motes):
            return
        if self.rng.random() >= self.param("merge.chance", MERGE_CHANCE_PER_SEC) * dt:
            return
        self.merge_used = True
        merged = InkImp.merged(first, second, self.rng)
        merged.record = []  # type: ignore[attr-defined]
        self.imps.remove(first)
        self.imps.remove(second)
        self.imps.append(merged)
        self.glyphs.append(FloatingGlyph("合", (merged.pos.x, merged.pos.y - merged.radius - 10.0),
                                         self.fonts, size=30))
        self.sound.play("merge", 0.9)
        for _ in range(16):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(16.0, 54.0)
            self.particles.append(Particle(
                (merged.pos.x, merged.pos.y),
                (math.cos(angle) * speed, math.sin(angle) * speed),
                self.rng.uniform(1.6, 4.2),
                self.rng.uniform(0.5, 1.0),
                self.rng.choice((INK, VERMILION)),
            ))
        # 合墨处留一小片浓墨
        self.residues.append(Residue(merged.pos, merged.radius * 1.5, "ink", 3.0))

    # ================================================================== #
    # 粒子演出
    # ================================================================== #
    def _spawn_eat_particles(self, pos: Tuple[float, float]) -> None:
        """吃到光点时的朱红粒子。

        :param pos: 粒子中心
        :type pos: Tuple[float, float]
        """
        for _ in range(9):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(24.0, 82.0)
            self.particles.append(Particle(
                pos,
                (math.cos(angle) * speed, math.sin(angle) * speed),
                self.rng.uniform(1.4, 3.4),
                self.rng.uniform(0.3, 0.65),
                VERMILION,
            ))

    def _spawn_crumbs(self, pos: Tuple[float, float], count: int) -> None:
        """屏障断裂处的墨屑。

        :param pos: 断裂点
        :type pos: Tuple[float, float]
        :param count: 粒子数量
        :type count: int
        """
        for _ in range(count):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(8.0, 40.0)
            self.particles.append(Particle(
                pos,
                (math.cos(angle) * speed, math.sin(angle) * speed + 10.0),
                self.rng.uniform(1.0, 3.0),
                self.rng.uniform(0.3, 0.7),
                blend(INK, PAPER, 0.25),
            ))

    def _spawn_erosion_burst(self, pos: pygame.math.Vector2) -> None:
        """墨灵被吞时，紫黑墨点从中心炸开。

        :param pos: 爆墨中心
        :type pos: pygame.math.Vector2
        """
        for _ in range(18):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(30.0, 120.0)
            self.particles.append(Particle(
                (pos.x, pos.y),
                (math.cos(angle) * speed, math.sin(angle) * speed),
                self.rng.uniform(2.0, 6.0),
                self.rng.uniform(0.4, 0.9),
                EROSION_COLOR,
                drag=1.6,
            ))

    def _spawn_dissolve(self, pos: pygame.math.Vector2) -> None:
        """墨灵寿终正寝时化成的一团淡墨。

        :param pos: 消散位置
        :type pos: pygame.math.Vector2
        """
        for _ in range(14):
            angle = self.rng.uniform(0.0, math.tau)
            speed = self.rng.uniform(4.0, 26.0)
            self.particles.append(Particle(
                (pos.x + math.cos(angle) * 6.0, pos.y + math.sin(angle) * 6.0),
                (math.cos(angle) * speed, math.sin(angle) * speed - 6.0),
                self.rng.uniform(2.5, 6.5),
                self.rng.uniform(1.2, 2.0),
                blend(INK, PAPER, 0.35),
                drag=1.2,
            ))

    # ================================================================== #
    # 胜负
    # ================================================================== #
    def _begin_outro(self, mode: str, reason: str) -> None:
        """进入胜负定格演出。

        :param mode: ``"win"`` 或 ``"lose"``
        :type mode: str
        :param reason: 获胜/失败原因
        :type reason: str
        """
        if self.outro_mode is not None:
            return
        self.outro_mode = mode
        self.outro_timer = 1.8 if mode == "win" else 1.2
        self.result_reason = reason
        self.mouse_down = False
        self.stroke_points = []
        self.sound.stop_swish()
        self.sound.stop_all_loops()
        self.sound.update_heartbeat(0.0)
        self.heart_level = 0.0
        if mode == "win":
            for erosion in self.erosions:
                erosion.retreating = True
            self.sound.play("win", 0.85)
        else:
            self.sound.play("lose", 0.85)
            for imp in self.imps:
                imp.begin_fade()

    def _finish_outro(self) -> None:
        """结束演出，切到结算页并生成生态图。"""
        mode = self.outro_mode
        if mode is None:
            return
        self.outro_mode = None
        self._build_result(mode)
        self.title_age = 0.0
        self.state = STATE_RESULT

    def _epitaph(self, mode: str) -> str:
        """按 proposal.md 的题字条件表挑一句题字。

        优先级从稀有的成就往常见的结果排，都不满足时随机取一句。

        :param mode: ``"win"`` 或 ``"lose"``
        :type mode: str
        :return: 题字
        :rtype: str
        """
        stats = self.stats
        if mode == "win":
            if stats["imps"] >= 6 and self.eco >= 50.0:
                return "墨生万物"
            if stats["motes"] >= 20:
                return "聚朱成光"
            if stats["barrier_len"] >= 1200.0:
                return "筑堤人"
            if self.merge_used:
                return "合"
            if self.play_time >= ROUND_TIME and self.eco >= 70.0:
                return "纸上长生"
            return self.rng.choice(("墨生万物", "一笔成灵", "纸上有灵"))
        if self.score >= 200:
            return "余一滴"
        return self.rng.choice(("墨尽", "未尽", "余一滴"))

    def _build_result(self, mode: str) -> None:
        """生成结算页所需的题字与生态图。

        :param mode: ``"win"`` 或 ``"lose"``
        :type mode: str
        """
        self.result_title = self._epitaph(mode)
        self.result_map = self._render_result_map()
        self.result_message = ""

    def _render_result_map(self) -> pygame.Surface:
        """把本局留下的笔迹、墨灵路径、墨蚀痕迹与光点画成一张水墨生态图。

        :return: 生态图（paper 底色的 Surface）
        :rtype: pygame.Surface
        """
        width, height = 720, 400
        canvas = pygame.Surface((width, height)).convert()
        canvas.fill(PAPER)
        inner = canvas.get_rect().inflate(-18, -18)
        pygame.draw.rect(canvas, blend(PAPER, INK, 0.25), inner, 1)

        scale_x = inner.width / SCREEN_WIDTH
        scale_y = inner.height / SCREEN_HEIGHT

        def to_map(point: Sequence[float]) -> Tuple[int, int]:
            return (int(inner.x + point[0] * scale_x), int(inner.y + point[1] * scale_y))

        # ---- 墨蚀留下的侵蚀痕迹 ----
        for x, y, radius in self.residue:
            pygame.draw.circle(canvas, blend(PAPER, EROSION_COLOR, 0.10), to_map((x, y)),
                               max(2, int(radius * scale_x)))
        # ---- 玩家的笔迹 ----
        for points, brush in self.record_strokes:
            if len(points) < 2:
                continue
            color = blend(PAPER, INK, 0.55 if brush == BRUSH_BARRIER else 0.35)
            width_line = 2 if brush == BRUSH_BARRIER else 1
            sampled = [to_map(p) for p in points[::3]]
            if len(sampled) < 2:  # 短笔迹抽样后可能只剩一个点，补上首尾
                sampled = [to_map(points[0]), to_map(points[-1])]
            pygame.draw.lines(canvas, color, False, sampled, width_line)
        # ---- 墨灵走过的路径 ----
        for path in self.imp_records:
            if len(path) < 2:
                continue
            sampled = [to_map(p) for p in path[::2]]
            if len(sampled) < 2:  # 同上，避免 draw.lines 只收到一个点而报错
                sampled = [to_map(path[0]), to_map(path[-1])]
            pygame.draw.lines(canvas, blend(PAPER, INK, 0.22), False, sampled, 1)
        # ---- 光点被吃掉的位置 ----
        for point in self.mote_points:
            pygame.draw.circle(canvas, blend(PAPER, VERMILION, 0.75), to_map(point), 2)
        # ---- 右下角印章 ----
        if self.art.seal is not None:
            stamp = pygame.transform.smoothscale(self.art.seal, (64, 64))
            canvas.blit(stamp, (inner.right - 80, inner.bottom - 80))
        return canvas

    def _export_result_map(self) -> None:
        """把生态图保存到 ``exports/`` 目录，并把结果显示为一行提示。

        不弹窗、不打断对局，失败时也只写一行提示。
        """
        if self.result_map is None:
            return
        try:
            EXPORT_DIR.mkdir(parents=True, exist_ok=True)
            name = f"inkelf-{time.strftime('%Y%m%d-%H%M%S')}.png"
            pygame.image.save(self.result_map, str(EXPORT_DIR / name))
            self.result_message = f"已保存到 exports/{name}"
        except Exception as exc:  # pragma: no cover - 取决于运行环境权限
            self.result_message = f"导出失败：{exc}"

    # ================================================================== #
    # 绘制：总入口
    # ================================================================== #
    def _draw(self) -> None:
        """按当前状态绘制整帧。"""
        if self.art.paper is not None:
            self.screen.blit(self.art.paper, (0, 0))
        else:  # pragma: no cover - 兜底
            self.screen.fill(PAPER)

        if self.state == STATE_TITLE:
            self._draw_title()
        elif self.state == STATE_RESULT:
            self._draw_result()
        else:
            self._draw_world()
            self._draw_hud()
        if not self.dev.open:
            self._draw_cursor()
        self.dev.draw(self.screen)

    # ------------------------------------------------------------------ #
    # 绘制：对局
    # ------------------------------------------------------------------ #
    def _draw_world(self) -> None:
        """画纸面上的所有实体。"""
        # ---- 墨蚀留下的淡淡侵蚀痕迹 ----
        residue_color = blend(PAPER, EROSION_COLOR, 0.08)
        for x, y, radius in self.residue:
            pygame.draw.circle(self.screen, residue_color, (int(x), int(y)), max(1, int(radius)))

        # ---- 遗墨：自然消散的淡墨 / 被吞的紫黑污渍 ----
        for residue in self.residues:
            residue.draw(self.screen, self.art)

        # ---- 纸面事件：折痕与落朱 ----
        self._draw_event_layer()

        # ---- 实体层 ----
        for erosion in self.erosions:
            erosion.draw(self.screen, self.art)
        for barrier in self.barriers:
            barrier.draw(self.screen)
        for bait in self.baits:
            bait.draw(self.screen)
        for mote in self.motes:
            mote.draw(self.screen, self.art)
        for imp in self.imps:
            imp.draw(self.screen, self.art)
        for particle in self.particles:
            particle.draw(self.screen, self.art)
        for glyph in self.glyphs:
            glyph.draw(self.screen)

        # ---- 正在画的笔迹 ----
        self._draw_stroke_preview()

        # ---- 新手提示 ----
        if self.hint is not None:
            self.hint.draw(self.screen)

        # ---- 低生态：纸边慢慢渗墨 ----
        self._draw_low_eco()

        # ---- 胜负定格：胜利时纸面变亮，失败时墨色漫上来 ----
        self._draw_outro_wash()

    def _draw_event_layer(self) -> None:
        """画纸面事件：纸裂的折痕与落朱/露灵的朱红余光。"""
        if self.event_active and self.event_kind == EVENT_CRACK and len(self.crack_points) >= 2:
            points = [(int(x), int(y)) for x, y in self.crack_points]
            # 折痕：一条略深的线，旁边跟一条极淡的影，像纸被折过
            pygame.draw.lines(self.screen, blend(PAPER, INK, 0.18), False,
                              [(x + 1, y + 2) for x, y in points], 1)
            pygame.draw.lines(self.screen, blend(PAPER, INK, 0.48), False, points,
                              int(EVENT_CRACK_WIDTH))
        if self.event_active and self.event_kind == EVENT_LURE:
            self._draw_vermilion_halo(self.event_pos, EVENT_LURE_RADIUS, 0.16)
        if self.flare_timer > 0.0:
            ratio = clamp(self.flare_timer / IMP_DEW_FLARE_TIME, 0.0, 1.0)
            self._draw_vermilion_halo(self.flare_pos, IMP_DEW_FLARE_RADIUS, 0.30 * ratio)

    def _draw_vermilion_halo(self, pos: Tuple[float, float], radius: float,
                             strength: float) -> None:
        """在纸面上画一圈极淡的朱红，提示「这里有更大的朱砂」。

        :param pos: 圆心
        :type pos: Tuple[float, float]
        :param radius: 半径
        :type radius: float
        :param strength: 强度（0..1），越大越明显
        :type strength: float
        """
        color = blend(PAPER, VERMILION, clamp(0.28 * strength + 0.06, 0.0, 1.0))
        center = (int(pos[0]), int(pos[1]))
        for factor, width in ((1.0, 1), (0.72, 1), (0.46, 2)):
            pygame.draw.circle(self.screen, color, center, max(2, int(radius * factor)), width)
        self.art.draw_blob(self.screen, center, radius * 0.30, VERMILION,
                           alpha=int(26 + 70 * strength), irregular=0.0)

    def _draw_low_eco(self) -> None:
        """生态值低迷时，纸的四边会慢慢渗出墨色。"""
        if self.eco >= ECO_CRITICAL:
            return
        strength = clamp((ECO_CRITICAL - self.eco) / ECO_CRITICAL, 0.0, 1.0)
        pulse = 0.5 + 0.5 * math.sin(self.play_time * math.tau * 1.1)
        amount = 0.10 + 0.22 * strength * (0.55 + 0.45 * pulse)
        edge_color = blend(PAPER, EROSION_COLOR, amount)
        for index, inset in enumerate((0, 3, 6)):
            rect = pygame.Rect(inset, inset, SCREEN_WIDTH - inset * 2, SCREEN_HEIGHT - inset * 2)
            pygame.draw.rect(self.screen, edge_color, rect, 2)

    def _draw_outro_wash(self) -> None:
        """胜负演出时盖在纸面上的一层极淡色雾：胜利偏纸白，失败偏墨蚀色。"""
        if self.outro_mode is None:
            return
        if self._wash is None:
            self._wash = pygame.Surface((SCREEN_WIDTH, SCREEN_HEIGHT), pygame.SRCALPHA)
        if self.outro_mode == "win":
            progress = clamp(1.0 - self.outro_timer / 1.8, 0.0, 1.0)
            self._wash.fill((*PAPER, int(70 * progress)))
        else:
            progress = clamp(1.0 - self.outro_timer / 1.2, 0.0, 1.0)
            self._wash.fill((*EROSION_COLOR, int(46 * progress)))
        self.screen.blit(self._wash, (0, 0))

    def _draw_stroke_preview(self) -> None:
        """画出鼠标正在拖出的那一笔（墨不够时整笔变朱红）。"""
        if not self.mouse_down or len(self.stroke_points) < 2:
            return
        points = [(int(p[0]), int(p[1])) for p in self.stroke_points]
        if self.stroke_brush == BRUSH_IMP:
            cost = self._imp_cost(polyline_length(self.stroke_points))
            can_afford = cost <= self.ink and len(self.imps) < int(
                self.param("spirit.max", IMP_LIMIT))
            color = INK if can_afford else VERMILION
            width = 4
        else:
            color = INK
            width = 6
        if self.ink < INK_DRY and self.stroke_brush != BRUSH_BAIT:
            # 墨将尽：笔尖发干，笔画断续
            for index in range(1, len(points)):
                if index % 3 == 0:
                    continue
                pygame.draw.line(self.screen, color, points[index - 1], points[index], width)
        else:
            pygame.draw.lines(self.screen, color, False, points, width)
        self.art.draw_blob(self.screen, points[-1], 7.0, color, alpha=190)

    def _draw_hud(self) -> None:
        """顶部数值区、底部笔栏与角落的小字。"""
        # ---- 生态条（左） ----
        eco_rect = pygame.Rect(56, 62, 300, 7)
        pygame.draw.rect(self.screen, blend(PAPER, INK, 0.20), eco_rect, 1)
        ratio = clamp(self.eco / max(1.0, self.param("eco.max", ECO_MAX)), 0.0, 1.0)
        eco_color = VERMILION if self.eco < 30.0 else INK
        pygame.draw.rect(self.screen, eco_color,
                         pygame.Rect(eco_rect.x + 1, eco_rect.y + 1,
                                     int((eco_rect.width - 2) * ratio), eco_rect.height - 2))
        self.fonts.draw(self.screen, "生态", (56, 38), 14, blend(PAPER, INK, 0.7))
        self.fonts.draw(self.screen, f"{int(round(self.eco))}", (356, 38), 14,
                        blend(PAPER, eco_color, 0.9), anchor="topright")
        # 生态危险刻度（30）
        tick_x = eco_rect.x + int(eco_rect.width * 0.30)
        pygame.draw.line(self.screen, blend(PAPER, INK, 0.35),
                         (tick_x, eco_rect.y - 3), (tick_x, eco_rect.bottom + 3), 1)

        # ---- 墨池（右） ----
        ink_rect = pygame.Rect(SCREEN_WIDTH - 56 - 300, 62, 300, 7)
        pygame.draw.rect(self.screen, blend(PAPER, INK, 0.20), ink_rect, 1)
        ink_ratio = clamp(self.ink / max(1.0, self.param("ink.max", INK_MAX)), 0.0, 1.0)
        pygame.draw.rect(self.screen, INK,
                         pygame.Rect(ink_rect.x + 1, ink_rect.y + 1,
                                     int((ink_rect.width - 2) * ink_ratio), ink_rect.height - 2))
        self.fonts.draw(self.screen, "墨池", (SCREEN_WIDTH - 56, 38), 14,
                        blend(PAPER, INK, 0.7), anchor="topright")
        self.fonts.draw(self.screen, f"{int(round(self.ink))}", (SCREEN_WIDTH - 366, 38), 14,
                        blend(PAPER, INK, 0.5))

        # ---- 中央时间与得分 ----
        remaining = max(0.0, self.param("game.time", ROUND_TIME) - self.play_time)
        self.fonts.draw(self.screen, self._format_clock(remaining),
                        (SCREEN_WIDTH / 2, 40), 30, INK, anchor="midtop")
        score_target = int(self.param("game.score.target", WIN_SCORE))
        self.fonts.draw(self.screen, f"得分 {self.score} / {score_target}",
                        (SCREEN_WIDTH / 2, 78), 14, blend(PAPER, INK, 0.65), anchor="midtop")

        # ---- 底部笔栏 ----
        self._draw_brush_bar()

        # ---- 右上角的小统计 ----
        self.fonts.draw(self.screen,
                        f"墨灵 {len(self.imps)}/{int(self.param('spirit.max', IMP_LIMIT))} · 墨蚀 {len(self.erosions)}",
                        (SCREEN_WIDTH - 56, SCREEN_HEIGHT - 108), 12,
                        blend(PAPER, INK, 0.45), anchor="topright")
        # ---- 右下角极淡的版本号（印章式） ----
        self.fonts.draw(self.screen, f"墨生 v{VERSION}", (SCREEN_WIDTH - 28, SCREEN_HEIGHT - 22),
                        12, blend(PAPER, INK, 0.22), anchor="bottomright")

    def _draw_brush_bar(self) -> None:
        """左下角的三支笔图标。"""
        sub_titles = ("画线成灵", "画线挡墨", "点击引灵")
        for index, rect in enumerate(self.brush_rects):
            available = self._brush_available(index)
            active = self.brush == index
            color = INK if available else blend(PAPER, INK, 0.32)
            if active:
                pygame.draw.line(self.screen, INK,
                                 (rect.x + 8, rect.bottom - 3), (rect.right - 8, rect.bottom - 3), 2)
            pygame.draw.circle(self.screen, color, (rect.x + 16, rect.y + 26), 11, 1)
            self.fonts.draw(self.screen, BRUSH_KEYS[index], (rect.x + 16, rect.y + 26), 13,
                            color, anchor="center")
            self.fonts.draw(self.screen, BRUSH_NAMES[index], (rect.x + 34, rect.y + 18), 17,
                            color, anchor="midleft")
            self.fonts.draw(self.screen, sub_titles[index], (rect.x + 34, rect.y + 38), 11,
                            blend(PAPER, color, 0.7), anchor="midleft")

    def _brush_available(self, brush: int) -> bool:
        """判断当前墨量/数量下这支笔是否还能用（用于图标变暗）。

        :param brush: 画笔编号
        :type brush: int
        :return: 是否可用
        :rtype: bool
        """
        if brush == BRUSH_IMP:
            return (len(self.imps) < int(self.param("spirit.max", IMP_LIMIT))
                    and self.ink >= self.param("ink.spirit.cost", IMP_COST_BASE))
        if brush == BRUSH_BARRIER:
            return self.ink > 1.0
        return self.ink >= self.param("ink.decoy.cost", BAIT_COST)

    # ------------------------------------------------------------------ #
    # 绘制：标题
    # ------------------------------------------------------------------ #
    def _draw_title(self) -> None:
        """标题画面：大字、题句与一句开始提示。"""
        center_x = SCREEN_WIDTH / 2

        # ---- 右侧一团慢慢呼吸的墨，算是「墨灵」的预告 ----
        phase = self.title_age * 0.9
        base_x = center_x + 330
        base_y = SCREEN_HEIGHT / 2 - 40
        for index in range(5):
            angle = phase + index * 0.9
            x = base_x + math.cos(angle) * (14 + index * 5)
            y = base_y + math.sin(angle * 1.3) * (10 + index * 6)
            self.art.draw_blob(self.screen, (x, y), 26 - index * 3, INK,
                               alpha=40 + index * 12, irregular=0.2)
        self.art.draw_blob(self.screen, (base_x + 74, base_y - 34), 26.0, VERMILION,
                           alpha=24, irregular=0.0)

        # ---- 标题 ----
        self.fonts.draw(self.screen, "墨 生", (center_x, SCREEN_HEIGHT / 2 - 96), 104,
                        INK, anchor="center", bold=True)
        self.fonts.draw(self.screen, "InkElf", (center_x, SCREEN_HEIGHT / 2 + 4), 20,
                        blend(PAPER, INK, 0.55), anchor="center")
        self.fonts.draw(self.screen, "画一笔，造一只墨灵。", (center_x, SCREEN_HEIGHT / 2 + 56), 24,
                        blend(PAPER, INK, 0.85), anchor="center")

        # ---- 开始按钮 ----
        self.start_button = pygame.Rect(int(center_x - 100), int(SCREEN_HEIGHT / 2 + 96), 200, 46)
        self._draw_button(self.start_button, "开 始")

        # ---- 空白宣纸上，一粒朱红光点慢慢浮现 ----
        emerge = clamp(self.title_age / 6.0, 0.0, 1.0)
        mote_x = center_x + 300
        mote_y = SCREEN_HEIGHT / 2 + 150
        breathe = 0.8 + 0.2 * math.sin(self.title_age * 1.6)
        if emerge > 0.01:
            self.art.draw_blob(self.screen, (mote_x, mote_y), 16.0 * emerge, VERMILION,
                               alpha=int(40 * emerge), irregular=0.0)
            pygame.draw.circle(self.screen, blend(PAPER, VERMILION, 0.82 * emerge),
                               (int(mote_x), int(mote_y)), max(1, int(3.6 * emerge * breathe)))

        # ---- 提示：窗口可以自由拖动大小（轻微呼吸） ----
        pulse = 0.55 + 0.45 * math.sin(self.title_age * 2.2)
        self.fonts.draw(self.screen, "拖动窗口边缘可调整大小 · 最大化即全屏",
                        (center_x, SCREEN_HEIGHT / 2 + 172), 15,
                        INK, anchor="center", alpha=int(70 + 110 * pulse))
        controls = "1 / 2 / 3 切换画笔    ·    右键取消这一笔    ·    窗口可自由缩放    ·    ESC 退出"
        if self.dev.enabled:
            controls = "1 / 2 / 3 切换画笔    ·    右键取消这一笔    ·    / 调试指令    ·    ESC 退出"
        self.fonts.draw(self.screen, controls,
                        (center_x, SCREEN_HEIGHT - 74), 13,
                        blend(PAPER, INK, 0.45), anchor="center")
        self.fonts.draw(self.screen, f"墨生 v{VERSION}", (SCREEN_WIDTH - 28, SCREEN_HEIGHT - 22), 12,
                        blend(PAPER, INK, 0.22), anchor="bottomright")

    # ------------------------------------------------------------------ #
    # 绘制：结算
    # ------------------------------------------------------------------ #
    def _draw_result(self) -> None:
        """结算页：题字、数据、生态图与两个按钮。"""
        self.result_buttons = {}

        # ---- 左侧题字与数据 ----
        self.fonts.draw(self.screen, self.result_title, (94, 72), 54, INK, bold=True)
        self.fonts.draw(self.screen, self.result_reason, (96, 146), 15,
                        blend(PAPER, VERMILION, 0.85))
        pygame.draw.line(self.screen, blend(PAPER, INK, 0.30), (96, 178), (286, 178), 1)

        stats = [
            ("得分", f"{self.score} / {int(self.param('game.score.target', WIN_SCORE))}"),
            ("存活", self._format_clock(min(self.play_time, self.param("game.time", ROUND_TIME)))),
            ("造灵", f"{int(self.stats['imps'])} 只"),
            ("光点", f"{int(self.stats['motes'])} 粒"),
            ("屏障", f"{int(self.stats['barrier_len'])} px"),
            ("诱饵", f"{int(self.stats['baits'])} 颗"),
        ]
        for index, (label, value) in enumerate(stats):
            y = 202 + index * 30
            self.fonts.draw(self.screen, label, (96, y), 14, blend(PAPER, INK, 0.55))
            self.fonts.draw(self.screen, value, (156, y), 15, INK)

        # ---- 中央生态图 ----
        if self.result_map is not None:
            self.screen.blit(self.result_map, (330, 150))
            pygame.draw.rect(self.screen, blend(PAPER, INK, 0.25),
                             pygame.Rect(330, 150, 720, 400), 1)
            self.fonts.draw(self.screen, "本局生态图", (330, 122), 13,
                            blend(PAPER, INK, 0.5))

        # ---- 按钮 ----
        restart_rect = pygame.Rect(SCREEN_WIDTH // 2 - 230, 596, 210, 46)
        export_rect = pygame.Rect(SCREEN_WIDTH // 2 + 20, 596, 210, 46)
        self.result_buttons["restart"] = restart_rect
        self.result_buttons["export"] = export_rect
        self._draw_button(restart_rect, "再开一局（空格）")
        self._draw_button(export_rect, "下载分享图（S）")

        if self.result_message:
            self.fonts.draw(self.screen, self.result_message,
                            (SCREEN_WIDTH / 2, 662), 14, VERMILION, anchor="midtop")

    def _draw_button(self, rect: pygame.Rect, label: str) -> None:
        """画一个细线水墨按钮（悬停时反白）。

        :param rect: 按钮矩形
        :type rect: pygame.Rect
        :param label: 按钮文字
        :type label: str
        """
        hovered = rect.collidepoint(self.cursor)
        if hovered:
            pygame.draw.rect(self.screen, blend(PAPER, INK, 0.88), rect, border_radius=2)
            text_color = PAPER
        else:
            pygame.draw.rect(self.screen, blend(PAPER, INK, 0.45), rect, 1, border_radius=2)
            text_color = INK
        self.fonts.draw(self.screen, label, rect.center, 16, text_color, anchor="center")

    # ------------------------------------------------------------------ #
    # 绘制：光标与格式
    # ------------------------------------------------------------------ #
    def _draw_cursor(self) -> None:
        """画一个与画笔对应的小光标（系统光标已隐藏）。"""
        x, y = int(self.cursor[0]), int(self.cursor[1])
        ring = blend(PAPER, INK, 0.55)
        if self.state == STATE_PLAYING and self.brush == BRUSH_BAIT:
            size = 6
            pygame.draw.polygon(self.screen, INK,
                                [(x, y - size), (x + size, y), (x, y + size), (x - size, y)])
            pygame.draw.polygon(self.screen, ring,
                                [(x, y - size - 4), (x + size + 4, y), (x, y + size + 4),
                                 (x - size - 4, y)], 1)
        else:
            pygame.draw.circle(self.screen, ring, (x, y), 7, 1)
            pygame.draw.circle(self.screen, INK, (x, y), 2)

    @staticmethod
    def _format_clock(seconds: float) -> str:
        """把秒数格式化成 ``mm:ss``。

        :param seconds: 秒数
        :type seconds: float
        :return: 形如 ``02:35`` 的字符串
        :rtype: str
        """
        total = int(max(0.0, seconds))
        return f"{total // 60:02d}:{total % 60:02d}"

