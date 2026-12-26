"""基于 sounddevice 的本机 16kHz 单声道麦克风录音器（惰性导入）。"""

from __future__ import annotations

import importlib.util
import threading
import time
from typing import Any


def is_sounddevice_installed() -> bool:
    return importlib.util.find_spec("sounddevice") is not None


class LocalMicRecorder:
    """采集 16kHz / int16 / 单声道 PCM，供无硬件时直接测试本地 ASR + 表达优化。"""

    def __init__(self, sample_rate: int = 16000) -> None:
        self.sample_rate = sample_rate
        self._lock = threading.Lock()
        self._stream: Any = None
        self._chunks: list[bytes] = []
        self._started_at: float = 0.0

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._stream is not None

    def is_available(self) -> bool:
        return is_sounddevice_installed()

    def start(self, on_chunk: Any = None) -> None:
        if not self.is_available():
            raise RuntimeError("未安装 sounddevice。请运行 pip install sounddevice numpy")
        with self._lock:
            if self._stream is not None:
                return
            import sounddevice as sd

            self._chunks = []
            self._started_at = time.monotonic()

            def _callback(indata: Any, frames: int, time_info: Any, status: Any) -> None:
                del frames, time_info, status
                try:
                    raw = bytes(indata)
                except Exception:
                    raw = indata.tobytes()
                with self._lock:
                    if self._stream is not None:
                        self._chunks.append(raw)
                if on_chunk is not None and raw:
                    try:
                        on_chunk(raw)
                    except Exception:
                        pass

            stream = sd.RawInputStream(
                samplerate=self.sample_rate,
                channels=1,
                dtype="int16",
                callback=_callback,
            )
            stream.start()
            self._stream = stream

    def stop(self) -> tuple[bytes, int]:
        with self._lock:
            stream = self._stream
            self._stream = None
            chunks = self._chunks
            self._chunks = []
            started_at = self._started_at
            self._started_at = 0.0
        if stream is not None:
            try:
                stream.stop()
                stream.close()
            except Exception:
                pass
        pcm = b"".join(chunks)
        duration_ms = int((len(pcm) // 2) * 1000 / self.sample_rate)
        if duration_ms == 0 and started_at > 0:
            duration_ms = int((time.monotonic() - started_at) * 1000)
        return pcm, duration_ms
