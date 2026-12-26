import React from 'react';
import { Copy, CornerDownLeft, Search, Trash2 } from 'lucide-react';
import type { HistoryRecord } from '../transport/types.ts';

interface Props {
  records: HistoryRecord[];
  query: string;
  canInject: boolean;
  onQueryChange: (q: string) => void;
  onCopy: (text: string) => void;
  onInject: (id: number) => Promise<void>;
  onDelete: (id: number) => Promise<void>;
}

function formatTime(ts: number): string {
  const d = new Date(ts * 1000);
  return d.toLocaleTimeString([], { hour: '2-digit', minute: '2-digit' });
}

export const HistoryFeed: React.FC<Props> = ({
  records,
  query,
  canInject,
  onQueryChange,
  onCopy,
  onInject,
  onDelete,
}) => {
  return (
    <section>
      <div className="history-header">
        <span className="history-title">最近记录</span>
        <div className="search-wrap">
          <Search size={13} />
          <input
            className="search-input"
            type="search"
            placeholder="搜索历史…"
            value={query}
            onChange={(e) => onQueryChange(e.target.value)}
          />
        </div>
      </div>

      {records.length === 0 ? (
        <div className="empty-state">
          {query ? '没有匹配的记录。' : '还没有转写记录。按下设备 UP 键说话，结果会自动出现在这里。'}
        </div>
      ) : (
        <div className="history-list">
          {records.map((rec) => (
            <article className="history-item" key={rec.id}>
              <p className="history-text">{rec.final_text}</p>
              {rec.raw_text && rec.raw_text !== rec.final_text && (
                <p className="history-raw">原文：{rec.raw_text}</p>
              )}
              {rec.audioUrl && <audio className="audio-preview" controls src={rec.audioUrl} />}
              <div className="history-foot">
                <span className="history-meta">
                  {formatTime(rec.created_at)} · {rec.preset}
                  {rec.llm_used ? ' · LLM' : ''}
                </span>
                <div className="history-actions">
                  <button
                    className="btn btn-ghost"
                    type="button"
                    title="复制"
                    onClick={() => onCopy(rec.final_text)}
                  >
                    <Copy size={13} />
                  </button>
                  {canInject && (
                    <button
                      className="btn btn-ghost"
                      type="button"
                      title="重新输入到光标处"
                      onClick={() => void onInject(rec.id)}
                    >
                      <CornerDownLeft size={13} />
                    </button>
                  )}
                  <button
                    className="btn btn-ghost"
                    type="button"
                    title="删除"
                    onClick={() => void onDelete(rec.id)}
                  >
                    <Trash2 size={13} />
                  </button>
                </div>
              </div>
            </article>
          ))}
        </div>
      )}
    </section>
  );
};
