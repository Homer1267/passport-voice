//! Core application coordinator bridging BLE V1, local mic, two-stage ASR, optimizer,
//! history, Win32 cursor typing, battery charging sanity guard, and SSE event bus.

use crate::asr::{AsrEngineManager, StreamingSession};
use crate::ble::{BleCommand, BleEvent, BleWorker, DiscoveredDevice, SessionStateMachine};
use crate::config::{get_data_dir, scene_label, ConfigStore, HotwordItem};
use crate::history::{HistoryRecord, HistoryStore};
use crate::mic::LocalMicRecorder;
use crate::optimizer::{has_sentence_punctuation, optimize_text, strip_vocal_hesitations, test_llm_connection};
use crate::win32;
use serde::Serialize;
use serde_json::{json, Map, Value};
use std::collections::VecDeque;
use std::sync::{Arc, Mutex};
use std::time::{SystemTime, UNIX_EPOCH};
use tokio::sync::{broadcast, mpsc};

#[derive(Debug, Clone, Serialize)]
pub struct BatteryState {
    pub soc: i32,
    pub mv: i32,
    pub charging: bool,
    pub usb: bool,
    #[serde(rename = "updatedAt")]
    pub updated_at: f64,
}

/// Host-side sanity guard preventing old firmware from sticking on "charging: true" without USB.
pub struct BatterySanityGuard {
    initialized: bool,
    prev_usb: bool,
    prev_mv: i32,
    prev_soc: i32,
    charging: bool,
    flat_streak: i32,
}

impl BatterySanityGuard {
    pub fn new() -> Self {
        Self {
            initialized: false,
            prev_usb: false,
            prev_mv: -1,
            prev_soc: -1,
            charging: false,
            flat_streak: 0,
        }
    }

    pub fn filter(&mut self, soc: i32, mv: i32, fw_charging: bool, usb: bool) -> bool {
        let valid_mv = (2500..=4900).contains(&mv);
        let valid_soc = (0..=100).contains(&soc);

        if usb {
            self.initialized = true;
            self.prev_usb = true;
            if valid_mv { self.prev_mv = mv; }
            if valid_soc { self.prev_soc = soc; }
            self.flat_streak = 0;
            self.charging = true;
            return true;
        }
        if self.prev_usb && !usb {
            self.prev_usb = false;
            self.flat_streak = 0;
            self.charging = false;
            if valid_mv { self.prev_mv = mv; }
            if valid_soc { self.prev_soc = soc; }
            return false;
        }
        if !self.initialized {
            self.initialized = true;
            self.prev_usb = false;
            if valid_mv { self.prev_mv = mv; }
            if valid_soc { self.prev_soc = soc; }
            // Without USB, only treat extreme boost (>=4250mV) as charging at first poll.
            self.charging = valid_mv && mv >= 4250;
            return self.charging;
        }

        let delta_mv = if valid_mv && self.prev_mv > 0 { mv - self.prev_mv } else { 0 };
        let delta_soc = if valid_soc && self.prev_soc >= 0 { soc - self.prev_soc } else { 0 };

        if delta_mv <= 2 {
            self.flat_streak += 1;
        } else {
            self.flat_streak = 0;
        }

        if !self.charging {
            if delta_mv >= 65 || delta_soc >= 2 || (valid_mv && mv >= 4250) {
                self.charging = true;
                self.flat_streak = 0;
            }
        } else if delta_mv <= -15 || delta_soc < 0 || (!fw_charging) || (self.flat_streak >= 2 && (!valid_soc || soc < 100)) {
            self.charging = false;
        }

        if valid_mv { self.prev_mv = mv; }
        if valid_soc { self.prev_soc = soc; }
        self.charging
    }
}

#[derive(Debug, Clone, Serialize)]
pub struct LogEntry {
    pub ts: f64,
    pub level: String,
    pub message: String,
}

struct RuntimeState {
    status: String,
    device_id: Option<String>,
    device_name: Option<String>,
    firmware: String,
    last_error: String,
    battery: Option<BatteryState>,
    battery_guard: BatterySanityGuard,
    discovered: Vec<DiscoveredDevice>,
    is_recording: bool,
    is_processing: bool,
    live_partial: String,
    active_scene: String,
    active_scene_app: String,
    asr_loading: bool,
    simulator_mode: bool,
    logs: VecDeque<LogEntry>,
}

