"""AI Passport BLE V1 协议解析、编码与音频分片重组器。"""

from __future__ import annotations

import json
import struct
from collections import OrderedDict
from dataclasses import dataclass
from typing import Any, Callable

from .adpcm import ADPCM_FRAME_BYTES

SERVICE_UUID = "7f0e0001-6a7b-4b6f-9d1a-564f4b494500"
CONTROL_UUID = "7f0e0002-6a7b-4b6f-9d1a-564f4b494500"
AUDIO_UUID = "7f0e0003-6a7b-4b6f-9d1a-564f4b494500"
INFO_UUID = "7f0e0004-6a7b-4b6f-9d1a-564f4b494500"

ADVERTISED_NAME_HINTS = ("Passport Voice", "Vokie Passport", "AI Passport")

AUDIO_MAGIC = 0x5041
AUDIO_VERSION = 1
AUDIO_HEADER_BYTES = 16
EMPTY_FINAL_SEQUENCE = 0xFFFFFFFF
ATT_MTU_OVERHEAD_BYTES = 3
MIN_ATT_MTU = 185
MIN_ATT_PAYLOAD_BYTES = MIN_ATT_MTU - ATT_MTU_OVERHEAD_BYTES
MAX_CONTROL_PAYLOAD_BYTES = MIN_ATT_PAYLOAD_BYTES  # 182
MAX_DEVICE_FIELD_BYTES = 256
MAX_DEVICE_ERROR_MESSAGE_BYTES = 128
MAX_AUDIO_FRAGMENTS = 64
MAX_AUDIO_SEQUENCES_PER_SESSION = 15_000
MAX_MISSING_AUDIO_FRAMES = 100
ACCEPT_TIMEOUT_MS = 1_200
AUDIO_STALL_TIMEOUT_MS = 3_000
TAIL_WAIT_MS = 500

VALID_HOST_STATES = frozenset({"ready", "recording", "processing", "success", "error"})


def _read_uint32(value: Any, name: str) -> int:
    if isinstance(value, bool) or not isinstance(value, int) or value < 0 or value > 0xFFFFFFFF:
        raise ValueError(f"Invalid {name}")
    return value


def _is_bounded_string(value: Any, max_bytes: int = MAX_DEVICE_FIELD_BYTES) -> bool:
    return isinstance(value, str) and len(value.encode("utf-8")) <= max_bytes


def truncate_utf8(value: str, max_bytes: int = 128) -> str:
    """按 UTF-8 字节数截断字符串，不劈开多字节字符。"""
    if max_bytes <= 0:
        return ""
    raw = str(value).encode("utf-8")
    if len(raw) <= max_bytes:
        return str(value)
    end = max_bytes
    while end > 0:
        try:
            return raw[:end].decode("utf-8", errors="strict")
        except UnicodeDecodeError:
            end -= 1
    return ""


def parse_control_message(data: bytes | bytearray | memoryview) -> dict[str, Any]:
    """严格解析设备发来的 V1 JSON 控制消息。"""
    raw = bytes(data)
    if len(raw) == 0 or len(raw) > MAX_CONTROL_PAYLOAD_BYTES:
        raise ValueError("Control payload exceeds size limit")
    try:
        text = raw.decode("utf-8", errors="strict")
        value = json.loads(text)
    except (UnicodeDecodeError, json.JSONDecodeError) as exc:
        raise ValueError("Invalid control JSON") from exc

    if not isinstance(value, dict):
        raise ValueError("Invalid control object")
    if value.get("v") != 1:
        raise ValueError(f"Unsupported control version: {value.get('v')!r}")

    msg_type = value.get("type")
    if msg_type == "hello":
        if value.get("device") != "ai-passport":
            raise ValueError("Unsupported device")
        fw = value.get("fw")
        if not _is_bounded_string(fw, MAX_DEVICE_FIELD_BYTES) or not str(fw).strip():
            raise ValueError("Invalid firmware version")
        if value.get("codec") != "ima-adpcm":
            raise ValueError("Unsupported audio codec")
        if (
            value.get("sampleRate") != 16000
            or value.get("channels") != 1
            or value.get("frameMs") != 20
        ):
            raise ValueError("Unsupported audio configuration")
        return value

    if msg_type == "device_error":
        session_id = _read_uint32(value.get("sessionId"), "sessionId")
        msg = value.get("message")
        if msg is not None and not _is_bounded_string(msg, MAX_DEVICE_ERROR_MESSAGE_BYTES):
            raise ValueError("Invalid device error message")
        return {**value, "sessionId": session_id}

    if msg_type == "battery":
        soc = value.get("soc", -1)
        mv = value.get("mv", -1)
        charging = value.get("charging", False)
        usb = value.get("usb", False)
        if isinstance(soc, bool) or not isinstance(soc, int) or soc < -1 or soc > 100:
            raise ValueError("Invalid battery soc")
        if isinstance(mv, bool) or not isinstance(mv, int) or mv < -1 or mv > 9999:
            raise ValueError("Invalid battery mv")
        if not isinstance(charging, bool) or not isinstance(usb, bool):
            raise ValueError("Invalid battery flags")
        return {
            "v": 1,
            "type": "battery",
            "soc": soc,
            "mv": mv,
            "charging": charging,
            "usb": usb,
        }

    if msg_type == "button_event":
        if value.get("button") not in ("down", "ok"):
            raise ValueError("Unsupported button")
        if value.get("event") not in ("click", "long"):
            raise ValueError("Unsupported button event")
        duration = value.get("durationMs")
        if duration is not None:
            if isinstance(duration, bool) or not isinstance(duration, int) or duration < 0 or duration > 60000:
                raise ValueError("Invalid button duration")
        seq = value.get("seq")
        if seq is not None:
            _read_uint32(seq, "button sequence")
        return value

    if msg_type not in ("ptt_down", "ptt_up"):
        raise ValueError(f"Unsupported control type: {msg_type!r}")

    session_id = _read_uint32(value.get("sessionId"), "sessionId")
    seq = _read_uint32(value.get("seq"), "seq")
    if msg_type == "ptt_down":
        return {**value, "sessionId": session_id, "seq": seq}
    final_seq = _read_uint32(value.get("finalSequence"), "finalSequence")
    return {**value, "sessionId": session_id, "seq": seq, "finalSequence": final_seq}


