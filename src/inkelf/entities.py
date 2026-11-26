"""游戏实体。

墨灵（InkImp）、光点（LightMote）、墨蚀（InkErosion）、屏障（Barrier）、
朱砂诱饵（Bait）、粒子（Particle）、浮字（FloatingGlyph）与新手提示（Hint）。
每个实体自己保存状态、自己更新、自己绘制，Game 只负责编排它们。"""

from __future__ import annotations

import math
import random
from typing import (
    List,
    Optional,
    Sequence,
    Tuple,
)

import pygame

from .config import (
    BAIT_LIFETIME,
    BAIT_RADIUS,
    BARRIER_CLOSED_HP,
    BARRIER_LIFETIME,
    EROSION_COLOR,
    EROSION_DRIP_FALL_SPEED,
    EROSION_DRIP_LAND_TIME,
    EROSION_FORM_DRIP,
    EROSION_FORM_SLOW,
    HINT_LIFETIME,
    IMP_BASE_SPEED_FAST,
    IMP_BASE_SPEED_SLOW,
    IMP_DEW_LIFETIME_FACTOR,
    IMP_DEW_RADIUS_FACTOR,
    IMP_DEW_SPEED_FACTOR,
    IMP_EXHAUSTED_INK,
    IMP_INK_MAX,
    IMP_LOOP_PATROL_RADIUS,
    IMP_LOOP_PERCEPTION_FACTOR,
    IMP_LOOP_SPEED_FACTOR,
    IMP_LONG_STROKE_LEN,
    IMP_MIN_STROKE_LEN,
    IMP_PATROL_SPEED_FACTOR,
    IMP_PERCEPTION_MAX,
    IMP_PERCEPTION_MIN,
    IMP_SPAWN_COOLDOWN,
    IMP_THORN_PAUSE_INTERVAL,
    IMP_THORN_PAUSE_TIME,
    IMP_THORN_RESIST_TIME,
    IMP_THORN_SPEED_FACTOR,
    INK,
    MOTE_IMP_INK,
    MOTE_LIFETIME,
    PAPER,
    RESIDUE_INK_LIFE,
    RESIDUE_STAIN_LIFE,
    SCREEN_HEIGHT,
    SCREEN_WIDTH,
    STROKE_DEW,
    STROKE_LOOP,
    STROKE_THORN,
    STROKE_WANDER,
    VERMILION,
    EROSION_MOTE_GROW,
    IMP_CONTEST_PAUSE,
    IMP_SEPARATION_DIST,
    IMP_SWIM_RADIUS,
    IMP_SWIM_STEER,
    IMP_SWIM_TIME,
)

from .utils import (
    blend,
    clamp,
    classify_stroke,
    lerp,
    point_in_polygon,
    point_segment_distance,
    polyline_length,
    smoothstep,
    stroke_curvature,
)

from .fonts import (
    FontBook,
)

from .art import (
    ArtFactory,
)

# 墨灵行为状态
IMP_STATE_WANDER: str = "wander"
IMP_STATE_SEEK: str = "seek"
IMP_STATE_FLEE: str = "flee"
IMP_STATE_CONFUSED: str = "confused"
IMP_STATE_EXHAUSTED: str = "exhausted"
IMP_STATE_PATROL: str = "patrol"

#: 墨灵诞生时浮出的字：四笔势各一个字；合墨的墨灵浮「合」
IMP_GLYPHS: Tuple[str, str, str, str] = (STROKE_WANDER, STROKE_LOOP, STROKE_DEW, STROKE_THORN)
#: 合墨后的墨灵种类名（不是笔势，只用于展示与统计）
IMP_KIND_MERGED: str = "合"


