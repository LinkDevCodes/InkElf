"""与 pygame 无关的纯数学与几何工具。

插值、颜色混合、点到线段的距离、折线长度、按弧长重采样、曲率估计，
以及给笔迹加一点手抖的抖动函数。全部是纯函数，方便单独测试。"""

from __future__ import annotations

import math
import random
from typing import (
    List,
    Optional,
    Sequence,
    Tuple,
)

from .config import (
    BARRIER_CLOSE_GAP,
    BARRIER_CLOSE_MIN_LEN,
    STROKE_DEW,
    STROKE_DEW_LEN,
    STROKE_LOOP,
    STROKE_LOOP_GAP_MAX,
    STROKE_LOOP_GAP_RATIO,
    STROKE_LOOP_MIN_LEN,
    STROKE_THORN,
    STROKE_THORN_TURNS,
    STROKE_WANDER,
)

def clamp(value: float, low: float, high: float) -> float:
    """把数值限制在 ``[low, high]`` 区间内。

    :param value: 原始数值
    :type value: float
    :param low: 下界
    :type low: float
    :param high: 上界
    :type high: float
    :return: 限制后的数值
    :rtype: float
    """
    return low if value < low else high if value > high else value


def lerp(a: float, b: float, t: float) -> float:
    """线性插值。

    :param a: 起点
    :type a: float
    :param b: 终点
    :type b: float
    :param t: 插值系数（0 → 返回 a，1 → 返回 b）
    :type t: float
    :return: 插值结果
    :rtype: float
    """
    return a + (b - a) * t


def smoothstep(edge0: float, edge1: float, x: float) -> float:
    """标准 smoothstep 曲线，用于柔和的淡入淡出。

    :param edge0: 下边界
    :type edge0: float
    :param edge1: 上边界
    :type edge1: float
    :param x: 输入值
    :type x: float
    :return: 0..1 之间的平滑值
    :rtype: float
    """
    if edge0 == edge1:
        return 0.0 if x < edge0 else 1.0
    t = clamp((x - edge0) / (edge1 - edge0), 0.0, 1.0)
    return t * t * (3.0 - 2.0 * t)


def blend(c1: Sequence[int], c2: Sequence[int], t: float) -> Tuple[int, int, int]:
    """在两个 RGB 颜色之间做线性混合。

    用于「让颜色向纸色靠拢」来模拟淡出/磨损，避免依赖逐像素 alpha。

    :param c1: 起始颜色
    :type c1: Sequence[int]
    :param c2: 目标颜色
    :type c2: Sequence[int]
    :param t: 混合比例（0 → c1，1 → c2）
    :type t: float
    :return: 混合后的 RGB 颜色
    :rtype: Tuple[int, int, int]
    """
    t = clamp(t, 0.0, 1.0)
    return (
        int(lerp(c1[0], c2[0], t)),
        int(lerp(c1[1], c2[1], t)),
        int(lerp(c1[2], c2[2], t)),
    )


def point_segment_distance(
    p: Sequence[float],
    a: Sequence[float],
    b: Sequence[float],
) -> float:
    """求点到线段的最短距离。

    墨灵绕路、屏障推挤、墨蚀啃咬都要用这个函数。

    :param p: 目标点 (x, y)
    :type p: Sequence[float]
    :param a: 线段起点 (x, y)
    :type a: Sequence[float]
    :param b: 线段终点 (x, y)
    :type b: Sequence[float]
    :return: 最短距离（像素）
    :rtype: float
    """
    ax, ay = a[0], a[1]
    bx, by = b[0], b[1]
    px, py = p[0], p[1]
    abx, aby = bx - ax, by - ay
    denom = abx * abx + aby * aby
    if denom <= 1e-9:
        return math.hypot(px - ax, py - ay)
    t = ((px - ax) * abx + (py - ay) * aby) / denom
    t = clamp(t, 0.0, 1.0)
    cx, cy = ax + abx * t, ay + aby * t
    return math.hypot(px - cx, py - cy)


def polyline_length(points: Sequence[Sequence[float]]) -> float:
    """计算折线总长度。

    :param points: 折线的点序列
    :type points: Sequence[Sequence[float]]
    :return: 总长度（像素）
    :rtype: float
    """
    total = 0.0
    for i in range(1, len(points)):
        total += math.hypot(points[i][0] - points[i - 1][0],
                            points[i][1] - points[i - 1][1])
    return total


