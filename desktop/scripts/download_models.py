#!/usr/bin/env python3
"""本地轻量 CPU 语音识别与标点恢复模型下载脚本（无账号、无需登录）。

示例：
    python scripts/download_models.py --engine bundle        # 推荐：实时流式 Zipformer + 标点模型
    python scripts/download_models.py --engine streaming     # 实时流式 Zipformer 中文 int8
    python scripts/download_models.py --engine punctuation   # 轻量 CPU 标点恢复（~62 MB）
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

PUNCT_DIR_NAME = "sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8"
PUNCT_ARCHIVE_NAME = PUNCT_DIR_NAME + ".tar.bz2"
PUNCT_MODELSCOPE_BASE = (
    "https://modelscope.cn/models/ranger810/" + PUNCT_DIR_NAME + "/resolve/master"
)
PUNCT_MODELSCOPE_FILES = ("config.yaml", "tokens.json", "model.int8.onnx")
PUNCT_DEFAULT_URLS = (
    "https://gh-proxy.org/https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/" + PUNCT_ARCHIVE_NAME,
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/" + PUNCT_ARCHIVE_NAME,
    "https://ghfast.top/https://github.com/k2-fsa/sherpa-onnx/releases/download/punctuation-models/" + PUNCT_ARCHIVE_NAME,
)

SENSEVOICE_DIR_NAME = "sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"
SENSEVOICE_ARCHIVE_NAME = SENSEVOICE_DIR_NAME + ".tar.bz2"
SENSEVOICE_MODELSCOPE_BASE = "https://modelscope.cn/models/poloniumrock/SenseVoiceSmallOnnx/resolve/master"
SENSEVOICE_MODELSCOPE_FILES = ("tokens.txt", "model.int8.onnx")
SENSEVOICE_DEFAULT_URLS = (
    "https://gh-proxy.org/https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + SENSEVOICE_ARCHIVE_NAME,
    "https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + SENSEVOICE_ARCHIVE_NAME,
    "https://ghfast.top/https://github.com/k2-fsa/sherpa-onnx/releases/download/asr-models/" + SENSEVOICE_ARCHIVE_NAME,
)


def _download_punctuation_from_modelscope(target_root: Path) -> bool:
    extracted_dir = target_root / PUNCT_DIR_NAME
    if (extracted_dir / "model.int8.onnx").is_file() and (extracted_dir / "tokens.json").is_file():
        print(f"已存在模型目录：{extracted_dir}")
        return True
    extracted_dir.mkdir(parents=True, exist_ok=True)
    try:
        for fname in PUNCT_MODELSCOPE_FILES:
            url = f"{PUNCT_MODELSCOPE_BASE}/{fname}"
            dst = extracted_dir / fname
            print(f"正在从 ModelScope 下载：{url}\n  -> {dst}")
            urllib.request.urlretrieve(url, dst)
        print(f"完成！模型目录：{extracted_dir}")
        return True
    except Exception as exc:
        print(f"ModelScope 下载失败，回退到 GitHub 源：{exc}")
        return False


def _download_sensevoice_from_modelscope(target_root: Path) -> bool:
    extracted_dir = target_root / SENSEVOICE_DIR_NAME
    if (extracted_dir / "model.int8.onnx").is_file() and (extracted_dir / "tokens.txt").is_file():
        print(f"已存在模型目录：{extracted_dir}")
        return True
    extracted_dir.mkdir(parents=True, exist_ok=True)
    try:
        for fname in SENSEVOICE_MODELSCOPE_FILES:
            url = f"{SENSEVOICE_MODELSCOPE_BASE}/{fname}"
            dst = extracted_dir / fname
            print(f"正在从 ModelScope 下载：{url}\n  -> {dst}")
            urllib.request.urlretrieve(url, dst)
        print(f"完成！模型目录：{extracted_dir}")
        return True
    except Exception as exc:
        print(f"ModelScope 下载失败，回退到 GitHub 源：{exc}")
        return False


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
    parser.add_argument("--engine", choices=["bundle", "streaming", "punctuation", "sensevoice", "whisper"], required=True)
    parser.add_argument("--model", default="small", help="faster-whisper 模型名")
    parser.add_argument("--url", default="", help="自定义压缩包下载地址")
    parser.add_argument("--mirror", default="", help="可选 HuggingFace 镜像，如 https://hf-mirror.com")
    args = parser.parse_args()

    if args.engine in ("streaming", "bundle"):
        urls = (args.url,) if (args.url and args.engine == "streaming") else STREAMING_DEFAULT_URLS
        _download_and_extract(
            get_models_dir(),
            STREAMING_ARCHIVE_NAME,
            urls,
            ("tokens.txt", "encoder.int8.onnx", "decoder.onnx", "joiner.int8.onnx"),
        )
    if args.engine in ("punctuation", "bundle"):
        if args.url and args.engine == "punctuation":
            _download_and_extract(
                get_models_dir(),
                PUNCT_ARCHIVE_NAME,
                (args.url,),
                ("model.int8.onnx",),
            )
        elif not _download_punctuation_from_modelscope(get_models_dir()):
            _download_and_extract(
                get_models_dir(),
                PUNCT_ARCHIVE_NAME,
                PUNCT_DEFAULT_URLS,
                ("model.int8.onnx",),
            )
    if args.engine in ("sensevoice", "bundle"):
        if args.url and args.engine == "sensevoice":
            _download_and_extract(
                get_models_dir(),
                SENSEVOICE_ARCHIVE_NAME,
                (args.url,),
                ("tokens.txt", "model.int8.onnx"),
            )
        elif not _download_sensevoice_from_modelscope(get_models_dir()):
            _download_and_extract(
                get_models_dir(),
                SENSEVOICE_ARCHIVE_NAME,
                SENSEVOICE_DEFAULT_URLS,
                ("tokens.txt", "model.int8.onnx"),
            )
    if args.engine == "whisper":
        download_whisper(args.model, args.mirror or None)


if __name__ == "__main__":
    main()
