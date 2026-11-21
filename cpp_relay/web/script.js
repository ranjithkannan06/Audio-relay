/**
 * SyncSpeaker C++ Ultra-Low Latency Web Client Engine
 * Uses native WebSockets with zero-overhead binary audio streaming & real-time device registry.
 */
'use strict';

const CONFIG = {
  syncIntervalMs: 2000,
  toastDuration: 3500,
  defaultSamplerate: 48000,
  infoPollIntervalMs: 4000,
};

const STATE = {
  ws: null,
  connState: 'disconnected',
  isAudioUnlocked: false,
  isLiveStreaming: false,
  isPlaying: false,
  isMuted: false,
  volume: 80,
  latencyMode: 'ultra', // 'ultra' (30ms) | 'balanced' (60ms) | 'stable' (120ms)
  streamSamplerate: 48000,
  selectedAudioDevice: 'auto',
  activeAudioDevice: '',
  livePeakLevel: 0.0,
  clockOffset: 0,
  measuredLatency: 0,
  devices: new Map(),
};

const DOM = {
  appShell:           document.getElementById('app-shell'),
  connIndicator:      document.getElementById('conn-indicator'),
  connDot:            document.getElementById('conn-dot'),
  connLabel:          document.getElementById('conn-label'),
  currentIp:          document.getElementById('current-ip'),
  deviceCountDisplay: document.getElementById('device-count-display'),
  deviceCountBadge:   document.getElementById('device-count-badge'),
  audioUnlockBanner:  document.getElementById('audio-unlock-banner'),
  btnUnlockAudio:     document.getElementById('btn-unlock-audio'),
  btnToggleStream:    document.getElementById('btn-toggle-stream'),
  liveStreamLabel:    document.getElementById('live-stream-label'),
  selectAudioDevice:  document.getElementById('select-audio-device'),
  audioMeterFill:     document.getElementById('audio-meter-fill'),
  audioMeterValue:    document.getElementById('audio-meter-value'),
  latencyModeBadge:   document.getElementById('latency-mode-badge'),
  latencyPills:       document.querySelectorAll('.latency-pill'),
  btnPlayPause:       document.getElementById('btn-play-pause'),
  btnStop:            document.getElementById('btn-stop'),
  btnReconnect:       document.getElementById('btn-reconnect'),
  btnMute:            document.getElementById('btn-mute'),
  volumeSlider:       document.getElementById('volume-slider'),
  volumeValue:        document.getElementById('volume-value'),
  quickConnStatus:    document.getElementById('quick-conn-status'),
  quickServerIp:      document.getElementById('quick-server-ip'),
  quickPort:          document.getElementById('quick-port'),
  quickLatency:       document.getElementById('quick-latency'),
  deviceGrid:         document.getElementById('device-grid'),
  deviceEmpty:        document.getElementById('device-empty'),
  audioStatusPill:    document.getElementById('audio-status-pill'),
};

const Toast = (() => {
  const container = document.getElementById('toast-container');
  function show(title, message, type = 'info') {
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = `toast toast--${type}`;
    toast.innerHTML = `<div class="toast__content"><strong>${title}</strong><p>${message}</p></div>`;
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      setTimeout(() => toast.remove(), 300);
    }, CONFIG.toastDuration);
  }
  return { show };
})();

