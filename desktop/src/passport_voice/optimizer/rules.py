"""零延迟纯本地规则清洗流水线（支持表达场 3×3 润色/整理强度与强力口癖去除）。"""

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
    r"(?:嗯+|呃+|额+|啊+|哦+|嘛+|唉+|uh+|um+|erm+|er+)"
    r"(?=[，,。！？!?;；：\s]|$)",
    re.IGNORECASE,
)

# 句中纯犹豫声（几乎不会出现在正常中文词里：呃 / 嗯），保护“呃逆”“打呃”“嗯哼”
_MID_STRONG_FILLER_RE = re.compile(
    r"(?<!打)(?:呃+(?!逆)|嗯+(?!哼))"
)

# “额”在中文里可能是口语犹豫也可能是正常词，仅在两侧均不是常见组词搭配时移除
_E_PROTECTED_PREFIXES = frozenset("金名余限全定差数巨高低总份配满超大小前扁匾横")
_E_PROTECTED_SUFFIXES = frozenset("度头角外济尔")
_MID_E_CHAR_RE = re.compile(r"额+")

# 常见拖沓口头禅（仅在独立作为停顿语时去除）
_PHRASE_FILLER_RE = re.compile(
    r"(?:(?<=^)|(?<=[，,。！？!?;；：\s]))"
    r"(?:就是说|然后的话|那个啥|怎么说呢|那个|这个|然后呢|呃那个|嗯那个|就是那个)"
    r"(?=[，,、\s])"
)

# 润色强度 >= 1 时追加的句中冗余连接词清理
_MID_CONVERSATIONAL_GLUE: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"(?:就是说|怎么说呢|然后的话|那个啥)[，,、\s]*"), ""),
    (re.compile(r"(?:呃|嗯)(?:那个|这个)[，,、\s]*"), ""),
    (re.compile(r"(?:然后呢)[，,、\s]*"), "，"),
    (re.compile(r"(?:其实呢)[，,、\s]*"), "其实"),
    (re.compile(r"(?:吧|呢|啊|哦)[，,](?=然后|但是|不过|所以|其实)"), "，"),
    (re.compile(r"(?<=[\u4e00-\u9fa5])[，,](?:啊|哦|嘛)(?=[，,。！？!?])"), ""),
)

# 润色强度 >= 2 时进一步精简口语冗余措辞（保持原意不变）
_STRONG_POLISH_REPLACEMENTS: tuple[tuple[re.Pattern[str], str], ...] = (
    (re.compile(r"我觉得应该说是"), "我觉得是"),
    (re.compile(r"相对来说的话"), "相对来说"),
    (re.compile(r"基本上来说"), "基本"),
    (re.compile(r"整体来说就是"), "整体来说，"),
    (re.compile(r"可以说就是"), ""),
    (re.compile(r"其实就是"), "其实"),
    (re.compile(r"然后就是"), "然后"),
    (re.compile(r"的话([，,。！？!?])"), r"\1"),
    (re.compile(r"([，,])然后([，,])"), r"\1"),
    (re.compile(r"([。！？!?])然后[，,\s]*"), r"\1"),
    (re.compile(r"([，,])就是[，,]"), r"\1"),
    (re.compile(r"那个([，,])"), r"\1"),
)

# 叠字/短词结巴折叠（保护常见合理叠词）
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

# 语义分段 / 分条转折锚点
_PARAGRAPH_PIVOT_RE = re.compile(
    r"^(?:另外|同时|不过|但是|因此|所以|首先|其次|最后|关于|此外|然后|整体来说|前面|还有|要是|如果|另一方面|除此之外)"
)
_SENTENCE_SPLIT_RE = re.compile(r"(?<=[。！？!?])\s*")
_LIST_MARKER_STRIP_RE = re.compile(
    r"^(?:首先|其次|最后|另外|还有|第一点|第二点|第三点|第四点|第一|第二|第三|第四)[，,、：:\s]*"
)
_CLAUSE_LIST_PIVOT_RE = re.compile(
    r"[，,；;]\s*(?=(?:首先|其次|最后|另外|还有|第一点|第二点|第三点|第二|第三|然后))"
)


@dataclass
class RuleCleanResult:
    text: str
    matched_hotwords: list[str] = field(default_factory=list)
    changes: list[str] = field(default_factory=list)


def has_sentence_punctuation(text: str) -> bool:
    return bool(re.search(r"[，。！？；、,.!?;:]", text or ""))


def _remove_mid_sentence_e(text: str) -> str:
    """删除句中孤立犹豫词“额”，严格保护“金额/额度/名额/余额/限额/额外/额头”等正常词。"""
    chars = list(text)
    pieces: list[str] = []
    pos = 0
    for m in _MID_E_CHAR_RE.finditer(text):
        start, end = m.span()
        prev_ch = chars[start - 1] if start > 0 else ""
        next_ch = chars[end] if end < len(chars) else ""
        # 仅在位于两个汉字之间，且前后都不构成常见“额”词时视为口语停顿声删除
        is_zh_prev = bool(prev_ch and "\u4e00" <= prev_ch <= "\u9fff")
        is_zh_next = bool(next_ch and "\u4e00" <= next_ch <= "\u9fff")
        is_protected = (prev_ch in _E_PROTECTED_PREFIXES) or (next_ch in _E_PROTECTED_SUFFIXES)
        if is_zh_prev and is_zh_next and not is_protected:
            pieces.append(text[pos:start])
            pos = end
    pieces.append(text[pos:])
    return "".join(pieces)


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
        if term.isascii() and any(ch.isalpha() for ch in term):
            rules.append((term.lower(), term))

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