class InkImp:
    """墨灵：由玩家笔迹「活」过来的墨团。

    它不是一个可以直接操作的角色，而是一团会自己找光、躲墨蚀的墨迹。
    所有属性都由玩家下笔的方式决定（长度 / 曲率 / 速度），见 ``from_stroke``。

    :ivar pos: 头部位置
    :ivar vel: 速度向量
    :ivar trail: 最近的移动轨迹（用于绘制「拖墨」）
    :ivar ink: 体内墨量，决定寿命与状态
    :ivar fading: 若不为 ``None``，表示正在化墨淡出（剩余秒数）
    """

    def __init__(
        self,
        pos: Tuple[float, float],
        stroke_len: float,
        curvature: float,
        density: float,
        rng: random.Random,
        kind: str = STROKE_WANDER,
    ) -> None:
        self.rng = rng
        self.pos = pygame.math.Vector2(pos)
        angle = rng.uniform(0.0, math.tau)
        self.vel = pygame.math.Vector2(math.cos(angle), math.sin(angle)) * 30.0
        self.trail: List[Tuple[float, float]] = [(self.pos.x, self.pos.y)]

        # ---- 由笔迹推导出的属性 ----
        self.stroke_len: float = stroke_len
        self.curvature: float = clamp(curvature, 0.0, 1.0)
        self.density: float = clamp(density, 0.2, 1.0)
        size_norm = clamp((stroke_len - IMP_MIN_STROKE_LEN) / (IMP_LONG_STROKE_LEN - IMP_MIN_STROKE_LEN),
                          0.0, 1.0)
        self.size_norm: float = size_norm
        self.radius: float = lerp(8.5, 16.0, size_norm)          # 体型
        self.speed: float = lerp(IMP_BASE_SPEED_FAST, IMP_BASE_SPEED_SLOW, size_norm)
        self.perception: float = lerp(IMP_PERCEPTION_MIN, IMP_PERCEPTION_MAX, self.curvature)
        self.eat_radius: float = self.radius * 0.85                     # 吃光判定
        self.lifetime: float = lerp(24.0, 46.0, self.density)           # 寿命（秒）
        self.ink: float = IMP_INK_MAX * lerp(0.55, 1.0, self.density)   # 体内墨量
        self.ink_drain: float = self.ink / self.lifetime                # 每秒消耗

        self.age: float = 0.0
        self.fading: Optional[float] = None
        self.dead: bool = False
        self.eaten: bool = False
        self.ate_this_frame: bool = False
        self.expired_this_frame: bool = False
        self.state: str = IMP_STATE_WANDER
        self.state_timer: float = 0.0
        self.wander_angle: float = angle
        self.wobble_phase: float = rng.uniform(0.0, math.tau)
        self.target: Optional[object] = None
        #: 本帧吃掉的光点位置（供游戏层记分、生成粒子与生态图）
        self.last_eaten_pos: Optional[Tuple[float, float]] = None

        # ---- 笔势决定个性（在基础属性算完之后统一调整） ----
        self.kind: str = kind if kind in IMP_GLYPHS else STROKE_WANDER
        if self.kind == STROKE_LOOP:
            self.speed *= IMP_LOOP_SPEED_FACTOR
            self.perception *= IMP_LOOP_PERCEPTION_FACTOR
        elif self.kind == STROKE_DEW:
            self.radius *= IMP_DEW_RADIUS_FACTOR
            self.eat_radius = self.radius * 0.85
            self.speed *= IMP_DEW_SPEED_FACTOR
            self.lifetime *= IMP_DEW_LIFETIME_FACTOR
        elif self.kind == STROKE_THORN:
            self.speed *= IMP_THORN_SPEED_FACTOR
        # 寿命变了，墨量消耗速率要跟着重算
        self.ink_drain = self.ink / max(1.0, self.lifetime)
        #: 纸面事件（纸裂）用的基准速度；游戏层会临时改写 ``speed``
        self.base_speed: float = self.speed
        #: 诞生时浮出的字（游 / 环 / 露 / 棘）
        self.glyph: str = self.kind

        # ---- 互动与演出用的小状态 ----
        #: 环灵巡逻的圆心与半径
        self.patrol_center: pygame.math.Vector2 = self.pos.copy()
        self.patrol_angle: float = rng.uniform(0.0, math.tau)
        self.patrol_radius: float = rng.uniform(*IMP_LOOP_PATROL_RADIUS)
        #: 棘灵走走停停：moving 为 False 时原地停顿
        self.moving: bool = True
        self.pause_phase: float = 0.0
        #: 被墨蚀碰到后的抵抗倒计时（棘灵专用，1 秒内不会被吞）
        self.resist_timer: float = 0.0
        #: 露灵吃掉光点时炸开朱红的标记，由游戏层读取
        self.flare_this_frame: bool = False
        self.flare_pos: Optional[Tuple[float, float]] = None
        #: 并游计时与合墨时的光晕
        self.swim_timer: float = 0.0
        self.merge_glow: float = 0.0
        #: 低生态时尾迹会变短，由游戏层每帧调整
        self.trail_limit: int = 26

    # ------------------------------------------------------------------ #
    # 构造
    # ------------------------------------------------------------------ #
    @classmethod
    def from_stroke(
        cls,
        points: Sequence[Sequence[float]],
        draw_duration: float,
        rng: random.Random,
        kind: Optional[str] = None,
    ) -> "InkImp":
        """根据一笔画出的轨迹创建墨灵。

        proposal.md 的属性映射在这里落地：

        * 长度短 → 体型小、速度快、吃光判定小；
        * 长度长 → 体型大、速度慢、判定宽；
        * 曲率高 → 感知范围大，更会绕开危险；
        * 画得慢 → 墨浓、寿命长、墨量多；
        * 画得快 → 墨淡、寿命短、消耗低。

        笔势（游 / 环 / 露 / 棘）不传时由 :func:`inkelf.utils.classify_stroke`
        根据轨迹形状自动判定。

        :param points: 笔迹点序列
        :type points: Sequence[Sequence[float]]
        :param draw_duration: 这一笔花费的时间（秒）
        :type draw_duration: float
        :param rng: 随机数发生器
        :type rng: random.Random
        :param kind: 笔势（``STROKE_*``）；``None`` 表示自动识别
        :type kind: Optional[str]
        :return: 新生的墨灵
        :rtype: InkImp
        """
        stroke_len = polyline_length(points)
        curvature = stroke_curvature(points)
        px_per_second = stroke_len / max(0.08, draw_duration)
        density = clamp(1.0 - px_per_second / 1500.0, 0.22, 1.0)
        head = points[-1] if points else (SCREEN_WIDTH / 2, SCREEN_HEIGHT / 2)
        if not kind:
            kind = classify_stroke(points)
        # 稍微从笔尖往里挪一点，让墨灵「从笔迹里浮出来」
        return cls(head, stroke_len, curvature, density, rng, kind)

    # ------------------------------------------------------------------ #
    # 状态
    # ------------------------------------------------------------------ #
    @property
    def alive(self) -> bool:
        """是否仍然活着（不在淡出、也没有被吞）。"""
        return (not self.dead) and (self.fading is None or self.fading > 0.0)

    @property
    def exhausted(self) -> bool:
        """是否处于衰竭状态。"""
        return self.ink < IMP_EXHAUSTED_INK

    def consume(self) -> None:
        """被墨蚀吞掉：进入「紫黑包裹」的短促退场（0.22 秒），由游戏层在移除时爆墨。"""
        if self.eaten:
            return
        self.eaten = True
        self.fading = 0.22
        self.dead = False

    def begin_fade(self) -> None:
        """寿命耗尽，开始化成一团淡墨。"""
        if self.eaten:  # 已经被吞的墨灵不再走「化成淡墨」的演出
            return
        self.fading = 2.0
        self.expired_this_frame = True

    # ------------------------------------------------------------------ #
    # 每帧更新
    # ------------------------------------------------------------------ #
    @classmethod
    def merged(cls, first: "InkImp", second: "InkImp", rng: random.Random) -> "InkImp":
        """合墨：两只墨量都很足的墨灵融合成一只更大的「合灵」。

        proposal.md 里这是稀有事件：每局最多一次，融合后体型更大、
        吃光判定更宽、寿命取平均、速度略慢。

        :param first: 第一只墨灵
        :type first: InkImp
        :param second: 第二只墨灵
        :type second: InkImp
        :param rng: 随机数发生器
        :type rng: random.Random
        :return: 融合后的墨灵
        :rtype: InkImp
        """
        middle = (first.pos + second.pos) * 0.5
        stroke_len = max(first.stroke_len, second.stroke_len) * 1.15
        curvature = (first.curvature + second.curvature) * 0.5
        density = max(first.density, second.density)
        merged = cls(middle, stroke_len, curvature, density, rng, STROKE_WANDER)
        # 合灵的体型与判定都比普通墨灵大一圈
        merged.radius = max(first.radius, second.radius) * 1.35
        merged.eat_radius = merged.radius * 1.05
        merged.lifetime = (first.lifetime + second.lifetime) * 0.5
        merged.speed = min(first.speed, second.speed) * 0.92
        merged.ink = max(first.ink, second.ink)
        merged.ink_drain = merged.ink / max(1.0, merged.lifetime)
        merged.kind = IMP_KIND_MERGED
        merged.glyph = IMP_KIND_MERGED
        merged.merge_glow = 1.2
        merged.trail_limit = 34
        return merged

    def update(
        self,
        dt: float,
        motes: Sequence["LightMote"],
        baits: Sequence["Bait"],
        erosions: Sequence["InkErosion"],
        bounds: pygame.Rect,
        lure: Optional[Tuple[pygame.math.Vector2, float]] = None,
    ) -> None:
        """推进墨灵的感知、转向、进食与墨量衰减。

        :param dt: 帧间隔（秒）
        :type dt: float
        :param motes: 当前所有光点
        :type motes: Sequence[LightMote]
        :param baits: 当前所有朱砂诱饵
        :type baits: Sequence[Bait]
        :param erosions: 当前所有墨蚀
        :type erosions: Sequence[InkErosion]
        :param bounds: 可活动区域
        :type bounds: pygame.Rect
        :param lure: 纸面事件「落朱」的大朱砂 ``(位置, 吸引半径)``，没有则为 ``None``
        :type lure: Optional[Tuple[pygame.math.Vector2, float]]
        """
        self.age += dt
        self.ate_this_frame = False
        self.flare_this_frame = False
        if self.resist_timer > 0.0:
            self.resist_timer = max(0.0, self.resist_timer - dt)
        if self.merge_glow > 0.0:
            self.merge_glow = max(0.0, self.merge_glow - dt)

        # ---- 淡出阶段：不再进食、缓慢漂移 ----
        if self.fading is not None:
            self.fading -= dt
            self.pos += self.vel * dt * 0.25
            self.vel *= math.exp(-1.2 * dt)
            if self.fading <= 0.0:
                self.dead = True
            return

        # ---- 墨量衰减 ----
        self.ink -= self.ink_drain * dt
        if self.ink <= 0.0:
            self.ink = 0.0
            self.begin_fade()
            return

        # ---- 碰到光点就吸收：不论在逃、在巡逻、在争食还是在发愣 ----
        # 放在状态分支之前，困惑、衰竭、巡逻时的墨灵也会顺手吃掉身下的光点；
        # 只有刚诞生的 1.5 秒例外（还没「学会吃东西」）。
        if self.age >= IMP_SPAWN_COOLDOWN:
            for mote in motes:
                if not mote.alive:
                    continue
                if self.pos.distance_to(mote.pos) < self.eat_radius + mote.radius:
                    self._eat(mote)
                    break

        # ---- 困惑：朱砂刚散，墨灵会愣一下再走 ----
        if self.state == IMP_STATE_CONFUSED and self.state_timer > 0.0:
            self.state_timer -= dt
            self.vel *= math.exp(-3.0 * dt)
            self.pos += self.vel * dt * 0.25
            if self.state_timer <= 0.0:
                self.state = IMP_STATE_WANDER
            return

        # ---- 朱砂诱惑：压过对墨蚀的恐惧 ----
        attractor: Optional[pygame.math.Vector2] = None
        bait: Optional["Bait"] = None
        if lure is not None and self.pos.distance_to(lure[0]) < lure[1]:
            # 纸面事件「落朱」：所有墨灵都被那大颗朱砂吸引
            attractor = lure[0]
        else:
            bait = self._nearest_bait(baits)
            if bait is not None:
                attractor = bait.pos

        desired: Optional[pygame.math.Vector2] = None
        if attractor is not None:
            # 朱砂面前，墨灵顾不上怕墨蚀，会直直地扑过去
            self.state = IMP_STATE_SEEK
            self.target = bait
            to_attractor = attractor - self.pos
            if to_attractor.length_squared() > 1e-6:
                desired = to_attractor.normalize()
        else:
            # ---- 危险感知：附近有墨蚀就逃 ----
            nearest_threat: Optional["InkErosion"] = None
            nearest_threat_dist = float("inf")
            for erosion in erosions:
                if not erosion.alive:
                    continue
                dist = self.pos.distance_to(erosion.pos)
                if dist < nearest_threat_dist:
                    nearest_threat_dist = dist
                    nearest_threat = erosion
            if (nearest_threat is not None
                    and nearest_threat_dist < self.perception + nearest_threat.radius
                    and nearest_threat_dist > 1e-3):
                away = (self.pos - nearest_threat.pos)
                flee_vec = away.normalize() if away.length_squared() > 1e-6 else pygame.math.Vector2(1, 0)
                self.state = IMP_STATE_FLEE
                self.target = None
                desired = flee_vec
            else:
                mote = self._nearest_mote(motes, skip_farthest=(self.kind == STROKE_LOOP))
                if mote is not None:
                    self.state = IMP_STATE_SEEK
                    self.target = mote
                    to_target = mote.pos - self.pos
                    if to_target.length_squared() > 1e-6:
                        desired = to_target.normalize()
                else:
                    desired = self._idle_behavior(dt)

        if self.exhausted and self.state != IMP_STATE_CONFUSED:
            self.state = IMP_STATE_EXHAUSTED

        # ---- 转向 ----
        if desired is not None and desired.length_squared() > 1e-6:
            desired = desired.normalize()
            # 边界回避：靠近纸边时往内拐
            margin = 46.0
            if self.pos.x < bounds.left + margin:
                desired += pygame.math.Vector2(1.0, 0.0) * (1.0 - max(0.0, self.pos.x - bounds.left) / margin)
            if self.pos.x > bounds.right - margin:
                desired += pygame.math.Vector2(-1.0, 0.0) * (1.0 - max(0.0, bounds.right - self.pos.x) / margin)
            if self.pos.y < bounds.top + margin:
                desired += pygame.math.Vector2(0.0, 1.0) * (1.0 - max(0.0, self.pos.y - bounds.top) / margin)
            if self.pos.y > bounds.bottom - margin:
                desired += pygame.math.Vector2(0.0, -1.0) * (1.0 - max(0.0, bounds.bottom - self.pos.y) / margin)
            if desired.length_squared() > 1e-6:
                desired = desired.normalize()

            # 棘灵走走停停：画的是折线，动起来也一顿一顿的
            if self.kind == STROKE_THORN and self.state != IMP_STATE_FLEE:
                self.pause_phase += dt
                if self.moving:
                    if self.pause_phase >= IMP_THORN_PAUSE_INTERVAL:
                        self.moving = False
                        self.pause_phase = 0.0
                elif self.pause_phase >= IMP_THORN_PAUSE_TIME:
                    self.moving = True
                    self.pause_phase = 0.0

            speed = self.speed
            if not self.moving:
                speed = 0.0
            if self.state == IMP_STATE_EXHAUSTED:
                speed *= 0.55
            if self.state == IMP_STATE_CONFUSED:
                speed *= 0.2
            if self.state == IMP_STATE_PATROL:
                speed *= IMP_PATROL_SPEED_FACTOR
            # 逃跑时用「收得紧」的姿态：稍微加速一点点
            if self.state == IMP_STATE_FLEE:
                speed *= 1.12

            target_vel = desired * speed
            # 用指数平滑转向，避免墨灵像箭头一样生硬
            self.vel += (target_vel - self.vel) * clamp(dt * 3.0, 0.0, 1.0)
        else:
            self.vel *= math.exp(-2.4 * dt)

        # ---- 游动的轻微摆动，让轨迹像水里的墨 ----
        wobble = math.sin(self.age * 2.1 + self.wobble_phase) * 0.22
        if self.vel.length_squared() > 1e-4:
            perpendicular = pygame.math.Vector2(-self.vel.y, self.vel.x).normalize()
            self.pos += self.vel * dt + perpendicular * (wobble * 12.0 * dt)
        else:
            self.pos += self.vel * dt

        # ---- 限制在纸面内 ----
        if self.pos.x < bounds.left + 10:
            self.pos.x = bounds.left + 10
            self.vel.x = abs(self.vel.x) * 0.6
        elif self.pos.x > bounds.right - 10:
            self.pos.x = bounds.right - 10
            self.vel.x = -abs(self.vel.x) * 0.6
        if self.pos.y < bounds.top + 10:
            self.pos.y = bounds.top + 10
            self.vel.y = abs(self.vel.y) * 0.6
        elif self.pos.y > bounds.bottom - 10:
            self.pos.y = bounds.bottom - 10
            self.vel.y = -abs(self.vel.y) * 0.6

        # ---- 贴边时把游荡/巡逻的方向拨回纸面内侧，别一直蹭着边角 ----
        edge_margin = 56.0
        inward = pygame.math.Vector2(0.0, 0.0)
        if self.pos.x < bounds.left + edge_margin:
            inward.x += 1.0
        if self.pos.x > bounds.right - edge_margin:
            inward.x -= 1.0
        if self.pos.y < bounds.top + edge_margin:
            inward.y += 1.0
        if self.pos.y > bounds.bottom - edge_margin:
            inward.y -= 1.0
        if inward.length_squared() > 0.0:
            inward = inward.normalize()
            if self.state in (IMP_STATE_WANDER, IMP_STATE_CONFUSED):
                self.wander_angle = math.atan2(inward.y, inward.x) + self.rng.uniform(-0.6, 0.6)
            if self.kind == STROKE_LOOP:
                self.patrol_center += inward * 60.0 * dt
                self.patrol_center.x = clamp(self.patrol_center.x, bounds.left + 60.0, bounds.right - 60.0)
                self.patrol_center.y = clamp(self.patrol_center.y, bounds.top + 60.0, bounds.bottom - 60.0)

        # ---- 轨迹 ----
        if not self.trail or math.hypot(self.pos.x - self.trail[-1][0],
                                        self.pos.y - self.trail[-1][1]) > 4.0:
            self.trail.append((self.pos.x, self.pos.y))
            if len(self.trail) > self.trail_limit:
                self.trail.pop(0)

    def _idle_behavior(self, dt: float) -> pygame.math.Vector2:
        """没有目标时的行为：先困惑，再巡逻（环灵）或游荡。

        :param dt: 帧间隔（秒）
        :type dt: float
        :return: 期望的移动方向（零向量表示原地不动）
        :rtype: pygame.math.Vector2
        """
        # 目标刚刚消失 → 短暂困惑，顿一下再走
        if self.state == IMP_STATE_SEEK and self.state_timer <= 0.0:
            self.state = IMP_STATE_CONFUSED
            self.state_timer = 0.5
            self.target = None
        if self.state == IMP_STATE_CONFUSED:
            self.state_timer -= dt
            if self.state_timer <= 0.0:
                self.state = IMP_STATE_WANDER
            return pygame.math.Vector2(0.0, 0.0)

        # 环灵：绕着出生点慢慢巡逻，像守着自家一方砚台
        if self.kind == STROKE_LOOP:
            self.state = IMP_STATE_PATROL
            self.patrol_angle += 0.85 * dt
            around = self.patrol_center + pygame.math.Vector2(
                math.cos(self.patrol_angle), math.sin(self.patrol_angle)
            ) * self.patrol_radius
            to_around = around - self.pos
            if to_around.length_squared() > 1e-6:
                return to_around.normalize()
            return pygame.math.Vector2(0.0, 0.0)

        # 其余墨灵无目标时就漫无目的地游荡
        self.state = IMP_STATE_WANDER
        self.wander_angle += self.rng.uniform(-2.2, 2.2) * dt
        return pygame.math.Vector2(math.cos(self.wander_angle), math.sin(self.wander_angle))

    def _nearest_mote(
        self,
        motes: Sequence["LightMote"],
        skip_farthest: bool = False,
    ) -> Optional["LightMote"]:
        """在感知范围内寻找最近的光点。

        环灵「守点」的性格让它们不去抢最远的那一粒光点，
        所以 ``skip_farthest=True`` 时会先排除感知范围内最远的光点。

        :param motes: 所有光点
        :type motes: Sequence[LightMote]
        :param skip_farthest: 是否排除感知范围内最远的光点（环灵专用）
        :type skip_farthest: bool
        :return: 最近的光点或 ``None``
        :rtype: Optional[LightMote]
        """
        visible = [mote for mote in motes if mote.alive and
                   self.pos.distance_to(mote.pos) < self.perception]
        if skip_farthest and len(visible) > 1:
            farthest = max(visible, key=lambda m: self.pos.distance_to(m.pos))
            visible = [mote for mote in visible if mote is not farthest]
        best: Optional["LightMote"] = None
        best_dist = math.inf
        for mote in visible:
            dist = self.pos.distance_to(mote.pos)
            if dist < best_dist:
                best_dist = dist
                best = mote
        return best

    def _nearest_bait(self, baits: Sequence["Bait"]) -> Optional["Bait"]:
        """在朱砂诱饵的吸引半径内寻找最近的一颗。

        :param baits: 所有诱饵
        :type baits: Sequence[Bait]
        :return: 最近的诱饵或 ``None``
        :rtype: Optional[Bait]
        """
        best: Optional["Bait"] = None
        best_dist = math.inf
        for bait in baits:
            if not bait.alive:
                continue
            dist = self.pos.distance_to(bait.pos)
            if dist < bait.lure_radius and dist < best_dist:
                best_dist = dist
                best = bait
        return best

    def _eat(self, mote: "LightMote") -> None:
        """吃掉一个光点：补充墨量并标记事件。

        露灵吃掉光点时会炸开一小片朱红（``flare_this_frame``），
        由游戏层负责生成朱红粒子并临时吸引其他墨灵。

        :param mote: 被吃掉的光点
        :type mote: LightMote
        """
        mote.alive = False
        self.last_eaten_pos = (mote.pos.x, mote.pos.y)
        self.ink = min(IMP_INK_MAX, self.ink + MOTE_IMP_INK)
        self.ate_this_frame = True
        self.state = IMP_STATE_SEEK
        if self.kind == STROKE_DEW:
            self.flare_this_frame = True
            self.flare_pos = (mote.pos.x, mote.pos.y)

    # ------------------------------------------------------------------ #
    # 绘制
    # ------------------------------------------------------------------ #
    def draw(self, surface: pygame.Surface, art: ArtFactory) -> None:
        """画出墨灵：一条由浓到淡的拖墨 + 一枚墨团。

        :param surface: 目标画布
        :type surface: pygame.Surface
        :param art: 美术资源工厂
        :type art: ArtFactory
        """
        fade = 1.0
        if self.fading is not None:
            # 寿命淡出用 2 秒，被吞的包裹演出只有 0.22 秒，归一化窗口要区分开
            fade_window = 0.22 if self.eaten else 2.0
            fade = clamp(self.fading / fade_window, 0.0, 1.0)
        alpha_scale = 0.62 if self.state == IMP_STATE_EXHAUSTED else 1.0
        alpha_scale *= fade

        # ---- 被吞：先被紫黑色的墨团裹住 ----
        if self.eaten:
            art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 1.75,
                          EROSION_COLOR, alpha=int(170 * fade), irregular=0.28)

        # ---- 合灵：身上留着合墨时的一圈朱红光 ----
        if self.merge_glow > 0.0 and not self.eaten:
            glow = clamp(self.merge_glow / 1.2, 0.0, 1.0)
            art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 2.4,
                          VERMILION, alpha=int(80 * glow), irregular=0.3)

        # ---- 环灵：脚下一圈极淡的巡逻轨迹，暗示它在守点 ----
        if self.kind == STROKE_LOOP and not self.eaten:
            ring_color = blend(PAPER, INK, 0.10 * fade)
            pygame.draw.circle(
                surface,
                ring_color,
                (int(self.patrol_center.x), int(self.patrol_center.y)),
                int(self.patrol_radius),
                1,
            )

        blob_color = EROSION_COLOR if self.eaten else INK

        # ---- 拖墨 ----
        count = len(self.trail)
        for index, point in enumerate(self.trail):
            t = index / max(1, count - 1)
            radius = self.radius * (0.25 + 0.75 * t)
            alpha = int((18 + 150 * t * t) * alpha_scale)
            if alpha <= 2:
                continue
            art.draw_blob(surface, point, radius, blob_color, alpha=alpha, irregular=0.2)

        # ---- 墨团本体 ----
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 1.15, blob_color,
                      alpha=int(230 * alpha_scale), irregular=0.14)
        # ---- 墨色更浓的内核 ----
        core_color = (24, 20, 32) if self.eaten else (12, 11, 10)
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 0.55, core_color,
                      alpha=int(150 * alpha_scale), irregular=0.1)
        # ---- 一滴飞散的墨点，增加「活着」的感觉 ----
        phase = self.age * 3.0 + self.wobble_phase
        speck = (self.pos.x + math.cos(phase) * self.radius * 1.6,
                 self.pos.y + math.sin(phase * 1.3) * self.radius * 1.2)
        art.draw_blob(surface, speck, self.radius * 0.28, blob_color, alpha=int(120 * alpha_scale))

    # ------------------------------------------------------------------ #
    # 调试信息
    # ------------------------------------------------------------------ #
    def __repr__(self) -> str:  # pragma: no cover - 仅调试用
        return (f"<InkImp state={self.state} ink={self.ink:.1f} "
                f"len={self.stroke_len:.0f} curv={self.curvature:.2f}>")


