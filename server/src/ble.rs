//! btleplug BLE V1 transport + PTT session state machine (fragment reassembly, loss concealment,
//! tail wait, stall timeout, button events, and battery telemetry).

use crate::protocol::{
    decode_ima_adpcm_frame_bytes, encode_host_ready, encode_host_state, parse_audio_fragment,
    parse_control_message, silence_frame_pcm, AudioFrameAssembler, ControlMessage,
    AUDIO_STALL_TIMEOUT_MS, AUDIO_UUID, CONTROL_UUID, EMPTY_FINAL_SEQUENCE, FRAME_PCM_BYTES,
    MAX_AUDIO_SEQUENCES_PER_SESSION, MAX_MISSING_AUDIO_FRAMES, SERVICE_UUID, TAIL_WAIT_MS,
};
use btleplug::api::{
    Central, Manager as _, Peripheral as _, ScanFilter, WriteType,
};
use btleplug::platform::{Adapter, Manager, Peripheral};
use futures_util::StreamExt;
use serde::Serialize;
use std::collections::HashMap;
use std::sync::{Arc, Mutex};
use std::time::{Duration, Instant};
use tokio::sync::mpsc;

#[derive(Debug, Clone, Serialize)]
pub struct DiscoveredDevice {
    #[serde(rename = "deviceId")]
    pub device_id: String,
    #[serde(rename = "deviceName")]
    pub device_name: String,
    pub rssi: i16,
    #[serde(rename = "isSimulated")]
    pub is_simulated: bool,
}

pub enum BleEvent {
    Status { status: String, device_id: Option<String>, device_name: Option<String>, error: String },
    Ready { fw: String },
    Discovered(Vec<DiscoveredDevice>),
    Recording(bool),
    StreamStart,
    AudioChunk(Vec<u8>),
    StreamCancel,
    SessionComplete { session_id: u32, pcm: Vec<u8>, duration_ms: u64 },
    ButtonAction(String),
    Battery { soc: i32, mv: i32, charging: bool, usb: bool },
    Log { level: String, message: String },
}

struct ActiveSession {
    session_id: u32,
    frames: HashMap<u32, Vec<u8>>,
    final_sequence: Option<u32>,
    ptt_up_received: bool,
    max_seq_seen: i64,
    next_stream_seq: u32,
    last_audio_at: Instant,
}

pub struct SessionStateMachine {
    assembler: AudioFrameAssembler,
    active: Option<ActiveSession>,
    processing_sid: Option<u32>,
    handshake_ok: bool,
}

impl SessionStateMachine {
    pub fn new() -> Self {
        Self {
            assembler: AudioFrameAssembler::new(),
            active: None,
            processing_sid: None,
            handshake_ok: false,
        }
    }

    pub fn handle_disconnect(&mut self, ev_tx: &mpsc::UnboundedSender<BleEvent>) {
        self.handshake_ok = false;
        self.processing_sid = None;
        self.assembler.reset();
        if self.active.take().is_some() {
            let _ = ev_tx.send(BleEvent::StreamCancel);
            let _ = ev_tx.send(BleEvent::Recording(false));
        }
    }

    pub fn mark_processing_done(&mut self, sid: u32, ok: bool, err: Option<&str>) -> Vec<u8> {
        if self.processing_sid == Some(sid) {
            self.processing_sid = None;
        }
        if ok {
            encode_host_state("success", None)
        } else {
            encode_host_state("error", Some(err.unwrap_or("asr_error")))
        }
    }

