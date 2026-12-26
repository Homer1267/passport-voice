//! Local configuration stored atomically at ~/.passport-voice/config.json (compatible with Python config).

use serde::{Deserialize, Serialize};
use serde_json::{Map, Value};
use std::collections::BTreeMap;
use std::fs;
use std::path::PathBuf;
use std::sync::RwLock;

pub const VALID_EXPRESSION_SCENES: [&str; 5] = [
    "private_chat",
    "work_chat",
    "email",
    "document",
    "agent",
];

pub fn scene_label(id: &str) -> &'static str {
    match id {
        "private_chat" => "私人聊天",
        "work_chat" => "工作沟通",
        "email" => "邮件",
        "document" => "文档",
        "agent" => "Agent",
        _ => "私人聊天",
    }
}

pub fn get_data_dir() -> PathBuf {
    if let Ok(env_home) = std::env::var("PASSPORT_VOICE_HOME") {
        let t = env_home.trim();
        if !t.is_empty() {
            let p = PathBuf::from(t);
            let _ = fs::create_dir_all(&p);
            return p;
        }
    }
    let home = std::env::var_os("USERPROFILE")
        .or_else(|| std::env::var_os("HOME"))
        .map(PathBuf::from)
        .unwrap_or_else(|| PathBuf::from("."));
    let p = home.join(".passport-voice");
    let _ = fs::create_dir_all(&p);
    p
}

