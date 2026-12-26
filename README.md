# Passport Voice

为 **FoloToy AI Passport** 打造的**无账号、纯本地语音识别、低功耗定制固件**一体化 AI 麦克风方案。

## 仓库结构

- [`desktop/`](desktop/) — Windows 桌面端客户端（Python + BLE V1 + 双本地 ASR 引擎 + 表达优化 + 原生光标上屏）
- [`firmware/`](firmware/) — 基于 [`vokie-ai-passport-firmware`](https://github.com/alanshen6666-collab/vokie-ai-passport-firmware) 深度定制的 ESP32-C3 固件
- [`.github/workflows/`](.github/workflows/) — CI 自动测试 + ESP-IDF v5.5.3 云端编译并产出一键刷入 `.bin`

---

## 核心特性

### 1. 电脑端 (`desktop/`)
- **纯本地语音识别（双引擎可切换）**：`faster-whisper`（自动适配 NVIDIA CUDA / CPU int8）与 `sherpa-onnx`（SenseVoiceSmall 中英混说极速轻量）。
- **零账号、无云端**：移除所有登录、云同步与遥测，配置与历史仅存 `~/.passport-voice/`。
- **保留快捷配对**：扫描附近设备、一键连接并记住首选设备自动重连、一键忘记；内置无硬件模拟设备模式与本机麦克风测试。
- **表达优化（混合模式）**：零延迟本地规则清洗（去口癖/结巴、口语改口修正、热词词库替换、中英空格规范）+ 可选本地 Ollama / llama.cpp / OpenAI 兼容接口多场景润色（原文直出 / 自然流畅 / Vibe Coding / 日常聊天 / 文档邮件 / 自定义）。
- **设备电量同步**：实时在客户端顶部状态栏与快捷配对卡片展示工牌电量、电压与充电状态。

### 2. 硬件固件端 (`firmware/`)
- **原创自有图标与品牌**：由 [`firmware/tools/generate_assets.py`](firmware/tools/generate_assets.py) 生成 64×64 4×4 SSAA 抗锯齿发光麦克风+声波图标（无缝融入 `#0B1018` 背景），标题改用内置完整 ASCII 字体显示 `Passport Voice`，开机音精简为 0.55 秒双音阶提示音。
- **LVGL 9.5 流畅状态动效**：
  - 图标外围动态呼吸/脉冲光环（按状态自动变色与变速）
  - 录音态：5 根橙色居中对称弹跳声波柱
  - 思考态：3 颗蓝色波浪起伏流光圆点
  - 充电态：绿色闪电图标柔和呼吸动画
  - 息屏时自动暂停全部动画与刷新，零额外耗电
- **全方位低功耗优化**：
  - **BLE 双档连接参数**：空闲时自动切换为 `45~60 ms / latency=4`；按 `UP` 键录音时立即切回 `15 ms / latency=0` 高速传输，结束后 4 秒回退省电档。
  - **自适应广播**：前 30 秒快广播（40~60 ms），超时未连切慢广播（300~500 ms）。
  - **ST7789P3 真休眠**：息屏发送 `0x28 DISPOFF` + `0x10 SLPIN` 关闭屏幕电荷泵与 60 Hz 刷新。
  - **ES8311 两级音频休眠**：60 秒内 `pause` 保连发零延迟，超 60 秒自动 `suspend` 关闭模拟偏置（唤醒后自动丢弃 2 帧瞬态）。
  - **缩短息屏与降亮度**：3 秒变暗（15%）、10 秒熄屏，活跃亮度 50%。
- **双信号充电指示（无需改电路）**：
  - 信号 1：USB Serial/JTAG 总线检测（插电脑秒识别）。
  - 信号 2：CW2017 电池端电压阶跃（≥ +45 mV）/ 持续上升 / 满电浮充（≥ 4.18 V）识别（兼容纯 5 V 充电头与充电宝）。
  - 插线瞬间自动亮屏显示 `Charging xx%`，并通过 BLE `battery` 消息同步至电脑端。

> 安全说明：保留上游 `partitions.csv` 的设备身份保护区 `cardid@0x356000` 与永久 Recovery 分区 `recovery@0x700000`，不含任何 Vokie 专有品牌资产。

---

## 快速开始

### 电脑端（Windows）
双击运行 [`desktop/start_windows.bat`](desktop/start_windows.bat) 即可自动建环境、装依赖并启动桌面窗口。

### 获取定制固件 `.bin`（GitHub Actions 云端自动编译）
1. 进入本仓库 **Actions** 页面 → 选择 **Build firmware** 工作流（或进入 **Releases** 页面下载标签构建）。
2. 下载构建产物 `PassportVoice-AI-Passport-full.bin`（已通过 `verify_firmware.py` 分区与镜像校验）。
3. 打开 [FoloToy 浏览器刷机工具](https://tool.folotoy.cn/) 连接 AI Passport（推荐优先使用分段更新保护 `cardid` 与 Recovery 分区，或按上游构建指南烧录）。

### 本地复现图标与开机音
```bash
python3 firmware/tools/generate_assets.py
```

---

## 致谢与许可
本项目基于 MIT 许可发布，硬件 BSP 与 BLE V1 协议衍生自 [FoloToy/ai-passport](https://github.com/FoloToy/ai-passport) 与 [vokie-ai-passport-firmware](https://github.com/alanshen6666-collab/vokie-ai-passport-firmware)。
