import React, { useEffect, useId, useRef, useState } from 'react';
import { HelpCircle, Move, RotateCcw, X } from 'lucide-react';
import {
  DEFAULT_EXPRESSION_FIELD,
  type ExpressionCell,
  type ExpressionFieldConfig,
  type ExpressionSceneId,
} from '../transport/types.ts';

export interface SceneMeta {
  id: ExpressionSceneId;
  label: string;
  color: string;
  softBg: string;
  ringColor: string;
  appsHint: string;
}

export const SCENE_METAS: SceneMeta[] = [
  {
    id: 'private_chat',
    label: '私人聊天',
    color: '#E35D7A',
    softBg: 'rgba(227, 93, 122, 0.09)',
    ringColor: 'rgba(227, 93, 122, 0.45)',
    appsHint: '微信、QQ、Telegram 等日常聊天',
  },
  {
    id: 'work_chat',
    label: '工作沟通',
    color: '#52A899',
    softBg: 'rgba(82, 168, 153, 0.11)',
    ringColor: 'rgba(82, 168, 153, 0.48)',
    appsHint: '飞书、企业微信、钉钉、Slack',
  },
  {
    id: 'email',
    label: '邮件',
    color: '#DEB057',
    softBg: 'rgba(222, 176, 87, 0.13)',
    ringColor: 'rgba(222, 176, 87, 0.5)',
    appsHint: 'Outlook、Gmail、QQ 邮箱、Foxmail',
  },
  {
    id: 'document',
    label: '文档',
    color: '#7F9CD4',
    softBg: 'rgba(127, 156, 212, 0.12)',
    ringColor: 'rgba(127, 156, 212, 0.5)',
    appsHint: 'Word、Notion、Obsidian、飞书文档',
  },
  {
    id: 'agent',
    label: 'Agent',
    color: '#808896',
    softBg: 'rgba(128, 136, 150, 0.12)',
    ringColor: 'rgba(128, 136, 150, 0.48)',
    appsHint: 'Cursor、VS Code、终端、Claude Code',
  },
];

export const SCENE_META_MAP: Record<ExpressionSceneId, SceneMeta> = SCENE_METAS.reduce(
  (acc, item) => {
    acc[item.id] = item;
    return acc;
  },
  {} as Record<ExpressionSceneId, SceneMeta>,
);

const POLISH_DESC = [
  '保留原有措辞与语气',
  '精简口语冗余，理顺措辞',
  '凝练书面表达，消除赘词',
] as const;

const STRUCTURE_DESC = [
  '按原有顺序连贯呈现。',
  '按语义划分段落。',
  '按要点分条列点。',
] as const;

export const LEVEL_NAMES = ['弱', '中', '强'] as const;

