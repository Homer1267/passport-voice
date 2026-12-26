import type { HotwordItem } from '../optimizer/localRules.ts';

export type TransportMode = 'companion' | 'web-bluetooth';
export type ConnectionStatus = 'disconnected' | 'scanning' | 'connecting' | 'connected' | 'ready' | 'error';

export interface BatteryInfo {
  soc: number;
  mv: number;
  charging: boolean;
  usb: boolean;
  updatedAt?: number;
}

export interface DiscoveredDevice {
  deviceId: string;
  deviceName: string;
  rssi: number;
  isSimulated?: boolean;
}

export interface PresetInfo {
  id: string;
  name: string;
  description: string;
  applyRules: boolean;
}

export interface HistoryRecord {
  id: number;
  created_at: number;
  source: string;
  engine: string;
  preset: string;
  raw_text: string;
  rule_text: string;
  final_text: string;
  llm_used: boolean;
  duration_ms: number;
  asr_ms: number;
  opt_ms: number;
  audioUrl?: string;
}

export type ExpressionSceneId = 'private_chat' | 'work_chat' | 'email' | 'document' | 'agent';

export interface ExpressionCell {
  polish: 0 | 1 | 2;
  structure: 0 | 1 | 2;
}

export interface ExpressionFieldConfig {
  enabled: boolean;
  active_scene: ExpressionSceneId;
  scenes: Record<ExpressionSceneId, ExpressionCell>;
}

export const DEFAULT_EXPRESSION_FIELD: ExpressionFieldConfig = {
  enabled: true,
  active_scene: 'private_chat',
  scenes: {
    private_chat: { polish: 0, structure: 0 },
    work_chat: { polish: 1, structure: 1 },
    email: { polish: 1, structure: 1 },
    document: { polish: 1, structure: 0 },
    agent: { polish: 1, structure: 2 },
  },
};

export interface AppConfigView {
  preferred_device_id: string | null;
  preferred_device_name: string | null;
  auto_reconnect: boolean;
  asr_engine: string;
  streaming_model_dir: string;
  punctuation_model_dir?: string;
  enable_offline_refine?: boolean;
  whisper_model: string;
  whisper_device: string;
  whisper_language: string;
  sherpa_model_dir: string;
  optimizer_preset: string;
  expression_field: ExpressionFieldConfig;
  enable_rule_clean: boolean;
  enable_llm_polish: boolean;
  llm_provider: string;
  llm_base_url: string;
  llm_model: string;
  llm_timeout_sec: number;
  llm_has_api_key?: boolean;
  custom_system_prompt: string;
  hotwords: HotwordItem[];
  auto_paste: boolean;
  restore_clipboard: boolean;
  capsule_always_visible?: boolean;
  capsule_pos?: [number, number] | null;
}

export interface LogEntry {
  ts: number;
  level: string;
  message: string;
}

export interface AppStateSnapshot {
  mode: TransportMode;
  status: ConnectionStatus;
  deviceId: string | null;
  deviceName: string | null;
  firmware: string;
  battery: BatteryInfo | null;
  lastError: string;
  discoveredDevices: DiscoveredDevice[];
  isRecording: boolean;
  isProcessing: boolean;
  livePartial: string;
  activeScene?: ExpressionSceneId;
  activeSceneLabel?: string;
  activeSceneApp?: string;
  asrLoading: boolean;
  simulatorMode: boolean;
  bleAvailable: boolean;
  micAvailable: boolean;
  micRecording: boolean;
  dataDir: string;
  asr: {
    activeEngine: string;
    cudaDevices?: number;
    cudaUsable?: boolean;
    modelsDir?: string;
    refineReady?: boolean;
    refineLoaded?: boolean;
    punctuation?: {
      installed: boolean;
      modelDirFound: boolean;
      resolvedModelDir?: string;
      loaded: boolean;
      lastError?: string;
    };
    engines: Record<string, {
      installed: boolean;
      streaming?: boolean;
      modelDirFound?: boolean;
      resolvedDevice?: string;
      resolvedComputeType?: string;
      loaded?: boolean;
    }>;
  };
  presets: PresetInfo[];
  config: AppConfigView;
  logs: LogEntry[];
}

export const DEFAULT_PRESETS: PresetInfo[] = [
  { id: 'clean', name: '自然流畅', description: '去口癖、改口修正与自然标点', applyRules: true },
  { id: 'vibe_coding', name: 'Vibe Coding', description: '梳理为清晰无歧义的 AI 编程指令', applyRules: true },
  { id: 'chat', name: '日常聊天', description: '轻快简洁，适合微信与飞书直接发送', applyRules: true },
  { id: 'doc_email', name: '文档 / 邮件', description: '规范书面语，自动整理逻辑要点', applyRules: true },
  { id: 'raw', name: '原文直出', description: '仅应用专有词热词修正', applyRules: false },
];

export const DEFAULT_CONFIG: AppConfigView = {
  preferred_device_id: null,
  preferred_device_name: null,
  auto_reconnect: true,
  asr_engine: 'sherpa-streaming',
  streaming_model_dir: '',
  enable_offline_refine: true,
  whisper_model: 'small',
  whisper_device: 'auto',
  whisper_language: 'zh',
  sherpa_model_dir: '',
  optimizer_preset: 'clean',
  expression_field: DEFAULT_EXPRESSION_FIELD,
  enable_rule_clean: true,
  enable_llm_polish: false,
  llm_provider: 'ollama',
  llm_base_url: 'http://127.0.0.1:11434/v1',
  llm_model: 'qwen2.5:7b',
  llm_timeout_sec: 12,
  custom_system_prompt: '你是中文语音表达优化助手，请去掉口癖和自我修正，只输出最终文本。',
  hotwords: [
    { term: 'AI Passport', aliases: ['ai passport', '电子工牌'] },
    { term: 'Claude Code', aliases: ['claude code', 'cloud code'] },
    { term: 'Codex', aliases: ['codex'] },
  ],
  auto_paste: true,
  restore_clipboard: true,
  capsule_always_visible: false,
  capsule_pos: null,
};
