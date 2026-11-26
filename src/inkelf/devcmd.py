"""调试指令系统（Dev Console）。

实现 ``command.md`` 里定义的 ``/`` 控制台：一行命令输入框、Tab 补全、
↑/↓ 历史、参数热改、实体生成与清除、时间/胜负控制、调试叠加层，以及
动作栏 / 聊天栏 / 标题 / 浮动提示四种输出通道。

模块只依赖 :mod:`inkelf.config`、:mod:`inkelf.entities`、:mod:`inkelf.utils`，
通过构造时传入的 ``game`` 对象访问游戏状态，因此不会与 ``game.py`` 形成
循环导入。

用法::

    game = Game(dev=True)          # 由 main.py 的 --dev 打开
    # 游戏中按 / 打开控制台

命令与参数的完整说明见仓库根目录的 ``command.md``。
"""

from __future__ import annotations

import difflib
import math
import random
import sys
import threading
import time
from typing import Any, Callable, Dict, List, Optional, Sequence, Tuple

import pygame

from . import config as C
from .entities import (
    Bait,
    Barrier,
    FloatingGlyph,
    IMP_STATE_CONFUSED,
    IMP_STATE_EXHAUSTED,
    IMP_STATE_FLEE,
    IMP_STATE_PATROL,
    IMP_STATE_SEEK,
    IMP_STATE_WANDER,
    InkErosion,
    InkImp,
    LightMote,
    Particle,
)
from .utils import blend, clamp, polyline_length

# ====================================================================== #
# 常量
# ====================================================================== #
#: 权限：0 关闭、1 只读、2 全部
DEV_LEVEL_OFF = 0
DEV_LEVEL_READ = 1
DEV_LEVEL_FULL = 2

#: 输入框最多允许的字符数
MAX_INPUT_LENGTH = 256

#: 历史与聊天栏的容量
HISTORY_LIMIT = 50
CHAT_LIMIT = 15
#: 关闭调试模块时，左侧信息淡出的时长（秒）
CHAT_FADE_TIME = 0.6

#: 控制台打开时，游戏逻辑时间缩放到原来的 10%
CONSOLE_TIME_SCALE = 0.10

#: 调试叠加层 flag（位掩码）
DEBUG_HITBOX = 1 << 0
DEBUG_AI = 1 << 1
DEBUG_BARRIER = 1 << 2
DEBUG_REBOUND = 1 << 3
DEBUG_INK = 1 << 4
DEBUG_ECO = 1 << 5
DEBUG_ENTITY = 1 << 6

DEBUG_FLAGS: Dict[str, int] = {
    "hitbox": DEBUG_HITBOX,
    "ai": DEBUG_AI,
    "barrier": DEBUG_BARRIER,
    "rebound": DEBUG_REBOUND,
    "ink": DEBUG_INK,
    "eco": DEBUG_ECO,
    "entity": DEBUG_ENTITY,
}

#: 四种墨灵的中文笔势，对应命令里的英文别名
SPIRIT_KINDS: Dict[str, str] = {
    "wanderer": C.STROKE_WANDER,
    "orbit": C.STROKE_LOOP,
    "dew": C.STROKE_DEW,
    "thorn": C.STROKE_THORN,
}

SPIRIT_KIND_ALIASES: Dict[str, str] = {
    C.STROKE_WANDER: "游灵",
    C.STROKE_LOOP: "环灵",
    C.STROKE_DEW: "露灵",
    C.STROKE_THORN: "棘灵",
}

#: 音效名（与 SoundBank 的变体池一致）
SOUND_NAMES: Tuple[str, ...] = (
    "swish", "swish_dry", "born", "eat", "crack", "erosion",
    "bait", "click", "swallow", "merge", "event", "win", "lose", "heart",
)

#: 粒子颜色别名
PARTICLE_COLORS: Dict[str, Tuple[int, int, int]] = {
    "ink": C.INK,
    "vermilion": C.VERMILION,
    "erosion": C.EROSION_COLOR,
}


# ====================================================================== #
# 小型数据结构
# ====================================================================== #
class CommandError(Exception):
    """命令执行失败时抛出；由控制台统一转成动作栏里的一条朱红提示。"""


class ParamSpec:
    """一个可热改参数的定义。

    :ivar key: 参数名（如 ``ink.max``）
    :ivar kind: 类型：``float`` / ``int`` / ``bool`` / ``text``
    :ivar default: 默认值
    :ivar minimum: 允许的最小值（``None`` 表示不限）
    :ivar maximum: 允许的最大值（``None`` 表示不限）
    :ivar summary: 一行说明
    :ivar spawn_only: 是否只对之后生成的实体生效
    """

    __slots__ = ("key", "kind", "default", "minimum", "maximum", "summary", "spawn_only")

    def __init__(self, key: str, kind: str, default: Any,
                 minimum: Optional[float] = None,
                 maximum: Optional[float] = None,
                 summary: str = "",
                 spawn_only: bool = False) -> None:
        self.key = key
        self.kind = kind
        self.default = default
        self.minimum = minimum
        self.maximum = maximum
        self.summary = summary
        self.spawn_only = spawn_only

    def describe(self) -> str:
        """给提示行用的一行描述：类型 / 范围 / 默认值。"""
        text = self.summary
        if self.minimum is not None and self.maximum is not None:
            text += f"（{self.minimum}..{self.maximum}"
            if self.default not in (None, ""):
                text += f"，默认 {self.default}"
            text += "）"
        else:
            text += f"（默认 {self.default}）"
        return text


class Token:
    """分词结果：保留「是否带引号」，供 ``/say`` 这类文本参数使用。"""

    __slots__ = ("value", "quoted")

    def __init__(self, value: str, quoted: bool = False) -> None:
        self.value = value
        self.quoted = quoted

    def __repr__(self) -> str:  # pragma: no cover - 调试用
        return f"Token({self.value!r}, quoted={self.quoted})"


class Command:
    """一条命令的注册信息。

    :ivar name: 命令名（不带 ``/``）
    :ivar usage: 用法字符串
    :ivar summary: 一行说明
    :ivar level: 需要的权限等级
    :ivar handler: 处理函数的属性名
    """

    __slots__ = ("name", "usage", "summary", "level", "handler")

    def __init__(self, name: str, usage: str, summary: str, level: int, handler: str) -> None:
        self.name = name
        self.usage = usage
        self.summary = summary
        self.level = level
        self.handler = handler


