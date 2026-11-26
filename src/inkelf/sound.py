"""纯 Python 音效合成与播放调度。

用正弦波与噪声在内存里「算」出全部音效，不需要 numpy；此外会优先加载
``assets/audio`` 下的外部采样（吃光、墨蚀减速、屏障反弹、墨灵消散），
文件存在时用真实采样替换合成音，缺失时自动退回合成音，因此打包时
带上资源即可，不带也不影响运行。

相比 0.1 的单条采样，这里针对「卡顿、重复」做了几件事：

* **更大的混音缓冲**：``buffer=2048``（约 46 ms），足以覆盖一帧的抖动，
  避免 512 样本缓冲在 60 FPS 下频繁 underrun；
* **更多通道 + 专用通道**：一次开 24 个通道，其中两个留给循环音（笔触、
  心跳），一次性音效用 ``find_channel`` 抢占，不再出现「通道满了就静音」；
* **同一种音效的多个变体**：合成音里吃光有 6 档递升音高，诞生/开裂/墨蚀/
  点击各有 2 个变体；外部采样则按峰值归一化，连吃时只做轻微音量变化；
* **淡入淡出**：笔触循环用 ``fade_ms`` 起停，循环音不再「咔哒」一声切断。

``dump`` 可以把生成的每个合成变体写成 wav，方便试听。"""

from __future__ import annotations

import math
import random
from array import array
from pathlib import Path
from typing import (
    Callable,
    Dict,
    List,
    Optional,
    Tuple,
)

import pygame

from .config import AUDIO_DIR
from .utils import (
    clamp,
)

# --------------------------------------------------------------------------- #
# 波形表：先算好一个周期的正弦，合成时只做整数查表，比逐样本 math.sin 快得多
# --------------------------------------------------------------------------- #
_TABLE_BITS: int = 13
_TABLE_SIZE: int = 1 << _TABLE_BITS
_TABLE_MASK: int = _TABLE_SIZE - 1
_SINE_TABLE: Tuple[float, ...] = tuple(
    math.sin(math.tau * index / _TABLE_SIZE) for index in range(_TABLE_SIZE)
)

#: 混音缓冲样本数。2048 @ 44.1kHz ≈ 46 ms，比一帧（16.7 ms）宽裕得多。
_MIXER_BUFFER: int = 2048
#: 通道总数；0 号留给笔触，1 号留给心跳，其余给一次性音效
_CHANNEL_TOTAL: int = 24
_SWISH_CHANNEL: int = 0
_HEART_CHANNEL: int = 1

#: 外部采样：逻辑名 → (文件名, 归一化后的目标峰值)。
#: 文件放在 ``assets/audio`` 下；缺失时对应播放方法自动回退到合成音。
_EXTERNAL_SAMPLES: Dict[str, Tuple[str, float]] = {
    "eat": ("eat-light.wav", 0.72),
    "slow": ("slow.wav", 0.42),
    "rebound": ("rebound.wav", 0.50),
    "spirit_kill": ("ms-kill-sp.wav", 0.55),
}


