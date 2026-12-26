"""与 vokie-ai-passport-firmware/vokie-plugin/worker/adpcm.mjs 逐位一致的 IMA ADPCM 编解码。"""

from __future__ import annotations

import io
import struct
import wave
from array import array
from typing import Sequence

STEP_TABLE: tuple[int, ...] = (
    7, 8, 9, 10, 11, 12, 13, 14, 16, 17, 19, 21, 23, 25, 28, 31, 34, 37, 41, 45,
    50, 55, 60, 66, 73, 80, 88, 97, 107, 118, 130, 143, 157, 173, 190, 209,
    230, 253, 279, 307, 337, 371, 408, 449, 494, 544, 598, 658, 724, 796,
    876, 963, 1060, 1166, 1282, 1411, 1552, 1707, 1878, 2066, 2272, 2499,
    2749, 3024, 3327, 3660, 4026, 4428, 4871, 5358, 5894, 6484, 7132, 7845,
    8630, 9493, 10442, 11487, 12635, 13899, 15289, 16818, 18500, 20350,
    22385, 24623, 27086, 29794, 32767,
)
INDEX_TABLE: tuple[int, ...] = (-1, -1, -1, -1, 2, 4, 6, 8, -1, -1, -1, -1, 2, 4, 6, 8)

ADPCM_FRAME_BYTES = 166
FRAME_SAMPLE_COUNT = 320
FRAME_PCM_BYTES = FRAME_SAMPLE_COUNT * 2
SAMPLE_RATE = 16000


def _clamp_int16(value: int) -> int:
    if value > 32767:
        return 32767
    if value < -32768:
        return -32768
    return value


def _clamp_step_index(index: int) -> int:
    if index > 88:
        return 88
    if index < 0:
        return 0
    return index


def decode_ima_adpcm_frame(payload: bytes | bytearray | memoryview) -> array:
    """将单个 166 字节 IMA ADPCM 帧解码为 320 个 int16 采样点数组。"""
    data = bytes(payload)
    if len(data) != ADPCM_FRAME_BYTES:
        raise ValueError(f"Invalid ADPCM frame length: {len(data)}")
    sample_count = struct.unpack_from("<H", data, 3)[0]
    if sample_count != FRAME_SAMPLE_COUNT:
        raise ValueError(f"Invalid ADPCM sample count: {sample_count}; expected {FRAME_SAMPLE_COUNT}")
    if data[5] != 0:
        raise ValueError("Invalid ADPCM reserved byte")
    if (data[ADPCM_FRAME_BYTES - 1] & 0xF0) != 0:
        raise ValueError("Invalid ADPCM padding nibble")

    predictor = struct.unpack_from("<h", data, 0)[0]
    step_index = data[2]
    if step_index > 88:
        raise ValueError(f"Invalid ADPCM step index: {step_index}")

    output = array("h", [0]) * sample_count
    output[0] = predictor

    for sample in range(1, sample_count):
        nibble_index = sample - 1
        byte = data[6 + (nibble_index >> 1)]
        nibble = (byte & 0x0F) if (nibble_index % 2 == 0) else (byte >> 4)
        step = STEP_TABLE[step_index]
        delta = step >> 3
        if nibble & 4:
            delta += step
        if nibble & 2:
            delta += step >> 1
        if nibble & 1:
            delta += step >> 2
        predictor = _clamp_int16(predictor - delta if (nibble & 8) else predictor + delta)
        step_index = _clamp_step_index(step_index + INDEX_TABLE[nibble])
        output[sample] = predictor

    return output


def decode_ima_adpcm_frame_pcm_bytes(payload: bytes | bytearray | memoryview) -> bytes:
    """解码为小端 int16 PCM 字节串（固定 640 字节）。"""
    samples = decode_ima_adpcm_frame(payload)
    return samples.tobytes()


def encode_ima_adpcm_frame(samples: Sequence[int], initial_step_index: int = 0) -> bytes:
    """将 320 个 int16 PCM 采样点编码为单个 166 字节 V1 IMA ADPCM 帧（供模拟器与测试使用）。"""
    if len(samples) != FRAME_SAMPLE_COUNT:
        raise ValueError(f"Expected {FRAME_SAMPLE_COUNT} samples, got {len(samples)}")

    predictor = _clamp_int16(int(samples[0]))
    step_index = _clamp_step_index(int(initial_step_index))
    header = struct.pack("<hBHB", predictor, step_index, FRAME_SAMPLE_COUNT, 0)
    packed = bytearray(160)

    for sample_idx in range(1, FRAME_SAMPLE_COUNT):
        target = _clamp_int16(int(samples[sample_idx]))
        diff = target - predictor
        sign = 0
        if diff < 0:
            sign = 8
            diff = -diff

        step = STEP_TABLE[step_index]
        nibble = sign
        delta = step >> 3
        if diff >= step:
            nibble |= 4
            diff -= step
            delta += step
        if diff >= (step >> 1):
            nibble |= 2
            diff -= step >> 1
            delta += step >> 1
        if diff >= (step >> 2):
            nibble |= 1
            delta += step >> 2

        predictor = _clamp_int16(predictor - delta if sign else predictor + delta)
        step_index = _clamp_step_index(step_index + INDEX_TABLE[nibble])

        nibble_index = sample_idx - 1
        byte_pos = nibble_index >> 1
        if nibble_index % 2 == 0:
            packed[byte_pos] |= nibble & 0x0F
        else:
            packed[byte_pos] |= (nibble & 0x0F) << 4

    # 最后一个高半字节保持为 0（协议要求）
    return header + bytes(packed)


def silence_frame_pcm() -> bytes:
    """返回一个 20 ms（320 采样点）的静音 PCM 字节串。"""
    return b"\x00" * FRAME_PCM_BYTES


def pcm16_to_wav_bytes(pcm: bytes, sample_rate: int = SAMPLE_RATE, channels: int = 1) -> bytes:
    """将 int16 little-endian PCM 封装为内存中的 WAV 字节串。"""
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        wf.setnchannels(channels)
        wf.setsampwidth(2)
        wf.setframerate(sample_rate)
        wf.writeframes(pcm)
    return buf.getvalue()
