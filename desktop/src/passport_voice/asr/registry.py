"""本地多引擎管理器：实时流式 preview（Zipformer）+ 结束高精度终稿（SenseVoiceSmall）+ faster-whisper。"""

from __future__ import annotations

import threading
from typing import Any

from ..config import AppConfig, get_models_dir
from .base import ASREngine, StreamingASRSession, TranscriptionResult
from .faster_whisper_engine import (
    FasterWhisperEngine,
    detect_cuda_device_count,
    is_cuda_runtime_usable,
    is_faster_whisper_installed,
    resolve_whisper_runtime,
)
from .sherpa_engine import (
    SherpaSenseVoiceEngine,
    is_sherpa_installed,
    resolve_sensevoice_model_dir,
)
from .sherpa_streaming_engine import (
    SherpaStreamingEngine,
    resolve_streaming_model_dir,
)


class ASRManager:
    """统一管理主引擎与可选高精度终稿引擎（SenseVoiceSmall）。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._active_engine: ASREngine | None = None
        self._active_key: tuple[str, ...] | None = None
        self._refine_engine: SherpaSenseVoiceEngine | None = None
        self._refine_key: tuple[str, ...] | None = None

    def get_capabilities(self, cfg: AppConfig) -> dict[str, Any]:
        cuda_count = detect_cuda_device_count()
        cuda_usable = is_cuda_runtime_usable()
        whisper_dev, whisper_comp = resolve_whisper_runtime(
            cfg.whisper_device, cfg.whisper_compute_type
        )
        sensevoice_dir = resolve_sensevoice_model_dir(cfg.sherpa_model_dir)
        streaming_resolved = resolve_streaming_model_dir(cfg.streaming_model_dir)
        primary_sv_loaded = (
            self._active_engine is not None
            and self._active_engine.engine_name == "sherpa-onnx"
            and self._active_engine.is_loaded()
        )
        refine_loaded = self._refine_engine is not None and self._refine_engine.is_loaded()
        return {
            "activeEngine": cfg.asr_engine,
            "cudaDevices": cuda_count,
            "cudaUsable": cuda_usable,
            "modelsDir": str(get_models_dir()),
            "refineReady": sensevoice_dir is not None and is_sherpa_installed(),
            "refineLoaded": refine_loaded or primary_sv_loaded,
            "engines": {
                "sherpa-streaming": {
                    "installed": is_sherpa_installed(),
                    "streaming": True,
                    "modelDirFound": streaming_resolved is not None,
                    "resolvedModelDir": str(streaming_resolved[0]) if streaming_resolved else "",
                    "loaded": (
                        self._active_engine is not None
                        and self._active_engine.engine_name == "sherpa-streaming"
                        and self._active_engine.is_loaded()
                    ),
                },
                "sherpa-onnx": {
                    "installed": is_sherpa_installed(),
                    "streaming": False,
                    "modelDirFound": sensevoice_dir is not None,
                    "resolvedModelDir": str(sensevoice_dir) if sensevoice_dir else "",
                    "loaded": primary_sv_loaded or refine_loaded,
                },
                "faster-whisper": {
                    "installed": is_faster_whisper_installed(),
                    "streaming": False,
                    "model": cfg.whisper_model,
                    "resolvedDevice": whisper_dev,
                    "resolvedComputeType": whisper_comp,
                    "loaded": (
                        self._active_engine is not None
                        and self._active_engine.engine_name == "faster-whisper"
                        and self._active_engine.is_loaded()
                    ),
                },
            },
        }

    def _build_key(self, cfg: AppConfig) -> tuple[str, ...]:
        if cfg.asr_engine == "sherpa-streaming":
            return ("sherpa-streaming", cfg.streaming_model_dir, str(cfg.sherpa_num_threads))
        if cfg.asr_engine == "sherpa-onnx":
            return ("sherpa-onnx", cfg.sherpa_model_dir, str(cfg.sherpa_num_threads))
        return (
            "faster-whisper",
            cfg.whisper_model,
            cfg.whisper_device,
            cfg.whisper_compute_type,
        )

    def _get_engine(self, cfg: AppConfig) -> ASREngine:
        key = self._build_key(cfg)
        with self._lock:
            if self._active_engine is not None and self._active_key == key:
                return self._active_engine
            if self._active_engine is not None:
                self._active_engine.unload()
                self._active_engine = None
            if cfg.asr_engine == "sherpa-streaming":
                engine: ASREngine = SherpaStreamingEngine(
                    model_dir=cfg.streaming_model_dir,
                    num_threads=cfg.sherpa_num_threads,
                )
            elif cfg.asr_engine == "sherpa-onnx":
                engine = SherpaSenseVoiceEngine(
                    model_dir=cfg.sherpa_model_dir,
                    num_threads=cfg.sherpa_num_threads,
                )
            else:
                engine = FasterWhisperEngine(
                    model_name=cfg.whisper_model,
                    device=cfg.whisper_device,
                    compute_type=cfg.whisper_compute_type,
                )
            self._active_engine = engine
            self._active_key = key
            return engine

    def _get_refine_engine(self, cfg: AppConfig) -> SherpaSenseVoiceEngine | None:
        if cfg.asr_engine != "sherpa-streaming" or not cfg.enable_offline_refine:
            return None
        if not is_sherpa_installed():
            return None
        if resolve_sensevoice_model_dir(cfg.sherpa_model_dir) is None:
            return None
        key = ("refine", cfg.sherpa_model_dir, str(cfg.sherpa_num_threads))
        with self._lock:
            if self._refine_engine is not None and self._refine_key == key:
                return self._refine_engine
            if self._refine_engine is not None:
                self._refine_engine.unload()
                self._refine_engine = None
            engine = SherpaSenseVoiceEngine(
                model_dir=cfg.sherpa_model_dir,
                num_threads=cfg.sherpa_num_threads,
            )
            self._refine_engine = engine
            self._refine_key = key
            return engine

    def warmup(self, cfg: AppConfig) -> None:
        engine = self._get_engine(cfg)
        engine.warmup()

    def warmup_refine(self, cfg: AppConfig) -> bool:
        engine = self._get_refine_engine(cfg)
        if engine is None:
            return False
        engine.warmup()
        return True

    def refine_transcribe(self, pcm_bytes: bytes, cfg: AppConfig) -> TranscriptionResult | None:
        """说话结束后使用 SenseVoiceSmall 对整段音频执行高精度全局识别（含原生标点与 ITN）。"""
        engine = self._get_refine_engine(cfg)
        if engine is None:
            return None
        return engine.transcribe(
            pcm_bytes,
            language="auto",
            hotwords=cfg.hotwords,
        )

    def create_streaming_session(self, cfg: AppConfig) -> StreamingASRSession | None:
        engine = self._get_engine(cfg)
        return engine.create_streaming_session(
            language=cfg.whisper_language,
            hotwords=cfg.hotwords,
        )

    def transcribe(self, pcm_bytes: bytes, cfg: AppConfig) -> TranscriptionResult:
        engine = self._get_engine(cfg)
        return engine.transcribe(
            pcm_bytes,
            language=cfg.whisper_language,
            hotwords=cfg.hotwords,
        )

    def unload(self) -> None:
        with self._lock:
            if self._active_engine is not None:
                self._active_engine.unload()
                self._active_engine = None
                self._active_key = None
            if self._refine_engine is not None:
                self._refine_engine.unload()
                self._refine_engine = None
                self._refine_key = None