    pub fn handle_control(
        &mut self,
        data: &[u8],
        ev_tx: &mpsc::UnboundedSender<BleEvent>,
    ) -> Option<Vec<u8>> {
        let msg = match parse_control_message(data) {
            Ok(m) => m,
            Err(e) => {
                let _ = ev_tx.send(BleEvent::Log {
                    level: "warn".into(),
                    message: format!("忽略非法控制消息：{e}"),
                });
                return None;
            }
        };
        match msg {
            ControlMessage::Hello { fw } => {
                self.handshake_ok = true;
                let _ = ev_tx.send(BleEvent::Ready { fw: fw.clone() });
                let _ = ev_tx.send(BleEvent::Log {
                    level: "info".into(),
                    message: format!("BLE V1 握手成功（固件版本 {fw}），已发送 host_ready"),
                });
                Some(encode_host_ready())
            }
            ControlMessage::PttDown { session_id } => {
                if !self.handshake_ok {
                    return None;
                }
                if self.processing_sid.is_some() {
                    return Some(encode_host_state("error", Some("busy")));
                }
                self.assembler.reset();
                self.active = Some(ActiveSession {
                    session_id,
                    frames: HashMap::new(),
                    final_sequence: None,
                    ptt_up_received: false,
                    max_seq_seen: -1,
                    next_stream_seq: 0,
                    last_audio_at: Instant::now(),
                });
                let _ = ev_tx.send(BleEvent::StreamStart);
                let _ = ev_tx.send(BleEvent::Recording(true));
                let _ = ev_tx.send(BleEvent::Log {
                    level: "info".into(),
                    message: format!("开始录音会话 {session_id}"),
                });
                None
            }
            ControlMessage::PttUp { session_id, final_sequence } => {
                let Some(sess) = self.active.as_mut() else { return None; };
                if sess.session_id != session_id {
                    return None;
                }
                if final_sequence == EMPTY_FINAL_SEQUENCE {
                    self.active = None;
                    self.assembler.reset();
                    let _ = ev_tx.send(BleEvent::StreamCancel);
                    let _ = ev_tx.send(BleEvent::Recording(false));
                    return Some(encode_host_state("ready", None));
                }
                if final_sequence > MAX_AUDIO_SEQUENCES_PER_SESSION {
                    self.active = None;
                    self.assembler.reset();
                    let _ = ev_tx.send(BleEvent::StreamCancel);
                    let _ = ev_tx.send(BleEvent::Recording(false));
                    return Some(encode_host_state("error", Some("invalid_final_seq")));
                }
                sess.ptt_up_received = true;
                sess.final_sequence = Some(final_sequence);
                if has_all_frames(sess) {
                    if let Some(reply) = self.pop_and_dispatch(ev_tx) {
                        return Some(reply);
                    }
                }
                None
            }
            ControlMessage::ButtonEvent { button, event } => {
                if button == "down" && event == "click" {
                    let _ = ev_tx.send(BleEvent::ButtonAction("send_enter".into()));
                    return None;
                }
                if button == "ok" && (event == "click" || event == "long") {
                    if self.active.take().is_some() {
                        self.assembler.reset();
                        let _ = ev_tx.send(BleEvent::StreamCancel);
                        let _ = ev_tx.send(BleEvent::Recording(false));
                        let _ = ev_tx.send(BleEvent::ButtonAction("session_cancel".into()));
                        return Some(encode_host_state("error", Some("cancelled")));
                    }
                    if self.processing_sid.take().is_some() {
                        let _ = ev_tx.send(BleEvent::StreamCancel);
                        let _ = ev_tx.send(BleEvent::ButtonAction("session_cancel".into()));
                        return Some(encode_host_state("ready", None));
                    }
                    let act = if event == "click" { "delete_char" } else { "clear_input" };
                    let _ = ev_tx.send(BleEvent::ButtonAction(act.into()));
                }
                None
            }
            ControlMessage::Battery { soc, mv, charging, usb } => {
                let _ = ev_tx.send(BleEvent::Battery { soc, mv, charging, usb });
                None
            }
            ControlMessage::DeviceError { session_id, message } => {
                if self.active.as_ref().map(|s| s.session_id) == Some(session_id) {
                    self.active = None;
                    self.assembler.reset();
                    let _ = ev_tx.send(BleEvent::StreamCancel);
                    let _ = ev_tx.send(BleEvent::Recording(false));
                    let _ = ev_tx.send(BleEvent::Log {
                        level: "warn".into(),
                        message: format!("设备报错：{message}"),
                    });
                }
                None
            }
        }
    }

