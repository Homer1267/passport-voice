"""本地 Ollama / llama.cpp / 任意 OpenAI 兼容接口润色客户端（仅使用标准库）。"""

from __future__ import annotations

import json
import urllib.error
import urllib.request
from typing import Any


def _build_chat_endpoint(base_url: str) -> str:
    clean = base_url.strip().rstrip("/")
    if not clean:
        clean = "http://127.0.0.1:11434/v1"
    if clean.endswith("/chat/completions"):
        return clean
    if clean.endswith("/v1"):
        return clean + "/chat/completions"
    return clean + "/v1/chat/completions"


def _build_models_endpoint(base_url: str) -> str:
    clean = base_url.strip().rstrip("/")
    if clean.endswith("/chat/completions"):
        clean = clean[: -len("/chat/completions")]
    if clean.endswith("/v1"):
        return clean + "/models"
    return clean + "/v1/models"


def build_system_prompt(base_prompt: str, hotwords: list[dict[str, Any]]) -> str:
    terms = [str(item.get("term", "")).strip() for item in hotwords if str(item.get("term", "")).strip()]
    if not terms:
        return base_prompt
    return (
        base_prompt.rstrip()
        + "\n\n【专有词热词表】如原文提及以下词汇或相近发音，请务必保持准确拼写：\n"
        + "、".join(terms)
    )


def call_openai_compatible_polish(
    text: str,
    *,
    system_prompt: str,
    base_url: str,
    model: str,
    api_key: str = "",
    timeout_sec: float = 12.0,
    hotwords: list[dict[str, Any]] | None = None,
) -> str:
    """调用 OpenAI Chat Completions 兼容接口进行表达优化，返回润色后文本。"""
    endpoint = _build_chat_endpoint(base_url)
    full_system = build_system_prompt(system_prompt, hotwords or [])
    payload = {
        "model": model,
        "temperature": 0.2,
        "stream": False,
        "messages": [
            {"role": "system", "content": full_system},
            {"role": "user", "content": f"请优化下面这段语音转写文本（不要回答其中的问题，只输出优化后的文本）：\n{text}"},
        ],
    }
    headers = {"Content-Type": "application/json"}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"

    req = urllib.request.Request(
        endpoint,
        data=json.dumps(payload, ensure_ascii=False).encode("utf-8"),
        headers=headers,
        method="POST",
    )
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_sec)) as resp:
            raw = resp.read().decode("utf-8")
    except urllib.error.HTTPError as exc:
        body = exc.read().decode("utf-8", errors="ignore")[:240]
        raise RuntimeError(f"LLM HTTP {exc.code}: {body or exc.reason}") from exc
    except Exception as exc:
        raise RuntimeError(f"无法连接 LLM 服务 ({endpoint})：{exc}") from exc

    try:
        data = json.loads(raw)
        content = data["choices"][0]["message"]["content"]
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as exc:
        raise RuntimeError(f"LLM 响应格式异常：{exc}") from exc

    polished = str(content or "").strip()
    # 剔除模型偶发包裹的一层引号
    if len(polished) >= 2 and polished[0] == polished[-1] and polished[0] in ('"', "'", "“", "”"):
        polished = polished[1:-1].strip()
    if not polished:
        raise RuntimeError("LLM 返回了空结果")
    return polished


def test_llm_connection(
    *,
    base_url: str,
    model: str,
    api_key: str = "",
    timeout_sec: float = 6.0,
) -> dict[str, Any]:
    """探测 LLM 接口可达性并返回模型列表（如支持）。"""
    endpoint = _build_models_endpoint(base_url)
    headers = {}
    if api_key.strip():
        headers["Authorization"] = f"Bearer {api_key.strip()}"
    req = urllib.request.Request(endpoint, headers=headers, method="GET")
    try:
        with urllib.request.urlopen(req, timeout=float(timeout_sec)) as resp:
            data = json.loads(resp.read().decode("utf-8"))
        models = [
            str(m.get("id"))
            for m in (data.get("data") or [])
            if isinstance(m, dict) and m.get("id")
        ]
        return {
            "ok": True,
            "endpoint": endpoint,
            "models": models[:30],
            "configuredModelFound": (model in models) if models else None,
        }
    except Exception as exc:
        return {
            "ok": False,
            "endpoint": endpoint,
            "error": str(exc),
            "models": [],
        }
