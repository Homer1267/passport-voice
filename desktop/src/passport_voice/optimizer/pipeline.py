"""表达优化混合流水线：表达场 3×3 矩阵 + 规则清洗 + 可选 LLM 润色 + 失败自动降级。"""

from __future__ import annotations

import time
from dataclasses import asdict, dataclass, field
from typing import Any

from ..config import AppConfig
from ..input_inject.scene_detector import SCENE_LABELS
from .llm import call_openai_compatible_polish
from .presets import get_preset
from .rules import apply_hotwords, clean_with_rules

_POLISH_GUIDE = {
    0: "保留原有措辞、用词与亲切口语感，只清除“呃、嗯、额”等纯犹豫声、明显结巴并补齐标点。",
    1: "精简口语冗余与口癖，理顺措辞，落实自我修正（如“周五，不对，下周一”改为“下周一”）。",
    2: "在忠实原意前提下进一步凝练表达，消除绕口重复，使文字干脆专业。",
}

_STRUCTURE_GUIDE = {
    0: "按原有顺序保持连贯呈现，不要强行拆分段落或列表。",
    1: "按语义自然划分段落，用空行分隔，避免大段堆叠。",
    2: "提炼要点并整理为清晰的编号列表（1. 2. 3.），单句短语则保持简洁。",
}


def build_expression_system_prompt(scene_id: str, polish: int, structure: int) -> str:
    label = SCENE_LABELS.get(scene_id, "通用")
    p_desc = _POLISH_GUIDE.get(polish, _POLISH_GUIDE[1])
    s_desc = _STRUCTURE_GUIDE.get(structure, _STRUCTURE_GUIDE[0])
    extra = ""
    if scene_id == "agent":
        extra = "\n严格保留所有代码标识符、函数名、文件路径、命令行与英文术语，整理成清晰的 AI 指令。"
    elif scene_id == "private_chat":
        extra = "\n保持轻松自然，不要改写成生硬公文。"
    elif scene_id == "email":
        extra = "\n保持得体礼貌，适合直接作为邮件正文发送。"
    return (
        f"你是 Passport Voice 的语音表达优化助手，当前场景：【{label}】。\n"
        f"润色强度（{polish}/2）：{p_desc}\n"
        f"整理强度（{structure}/2）：{s_desc}{extra}\n"
        "严禁编造事实或回答问题，只输出整理后的最终文本，不要输出解释或外层引号。"
    )


@dataclass
class OptimizationResult:
    raw_text: str
    rule_text: str
    final_text: str
    preset: str
    scene: str = ""
    polish: int = 1
    structure: int = 0
    llm_used: bool = False
    llm_error: str = ""
    matched_hotwords: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)
    opt_ms: int = 0

    def to_dict(self) -> dict[str, Any]:
        return asdict(self)


def resolve_expression_params(
    cfg: AppConfig,
    *,
    preset_override: str | None = None,
    scene_override: str | None = None,
    polish_override: int | None = None,
    structure_override: int | None = None,
) -> tuple[bool, str, int, int]:
    """返回 (use_expression_field, scene_id, polish, structure)。"""
    if preset_override == "raw":
        return False, "", 0, 0
    ef = cfg.expression_field if isinstance(cfg.expression_field, dict) else {}
    ef_enabled = bool(ef.get("enabled", True))
    if not ef_enabled and scene_override is None and polish_override is None and structure_override is None:
        return False, "", 1, 0

    scene_id = str(scene_override or ef.get("active_scene") or "private_chat")
    if scene_id not in SCENE_LABELS:
        scene_id = "private_chat"
    scenes_map = ef.get("scenes") if isinstance(ef.get("scenes"), dict) else {}
    cell = scenes_map.get(scene_id) if isinstance(scenes_map.get(scene_id), dict) else {}
    polish = int(polish_override if polish_override is not None else cell.get("polish", 1))
    structure = int(structure_override if structure_override is not None else cell.get("structure", 0))
    polish = max(0, min(2, polish))
    structure = max(0, min(2, structure))
    return True, scene_id, polish, structure


def optimize_text(
    raw_text: str,
    cfg: AppConfig,
    *,
    preset_override: str | None = None,
    force_llm: bool | None = None,
    scene_override: str | None = None,
    polish_override: int | None = None,
    structure_override: int | None = None,
) -> OptimizationResult:
    """对转写文本执行表达场 3×3 规则清洗与可选 LLM 润色。"""
    t0 = time.perf_counter()
    text = (raw_text or "").strip()
    preset_id = preset_override or cfg.optimizer_preset
    preset = get_preset(preset_id)

    use_ef, scene_id, polish, structure = resolve_expression_params(
        cfg,
        preset_override=preset_override,
        scene_override=scene_override,
        polish_override=polish_override,
        structure_override=structure_override,
    )

    if not text:
        return OptimizationResult(
            raw_text="",
            rule_text="",
            final_text="",
            preset=scene_id if use_ef else preset.id,
            scene=scene_id,
            polish=polish,
            structure=structure,
            opt_ms=0,
        )

    should_clean = bool(cfg.enable_rule_clean and (use_ef or preset.apply_rules))
    rule_res = clean_with_rules(
        text,
        hotwords=cfg.hotwords,
        apply_cleaning=should_clean,
        polish_level=polish if use_ef else 1,
        structure_level=structure if use_ef else 0,
    )
    rule_text = rule_res.text
    final_text = rule_text
    matched = list(rule_res.matched_hotwords)
    changes = list(rule_res.changes)

    use_llm = bool(cfg.enable_llm_polish if force_llm is None else force_llm)
    llm_used = False
    llm_error = ""

    if use_llm and preset_id != "raw":
        if use_ef:
            system_prompt = build_expression_system_prompt(scene_id, polish, structure)
        else:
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
        preset=scene_id if use_ef else preset.id,
        scene=scene_id,
        polish=polish,
        structure=structure,
        llm_used=llm_used,
        llm_error=llm_error,
        matched_hotwords=matched,
        changes=changes,
        opt_ms=opt_ms,
    )
