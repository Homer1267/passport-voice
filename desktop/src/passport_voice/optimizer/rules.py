"""零延迟纯本地规则清洗流水线（不依赖 LLM 即可完成基础表达优化）。"""

from __future__ import annotations

import re
from dataclasses import dataclass, field
from typing import Any

# 口语自我修正模式（保守匹配，避免误删正常否定句）
_SELF_CORRECTION_PATTERNS: tuple[re.Pattern[str], ...] = (
    # 例："周五，不对，改到下周一" -> "下周一"
    re.compile(
        r"([\u4e00-\u9fa5A-Za-z0-9]{1,8}?)[，,、\s]*(?:不对|不是|说错了|我说错了)[，,、\s]*(?:应该(?:是|改到)?|改到|改成|换成|是)\s*"
    ),
    # 例："用红色，算了还是蓝色" -> "蓝色"
    re.compile(
        r"([\u4e00-\u9fa5A-Za-z0-9]{1,8}?)[，,、\s]*(?:算了|不用了)[，,、\s]*(?:还是(?:用|选|改|去)?|直接(?:用|改)?)\s*"
    ),
    # 例："明天开会，哦不，后天开会" -> "后天开会"
    re.compile(
        r"([\u4e00-\u9fa5A-Za-z0-9]{1,8}?)[，,、\s]*(?:哦不|哎不对|呃不对)[，,、\s]*"
    ),
)

# 独立填充语气词（位于句首、标点旁或空白旁时删除）
_STANDALONE_FILLER_RE = re.compile(
    r"(?:(?<=^)|(?<=[，,。！？!?;；：\s]))"
    r"(?:嗯+|呃+|额+|啊+|哦+|嘛+|唉+|uh+|um+|erm+)"
    r"(?=[，,。！？!?;；：\s]|$)",
    re.IGNORECASE,
)

# 常见拖沓口头禅（仅在独立作为停顿语时去除）
_PHRASE_FILLER_RE = re.compile(
    r"(?:(?<=^)|(?<=[，,。！？!?;；：\s]))"
    r"(?:就是说|然后的话|那个啥|怎么说呢|那个|这个)"
    r"(?=[，,、\s])"
)

# 叠字/短词结巴折叠（保护常见合理叠词，如“看看/试试/好好/谢谢/爸爸/妈妈/哥哥/姐姐/弟弟/妹妹/刚刚/往往/常常/渐渐/慢慢”）
_SAFE_DOUBLE_WORDS = frozenset(
    {
        "谢谢", "看看", "试试", "想想", "说说", "聊聊", "问问", "听听", "走走", "坐坐",
        "好好", "刚刚", "往往", "常常", "渐渐", "慢慢", "早早", "快快", "多多", "少少",
        "爸爸", "妈妈", "哥哥", "姐姐", "弟弟", "妹妹", "爷爷", "奶奶", "宝宝", "星星",
        "天天", "年年", "人人", "个个", "条条", "处处", "面面", "远远", "近近", "轻轻",
        "重重", "高高", "长长", "短短", "甜甜", "苦苦", "满满", "空空", "悄悄", "偷偷",
        "哈哈", "嘿嘿", "呵呵", "滴滴", "答答", "嘟嘟",
    }
)
_SINGLE_CHAR_STUTTER_RE = re.compile(r"([\u4e00-\u9fa5])\1{2,}")
_TWO_CHAR_STUTTER_RE = re.compile(r"((?:这个|那个|就是|然后|我们|你们|他们|可以|因为|所以|但是|我觉得))\1+")
_EN_STUTTER_RE = re.compile(r"\b([A-Za-z]+)(?:\s+\1){1,}\b", re.IGNORECASE)

# 标点与中英混排空格
_MULTI_PUNCT_RE = re.compile(r"([，。！？；：、])\1+")
_LEADING_PUNCT_RE = re.compile(r"^[，,、；;：:\s]+")
_MIXED_SPACE_ZH_EN = re.compile(r"([\u4e00-\u9fa5])([A-Za-z0-9])")
_MIXED_SPACE_EN_ZH = re.compile(r"([A-Za-z0-9])([\u4e00-\u9fa5])")
_SPACE_BEFORE_ZH_PUNCT = re.compile(r"\s+([，。！？；：、）》”’])")
_SPACE_AFTER_ZH_PUNCT = re.compile(r"([，。！？；：、（《“‘])\s+")
_MULTI_SPACE_RE = re.compile(r"[ \t]{2,}")


@dataclass
class RuleCleanResult:
    text: str
    matched_hotwords: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)


