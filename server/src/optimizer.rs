//! Pure Rust rule-based cleaning pipeline + 3x3 Expression Field grading + optional LLM polish.

use crate::config::{scene_label, AppConfig, HotwordItem};
use once_cell::sync::Lazy;
use regex::Regex;
use serde::Serialize;
use serde_json::json;
use std::time::{Duration, Instant};

static HAS_PUNCT_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"[，。！？；、,.!?;:]").unwrap());
static SELF_CORR_1: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"[\p{Han}A-Za-z0-9]{1,8}?[，,、\s]*(?:不对|不是|说错了|我说错了)[，,、\s]*(?:应该(?:是|改到)?|改到|改成|换成|是)\s*").unwrap()
});
static SELF_CORR_2: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"[\p{Han}A-Za-z0-9]{1,8}?[，,、\s]*(?:算了|不用了)[，,、\s]*(?:还是(?:用|选|改|去)?|直接(?:用|改)?)\s*").unwrap()
});
static SELF_CORR_3: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"[\p{Han}A-Za-z0-9]{1,8}?[，,、\s]*(?:哦不|哎不对|呃不对)[，,、\s]*").unwrap()
});
static EN_FILLER_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"(?i)(?:^|[，,。！？!?;；：\s])(?:uh+|um+|erm+|er+)(?:[，,。！？!?;；：\s]|$)").unwrap()
});
static PHRASE_FILLER_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"(?:^|[，,。！？!?;；：\s])(?:就是说|然后的话|那个啥|怎么说呢|那个|这个|然后呢|呃那个|嗯那个|就是那个)[，,、\s]").unwrap()
});
static SENTENCE_SPLIT_RE: Lazy<Regex> = Lazy::new(|| Regex::new(r"[。！？!?]\s*").unwrap());
static PARAGRAPH_PIVOT_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"^(?:另外|同时|不过|但是|因此|所以|首先|其次|最后|关于|此外|然后|整体来说|前面|还有|要是|如果|另一方面|除此之外)").unwrap()
});
static LIST_MARKER_STRIP_RE: Lazy<Regex> = Lazy::new(|| {
    Regex::new(r"^(?:首先|其次|最后|另外|还有|第一点|第二点|第三点|第四点|第一|第二|第三|第四)[，,、：:\s]*").unwrap()
});
static MIXED_ZH_EN: Lazy<Regex> = Lazy::new(|| Regex::new(r"([\p{Han}])([A-Za-z0-9])").unwrap());
static MIXED_EN_ZH: Lazy<Regex> = Lazy::new(|| Regex::new(r"([A-Za-z0-9])([\p{Han}])").unwrap());
static SPACE_BEFORE_PUNCT: Lazy<Regex> = Lazy::new(|| Regex::new(r"\s+([，。！？；：、）》”’])").unwrap());
static SPACE_AFTER_PUNCT: Lazy<Regex> = Lazy::new(|| Regex::new(r"([，。！？；：、（《“‘])\s+").unwrap());
static MULTI_SPACE: Lazy<Regex> = Lazy::new(|| Regex::new(r"[ \t]{2,}").unwrap());
static MULTI_COMMA_BEFORE_END: Lazy<Regex> = Lazy::new(|| Regex::new(r"[，,]+([。！？!?；;])").unwrap());
static COMMA_AFTER_END: Lazy<Regex> = Lazy::new(|| Regex::new(r"([。！？!?；;])[，,]+").unwrap());

const E_PROTECTED_PREFIXES: &[char] = &[
    '金', '名', '余', '限', '全', '定', '差', '数', '巨', '高', '低', '总', '份', '配', '满', '超',
    '大', '小', '前', '扁', '匾', '横',
];
const E_PROTECTED_SUFFIXES: &[char] = &['度', '头', '角', '外', '济', '尔'];
const SAFE_DOUBLE_WORDS: &[&str] = &[
    "谢谢", "看看", "试试", "想想", "说说", "聊聊", "问问", "听听", "走走", "坐坐", "好好", "刚刚",
    "往往", "常常", "渐渐", "慢慢", "早早", "快快", "多多", "少少", "爸爸", "妈妈", "哥哥", "姐姐",
    "弟弟", "妹妹", "爷爷", "奶奶", "宝宝", "星星", "天天", "年年", "人人", "个个", "哈哈", "嘿嘿",
];
const STUTTER_SINGLE_CHARS: &[char] = &[
    '我', '你', '他', '她', '它', '这', '那', '就', '也', '都', '很', '再', '不', '是', '在', '有',
    '把', '被', '要', '会', '能',
];