    pub fn handle_audio(&mut self, data: &[u8], ev_tx: &mpsc::UnboundedSender<BleEvent>) -> Option<Vec<u8>> {
        let frag = parse_audio_fragment(data).ok()?;
        let frame = {
            let sess = self.active.as_ref()?;
            if frag.session_id != sess.session_id {
                return None;
            }
            self.assembler.push(frag)?
        };
        if frame.sequence >= MAX_AUDIO_SEQUENCES_PER_SESSION {
            self.active = None;
            self.assembler.reset();
            let _ = ev_tx.send(BleEvent::StreamCancel);
            let _ = ev_tx.send(BleEvent::Recording(false));
            return Some(encode_host_state("error", Some("session_too_long")));
        }
        let pcm = decode_ima_adpcm_frame_bytes(&frame.payload).ok()?;
        let mut chunks = Vec::new();
        let should_finalize = {
            let sess = self.active.as_mut()?;
            sess.frames.insert(frame.sequence, pcm);
            sess.last_audio_at = Instant::now();
            if (frame.sequence as i64) > sess.max_seq_seen {
                sess.max_seq_seen = frame.sequence as i64;
            }
            while let Some(f) = sess.frames.get(&sess.next_stream_seq) {
                chunks.push(f.clone());
                sess.next_stream_seq += 1;
            }
            while sess.max_seq_seen - (sess.next_stream_seq as i64) >= 4 {
                chunks.push(sess.frames.get(&sess.next_stream_seq).cloned().unwrap_or_else(silence_frame_pcm));
                sess.next_stream_seq += 1;
            }
            sess.ptt_up_received && has_all_frames(sess)
        };
        for c in chunks {
            let _ = ev_tx.send(BleEvent::AudioChunk(c));
        }
        if should_finalize {
            return self.pop_and_dispatch(ev_tx);
        }
        None
    }

    pub fn tick_timeouts(&mut self, ev_tx: &mpsc::UnboundedSender<BleEvent>) -> Option<Vec<u8>> {
        let should_tail_fin = self.active.as_ref().map(|s| {
            s.ptt_up_received && s.last_audio_at.elapsed() >= Duration::from_millis(TAIL_WAIT_MS)
        }).unwrap_or(false);
        if should_tail_fin {
            return self.pop_and_dispatch(ev_tx);
        }
        let stalled = self.active.as_ref().map(|s| {
            !s.ptt_up_received && s.last_audio_at.elapsed() >= Duration::from_millis(AUDIO_STALL_TIMEOUT_MS)
        }).unwrap_or(false);
        if stalled {
            self.active = None;
            self.assembler.reset();
            let _ = ev_tx.send(BleEvent::StreamCancel);
            let _ = ev_tx.send(BleEvent::Recording(false));
            let _ = ev_tx.send(BleEvent::Log {
                level: "warn".into(),
                message: "超过 3s 未收到音频，已自动中止会话".into(),
            });
            return Some(encode_host_state("error", Some("audio_stall")));
        }
        None
    }

