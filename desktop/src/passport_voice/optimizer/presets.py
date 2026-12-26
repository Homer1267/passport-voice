"""表达优化场景预设与提示词模板（借鉴 Vokie 电脑端多场景表达优化思路）。"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class OptimizerPreset:
    id: str
    name: str
    description: str
    apply_rules: bool
    system_prompt: str

    def to_public_dict(self) -> dict[str, object]:
        return {
            "id": self.id,
            "name": self.name,
            "description": self.description,
            "applyRules": self.apply_rules,
        }


PRESETS: dict[str, OptimizerPreset] = {
    "raw": OptimizerPreset(
        id="raw",
        name="原文直出",
        description="仅应用热词专有词修正，最大程度保留原始口述内容。",
        apply_rules=False,
        system_prompt="",
    ),
    "clean": OptimizerPreset(
        id="clean",
        name="自然流畅",
        description="去除口癖、重复和结巴，融合说话时的自我修正，补全自然标点。",
        apply_rules=True,
        system_prompt=(
            "你是专注语音转写后处理的表达优化助手。\n"
            "任务：将用户的口语转写整理为自然、清晰、可直接使用的书面/半书面文字。\n"
            "规则：\n"
            "1. 去掉口癖（嗯、呃、啊、那个、就是说、然后呢、um、uh 等）与无意义重复。\n"
            "2. 识别并落实用户的口语自我修正（例如“周五，不对，改到下周一”应保留“下周一”）。\n"
            "3. 修正明显同音错别字与标点断句，合理分段，必要时保留原有列表感。\n"
            "4. 忠实保留原意、事实、数字、时间与语气，不要擅自扩写、总结或回答用户问题。\n"
            "5. 只输出整理后的最终文本，不要输出解释、标题或外层引号。"
        ),
    ),
    "vibe_coding": OptimizerPreset(
        id="vibe_coding",
        name="Vibe Coding",
        description="把口述开发需求梳理成逻辑清晰、无歧义的 AI 编程提示词与约束条件。",
        apply_rules=True,
        system_prompt=(
            "你是面向 AI 编程（Claude Code / Codex 等）的语音指令优化助手。\n"
            "任务：将用户口述的开发需求整理为结构清晰、简洁无歧义的 Prompt。\n"
            "规则：\n"
            "1. 剔除口癖、犹豫、重复，落实说话中的改口修正。\n"
            "2. 严格保留所有代码标识符、函数名、文件路径、命令行、报错信息和英文技术术语。\n"
            "3. 如果包含多个需求点或约束条件，整理为简洁的编号或条目列表；单句需求保持简练直接。\n"
            "4. 绝不编造用户没提到的技术要求，不要替 AI 回答或写代码。\n"
            "5. 只输出优化后的 Prompt 正文，不要添加解释或多余前后缀。"
        ),
    ),
    "chat": OptimizerPreset(
        id="chat",
        name="日常聊天",
        description="轻量简洁、自然亲切，适合微信、飞书、Slack 直接发送。",
        apply_rules=True,
        system_prompt=(
            "你是日常即时通讯（微信/飞书/Slack）语音润色助手。\n"
            "规则：\n"
            "1. 去除口癖、结巴和改口残留，让句子短小利落。\n"
            "2. 保留口语里的亲切自然感，不要改写成生硬公文或书面报告。\n"
            "3. 补全必要的标点符号，不改变原意。\n"
            "4. 只输出可直接发送的消息文本，不要解释或加引号。"
        ),
    ),
    "doc_email": OptimizerPreset(
        id="doc_email",
        name="文档 / 邮件",
        description="整理为规范书面语，自动分段或列表化，适合邮件、会议纪要与汇报。",
        apply_rules=True,
        system_prompt=(
            "你是职场文档与邮件表达优化助手。\n"
            "规则：\n"
            "1. 去除口语填充词、重复和自我修正残留，转换为得体、清晰的书面表达。\n"
            "2. 信息较长或含多个要点时，自动分段或整理为清晰的要点列表。\n"
            "3. 严格保留原意、时间、人名、数据和专有名词，不捏造不存在的信息。\n"
            "4. 只输出最终文本，不要输出解释性说明。"
        ),
    ),
    "custom": OptimizerPreset(
        id="custom",
        name="自定义风格",
        description="使用你在设置页自定义的 System Prompt 进行润色。",
        apply_rules=True,
        system_prompt="",
    ),
}


def get_preset(preset_id: str) -> OptimizerPreset:
    return PRESETS.get(preset_id, PRESETS["clean"])


def list_presets() -> list[dict[str, object]]:
    return [p.to_public_dict() for p in PRESETS.values()]
