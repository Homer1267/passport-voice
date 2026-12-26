#!/usr/bin/env python3
"""本地语音识别模型下载辅助脚本（无账号、无需登录）。

示例：
    python scripts/download_models.py --engine sensevoice
    python scripts/download_models.py --engine whisper --model large-v3-turbo
"""

from __future__ import annotations

import argparse
import os
import sys
import tarfile
import urllib.request
from pathlib import Path

ROOT_SRC = Path(__file__).resolve().parents[1] / "src"
if str(ROOT_SRC) not in sys.path:
    sys.path.insert(0, str(ROOT_SRC))

from passport_voice.config import get_models_dir  # noqa: E402

SENSEVOICE_ARCHIVE_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2"
SENSEVOICE_DEFAULT_URL = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/"
    + SENSEVOICE_ARCHIVE_NAME
)


def download_sensevoice(target_root: Path, url: str) -> None:
    target_root.mkdir(parents=True, exist_ok=True)
    archive_path = target_root / SENSEVOICE_ARCHIVE_NAME
    extracted_dir = target_root / SENSEVOICE_ARCHIVE_NAME.removesuffix(".tar.bz2")
    if (extracted_dir / "model.int8.onnx").is_file() and (extracted_dir / "tokens.txt").is_file():
        print(f"已存在 SenseVoiceSmall 模型：{extracted_dir}")
        return

    print(f"正在下载 SenseVoiceSmall 模型：\n  {url}\n  -> {archive_path}")
    def _progress(block_num: int, block_size: int, total_size: int) -> None:
        if total_size <= 0:
            return
        pct = min(100.0, block_num * block_size * 100.0 / total_size)
        print(f"\r下载进度：{pct:5.1f}%", end="", flush=True)

    urllib.request.urlretrieve(url, archive_path, reporthook=_progress)
    print("\n正在解压模型...")
    with tarfile.open(archive_path, "r:bz2") as tf:
        tf.extractall(target_root)
    archive_path.unlink(missing_ok=True)
    print(f"完成！SenseVoiceSmall 模型目录：{extracted_dir}")


def download_whisper(model_name: str, mirror: str | None) -> None:
    if mirror:
        os.environ["HF_ENDPOINT"] = mirror
    try:
        from faster_whisper import WhisperModel
    except ImportError:
        print("请先安装 faster-whisper：pip install faster-whisper numpy", file=sys.stderr)
        sys.exit(1)
    print(f"正在下载/校验 faster-whisper 模型：{model_name} ...")
    WhisperModel(model_name, device="cpu", compute_type="int8")
    print(f"完成！faster-whisper 模型 {model_name} 已缓存在本地。")


def main() -> None:
    parser = argparse.ArgumentParser(description="下载 Passport Voice 本地语音识别模型")
    parser.add_argument("--engine", choices=["sensevoice", "whisper"], required=True)
    parser.add_argument("--model", default="large-v3-turbo", help="faster-whisper 模型名")
    parser.add_argument("--url", default=SENSEVOICE_DEFAULT_URL, help="SenseVoice 压缩包下载地址")
    parser.add_argument("--mirror", default="", help="可选 HuggingFace 镜像，如 https://hf-mirror.com")
    args = parser.parse_args()

    if args.engine == "sensevoice":
        download_sensevoice(get_models_dir(), args.url)
    else:
        download_whisper(args.model, args.mirror or None)


if __name__ == "__main__":
    main()
