"""PTT 会话状态机单元测试。"""

from __future__ import annotations

import json
import threading
import time
import unittest

from passport_voice.protocol.adpcm import FRAME_PCM_BYTES, FRAME_SAMPLE_COUNT, encode_ima_adpcm_frame
from passport_voice.protocol.ble_v1 import EMPTY_FINAL_SEQUENCE, encode_audio_fragments
from passport_voice.session.manager import SessionManager


def _json_bytes(obj: dict[str, object]) -> bytes:
    return json.dumps(obj, separators=(",", ":")).encode("utf-8")


class SessionManagerTests(unittest.TestCase):
    def _make_manager(self) -> tuple[SessionManager, list[dict[str, object]], list[tuple[int, bytes, int, int]], list[str]]:
        sent: list[dict[str, object]] = []
        completed: list[tuple[int, bytes, int, int]] = []
        actions: list[str] = []

        mgr = SessionManager(
            send_control=lambda payload: (sent.append(json.loads(payload.decode("utf-8"))), True)[1],
            on_session_complete=lambda sid, pcm, dur, miss: completed.append((sid, pcm, dur, miss)),
            on_button_action=actions.append,
            tail_wait_sec=0.08,
            stall_timeout_sec=1.0,
        )
        return mgr, sent, completed, actions

    def _hello(self, mgr: SessionManager) -> None:
        mgr.handle_control(
            _json_bytes(
                {
                    "v": 1,
                    "type": "hello",
                    "device": "ai-passport",
                    "fw": "0.1.0",
                    "codec": "ima-adpcm",
                    "sampleRate": 16000,
                    "channels": 1,
                    "frameMs": 20,
                }
            )
        )

    def test_normal_ptt_with_missing_frame_concealment(self) -> None:
        mgr, sent, completed, _ = self._make_manager()
        self._hello(mgr)
        self.assertEqual(sent[-1], {"v": 1, "type": "host_ready"})

        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_down", "sessionId": 1, "seq": 0}))
        adpcm = encode_ima_adpcm_frame([100] * FRAME_SAMPLE_COUNT)
        # 发送帧 0 和 2，故意丢掉帧 1
        for seq in (0, 2):
            for pkt in encode_audio_fragments(1, seq, adpcm):
                mgr.handle_audio(pkt)
        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_up", "sessionId": 1, "seq": 1, "finalSequence": 3}))

        # 应等待 tail_wait_sec 后以静音补齐缺失的帧 1
        time.sleep(0.18)
        self.assertEqual(len(completed), 1)
        sid, pcm, dur_ms, missing = completed[0]
        self.assertEqual(sid, 1)
        self.assertEqual(missing, 1)
        self.assertEqual(dur_ms, 60)
        self.assertEqual(len(pcm), 3 * FRAME_PCM_BYTES)
        # 中间帧为全 0 静音
        self.assertEqual(pcm[FRAME_PCM_BYTES : 2 * FRAME_PCM_BYTES], b"\x00" * FRAME_PCM_BYTES)
        self.assertEqual(sent[-1]["state"], "processing")

        mgr.mark_processing_finished(1, success=True)
        self.assertEqual(sent[-1]["state"], "success")

    def test_empty_session_and_excessive_packet_loss(self) -> None:
        mgr, sent, completed, _ = self._make_manager()
        self._hello(mgr)

        # 空会话直接回 ready
        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_down", "sessionId": 2, "seq": 0}))
        mgr.handle_control(
            _json_bytes({"v": 1, "type": "ptt_up", "sessionId": 2, "seq": 1, "finalSequence": EMPTY_FINAL_SEQUENCE})
        )
        self.assertEqual(sent[-1]["state"], "ready")
        self.assertEqual(len(completed), 0)

        # 缺帧 > 100 应放弃提交并报 error
        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_down", "sessionId": 3, "seq": 2}))
        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_up", "sessionId": 3, "seq": 3, "finalSequence": 150}))
        time.sleep(0.15)
        self.assertEqual(len(completed), 0)
        self.assertEqual(sent[-1]["state"], "error")

    def test_button_events_idle_and_active_cancel(self) -> None:
        mgr, sent, completed, actions = self._make_manager()
        self._hello(mgr)

        mgr.handle_control(_json_bytes({"v": 1, "type": "button_event", "button": "down", "event": "click"}))
        mgr.handle_control(_json_bytes({"v": 1, "type": "button_event", "button": "ok", "event": "click"}))
        mgr.handle_control(_json_bytes({"v": 1, "type": "button_event", "button": "ok", "event": "long"}))
        self.assertEqual(actions, ["send_enter", "delete_char", "clear_input"])

        # 录音中按 OK 取消
        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_down", "sessionId": 5, "seq": 0}))
        mgr.handle_control(_json_bytes({"v": 1, "type": "button_event", "button": "ok", "event": "click"}))
        self.assertEqual(actions[-1], "session_cancel")
        self.assertEqual(sent[-1]["state"], "error")
        self.assertFalse(mgr.is_busy)
        self.assertEqual(len(completed), 0)

        # device_error 与断连清理
        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_down", "sessionId": 6, "seq": 1}))
        mgr.handle_control(_json_bytes({"v": 1, "type": "device_error", "sessionId": 6, "message": "audio_read"}))
        self.assertFalse(mgr.is_busy)

        done = threading.Event()
        mgr.handle_control(_json_bytes({"v": 1, "type": "ptt_down", "sessionId": 7, "seq": 2}))
        mgr.handle_disconnect()
        self.assertFalse(mgr.handshake_ok)
        self.assertFalse(mgr.is_busy)
        done.set()
        self.assertTrue(done.is_set())


if __name__ == "__main__":
    unittest.main()
