(() => {
  'use strict';

  const statusLabels = {
    disconnected: '未连接',
    scanning: '正在扫描…',
    connecting: '正在连接…',
    connected: '等待握手…',
    ready: '已就绪',
    error: '连接异常',
  };

  let appState = null;
  let settingsDirty = false;
  let hotwordsLoaded = false;

  const $ = (sel) => document.querySelector(sel);
  const $$ = (sel) => Array.from(document.querySelectorAll(sel));

  let toastTimer = null;
  function toast(msg, isError = false) {
    const el = $('#toast');
    el.textContent = msg;
    el.style.background = isError ? '#991b1b' : '#1e293b';
    el.hidden = false;
    clearTimeout(toastTimer);
    toastTimer = setTimeout(() => {
      el.hidden = true;
    }, 2800);
  }

  async function api(path, options = {}) {
    const res = await fetch(path, {
      headers: { 'Content-Type': 'application/json' },
      ...options,
    });
    const data = await res.json().catch(() => ({}));
    if (!res.ok) {
      throw new Error(data.error || `请求失败 (${res.status})`);
    }
    return data;
  }

  // ---------- Tab 切换 ----------
  for (const btn of $$('.tab')) {
    btn.addEventListener('click', () => {
      const target = btn.dataset.tab;
      $$('.tab').forEach((t) => t.classList.toggle('active', t === btn));
      $$('.tab-panel').forEach((p) => p.classList.toggle('active', p.id === `tab-${target}`));
      if (target === 'history') {
        void loadHistory();
      }
    });
  }

  // ---------- 渲染状态 ----------
  function renderState(state) {
    appState = state;
    const cfg = state.config || {};

    // 顶部状态胶囊
    const pill = $('#status-pill');
    pill.textContent = statusLabels[state.status] || state.status;
    pill.className = 'pill';
    if (state.status === 'ready') pill.classList.add('pill-ready');
    else if (state.status === 'error') pill.classList.add('pill-error');

    $('#recording-pill').hidden = !state.isRecording;
    $('#processing-pill').hidden = !state.isProcessing;
    if (cfg.asr_engine === 'sherpa-streaming') {
      $('#engine-pill').textContent = state.asrLoading
        ? '实时流式模型加载中…'
        : '实时流式 (Paraformer)';
    } else if (cfg.asr_engine === 'sherpa-onnx') {
      $('#engine-pill').textContent = 'SenseVoice (sherpa-onnx)';
    } else {
      $('#engine-pill').textContent = `faster-whisper (${cfg.whisper_model || ''})`;
    }

    // 实时流式识别卡片状态
    const liveDot = $('#live-dot');
    const liveMeta = $('#live-meta');
    if (state.isRecording) {
      liveDot.className = 'live-dot active';
      liveMeta.textContent = '正在实时识别… 再按一次 UP 结束并自动上屏';
    } else if (state.isProcessing) {
      liveDot.className = 'live-dot loading';
      liveMeta.textContent = '正在收尾润色并上屏…';
    } else if (state.asrLoading) {
      liveDot.className = 'live-dot loading';
      liveMeta.textContent = '正在后台预加载本地语音模型…';
    } else {
      liveDot.className = 'live-dot';
      liveMeta.textContent = '模型已就绪 · 单击硬件 UP 键开始说话';
    }
    if (state.livePartial) {
      updateLiveCaption(state.livePartial, true);
    }

    // 设备电量与充电状态
    const bat = state.battery;
    const batPill = $('#battery-pill');
    const batMeta = $('#battery-meta');
    if (bat && (bat.soc >= 0 || bat.mv > 0)) {
      const pctText = bat.soc >= 0 ? `${bat.soc}%` : `${(bat.mv / 1000).toFixed(2)}V`;
      const voltText = bat.mv > 0 ? `${(bat.mv / 1000).toFixed(2)}V` : '';
      const chargeLabel = bat.charging
        ? (bat.soc >= 100 ? '已充满' : (bat.usb ? 'USB 充电中' : '充电中'))
        : '电池供电';
      batPill.hidden = false;
      batPill.textContent = bat.charging ? `⚡ ${pctText}` : pctText;
      batPill.className = 'pill ' + (bat.charging ? 'pill-charging' : (bat.soc >= 0 && bat.soc <= 20 ? 'pill-error' : 'pill-neutral'));
      batMeta.textContent = [pctText, voltText, chargeLabel].filter(Boolean).join(' · ');
    } else {
      batPill.hidden = true;
      batMeta.textContent = '—';
    }

    // 快捷配对卡片
    $('#sim-toggle').checked = Boolean(state.simulatorMode);
    $('#current-device-name').textContent = state.deviceName || '无已连接设备';
    $('#current-device-id').textContent = state.deviceId || '—';
    $('#preferred-device').textContent = cfg.preferred_device_id
      ? `${cfg.preferred_device_name || 'AI Passport'} (${cfg.preferred_device_id})`
      : '未设置';
    $('#protocol-meta').textContent = state.firmware
      ? `BLE V1 · 固件 ${state.firmware} · IMA ADPCM 16kHz`
      : 'BLE V1 · IMA ADPCM 16kHz';
    $('#btn-forget').disabled = !cfg.preferred_device_id && !state.deviceId;

    const hint = $('#ble-hint');
    if (!state.simulatorMode && !state.bleAvailable) {
      hint.hidden = false;
      hint.textContent = '当前环境未安装 bleak，真实蓝牙暂不可用。可在 Windows 运行 start_windows.bat 安装依赖，或开启上方「模拟设备模式」体验完整链路。';
    } else if (state.lastError) {
      hint.hidden = false;
      hint.textContent = `最近错误：${state.lastError}`;
    } else {
      hint.hidden = true;
    }

    // 已发现设备列表
    const discovered = Array.isArray(state.discoveredDevices) ? state.discoveredDevices : [];
    const container = $('#discovered-container');
    const listEl = $('#discovered-list');
    listEl.replaceChildren();
    container.hidden = discovered.length === 0;
    for (const dev of discovered) {
      const row = document.createElement('div');
      row.className = 'device-item';
      const info = document.createElement('div');
      const name = document.createElement('strong');
      name.textContent = `${dev.deviceName || 'AI Passport'} (${dev.rssi} dBm)`;
      const id = document.createElement('code');
      id.textContent = dev.deviceId;
      info.append(name, id);
      const action = document.createElement('button');
      action.className = 'btn ' + (dev.deviceId === state.deviceId ? 'btn-danger' : 'btn-primary');
      action.type = 'button';
      const connected = dev.deviceId === state.deviceId && (state.status === 'ready' || state.status === 'connected');
      action.textContent = connected ? '忘记设备' : '连接并记住';
      action.addEventListener('click', async () => {
        try {
          if (connected) {
            await api('/api/ble/forget', { method: 'POST' });
            toast('已忘记并断开设备');
          } else {
            await api('/api/ble/connect', {
              method: 'POST',
              body: JSON.stringify({ deviceId: dev.deviceId, deviceName: dev.deviceName }),
            });
            toast('正在连接并记住该设备…');
          }
        } catch (err) {
          toast(err.message, true);
        }
      });
      row.append(info, action);
      listEl.append(row);
    }

    // 本机麦克风按钮
    const micBtn = $('#btn-mic-toggle');
    micBtn.textContent = state.micRecording ? '停止录音并识别' : '开始本机录音测试';
    micBtn.className = 'btn ' + (state.micRecording ? 'btn-danger' : 'btn-primary');

    // 日志
    renderLogs(state.logs || []);

    // 表达优化预设与开关
    renderPresets(state.presets || [], cfg.optimizer_preset || 'clean');
    $('#opt-rule-enabled').checked = Boolean(cfg.enable_rule_clean);
    $('#opt-llm-enabled').checked = Boolean(cfg.enable_llm_polish);

    // 热词编辑器（首次加载时填充）
    if (!hotwordsLoaded && Array.isArray(cfg.hotwords)) {
      hotwordsLoaded = true;
      $('#hotwords-editor').value = formatHotwordsText(cfg.hotwords);
    }

    // ASR 状态说明
    const asr = state.asr || {};
    const st = (asr.engines || {})['sherpa-streaming'] || {};
    const fw = (asr.engines || {})['faster-whisper'] || {};
    const sh = (asr.engines || {})['sherpa-onnx'] || {};
    $('#asr-status-box').textContent =
      `实时流式 Paraformer：${st.installed ? (st.modelDirFound ? (st.loaded ? '已加载就绪' : '已找到模型') : '未下载模型') : '未安装'} ｜ ` +
      `SenseVoice：${sh.installed ? (sh.modelDirFound ? '已找到模型' : '未下载模型') : '未安装'} ｜ ` +
      `faster-whisper：${fw.installed ? `已安装 (${fw.resolvedDevice}/${fw.resolvedComputeType})` : '未安装'} ｜ ` +
      `模型目录：${asr.modelsDir || ''}`;
    $('#data-dir-path').textContent = state.dataDir || '—';

    // 设置页表单（未处于编辑脏态时同步）
    if (!settingsDirty) {
      $('#cfg-asr-engine').value = cfg.asr_engine || 'sherpa-streaming';
      $('#cfg-streaming-dir').value = cfg.streaming_model_dir || '';
      $('#cfg-whisper-model').value = cfg.whisper_model || 'large-v3-turbo';
      $('#cfg-whisper-device').value = cfg.whisper_device || 'auto';
      $('#cfg-whisper-language').value = cfg.whisper_language || 'zh';
      $('#cfg-sherpa-dir').value = cfg.sherpa_model_dir || '';
      $('#cfg-llm-provider').value = cfg.llm_provider || 'ollama';
      $('#cfg-llm-url').value = cfg.llm_base_url || 'http://127.0.0.1:11434/v1';
      $('#cfg-llm-model').value = cfg.llm_model || 'qwen2.5:7b';
      $('#cfg-llm-timeout').value = cfg.llm_timeout_sec ?? 12;
      $('#cfg-custom-prompt').value = cfg.custom_system_prompt || '';
      $('#cfg-auto-reconnect').checked = Boolean(cfg.auto_reconnect);
      $('#cfg-auto-paste').checked = Boolean(cfg.auto_paste);
      $('#cfg-restore-clip').checked = Boolean(cfg.restore_clipboard);
    }
  }

  function updateLiveCaption(text, active) {
    const el = $('#live-caption');
    if (text && text.trim()) {
      el.textContent = text;
      el.classList.remove('placeholder');
    } else if (active) {
      el.textContent = '正在聆听…';
      el.classList.add('placeholder');
    } else {
      el.textContent = '等待语音输入…';
      el.classList.add('placeholder');
    }
  }

  function renderLogs(logs) {
    const box = $('#log-box');
    box.replaceChildren();
    for (const item of logs) {
      const line = document.createElement('p');
      line.className = 'log-line' + (item.level === 'error' ? ' log-error' : item.level === 'warn' ? ' log-warn' : '');
      const t = new Date((item.ts || 0) * 1000).toLocaleTimeString();
      line.textContent = `[${t}] ${item.message}`;
      box.append(line);
    }
    box.scrollTop = box.scrollHeight;
  }

  function appendLog(item) {
    const box = $('#log-box');
    const line = document.createElement('p');
    line.className = 'log-line' + (item.level === 'error' ? ' log-error' : item.level === 'warn' ? ' log-warn' : '');
    const t = new Date((item.ts || 0) * 1000).toLocaleTimeString();
    line.textContent = `[${t}] ${item.message}`;
    box.append(line);
    while (box.childElementCount > 40) {
      box.removeChild(box.firstElementChild);
    }
    box.scrollTop = box.scrollHeight;
  }

  function renderPresets(presets, activeId) {
    const grid = $('#preset-grid');
    grid.replaceChildren();
    for (const preset of presets) {
      const card = document.createElement('button');
      card.type = 'button';
      card.className = 'preset-card' + (preset.id === activeId ? ' active' : '');
      const title = document.createElement('strong');
      title.textContent = preset.name;
      const desc = document.createElement('p');
      desc.textContent = preset.description;
      card.append(title, desc);
      card.addEventListener('click', async () => {
        try {
          await api('/api/config', {
            method: 'PUT',
            body: JSON.stringify({ optimizer_preset: preset.id }),
          });
          toast(`已切换场景：${preset.name}`);
        } catch (err) {
          toast(err.message, true);
        }
      });
      grid.append(card);
    }
  }

  // ---------- 热词序列化 ----------
  function formatHotwordsText(items) {
    return items
      .map((item) => {
        const aliases = Array.isArray(item.aliases) ? item.aliases.filter(Boolean).join(', ') : '';
        return aliases ? `${item.term} | ${aliases}` : item.term;
      })
      .join('\n');
  }

  function parseHotwordsText(text) {
    const lines = text.split('\n');
    const items = [];
    for (const rawLine of lines) {
      const line = rawLine.trim();
      if (!line) continue;
      const [termPart, aliasPart = ''] = line.split('|');
      const term = termPart.trim();
      if (!term) continue;
      const aliases = aliasPart
        .replace(/，/g, ',')
        .split(',')
        .map((s) => s.trim())
        .filter(Boolean);
      items.push({ term, aliases });
    }
    return items;
  }

  // ---------- 历史记录 ----------
  async function loadHistory() {
    const q = encodeURIComponent($('#history-search').value.trim());
    try {
      const data = await api(`/api/history?limit=100&q=${q}`);
      const list = $('#history-list');
      list.replaceChildren();
      const records = data.records || [];
      if (records.length === 0) {
        const empty = document.createElement('p');
        empty.className = 'muted';
        empty.textContent = '暂无本地记录。连接设备或使用表达优化演练场后将显示在此处。';
        list.append(empty);
        return;
      }
      for (const rec of records) {
        const item = document.createElement('div');
        item.className = 'history-item';

        const head = document.createElement('div');
        head.className = 'history-head';
        const timeStr = new Date(rec.created_at * 1000).toLocaleString();
        head.textContent = `${timeStr} · 来源：${rec.source} · 引擎：${rec.engine} · 场景：${rec.preset}${rec.llm_used ? ' · LLM' : ''}`;

        const finalEl = document.createElement('p');
        finalEl.className = 'history-final';
        finalEl.textContent = rec.final_text;

        const rawEl = document.createElement('p');
        rawEl.className = 'history-raw';
        rawEl.textContent = rec.raw_text !== rec.final_text ? `原文：${rec.raw_text}` : '';

        const actions = document.createElement('div');
        actions.className = 'btn-row';
        const copyBtn = document.createElement('button');
        copyBtn.type = 'button';
        copyBtn.className = 'btn btn-secondary';
        copyBtn.textContent = '复制';
        copyBtn.addEventListener('click', async () => {
          try {
            await navigator.clipboard.writeText(rec.final_text);
            toast('已复制到剪贴板');
          } catch {
            toast('复制失败，请手动选中复制', true);
          }
        });

        const pasteBtn = document.createElement('button');
        pasteBtn.type = 'button';
        pasteBtn.className = 'btn btn-primary';
        pasteBtn.textContent = '重新上屏';
        pasteBtn.addEventListener('click', async () => {
          try {
            await api(`/api/history/${rec.id}/inject`, { method: 'POST' });
            toast('已触发重新上屏');
          } catch (err) {
            toast(err.message, true);
          }
        });

        const delBtn = document.createElement('button');
        delBtn.type = 'button';
        delBtn.className = 'btn btn-danger';
        delBtn.textContent = '删除';
        delBtn.addEventListener('click', async () => {
          await api(`/api/history/${rec.id}`, { method: 'DELETE' });
          void loadHistory();
        });

        actions.append(copyBtn, pasteBtn, delBtn);
        item.append(head, finalEl);
        if (rawEl.textContent) item.append(rawEl);
        item.append(actions);
        list.append(item);
      }
    } catch (err) {
      toast(err.message, true);
    }
  }

  // ---------- 绑定交互事件 ----------
  $('#sim-toggle').addEventListener('change', async (e) => {
    try {
      await api('/api/simulator/toggle', {
        method: 'POST',
        body: JSON.stringify({ enabled: e.target.checked }),
      });
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('#btn-scan').addEventListener('click', async () => {
    const btn = $('#btn-scan');
    btn.disabled = true;
    btn.textContent = '扫描中…';
    try {
      const data = await api('/api/ble/scan', {
        method: 'POST',
        body: JSON.stringify({ timeout: 4.0 }),
      });
      toast(`扫描完成，发现 ${(data.devices || []).length} 台设备`);
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
      btn.textContent = '扫描附近设备';
    }
  });

  $('#btn-forget').addEventListener('click', async () => {
    try {
      await api('/api/ble/forget', { method: 'POST' });
      toast('已忘记并断开设备');
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('#btn-mic-toggle').addEventListener('click', async () => {
    try {
      if (appState && appState.micRecording) {
        await api('/api/mic/stop', { method: 'POST' });
      } else {
        await api('/api/mic/start', { method: 'POST' });
      }
    } catch (err) {
      toast(err.message, true);
    }
  });

  $('#btn-sim-ptt').addEventListener('click', async () => {
    try {
      await api('/api/simulator/ptt', {
        method: 'POST',
        body: JSON.stringify({ frames: 20 }),
      });
      toast('已发送模拟 ADPCM 语音会话');
    } catch (err) {
      toast(err.message, true);
    }
  });

  for (const [sel, button, event] of [
    ['#btn-sim-enter', 'down', 'click'],
    ['#btn-sim-del', 'ok', 'click'],
    ['#btn-sim-clear', 'ok', 'long'],
  ]) {
    $(sel).addEventListener('click', async () => {
      try {
        await api('/api/simulator/button', {
          method: 'POST',
          body: JSON.stringify({ button, event }),
        });
      } catch (err) {
        toast(err.message, true);
      }
    });
  }

  $('#opt-rule-enabled').addEventListener('change', async (e) => {
    await api('/api/config', {
      method: 'PUT',
      body: JSON.stringify({ enable_rule_clean: e.target.checked }),
    });
  });

  $('#opt-llm-enabled').addEventListener('change', async (e) => {
    await api('/api/config', {
      method: 'PUT',
      body: JSON.stringify({ enable_llm_polish: e.target.checked }),
    });
  });

  $('#btn-run-preview').addEventListener('click', async () => {
    const text = $('#preview-input').value.trim();
    if (!text) {
      toast('请先输入测试文本', true);
      return;
    }
    const btn = $('#btn-run-preview');
    btn.disabled = true;
    try {
      const data = await api('/api/optimizer/preview', {
        method: 'POST',
        body: JSON.stringify({ text, saveHistory: true }),
      });
      const r = data.result;
      $('#preview-rule-output').textContent = r.rule_text || '—';
      $('#preview-final-output').textContent = r.final_text || '—';
      $('#preview-llm-badge').hidden = !r.llm_used;
      const metaParts = [`耗时 ${r.opt_ms} ms`];
      if (r.changes && r.changes.length) metaParts.push(`应用：${r.changes.join(' / ')}`);
      if (r.llm_error) metaParts.push(`LLM 回退：${r.llm_error}`);
      $('#preview-meta').textContent = metaParts.join(' · ');
    } catch (err) {
      toast(err.message, true);
    } finally {
      btn.disabled = false;
    }
  });

  $('#btn-save-hotwords').addEventListener('click', async () => {
    const fb = $('#hotwords-feedback');
    try {
      const hotwords = parseHotwordsText($('#hotwords-editor').value);
      await api('/api/hotwords', {
        method: 'PUT',
        body: JSON.stringify({ hotwords }),
      });
      fb.className = 'feedback';
      fb.textContent = `已保存 ${hotwords.length} 条热词。`;
      toast('热词库已更新');
    } catch (err) {
      fb.className = 'feedback error';
      fb.textContent = err.message;
    }
  });

  $('#btn-refresh-history').addEventListener('click', () => void loadHistory());
  $('#history-search').addEventListener('input', () => void loadHistory());
  $('#btn-clear-history').addEventListener('click', async () => {
    await api('/api/history/clear', { method: 'POST' });
    void loadHistory();
    toast('已清空本地历史');
  });

  // 监听设置表单编辑态，避免 SSE 覆盖正在输入的值
  for (const el of $$('#tab-settings input, #tab-settings select, #tab-settings textarea')) {
    el.addEventListener('input', () => {
      settingsDirty = true;
    });
    el.addEventListener('change', () => {
      settingsDirty = true;
    });
  }

  $('#btn-save-settings').addEventListener('click', async () => {
    const fb = $('#settings-feedback');
    const patch = {
      asr_engine: $('#cfg-asr-engine').value,
      streaming_model_dir: $('#cfg-streaming-dir').value.trim(),
      whisper_model: $('#cfg-whisper-model').value,
      whisper_device: $('#cfg-whisper-device').value,
      whisper_language: $('#cfg-whisper-language').value.trim() || 'zh',
      sherpa_model_dir: $('#cfg-sherpa-dir').value.trim(),
      llm_provider: $('#cfg-llm-provider').value,
      llm_base_url: $('#cfg-llm-url').value.trim(),
      llm_model: $('#cfg-llm-model').value.trim(),
      llm_timeout_sec: Number($('#cfg-llm-timeout').value) || 12,
      llm_api_key: $('#cfg-llm-key').value.trim(),
      custom_system_prompt: $('#cfg-custom-prompt').value.trim(),
      auto_reconnect: $('#cfg-auto-reconnect').checked,
      auto_paste: $('#cfg-auto-paste').checked,
      restore_clipboard: $('#cfg-restore-clip').checked,
    };
    try {
      await api('/api/config', { method: 'PUT', body: JSON.stringify(patch) });
      settingsDirty = false;
      $('#cfg-llm-key').value = '';
      fb.className = 'feedback';
      fb.textContent = '设置已保存到本地 ~/.passport-voice/config.json。';
      toast('设置已保存');
    } catch (err) {
      fb.className = 'feedback error';
      fb.textContent = err.message;
    }
  });

  $('#btn-test-llm').addEventListener('click', async () => {
    const fb = $('#llm-test-feedback');
    fb.className = 'feedback';
    fb.textContent = '正在探测 LLM 接口…';
    try {
      const data = await api('/api/optimizer/test-llm', {
        method: 'POST',
        body: JSON.stringify({
          llm_base_url: $('#cfg-llm-url').value.trim(),
          llm_model: $('#cfg-llm-model').value.trim(),
          llm_api_key: $('#cfg-llm-key').value.trim(),
        }),
      });
      if (data.ok) {
        const foundNote =
          data.configuredModelFound === false
            ? `（提示：列表中未找到模型 ${$('#cfg-llm-model').value.trim()}）`
            : '';
        fb.textContent = `连接成功！检测到 ${(data.models || []).length} 个可用模型 ${foundNote}`;
      } else {
        fb.className = 'feedback error';
        fb.textContent = `连接失败：${data.error || '未知错误'}`;
      }
    } catch (err) {
      fb.className = 'feedback error';
      fb.textContent = err.message;
    }
  });

  // ---------- 初始化与 SSE ----------
  function connectEvents() {
    const es = new EventSource('/api/events');
    es.onmessage = (ev) => {
      try {
        const msg = JSON.parse(ev.data);
        if (msg.type === 'state') renderState(msg.data);
        else if (msg.type === 'partial') {
          updateLiveCaption(msg.data.text || '', Boolean(msg.data.active));
        } else if (msg.type === 'log') appendLog(msg.data);
        else if (msg.type === 'history') {
          const rec = msg.data;
          if (rec && rec.final_text) {
            const lastEl = $('#live-last-final');
            lastEl.hidden = false;
            lastEl.textContent = `最近已上屏（收尾 ${rec.asr_ms}ms / 优化 ${rec.opt_ms}ms）：${rec.final_text}`;
          }
          if ($('#tab-history').classList.contains('active')) {
            void loadHistory();
          }
        }
      } catch {
        // 忽略无效消息
      }
    };
    es.onerror = () => {
      es.close();
      setTimeout(connectEvents, 2000);
    };
  }

  api('/api/state')
    .then((state) => {
      renderState(state);
      connectEvents();
    })
    .catch((err) => toast(err.message, true));
})();