# ====================================================================== #
# 控制台
# ====================================================================== #
class DevConsole:
    """``/`` 调试控制台：输入、解析、执行、补全与绘制。

    游戏主循环每帧把事件交给 :meth:`handle_event`，并在绘制完世界之后调用
    :meth:`draw`；逻辑时间由 :meth:`logic_scale` 缩放。

    :param game: 游戏主体（``Game``）；只通过公开属性/方法访问
    :param enabled: 是否启用（``--dev`` 时为 ``True``）
    """

    def __init__(self, game: Any, enabled: bool = False) -> None:
        self.game = game
        #: 控制台是否启用；关闭时 ``/`` 无反应
        self.enabled: bool = bool(enabled)
        #: 当前权限等级：启用即 2
        self.level: int = DEV_LEVEL_FULL if enabled else DEV_LEVEL_OFF

        # ---- 参数表 ----
        self.specs: List[ParamSpec] = []
        self.spec_map: Dict[str, ParamSpec] = {}
        self.params: Dict[str, Any] = {}
        self._build_specs()

        # ---- 命令表 ----
        self.commands: Dict[str, Command] = {}
        self._build_commands()

        # ---- 输入状态 ----
        self.open: bool = False
        self.input_text: str = ""
        self.input_cursor: int = 0
        self.history: List[str] = []
        self.history_pos: int = 0
        self.blink: float = 0.0
        self.error_flash: float = 0.0

        # ---- 补全状态 ----
        self._tab_base: Optional[str] = None
        self._tab_start: int = 0
        self._tab_candidates: List[str] = []
        self._tab_index: int = -1

        # ---- 运行开关 ----
        self.paused: bool = False
        self.frozen: bool = False
        self.time_speed: float = 1.0
        self.speed_scale: float = 1.0
        self.show_fps: bool = False

        # ---- 调试叠加层 ----
        self.debug_flags: int = 0

        # ---- 输出通道 ----
        self.chat_lines: List[Dict[str, Any]] = []
        #: 左侧调试信息整体的淡入淡出系数（0=完全不可见，1=完全显示）
        self.chat_fade: float = 1.0 if (self.enabled and self.level > DEV_LEVEL_OFF) else 0.0
        self.action_text: str = ""
        self.action_color: Tuple[int, int, int] = C.INK
        self.action_timer: float = 0.0
        self.toasts: List[Dict[str, Any]] = []
        self.title_text: str = ""
        self.subtitle_text: str = ""
        self.title_timer: float = 0.0

        # ---- 帧率统计 ----
        self._fps_samples: List[float] = []
        self._last_dt: float = 1.0 / C.FPS

        #: 开发期日志（写不进工作区时静默跳过）
        self.log_path = C.ROOT_DIR / "dev_commands.log"

        # ---- 终端（标准输入/输出）控制台 ----
        #: 是否把命令结果同时打印到终端（``--console`` 打开）
        self.terminal: bool = False
        self._terminal_lines: List[str] = []
        self._terminal_lock = threading.Lock()
        self._terminal_thread: Optional[threading.Thread] = None

    # ------------------------------------------------------------------ #
    # 参数表
    # ------------------------------------------------------------------ #
    def _build_specs(self) -> None:
        """登记全部可热改的参数（默认值来自 ``config.py``）。"""
        def add(key: str, kind: str, default: Any, minimum: Optional[float],
                maximum: Optional[float], summary: str, spawn_only: bool = False) -> None:
            spec = ParamSpec(key, kind, default, minimum, maximum, summary, spawn_only)
            self.specs.append(spec)
            self.spec_map[key] = spec
            self.params[key] = spec.default

        add("ink.max", "float", C.INK_MAX, 10, 999, "墨池上限")
        add("ink.start", "float", C.INK_START, 0, 999, "开局墨量")
        add("ink.regen", "float", C.INK_REGEN, 0, 100, "每秒回墨")
        add("ink.spirit.cost", "float", C.IMP_COST_BASE, 0, 100, "生灵笔基础耗墨")
        add("ink.barrier.cost", "float", C.BARRIER_COST_PER_PX, 0, 1, "屏障每像素耗墨")
        add("ink.barrier.closed.extra", "float", 6.0, 0, 100, "画成闭合圈的额外耗墨")
        add("ink.decoy.cost", "float", C.BAIT_COST, 0, 100, "诱饵耗墨")
        add("eco.max", "float", C.ECO_MAX, 10, 999, "生态上限")
        add("eco.start", "float", C.ECO_MAX, 0, 999, "开局生态")
        add("eco.decay", "float", C.ECO_DECAY, 0, 20, "每秒生态流失")
        add("eco.orb.gain", "float", C.MOTE_ECO, 0, 50, "每粒光点回复生态")
        add("eco.spirit.loss", "float", C.EROSION_ECO_PENALTY, 0, 50, "墨灵被吞扣生态")
        add("game.time", "float", C.ROUND_TIME, 10, 3600, "一局总时长（秒）")
        add("game.score.target", "int", C.WIN_SCORE, 10, 9999, "胜利目标分")
        add("game.time.scale", "float", 1.0, 0.1, 5.0, "逻辑时间倍率")
        add("spirit.max", "int", C.IMP_LIMIT, 1, 64, "墨灵数量上限")
        add("spirit.radius.min", "float", 7.0, 2, 40, "墨灵最小半径", spawn_only=True)
        add("spirit.radius.max", "float", 18.0, 2, 60, "墨灵最大半径", spawn_only=True)
        add("spirit.speed.base", "float", 120.0, 10, 600, "墨灵基础速度系数基准", spawn_only=True)
        add("spirit.sense.base", "float", 240.0, 10, 900, "墨灵感知系数基准", spawn_only=True)
        add("spirit.ink.drain", "float", 0.0, 0, 100, "墨灵每秒耗墨（0=自动）", spawn_only=True)
        add("spirit.life.base", "float", 0.0, 0, 600, "墨灵固定寿命（0=自动）", spawn_only=True)
        add("spirit.particle", "int", 1, 0, 1, "墨灵吃光是否爆粒子")
        add("orb.max", "int", C.MOTE_LIMIT, 1, 64, "光点上限")
        add("orb.interval", "float", C.MOTE_SPAWN_INTERVAL, 0.1, 30, "光点补充间隔")
        add("orb.ttl", "float", C.MOTE_LIFETIME, 1, 120, "光点存在时间", spawn_only=True)
        add("orb.radius", "float", 4.4, 1, 30, "光点半径", spawn_only=True)
        add("orb.score", "int", C.MOTE_SCORE, 0, 999, "每粒光点得分")
        add("orb.ink.gain", "float", C.MOTE_IMP_INK, 0, 100, "墨灵吃光回墨")
        add("corrosion.max", "int", C.EROSION_LIMIT, 0, 64, "墨蚀数量上限")
        add("corrosion.interval", "float", C.EROSION_SPAWN_INTERVAL, 0.2, 30, "墨蚀增援间隔")
        add("corrosion.speed", "float", 0.0, 0, 200, "墨蚀固定速度（0=自动）", spawn_only=True)
        add("corrosion.radius.min", "float", 24.0, 8, 100, "墨蚀最小半径")
        add("corrosion.radius.max", "float", 50.0, 8, 120, "墨蚀最大半径")
        add("corrosion.drop.ratio", "float", C.EROSION_DRIP_CHANCE, 0, 1, "滴蚀出现概率")
        add("barrier.ttl", "float", C.BARRIER_LIFETIME, 1, 60, "屏障存在时间", spawn_only=True)
        add("barrier.open.hits", "int", C.BARRIER_OPEN_BREAK_CONTACTS, 1, 20, "开放屏障接触几次碎裂")
        add("barrier.open.cooldown", "float", C.BARRIER_BOUNCE_COOLDOWN, 0, 3, "反弹冷却")
        add("barrier.closed.hp", "float", C.BARRIER_CLOSED_HP, 1, 999, "闭合屏障血量", spawn_only=True)
        add("barrier.closed.drain", "float", C.BARRIER_CLOSED_DRAIN, 0, 50, "圈内每团墨蚀每秒磨血")
        add("barrier.closed.slow", "float", C.BARRIER_CLOSED_SLOW, 0.05, 1, "圈内墨蚀减速系数")
        add("bounce.count", "int", C.EROSION_BOUNCE_LIMIT, 1, 20, "墨蚀被弹几次消散")
        add("decoy.ttl", "float", C.BAIT_LIFETIME, 0.5, 60, "诱饵存在时间")
        add("decoy.radius", "float", C.BAIT_RADIUS, 20, 600, "诱饵吸引半径")
        add("event.time", "float", 0.0, 0, 180, "纸面事件触发时间（0=随机 45..60）")
        add("event.duration", "float", 0.0, 0, 120, "纸面事件持续时间（0=随机 10..15）")
        add("event.enabled", "int", 1, 0, 1, "是否启用纸面事件")
        add("merge.chance", "float", C.MERGE_CHANCE_PER_SEC, 0, 10, "每秒合墨概率")
        add("merge.enabled", "int", 1, 0, 1, "是否允许合墨")

    def _build_commands(self) -> None:
        """登记全部命令（名称 / 用法 / 说明 / 权限 / 处理函数）。"""
        table = [
            ("help", "help [命令]", "查看命令帮助", 1, "cmd_help"),
            ("commands", "commands", "列出全部命令", 1, "cmd_commands"),
            ("keys", "keys [前缀]", "列出参数键", 1, "cmd_keys"),
            ("devmode", "devmode on|off", "打开/关闭调试模式", 2, "cmd_devmode"),
            ("echo", "echo <文本>", "回显一段文本", 1, "cmd_echo"),
            ("clear", "clear", "清空输出", 2, "cmd_clear"),
            ("history", "history", "查看命令历史", 1, "cmd_history"),
            ("set", "set <参数> <值>", "热改一个参数", 2, "cmd_set"),
            ("get", "get <参数>", "查看一个参数", 1, "cmd_get"),
            ("spawn", "spawn spirit|orb|corrosion|decoy [数量] [位置]", "生成实体", 2, "cmd_spawn"),
            ("kill", "kill <选择器>", "移除一组实体", 2, "cmd_kill"),
            ("killall", "killall", "移除全部可活动实体", 2, "cmd_killall"),
            ("freeze", "freeze", "冻结/解冻所有实体", 2, "cmd_freeze"),
            ("time", "time set|add|pause|resume <时间>", "修改剩余时间", 2, "cmd_time"),
            ("score", "score set|add <值>", "修改得分", 2, "cmd_score"),
            ("ink", "ink set|add <值>", "修改墨量", 2, "cmd_ink"),
            ("eco", "eco set|add <值>", "修改生态", 2, "cmd_eco"),
            ("win", "win", "直接判定胜利", 2, "cmd_win"),
            ("lose", "lose", "直接判定失败", 2, "cmd_lose"),
            ("restart", "restart [hard]", "重开一局；hard 同时重置参数", 2, "cmd_restart"),
            ("pause", "pause", "暂停逻辑时间", 2, "cmd_pause"),
            ("resume", "resume", "恢复逻辑时间", 2, "cmd_resume"),
            ("speed", "speed <倍率>", "设置逻辑时间倍率", 2, "cmd_speed"),
            ("barrier", "barrier open|closed|clear [位置]", "生成/清除屏障", 2, "cmd_barrier"),
            ("event", "event trigger|list|clear|enabled ...", "纸面事件控制", 2, "cmd_event"),
            ("debug", "debug on|off|show|hide|list [flag...]", "调试叠加层", 1, "cmd_debug"),
            ("fps", "fps", "显示/隐藏帧率", 1, "cmd_fps"),
            ("particle", "particle <类型> [数量] [位置]", "生成粒子", 2, "cmd_particle"),
            ("sound", "sound <名称> [音量]", "播放音效", 2, "cmd_sound"),
            ("say", "say <文本>", "聊天栏输出", 2, "cmd_say"),
            ("title", "title <文本>", "屏幕中央标题", 2, "cmd_title"),
            ("subtitle", "subtitle <文本>", "标题下方副标题", 2, "cmd_subtitle"),
            ("actionbar", "actionbar <文本>", "动作栏提示", 2, "cmd_actionbar"),
            ("toast", "toast <文本>", "右上角浮动提示", 2, "cmd_toast"),
        ]
        for name, usage, summary, level, handler in table:
            self.commands[name] = Command(name, usage, summary, level, handler)

    # ------------------------------------------------------------------ #
    # 对外接口
    # ------------------------------------------------------------------ #
    def param(self, key: str, default: float) -> float:
        """取得一个参数当前值（供 ``game.py`` 调用）。

        :param key: 参数名
        :type key: str
        :param default: 参数表里没有时的回退值
        :type default: float
        :return: 当前值
        :rtype: float
        """
        value = self.params.get(key, default)
        if value is None:
            return default
        try:
            return float(value)
        except (TypeError, ValueError):
            return default

    def logic_scale(self) -> float:
        """本帧逻辑时间相对真实时间的倍率。

        暂停时为 0，控制台打开时为 10%，其余情况为 1，
        再乘上 ``/speed`` 与 ``game.time.scale`` 参数。
        """
        if self.paused:
            return 0.0
        scale = CONSOLE_TIME_SCALE if self.open else 1.0
        scale *= self.time_speed
        scale *= float(self.params.get("game.time.scale", 1.0) or 1.0)
        return max(0.0, scale)

    # ------------------------------------------------------------------ #
    # 终端控制台（标准输入 / 输出）
    # ------------------------------------------------------------------ #
    def attach_terminal(self) -> None:
        """连接终端控制台：后台读取 stdin，每行作为一条命令执行。

        命令在游戏线程（:meth:`update`）里真正执行，读取线程只负责把
        整行放进队列，因此不会和 pygame 的绘制/更新并发冲突。
        结果会同时打印到 stdout，并在 ``dev_commands.log`` 里留一份。
        """
        if self._terminal_thread is not None:
            return
        self.terminal = True
        thread = threading.Thread(
            target=self._terminal_reader, name="inkelf-terminal", daemon=True
        )
        self._terminal_thread = thread
        thread.start()
        self.chat("终端控制台已连接：直接输入命令（可省略 /），结果会打印在这里。")
        self.chat("先点游戏窗口里的「开始」进入对局，命令才会作用在对局上。")

    def _terminal_reader(self) -> None:
        """后台线程：逐行读取标准输入。"""
        try:
            while True:
                line = sys.stdin.readline()
                if line == "":
                    break
                with self._terminal_lock:
                    self._terminal_lines.append(line.rstrip("\n"))
        except (ValueError, OSError):  # pragma: no cover - 无标准输入
            pass

    def _drain_terminal(self) -> None:
        """在游戏线程里取出终端输入，逐条执行。"""
        with self._terminal_lock:
            lines = self._terminal_lines
            self._terminal_lines = []
        for line in lines:
            # 有些编辑器/重定向文件会在行首留下 BOM 或零宽字符，先清掉再解析
            text = line.strip().lstrip("\ufeff\u200b").strip()
            if not text:
                continue
            if text.startswith("/"):
                text = text[1:].strip()
            if not text:
                continue
            self._terminal_print(f"[inkelf] > {text}")
            self._execute(text, from_terminal=True)
            self._print_status()

    def _terminal_print(self, text: str) -> None:
        """打印到终端；控制台编码不支持中文时退化为 ASCII，避免拖垮主循环。"""
        try:
            print(text, flush=True)
        except UnicodeEncodeError:
            try:
                print(text.encode("ascii", "replace").decode("ascii"), flush=True)
            except OSError:  # pragma: no cover - 输出被关闭
                pass
        except OSError:  # pragma: no cover - 输出被关闭
            pass

    def _print_status(self) -> None:
        """把一行紧凑状态打印到终端，方便边改参数边看变化。"""
        game = self.game
        self._terminal_print(
            f"[state] t={game.play_time:6.1f}s ink={game.ink:5.1f} eco={game.eco:5.1f} "
            f"score={game.score:3d} 灵={len(game.imps)} 光={len(game.motes)} "
            f"蚀={len(game.erosions)} 屏={len(game.barriers)} 饵={len(game.baits)}"
        )

    def open_console(self) -> None:
        """打开输入框（游戏逻辑随之减速）。"""
        if not self.enabled or self.open:
            return
        self.open = True
        self.input_text = ""
        self.input_cursor = 0
        self.blink = 0.0
        self._reset_tab()
        # 如果正画到一半，先把这一笔撤掉，免得关掉控制台后接到旧笔迹上
        if getattr(self.game, "stroke_points", None):
            self.game.stroke_points = []
            self.game.mouse_down = False
            self.game.sound.stop_swish()
        try:
            pygame.key.start_text_input()
        except (AttributeError, pygame.error):  # pragma: no cover - 老版本 pygame
            pass

    def close_console(self) -> None:
        """关闭输入框，恢复正常时间流速。"""
        if not self.open:
            return
        self.open = False
        self.input_text = ""
        self.input_cursor = 0
        self._reset_tab()
        try:
            pygame.key.stop_text_input()
        except (AttributeError, pygame.error):  # pragma: no cover
            pass

    # ------------------------------------------------------------------ #
    # 输入
    # ------------------------------------------------------------------ #
    def handle_event(self, event: pygame.event.Event) -> bool:
        """处理一条 pygame 事件。

        :param event: 事件对象
        :type event: pygame.event.Event
        :return: 是否已被控制台消费（``True`` 时游戏不再处理）
        :rtype: bool
        """
        if self.open:
            if event.type == pygame.KEYDOWN:
                self._handle_key(event)
                return True
            if event.type == pygame.TEXTINPUT:
                self._insert(event.text)
                return True
            if event.type in (pygame.MOUSEMOTION, pygame.MOUSEBUTTONDOWN, pygame.MOUSEBUTTONUP):
                # 输入期间鼠标事件一律吞掉，避免误落笔
                return True
            return False

        if not self.enabled:
            return False
        # 兼容不同键盘布局 / 输入法：主键盘斜杠、小键盘除号、全角斜杠与 unicode "/"
        if event.type == pygame.KEYDOWN and (
            event.key in (pygame.K_SLASH, pygame.K_KP_DIVIDE)
            or getattr(event, "unicode", "") in ("/", "／")
        ):
            self.open_console()
            return True
        return False

    def _handle_key(self, event: pygame.event.Event) -> None:
        """输入框打开时的按键处理。"""
        key = event.key
        if key == pygame.K_ESCAPE:
            self.close_console()
            return
        if key in (pygame.K_RETURN, pygame.K_KP_ENTER):
            self._submit()
            return
        if key == pygame.K_TAB:
            shift = bool(event.mod & pygame.KMOD_SHIFT)
            self.complete(back=shift)
            return
        if key == pygame.K_BACKSPACE:
            if self.input_cursor > 0:
                self.input_text = (self.input_text[:self.input_cursor - 1]
                                   + self.input_text[self.input_cursor:])
                self.input_cursor -= 1
                self._reset_tab()
            return
        if key == pygame.K_DELETE:
            if self.input_cursor < len(self.input_text):
                self.input_text = (self.input_text[:self.input_cursor]
                                   + self.input_text[self.input_cursor + 1:])
                self._reset_tab()
            return
        if key == pygame.K_LEFT:
            self.input_cursor = max(0, self.input_cursor - 1)
            return
        if key == pygame.K_RIGHT:
            self.input_cursor = min(len(self.input_text), self.input_cursor + 1)
            return
        if key == pygame.K_HOME:
            self.input_cursor = 0
            return
        if key == pygame.K_END:
            self.input_cursor = len(self.input_text)
            return
        if key == pygame.K_UP:
            self._history_move(-1)
            return
        if key == pygame.K_DOWN:
            self._history_move(1)
            return
        if event.mod & pygame.KMOD_CTRL:
            if key == pygame.K_l:
                self.input_text = ""
                self.input_cursor = 0
                self._reset_tab()
                return
            if key == pygame.K_v:
                self._paste()
                return

    def _insert(self, text: str) -> None:
        """把一段文本插入光标处。"""
        if not text:
            return
        text = text.replace("\r", " ").replace("\n", " ")
        room = MAX_INPUT_LENGTH - len(self.input_text)
        if room <= 0:
            return
        text = text[:room]
        self.input_text = (self.input_text[:self.input_cursor]
                           + text + self.input_text[self.input_cursor:])
        self.input_cursor += len(text)
        self._reset_tab()

    def _paste(self) -> None:
        """从剪贴板粘贴（不可用时静默忽略）。"""
        try:
            data = pygame.scrap.get(pygame.SCRAP_TEXT)
        except (pygame.error, AttributeError):  # pragma: no cover - 无剪贴板
            return
        if not data:
            return
        self._insert(data.decode("utf-8", "replace").replace("\x00", ""))

    def _history_move(self, direction: int) -> None:
        """上下键翻阅历史命令。"""
        if not self.history:
            return
        self.history_pos = int(clamp(self.history_pos + direction, 0, len(self.history)))
        if self.history_pos >= len(self.history):
            self.input_text = ""
        else:
            self.input_text = self.history[self.history_pos]
        self.input_cursor = len(self.input_text)
        self._reset_tab()

    # ------------------------------------------------------------------ #
    # 执行
    # ------------------------------------------------------------------ #
    def _submit(self) -> None:
        """提交输入框内容。"""
        text = self.input_text.strip()
        if not text:
            self.close_console()
            return
        self.input_text = ""
        self.input_cursor = 0
        self._reset_tab()
        self._execute(text)

    def _execute(self, text: str, from_terminal: bool = False) -> None:
        """执行一条命令（输入框与终端控制台共用同一条路径）。

        :param text: 命令文本，可带前导 ``/``
        :type text: str
        :param from_terminal: 是否来自终端（终端里不回显输入框，只打印状态）
        :type from_terminal: bool
        """
        text = text.strip()
        if text.startswith("/"):
            text = text[1:].strip()
        if not text:
            return
        if len(text) > MAX_INPUT_LENGTH:
            self._error("命令太长（最多 256 字符）")
            return
        self.history.append(text)
        if len(self.history) > HISTORY_LIMIT:
            self.history.pop(0)
        self.history_pos = len(self.history)
        try:
            tokens = self._tokenize(text)
            if not tokens:
                return
            name = tokens[0].value.lower()
            command = self.commands.get(name)
            if command is None:
                self._unknown_command(name)
                return
            if command.level > self.level:
                self._error(f"没有权限执行 /{name}（需要调试等级 {command.level}）")
                return
            handler = getattr(self, command.handler)
            handler(tokens[1:])
            self._log(text, "ok")
        except CommandError as exc:
            self._error(str(exc))
            self._log(text, f"error: {exc}")
        except Exception as exc:  # pragma: no cover - 防御性兜底，避免调试功能拖垮游戏
            self._error(f"命令出错：{exc}")
            self._log(text, f"crash: {exc}")

    def _tokenize(self, text: str) -> List[Token]:
        """把命令行拆成 token 列表；支持双引号与 ``#`` 注释。"""
        tokens: List[Token] = []
        buffer: List[str] = []
        quoted = False
        in_quote = False
        in_comment = False
        has_content = False
        for char in text:
            if in_comment:
                break
            if in_quote:
                if char == '"':
                    in_quote = False
                else:
                    buffer.append(char)
                continue
            if char == "#":
                in_comment = True
                continue
            if char == '"':
                in_quote = True
                quoted = True
                has_content = True
                continue
            if char.isspace():
                if buffer or has_content:
                    tokens.append(Token("".join(buffer), quoted))
                buffer = []
                quoted = False
                has_content = False
                continue
            buffer.append(char)
            has_content = True
        if in_quote:
            raise CommandError("引号没有闭合")
        if buffer or has_content:
            tokens.append(Token("".join(buffer), quoted))
        return tokens

    def _unknown_command(self, name: str) -> None:
        """命令不存在时的提示（带模糊建议）。"""
        close = difflib.get_close_matches(name, list(self.commands.keys()), n=1)
        if close:
            self._error(f"没有 /{name} 这条命令，你是想输入 /{close[0]} 吗？")
        else:
            self._error(f"没有 /{name} 这条命令；输入 /help 查看命令列表")

    def _error(self, message: str) -> None:
        """在动作栏里闪一条朱红错误提示。"""
        self.action(message, color=C.VERMILION, ttl=2.6)
        self.error_flash = 0.2
        self.toast(message)

    def _log(self, command: str, result: str) -> None:
        """把命令与结果追加到 ``dev_commands.log``（写不进去就跳过）。"""
        try:
            stamp = time.strftime("%Y-%m-%d %H:%M:%S")
            with open(self.log_path, "a", encoding="utf-8") as handle:
                handle.write(f"{stamp}|{command}|{result}\n")
        except OSError:  # pragma: no cover - 沙箱或只读目录
            pass

    # ------------------------------------------------------------------ #
    # 输出通道
    # ------------------------------------------------------------------ #
    def chat(self, text: str, color: Optional[Tuple[int, int, int]] = None) -> None:
        """往左上角聊天栏追加一行；终端模式下同时打印。"""
        self.chat_lines.append({"text": text, "age": 0.0,
                                "color": color or blend(C.PAPER, C.INK, 0.78)})
        if len(self.chat_lines) > CHAT_LIMIT:
            del self.chat_lines[0]
        if self.terminal:
            self._terminal_print(f"  {text}")

    def action(self, text: str, color: Optional[Tuple[int, int, int]] = None,
               ttl: float = 2.0) -> None:
        """底部动作栏只显示一条，新消息直接顶替旧的；终端模式下同时打印。"""
        self.action_text = text
        self.action_color = color or C.INK
        self.action_timer = ttl
        if self.terminal:
            self._terminal_print(f"  {text}")

    def toast(self, text: str, ttl: float = 1.5) -> None:
        """右上角浮动提示，最多 3 条。"""
        self.toasts.append({"text": text, "age": 0.0, "ttl": ttl})
        if len(self.toasts) > 3:
            del self.toasts[0]

    def show_title(self, text: str, subtitle: str = "", ttl: float = 2.0) -> None:
        """屏幕中央的标题与副标题。"""
        self.title_text = text
        self.subtitle_text = subtitle
        self.title_timer = ttl

    # ------------------------------------------------------------------ #
    # 参数与实体辅助
    # ------------------------------------------------------------------ #
    def _parse_value(self, spec: ParamSpec, text: str) -> Any:
        """按参数类型解析一个值并做范围检查。"""
        raw = text.strip()
        try:
            if spec.kind == "bool":
                lowered = raw.lower()
                if lowered in ("true", "on", "1", "yes"):
                    return True
                if lowered in ("false", "off", "0", "no"):
                    return False
                raise ValueError
            if spec.kind == "int":
                value = int(float(raw))
            elif spec.kind == "float":
                value = float(raw)
            else:
                return raw
        except ValueError:
            raise CommandError(f"值 {raw!r} 不是合法的 {spec.kind}") from None
        if spec.minimum is not None and value < spec.minimum:
            raise CommandError(f"{spec.key} 不能小于 {spec.minimum}")
        if spec.maximum is not None and value > spec.maximum:
            raise CommandError(f"{spec.key} 不能大于 {spec.maximum}")
        return value

    def set_param(self, key: str, value: Any) -> None:
        """写入一个参数，并处理少数需要立刻生效的边界（墨池/生态上限）。"""
        spec = self.spec_map.get(key)
        if spec is None:
            raise CommandError(f"没有参数 {key}；输入 /keys 查看全部参数")
        self.params[key] = value
        game = self.game
        if key == "ink.max":
            game.ink = min(game.ink, self.param("ink.max", C.INK_MAX))
        elif key == "eco.max":
            game.eco = min(game.eco, self.param("eco.max", C.ECO_MAX))

    def apply_spawn_params(self, kind: str, entity: Any) -> None:
        """把「只对新实体生效」的参数应用到刚生成的实体上。

        :param kind: ``spirit`` / ``orb`` / ``corrosion`` / ``barrier`` / ``decoy``
        :type kind: str
        :param entity: 实体对象
        :type entity: Any
        """
        if kind == "spirit":
            r_min = self.param("spirit.radius.min", 7.0)
            r_max = self.param("spirit.radius.max", 18.0)
            entity.radius = clamp(entity.radius, r_min, max(r_min, r_max))
            entity.eat_radius = entity.radius * 0.85
            base_speed = self.param("spirit.speed.base", 120.0)
            entity.speed = max(10.0, entity.speed * base_speed / 120.0)
            base_sense = self.param("spirit.sense.base", 240.0)
            entity.perception = max(20.0, entity.perception * base_sense / 240.0)
            fixed_life = self.param("spirit.life.base", 0.0)
            fixed_drain = self.param("spirit.ink.drain", 0.0)
            if fixed_life > 0.0:
                entity.lifetime = fixed_life
                entity.ink_drain = entity.ink / max(1.0, entity.lifetime)
            if fixed_drain > 0.0:
                entity.ink_drain = fixed_drain
            entity.base_speed = entity.speed
        elif kind == "orb":
            entity.life = self.param("orb.ttl", C.MOTE_LIFETIME)
            entity.radius = self.param("orb.radius", 4.4)
        elif kind == "corrosion":
            fixed_speed = self.param("corrosion.speed", 0.0)
            if fixed_speed > 0.0:
                entity.speed = fixed_speed
                entity.base_speed = fixed_speed
        elif kind == "barrier":
            entity.life = self.param("barrier.ttl", C.BARRIER_LIFETIME)
            if entity.closed:
                entity.hp = self.param("barrier.closed.hp", C.BARRIER_CLOSED_HP)
        elif kind == "decoy":
            entity.life = self.param("decoy.ttl", C.BAIT_LIFETIME)
            entity.lure_radius = self.param("decoy.radius", C.BAIT_RADIUS)

    def _center(self) -> Tuple[float, float]:
        """纸面活动区域的中心。"""
        rect = self.game.play_rect
        return (rect.centerx, rect.centery)

    def _parse_int(self, token: str, default: int, minimum: int, maximum: int) -> int:
        """解析一个整数参数并夹在范围内。"""
        try:
            value = int(float(token))
        except (TypeError, ValueError):
            raise CommandError(f"{token!r} 不是整数") from None
        return int(clamp(value, minimum, maximum))

    def _parse_time(self, token: str) -> float:
        """解析 ``90`` 或 ``1:30`` 形式的时间。"""
        text = token.strip()
        try:
            if ":" in text:
                minutes, seconds = text.split(":", 1)
                return max(0.0, float(minutes) * 60.0 + float(seconds))
            return max(0.0, float(text))
        except ValueError:
            raise CommandError(f"时间 {text!r} 格式不对（用 90 或 1:30）") from None

    def _parse_pos(self, token: str, default: Optional[Tuple[float, float]] = None) -> Tuple[float, float]:
        """解析位置参数：center / mouse / random / edge / @x,y / near:<选择器>。"""
        game = self.game
        text = token.lower()
        if text == "center":
            return self._center()
        if text == "mouse":
            return tuple(game.cursor)  # type: ignore[return-value]
        if text == "random":
            return game._find_free_spot() or self._center()
        if text == "edge":
            rect = game.play_rect
            side = game.rng.randrange(4)
            if side == 0:
                return (game.rng.uniform(rect.left, rect.right), float(rect.top + 30))
            if side == 1:
                return (game.rng.uniform(rect.left, rect.right), float(rect.bottom - 30))
            if side == 2:
                return (float(rect.left + 30), game.rng.uniform(rect.top, rect.bottom))
            return (float(rect.right - 30), game.rng.uniform(rect.top, rect.bottom))
        if text.startswith("@"):
            try:
                x_text, y_text = text[1:].split(",", 1)
                x = clamp(float(x_text), game.play_rect.left, game.play_rect.right)
                y = clamp(float(y_text), game.play_rect.top, game.play_rect.bottom)
                return (x, y)
            except (ValueError, IndexError):
                raise CommandError("坐标格式应为 @x,y") from None
        if text.startswith("near:"):
            entities = self._select(text[5:])
            if entities:
                kind, entity = entities[0]
                pos = getattr(entity, "pos", None)
                if pos is not None:
                    return (pos.x + 40.0, pos.y + 20.0)
            return default or self._center()
        return default or self._center()

    # ------------------------------------------------------------------ #
    # 选择器
    # ------------------------------------------------------------------ #
    def _select(self, token: str) -> List[Tuple[str, Any]]:
        """把选择器解析成 ``[(类型, 实体), ...]``。"""
        game = self.game
        text = token.strip().lower()
        result: List[Tuple[str, Any]] = []

        def add(kind: str, items: Sequence[Any]) -> None:
            for item in items:
                result.append((kind, item))

        if text in ("spirit", "spirits", "墨灵"):
            add("spirit", [imp for imp in game.imps if imp.alive])
        elif text in ("orb", "orbs", "光点"):
            add("orb", [mote for mote in game.motes if mote.alive])
        elif text in ("corrosion", "corrosions", "墨蚀"):
            add("corrosion", [erosion for erosion in game.erosions if erosion.alive])
        elif text in ("barrier", "barriers", "屏障"):
            add("barrier", [barrier for barrier in game.barriers if barrier.solid])
        elif text in ("decoy", "decoys", "诱饵"):
            add("decoy", [bait for bait in game.baits if bait.alive])
        elif text == "all":
            add("spirit", [imp for imp in game.imps if imp.alive])
            add("orb", [mote for mote in game.motes if mote.alive])
            add("corrosion", [erosion for erosion in game.erosions if erosion.alive])
            add("barrier", [barrier for barrier in game.barriers if barrier.solid])
            add("decoy", [bait for bait in game.baits if bait.alive])
        elif text.startswith("nearest:"):
            target = text.split(":", 1)[1]
            candidates = self._select(target)
            cursor = pygame.math.Vector2(game.cursor)
            if candidates:
                best = min(candidates, key=lambda item: cursor.distance_to(getattr(item[1], "pos", cursor)))
                result.append(best)
        elif text.startswith("type:"):
            value = text.split(":", 1)[1]
            if value in SPIRIT_KINDS:
                request = SPIRIT_KINDS[value]
                add("spirit", [imp for imp in game.imps if imp.alive and imp.kind == request])
            elif value in ("open", "closed"):
                add("barrier", [barrier for barrier in game.barriers
                                if barrier.solid and barrier.closed == (value == "closed")])
            elif value in ("drift", "drop"):
                request = C.EROSION_FORM_DRIP if value == "drop" else C.EROSION_FORM_SLOW
                add("corrosion", [erosion for erosion in game.erosions
                                  if erosion.alive and erosion.form == request])
            else:
                raise CommandError(f"不认识的选择器 {token!r}")
        else:
            raise CommandError(f"不认识的选择器 {token!r}")
        return result

    def _remove_entities(self, items: Sequence[Tuple[str, Any]]) -> Dict[str, int]:
        """移除一组实体并返回各类型数量。

        这里直接从游戏列表里摘掉，``/kill`` 执行完就能在画面上看到结果，
        而不是等 ``_cleanup`` 在下一帧再处理。
        """
        counts: Dict[str, int] = {}
        game = self.game
        buckets = {
            "spirit": game.imps,
            "orb": game.motes,
            "corrosion": game.erosions,
            "barrier": game.barriers,
            "decoy": game.baits,
        }
        for kind, entity in items:
            counts[kind] = counts.get(kind, 0) + 1
            if kind == "spirit":
                entity.dead = True
            else:
                entity.alive = False
            bucket = buckets.get(kind)
            if bucket is not None and entity in bucket:
                bucket.remove(entity)
        return counts

    def _counts_text(self, counts: Dict[str, int]) -> str:
        """把计数字典拼成中文短语。"""
        names = {"spirit": "墨灵", "orb": "光点", "corrosion": "墨蚀",
                 "barrier": "屏障", "decoy": "诱饵"}
        parts = [f"{names.get(kind, kind)} {value}" for kind, value in counts.items()]
        return "、".join(parts) if parts else "0 个实体"


    # ================================================================== #
    # 补全与提示
    # ================================================================== #
    def _reset_tab(self) -> None:
        """清空 Tab 补全的循环状态。"""
        self._tab_base: Optional[str] = None
        self._tab_start: int = 0
        self._tab_candidates: List[str] = []
        self._tab_index: int = -1

    def _completion_head(self) -> Tuple[List[str], str, int]:
        """拆出「已完成的词」「正在输入的词」「该词的起始下标」。"""
        text = self.input_text
        if not text or text.endswith(" "):
            return [word for word in text.split() if word], "", len(text)
        index = text.rfind(" ")
        partial = text[index + 1:]
        head = text[:index + 1]
        return [word for word in head.split() if word], partial, index + 1

    def _candidates(self, words: List[str], partial: str) -> List[str]:
        """根据上下文给出补全候选（已按前缀过滤）。"""
        prefix = partial.lower().lstrip("/")
        options: List[str] = []
        if not words:
            # 命令候选带前导 "/"，补全后直接是可执行的写法
            options = ["/" + name for name in self.commands]
        else:
            name = words[0].lstrip("/").lower()
            args = [word.lower() for word in words[1:]]
            if name in ("set", "get", "keys"):
                options = list(self.params.keys())
            elif name == "devmode":
                options = ["on", "off"]
            elif name == "spawn":
                if not args:
                    options = ["spirit", "orb", "corrosion", "decoy"]
                elif args[0] == "spirit" and len(args) == 1:
                    options = list(SPIRIT_KINDS.keys())
                elif args[0] == "corrosion" and len(args) == 1:
                    options = ["drift", "drop"]
            elif name == "kill":
                options = ["spirit", "orb", "corrosion", "barrier", "decoy", "all",
                           "nearest:spirit", "type:wanderer", "type:orbit", "type:dew",
                           "type:thorn", "type:open", "type:closed", "type:drift", "type:drop"]
            elif name == "time":
                if not args:
                    options = ["set", "add", "pause", "resume"]
            elif name in ("score", "ink", "eco"):
                if not args:
                    options = ["set", "add"]
            elif name == "restart":
                options = ["hard"]
            elif name == "barrier":
                if not args:
                    options = ["open", "closed", "clear"]
            elif name == "event":
                if not args:
                    options = ["trigger", "list", "clear", "enabled"]
                elif args[0] == "trigger" and len(args) == 1:
                    options = ["inkfall", "papercrack"]
                elif args[0] == "enabled" and len(args) == 1:
                    options = ["on", "off"]
            elif name == "debug":
                if not args:
                    options = ["on", "off", "show", "hide", "list"]
                elif args[0] in ("on", "off", "show", "hide"):
                    options = list(DEBUG_FLAGS.keys()) + ["all"]
            elif name == "particle":
                if not args:
                    options = ["ink", "inkfall", "vermilion", "erosion", "mix"]
            elif name == "sound":
                if not args:
                    options = list(SOUND_NAMES)
        if prefix:
            options = [option for option in options if option.lstrip("/").startswith(prefix)]
        return list(dict.fromkeys(options))

    def complete(self, back: bool = False) -> None:
        """Tab 补全；连续按 Tab 在候选之间循环（Shift+Tab 反向）。"""
        if self._tab_candidates and self._tab_base is not None:
            step = -1 if back else 1
            self._tab_index = (self._tab_index + step) % len(self._tab_candidates)
            candidate = self._tab_candidates[self._tab_index]
        else:
            words, partial, start = self._completion_head()
            candidates = self._candidates(words, partial)
            if not candidates:
                self.toast("没有可补全的项")
                return
            self._tab_base = self.input_text
            self._tab_start = start
            self._tab_candidates = candidates
            self._tab_index = len(candidates) - 1 if back else 0
            candidate = candidates[self._tab_index]
        if self._tab_base is None:
            return
        tail = candidate + (" " if candidate.lstrip("/") in self.commands else "")
        self.input_text = self._tab_base[:self._tab_start] + tail
        self.input_cursor = len(self.input_text)

    def _hint_line(self) -> str:
        """输入框下方的一行提示：用法、类型或参数说明。"""
        text = self.input_text.strip()
        if not text:
            return "输入命令 · Tab 补全 · ↑/↓ 历史 · Enter 执行 · Esc 关闭"
        tokens = text.split()
        name = tokens[0].lstrip("/").lower()
        command = self.commands.get(name)
        if command is None:
            return "未知命令；按 Tab 查看候选，或输入 /help"
        if name in ("set", "get") and len(tokens) >= 2:
            spec = self.spec_map.get(tokens[1].lower())
            if spec is not None:
                value = self.params.get(spec.key)
                return f"{spec.key}：{spec.describe()} · 当前 {value}"
            return f"没有参数 {tokens[1]}"
        return f"/{command.usage} — {command.summary}"

    # ================================================================== #
    # 每帧
    # ================================================================== #
    def update(self, dt: float) -> None:
        """推进输出通道的计时器与光标闪烁，并处理终端输入。"""
        self._last_dt = max(1e-4, dt)
        if self.terminal:
            self._drain_terminal()
        self._fps_samples.append(dt)
        if len(self._fps_samples) > 40:
            del self._fps_samples[:-40]
        self.blink += dt
        self.error_flash = max(0.0, self.error_flash - dt)
        if self.action_timer > 0.0:
            self.action_timer = max(0.0, self.action_timer - dt)
        # 左侧调试信息长期保留（最多 CHAT_LIMIT 条）；只有关闭或重新打开调试模块时才整体淡入淡出
        target_fade = 1.0 if (self.enabled and self.level > DEV_LEVEL_OFF) else 0.0
        step = dt / CHAT_FADE_TIME
        if self.chat_fade < target_fade:
            self.chat_fade = min(target_fade, self.chat_fade + step)
        elif self.chat_fade > target_fade:
            self.chat_fade = max(target_fade, self.chat_fade - step)
        for line in self.chat_lines:
            line["age"] += dt
        for toast in self.toasts:
            toast["age"] += dt
        self.toasts = [toast for toast in self.toasts if toast["age"] < toast["ttl"]]
        if self.title_timer > 0.0:
            self.title_timer = max(0.0, self.title_timer - dt)
            if self.title_timer <= 0.0:
                self.title_text = ""
                self.subtitle_text = ""

    def fps_text(self) -> str:
        """右上角帧率文本。"""
        if not self._fps_samples:
            return "FPS --"
        average = sum(self._fps_samples) / len(self._fps_samples)
        fps = 1.0 / average if average > 0 else 0.0
        worst = max(self._fps_samples) * 1000.0
        return f"FPS {fps:4.1f} · 最慢 {worst:4.1f}ms"

    # ================================================================== #
    # 命令：元信息
    # ================================================================== #
    def cmd_help(self, args: List[Token]) -> None:
        """查看帮助：不带参数时给总览，带参数时给单条命令。"""
        if args:
            name = args[0].value.lstrip("/").lower()
            command = self.commands.get(name)
            if command is None:
                raise CommandError(f"没有 /{name} 这条命令")
            self.chat(f"/{command.usage}")
            self.chat(f"  {command.summary} · 权限 {command.level}")
            self.action(f"/{command.name}：{command.summary}")
            return
        self.chat("把游戏当纸，把命令当笔。", color=blend(C.PAPER, C.INK, 0.55))
        self.chat("按 / 打开输入框；Tab 补全；↑/↓ 翻历史；Enter 执行；Esc 关闭。")
        self.chat("常用：/spawn spirit thorn 3 · /set ink.max 200 · /time set 60")
        self.chat("调试叠加：/debug on ai barrier hitbox · 事件：/event trigger crack")
        self.chat("输入 /help <命令> 查看单条用法，/keys 查看全部参数。")
        self.action(f"共 {len(self.commands)} 条命令，输入 /commands 查看")

    def cmd_commands(self, args: List[Token]) -> None:
        """列出全部命令名（按行分组，避免刷屏）。"""
        names = sorted(self.commands.keys())
        line: List[str] = []
        for name in names:
            line.append(f"/{name}")
            if len(line) >= 7:
                self.chat("  ".join(line))
                line = []
        if line:
            self.chat("  ".join(line))
        self.action(f"共 {len(names)} 条命令 · /help <命令> 查看用法")

    def cmd_keys(self, args: List[Token]) -> None:
        """列出参数键；可带前缀过滤。"""
        prefix = args[0].value.lower() if args else ""
        keys = [spec.key for spec in self.specs if spec.key.startswith(prefix)]
        if not keys:
            raise CommandError(f"没有以 {prefix!r} 开头的参数")
        line: List[str] = []
        for key in keys:
            value = self.params.get(key)
            line.append(f"{key}={value}")
            if len(line) >= 4:
                self.chat("  ".join(line))
                line = []
        if line:
            self.chat("  ".join(line))
        self.action(f"共 {len(keys)} 个参数 · /get <参数> 查看详情")

    def cmd_devmode(self, args: List[Token]) -> None:
        """打开/关闭调试模式。"""
        if not args or args[0].value.lower() not in ("on", "off"):
            raise CommandError("用法：/devmode on|off")
        if args[0].value.lower() == "on":
            self.enabled = True
            self.level = DEV_LEVEL_FULL
            self.action("调试模式已打开（等级 2）")
        else:
            self.action("调试模式已关闭")
            self.enabled = False
            self.level = DEV_LEVEL_OFF
            self.close_console()

    def cmd_echo(self, args: List[Token]) -> None:
        """回显一段文本。"""
        text = self._join_text(args)
        if not text:
            raise CommandError("用法：/echo <文本>")
        self.chat(text)
        self.action(text)

    def cmd_clear(self, args: List[Token]) -> None:
        """清空聊天栏、动作栏与浮动提示。"""
        self.chat_lines = []
        self.toasts = []
        self.action_text = ""
        self.action_timer = 0.0
        self.action("输出已清空")

    def cmd_history(self, args: List[Token]) -> None:
        """查看最近执行过的命令。"""
        if not self.history:
            self.action("还没有执行过命令")
            return
        for index, command in enumerate(self.history[-10:], start=1):
            self.chat(f"{index:02d}. {command}")
        self.action(f"历史共 {len(self.history)} 条")

    # ================================================================== #
    # 命令：参数
    # ================================================================== #
    def cmd_set(self, args: List[Token]) -> None:
        """热改一个参数。"""
        if len(args) < 2:
            raise CommandError("用法：/set <参数> <值>；/keys 查看参数名")
        key = args[0].value.lower()
        spec = self.spec_map.get(key)
        if spec is None:
            raise CommandError(f"没有参数 {key}")
        value = self._parse_value(spec, self._join_text(args[1:]))
        self.set_param(key, value)
        note = "（之后生成的实体生效）" if spec.spawn_only else ""
        self.action(f"{key} = {self.params[key]} {note}".strip())

    def cmd_get(self, args: List[Token]) -> None:
        """查看一个或多个参数的当前值与说明。"""
        if not args:
            raise CommandError("用法：/get <参数>")
        for token in args:
            key = token.value.lower()
            spec = self.spec_map.get(key)
            if spec is None:
                raise CommandError(f"没有参数 {key}")
            value = self.params.get(key)
            self.chat(f"{key} = {value} · {spec.describe()}")
        self.action(f"{len(args)} 个参数")

    # ================================================================== #
    # 命令：生成与清除
    # ================================================================== #
    def cmd_spawn(self, args: List[Token]) -> None:
        """生成墨灵 / 光点 / 墨蚀 / 诱饵。"""
        if not args:
            raise CommandError("用法：/spawn spirit|orb|corrosion|decoy [数量] [位置]")
        sub = args[0].value.lower()
        sub = {"spirits": "spirit", "orbs": "orb", "corrosions": "corrosion",
               "decoys": "decoy"}.get(sub, sub)
        if sub not in ("spirit", "orb", "corrosion", "decoy"):
            raise CommandError(f"不认识要生成的东西 {sub!r}")
        index = 1
        form = "wanderer"
        if sub == "spirit" and index < len(args) and args[index].value.lower() in SPIRIT_KINDS:
            form = args[index].value.lower()
            index += 1
        elif sub == "corrosion" and index < len(args) and args[index].value.lower() in ("drift", "drop"):
            form = args[index].value.lower()
            index += 1
        count = 1
        if index < len(args) and self._looks_number(args[index].value):
            count = self._parse_int(args[index].value, 1, 1, 64)
            index += 1
        position = None
        if index < len(args):
            position = self._parse_pos(args[index].value)
        game = self.game
        created = 0

        if sub == "spirit":
            limit = int(self.param("spirit.max", C.IMP_LIMIT))
            available = max(0, limit - len(game.imps))
            count = min(count, available)
            if count <= 0:
                raise CommandError(f"墨灵已满（上限 {limit}）")
            for _ in range(count):
                spot = position or self._center()
                pos = (spot[0] + game.rng.uniform(-36, 36),
                       spot[1] + game.rng.uniform(-28, 28))
                imp = InkImp(pos, 320.0, 0.35, 0.6, game.rng, SPIRIT_KINDS[form])
                self.apply_spawn_params("spirit", imp)
                imp.record = []  # type: ignore[attr-defined]
                game.imps.append(imp)
                game.glyphs.append(FloatingGlyph(imp.glyph, (pos[0], pos[1] - imp.radius - 8.0),
                                                 game.fonts))
                created += 1
            self.action(f"生成 {created} 只{SPIRIT_KIND_ALIASES[SPIRIT_KINDS[form]]}")
        elif sub == "orb":
            limit = int(self.param("orb.max", C.MOTE_LIMIT))
            count = min(count, max(0, limit - len(game.motes)))
            if count <= 0:
                raise CommandError(f"光点已满（上限 {limit}）")
            for _ in range(count):
                pos = position or game._find_free_spot() or self._center()
                mote = LightMote(pos, game.rng)
                self.apply_spawn_params("orb", mote)
                game.motes.append(mote)
                created += 1
            self.action(f"生成 {created} 粒光点")
        elif sub == "corrosion":
            limit = int(self.param("corrosion.max", C.EROSION_LIMIT))
            count = min(count, max(0, limit - len(game.erosions)))
            if count <= 0:
                raise CommandError(f"墨蚀已满（上限 {limit}）")
            r_min = self.param("corrosion.radius.min", 24.0)
            r_max = self.param("corrosion.radius.max", 50.0)
            for _ in range(count):
                pos = position or game._find_erosion_spot() or self._center()
                radius = game.rng.uniform(min(r_min, r_max), max(r_min, r_max))
                erosion = InkErosion(pos, radius, game.rng,
                                     C.EROSION_FORM_DRIP if form == "drop" else C.EROSION_FORM_SLOW,
                                     game.play_rect)
                self.apply_spawn_params("corrosion", erosion)
                game.erosions.append(erosion)
                created += 1
            self.action(f"生成 {created} 团{'滴蚀' if form == 'drop' else '漫蚀'}")
        else:
            pos = position or tuple(game.cursor) or self._center()
            bait = Bait(pos, life=self.param("decoy.ttl", C.BAIT_LIFETIME),
                        lure_radius=self.param("decoy.radius", C.BAIT_RADIUS))
            game.baits.append(bait)
            self.action("放下一颗朱砂诱饵")

    def cmd_kill(self, args: List[Token]) -> None:
        """移除一组实体。"""
        if not args:
            raise CommandError("用法：/kill <选择器>；如 /kill type:thorn 或 /kill all")
        selected: List[Tuple[str, Any]] = []
        for token in args:
            selected.extend(self._select(token.value))
        if not selected:
            raise CommandError("没有匹配的实体")
        counts = self._remove_entities(selected)
        self.action(f"移除了 {self._counts_text(counts)}")

    def cmd_killall(self, args: List[Token]) -> None:
        """移除所有可活动实体（不含粒子、提示）。"""
        selected = self._select("all")
        if not selected:
            raise CommandError("场上没有可移除的实体")
        counts = self._remove_entities(selected)
        self.action(f"清空：{self._counts_text(counts)}")

    def cmd_freeze(self, args: List[Token]) -> None:
        """冻结/解冻所有实体的移动与交互（可选 on/off）。"""
        state: Optional[bool] = None
        for token in args:
            word = token.value.lower()
            if word in ("on", "true", "1"):
                state = True
            elif word in ("off", "false", "0"):
                state = False
        if state is None:
            state = not self.frozen
        self.frozen = state
        self.action("实体已冻结" if self.frozen else "实体已解冻")

    # ================================================================== #
    # 命令：状态
    # ================================================================== #
    def cmd_time(self, args: List[Token]) -> None:
        """修改剩余时间或暂停/恢复时间。"""
        if not args:
            raise CommandError("用法：/time set|add|pause|resume <时间>")
        mode = args[0].value.lower()
        game = self.game
        total = self.param("game.time", C.ROUND_TIME)
        if mode == "pause":
            self.paused = True
            self.action("逻辑时间已暂停（/resume 恢复）")
            return
        if mode == "resume":
            self.paused = False
            self.action("逻辑时间已恢复")
            return
        if mode not in ("set", "add") or len(args) < 2:
            raise CommandError("用法：/time set|add <时间>")
        if game.state != C.STATE_PLAYING:
            raise CommandError("只有对局中才能改时间")
        seconds = self._parse_time(args[1].value)
        if mode == "set":
            game.play_time = max(0.0, total - seconds)
        else:
            game.play_time = max(0.0, game.play_time - seconds)
        remaining = max(0.0, total - game.play_time)
        self.action(f"剩余时间 {self._format_clock(remaining)}")

    def cmd_score(self, args: List[Token]) -> None:
        """修改得分。"""
        self._modify_number(args, "score", self.game.score, 0, 99999,
                            lambda value: setattr(self.game, "score", int(value)),
                            integer=True)

    def cmd_ink(self, args: List[Token]) -> None:
        """修改墨量。"""
        upper = self.param("ink.max", C.INK_MAX)
        self._modify_number(args, "ink", self.game.ink, 0, upper,
                            lambda value: setattr(self.game, "ink", float(value)))

    def cmd_eco(self, args: List[Token]) -> None:
        """修改生态值。"""
        upper = self.param("eco.max", C.ECO_MAX)
        self._modify_number(args, "eco", self.game.eco, 0, upper,
                            lambda value: setattr(self.game, "eco", float(value)))

    def _modify_number(self, args: List[Token], label: str, current: float,
                       minimum: float, maximum: float,
                       setter: Callable[[float], None], integer: bool = False) -> None:
        """``set`` / ``add`` 两种写法的共用实现。"""
        if len(args) < 2 or args[0].value.lower() not in ("set", "add"):
            raise CommandError(f"用法：/{label} set|add <值>")
        raw = args[1].value
        try:
            value = float(raw)
        except ValueError:
            raise CommandError(f"值 {raw!r} 不是数字") from None
        if args[0].value.lower() == "set":
            result = value
        else:
            result = current + value
        result = clamp(result, minimum, maximum)
        setter(result)
        shown = int(result) if integer else round(result, 1)
        self.action(f"{label} = {shown}")

    def cmd_win(self, args: List[Token]) -> None:
        """直接判定胜利。"""
        if self.game.state != C.STATE_PLAYING or self.game.outro_mode is not None:
            raise CommandError("现在不在对局中")
        self.game._begin_outro("win", "调试：判定胜利")
        self.action("判定胜利")

    def cmd_lose(self, args: List[Token]) -> None:
        """直接判定失败。"""
        if self.game.state != C.STATE_PLAYING or self.game.outro_mode is not None:
            raise CommandError("现在不在对局中")
        self.game._begin_outro("lose", "调试：判定失败")
        self.action("判定失败")

    def cmd_restart(self, args: List[Token]) -> None:
        """重开一局；``hard`` 会先把参数恢复默认。"""
        hard = bool(args and args[0].value.lower() == "hard")
        if hard:
            self.reset_params()
        self.game._start_round()
        self.action("已重开一局" + ("（参数已重置）" if hard else ""))

    def cmd_pause(self, args: List[Token]) -> None:
        """暂停逻辑时间。"""
        self.paused = True
        self.action("已暂停（/resume 恢复）")

    def cmd_resume(self, args: List[Token]) -> None:
        """恢复逻辑时间。"""
        self.paused = False
        self.action("已恢复")

    def cmd_speed(self, args: List[Token]) -> None:
        """设置逻辑时间倍率。"""
        if not args:
            raise CommandError("用法：/speed <倍率>，如 /speed 0.5")
        try:
            value = float(args[0].value)
        except ValueError:
            raise CommandError("倍率要是数字") from None
        value = clamp(value, 0.1, 10.0)
        self.time_speed = value
        self.set_param("game.time.scale", value)
        self.action(f"逻辑时间倍率 = {self.time_speed:g}")

    def reset_params(self) -> None:
        """把所有参数恢复为配置默认值。"""
        for spec in self.specs:
            self.params[spec.key] = spec.default
        self.time_speed = 1.0
        self.paused = False
        self.frozen = False

    # ================================================================== #
    # 命令：屏障与事件
    # ================================================================== #
    def cmd_barrier(self, args: List[Token]) -> None:
        """生成开放/闭合屏障，或清除全部屏障。"""
        if not args:
            raise CommandError("用法：/barrier open|closed|clear [位置]")
        mode = args[0].value.lower()
        game = self.game
        if mode == "clear":
            count = len(game.barriers)
            game.barriers.clear()
            self.action(f"清除了 {count} 道屏障")
            return
        if mode not in ("open", "closed"):
            raise CommandError("屏障类型只有 open 与 closed")
        position = self._parse_pos(args[1].value, self._center()) if len(args) > 1 else self._center()
        if mode == "open":
            length = 280.0
            angle = 0.0
            if len(args) > 2:
                length = clamp(float(args[2].value), 40.0, 900.0)
            if len(args) > 3:
                angle = math.radians(float(args[3].value))
            x, y = position
            # 0 度水平向右，90 度竖直向上
            dx, dy = math.cos(angle), -math.sin(angle)
            half = length / 2.0
            points = [(x - dx * half, y - dy * half), (x - dx * half * 0.5, y - dy * half * 0.5),
                      (x + dx * half * 0.5, y + dy * half * 0.5), (x + dx * half, y + dy * half)]
            barrier = Barrier(points, closed=False)
        else:
            radius = 82.0
            if len(args) > 2:
                radius = clamp(float(args[2].value), 20.0, 300.0)
            x, y = position
            points = []
            for index in range(30):
                angle = index * math.tau / 30.0
                points.append((x + math.cos(angle) * radius, y + math.sin(angle) * radius))
            barrier = Barrier(points, closed=True)
        self.apply_spawn_params("barrier", barrier)
        game.barriers.append(barrier)
        game.stats["barrier_len"] = game.stats.get("barrier_len", 0.0) + barrier.length
        self.action("画出一道开放屏障" if mode == "open" else "画出一个闭合屏障")

    def cmd_event(self, args: List[Token]) -> None:
        """纸面事件：立即触发、查看、清除或开关。"""
        game = self.game
        if not args:
            raise CommandError("用法：/event trigger lure|crack · /event list|clear|enabled on|off")
        mode = args[0].value.lower()
        if mode == "list":
            state = "进行中" if game.event_active else ("已触发" if game.event_fired else "未触发")
            self.chat(f"事件 {game.event_kind or '无'} · {state} · 预计 {game.event_time:.1f}s")
            self.action(f"{game.event_kind or '无事件'} · {state}")
            return
        if mode == "clear":
            game.event_active = False
            game.event_kind = ""
            game.crack_points = []
            self.action("已清除当前纸面事件")
            return
        if mode == "enabled":
            if len(args) < 2:
                raise CommandError("用法：/event enabled on|off")
            enabled = args[1].value.lower() in ("on", "true", "1")
            self.set_param("event.enabled", 1 if enabled else 0)
            self.action("纸面事件已启用" if enabled else "纸面事件已关闭")
            return
        if mode != "trigger" or len(args) < 2:
            raise CommandError("用法：/event trigger inkfall|papercrack")
        kind = args[1].value.lower()
        aliases = {"inkfall": "lure", "lure": "lure",
                   "papercrack": "crack", "crack": "crack"}
        if kind not in aliases:
            if kind in ("wind", "wetink", "paperweight"):
                raise CommandError(f"事件 {kind} 本轮尚未实现；可用 inkfall / papercrack")
            raise CommandError("事件类型只有 inkfall（落朱）或 papercrack（纸裂）")
        kind = aliases[kind]
        if game.state != C.STATE_PLAYING:
            raise CommandError("只有对局中才能触发纸面事件")
        game.event_kind = C.EVENT_LURE if kind == "lure" else C.EVENT_CRACK
        game.event_time = game.play_time
        duration = self.param("event.duration", 0.0)
        game.event_duration = duration if duration > 0 else game.rng.uniform(
            C.EVENT_DURATION_MIN, C.EVENT_DURATION_MAX)
        game.event_fired = True
        game.event_active = False
        game.event_warned = True
        game._activate_event()
        self.action("落朱已落下" if kind == "lure" else "纸裂已出现")

    # ================================================================== #
    # 命令：调试层、演出与音效
    # ================================================================== #
    def cmd_debug(self, args: List[Token]) -> None:
        """调试叠加层：on/off/show/hide/list [flag...]。"""
        if not args:
            raise CommandError("用法：/debug on|off|show|hide|list [hitbox ai barrier ...]")
        mode = args[0].value.lower()
        flags = [token.value.lower() for token in args[1:]]
        if mode in ("list",):
            names = ", ".join(DEBUG_FLAGS.keys())
            current = [name for name, bit in DEBUG_FLAGS.items() if self.debug_flags & bit]
            self.chat(f"可用：{names}")
            self.chat(f"当前：{', '.join(current) if current else '无'}")
            self.action(f"调试层：{', '.join(current) if current else '无'}")
            return
        if mode in ("show", "hide"):
            # /debug show barrier：只显示指定层；不写 flag 时整层打开
            flags = flags or ["all"]
            if flags == ["all"] and len(args) <= 1:
                pass
            mode = "on" if mode == "show" else "off"
        if mode not in ("on", "off"):
            raise CommandError("调试层用法：/debug on|off|show|hide|list")
        bits = 0
        if "all" in flags or not flags:
            bits = sum(DEBUG_FLAGS.values())
        else:
            for name in flags:
                if name not in DEBUG_FLAGS:
                    raise CommandError(f"没有调试层 {name}")
                bits |= DEBUG_FLAGS[name]
        if mode == "on":
            self.debug_flags |= bits
        else:
            self.debug_flags &= ~bits
        active = [name for name, bit in DEBUG_FLAGS.items() if self.debug_flags & bit]
        self.action("调试层：" + (", ".join(active) if active else "关闭"))

    def cmd_fps(self, args: List[Token]) -> None:
        """显示/隐藏帧率。"""
        self.show_fps = not self.show_fps
        self.action("帧率显示已打开" if self.show_fps else "帧率显示已关闭")

    def cmd_particle(self, args: List[Token]) -> None:
        """在指定位置放一撮粒子。"""
        if not args:
            raise CommandError("用法：/particle ink|vermilion|erosion|mix [数量] [位置]")
        kind = args[0].value.lower()
        kind = {"inkfall": "vermilion", "ink": "ink", "vermilion": "vermilion",
                "erosion": "erosion", "mix": "mix"}.get(kind, kind)
        if kind not in ("ink", "vermilion", "erosion", "mix"):
            raise CommandError("粒子类型只有 ink / vermilion / erosion / mix（inkfall 等同 vermilion）")
        count = 24
        index = 1
        if index < len(args) and self._looks_number(args[index].value):
            count = self._parse_int(args[index].value, 24, 1, 300)
            index += 1
        pos = self._parse_pos(args[index].value) if index < len(args) else tuple(self.game.cursor)
        game = self.game
        for _ in range(count):
            if kind == "mix":
                color = game.rng.choice((C.INK, C.VERMILION, C.EROSION_COLOR))
            else:
                color = PARTICLE_COLORS[kind]
            angle = game.rng.uniform(0.0, math.tau)
            speed = game.rng.uniform(20.0, 90.0)
            game.particles.append(Particle(
                pos,
                (math.cos(angle) * speed, math.sin(angle) * speed),
                game.rng.uniform(1.4, 4.6),
                game.rng.uniform(0.4, 1.0),
                color,
            ))
        self.action(f"生成 {count} 颗{kind}粒子")

    def cmd_sound(self, args: List[Token]) -> None:
        """播放一个音效。"""
        if not args:
            raise CommandError("用法：/sound <名称> [音量]，如 /sound eat 0.6")
        name = args[0].value.lower()
        if name not in SOUND_NAMES:
            raise CommandError(f"没有音效 {name}；可用：{', '.join(SOUND_NAMES)}")
        volume = 0.8
        if len(args) > 1:
            try:
                volume = clamp(float(args[1].value), 0.0, 1.0)
            except ValueError:
                raise CommandError("音量要是 0..1 的数字") from None
        self.game.sound.play(name, volume)
        self.action(f"播放 {name}（音量 {volume:.2f}）")

    def cmd_say(self, args: List[Token]) -> None:
        """往聊天栏说一句话。"""
        text = self._join_text(args) or "（空白）"
        self.chat(text)
        self.action(text[:80])

    def cmd_title(self, args: List[Token]) -> None:
        """屏幕中央的大标题。"""
        text = self._join_text(args)
        if not text:
            raise CommandError("用法：/title <文本>")
        self.show_title(text)
        self.action(f"标题：{text}")

    def cmd_subtitle(self, args: List[Token]) -> None:
        """标题下方的副标题。"""
        text = self._join_text(args)
        if not text:
            raise CommandError("用法：/subtitle <文本>")
        self.subtitle_text = text
        self.title_timer = max(self.title_timer, 2.0)
        self.action(f"副标题：{text}")

    def cmd_actionbar(self, args: List[Token]) -> None:
        """动作栏提示。"""
        text = self._join_text(args)
        if not text:
            raise CommandError("用法：/actionbar <文本>")
        self.action(text)

    def cmd_toast(self, args: List[Token]) -> None:
        """右上角浮动提示。"""
        text = self._join_text(args)
        if not text:
            raise CommandError("用法：/toast <文本>")
        self.toast(text)

    # ------------------------------------------------------------------ #
    # 小工具
    # ------------------------------------------------------------------ #
    @staticmethod
    def _join_text(args: List[Token]) -> str:
        """把若干 token 拼回一段文本。"""
        return " ".join(token.value for token in args if token.value != "")

    @staticmethod
    def _looks_number(text: str) -> bool:
        """判断一个 token 是否像数字（用于可选的数量参数）。"""
        try:
            float(text)
            return True
        except ValueError:
            return False

    @staticmethod
    def _format_clock(seconds: float) -> str:
        """把秒数格式化成 mm:ss。"""
        total = int(max(0.0, seconds))
        return f"{total // 60:02d}:{total % 60:02d}"


