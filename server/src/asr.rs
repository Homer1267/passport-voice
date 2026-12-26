//! Pure Rust FFI wrapper dynamically loading sherpa-onnx-c-api.dll at runtime.
//! Supports: streaming Zipformer/Paraformer preview, SenseVoiceSmall offline refinement (>24s pause chunking),
//! and CT-Transformer offline punctuation fallback. Zero C++ compilation required.

use crate::config::get_models_dir;
use libloading::{Library, Symbol};
use serde_json::{json, Value};
use std::ffi::{CStr, CString};
use std::os::raw::{c_char, c_float, c_int};
use std::path::{Path, PathBuf};
use std::ptr;
use std::sync::{Arc, Mutex};
use std::time::Instant;

// ---------- Exact C ABI structs matching sherpa-onnx/c-api/c-api.h ----------

#[repr(C)]
#[derive(Copy, Clone)]
struct OnlineTransducerModelConfig {
    encoder: *const c_char,
    decoder: *const c_char,
    joiner: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OnlineParaformerModelConfig {
    encoder: *const c_char,
    decoder: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct SingleModelConfig {
    model: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct KaldiModelConfig {
    model_dir: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OnlineModelConfig {
    transducer: OnlineTransducerModelConfig,
    paraformer: OnlineParaformerModelConfig,
    zipformer2_ctc: SingleModelConfig,
    tokens: *const c_char,
    num_threads: i32,
    provider: *const c_char,
    debug: i32,
    model_type: *const c_char,
    modeling_unit: *const c_char,
    bpe_vocab: *const c_char,
    tokens_buf: *const c_char,
    tokens_buf_size: i32,
    nemo_ctc: SingleModelConfig,
    t_one_ctc: SingleModelConfig,
    kaldi: KaldiModelConfig,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct FeatureConfig {
    sample_rate: i32,
    feature_dim: i32,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct CtcFstDecoderConfig {
    graph: *const c_char,
    max_active: i32,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct HomophoneReplacerConfig {
    dict_dir: *const c_char,
    lexicon: *const c_char,
    rule_fsts: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OnlineRecognizerConfig {
    feat_config: FeatureConfig,
    model_config: OnlineModelConfig,
    decoding_method: *const c_char,
    max_active_paths: i32,
    enable_endpoint: i32,
    rule1_min_trailing_silence: f32,
    rule2_min_trailing_silence: f32,
    rule3_min_utterance_length: f32,
    hotwords_file: *const c_char,
    hotwords_score: f32,
    ctc_fst_decoder_config: CtcFstDecoderConfig,
    rule_fsts: *const c_char,
    rule_fars: *const c_char,
    blank_penalty: f32,
    hotwords_buf: *const c_char,
    hotwords_buf_size: i32,
    hr: HomophoneReplacerConfig,
}

#[repr(C)]
struct OnlineRecognizerResult {
    text: *const c_char,
    _tokens: *const c_char,
    _tokens_arr: *const *const c_char,
    _timestamps: *mut f32,
    _count: i32,
    _json: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineTransducerModelConfig {
    encoder: *const c_char,
    decoder: *const c_char,
    joiner: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineWhisperModelConfig {
    encoder: *const c_char,
    decoder: *const c_char,
    language: *const c_char,
    task: *const c_char,
    tail_paddings: i32,
    enable_token_timestamps: i32,
    enable_segment_timestamps: i32,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineSenseVoiceModelConfig {
    model: *const c_char,
    language: *const c_char,
    use_itn: i32,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineMoonshineModelConfig {
    preprocessor: *const c_char,
    encoder: *const c_char,
    uncached_decoder: *const c_char,
    cached_decoder: *const c_char,
    merged_decoder: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineFireRedAsrModelConfig {
    encoder: *const c_char,
    decoder: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineCanaryModelConfig {
    encoder: *const c_char,
    decoder: *const c_char,
    src_lang: *const c_char,
    tgt_lang: *const c_char,
    use_pnc: i32,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineFunASRNanoModelConfig {
    encoder_adaptor: *const c_char,
    llm: *const c_char,
    embedding: *const c_char,
    tokenizer: *const c_char,
    system_prompt: *const c_char,
    user_prompt: *const c_char,
    max_new_tokens: i32,
    temperature: f32,
    top_p: f32,
    seed: i32,
    language: *const c_char,
    itn: i32,
    hotwords: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineQwen3ASRModelConfig {
    conv_frontend: *const c_char,
    encoder: *const c_char,
    decoder: *const c_char,
    tokenizer: *const c_char,
    max_total_len: i32,
    max_new_tokens: i32,
    temperature: f32,
    top_p: f32,
    seed: i32,
    hotwords: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineCohereTranscribeModelConfig {
    encoder: *const c_char,
    decoder: *const c_char,
    language: *const c_char,
    use_punct: i32,
    use_itn: i32,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineModelConfig {
    transducer: OfflineTransducerModelConfig,
    paraformer: SingleModelConfig,
    nemo_ctc: SingleModelConfig,
    whisper: OfflineWhisperModelConfig,
    tdnn: SingleModelConfig,
    tokens: *const c_char,
    num_threads: i32,
    debug: i32,
    provider: *const c_char,
    model_type: *const c_char,
    modeling_unit: *const c_char,
    bpe_vocab: *const c_char,
    telespeech_ctc: *const c_char,
    sense_voice: OfflineSenseVoiceModelConfig,
    moonshine: OfflineMoonshineModelConfig,
    fire_red_asr: OfflineFireRedAsrModelConfig,
    dolphin: SingleModelConfig,
    zipformer_ctc: SingleModelConfig,
    canary: OfflineCanaryModelConfig,
    wenet_ctc: SingleModelConfig,
    omnilingual: SingleModelConfig,
    medasr: SingleModelConfig,
    funasr_nano: OfflineFunASRNanoModelConfig,
    fire_red_asr_ctc: SingleModelConfig,
    qwen3_asr: OfflineQwen3ASRModelConfig,
    cohere_transcribe: OfflineCohereTranscribeModelConfig,
    w2v_bert_ctc: SingleModelConfig,
    kaldi: KaldiModelConfig,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineLMConfig {
    model: *const c_char,
    scale: f32,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflineRecognizerConfig {
    feat_config: FeatureConfig,
    model_config: OfflineModelConfig,
    lm_config: OfflineLMConfig,
    decoding_method: *const c_char,
    max_active_paths: i32,
    hotwords_file: *const c_char,
    hotwords_score: f32,
    rule_fsts: *const c_char,
    rule_fars: *const c_char,
    blank_penalty: f32,
    hr: HomophoneReplacerConfig,
    ctc_fst_decoder_config: CtcFstDecoderConfig,
}

#[repr(C)]
struct OfflineRecognizerResult {
    text: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflinePunctuationModelConfig {
    ct_transformer: *const c_char,
    num_threads: i32,
    debug: i32,
    provider: *const c_char,
}

#[repr(C)]
#[derive(Copy, Clone)]
struct OfflinePunctuationConfig {
    model: OfflinePunctuationModelConfig,
}

#[repr(C)]
struct OpaqueOnlineRecognizer {
    _private: [u8; 0],
}
#[repr(C)]
struct OpaqueOnlineStream {
    _private: [u8; 0],
}
#[repr(C)]
struct OpaqueOfflineRecognizer {
    _private: [u8; 0],
}
#[repr(C)]
struct OpaqueOfflineStream {
    _private: [u8; 0],
}
#[repr(C)]
struct OpaqueOfflinePunct {
    _private: [u8; 0],
}

type FnCreateOnlineRec = unsafe extern "C" fn(*const OnlineRecognizerConfig) -> *const OpaqueOnlineRecognizer;
type FnDestroyOnlineRec = unsafe extern "C" fn(*const OpaqueOnlineRecognizer);
type FnCreateOnlineStream = unsafe extern "C" fn(*const OpaqueOnlineRecognizer) -> *const OpaqueOnlineStream;
type FnDestroyOnlineStream = unsafe extern "C" fn(*const OpaqueOnlineStream);
type FnOnlineAccept = unsafe extern "C" fn(*const OpaqueOnlineStream, c_int, *const c_float, c_int);
type FnOnlineReady = unsafe extern "C" fn(*const OpaqueOnlineRecognizer, *const OpaqueOnlineStream) -> c_int;
type FnOnlineDecode = unsafe extern "C" fn(*const OpaqueOnlineRecognizer, *const OpaqueOnlineStream);
type FnOnlineResult = unsafe extern "C" fn(*const OpaqueOnlineRecognizer, *const OpaqueOnlineStream) -> *const OnlineRecognizerResult;
type FnDestroyOnlineResult = unsafe extern "C" fn(*const OnlineRecognizerResult);
type FnOnlineFinished = unsafe extern "C" fn(*const OpaqueOnlineStream);

type FnCreateOfflineRec = unsafe extern "C" fn(*const OfflineRecognizerConfig) -> *const OpaqueOfflineRecognizer;
type FnDestroyOfflineRec = unsafe extern "C" fn(*const OpaqueOfflineRecognizer);
type FnCreateOfflineStream = unsafe extern "C" fn(*const OpaqueOfflineRecognizer) -> *const OpaqueOfflineStream;
type FnDestroyOfflineStream = unsafe extern "C" fn(*const OpaqueOfflineStream);
type FnOfflineAccept = unsafe extern "C" fn(*const OpaqueOfflineStream, c_int, *const c_float, c_int);
type FnOfflineDecode = unsafe extern "C" fn(*const OpaqueOfflineRecognizer, *const OpaqueOfflineStream);
type FnOfflineResult = unsafe extern "C" fn(*const OpaqueOfflineStream) -> *const OfflineRecognizerResult;
type FnDestroyOfflineResult = unsafe extern "C" fn(*const OfflineRecognizerResult);

type FnCreatePunct = unsafe extern "C" fn(*const OfflinePunctuationConfig) -> *const OpaqueOfflinePunct;
type FnDestroyPunct = unsafe extern "C" fn(*const OpaqueOfflinePunct);
type FnAddPunct = unsafe extern "C" fn(*const OpaqueOfflinePunct, *const c_char) -> *const c_char;
type FnFreePunctText = unsafe extern "C" fn(*const c_char);

struct SherpaApi {
    _lib: Library,
    create_online_rec: FnCreateOnlineRec,
    destroy_online_rec: FnDestroyOnlineRec,
    create_online_stream: FnCreateOnlineStream,
    destroy_online_stream: FnDestroyOnlineStream,
    online_accept: FnOnlineAccept,
    online_ready: FnOnlineReady,
    online_decode: FnOnlineDecode,
    online_result: FnOnlineResult,
    destroy_online_result: FnDestroyOnlineResult,
    online_finished: FnOnlineFinished,
    create_offline_rec: FnCreateOfflineRec,
    destroy_offline_rec: FnDestroyOfflineRec,
    create_offline_stream: FnCreateOfflineStream,
    destroy_offline_stream: FnDestroyOfflineStream,
    offline_accept: FnOfflineAccept,
    offline_decode: FnOfflineDecode,
    offline_result: FnOfflineResult,
    destroy_offline_result: FnDestroyOfflineResult,
    create_punct: FnCreatePunct,
    destroy_punct: FnDestroyPunct,
    add_punct: FnAddPunct,
    free_punct_text: FnFreePunctText,
}

unsafe impl Send for SherpaApi {}
unsafe impl Sync for SherpaApi {}

fn find_sherpa_dll() -> Option<PathBuf> {
    let mut candidates = Vec::new();
    if let Ok(exe) = std::env::current_exe() {
        if let Some(dir) = exe.parent() {
            candidates.push(dir.join("sherpa-onnx-c-api.dll"));
            candidates.push(dir.join("lib").join("sherpa-onnx-c-api.dll"));
            candidates.push(dir.join("..").join("desktop").join(".venv").join("Lib").join("site-packages").join("sherpa_onnx").join("lib").join("sherpa-onnx-c-api.dll"));
        }
    }
    candidates.push(PathBuf::from(r"C:\Users\11977\passport-voice\bin\sherpa-onnx-c-api.dll"));
    candidates.push(PathBuf::from(r"C:\Users\11977\passport-voice\desktop\.venv\Lib\site-packages\sherpa_onnx\lib\sherpa-onnx-c-api.dll"));
    candidates.into_iter().find(|p| p.is_file())
}

impl SherpaApi {
    fn load() -> Result<Self, String> {
        let dll_path = find_sherpa_dll().ok_or("未找到 sherpa-onnx-c-api.dll")?;
        #[cfg(windows)]
        if let Some(parent) = dll_path.parent() {
            use std::os::windows::ffi::OsStrExt;
            let wide: Vec<u16> = parent.as_os_str().encode_wide().chain(Some(0)).collect();
            unsafe {
                windows_sys::Win32::System::LibraryLoader::SetDllDirectoryW(wide.as_ptr());
            }
        }
        unsafe {
            let lib = Library::new(&dll_path).map_err(|e| format!("加载 DLL 失败: {e}"))?;
            macro_rules! sym {
                ($name:literal, $ty:ty) => {{
                    let s: Symbol<$ty> = lib
                        .get($name)
                        .map_err(|e| format!("缺少符号 {}: {e}", String::from_utf8_lossy($name)))?;
                    *s
                }};
            }
            let api = Self {
                create_online_rec: sym!(b"SherpaOnnxCreateOnlineRecognizer\0", FnCreateOnlineRec),
                destroy_online_rec: sym!(b"SherpaOnnxDestroyOnlineRecognizer\0", FnDestroyOnlineRec),
                create_online_stream: sym!(b"SherpaOnnxCreateOnlineStream\0", FnCreateOnlineStream),
                destroy_online_stream: sym!(b"SherpaOnnxDestroyOnlineStream\0", FnDestroyOnlineStream),
                online_accept: sym!(b"SherpaOnnxOnlineStreamAcceptWaveform\0", FnOnlineAccept),
                online_ready: sym!(b"SherpaOnnxIsOnlineStreamReady\0", FnOnlineReady),
                online_decode: sym!(b"SherpaOnnxDecodeOnlineStream\0", FnOnlineDecode),
                online_result: sym!(b"SherpaOnnxGetOnlineStreamResult\0", FnOnlineResult),
                destroy_online_result: sym!(b"SherpaOnnxDestroyOnlineRecognizerResult\0", FnDestroyOnlineResult),
                online_finished: sym!(b"SherpaOnnxOnlineStreamInputFinished\0", FnOnlineFinished),
                create_offline_rec: sym!(b"SherpaOnnxCreateOfflineRecognizer\0", FnCreateOfflineRec),
                destroy_offline_rec: sym!(b"SherpaOnnxDestroyOfflineRecognizer\0", FnDestroyOfflineRec),
                create_offline_stream: sym!(b"SherpaOnnxCreateOfflineStream\0", FnCreateOfflineStream),
                destroy_offline_stream: sym!(b"SherpaOnnxDestroyOfflineStream\0", FnDestroyOfflineStream),
                offline_accept: sym!(b"SherpaOnnxAcceptWaveformOffline\0", FnOfflineAccept),
                offline_decode: sym!(b"SherpaOnnxDecodeOfflineStream\0", FnOfflineDecode),
                offline_result: sym!(b"SherpaOnnxGetOfflineStreamResult\0", FnOfflineResult),
                destroy_offline_result: sym!(b"SherpaOnnxDestroyOfflineRecognizerResult\0", FnDestroyOfflineResult),
                create_punct: sym!(b"SherpaOnnxCreateOfflinePunctuation\0", FnCreatePunct),
                destroy_punct: sym!(b"SherpaOnnxDestroyOfflinePunctuation\0", FnDestroyPunct),
                add_punct: sym!(b"SherpaOfflinePunctuationAddPunct\0", FnAddPunct),
                free_punct_text: sym!(b"SherpaOfflinePunctuationFreeText\0", FnFreePunctText),
                _lib: lib,
            };
            Ok(api)
        }
    }
}

fn cstr(s: &str) -> CString {
    CString::new(s).unwrap_or_else(|_| CString::new("").unwrap())
}

fn pcm16_to_f32(pcm: &[u8]) -> Vec<f32> {
    pcm.chunks_exact(2)
        .map(|b| i16::from_le_bytes([b[0], b[1]]) as f32 / 32768.0)
        .collect()
}

/// Split long PCM (>24s) at the quietest 200ms RMS energy valley in [14s, 22s].
pub fn split_pcm_for_sensevoice(pcm_bytes: &[u8], max_sec: f64, min_sec: f64) -> Vec<Vec<u8>> {
    let total = pcm_bytes.len() - (pcm_bytes.len() % 2);
    if total == 0 {
        return vec![];
    }
    let pcm = &pcm_bytes[..total];
    let sr = 16000usize;
    let bps = 2usize;
    if total <= 24 * sr * bps {
        return vec![pcm.to_vec()];
    }
    let win_bytes = sr / 5 * bps; // 200ms
    let min_bytes = (min_sec * (sr * bps) as f64) as usize;
    let max_bytes = (max_sec * (sr * bps) as f64) as usize;
    let mut chunks = Vec::new();
    let mut cursor = 0usize;
    while cursor < total {
        let rem = total - cursor;
        if rem <= max_bytes || rem <= 24 * sr * bps {
            chunks.push(pcm[cursor..total].to_vec());
            break;
        }
        let s_start = cursor + min_bytes;
        let s_end = (cursor + max_bytes).min(total);
        let mut best_cut = s_end;
        let mut best_rms = f64::INFINITY;
        let mut pos = s_start;
        while pos + win_bytes <= s_end {
            let mut sum_sq = 0.0f64;
            let mut count = 0usize;
            for b in pcm[pos..pos + win_bytes].chunks_exact(2) {
                let s = i16::from_le_bytes([b[0], b[1]]) as f64;
                sum_sq += s * s;
                count += 1;
            }
            let rms = if count > 0 { (sum_sq / count as f64).sqrt() } else { 0.0 };
            if rms < best_rms {
                best_rms = rms;
                best_cut = pos + (win_bytes / 2);
                best_cut -= best_cut % 2;
            }
            pos += win_bytes;
        }
        chunks.push(pcm[cursor..best_cut].to_vec());
        cursor = best_cut;
    }
    chunks
}

fn find_model_file(dir: &Path, prefix: &str) -> Option<PathBuf> {
    let entries: Vec<PathBuf> = std::fs::read_dir(dir)
        .ok()?
        .flatten()
        .map(|e| e.path())
        .filter(|p| p.is_file())
        .collect();
    let mut int8: Vec<PathBuf> = entries
        .iter()
        .filter(|p| {
            let n = p.file_name().and_then(|s| s.to_str()).unwrap_or("");
            n.starts_with(prefix) && n.ends_with(".int8.onnx")
        })
        .cloned()
        .collect();
    int8.sort();
    if let Some(p) = int8.into_iter().next() {
        return Some(p);
    }
    let mut any: Vec<PathBuf> = entries
        .into_iter()
        .filter(|p| {
            let n = p.file_name().and_then(|s| s.to_str()).unwrap_or("");
            n.starts_with(prefix) && n.ends_with(".onnx")
        })
        .collect();
    any.sort();
    any.into_iter().next()
}

pub fn resolve_streaming_dir(configured: &str) -> Option<(PathBuf, &'static str, PathBuf, PathBuf, Option<PathBuf>, PathBuf)> {
    let mut cands = Vec::new();
    if !configured.trim().is_empty() {
        cands.push(PathBuf::from(configured.trim()));
    }
    let root = get_models_dir();
    cands.push(root.join("sherpa-onnx-streaming-zipformer-zh-int8-2025-06-30"));
    cands.push(root.join("sherpa-onnx-streaming-paraformer-bilingual-zh-en"));
    if let Ok(rd) = std::fs::read_dir(&root) {
        let mut dirs: Vec<PathBuf> = rd.flatten().map(|e| e.path()).filter(|p| p.is_dir()).collect();
        dirs.sort();
        for d in dirs {
            if d.file_name().and_then(|s| s.to_str()).unwrap_or("").to_lowercase().contains("streaming") {
                cands.push(d);
            }
        }
    }
    for d in cands {
        let tokens = d.join("tokens.txt");
        if !tokens.is_file() {
            continue;
        }
        if let (Some(enc), Some(dec)) = (find_model_file(&d, "encoder"), find_model_file(&d, "decoder")) {
            if let Some(join) = find_model_file(&d, "joiner") {
                return Some((d, "transducer", enc, dec, Some(join), tokens));
            }
            return Some((d, "paraformer", enc, dec, None, tokens));
        }
    }
    None
}

pub fn resolve_sensevoice_dir(configured: &str) -> Option<(PathBuf, PathBuf, PathBuf)> {
    let mut cands = Vec::new();
    if !configured.trim().is_empty() {
        cands.push(PathBuf::from(configured.trim()));
    }
    let root = get_models_dir();
    cands.push(root.join("sherpa-onnx-sense-voice-zh-en-ja-ko-yue-2024-07-17"));
    if let Ok(rd) = std::fs::read_dir(&root) {
        let mut dirs: Vec<PathBuf> = rd.flatten().map(|e| e.path()).filter(|p| p.is_dir()).collect();
        dirs.sort();
        for d in dirs {
            if d.file_name().and_then(|s| s.to_str()).unwrap_or("").to_lowercase().contains("sense") {
                cands.push(d);
            }
        }
    }
    for d in cands {
        let tokens = d.join("tokens.txt");
        let m8 = d.join("model.int8.onnx");
        let mf = d.join("model.onnx");
        if tokens.is_file() && (m8.is_file() || mf.is_file()) {
            return Some((d, if m8.is_file() { m8 } else { mf }, tokens));
        }
    }
    None
}

pub fn resolve_punct_dir(configured: &str) -> Option<(PathBuf, PathBuf)> {
    let mut cands = Vec::new();
    if !configured.trim().is_empty() {
        cands.push(PathBuf::from(configured.trim()));
    }
    let root = get_models_dir();
    cands.push(root.join("sherpa-onnx-punct-ct-transformer-zh-en-vocab272727-2024-04-12-int8"));
    if let Ok(rd) = std::fs::read_dir(&root) {
        let mut dirs: Vec<PathBuf> = rd.flatten().map(|e| e.path()).filter(|p| p.is_dir()).collect();
        dirs.sort();
        for d in dirs {
            let n = d.file_name().and_then(|s| s.to_str()).unwrap_or("").to_lowercase();
            if n.contains("punct") || n.contains("ct-transformer") {
                cands.push(d);
            }
        }
    }
    for d in cands {
        let m8 = d.join("model.int8.onnx");
        let mf = d.join("model.onnx");
        if m8.is_file() || mf.is_file() {
            return Some((d, if m8.is_file() { m8 } else { mf }));
        }
    }
    None
}

pub struct AsrTranscription {
    pub text: String,
    pub engine: String,
    pub asr_ms: u64,
    pub duration_ms: u64,
}

struct OnlineRecHandle {
    api: Arc<SherpaApi>,
    ptr: *const OpaqueOnlineRecognizer,
}
unsafe impl Send for OnlineRecHandle {}
impl Drop for OnlineRecHandle {
    fn drop(&mut self) {
        if !self.ptr.is_null() {
            unsafe { (self.api.destroy_online_rec)(self.ptr) };
        }
    }
}

struct OfflineRecHandle {
    api: Arc<SherpaApi>,
    ptr: *const OpaqueOfflineRecognizer,
}
unsafe impl Send for OfflineRecHandle {}
impl Drop for OfflineRecHandle {
    fn drop(&mut self) {
        if !self.ptr.is_null() {
            unsafe { (self.api.destroy_offline_rec)(self.ptr) };
        }
    }
}

struct PunctHandle {
    api: Arc<SherpaApi>,
    ptr: *const OpaqueOfflinePunct,
}
unsafe impl Send for PunctHandle {}
impl Drop for PunctHandle {
    fn drop(&mut self) {
        if !self.ptr.is_null() {
            unsafe { (self.api.destroy_punct)(self.ptr) };
        }
    }
}

pub struct StreamingSession {
    api: Arc<SherpaApi>,
    rec: Arc<Mutex<Option<OnlineRecHandle>>>,
    stream: *const OpaqueOnlineStream,
    pending: Vec<u8>,
    total_bytes: usize,
    last_text: String,
}
unsafe impl Send for StreamingSession {}

impl StreamingSession {
    pub fn feed(&mut self, pcm: &[u8]) -> Option<String> {
        if pcm.is_empty() || self.stream.is_null() {
            return None;
        }
        self.pending.extend_from_slice(pcm);
        self.total_bytes += pcm.len();
        if self.pending.len() < 5120 {
            return None;
        }
        let chunk = std::mem::take(&mut self.pending);
        let samples = pcm16_to_f32(&chunk);
        let guard = self.rec.lock().ok()?;
        let rec_h = guard.as_ref()?;
        let text = unsafe {
            (self.api.online_accept)(self.stream, 16000, samples.as_ptr(), samples.len() as c_int);
            while (self.api.online_ready)(rec_h.ptr, self.stream) != 0 {
                (self.api.online_decode)(rec_h.ptr, self.stream);
            }
            let r = (self.api.online_result)(rec_h.ptr, self.stream);
            if r.is_null() {
                String::new()
            } else {
                let s = if !(*r).text.is_null() {
                    CStr::from_ptr((*r).text).to_string_lossy().trim().to_string()
                } else {
                    String::new()
                };
                (self.api.destroy_online_result)(r);
                s
            }
        };
        if text != self.last_text {
            self.last_text = text.clone();
            return Some(text);
        }
        None
    }

    pub fn finish(mut self) -> AsrTranscription {
        let t0 = Instant::now();
        let mut tail = std::mem::take(&mut self.pending);
        tail.resize(tail.len() + 350 * 16 * 2, 0);
        let samples = pcm16_to_f32(&tail);
        let mut final_text = self.last_text.clone();
        if let Ok(guard) = self.rec.lock() {
            if let Some(rec_h) = guard.as_ref() {
                unsafe {
                    (self.api.online_accept)(self.stream, 16000, samples.as_ptr(), samples.len() as c_int);
                    (self.api.online_finished)(self.stream);
                    while (self.api.online_ready)(rec_h.ptr, self.stream) != 0 {
                        (self.api.online_decode)(rec_h.ptr, self.stream);
                    }
                    let r = (self.api.online_result)(rec_h.ptr, self.stream);
                    if !r.is_null() {
                        if !(*r).text.is_null() {
                            final_text = CStr::from_ptr((*r).text).to_string_lossy().trim().to_string();
                        }
                        (self.api.destroy_online_result)(r);
                    }
                }
            }
        }
        AsrTranscription {
            text: final_text,
            engine: "sherpa-streaming".into(),
            asr_ms: t0.elapsed().as_millis() as u64,
            duration_ms: (self.total_bytes / 32) as u64,
        }
    }
}

impl Drop for StreamingSession {
    fn drop(&mut self) {
        if !self.stream.is_null() {
            unsafe { (self.api.destroy_online_stream)(self.stream) };
            self.stream = ptr::null();
        }
    }
}

pub struct AsrEngineManager {
    api: Mutex<Option<Arc<SherpaApi>>>,
    online: Arc<Mutex<Option<OnlineRecHandle>>>,
    sensevoice: Mutex<Option<OfflineRecHandle>>,
    punct: Mutex<Option<PunctHandle>>,
    dll_error: Mutex<String>,
}

impl AsrEngineManager {
    pub fn new() -> Self {
        Self {
            api: Mutex::new(None),
            online: Arc::new(Mutex::new(None)),
            sensevoice: Mutex::new(None),
            punct: Mutex::new(None),
            dll_error: Mutex::new(String::new()),
        }
    }

    fn ensure_api(&self) -> Result<Arc<SherpaApi>, String> {
        let mut g = self.api.lock().unwrap();
        if let Some(a) = g.as_ref() {
            return Ok(Arc::clone(a));
        }
        match SherpaApi::load() {
            Ok(a) => {
                let arc = Arc::new(a);
                *g = Some(Arc::clone(&arc));
                *self.dll_error.lock().unwrap() = String::new();
                Ok(arc)
            }
            Err(e) => {
                *self.dll_error.lock().unwrap() = e.clone();
                Err(e)
            }
        }
    }

    pub fn warmup_streaming(&self, configured_dir: &str, num_threads: usize) -> Result<(), String> {
        let api = self.ensure_api()?;
        let (dir, kind, enc, dec, join, tokens) =
            resolve_streaming_dir(configured_dir).ok_or("未找到实时流式模型目录")?;
        let mut guard = self.online.lock().unwrap();
        if guard.is_some() {
            return Ok(());
        }
        let c_enc = cstr(&enc.to_string_lossy());
        let c_dec = cstr(&dec.to_string_lossy());
        let c_join = join.as_ref().map(|p| cstr(&p.to_string_lossy()));
        let c_tok = cstr(&tokens.to_string_lossy());
        let c_prov = cstr("cpu");
        let c_method = cstr("greedy_search");

        let ptr = unsafe {
            let mut cfg: OnlineRecognizerConfig = std::mem::zeroed();
            cfg.feat_config.sample_rate = 16000;
            cfg.feat_config.feature_dim = 80;
            if kind == "transducer" {
                cfg.model_config.transducer.encoder = c_enc.as_ptr();
                cfg.model_config.transducer.decoder = c_dec.as_ptr();
                cfg.model_config.transducer.joiner = c_join.as_ref().unwrap().as_ptr();
            } else {
                cfg.model_config.paraformer.encoder = c_enc.as_ptr();
                cfg.model_config.paraformer.decoder = c_dec.as_ptr();
            }
            cfg.model_config.tokens = c_tok.as_ptr();
            cfg.model_config.num_threads = num_threads.clamp(1, 8) as i32;
            cfg.model_config.provider = c_prov.as_ptr();
            cfg.decoding_method = c_method.as_ptr();
            (api.create_online_rec)(&cfg)
        };
        if ptr.is_null() {
            return Err(format!("创建流式识别器失败：{}", dir.display()));
        }
        *guard = Some(OnlineRecHandle { api, ptr });
        Ok(())
    }

    pub fn warmup_sensevoice(&self, configured_dir: &str, num_threads: usize) -> Result<(), String> {
        let api = self.ensure_api()?;
        let (dir, model, tokens) =
            resolve_sensevoice_dir(configured_dir).ok_or("未找到 SenseVoiceSmall 模型目录")?;
        let mut guard = self.sensevoice.lock().unwrap();
        if guard.is_some() {
            return Ok(());
        }
        let c_model = cstr(&model.to_string_lossy());
        let c_tokens = cstr(&tokens.to_string_lossy());
        let c_lang = cstr("auto");
        let c_prov = cstr("cpu");
        let c_method = cstr("greedy_search");

        let ptr = unsafe {
            let mut cfg: OfflineRecognizerConfig = std::mem::zeroed();
            cfg.feat_config.sample_rate = 16000;
            cfg.feat_config.feature_dim = 80;
            cfg.model_config.sense_voice.model = c_model.as_ptr();
            cfg.model_config.sense_voice.language = c_lang.as_ptr();
            cfg.model_config.sense_voice.use_itn = 1;
            cfg.model_config.tokens = c_tokens.as_ptr();
            cfg.model_config.num_threads = num_threads.clamp(1, 8) as i32;
            cfg.model_config.provider = c_prov.as_ptr();
            cfg.decoding_method = c_method.as_ptr();
            (api.create_offline_rec)(&cfg)
        };
        if ptr.is_null() {
            return Err(format!("创建 SenseVoiceSmall 识别器失败：{}", dir.display()));
        }
        // 0.2s silent warmup decode
        let zeros = vec![0.0f32; 3200];
        unsafe {
            let st = (api.create_offline_stream)(ptr);
            if !st.is_null() {
                (api.offline_accept)(st, 16000, zeros.as_ptr(), zeros.len() as c_int);
                (api.offline_decode)(ptr, st);
                (api.destroy_offline_stream)(st);
            }
        }
        *guard = Some(OfflineRecHandle { api, ptr });
        Ok(())
    }

    pub fn warmup_punct(&self, configured_dir: &str) -> Result<(), String> {
        let api = self.ensure_api()?;
        let (dir, model) = resolve_punct_dir(configured_dir).ok_or("未找到标点模型目录")?;
        let mut guard = self.punct.lock().unwrap();
        if guard.is_some() {
            return Ok(());
        }
        let c_model = cstr(&model.to_string_lossy());
        let c_prov = cstr("cpu");
        let ptr = unsafe {
            let mut cfg: OfflinePunctuationConfig = std::mem::zeroed();
            cfg.model.ct_transformer = c_model.as_ptr();
            cfg.model.num_threads = 2;
            cfg.model.provider = c_prov.as_ptr();
            (api.create_punct)(&cfg)
        };
        if ptr.is_null() {
            return Err(format!("创建标点模型失败：{}", dir.display()));
        }
        *guard = Some(PunctHandle { api, ptr });
        Ok(())
    }

    pub fn start_streaming_session(&self) -> Option<StreamingSession> {
        let api = self.api.lock().unwrap().as_ref().map(Arc::clone)?;
        let g = self.online.lock().unwrap();
        let rec_h = g.as_ref()?;
        let stream = unsafe { (api.create_online_stream)(rec_h.ptr) };
        if stream.is_null() {
            return None;
        }
        Some(StreamingSession {
            api,
            rec: Arc::clone(&self.online),
            stream,
            pending: Vec::new(),
            total_bytes: 0,
            last_text: String::new(),
        })
    }

    pub fn transcribe_sensevoice(&self, pcm_bytes: &[u8]) -> Option<AsrTranscription> {
        if pcm_bytes.len() < 3200 {
            return None;
        }
        let g = self.sensevoice.lock().unwrap();
        let rec_h = g.as_ref()?;
        let chunks = split_pcm_for_sensevoice(pcm_bytes, 22.0, 14.0);
        let t0 = Instant::now();
        let mut parts = Vec::new();
        for ch in chunks {
            let samples = pcm16_to_f32(&ch);
            let txt = unsafe {
                let st = (rec_h.api.create_offline_stream)(rec_h.ptr);
                if st.is_null() {
                    continue;
                }
                (rec_h.api.offline_accept)(st, 16000, samples.as_ptr(), samples.len() as c_int);
                (rec_h.api.offline_decode)(rec_h.ptr, st);
                let r = (rec_h.api.offline_result)(st);
                let s = if !r.is_null() && !(*r).text.is_null() {
                    CStr::from_ptr((*r).text).to_string_lossy().trim().to_string()
                } else {
                    String::new()
                };
                if !r.is_null() {
                    (rec_h.api.destroy_offline_result)(r);
                }
                (rec_h.api.destroy_offline_stream)(st);
                s
            };
            if !txt.is_empty() {
                parts.push(txt);
            }
        }
        let joined = if parts.len() > 1 && parts.iter().all(|p| p.is_ascii()) {
            parts.join(" ")
        } else {
            parts.join("")
        };
        Some(AsrTranscription {
            text: joined.trim().to_string(),
            engine: "sherpa-onnx".into(),
            asr_ms: t0.elapsed().as_millis() as u64,
            duration_ms: (pcm_bytes.len() / 32) as u64,
        })
    }

    pub fn add_punctuation(&self, text: &str) -> (String, u64) {
        let clean = text.trim();
        if clean.is_empty() {
            return (String::new(), 0);
        }
        let g = self.punct.lock().unwrap();
        let Some(p_h) = g.as_ref() else {
            return (clean.to_string(), 0);
        };
        let t0 = Instant::now();
        let c_in = cstr(clean);
        let out = unsafe {
            let res = (p_h.api.add_punct)(p_h.ptr, c_in.as_ptr());
            if res.is_null() {
                clean.to_string()
            } else {
                let s = CStr::from_ptr(res).to_string_lossy().trim().to_string();
                (p_h.api.free_punct_text)(res);
                if s.is_empty() { clean.to_string() } else { s }
            }
        };
        (out, t0.elapsed().as_millis() as u64)
    }

    pub fn capabilities(&self, streaming_dir: &str, sv_dir: &str, punct_dir: &str) -> Value {
        let dll_found = find_sherpa_dll().is_some();
        let st_found = resolve_streaming_dir(streaming_dir).is_some();
        let sv_found = resolve_sensevoice_dir(sv_dir).is_some();
        let p_found = resolve_punct_dir(punct_dir).is_some();
        let st_loaded = self.online.lock().unwrap().is_some();
        let sv_loaded = self.sensevoice.lock().unwrap().is_some();
        let p_loaded = self.punct.lock().unwrap().is_some();
        json!({
            "activeEngine": "sherpa-streaming",
            "modelsDir": get_models_dir().to_string_lossy(),
            "refineReady": dll_found && sv_found,
            "refineLoaded": sv_loaded,
            "dllFound": dll_found,
            "dllError": self.dll_error.lock().unwrap().clone(),
            "punctuation": {
                "installed": dll_found,
                "modelDirFound": p_found,
                "loaded": p_loaded
            },
            "engines": {
                "sherpa-streaming": {
                    "installed": dll_found,
                    "streaming": true,
                    "modelDirFound": st_found,
                    "loaded": st_loaded
                },
                "sherpa-onnx": {
                    "installed": dll_found,
                    "streaming": false,
                    "modelDirFound": sv_found,
                    "loaded": sv_loaded
                }
            }
        })
    }
}

#[cfg(test)]
mod tests {
    use super::*;

    #[test]
    fn test_split_pcm_for_sensevoice() {
        let short = vec![0u8; 16000 * 2 * 10];
        assert_eq!(split_pcm_for_sensevoice(&short, 22.0, 14.0).len(), 1);

        let mut long = Vec::new();
        for idx in 0..(45 * 5) {
            let amp: i16 = if (90..=92).contains(&idx) || (180..=182).contains(&idx) { 0 } else { 5000 };
            for _ in 0..3200 {
                long.extend_from_slice(&amp.to_le_bytes());
            }
        }
        let chunks = split_pcm_for_sensevoice(&long, 22.0, 14.0);
        assert!(chunks.len() >= 2);
        assert_eq!(chunks.iter().map(|c| c.len()).sum::<usize>(), long.len());
        let first_sec = chunks[0].len() as f64 / 32000.0;
        assert!((17.9..=18.7).contains(&first_sec));
    }
}