class LightMote:
    """光点：纸面上自然浮现的一粒朱红光，是墨灵的食物。

    :ivar pos: 位置
    :ivar age: 已存在时间
    :ivar life: 总寿命
    :ivar alive: 是否仍然存在
    """

    def __init__(self, pos: Tuple[float, float], rng: random.Random) -> None:
        self.pos = pygame.math.Vector2(pos)
        self.age = 0.0
        self.life = MOTE_LIFETIME
        self.radius = 4.4
        self.phase = rng.uniform(0.0, math.tau)
        self.alive = True

    def update(self, dt: float) -> None:
        """推进光点的呼吸与寿命。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.age += dt
        if self.age >= self.life:
            self.alive = False

    def draw(self, surface: pygame.Surface, art: ArtFactory) -> None:
        """画出一粒带呼吸感的朱红光点。

        :param surface: 目标画布
        :type surface: pygame.Surface
        :param art: 美术资源工厂
        :type art: ArtFactory
        """
        pulse = 0.5 + 0.5 * math.sin(self.age * 2.6 + self.phase)
        # 快消失时整体淡出
        remaining = self.life - self.age
        fade = clamp(remaining / 1.8, 0.0, 1.0)
        glow_radius = 20.0 + 6.0 * pulse
        art.draw_blob(surface, (self.pos.x, self.pos.y), glow_radius, VERMILION,
                      alpha=int(26 * fade), irregular=0.0)
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * (1.0 + 0.18 * pulse),
                      VERMILION, alpha=int(225 * fade), irregular=0.08)
        # 中心留一点更亮的高光，像一粒朱砂
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 0.42,
                      (232, 128, 106), alpha=int(200 * fade), irregular=0.0)


class InkErosion:
    """墨蚀：从纸的边缘渗进来的紫黑色墨团，会吞掉墨灵、磨断屏障。

    :ivar pos: 中心位置
    :ivar radius: 当前半径
    :ivar alive: 是否仍然存在（胜利时会整体退潮）
    """

    def __init__(
        self,
        pos: Tuple[float, float],
        radius: float,
        rng: random.Random,
        form: str = EROSION_FORM_SLOW,
        bounds: Optional[pygame.Rect] = None,
    ) -> None:
        """创建一团墨蚀。

        :param pos: 初始位置（滴蚀时表示落点）
        :type pos: Tuple[float, float]
        :param radius: 初始半径
        :type radius: float
        :param rng: 随机数发生器
        :type rng: random.Random
        :param form: 形态，``EROSION_FORM_SLOW``（漫蚀）或 ``EROSION_FORM_DRIP``（滴蚀）
        :type form: str
        :param bounds: 纸面区域，滴蚀需要从纸面上方落下
        :type bounds: Optional[pygame.Rect]
        """
        self.pos = pygame.math.Vector2(pos)
        self.radius = radius
        self.base_radius = radius
        self.rng = rng
        self.form = form
        self.age = 0.0
        self.phase = rng.uniform(0.0, math.tau)
        self.spin = rng.uniform(-0.6, 0.6)
        self.alive = True
        self.retreating = False
        self.speed = rng.uniform(9.0, 24.0)
        #: 纸面事件（纸裂）用的基准速度；游戏层会临时改写 ``speed``
        self.base_speed: float = self.speed
        #: 被开放屏障弹开的次数，累计到 ``EROSION_BOUNCE_LIMIT`` 就消散
        self.bounces: int = 0
        #: 距离下一次可以被弹开还有多久（防止同一瞬间重复计数）
        self.bounce_cd: float = 0.0
        #: 身在闭合屏障内部时由游戏层刷新；> 0 表示正在减速
        self.slow_timer: float = 0.0
        # 墨蚀没有目标时朝纸心慢慢漂
        center = pygame.math.Vector2(SCREEN_WIDTH / 2, SCREEN_HEIGHT / 2)
        direction = center - self.pos
        self.heading = direction.normalize() if direction.length_squared() > 1e-6 else pygame.math.Vector2(1, 0)
        #: 追得最近的光点或墨灵，每秒换一次目标
        self.target: Optional[pygame.math.Vector2] = None
        self.target_timer: float = 0.0
        #: 滴蚀：从纸面上方落下，落地停留一会儿再扩散
        self.landed: bool = form != EROSION_FORM_DRIP
        self.land_y: float = float(self.pos.y)
        self.land_timer: float = 0.0
        self.ripple: float = 0.0
        if form == EROSION_FORM_DRIP and bounds is not None:
            self.pos.y = float(bounds.top) - 70.0
            self.land_y = float(bounds.top) + rng.uniform(90.0, 240.0)
            self.radius = 0.0
            self.landed = False

    def grow(self, amount: float = EROSION_MOTE_GROW) -> None:
        """吞掉光点后变大一圈。

        :param amount: 基础半径的增量
        :type amount: float
        """
        self.base_radius = min(76.0, self.base_radius + amount)

    def update(
        self,
        dt: float,
        bounds: pygame.Rect,
        motes: Sequence["LightMote"] = (),
        imps: Sequence["InkImp"] = (),
    ) -> None:
        """推进墨蚀的漂移、脉动、滴落与退潮。

        :param dt: 帧间隔（秒）
        :type dt: float
        :param bounds: 纸面区域
        :type bounds: pygame.Rect
        :param motes: 光点，用于挑选吞噬目标
        :type motes: Sequence[LightMote]
        :param imps: 墨灵，用于挑选吞噬目标
        :type imps: Sequence[InkImp]
        """
        self.age += dt
        self.bounce_cd = max(0.0, self.bounce_cd - dt)
        self.slow_timer = max(0.0, self.slow_timer - dt)
        if self.retreating:
            # 胜利演出：墨蚀一边缩一边退到纸边
            self.radius = max(0.0, self.radius - 26.0 * dt)
            self.pos += self.heading * -30.0 * dt
            if self.radius <= 0.5:
                self.alive = False
            return

        # ---- 滴蚀：先垂直落下，落地后还要安静地晕开一会儿 ----
        if not self.landed:
            self.pos.y += EROSION_DRIP_FALL_SPEED * dt
            if self.pos.y >= self.land_y:
                self.pos.y = self.land_y
                self.landed = True
                self.ripple = 1.0
                self.radius = self.base_radius * 0.34
            return
        if self.form == EROSION_FORM_DRIP:
            self.ripple = max(0.0, self.ripple - 2.2 * dt)
            self.land_timer += dt
            if self.land_timer < EROSION_DRIP_LAND_TIME:
                self.radius = min(self.base_radius, self.radius + 10.0 * dt)
                return

        # ---- 漫蚀：追最近的光点或墨灵，没有目标就朝纸心飘 ----
        self.phase += self.spin * dt
        self.target_timer -= dt
        if self.target is None or self.target_timer <= 0.0:
            self.target = self._pick_target(motes, imps)
            self.target_timer = 1.2
        if self.target is not None:
            desired = self.target - self.pos
        else:
            desired = pygame.math.Vector2(SCREEN_WIDTH / 2, SCREEN_HEIGHT / 2) - self.pos
        if desired.length_squared() > 1e-6:
            want = desired.normalize() + pygame.math.Vector2(-self.heading.y, self.heading.x) * (
                math.sin(self.phase) * 0.45
            )
            if want.length_squared() > 1e-6:
                want = want.normalize()
            self.heading += (want - self.heading) * clamp(dt * 0.9, 0.0, 1.0)
            if self.heading.length_squared() > 1e-6:
                self.heading = self.heading.normalize()
        self.pos += self.heading * self.speed * dt
        # 脉动（让紫黑的边缘像在「呼吸」）
        self.radius = self.base_radius * (1.0 + 0.06 * math.sin(self.age * 2.2 + self.phase))

    def _pick_target(
        self,
        motes: Sequence["LightMote"],
        imps: Sequence["InkImp"],
    ) -> Optional[pygame.math.Vector2]:
        """挑一个附近的光点或墨灵作为吞噬目标。

        墨蚀不会追得太远，离得最近的猎物才值得挪动。

        :param motes: 光点
        :type motes: Sequence[LightMote]
        :param imps: 墨灵
        :type imps: Sequence[InkImp]
        :return: 目标位置或 ``None``
        :rtype: Optional[pygame.math.Vector2]
        """
        best: Optional[pygame.math.Vector2] = None
        best_dist = 560.0
        for mote in motes:
            if not mote.alive:
                continue
            dist = self.pos.distance_to(mote.pos)
            if dist < best_dist:
                best_dist = dist
                best = mote.pos.copy()
        for imp in imps:
            if not imp.alive or imp.eaten:
                continue
            dist = self.pos.distance_to(imp.pos)
            # 墨灵更「香」一点，优先级相当于拉近 80 像素
            if dist - 80.0 < best_dist:
                best_dist = dist - 80.0
                best = imp.pos.copy()
        return best

    def draw(self, surface: pygame.Surface, art: ArtFactory) -> None:
        """画出一团紫黑墨蚀：滴蚀先画落下的墨滴，落地后再摊开。

        :param surface: 目标画布
        :type surface: pygame.Surface
        :param art: 美术资源工厂
        :type art: ArtFactory
        """
        # ---- 还在下落的墨滴 ----
        if not self.landed:
            tail = (self.pos.x, self.pos.y - 34.0)
            pygame.draw.line(surface, blend(PAPER, EROSION_COLOR, 0.5),
                             (int(tail[0]), int(tail[1])),
                             (int(self.pos.x), int(self.pos.y)), 5)
            art.draw_blob(surface, (self.pos.x, self.pos.y), 8.0,
                          EROSION_COLOR, alpha=200, irregular=0.12)
            return

        if self.radius <= 1.0:
            return
        fade = clamp(self.radius / max(1.0, self.base_radius), 0.0, 1.0)
        # ---- 落地涟漪 ----
        if self.ripple > 0.0:
            ring_radius = int(self.base_radius * (1.0 + 1.6 * (1.0 - self.ripple)))
            pygame.draw.circle(surface, blend(PAPER, EROSION_COLOR, 0.4),
                               (int(self.pos.x), int(self.pos.y)), ring_radius, 2)
        # 触须：朝外渗出的小细线
        for index in range(5):
            angle = self.spin * 2.0 + index * math.tau / 5.0 + self.age * 0.2
            length = self.radius * (1.15 + 0.25 * math.sin(self.age + index))
            tip = (self.pos.x + math.cos(angle) * length,
                   self.pos.y + math.sin(angle) * length)
            pygame.draw.line(surface, blend(PAPER, EROSION_COLOR, 0.55),
                             (int(self.pos.x), int(self.pos.y)),
                             (int(tip[0]), int(tip[1])), 2)
        # 主墨团
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 1.35,
                      EROSION_COLOR, alpha=int(70 * fade), irregular=0.3)
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius,
                      EROSION_COLOR, alpha=int(190 * fade), irregular=0.26)
        # 内核更深
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 0.62,
                      (38, 33, 49), alpha=int(210 * fade), irregular=0.2)
        # 中心一点极暗，像吞光的黑洞
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * 0.3,
                      (24, 21, 33), alpha=int(220 * fade), irregular=0.15)


class Barrier:
    """屏障：玩家画下的一道墨线，有两种完全不同的用法。

    * **不闭合的线**：像一道堤坝。墨蚀撞上来会被弹开，同一道线被墨蚀
      碰到两次就碎成墨屑；同一团墨蚀被弹开三次，会直接消散。
    * **闭合的圈**：像一个墨笼。墨蚀在圈内速度变慢，圈本身有 100 点血，
      圈内每多一团墨蚀，每秒就多扣 1.5 点血，血尽即散。

    两种屏障都只存在 10 秒；血量与剩余时间都不在界面上显示，只靠线条
    在最后 1.2 秒变淡来暗示。

    :ivar points: 节点坐标（闭合时末尾重复首点，方便按线段遍历）
    :ivar closed: 是否为闭合圈
    :ivar hp: 剩余血量（只有闭合屏障有意义）
    :ivar life: 剩余存在时间（秒）
    :ivar contacts: 被墨蚀接触的次数（只有开放屏障用于计数）
    """

    def __init__(self, points: Sequence[Sequence[float]], closed: bool = False) -> None:
        """创建一道屏障。

        :param points: 重采样后的节点坐标
        :type points: Sequence[Sequence[float]]
        :param closed: 笔迹是否首尾相接、围成一个圈
        :type closed: bool
        """
        self.points: List[Tuple[float, float]] = [(float(p[0]), float(p[1])) for p in points]
        if closed and len(self.points) >= 3:
            # 首尾接上：末点重复首点，之后所有遍历都按「线段列表」处理
            first, last = self.points[0], self.points[-1]
            if math.hypot(first[0] - last[0], first[1] - last[1]) > 0.5:
                self.points.append(first)
        self.closed: bool = bool(closed) and len(self.points) >= 4
        self.hp: float = BARRIER_CLOSED_HP if self.closed else 0.0
        self.life: float = BARRIER_LIFETIME
        self.age: float = 0.0
        self.contacts: int = 0
        self.alive: bool = True
        # 闭合屏障的「圈内淡墨」贴图，第一次绘制时才生成（避免测试环境没有显示表面）
        self._wash: Optional[pygame.Surface] = None
        self._wash_rect: pygame.Rect = pygame.Rect(0, 0, 1, 1)

    @property
    def length(self) -> float:
        """屏障总长度（像素）。"""
        return polyline_length(self.points)

    @property
    def solid(self) -> bool:
        """是否还存在且至少有两个节点。"""
        return self.alive and len(self.points) >= 2

    @property
    def fade(self) -> float:
        """剩余寿命带来的淡出系数：最后 1.2 秒逐渐变淡。"""
        return clamp(self.life / 1.2, 0.0, 1.0)

    def update(self, dt: float) -> None:
        """推进屏障寿命；10 秒一到自动消失（血量不显示在界面上）。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.age += dt
        self.life -= dt
        if self.life <= 0.0:
            self.life = 0.0
            self.alive = False

    def contains(self, point: Sequence[float]) -> bool:
        """判断一个点是否落在闭合屏障围出的圈内。

        :param point: 待判断的位置
        :type point: Sequence[float]
        :return: 是否在圈内；开放屏障永远返回 ``False``
        :rtype: bool
        """
        return self.closed and point_in_polygon(point, self.points)

    def push_out(self, pos: pygame.math.Vector2, radius: float) -> Optional[pygame.math.Vector2]:
        """把一个圆形实体推到屏障之外。

        :param pos: 实体位置
        :type pos: pygame.math.Vector2
        :param radius: 实体半径
        :type radius: float
        :return: 需要施加到实体上的位移；不需要推挤时返回 ``None``
        :rtype: Optional[pygame.math.Vector2]
        """
        best_push: Optional[pygame.math.Vector2] = None
        best_dist = float("inf")
        for index in range(1, len(self.points)):
            a = self.points[index - 1]
            b = self.points[index]
            dist = point_segment_distance((pos.x, pos.y), a, b)
            if dist >= radius + 3.0 or dist >= best_dist:
                continue
            # 求线段上离实体最近的点，再沿着「实体 - 最近点」方向推开
            ax, ay = a[0], a[1]
            bx, by = b[0], b[1]
            abx, aby = bx - ax, by - ay
            denom = abx * abx + aby * aby
            if denom <= 1e-9:
                cx, cy = ax, ay
            else:
                t = clamp(((pos.x - ax) * abx + (pos.y - ay) * aby) / denom, 0.0, 1.0)
                cx, cy = ax + abx * t, ay + aby * t
            normal = pygame.math.Vector2(pos.x - cx, pos.y - cy)
            if normal.length_squared() < 1e-6:
                normal = pygame.math.Vector2(0.0, -1.0)
            normal = normal.normalize()
            push = normal * (radius + 3.5 - dist)
            if dist < best_dist:
                best_dist = dist
                best_push = push
        return best_push

    def _build_wash(self) -> None:
        """生成「圈内淡墨」的半透明贴图（只生成一次，之后按寿命整体变淡）。"""
        xs = [point[0] for point in self.points]
        ys = [point[1] for point in self.points]
        rect = pygame.Rect(
            int(min(xs)) - 4,
            int(min(ys)) - 4,
            max(9, int(max(xs) - min(xs)) + 9),
            max(9, int(max(ys) - min(ys)) + 9),
        )
        self._wash_rect = rect
        wash = pygame.Surface(rect.size, pygame.SRCALPHA)
        local = [(x - rect.x, y - rect.y) for x, y in self.points]
        # 只有 3% 左右的墨色：远看是一块被圈住的纸，近看能辨认出边界
        pygame.draw.polygon(wash, (*INK, 8), local)
        self._wash = wash

    def draw(self, surface: pygame.Surface) -> None:
        """画出屏障：开放的是墨线，闭合的是「一圈墨边 + 极淡的圈内墨色」。

        血量不显示，只有最后 1.2 秒线条慢慢变淡，提醒它快散了。

        :param surface: 目标画布
        :type surface: pygame.Surface
        """
        if len(self.points) < 2 or self.fade <= 0.0:
            return
        fade = self.fade
        ink_color = blend(PAPER, INK, 0.88 * fade)
        if self.closed:
            if self._wash is None:
                self._build_wash()
            if self._wash is not None:
                self._wash.set_alpha(int(255 * fade))
                surface.blit(self._wash, self._wash_rect.topleft)
            pygame.draw.lines(surface, ink_color, True,
                              [(int(x), int(y)) for x, y in self.points], 3)
            return
        pygame.draw.lines(surface, ink_color, False,
                          [(int(x), int(y)) for x, y in self.points], 4)


