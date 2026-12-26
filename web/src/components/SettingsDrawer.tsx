import React, { useEffect, useState } from 'react';
import { ChevronDown, ChevronUp, Plus, X } from 'lucide-react';
import type { HotwordItem } from '../optimizer/localRules.ts';
import type { AppStateSnapshot } from '../transport/types.ts';

interface Props {
  open: boolean;
  state: AppStateSnapshot;
  onClose: () => void;
  onSaveConfig: (patch: Record<string, unknown>) => Promise<void>;
  onSaveHotwords: (items: HotwordItem[]) => Promise<void>;
  onTestLlm: (params: { llm_base_url: string; llm_model: string; llm_api_key?: string }) => Promise<{ ok: boolean; models?: string[]; error?: string }>;
  onPreviewOptimize: (text: string) => Promise<{ rule_text: string; final_text: string; llm_used: boolean; llm_error: string; opt_ms: number }>;
  onClearHistory: () => Promise<void>;
  onToggleSimulator: (enabled: boolean) => Promise<void>;
  onSimulatorPtt: () => Promise<void>;
}

const Toggle: React.FC<{ on: boolean; onClick: () => void }> = ({ on, onClick }) => (
  <button type="button" className={`switch ${on ? 'on' : ''}`} onClick={onClick} aria-pressed={on} />
);