# ====================================================================== #
# 绘制
# ====================================================================== #
    #: 控制台面板宽度占逻辑画面的比例
    CONSOLE_WIDTH_RATIO = 0.70

    def draw(self, surface: pygame.Surface) -> None:
        """把调试系统的所有叠加层画到逻辑画面上。

        应当在游戏世界绘制之后、最终缩放之前调用。

        :param surface: 1280×720 的逻辑画面
        :type surface: pygame.Surface
        """
        self._draw_debug_layers(surface)
        self._draw_chat(surface)
        self._draw_toasts(surface)
        self._draw_action(surface)
        self._draw_center_title(surface)
        if self.show_fps:
            self._draw_fps(surface)
        if self.enabled and self.level >= DEV_LEVEL_FULL:
            self._draw_dev_badge(surface)
        if self.open:
            self._draw_console(surface)

    # ------------------------------------------------------------------ #
    # 输出通道
    # ------------------------------------------------------------------ #
    def _draw_chat(self, surface: pygame.Surface) -> None:
        """左侧调试信息：长期保留、最多 15 条、半透明；关闭调试模块时整体淡出。"""
        if not self.chat_lines or self.chat_fade <= 0.01:
            return
        fonts = self.game.fonts
        line_height = 21
        x = 26
        y = 112
        # 新消息用较深一点的墨色，旧消息保持半透明，整块再乘淡入淡出系数
        base_alpha = int(165 * self.chat_fade)
        for index, line in enumerate(self.chat_lines):
            newest = index >= len(self.chat_lines) - 3
            alpha = min(255, base_alpha + (24 if newest else 0))
            if alpha <= 0:
                continue
            fonts.draw(surface, line["text"], (x, y), 15, line["color"], alpha=alpha)
            y += line_height

    def _draw_action(self, surface: pygame.Surface) -> None:
        """底部动作栏：一条消息，最后 0.5 秒淡出。"""
        if self.open or self.action_timer <= 0.0 or not self.action_text:
            return
        alpha = 255 if self.action_timer > 0.5 else int(255 * self.action_timer / 0.5)
        size = 19
        surf = self.game.fonts.render(self.action_text, size, self.action_color)
        rect = surf.get_rect(center=(C.SCREEN_WIDTH // 2, C.SCREEN_HEIGHT - 118))
        rect.inflate_ip(28, 14)
        backdrop = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame.draw.rect(backdrop, (*C.PAPER, min(alpha, 210)), backdrop.get_rect(),
                         border_radius=4)
        surface.blit(backdrop, rect)
        self.game.fonts.draw(surface, self.action_text,
                             (rect.centerx, rect.centery), size,
                             self.action_color, anchor="center", alpha=alpha)

    def _draw_toasts(self, surface: pygame.Surface) -> None:
        """右上角浮动提示：最多 3 条，逐条淡出。"""
        if not self.toasts:
            return
        fonts = self.game.fonts
        x = C.SCREEN_WIDTH - 26
        y = 118
        for toast in self.toasts:
            age = float(toast["age"])
            ttl = float(toast["ttl"])
            alpha = int(255 * max(0.0, 1.0 - age / max(0.1, ttl)))
            fonts.draw(surface, toast["text"], (x, y), 15,
                       blend(C.PAPER, C.INK, 0.62), anchor="topright", alpha=alpha)
            y += 22

    def _draw_center_title(self, surface: pygame.Surface) -> None:
        """屏幕中央的大标题/副标题。"""
        if not self.title_text or self.title_timer <= 0.0:
            return
        fade = min(1.0, self.title_timer / 0.4)
        alpha = int(230 * fade)
        fonts = self.game.fonts
        fonts.draw(surface, self.title_text,
                   (C.SCREEN_WIDTH // 2, int(C.SCREEN_HEIGHT * 0.28)), 58,
                   C.INK, anchor="center", bold=True, alpha=alpha)
        if self.subtitle_text:
            fonts.draw(surface, self.subtitle_text,
                       (C.SCREEN_WIDTH // 2, int(C.SCREEN_HEIGHT * 0.28) + 46), 22,
                       blend(C.PAPER, C.INK, 0.62), anchor="center", alpha=alpha)

    def _draw_fps(self, surface: pygame.Surface) -> None:
        """右上角帧率。"""
        self.game.fonts.draw(surface, self.fps_text(),
                             (C.SCREEN_WIDTH - 24, C.SCREEN_HEIGHT - 64), 14,
                             blend(C.PAPER, C.INK, 0.5), anchor="topright")

    def _draw_dev_badge(self, surface: pygame.Surface) -> None:
        """版本号旁的极淡 ``dev`` 标记。"""
        self.game.fonts.draw(surface, "dev",
                             (C.SCREEN_WIDTH - 24, C.SCREEN_HEIGHT - 44), 12,
                             blend(C.PAPER, C.VERMILION, 0.35),
                             anchor="topright", alpha=120)

    # ------------------------------------------------------------------ #
    # 输入框
    # ------------------------------------------------------------------ #
    def _draw_console(self, surface: pygame.Surface) -> None:
        """底部命令输入面板：输入行、提示行、候选行。"""
        fonts = self.game.fonts
        width = int(C.SCREEN_WIDTH * self.CONSOLE_WIDTH_RATIO)
        height = 100
        rect = pygame.Rect((C.SCREEN_WIDTH - width) // 2,
                           C.SCREEN_HEIGHT - height - 96, width, height)
        shadow = pygame.Surface(rect.size, pygame.SRCALPHA)
        shadow.fill((0, 0, 0, 0))
        pygame.draw.rect(shadow, (*C.INK, 18), shadow.get_rect(), border_radius=6)
        surface.blit(shadow, rect.move(0, 3))
        panel = pygame.Surface(rect.size, pygame.SRCALPHA)
        pygame.draw.rect(panel, (*C.PAPER, 242), panel.get_rect(), border_radius=6)
        border = C.VERMILION if self.error_flash > 0.0 else blend(C.PAPER, C.INK, 0.45)
        pygame.draw.rect(panel, (*border, 210), panel.get_rect(), width=1, border_radius=6)
        surface.blit(panel, rect)

        # 输入行
        input_rect = pygame.Rect(rect.x + 16, rect.y + 12, rect.width - 32, 30)
        text = self.input_text
        size = 20
        cursor_visible = int(self.blink * 2.0) % 2 == 0
        fonts.draw(surface, "/", (input_rect.x, input_rect.y), size,
                   C.VERMILION, alpha=220)
        prefix_width = fonts.get(size).size("/")[0] + 4
        shown = text if text else "输入命令，例如 /spawn spirit thorn 3"
        color = C.INK if text else blend(C.PAPER, C.INK, 0.35)
        fonts.draw(surface, shown, (input_rect.x + prefix_width, input_rect.y), size, color)
        if cursor_visible:
            offset = fonts.get(size).size(text[:self.input_cursor])[0]
            caret_x = input_rect.x + prefix_width + offset
            caret_height = 22
            pygame.draw.line(surface, C.INK, (caret_x, input_rect.y + 4),
                             (caret_x, input_rect.y + 4 + caret_height), 1)
        self.game.fonts.draw(surface, f"{self.input_cursor}/{len(text)}",
                             (rect.right - 16, input_rect.y + 6), 11,
                             blend(C.PAPER, C.INK, 0.35), anchor="topright")

        # 提示行
        if self.error_flash > 0.0 and self.action_text:
            hint = self.action_text
            hint_color = C.VERMILION
        else:
            hint = self._hint_line()
            hint_color = blend(C.PAPER, C.INK, 0.54)
        fonts.draw(surface, hint, (rect.x + 18, rect.y + 46), 13, hint_color, alpha=230)

        # 候选行（空输入时给 5 条常用命令）
        words, partial, _start = self._completion_head()
        if words:
            candidates = self._candidates(words, partial)
        else:
            candidates = ["help", "spawn", "set", "time", "debug"]
            candidates = [name for name in candidates if name.startswith(partial.lower())]
        if candidates:
            text_line = "   ".join("/" + name if not words else name for name in candidates[:6])
            fonts.draw(surface, text_line, (rect.x + 18, rect.y + 68), 13,
                       blend(C.PAPER, C.INK, 0.42), alpha=220)
        else:
            fonts.draw(surface, "没有可补全的项", (rect.x + 18, rect.y + 68), 13,
                       blend(C.PAPER, C.VERMILION, 0.4), alpha=200)

        # 底部说明
        # （提示行已经交代过按键，这里不再重复，避免与动作栏重叠）

    # ------------------------------------------------------------------ #
    # 调试叠加层
    # ------------------------------------------------------------------ #
    def _draw_debug_layers(self, surface: pygame.Surface) -> None:
        """按位掩码绘制调试信息：只用细线与小字。"""
        flags = self.debug_flags
        if not flags or not self.enabled:
            return
        game = self.game
        fonts = game.fonts
        faint = blend(C.PAPER, C.INK, 0.55)
        red = blend(C.PAPER, C.VERMILION, 0.72)
        purple = blend(C.PAPER, C.EROSION_COLOR, 0.72)

        if flags & DEBUG_HITBOX:
            for imp in game.imps:
                pygame.draw.circle(surface, red, (int(imp.pos.x), int(imp.pos.y)),
                                   int(imp.eat_radius), 1)
            for mote in game.motes:
                pygame.draw.circle(surface, red, (int(mote.pos.x), int(mote.pos.y)),
                                   int(mote.radius), 1)
            for erosion in game.erosions:
                pygame.draw.circle(surface, purple, (int(erosion.pos.x), int(erosion.pos.y)),
                                   int(erosion.radius), 1)

        if flags & DEBUG_AI:
            for imp in game.imps:
                pygame.draw.circle(surface, blend(C.PAPER, C.INK, 0.28),
                                   (int(imp.pos.x), int(imp.pos.y)),
                                   int(imp.perception), 1)
                target_pos = getattr(imp.target, "pos", None)
                if target_pos is not None:
                    pygame.draw.line(surface, blend(C.PAPER, C.INK, 0.32),
                                     (int(imp.pos.x), int(imp.pos.y)),
                                     (int(target_pos.x), int(target_pos.y)), 1)
                label = f"{imp.state} {imp.ink:.0f}"
                fonts.draw(surface, label, (imp.pos.x + 12, imp.pos.y - 20), 11,
                           faint, alpha=200)

        if flags & DEBUG_BARRIER:
            for barrier in game.barriers:
                color = red if barrier.closed else purple
                if len(barrier.points) >= 2:
                    pygame.draw.lines(surface, color, barrier.closed,
                                      [(int(p[0]), int(p[1])) for p in barrier.points], 1)
                for point in barrier.points[::3]:
                    pygame.draw.circle(surface, color, (int(point[0]), int(point[1])), 2)
                if barrier.points:
                    px, py = barrier.points[len(barrier.points) // 2]
                    label = (f"圈 hp {barrier.hp:.0f} · {barrier.life:.1f}s"
                             if barrier.closed
                             else f"线 {barrier.contacts}/2 · {barrier.life:.1f}s")
                    fonts.draw(surface, label, (px, py + 10), 11, color, alpha=210)

        if flags & DEBUG_REBOUND:
            for erosion in game.erosions:
                fonts.draw(surface, f"弹{erosion.bounces}/3",
                           (erosion.pos.x + 10, erosion.pos.y + 6), 11, purple, alpha=210)

        if flags & DEBUG_INK:
            lines = [
                f"墨 {game.ink:.1f} / {self.param('ink.max', C.INK_MAX):.0f}"
                f"  +{self.param('ink.regen', C.INK_REGEN):.1f}/s",
                f"生态 {game.eco:.1f} / {self.param('eco.max', C.ECO_MAX):.0f}"
                f"  -{self.param('eco.decay', C.ECO_DECAY):.2f}/s",
                f"剩余 {max(0.0, self.param('game.time', C.ROUND_TIME) - game.play_time):.1f}s"
                f"  得分 {game.score}/{int(self.param('game.score.target', C.WIN_SCORE))}",
            ]
            for index, line in enumerate(lines):
                fonts.draw(surface, line, (C.SCREEN_WIDTH - 24, 96 + index * 18), 13,
                           faint, anchor="topright", alpha=210)

        if flags & DEBUG_ECO:
            eco = game.eco
            color = red if eco < C.ECO_CRITICAL else faint
            offset = 104 if self.open else 0
            fonts.draw(surface, f"生态 {eco:.1f} · 事件 {game.event_kind or '无'}"
                                f" · 墨蚀 {len(game.erosions)}/{int(self.param('corrosion.max', C.EROSION_LIMIT))}",
                       (24, C.SCREEN_HEIGHT - 200 - offset), 13, color, alpha=210)
            pygame.draw.line(surface, color, (24, C.SCREEN_HEIGHT - 182 - offset),
                             (24 + int(eco * 2), C.SCREEN_HEIGHT - 182 - offset), 2)

        if flags & DEBUG_ENTITY:
            counts = [
                ("灵", len(game.imps), C.INK),
                ("光", len(game.motes), C.VERMILION),
                ("蚀", len(game.erosions), C.EROSION_COLOR),
                ("屏", len(game.barriers), blend(C.PAPER, C.INK, 0.4)),
                ("饵", len(game.baits), C.VERMILION),
                ("粒", len(game.particles), blend(C.PAPER, C.INK, 0.4)),
            ]
            x = 24
            for name, count, color in counts:
                fonts.draw(surface, f"{name}{count}", (x, C.SCREEN_HEIGHT - 226), 13,
                           color, alpha=210)
                x += 46

    # ------------------------------------------------------------------ #
    # 通用小工具
    # ------------------------------------------------------------------ #
    def _center(self) -> Tuple[float, float]:
        """纸面中心的坐标。"""
        rect = self.game.play_rect
        return (float(rect.centerx), float(rect.centery))

    def _display_param(self, key: str, default: float) -> float:
        """读取参数并套用默认值（供绘制与命令共用）。"""
        return self.param(key, default)

