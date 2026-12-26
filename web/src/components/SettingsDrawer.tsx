import React, { useEffect, useId, useRef, useState } from 'react';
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
  onPreviewCapsule: () => Promise<void>;
}

const NativeSwitchRow: React.FC<{
  label: string;
  checked: boolean;
  onChange: (checked: boolean) => void;
}> = ({ label, checked, onChange }) => (
  <label className="switch-row">
    <span>{label}</span>
    <input
      type="checkbox"
      className="native-switch"
      checked={checked}
      onChange={(e) => onChange(e.target.checked)}
      {...({ switch: '' } as Record<string, string>)}
    />
  </label>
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
  onPreviewCapsule,
}) => {
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const pressedOutsideRef = useRef(false);

  const cfg = state.config;
  const [autoReconnect, setAutoReconnect] = useState(cfg.auto_reconnect);
  const [autoPaste, setAutoPaste] = useState(cfg.auto_paste);
  const [restoreClip, setRestoreClip] = useState(cfg.restore_clipboard);
  const [offlineRefine, setOfflineRefine] = useState(cfg.enable_offline_refine !== false);
  const [capsuleAlwaysVisible, setCapsuleAlwaysVisible] = useState(Boolean(cfg.capsule_always_visible));
  const [ruleClean, setRuleClean] = useState(cfg.enable_rule_clean);
  const [llmPolish, setLlmPolish] = useState(cfg.enable_llm_polish);
  const [llmUrl, setLlmUrl] = useState(cfg.llm_base_url);
  const [llmModel, setLlmModel] = useState(cfg.llm_model);
  const [llmKey, setLlmKey] = useState('');
  const [hotwords, setHotwords] = useState<HotwordItem[]>(cfg.hotwords || []);
  const [newTerm, setNewTerm] = useState('');
  const [newAliases, setNewAliases] = useState('');
  const [llmStatus, setLlmStatus] = useState('');
  const [previewInput, setPreviewInput] = useState('');
  const [previewOut, setPreviewOut] = useState('');
  const [showAdvanced, setShowAdvanced] = useState(false);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      setAutoReconnect(cfg.auto_reconnect);
      setAutoPaste(cfg.auto_paste);
      setRestoreClip(cfg.restore_clipboard);
      setOfflineRefine(cfg.enable_offline_refine !== false);
      setCapsuleAlwaysVisible(Boolean(cfg.capsule_always_visible));
      setRuleClean(cfg.enable_rule_clean);
      setLlmPolish(cfg.enable_llm_polish);
      setLlmUrl(cfg.llm_base_url);
      setLlmModel(cfg.llm_model);
      setHotwords(cfg.hotwords || []);
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open, cfg]);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog || 'closedBy' in HTMLDialogElement.prototype) return;
    const outside = (e: PointerEvent) => {
      const r = dialog.getBoundingClientRect();
      return e.clientX < r.left || e.clientX > r.right || e.clientY < r.top || e.clientY > r.bottom;
    };
    const onDown = (e: PointerEvent) => {
      pressedOutsideRef.current = outside(e);
    };
    const onUp = (e: PointerEvent) => {
      if (pressedOutsideRef.current && outside(e)) {
        dialog.close();
      }
      pressedOutsideRef.current = false;
    };
    dialog.addEventListener('pointerdown', onDown);
    dialog.addEventListener('pointerup', onUp);
    return () => {
      dialog.removeEventListener('pointerdown', onDown);
      dialog.removeEventListener('pointerup', onUp);
    };
  }, []);

  const handleCloseEvent = () => {
    const dialog = dialogRef.current;
    if (dialog) dialog.returnValue = '';
    onClose();
  };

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
      auto_reconnect: autoReconnect,
      auto_paste: autoPaste,
      restore_clipboard: restoreClip,
      enable_offline_refine: offlineRefine,
      capsule_always_visible: capsuleAlwaysVisible,
      enable_rule_clean: ruleClean,
      enable_llm_polish: llmPolish,
      llm_base_url: llmUrl.trim(),
      llm_model: llmModel.trim(),
      llm_api_key: llmKey.trim(),
    });
    setLlmKey('');
    dialogRef.current?.close();
  };

  const stEngine = state.asr?.engines?.['sherpa-streaming'];
  const svEngine = state.asr?.engines?.['sherpa-onnx'];
  const punct = state.asr?.punctuation;

  return (
    <dialog
      ref={dialogRef}
      className="drawer-dialog"
      aria-labelledby={titleId}
      onClose={handleCloseEvent}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="drawer-header">
        <h1 id={titleId}>偏好设置</h1>
        <button
          className="icon-btn"
          type="button"
          aria-label="关闭设置"
          onClick={() => dialogRef.current?.close()}
        >
          <X size={16} />
        </button>
      </div>

      <div className="drawer-body">
        <div className="drawer-section">
          <div className="drawer-section-title">轻量本地 CPU 引擎（Rust 原生驱动）</div>
          {state.mode === 'companion' ? (
            <>
              <div className="engine-status-card">
                <div className="engine-status-row">
                  <div>
                    <div className="engine-status-name">实时预览引擎</div>
                    <div className="engine-status-sub">Zipformer 流式 int8 · 边说边出字预览</div>
                  </div>
                  <span className={`engine-badge ${stEngine?.loaded ? 'ok' : stEngine?.modelDirFound ? 'loading' : 'miss'}`}>
                    {stEngine?.loaded ? '已就绪' : stEngine?.modelDirFound ? '加载中' : '未下载'}
                  </span>
                </div>
                <div className="engine-status-divider" />
                <div className="engine-status-row">
                  <div>
                    <div className="engine-status-name">高精度终稿引擎</div>
                    <div className="engine-status-sub">SenseVoiceSmall int8 · 说完后全局识别与标点</div>
                  </div>
                  <span className={`engine-badge ${svEngine?.loaded ? 'ok' : svEngine?.modelDirFound ? 'loading' : 'miss'}`}>
                    {svEngine?.loaded ? '已就绪' : svEngine?.modelDirFound ? '加载中' : '未下载'}
                  </span>
                </div>
                <div className="engine-status-divider" />
                <div className="engine-status-row">
                  <div>
                    <div className="engine-status-name">辅助标点模型</div>
                    <div className="engine-status-sub">CT-Transformer int8 · 无标点回退补齐</div>
                  </div>
                  <span className={`engine-badge ${punct?.loaded ? 'ok' : punct?.modelDirFound ? 'loading' : 'miss'}`}>
                    {punct?.loaded ? '已就绪' : punct?.modelDirFound ? '加载中' : '未下载'}
                  </span>
                </div>
              </div>
              <NativeSwitchRow
                label="说完后启用高精度终稿识别"
                checked={offlineRefine}
                onChange={setOfflineRefine}
              />
              <NativeSwitchRow
                label="常驻桌面悬浮胶囊"
                checked={capsuleAlwaysVisible}
                onChange={setCapsuleAlwaysVisible}
              />
              <div style={{ display: 'flex', gap: 8 }}>
                <button className="btn btn-soft btn-sm" type="button" onClick={() => void onPreviewCapsule()}>
                  显示并调整胶囊位置
                </button>
              </div>
              <NativeSwitchRow
                label="自动重连已记住设备"
                checked={autoReconnect}
                onChange={setAutoReconnect}
              />
              <NativeSwitchRow
                label="识别后自动输入到光标处"
                checked={autoPaste}
                onChange={setAutoPaste}
              />
              <NativeSwitchRow
                label="粘贴后自动恢复原剪贴板"
                checked={restoreClip}
                onChange={setRestoreClip}
              />
            </>
          ) : (
            <div className="note-box">
              当前为纯浏览器模式，可通过 Web Bluetooth 直连 AI Passport。连接本地 Rust 伴侣服务即可启用两阶段识别、自动标点与光标直输。
            </div>
          )}
        </div>

        <div className="drawer-section">
          <div className="drawer-section-title">表达优化</div>
          <NativeSwitchRow
            label="本地规则清洗（去口癖 / 改口修正）"
            checked={ruleClean}
            onChange={setRuleClean}
          />
          <NativeSwitchRow
            label="启用可选 LLM 深度润色"
            checked={llmPolish}
            onChange={setLlmPolish}
          />
          {state.mode === 'companion' && llmPolish && (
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
            </>
          )}
          {state.mode === 'companion' && (
            <>
              <label className="field">
                <span className="field-label">快速演练清洗效果</span>
                <textarea
                  className="textarea"
                  rows={2}
                  placeholder="例：这个是我想学习的呃语言风格交互界面"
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

        <div className="drawer-section">
          <div className="drawer-section-title">专有词热词库</div>
          <div className="tag-list">
            {hotwords.map((h) => (
              <span className="tag" key={h.term}>
                <strong>{h.term}</strong>
                {h.aliases.length > 0 && <small>{h.aliases.join('/')}</small>}
                <button className="tag-del" type="button" aria-label={`移除 ${h.term}`} onClick={() => void handleRemoveHotword(h.term)}>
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
                <NativeSwitchRow
                  label="模拟设备模式"
                  checked={state.simulatorMode}
                  onChange={(en) => void onToggleSimulator(en)}
                />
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
        <button className="btn btn-ghost" type="button" onClick={() => dialogRef.current?.close()}>
          取消
        </button>
        <button className="btn btn-primary" type="button" onClick={() => void handleSave()}>
          保存设置
        </button>
      </div>
    </dialog>
  );
};
