"""表达优化混合流水线：规则清洗 + 可选 LLM 润色 + 失败自动降级。"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

from ..config import AppConfig
from .llm import call_openai_compatible_polish
from .presets import get_preset
from .rules import apply_hotwords, clean_with_rules


@dataclass
class OptimizationResult:
    raw_text: str
    rule_text: str
    final_text: str
    preset: str
    llm_used: bool = False
    llm_error: str = ""
    matched_hotwords: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    opt_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def optimize_text(
    raw_text: str,
    cfg: AppConfig,
    *,
    preset_override: str | None = None,
    force_llm: bool | None = None,
) -> OptimizationResult:
    """对转写文本执行混合表达优化。"""
    t0 = time.perf_counter()
    text = (raw_text or "").strip()
    preset_id = preset_override or cfg.optimizer_preset
    preset = get_preset(preset_id)

    if not text:
        return OptimizationResult(
            raw_text="",
            rule_text="",
            final_text="",
            preset=preset.id,
            opt_ms=0,
        )

    should_clean = bool(cfg.enable_rule_clean and preset.apply_rules)
    rule_res = clean_with_rules(text, hotwords=cfg.hotwords, apply_cleaning=should_clean)
    rule_text = rule_res.text
    final_text = rule_text
    matched = list(rule_res.matched_hotwords)
    changes = list(rule_res.changes)

    use_llm = bool(cfg.enable_llm_polish if force_llm is None else force_llm)
    llm_used = False
    llm_error = ""

    if use_llm and preset.id != "raw":
        system_prompt = cfg.custom_system_prompt if preset.id == "custom" else preset.system_prompt
        if not system_prompt.strip():
            system_prompt = get_preset("clean").system_prompt
        try:
            polished = call_openai_compatible_polish(
                rule_text,
                system_prompt=system_prompt,
                base_url=cfg.llm_base_url,
                model=cfg.llm_model,
                api_key=cfg.llm_api_key,
                timeout_sec=cfg.llm_timeout_sec,
                hotwords=cfg.hotwords,
            )
            # LLM 输出后再兜底跑一遍热词拼写校正，防止专有名词被改写
            polished, post_matched = apply_hotwords(polished, cfg.hotwords)
            for term in post_matched:
                if term not in matched:
                    matched.append(term)
            final_text = polished.strip()
            llm_used = True
            changes.append(f"LLM 深度润色 ({cfg.llm_model})")
        except Exception as exc:
            llm_error = str(exc)
            final_text = rule_text
            changes.append("LLM 不可用，已自动回退到规则优化结果")

    opt_ms = int((time.perf_counter() - t0) * 1000)
    return OptimizationResult(
        raw_text=text,
        rule_text=rule_text,
        final_text=final_text,
        preset=preset.id,
        llm_used=llm_used,
        llm_error=llm_error,
        matched_hotwords=matched,
        changes=changes,
        opt_ms=opt_ms,
    )