pub struct AppState {
    pub config: ConfigStore,
    pub history: HistoryStore,
    pub asr: Arc<AsrEngineManager>,
    pub mic: LocalMicRecorder,
    pub events: broadcast::Sender<Value>,
    ble: BleWorker,
    session: Arc<Mutex<SessionStateMachine>>,
    stream_session: Arc<Mutex<Option<StreamingSession>>>,
    runtime: Mutex<RuntimeState>,
}

fn now_sec() -> f64 {
    SystemTime::now()
        .duration_since(UNIX_EPOCH)
        .map(|d| d.as_secs_f64())
        .unwrap_or(0.0)
}

impl AppState {
    pub fn new() -> Arc<Self> {
        let config = ConfigStore::load_default();
        let initial_scene = config.get().expression_field.active_scene;
        let history = HistoryStore::load_default();
        let asr = Arc::new(AsrEngineManager::new());
        let (events, _) = broadcast::channel(256);
        let (ev_tx, mut ev_rx) = mpsc::unbounded_channel::<BleEvent>();
        let session = Arc::new(Mutex::new(SessionStateMachine::new()));
        let ble = BleWorker::spawn(ev_tx.clone(), Arc::clone(&session));

        let app = Arc::new(Self {
            config,
            history,
            asr,
            mic: LocalMicRecorder::new(),
            events,
            ble,
            session,
            stream_session: Arc::new(Mutex::new(None)),
            runtime: Mutex::new(RuntimeState {
                status: "disconnected".into(),
                device_id: None,
                device_name: None,
                firmware: String::new(),
                last_error: String::new(),
                battery: None,
                battery_guard: BatterySanityGuard::new(),
                discovered: Vec::new(),
                is_recording: false,
                is_processing: false,
                live_partial: String::new(),
                active_scene: initial_scene,
                active_scene_app: String::new(),
                asr_loading: false,
                simulator_mode: false,
                logs: VecDeque::with_capacity(80),
            }),
        });

        let app_ev = Arc::clone(&app);
        tokio::spawn(async move {
            while let Some(ev) = ev_rx.recv().await {
                app_ev.handle_ble_event(ev).await;
            }
        });

        // Background auto-reconnect loop for the remembered device (every 6s when disconnected)
        let app_reconn = Arc::clone(&app);
        tokio::spawn(async move {
            let mut interval = tokio::time::interval(std::time::Duration::from_secs(6));
            interval.set_missed_tick_behavior(tokio::time::MissedTickBehavior::Skip);
            let mut announced_target: Option<String> = None;
            loop {
                interval.tick().await;
                let cfg = app_reconn.config.get();
                let Some(dev_id) = cfg.preferred_device_id.clone() else {
                    announced_target = None;
                    continue;
                };
                if !cfg.auto_reconnect {
                    continue;
                }
                let should_connect = {
                    let rt = app_reconn.runtime.lock().unwrap();
                    if rt.status == "connected" || rt.status == "ready" {
                        announced_target = None;
                        false
                    } else {
                        !rt.simulator_mode && rt.status == "disconnected"
                    }
                };
                if !should_connect {
                    continue;
                }
                if announced_target.as_deref() != Some(dev_id.as_str()) {
                    announced_target = Some(dev_id.clone());
                    app_reconn.log(
                        "info",
                        &format!(
                            "正在后台自动重连已记住的设备：{}",
                            cfg.preferred_device_name.as_deref().unwrap_or(&dev_id)
                        ),
                    );
                }
                let _ = app_reconn.ble.cmd_tx.send(BleCommand::Connect {
                    device_id: dev_id,
                    device_name: cfg.preferred_device_name.clone(),
                });
            }
        });

        // Background CPU model warmup (Streaming preview + SenseVoiceSmall + fallback punct)
        let app_warm = Arc::clone(&app);
        std::thread::Builder::new()
            .name("asr-warmup".into())
            .spawn(move || app_warm.warmup_all())
            .ok();

        app
    }

