"""全局常量与调参区。

窗口尺寸、色板，以及墨池 / 生态 / 墨灵 / 屏障 / 诱饵 / 光点 / 墨蚀的
全部数值，加上文件路径、笔的类型与游戏状态，都在这里定义。调平衡时
优先改这个文件，游戏逻辑里不再散落「魔法数字」。"""

from __future__ import annotations

from pathlib import Path
from typing import (
    Tuple,
)

# ---- 窗口 ----
SCREEN_WIDTH: int = 1280
SCREEN_HEIGHT: int = 720
FPS: int = 60
CAPTION: str = "InkElf · 墨生"
VERSION: str = "0.1.0"

# ---- 色板（严格限制为四种主色，见 proposal.md「视觉方针」） ----
PAPER: Tuple[int, int, int] = (243, 237, 226)        # 纸白 #F3EDE2
PAPER_DEEP: Tuple[int, int, int] = (232, 224, 210)   # 纸张暗部的轻微加深
INK: Tuple[int, int, int] = (28, 27, 26)             # 墨黑 #1C1B1A
VERMILION: Tuple[int, int, int] = (201, 76, 59)      # 朱红 #C94C3B
EROSION_COLOR: Tuple[int, int, int] = (58, 52, 72)   # 墨蚀 #3A3448

# ---- 墨池（玩家资源） ----
INK_MAX: float = 100.0          # 墨池上限
INK_START: float = 80.0         # 初始墨量
INK_REGEN: float = 5.0          # 每秒自然恢复

# ---- 生态值（玩家生命线） ----
ECO_MAX: float = 100.0          # 生态上限
ECO_DECAY: float = 0.1          # 每秒衰减（即 10 秒掉 1 点）

# ---- 一局时间与胜利条件 ----
ROUND_TIME: float = 180.0       # 单局时长（秒）
WIN_SCORE: int = 300            # 分数达标也可提前获胜

# ---- 三支笔的消耗 ----
IMP_COST_BASE: float = 18.0     # 生灵笔基础消耗
IMP_COST_EXTRA_MAX: float = 12.0  # 长度带来的额外消耗上限（总消耗最多约 30）
IMP_COST_PER_PX: float = 0.02   # 额外消耗 = 长度 * 该系数（封顶）
BARRIER_COST_PER_PX: float = 0.04  # 屏障按长度计费
BAIT_COST: float = 8.0          # 每颗朱砂诱饵的消耗

# ---- 墨灵 ----
IMP_LIMIT: int = 8              # 同屏墨灵上限
IMP_MIN_STROKE_LEN: float = 40.0      # 造灵所需的最短笔迹
IMP_LONG_STROKE_LEN: float = 620.0    # 视为「长笔」的参考长度
IMP_BASE_SPEED_FAST: float = 150.0    # 短笔（体型小）时的速度
IMP_BASE_SPEED_SLOW: float = 72.0     # 长笔（体型大）时的速度
IMP_PERCEPTION_MIN: float = 150.0     # 曲率低 → 感知小
IMP_PERCEPTION_MAX: float = 430.0     # 曲率高 → 感知大
IMP_INK_MAX: float = 100.0      # 墨灵体内墨量上限
IMP_EXHAUSTED_INK: float = 22.0  # 低于该墨量进入衰竭状态

# ---- 光点 ----
MOTE_LIMIT: int = 7             # 同屏光点上限
MOTE_SPAWN_INTERVAL: float = 1.8  # 天然补充间隔
MOTE_LIFETIME: float = 18.0     # 光点存在时间
MOTE_SCORE: int = 10            # 吃到一个光点的得分
MOTE_ECO: float = 2.0           # 吃到一个光点的生态恢复
MOTE_IMP_INK: float = 25.0      # 吃到一个光点，墨灵补充的墨量

# ---- 墨蚀 ----
EROSION_START_TIME: float = 30.0   # 第一团墨蚀出现的时间
EROSION_INITIAL: int = 3           # 首次出现的数量
EROSION_SPAWN_INTERVAL: float = 3.0  # 后续新增间隔
EROSION_LIMIT: int = 12            # 同屏上限
EROSION_ECO_PENALTY: float = 8.0   # 墨灵被吞时生态的损失

# ---- 屏障 ----
BARRIER_NODE_HP: float = 100.0     # 每个节点的耐久
BARRIER_HP_DPS: float = 20.0       # 被墨蚀接触时每秒掉血

# ---- 诱饵 ----
BAIT_LIFETIME: float = 12.0        # 朱砂诱饵存在时间
BAIT_RADIUS: float = 220.0         # 吸引半径

# ---- 提示 ----
HINT_LIFETIME: float = 10.0        # 每条提示的停留时间

# ---- 字体候选（Windows / macOS / Linux 常见中文字体） ----
FONT_CANDIDATES: Tuple[str, ...] = (
    "microsoftyahei",
    "msyh",
    "dengxian",
    "simhei",
    "simsun",
    "notosanscjksc",
    "notosanssc",
    "sourcehansanscn",
    "pingfangsc",
    "hiraginosansgb",
    "wenquanyimicrohei",
    "wenquanyizenhei",
)

# ---- 文件系统位置 ----
#: 本包所在目录（src/inkelf）
PKG_DIR: Path = Path(__file__).resolve().parent
#: 源码根目录（src/）
SRC_DIR: Path = PKG_DIR.parent
#: 项目根目录（InkElf/）
ROOT_DIR: Path = SRC_DIR.parent
ASSET_DIR: Path = ROOT_DIR / "assets"
ART_DIR: Path = ASSET_DIR / "art"
AUDIO_DIR: Path = ASSET_DIR / "audio"
EXPORT_DIR: Path = ROOT_DIR / "exports"

# ---- 笔的类型 ----
BRUSH_IMP: int = 0      # 生灵笔
BRUSH_BARRIER: int = 1  # 屏障笔
BRUSH_BAIT: int = 2     # 诱饵笔
BRUSH_NAMES: Tuple[str, ...] = ("生灵笔", "屏障笔", "诱饵笔")
BRUSH_KEYS: Tuple[str, ...] = ("1", "2", "3")

# ---- 游戏状态 ----
STATE_TITLE: str = "title"
STATE_PLAYING: str = "playing"
STATE_RESULT: str = "result"