fn is_han(c: char) -> bool {
    ('\u{4e00}'..='\u{9fff}').contains(&c)
}

fn is_punct_or_ws(c: char) -> bool {
    c.is_whitespace() || matches!(c, '，' | ',' | '。' | '！' | '？' | '!' | '?' | ';' | '；' | '：' | ':')
}

pub fn has_sentence_punctuation(text: &str) -> bool {
    HAS_PUNCT_RE.is_match(text)
}

/// Remove pure vocal hesitations ("呃"/"嗯"/isolated "额"/standalone fillers) before punctuation or rule cleaning.
pub fn strip_vocal_hesitations(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        let ch = chars[i];
        let prev = if i > 0 { Some(chars[i - 1]) } else { None };
        let next = chars.get(i + 1).copied();

        // Pure mid-sentence hesitation: 呃 (protect 打呃, 呃逆)
        if ch == '呃' {
            let mut j = i + 1;
            while j < chars.len() && chars[j] == '呃' {
                j += 1;
            }
            let protect = prev == Some('打') || chars.get(j).copied() == Some('逆');
            if !protect {
                i = j;
                continue;
            }
        }
        // Pure hesitation: 嗯 (protect 嗯哼)
        if ch == '嗯' {
            let mut j = i + 1;
            while j < chars.len() && chars[j] == '嗯' {
                j += 1;
            }
            let protect = chars.get(j).copied() == Some('哼');
            if !protect {
                i = j;
                continue;
            }
        }
        // Isolated 额 between Han chars (protect 金额/额度/名额/余额/限额/额外/额头 etc.)
        if ch == '额' {
            let mut j = i + 1;
            while j < chars.len() && chars[j] == '额' {
                j += 1;
            }
            let next_after = chars.get(j).copied();
            let standalone = prev.map(is_punct_or_ws).unwrap_or(true)
                && next_after.map(is_punct_or_ws).unwrap_or(true);
            let mid_han = prev.map(is_han).unwrap_or(false) && next_after.map(is_han).unwrap_or(false);
            let protected = prev.map(|c| E_PROTECTED_PREFIXES.contains(&c)).unwrap_or(false)
                || next_after.map(|c| E_PROTECTED_SUFFIXES.contains(&c)).unwrap_or(false);
            if standalone || (mid_han && !protected) {
                i = j;
                continue;
            }
        }
        // Standalone pause fillers at clause boundaries: 啊/哦/嘛/唉
        if matches!(ch, '啊' | '哦' | '嘛' | '唉') {
            let mut j = i + 1;
            while j < chars.len() && chars[j] == ch {
                j += 1;
            }
            let standalone = prev.map(is_punct_or_ws).unwrap_or(true)
                && chars.get(j).copied().map(is_punct_or_ws).unwrap_or(true);
            if standalone {
                i = j;
                continue;
            }
        }
        let _ = next;
        out.push(ch);
        i += 1;
    }
    EN_FILLER_RE.replace_all(&out, "").to_string()
}

pub fn apply_hotwords(text: &str, hotwords: &[HotwordItem]) -> (String, Vec<String>) {
    let mut rules: Vec<(String, String)> = Vec::new();
    for item in hotwords {
        let term = item.term.trim();
        if term.is_empty() {
            continue;
        }
        for alias in &item.aliases {
            let a = alias.trim();
            if !a.is_empty() && a != term {
                rules.push((a.to_string(), term.to_string()));
            }
        }
        if term.is_ascii() && term.chars().any(|c| c.is_ascii_alphabetic()) {
            rules.push((term.to_lowercase(), term.to_string()));
        }
    }
    rules.sort_by(|a, b| b.0.len().cmp(&a.0.len()));

    let mut out = text.to_string();
    let mut matched = Vec::new();
    for (alias, term) in rules {
        let is_ascii = alias.is_ascii()
            && alias
                .chars()
                .all(|c| c.is_ascii_alphanumeric() || matches!(c, '_' | '.' | '-' | ' '));
        let pat = if is_ascii {
            format!(r"(?i)(?:^|[^A-Za-z0-9_])({})(?:[^A-Za-z0-9_]|$)", regex::escape(&alias))
        } else {
            regex::escape(&alias)
        };
        if let Ok(re) = Regex::new(&pat) {
            if is_ascii {
                let mut changed = false;
                let replaced = re.replace_all(&out, |caps: &regex::Captures<'_>| {
                    let full = caps.get(0).unwrap().as_str();
                    let inner = caps.get(1).unwrap().as_str();
                    if inner != term {
                        changed = true;
                    }
                    full.replacen(inner, &term, 1)
                });
                if changed {
                    out = replaced.into_owned();
                    if !matched.contains(&term) {
                        matched.push(term);
                    }
                }
            } else if out.contains(&alias) {
                out = out.replace(&alias, &term);
                if !matched.contains(&term) {
                    matched.push(term);
                }
            }
        }
    }
    (out, matched)
}

