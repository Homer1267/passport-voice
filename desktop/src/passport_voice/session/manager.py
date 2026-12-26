"""AI Passport BLE V1 PTT 会话状态机。

对齐 docs/ai-passport-ble-protocol.zh_CN.md 与 vokie-plugin/worker/index.mjs：
- hello 握手确认（重发 host_ready 不破坏活跃会话）
- ptt_down/音频帧重组/ADPCM 解码/丢包静音补帧（上限 100 帧）
- ptt_up 尾帧等待（最多 500ms）与空会话（0xFFFFFFFF）直接复位
- 实体键动作映射：down/click -> send_enter，ok/click -> cancel|delete_char，ok/long -> cancel|clear_input
- 3 秒无音频停滞检测、5 分钟（15,000 帧）时长上限、device_error 与断连安全清理
"""

from __future__ import annotations

import threading
import time
from dataclasses import dataclass, field
from typing import Callable

from ..protocol.adpcm import (
    FRAME_SAMPLE_COUNT,
    decode_ima_adpcm_frame_pcm_bytes,
    silence_frame_pcm,
)
from ..protocol.ble_v1 import (
    AUDIO_STALL_TIMEOUT_MS,
    EMPTY_FINAL_SEQUENCE,
    MAX_AUDIO_SEQUENCES_PER_SESSION,
    MAX_MISSING_AUDIO_FRAMES,
    TAIL_WAIT_MS,
    AudioFrameAssembler,
    encode_host_ready,
    encode_host_state,
    parse_audio_fragment,
    parse_control_message,
)


@dataclass
class _ActiveSession:
    session_id: int
    started_at: float
    last_audio_at: float
    frames: dict[int, bytes] = field(default_factory=dict)
    final_sequence: int | None = None
    ptt_up_received: bool = False
    max_sequence_seen: int = -1
    next_stream_seq: int = 0
    missing_recovered: int = 0
    tail_timer: threading.Timer | None = None