pub fn get_models_dir() -> PathBuf {
    let p = get_data_dir().join("models");
    let _ = fs::create_dir_all(&p);
    p
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HotwordItem {
    pub term: String,
    #[serde(default)]
    pub aliases: Vec<String>,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExpressionCell {
    pub polish: i32,
    pub structure: i32,
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct ExpressionFieldConfig {
    #[serde(default = "default_true")]
    pub enabled: bool,
    #[serde(default = "default_scene")]
    pub active_scene: String,
    #[serde(default = "default_expression_scenes")]
    pub scenes: BTreeMap<String, ExpressionCell>,
}

fn default_true() -> bool {
    true
}
fn default_scene() -> String {
    "private_chat".to_string()
}
fn default_asr_engine() -> String {
    "sherpa-streaming".to_string()
}
fn default_whisper_model() -> String {
    "small".to_string()
}
fn default_whisper_device() -> String {
    "cpu".to_string()
}
fn default_whisper_compute() -> String {
    "int8".to_string()
}
fn default_lang() -> String {
    "zh".to_string()
}
fn default_threads() -> usize {
    4
}
fn default_preset() -> String {
    "clean".to_string()
}
fn default_llm_provider() -> String {
    "ollama".to_string()
}
fn default_llm_url() -> String {
    "http://127.0.0.1:11434/v1".to_string()
}
fn default_llm_model() -> String {
    "qwen2.5:7b".to_string()
}
fn default_llm_timeout() -> f64 {
    12.0
}
fn default_prompt() -> String {
    "你是一个中文语音表达优化助手。请去除口语中的口癖、重复和自我修正，保留原意，只输出整理后的最终可用文本，不要添加解释或引号。".to_string()
}
fn default_port() -> u16 {
    18923
}

pub fn default_expression_scenes() -> BTreeMap<String, ExpressionCell> {
    let mut m = BTreeMap::new();
    m.insert("private_chat".into(), ExpressionCell { polish: 0, structure: 0 });
    m.insert("work_chat".into(), ExpressionCell { polish: 1, structure: 1 });
    m.insert("email".into(), ExpressionCell { polish: 1, structure: 1 });
    m.insert("document".into(), ExpressionCell { polish: 1, structure: 0 });
    m.insert("agent".into(), ExpressionCell { polish: 1, structure: 2 });
    m
}

impl Default for ExpressionFieldConfig {
    fn default() -> Self {
        Self {
            enabled: true,
            active_scene: default_scene(),
            scenes: default_expression_scenes(),
        }
    }
}

pub fn default_hotwords() -> Vec<HotwordItem> {
    vec![
        HotwordItem {
            term: "AI Passport".into(),
            aliases: vec!["ai passport".into(), "passport".into(), "电子工牌".into()],
        },
        HotwordItem {
            term: "Codex".into(),
            aliases: vec!["codex".into(), "code x".into()],
        },
        HotwordItem {
            term: "Claude Code".into(),
            aliases: vec!["claude code".into(), "cloud code".into()],
        },
        HotwordItem {
            term: "sherpa-onnx".into(),
            aliases: vec!["sherpa onnx".into()],
        },
        HotwordItem {
            term: "Ollama".into(),
            aliases: vec!["ollama".into(), "奥拉玛".into()],
        },
    ]
}

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct AppConfig {
    #[serde(default)]
    pub preferred_device_id: Option<String>,
    #[serde(default)]
    pub preferred_device_name: Option<String>,
    #[serde(default = "default_true")]
    pub auto_reconnect: bool,

    #[serde(default = "default_asr_engine")]
    pub asr_engine: String,
    #[serde(default)]
    pub streaming_model_dir: String,
    #[serde(default)]
    pub punctuation_model_dir: String,
    #[serde(default = "default_true")]
    pub enable_offline_refine: bool,
    #[serde(default = "default_whisper_model")]
    pub whisper_model: String,
    #[serde(default = "default_whisper_device")]
    pub whisper_device: String,
    #[serde(default = "default_whisper_compute")]
    pub whisper_compute_type: String,
    #[serde(default = "default_lang")]
    pub whisper_language: String,
    #[serde(default)]
    pub sherpa_model_dir: String,
    #[serde(default = "default_threads")]
    pub sherpa_num_threads: usize,

    #[serde(default = "default_preset")]
    pub optimizer_preset: String,
    #[serde(default)]
    pub expression_field: ExpressionFieldConfig,
    #[serde(default = "default_true")]
    pub enable_rule_clean: bool,
    #[serde(default)]
    pub enable_llm_polish: bool,
    #[serde(default = "default_llm_provider")]
    pub llm_provider: String,
    #[serde(default = "default_llm_url")]
    pub llm_base_url: String,
    #[serde(default = "default_llm_model")]
    pub llm_model: String,
    #[serde(default)]
    pub llm_api_key: String,
    #[serde(default = "default_llm_timeout")]
    pub llm_timeout_sec: f64,
    #[serde(default = "default_prompt")]
    pub custom_system_prompt: String,
    #[serde(default = "default_hotwords")]
    pub hotwords: Vec<HotwordItem>,

    #[serde(default = "default_true")]
    pub auto_paste: bool,
    #[serde(default = "default_true")]
    pub restore_clipboard: bool,
    #[serde(default)]
    pub capsule_always_visible: bool,
    #[serde(default)]
    pub capsule_pos: Option<[i32; 2]>,
    #[serde(default = "default_port")]
    pub server_port: u16,
    #[serde(default = "default_true")]
    pub show_notifications: bool,
}

impl Default for AppConfig {
    fn default() -> Self {
        Self {
            preferred_device_id: None,
            preferred_device_name: None,
            auto_reconnect: true,
            asr_engine: default_asr_engine(),
            streaming_model_dir: String::new(),
            punctuation_model_dir: String::new(),
            enable_offline_refine: true,
            whisper_model: default_whisper_model(),
            whisper_device: default_whisper_device(),
            whisper_compute_type: default_whisper_compute(),
            whisper_language: default_lang(),
            sherpa_model_dir: String::new(),
            sherpa_num_threads: default_threads(),
            optimizer_preset: default_preset(),
            expression_field: ExpressionFieldConfig::default(),
            enable_rule_clean: true,
            enable_llm_polish: false,
            llm_provider: default_llm_provider(),
            llm_base_url: default_llm_url(),
            llm_model: default_llm_model(),
            llm_api_key: String::new(),
            llm_timeout_sec: default_llm_timeout(),
            custom_system_prompt: default_prompt(),
            hotwords: default_hotwords(),
            auto_paste: true,
            restore_clipboard: true,
            capsule_always_visible: false,
            capsule_pos: None,
            server_port: default_port(),
            show_notifications: true,
        }
    }
}

impl AppConfig {
    pub fn validate(&mut self) {
        self.preferred_device_id = self
            .preferred_device_id
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(String::from);
        self.preferred_device_name = self
            .preferred_device_name
            .as_deref()
            .map(str::trim)
            .filter(|s| !s.is_empty())
            .map(String::from);
        self.sherpa_num_threads = self.sherpa_num_threads.clamp(1, 16);
        self.llm_base_url = self.llm_base_url.trim().trim_end_matches('/').to_string();
        if self.llm_base_url.is_empty() {
            self.llm_base_url = default_llm_url();
        }
        self.llm_timeout_sec = self.llm_timeout_sec.clamp(1.5, 60.0);
        if self.server_port < 1024 {
            self.server_port = default_port();
        }
        if !VALID_EXPRESSION_SCENES.contains(&self.expression_field.active_scene.as_str()) {
            self.expression_field.active_scene = default_scene();
        }
        let defaults = default_expression_scenes();
        for (k, def) in defaults {
            let cell = self.expression_field.scenes.entry(k).or_insert(def);
            cell.polish = cell.polish.clamp(0, 2);
            cell.structure = cell.structure.clamp(0, 2);
        }
        self.hotwords = normalize_hotwords(self.hotwords.clone());
    }

    pub fn to_public_json(&self) -> Value {
        let mut val = serde_json::to_value(self).unwrap_or(Value::Object(Map::new()));
        if let Some(obj) = val.as_object_mut() {
            let has_key = !self.llm_api_key.trim().is_empty();
            obj.insert("llm_has_api_key".into(), Value::Bool(has_key));
            obj.insert("llm_api_key".into(), Value::String(String::new()));
        }
        val
    }
}

pub fn normalize_hotwords(items: Vec<HotwordItem>) -> Vec<HotwordItem> {
    let mut out = Vec::new();
    let mut seen = std::collections::HashSet::new();
    for item in items {
        let term = item.term.trim().to_string();
        if term.is_empty() {
            continue;
        }
        let key = term.to_lowercase();
        if !seen.insert(key.clone()) {
            continue;
        }
        let mut aliases = Vec::new();
        let mut aseen = std::collections::HashSet::new();
        for a in item.aliases {
            let t = a.trim().to_string();
            let ak = t.to_lowercase();
            if !t.is_empty() && ak != key && aseen.insert(ak) {
                aliases.push(t);
            }
        }
        out.push(HotwordItem { term, aliases });
    }
    out
}

pub struct ConfigStore {
    path: PathBuf,
    inner: RwLock<AppConfig>,
}

impl ConfigStore {
    pub fn load_default() -> Self {
        let path = get_data_dir().join("config.json");
        Self::load(path)
    }

    pub fn load(path: PathBuf) -> Self {
        let mut cfg = fs::read_to_string(&path)
            .ok()
            .and_then(|s| serde_json::from_str::<AppConfig>(&s).ok())
            .unwrap_or_default();
        cfg.validate();
        Self {
            path,
            inner: RwLock::new(cfg),
        }
    }

    pub fn get(&self) -> AppConfig {
        self.inner.read().unwrap().clone()
    }

    pub fn update_patch(&self, patch: &Map<String, Value>) -> AppConfig {
        let mut guard = self.inner.write().unwrap();
        let mut current = serde_json::to_value(&*guard)
            .ok()
            .and_then(|v| v.as_object().cloned())
            .unwrap_or_default();
        let clear_key = patch
            .get("clear_llm_api_key")
            .and_then(Value::as_bool)
            .unwrap_or(false);
        for (k, v) in patch {
            if !current.contains_key(k) {
                continue;
            }
            if k == "llm_api_key" && v.as_str() == Some("") && !clear_key {
                continue;
            }
            current.insert(k.clone(), v.clone());
        }
        if clear_key {
            current.insert("llm_api_key".into(), Value::String(String::new()));
        }
        if let Ok(mut next) = serde_json::from_value::<AppConfig>(Value::Object(current)) {
            next.validate();
            let _ = save_atomic(&self.path, &next);
            *guard = next.clone();
            return next;
        }
        guard.clone()
    }
}

fn save_atomic(path: &PathBuf, cfg: &AppConfig) -> std::io::Result<()> {
    if let Some(parent) = path.parent() {
        fs::create_dir_all(parent)?;
    }
    let tmp = path.with_extension("json.tmp");
    let data = serde_json::to_string_pretty(cfg).unwrap_or_else(|_| "{}".into());
    fs::write(&tmp, data)?;
    fs::rename(&tmp, path)?;
    Ok(())
}