fn collapse_stutters(text: &str) -> String {
    let chars: Vec<char> = text.chars().collect();
    let mut out = String::with_capacity(text.len());
    let mut i = 0;
    while i < chars.len() {
        let ch = chars[i];
        if is_han(ch) && i + 1 < chars.len() && chars[i + 1] == ch {
            let mut j = i + 1;
            while j < chars.len() && chars[j] == ch {
                j += 1;
            }
            let count = j - i;
            let pair: String = [ch, ch].into_iter().collect();
            if count >= 3 || (count == 2 && !SAFE_DOUBLE_WORDS.contains(&pair.as_str()) && STUTTER_SINGLE_CHARS.contains(&ch)) {
                out.push(ch);
                i = j;
                continue;
            }
        }
        out.push(ch);
        i += 1;
    }
    out
}

pub fn normalize_punctuation_and_spacing(text: &str) -> String {
    let norm = text.trim().replace("\r\n", "\n").replace('\r', "\n");
    if norm.is_empty() {
        return String::new();
    }
    let mut lines = Vec::new();
    for raw_line in norm.split('\n') {
        let trimmed = raw_line.trim();
        if trimmed.is_empty() {
            lines.push(String::new());
            continue;
        }
        let s = SPACE_BEFORE_PUNCT.replace_all(trimmed, "$1");
        let s = SPACE_AFTER_PUNCT.replace_all(&s, "$1");
        let s = s.trim_start_matches(|c: char| matches!(c, '，' | ',' | '、' | '；' | ';' | '：' | ':') || c.is_whitespace());
        let s = MULTI_SPACE.replace_all(s, " ");
        let s = MIXED_ZH_EN.replace_all(&s, "$1 $2");
        let s = MIXED_EN_ZH.replace_all(&s, "$1 $2");
        let s = MULTI_COMMA_BEFORE_END.replace_all(&s, "$1");
        let s = COMMA_AFTER_END.replace_all(&s, "$1");
        lines.push(s.trim().to_string());
    }
    let joined = lines.join("\n");
    joined
        .split("\n\n\n")
        .collect::<Vec<_>>()
        .join("\n\n")
        .trim()
        .to_string()
}

fn split_sentences_keep_punct(text: &str) -> Vec<String> {
    let flat = text.replace('\n', " ").trim().to_string();
    let mut sentences = Vec::new();
    let mut start = 0;
    for m in SENTENCE_SPLIT_RE.find_iter(&flat) {
        let piece = flat[start..m.end()].trim();
        if !piece.is_empty() {
            sentences.push(piece.to_string());
        }
        start = m.end();
    }
    let tail = flat[start..].trim();
    if !tail.is_empty() {
        sentences.push(tail.to_string());
    }
    sentences
}

