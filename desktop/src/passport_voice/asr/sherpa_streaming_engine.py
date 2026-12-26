"""sherpa-onnx 实时流式语音识别引擎（Streaming Paraformer 中英双语 / Zipformer）。

实现真正的「边说边识别」：录音过程中持续按块解码并实时输出字幕，
松手结束时仅需解码尾部约 0.35s 静音（通常 30~120 ms 完成最终上屏）。
"""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path
from typing import Any

from ..config import get_models_dir
from .base import (
    ASREngine,
    StreamingASRSession,
    TranscriptionResult,
    pcm16_bytes_to_float32_samples,
    pcm_duration_ms,
)

DEFAULT_STREAMING_PARAFORMER_DIR = "sherpa-onnx-streaming-paraformer-bilingual-zh-en"
_STREAM_CHUNK_BYTES = 160 * 16 * 2  # 160 ms @ 16 kHz / int16 mono = 5120 bytes
_TAIL_SILENCE_BYTES = 350 * 16 * 2  # 350 ms 尾部静音帮助模型收尾最后几个字


def is_sherpa_installed() -> bool:
    return importlib.util.find_spec("sherpa_onnx") is not None


def _inspect_streaming_dir(folder: Path) -> tuple[str, dict[str, Path]] | None:
    if not folder.is_dir():
        return None
    tokens = folder / "tokens.txt"
    if not tokens.is_file():
        return None

    # 1. 兼容 Streaming Zipformer Transducer（含 joiner*.onnx，如 2025-06-30 命名或带 epoch 后缀）
    join_list = sorted(folder.glob("joiner*.int8.onnx")) or sorted(folder.glob("joiner*.onnx"))
    enc_list = sorted(folder.glob("encoder*.int8.onnx")) or sorted(folder.glob("encoder*.onnx"))
    dec_list = sorted(folder.glob("decoder*.int8.onnx")) or sorted(folder.glob("decoder*.onnx"))
    if join_list and enc_list and dec_list:
        return (
            "transducer",
            {
                "tokens": tokens,
                "encoder": enc_list[0],
                "decoder": dec_list[0],
                "joiner": join_list[0],
            },
        )

    # 2. Streaming Paraformer（encoder + decoder，无 joiner）
    enc = folder / "encoder.int8.onnx"
    if not enc.is_file():
        enc = folder / "encoder.onnx"
    dec = folder / "decoder.int8.onnx"
    if not dec.is_file():
        dec = folder / "decoder.onnx"
    if enc.is_file() and dec.is_file():
        return ("paraformer", {"tokens": tokens, "encoder": enc, "decoder": dec})

    return None


def resolve_streaming_model_dir(configured_dir: str = "") -> tuple[Path, str, dict[str, Path]] | None:
    candidates: list[Path] = []
    if configured_dir.strip():
        candidates.append(Path(configured_dir).expanduser())
    models_root = get_models_dir()
    candidates.append(models_root / DEFAULT_STREAMING_PARAFORMER_DIR)
    if models_root.exists():
        for child in sorted(models_root.iterdir()):
            if child.is_dir() and "streaming" in child.name.lower():
                candidates.append(child)
    for folder in candidates:
        matched = _inspect_streaming_dir(folder)
        if matched is not None:
            kind, files = matched
            return folder, kind, files
    return None


class _SherpaStreamingSession(StreamingASRSession):
    def __init__(
        self,
        recognizer: Any,
        lock: threading.Lock,
        model_label: str,
    ) -> None:
        self._recognizer = recognizer
        self._lock = lock
        self._model_label = model_label
        with self._lock:
            self._stream = recognizer.create_stream()
        self._pending = bytearray()
        self._total_bytes = 0
        self._last_text = ""
        self._closed = False
        self._decode_ms = 0

    def _decode_chunk_unlocked(self, pcm_bytes: bytes) -> str:
        samples = pcm16_bytes_to_float32_samples(pcm_bytes)
        t0 = time.perf_counter()
        self._stream.accept_waveform(16000, samples)
        while self._recognizer.is_ready(self._stream):
            self._recognizer.decode_stream(self._stream)
        text = str(self._recognizer.get_result(self._stream) or "").strip()
        self._decode_ms += int((time.perf_counter() - t0) * 1000)
        return text

    def feed(self, pcm_bytes: bytes) -> str | None:
        if self._closed or not pcm_bytes:
            return None
        self._pending.extend(pcm_bytes)
        self._total_bytes += len(pcm_bytes)
        if len(self._pending) < _STREAM_CHUNK_BYTES:
            return None
        chunk = bytes(self._pending)
        self._pending.clear()
        with self._lock:
            if self._closed:
                return None
            text = self._decode_chunk_unlocked(chunk)
        if text != self._last_text:
            self._last_text = text
            return text
        return None

    def finish(self) -> TranscriptionResult:
        duration = pcm_duration_ms(b"\x00" * self._total_bytes)
        t_fin = time.perf_counter()
        if self._closed:
            return TranscriptionResult(
                text=self._last_text,
                language="zh-en",
                duration_ms=duration,
                asr_ms=0,
                engine=SherpaStreamingEngine.engine_name,
                model=self._model_label,
            )
        tail = bytes(self._pending) + (b"\x00" * _TAIL_SILENCE_BYTES)
        self._pending.clear()
        with self._lock:
            if self._closed:
                final_text = self._last_text
            else:
                self._decode_chunk_unlocked(tail)
                self._stream.input_finished()
                while self._recognizer.is_ready(self._stream):
                    self._recognizer.decode_stream(self._stream)
                final_text = str(self._recognizer.get_result(self._stream) or "").strip()
                self._last_text = final_text
                self._closed = True
        finish_ms = int((time.perf_counter() - t_fin) * 1000)
        return TranscriptionResult(
            text=final_text,
            language="zh-en",
            duration_ms=duration,
            asr_ms=finish_ms,
            engine=SherpaStreamingEngine.engine_name,
            model=self._model_label,
        )

    def cancel(self) -> None:
        with self._lock:
            self._closed = True
            self._pending.clear()