def resample_polyline(
    points: Sequence[Sequence[float]],
    step: float,
) -> List[Tuple[float, float]]:
    """按固定步长重采样折线，让稀疏/密集的鼠标点变得均匀。

    同时可以顺手把线拉直（用于屏障的碰撞检测），避免节点过密导致掉帧。

    :param points: 原始点序列
    :type points: Sequence[Sequence[float]]
    :param step: 采样步长（像素）
    :type step: float
    :return: 重采样后的点列表
    :rtype: List[Tuple[float, float]]
    """
    if not points:
        return []
    result: List[Tuple[float, float]] = [(float(points[0][0]), float(points[0][1]))]
    if len(points) == 1 or step <= 0.0:
        return result
    carry = 0.0
    prev = (float(points[0][0]), float(points[0][1]))
    for raw in points[1:]:
        cur = (float(raw[0]), float(raw[1]))
        seg = math.hypot(cur[0] - prev[0], cur[1] - prev[1])
        if seg <= 1e-6:
            continue
        dist = step - carry
        while dist <= seg:
            t = dist / seg
            result.append((prev[0] + (cur[0] - prev[0]) * t,
                           prev[1] + (cur[1] - prev[1]) * t))
            dist += step
        carry = seg - (dist - step)
        prev = cur
    if result[-1] != prev:
        result.append(prev)
    return result


def stroke_curvature(points: Sequence[Sequence[float]]) -> float:
    """估算笔迹的「弯曲程度」。

    取相邻段方向角的平均绝对变化量（弧度/段），再归一化到 0..1。
    proposal.md 中「曲率高 → 感知大、更会绕危险」用的就是它。

    :param points: 笔迹点序列
    :type points: Sequence[Sequence[float]]
    :return: 0..1 的曲率强度
    :rtype: float
    """
    if len(points) < 3:
        return 0.0
    angles: List[float] = []
    for i in range(1, len(points) - 1):
        ax = points[i][0] - points[i - 1][0]
        ay = points[i][1] - points[i - 1][1]
        bx = points[i + 1][0] - points[i][0]
        by = points[i + 1][1] - points[i][1]
        if (abs(ax) + abs(ay)) < 1e-6 or (abs(bx) + abs(by)) < 1e-6:
            continue
        a1 = math.atan2(ay, ax)
        a2 = math.atan2(by, bx)
        delta = (a2 - a1 + math.pi) % (2.0 * math.pi) - math.pi
        angles.append(abs(delta))
    if not angles:
        return 0.0
    mean_delta = sum(angles) / len(angles)
    # 平均每段转 30° 已算很弯，故用 0.52rad 作为归一化基准
    return clamp(mean_delta / 0.52, 0.0, 1.0)


def path_turn_stats(points: Sequence[Sequence[float]]) -> Tuple[float, int]:
    """统计折线的转弯情况。

    :param points: 折线的点序列
    :type points: Sequence[Sequence[float]]
    :return: ``(总转角弧度, 明显折点数)``；明显折点指单次转角超过 0.6 弧度
    :rtype: Tuple[float, int]
    """
    if len(points) < 3:
        return 0.0, 0
    total = 0.0
    sharp = 0
    prev_angle: float = 0.0
    has_prev = False
    for i in range(1, len(points)):
        dx = points[i][0] - points[i - 1][0]
        dy = points[i][1] - points[i - 1][1]
        if abs(dx) + abs(dy) < 1e-6:
            continue
        angle = math.atan2(dy, dx)
        if has_prev:
            delta = (angle - prev_angle + math.pi) % math.tau - math.pi
            total += abs(delta)
            if abs(delta) > 0.6:
                sharp += 1
        prev_angle = angle
        has_prev = True
    return total, sharp


def classify_stroke(points: Sequence[Sequence[float]]) -> str:
    """根据一笔的形状判定笔势：游 / 环 / 露 / 棘。

    规则与 proposal.md「四笔势」一致，并且刻意留了容错：拿不准时判成
    「游灵」，避免玩家觉得识别很玄。

    * 近似闭合的圈 → 环灵；
    * 极短的一点 → 露灵；
    * 方向变化多、折点明显 → 棘灵；
    * 其余 → 游灵。

    :param points: 一笔的轨迹点
    :type points: Sequence[Sequence[float]]
    :return: 笔势常量（``STROKE_*``）
    :rtype: str
    """
    if len(points) < 2:
        return STROKE_DEW
    length = polyline_length(points)
    if length < STROKE_DEW_LEN:
        return STROKE_DEW

    total_turn, sharp = path_turn_stats(points)
    first, last = points[0], points[-1]
    gap = math.hypot(last[0] - first[0], last[1] - first[1])
    closed = (length >= STROKE_LOOP_MIN_LEN
              and gap <= min(STROKE_LOOP_GAP_MAX, length * STROKE_LOOP_GAP_RATIO)
              and total_turn >= 1.5)
    if closed:
        return STROKE_LOOP
    if sharp >= STROKE_THORN_TURNS:
        return STROKE_THORN
    return STROKE_WANDER