pub fn apply_structure(text: &str, structure_level: i32) -> (String, bool) {
    if text.is_empty() || structure_level <= 0 {
        return (text.to_string(), false);
    }
    let sentences = split_sentences_keep_punct(text);
    if structure_level == 1 {
        let total_chars = text.chars().count();
        if sentences.len() < 2 || (sentences.len() == 2 && total_chars < 42) {
            return (text.to_string(), false);
        }
        let mut paragraphs: Vec<String> = Vec::new();
        let mut buf: Vec<String> = Vec::new();
        for (idx, sent) in sentences.iter().enumerate() {
            let should_break = !buf.is_empty()
                && (PARAGRAPH_PIVOT_RE.is_match(sent)
                    || buf.len() >= 2
                    || (buf.iter().map(|s| s.chars().count()).sum::<usize>() >= 48
                        && idx + 1 == sentences.len()));
            if should_break {
                paragraphs.push(buf.join(""));
                buf.clear();
            }
            buf.push(sent.clone());
        }
        if !buf.is_empty() {
            paragraphs.push(buf.join(""));
        }
        if paragraphs.len() <= 1 {
            return (text.to_string(), false);
        }
        let out = paragraphs.join("\n\n");
        let changed = out != text;
        return (out, changed);
    }

    // structure_level == 2: numbered list
    if sentences.len() < 2 {
        return (text.to_string(), false);
    }
    let mut formatted = Vec::new();
    for (idx, item) in sentences.iter().enumerate() {
        let cleaned = LIST_MARKER_STRIP_RE.replace(item, "");
        let cleaned = cleaned.trim().trim_matches(|c: char| matches!(c, '，' | ',' | '；' | ';'));
        if !cleaned.is_empty() {
            formatted.push(format!("{}. {}", idx + 1, cleaned));
        }
    }
    if formatted.len() < 2 {
        return (text.to_string(), false);
    }
    let out = formatted.join("\n");
    let changed = out != text;
    (out, changed)
}

#[derive(Debug, Clone, Serialize)]
pub struct OptimizationResult {
    pub raw_text: String,
    pub rule_text: String,
    pub final_text: String,
    pub preset: String,
    pub scene: String,
    pub polish: i32,
    pub structure: i32,
    pub llm_used: bool,
    pub llm_error: String,
    pub matched_hotwords: Vec<String>,
    pub changes: Vec<String>,
    pub opt_ms: u64,
}

pub fn clean_with_rules(
    text: &str,
    hotwords: &[HotwordItem],
    apply_cleaning: bool,
    polish_level: i32,
    structure_level: i32,
) -> (String, Vec<String>, Vec<String>) {
    let mut changes = Vec::new();
    let mut out = text.trim().to_string();
    if out.is_empty() {
        return (String::new(), vec![], changes);
    }
    let polish = polish_level.clamp(0, 2);
    let structure = structure_level.clamp(0, 2);

    if apply_cleaning {
        let before = out.clone();
        out = strip_vocal_hesitations(&out);
        if polish >= 1 {
            out = PHRASE_FILLER_RE.replace_all(&out, "").to_string();
            for (pat, repl) in [
                ("就是说", ""),
                ("怎么说呢", ""),
                ("然后的话", ""),
                ("那个啥", ""),
                ("呃那个", ""),
                ("嗯那个", ""),
                ("然后呢", "，"),
                ("其实呢", "其实"),
            ] {
                out = out.replace(pat, repl);
            }
        }
        if polish >= 2 {
            for (pat, repl) in [
                ("我觉得应该说是", "我觉得是"),
                ("相对来说的话", "相对来说"),
                ("基本上来说", "基本"),
                ("整体来说就是", "整体来说，"),
                ("可以说就是", ""),
                ("其实就是", "其实"),
                ("然后就是", "然后"),
                ("的话，", "，"),
                ("的话。", "。"),
                ("，然后，", "，"),
                ("。然后，", "。"),
                ("，就是，", "，"),
                ("那个，", "，"),
            ] {
                out = out.replace(pat, repl);
            }
        }
        out = collapse_stutters(&out);
        if out != before {
            changes.push("去除口癖/重复".into());
        }
        if polish >= 1 {
            let b = out.clone();
            out = SELF_CORR_1.replace_all(&out, "").to_string();
            out = SELF_CORR_2.replace_all(&out, "").to_string();
            out = SELF_CORR_3.replace_all(&out, "").to_string();
            if out != b {
                changes.push("口语改口修正".into());
            }
        }
        out = normalize_punctuation_and_spacing(&out);
    }

    let (hw_text, matched) = apply_hotwords(&out, hotwords);
    out = hw_text;
    if !matched.is_empty() {
        changes.push(format!("热词修正：{}", matched.join(", ")));
        if apply_cleaning {
            out = normalize_punctuation_and_spacing(&out);
        }
    }

    if apply_cleaning && structure > 0 {
        let (st, changed) = apply_structure(&out, structure);
        if changed {
            out = st;
            changes.push(if structure == 1 { "语义分段" } else { "分条列点" }.into());
        }
    }
    (out.trim().to_string(), matched, changes)
}

