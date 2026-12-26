//! Cross-platform local microphone recorder using cpal, resampled to 16 kHz mono int16 PCM.

use cpal::traits::{DeviceTrait, HostTrait, StreamTrait};
use std::sync::{Arc, Mutex};

struct RecordingInner {
    stream: Option<cpal::Stream>,
    pcm_bytes: Arc<Mutex<Vec<u8>>>,
}

unsafe impl Send for RecordingInner {}

pub struct LocalMicRecorder {
    inner: Mutex<Option<RecordingInner>>,
}

impl LocalMicRecorder {
    pub fn new() -> Self {
        Self {
            inner: Mutex::new(None),
        }
    }

    pub fn is_available(&self) -> bool {
        cpal::default_host().default_input_device().is_some()
    }

    pub fn is_recording(&self) -> bool {
        self.inner.lock().unwrap().is_some()
    }

    pub fn start<F>(&self, on_chunk: F) -> Result<(), String>
    where
        F: Fn(Vec<u8>) + Send + Sync + 'static,
    {
        let mut g = self.inner.lock().unwrap();
        if g.is_some() {
            return Ok(());
        }
        let host = cpal::default_host();
        let device = host
            .default_input_device()
            .ok_or("未检测到本机麦克风输入设备")?;
        let supported = device
            .default_input_config()
            .map_err(|e| format!("读取麦克风配置失败: {e}"))?;
        let in_rate = supported.sample_rate().0;
        let channels = supported.channels() as usize;
        let pcm_buf = Arc::new(Mutex::new(Vec::<u8>::new()));
        let pcm_clone = Arc::clone(&pcm_buf);
        let cb = Arc::new(on_chunk);

        let process_mono = move |mono: Vec<f32>| {
            if mono.is_empty() {
                return;
            }
            let ratio = in_rate as f64 / 16000.0;
            let out_len = ((mono.len() as f64) / ratio).round() as usize;
            let mut chunk = Vec::with_capacity(out_len * 2);
            for i in 0..out_len {
                let src_idx = ((i as f64) * ratio) as usize;
                let s = mono[src_idx.min(mono.len() - 1)].clamp(-1.0, 1.0);
                chunk.extend_from_slice(&((s * 32767.0) as i16).to_le_bytes());
            }
            if !chunk.is_empty() {
                pcm_clone.lock().unwrap().extend_from_slice(&chunk);
                cb(chunk);
            }
        };

        let p_err = |err| eprintln!("mic error: {err}");
        let stream = match supported.sample_format() {
            cpal::SampleFormat::F32 => device.build_input_stream(
                &supported.into(),
                move |data: &[f32], _| {
                    let mono: Vec<f32> = data
                        .chunks(channels.max(1))
                        .map(|fr| fr.iter().copied().sum::<f32>() / channels.max(1) as f32)
                        .collect();
                    process_mono(mono);
                },
                p_err,
                None,
            ),
            cpal::SampleFormat::I16 => device.build_input_stream(
                &supported.into(),
                move |data: &[i16], _| {
                    let mono: Vec<f32> = data
                        .chunks(channels.max(1))
                        .map(|fr| {
                            fr.iter().map(|&v| v as f32 / 32768.0).sum::<f32>()
                                / channels.max(1) as f32
                        })
                        .collect();
                    process_mono(mono);
                },
                p_err,
                None,
            ),
            other => return Err(format!("暂不支持的麦克风采样格式: {other:?}")),
        }
        .map_err(|e| format!("启动麦克风录音失败: {e}"))?;

        stream.play().map_err(|e| format!("播放音频流失败: {e}"))?;
        *g = Some(RecordingInner {
            stream: Some(stream),
            pcm_bytes: pcm_buf,
        });
        Ok(())
    }

    pub fn stop(&self) -> (Vec<u8>, u64) {
        let taken = self.inner.lock().unwrap().take();
        if let Some(mut inner) = taken {
            drop(inner.stream.take());
            let pcm = inner.pcm_bytes.lock().unwrap().clone();
            let dur = (pcm.len() / 32) as u64;
            return (pcm, dur);
        }
        (Vec::new(), 0)
    }
}
