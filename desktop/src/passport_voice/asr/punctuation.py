"""轻量级纯 CPU 本地标点恢复（sherpa-onnx CT-Transformer int8，约 62 MiB）。"""

from __future__ import annotations

import importlib.util
import threading
import time
from pathlib import Path
from typing import Any

from ..config import get_models_dir

PUNCT_DIR_NAME = "sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8"


def is_sherpa_installed() -> bool:
    return importlib.util.find_spec("sherpa_onnx") is not None


def _pick_punct_onnx(directory: Path) -> Path | None:
    if not directory.is_dir():
        return None
    for candidate in ("model.int8.onnx", "model.onnx"):
        p = directory / candidate
        if p.is_file():
            return p
    return None


def resolve_punctuation_model_dir(configured: str = "") -> Path | None:
    """定位本地 CT-Transformer 标点恢复模型目录。"""
    candidates: list[Path] = []
    if configured:
        candidates.append(Path(configured).expanduser())
    models_root = get_models_dir()
    candidates.append(models_root / PUNCT_DIR_NAME)
    if models_root.is_dir():
        for child in sorted(models_root.iterdir()):
            if child.is_dir() and ("punct" in child.name.lower() or "ct-transformer" in child.name.lower()):
                candidates.append(child)

    for folder in candidates:
        if _pick_punct_onnx(folder) is not None:
            return folder
    return None


class LocalPunctuator:
    """线程安全的 sherpa-onnx OfflinePunctuation CPU 封装，缺失模型时自动无害退回。"""

    def __init__(self, model_dir: str = "", *, num_threads: int = 2) -> None:
        self._configured_dir = model_dir
        self._num_threads = max(1, min(8, int(num_threads or 2)))
        self._lock = threading.Lock()
        self._model: Any = None
        self._loaded_dir: Path | None = None
        self._last_error: str = ""

    def is_loaded(self) -> bool:
        with self._lock:
            return self._model is not None

    def get_status(self) -> dict[str, Any]:
        resolved = resolve_punctuation_model_dir(self._configured_dir)
        with self._lock:
            loaded = self._model is not None
            last_error = self._last_error
        return {
            "installed": is_sherpa_installed(),
            "modelDirFound": resolved is not None,
            "resolvedModelDir": str(resolved) if resolved else "",
            "loaded": loaded,
            "lastError": last_error,
        }

    def set_model_dir(self, model_dir: str) -> None:
        if model_dir == self._configured_dir:
            return
        self.unload()
        self._configured_dir = model_dir

    def _ensure_loaded(self) -> Any | None:
        if not is_sherpa_installed():
            self._last_error = "未安装 sherpa-onnx"
            return None
        resolved = resolve_punctuation_model_dir(self._configured_dir)
        if resolved is None:
            self._last_error = f"未找到标点模型目录（{PUNCT_DIR_NAME}）"
            return None
        onnx_path = _pick_punct_onnx(resolved)
        if onnx_path is None:
            self._last_error = "标点模型缺少 model.int8.onnx"
            return None
        with self._lock:
            if self._model is not None and self._loaded_dir == resolved:
                return self._model
            import sherpa_onnx

            model_cfg = sherpa_onnx.OfflinePunctuationModelConfig(
                ct_transformer=str(onnx_path),
                num_threads=self._num_threads,
                debug=False,
                provider="cpu",
            )
            punct_cfg = sherpa_onnx.OfflinePunctuationConfig(model=model_cfg)
            self._model = sherpa_onnx.OfflinePunctuation(punct_cfg)
            self._loaded_dir = resolved
            self._last_error = ""
            return self._model

    def warmup(self) -> bool:
        model = self._ensure_loaded()
        if model is None:
            return False
        try:
            _ = model.add_punctuation("你好世界")
        except Exception:
            pass
        return True

    def add_punctuation(self, text: str) -> tuple[str, int]:
        """为无标点流式转写补充中文/英文标点，返回 (带标点文本, 耗时ms)。"""
        clean = (text or "").strip()
        if not clean:
            return "", 0
        t0 = time.perf_counter()
        try:
            model = self._ensure_loaded()
            if model is None:
                return clean, 0
            out = str(model.add_punctuation(clean) or "").strip()
            ms = int((time.perf_counter() - t0) * 1000)
            return out or clean, ms
        except Exception as exc:
            with self._lock:
                self._last_error = str(exc)
            return clean, 0

    def unload(self) -> None:
        with self._lock:
            self._model = None
            self._loaded_dir = None