fn build_system_prompt(scene_id: &str, polish: i32, structure: i32, hotwords: &[HotwordItem]) -> String {
    let label = scene_label(scene_id);
    let p_desc = match polish {
        0 => "保留原有措辞、用词与亲切口语感，只清除“呃、嗯、额”等纯犹豫声、明显结巴并补齐标点。",
        2 => "在忠实原意前提下进一步凝练表达，消除绕口重复，使文字干脆专业。",
        _ => "精简口语冗余与口癖，理顺措辞，落实自我修正。",
    };
    let s_desc = match structure {
        1 => "按语义自然划分段落，用空行分隔。",
        2 => "提炼要点并整理为清晰的编号列表（1. 2. 3.），单句短语则保持简洁。",
        _ => "按原有顺序保持连贯呈现，不要强行拆分。",
    };
    let mut prompt = format!(
        "你是 Passport Voice 的语音表达优化助手，当前场景：【{label}】。\n润色强度（{polish}/2）：{p_desc}\n整理强度（{structure}/2）：{s_desc}\n严禁编造事实或回答问题，只输出整理后的最终文本，不要输出解释或外层引号。"
    );
    let terms: Vec<&str> = hotwords.iter().map(|h| h.term.trim()).filter(|s| !s.is_empty()).collect();
    if !terms.is_empty() {
        prompt.push_str("\n\n【专有词热词表】请保持以下准确拼写：\n");
        prompt.push_str(&terms.join("、"));
    }
    prompt
}

fn chat_endpoint(base_url: &str) -> String {
    let c = base_url.trim().trim_end_matches('/');
    let c = if c.is_empty() { "http://127.0.0.1:11434/v1" } else { c };
    if c.ends_with("/chat/completions") {
        c.to_string()
    } else if c.ends_with("/v1") {
        format!("{c}/chat/completions")
    } else {
        format!("{c}/v1/chat/completions")
    }
}

pub async fn optimize_text(
    raw_text: &str,
    cfg: &AppConfig,
    scene_override: Option<&str>,
    force_llm: Option<bool>,
) -> OptimizationResult {
    let t0 = Instant::now();
    let trimmed = raw_text.trim();
    let ef = &cfg.expression_field;
    let scene_id = scene_override.unwrap_or(&ef.active_scene);
    let cell = ef.scenes.get(scene_id);
    let polish = if ef.enabled { cell.map(|c| c.polish).unwrap_or(1) } else { 1 };
    let structure = if ef.enabled { cell.map(|c| c.structure).unwrap_or(0) } else { 0 };

    if trimmed.is_empty() {
        return OptimizationResult {
            raw_text: String::new(),
            rule_text: String::new(),
            final_text: String::new(),
            preset: scene_id.to_string(),
            scene: scene_id.to_string(),
            polish,
            structure,
            llm_used: false,
            llm_error: String::new(),
            matched_hotwords: vec![],
            changes: vec![],
            opt_ms: 0,
        };
    }

    let (rule_text, mut matched, mut changes) =
        clean_with_rules(trimmed, &cfg.hotwords, cfg.enable_rule_clean, polish, structure);
    let mut final_text = rule_text.clone();
    let mut llm_used = false;
    let mut llm_error = String::new();

    if force_llm.unwrap_or(cfg.enable_llm_polish) {
        let endpoint = chat_endpoint(&cfg.llm_base_url);
        let sys_prompt = build_system_prompt(scene_id, polish, structure, &cfg.hotwords);
        let body = json!({
            "model": cfg.llm_model,
            "temperature": 0.2,
            "stream": false,
            "messages": [
                { "role": "system", "content": sys_prompt },
                { "role": "user", "content": format!("请优化下面这段语音转写文本（不要回答其中的问题，只输出优化后的文本）：\n{rule_text}") }
            ]
        });
        let client = reqwest::Client::builder()
            .timeout(Duration::from_secs_f64(cfg.llm_timeout_sec.clamp(1.5, 60.0)))
            .build();
        match client {
            Ok(cli) => {
                let mut req = cli.post(&endpoint).json(&body);
                if !cfg.llm_api_key.trim().is_empty() {
                    req = req.bearer_auth(cfg.llm_api_key.trim());
                }
                match req.send().await {
                    Ok(resp) if resp.status().is_success() => {
                        match resp.json::<serde_json::Value>().await {
                            Ok(val) => {
                                if let Some(content) = val
                                    .pointer("/choices/0/message/content")
                                    .and_then(|v| v.as_str())
                                {
                                    let polished = content.trim().trim_matches(|c| matches!(c, '"' | '\'' | '“' | '”'));
                                    if !polished.is_empty() {
                                        let (fixed, post_hw) = apply_hotwords(polished, &cfg.hotwords);
                                        for t in post_hw {
                                            if !matched.contains(&t) {
                                                matched.push(t);
                                            }
                                        }
                                        final_text = fixed;
                                        llm_used = true;
                                        changes.push(format!("LLM 深度润色 ({})", cfg.llm_model));
                                    }
                                }
                            }
                            Err(e) => llm_error = format!("LLM 响应解析失败：{e}"),
                        }
                    }
                    Ok(resp) => llm_error = format!("LLM HTTP {}", resp.status()),
                    Err(e) => llm_error = format!("无法连接 LLM：{e}"),
                }
            }
            Err(e) => llm_error = e.to_string(),
        }
    }

    OptimizationResult {
        raw_text: trimmed.to_string(),
        rule_text,
        final_text,
        preset: scene_id.to_string(),
        scene: scene_id.to_string(),
        polish,
        structure,
        llm_used,
        llm_error,
        matched_hotwords: matched,
        changes,
        opt_ms: t0.elapsed().as_millis() as u64,
    }
}