    fn warmup_all(&self) {
        let cfg = self.config.get();
        self.runtime.lock().unwrap().asr_loading = true;
        self.emit_state();

        self.log("info", "正在后台预加载轻量 CPU 实时预览模型 (Zipformer)…");
        match self.asr.warmup_streaming(&cfg.streaming_model_dir, cfg.sherpa_num_threads) {
            Ok(()) => self.log("info", "本地实时预览模型已就绪 (sherpa-streaming)"),
            Err(e) => self.log("warn", &format!("流式预览模型加载跳过：{e}")),
        }

        if cfg.enable_offline_refine {
            match self.asr.warmup_sensevoice(&cfg.sherpa_model_dir, cfg.sherpa_num_threads) {
                Ok(()) => self.log("info", "高精度终稿引擎 SenseVoiceSmall 已就绪（结束后全局重识别）"),
                Err(e) => self.log("warn", &format!("高精度终稿引擎加载跳过：{e}")),
            }
        }

        match self.asr.warmup_punct(&cfg.punctuation_model_dir) {
            Ok(()) => self.log("info", "辅助 CPU 标点恢复模型已就绪"),
            Err(e) => self.log("warn", &format!("标点模型加载跳过：{e}")),
        }

        self.runtime.lock().unwrap().asr_loading = false;
        self.emit_state();
    }

    pub fn log(&self, level: &str, message: &str) {
        let entry = LogEntry {
            ts: now_sec(),
            level: level.to_string(),
            message: message.to_string(),
        };
        {
            let mut rt = self.runtime.lock().unwrap();
            if rt.logs.len() >= 80 {
                rt.logs.pop_front();
            }
            rt.logs.push_back(entry.clone());
        }
        let _ = self.events.send(json!({ "type": "log", "data": entry, "ts": entry.ts }));
    }

    fn publish(&self, event_type: &str, data: Value) {
        let _ = self.events.send(json!({ "type": event_type, "data": data, "ts": now_sec() }));
    }

    pub fn state_snapshot(&self) -> Value {
        let cfg = self.config.get();
        let rt = self.runtime.lock().unwrap();
        let logs: Vec<LogEntry> = rt.logs.iter().rev().take(25).cloned().collect::<Vec<_>>().into_iter().rev().collect();
        let asr_caps = self.asr.capabilities(&cfg.streaming_model_dir, &cfg.sherpa_model_dir, &cfg.punctuation_model_dir);
        json!({
            "status": rt.status,
            "deviceId": rt.device_id,
            "deviceName": rt.device_name,
            "firmware": rt.firmware,
            "battery": rt.battery,
            "lastError": rt.last_error,
            "discoveredDevices": rt.discovered,
            "isRecording": rt.is_recording,
            "isProcessing": rt.is_processing,
            "livePartial": rt.live_partial,
            "activeScene": rt.active_scene,
            "activeSceneLabel": scene_label(&rt.active_scene),
            "activeSceneApp": rt.active_scene_app,
            "asrLoading": rt.asr_loading,
            "simulatorMode": rt.simulator_mode,
            "bleAvailable": true,
            "micAvailable": self.mic.is_available(),
            "micRecording": self.mic.is_recording(),
            "dataDir": get_data_dir().to_string_lossy(),
            "asr": asr_caps,
            "presets": [],
            "config": cfg.to_public_json(),
            "logs": logs,
        })
    }

    pub fn emit_state(&self) {
        self.publish("state", self.state_snapshot());
    }

    fn set_live_partial(&self, text: &str, active: bool) {
        let scene = {
            let mut rt = self.runtime.lock().unwrap();
            rt.live_partial = text.to_string();
            rt.active_scene.clone()
        };
        self.publish(
            "partial",
            json!({
                "text": text,
                "active": active,
                "scene": scene,
                "sceneLabel": scene_label(&scene),
            }),
        );
    }