const SCENE_PREVIEWS: Record<ExpressionSceneId, Record<string, string[]>> = {
  private_chat: {
    '0-0': ['妈说，周日中午回家吃饭，让我们十一点半前到。你路上买点水果，我去拿蛋糕。要是堵车，就提前在群里说一声。'],
    '1-0': ['妈说周日中午回家吃饭，让我们十一点半前到。你路上买点水果，我去拿蛋糕。要是堵车，就提前在群里说一声。'],
    '2-0': ['妈让我们周日十一点半前回家吃饭。你顺路买水果，我拿蛋糕；如果堵车，提前在群里说。'],
    '0-1': ['妈说，周日中午回家吃饭，让我们十一点半前到。你路上买点水果，我去拿蛋糕。', '要是堵车，就提前在群里说一声。'],
    '1-1': ['妈说周日中午回家吃饭，让我们十一点半前到。你路上买点水果，我去拿蛋糕。', '要是堵车，就提前在群里说一声。'],
    '2-1': ['妈让我们周日十一点半前回家吃饭。你顺路买水果，我去拿蛋糕。', '如果堵车，提前在群里说一声。'],
    '0-2': ['1. 妈说周日中午回家吃饭，让我们十一点半前到。', '2. 你路上买点水果，我去拿蛋糕。', '3. 要是堵车，就提前在群里说一声。'],
    '1-2': ['1. 周日十一点半前回家吃饭。', '2. 你买水果，我去拿蛋糕。', '3. 若堵车提前在群里说一声。'],
    '2-2': ['1. 周日 11:30 前到家聚餐', '2. 分工：你买水果 / 我取蛋糕', '3. 遇堵车提前群内同步'],
  },
  work_chat: {
    '0-0': ['那个登录页改版，呃，我已经联调完了，今天下午三点发测试环境。有问题的话你随时喊我，晚点我把截图发群里。'],
    '1-0': ['登录页改版我已经联调完了，今天下午三点发测试环境。有问题随时喊我，晚点我把截图发群里。'],
    '2-0': ['登录页改版已联调完成，将于今日 15:00 发至测试环境。如有问题请随时联系，稍后同步截图至群内。'],
    '0-1': ['登录页改版，我已经联调完了，今天下午三点发测试环境。', '有问题随时喊我，晚点我把截图发群里。'],
    '1-1': ['登录页改版已联调完成，今天下午三点发测试环境。', '有问题随时喊我，稍后我把截图发群里。'],
    '2-1': ['登录页改版已联调完成，计划今日 15:00 发布至测试环境。', '测试中如遇异常请随时同步，稍后会在群内补充截图。'],
    '0-2': ['1. 登录页改版已经联调完了。', '2. 今天下午三点发测试环境。', '3. 有问题随时喊我，晚点发截图到群里。'],
    '1-2': ['1. 进度：登录页改版已联调完成', '2. 计划：今天 15:00 发测试环境', '3. 后续：有问题随时联系，稍后群内发截图'],
    '2-2': ['1. 登录页改版联调完成', '2. 今日 15:00 部署测试环境', '3. 稍后群内同步截图，异常请即时反馈'],
  },
  email: {
    '0-0': ['王老师您好，呃，下周二上午的项目评审会，我们把材料整理好了，您提前看一眼附件。如果时间有冲突的话您告诉我，我们再协调。'],
    '1-0': ['王老师您好，下周二上午的项目评审会材料已整理好，烦请您提前审阅附件。如时间有冲突，请随时告知我们协调。'],
    '2-0': ['王老师您好：下周二上午项目评审会的相关材料已备妥，详见附件。烦请提前拨冗审阅；若时间不便，请随时告知以便调整。'],
    '0-1': ['王老师您好，下周二上午的项目评审会，我们把材料整理好了，您提前看一眼附件。', '如果时间有冲突的话您告诉我，我们再协调。'],
    '1-1': ['王老师您好，下周二上午项目评审会的材料已整理好，烦请您提前审阅附件。', '如时间有冲突，请随时告知，我们再行协调。'],
    '2-1': ['王老师您好，附件为下周二上午项目评审会的完整材料，烦请提前审阅。', '如会议时间与您的日程冲突，请随时告知，我们将第一时间协调调整。'],
    '0-2': ['王老师您好：', '1. 下周二上午的项目评审会材料已整理好。', '2. 请提前查阅附件。', '3. 时间如有冲突请告知，我们再协调。'],
    '1-2': ['王老师您好，下周二评审会同步如下：', '1. 会议材料已就绪，请查阅附件。', '2. 如时间有冲突，请告知我们协调调整。'],
    '2-2': ['王老师您好，下周二上午项目评审会事宜如下：', '1. 评审材料已定稿，详见附件。', '2. 若时间不便，请回复告知以便改期。'],
  },
  document: {
    '0-0': ['这一版交互我们主要做了两件事，首先是把模型都切到轻量 CPU 运行了，其次加了一个悬浮胶囊，说话的时候直接看到文字并输入进光标里。'],
    '1-0': ['这一版交互主要完成两项改进：一是全面切换至轻量 CPU 本地运行，二是新增悬浮字幕胶囊，支持实时预览并直接输入到光标处。'],
    '2-0': ['本版交互围绕轻量化与直觉输入完成两项核心升级：全量切换为轻量 CPU 本地推理，并引入无焦点抢占的悬浮实时字幕胶囊。'],
    '0-1': ['这一版交互我们主要做了两件事。', '首先是把模型都切到轻量 CPU 运行了；其次加了一个悬浮胶囊，说话时能直接看到文字并输入进光标里。'],
    '1-1': ['本版交互主要完成两项改进。', '一方面将识别与标点全面切换至轻量 CPU 运行；另一方面新增悬浮字幕胶囊，说话时可实时预览并直接上屏。'],
    '2-1': ['本版交互聚焦轻量化与流畅输入。', '核心方案采用轻量 CPU 本地推理，同时配合无焦点悬浮字幕胶囊，实现边说边看与光标直输。'],
    '0-2': ['1. 把模型切到轻量 CPU 运行。', '2. 新增悬浮胶囊，说话时直接看到文字。', '3. 结束自动输入到光标位置。'],
    '1-2': ['1. 模型轻量化：切换为纯 CPU 流式识别与标点。', '2. 实时反馈：新增可拖动悬浮字幕胶囊。', '3. 光标直输：识别完成后自动写入当前输入框。'],
    '2-2': ['1. 轻量推理：采用跨端 CPU 两阶段识别与原生标点。', '2. 实时呈现：通过不抢焦点的分层胶囊同步预览。', '3. 无缝上屏：修复输入注入，直写活动光标处。'],
  },
  agent: {
    '0-0': ['帮我查一下 injector.py 里，呃，SendInput 为什么没法往输入框粘贴，应该是结构体大小不对，修好了顺便跑一下单元测试。'],
    '1-0': ['排查 injector.py 中 SendInput 无法向输入框粘贴的问题（怀疑结构体大小不匹配），修复后运行单元测试验证。'],
    '2-0': ['请定位并修复 injector.py 中 SendInput 结构体尺寸错误导致的粘贴失效问题，完成后执行单元测试并汇报结果。'],
    '0-1': ['帮我查一下 injector.py 里 SendInput 为什么没法往输入框粘贴，应该是结构体大小不对。', '修好了顺便跑一下单元测试。'],
    '1-1': ['排查 injector.py 中 SendInput 无法粘贴的原因，重点核对 x64 结构体大小。', '修复完成后运行单元测试验证。'],
    '2-1': ['请核查 injector.py 的 Win32 INPUT 结构体定义（x64 应为 40 字节）并修复粘贴失效问题。', '修改后执行相关单元测试确认通过。'],
    '0-2': ['1. 排查 injector.py 中 SendInput 无法粘贴的问题。', '2. 检查结构体大小是否不对。', '3. 修好后跑一下单元测试。'],
    '1-2': ['1. 排查 injector.py 中 SendInput 粘贴失效（重点核对结构体大小）。', '2. 修复问题并补充必要的兜底逻辑。', '3. 运行单元测试验证通过。'],
    '2-2': ['1. 根因核查：检查 win32.rs 的 INPUT 联合体尺寸（x64=40B）。', '2. 修复实现：补齐结构体字段与 SendInput 签名，并增加 Unicode 兜底。', '3. 验证：运行单元测试并回报结果。'],
  },
};

