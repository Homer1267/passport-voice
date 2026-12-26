"""表达优化（本地规则清洗、热词替换、模拟 Ollama/OpenAI 接口与降级回退）测试。"""

from __future__ import annotations

import json
import threading
import time
import unittest
from http.server import BaseHTTPRequestHandler, HTTPServer

from passport_voice.asr.sherpa_engine import _split_pcm_for_sensevoice
from passport_voice.config import AppConfig
from passport_voice.input_inject.injector import _Win32Input
from passport_voice.input_inject.scene_detector import classify_window_scene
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

    def test_mid_sentence_fillers_and_protected_words(self) -> None:
        utterance = "这个是我想学习的呃语言风格交互界面整体来说就是分不同的场景以及两个不同的像上限然后用户可以拖拽方块来选择他喜欢的润色强度"
        r0 = clean_with_rules(utterance, apply_cleaning=True, polish_level=0, structure_level=0)
        self.assertNotIn("呃", r0.text)
        self.assertTrue(r0.text.startswith("这个是我想学习的语言风格"))

        # 保护合法“额”词与“呃逆/嗯哼”，删除句中孤立犹豫声“额/嗯/呃”
        protected = "这次金额和额度都满了，名额余额和限额也没问题，额外再看看额头；我嗯今天额想说呃逆和嗯哼要保留。"
        rp = clean_with_rules(protected, apply_cleaning=True, polish_level=1, structure_level=0)
        for word in ("金额", "额度", "名额", "余额", "限额", "额外", "额头", "呃逆", "嗯哼"):
            self.assertIn(word, rp.text)
        self.assertNotIn("我嗯今天", rp.text)
        self.assertNotIn("今天额想说", rp.text)

    def test_expression_field_grading_levels(self) -> None:
        sample = "妈说，周日中午回家吃饭，让我们十一点半前到。你路上买点水果，我去拿蛋糕。要是堵车，就提前在群里说一声。"
        s0 = clean_with_rules(sample, apply_cleaning=True, polish_level=0, structure_level=0)
        self.assertNotIn("\n", s0.text)

        s1 = clean_with_rules(sample, apply_cleaning=True, polish_level=1, structure_level=1)
        self.assertIn("\n\n", s1.text)
        self.assertIn("要是堵车", s1.text)

        s2 = clean_with_rules(sample, apply_cleaning=True, polish_level=2, structure_level=2)
        self.assertIn("1. ", s2.text)
        self.assertIn("2. ", s2.text)
        self.assertIn("3. ", s2.text)

    def test_scene_classifier_and_win32_input_size(self) -> None:
        import ctypes

        self.assertEqual(classify_window_scene("WeChat.exe", "微信"), "private_chat")
        self.assertEqual(classify_window_scene("Feishu.exe", "研发群"), "work_chat")
        self.assertEqual(classify_window_scene("Feishu.exe", "产品设计 飞书文档"), "document")
        self.assertEqual(classify_window_scene("OUTLOOK.EXE", "收件箱 - Outlook"), "email")
        self.assertEqual(classify_window_scene("Cursor.exe", "injector.py"), "agent")
        self.assertEqual(
            classify_window_scene("pythonw.exe", "Passport Voice — 本地 AI 麦克风", default_scene="email"),
            "email",
        )
        if ctypes.sizeof(ctypes.c_void_p) == 8:
            self.assertEqual(ctypes.sizeof(_Win32Input), 40)

    def test_sensevoice_chunking_and_capsule_config_validation(self) -> None:
        import struct

        # 10 秒短音频不切分
        short_pcm = b"\x00\x00" * (16000 * 10)
        self.assertEqual(len(_split_pcm_for_sensevoice(short_pcm)), 1)

        # 45 秒长音频（在 18s 和 36s 处放静音谷）按低能量窗口切分且每段 <= 22s
        sr = 16000
        loud = struct.pack("<h", 6000) * (sr // 5)  # 200ms
        quiet = struct.pack("<h", 0) * (sr // 5)
        blocks = []
        for idx in range(45 * 5):
            # 18.0s~18.6s 和 36.0s~36.6s 为静音停顿
            if (90 <= idx <= 92) or (180 <= idx <= 182):
                blocks.append(quiet)
            else:
                blocks.append(loud)
        long_pcm = b"".join(blocks)
        chunks = _split_pcm_for_sensevoice(long_pcm, max_sec=22.0, min_sec=14.0)
        self.assertGreaterEqual(len(chunks), 2)
        self.assertEqual(sum(len(c) for c in chunks), len(long_pcm))
        for ch in chunks[:-1]:
            self.assertLessEqual(len(ch), int(22.0 * sr * 2))
        # 第一个切点应落在 18.0s~18.6s 静音窗内
        first_cut_sec = len(chunks[0]) / (sr * 2)
        self.assertGreaterEqual(first_cut_sec, 17.9)
        self.assertLessEqual(first_cut_sec, 18.7)

        # 配置字段校验
        cfg = AppConfig.from_dict(
            {
                "enable_offline_refine": False,
                "capsule_always_visible": True,
                "capsule_pos": ["120", 840],
            }
        )
        self.assertFalse(cfg.enable_offline_refine)
        self.assertTrue(cfg.capsule_always_visible)
        self.assertEqual(cfg.capsule_pos, [120, 840])
        bad_cfg = AppConfig.from_dict({"capsule_pos": ["bad"]})
        self.assertIsNone(bad_cfg.capsule_pos)


if __name__ == "__main__":
    unittest.main()
