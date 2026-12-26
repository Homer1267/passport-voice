"""Passport Voice 核心应用协调器。"""

from __future__ import annotations

import collections
import queue
import threading
import time
from typing import Any

from .asr.base import StreamingASRSession, TranscriptionResult
from .asr.punctuation import LocalPunctuator
from .asr.registry import ASRManager
from .audio_local.mic_capture import LocalMicRecorder
from .ble.base import BleTransport, ConnectionStatus, DiscoveredDevice, TransportCallbacks
from .ble.bleak_client import BleakPassportTransport
from .ble.simulator import (
    SIMULATOR_DEVICE_ID,
    SIMULATOR_DEVICE_NAME,
    SimulatedPassportTransport,
)
from .config import AppConfig, ConfigStore, get_data_dir, normalize_hotwords
from .input_inject.injector import TextInjector, create_default_injector
from .input_inject.scene_detector import SCENE_LABELS, detect_active_scene
from .optimizer.llm import test_llm_connection
from .optimizer.pipeline import optimize_text
from .optimizer.presets import list_presets
from .optimizer.rules import has_sentence_punctuation, strip_vocal_hesitations
from .session.manager import SessionManager
from .storage.history import HistoryRecord, HistoryStore


class EventBus:
    """线程安全 SSE 事件广播总线。"""

    def __init__(self) -> None:
        self._lock = threading.Lock()
        self._subscribers: list[queue.Queue[dict[str, Any]]] = []

    def subscribe(self) -> queue.Queue[dict[str, Any]]:
        q: queue.Queue[dict[str, Any]] = queue.Queue(maxsize=100)
        with self._lock:
            self._subscribers.append(q)
        return q

    def unsubscribe(self, q: queue.Queue[dict[str, Any]]) -> None:
        with self._lock:
            try:
                self._subscribers.remove(q)
            except ValueError:
                pass

    def publish(self, event_type: str, payload: dict[str, Any]) -> None:
        message = {"type": event_type, "data": payload, "ts": time.time()}
        with self._lock:
            dead: list[queue.Queue[dict[str, Any]]] = []
            for q in self._subscribers:
                try:
                    q.put_nowait(message)
                except queue.Full:
                    dead.append(q)
            for q in dead:
                try:
                    self._subscribers.remove(q)
                except ValueError:
                    pass


