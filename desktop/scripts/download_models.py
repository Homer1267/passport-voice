#!/usr/bin/env python3
"""本地语音识别模型下载辅助脚本（无账号、无需登录）。

示例：
    python scripts/download_models.py --engine streaming     # 推荐：实时流式 Paraformer 中英双语
    python scripts/download_models.py --engine sensevoice    # 离线极速 SenseVoiceSmall
    python scripts/download_models.py --engine whisper --model small --mirror https://hf-mirror.com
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

STREAMING_ARCHIVE_NAME = "sherpa-onnx-streaming-zipformer-zh-int8-2025-06-30.tar.bz2"
STREAMING_DEFAULT_URLS = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + STREAMING_ARCHIVE_NAME,
    "https://ghfast.top/https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + STREAMING_ARCHIVE_NAME,
    "https://gh-proxy.com/https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + STREAMING_ARCHIVE_NAME,
)

SENSEVOICE_ARCHIVE_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17.tar.bz2"
SENSEVOICE_DEFAULT_URLS = (
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + SENSEVOICE_ARCHIVE_NAME,
    "https://ghfast.top/https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + SENSEVOICE_ARCHIVE_NAME,
)


def _download_and_extract(target_root: Path, archive_name: str, urls: tuple[str, ...], check_files: tuple[str, ...]) -> None:
    target_root.mkdir(parents=True, exist_ok=True)
    extracted_dir = target_root / archive_name.removesuffix(".tar.bz2")
    if all((extracted_dir / name).is_file() for name in check_files):
        print(f"已存在模型目录：{extracted_dir}")
        return

    archive_path = target_root / archive_name
    last_err: Exception | None = None
    for url in urls:
        print(f"正在下载：{url}\n  -> {archive_path}")
        try:
            def _progress(block_num: int, block_size: int, total_size: int) -> None:
                if total_size <= 0:
                    return
                pct = min(100.0, block_num * block_size * 100.0 / total_size)
                mb_done = block_num * block_size / (1024 * 1024)
                mb_total = total_size / (1024 * 1024)
                if block_num % 64 == 0 or pct >= 99.9:
                    print(f"\r下载进度：{pct:5.1f}% ({mb_done:.1f}/{mb_total:.1f} MB)", end="", flush=True)

            urllib.request.urlretrieve(url, archive_path, reporthook=_progress)
            print("\n正在解压模型...")
            with tarfile.open(archive_path, "r:bz2") as tf:
                tf.extractall(target_root)
            archive_path.unlink(missing_ok=True)
            print(f"完成！模型目录：{extracted_dir}")
            return
        except Exception as exc:
            last_err = exc
            print(f"\n下载失败，尝试下一个源：{exc}")
            archive_path.unlink(missing_ok=True)
    raise RuntimeError(f"所有下载源均失败：{last_err}")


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
    parser.add_argument("--engine", choices=["streaming", "sensevoice", "whisper"], required=True)
    parser.add_argument("--model", default="small", help="faster-whisper 模型名")
    parser.add_argument("--url", default="", help="自定义压缩包下载地址")
    parser.add_argument("--mirror", default="", help="可选 HuggingFace 镜像，如 https://hf-mirror.com")
    args = parser.parse_args()

    if args.engine == "streaming":
        urls = (args.url,) if args.url else STREAMING_DEFAULT_URLS
        _download_and_extract(
            get_models_dir(),
            STREAMING_ARCHIVE_NAME,
            urls,
            ("tokens.txt", "encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx"),
        )
    elif args.engine == "sensevoice":
        urls = (args.url,) if args.url else SENSEVOICE_DEFAULT_URLS
        _download_and_extract(
            get_models_dir(),
            SENSEVOICE_ARCHIVE_NAME,
            urls,
            ("tokens.txt", "model.int8.onnx"),
        )
    else:
        download_whisper(args.model, args.mirror or None)


if __name__ == "__main__":
    main()
