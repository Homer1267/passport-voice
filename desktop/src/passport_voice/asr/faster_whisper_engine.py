"""faster-whisper 本地识别引擎（支持 RTX 3060 Ti CUDA float16 与 CPU int8）。"""

from __future__ import annotations

import ctypes
import importlib.util
import sys
import threading
import time
from typing import Any

from .base import (
    ASREngine,
    TranscriptionResult,
    format_hotwords_prompt,
    pcm16_bytes_to_float32_samples,
    pcm_duration_ms,
)


def is_faster_whisper_installed() -> bool:
    return importlib.util.find_spec("faster_whisper") is not None


def detect_cuda_device_count() -> int:
    if importlib.util.find_spec("ctranslate2") is None:
        return 0
    try:
        import ctranslate2

        return int(ctranslate2.get_cuda_device_count())
    except Exception:
        return 0


def is_cuda_runtime_usable() -> bool:
    """确认不仅检测到 GPU，且 CUDA 运行库（如 cublas64_12.dll）实际可加载。"""
    if detect_cuda_device_count() <= 0:
        return False
    if sys.platform == "win32":
        for dll in ("cublas64_12.dll",):
            try:
                ctypes.CDLL(dll)
            except OSError:
                return False
    return True


def resolve_whisper_runtime(device: str = "auto", compute_type: str = "auto") -> tuple[str, str]:
    dev = (device or "auto").lower()
    comp = (compute_type or "auto").lower()
    if dev == "auto":
        dev = "cuda" if is_cuda_runtime_usable() else "cpu"
    elif dev == "cuda" and not is_cuda_runtime_usable():
        dev = "cpu"
    if comp == "auto":
        comp = "float16" if dev == "cuda" else "int8"
    return dev, comp


class FasterWhisperEngine(ASREngine):
    """基于 CTranslate2 的本地 faster-whisper 引擎，线程安全且支持热词提示。"""

    engine_name = "faster-whisper"

    def __init__(
        self,
        model_name: str = "large-v3-turbo",
        device: str = "auto",
        compute_type: str = "auto",
    ) -> None:
        self.model_name = model_name
        self.requested_device = device
        self.requested_compute_type = compute_type
        self.resolved_device = ""
        self.resolved_compute_type = ""
        self._model: Any = None
        self._lock = threading.Lock()

    def is_loaded(self) -> bool:
        return self._model is not None

    def unload(self) -> None:
        with self._lock:
            self._model = None

    def warmup(self) -> None:
        self._ensure_loaded()

    def _ensure_loaded(self) -> Any:
        if not is_faster_whisper_installed():
            raise RuntimeError(
                "未安装 faster-whisper。请运行 pip install faster-whisper numpy"
            )
        with self._lock:
            if self._model is not None:
                return self._model
            from faster_whisper import WhisperModel

            device, compute_type = resolve_whisper_runtime(
                self.requested_device, self.requested_compute_type
            )
            self.resolved_device = device
            self.resolved_compute_type = compute_type
            self._model = WhisperModel(
                self.model_name,
                device=device,
                compute_type=compute_type,
            )
            return self._model

    def transcribe(
        self,
        pcm_bytes: bytes,
        *,
        language: str = "zh",
        hotwords: list[dict[str, Any]] | None = None,
    ) -> TranscriptionResult:
        duration = pcm_duration_ms(pcm_bytes)
        if duration < 100:
            return TranscriptionResult(
                text="",
                language=language,
                duration_ms=duration,
                asr_ms=0,
                engine=self.engine_name,
                model=self.model_name,
            )

        model = self._ensure_loaded()
        audio = pcm16_bytes_to_float32_samples(pcm_bytes)
        hw_list = hotwords or []
        hw_terms = [str(item.get("term", "")).strip() for item in hw_list if str(item.get("term", "")).strip()]
        initial_prompt = format_hotwords_prompt(hw_list) or None
        hotwords_str = ", ".join(hw_terms) if hw_terms else None
        lang = None if not language or language.lower() == "auto" else language

        t0 = time.perf_counter()
        with self._lock:
            kwargs: dict[str, Any] = {
                "language": lang,
                "beam_size": 5,
                "vad_filter": True,
                "initial_prompt": initial_prompt,
            }
            if hotwords_str:
                kwargs["hotwords"] = hotwords_str
            try:
                segments, info = model.transcribe(audio, **kwargs)
            except TypeError:
                # 兼容旧版 faster-whisper 无 hotwords 参数的情况
                kwargs.pop("hotwords", None)
                segments, info = model.transcribe(audio, **kwargs)
            text = "".join(seg.text for seg in segments).strip()
            detected_lang = str(getattr(info, "language", "") or language)

        asr_ms = int((time.perf_counter() - t0) * 1000)
        return TranscriptionResult(
            text=text,
            language=detected_lang,
            duration_ms=duration,
            asr_ms=asr_ms,
            engine=self.engine_name,
            model=f"{self.model_name} ({self.resolved_device}/{self.resolved_compute_type})",
        )