    fn pop_and_dispatch(&mut self, ev_tx: &mpsc::UnboundedSender<BleEvent>) -> Option<Vec<u8>> {
        let sess = self.active.take()?;
        self.assembler.reset();
        let expected = sess.final_sequence.unwrap_or((sess.max_seq_seen + 1).max(0) as u32);
        let expected = expected.min(MAX_AUDIO_SEQUENCES_PER_SESSION);
        if expected == 0 {
            let _ = ev_tx.send(BleEvent::Recording(false));
            return Some(encode_host_state("ready", None));
        }
        let mut missing = 0usize;
        let silence = silence_frame_pcm();
        let mut pcm = Vec::with_capacity(expected as usize * FRAME_PCM_BYTES);
        for seq in 0..expected {
            if let Some(f) = sess.frames.get(&seq) {
                pcm.extend_from_slice(f);
            } else {
                missing += 1;
                if missing > MAX_MISSING_AUDIO_FRAMES {
                    let _ = ev_tx.send(BleEvent::Recording(false));
                    return Some(encode_host_state("error", Some("packet_loss")));
                }
                pcm.extend_from_slice(&silence);
            }
        }
        let duration_ms = expected as u64 * 20;
        self.processing_sid = Some(sess.session_id);
        let _ = ev_tx.send(BleEvent::Recording(false));
        let _ = ev_tx.send(BleEvent::Log {
            level: "info".into(),
            message: if missing > 0 {
                format!("会话 {} 结束（时长 {}ms，已补齐 {} 帧）", sess.session_id, duration_ms, missing)
            } else {
                format!("会话 {} 结束（时长 {}ms，无丢包）", sess.session_id, duration_ms)
            },
        });
        let _ = ev_tx.send(BleEvent::SessionComplete {
            session_id: sess.session_id,
            pcm,
            duration_ms,
        });
        Some(encode_host_state("processing", None))
    }
}

fn has_all_frames(sess: &ActiveSession) -> bool {
    let Some(final_seq) = sess.final_sequence else { return false; };
    if final_seq == 0 {
        return true;
    }
    if sess.frames.len() < final_seq as usize {
        return false;
    }
    (0..final_seq).all(|seq| sess.frames.contains_key(&seq))
}

pub enum BleCommand {
    Scan { timeout_sec: f64, reply: tokio::sync::oneshot::Sender<Vec<DiscoveredDevice>> },
    Connect { device_id: String, device_name: Option<String> },
    Disconnect,
    SendControl(Vec<u8>),
}

pub struct BleWorker {
    pub cmd_tx: mpsc::UnboundedSender<BleCommand>,
}