def strip_vocal_hesitations(text: str) -> str:
    """去除句首/句中纯犹豫声（呃、嗯及保护后的孤立额），适合送入标点模型前预处理。"""
    out = _MID_STRONG_FILLER_RE.sub("", text or "")
    out = _remove_mid_sentence_e(out)
    out = _STANDALONE_FILLER_RE.sub("", out)
    return out


def remove_fillers_and_stutters(text: str, *, polish_level: int = 1) -> tuple[str, bool]:
    """去除句首/句中口癖语气词和结巴重复；所有档位均清理纯犹豫声（呃/嗯/孤立额）。"""
    out = strip_vocal_hesitations(text)

    if polish_level >= 1:
        out = _PHRASE_FILLER_RE.sub("", out)
        for pat, repl in _MID_CONVERSATIONAL_GLUE:
            out = pat.sub(repl, out)

    if polish_level >= 2:
        for pat, repl in _STRONG_POLISH_REPLACEMENTS:
            out = pat.sub(repl, out)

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
        if not raw_line.strip():
            lines.append("")
            continue
        line = _MULTI_PUNCT_RE.sub(r"\1", raw_line)
        line = _SPACE_BEFORE_ZH_PUNCT.sub(r"\1", line)
        line = _SPACE_AFTER_ZH_PUNCT.sub(r"\1", line)
        line = _LEADING_PUNCT_RE.sub("", line)
        line = _MULTI_SPACE_RE.sub(" ", line)
        line = _MIXED_SPACE_ZH_EN.sub(r"\1 \2", line)
        line = _MIXED_SPACE_EN_ZH.sub(r"\1 \2", line)
        line = re.sub(r"[，,]+([。！？!?；;])", r"\1", line)
        line = re.sub(r"([。！？!?；;])[，,]+", r"\1", line)
        line = line.strip()
        if line:
            lines.append(line)
    # 合并多余空行，最多保留一个空行
    merged = "\n".join(lines)
    return re.sub(r"\n{3,}", "\n\n", merged).strip()


def apply_structure(text: str, structure_level: int) -> tuple[str, bool]:
    """按整理强度（0 连贯呈现 / 1 语义分段 / 2 分条列点）重组段落。"""
    if not text or structure_level <= 0:
        return text, False

    flat = re.sub(r"\s*\n+\s*", " ", text).strip()
    sentences = [s.strip() for s in _SENTENCE_SPLIT_RE.split(flat) if s.strip()]

    if structure_level == 1:
        # 仅在多句或较长文本时做自然语义分段
        if len(sentences) < 2:
            return text, False
        if len(sentences) == 2 and len(flat) < 42:
            return text, False
        paragraphs: list[str] = []
        buf: list[str] = []
        for idx, sent in enumerate(sentences):
            should_break = False
            if buf:
                if _PARAGRAPH_PIVOT_RE.match(sent):
                    should_break = True
                elif len(buf) >= 2:
                    should_break = True
                elif len("".join(buf)) >= 48 and idx == len(sentences) - 1:
                    should_break = True
            if should_break:
                paragraphs.append("".join(buf).strip())
                buf = [sent]
            else:
                buf.append(sent)
        if buf:
            paragraphs.append("".join(buf).strip())
        if len(paragraphs) <= 1:
            return text, False
        new_text = "\n\n".join(paragraphs)
        return new_text, (new_text != text)

    # structure_level == 2：分条列点
    items: list[str] = []
    if len(sentences) >= 2:
        items = sentences
    else:
        clauses = [c.strip() for c in _CLAUSE_LIST_PIVOT_RE.split(flat) if c.strip()]
        if len(clauses) >= 2:
            items = clauses
    if len(items) < 2:
        return text, False

    formatted: list[str] = []
    for idx, item in enumerate(items, start=1):
        cleaned = _LIST_MARKER_STRIP_RE.sub("", item).strip("，,；; ")
        if cleaned:
            formatted.append(f"{idx}. {cleaned}")
    if len(formatted) < 2:
        return text, False
    new_text = "\n".join(formatted)
    return new_text, (new_text != text)


def clean_with_rules(
    text: str,
    *,
    hotwords: list[dict[str, Any]] | None = None,
    apply_cleaning: bool = True,
    polish_level: int = 1,
    structure_level: int = 0,
) -> RuleCleanResult:
    """执行完整本地规则清洗流水线（兼容旧调用签名）。"""
    changes: list[str] = []
    out = (text or "").strip()
    if not out:
        return RuleCleanResult(text="", matched_hotwords=[], changes=[])

    polish = max(0, min(2, int(polish_level)))
    structure = max(0, min(2, int(structure_level)))

    if apply_cleaning:
        out, filler_changed = remove_fillers_and_stutters(out, polish_level=polish)
        if filler_changed:
            changes.append("去除口癖/重复")
        if polish >= 1:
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

    if apply_cleaning and structure > 0:
        structured, struct_changed = apply_structure(out, structure)
        if struct_changed:
            out = structured
            changes.append("语义分段" if structure == 1 else "分条列点")

    return RuleCleanResult(text=out.strip(), matched_hotwords=matched_hotwords, changes=changes)
