//! AI Passport BLE V1 protocol constants, control JSON parsing, fragment reassembly, and IMA ADPCM decoding.

use serde_json::{json, Value};
use std::collections::HashMap;
use uuid::Uuid;

pub const SERVICE_UUID: Uuid = Uuid::from_u128(0x6e400001_b5a3_f393_e0a9_e50e24dcca9e);
pub const CONTROL_UUID: Uuid = Uuid::from_u128(0x6e400002_b5a3_f393_e0a9_e50e24dcca9e);
pub const AUDIO_UUID: Uuid = Uuid::from_u128(0x6e400003_b5a3_f393_e0a9_e50e24dcca9e);

pub const FRAME_SAMPLE_COUNT: usize = 320;
pub const FRAME_PCM_BYTES: usize = FRAME_SAMPLE_COUNT * 2;
pub const ADPCM_FRAME_BYTES: usize = 160;
pub const AUDIO_HEADER_BYTES: usize = 6;

pub const EMPTY_FINAL_SEQUENCE: u32 = 0xFFFF_FFFF;
pub const MAX_AUDIO_SEQUENCES_PER_SESSION: u32 = 15_000;
pub const MAX_MISSING_AUDIO_FRAMES: usize = 100;
pub const TAIL_WAIT_MS: u64 = 500;
pub const AUDIO_STALL_TIMEOUT_MS: u64 = 3_000;

const INDEX_TABLE: [i32; 16] = [-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8];
const STEP_TABLE: [i32; 89] = [
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45, 50, 55, 60, 66,
    73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209, 230, 253, 279, 307, 337, 371, 408, 449,
    494, 544, 598, 658, 724, 796, 876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272,
    2499, 2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845, 8630, 9493,
    10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350, 22385, 24623, 27086, 29794, 32767,
];

/// Decode a single 160-byte IMA ADPCM frame into 320 mono int16 PCM samples (640 bytes LE).
pub fn decode_ima_adpcm_frame_bytes(frame: &[u8]) -> Result<Vec<u8>, String> {
    if frame.len() != ADPCM_FRAME_BYTES {
        return Err(format!("invalid ADPCM frame length: {}", frame.len()));
    }
    let mut predictor = i16::from_le_bytes([frame[0], frame[1]]) as i32;
    let mut step_index = (frame[2] as i32).clamp(0, 88);
    let mut out = Vec::with_capacity(FRAME_PCM_BYTES);
    let mut written = 0usize;

    let mut push_sample = |s: i32| {
        let clamped = s.clamp(-32768, 32767) as i16;
        out.extend_from_slice(&clamped.to_le_bytes());
    };

    push_sample(predictor);
    written += 2;
    for &byte in &frame[4..] {
        for nibble in [byte & 0x0f, (byte >> 4) & 0x0f] {
            if written >= FRAME_PCM_BYTES {
                break;
            }
            let step = STEP_TABLE[step_index as usize];
            let mut diff = step >> 3;
            if nibble & 1 != 0 {
                diff += step >> 2;
            }
            if nibble & 2 != 0 {
                diff += step >> 1;
            }
            if nibble & 4 != 0 {
                diff += step;
            }
            if nibble & 8 != 0 {
                predictor -= diff;
            } else {
                predictor += diff;
            }
            predictor = predictor.clamp(-32768, 32767);
            step_index = (step_index + INDEX_TABLE[nibble as usize]).clamp(0, 88);
            push_sample(predictor);
            written += 2;
        }
    }
    while out.len() < FRAME_PCM_BYTES {
        out.extend_from_slice(&0i16.to_le_bytes());
    }
    Ok(out)
}

pub fn silence_frame_pcm() -> Vec<u8> {
    vec![0u8; FRAME_PCM_BYTES]
}

#[derive(Debug, Clone)]
pub enum ControlMessage {
    Hello {
        fw: String,
    },
    PttDown {
        session_id: u32,
    },
    PttUp {
        session_id: u32,
        final_sequence: u32,
    },
    ButtonEvent {
        button: String,
        event: String,
    },
    Battery {
        soc: i32,
        mv: i32,
        charging: bool,
        usb: bool,
    },
    DeviceError {
        session_id: u32,
        message: String,
    },
}

