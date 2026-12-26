"""sherpa-onnx 本地 SenseVoiceSmall 识别引擎（中英混说高精度、原生标点与 ITN）。"""

from __future__ import annotations

import array
import importlib.util
import math
import threading
import time
from pathlib import Path
from typing import Any

from ..config import get_models_dir
from .base import (
    ASREngine,
    TranscriptionResult,
    pcm16_bytes_to_float32_samples,
    pcm_duration_ms,
)

DEFAULT_SENSEVOICE_DIRNAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
_SAMPLE_RATE = 16000
_BYTES_PER_SAMPLE = 2


def is_sherpa_installed() -> bool:
    return importlib.util.find_spec("sherpa_onnx") is not None


def _split_pcm_for_sensevoice(
    pcm_bytes: bytes,
    *,
    max_sec: float = 22.0,
    min_sec: float = 14.0,
) -> list[bytes]:
    """按静音低能量窗口切分长音频，避免超过 SenseVoice 30s 上下文上限或截断词语。"""
    if not pcm_bytes:
        return []
    total_bytes = len(pcm_bytes) - (len(pcm_bytes) % _BYTES_PER_SAMPLE)
    if total_bytes <= 0:
        return []
    pcm = pcm_bytes[:total_bytes]
    # <= 24s 直接整段送入，最大化上下文准确率
    if total_bytes <= int(24.0 * _SAMPLE_RATE * _BYTES_PER_SAMPLE):
        return [pcm]

    window_bytes = int(0.2 * _SAMPLE_RATE * _BYTES_PER_SAMPLE)  # 200ms 能量窗
    min_bytes = int(min_sec * _SAMPLE_RATE * _BYTES_PER_SAMPLE)
    max_bytes = int(max_sec * _SAMPLE_RATE * _BYTES_PER_SAMPLE)
    if min_bytes >= max_bytes:
        min_bytes = max(window_bytes, max_bytes // 2)

    chunks: list[bytes] = []
    cursor = 0
    while cursor < total_bytes:
        remaining = total_bytes - cursor
        if remaining <= max_bytes or remaining <= int(24.0 * _SAMPLE_RATE * _BYTES_PER_SAMPLE):
            chunks.append(pcm[cursor:total_bytes])
            break

        search_start = cursor + min_bytes
        search_end = min(total_bytes, cursor + max_bytes)
        best_cut = search_end
        best_rms = float("inf")

        for win_pos in range(search_start, max(search_start + 1, search_end - window_bytes + 1), window_bytes):
            win = pcm[win_pos : win_pos + window_bytes]
            if len(win) < _BYTES_PER_SAMPLE:
                continue
            samples = array.array("h")
            samples.frombytes(win)
            if not samples:
                continue
            # 能量越低越接近说话停顿
            mean_sq = sum(s * s for s in samples) / len(samples)
            rms = math.sqrt(mean_sq)
            if rms < best_rms:
                best_rms = rms
                best_cut = win_pos + (window_bytes // 2)
                best_cut -= best_cut % _BYTES_PER_SAMPLE

        chunks.append(pcm[cursor:best_cut])
        cursor = best_cut

    return [c for c in chunks if c]


def resolve_sensevoice_model_dir(configured_dir: str = "") -> Path | None:
    """按配置路径或默认本地模型目录定位 SenseVoiceSmall 模型。"""
    candidates: list[Path] = []
    if configured_dir.strip():
        candidates.append(Path(configured_dir).expanduser())
    models_root = get_models_dir()
    candidates.append(models_root / DEFAULT_SENSEVOICE_DIRNAME)
    if models_root.exists():
        for child in sorted(models_root.iterdir()):
            if child.is_dir() and "sense" in child.name.lower():
                candidates.append(child)

    for folder in candidates:
        if not folder.is_dir():
            continue
        if (folder / "tokens.txt").is_file() and (
            (folder / "model.int8.onnx").is_file() or (folder / "model.onnx").is_file()
        ):
            return folder
    return None


class SherpaSenseVoiceEngine(ASREngine):
    """基于 sherpa-onnx 的 SenseVoiceSmall 本地高精度 CPU 引擎。"""

    engine_name = "sherpa-onnx"

    def __init__(self, model_dir: str = "", num_threads: int = 4) -> None:
        self.configured_model_dir = model_dir
        self.num_threads = max(1, int(num_threads or 4))
        self.resolved_model_dir: Path | None = None
        self.resolved_model_file = ""
        self._recognizer: Any = None
        self._lock = threading.Lock()

    def is_loaded(self) -> bool:
        return self._recognizer is not None

    def unload(self) -> None:
        with self._lock:
            self._recognizer = None

    def warmup(self) -> None:
        """预加载 SenseVoiceSmall 并执行 0.2s 静音预热解码。"""
        recognizer = self._ensure_loaded()
        samples = pcm16_bytes_to_float32_samples(b"\x00" * int(0.2 * _SAMPLE_RATE * _BYTES_PER_SAMPLE))
        with self._lock:
            stream = recognizer.create_stream()
            stream.accept_waveform(_SAMPLE_RATE, samples)
            recognizer.decode_stream(stream)

    def _ensure_loaded(self) -> Any:
        if not is_sherpa_installed():
            raise RuntimeError(
                "未安装 sherpa-onnx。请运行 pip install sherpa-onnx numpy"
            )
        with self._lock:
            if self._recognizer is not None:
                return self._recognizer
            folder = resolve_sensevoice_model_dir(self.configured_model_dir)
            if folder is None:
                raise RuntimeError(
                    "未找到 SenseVoiceSmall 本地模型目录。"
                    "请运行 python scripts/download_models.py --engine sensevoice，"
                    "或在设置页指定包含 model.int8.onnx 与 tokens.txt 的目录。"
                )
            model_file = folder / "model.int8.onnx"
            if not model_file.is_file():
                model_file = folder / "model.onnx"
            tokens_file = folder / "tokens.txt"

            import sherpa_onnx

            self.resolved_model_dir = folder
            self.resolved_model_file = model_file.name
            self._recognizer = sherpa_onnx.OfflineRecognizer.from_sense_voice(
                model=str(model_file),
                tokens=str(tokens_file),
                num_threads=self.num_threads,
                use_itn=True,
                language="auto",
                provider="cpu",
                debug=False,
            )
            return self._recognizer

    def transcribe(
        self,
        pcm_bytes: bytes,
        *,
        language: str = "auto",
        hotwords: list[dict[str, Any]] | None = None,
    ) -> TranscriptionResult:
        del language, hotwords  # SenseVoice 自动语种识别；热词由下游规则与可选 LLM 保障
        duration = pcm_duration_ms(pcm_bytes)
        if duration < 100:
            return TranscriptionResult(
                text="",
                language="auto",
                duration_ms=duration,
                asr_ms=0,
                engine=self.engine_name,
                model="SenseVoiceSmall",
            )

        recognizer = self._ensure_loaded()
        chunks = _split_pcm_for_sensevoice(pcm_bytes)
        t0 = time.perf_counter()
        parts: list[str] = []
        detected_lang = "auto"
        with self._lock:
            for chunk in chunks:
                samples = pcm16_bytes_to_float32_samples(chunk)
                stream = recognizer.create_stream()
                stream.accept_waveform(_SAMPLE_RATE, samples)
                recognizer.decode_stream(stream)
                result = stream.result
                chunk_text = str(getattr(result, "text", "") or "").strip()
                if chunk_text:
                    parts.append(chunk_text)
                lang = str(getattr(result, "lang", "") or "").strip("<>| ")
                if lang:
                    detected_lang = lang
        asr_ms = int((time.perf_counter() - t0) * 1000)

        return TranscriptionResult(
            text=" ".join(parts).strip() if len(parts) > 1 and all(p.isascii() for p in parts) else "".join(parts).strip(),
            language=detected_lang or "auto",
            duration_ms=duration,
            asr_ms=asr_ms,
            engine=self.engine_name,
            model=f"SenseVoiceSmall ({self.resolved_model_file})",
        )