    fn start_stream_and_detect_scene(&self) {
        let cfg = self.config.get();
        let (scene, app_name) = if cfg.expression_field.enabled {
            win32::detect_active_scene(&cfg.expression_field.active_scene)
        } else {
            (cfg.expression_field.active_scene.clone(), String::new())
        };
        {
            let mut rt = self.runtime.lock().unwrap();
            rt.active_scene = scene;
            rt.active_scene_app = app_name;
        }
        *self.stream_session.lock().unwrap() = self.asr.start_streaming_session();
        self.set_live_partial("", true);
    }

    async fn handle_ble_event(self: &Arc<Self>, ev: BleEvent) {
        match ev {
            BleEvent::Status { status, device_id, device_name, error } => {
                {
                    let mut rt = self.runtime.lock().unwrap();
                    rt.status = status.clone();
                    rt.device_id = device_id;
                    rt.device_name = device_name;
                    rt.last_error = error;
                    if status == "disconnected" {
                        rt.firmware.clear();
                        rt.is_processing = false;
                        rt.battery = None;
                        rt.battery_guard = BatterySanityGuard::new();
                    }
                }
                self.emit_state();
            }
            BleEvent::Ready { fw } => {
                {
                    let mut rt = self.runtime.lock().unwrap();
                    rt.status = "ready".into();
                    rt.firmware = fw;
                }
                self.emit_state();
            }
            BleEvent::Discovered(devs) => {
                self.runtime.lock().unwrap().discovered = devs;
                self.emit_state();
            }
            BleEvent::Recording(rec) => {
                self.runtime.lock().unwrap().is_recording = rec;
                self.emit_state();
            }
            BleEvent::StreamStart => {
                self.start_stream_and_detect_scene();
            }
            BleEvent::AudioChunk(pcm) => {
                let partial = {
                    let mut g = self.stream_session.lock().unwrap();
                    g.as_mut().and_then(|s| s.feed(&pcm))
                };
                if let Some(p) = partial {
                    // Strictly raw preview only during speech; no mid-stream cleaning or polishing.
                    self.set_live_partial(&p, true);
                }
            }
            BleEvent::StreamCancel => {
                self.stream_session.lock().unwrap().take();
                self.set_live_partial("", false);
            }
            BleEvent::Battery { soc, mv, charging, usb } => {
                {
                    let mut rt = self.runtime.lock().unwrap();
                    let filtered_charging = rt.battery_guard.filter(soc, mv, charging, usb);
                    rt.battery = Some(BatteryState {
                        soc,
                        mv,
                        charging: filtered_charging,
                        usb,
                        updated_at: now_sec(),
                    });
                }
                self.emit_state();
            }
            BleEvent::ButtonAction(act) => {
                if act == "session_cancel" {
                    self.runtime.lock().unwrap().is_processing = false;
                    self.log("info", "已通过设备 OK 键取消当前语音请求");
                    self.emit_state();
                } else if self.config.get().auto_paste {
                    let ok = tokio::task::spawn_blocking(move || win32::perform_action(&act))
                        .await
                        .unwrap_or(false);
                    self.log("info", &format!("已执行硬件按键动作{}", if ok { "" } else { "（失败）" }));
                }
            }
            BleEvent::Log { level, message } => self.log(&level, &message),
            BleEvent::SessionComplete { session_id, pcm, duration_ms } => {
                let app = Arc::clone(self);
                tokio::spawn(async move {
                    app.finalize_utterance("ble", pcm, duration_ms, Some(session_id)).await;
                });
            }
        }
    }