def polyline_is_closed(
    points: Sequence[Sequence[float]],
    max_gap: float = BARRIER_CLOSE_GAP,
    min_length: float = BARRIER_CLOSE_MIN_LEN,
) -> bool:
    """判断一笔是否画成了「闭合圈」（屏障笔用）。

    和 ``classify_stroke`` 的环灵判定不同：这里只看首尾是否接上、
    周长是否够长，不要求形状像圆——玩家画个方框、椭圆都算闭合。

    :param points: 重采样后的笔迹点
    :type points: Sequence[Sequence[float]]
    :param max_gap: 首尾距离上限（像素）
    :type max_gap: float
    :param min_length: 判定闭合所需的最短周长
    :type min_length: float
    :return: 是否闭合
    :rtype: bool
    """
    if len(points) < 4:
        return False
    if polyline_length(points) < min_length:
        return False
    first, last = points[0], points[-1]
    gap = math.hypot(last[0] - first[0], last[1] - first[1])
    return gap <= max_gap


def point_in_polygon(
    point: Sequence[float],
    polygon: Sequence[Sequence[float]],
) -> bool:
    """射线法判断点是否落在多边形内部（闭合屏障的「圈内」判定）。

    :param point: 待判断的点
    :type point: Sequence[float]
    :param polygon: 多边形顶点；首尾重复或不重复都可以
    :type polygon: Sequence[Sequence[float]]
    :return: 点是否在多边形内
    :rtype: bool
    """
    count = len(polygon)
    if count < 3:
        return False
    x, y = float(point[0]), float(point[1])
    inside = False
    for index in range(count):
        x1, y1 = float(polygon[index][0]), float(polygon[index][1])
        x2, y2 = float(polygon[(index + 1) % count][0]), float(polygon[(index + 1) % count][1])
        if (y1 > y) != (y2 > y):
            cross_x = x1 + (y - y1) * (x2 - x1) / (y2 - y1)
            if x < cross_x:
                inside = not inside
    return inside


def segment_intersection(
    a1: Sequence[float],
    b1: Sequence[float],
    a2: Sequence[float],
    b2: Sequence[float],
) -> Optional[Tuple[float, float]]:
    """求两条线段的交点（纸裂判定用）。

    :param a1: 第一条线段起点
    :type a1: Sequence[float]
    :param b1: 第一条线段终点
    :type b1: Sequence[float]
    :param a2: 第二条线段起点
    :type a2: Sequence[float]
    :param b2: 第二条线段终点
    :type b2: Sequence[float]
    :return: 交点坐标；不相交时返回 ``None``
    :rtype: Optional[Tuple[float, float]]
    """
    rx = b1[0] - a1[0]
    ry = b1[1] - a1[1]
    sx = b2[0] - a2[0]
    sy = b2[1] - a2[1]
    denom = rx * sy - ry * sx
    if abs(denom) < 1e-9:
        return None
    qx = a2[0] - a1[0]
    qy = a2[1] - a1[1]
    t = (qx * sy - qy * sx) / denom
    u = (qx * ry - qy * rx) / denom
    if -1e-6 <= t <= 1.0 + 1e-6 and -1e-6 <= u <= 1.0 + 1e-6:
        return (a1[0] + rx * t, a1[1] + ry * t)
    return None


def jitter_point(p: Sequence[float], amount: float, rng: random.Random) -> Tuple[float, float]:
    """给点加一点随机抖动，模拟毛笔的「手抖」。

    :param p: 原始点
    :type p: Sequence[float]
    :param amount: 抖动幅度（像素）
    :type amount: float
    :param rng: 随机数发生器
    :type rng: random.Random
    :return: 抖动后的点
    :rtype: Tuple[float, float]
    """
    return (p[0] + rng.uniform(-amount, amount),
            p[1] + rng.uniform(-amount, amount))
