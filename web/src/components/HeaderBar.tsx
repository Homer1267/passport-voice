import React, { useId, useRef, useState } from 'react';
import { BatteryCharging, Bluetooth, ChevronDown, Moon, RefreshCw, Settings, Sun, Unlink } from 'lucide-react';
import type { AppStateSnapshot } from '../transport/types.ts';
import { isWebBluetoothSupported } from '../transport/webBluetoothTransport.ts';

interface Props {
  state: AppStateSnapshot;
  theme: 'light' | 'dark';
  companionUrl: string;
  onToggleTheme: () => void;
  onOpenSettings: () => void;
  onScan: () => Promise<void>;
  onConnectCompanionDevice: (id: string, name?: string) => Promise<void>;
  onForget: () => Promise<void>;
  onConnectWebBluetooth: () => Promise<void>;
  onSwitchCompanionUrl: (url: string) => Promise<void>;
}

export const HeaderBar: React.FC<Props> = ({
  state,
  theme,
  companionUrl,
  onToggleTheme,
  onOpenSettings,
  onScan,
  onConnectCompanionDevice,
  onForget,
  onConnectWebBluetooth,
  onSwitchCompanionUrl,
}) => {
  const popoverId = useId();
  const popoverRef = useRef<HTMLDivElement | null>(null);
  const [scanning, setScanning] = useState(false);
  const [urlInput, setUrlInput] = useState(companionUrl);

  const isConnected = state.status === 'ready' || state.status === 'connected';
  const dotClass = state.isRecording
    ? 'recording'
    : state.isProcessing
      ? 'busy'
      : state.status === 'ready'
        ? 'ready'
        : state.status === 'error'
          ? 'error'
          : '';

  const label = isConnected
    ? state.deviceName || 'Passport Voice'
    : state.status === 'connecting'
      ? '连接中…'
      : state.status === 'scanning'
        ? '扫描中…'
        : '连接设备';

  const bat = state.battery;
  const batText = bat ? (bat.soc >= 0 ? `${bat.soc}%` : bat.mv > 0 ? `${(bat.mv / 1000).toFixed(2)}V` : '') : '';
  const batClass = bat?.charging ? 'charging' : bat && bat.soc >= 0 && bat.soc <= 20 ? 'low' : '';

  const closePopover = () => {
    try {
      popoverRef.current?.hidePopover();
    } catch {
      // ignore if already hidden or unsupported
    }
  };

  const handleScan = async () => {
    setScanning(true);
    try {
      await onScan();
    } finally {
      setScanning(false);
    }
  };

  return (
    <header className="header">
      <div className="brand">
        <img className="brand-icon" src="./icon.svg" alt="Passport Voice" />
        <span className="brand-title">Passport Voice</span>
        <span className="brand-tag">{state.mode === 'companion' ? 'Rust 原生引擎' : '浏览器直连'}</span>
      </div>

      <div className="header-actions">
        <button
          className="device-pill"
          type="button"
          {...({ popovertarget: popoverId } as Record<string, string>)}
        >
          <span className={`status-dot ${dotClass}`} />
          <span>{label}</span>
          {bat && batText && (
            <span className={`bat-chip ${batClass}`}>
              {bat.charging && <BatteryCharging size={13} />}
              {batText}
            </span>
          )}
          <ChevronDown size={14} style={{ opacity: 0.55 }} />
        </button>

        <div
          id={popoverId}
          ref={popoverRef}
          className="pair-popover"
          {...({ popover: 'auto' } as Record<string, string>)}
        >
          <div className="popover-title">
            <span>快捷配对</span>
            <span className="popover-mode-tag">
              {state.mode === 'companion' ? 'Rust 伴侣蓝牙' : 'Web Bluetooth'}
            </span>
          </div>

          {isConnected ? (
            <div className="pop-device-card">
              <div>
                <div className="pop-device-name">{state.deviceName || 'Passport Voice'}</div>
                <div className="pop-device-meta">
                  {state.firmware ? `固件 ${state.firmware}` : '已连接'}
                  {bat && batText
                    ? ` · ${batText}${bat.charging ? (bat.usb ? ' · USB 充电中' : ' · 充电中') : ''}`
                    : ''}
                </div>
              </div>
              <button
                className="btn btn-danger-soft btn-sm"
                type="button"
                onClick={() => void onForget()}
              >
                <Unlink size={13} />
                忘记
              </button>
            </div>
          ) : (
            <div className="note-box" style={{ marginBlockEnd: 10 }}>
              {state.mode === 'companion'
                ? '单击 AI Passport 电源键开机后，扫描即可一键配对并记住设备。'
                : '点击下方按钮直接通过浏览器蓝牙配对 AI Passport（零安装）。'}
            </div>
          )}

          {state.mode === 'companion' && (
            <>
              <div className="pop-actions">
                <button
                  className="btn btn-primary btn-sm"
                  type="button"
                  disabled={scanning}
                  onClick={() => void handleScan()}
                >
                  <RefreshCw size={13} />
                  {scanning ? '扫描中…' : '扫描附近设备'}
                </button>
              </div>

              {state.discoveredDevices.length > 0 && (
                <div className="pop-list">
                  {state.discoveredDevices.map((d) => {
                    const active = d.deviceId === state.deviceId && isConnected;
                    return (
                      <div className="pop-device-card" style={{ marginBlockEnd: 0 }} key={d.deviceId}>
                        <div>
                          <div className="pop-device-name">{d.deviceName || 'AI Passport'}</div>
                          <div className="pop-device-meta">信号 {d.rssi} dBm</div>
                        </div>
                        <button
                          className={`btn btn-sm ${active ? 'btn-soft' : 'btn-primary'}`}
                          type="button"
                          onClick={() => {
                            if (active) void onForget();
                            else void onConnectCompanionDevice(d.deviceId, d.deviceName);
                          }}
                        >
                          {active ? '断开' : '连接'}
                        </button>
                      </div>
                    );
                  })}
                </div>
              )}
            </>
          )}

          {isWebBluetoothSupported() && (
            <div className="pop-section">
              <button
                className="btn btn-soft btn-sm"
                style={{ width: '100%' }}
                type="button"
                onClick={() => {
                  closePopover();
                  void onConnectWebBluetooth();
                }}
              >
                <Bluetooth size={13} />
                使用浏览器 Web Bluetooth 直连
              </button>
            </div>
          )}

          <div className="pop-section">
            <label className="pop-label" htmlFor={`${popoverId}-url`}>
              本地 / 局域网伴侣地址（跨端联动）
            </label>
            <div style={{ display: 'flex', gap: 6 }}>
              <input
                id={`${popoverId}-url`}
                className="input"
                style={{ height: 30, fontSize: 12 }}
                placeholder="http://127.0.0.1:18923"
                value={urlInput}
                onChange={(e) => setUrlInput(e.target.value)}
              />
              <button
                className="btn btn-soft btn-sm"
                type="button"
                onClick={() => {
                  closePopover();
                  void onSwitchCompanionUrl(urlInput.trim());
                }}
              >
                连接
              </button>
            </div>
          </div>
        </div>

        <button
          className="icon-btn"
          type="button"
          title={theme === 'light' ? '切换深色模式' : '切换浅色模式'}
          aria-label={theme === 'light' ? '切换深色模式' : '切换浅色模式'}
          onClick={onToggleTheme}
        >
          {theme === 'light' ? <Moon size={16} /> : <Sun size={16} />}
        </button>

        <button
          className="icon-btn"
          type="button"
          title="设置"
          aria-label="设置"
          onClick={onOpenSettings}
        >
          <Settings size={16} />
        </button>
      </div>
    </header>
  );
};