    pub async fn finalize_utterance(
        &self,
        source: &str,
        pcm: Vec<u8>,
        duration_ms: u64,
        ble_session_id: Option<u32>,
    ) -> Option<HistoryRecord> {
        self.runtime.lock().unwrap().is_processing = true;
        self.emit_state();

        let cfg = self.config.get();
        let streaming_sess = self.stream_session.lock().unwrap().take();
        let asr = Arc::clone(&self.asr);
        let enable_refine = cfg.enable_offline_refine;
        let pcm_len = pcm.len();

        let asr_res = tokio::task::spawn_blocking(move || {
            let stream_res = streaming_sess.map(|s| s.finish());
            if enable_refine && pcm_len >= 6400 {
                if let Some(sv) = asr.transcribe_sensevoice(&pcm) {
                    if !sv.text.trim().is_empty() {
                        return Some(sv);
                    }
                }
            }
            stream_res
        })
        .await
        .ok()
        .flatten();

        let finish_ble = |ok: bool, err: Option<&str>| {
            if let Some(sid) = ble_session_id {
                let reply = self.session.lock().unwrap().mark_processing_done(sid, ok, err);
                let _ = self.ble.cmd_tx.send(BleCommand::SendControl(reply));
            }
        };

        let Some(res) = asr_res else {
            self.set_live_partial("", false);
            self.runtime.lock().unwrap().is_processing = false;
            self.emit_state();
            finish_ble(true, None);
            return None;
        };
        let raw_text = res.text.trim().to_string();
        if raw_text.is_empty() {
            self.log("info", "未识别到有效语音内容");
            self.set_live_partial("", false);
            self.runtime.lock().unwrap().is_processing = false;
            self.emit_state();
            finish_ble(true, None);
            return None;
        }

        // Only run fallback CT-Transformer punctuator when text lacks sentence punctuation.
        let (puncted, punct_ms) = if has_sentence_punctuation(&raw_text) {
            (raw_text.clone(), 0u64)
        } else {
            let inp = if cfg.enable_rule_clean { strip_vocal_hesitations(&raw_text) } else { raw_text.clone() };
            let asr_p = Arc::clone(&self.asr);
            tokio::task::spawn_blocking(move || asr_p.add_punctuation(&inp))
                .await
                .unwrap_or_else(|_| (raw_text.clone(), 0))
        };

        let scene_id = self.runtime.lock().unwrap().active_scene.clone();
        let sc_label = scene_label(&scene_id).to_string();
        let opt = optimize_text(&puncted, &cfg, Some(&scene_id), None).await;
        if !opt.llm_error.is_empty() {
            self.log("warn", &format!("LLM 润色降级：{}", opt.llm_error));
        }

        let rec = self.history.add(
            source,
            &res.engine,
            &opt.preset,
            &raw_text,
            &opt.rule_text,
            &opt.final_text,
            opt.llm_used,
            res.duration_ms.max(duration_ms),
            res.asr_ms,
            punct_ms + opt.opt_ms,
            Some(scene_id.clone()),
            Some(sc_label.clone()),
        );
        self.publish("history", serde_json::to_value(&rec).unwrap_or(Value::Null));

        let pasted = if cfg.auto_paste && !opt.final_text.is_empty() {
            let txt = opt.final_text.clone();
            let restore = cfg.restore_clipboard;
            tokio::task::spawn_blocking(move || win32::paste_text(&txt, restore))
                .await
                .unwrap_or(false)
        } else {
            false
        };

        self.publish(
            "capsule_done",
            json!({
                "text": opt.final_text,
                "pasted": pasted,
                "scene": scene_id,
                "sceneLabel": sc_label,
            }),
        );
        self.log(
            "info",
            &format!(
                "转写完成（{}ms ASR / {}ms 标点 / {}ms 优化，{}·{}）：{}",
                rec.asr_ms,
                punct_ms,
                opt.opt_ms,
                if pasted { "已输入" } else { "未自动上屏" },
                sc_label,
                rec.final_text.chars().take(48).collect::<String>()
            ),
        );

        finish_ble(true, None);
        self.set_live_partial("", false);
        self.runtime.lock().unwrap().is_processing = false;
        self.emit_state();
        Some(rec)
    }

    pub async fn scan_devices(&self, timeout: f64) -> Vec<DiscoveredDevice> {
        let (tx, rx) = tokio::sync::oneshot::channel();
        let _ = self.ble.cmd_tx.send(BleCommand::Scan { timeout_sec: timeout, reply: tx });
        rx.await.unwrap_or_default()
    }

    pub fn connect_device(&self, device_id: String, device_name: Option<String>) {
        let name = device_name.clone().unwrap_or_else(|| "Passport Voice".into());
        let mut patch = Map::new();
        patch.insert("preferred_device_id".into(), Value::String(device_id.clone()));
        patch.insert("preferred_device_name".into(), Value::String(name.clone()));
        self.config.update_patch(&patch);
        let _ = self.ble.cmd_tx.send(BleCommand::Connect { device_id, device_name: Some(name) });
        self.emit_state();
    }