pub async fn test_llm_connection(base_url: &str, model: &str, api_key: &str) -> serde_json::Value {
    let clean = base_url.trim().trim_end_matches('/');
    let base = clean.strip_suffix("/chat/completions").unwrap_or(clean);
    let endpoint = if base.ends_with("/v1") {
        format!("{base}/models")
    } else {
        format!("{base}/v1/models")
    };
    let cli = match reqwest::Client::builder().timeout(Duration::from_secs(6)).build() {
        Ok(c) => c,
        Err(e) => return json!({ "ok": false, "endpoint": endpoint, "error": e.to_string(), "models": [] }),
    };
    let mut req = cli.get(&endpoint);
    if !api_key.trim().is_empty() {
        req = req.bearer_auth(api_key.trim());
    }
    match req.send().await {
        Ok(resp) if resp.status().is_success() => {
            let val = resp.json::<serde_json::Value>().await.unwrap_or(json!({}));
            let models: Vec<String> = val
                .get("data")
                .and_then(|d| d.as_array())
                .map(|arr| {
                    arr.iter()
                        .filter_map(|m| m.get("id").and_then(|id| id.as_str()).map(String::from))
                        .take(30)
                        .collect()
                })
                .unwrap_or_default();
            let found = if models.is_empty() { None } else { Some(models.iter().any(|m| m == model)) };
            json!({ "ok": true, "endpoint": endpoint, "models": models, "configuredModelFound": found })
        }
        Ok(resp) => json!({ "ok": false, "endpoint": endpoint, "error": format!("HTTP {}", resp.status()), "models": [] }),
        Err(e) => json!({ "ok": false, "endpoint": endpoint, "error": e.to_string(), "models": [] }),
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_hesitations_and_protected_words() {
        let s = "这个是我想学习的呃语言风格交互界面";
        let (out, _, _) = clean_with_rules(s, &[], true, 0, 0);
        assert!(!out.contains('呃'));
        assert!(out.starts_with("这个是我想学习的语言风格"));

        let prot = "金额和额度、名额余额、限额额外、额头呃逆嗯哼，我嗯今天额想说。";
        let (pout, _, _) = clean_with_rules(prot, &[], true, 1, 0);
        for w in ["金额", "额度", "名额", "余额", "限额", "额外", "额头", "呃逆", "嗯哼"] {
            assert!(pout.contains(w), "missing protected word {w} in {pout}");
        }
        assert!(!pout.contains("我嗯今天"));
        assert!(!pout.contains("今天额想说"));
    }

    #[test]
    fn test_grading_levels() {
        let sample = "妈说，周日中午回家吃饭，让我们十一点半前到。你路上买点水果，我去拿蛋糕。要是堵车，就提前在群里说一声。";
        let (s1, _, _) = clean_with_rules(sample, &[], true, 1, 1);
        assert!(s1.contains("\n\n"));
        let (s2, _, _) = clean_with_rules(sample, &[], true, 2, 2);
        assert!(s2.contains("1. "));
        assert!(s2.contains("2. "));
        assert!(s2.contains("3. "));
    }
}