interface Props {
  open: boolean;
  config: ExpressionFieldConfig;
  initialScene?: ExpressionSceneId;
  onClose: () => void;
  onChange: (next: ExpressionFieldConfig) => void;
}

export const ExpressionFieldModal: React.FC<Props> = ({
  open,
  config,
  initialScene,
  onClose,
  onChange,
}) => {
  const titleId = useId();
  const dialogRef = useRef<HTMLDialogElement | null>(null);
  const gridRef = useRef<HTMLDivElement | null>(null);
  const pressedOutsideRef = useRef(false);

  const [activeScene, setActiveScene] = useState<ExpressionSceneId>(
    initialScene || config.active_scene || 'private_chat',
  );
  const [dragging, setDragging] = useState(false);
  const [draftCell, setDraftCell] = useState<ExpressionCell | null>(null);
  const [dragOffset, setDragOffset] = useState<{ dx: number; dy: number }>({ dx: 0, dy: 0 });
  const [hoverCell, setHoverCell] = useState<string | null>(null);
  const [showTip, setShowTip] = useState<'polish' | 'structure' | null>(null);
  const dragOriginCellRef = useRef<ExpressionCell | null>(null);
  const dragTargetRef = useRef<ExpressionCell | null>(null);

  useEffect(() => {
    const dialog = dialogRef.current;
    if (!dialog) return;
    if (open) {
      setActiveScene(initialScene || config.active_scene || 'private_chat');
      setDraftCell(null);
      setDragging(false);
      setDragOffset({ dx: 0, dy: 0 });
      setHoverCell(null);
      if (!dialog.open) {
        dialog.showModal();
      }
    } else if (dialog.open) {
      dialog.close();
    }
  }, [open, initialScene]);

  // Fallback light-dismiss when browser lacks <dialog closedby="any">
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

  const sceneMeta = SCENE_META_MAP[activeScene];
  const savedCell: ExpressionCell = config.scenes[activeScene] || DEFAULT_EXPRESSION_FIELD.scenes[activeScene];
  const cell: ExpressionCell = draftCell || savedCell;
  const defaultCell = DEFAULT_EXPRESSION_FIELD.scenes[activeScene];
  const isModified = cell.polish !== defaultCell.polish || cell.structure !== defaultCell.structure;

  const commitCell = (polish: 0 | 1 | 2, structure: 0 | 1 | 2) => {
    onChange({
      ...config,
      active_scene: activeScene,
      scenes: {
        ...config.scenes,
        [activeScene]: { polish, structure },
      },
    });
  };

  const handleReset = () => {
    setDraftCell(null);
    commitCell(defaultCell.polish, defaultCell.structure);
  };

  const handleSwitchTab = (id: ExpressionSceneId) => {
    setActiveScene(id);
    setDraftCell(null);
    if (config.active_scene !== id) {
      onChange({ ...config, active_scene: id });
    }
  };

  const pickCellFromPointer = (clientX: number, clientY: number): ExpressionCell | null => {
    const el = gridRef.current;
    if (!el) return null;
    const rect = el.getBoundingClientRect();
    if (rect.width <= 0 || rect.height <= 0) return null;
    const relX = Math.max(0, Math.min(0.999, (clientX - rect.left) / rect.width));
    const relY = Math.max(0, Math.min(0.999, (clientY - rect.top) / rect.height));
    const polish = Math.floor(relX * 3) as 0 | 1 | 2;
    const structure = (2 - Math.floor(relY * 3)) as 0 | 1 | 2;
    return { polish, structure };
  };

  const handleGridPointerDown = (e: React.PointerEvent<HTMLDivElement>) => {
    const hit = pickCellFromPointer(e.clientX, e.clientY);
    if (!hit) return;
    e.preventDefault();
    e.currentTarget.setPointerCapture(e.pointerId);
    setDragging(true);
    dragOriginCellRef.current = savedCell;
    dragTargetRef.current = hit;
    setDraftCell(hit);
    setDragOffset({ dx: 0, dy: 0 });
    setHoverCell(`${hit.polish}-${hit.structure}`);
  };

  const handleGridPointerMove = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    const hit = pickCellFromPointer(e.clientX, e.clientY);
    const el = gridRef.current;
    if (!hit || !el) return;
    dragTargetRef.current = hit;
    setHoverCell(`${hit.polish}-${hit.structure}`);
    setDraftCell(hit);
    const rect = el.getBoundingClientRect();
    const cellW = rect.width / 3;
    const cellH = rect.height / 3;
    const targetCx = rect.left + (hit.polish + 0.5) * cellW;
    const targetCy = rect.top + (2 - hit.structure + 0.5) * cellH;
    setDragOffset({
      dx: Math.max(-cellW * 0.42, Math.min(cellW * 0.42, e.clientX - targetCx)),
      dy: Math.max(-cellH * 0.42, Math.min(cellH * 0.42, e.clientY - targetCy)),
    });
  };

  const handleGridPointerUp = (e: React.PointerEvent<HTMLDivElement>) => {
    if (!dragging) return;
    try {
      e.currentTarget.releasePointerCapture(e.pointerId);
    } catch {
      // ignore
    }
    const target = dragTargetRef.current;
    const origin = dragOriginCellRef.current;
    setDragging(false);
    setDragOffset({ dx: 0, dy: 0 });
    setHoverCell(null);
    setDraftCell(null);
    dragOriginCellRef.current = null;
    dragTargetRef.current = null;
    if (target && (!origin || target.polish !== origin.polish || target.structure !== origin.structure)) {
      commitCell(target.polish, target.structure);
    }
  };

  const handleKeyDown = (e: React.KeyboardEvent<HTMLDivElement>) => {
    if (e.key === 'ArrowRight') {
      e.preventDefault();
      commitCell(Math.min(2, cell.polish + 1) as 0 | 1 | 2, cell.structure);
    } else if (e.key === 'ArrowLeft') {
      e.preventDefault();
      commitCell(Math.max(0, cell.polish - 1) as 0 | 1 | 2, cell.structure);
    } else if (e.key === 'ArrowUp') {
      e.preventDefault();
      commitCell(cell.polish, Math.min(2, cell.structure + 1) as 0 | 1 | 2);
    } else if (e.key === 'ArrowDown') {
      e.preventDefault();
      commitCell(cell.polish, Math.max(0, cell.structure - 1) as 0 | 1 | 2);
    }
  };

  const previewKey = `${cell.polish}-${cell.structure}`;
  const previewParagraphs = SCENE_PREVIEWS[activeScene][previewKey] || SCENE_PREVIEWS[activeScene]['0-0'];
  const caption = `${POLISH_DESC[cell.polish]}；${STRUCTURE_DESC[cell.structure]}`;
  const rows: Array<0 | 1 | 2> = [2, 1, 0];
  const cols: Array<0 | 1 | 2> = [0, 1, 2];

  return (
    <dialog
      ref={dialogRef}
      className="ef-dialog"
      aria-labelledby={titleId}
      onClose={handleCloseEvent}
      {...({ closedby: 'any' } as Record<string, string>)}
    >
      <div className="ef-header">
        <div className="ef-title-group">
          <h1 id={titleId}>表达场</h1>
          <span className="ef-subtitle">输入时自动识别场景，无需手动切换</span>
        </div>
        <div className="ef-header-actions">
          <label className="native-switch-label" title="启用或关闭表达场">
            <input
              type="checkbox"
              className="native-switch ef-switch-accent"
              checked={config.enabled}
              onChange={(e) => onChange({ ...config, enabled: e.target.checked })}
              aria-label="启用表达场"
              {...({ switch: '' } as Record<string, string>)}
            />
          </label>
          <button
            type="button"
            className="ef-close"
            aria-label="关闭"
            onClick={() => dialogRef.current?.close()}
          >
            <X size={18} />
          </button>
        </div>
      </div>

      <div className="ef-tabs" role="tablist" aria-label="表达场景">
        {SCENE_METAS.map((meta) => {
          const active = meta.id === activeScene;
          return (
            <button
              key={meta.id}
              type="button"
              role="tab"
              aria-selected={active}
              className={`ef-tab ${active ? 'active' : ''}`}
              style={{ '--scene-color': meta.color } as React.CSSProperties}
              onClick={() => handleSwitchTab(meta.id)}
            >
              <span className="ef-tab-dot" style={{ background: meta.color }} />
              <span>{meta.label}</span>
              {active && <span className="ef-tab-bar" style={{ background: meta.color }} />}
            </button>
          );
        })}
      </div>

      <div className={`ef-panel ${!config.enabled ? 'is-disabled' : ''}`}>
        <div className="ef-panel-top">
          <span className="ef-editing-label">
            正在设置：<strong>{sceneMeta.label}</strong>
            <span className="ef-apps-hint">（{sceneMeta.appsHint}）</span>
          </span>
          <button
            type="button"
            className={`ef-reset-btn ${isModified ? 'active' : ''}`}
            title={isModified ? '恢复此场景默认强度' : '当前为默认强度'}
            disabled={!isModified}
            onClick={handleReset}
          >
            <RotateCcw size={16} />
          </button>
        </div>

        <div className="ef-workspace">
          <div className="ef-preview-wrap">
            <div className="ef-paper-card">
              <div className="ef-paper-text">
                {previewParagraphs.map((para, idx) => (
                  <React.Fragment key={idx}>
                    {idx > 0 && cell.structure === 1 && (
                      <div className="ef-para-break" style={{ color: sceneMeta.color }}>
                        ↵
                      </div>
                    )}
                    <p className={cell.structure === 2 ? 'is-list-item' : ''}>{para}</p>
                  </React.Fragment>
                ))}
              </div>
            </div>
            <p className="ef-caption">{caption}</p>
          </div>

          <div className="ef-matrix-area">
            <div className="ef-axis-y">
              <span className="ef-axis-end">强</span>
              <div className="ef-axis-y-line">
                <span className="ef-axis-arrow-up" />
                <button
                  type="button"
                  className="ef-axis-label-y"
                  onMouseEnter={() => setShowTip('structure')}
                  onMouseLeave={() => setShowTip(null)}
                  onClick={() => setShowTip((v) => (v === 'structure' ? null : 'structure'))}
                >
                  <span>整理强度</span>
                  <HelpCircle size={13} />
                </button>
              </div>
              <span className="ef-axis-end">弱</span>
            </div>

            <div className="ef-grid-col">
              <div
                ref={gridRef}
                tabIndex={0}
                className={`ef-grid ${dragging ? 'is-dragging' : ''}`}
                aria-label={`${sceneMeta.label} 3x3 润色与整理强度网格`}
                onPointerDown={handleGridPointerDown}
                onPointerMove={handleGridPointerMove}
                onPointerUp={handleGridPointerUp}
                onPointerCancel={handleGridPointerUp}
                onKeyDown={handleKeyDown}
              >
                {rows.map((structLvl) =>
                  cols.map((polishLvl) => {
                    const key = `${polishLvl}-${structLvl}`;
                    const isActive = cell.polish === polishLvl && cell.structure === structLvl;
                    const otherScenes = SCENE_METAS.filter((m) => {
                      if (m.id === activeScene) return false;
                      const c = config.scenes[m.id] || DEFAULT_EXPRESSION_FIELD.scenes[m.id];
                      return c.polish === polishLvl && c.structure === structLvl;
                    });
                    const isHovered = dragging && hoverCell === key && !isActive;

                    return (
                      <div
                        key={key}
                        className={`ef-cell ${isActive ? 'active' : ''} ${isHovered ? 'hovered' : ''}`}
                        style={isActive ? { background: sceneMeta.softBg } : undefined}
                      >
                        {isActive ? (
                          <div
                            className="ef-handle"
                            style={{
                              borderColor: sceneMeta.ringColor,
                              color: sceneMeta.color,
                              transform: dragging
                                ? `translate(${dragOffset.dx}px, ${dragOffset.dy}px) scale(1.06)`
                                : undefined,
                              boxShadow: otherScenes.length
                                ? otherScenes
                                    .map((os, i) => `0 0 0 ${(i + 1) * 2.5}px ${os.ringColor}`)
                                    .join(', ')
                                : undefined,
                            }}
                            title={`拖拽或点击调整 · 润色${LEVEL_NAMES[polishLvl]} / 整理${LEVEL_NAMES[structLvl]}${
                              otherScenes.length ? `（同格：${otherScenes.map((o) => o.label).join('、')}）` : ''
                            }`}
                          >
                            <Move size={15} strokeWidth={1.8} />
                          </div>
                        ) : otherScenes.length > 0 ? (
                          <div className="ef-cell-dots">
                            {otherScenes.map((os) => (
                              <span
                                key={os.id}
                                className="ef-scene-dot"
                                style={{ background: os.color }}
                                title={os.label}
                              />
                            ))}
                          </div>
                        ) : (
                          <span className="ef-empty-dot" />
                        )}
                      </div>
                    );
                  }),
                )}
              </div>

              <div className="ef-axis-x">
                <div className="ef-axis-x-line">
                  <span className="ef-axis-arrow-right" />
                </div>
                <div className="ef-axis-x-labels">
                  <span className="ef-axis-spacer" />
                  <button
                    type="button"
                    className="ef-axis-label-x"
                    onMouseEnter={() => setShowTip('polish')}
                    onMouseLeave={() => setShowTip(null)}
                    onClick={() => setShowTip((v) => (v === 'polish' ? null : 'polish'))}
                  >
                    <span>润色强度</span>
                    <HelpCircle size={13} />
                  </button>
                  <span className="ef-axis-end">强</span>
                </div>
              </div>

              {showTip && (
                <div className="ef-axis-tip">
                  {showTip === 'polish'
                    ? '润色强度：从弱到强，依次保留原口语、去除口癖与改口、进一步凝练措辞。'
                    : '整理强度：从弱到强，依次连贯成段、按语义分段（↵）、整理为编号列表。'}
                </div>
              )}
            </div>
          </div>
        </div>
      </div>
    </dialog>
  );
};