impl BleWorker {
    pub fn spawn(ev_tx: mpsc::UnboundedSender<BleEvent>, session: Arc<Mutex<SessionStateMachine>>) -> Self {
        let (cmd_tx, mut cmd_rx) = mpsc::unbounded_channel::<BleCommand>();
        tokio::spawn(async move {
            let manager = match Manager::new().await {
                Ok(m) => m,
                Err(e) => {
                    let _ = ev_tx.send(BleEvent::Log {
                        level: "error".into(),
                        message: format!("蓝牙适配器初始化失败：{e}"),
                    });
                    return;
                }
            };
            let adapter = match manager.adapters().await.ok().and_then(|mut a| a.drain(..).next()) {
                Some(a) => a,
                None => {
                    let _ = ev_tx.send(BleEvent::Log {
                        level: "warn".into(),
                        message: "未检测到本机蓝牙适配器".into(),
                    });
                    return;
                }
            };

            let mut current_periph: Option<Peripheral> = None;
            let mut ctrl_char = None;
            let mut notify_handle: Option<tokio::task::JoinHandle<()>> = None;
            let mut timeout_tick = tokio::time::interval(Duration::from_millis(250));

            loop {
                tokio::select! {
                    _ = timeout_tick.tick() => {
                        let reply = session.lock().unwrap().tick_timeouts(&ev_tx);
                        if let (Some(bytes), Some(p), Some(cc)) = (reply, current_periph.as_ref(), ctrl_char.as_ref()) {
                            let _ = p.write(cc, &bytes, WriteType::WithoutResponse).await;
                        }
                    }
                    maybe_cmd = cmd_rx.recv() => {
                        let Some(cmd) = maybe_cmd else { break; };
                        match cmd {
                            BleCommand::Scan { timeout_sec, reply } => {
                                let devices = scan_adapter(&adapter, timeout_sec, &ev_tx).await;
                                let _ = ev_tx.send(BleEvent::Discovered(devices.clone()));
                                let _ = reply.send(devices);
                            }
                            BleCommand::Disconnect => {
                                if let Some(h) = notify_handle.take() { h.abort(); }
                                if let Some(p) = current_periph.take() {
                                    let _ = p.disconnect().await;
                                }
                                ctrl_char = None;
                                session.lock().unwrap().handle_disconnect(&ev_tx);
                                let _ = ev_tx.send(BleEvent::Status {
                                    status: "disconnected".into(),
                                    device_id: None,
                                    device_name: None,
                                    error: String::new(),
                                });
                            }
                            BleCommand::SendControl(bytes) => {
                                if let (Some(p), Some(cc)) = (current_periph.as_ref(), ctrl_char.as_ref()) {
                                    if p.write(cc, &bytes, WriteType::WithoutResponse).await.is_err() {
                                        let _ = p.write(cc, &bytes, WriteType::WithResponse).await;
                                    }
                                }
                            }
                            BleCommand::Connect { device_id, device_name } => {
                                if let Some(h) = notify_handle.take() { h.abort(); }
                                if let Some(p) = current_periph.take() {
                                    let _ = p.disconnect().await;
                                }
                                ctrl_char = None;
                                session.lock().unwrap().handle_disconnect(&ev_tx);
                                let _ = ev_tx.send(BleEvent::Status {
                                    status: "connecting".into(),
                                    device_id: Some(device_id.clone()),
                                    device_name: device_name.clone(),
                                    error: String::new(),
                                });
                                match connect_target(&adapter, &device_id, device_name.as_deref(), &ev_tx, Arc::clone(&session)).await {
                                    Ok((periph, cc, name, jh)) => {
                                        let _ = ev_tx.send(BleEvent::Status {
                                            status: "connected".into(),
                                            device_id: Some(device_id.clone()),
                                            device_name: Some(name.clone()),
                                            error: String::new(),
                                        });
                                        let _ = ev_tx.send(BleEvent::Log {
                                            level: "info".into(),
                                            message: format!("BLE 已连接 {name} ({device_id})"),
                                        });
                                        current_periph = Some(periph);
                                        ctrl_char = Some(cc);
                                        notify_handle = Some(jh);
                                    }
                                    Err(err) => {
                                        let _ = ev_tx.send(BleEvent::Log {
                                            level: "warn".into(),
                                            message: format!("BLE 连接失败 ({device_id})：{err}"),
                                        });
                                        let _ = ev_tx.send(BleEvent::Status {
                                            status: "disconnected".into(),
                                            device_id: None,
                                            device_name: None,
                                            error: err,
                                        });
                                    }
                                }
                            }
                        }
                    }
                }
            }
        });
        Self { cmd_tx }
    }
}

fn norm_addr(s: &str) -> String {
    s.to_uppercase().replace([':', '-', '_'], "")
}

async fn scan_adapter(adapter: &Adapter, timeout_sec: f64, ev_tx: &mpsc::UnboundedSender<BleEvent>) -> Vec<DiscoveredDevice> {
    let filter = ScanFilter { services: vec![SERVICE_UUID] };
    let _ = adapter.start_scan(filter).await;
    tokio::time::sleep(Duration::from_secs_f64(timeout_sec.clamp(0.8, 12.0))).await;
    let _ = adapter.stop_scan().await;
    let peripherals = adapter.peripherals().await.unwrap_or_default();
    let mut found = Vec::new();
    for p in peripherals {
        if let Ok(Some(props)) = p.properties().await {
            let name = props.local_name.unwrap_or_default();
            let has_svc = props.services.contains(&SERVICE_UUID);
            let name_match = name.to_lowercase().contains("passport") || name.to_lowercase().contains("vokie");
            if has_svc || name_match {
                let addr = props.address.to_string();
                let id = if addr == "00:00:00:00:00:00" { p.id().to_string() } else { addr };
                found.push(DiscoveredDevice {
                    device_id: id,
                    device_name: if name.is_empty() { "Passport Voice".into() } else { name },
                    rssi: props.rssi.unwrap_or(-70),
                    is_simulated: false,
                });
            }
        }
    }
    found.sort_by(|a, b| b.rssi.cmp(&a.rssi));
    let _ = ev_tx.send(BleEvent::Log {
        level: "info".into(),
        message: format!("BLE 扫描完成，发现 {} 台兼容设备", found.len()),
    });
    found
}

