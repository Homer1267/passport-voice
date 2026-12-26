"""本地配置管理（无账号、无云端同步，仅存储在本地目录）。"""

from __future__ import annotations

import json
import os
import tempfile
import threading
from dataclasses import asdict, dataclass, field, fields
from pathlib import Path
from typing import Any

DEFAULT_HOTWORDS: list[dict[str, Any]] = [
    {"term": "AI Passport", "aliases": ["ai passport", "passport", "电子工牌"]},
    {"term": "Codex", "aliases": ["codex", "code x"]},
    {"term": "Claude Code", "aliases": ["claude code", "cloud code"]},
    {"term": "faster-whisper", "aliases": ["faster whisper"]},
    {"term": "sherpa-onnx", "aliases": ["sherpa onnx"]},
    {"term": "Ollama", "aliases": ["ollama", "奥拉玛"]},
]

VALID_ASR_ENGINES = ("sherpa-streaming", "sherpa-onnx", "faster-whisper")
VALID_WHISPER_DEVICES = ("auto", "cuda", "cpu")
VALID_LLM_PROVIDERS = ("ollama", "openai_compatible")
VALID_PRESETS = ("raw", "clean", "vibe_coding", "chat", "doc_email", "custom")
VALID_EXPRESSION_SCENES = ("private_chat", "work_chat", "email", "document", "agent")

DEFAULT_EXPRESSION_SCENES: dict[str, dict[str, int]] = {
    "private_chat": {"polish": 0, "structure": 0},
    "work_chat": {"polish": 1, "structure": 1},
    "email": {"polish": 1, "structure": 1},
    "document": {"polish": 1, "structure": 0},
    "agent": {"polish": 1, "structure": 2},
}


def default_expression_field() -> dict[str, Any]:
    return {
        "enabled": True,
        "active_scene": "private_chat",
        "scenes": {k: dict(v) for k, v in DEFAULT_EXPRESSION_SCENES.items()},
    }


def _clamp_level(value: Any, fallback: int) -> int:
    try:
        num = int(value)
    except (TypeError, ValueError):
        return fallback
    return max(0, min(2, num))


def normalize_expression_field(raw: Any) -> dict[str, Any]:
    base = default_expression_field()
    if not isinstance(raw, dict):
        return base
    enabled = bool(raw.get("enabled", True))
    active = str(raw.get("active_scene", "private_chat")).strip()
    if active not in VALID_EXPRESSION_SCENES:
        active = "private_chat"
    raw_scenes = raw.get("scenes")
    scenes: dict[str, dict[str, int]] = {}
    for scene_id, default_cell in DEFAULT_EXPRESSION_SCENES.items():
        cell = raw_scenes.get(scene_id) if isinstance(raw_scenes, dict) else None
        if isinstance(cell, dict):
            scenes[scene_id] = {
                "polish": _clamp_level(cell.get("polish"), default_cell["polish"]),
                "structure": _clamp_level(cell.get("structure"), default_cell["structure"]),
            }
        else:
            scenes[scene_id] = dict(default_cell)
    return {"enabled": enabled, "active_scene": active, "scenes": scenes}


def get_data_dir() -> Path:
    """返回本地数据目录；可通过 PASSPORT_VOICE_HOME 环境变量覆盖。"""
    env_home = os.environ.get("PASSPORT_VOICE_HOME", "").strip()
    base = Path(env_home).expanduser() if env_home else (Path.home() / ".passport-voice")
    base.mkdir(parents=True, exist_ok=True)
    return base


def get_models_dir() -> Path:
    path = get_data_dir() / "models"
    path.mkdir(parents=True, exist_ok=True)
    return path


