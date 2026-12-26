"""ASR 引擎抽象接口、流式识别会话与音频格式辅助函数。"""

from __future__ import annotations

from abc import ABC, abstractmethod
from array import array
from dataclasses import dataclass
from typing import Any


@dataclass
class TranscriptionResult:
    text: str
    language: str = ""
    duration_ms: int = 0
    asr_ms: int = 0
    engine: str = ""
    model: str = ""


def pcm16_bytes_to_float32_samples(pcm_bytes: bytes) -> Any:
    """将小端 int16 PCM 转为 [-1.0, 1.0] float32 数组（有 numpy 时返回 ndarray，否则返回 list）。"""
    try:
        import numpy as np

        if not pcm_bytes:
            return np.zeros((0,), dtype=np.float32)
        return np.frombuffer(pcm_bytes, dtype="<i2").astype(np.float32) / 32768.0
    except ImportError:
        arr = array("h")
        arr.frombytes(pcm_bytes)
        return [s / 32768.0 for s in arr]


def pcm_duration_ms(pcm_bytes: bytes, sample_rate: int = 16000) -> int:
    sample_count = len(pcm_bytes) // 2
    return int(sample_count * 1000 / sample_rate)


def format_hotwords_prompt(hotwords: list[dict[str, Any]]) -> str:
    terms = [str(item.get("term", "")).strip() for item in hotwords if str(item.get("term", "")).strip()]
    if not terms:
        return ""
    return "常用专有词：" + "、".join(terms) + "。"


class StreamingASRSession(ABC):
    """实时流式语音识别会话：录音期间持续 feed，结束时秒级 finish。"""

    @abstractmethod
    def feed(self, pcm_bytes: bytes) -> str | None:
        """喂入新增的 16kHz 单声道 int16 PCM；若产出新的 partial 文本则返回该文本。"""

    @abstractmethod
    def finish(self) -> TranscriptionResult:
        """推入尾部静音并完成最终解码。"""

    @abstractmethod
    def cancel(self) -> None:
        """中止并释放流式会话。"""


class ASREngine(ABC):
    """本地语音识别引擎基类。"""

    engine_name: str = ""

    def warmup(self) -> None:
        """可选：提前加载模型到内存/显存，避免首次录音卡顿。"""

    def create_streaming_session(
        self,
        *,
        language: str = "zh",
        hotwords: list[dict[str, Any]] | None = None,
    ) -> StreamingASRSession | None:
        """若引擎支持边说边识别，返回一个新的流式会话；否则返回 None。"""
        del language, hotwords
        return None

    @abstractmethod
    def transcribe(
        self,
        pcm_bytes: bytes,
        *,
        language: str = "zh",
        hotwords: list[dict[str, Any]] | None = None,
    ) -> TranscriptionResult:
        """识别 16kHz 单声道 int16 little-endian PCM。"""

    @abstractmethod
    def unload(self) -> None:
        """释放内存/显存中的模型资源。"""

    @abstractmethod
    def is_loaded(self) -> bool:
        """返回当前是否已加载模型。"""