pub fn parse_control_message(data: &[u8]) -> Result<ControlMessage, String> {
    let val: Value = serde_json::from_slice(data).map_err(|e| format!("bad control json: {e}"))?;
    let ty = val.get("type").and_then(Value::as_str).unwrap_or("");
    match ty {
        "hello" => Ok(ControlMessage::Hello {
            fw: val.get("fw").and_then(Value::as_str).unwrap_or("").to_string(),
        }),
        "ptt_down" => Ok(ControlMessage::PttDown {
            session_id: val
                .get("sessionId")
                .and_then(Value::as_u64)
                .ok_or("missing sessionId")? as u32,
        }),
        "ptt_up" => Ok(ControlMessage::PttUp {
            session_id: val
                .get("sessionId")
                .and_then(Value::as_u64)
                .ok_or("missing sessionId")? as u32,
            final_sequence: val
                .get("finalSequence")
                .and_then(Value::as_u64)
                .ok_or("missing finalSequence")? as u32,
        }),
        "button_event" => Ok(ControlMessage::ButtonEvent {
            button: val.get("button").and_then(Value::as_str).unwrap_or("").to_string(),
            event: val.get("event").and_then(Value::as_str).unwrap_or("").to_string(),
        }),
        "battery" => Ok(ControlMessage::Battery {
            soc: val.get("soc").and_then(Value::as_i64).unwrap_or(-1) as i32,
            mv: val.get("mv").and_then(Value::as_i64).unwrap_or(-1) as i32,
            charging: val.get("charging").and_then(Value::as_bool).unwrap_or(false),
            usb: val.get("usb").and_then(Value::as_bool).unwrap_or(false),
        }),
        "device_error" => Ok(ControlMessage::DeviceError {
            session_id: val.get("sessionId").and_then(Value::as_u64).unwrap_or(0) as u32,
            message: val
                .get("message")
                .and_then(Value::as_str)
                .unwrap_or("device_error")
                .to_string(),
        }),
        other => Err(format!("unknown control type: {other}")),
    }
}

pub fn encode_host_ready() -> Vec<u8> {
    serde_json::to_vec(&json!({ "type": "host_ready", "v": 1 })).unwrap()
}

pub fn encode_host_state(state: &str, message: Option<&str>) -> Vec<u8> {
    if let Some(msg) = message {
        serde_json::to_vec(&json!({ "type": "host_state", "state": state, "message": msg })).unwrap()
    } else {
        serde_json::to_vec(&json!({ "type": "host_state", "state": state })).unwrap()
    }
}

#[derive(Debug, Clone)]
pub struct AudioFragment {
    pub session_id: u32,
    pub sequence: u32,
    pub frag_index: u8,
    pub frag_count: u8,
    pub payload: Vec<u8>,
}

pub fn parse_audio_fragment(data: &[u8]) -> Result<AudioFragment, String> {
    if data.len() < AUDIO_HEADER_BYTES {
        return Err("audio fragment too short".to_string());
    }
    let session_id = u16::from_le_bytes([data[0], data[1]]) as u32;
    let sequence = u16::from_le_bytes([data[2], data[3]]) as u32;
    let frag_index = data[4];
    let frag_count = data[5];
    if frag_count == 0 || frag_index >= frag_count {
        return Err("invalid fragment index/count".to_string());
    }
    Ok(AudioFragment {
        session_id,
        sequence,
        frag_index,
        frag_count,
        payload: data[AUDIO_HEADER_BYTES..].to_vec(),
    })
}

pub struct AssembledFrame {
    pub sequence: u32,
    pub payload: Vec<u8>,
}

struct PartialFrame {
    frag_count: u8,
    parts: HashMap<u8, Vec<u8>>,
}

pub struct AudioFrameAssembler {
    pending: HashMap<u32, PartialFrame>,
}

impl AudioFrameAssembler {
    pub fn new() -> Self {
        Self {
            pending: HashMap::new(),
        }
    }

    pub fn reset(&mut self) {
        self.pending.clear();
    }

    pub fn push(&mut self, frag: AudioFragment) -> Option<AssembledFrame> {
        if frag.frag_count == 1 {
            return Some(AssembledFrame {
                sequence: frag.sequence,
                payload: frag.payload,
            });
        }
        let entry = self.pending.entry(frag.sequence).or_insert_with(|| PartialFrame {
            frag_count: frag.frag_count,
            parts: HashMap::new(),
        });
        entry.parts.entry(frag.frag_index).or_insert(frag.payload);
        if entry.parts.len() == entry.frag_count as usize {
            let pf = self.pending.remove(&frag.sequence)?;
            let mut joined = Vec::with_capacity(ADPCM_FRAME_BYTES);
            for i in 0..pf.frag_count {
                if let Some(p) = pf.parts.get(&i) {
                    joined.extend_from_slice(p);
                }
            }
            return Some(AssembledFrame {
                sequence: frag.sequence,
                payload: joined,
            });
        }
        if self.pending.len() > 64 {
            if let Some(&oldest) = self.pending.keys().min() {
                self.pending.remove(&oldest);
            }
        }
        None
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_adpcm_decode_length_and_silence() {
        let frame = [0u8; ADPCM_FRAME_BYTES];
        let pcm = decode_ima_adpcm_frame_bytes(&frame).unwrap();
        assert_eq!(pcm.len(), FRAME_PCM_BYTES);
        assert!(pcm.iter().all(|&b| b == 0));
    }

    #[test]
    fn test_fragment_reassembly_out_of_order() {
        let mut asm = AudioFrameAssembler::new();
        let f1 = parse_audio_fragment(&[1, 0, 7, 0, 1, 2, 0xaa, 0xbb]).unwrap();
        let f0 = parse_audio_fragment(&[1, 0, 7, 0, 0, 2, 0x11, 0x22]).unwrap();
        assert!(asm.push(f1).is_none());
        let done = asm.push(f0).unwrap();
        assert_eq!(done.sequence, 7);
        assert_eq!(done.payload, vec![0x11, 0x22, 0xaa, 0xbb]);
    }
}
