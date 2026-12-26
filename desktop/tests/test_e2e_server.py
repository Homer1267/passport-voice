"""端到端集成测试：HTTP/SSE API + 模拟设备 + 快捷配对/忘记 + 伪 ASR + 历史记录 + 按键注入。"""

from __future__ import annotations

import json
import os
import tempfile
import time
import unittest
import urllib.request
from pathlib import Path

from passport_voice.app import PassportVoiceApp
from passport_voice.asr.base import TranscriptionResult
from passport_voice.ble.simulator import SIMULATOR_DEVICE_ID
from passport_voice.config import ConfigStore
from passport_voice.input_inject.injector import RecordingInjector
from passport_voice.storage.history import HistoryStore
from passport_voice.web.server import LocalServer


class _FakeStreamingSession:
    def __init__(self) -> None:
        self.chunks = 0

    def feed(self, pcm_bytes: bytes) -> str | None:
        if pcm_bytes:
            self.chunks += 1
        return "嗯那个，周五，不对，改到下周一" if self.chunks >= 2 else None

    def finish(self) -> TranscriptionResult:
        return TranscriptionResult(
            text="嗯那个，周五，不对，改到下周一给 电子工牌 加本地识别。",
            language="zh-en",
            duration_ms=self.chunks * 20,
            asr_ms=8,
            engine="fake-streaming-asr",
            model="test-stream",
        )

    def cancel(self) -> None:
        pass


class _FakeASRManager:
    def get_capabilities(self, cfg: object) -> dict[str, object]:
        return {
            "activeEngine": getattr(cfg, "asr_engine", "sherpa-streaming"),
            "cudaDevices": 0,
            "cudaUsable": False,
            "modelsDir": "/tmp/fake-models",
            "engines": {
                "sherpa-streaming": {"installed": True, "streaming": True, "modelDirFound": True, "loaded": True},
                "faster-whisper": {"installed": True, "streaming": False, "resolvedDevice": "cpu", "resolvedComputeType": "int8"},
                "sherpa-onnx": {"installed": True, "streaming": False, "modelDirFound": True},
            },
        }

    def warmup(self, cfg: object) -> None:
        del cfg

    def warmup_refine(self, cfg: object) -> bool:
        del cfg
        return True

    def refine_transcribe(self, pcm_bytes: bytes, cfg: object) -> TranscriptionResult | None:
        del pcm_bytes, cfg
        return None

    def create_streaming_session(self, cfg: object) -> _FakeStreamingSession:
        del cfg
        return _FakeStreamingSession()

    def transcribe(self, pcm_bytes: bytes, cfg: object) -> TranscriptionResult:
        del cfg
        return TranscriptionResult(
            text="嗯那个，周五，不对，改到下周一给 电子工牌 加本地识别。",
            language="zh",
            duration_ms=int(len(pcm_bytes) / 32),
            asr_ms=12,
            engine="fake-local-asr",
            model="test",
        )

    def unload(self) -> None:
        pass


class EndToEndIntegrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self._tmp = tempfile.TemporaryDirectory()
        self._old_home = os.environ.get("PASSPORT_VOICE_HOME")
        os.environ["PASSPORT_VOICE_HOME"] = self._tmp.name
        base = Path(self._tmp.name)
        self.cfg_store = ConfigStore(base / "config.json")
        self.history_store = HistoryStore(base / "history.db")
        self.injector = RecordingInjector()
        self.app = PassportVoiceApp(
            config_store=self.cfg_store,
            history_store=self.history_store,
            asr_manager=_FakeASRManager(),  # type: ignore[arg-type]
            injector=self.injector,
            use_simulator=True,
        )
        self.app.start()
        self.server = LocalServer(self.app, port=0)
        self.url = self.server.start()

    def tearDown(self) -> None:
        self.server.stop()
        self.app.stop()
        if self._old_home is None:
            os.environ.pop("PASSPORT_VOICE_HOME", None)
        else:
            os.environ["PASSPORT_VOICE_HOME"] = self._old_home
        self._tmp.cleanup()

    def _req(self, method: str, path: str, body: dict[str, object] | None = None) -> dict[str, object]:
        data = json.dumps(body).encode("utf-8") if body is not None else None
        req = urllib.request.Request(
            self.url + path,
            data=data,
            headers={"Content-Type": "application/json"},
            method=method,
        )
        with urllib.request.urlopen(req, timeout=5.0) as resp:
            return json.loads(resp.read().decode("utf-8"))

    def test_quick_pair_ptt_history_and_forget(self) -> None:
        # 1. 静态首页可正常访问且不含账号登录入口
        with urllib.request.urlopen(self.url + "/", timeout=5.0) as resp:
            html = resp.read().decode("utf-8")
        self.assertIn("Passport Voice", html)
        for forbidden_ui in ("注册账号", "Sign in", "立即登录", "密码登录"):
            self.assertNotIn(forbidden_ui, html)

        # 2. 扫描 -> 连接并记住首选设备
        scan_res = self._req("POST", "/api/ble/scan", {"timeout": 0.5})
        devices = scan_res["devices"]
        self.assertEqual(devices[0]["deviceId"], SIMULATOR_DEVICE_ID)  # type: ignore[index]

        conn_res = self._req("POST", "/api/ble/connect", {"deviceId": SIMULATOR_DEVICE_ID})
        self.assertEqual(conn_res["state"]["status"], "ready")  # type: ignore[index]
        self.assertEqual(conn_res["state"]["config"]["preferred_device_id"], SIMULATOR_DEVICE_ID)  # type: ignore[index]
        self.assertEqual(conn_res["state"]["battery"]["soc"], 86)  # type: ignore[index]
        self.assertTrue(conn_res["state"]["battery"]["charging"])  # type: ignore[index]

        # 确认配置不含任何账号字段
        cfg_data = self._req("GET", "/api/config")
        for forbidden in ("account", "username", "password", "access_token", "login"):
            self.assertNotIn(forbidden, cfg_data)

        # 3. 模拟硬件 PTT 发送 ADPCM 帧并验证转写 -> 优化 -> 自动上屏 -> 历史落库
        self._req("POST", "/api/simulator/ptt", {"frames": 10})
        time.sleep(0.25)
        hist = self._req("GET", "/api/history")
        records = hist["records"]
        self.assertEqual(len(records), 1)  # type: ignore[arg-type]
        rec = records[0]  # type: ignore[index]
        self.assertIn("下周一", rec["final_text"])
        self.assertIn("AI Passport", rec["final_text"])
        self.assertEqual(self.injector.events[0], ("paste", rec["final_text"]))

        # 4. 模拟硬件按键映射
        self._req("POST", "/api/simulator/button", {"button": "down", "event": "click"})
        self._req("POST", "/api/simulator/button", {"button": "ok", "event": "click"})
        self._req("POST", "/api/simulator/button", {"button": "ok", "event": "long"})
        time.sleep(0.05)
        self.assertIn(("action", "send_enter"), self.injector.events)
        self.assertIn(("action", "delete_char"), self.injector.events)
        self.assertIn(("action", "clear_input"), self.injector.events)

        # 5. 表达优化演练场与热词更新
        self._req("PUT", "/api/hotwords", {"hotwords": [{"term": "Vokie", "aliases": ["沃奇"]}]})
        preview = self._req("POST", "/api/optimizer/preview", {"text": "嗯，沃奇真好用", "saveHistory": True})
        self.assertEqual(preview["result"]["final_text"], "Vokie 真好用")  # type: ignore[index]

        # 6. 忘记设备并确认断开
        forget = self._req("POST", "/api/ble/forget")
        self.assertIsNone(forget["state"]["config"]["preferred_device_id"])  # type: ignore[index]
        self.assertEqual(forget["state"]["status"], "disconnected")  # type: ignore[index]


if __name__ == "__main__":
    unittest.main()