class SoundBank:
    """纯 Python 合成的音效库与播放调度器。

    所有声音都由正弦波与噪声在内存里「算」出来，再塞给
    ``pygame.mixer.Sound``，因此仓库里不需要任何 wav/ogg 文件。
    若运行环境没有音频设备，``available`` 会为 ``False``，游戏静默运行。

    :cvar RATE: 采样率（单声道 16 bit）
    """

    RATE: int = 44100

    def __init__(self, enabled: bool = True) -> None:
        #: 音频是否可用
        self.available: bool = False
        #: 音效键 → Sound 对象（含变体键，如 ``eat_2``）
        self.sounds: Dict[str, pygame.mixer.Sound] = {}
        #: 音效键 → 原始 PCM 数据（供 --dump-assets 导出 wav）
        self.raw: Dict[str, bytes] = {}
        #: 基础音效名 → 变体列表，播放时随机/递升挑选
        self.pools: Dict[str, List[pygame.mixer.Sound]] = {}
        #: 外部采样名（eat/slow/rebound/spirit_kill）→ Sound
        self.samples: Dict[str, pygame.mixer.Sound] = {}

        self._swish_channel: Optional[pygame.mixer.Channel] = None
        self._heart_channel: Optional[pygame.mixer.Channel] = None
        self._swish_level: float = 0.0
        self._rng = random.Random(20240101)

        #: 连续吃光计数（用于音高递升），超过 2.2 秒没有吃光就重置
        self._eat_combo: int = 0
        self._last_eat_ms: int = -10000
        #: 心跳当前是否在播
        self._heart_active: bool = False

        if not enabled:
            return
        try:
            init = pygame.mixer.get_init()
            if init is None:
                pygame.mixer.init(frequency=self.RATE, size=-16, channels=1,
                                  buffer=_MIXER_BUFFER)
            elif init != (self.RATE, -16, 1):
                # 被 pygame.init() 用默认参数初始化过：换成单声道 + 大缓冲
                pygame.mixer.quit()
                pygame.mixer.init(frequency=self.RATE, size=-16, channels=1,
                                  buffer=_MIXER_BUFFER)
            pygame.mixer.set_num_channels(_CHANNEL_TOTAL)
            # 前两个通道保留给 Channel 对象，Sound.play() 不会再占用它们
            pygame.mixer.set_reserved(2)
            self._swish_channel = pygame.mixer.Channel(_SWISH_CHANNEL)
            self._heart_channel = pygame.mixer.Channel(_HEART_CHANNEL)
            self.available = True
        except pygame.error:  # pragma: no cover - 无声卡环境
            self.available = False
            return
        try:
            self._build()
        except Exception:  # pragma: no cover - 音频异常不应影响游戏
            self.available = False
            return
        try:
            self._load_external_samples()
        except Exception:  # pragma: no cover - 采样出错时继续用合成音
            self.samples.clear()

    # ------------------------------------------------------------------ #
    # 外部采样
    # ------------------------------------------------------------------ #
    def _load_external_samples(self) -> None:
        """加载 ``assets/audio`` 下的外部采样，并按峰值归一化到目标响度。

        只处理 :data:`_EXTERNAL_SAMPLES` 中登记的文件；归一化直接改 PCM
        数据（混音器只能衰减，不能放大超过 1.0，所以安静的素材必须先
        把样本本身放大）。文件不存在、格式不受支持或静音时静默跳过，
        对应播放方法会退回合成音。
        """
        if not self.available:
            return
        for key, (filename, target_peak) in _EXTERNAL_SAMPLES.items():
            path = AUDIO_DIR / filename
            if not path.is_file():
                continue
            try:
                original = pygame.mixer.Sound(str(path))
                pcm = array("h")
                pcm.frombytes(original.get_raw())
            except (pygame.error, OSError, ValueError):  # pragma: no cover
                continue
            peak = max((abs(value) for value in pcm), default=0)
            if peak < 200:
                # 近乎静音的文件不做归一化，避免把底噪放大成噪音
                self.samples[key] = original
                continue
            scale = (target_peak * 32768.0) / peak
            if abs(scale - 1.0) > 0.02:
                for index, value in enumerate(pcm):
                    amplified = int(value * scale)
                    pcm[index] = max(-32768, min(32767, amplified))
                try:
                    self.samples[key] = pygame.mixer.Sound(buffer=pcm.tobytes())
                    continue
                except pygame.error:  # pragma: no cover
                    pass
            self.samples[key] = original

    def play_sample(self, name: str, volume: float = 1.0) -> bool:
        """播放一个外部采样；没有加载到该采样时返回 ``False``。

        :param name: 逻辑名（eat/slow/rebound/spirit_kill）
        :type name: str
        :param volume: 音量 0..1
        :type volume: float
        :return: 是否真的播放了外部采样
        :rtype: bool
        """
        sound = self.samples.get(name)
        if not self.available or sound is None:
            return False
        self._play_sound(sound, clamp(volume, 0.0, 1.0))
        return True

    def play_slow(self, volume: float = 0.55) -> None:
        """墨蚀被闭合屏障减速时的音效。

        :param volume: 音量 0..1
        :type volume: float
        """
        if not self.play_sample("slow", volume):
            self.play("crack", volume * 0.55)

    def play_rebound(self, volume: float = 0.6) -> None:
        """墨蚀被开放屏障弹开时的音效。

        :param volume: 音量 0..1
        :type volume: float
        """
        if not self.play_sample("rebound", volume):
            self.play("crack", volume * 0.7)

    def play_spirit_kill(self, volume: float = 0.65) -> None:
        """墨灵撞上墨蚀消散时的音效。

        :param volume: 音量 0..1
        :type volume: float
        """
        if not self.play_sample("spirit_kill", volume):
            self.play("erosion", volume * 0.8)

    # ------------------------------------------------------------------ #
    # 合成基础
    # ------------------------------------------------------------------ #
    def _add_note(
        self,
        track: List[float],
        freq: float,
        start: float,
        duration: float,
        volume: float,
        attack: float = 0.006,
        decay: float = 4.0,
        harmonic: float = 0.0,
    ) -> None:
        """往音轨里叠加一个带包络的正弦音。

        :param track: 浮点音轨（长度即采样数）
        :type track: List[float]
        :param freq: 频率（Hz）
        :type freq: float
        :param start: 起始时间（秒）
        :type start: float
        :param duration: 持续时长（秒）
        :type duration: float
        :param volume: 音量 0..1
        :type volume: float
        :param attack: 起音时间（秒）
        :type attack: float
        :param decay: 衰减指数（越大衰减越快）
        :type decay: float
        :param harmonic: 二次谐波比例，给声音加一点「木质」的暖度
        :type harmonic: float
        """
        rate = self.RATE
        offset = int(start * rate)
        count = int(duration * rate)
        limit = min(count, len(track) - offset)
        if limit <= 0:
            return
        step = freq / rate
        phase = 0.0
        attack_n = max(1, int(attack * rate))
        attack_n = min(attack_n, limit)
        decay_mul = math.exp(-decay / max(1e-3, duration) / rate)
        table = _SINE_TABLE
        size = _TABLE_SIZE

        index = offset
        env = 0.0
        inv_attack = 1.0 / attack_n
        for i in range(attack_n):
            env += inv_attack
            sample = table[int(phase * size) & _TABLE_MASK]
            if harmonic:
                sample += harmonic * table[int(phase * 2.0 * size) & _TABLE_MASK]
            track[index] += sample * volume * env
            phase += step
            index += 1
        env = 1.0
        for i in range(attack_n, limit):
            env *= decay_mul
            sample = table[int(phase * size) & _TABLE_MASK]
            if harmonic:
                sample += harmonic * table[int(phase * 2.0 * size) & _TABLE_MASK]
            track[index] += sample * volume * env
            phase += step
            index += 1

    def _add_glide(
        self,
        track: List[float],
        freq_from: float,
        freq_to: float,
        start: float,
        duration: float,
        volume: float,
        attack: float = 0.01,
        decay: float = 3.0,
    ) -> None:
        """往音轨里叠加一个频率滑动的音（用于墨灵被吞的低频下坠）。

        :param track: 浮点音轨
        :type track: List[float]
        :param freq_from: 起始频率（Hz）
        :type freq_from: float
        :param freq_to: 结束频率（Hz）
        :type freq_to: float
        :param start: 起始时间（秒）
        :type start: float
        :param duration: 持续时长（秒）
        :type duration: float
        :param volume: 音量
        :type volume: float
        :param attack: 起音时间（秒）
        :type attack: float
        :param decay: 衰减指数
        :type decay: float
        """
        rate = self.RATE
        offset = int(start * rate)
        count = int(duration * rate)
        limit = min(count, len(track) - offset)
        if limit <= 0:
            return
        attack_n = max(1, int(attack * rate))
        attack_n = min(attack_n, limit)
        decay_mul = math.exp(-decay / max(1e-3, duration) / rate)
        phase = 0.0
        index = offset
        env = 0.0
        for i in range(attack_n):
            env += 1.0 / attack_n
            ratio = i / max(1, limit - 1)
            freq = freq_from + (freq_to - freq_from) * ratio
            track[index] += _SINE_TABLE[int(phase * _TABLE_SIZE) & _TABLE_MASK] * volume * env
            phase += freq / rate
            index += 1
        env = 1.0
        for i in range(attack_n, limit):
            env *= decay_mul
            ratio = i / max(1, limit - 1)
            freq = freq_from + (freq_to - freq_from) * ratio
            track[index] += _SINE_TABLE[int(phase * _TABLE_SIZE) & _TABLE_MASK] * volume * env
            phase += freq / rate
            index += 1

    def _add_noise(
        self,
        track: List[float],
        start: float,
        duration: float,
        volume: float,
        rng: random.Random,
        decay: float = 5.0,
        smooth: float = 0.35,
        attack: float = 0.004,
    ) -> None:
        """往音轨里叠加一段带包络的低通噪声（笔触、撕裂、地鸣）。

        :param track: 浮点音轨
        :type track: List[float]
        :param start: 起始时间（秒）
        :type start: float
        :param duration: 持续时长（秒）
        :type duration: float
        :param volume: 音量
        :type volume: float
        :param rng: 随机数发生器
        :type rng: random.Random
        :param decay: 衰减指数
        :type decay: float
        :param smooth: 低通系数（0..1，越大越闷）
        :type smooth: float
        :param attack: 起音时间（秒）
        :type attack: float
        """
        rate = self.RATE
        offset = int(start * rate)
        count = int(duration * rate)
        limit = min(count, len(track) - offset)
        if limit <= 0:
            return
        attack_n = max(1, int(attack * rate))
        attack_n = min(attack_n, limit)
        decay_mul = math.exp(-decay / max(1e-3, duration) / rate)
        value = 0.0
        index = offset
        env = 0.0
        uniform = rng.uniform
        for i in range(attack_n):
            env += 1.0 / attack_n
            value += smooth * (uniform(-1.0, 1.0) - value)
            track[index] += value * volume * env
            index += 1
        env = 1.0
        for i in range(attack_n, limit):
            env *= decay_mul
            value += smooth * (uniform(-1.0, 1.0) - value)
            track[index] += value * volume * env
            index += 1

    def _pack(self, track: List[float]) -> bytes:
        """把浮点音轨转成 16 bit 单声道 PCM。

        :param track: 浮点音轨
        :type track: List[float]
        :return: PCM 字节
        :rtype: bytes
        """
        pcm = array("h")
        append = pcm.append
        for value in track:
            append(int(clamp(value, -1.0, 1.0) * 32767.0))
        return pcm.tobytes()

    def _register_variant(
        self,
        base: str,
        index: int,
        duration: float,
        builder: Callable[[List[float]], None],
    ) -> pygame.mixer.Sound:
        """生成一条音效变体并注册。

        :param base: 基础音效名
        :type base: str
        :param index: 变体序号
        :type index: int
        :param duration: 时长（秒）
        :type duration: float
        :param builder: 负责往音轨里写波形的回调
        :type builder: Callable[[List[float]], None]
        :return: 生成的 Sound 对象
        :rtype: pygame.mixer.Sound
        """
        track = [0.0] * int(duration * self.RATE)
        builder(track)
        data = self._pack(track)
        key = base if index == 0 else f"{base}_{index + 1}"
        self.raw[key] = data
        sound = pygame.mixer.Sound(buffer=data)
        self.sounds[key] = sound
        self.pools.setdefault(base, []).append(sound)
        return sound

    # ------------------------------------------------------------------ #
    # 具体音色
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        """构建全部音效（含变体）。"""
        self._build_swish()
        self._build_born()
        self._build_eat()
        self._build_crack()
        self._build_erosion()
        self._build_bait()
        self._build_click()
        self._build_impacts()
        self._build_music()

    def _build_swish(self) -> None:
        """笔尖划过纸面的沙沙声：两条循环噪声，湿/干两种质感。"""

        def wet(track: List[float]) -> None:
            rng = random.Random(41)
            rate = self.RATE
            value = 0.0
            for i, _ in enumerate(track):
                t = i / rate
                value += 0.35 * (rng.uniform(-1.0, 1.0) - value)
                # 两个慢速 LFO，避免 1.7 秒循环听起来像节拍器
                mod = 0.58 + 0.24 * math.sin(math.tau * 0.7 * t) + 0.18 * math.sin(math.tau * 1.9 * t + 1.1)
                track[i] = value * 0.62 * mod

        def dry(track: List[float]) -> None:
            rng = random.Random(43)
            value = 0.0
            for i, _ in enumerate(track):
                value += 0.12 * (rng.uniform(-1.0, 1.0) - value)
                track[i] = value * 0.55

        self._register_variant("swish", 0, 1.7, wet)
        self._register_variant("swish_dry", 0, 1.4, dry)

    def _build_born(self) -> None:
        """墨灵诞生：三个上行音，像一滴墨落进水里。"""
        chords = (
            (392.0, 523.25, 659.25),
            (349.23, 440.0, 587.33),
        )
        for index, (first, second, third) in enumerate(chords):
            def builder(track: List[float], first=first, second=second, third=third) -> None:
                self._add_note(track, first, 0.00, 0.50, 0.16, decay=4.0, harmonic=0.2)
                self._add_note(track, second, 0.09, 0.55, 0.14, decay=4.0, harmonic=0.2)
                self._add_note(track, third, 0.19, 0.65, 0.12, decay=3.4, harmonic=0.2)
            self._register_variant("born", index, 0.95, builder)

    def _build_eat(self) -> None:
        """吃到光点：6 档递升的小铃，连续收集时音高逐级升高。"""
        steps = (0, 2, 4, 5, 7, 9)
        for index, semitone in enumerate(steps):
            ratio = 2.0 ** (semitone / 12.0)

            def builder(track: List[float], ratio=ratio) -> None:
                self._add_note(track, 1046.5 * ratio, 0.00, 0.40, 0.15, decay=7.0, harmonic=0.25)
                self._add_note(track, 1568.0 * ratio, 0.03, 0.28, 0.06, decay=9.0)
            self._register_variant("eat", index, 0.45, builder)

    def _build_crack(self) -> None:
        """屏障被磨断：一声干裂。"""
        variants = (160.0, 128.0)
        for index, freq in enumerate(variants):
            def builder(track: List[float], freq=freq) -> None:
                rng = random.Random(180 + int(freq))
                self._add_noise(track, 0.0, 0.20, 0.24, rng, decay=10.0, smooth=0.55)
                self._add_note(track, freq, 0.0, 0.16, 0.10, decay=11.0)
            self._register_variant("crack", index, 0.3, builder)

    def _build_erosion(self) -> None:
        """墨蚀出现/侵蚀：很低的地鸣，两个变体。"""
        for index, freq in enumerate((55.0, 46.0)):
            def builder(track: List[float], freq=freq) -> None:
                rng = random.Random(320 + index)
                self._add_note(track, freq, 0.0, 1.20, 0.18, decay=2.4)
                self._add_note(track, freq * 1.5, 0.05, 1.00, 0.05, decay=3.0)
                self._add_noise(track, 0.0, 1.10, 0.08, rng, decay=2.8, smooth=0.94)
            self._register_variant("erosion", index, 1.3, builder)

    def _build_bait(self) -> None:
        """朱砂落下：短促的「嗒」。"""
        for index, freq in enumerate((330.0, 294.0)):
            def builder(track: List[float], freq=freq) -> None:
                rng = random.Random(510 + index)
                self._add_note(track, freq, 0.0, 0.24, 0.15, decay=10.0, harmonic=0.3)
                self._add_noise(track, 0.0, 0.08, 0.10, rng, decay=16.0, smooth=0.5)
            self._register_variant("bait", index, 0.3, builder)

    def _build_click(self) -> None:
        """界面点击。"""
        for index, freq in enumerate((880.0, 940.0)):
            def builder(track: List[float], freq=freq) -> None:
                self._add_note(track, freq, 0.0, 0.06, 0.09, decay=18.0)
            self._register_variant("click", index, 0.08, builder)

    def _build_impacts(self) -> None:
        """墨灵被吞的下坠、合墨的钟磬、纸面事件的预兆。"""

        def swallow(track: List[float]) -> None:
            rng = random.Random(701)
            self._add_glide(track, 210.0, 62.0, 0.0, 0.85, 0.20, decay=3.2)
            self._add_noise(track, 0.0, 0.30, 0.09, rng, decay=8.0, smooth=0.8)

        def merge(track: List[float]) -> None:
            for freq in (130.81, 523.25, 784.0, 1046.5):
                self._add_note(track, freq, 0.0, 1.5, 0.10 if freq > 200 else 0.14, decay=2.2, harmonic=0.15)
            self._add_note(track, 659.25, 0.18, 1.2, 0.07, decay=2.6)

        def event(track: List[float]) -> None:
            rng = random.Random(733)
            self._add_note(track, 98.0, 0.0, 1.5, 0.16, decay=2.6)
            self._add_note(track, 147.0, 0.04, 1.3, 0.09, decay=3.0)
            self._add_noise(track, 0.0, 1.2, 0.06, rng, decay=3.0, smooth=0.92)

        self._register_variant("swallow", 0, 1.0, swallow)
        self._register_variant("merge", 0, 1.7, merge)
        self._register_variant("event", 0, 1.6, event)

    def _build_music(self) -> None:
        """胜负的钟磬与低生态的心跳。"""

        def win(track: List[float]) -> None:
            for index, freq in enumerate((523.25, 659.25, 783.99, 1046.5)):
                self._add_note(track, freq, index * 0.22, 1.6, 0.11, decay=2.2, harmonic=0.15)
            self._add_note(track, 261.63, 0.0, 2.0, 0.06, decay=1.6)

        def lose(track: List[float]) -> None:
            for index, freq in enumerate((196.0, 164.81, 130.81)):
                self._add_note(track, freq, index * 0.42, 0.95, 0.14, decay=2.8, harmonic=0.2)
            rng = random.Random(801)
            self._add_noise(track, 0.0, 1.6, 0.03, rng, decay=2.4, smooth=0.93)

        def heart(track: List[float]) -> None:
            # 两下低频「咚」，1.2 秒一循环
            self._add_note(track, 58.0, 0.00, 0.22, 0.55, attack=0.01, decay=9.0)
            self._add_note(track, 58.0, 0.30, 0.20, 0.42, attack=0.01, decay=10.0)

        self._register_variant("win", 0, 2.3, win)
        self._register_variant("lose", 0, 1.9, lose)
        self._register_variant("heart", 0, 1.25, heart)

    # ------------------------------------------------------------------ #
    # 播放
    # ------------------------------------------------------------------ #
    def _play_sound(self, sound: pygame.mixer.Sound, volume: float) -> None:
        """把一条音效放到空闲通道上播放。

        先找空闲通道；实在没有就抢占一个。音量在 ``play`` 之前设置，
        避免「先以旧音量出声、再被改小」造成的一声爆音。

        :param sound: 要播放的音效
        :type sound: pygame.mixer.Sound
        :param volume: 音量 0..1
        :type volume: float
        """
        if not self.available:
            return
        channel = pygame.mixer.find_channel(False)
        if channel is None:
            channel = pygame.mixer.find_channel(True)
        if channel is None:
            return
        channel.set_volume(clamp(volume, 0.0, 1.0))
        channel.play(sound)

    def play(self, name: str, volume: float = 1.0) -> None:
        """播放一个音效（有变体时随机挑一个）。

        :param name: 音效名
        :type name: str
        :param volume: 音量 0..1
        :type volume: float
        """
        pool = self.pools.get(name)
        if pool:
            self._play_sound(pool[self._rng.randrange(len(pool))], volume)
            return
        sound = self.sounds.get(name)
        if sound is not None:
            self._play_sound(sound, volume)

    def play_eat(self, volume: float = 0.55) -> None:
        """播放吃光音效。

        有 ``eat-light.wav`` 时优先用外部采样，并用轻微的音量抖动避免
        连续吃光听起来完全一样；没有采样时退回合成的递升音高变体。

        :param volume: 音量 0..1
        :type volume: float
        """
        if not self.available:
            return
        if "eat" in self.samples:
            jitter = self._rng.uniform(0.94, 1.06)
            self.play_sample("eat", clamp(volume * jitter, 0.0, 1.0))
            return
        pool = self.pools.get("eat")
        if not pool:
            return
        now = pygame.time.get_ticks()
        if now - self._last_eat_ms > 2200:
            self._eat_combo = 0
        else:
            self._eat_combo = min(self._eat_combo + 1, len(pool) - 1)
        self._last_eat_ms = now
        # 音高越高音量略收一点，避免连吃时越来越吵
        self._play_sound(pool[self._eat_combo], clamp(volume * (1.0 - 0.06 * self._eat_combo), 0.0, 1.0))

    def start_swish(self) -> None:
        """开始循环播放「正在画」的沙沙声（带淡入）。"""
        if not self.available or self._swish_channel is None:
            return
        if self._swish_channel.get_busy():
            return
        pool = self.pools.get("swish")
        if not pool:
            return
        self._swish_level = 0.0
        self._swish_channel.set_volume(0.0)
        self._swish_channel.play(pool[0], loops=-1, fade_ms=90)

    def update_swish(self, level: float, dry: float = 0.0) -> None:
        """按落笔速度与墨量调整沙沙声的音量（每帧调用）。

        :param level: 0..1，落笔越快越响
        :type level: float
        :param dry: 0..1，墨越少声音越干（越轻）
        :type dry: float
        """
        if not self.available or self._swish_channel is None:
            return
        target = clamp(level, 0.0, 1.0)
        # 平滑跟随，避免鼠标速度抖动直接变成音量跳变
        self._swish_level += (target - self._swish_level) * 0.25
        self._swish_channel.set_volume(clamp(0.30 * self._swish_level * (1.0 - 0.45 * dry), 0.0, 1.0))

    def stop_swish(self) -> None:
        """停止循环的沙沙声（带淡出，不「咔」断）。"""
        if self._swish_channel is None:
            return
        self._swish_level = 0.0
        self._swish_channel.fadeout(110)

    def update_heartbeat(self, level: float) -> None:
        """按生态值播放/调低心跳声（每帧调用；``level`` 为 0 时停止）。

        :param level: 0..1，生态越低越强
        :type level: float
        """
        if not self.available or self._heart_channel is None:
            return
        level = clamp(level, 0.0, 1.0)
        if level <= 0.02:
            if self._heart_active:
                self._heart_channel.fadeout(500)
                self._heart_active = False
            return
        if not self._heart_channel.get_busy():
            pool = self.pools.get("heart")
            if not pool:
                return
            self._heart_channel.set_volume(0.0)
            self._heart_channel.play(pool[0], loops=-1, fade_ms=800)
            self._heart_active = True
        self._heart_channel.set_volume(clamp(0.08 + 0.14 * level, 0.0, 1.0))

    def stop_all_loops(self) -> None:
        """停掉笔触与心跳两个循环音（离开对局时清理）。"""
        self.stop_swish()
        if self._heart_channel is not None:
            self._heart_channel.fadeout(300)
        self._heart_active = False

    def dump(self, audio_dir: Path) -> List[str]:
        """把全部音效（含变体）导出为 wav 文件。

        :param audio_dir: 输出目录
        :type audio_dir: Path
        :return: 已写出的文件名列表
        :rtype: List[str]
        """
        written: List[str] = []
        if not self.raw:
            return written
        audio_dir.mkdir(parents=True, exist_ok=True)
        # wave 仅在此处用到，放在函数内导入以保持顶部依赖精简
        import wave

        for name, data in self.raw.items():
            path = audio_dir / f"{name}.wav"
            with wave.open(str(path), "wb") as handle:
                handle.setnchannels(1)
                handle.setsampwidth(2)
                handle.setframerate(self.RATE)
                handle.writeframes(data)
            written.append(path.name)
        return written