def normalize_hotwords(raw: Any) -> list[dict[str, Any]]:
    """标准化热词词库，丢弃非法项并去重。"""
    if not isinstance(raw, list):
        return []
    result: list[dict[str, Any]] = []
    seen: set[str] = set()
    for item in raw:
        if isinstance(item, str):
            term = item.strip()
            aliases: list[str] = []
        elif isinstance(item, dict):
            term = str(item.get("term", "")).strip()
            raw_aliases = item.get("aliases", [])
            if isinstance(raw_aliases, str):
                aliases = [a.strip() for a in raw_aliases.replace("，", ",").split(",") if a.strip()]
            elif isinstance(raw_aliases, list):
                aliases = [str(a).strip() for a in raw_aliases if str(a).strip()]
            else:
                aliases = []
        else:
            continue
        if not term:
            continue
        key = term.lower()
        if key in seen:
            continue
        seen.add(key)
        # 别名去重且不与 term 本身完全相同
        dedup_aliases: list[str] = []
        alias_seen: set[str] = set()
        for a in aliases:
            ak = a.lower()
            if ak == key or ak in alias_seen:
                continue
            alias_seen.add(ak)
            dedup_aliases.append(a)
        result.append({"term": term, "aliases": dedup_aliases})
    return result


@dataclass
class AppConfig:
    """应用全量本地配置。不包含任何账号、登录态或云端同步字段。"""

    # 快捷配对
    preferred_device_id: str | None = None
    preferred_device_name: str | None = None
    auto_reconnect: bool = True

    # 本地语音识别（默认：流式 Zipformer 实时预览 + 结束后 SenseVoiceSmall 高精度全局识别 + 辅助标点）
    asr_engine: str = "sherpa-streaming"
    streaming_model_dir: str = ""
    punctuation_model_dir: str = ""
    enable_offline_refine: bool = True
    whisper_model: str = "small"
    whisper_device: str = "cpu"
    whisper_compute_type: str = "int8"
    whisper_language: str = "zh"
    sherpa_model_dir: str = ""
    sherpa_num_threads: int = 4

    # 电脑端表达优化（表达场 3×3 矩阵 + 零延迟本地规则 + 可选本地/兼容 LLM）
    optimizer_preset: str = "clean"
    expression_field: dict[str, Any] = field(default_factory=default_expression_field)
    enable_rule_clean: bool = True
    enable_llm_polish: bool = False
    llm_provider: str = "ollama"
    llm_base_url: str = "http://127.0.0.1:11434/v1"
    llm_model: str = "qwen2.5:7b"
    llm_api_key: str = ""
    llm_timeout_sec: float = 12.0
    custom_system_prompt: str = (
        "你是一个中文语音表达优化助手。请去除口语中的口癖、重复和自我修正，保留原意，"
        "只输出整理后的最终可用文本，不要添加解释或引号。"
    )
    hotwords: list[dict[str, Any]] = field(default_factory=lambda: [dict(h, aliases=list(h["aliases"])) for h in DEFAULT_HOTWORDS])

    # 系统交互
    auto_paste: bool = True
    restore_clipboard: bool = True
    capsule_always_visible: bool = False
    capsule_pos: list[int] | None = None
    server_port: int = 18923
    show_notifications: bool = True

    def validate(self) -> None:
        if self.preferred_device_id is not None:
            stripped = str(self.preferred_device_id).strip()
            self.preferred_device_id = stripped or None
        if self.preferred_device_name is not None:
            stripped = str(self.preferred_device_name).strip()
            self.preferred_device_name = stripped or None
        if self.asr_engine not in VALID_ASR_ENGINES:
            self.asr_engine = "sherpa-streaming"
        self.streaming_model_dir = str(self.streaming_model_dir or "").strip()
        self.punctuation_model_dir = str(self.punctuation_model_dir or "").strip()
        self.enable_offline_refine = bool(self.enable_offline_refine)
        if self.whisper_device not in VALID_WHISPER_DEVICES:
            self.whisper_device = "cpu"
        self.whisper_model = str(self.whisper_model or "small").strip()
        self.whisper_compute_type = str(self.whisper_compute_type or "auto").strip()
        self.whisper_language = str(self.whisper_language or "zh").strip()
        self.sherpa_model_dir = str(self.sherpa_model_dir or "").strip()
        self.sherpa_num_threads = max(1, min(16, int(self.sherpa_num_threads or 4)))

        if self.optimizer_preset not in VALID_PRESETS:
            self.optimizer_preset = "clean"
        self.expression_field = normalize_expression_field(self.expression_field)
        self.enable_rule_clean = bool(self.enable_rule_clean)
        self.enable_llm_polish = bool(self.enable_llm_polish)
        if self.llm_provider not in VALID_LLM_PROVIDERS:
            self.llm_provider = "ollama"
        self.llm_base_url = str(self.llm_base_url or "http://127.0.0.1:11434/v1").strip().rstrip("/")
        self.llm_model = str(self.llm_model or "qwen2.5:7b").strip()
        self.llm_api_key = str(self.llm_api_key or "").strip()
        try:
            self.llm_timeout_sec = max(1.5, min(60.0, float(self.llm_timeout_sec)))
        except (TypeError, ValueError):
            self.llm_timeout_sec = 12.0
        self.custom_system_prompt = str(self.custom_system_prompt or "").strip()
        self.hotwords = normalize_hotwords(self.hotwords)

        self.auto_reconnect = bool(self.auto_reconnect)
        self.auto_paste = bool(self.auto_paste)
        self.restore_clipboard = bool(self.restore_clipboard)
        self.capsule_always_visible = bool(self.capsule_always_visible)
        if isinstance(self.capsule_pos, (list, tuple)) and len(self.capsule_pos) == 2:
            try:
                self.capsule_pos = [int(self.capsule_pos[0]), int(self.capsule_pos[1])]
            except (TypeError, ValueError):
                self.capsule_pos = None
        else:
            self.capsule_pos = None
        self.show_notifications = bool(self.show_notifications)
        try:
            port = int(self.server_port)
        except (TypeError, ValueError):
            port = 18923
        self.server_port = max(1024, min(65535, port))

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)

    def to_public_dict(self) -> dict[str, Any]:
        """返回给前端的视图字典（不回传明文 API Key）。"""
        data = self.to_dict()
        data["llm_has_api_key"] = bool(self.llm_api_key)
        data["llm_api_key"] = ""
        return data

    @classmethod
    def from_dict(cls, data: dict[str, Any]) -> AppConfig:
        valid_names = {f.name for f in fields(cls)}
        filtered = {k: v for k, v in data.items() if k in valid_names}
        cfg = cls(**filtered)
        cfg.validate()
        return cfg


