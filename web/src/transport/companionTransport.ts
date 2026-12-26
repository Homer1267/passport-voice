import type { HotwordItem } from '../optimizer/localRules.ts';
import type { AppStateSnapshot, HistoryRecord, LogEntry } from './types.ts';

export class CompanionClient {
  private baseUrl: string;
  private es: EventSource | null = null;

  constructor(baseUrl = '') {
    this.baseUrl = baseUrl.replace(/\/+$/, '');
  }

  setBaseUrl(url: string): void {
    this.baseUrl = url.replace(/\/+$/, '');
  }

  getBaseUrl(): string {
    return this.baseUrl;
  }

  private async request<T>(path: string, init?: RequestInit): Promise<T> {
    const res = await fetch(`${this.baseUrl}${path}`, {
      headers: { 'Content-Type': 'application/json', ...(init?.headers ?? {}) },
      ...init,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error((data as { error?: string }).error || `请求失败 (${res.status})`);
    }
    return data as T;
  }

  async probe(): Promise<boolean> {
    const ctrl = new AbortController();
    const timer = window.setTimeout(() => ctrl.abort(), 1400);
    try {
      const res = await fetch(`${this.baseUrl}/api/state`, { signal: ctrl.signal });
      return res.ok;
    } catch {
      return false;
    } finally {
      window.clearTimeout(timer);
    }
  }

  async getState(): Promise<AppStateSnapshot> {
    const raw = await this.request<Omit<AppStateSnapshot, 'mode'>>('/api/state');
    return { ...raw, mode: 'companion' };
  }

  subscribe(handlers: {
    onState: (s: AppStateSnapshot) => void;
    onPartial: (text: string, active: boolean) => void;
    onHistory: (rec: HistoryRecord) => void;
    onLog: (entry: LogEntry) => void;
  }): () => void {
    this.es?.close();
    const es = new EventSource(`${this.baseUrl}/api/events`);
    this.es = es;
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data) as { type: string; data: unknown };
        if (msg.type === 'state') {
          handlers.onState({ ...(msg.data as Omit<AppStateSnapshot, 'mode'>), mode: 'companion' });
        } else if (msg.type === 'partial') {
          const p = msg.data as { text?: string; active?: boolean };
          handlers.onPartial(p.text || '', Boolean(p.active));
        } else if (msg.type === 'history') {
          handlers.onHistory(msg.data as HistoryRecord);
        } else if (msg.type === 'log') {
          handlers.onLog(msg.data as LogEntry);
        }
      } catch {
        // ignore invalid SSE frames
      }
    };
    return () => {
      es.close();
      if (this.es === es) this.es = null;
    };
  }

  async scan(timeout = 4): Promise<void> {
    await this.request('/api/ble/scan', { method: 'POST', body: JSON.stringify({ timeout }) });
  }

  async connectDevice(deviceId: string, deviceName?: string): Promise<void> {
    await this.request('/api/ble/connect', {
      method: 'POST',
      body: JSON.stringify({ deviceId, deviceName }),
    });
  }

  async forgetDevice(): Promise<void> {
    await this.request('/api/ble/forget', { method: 'POST', body: '{}' });
  }

  async updateConfig(patch: Record<string, unknown>): Promise<void> {
    await this.request('/api/config', { method: 'PUT', body: JSON.stringify(patch) });
  }

  async saveHotwords(hotwords: HotwordItem[]): Promise<void> {
    await this.request('/api/hotwords', { method: 'PUT', body: JSON.stringify({ hotwords }) });
  }

  async listHistory(query = ''): Promise<HistoryRecord[]> {
    const data = await this.request<{ records: HistoryRecord[] }>(
      `/api/history?limit=80&q=${encodeURIComponent(query)}`,
    );
    return data.records || [];
  }

  async deleteHistory(id: number): Promise<void> {
    await this.request(`/api/history/${id}`, { method: 'DELETE' });
  }

  async clearHistory(): Promise<void> {
    await this.request('/api/history/clear', { method: 'POST', body: '{}' });
  }

  async injectHistory(id: number): Promise<void> {
    await this.request(`/api/history/${id}/inject`, { method: 'POST', body: '{}' });
  }

  async startMic(): Promise<void> {
    await this.request('/api/mic/start', { method: 'POST', body: '{}' });
  }

  async stopMic(): Promise<void> {
    await this.request('/api/mic/stop', { method: 'POST', body: '{}' });
  }

  async previewOptimize(text: string): Promise<{ rule_text: string; final_text: string; llm_used: boolean; llm_error: string; opt_ms: number }> {
    const data = await this.request<{
      result: { rule_text: string; final_text: string; llm_used: boolean; llm_error: string; opt_ms: number };
    }>('/api/optimizer/preview', { method: 'POST', body: JSON.stringify({ text, saveHistory: false }) });
    return data.result;
  }

  async testLlm(params: { llm_base_url: string; llm_model: string; llm_api_key?: string }): Promise<{ ok: boolean; models?: string[]; error?: string }> {
    return this.request('/api/optimizer/test-llm', { method: 'POST', body: JSON.stringify(params) });
  }

  async toggleSimulator(enabled: boolean): Promise<void> {
    await this.request('/api/simulator/toggle', { method: 'POST', body: JSON.stringify({ enabled }) });
  }

  async simulatorPtt(): Promise<void> {
    await this.request('/api/simulator/ptt', { method: 'POST', body: JSON.stringify({ frames: 20 }) });
  }

  async previewCapsule(): Promise<void> {
    await this.request('/api/capsule/preview', { method: 'POST', body: '{}' });
  }
}
