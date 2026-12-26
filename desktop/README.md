# Passport Voice

基于 [`vokie-ai-passport-firmware`](https://github.com/alanshen6666-collab/vokie-ai-passport-firmware) BLE V1 协议开发的**无账号、纯本地语音识别** AI 麦克风桌面软件。无需修改或重新刷写 AI Passport 固件，开箱即用。

## 核心特性

1. **纯本地语音识别（双引擎可切换）**
   - `faster-whisper`：Windows 下自动检测 NVIDIA CUDA（适配 RTX 3060 Ti `float16`），无 GPU 时自动回退 CPU `int8`。
   - `sherpa-onnx`（SenseVoiceSmall）：中英混说极速轻量，CPU 也能毫秒级出字。
2. **零账号、无冗余**
   - 完全移除账号登录、云端同步、遥测和复杂插件系统。
   - 所有配置、热词词库和历史记录仅存储在本地 `~/.passport-voice/`（可通过环境变量 `PASSPORT_VOICE_HOME` 覆盖）。
3. **保留快捷配对体验**
   - 扫描附近广播 `Vokie Passport` / `AI Passport` 或服务 UUID `7f0e0001-6a7b-4b6f-9d1a-564f4b494500` 的设备。
   - 点击「连接并记住」持久化首选设备标识，后续启动自动重连；支持一键「忘记并断开」。
   - 不自动劫持附近未选择的其他设备。
4. **电脑端表达优化（混合模式）**
   - 零延迟纯本地规则清洗：去除口癖（嗯/呃/那个/就是说等）、折叠结巴重复、口语自我修正（如“周五，不对，改到下周一” → “下周一”）、中英混排空格与标点规范、专有词热词替换。
   - 可选本地 LLM 深度润色：默认兼容本地 Ollama（`http://127.0.0.1:11434/v1`）、LM Studio、`llama.cpp server` 及任意 OpenAI 兼容接口；内置 **原文直出 / 自然流畅 / Vibe Coding / 日常聊天 / 文档邮件 / 自定义** 6 套场景预设，超时或未启动时自动无缝回退到规则结果。
5. **完整硬件按键映射与屏幕状态回显**
   - `UP` 单击：开始 / 结束录音并自动上屏到当前光标处
   - `DOWN` 单击：发送回车
   - `OK` 单击：空闲时删除一个字符 / 录音或处理中取消请求
   - `OK` 长按：空闲时清空输入框 / 录音或处理中取消请求
   - 向设备屏幕回显 `processing`、`success`、`error`、`ready`。

## 快速启动（Windows）

双击运行 `start_windows.bat`（或在 PowerShell 执行 `.\start_windows.ps1`），脚本会自动创建 `.venv`、安装依赖并打开桌面窗口。

> 如果只想安装精简版（仅 SenseVoiceSmall CPU 识别），可将 `start_windows.bat` 中的 `requirements.txt` 替换为 `requirements-minimal.txt`。

## 下载本地语音模型

```bash
# 下载 SenseVoiceSmall int8 ONNX 模型（中英混说极速）
python scripts/download_models.py --engine sensevoice

# 预拉取 faster-whisper 模型（可选指定国内镜像）
python scripts/download_models.py --engine whisper --model large-v3-turbo --mirror https://hf-mirror.com
```

## 启用本地 Ollama 深度润色（可选）

1. 安装 Ollama 后拉取模型：`ollama pull qwen2.5:7b`（RTX 3060 Ti 8GB 显存流畅运行）
2. 在软件「表达优化与演练」页打开 **LLM 深度润色**
3. 在「本地识别与设置」页点击 **测试连接** 确认可达即可

## 无硬件体验模式

在启动时加 `--simulate` 参数或在界面开启「模拟设备模式」，即可在无物理 AI Passport 时体验完整的快捷配对、BLE V1 协议帧传输、按键映射和表达优化演练场：

```bash
python -m passport_voice --simulate --browser
```

## 与原版固件协议一致性

本软件严格实现 `docs/ai-passport-ble-protocol.zh_CN.md` 规定的 BLE V1 协议，已通过 Node.js 调用原仓库 `vokie-plugin/worker/adpcm.mjs` 与 `protocol.mjs` 完成逐采样点交叉校验。