class ConfigStore:
    """线程安全的本地配置文件原子读写器。"""

    def __init__(self, path: Path | None = None) -> None:
        self.path = path if path is not None else (get_data_dir() / "config.json")
        self._lock = threading.RLock()
        self._config = self._load_unlocked()

    def _load_unlocked(self) -> AppConfig:
        if not self.path.exists():
            cfg = AppConfig()
            cfg.validate()
            return cfg
        try:
            raw = json.loads(self.path.read_text(encoding="utf-8"))
            if isinstance(raw, dict):
                return AppConfig.from_dict(raw)
        except (OSError, json.JSONDecodeError, TypeError, ValueError):
            pass
        cfg = AppConfig()
        cfg.validate()
        return cfg

    def get(self) -> AppConfig:
        with self._lock:
            return AppConfig.from_dict(self._config.to_dict())

    def update(self, patch: dict[str, Any]) -> AppConfig:
        with self._lock:
            current = self._config.to_dict()
            for key, value in patch.items():
                if key not in current:
                    continue
                # 前端回传空字符串 api_key 时保留旧值，除非显式传 clear_llm_api_key=True
                if key == "llm_api_key" and value == "" and not patch.get("clear_llm_api_key"):
                    continue
                current[key] = value
            if patch.get("clear_llm_api_key"):
                current["llm_api_key"] = ""
            cfg = AppConfig.from_dict(current)
            self._save_unlocked(cfg)
            self._config = cfg
            return AppConfig.from_dict(cfg.to_dict())

    def save(self, cfg: AppConfig) -> None:
        with self._lock:
            cfg.validate()
            self._save_unlocked(cfg)
            self._config = AppConfig.from_dict(cfg.to_dict())

    def _save_unlocked(self, cfg: AppConfig) -> None:
        self.path.parent.mkdir(parents=True, exist_ok=True)
        payload = json.dumps(cfg.to_dict(), ensure_ascii=False, indent=2)
        fd, tmp_name = tempfile.mkstemp(
            prefix=".config-",
            suffix=".tmp",
            dir=str(self.path.parent),
        )
        try:
            with os.fdopen(fd, "w", encoding="utf-8") as fh:
                fh.write(payload)
                fh.flush()
                os.fsync(fh.fileno())
            os.replace(tmp_name, self.path)
        except Exception:
            try:
                os.unlink(tmp_name)
            except OSError:
                pass
            raise