class Bait:
    """朱砂诱饵：一颗比光点更小、更方的朱砂点，外圈有一道极淡的红线。

    :ivar pos: 位置
    :ivar age: 已存在时间
    """

    def __init__(
        self,
        pos: Tuple[float, float],
        big: bool = False,
        life: Optional[float] = None,
        lure_radius: Optional[float] = None,
    ) -> None:
        """创建一颗朱砂点。

        :param pos: 位置
        :type pos: Tuple[float, float]
        :param big: 是否为一颗「大朱砂」（纸面事件「落朱」）
        :type big: bool
        :param life: 存在时间；``None`` 表示使用默认值
        :type life: Optional[float]
        :param lure_radius: 吸引半径；``None`` 表示使用默认值
        :type lure_radius: Optional[float]
        """
        self.pos = pygame.math.Vector2(pos)
        self.age = 0.0
        self.life = BAIT_LIFETIME if life is None else life
        self.big = big
        self.radius = 7.0 if big else 3.6
        self.lure_radius = BAIT_RADIUS if lure_radius is None else lure_radius
        self.alive = True

    @property
    def consumable(self) -> bool:
        """是否是「碰到就消失」的小朱砂（纸面事件的大朱砂不算）。"""
        return not self.big

    def update(self, dt: float, has_imp: bool = False) -> None:
        """推进诱饵的寿命。

        普通朱砂点在没有墨灵靠近吸引圈时才会老化，最多存在 5 秒；
        一旦有墨灵在圈内，它就一直亮着，直到被触碰带走。大朱砂（落朱）
        按纸面事件的持续时间正常倒计时。

        :param dt: 帧间隔（秒）
        :type dt: float
        :param has_imp: 吸引圈内是否已经有墨灵
        :type has_imp: bool
        """
        if self.consumable and has_imp:
            return
        self.age += dt
        if self.age >= self.life:
            self.alive = False

    def draw(self, surface: pygame.Surface) -> None:
        """画出朱砂点与它的吸引半径。

        :param surface: 目标画布
        :type surface: pygame.Surface
        """
        fade = clamp((self.life - self.age) / 1.5, 0.0, 1.0)
        if self.big:
            # 大朱砂：一圈更明显的朱红细线，粒子层面由游戏层补上光晕
            ring_color = blend(PAPER, VERMILION, 0.34 * fade)
            pygame.draw.circle(surface, ring_color, (int(self.pos.x), int(self.pos.y)),
                               int(self.lure_radius * 0.5), 1)
        ring_color = blend(PAPER, VERMILION, 0.20 * fade)
        pygame.draw.circle(surface, ring_color, (int(self.pos.x), int(self.pos.y)),
                           int(self.lure_radius), 1)
        # 方形小点（旋转 45° 的菱形），与圆形的光点区分开
        size = self.radius + 1.2
        points = [
            (self.pos.x, self.pos.y - size),
            (self.pos.x + size, self.pos.y),
            (self.pos.x, self.pos.y + size),
            (self.pos.x - size, self.pos.y),
        ]
        pygame.draw.polygon(surface, blend(PAPER, VERMILION, fade), points)


