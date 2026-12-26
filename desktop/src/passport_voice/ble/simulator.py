"""虚拟 AI Passport BLE 外设模拟器（严格走真实 V1 控制消息与 IMA ADPCM 分片协议）。"""

from __future__ import annotations

import json
import math
import threading
import time
from typing import Sequence

from ..protocol.adpcm import FRAME_SAMPLE_COUNT, encode_ima_adpcm_frame
from ..protocol.ble_v1 import (
    EMPTY_FINAL_SEQUENCE,
    encode_audio_fragments,
    parse_control_message,
)
from .base import BleTransport, ConnectionStatus, DiscoveredDevice, TransportCallbacks

SIMULATOR_DEVICE_ID = "SIM-0000-0000-0000-PASSPORT"
SIMULATOR_DEVICE_NAME = "Passport Voice (模拟设备)"


class SimulatedPassportTransport(BleTransport):
    """在无物理硬件时完整模拟一台 AI Passport 外设，用于开发测试与功能演示。"""

    def __init__(self, callbacks: TransportCallbacks) -> None:
        self._cb = callbacks
        self._lock = threading.Lock()
        self._connected = False
        self._session_counter = 100
        self._control_seq = 0
        self._active_session_id: int | None = None
        self._last_host_state = "ready"
        self.sent_control_history: list[dict[str, object]] = []

    def is_available(self) -> bool:
        return True

    def start(self) -> None:
        pass

    def stop(self) -> None:
        self.disconnect()

    def scan(self, timeout: float = 0.2) -> list[DiscoveredDevice]:
        device = DiscoveredDevice(
            device_id=SIMULATOR_DEVICE_ID,
            name=SIMULATOR_DEVICE_NAME,
            rssi=-38,
            last_seen=time.time(),
            is_simulated=True,
        )
        self._cb.on_discovered([device])
        return [device]

    def connect(self, device_id: str, device_name: str | None = None) -> None:
        with self._lock:
            self._connected = True
            self._active_session_id = None
        name = device_name or SIMULATOR_DEVICE_NAME
        self._cb.on_status(ConnectionStatus.CONNECTED, device_id, name, None)
        hello = {
            "v": 1,
            "type": "hello",
            "device": "ai-passport",
            "fw": "0.1.0-sim",
            "codec": "ima-adpcm",
            "sampleRate": 16000,
            "channels": 1,
            "frameMs": 20,
        }
        self._cb.on_control(json.dumps(hello, separators=(",", ":")).encode("utf-8"))
        self.emit_battery(soc=86, mv=4045, charging=True, usb=True)
        self._cb.on_diagnostic("已连接模拟 AI Passport 设备（走真实 BLE V1 + ADPCM 协议）")

    def emit_battery(self, *, soc: int, mv: int, charging: bool = False, usb: bool = False) -> None:
        if not self._connected:
            return
        msg = {
            "v": 1,
            "type": "battery",
            "soc": int(soc),
            "mv": int(mv),
            "charging": bool(charging),
            "usb": bool(usb),
        }
        raw = json.dumps(msg, separators=(",", ":")).encode("utf-8")
        parse_control_message(raw)
        self._cb.on_control(raw)

    def disconnect(self) -> None:
        with self._lock:
            was_connected = self._connected
            self._connected = False
            self._active_session_id = None
        if was_connected:
            self._cb.on_status(ConnectionStatus.DISCONNECTED, None, None, None)

    def send_control(self, payload: bytes) -> bool:
        if not self._connected:
            return False
        msg = json.loads(payload.decode("utf-8"))
        with self._lock:
            self.sent_control_history.append(msg)
            if msg.get("type") == "host_state":
                self._last_host_state = str(msg.get("state", "ready"))
                if self._last_host_state in ("ready", "success", "error"):
                    self._active_session_id = None
        return True

    @property
    def last_host_state(self) -> str:
        with self._lock:
            return self._last_host_state

    def emit_button(self, button: str, event: str = "click", duration_ms: int = 0) -> None:
        if not self._connected:
            raise RuntimeError("模拟设备尚未连接")
        with self._lock:
            seq = self._control_seq
            self._control_seq += 1
        msg = {
            "v": 1,
            "type": "button_event",
            "button": button,
            "event": event,
            "durationMs": duration_ms,
            "seq": seq,
        }
        raw = json.dumps(msg, separators=(",", ":")).encode("utf-8")
        parse_control_message(raw)
        self._cb.on_control(raw)

    def emit_ptt_pcm(
        self,
        pcm_samples: Sequence[int] | None = None,
        *,
        drop_sequences: set[int] | None = None,
        fragment_payload_size: int = 166,
    ) -> int:
        """发送一次完整的 ptt_down -> ADPCM 音频帧 -> ptt_up 会话。"""
        if not self._connected:
            raise RuntimeError("模拟设备尚未连接")
        if pcm_samples is None:
            # 默认生成 0.4 秒 440Hz 柔和正弦波作为测试音频
            total = FRAME_SAMPLE_COUNT * 20
            pcm_samples = [
                int(6000 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0))
                for i in range(total)
            ]

        with self._lock:
            self._session_counter += 1
            session_id = self._session_counter
            down_seq = self._control_seq
            self._control_seq += 1
            self._active_session_id = session_id

        down_msg = {"v": 1, "type": "ptt_down", "sessionId": session_id, "seq": down_seq}
        self._cb.on_control(json.dumps(down_msg, separators=(",", ":")).encode("utf-8"))

        drop = drop_sequences or set()
        frame_count = len(pcm_samples) // FRAME_SAMPLE_COUNT
        for audio_seq in range(frame_count):
            if audio_seq in drop:
                continue
            chunk = pcm_samples[audio_seq * FRAME_SAMPLE_COUNT : (audio_seq + 1) * FRAME_SAMPLE_COUNT]
            adpcm = encode_ima_adpcm_frame(chunk)
            packets = encode_audio_fragments(
                session_id,
                audio_seq,
                adpcm,
                max_payload_per_fragment=fragment_payload_size,
            )
            for pkt in packets:
                self._cb.on_audio(pkt)

        with self._lock:
            up_seq = self._control_seq
            self._control_seq += 1
        final_seq = frame_count if frame_count > 0 else EMPTY_FINAL_SEQUENCE
        up_msg = {
            "v": 1,
            "type": "ptt_up",
            "sessionId": session_id,
            "seq": up_seq,
            "finalSequence": final_seq,
        }
        self._cb.on_control(json.dumps(up_msg, separators=(",", ":")).encode("utf-8"))
        return session_id