def encode_host_ready() -> bytes:
    """编码主机握手确认消息。"""
    payload = json.dumps({"v": 1, "type": "host_ready"}, separators=(",", ":")).encode("utf-8")
    return payload


def encode_host_state(state: str, message: str | None = None) -> bytes:
    """编码主机回传给设备的屏幕状态消息（绝不包含转写正文）。"""
    if state not in VALID_HOST_STATES:
        raise ValueError(f"Unsupported host state: {state!r}")
    body: dict[str, Any] = {"v": 1, "type": "host_state", "state": state}
    if message:
        # 预留字段上限，确保总载荷严格 <= 182 字节
        safe_msg = truncate_utf8(message, 64)
        body["message"] = safe_msg
    payload = json.dumps(body, ensure_ascii=False, separators=(",", ":")).encode("utf-8")
    if len(payload) > MAX_CONTROL_PAYLOAD_BYTES:
        body.pop("message", None)
        payload = json.dumps(body, separators=(",", ":")).encode("utf-8")
    return payload


@dataclass(frozen=True)
class AudioFragment:
    session_id: int
    sequence: int
    fragment_index: int
    fragment_count: int
    payload: bytes


@dataclass(frozen=True)
class AssembledAudioFrame:
    session_id: int
    sequence: int
    payload: bytes


def parse_audio_fragment(data: bytes | bytearray | memoryview) -> AudioFragment:
    """解析单个 V1 音频分片通知包。"""
    raw = bytes(data)
    if len(raw) < AUDIO_HEADER_BYTES:
        raise ValueError("Audio fragment too short")
    magic, version, reserved, session_id, sequence, frag_idx, frag_cnt, payload_len = (
        struct.unpack_from("<HBBIIBBH", raw, 0)
    )
    if magic != AUDIO_MAGIC:
        raise ValueError("Invalid audio magic")
    if version != AUDIO_VERSION:
        raise ValueError("Unsupported audio version")
    if reserved != 0:
        raise ValueError("Invalid audio reserved byte")
    if frag_cnt == 0 or frag_cnt > MAX_AUDIO_FRAGMENTS or frag_idx >= frag_cnt:
        raise ValueError("Invalid audio fragment index")
    if sequence >= MAX_AUDIO_SEQUENCES_PER_SESSION:
        raise ValueError("Invalid audio sequence")
    if payload_len == 0 or payload_len > ADPCM_FRAME_BYTES:
        raise ValueError("Invalid audio fragment payload length")
    if len(raw) != AUDIO_HEADER_BYTES + payload_len:
        raise ValueError("Audio fragment length mismatch")
    return AudioFragment(
        session_id=session_id,
        sequence=sequence,
        fragment_index=frag_idx,
        fragment_count=frag_cnt,
        payload=raw[AUDIO_HEADER_BYTES:],
    )