class Residue:
    """遗墨：墨灵消散或被捕食后留在纸上的痕迹。

    自然消散留下的是淡墨，2 秒后化开；被墨蚀吞掉则留下一片紫黑污渍，
    5 秒才散尽。画在遗墨上的屏障会结实一点（耐久加成）。

    :ivar pos: 位置
    :ivar radius: 半径
    :ivar kind: ``"ink"``（淡墨）或 ``"stain"``（紫黑污渍）
    :ivar alive: 是否还没散尽
    """

    def __init__(
        self,
        pos: Tuple[float, float],
        radius: float,
        kind: str = "ink",
        life: Optional[float] = None,
    ) -> None:
        """创建一处遗墨。

        :param pos: 位置
        :type pos: Tuple[float, float]
        :param radius: 半径
        :type radius: float
        :param kind: ``"ink"`` 或 ``"stain"``
        :type kind: str
        :param life: 停留时间；``None`` 表示按类型取默认值
        :type life: Optional[float]
        """
        self.pos = pygame.math.Vector2(pos)
        self.radius = radius
        self.kind = kind
        if life is None:
            life = RESIDUE_STAIN_LIFE if kind == "stain" else RESIDUE_INK_LIFE
        self.life = life
        self.age = 0.0
        self.alive = True

    def update(self, dt: float) -> None:
        """推进遗墨的消散。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.age += dt
        if self.age >= self.life:
            self.alive = False

    def draw(self, surface: pygame.Surface, art: ArtFactory) -> None:
        """画出遗墨：淡墨慢慢化开，紫黑污渍更浓一些。

        :param surface: 目标画布
        :type surface: pygame.Surface
        :param art: 美术资源工厂
        :type art: ArtFactory
        """
        fade = clamp(1.0 - self.age / max(1e-3, self.life), 0.0, 1.0)
        if self.kind == "stain":
            color = EROSION_COLOR
            alpha = int(120 * fade)
            spread = 1.0 + 0.35 * (1.0 - fade)
        else:
            color = INK
            alpha = int(64 * fade)
            spread = 1.0 + 0.55 * (1.0 - fade)
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * spread,
                      color, alpha=alpha, irregular=0.35)


class Particle:
    """墨点 / 光屑粒子，用于爆墨、屏障碎屑、进食高光等演出效果。"""

    __slots__ = ("pos", "vel", "radius", "life", "max_life", "color", "drag")

    def __init__(
        self,
        pos: Tuple[float, float],
        vel: Tuple[float, float],
        radius: float,
        life: float,
        color: Tuple[int, int, int],
        drag: float = 2.0,
    ) -> None:
        self.pos = pygame.math.Vector2(pos)
        self.vel = pygame.math.Vector2(vel)
        self.radius = radius
        self.life = life
        self.max_life = life
        self.color = color
        self.drag = drag

    @property
    def alive(self) -> bool:
        """粒子是否还没消散。"""
        return self.life > 0.0

    def update(self, dt: float) -> None:
        """推进粒子运动。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.pos += self.vel * dt
        self.vel *= math.exp(-self.drag * dt)
        self.life -= dt

    def draw(self, surface: pygame.Surface, art: ArtFactory) -> None:
        """画出粒子（按剩余寿命淡出）。

        :param surface: 目标画布
        :type surface: pygame.Surface
        :param art: 美术资源工厂
        :type art: ArtFactory
        """
        ratio = clamp(self.life / max(1e-3, self.max_life), 0.0, 1.0)
        art.draw_blob(surface, (self.pos.x, self.pos.y), self.radius * (0.4 + 0.6 * ratio),
                      self.color, alpha=int(200 * ratio), irregular=0.25)


