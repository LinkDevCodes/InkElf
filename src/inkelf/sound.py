"""纯 Python 音效合成。

用正弦波、噪声与包络拼出笔触、墨灵诞生、吃光、屏障开裂、墨蚀、诱饵、
胜负等音效；不需要 numpy，也不需要外部音频文件。``dump`` 可以把它们
写成 wav，方便试听。"""

from __future__ import annotations

import math
import random
from pathlib import Path
from array import array
from typing import (
    Callable,
    Dict,
    List,
    Optional,
)

import pygame

from .utils import (
    clamp,
)

class SoundBank:
    """纯 Python 合成的音效库。

    所有声音都由正弦波与噪声在内存里「算」出来，再塞给
    ``pygame.mixer.Sound``，因此仓库里不需要任何 wav/ogg 文件。
    若运行环境没有音频设备，``available`` 会为 ``False``，游戏静默运行。

    :cvar RATE: 采样率（单声道 16 bit）
    """

    RATE: int = 44100

    def __init__(self, enabled: bool = True) -> None:
        #: 音频是否可用
        self.available: bool = False
        #: 音效名 → Sound 对象
        self.sounds: Dict[str, pygame.mixer.Sound] = {}
        #: 音效名 → 原始 PCM 数据（供 --dump-assets 导出 wav）
        self.raw: Dict[str, bytes] = {}
        self._swish_sound: Optional[pygame.mixer.Sound] = None
        self._swish_channel: Optional[pygame.mixer.Channel] = None
        if not enabled:
            return
        try:
            # 强制单声道，这样 Sound(buffer=...) 与合成数据严格对应
            if pygame.mixer.get_init() is not None:
                pygame.mixer.quit()
            pygame.mixer.init(frequency=self.RATE, size=-16, channels=1, buffer=512)
            self.available = True
        except pygame.error:  # pragma: no cover - 无声卡环境
            self.available = False
            return
        try:
            self._build()
        except Exception:  # pragma: no cover - 音频异常不应影响游戏
            self.available = False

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
        wave: str = "sine",
        attack: float = 0.008,
        decay: float = 3.2,
    ) -> None:
        """往音轨里叠加一个带包络的音符。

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
        :param wave: 波形（sine / tri）
        :type wave: str
        :param attack: 起音时间（秒）
        :type attack: float
        :param decay: 衰减指数
        :type decay: float
        """
        total = len(track)
        offset = int(start * self.RATE)
        samples = int(duration * self.RATE)
        for i in range(samples):
            index = offset + i
            if index < 0:
                continue
            if index >= total:
                break
            t = i / self.RATE
            env = min(1.0, t / attack) if attack > 0.0 else 1.0
            env *= math.exp(-decay * t / max(1e-3, duration))
            phase = math.tau * freq * t
            if wave == "tri":
                sample = 2.0 / math.pi * math.asin(math.sin(phase))
            else:
                sample = math.sin(phase) + 0.25 * math.sin(phase * 2.0)
            track[index] += sample * volume * env

    def _add_noise(
        self,
        track: List[float],
        start: float,
        duration: float,
        volume: float,
        rng: random.Random,
        decay: float = 5.0,
        smooth: float = 0.0,
    ) -> None:
        """往音轨里叠加一段带包络的噪声（用于笔触、撕裂等质感）。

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
        :param smooth: 低通平滑系数（0..1，越大越闷）
        :type smooth: float
        """
        total = len(track)
        offset = int(start * self.RATE)
        samples = int(duration * self.RATE)
        previous = 0.0
        for i in range(samples):
            index = offset + i
            if index >= total:
                break
            t = i / self.RATE
            env = math.exp(-decay * t / max(1e-3, duration))
            value = rng.uniform(-1.0, 1.0)
            if smooth > 0.0:
                value = value * (1.0 - smooth) + previous * smooth
            previous = value
            track[index] += value * volume * env

    def _pack(self, track: List[float]) -> bytes:
        """把浮点音轨转成 16 bit 单声道 PCM。

        :param track: 浮点音轨
        :type track: List[float]
        :return: PCM 字节
        :rtype: bytes
        """
        pcm = array("h")
        for value in track:
            pcm.append(int(clamp(value, -1.0, 1.0) * 32767.0))
        return pcm.tobytes()

    def _register(self, name: str, duration: float, builder: Callable[[List[float]], None]) -> None:
        """生成一条音效并注册。

        :param name: 音效名
        :type name: str
        :param duration: 时长（秒）
        :type duration: float
        :param builder: 负责往音轨里写波形的回调
        :type builder: Callable[[List[float]], None]
        """
        track = [0.0] * int(duration * self.RATE)
        builder(track)
        data = self._pack(track)
        self.raw[name] = data
        self.sounds[name] = pygame.mixer.Sound(buffer=data)

    # ------------------------------------------------------------------ #
    # 具体音色
    # ------------------------------------------------------------------ #
    def _build(self) -> None:
        """构建全部音效。"""
        rng = random.Random(20240101)

        def build_swish(track: List[float]) -> None:
            # 笔尖划过纸面：闷闷的沙沙声
            self._add_noise(track, 0.0, 0.55, 0.22, rng, decay=3.0, smooth=0.86)

        def build_born(track: List[float]) -> None:
            # 墨灵诞生：三个上行音，像一滴墨落进水里
            self._add_note(track, 392.0, 0.00, 0.55, 0.16, decay=4.0)
            self._add_note(track, 523.25, 0.09, 0.60, 0.14, decay=4.0)
            self._add_note(track, 659.25, 0.19, 0.70, 0.12, decay=3.4)

        def build_eat(track: List[float]) -> None:
            # 吃到光点：清脆的小铃
            self._add_note(track, 1046.5, 0.00, 0.45, 0.16, decay=7.0)
            self._add_note(track, 1568.0, 0.03, 0.30, 0.07, decay=9.0)

        def build_crack(track: List[float]) -> None:
            # 屏障被磨断：一声干裂
            self._add_noise(track, 0.0, 0.22, 0.30, rng, decay=9.0, smooth=0.15)
            self._add_note(track, 160.0, 0.0, 0.18, 0.12, decay=10.0)

        def build_erosion(track: List[float]) -> None:
            # 墨蚀出现/侵蚀：很低的地鸣
            self._add_note(track, 55.0, 0.0, 1.30, 0.20, decay=2.2)
            self._add_noise(track, 0.0, 1.20, 0.10, rng, decay=2.6, smooth=0.94)

        def build_bait(track: List[float]) -> None:
            # 朱砂落下：短促的「嗒」
            self._add_note(track, 320.0, 0.0, 0.30, 0.16, decay=9.0)
            self._add_noise(track, 0.0, 0.10, 0.12, rng, decay=14.0, smooth=0.4)

        def build_win(track: List[float]) -> None:
            # 胜利：上行四音
            for index, freq in enumerate((523.25, 659.25, 783.99, 1046.5)):
                self._add_note(track, freq, index * 0.16, 0.9, 0.13, decay=2.6)

        def build_lose(track: List[float]) -> None:
            # 失败：缓慢下坠
            for index, freq in enumerate((220.0, 185.0, 146.83)):
                self._add_note(track, freq, index * 0.34, 0.95, 0.15, decay=2.8)

        def build_click(track: List[float]) -> None:
            # 界面点击
            self._add_note(track, 880.0, 0.0, 0.07, 0.10, decay=16.0)

        self._register("swish", 0.6, build_swish)
        self._register("born", 1.0, build_born)
        self._register("eat", 0.7, build_eat)
        self._register("crack", 0.35, build_crack)
        self._register("erosion", 1.4, build_erosion)
        self._register("bait", 0.4, build_bait)
        self._register("win", 2.4, build_win)
        self._register("lose", 1.9, build_lose)
        self._register("click", 0.1, build_click)
        self._swish_sound = self.sounds.get("swish")

    # ------------------------------------------------------------------ #
    # 播放
    # ------------------------------------------------------------------ #
    def play(self, name: str, volume: float = 1.0) -> None:
        """播放一个音效。

        :param name: 音效名
        :type name: str
        :param volume: 音量 0..1
        :type volume: float
        """
        if not self.available:
            return
        sound = self.sounds.get(name)
        if sound is None:
            return
        channel = sound.play()
        if channel is not None:
            channel.set_volume(clamp(volume, 0.0, 1.0))

    def start_swish(self) -> None:
        """开始循环播放「正在画」的沙沙声。"""
        if not self.available or self._swish_sound is None:
            return
        if self._swish_channel is not None and self._swish_channel.get_busy():
            return
        self._swish_channel = self._swish_sound.play(loops=-1)
        if self._swish_channel is not None:
            self._swish_channel.set_volume(0.35)

    def stop_swish(self) -> None:
        """停止循环的沙沙声。"""
        if self._swish_channel is not None:
            self._swish_channel.stop()
            self._swish_channel = None

    def dump(self, audio_dir: Path) -> List[str]:
        """把音效导出为 wav 文件。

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
