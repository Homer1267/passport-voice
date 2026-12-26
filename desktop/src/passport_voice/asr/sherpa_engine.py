"""sherpa-onnx 本地 SenseVoiceSmall 识别引擎（中英混说极速、低资源占用）。"""

from __future__ import annotations

import importlib.util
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


def is_sherpa_installed() -> bool:
    return importlib.util.find_spec("sherpa_onnx") is not None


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
    """基于 sherpa-onnx 的 SenseVoiceSmall 本地极速引擎。"""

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
        del language, hotwords  # SenseVoice 自动语种识别；热词由下游表达优化规则与 LLM 保障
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
        samples = pcm16_bytes_to_float32_samples(pcm_bytes)
        t0 = time.perf_counter()
        with self._lock:
            stream = recognizer.create_stream()
            stream.accept_waveform(16000, samples)
            recognizer.decode_stream(stream)
            result = stream.result
            text = str(getattr(result, "text", "") or "").strip()
            detected_lang = str(getattr(result, "lang", "") or "auto").strip("<>| ")
        asr_ms = int((time.perf_counter() - t0) * 1000)

        return TranscriptionResult(
            text=text,
            language=detected_lang or "auto",
            duration_ms=duration,
            asr_ms=asr_ms,
            engine=self.engine_name,
            model=f"SenseVoiceSmall ({self.resolved_model_file})",
        )