class SessionManager:
    """将 BLE V1 控制/音频流转为干净的 16kHz PCM 会话与实体按键事件。"""

    def __init__(
        self,
        *,
        send_control: Callable[[bytes], bool],
        on_ready: Callable[[dict[str, object]], None] | None = None,
        on_recording_state: Callable[[bool, int | None], None] | None = None,
        on_session_start: Callable[[int], None] | None = None,
        on_audio_chunk: Callable[[int, bytes], None] | None = None,
        on_session_cancel: Callable[[int], None] | None = None,
        on_session_complete: Callable[[int, bytes, int, int], None] | None = None,
        on_button_action: Callable[[str], None] | None = None,
        on_battery: Callable[[dict[str, object]], None] | None = None,
        on_diagnostic: Callable[[str], None] | None = None,
        tail_wait_sec: float = TAIL_WAIT_MS / 1000.0,
        stall_timeout_sec: float = AUDIO_STALL_TIMEOUT_MS / 1000.0,
    ) -> None:
        self._send_control = send_control
        self._on_ready = on_ready or (lambda _info: None)
        self._on_recording_state = on_recording_state or (lambda _rec, _sid: None)
        self._on_session_start = on_session_start or (lambda _sid: None)
        self._on_audio_chunk = on_audio_chunk or (lambda _sid, _pcm: None)
        self._on_session_cancel = on_session_cancel or (lambda _sid: None)
        self._on_session_complete = on_session_complete or (lambda _sid, _pcm, _dur, _miss: None)
        self._on_button_action = on_button_action or (lambda _act: None)
        self._on_battery = on_battery or (lambda _info: None)
        self._on_diagnostic = on_diagnostic or (lambda _msg: None)
        self._tail_wait_sec = float(tail_wait_sec)
        self._stall_timeout_sec = float(stall_timeout_sec)

        self._lock = threading.RLock()
        self._assembler = AudioFrameAssembler(on_diagnostic=self._on_diagnostic)
        self._active: _ActiveSession | None = None
        self._processing_session_id: int | None = None
        self._handshake_ok = False
        self._stall_timer: threading.Timer | None = None
        self._last_hello: dict[str, object] | None = None

    @property
    def is_recording(self) -> bool:
        with self._lock:
            return self._active is not None and not self._active.ptt_up_received

    @property
    def is_processing(self) -> bool:
        with self._lock:
            return self._processing_session_id is not None

    @property
    def is_busy(self) -> bool:
        with self._lock:
            return self._active is not None or self._processing_session_id is not None

    @property
    def handshake_ok(self) -> bool:
        with self._lock:
            return self._handshake_ok

    def mark_processing_finished(self, session_id: int, *, success: bool, error_message: str | None = None) -> None:
        """上层完成识别/优化/上屏后调用，回传设备终态。"""
        with self._lock:
            if self._processing_session_id == session_id:
                self._processing_session_id = None
        if success:
            self._send_control(encode_host_state("success"))
        else:
            self._send_control(encode_host_state("error", error_message or "asr_error"))

    def handle_disconnect(self) -> None:
        """断连时取消活动会话并重置状态。"""
        cancelled_sid: int | None = None
        with self._lock:
            self._handshake_ok = False
            self._last_hello = None
            if self._active is not None:
                cancelled_sid = self._active.session_id
                self._cancel_timers_unlocked(self._active)
                self._active = None
            self._processing_session_id = None
            self._assembler.reset()
        if cancelled_sid is not None:
            self._on_session_cancel(cancelled_sid)
            self._on_recording_state(False, cancelled_sid)
            self._on_diagnostic(f"连接断开，已取消未完成的语音会话 {cancelled_sid}")

    def handle_control(self, data: bytes) -> None:
        try:
            msg = parse_control_message(data)
        except ValueError as exc:
            self._on_diagnostic(f"忽略非法控制消息：{exc}")
            return

        msg_type = msg.get("type")
        if msg_type == "hello":
            self._handle_hello(msg)
        elif msg_type == "ptt_down":
            self._handle_ptt_down(int(msg["sessionId"]))
        elif msg_type == "ptt_up":
            self._handle_ptt_up(int(msg["sessionId"]), int(msg["finalSequence"]))
        elif msg_type == "button_event":
            self._handle_button_event(str(msg["button"]), str(msg["event"]))
        elif msg_type == "battery":
            self._on_battery(
                {
                    "soc": msg["soc"],
                    "mv": msg["mv"],
                    "charging": msg["charging"],
                    "usb": msg["usb"],
                }
            )
        elif msg_type == "device_error":
            self._handle_device_error(int(msg["sessionId"]), str(msg.get("message") or "device_error"))

    def handle_audio(self, data: bytes) -> None:
        try:
            fragment = parse_audio_fragment(data)
        except ValueError as exc:
            self._on_diagnostic(f"忽略非法音频分片：{exc}")
            return

        with self._lock:
            session = self._active
            if session is None or fragment.session_id != session.session_id:
                return
            frame = self._assembler.push(fragment)
            if frame is None:
                return
            if frame.sequence >= MAX_AUDIO_SEQUENCES_PER_SESSION:
                self._abort_session_unlocked("session_too_long")
                return
            try:
                pcm_bytes = decode_ima_adpcm_frame_pcm_bytes(frame.payload)
            except ValueError as exc:
                self._on_diagnostic(f"ADPCM 解码失败 (seq={frame.sequence})：{exc}")
                return

            session.frames[frame.sequence] = pcm_bytes
            session.last_audio_at = time.monotonic()
            if frame.sequence > session.max_sequence_seen:
                session.max_sequence_seen = frame.sequence

            # 将连续就绪的音频帧实时顺序推给流式 ASR（若乱序超过 4 帧则自动补静音防止阻塞）
            stream_chunks: list[bytes] = []
            silence = silence_frame_pcm()
            while session.next_stream_seq in session.frames:
                stream_chunks.append(session.frames[session.next_stream_seq])
                session.next_stream_seq += 1
            while session.max_sequence_seen - session.next_stream_seq >= 4:
                stream_chunks.append(session.frames.get(session.next_stream_seq, silence))
                session.next_stream_seq += 1
            sid_for_stream = session.session_id

            should_finalize = False
            if session.ptt_up_received and session.final_sequence is not None:
                if self._has_all_expected_frames_unlocked(session):
                    should_finalize = True

            if should_finalize:
                self._finalize_active_unlocked(pre_stream_chunks=stream_chunks)
                return

        for chunk in stream_chunks:
            self._on_audio_chunk(sid_for_stream, chunk)

    def _handle_hello(self, msg: dict[str, object]) -> None:
        with self._lock:
            self._handshake_ok = True
            self._last_hello = dict(msg)
        self._send_control(encode_host_ready())
        self._on_ready(dict(msg))
        self._on_diagnostic(f"BLE V1 握手成功（固件版本 {msg.get('fw')}），已发送 host_ready")

    def _handle_ptt_down(self, session_id: int) -> None:
        now = time.monotonic()
        with self._lock:
            if not self._handshake_ok:
                self._on_diagnostic("握手未完成，忽略 ptt_down")
                return
            if self._processing_session_id is not None:
                self._on_diagnostic("上一条语音仍在处理中，拒绝重叠开始")
                self._send_control(encode_host_state("error", "busy"))
                return
            if self._active is not None:
                self._cancel_timers_unlocked(self._active)
            self._assembler.reset()
            self._active = _ActiveSession(
                session_id=session_id,
                started_at=now,
                last_audio_at=now,
            )
            self._schedule_stall_check_unlocked(session_id)
        self._on_session_start(session_id)
        self._on_recording_state(True, session_id)
        self._on_diagnostic(f"开始录音会话 {session_id}")

    def _handle_ptt_up(self, session_id: int, final_sequence: int) -> None:
        finalize_payload: tuple[int, bytes, int, int] | None = None
        empty_session = False
        with self._lock:
            session = self._active
            if session is None or session.session_id != session_id:
                return
            if final_sequence == EMPTY_FINAL_SEQUENCE:
                self._cancel_timers_unlocked(session)
                self._active = None
                self._assembler.reset()
                empty_session = True
            elif final_sequence > MAX_AUDIO_SEQUENCES_PER_SESSION:
                self._abort_session_unlocked("invalid_final_seq")
                return
            else:
                session.ptt_up_received = True
                session.final_sequence = final_sequence
                self._cancel_stall_timer_unlocked()
                if self._has_all_expected_frames_unlocked(session):
                    finalize_payload = self._pop_and_assemble_unlocked()
                else:
                    # 最多等待 tail_wait_sec 接收已声明的乱序尾帧
                    timer = threading.Timer(self._tail_wait_sec, self._on_tail_timeout, args=(session_id,))
                    timer.daemon = True
                    session.tail_timer = timer
                    timer.start()

        if empty_session:
            self._on_session_cancel(session_id)
            self._on_recording_state(False, session_id)
            self._send_control(encode_host_state("ready"))
            self._on_diagnostic(f"会话 {session_id} 无音频帧，已回到就绪状态")
            return

        if finalize_payload is not None:
            self._dispatch_finalized(*finalize_payload)

    def _handle_button_event(self, button: str, event: str) -> None:
        cancel_action = False
        was_recording_sid: int | None = None
        was_processing = False

        if button == "down" and event == "click":
            self._on_button_action("send_enter")
            return

        if button == "ok" and event in ("click", "long"):
            with self._lock:
                if self._active is not None:
                    was_recording_sid = self._active.session_id
                    self._cancel_timers_unlocked(self._active)
                    self._active = None
                    self._assembler.reset()
                    cancel_action = True
                elif self._processing_session_id is not None:
                    self._processing_session_id = None
                    was_processing = True
                    cancel_action = True

            if cancel_action:
                if was_recording_sid is not None:
                    self._on_session_cancel(was_recording_sid)
                    self._on_recording_state(False, was_recording_sid)
                    self._send_control(encode_host_state("error", "cancelled"))
                elif was_processing:
                    self._on_session_cancel(-1)
                    self._send_control(encode_host_state("ready"))
                self._on_button_action("session_cancel")
                return

            self._on_button_action("delete_char" if event == "click" else "clear_input")

    def _handle_device_error(self, session_id: int, message: str) -> None:
        aborted = False
        with self._lock:
            if self._active is not None and self._active.session_id == session_id:
                self._cancel_timers_unlocked(self._active)
                self._active = None
                self._assembler.reset()
                aborted = True
            elif self._processing_session_id == session_id:
                self._processing_session_id = None
                aborted = True
        if aborted:
            self._on_session_cancel(session_id)
            self._on_recording_state(False, session_id)
            self._on_diagnostic(f"设备报错，已中止会话 {session_id}：{message}")

    def _on_tail_timeout(self, session_id: int) -> None:
        finalize_payload: tuple[int, bytes, int, int] | None = None
        with self._lock:
            if self._active is None or self._active.session_id != session_id:
                return
            finalize_payload = self._pop_and_assemble_unlocked()
        if finalize_payload is not None:
            self._dispatch_finalized(*finalize_payload)

    def _schedule_stall_check_unlocked(self, session_id: int) -> None:
        self._cancel_stall_timer_unlocked()
        interval = max(0.2, min(1.0, self._stall_timeout_sec / 3.0))
        timer = threading.Timer(interval, self._check_stall, args=(session_id,))
        timer.daemon = True
        self._stall_timer = timer
        timer.start()

    def _check_stall(self, session_id: int) -> None:
        aborted = False
        with self._lock:
            session = self._active
            if session is None or session.session_id != session_id or session.ptt_up_received:
                return
            idle_sec = time.monotonic() - session.last_audio_at
            if idle_sec >= self._stall_timeout_sec:
                self._cancel_timers_unlocked(session)
                self._active = None
                self._assembler.reset()
                aborted = True
            else:
                self._schedule_stall_check_unlocked(session_id)
        if aborted:
            self._on_session_cancel(session_id)
            self._on_recording_state(False, session_id)
            self._send_control(encode_host_state("error", "audio_stall"))
            self._on_diagnostic(f"会话 {session_id} 超过 {self._stall_timeout_sec:.1f}s 未收到音频，已自动中止")

    def _cancel_stall_timer_unlocked(self) -> None:
        if self._stall_timer is not None:
            self._stall_timer.cancel()
            self._stall_timer = None

    def _cancel_timers_unlocked(self, session: _ActiveSession) -> None:
        self._cancel_stall_timer_unlocked()
        if session.tail_timer is not None:
            session.tail_timer.cancel()
            session.tail_timer = None

    @staticmethod
    def _has_all_expected_frames_unlocked(session: _ActiveSession) -> bool:
        if session.final_sequence is None:
            return False
        if session.final_sequence == 0:
            return True
        if len(session.frames) < session.final_sequence:
            return False
        return all(seq in session.frames for seq in range(session.final_sequence))

    def _abort_session_unlocked(self, reason: str) -> None:
        session = self._active
        if session is None:
            return
        sid = session.session_id
        self._cancel_timers_unlocked(session)
        self._active = None
        self._assembler.reset()
        # 在锁外调用通知可能会更安全；这里仅排队诊断与发送状态
        threading.Thread(
            target=self._emit_abort,
            args=(sid, reason),
            daemon=True,
        ).start()

    def _emit_abort(self, session_id: int, reason: str) -> None:
        self._on_session_cancel(session_id)
        self._on_recording_state(False, session_id)
        self._send_control(encode_host_state("error", reason))
        self._on_diagnostic(f"会话 {session_id} 已中止：{reason}")

    def _finalize_active_unlocked(self, pre_stream_chunks: list[bytes] | None = None) -> None:
        payload = self._pop_and_assemble_unlocked()
        if payload is not None:
            sid = payload[0]
            if pre_stream_chunks:
                for chunk in pre_stream_chunks:
                    self._on_audio_chunk(sid, chunk)
            threading.Thread(target=self._dispatch_finalized, args=payload, daemon=True).start()

    def _pop_and_assemble_unlocked(self) -> tuple[int, bytes, int, int] | None:
        session = self._active
        if session is None:
            return None
        self._cancel_timers_unlocked(session)
        self._active = None
        self._assembler.reset()

        sid = session.session_id
        expected_count = session.final_sequence if session.final_sequence is not None else (session.max_sequence_seen + 1)
        expected_count = max(0, min(MAX_AUDIO_SEQUENCES_PER_SESSION, expected_count))
        if expected_count == 0:
            self._on_recording_state(False, sid)
            self._send_control(encode_host_state("ready"))
            return None

        missing = 0
        silence = silence_frame_pcm()
        chunks: list[bytes] = []
        for seq in range(expected_count):
            frame_pcm = session.frames.get(seq)
            if frame_pcm is None:
                missing += 1
                if missing > MAX_MISSING_AUDIO_FRAMES:
                    self._on_recording_state(False, sid)
                    self._send_control(encode_host_state("error", "packet_loss"))
                    self._on_diagnostic(
                        f"会话 {sid} 丢包超过上限 ({MAX_MISSING_AUDIO_FRAMES} 帧)，已放弃提交"
                    )
                    return None
                chunks.append(silence)
            else:
                chunks.append(frame_pcm)

        pcm = b"".join(chunks)
        duration_ms = int(expected_count * FRAME_SAMPLE_COUNT * 1000 / 16000)
        self._processing_session_id = sid
        return (sid, pcm, duration_ms, missing)

    def _dispatch_finalized(self, session_id: int, pcm: bytes, duration_ms: int, missing: int) -> None:
        self._on_recording_state(False, session_id)
        self._send_control(encode_host_state("processing"))
        if missing > 0:
            self._on_diagnostic(f"会话 {session_id} 结束（时长 {duration_ms}ms，已用静音补齐 {missing} 帧丢包）")
        else:
            self._on_diagnostic(f"会话 {session_id} 结束（时长 {duration_ms}ms，无丢包）")
        self._on_session_complete(session_id, pcm, duration_ms, missing)
