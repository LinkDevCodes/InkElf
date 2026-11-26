"""全局常量与调参区。

窗口尺寸、色板，以及墨池 / 生态 / 墨灵 / 屏障 / 诱饵 / 光点 / 墨蚀的
全部数值，加上文件路径、笔的类型与游戏状态，都在这里定义。调平衡时
优先改这个文件，游戏逻辑里不再散落「魔法数字」。"""

from __future__ import annotations

import sys
from pathlib import Path
from typing import (
    Tuple,
)

# ---- 窗口 ----
SCREEN_WIDTH: int = 1280
SCREEN_HEIGHT: int = 720
FPS: int = 60
CAPTION: str = "InkElf · 墨生"
VERSION: str = "0.2.0"
# 当前是开发版：默认开启 / 调试指令（等价于 --dev）。
# 正式发布时改成 False，玩家版按 command.md 的权限规则默认关闭。
DEV_MODE: bool = True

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
IMP_SPAWN_COOLDOWN: float = 1.5  # 刚诞生时的进食冷却（此期间碰到光点也不吸收）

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
# 屏障分两种：不闭合的折线会「反弹」墨蚀，闭合的圈会把墨蚀关在里面慢慢磨掉。
# 两种屏障都最多存在 10 秒，血量与剩余时间都不在界面上显示。
BARRIER_LIFETIME: float = 10.0          # 两种屏障的最长存在时间
BARRIER_CLOSED_HP: float = 100.0        # 一道闭合屏障的总血量
BARRIER_CLOSED_DRAIN: float = 1.5       # 圈内每个墨蚀每秒扣掉的血量
BARRIER_CLOSED_SLOW: float = 0.55       # 墨蚀在闭合屏障内的速度倍率
BARRIER_OPEN_BREAK_CONTACTS: int = 2    # 同一道反弹屏障被墨蚀接触几次后破碎
BARRIER_BOUNCE_COOLDOWN: float = 0.35   # 同一墨蚀两次被弹开之间的最小间隔
EROSION_BOUNCE_LIMIT: int = 3           # 一团墨蚀被弹开几次后直接消散
BARRIER_CLOSE_GAP: float = 46.0         # 首尾距离不超过此值，才考虑算闭合
BARRIER_CLOSE_MIN_LEN: float = 150.0    # 判定闭合所需的最短周长

# ---- 诱饵 ----
BAIT_LIFETIME: float = 5.0         # 朱砂诱饵在「圈内没有墨灵」时的最长存在时间
BAIT_RADIUS: float = 220.0         # 吸引半径

# ---- 四笔势（MVP 0.2：只用生灵笔，笔迹形状决定墨灵个性） ----
STROKE_WANDER: str = "游"          # 普通长线 / 弧线：均值型
STROKE_LOOP: str = "环"            # 近似闭合的圈：巡逻守点
STROKE_DEW: str = "露"             # 极短的一点：短命，吃光时炸开朱红
STROKE_THORN: str = "棘"           # 明显折线 / 锯齿：慢、会停顿、能抵抗墨蚀
STROKE_KINDS: Tuple[str, ...] = (STROKE_WANDER, STROKE_LOOP, STROKE_DEW, STROKE_THORN)

# 笔势判定阈值（宁可判成「游」，也不让玩家觉得识别很玄）
STROKE_DEW_LEN: float = 58.0       # 短于此长度 → 露
STROKE_LOOP_MIN_LEN: float = 110.0  # 画环至少要这么长
STROKE_LOOP_GAP_RATIO: float = 0.22  # 首尾距离 ≤ 总长的这个比例，才像闭合
STROKE_LOOP_GAP_MAX: float = 34.0  # 首尾距离的绝对上限（像素）
STROKE_THORN_TURNS: int = 4        # 明显折点（|转角| > 0.6 rad）达到这个数 → 棘

# 环灵：巡逻守点，感知略大，不追最远的光点
IMP_LOOP_SPEED_FACTOR: float = 0.86
IMP_LOOP_PERCEPTION_FACTOR: float = 1.12
IMP_LOOP_PATROL_RADIUS: Tuple[float, float] = (48.0, 98.0)
IMP_PATROL_SPEED_FACTOR: float = 0.55
# 露灵：体型小、速度快、寿命短，吃光时炸开一小片朱红
IMP_DEW_RADIUS_FACTOR: float = 0.86
IMP_DEW_SPEED_FACTOR: float = 1.22
IMP_DEW_LIFETIME_FACTOR: float = 0.45
IMP_DEW_FLARE_RADIUS: float = 104.0
IMP_DEW_FLARE_TIME: float = 2.2
# 棘灵：慢、会停顿，被墨蚀碰到能抵抗 1 秒
IMP_THORN_SPEED_FACTOR: float = 0.72
IMP_THORN_PAUSE_INTERVAL: float = 1.5
IMP_THORN_PAUSE_TIME: float = 0.42
IMP_THORN_RESIST_TIME: float = 1.0