class FloatingGlyph:
    """墨灵诞生时浮起、0.8 秒内淡出的小墨字（游 / 疾 / 缠 / 厚）。"""

    def __init__(self, text: str, pos: Tuple[float, float], fonts: FontBook, size: int = 26) -> None:
        self.text = text
        self.pos = pygame.math.Vector2(pos)
        self.fonts = fonts
        self.size = size
        self.age = 0.0
        self.life = 0.8

    @property
    def alive(self) -> bool:
        """小墨字是否还在。"""
        return self.age < self.life

    def update(self, dt: float) -> None:
        """推进淡出。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.age += dt
        self.pos.y -= 22.0 * dt

    def draw(self, surface: pygame.Surface) -> None:
        """画出小墨字。

        :param surface: 目标画布
        :type surface: pygame.Surface
        """
        ratio = clamp(1.0 - self.age / self.life, 0.0, 1.0)
        self.fonts.draw(surface, self.text, (self.pos.x, self.pos.y), self.size, INK,
                        anchor="center", alpha=int(210 * ratio))


class Hint:
    """一句浮在纸面上的新手提示，10 秒后自动淡出。"""

    def __init__(
        self,
        text: str,
        fonts: FontBook,
        life: float = HINT_LIFETIME,
        alpha_scale: float = 1.0,
    ) -> None:
        """创建一句提示。

        :param text: 提示文字
        :type text: str
        :param fonts: 字体管理器
        :type fonts: FontBook
        :param life: 显示时长（秒）
        :type life: float
        :param alpha_scale: 整体不透明度倍率（纸面事件的预兆用更淡的提示）
        :type alpha_scale: float
        """
        self.text = text
        self.fonts = fonts
        self.age = 0.0
        self.life = life
        self.alpha_scale = clamp(alpha_scale, 0.0, 1.0)

    @property
    def alive(self) -> bool:
        """提示是否还在显示。"""
        return self.age < self.life

    def update(self, dt: float) -> None:
        """推进提示计时。

        :param dt: 帧间隔（秒）
        :type dt: float
        """
        self.age += dt

    def alpha(self) -> int:
        """根据存在时间计算淡入淡出后的不透明度。

        :return: 0..255 的不透明度
        :rtype: int
        """
        fade_in = smoothstep(0.0, 0.6, self.age)
        fade_out = 1.0 - smoothstep(self.life - 1.4, self.life, self.age)
        return int(225 * fade_in * fade_out * self.alpha_scale)

    def draw(self, surface: pygame.Surface) -> None:
        """画在纸面上方居中位置。

        :param surface: 目标画布
        :type surface: pygame.Surface
        """
        alpha = self.alpha()
        if alpha <= 0:
            return
        self.fonts.draw(surface, self.text, (SCREEN_WIDTH / 2, 150), 22, INK,
                        anchor="center", alpha=alpha)