class SherpaStreamingEngine(ASREngine):
    """基于 sherpa-onnx 的真流式本地 ASR 引擎（边说边出字）。"""

    engine_name = "sherpa-streaming"

    def __init__(self, model_dir: str = "", num_threads: int = 4) -> None:
        self.configured_model_dir = model_dir
        self.num_threads = max(1, int(num_threads or 4))
        self.resolved_model_dir: Path | None = None
        self.resolved_kind = ""
        self.resolved_label = ""
        self._recognizer: Any = None
        self._lock = threading.Lock()

    def is_loaded(self) -> bool:
        return self._recognizer is not None

    def unload(self) -> None:
        with self._lock:
            self._recognizer = None

    def warmup(self) -> None:
        self._ensure_loaded()

    def _ensure_loaded(self) -> Any:
        if not is_sherpa_installed():
            raise RuntimeError("未安装 sherpa-onnx。请运行 pip install sherpa-onnx numpy")
        with self._lock:
            if self._recognizer is not None:
                return self._recognizer
            resolved = resolve_streaming_model_dir(self.configured_model_dir)
            if resolved is None:
                raise RuntimeError(
                    "未找到实时流式模型目录。"
                    "请运行 python scripts/download_models.py --engine streaming，"
                    "或在设置页指定包含 tokens.txt / encoder / decoder 的流式模型目录。"
                )
            folder, kind, files = resolved
            import sherpa_onnx

            self.resolved_model_dir = folder
            self.resolved_kind = kind
            if kind == "paraformer":
                self._recognizer = sherpa_onnx.OnlineRecognizer.from_paraformer(
                    tokens=str(files["tokens"]),
                    encoder=str(files["encoder"]),
                    decoder=str(files["decoder"]),
                    num_threads=self.num_threads,
                    sample_rate=16000,
                    feature_dim=80,
                    enable_endpoint_detection=False,
                    decoding_method="greedy_search",
                    provider="cpu",
                )
                self.resolved_label = f"Paraformer-Streaming ({files['encoder'].name})"
            else:
                self._recognizer = sherpa_onnx.OnlineRecognizer.from_transducer(
                    tokens=str(files["tokens"]),
                    encoder=str(files["encoder"]),
                    decoder=str(files["decoder"]),
                    joiner=str(files["joiner"]),
                    num_threads=self.num_threads,
                    sample_rate=16000,
                    feature_dim=80,
                    enable_endpoint_detection=False,
                    decoding_method="greedy_search",
                    provider="cpu",
                )
                self.resolved_label = f"Zipformer-Streaming ({files['encoder'].name})"
            return self._recognizer

    def create_streaming_session(
        self,
        *,
        language: str = "zh",
        hotwords: list[dict[str, Any]] | None = None,
    ) -> StreamingASRSession:
        del language, hotwords
        recognizer = self._ensure_loaded()
        return _SherpaStreamingSession(recognizer, self._lock, self.resolved_label)

    def transcribe(
        self,
        pcm_bytes: bytes,
        *,
        language: str = "zh",
        hotwords: list[dict[str, Any]] | None = None,
    ) -> TranscriptionResult:
        del language, hotwords
        duration = pcm_duration_ms(pcm_bytes)
        if duration < 100:
            return TranscriptionResult(
                text="",
                language="zh-en",
                duration_ms=duration,
                asr_ms=0,
                engine=self.engine_name,
                model=self.resolved_label or "Paraformer-Streaming",
            )
        t0 = time.perf_counter()
        session = self.create_streaming_session()
        step = _STREAM_CHUNK_BYTES
        for offset in range(0, len(pcm_bytes), step):
            session.feed(pcm_bytes[offset : offset + step])
        res = session.finish()
        res.asr_ms = int((time.perf_counter() - t0) * 1000)
        return res
