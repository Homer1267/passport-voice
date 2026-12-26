"""BLE V1 协议、ADPCM 编解码及与原仓库 JS 实现的逐位交叉校验测试。"""

from __future__ import annotations

import json
import math
import subprocess
import unittest
from pathlib import Path

from passport_voice.protocol.adpcm import (
    ADPCM_FRAME_BYTES,
    FRAME_SAMPLE_COUNT,
    decode_ima_adpcm_frame,
    encode_ima_adpcm_frame,
)
from passport_voice.protocol.ble_v1 import (
    EMPTY_FINAL_SEQUENCE,
    SERVICE_UUID,
    AudioFrameAssembler,
    encode_audio_fragments,
    encode_host_ready,
    encode_host_state,
    parse_audio_fragment,
    parse_control_message,
)

FIRMWARE_WORKER = (
    Path("/home/e/.gemini/antigravity/scratch/vokie-ai-passport-firmware/vokie-plugin/worker")
)


class ProtocolAndAdpcmTests(unittest.TestCase):
    def test_host_messages_valid_and_bounded(self) -> None:
        ready = encode_host_ready()
        self.assertEqual(json.loads(ready.decode("utf-8")), {"v": 1, "type": "host_ready"})
        state = encode_host_state("error", "长消息" * 40)
        self.assertLessEqual(len(state), 182)
        parsed = json.loads(state.decode("utf-8"))
        self.assertEqual(parsed["state"], "error")
        with self.assertRaises(ValueError):
            encode_host_state("invalid_state")

    def test_parse_control_messages(self) -> None:
        hello_raw = json.dumps(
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
        ).encode("utf-8")
        self.assertEqual(parse_control_message(hello_raw)["type"], "hello")

        up_raw = json.dumps(
            {
                "v": 1,
                "type": "ptt_up",
                "sessionId": 42,
                "seq": 3,
                "finalSequence": EMPTY_FINAL_SEQUENCE,
            }
        ).encode("utf-8")
        self.assertEqual(parse_control_message(up_raw)["finalSequence"], EMPTY_FINAL_SEQUENCE)

        btn_raw = json.dumps(
            {"v": 1, "type": "button_event", "button": "ok", "event": "long", "durationMs": 650, "seq": 1}
        ).encode("utf-8")
        self.assertEqual(parse_control_message(btn_raw)["event"], "long")

        bat_raw = json.dumps(
            {"v": 1, "type": "battery", "soc": 86, "mv": 4045, "charging": True, "usb": True}
        ).encode("utf-8")
        bat = parse_control_message(bat_raw)
        self.assertEqual(bat["type"], "battery")
        self.assertEqual(bat["soc"], 86)
        self.assertTrue(bat["charging"])
        with self.assertRaises(ValueError):
            parse_control_message(b'{"v":1,"type":"battery","soc":150,"mv":4000,"charging":false,"usb":false}')

        # 超长载荷、非法 UTF-8、错误版本号必须抛 ValueError
        with self.assertRaises(ValueError):
            parse_control_message(b"x" * 183)
        with self.assertRaises(ValueError):
            parse_control_message(b"\xff\xfe")
        with self.assertRaises(ValueError):
            parse_control_message(b'{"v":2,"type":"ptt_down","sessionId":1,"seq":0}')

    def test_fragment_reassembly_out_of_order_and_dedup(self) -> None:
        samples = [int(10000 * math.sin(i / 8.0)) for i in range(FRAME_SAMPLE_COUNT)]
        adpcm = encode_ima_adpcm_frame(samples)
        self.assertEqual(len(adpcm), ADPCM_FRAME_BYTES)
        self.assertEqual(adpcm[-1] & 0xF0, 0)

        packets = encode_audio_fragments(session_id=9, sequence=2, adpcm_payload=adpcm, max_payload_per_fragment=50)
        self.assertEqual(len(packets), 4)

        assembler = AudioFrameAssembler()
        # 乱序 + 重复发送
        self.assertIsNone(assembler.push(parse_audio_fragment(packets[2])))
        self.assertIsNone(assembler.push(parse_audio_fragment(packets[2])))
        self.assertIsNone(assembler.push(parse_audio_fragment(packets[0])))
        self.assertIsNone(assembler.push(parse_audio_fragment(packets[3])))
        assembled = assembler.push(parse_audio_fragment(packets[1]))
        self.assertIsNotNone(assembled)
        assert assembled is not None
        self.assertEqual(assembled.payload, adpcm)
        # 已完成帧再次到达应忽略
        self.assertIsNone(assembler.push(parse_audio_fragment(packets[1])))

    def test_cross_check_with_upstream_js_worker(self) -> None:
        """调用原仓库 vokie-plugin/worker/{adpcm,protocol}.mjs 校验逐采样点与 UUID 完全一致。"""
        if not (FIRMWARE_WORKER / "adpcm.mjs").is_file() or not (FIRMWARE_WORKER / "protocol.mjs").is_file():
            self.skipTest("上游参考目录不存在，跳过跨语言 JS 交叉校验")

        test_cases = [
            [int(12000 * math.sin(2.0 * math.pi * 440.0 * i / 16000.0)) for i in range(FRAME_SAMPLE_COUNT)],
            [(-1) ** i * 25000 for i in range(FRAME_SAMPLE_COUNT)],
            [0] * FRAME_SAMPLE_COUNT,
        ]
        frames_hex = []
        fragments_hex = []
        py_decoded = []
        for idx, pcm in enumerate(test_cases):
            adpcm = encode_ima_adpcm_frame(pcm, initial_step_index=idx * 10)
            frames_hex.append(adpcm.hex())
            fragments_hex.append(encode_audio_fragments(session_id=77, sequence=idx, adpcm_payload=adpcm)[0].hex())
            py_decoded.append(list(decode_ima_adpcm_frame(adpcm)))

        js_script = f"""
import {{ SERVICE_UUID, parseAudioFragment }} from 'file://{FIRMWARE_WORKER / "protocol.mjs"}';
import {{ decodeImaAdpcmFrame }} from 'file://{FIRMWARE_WORKER / "adpcm.mjs"}';
const input = JSON.parse(process.argv[1]);
const decoded = input.frames.map((hex) => Array.from(decodeImaAdpcmFrame(Buffer.from(hex, 'hex'))));
const frags = input.fragments.map((hex) => {{
  const f = parseAudioFragment(Buffer.from(hex, 'hex'));
  return {{ sessionId: f.sessionId, sequence: f.sequence, payloadHex: f.payload.toString('hex') }};
}});
console.log(JSON.stringify({{ serviceUuid: SERVICE_UUID, decoded, frags }}));
"""
        proc = subprocess.run(
            ["node", "--input-type=module", "-e", js_script, json.dumps({"frames": frames_hex, "fragments": fragments_hex})],
            capture_output=True,
            text=True,
            check=True,
        )
        js_out = json.loads(proc.stdout)
        self.assertEqual(js_out["serviceUuid"], SERVICE_UUID)
        self.assertEqual(js_out["decoded"], py_decoded)
        for idx, frag in enumerate(js_out["frags"]):
            self.assertEqual(frag["sessionId"], 77)
            self.assertEqual(frag["sequence"], idx)
            self.assertEqual(frag["payloadHex"], frames_hex[idx])


if __name__ == "__main__":
    unittest.main()
