"""表达优化（本地规则清洗、热词替换、模拟 Ollama/OpenAI 接口与降级回退）测试。"""

from __future__ import annotations

import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from passport_voice.config import AppConfig
from passport_voice.optimizer.pipeline import optimize_text
from passport_voice.optimizer.rules import clean_with_rules


class _MockLLMHandler(BaseHTTPRequestHandler):
    delay_sec = 0.0
    last_request: dict[str, object] = {}

    def log_message(self, format: str, *args: object) -> None:
        del format, args

    def do_POST(self) -> None:
        length = int(self.headers.get("Content-Length", "0"))
        body = json.loads(self.rfile.read(length).decode("utf-8"))
        _MockLLMHandler.last_request = body
        if self.delay_sec > 0:
            time.sleep(self.delay_sec)
        resp = {
            "choices": [
                {
                    "message": {
                        "content": "下周一将 Claude Code 与 faster-whisper 接入 AI Passport，并且不添加账号登录。"
                    }
                }
            ]
        }
        raw = json.dumps(resp, ensure_ascii=False).encode("utf-8")
        try:
            self.send_response(200)
            self.send_header("Content-Type", "application/json")
            self.send_header("Content-Length", str(len(raw)))
            self.end_headers()
            self.wfile.write(raw)
        except (BrokenPipeError, ConnectionResetError):
            pass


class OptimizerTests(unittest.TestCase):
    def test_rules_fillers_stutter_correction_and_hotwords(self) -> None:
        hotwords = [
            {"term": "AI Passport", "aliases": ["ai passport", "电子工牌"]},
            {"term": "Claude Code", "aliases": ["cloud code"]},
            {"term": "faster-whisper", "aliases": ["faster whisper"]},
        ]
        raw = "嗯，那个，我我我周周五，不对，改到下周一再把 cloud code 和 faster whisper 接进 电子工牌 吧，然后呢就是说不要不要做账号。"
        res = clean_with_rules(raw, hotwords=hotwords, apply_cleaning=True)
        self.assertNotIn("嗯，", res.text)
        self.assertNotIn("我我我", res.text)
        self.assertIn("下周一", res.text)
        self.assertNotIn("不对", res.text)
        self.assertIn("Claude Code", res.text)
        self.assertIn("faster-whisper", res.text)
        self.assertIn("AI Passport", res.text)
        # 合法叠词“看看”“谢谢”必须保留
        safe = clean_with_rules("谢谢你，我们慢慢看看这个方案。", apply_cleaning=True)
        self.assertIn("谢谢", safe.text)
        self.assertIn("慢慢", safe.text)
        self.assertIn("看看", safe.text)

    def test_llm_polish_and_timeout_fallback(self) -> None:
        _MockLLMHandler.delay_sec = 0.0
        server = HTTPServer(("127.0.0.1", 0), _MockLLMHandler)
        port = server.server_address[1]
        thread = threading.Thread(target=server.serve_forever, daemon=True)
        thread.start()
        try:
            cfg = AppConfig(
                optimizer_preset="vibe_coding",
                enable_rule_clean=True,
                enable_llm_polish=True,
                llm_base_url=f"http://127.0.0.1:{port}/v1",
                llm_model="qwen2.5:7b",
                llm_timeout_sec=3.0,
            )
            res = optimize_text("嗯那个周五，不对，改到下周一接 cloud code", cfg)
            self.assertTrue(res.llm_used)
            self.assertEqual(res.llm_error, "")
            self.assertIn("Claude Code", res.final_text)
            self.assertIn("AI Passport", res.final_text)
            # 系统提示词应包含 Vibe Coding 与热词表
            sys_msg = _MockLLMHandler.last_request["messages"][0]["content"]  # type: ignore[index]
            self.assertIn("专有词热词表", sys_msg)

            # 超时降级到规则清洗结果
            _MockLLMHandler.delay_sec = 2.0
            cfg.llm_timeout_sec = 1.5
            res_fb = optimize_text("嗯那个，改到下周一接 cloud code", cfg)
            self.assertFalse(res_fb.llm_used)
            self.assertNotEqual(res_fb.llm_error, "")
            self.assertEqual(res_fb.final_text, res_fb.rule_text)
            self.assertIn("Claude Code", res_fb.final_text)
        finally:
            server.shutdown()
            server.server_close()


if __name__ == "__main__":
    unittest.main()