    pub fn forget_device(&self) {
        let mut patch = Map::new();
        patch.insert("preferred_device_id".into(), Value::Null);
        patch.insert("preferred_device_name".into(), Value::Null);
        self.config.update_patch(&patch);
        let _ = self.ble.cmd_tx.send(BleCommand::Disconnect);
        self.log("info", "已忘记并断开首选设备");
        self.emit_state();
    }

    pub fn update_config(&self, patch: &Map<String, Value>) -> Value {
        let old = self.config.get();
        let next = self.config.update_patch(patch);
        if next.expression_field.active_scene != old.expression_field.active_scene {
            self.runtime.lock().unwrap().active_scene = next.expression_field.active_scene.clone();
        }
        self.emit_state();
        next.to_public_json()
    }

    pub fn set_hotwords(&self, items: Vec<HotwordItem>) -> Vec<HotwordItem> {
        let mut patch = Map::new();
        patch.insert("hotwords".into(), serde_json::to_value(&items).unwrap_or(json!([])));
        self.config.update_patch(&patch).hotwords
    }

    pub fn start_local_mic(self: &Arc<Self>) -> Result<(), String> {
        self.start_stream_and_detect_scene();
        let app_c = Arc::clone(self);
        self.mic.start(move |chunk| {
            let partial = {
                let mut g = app_c.stream_session.lock().unwrap();
                g.as_mut().and_then(|s| s.feed(&chunk))
            };
            if let Some(p) = partial {
                app_c.set_live_partial(&p, true);
            }
        })?;
        self.runtime.lock().unwrap().is_recording = true;
        self.log("info", "开始本机麦克风实时录音…");
        self.emit_state();
        Ok(())
    }

    pub async fn stop_local_mic(&self) -> Value {
        let (pcm, dur) = self.mic.stop();
        self.runtime.lock().unwrap().is_recording = false;
        self.emit_state();
        let rec = self.finalize_utterance("mic", pcm, dur, None).await;
        json!({ "ok": rec.is_some(), "durationMs": dur, "record": rec })
    }

    pub fn preview_capsule(&self) {
        let scene = self.runtime.lock().unwrap().active_scene.clone();
        self.publish("capsule_preview", json!({ "scene": scene, "sceneLabel": scene_label(&scene) }));
    }

    pub async fn inject_history(&self, id: u64) -> bool {
        let Some(rec) = self.history.get(id) else { return false; };
        let restore = self.config.get().restore_clipboard;
        let txt = rec.final_text;
        let ok = tokio::task::spawn_blocking(move || win32::paste_text(&txt, restore))
            .await
            .unwrap_or(false);
        self.log("info", &format!("已重新上屏历史记录 #{id}"));
        ok
    }

    pub async fn test_llm(&self, base_url: &str, model: &str, api_key: &str) -> Value {
        test_llm_connection(base_url, model, api_key).await
    }

    pub fn update_capsule_pos(&self, x: i32, y: i32) {
        let mut patch = Map::new();
        patch.insert("capsule_pos".into(), json!([x, y]));
        self.config.update_patch(&patch);
    }

    pub fn toggle_simulator(&self, enabled: bool) {
        self.runtime.lock().unwrap().simulator_mode = enabled;
        self.emit_state();
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_battery_sanity_guard() {
        let mut g = BatterySanityGuard::new();
        // Resting 96% at 4115mV without USB must NOT report charging.
        assert!(!g.filter(96, 4115, true, false));
        // USB attach immediately reports charging.
        assert!(g.filter(96, 4120, true, true));
        // USB detach immediately clears charging even if firmware still claims charging=true.
        assert!(!g.filter(96, 4118, true, false));
        // Tiny IR rebound stays false.
        assert!(!g.filter(96, 4135, true, false));
        // Flat reading stays false.
        assert!(!g.filter(96, 4135, true, false));
    }
}
