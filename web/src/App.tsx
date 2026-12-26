import React, { useCallback, useEffect, useRef, useState } from 'react';
import { ExpressionFieldModal } from './components/ExpressionFieldModal.tsx';
import { HeaderBar } from './components/HeaderBar.tsx';
import { HistoryFeed } from './components/HistoryFeed.tsx';
import { LiveStage } from './components/LiveStage.tsx';
import { SettingsDrawer } from './components/SettingsDrawer.tsx';
import { cleanTextLocally, type HotwordItem } from './optimizer/localRules.ts';
import { CompanionClient } from './transport/companionTransport.ts';
import {
  DEFAULT_CONFIG,
  DEFAULT_EXPRESSION_FIELD,
  DEFAULT_PRESETS,
  type AppStateSnapshot,
  type ExpressionFieldConfig,
  type ExpressionSceneId,
  type HistoryRecord,
} from './transport/types.ts';
import { WebBluetoothPassportClient } from './transport/webBluetoothTransport.ts';

function initialStandaloneState(): AppStateSnapshot {
  return {
    mode: 'web-bluetooth',
    status: 'disconnected',
    deviceId: null,
    deviceName: null,
    firmware: '',
    battery: null,
    lastError: '',
    discoveredDevices: [],
    isRecording: false,
    isProcessing: false,
    livePartial: '',
    asrLoading: false,
    simulatorMode: false,
    bleAvailable: typeof navigator !== 'undefined' && 'bluetooth' in navigator,
    micAvailable: false,
    micRecording: false,
    dataDir: '',
    asr: { activeEngine: 'browser', engines: {} },
    presets: DEFAULT_PRESETS,
    config: DEFAULT_CONFIG,
    logs: [],
  };
}