// Escape HTML for safe rendering
function escapeHtml(str) {
  if (!str) return '';
  return String(str)
    .replace(/&/g, '&amp;')
    .replace(/</g, '&lt;')
    .replace(/>/g, '&gt;')
    .replace(/"/g, '&quot;')
    .replace(/'/g, '&#039;');
}

// OS Icon SVG generator
function getOsIcon(os) {
  const lc = (os || '').toLowerCase();
  if (lc.includes('android')) {
    return `<svg viewBox="0 0 24 24" fill="none"><path d="M6 18V9h12v9a2 2 0 01-2 2H8a2 2 0 01-2-2zM4 9h16M9 3l1.5 3M15 3l-1.5 3M9 12v3M15 12v3" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
  }
  if (lc.includes('ios') || lc.includes('iphone') || lc.includes('ipad') || lc.includes('mac')) {
    return `<svg viewBox="0 0 24 24" fill="none"><rect x="6" y="2" width="12" height="20" rx="2" stroke="currentColor" stroke-width="2"/><circle cx="12" cy="18" r="1" fill="currentColor"/></svg>`;
  }
  if (lc.includes('windows')) {
    return `<svg viewBox="0 0 24 24" fill="none"><rect x="3" y="3" width="8" height="8" rx="1" stroke="currentColor" stroke-width="2"/><rect x="13" y="3" width="8" height="8" rx="1" stroke="currentColor" stroke-width="2"/><rect x="3" y="13" width="8" height="8" rx="1" stroke="currentColor" stroke-width="2"/><rect x="13" y="13" width="8" height="8" rx="1" stroke="currentColor" stroke-width="2"/></svg>`;
  }
  return `<svg viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="10" stroke="currentColor" stroke-width="2"/><path d="M9 9h.01M15 9h.01M9.5 15a5 5 0 005 0" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
}

// Connected Device Registry & UI Renderer
const DeviceRegistry = (() => {
  function updateList(deviceArray) {
    if (!Array.isArray(deviceArray)) return;

    const oldIds = new Set(STATE.devices.keys());
    const newIds = new Set();

    deviceArray.forEach(d => {
      if (d && d.id) {
        newIds.add(d.id);
        if (!oldIds.has(d.id)) {
          Toast.show('Device Connected', `${d.name || 'A new device'} joined the stream.`, 'info');
        }
        STATE.devices.set(d.id, d);
      }
    });

    // Remove devices that disconnected
    oldIds.forEach(id => {
      if (!newIds.has(id)) {
        const dev = STATE.devices.get(id);
        if (dev) {
          Toast.show('Device Left', `${dev.name || 'A device'} disconnected.`, 'warning');
        }
        STATE.devices.delete(id);
      }
    });

    render();
  }

  function render() {
    const count = STATE.devices.size;

    // Update navbar count & section badge
    if (DOM.deviceCountDisplay) {
      DOM.deviceCountDisplay.textContent = count;
    }
    if (DOM.deviceCountBadge) {
      DOM.deviceCountBadge.textContent = `${count} device${count === 1 ? '' : 's'}`;
    }

    if (!DOM.deviceGrid) return;

    // Toggle empty state placeholder
    if (DOM.deviceEmpty) {
      DOM.deviceEmpty.style.display = count > 0 ? 'none' : 'flex';
    }

    // Remove existing device cards
    DOM.deviceGrid.querySelectorAll('.device-card').forEach(el => el.remove());

    // Render cards for all connected devices
    STATE.devices.forEach(dev => {
      const card = document.createElement('div');
      card.className = 'device-card';
      card.setAttribute('role', 'listitem');
      card.dataset.deviceId = dev.id;

      card.innerHTML = `
        <div class="device-card__header">
          <div class="device-card__icon" aria-hidden="true">
            ${getOsIcon(dev.os)}
          </div>
          <div style="flex:1;min-width:0">
            <p class="device-card__name">${escapeHtml(dev.name || 'Audio Client')}</p>
            <span class="status-badge status-badge--connected">Connected</span>
          </div>
        </div>
        <div class="device-card__meta">
          <div class="device-meta-row">
            <span class="device-meta-row__key">IP Address</span>
            <span class="device-meta-row__val">${escapeHtml(dev.ip || '127.0.0.1')}</span>
          </div>
          <div class="device-meta-row">
            <span class="device-meta-row__key">Platform</span>
            <span class="device-meta-row__val">${escapeHtml(dev.os || 'Web Client')}</span>
          </div>
          <div class="device-meta-row">
            <span class="device-meta-row__key">Latency</span>
            <span class="device-meta-row__val">${escapeHtml(String(dev.latency || '< 10 ms'))}</span>
          </div>
        </div>
      `;
      DOM.deviceGrid.appendChild(card);
    });
  }

  return {
    updateList,
    render,
  };
})();

// Web Audio API Engine
const AudioEngine = (() => {
  let ctx = null;
  let gainNode = null;
  let scheduledEndTime = 0;
  let activeSources = new Set();
  let lastMeterUpdate = 0;

  function init() {
    if (!ctx) {
      const AudioCtx = window.AudioContext || window.webkitAudioContext;
      ctx = new AudioCtx({ latencyHint: 'interactive', sampleRate: 48000 });
      gainNode = ctx.createGain();
      gainNode.gain.value = STATE.volume / 100;
      gainNode.connect(ctx.destination);
    }
  }

  async function unlock() {
    init();
    if (ctx && ctx.state === 'suspended') {
      try { await ctx.resume(); } catch (e) {}
    }
    // Play inaudible unlock buffer
    try {
      const buf = ctx.createBuffer(1, 1, 48000);
      const src = ctx.createBufferSource();
      src.buffer = buf;
      src.connect(ctx.destination);
      src.start();
    } catch (e) {}

    STATE.isAudioUnlocked = true;
    if (DOM.audioUnlockBanner) {
      DOM.audioUnlockBanner.classList.add('hidden');
    }
    if (DOM.audioStatusPill) {
      DOM.audioStatusPill.className = 'audio-status-pill unlocked';
      DOM.audioStatusPill.textContent = '🔊 Audio Output Active';
    }
    Toast.show('Audio Output Active', 'Ultra-low latency audio output unlocked!', 'success');
  }

  function handlePcmChunk(arrayBuffer) {
    if (!ctx) init();
    if (ctx && ctx.state === 'running' && !STATE.isAudioUnlocked) {
      STATE.isAudioUnlocked = true;
      if (DOM.audioStatusPill) {
        DOM.audioStatusPill.className = 'audio-status-pill unlocked';
        DOM.audioStatusPill.textContent = '🔊 Audio Output Active';
      }
      if (DOM.audioUnlockBanner) {
        DOM.audioUnlockBanner.classList.add('hidden');
      }
    }
    if (!STATE.isAudioUnlocked) return;
    if (ctx.state === 'suspended') {
      ctx.resume().catch(() => {});
    }

    const numBytes = arrayBuffer.byteLength - (arrayBuffer.byteLength % 2);
    if (numBytes <= 0) return;

    const int16 = new Int16Array(arrayBuffer, 0, numBytes / 2);
    const numFrames = Math.floor(int16.length / 2);
    if (numFrames <= 0) return;

    const sRate = STATE.streamSamplerate || 48000;
    const buffer = ctx.createBuffer(2, numFrames, sRate);
    const left = buffer.getChannelData(0);
    const right = buffer.getChannelData(1);

    let peak = 0;
    for (let i = 0; i < numFrames; i++) {
      const valL = int16[i * 2] / 32768.0;
      const valR = int16[i * 2 + 1] / 32768.0;
      left[i] = valL;
      right[i] = valR;
      const absVal = Math.max(Math.abs(valL), Math.abs(valR));
      if (absVal > peak) peak = absVal;
    }

    const nowWall = performance.now();
    if (nowWall - lastMeterUpdate > 45) {
      lastMeterUpdate = nowWall;
      updateMeter(peak);
    }

    // Low Latency Buffer Profiles
    const now = ctx.currentTime;
    let targetCushion = 0.030; // 30ms ultra low latency
    let maxBufferLead = 0.120; // 120ms max lead before catching up

    if (STATE.latencyMode === 'balanced') {
      targetCushion = 0.060;
      maxBufferLead = 0.200;
    } else if (STATE.latencyMode === 'stable') {
      targetCushion = 0.120;
      maxBufferLead = 0.350;
    }

    let startTime;
    if (scheduledEndTime < now) {
      startTime = now + targetCushion;
    } else if ((scheduledEndTime - now) > maxBufferLead) {
      clearSources();
      startTime = now + targetCushion;
    } else {
      startTime = scheduledEndTime;
    }

    const source = ctx.createBufferSource();
    source.buffer = buffer;
    source.connect(gainNode);

    source.onended = () => {
      activeSources.delete(source);
      try { source.disconnect(); } catch {}
    };
    activeSources.add(source);

    source.start(startTime);
    scheduledEndTime = startTime + buffer.duration;
  }

  function clearSources() {
    activeSources.forEach(s => {
      try { s.stop(); s.disconnect(); } catch {}
    });
    activeSources.clear();
    scheduledEndTime = 0;
  }

  function setVolume(val) {
    STATE.volume = val;
    if (gainNode) {
      gainNode.gain.value = STATE.isMuted ? 0 : val / 100;
    }
  }

  function toggleMute() {
    STATE.isMuted = !STATE.isMuted;
    if (gainNode) {
      gainNode.gain.value = STATE.isMuted ? 0 : STATE.volume / 100;
    }
    return STATE.isMuted;
  }

  function updateMeter(peak) {
    if (!DOM.audioMeterFill || !DOM.audioMeterValue) return;
    const pct = Math.min(100, Math.round(peak * 120));
    DOM.audioMeterFill.style.width = `${pct}%`;
    DOM.audioMeterValue.textContent = `${pct}%`;
  }

  return {
    init,
    unlock,
    handlePcmChunk,
    clearSources,
    setVolume,
    toggleMute,
    updateMeter,
  };
})();

// WebSocket Connection Manager
const Network = (() => {
  let ws = null;
  let syncTimer = null;
  let infoPollTimer = null;

  function connect() {
    const proto = location.protocol === 'https:' ? 'wss:' : 'ws:';
    const host = location.host || 'localhost:5000';
    const wsUrl = `${proto}//${host}/ws`;

    if (DOM.connLabel) DOM.connLabel.textContent = 'Connecting...';
    if (DOM.connDot) DOM.connDot.className = 'conn-indicator__dot connecting';

    try {
      ws = new WebSocket(wsUrl);
      ws.binaryType = 'arraybuffer';
      STATE.ws = ws;

      ws.onopen = () => {
        STATE.connState = 'connected';
        if (DOM.connLabel) DOM.connLabel.textContent = 'Connected (C++ Core)';
        if (DOM.connDot) DOM.connDot.className = 'conn-indicator__dot connected';
        if (DOM.quickConnStatus) DOM.quickConnStatus.textContent = 'Connected';
        if (DOM.currentIp) DOM.currentIp.textContent = location.hostname;
        if (DOM.quickServerIp) DOM.quickServerIp.textContent = location.hostname;
        if (DOM.quickPort) DOM.quickPort.textContent = location.port || '5000';

        Toast.show('Connected', 'Connected to C++ Low-Latency Relay Server!', 'success');
        startClockSync();
        loadAudioDevices();
        pollServerInfo(); // Immediate fetch of connected devices and metadata
        startInfoPolling();
      };

      ws.onclose = () => {
        STATE.connState = 'disconnected';
        if (DOM.connLabel) DOM.connLabel.textContent = 'Disconnected';
        if (DOM.connDot) DOM.connDot.className = 'conn-indicator__dot disconnected';
        if (DOM.quickConnStatus) DOM.quickConnStatus.textContent = 'Disconnected';
        stopClockSync();
        stopInfoPolling();
        setTimeout(connect, 2000);
      };

      ws.onerror = (err) => {
        console.warn('WebSocket error:', err);
      };

      ws.onmessage = (event) => {
        if (event.data instanceof ArrayBuffer) {
          // Ultra-fast binary PCM audio chunk!
          AudioEngine.handlePcmChunk(event.data);
        } else if (typeof event.data === 'string') {
          try {
            const data = JSON.parse(event.data);
            handleJsonMessage(data);
          } catch (e) {}
        }
      };
    } catch (e) {
      setTimeout(connect, 2000);
    }
  }

  function handleJsonMessage(data) {
    if (data.event === 'pong_sync') {
      const now = Date.now();
      const rtt = now - data.client_t0;
      STATE.measuredLatency = Math.round(rtt / 2);
      if (DOM.quickLatency) {
        DOM.quickLatency.textContent = `${STATE.measuredLatency} ms`;
      }
    } else if (data.event === 'device_list') {
      // Live device registry broadcast
      DeviceRegistry.updateList(data.devices || []);
    } else if (data.event === 'sync_state') {
      if (data.devices) {
        DeviceRegistry.updateList(data.devices);
      }
      if (data.sample_rate) {
        STATE.streamSamplerate = data.sample_rate;
      }
      if (typeof data.is_streaming === 'boolean') {
        updateStreamingUI(data.is_streaming, data.active_device);
      }
      if (data.selected_device && DOM.selectAudioDevice) {
        STATE.selectedAudioDevice = data.selected_device;
        DOM.selectAudioDevice.value = data.selected_device;
      }
    } else if (data.event === 'stream_started') {
      updateStreamingUI(true, data.active_device);
      Toast.show('Stream Started', `Capturing: ${data.active_device || 'System Audio'}`, 'success');
    } else if (data.event === 'stream_stopped') {
      updateStreamingUI(false);
      Toast.show('Stream Stopped', 'Live laptop audio stream paused.', 'info');
    } else if (data.event === 'device_changed') {
      STATE.selectedAudioDevice = data.selected_device;
      if (DOM.selectAudioDevice) {
        DOM.selectAudioDevice.value = data.selected_device;
      }
      Toast.show('Audio Device Switched', `Active: ${data.active_device || data.selected_device}`, 'info');
    }
  }

  function sendJson(obj) {
    if (ws && ws.readyState === WebSocket.OPEN) {
      ws.send(JSON.stringify(obj));
    }
  }

  function startClockSync() {
    stopClockSync();
    syncTimer = setInterval(() => {
      sendJson({ event: 'ping_sync', client_t0: Date.now() });
    }, CONFIG.syncIntervalMs);
  }

  function stopClockSync() {
    if (syncTimer) {
      clearInterval(syncTimer);
      syncTimer = null;
    }
  }

  function startInfoPolling() {
    stopInfoPolling();
    infoPollTimer = setInterval(pollServerInfo, CONFIG.infoPollIntervalMs);
  }

  function stopInfoPolling() {
    if (infoPollTimer) {
      clearInterval(infoPollTimer);
      infoPollTimer = null;
    }
  }

  return { connect, sendJson };
})();

function updateStreamingUI(isStreaming, deviceName = '') {
  STATE.isLiveStreaming = isStreaming;
  if (DOM.btnToggleStream) {
    DOM.btnToggleStream.classList.toggle('live-active', isStreaming);
  }
  if (DOM.liveStreamLabel) {
    DOM.liveStreamLabel.textContent = isStreaming ? '🔴 Stop Live Stream' : '🔴 Stream Laptop Audio (Live)';
  }
}

async function pollServerInfo() {
  try {
    const res = await fetch('/api/info');
    if (!res.ok) return;
    const info = await res.json();
    if (info && info.devices) {
      DeviceRegistry.updateList(info.devices);
    }
    if (info && info.sample_rate) {
      STATE.streamSamplerate = info.sample_rate;
    }
    if (info && typeof info.is_streaming === 'boolean') {
      updateStreamingUI(info.is_streaming, info.active_device);
    }
    if (info && info.ips && info.ips.length > 0 && DOM.currentIp) {
      DOM.currentIp.textContent = info.ips[0];
      if (DOM.quickServerIp) DOM.quickServerIp.textContent = info.ips[0];
    }
  } catch (e) {}
}

async function loadAudioDevices() {
  try {
    const res = await fetch('/api/audio_devices');
    const data = await res.json();
    if (data && data.devices && DOM.selectAudioDevice) {
      DOM.selectAudioDevice.innerHTML = '<option value="auto">⚡ Auto-Detect Host Sound</option>';
      data.devices.forEach(dev => {
        const opt = document.createElement('option');
        opt.value = dev.name;
        opt.textContent = `${dev.name}${dev.is_default ? ' [Default]' : ''}`;
        if (dev.name === data.selected_device) opt.selected = true;
        DOM.selectAudioDevice.appendChild(opt);
      });
      if (data.selected_device) {
        DOM.selectAudioDevice.value = data.selected_device;
      }
    }
  } catch (e) {}
}

// UI Event Listeners
document.addEventListener('DOMContentLoaded', () => {
  AudioEngine.init();

  // Show unlock banner so mobile and remote devices know to tap to activate audio
  if (!STATE.isAudioUnlocked && DOM.audioUnlockBanner) {
    DOM.audioUnlockBanner.classList.remove('hidden');
  }

  if (DOM.btnUnlockAudio) {
    DOM.btnUnlockAudio.addEventListener('click', (e) => {
      e.stopPropagation();
      AudioEngine.unlock();
    });
  }

  // Any user interaction unlocks Web Audio on mobile/Safari
  const interactionUnlock = () => {
    if (!STATE.isAudioUnlocked) AudioEngine.unlock();
  };
  window.addEventListener('click', interactionUnlock, { passive: true });
  window.addEventListener('touchstart', interactionUnlock, { passive: true });

  if (DOM.btnToggleStream) {
    DOM.btnToggleStream.addEventListener('click', () => {
      if (!STATE.isAudioUnlocked) AudioEngine.unlock();
      if (STATE.isLiveStreaming) {
        Network.sendJson({ event: 'request_stop_stream' });
      } else {
        Network.sendJson({ event: 'request_start_stream' });
      }
    });
  }

  if (DOM.selectAudioDevice) {
    DOM.selectAudioDevice.addEventListener('change', (e) => {
      const dev = e.target.value;
      fetch(`/api/select_device?device=${encodeURIComponent(dev)}`);
      Network.sendJson({ event: 'select_device', device: dev });
    });
  }

  if (DOM.latencyPills) {
    DOM.latencyPills.forEach(pill => {
      pill.addEventListener('click', () => {
        DOM.latencyPills.forEach(p => p.classList.remove('active'));
        pill.classList.add('active');
        STATE.latencyMode = pill.dataset.mode || 'ultra';
        if (DOM.latencyModeBadge) {
          DOM.latencyModeBadge.textContent = pill.textContent.trim();
        }
      });
    });
  }

  if (DOM.volumeSlider) {
    DOM.volumeSlider.addEventListener('input', (e) => {
      const val = parseInt(e.target.value, 10);
      AudioEngine.setVolume(val);
      if (DOM.volumeValue) DOM.volumeValue.textContent = `${val}%`;
    });
  }

  if (DOM.btnMute) {
    DOM.btnMute.addEventListener('click', () => {
      const muted = AudioEngine.toggleMute();
      DOM.btnMute.classList.toggle('muted', muted);
    });
  }

  if (DOM.btnPlayPause) {
    DOM.btnPlayPause.addEventListener('click', () => {
      if (!STATE.isAudioUnlocked) AudioEngine.unlock();
      Network.sendJson({ event: 'request_play', file: 'audio/sample.wav', delay: 0.3 });
    });
  }

  if (DOM.btnStop) {
    DOM.btnStop.addEventListener('click', () => {
      Network.sendJson({ event: 'request_stop' });
    });
  }

  Network.connect();
  loadAudioDevices();
});