def apply_hotwords(text: str, hotwords: list[dict[str, Any]]) -> tuple[str, list[str]]:
    """按别名长度降序替换热词，英文词加词边界保护。"""
    if not text or not hotwords:
        return text, []

    rules: list[tuple[str, str]] = []
    for item in hotwords:
        term = str(item.get("term", "")).strip()
        if not term:
            continue
        aliases = item.get("aliases") or []
        for alias in aliases:
            a = str(alias).strip()
            if a and a != term:
                rules.append((a, term))
        # 同时校正纯英文大小写不一致的情况
        if term.isascii() and any(ch.isalpha() for ch in term):
            rules.append((term.lower(), term))

    # 长的别名优先替换，防止短词提前截胡
    rules.sort(key=lambda pair: len(pair[0]), reverse=True)
    matched: list[str] = []
    result = text
    for alias, term in rules:
        is_ascii_word = alias.isascii() and bool(re.match(r"^[A-Za-z0-9_.\- ]+$", alias))
        if is_ascii_word:
            pattern = re.compile(rf"(?<![A-Za-z0-9_]){re.escape(alias)}(?![A-Za-z0-9_])", re.IGNORECASE)
        else:
            pattern = re.compile(re.escape(alias))

        def _repl(m: re.Match[str], target: str = term) -> str:
            if m.group(0) == target:
                return target
            if target not in matched:
                matched.append(target)
            return target

        result = pattern.sub(_repl, result)
    return result, matched


def apply_self_corrections(text: str) -> tuple[str, bool]:
    """启发式折叠常见口语改口表达。"""
    out = text
    changed = False
    for pat in _SELF_CORRECTION_PATTERNS:
        new_out = pat.sub("", out)
        if new_out != out:
            changed = True
            out = new_out
    return out, changed


def remove_fillers_and_stutters(text: str) -> tuple[str, bool]:
    """去除句首/独立停顿的口癖语气词和结巴重复。"""
    out = text
    out = _STANDALONE_FILLER_RE.sub("", out)
    out = _PHRASE_FILLER_RE.sub("", out)
    out = _SINGLE_CHAR_STUTTER_RE.sub(lambda m: m.group(1), out)
    out = _TWO_CHAR_STUTTER_RE.sub(lambda m: m.group(1), out)
    out = _EN_STUTTER_RE.sub(lambda m: m.group(1), out)
    # 清理残余双字非合法叠词（例如“我我”）
    for m in reversed(list(re.finditer(r"([\u4e00-\u9fa5])\1", out))):
        word = m.group(0)
        if word in _SAFE_DOUBLE_WORDS:
            continue
        if word[0] in {"我", "你", "他", "她", "它", "这", "那", "就", "也", "都", "很", "再", "不", "是", "在", "有", "把", "被", "要", "会", "能"}:
            out = out[: m.start()] + word[0] + out[m.end() :]
    return out, (out != text)


def normalize_punctuation_and_spacing(text: str) -> str:
    """合并重复标点、去除句首残余逗号并规范中英文之间空格。"""
    out = text.strip()
    if not out:
        return ""
    out = out.replace("\r\n", "\n").replace("\r", "\n")
    lines = []
    for raw_line in out.split("\n"):
        line = _MULTI_PUNCT_RE.sub(r"\1", raw_line)
        line = _SPACE_BEFORE_ZH_PUNCT.sub(r"\1", line)
        line = _SPACE_AFTER_ZH_PUNCT.sub(r"\1", line)
        line = _LEADING_PUNCT_RE.sub("", line)
        line = _MULTI_SPACE_RE.sub(" ", line)
        line = _MIXED_SPACE_ZH_EN.sub(r"\1 \2", line)
        line = _MIXED_SPACE_EN_ZH.sub(r"\1 \2", line)
        # 去掉标点紧邻的冗余前导逗号，如 "，。" -> "。"
        line = re.sub(r"[，,]+([。！？!?；;])", r"\1", line)
        line = line.strip()
        if line:
            lines.append(line)
    return "\n".join(lines)


def clean_with_rules(
    text: str,
    *,
    hotwords: list[dict[str, Any]] | None = None,
    apply_cleaning: bool = True,
) -> RuleCleanResult:
    """执行完整本地规则清洗流水线。"""
    changes: list[str] = []
    out = (text or "").strip()
    if not out:
        return RuleCleanResult(text="", matched_hotwords=[], changes=[])

    if apply_cleaning:
        out, filler_changed = remove_fillers_and_stutters(out)
        if filler_changed:
            changes.append("去除口癖/重复")
        out, corr_changed = apply_self_corrections(out)
        if corr_changed:
            changes.append("口语改口修正")
        normalized = normalize_punctuation_and_spacing(out)
        if normalized != out:
            changes.append("标点与中英空格规范")
        out = normalized

    matched_hotwords: list[str] = []
    if hotwords:
        out, matched_hotwords = apply_hotwords(out, hotwords)
        if matched_hotwords:
            changes.append(f"热词修正：{', '.join(matched_hotwords)}")
            if apply_cleaning:
                out = normalize_punctuation_and_spacing(out)

    return RuleCleanResult(text=out.strip(), matched_hotwords=matched_hotwords, changes=changes)