export const App: React.FC = () => {
  const [theme, setTheme] = useState<'light' | 'dark'>(() => {
    const saved = localStorage.getItem('pv_theme');
    return saved === 'dark' ? 'dark' : 'light';
  });
  const [companionUrl, setCompanionUrl] = useState<string>(() => {
    return localStorage.getItem('pv_companion_url') || '';
  });
  const [state, setState] = useState<AppStateSnapshot>(initialStandaloneState);
  const [liveText, setLiveText] = useState('');
  const [history, setHistory] = useState<HistoryRecord[]>([]);
  const [query, setQuery] = useState('');
  const [settingsOpen, setSettingsOpen] = useState(false);
  const [efOpen, setEfOpen] = useState(false);
  const [toast, setToast] = useState<{ msg: string; error?: boolean } | null>(null);
  const [liveAnnouncement, setLiveAnnouncement] = useState('');

  const companionRef = useRef<CompanionClient>(new CompanionClient(companionUrl));
  const webBtRef = useRef<WebBluetoothPassportClient | null>(null);
  const unsubRef = useRef<(() => void) | null>(null);
  const toastTimerRef = useRef<number | null>(null);
  const toastRef = useRef<HTMLDivElement | null>(null);
  const modalOpenRef = useRef(false);
  modalOpenRef.current = efOpen || settingsOpen;

  const dismissToast = useCallback(() => {
    if (toastTimerRef.current) {
      window.clearTimeout(toastTimerRef.current);
      toastTimerRef.current = null;
    }
    try {
      toastRef.current?.hidePopover();
    } catch {
      // ignore if unsupported/closed
    }
    setToast(null);
  }, []);

  const showToast = useCallback((msg: string, error = false) => {
    // Do not surface background toasts while a modal <dialog> makes the page inert.
    if (modalOpenRef.current) return;
    setToast({ msg, error });
    const doc = document as Document & { ariaNotify?: (text: string) => void };
    if (typeof doc.ariaNotify === 'function') {
      doc.ariaNotify(msg);
    } else {
      setLiveAnnouncement('');
      window.requestAnimationFrame(() => setLiveAnnouncement(msg));
    }
    if (toastTimerRef.current) window.clearTimeout(toastTimerRef.current);
    toastTimerRef.current = window.setTimeout(() => {
      if (toastRef.current?.contains(document.activeElement)) return;
      dismissToast();
    }, 3200);
  }, [dismissToast]);

  useEffect(() => {
    const el = toastRef.current;
    if (!el || !toast) return;
    try {
      if (!el.matches(':popover-open')) {
        el.showPopover();
      }
    } catch {
      // fallback rendered by open state styling
    }
  }, [toast]);

  useEffect(() => {
    if (efOpen || settingsOpen) {
      dismissToast();
    }
  }, [efOpen, settingsOpen, dismissToast]);

  useEffect(() => {
    document.documentElement.setAttribute('data-theme', theme);
    localStorage.setItem('pv_theme', theme);
  }, [theme]);

  const attachCompanion = useCallback(
    async (baseUrl: string) => {
      unsubRef.current?.();
      const client = new CompanionClient(baseUrl);
      companionRef.current = client;
      const reachable = await client.probe();
      if (!reachable) return false;
      const snap = await client.getState();
      setState(snap);
      setLiveText(snap.livePartial || '');
      const recs = await client.listHistory('');
      setHistory(recs);
      unsubRef.current = client.subscribe({
        onState: (next) => {
          setState(next);
          if (next.livePartial) setLiveText(next.livePartial);
        },
        onPartial: (text, active) => {
          setLiveText(active ? text : '');
        },
        onHistory: (rec) => {
          setHistory((prev) => [rec, ...prev.filter((r) => r.id !== rec.id)]);
          setLiveText('');
        },
        onLog: () => {
          // 日志更新随 state 刷新即可，首页不渲染滚动日志
        },
      });
      return true;
    },
    [],
  );

  useEffect(() => {
    // 若页面由本地桌面端托管（同源或用户曾保存地址），自动进入 companion 模式
    void attachCompanion(companionUrl).then((ok) => {
      if (!ok) {
        setState((prev) => ({ ...prev, mode: 'web-bluetooth' }));
      }
    });
    return () => {
      unsubRef.current?.();
      webBtRef.current?.disconnect();
    };
  }, [attachCompanion, companionUrl]);

  // 搜索历史
  useEffect(() => {
    if (state.mode !== 'companion') return;
    const t = window.setTimeout(() => {
      void companionRef.current.listHistory(query).then(setHistory).catch(() => {});
    }, 180);
    return () => window.clearTimeout(t);
  }, [query, state.mode]);

  const handleCopy = useCallback(
    (text: string) => {
      void navigator.clipboard
        .writeText(text)
        .then(() => showToast('已复制到剪贴板'))
        .catch(() => showToast('复制失败，请手动复制', true));
    },
    [showToast],
  );

  const handleConnectWebBt = useCallback(async () => {
    try {
      unsubRef.current?.();
      if (!webBtRef.current) {
        webBtRef.current = new WebBluetoothPassportClient({
          onStatus: (status, info) => {
            setState((prev) => ({
              ...prev,
              mode: 'web-bluetooth',
              status,
              deviceId: info?.id ?? (status === 'disconnected' ? null : prev.deviceId),
              deviceName: info?.name ?? (status === 'disconnected' ? null : prev.deviceName),
              firmware: info?.fw ?? (status === 'disconnected' ? '' : prev.firmware),
              battery: status === 'disconnected' ? null : prev.battery,
            }));
          },
          onBattery: (bat) => {
            setState((prev) => ({ ...prev, battery: bat }));
          },
          onRecording: (recording) => {
            setState((prev) => ({ ...prev, isRecording: recording }));
            if (recording) setLiveText('');
          },
          onAudioRecorded: (wavUrl, durationMs) => {
            const raw = `浏览器直连已录制 ${(durationMs / 1000).toFixed(1)} 秒语音（点击下方播放器回放，或连接本地伴侣启用流式识别）`;
            const cleaned = cleanTextLocally(raw, state.config.hotwords, state.config.enable_rule_clean);
            const rec: HistoryRecord = {
              id: Date.now(),
              created_at: Date.now() / 1000,
              source: 'web-ble',
              engine: 'browser',
              preset: state.config.optimizer_preset,
              raw_text: raw,
              rule_text: cleaned,
              final_text: cleaned,
              llm_used: false,
              duration_ms: durationMs,
              asr_ms: 0,
              opt_ms: 0,
              audioUrl: wavUrl,
            };
            setHistory((prev) => [rec, ...prev]);
            showToast('已接收硬件录音');
          },
          onButtonAction: (act) => {
            showToast(`硬件按键：${act}`);
          },
          onLog: (message) => {
            setState((prev) => ({
              ...prev,
              logs: [...prev.logs.slice(-40), { ts: Date.now() / 1000, level: 'info', message }],
            }));
          },
        });
      }
      await webBtRef.current.connect();
      showToast('已通过浏览器蓝牙连接');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '连接失败', true);
    }
  }, [showToast, state.config.enable_rule_clean, state.config.hotwords, state.config.optimizer_preset]);

  const handleSwitchCompanion = async (url: string) => {
    const clean = url.replace(/\/+$/, '');
    localStorage.setItem('pv_companion_url', clean);
    setCompanionUrl(clean);
    const ok = await attachCompanion(clean);
    showToast(ok ? '已连接到本地伴侣服务' : '未检测到伴侣服务，保持浏览器直连模式', !ok);
  };

  const handleForget = async () => {
    if (state.mode === 'web-bluetooth') {
      webBtRef.current?.disconnect();
      showToast('已断开浏览器蓝牙');
      return;
    }
    try {
      await companionRef.current.forgetDevice();
      showToast('已忘记并断开设备');
    } catch (err) {
      showToast(err instanceof Error ? err.message : '操作失败', true);
    }
  };

  const handleToggleMic = async () => {
    if (state.mode !== 'companion') {
      showToast('请连接本地伴侣服务以启用实时语音识别', true);
      return;
    }
    try {
      if (state.micRecording) await companionRef.current.stopMic();
      else await companionRef.current.startMic();
    } catch (err) {
      showToast(err instanceof Error ? err.message : '麦克风操作失败', true);
    }
  };

  const updateConfigSafe = async (patch: Record<string, unknown>) => {
    if (state.mode === 'companion') {
      await companionRef.current.updateConfig(patch);
    } else {
      setState((prev) => ({ ...prev, config: { ...prev.config, ...patch } }));
    }
  };

  const saveHotwordsSafe = async (items: HotwordItem[]) => {
    if (state.mode === 'companion') {
      await companionRef.current.saveHotwords(items);
    } else {
      setState((prev) => ({ ...prev, config: { ...prev.config, hotwords: items } }));
    }
    showToast('热词已更新');
  };

  const updateExpressionField = async (next: ExpressionFieldConfig) => {
    setState((prev) => ({
      ...prev,
      config: { ...prev.config, expression_field: next },
    }));
    if (state.mode === 'companion') {
      try {
        await companionRef.current.updateConfig({ expression_field: next });
      } catch (err) {
        showToast(err instanceof Error ? err.message : '保存表达场失败', true);
      }
    }
  };

  const handleSelectScene = async (sceneId: ExpressionSceneId) => {
    const cur = state.config.expression_field || DEFAULT_EXPRESSION_FIELD;
    await updateExpressionField({ ...cur, active_scene: sceneId });
  };

  const filteredHistory =
    state.mode === 'companion' || !query.trim()
      ? history
      : history.filter((r) => r.final_text.includes(query.trim()) || r.raw_text.includes(query.trim()));

  return (
    <div className="page-shell">
      <HeaderBar
        state={state}
        theme={theme}
        companionUrl={companionUrl}
        onToggleTheme={() => setTheme((t) => (t === 'light' ? 'dark' : 'light'))}
        onOpenSettings={() => setSettingsOpen(true)}
        onScan={() => companionRef.current.scan(4)}
        onConnectCompanionDevice={(id, name) => companionRef.current.connectDevice(id, name)}
        onForget={handleForget}
        onConnectWebBluetooth={handleConnectWebBt}
        onSwitchCompanionUrl={handleSwitchCompanion}
      />

      <main>
        <LiveStage
          state={state}
          liveText={liveText}
          latestRecord={history[0] ?? null}
          onToggleMic={handleToggleMic}
          onSelectScene={handleSelectScene}
          onOpenExpressionField={() => setEfOpen(true)}
          onToggleLlm={async () => {
            const next = !state.config.enable_llm_polish;
            await updateConfigSafe({ enable_llm_polish: next });
            showToast(next ? '已开启可选 LLM 深度润色' : '已切换为纯本地规则清洗');
          }}
          onCopy={handleCopy}
        />

        <HistoryFeed
          records={filteredHistory}
          query={query}
          canInject={state.mode === 'companion'}
          onQueryChange={setQuery}
          onCopy={handleCopy}
          onInject={async (id) => {
            await companionRef.current.injectHistory(id);
            showToast('已重新输入到光标处');
          }}
          onDelete={async (id) => {
            if (state.mode === 'companion') {
              await companionRef.current.deleteHistory(id);
            }
            setHistory((prev) => prev.filter((r) => r.id !== id));
          }}
        />
      </main>

      <ExpressionFieldModal
        open={efOpen}
        config={state.config.expression_field || DEFAULT_EXPRESSION_FIELD}
        onClose={() => setEfOpen(false)}
        onChange={(next) => void updateExpressionField(next)}
      />

      <SettingsDrawer
        open={settingsOpen}
        state={state}
        onClose={() => setSettingsOpen(false)}
        onSaveConfig={async (patch) => {
          await updateConfigSafe(patch);
          showToast('设置已保存');
        }}
        onSaveHotwords={saveHotwordsSafe}
        onTestLlm={(params) => companionRef.current.testLlm(params)}
        onPreviewOptimize={(text) => companionRef.current.previewOptimize(text)}
        onClearHistory={async () => {
          await companionRef.current.clearHistory();
          setHistory([]);
          showToast('已清空历史');
        }}
        onToggleSimulator={(en) => companionRef.current.toggleSimulator(en)}
        onSimulatorPtt={async () => {
          await companionRef.current.simulatorPtt();
          showToast('已发送模拟语音帧');
        }}
        onPreviewCapsule={async () => {
          await companionRef.current.previewCapsule();
          showToast('已在桌面显示悬浮胶囊，按住即可拖动位置');
        }}
      />

      <div role="region" aria-label="通知" className="toast-region">
        <div
          id="pv-toast"
          ref={toastRef}
          className={`toast-popover ${toast?.error ? 'error' : ''} ${toast ? 'is-active' : ''}`}
          {...({ popover: 'manual' } as Record<string, string>)}
        >
          <span>{toast?.msg}</span>
          <button
            type="button"
            className="toast-dismiss"
            aria-label="关闭通知"
            onClick={dismissToast}
            {...({ popovertarget: 'pv-toast', popovertargetaction: 'hide' } as Record<string, string>)}
          >
            ×
          </button>
        </div>
      </div>
      <div className="sr-only" aria-live="polite">
        {liveAnnouncement}
      </div>
    </div>
  );
};
export default App;
