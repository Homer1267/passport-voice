"""ASR 引擎抽象接口与音频格式辅助函数。"""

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
    """将小端 int16 PCM 转为 [-1.0, 1.0] float32 数组（有 numpy 时返回 ndarray，否则返回 array('f')）。"""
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


class ASREngine(ABC):
    """本地语音识别引擎基类。"""

    engine_name: str = ""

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