def encode_audio_fragments(
    session_id: int,
    sequence: int,
    adpcm_payload: bytes,
    max_payload_per_fragment: int = ADPCM_FRAME_BYTES,
) -> list[bytes]:
    """将完整 ADPCM 帧按 MTU 载荷上限编码为一个或多个 V1 音频通知包。"""
    _read_uint32(session_id, "sessionId")
    if sequence < 0 or sequence >= MAX_AUDIO_SEQUENCES_PER_SESSION:
        raise ValueError("Invalid audio sequence")
    if len(adpcm_payload) != ADPCM_FRAME_BYTES:
        raise ValueError(f"Expected {ADPCM_FRAME_BYTES}-byte ADPCM payload")
    chunk_size = max(1, min(ADPCM_FRAME_BYTES, int(max_payload_per_fragment)))
    chunks = [adpcm_payload[i : i + chunk_size] for i in range(0, len(adpcm_payload), chunk_size)]
    if len(chunks) > MAX_AUDIO_FRAGMENTS:
        raise ValueError("Too many audio fragments")
    frag_cnt = len(chunks)
    packets: list[bytes] = []
    for idx, chunk in enumerate(chunks):
        header = struct.pack(
            "<HBBIIBBH",
            AUDIO_MAGIC,
            AUDIO_VERSION,
            0,
            session_id,
            sequence,
            idx,
            frag_cnt,
            len(chunk),
        )
        packets.append(header + chunk)
    return packets


class _PendingFrame:
    __slots__ = ("session_id", "sequence", "fragment_count", "parts", "received", "total_bytes")

    def __init__(self, session_id: int, sequence: int, fragment_count: int) -> None:
        self.session_id = session_id
        self.sequence = sequence
        self.fragment_count = fragment_count
        self.parts: list[bytes | None] = [None] * fragment_count
        self.received = 0
        self.total_bytes = 0


class AudioFrameAssembler:
    """按 (session_id, sequence) 重组乱序/多分片音频帧，并防御重复包与超限包。"""

    def __init__(
        self,
        max_frames: int = 64,
        on_diagnostic: Callable[[str], None] | None = None,
    ) -> None:
        self.max_frames = max(1, min(MAX_AUDIO_FRAGMENTS, int(max_frames)))
        self._on_diagnostic = on_diagnostic or (lambda _msg: None)
        self._frames: OrderedDict[tuple[int, int], _PendingFrame] = OrderedDict()
        self._completed: OrderedDict[tuple[int, int], None] = OrderedDict()

    def reset(self) -> None:
        self._frames.clear()
        self._completed.clear()

    def push(self, fragment: AudioFragment) -> AssembledAudioFrame | None:
        if (
            fragment.fragment_count < 1
            or fragment.fragment_count > MAX_AUDIO_FRAGMENTS
            or fragment.fragment_index < 0
            or fragment.fragment_index >= fragment.fragment_count
            or not (1 <= len(fragment.payload) <= ADPCM_FRAME_BYTES)
        ):
            self._on_diagnostic("invalid audio fragment object")
            return None

        key = (fragment.session_id, fragment.sequence)
        if key in self._completed:
            return None

        frame = self._frames.get(key)
        if frame is None:
            if len(self._frames) >= self.max_frames:
                oldest_key, _ = self._frames.popitem(last=False)
                self._on_diagnostic(f"audio frame evicted before completion: {oldest_key}")
            frame = _PendingFrame(fragment.session_id, fragment.sequence, fragment.fragment_count)
            self._frames[key] = frame

        if frame.fragment_count != fragment.fragment_count:
            self._on_diagnostic(f"audio fragment count changed: {key}")
            return None

        if frame.parts[fragment.fragment_index] is None:
            if frame.total_bytes + len(fragment.payload) > ADPCM_FRAME_BYTES:
                self._frames.pop(key, None)
                self._on_diagnostic(f"audio frame exceeds ADPCM payload limit: {key}")
                return None
            frame.parts[fragment.fragment_index] = bytes(fragment.payload)
            frame.total_bytes += len(fragment.payload)
            frame.received += 1

        if frame.received != frame.fragment_count:
            return None

        self._frames.pop(key, None)
        if frame.total_bytes != ADPCM_FRAME_BYTES:
            self._on_diagnostic(f"incomplete ADPCM frame payload: {key}")
            return None

        self._completed[key] = None
        while len(self._completed) > self.max_frames * 2:
            self._completed.popitem(last=False)

        return AssembledAudioFrame(
            session_id=frame.session_id,
            sequence=frame.sequence,
            payload=b"".join(p for p in frame.parts if p is not None),
        )