export const SettingsDrawer: React.FC<Props> = ({
  open,
  state,
  onClose,
  onSaveConfig,
  onSaveHotwords,
  onTestLlm,
  onPreviewOptimize,
  onClearHistory,
  onToggleSimulator,
  onSimulatorPtt,
}) => {
  const cfg = state.config;
  const [engine, setEngine] = useState(cfg.asr_engine);
  const [whisperModel, setWhisperModel] = useState(cfg.whisper_model);
  const [autoReconnect, setAutoReconnect] = useState(cfg.auto_reconnect);
  const [autoPaste, setAutoPaste] = useState(cfg.auto_paste);
  const [restoreClip, setRestoreClip] = useState(cfg.restore_clipboard);
  const [ruleClean, setRuleClean] = useState(cfg.enable_rule_clean);
  const [llmPolish, setLlmPolish] = useState(cfg.enable_llm_polish);
  const [llmUrl, setLlmUrl] = useState(cfg.llm_base_url);
  const [llmModel, setLlmModel] = useState(cfg.llm_model);
  const [llmKey, setLlmKey] = useState('');
  const [customPrompt, setCustomPrompt] = useState(cfg.custom_system_prompt);
  const [hotwords, setHotwords] = useState<HotwordItem[]>(cfg.hotwords || []);
  const [newTerm, setNewTerm] = useState('');
  const [newAliases, setNewAliases] = useState('');
  const [llmStatus, setLlmStatus] = useState('');
  const [previewInput, setPreviewInput] = useState('');
  const [previewOut, setPreviewOut] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);

  useEffect(() => {
    if (!open) return;
    setEngine(cfg.asr_engine);
    setWhisperModel(cfg.whisper_model);
    setAutoReconnect(cfg.auto_reconnect);
    setAutoPaste(cfg.auto_paste);
    setRestoreClip(cfg.restore_clipboard);
    setRuleClean(cfg.enable_rule_clean);
    setLlmPolish(cfg.enable_llm_polish);
    setLlmUrl(cfg.llm_base_url);
    setLlmModel(cfg.llm_model);
    setCustomPrompt(cfg.custom_system_prompt);
    setHotwords(cfg.hotwords || []);
  }, [open, cfg]);

  if (!open) return null;

  const handleAddHotword = async () => {
    const term = newTerm.trim();
    if (!term) return;
    const aliases = newAliases
      .replace(/，/g, ',')
      .split(',')
      .map((s) => s.trim())
      .filter(Boolean);
    const next = [...hotwords.filter((h) => h.term.toLowerCase() !== term.toLowerCase()), { term, aliases }];
    setHotwords(next);
    setNewTerm('');
    setNewAliases('');
    await onSaveHotwords(next);
  };

  const handleRemoveHotword = async (term: string) => {
    const next = hotwords.filter((h) => h.term !== term);
    setHotwords(next);
    await onSaveHotwords(next);
  };

  const handleSave = async () => {
    await onSaveConfig({
      asr_engine: engine,
      whisper_model: whisperModel,
      auto_reconnect: autoReconnect,
      auto_paste: autoPaste,
      restore_clipboard: restoreClip,
      enable_rule_clean: ruleClean,
      enable_llm_polish: llmPolish,
      llm_base_url: llmUrl.trim(),
      llm_model: llmModel.trim(),
      llm_api_key: llmKey.trim(),
      custom_system_prompt: customPrompt.trim(),
    });
    setLlmKey('');
    onClose();
  };

  const stEngine = state.asr?.engines?.['sherpa-streaming'];

  return (
    <>
      <div className="drawer-backdrop" onClick={onClose} />
      <aside className="drawer" role="dialog" aria-label="设置">
        <div className="drawer-header">
          <h2>偏好设置</h2>
          <button className="icon-btn" type="button" onClick={onClose}>
            <X size={16} />
          </button>
        </div>

        <div className="drawer-body">
          {/* 1. 本地识别 */}
          <div className="drawer-section">
            <div className="drawer-section-title">本地语音识别</div>
            {state.mode === 'companion' ? (
              <>
                <label className="field">
                  <span className="field-label">识别引擎</span>
                  <select className="select" value={engine} onChange={(e) => setEngine(e.target.value)}>
                    <option value="sherpa-streaming">实时流式 Zipformer / Paraformer（推荐 · 边说边出字）</option>
                    <option value="sherpa-onnx">SenseVoiceSmall（离线极速 · 自动标点）</option>
                    <option value="faster-whisper">faster-whisper（多语言高精）</option>
                  </select>
                </label>
                {engine === 'faster-whisper' && (
                  <label className="field">
                    <span className="field-label">Whisper 模型</span>
                    <select className="select" value={whisperModel} onChange={(e) => setWhisperModel(e.target.value)}>
                      <option value="large-v3-turbo">large-v3-turbo</option>
                      <option value="medium">medium</option>
                      <option value="small">small</option>
                      <option value="base">base</option>
                    </select>
                  </label>
                )}
                <div className="note-box">
                  流式引擎状态：
                  {stEngine?.loaded
                    ? '已加载就绪（纯本地 25ms 收尾）'
                    : stEngine?.modelDirFound
                      ? '已找到模型，后台加载中'
                      : '未检测到流式模型目录'}
                </div>
                <div className="switch-row">
                  <span>自动重连已记住设备</span>
                  <Toggle on={autoReconnect} onClick={() => setAutoReconnect((v) => !v)} />
                </div>
                <div className="switch-row">
                  <span>识别后自动输入到光标处</span>
                  <Toggle on={autoPaste} onClick={() => setAutoPaste((v) => !v)} />
                </div>
                <div className="switch-row">
                  <span>粘贴后自动恢复原剪贴板</span>
                  <Toggle on={restoreClip} onClick={() => setRestoreClip((v) => !v)} />
                </div>
              </>
            ) : (
              <div className="note-box">
                当前为纯浏览器模式，仅需零安装即可通过 Web Bluetooth 直连 AI Passport。如需 25ms 实时流式识别与全局光标自动上屏，请连接本地桌面伴侣服务。
              </div>
            )}
          </div>

          {/* 2. 表达优化 */}
          <div className="drawer-section">
            <div className="drawer-section-title">表达优化</div>
            <div className="switch-row">
              <span>零延迟本地规则清洗（去口癖 / 改口修正）</span>
              <Toggle on={ruleClean} onClick={() => setRuleClean((v) => !v)} />
            </div>
            <div className="switch-row">
              <span>启用 LLM 深度润色</span>
              <Toggle on={llmPolish} onClick={() => setLlmPolish((v) => !v)} />
            </div>
            {state.mode === 'companion' && (
              <>
                <div className="row-2">
                  <label className="field">
                    <span className="field-label">接口地址</span>
                    <input className="input" value={llmUrl} onChange={(e) => setLlmUrl(e.target.value)} />
                  </label>
                  <label className="field">
                    <span className="field-label">模型名称</span>
                    <input className="input" value={llmModel} onChange={(e) => setLlmModel(e.target.value)} />
                  </label>
                </div>
                <label className="field">
                  <span className="field-label">API Key（本地 Ollama 留空）</span>
                  <input
                    className="input"
                    type="password"
                    placeholder="留空保持当前值"
                    value={llmKey}
                    onChange={(e) => setLlmKey(e.target.value)}
                  />
                </label>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <button
                    className="btn btn-soft btn-sm"
                    type="button"
                    onClick={async () => {
                      setLlmStatus('测试中…');
                      const r = await onTestLlm({
                        llm_base_url: llmUrl,
                        llm_model: llmModel,
                        llm_api_key: llmKey,
                      });
                      setLlmStatus(r.ok ? `已连接（${(r.models || []).length} 个模型）` : `失败：${r.error}`);
                    }}
                  >
                    测试 LLM 连接
                  </button>
                  {llmStatus && <span style={{ fontSize: 12, color: 'var(--text-secondary)' }}>{llmStatus}</span>}
                </div>
                <label className="field">
                  <span className="field-label">快速演练表达优化</span>
                  <textarea
                    className="textarea"
                    rows={2}
                    placeholder="例：嗯那个周五，不对，改到下周一接 cloud code"
                    value={previewInput}
                    onChange={(e) => setPreviewInput(e.target.value)}
                  />
                </label>
                <div style={{ display: 'flex', alignItems: 'center', gap: 8 }}>
                  <button
                    className="btn btn-soft btn-sm"
                    type="button"
                    onClick={async () => {
                      if (!previewInput.trim()) return;
                      const res = await onPreviewOptimize(previewInput.trim());
                      setPreviewOut(res.final_text);
                    }}
                  >
                    预览效果
                  </button>
                </div>
                {previewOut && <div className="note-box">{previewOut}</div>}
              </>
            )}
          </div>

          {/* 3. 热词词库 */}
          <div className="drawer-section">
            <div className="drawer-section-title">专有词热词库</div>
            <div className="tag-list">
              {hotwords.map((h) => (
                <span className="tag" key={h.term}>
                  <strong>{h.term}</strong>
                  {h.aliases.length > 0 && <small>{h.aliases.join('/')}</small>}
                  <button className="tag-del" type="button" onClick={() => void handleRemoveHotword(h.term)}>
                    <X size={12} />
                  </button>
                </span>
              ))}
            </div>
            <div className="row-2">
              <input
                className="input"
                placeholder="标准写法（如 Codex）"
                value={newTerm}
                onChange={(e) => setNewTerm(e.target.value)}
              />
              <input
                className="input"
                placeholder="常见误读（逗号分隔）"
                value={newAliases}
                onChange={(e) => setNewAliases(e.target.value)}
              />
            </div>
            <button className="btn btn-soft btn-sm" style={{ width: 'fit-content' }} type="button" onClick={() => void handleAddHotword()}>
              <Plus size={13} />
              添加热词
            </button>
          </div>

          {/* 4. 默认折叠的高级与诊断 */}
          {state.mode === 'companion' && (
            <div className="drawer-section">
              <button
                type="button"
                className="disclosure-btn"
                onClick={() => setShowAdvanced((v) => !v)}
              >
                <span>高级与诊断（开发者）</span>
                {showAdvanced ? <ChevronUp size={15} /> : <ChevronDown size={15} />}
              </button>
              {showAdvanced && (
                <div style={{ display: 'flex', flexDirection: 'column', gap: 10 }}>
                  <div className="switch-row">
                    <span>模拟设备模式</span>
                    <Toggle
                      on={state.simulatorMode}
                      onClick={() => void onToggleSimulator(!state.simulatorMode)}
                    />
                  </div>
                  <div style={{ display: 'flex', gap: 8, flexWrap: 'wrap' }}>
                    {state.simulatorMode && (
                      <button className="btn btn-soft btn-sm" type="button" onClick={() => void onSimulatorPtt()}>
                        发送模拟语音帧
                      </button>
                    )}
                    <button className="btn btn-danger-soft btn-sm" type="button" onClick={() => void onClearHistory()}>
                      清空全部历史
                    </button>
                  </div>
                  <div className="log-box">
                    {state.logs.slice(-16).map((l, i) => (
                      <div key={i}>
                        [{new Date(l.ts * 1000).toLocaleTimeString()}] {l.message}
                      </div>
                    ))}
                  </div>
                </div>
              )}
            </div>
          )}
        </div>

        <div className="drawer-footer">
          <button className="btn btn-ghost" type="button" onClick={onClose}>
            取消
          </button>
          <button className="btn btn-primary" type="button" onClick={() => void handleSave()}>
            保存设置
          </button>
        </div>
      </aside>
    </>
  );
};
