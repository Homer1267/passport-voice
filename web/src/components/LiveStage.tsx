import React, { useState } from 'react';
import { Check, Copy, Eye, EyeOff, Mic, SlidersHorizontal, Sparkles, Square } from 'lucide-react';
import {
  DEFAULT_EXPRESSION_FIELD,
  type AppStateSnapshot,
  type ExpressionSceneId,
  type HistoryRecord,
} from '../transport/types.ts';
import { LEVEL_NAMES, SCENE_METAS, SCENE_META_MAP } from './ExpressionFieldModal.tsx';

interface Props {
  state: AppStateSnapshot;
  liveText: string;
  latestRecord: HistoryRecord | null;
  onToggleMic: () => Promise<void>;
  onSelectScene: (sceneId: ExpressionSceneId) => Promise<void>;
  onOpenExpressionField: () => void;
  onToggleLlm: () => Promise<void>;
  onCopy: (text: string) => void;
}

export const LiveStage: React.FC<Props> = ({
  state,
  liveText,
  latestRecord,
  onToggleMic,
  onSelectScene,
  onOpenExpressionField,
  onToggleLlm,
  onCopy,
}) => {
  const [showRaw, setShowRaw] = useState(false);
  const [copied, setCopied] = useState(false);

  const ef = state.config.expression_field || DEFAULT_EXPRESSION_FIELD;
  const activeSceneId: ExpressionSceneId =
    (state.isRecording || state.isProcessing) && state.activeScene
      ? state.activeScene
      : ef.active_scene || 'private_chat';
  const activeMeta = SCENE_META_MAP[activeSceneId] || SCENE_METAS[0];
  const activeCell = ef.scenes?.[activeSceneId] || DEFAULT_EXPRESSION_FIELD.scenes[activeSceneId];

  const displayText = state.isRecording || state.isProcessing
    ? liveText
    : latestRecord?.final_text || '';
  const hasDiff = Boolean(
    !state.isRecording &&
      !state.isProcessing &&
      latestRecord &&
      latestRecord.raw_text &&
      latestRecord.raw_text !== latestRecord.final_text,
  );

  const statusText = state.isRecording
    ? `正在聆听 · ${activeMeta.label}`
    : state.isProcessing
      ? '正在高精度识别与润色…'
      : state.asrLoading
        ? '正在准备轻量 CPU 模型…'
        : state.status === 'ready'
          ? '按硬件 UP 键即可说话 · 自动输入到光标处'
          : state.mode === 'web-bluetooth'
            ? '浏览器直连模式 · 连接设备或点击右侧录音'
            : '连接 AI Passport 或轻点右侧麦克风';

  const waveClass = state.isRecording ? 'active' : state.isProcessing ? 'processing' : '';

  const handleCopy = () => {
    if (!displayText) return;
    onCopy(displayText);
    setCopied(true);
    window.setTimeout(() => setCopied(false), 1600);
  };

  return (
    <>
      <section
        className={`stage-card ${state.isRecording ? 'is-recording' : ''} ${state.isProcessing ? 'is-processing' : ''}`}
      >
        <div className="stage-top">
          <div className="stage-status">
            <div className={`wave-bars ${waveClass}`} aria-hidden="true">
              <span className="wave-bar" />
              <span className="wave-bar" />
              <span className="wave-bar" />
              <span className="wave-bar" />
              <span className="wave-bar" />
            </div>
            <span>{statusText}</span>
          </div>

          <button
            className={`mic-trigger ${state.micRecording ? 'active' : ''}`}
            type="button"
            disabled={state.mode === 'companion' && !state.micAvailable && !state.micRecording}
            title={state.micRecording ? '停止并识别' : '使用电脑麦克风听写'}
            onClick={() => void onToggleMic()}
          >
            {state.micRecording ? <Square size={15} fill="currentColor" /> : <Mic size={17} />}
          </button>
        </div>

        <div className="stage-text">
          {displayText ? (
            <p className="stage-main-text">{displayText}</p>
          ) : (
            <p className="stage-placeholder">
              {state.isRecording ? '请开始说话，文字将实时浮现…' : '说一句话，自动标点并直接输入光标处。'}
            </p>
          )}
          {hasDiff && showRaw && latestRecord && (
            <div className="stage-raw-diff">原文：{latestRecord.raw_text}</div>
          )}
        </div>

        {(displayText || latestRecord?.audioUrl) && (
          <div className="stage-footer">
            <div className="stage-meta">
              {!state.isRecording && !state.isProcessing && latestRecord ? (
                <>
                  <span>收尾 {latestRecord.asr_ms} ms</span>
                  <span>·</span>
                  <span>标点与优化 {latestRecord.opt_ms} ms</span>
                  {latestRecord.llm_used && (
                    <>
                      <span>·</span>
                      <span style={{ color: 'var(--accent)', fontWeight: 600 }}>LLM 润色</span>
                    </>
                  )}
                </>
              ) : (
                <span>实时流式识别中</span>
              )}
            </div>

            <div className="stage-footer-actions">
              {hasDiff && (
                <button className="btn btn-ghost" type="button" onClick={() => setShowRaw((v) => !v)}>
                  {showRaw ? <EyeOff size={13} /> : <Eye size={13} />}
                  {showRaw ? '隐藏原文' : '对比原文'}
                </button>
              )}
              <button className="btn btn-ghost" type="button" onClick={handleCopy}>
                {copied ? <Check size={13} /> : <Copy size={13} />}
                {copied ? '已复制' : '复制'}
              </button>
            </div>
          </div>
        )}

        {latestRecord?.audioUrl && (
          <audio className="audio-preview" controls src={latestRecord.audioUrl} />
        )}
      </section>

      <div className="preset-bar">
        <div className="scene-strip">
          <div className="segmented" role="tablist" aria-label="表达场景">
            {SCENE_METAS.map((meta) => {
              const selected = activeSceneId === meta.id;
              return (
                <button
                  key={meta.id}
                  type="button"
                  role="tab"
                  aria-selected={selected}
                  className={`seg-btn seg-scene ${selected ? 'active' : ''}`}
                  onClick={() => void onSelectScene(meta.id)}
                >
                  <span className="seg-dot" style={{ background: meta.color }} />
                  <span>{meta.label}</span>
                </button>
              );
            })}
          </div>
        </div>

        <div className="preset-actions">
          <button
            type="button"
            className="ef-open-btn"
            onClick={onOpenExpressionField}
            title="打开表达场 3×3 润色与整理强度矩阵"
          >
            <SlidersHorizontal size={14} />
            <span>
              表达场 · 润色{LEVEL_NAMES[activeCell.polish]}/整理{LEVEL_NAMES[activeCell.structure]}
            </span>
          </button>

          <button
            type="button"
            className={`polish-chip ${state.config.enable_llm_polish ? 'active' : ''}`}
            onClick={() => void onToggleLlm()}
          >
            <Sparkles size={14} />
            深度润色
          </button>
        </div>
      </div>
    </>
  );
};