class PassportVoiceApp:
    """统筹 BLE、模拟器、PTT 会话、双引擎 ASR、表达优化、历史与上屏。"""

    def __init__(
        self,
        *,
        config_store: ConfigStore | None = None,
        history_store: HistoryStore | None = None,
        asr_manager: ASRManager | None = None,
        punctuator: LocalPunctuator | None = None,
        injector: TextInjector | None = None,
        use_simulator: bool = False,
    ) -> None:
        self.config_store = config_store or ConfigStore()
        self.history_store = history_store or HistoryStore()
        self.asr_manager = asr_manager or ASRManager()
        self.punctuator = punctuator or LocalPunctuator(
            model_dir=self.config_store.get().punctuation_model_dir,
            num_threads=2,
        )
        self.injector = injector or create_default_injector()
        self.mic = LocalMicRecorder()
        self.events = EventBus()

        self._lock = threading.RLock()
        self._status = ConnectionStatus.DISCONNECTED
        self._connected_id: str | None = None
        self._connected_name: str | None = None
        self._last_error: str = ""
        self._discovered: list[DiscoveredDevice] = []
        self._is_recording = False
        self._is_processing = False
        self._simulator_mode = bool(use_simulator)
        self._logs: collections.deque[dict[str, Any]] = collections.deque(maxlen=80)
        self._last_fw: str = ""
        self._battery: dict[str, Any] | None = None
        self._live_partial: str = ""
        self._active_scene: str = self.config_store.get().expression_field.get("active_scene", "private_chat")
        self._active_scene_app: str = ""
        self._asr_loading: bool = False
        self._stream_lock = threading.Lock()
        self._stream_session: StreamingASRSession | None = None
        self._stream_sid: int | None = None
        self._stream_queue: queue.Queue[tuple[str, int, bytes]] = queue.Queue()
        self._stream_stop = threading.Event()
        self._stream_thread: threading.Thread | None = None
        self._stream_done_event = threading.Event()
        self._stream_done_event.set()
        self._stream_final_result: TranscriptionResult | None = None
        self._stream_error: str = ""

        self._session = SessionManager(
            send_control=self._send_control,
            on_ready=self._on_device_ready,
            on_recording_state=self._on_recording_state,
            on_session_start=self._on_stream_start,
            on_audio_chunk=self._on_stream_audio_chunk,
            on_session_cancel=self._on_stream_cancel,
            on_session_complete=self._on_ble_session_complete,
            on_button_action=self._on_button_action,
            on_battery=self._on_battery,
            on_diagnostic=self.log,
        )

        callbacks = TransportCallbacks(
            on_status=self._on_transport_status,
            on_control=self._session.handle_control,
            on_audio=self._session.handle_audio,
            on_discovered=self._on_discovered,
            on_diagnostic=self.log,
        )
        self._ble_transport = BleakPassportTransport(
            callbacks=callbacks,
            get_preferred_device=lambda: self.config_store.get().preferred_device_id,
            get_preferred_device_name=lambda: self.config_store.get().preferred_device_name,
            should_auto_reconnect=lambda: (
                not self._simulator_mode and self.config_store.get().auto_reconnect
            ),
        )
        self._sim_transport = SimulatedPassportTransport(callbacks=callbacks)
        self._started = False

    @property
    def _transport(self) -> BleTransport:
        return self._sim_transport if self._simulator_mode else self._ble_transport

    def start(self) -> None:
        if self._started:
            return
        self._started = True
        self._stream_stop.clear()
        self._stream_thread = threading.Thread(
            target=self._stream_worker_loop,
            name="asr-stream",
            daemon=True,
        )
        self._stream_thread.start()
        if self._simulator_mode:
            self._sim_transport.start()
            self._sim_transport.scan()
            self.log("已启用模拟设备模式（无硬件也能体验快捷配对与 BLE V1 会话）")
        else:
            self._ble_transport.start()
            cfg = self.config_store.get()
            if cfg.preferred_device_id and cfg.auto_reconnect and self._ble_transport.is_available():
                self.log(f"正在尝试自动重连已记住的设备：{cfg.preferred_device_name or cfg.preferred_device_id}")
                self._ble_transport.connect(cfg.preferred_device_id, cfg.preferred_device_name)
        # 后台预热加载本地 ASR 模型，避免首次说话卡在 THINKING
        threading.Thread(target=self._warmup_asr_async, name="asr-warmup", daemon=True).start()

    def _warmup_asr_async(self) -> None:
        cfg = self.config_store.get()
        with self._lock:
            self._asr_loading = True
        self._emit_state()
        try:
            self.log(f"正在后台预加载轻量 CPU 流式预览模型 ({cfg.asr_engine})…")
            self.asr_manager.warmup(cfg)
            self.log(f"本地实时预览模型已就绪 ({cfg.asr_engine})")
        except Exception as exc:
            self.log(f"模型预加载跳过：{exc}", level="warn")
        try:
            if self.asr_manager.warmup_refine(cfg):
                self.log("高精度终稿引擎 SenseVoiceSmall 已就绪（结束后全局重识别）")
        except Exception as exc:
            self.log(f"高精度终稿引擎预加载跳过：{exc}", level="warn")
        try:
            if self.punctuator.warmup():
                self.log("辅助 CPU 标点恢复模型已就绪")
        except Exception as exc:
            self.log(f"标点模型预加载跳过：{exc}", level="warn")
        finally:
            with self._lock:
                self._asr_loading = False
            self._emit_state()

    def stop(self) -> None:
        if not self._started:
            return
        self._started = False
        self._stream_stop.set()
        self._stream_queue.put(("stop", 0, b""))
        if self._stream_thread and self._stream_thread.is_alive():
            self._stream_thread.join(timeout=2.0)
        try:
            if self.mic.is_recording:
                self.mic.stop()
        except Exception:
            pass
        self._sim_transport.stop()
        self._ble_transport.stop()
        self.asr_manager.unload()
        self.punctuator.unload()
        self.history_store.close()

    def log(self, message: str, level: str = "info") -> None:
        entry = {"ts": time.time(), "level": level, "message": str(message)}
        with self._lock:
            self._logs.append(entry)
        self.events.publish("log", entry)

    def _send_control(self, payload: bytes) -> bool:
        return self._transport.send_control(payload)

    def _on_transport_status(
        self,
        status: ConnectionStatus,
        device_id: str | None,
        device_name: str | None,
        error: str | None,
    ) -> None:
        with self._lock:
            self._status = status
            self._connected_id = device_id
            self._connected_name = device_name
            self._last_error = error or ""
            if status in (ConnectionStatus.DISCONNECTED, ConnectionStatus.ERROR):
                self._last_fw = ""
                self._is_processing = False
                self._battery = None
        if status == ConnectionStatus.DISCONNECTED:
            self._session.handle_disconnect()
        self._emit_state()

    def _on_device_ready(self, hello: dict[str, object]) -> None:
        with self._lock:
            self._status = ConnectionStatus.READY
            self._last_fw = str(hello.get("fw", ""))
        self._emit_state()

    def _on_battery(self, info: dict[str, object]) -> None:
        with self._lock:
            self._battery = {
                "soc": int(info.get("soc", -1)),
                "mv": int(info.get("mv", -1)),
                "charging": bool(info.get("charging", False)),
                "usb": bool(info.get("usb", False)),
                "updatedAt": time.time(),
            }
        self._emit_state()

    def _on_discovered(self, devices: list[DiscoveredDevice]) -> None:
        with self._lock:
            self._discovered = list(devices)
        self._emit_state()

    def _on_recording_state(self, recording: bool, session_id: int | None) -> None:
        del session_id
        with self._lock:
            self._is_recording = recording
        self._emit_state()

    def _on_button_action(self, action: str) -> None:
        if action == "session_cancel":
            with self._lock:
                self._is_processing = False
            self.log("已通过设备 OK 键取消当前语音请求")
            self._emit_state()
            return
        cfg = self.config_store.get()
        if cfg.auto_paste:
            ok = self.injector.perform_action(action)
            self.log(f"已执行硬件按键动作：{action}" + ("" if ok else "（执行失败）"))
        else:
            self.log(f"收到硬件按键动作：{action}（当前已暂停自动上屏/按键注入）")

    # ---------- 实时流式识别工作线程 ----------

    def _detect_scene_for_session(self) -> tuple[str, str]:
        cfg = self.config_store.get()
        ef = cfg.expression_field if isinstance(cfg.expression_field, dict) else {}
        fallback = str(ef.get("active_scene") or "private_chat")
        if not ef.get("enabled", True):
            return fallback, ""
        return detect_active_scene(default_scene=fallback)

    def _set_live_partial(self, text: str, *, active: bool) -> None:
        with self._lock:
            self._live_partial = text
            scene = self._active_scene
        self.events.publish(
            "partial",
            {
                "text": text,
                "active": active,
                "scene": scene,
                "sceneLabel": SCENE_LABELS.get(scene, "私人聊天"),
            },
        )

    def _on_stream_start(self, session_id: int) -> None:
        scene, app_label = self._detect_scene_for_session()
        with self._lock:
            self._active_scene = scene
            self._active_scene_app = app_label
        self._stream_done_event.clear()
        self._stream_final_result = None
        self._stream_error = ""
        self._set_live_partial("", active=True)
        self._stream_queue.put(("start", session_id, b""))

    def _on_stream_audio_chunk(self, session_id: int, pcm_bytes: bytes) -> None:
        if pcm_bytes:
            self._stream_queue.put(("chunk", session_id, pcm_bytes))

    def _on_stream_cancel(self, session_id: int) -> None:
        self._stream_queue.put(("cancel", session_id, b""))
        self._set_live_partial("", active=False)

    def _stream_worker_loop(self) -> None:
        while not self._stream_stop.is_set():
            try:
                kind, sid, data = self._stream_queue.get(timeout=0.5)
            except queue.Empty:
                continue
            if kind == "stop":
                break
            if kind == "start":
                with self._stream_lock:
                    if self._stream_session is not None:
                        self._stream_session.cancel()
                        self._stream_session = None
                    self._stream_sid = sid
                    self._stream_final_result = None
                    self._stream_error = ""
                try:
                    cfg = self.config_store.get()
                    sess = self.asr_manager.create_streaming_session(cfg)
                    with self._stream_lock:
                        if self._stream_sid == sid:
                            self._stream_session = sess
                except Exception as exc:
                    self._stream_error = str(exc)
                    self.log(f"流式识别初始化提示：{exc}", level="warn")
                continue

            if kind == "chunk":
                with self._stream_lock:
                    sess = self._stream_session if self._stream_sid == sid else None
                if sess is not None:
                    try:
                        partial = sess.feed(data)
                        if partial is not None:
                            self._set_live_partial(partial, active=True)
                    except Exception as exc:
                        self._stream_error = str(exc)
                        self.log(f"流式解码异常：{exc}", level="warn")
                continue

            if kind == "cancel":
                with self._stream_lock:
                    if self._stream_sid == sid or sid == -1:
                        if self._stream_session is not None:
                            self._stream_session.cancel()
                            self._stream_session = None
                        self._stream_sid = None
                self._stream_done_event.set()
                continue

            if kind == "finish":
                res: TranscriptionResult | None = None
                with self._stream_lock:
                    sess = self._stream_session if self._stream_sid == sid else None
                    if self._stream_sid == sid:
                        self._stream_session = None
                        self._stream_sid = None
                if sess is not None:
                    try:
                        res = sess.finish()
                    except Exception as exc:
                        self._stream_error = str(exc)
                        self.log(f"流式收尾解码异常：{exc}", level="error")
                self._stream_final_result = res
                self._stream_done_event.set()

    def _on_ble_session_complete(
        self,
        session_id: int,
        pcm_bytes: bytes,
        duration_ms: int,
        missing_frames: int,
    ) -> None:
        del missing_frames
        with self._lock:
            self._is_processing = True
        self._emit_state()
        try:
            self._stream_queue.put(("finish", session_id, b""))
            self._stream_done_event.wait(timeout=15.0)
            pre_res = self._stream_final_result
            self._stream_final_result = None
            self._run_asr_and_optimize(
                pcm_bytes=pcm_bytes,
                duration_ms=duration_ms,
                source="simulator" if self._simulator_mode else "ble",
                ble_session_id=session_id,
                precomputed_asr=pre_res,
            )
        finally:
            self._set_live_partial("", active=False)
            with self._lock:
                self._is_processing = False
            self._emit_state()

    def _run_asr_and_optimize(
        self,
        *,
        pcm_bytes: bytes,
        duration_ms: int,
        source: str,
        ble_session_id: int | None = None,
        precomputed_asr: TranscriptionResult | None = None,
    ) -> HistoryRecord | None:
        cfg = self.config_store.get()
        try:
            if (
                cfg.asr_engine == "sherpa-streaming"
                and cfg.enable_offline_refine
                and len(pcm_bytes) >= 6400
            ):
                # 两阶段识别：说话期间流式仅作实时预览，说完后由 SenseVoiceSmall 全局高精度重识别
                try:
                    refined = self.asr_manager.refine_transcribe(pcm_bytes, cfg)
                except Exception as refine_exc:
                    self.log(f"高精度终稿回退至流式结果：{refine_exc}", level="warn")
                    refined = None
                if refined is not None and refined.text.strip():
                    asr_res = refined
                elif precomputed_asr is not None:
                    asr_res = precomputed_asr
                else:
                    asr_res = self.asr_manager.transcribe(pcm_bytes, cfg)
            elif precomputed_asr is not None:
                asr_res = precomputed_asr
            else:
                asr_res = self.asr_manager.transcribe(pcm_bytes, cfg)
        except Exception as exc:
            self.log(f"本地语音识别失败：{exc}", level="error")
            if ble_session_id is not None:
                self._session.mark_processing_finished(ble_session_id, success=False, error_message="asr_error")
            return None

        if not asr_res.text.strip():
            self.log("未识别到有效语音内容")
            if ble_session_id is not None:
                self._session.mark_processing_finished(ble_session_id, success=True)
            return None

        raw_asr_text = asr_res.text.strip()
        punct_ms = 0
        punctuated_text = raw_asr_text
        # SenseVoiceSmall 原生带标点与 ITN；仅当结果缺少句中/句末标点时调用辅助 CT-Transformer 补标点
        if not has_sentence_punctuation(raw_asr_text):
            punct_input = strip_vocal_hesitations(raw_asr_text) if cfg.enable_rule_clean else raw_asr_text
            punctuated_text, punct_ms = self.punctuator.add_punctuation(punct_input)

        with self._lock:
            session_scene = self._active_scene
        ef = cfg.expression_field if isinstance(cfg.expression_field, dict) else {}
        use_ef = bool(ef.get("enabled", True))

        opt_res = optimize_text(
            punctuated_text,
            cfg,
            scene_override=session_scene if use_ef else None,
        )
        if opt_res.llm_error:
            self.log(f"LLM 润色降级：{opt_res.llm_error}", level="warn")

        total_opt_ms = punct_ms + opt_res.opt_ms
        scene_label = SCENE_LABELS.get(opt_res.scene or session_scene, "私人聊天")

        record = self.history_store.add(
            source=source,
            engine=asr_res.engine or cfg.asr_engine,
            preset=opt_res.preset,
            raw_text=raw_asr_text,
            rule_text=opt_res.rule_text,
            final_text=opt_res.final_text,
            llm_used=opt_res.llm_used,
            duration_ms=asr_res.duration_ms or duration_ms,
            asr_ms=asr_res.asr_ms,
            opt_ms=total_opt_ms,
        )
        rec_dict = record.to_dict()
        rec_dict["scene"] = opt_res.scene or session_scene
        rec_dict["sceneLabel"] = scene_label
        self.events.publish("history", rec_dict)

        pasted = False
        if cfg.auto_paste and opt_res.final_text:
            pasted = self.injector.paste_text(
                opt_res.final_text,
                restore_clipboard=cfg.restore_clipboard,
            )
            self.events.publish(
                "capsule_done",
                {
                    "text": opt_res.final_text,
                    "pasted": pasted,
                    "scene": opt_res.scene or session_scene,
                    "sceneLabel": scene_label,
                },
            )
        else:
            self.events.publish(
                "capsule_done",
                {
                    "text": opt_res.final_text,
                    "pasted": False,
                    "scene": opt_res.scene or session_scene,
                    "sceneLabel": scene_label,
                },
            )

        self.log(
            f"转写完成（{record.asr_ms}ms ASR / {punct_ms}ms 标点 / {opt_res.opt_ms}ms 优化"
            + (f"，已输入·{scene_label}" if pasted else f"，未自动上屏·{scene_label}")
            + f"）：{record.final_text[:48]}"
        )
        if ble_session_id is not None:
            self._session.mark_processing_finished(ble_session_id, success=True)
        return record

    # ---------- 快捷配对 ----------

    def scan_devices(self, timeout: float = 4.0) -> list[dict[str, Any]]:
        devices = self._transport.scan(timeout=timeout)
        return [d.to_dict() for d in devices]

    def connect_device(self, device_id: str, device_name: str | None = None) -> dict[str, Any]:
        target_id = str(device_id or "").strip()
        if not target_id:
            raise ValueError("device_id 不能为空")
        resolved_name = device_name
        if not resolved_name:
            for d in self._discovered:
                if d.device_id == target_id:
                    resolved_name = d.name
                    break
        if target_id == SIMULATOR_DEVICE_ID and not self._simulator_mode:
            self.set_simulator_mode(True)
        # 快捷配对：连接同时记住首选设备，但不存储任何账号信息
        self.config_store.update(
            {
                "preferred_device_id": target_id,
                "preferred_device_name": resolved_name or "AI Passport",
            }
        )
        self._transport.connect(target_id, resolved_name)
        self._emit_state()
        return self.get_state()

    def forget_device(self) -> dict[str, Any]:
        self.config_store.update(
            {
                "preferred_device_id": None,
                "preferred_device_name": None,
            }
        )
        self._transport.disconnect()
        self.log("已忘记并断开首选设备")
        self._emit_state()
        return self.get_state()

    def set_simulator_mode(self, enabled: bool) -> dict[str, Any]:
        enabled = bool(enabled)
        if enabled == self._simulator_mode:
            return self.get_state()
        self._transport.disconnect()
        self._simulator_mode = enabled
        if enabled:
            self._sim_transport.start()
            devices = self._sim_transport.scan()
            self._on_discovered(devices)
            self.log("已切换到模拟设备模式")
        else:
            self._ble_transport.start()
            self._on_discovered([])
            self.log("已切换回真实蓝牙模式")
        self._emit_state()
        return self.get_state()

    def simulator_send_ptt(self, duration_frames: int = 20, drop_frames: list[int] | None = None) -> int:
        if not self._simulator_mode:
            self.set_simulator_mode(True)
        if self._status != ConnectionStatus.READY:
            self.connect_device(SIMULATOR_DEVICE_ID, SIMULATOR_DEVICE_NAME)
        import math
        from .protocol.adpcm import FRAME_SAMPLE_COUNT

        count = max(1, min(300, int(duration_frames)))
        samples = [
            int(5000 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0))
            for i in range(count * FRAME_SAMPLE_COUNT)
        ]
        drop = set(int(x) for x in (drop_frames or []))
        return self._sim_transport.emit_ptt_pcm(samples, drop_sequences=drop)

    def simulator_send_button(self, button: str, event: str = "click") -> None:
        if not self._simulator_mode:
            raise RuntimeError("请先启用模拟设备模式")
        self._sim_transport.emit_button(button, event, duration_ms=650 if event == "long" else 0)

    # ---------- 本机麦克风测试 ----------

    def start_local_mic(self) -> None:
        mic_sid = -100
        self._on_stream_start(mic_sid)
        self.mic.start(on_chunk=lambda chunk: self._on_stream_audio_chunk(mic_sid, chunk))
        with self._lock:
            self._is_recording = True
        self.log("开始本机麦克风实时录音测试…")
        self._emit_state()

    def stop_local_mic(self) -> dict[str, Any]:
        mic_sid = -100
        pcm_bytes, duration_ms = self.mic.stop()
        with self._lock:
            self._is_recording = False
            self._is_processing = True
        self._emit_state()
        try:
            self._stream_queue.put(("finish", mic_sid, b""))
            self._stream_done_event.wait(timeout=15.0)
            pre_res = self._stream_final_result
            self._stream_final_result = None
            record = self._run_asr_and_optimize(
                pcm_bytes=pcm_bytes,
                duration_ms=duration_ms,
                source="mic",
                precomputed_asr=pre_res,
            )
            return {
                "ok": record is not None,
                "durationMs": duration_ms,
                "record": record.to_dict() if record else None,
            }
        finally:
            self._set_live_partial("", active=False)
            with self._lock:
                self._is_processing = False
            self._emit_state()

    # ---------- 配置 / 热词 / 表达优化 / 历史 ----------

    def update_config(self, patch: dict[str, Any]) -> dict[str, Any]:
        old_cfg = self.config_store.get()
        new_cfg = self.config_store.update(patch)
        if old_cfg.punctuation_model_dir != new_cfg.punctuation_model_dir:
            self.punctuator.set_model_dir(new_cfg.punctuation_model_dir)
            threading.Thread(target=self.punctuator.warmup, name="punct-warmup", daemon=True).start()
        if (
            old_cfg.asr_engine != new_cfg.asr_engine
            or old_cfg.streaming_model_dir != new_cfg.streaming_model_dir
            or old_cfg.whisper_model != new_cfg.whisper_model
            or old_cfg.whisper_device != new_cfg.whisper_device
            or old_cfg.sherpa_model_dir != new_cfg.sherpa_model_dir
            or old_cfg.enable_offline_refine != new_cfg.enable_offline_refine
        ):
            self.asr_manager.unload()
            self.log(f"已更新本地识别引擎配置：{new_cfg.asr_engine}，正在后台预加载…")
            threading.Thread(target=self._warmup_asr_async, name="asr-warmup", daemon=True).start()
        if isinstance(new_cfg.expression_field, dict) and "active_scene" in new_cfg.expression_field:
            with self._lock:
                self._active_scene = str(new_cfg.expression_field["active_scene"])
        self._emit_state()
        return new_cfg.to_public_dict()

    def get_hotwords(self) -> list[dict[str, Any]]:
        return self.config_store.get().hotwords

    def set_hotwords(self, raw_hotwords: Any) -> list[dict[str, Any]]:
        cleaned = normalize_hotwords(raw_hotwords)
        self.config_store.update({"hotwords": cleaned})
        self._emit_state()
        return cleaned

    def preview_optimize(
        self,
        text: str,
        *,
        preset: str | None = None,
        use_llm: bool | None = None,
        save_history: bool = False,
    ) -> dict[str, Any]:
        cfg = self.config_store.get()
        result = optimize_text(text, cfg, preset_override=preset, force_llm=use_llm)
        if save_history and result.final_text:
            rec = self.history_store.add(
                source="playground",
                engine="text",
                preset=result.preset,
                raw_text=result.raw_text,
                rule_text=result.rule_text,
                final_text=result.final_text,
                llm_used=result.llm_used,
                opt_ms=result.opt_ms,
            )
            self.events.publish("history", rec.to_dict())
        return result.to_dict()

    def test_llm(self, override: dict[str, Any] | None = None) -> dict[str, Any]:
        cfg = self.config_store.get()
        params = override or {}
        base_url = str(params.get("llm_base_url") or cfg.llm_base_url)
        model = str(params.get("llm_model") or cfg.llm_model)
        api_key = str(params.get("llm_api_key") or cfg.llm_api_key)
        return test_llm_connection(base_url=base_url, model=model, api_key=api_key)

    def preview_capsule(self) -> None:
        with self._lock:
            scene = self._active_scene
        self.events.publish(
            "capsule_preview",
            {
                "scene": scene,
                "sceneLabel": SCENE_LABELS.get(scene, "私人聊天"),
            },
        )

    def inject_history_record(self, record_id: int) -> bool:
        rec = self.history_store.get(record_id)
        if rec is None or not rec.final_text:
            return False
        cfg = self.config_store.get()
        ok = self.injector.paste_text(rec.final_text, restore_clipboard=cfg.restore_clipboard)
        self.log(f"已重新上屏历史记录 #{record_id}")
        return ok

    def get_state(self) -> dict[str, Any]:
        cfg = self.config_store.get()
        with self._lock:
            status = self._status.value
            device_id = self._connected_id
            device_name = self._connected_name
            last_error = self._last_error
            last_fw = self._last_fw
            battery = dict(self._battery) if self._battery else None
            discovered = [d.to_dict() for d in self._discovered]
            is_recording = self._is_recording
            is_processing = self._is_processing
            live_partial = self._live_partial
            active_scene = self._active_scene
            active_scene_app = self._active_scene_app
            asr_loading = self._asr_loading
            logs = list(self._logs)[-25:]

        asr_caps = self.asr_manager.get_capabilities(cfg)
        asr_caps["punctuation"] = self.punctuator.get_status()

        return {
            "status": status,
            "deviceId": device_id,
            "deviceName": device_name,
            "firmware": last_fw,
            "battery": battery,
            "lastError": last_error,
            "discoveredDevices": discovered,
            "isRecording": is_recording,
            "isProcessing": is_processing,
            "livePartial": live_partial,
            "activeScene": active_scene,
            "activeSceneLabel": SCENE_LABELS.get(active_scene, "私人聊天"),
            "activeSceneApp": active_scene_app,
            "asrLoading": asr_loading,
            "simulatorMode": self._simulator_mode,
            "bleAvailable": self._ble_transport.is_available(),
            "micAvailable": self.mic.is_available(),
            "micRecording": self.mic.is_recording,
            "dataDir": str(get_data_dir()),
            "asr": asr_caps,
            "presets": list_presets(),
            "config": cfg.to_public_dict(),
            "logs": logs,
        }

    def _emit_state(self) -> None:
        self.events.publish("state", self.get_state())
