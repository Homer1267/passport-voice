//! Thread-safe local transcription history persisted to ~/.passport-voice/history.json.

use crate::config::get_data_dir;
use serde::{Deserialize, Serialize};
use std::fs;
use std::path::PathBuf;
use std::sync::Mutex;
use std::time::{SystemTime, UNIX_EPOCH};

const MAX_RECORDS: usize = 500;

#[derive(Debug, Clone, Serialize, Deserialize)]
pub struct HistoryRecord {
    pub id: u64,
    pub created_at: f64,
    pub source: String,
    pub engine: String,
    pub preset: String,
    pub raw_text: String,
    pub rule_text: String,
    pub final_text: String,
    pub llm_used: bool,
    pub duration_ms: u64,
    pub asr_ms: u64,
    pub opt_ms: u64,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scene: Option<String>,
    #[serde(default, skip_serializing_if = "Option::is_none")]
    pub scene_label: Option<String>,
}

struct Inner {
    next_id: u64,
    records: Vec<HistoryRecord>,
}

pub struct HistoryStore {
    path: PathBuf,
    inner: Mutex<Inner>,
}

impl HistoryStore {
    pub fn load_default() -> Self {
        Self::load(get_data_dir().join("history.json"))
    }

    pub fn load(path: PathBuf) -> Self {
        let records: Vec<HistoryRecord> = fs::read_to_string(&path)
            .ok()
            .and_then(|s| serde_json::from_str(&s).ok())
            .unwrap_or_default();
        let next_id = records.iter().map(|r| r.id).max().unwrap_or(0) + 1;
        Self {
            path,
            inner: Mutex::new(Inner { next_id, records }),
        }
    }

    fn persist(&self, records: &[HistoryRecord]) {
        if let Some(parent) = self.path.parent() {
            let _ = fs::create_dir_all(parent);
        }
        let tmp = self.path.with_extension("json.tmp");
        if let Ok(json) = serde_json::to_string_pretty(records) {
            if fs::write(&tmp, json).is_ok() {
                let _ = fs::rename(&tmp, &self.path);
            }
        }
    }

    #[allow(clippy::too_many_arguments)]
    pub fn add(
        &self,
        source: &str,
        engine: &str,
        preset: &str,
        raw_text: &str,
        rule_text: &str,
        final_text: &str,
        llm_used: bool,
        duration_ms: u64,
        asr_ms: u64,
        opt_ms: u64,
        scene: Option<String>,
        scene_label: Option<String>,
    ) -> HistoryRecord {
        let mut g = self.inner.lock().unwrap();
        let now = SystemTime::now()
            .duration_since(UNIX_EPOCH)
            .map(|d| d.as_secs_f64())
            .unwrap_or(0.0);
        let rec = HistoryRecord {
            id: g.next_id,
            created_at: now,
            source: source.to_string(),
            engine: engine.to_string(),
            preset: preset.to_string(),
            raw_text: raw_text.to_string(),
            rule_text: rule_text.to_string(),
            final_text: final_text.to_string(),
            llm_used,
            duration_ms,
            asr_ms,
            opt_ms,
            scene,
            scene_label,
        };
        g.next_id += 1;
        g.records.insert(0, rec.clone());
        if g.records.len() > MAX_RECORDS {
            g.records.truncate(MAX_RECORDS);
        }
        self.persist(&g.records);
        rec
    }

    pub fn list_recent(&self, limit: usize, query: &str) -> Vec<HistoryRecord> {
        let g = self.inner.lock().unwrap();
        let q = query.trim().to_lowercase();
        g.records
            .iter()
            .filter(|r| {
                q.is_empty()
                    || r.final_text.to_lowercase().contains(&q)
                    || r.raw_text.to_lowercase().contains(&q)
            })
            .take(limit.clamp(1, 200))
            .cloned()
            .collect()
    }

    pub fn get(&self, id: u64) -> Option<HistoryRecord> {
        let g = self.inner.lock().unwrap();
        g.records.iter().find(|r| r.id == id).cloned()
    }

    pub fn delete(&self, id: u64) -> bool {
        let mut g = self.inner.lock().unwrap();
        let before = g.records.len();
        g.records.retain(|r| r.id != id);
        let changed = g.records.len() != before;
        if changed {
            self.persist(&g.records);
        }
        changed
    }

    pub fn clear(&self) -> usize {
        let mut g = self.inner.lock().unwrap();
        let count = g.records.len();
        g.records.clear();
        self.persist(&g.records);
        count
    }
}