async fn connect_target(
    adapter: &Adapter,
    target_id: &str,
    preferred_name: Option<&str>,
    ev_tx: &mpsc::UnboundedSender<BleEvent>,
    session: Arc<Mutex<SessionStateMachine>>,
) -> Result<(Peripheral, btleplug::api::Characteristic, String, tokio::task::JoinHandle<()>), String> {
    let want_norm = norm_addr(target_id);
    let mut target: Option<(Peripheral, String)> = None;

    for attempt in 0..2 {
        let peripherals = adapter.peripherals().await.unwrap_or_default();
        for p in peripherals {
            if let Ok(Some(props)) = p.properties().await {
                let addr = props.address.to_string();
                let name = props.local_name.unwrap_or_default();
                let id_match = norm_addr(&addr) == want_norm || p.id().to_string() == target_id;
                let fallback_match = attempt == 1
                    && props.services.contains(&SERVICE_UUID)
                    && preferred_name.map(|pn| name.eq_ignore_ascii_case(pn)).unwrap_or(false);
                if id_match || fallback_match {
                    let shown = if name.is_empty() { "Passport Voice".into() } else { name };
                    target = Some((p, shown));
                    break;
                }
            }
        }
        if target.is_some() {
            break;
        }
        if attempt == 0 {
            let _ = scan_adapter(adapter, 3.5, ev_tx).await;
        }
    }

    let (periph, name) = target.ok_or_else(|| format!("未扫描到设备 {target_id}"))?;
    periph.connect().await.map_err(|e| format!("连接失败：{e}"))?;
    periph.discover_services().await.map_err(|e| format!("服务发现失败：{e}"))?;

    let chars = periph.characteristics();
    let ctrl = chars.iter().find(|c| c.uuid == CONTROL_UUID).cloned()
        .ok_or("设备缺少 BLE V1 Control 特征")?;
    let audio = chars.iter().find(|c| c.uuid == AUDIO_UUID).cloned()
        .ok_or("设备缺少 BLE V1 Audio 特征")?;

    periph.subscribe(&ctrl).await.map_err(|e| format!("订阅 Control 失败：{e}"))?;
    periph.subscribe(&audio).await.map_err(|e| format!("订阅 Audio 失败：{e}"))?;

    let mut notifs = periph.notifications().await.map_err(|e| format!("监听通知失败：{e}"))?;
    let ev_clone = ev_tx.clone();
    let p_clone = periph.clone();
    let c_clone = ctrl.clone();
    let sess_clone = Arc::clone(&session);

    let jh = tokio::spawn(async move {
        while let Some(item) = notifs.next().await {
            let reply = if item.uuid == CONTROL_UUID {
                sess_clone.lock().unwrap().handle_control(&item.value, &ev_clone)
            } else if item.uuid == AUDIO_UUID {
                sess_clone.lock().unwrap().handle_audio(&item.value, &ev_clone)
            } else {
                None
            };
            if let Some(bytes) = reply {
                if p_clone.write(&c_clone, &bytes, WriteType::WithoutResponse).await.is_err() {
                    let _ = p_clone.write(&c_clone, &bytes, WriteType::WithResponse).await;
                }
            }
        }
        sess_clone.lock().unwrap().handle_disconnect(&ev_clone);
        let _ = ev_clone.send(BleEvent::Status {
            status: "disconnected".into(),
            device_id: None,
            device_name: None,
            error: String::new(),
        });
    });

    Ok((periph, ctrl, name, jh))
}