# ---- 墨灵之间的互动 ----
IMP_SEPARATION_DIST: float = 30.0     # 小于这个距离就互相侧身避让
IMP_SWIM_RADIUS: float = 96.0         # 并游的判定半径
IMP_SWIM_TIME: float = 2.4            # 并游持续多久
IMP_SWIM_STEER: float = 0.35          # 并游时速度互相靠拢的强度
IMP_CONTEST_PAUSE: float = 0.38       # 争食失败者短暂停顿
MERGE_INK_THRESHOLD: float = 70.0     # 合墨要求两只墨灵的墨量都高于此
MERGE_MOTE_RADIUS: float = 260.0      # 合墨发生在光点附近的距离
MERGE_CHANCE_PER_SEC: float = 0.10    # 每秒触发概率（每局最多一次）

# ---- 遗墨 ----
RESIDUE_INK_LIFE: float = 2.0         # 自然消散留下的淡墨停留时间
RESIDUE_STAIN_LIFE: float = 5.0       # 被吞后留下的紫黑污渍停留时间

# ---- 墨蚀的两种形态 ----
EROSION_FORM_SLOW: str = "slow"       # 漫蚀：从边缘慢慢漂向光点或墨灵
EROSION_FORM_DRIP: str = "drip"       # 滴蚀：从纸面上方滴落，停留后扩散
EROSION_DRIP_START_TIME: float = 80.0  # 这个时间后开始出现滴蚀
EROSION_DRIP_CHANCE: float = 0.34     # 后期新增墨蚀里滴蚀的比例
EROSION_DRIP_LAND_TIME: float = 5.0   # 滴蚀落地后停留多久再扩散
EROSION_DRIP_FALL_SPEED: float = 320.0  # 滴落速度（像素/秒）
EROSION_MOTE_GROW: float = 5.0        # 吞掉一个光点后半径的增量
EROSION_SPAWN_MIN_DIST: float = 190.0  # 生成时离最近墨灵的最小距离（公平性）

# ---- 纸面事件 ----
EVENT_NONE: str = ""
EVENT_LURE: str = "lure"              # 落朱：大朱砂吸引所有墨灵与墨蚀
EVENT_CRACK: str = "crack"            # 纸裂：折痕从纸边裂开
EVENT_TIME_MIN: float = 45.0          # 事件触发时间下限（秒）
EVENT_TIME_MAX: float = 60.0          # 事件触发时间上限（秒）
EVENT_DURATION_MIN: float = 10.0      # 事件持续时间下限
EVENT_DURATION_MAX: float = 15.0      # 事件持续时间上限
EVENT_WARN_TIME: float = 3.0          # 事件发生前的预兆时间
EVENT_LURE_RADIUS: float = 380.0      # 落朱的吸引半径
EVENT_LURE_IMPULSE: float = 0.0       # 预留：落朱瞬间的推进力（暂未使用）
EVENT_CRACK_SLOW: float = 0.62        # 墨灵穿过折痕的速度倍率
EVENT_CRACK_FAST: float = 1.35        # 墨蚀沿折痕的速度倍率
EVENT_CRACK_WIDTH: float = 5.0        # 折痕的可见宽度
EVENT_CRACK_AFFECT_RADIUS: float = 18.0  # 折痕影响范围

# ---- 低生态 / 低墨的反馈阈值 ----
ECO_CRITICAL: float = 30.0            # 生态低于此值：生态条变朱红、心跳、纸边渗墨
INK_DRY: float = 20.0                 # 墨池低于此值：笔尖变干、音效变哑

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
#: 项目根目录（InkElf/）；打包成 exe 后改为 exe 所在目录，资源随 exe 一起分发
if getattr(sys, "frozen", False):  # pragma: no cover - 仅在打包后执行
    ROOT_DIR: Path = Path(sys.executable).resolve().parent
else:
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
