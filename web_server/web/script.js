/* =================================================================
   SYNCSPEAKER — script.js
   Simplified Single-Page Vanilla JS Client
   Features: Socket.IO, Audio Engine, Device Registry, Toast
             Notifications, Settings Persistence, Keyboard Shortcuts,
             Progress Bar, Volume Control, Theme Toggle
   Author: SyncSpeaker Team  |  Version: 1.0.0
================================================================= */

'use strict';

/* =================================================================
   1. CONFIGURATION & CONSTANTS
   Central config object.
================================================================= */
const CONFIG = {
  /** Default Socket.IO server address */
  wsAddress: 'http://localhost:5000',

  /** Audio file served from the web/ directory */
  audioFile: 'audio/sample.wav',

  /** Auto-reconnect settings */
  reconnect: {
    initialDelay: 1500,   // ms before first retry
    maxDelay: 30000,      // ms cap for exponential back-off
    factor: 1.5,          // back-off multiplier
  },

  /** Toast auto-dismiss duration (ms) */
  toastDuration: 4000,

  /** Settings localStorage key */
  storageKey: 'syncspeaker_settings',
};

/* =================================================================
   2. APPLICATION STATE
   Single source of truth.
================================================================= */
const STATE = {
  /** Socket.IO reference */
  socket: null,

  /** Connection lifecycle state */
  connState: 'disconnected',  // 'connecting' | 'connected' | 'disconnected' | 'reconnecting'

  /** Reconnect timer handle */
  reconnectTimer: null,

  /** Current reconnect delay (ms) */
  reconnectDelay: CONFIG.reconnect.initialDelay,

  /** Audio playing state */
  isPlaying: false,

  /** Audio muted state */
  isMuted: false,

  /** Current volume (0–100) */
  volume: 80,

  /** Connected devices registry { id -> { name, os, latency, status } } */
  devices: new Map(),

  /** Progress animation frame handle */
  progressRafId: null,

  /** Ping interval handle */
  pingInterval: null,

  /** Ping sent timestamp */
  pingSentAt: null,
};

/* =================================================================
   3. DOM REFERENCES
   Cached element lookups.
================================================================= */
const DOM = {
  /* Layout */
  appShell:           document.getElementById('app-shell'),

  /* Top nav */
  connIndicator:      document.getElementById('conn-indicator'),
  connDot:            document.getElementById('conn-dot'),
  connLabel:          document.getElementById('conn-label'),
  currentIp:          document.getElementById('current-ip'),
  deviceCountDisplay: document.getElementById('device-count-display'),

  /* Player */
  playerCard:         document.querySelector('.player-card'),
  currentFilename:    document.getElementById('current-filename'),
  currentDuration:    document.getElementById('current-duration'),
  currentTime:        document.getElementById('current-time'),
  totalTime:          document.getElementById('total-time'),
  progressTrack:      document.getElementById('progress-track'),
  progressFill:       document.getElementById('progress-fill'),
  progressThumb:      document.getElementById('progress-thumb'),

  /* Controls */
  btnPlayPause:       document.getElementById('btn-play-pause'),
  btnStop:            document.getElementById('btn-stop'),
  btnReconnect:       document.getElementById('btn-reconnect'),
  btnMute:            document.getElementById('btn-mute'),
  iconPlay:           document.querySelector('#btn-play-pause .icon-play'),
  iconPause:          document.querySelector('#btn-play-pause .icon-pause'),
  iconVol:            document.querySelector('#btn-mute .icon-vol'),
  iconMute:           document.querySelector('#btn-mute .icon-mute'),

  /* Volume */
  volumeSlider:       document.getElementById('volume-slider'),
  volumeValue:        document.getElementById('volume-value'),

  /* Quick stats */
  quickConnStatus:    document.getElementById('quick-conn-status'),
  quickServerIp:      document.getElementById('quick-server-ip'),
  quickPort:          document.getElementById('quick-port'),
  quickLatency:       document.getElementById('quick-latency'),

  /* Devices */
  deviceGrid:         document.getElementById('device-grid'),
  deviceEmpty:        document.getElementById('device-empty'),
  deviceCountBadge:   document.getElementById('device-count-badge'),

  /* Settings */
  settingsForm:       document.getElementById('settings-form'),
  toggleDarkMode:     document.getElementById('toggle-dark-mode'),
  settingsSyncDelay:  document.getElementById('settings-sync-delay'),
  settingsWsAddress:  document.getElementById('settings-ws-address'),
  btnSaveSettings:    document.getElementById('btn-save-settings'),
  btnResetSettings:   document.getElementById('btn-reset-settings'),

  /* Toast */
  toastContainer:     document.getElementById('toast-container'),
};

/* =================================================================
   4. AUDIO ENGINE
   Controls the local audio playback.
================================================================= */
const AudioEngine = (() => {
  const audio = new Audio(CONFIG.audioFile);
  audio.preload = 'auto';
  audio.volume = STATE.volume / 100;

  /** Start playback from current position */
  function play() {
    audio.play().then(() => {
      STATE.isPlaying = true;
      _updatePlayUI(true);
      _startProgressLoop();
      Toast.show('Audio Started', '▶ Playback has begun.', 'success');
    }).catch(err => {
      Toast.show('Playback Error', err.message, 'error');
    });
  }

  /** Pause playback */
  function pause() {
    audio.pause();
    STATE.isPlaying = false;
    _updatePlayUI(false);
    _stopProgressLoop();
    Toast.show('Audio Paused', '⏸ Playback paused.', 'warning');
  }

  /** Stop playback and reset to start */
  function stop() {
    audio.pause();
    audio.currentTime = 0;
    STATE.isPlaying = false;
    _updatePlayUI(false);
    _stopProgressLoop();
    _updateProgress(0, audio.duration || 0);
    Toast.show('Audio Stopped', '⏹ Playback stopped.', 'info');
  }

  /** Toggle play/pause */
  function togglePlayPause() {
    if (STATE.isPlaying) {
      pause();
    } else {
      play();
    }
  }

  /** Set volume (0–100) */
  function setVolume(value) {
    const clamped = Math.max(0, Math.min(100, value));
    STATE.volume = clamped;
    audio.volume = clamped / 100;
    DOM.volumeValue.textContent = `${clamped}%`;
    DOM.volumeSlider.value = clamped;
    DOM.volumeSlider.setAttribute('aria-valuenow', clamped);
  }

  /** Toggle mute */
  function toggleMute() {
    STATE.isMuted = !STATE.isMuted;
    audio.muted = STATE.isMuted;
    _updateMuteUI(STATE.isMuted);
  }

  /** Seek to a fraction (0.0–1.0) of the track */
  function seekTo(fraction) {
    if (!isNaN(audio.duration) && audio.duration > 0) {
      audio.currentTime = fraction * audio.duration;
    }
  }

  /** Update file name in the player UI */
  function setFile(filename) {
    CONFIG.audioFile = filename;
    audio.src = filename;
    audio.load();
    const shortName = filename.split('/').pop();
    DOM.currentFilename.textContent = shortName;
    DOM.currentFilename.title = shortName;
  }

  /* ---- Private helpers ---- */

  function _updatePlayUI(playing) {
    DOM.btnPlayPause.setAttribute('aria-label', playing ? 'Pause audio' : 'Play audio');
    DOM.btnPlayPause.setAttribute('aria-pressed', String(playing));
    DOM.iconPlay.classList.toggle('hidden', playing);
    DOM.iconPause.classList.toggle('hidden', !playing);
    DOM.playerCard.classList.toggle('playing', playing);
  }

  function _updateMuteUI(muted) {
    DOM.btnMute.setAttribute('aria-label', muted ? 'Unmute audio' : 'Mute audio');
    DOM.btnMute.setAttribute('aria-pressed', String(muted));
    DOM.iconVol.classList.toggle('hidden', muted);
    DOM.iconMute.classList.toggle('hidden', !muted);
  }

  function _startProgressLoop() {
    if (STATE.progressRafId) return;
    function tick() {
      if (audio.duration && !isNaN(audio.duration)) {
        _updateProgress(audio.currentTime, audio.duration);
      }
      if (STATE.isPlaying) {
        STATE.progressRafId = requestAnimationFrame(tick);
      }
    }
    STATE.progressRafId = requestAnimationFrame(tick);
  }

  function _stopProgressLoop() {
    if (STATE.progressRafId) {
      cancelAnimationFrame(STATE.progressRafId);
      STATE.progressRafId = null;
    }
  }

  function _updateProgress(current, total) {
    const pct = total > 0 ? (current / total) * 100 : 0;
    DOM.progressFill.style.width = `${pct}%`;
    DOM.progressThumb.style.left = `${pct}%`;
    DOM.progressTrack.setAttribute('aria-valuenow', Math.round(pct));
    DOM.currentTime.textContent = _formatTime(current);
    DOM.totalTime.textContent = _formatTime(total);
    DOM.currentDuration.textContent = `${_formatTime(current)} / ${_formatTime(total)}`;
  }

  function _formatTime(sec) {
    if (!sec || isNaN(sec)) return '0:00';
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${s.toString().padStart(2, '0')}`;
  }

  /* Audio element events */
  audio.addEventListener('ended', () => {
    STATE.isPlaying = false;
    _updatePlayUI(false);
    _stopProgressLoop();
    _updateProgress(0, audio.duration || 0);
  });

  audio.addEventListener('loadedmetadata', () => {
    _updateProgress(0, audio.duration);
  });

  return { play, pause, stop, togglePlayPause, setVolume, toggleMute, seekTo, setFile };
})();

/* =================================================================
   5. SOCKET.IO MANAGER
   Handles connection lifecycle with Socket.IO.
================================================================= */
const WSManager = (() => {

  /** Open a Socket.IO connection to the configured address */
  function connect() {
    if (STATE.socket && STATE.socket.connected) {
      return; // Already connected
    }

    let address = Settings.get('wsAddress') || CONFIG.wsAddress;
    
    // Automatically use the page's served origin if loaded via HTTP locally
    if (window.location.protocol.startsWith('http') && 
        !window.location.hostname.includes('vercel.app') &&
        window.location.port) {
      address = window.location.origin;
    }

    // Normalize protocol
    address = address.replace(/^ws/, 'http');

    _setConnState('connecting');

    try {
      STATE.socket = io(address, {
        reconnection: false, // Handle reconnection manually with back-off
        timeout: 5000
      });
    } catch (err) {
      _scheduleReconnect();
      return;
    }

    STATE.socket.on('connect', _onOpen);
    STATE.socket.on('disconnect', _onClose);
    STATE.socket.on('connect_error', _onError);
    
    /* Events emitted by the server */
    STATE.socket.on('play', (data) => {
      if (data && data.file) AudioEngine.setFile(data.file);
      AudioEngine.play();
    });
    
    STATE.socket.on('pause', () => {
      AudioEngine.pause();
    });
    
    STATE.socket.on('stop', () => {
      AudioEngine.stop();
    });
    
    STATE.socket.on('volume', (data) => {
      if (data && typeof data.value === 'number') {
        AudioEngine.setVolume(data.value);
      }
    });

    STATE.socket.on('device_connected', (data) => {
      if (data && data.device) {
        DeviceRegistry.addDevice(data.device);
      }
    });

    STATE.socket.on('device_disconnected', (data) => {
      if (data && data.device_id) {
        DeviceRegistry.removeDevice(data.device_id);
      }
    });

    STATE.socket.on('device_list', (data) => {
      if (data && data.devices) {
        data.devices.forEach(d => DeviceRegistry.addDevice(d));
      }
    });

    STATE.socket.on('pong_latency', () => {
      _handlePong();
    });
  }

  /** Disconnect gracefully */
  function disconnect() {
    _clearReconnectTimer();
    if (STATE.socket) {
      STATE.socket.off('connect');
      STATE.socket.off('disconnect');
      STATE.socket.off('connect_error');
      STATE.socket.disconnect();
      STATE.socket = null;
    }
    _setConnState('disconnected');
  }

  /** Reconnect manually */
  function reconnect() {
    STATE.reconnectDelay = CONFIG.reconnect.initialDelay;
    disconnect();
    connect();
  }

  /** Send a message to the server */
  function send(payload) {
    if (STATE.socket && STATE.socket.connected) {
      STATE.socket.emit('message', payload);
    }
  }

  /* ---- Private ---- */

  function _onOpen() {
    _setConnState('connected');
    Toast.show('Connected', 'Socket.IO connection established.', 'success');
    STATE.reconnectDelay = CONFIG.reconnect.initialDelay;
    _startPing();
    _extractIPFromURL();
  }

  function _onClose(reason) {
    _setConnState('disconnected');
    _stopPing();
    _scheduleReconnect();
  }

  function _onError() {
    _scheduleReconnect();
  }

  function _setConnState(state) {
    STATE.connState = state;
    _updateConnUI(state);
    QuickStats.updateConnStatus(state);
  }

  function _updateConnUI(state) {
    const labels = {
      connecting:    'Connecting…',
      connected:     'Connected',
      disconnected:  'Disconnected',
      reconnecting:  'Reconnecting…',
    };

    DOM.connIndicator.className = `conn-indicator state-${state}`;
    DOM.connLabel.textContent = labels[state] || state;
    DOM.quickConnStatus.textContent = labels[state] || state;
    DOM.quickConnStatus.className = `stats-list__val status-chip ${state}`;
  }

  function _scheduleReconnect() {
    _clearReconnectTimer();
    _setConnState('reconnecting');
    const delay = STATE.reconnectDelay;

    STATE.reconnectTimer = setTimeout(() => {
      connect();
    }, delay);

    /* Exponential back-off */
    STATE.reconnectDelay = Math.min(
      delay * CONFIG.reconnect.factor,
      CONFIG.reconnect.maxDelay
    );
  }

  function _clearReconnectTimer() {
    if (STATE.reconnectTimer) {
      clearTimeout(STATE.reconnectTimer);
      STATE.reconnectTimer = null;
    }
  }

  /* Ping / latency measurement */
  function _startPing() {
    STATE.pingInterval = setInterval(() => {
      STATE.pingSentAt = Date.now();
      if (STATE.socket && STATE.socket.connected) {
        STATE.socket.emit('ping_latency');
      }
    }, 10000);
  }

  function _stopPing() {
    if (STATE.pingInterval) {
      clearInterval(STATE.pingInterval);
      STATE.pingInterval = null;
    }
  }

  function _handlePong() {
    if (STATE.pingSentAt) {
      const latency = Date.now() - STATE.pingSentAt;
      DOM.quickLatency.textContent = `${latency} ms`;
      STATE.pingSentAt = null;
    }
  }

  function _extractIPFromURL() {
    let address = Settings.get('wsAddress') || CONFIG.wsAddress;
    if (window.location.protocol.startsWith('http') && 
        !window.location.hostname.includes('vercel.app') &&
        window.location.port) {
      address = window.location.origin;
    }
    try {
      const url = new URL(address.replace(/^ws/, 'http'));
      const ip = url.hostname;
      DOM.currentIp.textContent = ip;
      DOM.quickServerIp.textContent = ip;
      DOM.quickPort.textContent = url.port || '5000';
    } catch {
      DOM.currentIp.textContent = '—';
    }
  }

  return { connect, disconnect, reconnect, send };
})();

/* =================================================================
   6. DEVICE REGISTRY
   Tracks connected devices.
================================================================= */
const DeviceRegistry = (() => {

  /** Add or update a device */
  function addDevice(device) {
    const id = device.id;
    const existing = STATE.devices.has(id);
    STATE.devices.set(id, {
      id,
      name:        device.name        || 'Unknown Device',
      os:          device.os          || 'Unknown OS',
      latency:     device.latency     || '—',
      status:      device.status      || 'connected',
    });
    _renderDevices();
    _updateCounts();

    if (!existing) {
      Toast.show('Device Connected', `${device.name || 'A device'} joined.`, 'success');
    }
  }

  /** Remove a device by ID */
  function removeDevice(id) {
    const device = STATE.devices.get(id);
    if (device) {
      Toast.show('Device Disconnected', `${device.name} disconnected.`, 'warning');
      STATE.devices.delete(id);
      _renderDevices();
      _updateCounts();
    }
  }

  /** Update a device's properties */
  function updateDevice(device) {
    if (STATE.devices.has(device.id)) {
      const current = STATE.devices.get(device.id);
      STATE.devices.set(device.id, { ...current, ...device });
      _renderDevices();
    }
  }

  /* ---- Private ---- */

  function _renderDevices() {
    const hasDevices = STATE.devices.size > 0;

    /* Toggle empty state */
    DOM.deviceEmpty.style.display = hasDevices ? 'none' : 'flex';

    /* Remove old cards */
    const oldCards = DOM.deviceGrid.querySelectorAll('.device-card');
    oldCards.forEach(card => card.remove());

    /* Render each device */
    STATE.devices.forEach(device => {
      const card = _createCard(device);
      DOM.deviceGrid.appendChild(card);
    });
  }

  function _createCard(device) {
    const isOnline = device.status === 'connected';
    const card = document.createElement('div');
    card.className = 'device-card';
    card.setAttribute('role', 'listitem');
    card.setAttribute('aria-label', `Device: ${device.name}, status: ${device.status}`);
    card.dataset.deviceId = device.id;

    card.innerHTML = `
      <div class="device-card__header">
        <div class="device-card__icon" aria-hidden="true">
          ${_getOsIcon(device.os)}
        </div>
        <div style="flex:1;min-width:0">
          <p class="device-card__name">${_escapeHTML(device.name)}</p>
          <span class="status-badge ${isOnline ? 'status-badge--connected' : 'status-badge--offline'}"
                role="status" aria-label="Status: ${device.status}">
            ${isOnline ? 'Connected' : 'Offline'}
          </span>
        </div>
      </div>
      <div class="device-card__meta">
        <div class="device-meta-row">
          <span class="device-meta-row__key">OS</span>
          <span class="device-meta-row__val">${_escapeHTML(device.os)}</span>
        </div>
        <div class="device-meta-row">
          <span class="device-meta-row__key">Latency</span>
          <span class="device-meta-row__val">${_escapeHTML(String(device.latency))}</span>
        </div>
      </div>
    `;

    return card;
  }

  function _getOsIcon(os) {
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
    if (lc.includes('linux')) {
      return `<svg viewBox="0 0 24 24" fill="none"><circle cx="12" cy="12" r="10" stroke="currentColor" stroke-width="2"/><path d="M9 9h.01M15 9h.01M9.5 15a5 5 0 005 0" stroke="currentColor" stroke-width="2" stroke-linecap="round"/></svg>`;
    }
    return `<svg viewBox="0 0 24 24" fill="none"><rect x="2" y="5" width="14" height="10" rx="1.5" stroke="currentColor" stroke-width="2"/><path d="M16 10h4l2 3v3h-6V10z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><circle cx="6" cy="19" r="1" fill="currentColor"/><circle cx="18" cy="19" r="1" fill="currentColor"/></svg>`;
  }

  function _updateCounts() {
    const count = STATE.devices.size;
    DOM.deviceCountDisplay.textContent = count;
    DOM.deviceCountBadge.textContent = `${count} device${count !== 1 ? 's' : ''}`;
  }

  function _escapeHTML(str) {
    const d = document.createElement('div');
    d.textContent = str;
    return d.innerHTML;
  }

  return { addDevice, removeDevice, updateDevice };
})();

/* =================================================================
   7. TOAST NOTIFICATIONS
   Displays temporary warning, info, and success messages.
================================================================= */
const Toast = (() => {
  const ICONS = {
    success: '✅',
    warning: '⚠️',
    error:   '❌',
    info:    'ℹ️',
  };

  /** Show a toast notification */
  function show(title, message, type = 'info') {
    const toast = document.createElement('div');
    toast.className = `toast toast--${type}`;
    toast.setAttribute('role', 'alert');
    toast.setAttribute('aria-live', 'assertive');
    toast.setAttribute('aria-atomic', 'true');
    toast.innerHTML = `
      <span class="toast__icon" aria-hidden="true">${ICONS[type] || ICONS.info}</span>
      <div class="toast__body">
        <p class="toast__title">${title}</p>
        ${message ? `<p class="toast__msg">${message}</p>` : ''}
      </div>
      <button class="toast__close" aria-label="Dismiss notification" tabindex="0">×</button>
    `;

    toast.querySelector('.toast__close').addEventListener('click', () => dismiss(toast));
    DOM.toastContainer.appendChild(toast);

    const timer = setTimeout(() => dismiss(toast), CONFIG.toastDuration);
    toast._dismissTimer = timer;
  }

  /** Animate out and remove a toast */
  function dismiss(toast) {
    if (!toast || !toast.parentNode) return;
    clearTimeout(toast._dismissTimer);
    toast.classList.add('dismissing');
    toast.addEventListener('animationend', () => toast.remove(), { once: true });
    setTimeout(() => { if (toast.parentNode) toast.remove(); }, 400);
  }

  return { show, dismiss };
})();

/* =================================================================
   8. QUICK STATS UPDATER
   Updates connection metadata panel on the page.
================================================================= */
const QuickStats = (() => {
  function updateConnStatus(state) {
    const labels = {
      connecting:   'Connecting',
      connected:    'Connected',
      disconnected: 'Disconnected',
      reconnecting: 'Reconnecting',
    };
    DOM.quickConnStatus.textContent = labels[state] || state;
    DOM.quickConnStatus.className = `stats-list__val status-chip ${state}`;
  }
  return { updateConnStatus };
})();

/* =================================================================
   9. SETTINGS MANAGER
   Handles loading and saving of preferences.
================================================================= */
const Settings = (() => {
  const DEFAULTS = {
    wsAddress:  'http://localhost:5000',
    syncDelay:  0,
    theme:      'dark',
  };

  /** Load stored settings (merged with defaults) */
  function load() {
    try {
      const raw = localStorage.getItem(CONFIG.storageKey);
      let parsed = raw ? { ...DEFAULTS, ...JSON.parse(raw) } : { ...DEFAULTS };
      // Auto-migrate old port 8765 settings
      if (parsed.wsAddress && parsed.wsAddress.includes('8765')) {
        parsed.wsAddress = DEFAULTS.wsAddress;
        save(parsed);
      }
      return parsed;
    } catch {
      return { ...DEFAULTS };
    }
  }

  /** Save settings object to localStorage */
  function save(data) {
    try {
      localStorage.setItem(CONFIG.storageKey, JSON.stringify(data));
      return true;
    } catch {
      return false;
    }
  }

  /** Get a single setting by key */
  function get(key) {
    return load()[key];
  }

  /** Apply all settings to the UI and application */
  function apply(settings) {
    /* Theme */
    _applyTheme(settings.theme || 'dark');

    /* WebSocket address */
    if (settings.wsAddress) {
      DOM.settingsWsAddress.value = settings.wsAddress;
    }

    /* Sync delay */
    if (settings.syncDelay !== undefined) {
      DOM.settingsSyncDelay.value = settings.syncDelay;
    }
  }

  function _applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    const isDark = theme === 'dark';
    DOM.toggleDarkMode.setAttribute('aria-checked', String(isDark));
  }

  function reset() {
    localStorage.removeItem(CONFIG.storageKey);
    apply(DEFAULTS);
    Toast.show('Settings Reset', 'All settings restored to defaults.', 'info');
  }

  return { load, save, get, apply, reset };
})();

/* =================================================================
   10. PROGRESS BAR — Seek interaction
   Handles scrubbing of player timeline.
================================================================= */
const ProgressBar = (() => {
  let isDragging = false;

  function _getFraction(event) {
    const rect = DOM.progressTrack.getBoundingClientRect();
    const clientX = event.touches ? event.touches[0].clientX : event.clientX;
    return Math.max(0, Math.min(1, (clientX - rect.left) / rect.width));
  }

  function _onStart(event) {
    isDragging = true;
    const frac = _getFraction(event);
    AudioEngine.seekTo(frac);
  }

  function _onMove(event) {
    if (!isDragging) return;
    event.preventDefault();
    const frac = _getFraction(event);
    const pct = frac * 100;
    DOM.progressFill.style.width = `${pct}%`;
    DOM.progressThumb.style.left = `${pct}%`;
    AudioEngine.seekTo(frac);
  }

  function _onEnd() {
    isDragging = false;
  }

  function _onKey(event) {
    const step = event.shiftKey ? 0.1 : 0.02;
    if (event.key === 'ArrowRight') AudioEngine.seekTo(Math.min(1, _getCurrentFraction() + step));
    if (event.key === 'ArrowLeft')  AudioEngine.seekTo(Math.max(0, _getCurrentFraction() - step));
  }

  function _getCurrentFraction() {
    return parseFloat(DOM.progressFill.style.width || '0') / 100;
  }

  function init() {
    DOM.progressTrack.addEventListener('mousedown',  _onStart);
    DOM.progressTrack.addEventListener('touchstart', _onStart, { passive: true });
    document.addEventListener('mousemove',  _onMove);
    document.addEventListener('touchmove',  _onMove, { passive: false });
    document.addEventListener('mouseup',   _onEnd);
    document.addEventListener('touchend',  _onEnd);
    DOM.progressTrack.addEventListener('keydown', _onKey);
  }

  return { init };
})();

/* =================================================================
   11. KEYBOARD SHORTCUTS
================================================================= */
const Keyboard = (() => {
  const SHORTCUTS = {
    ' ':         () => AudioEngine.togglePlayPause(),
    'm':         () => AudioEngine.toggleMute(),
    'r':         () => WSManager.reconnect(),
  };

  function init() {
    document.addEventListener('keydown', event => {
      const tag = document.activeElement?.tagName?.toLowerCase();
      if (['input', 'textarea', 'select', 'button'].includes(tag)) return;

      const handler = SHORTCUTS[event.key];
      if (handler) {
        event.preventDefault();
        handler();
      }
    });
  }

  return { init };
})();

/* =================================================================
   12. SETTINGS PAGE — Form submission
================================================================= */
const SettingsPage = (() => {
  function init() {
    /* Dark mode toggle click */
    DOM.toggleDarkMode.addEventListener('click', () => {
      const isDark = DOM.toggleDarkMode.getAttribute('aria-checked') === 'true';
      const newTheme = isDark ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', newTheme);
      DOM.toggleDarkMode.setAttribute('aria-checked', String(!isDark));
    });

    /* Save form submission */
    DOM.settingsForm.addEventListener('submit', event => {
      event.preventDefault();
      _save();
    });

    /* Reset defaults */
    DOM.btnResetSettings.addEventListener('click', () => Settings.reset());
  }

  function _save() {
    const settings = {
      wsAddress:  DOM.settingsWsAddress.value.trim() || CONFIG.wsAddress,
      syncDelay:  parseInt(DOM.settingsSyncDelay.value, 10) || 0,
      theme:      document.documentElement.getAttribute('data-theme') || 'dark',
    };

    if (!/^(wss?|https?):\/\/.+/.test(settings.wsAddress)) {
      Toast.show('Invalid URL', 'Address must start with http://, https://, ws:// or wss://', 'error');
      DOM.settingsWsAddress.focus();
      return;
    }

    Settings.save(settings);
    Toast.show('Settings Saved', 'Configuration saved.', 'success');

    if (settings.wsAddress !== STATE.socket?.url) {
      WSManager.reconnect();
    }
  }

  return { init };
})();

/* =================================================================
   13. EVENT BINDINGS
================================================================= */
function bindEvents() {
  /* Controls */
  DOM.btnPlayPause.addEventListener('click', () => AudioEngine.togglePlayPause());
  DOM.btnStop.addEventListener('click',      () => AudioEngine.stop());
  DOM.btnReconnect.addEventListener('click', () => WSManager.reconnect());
  DOM.btnMute.addEventListener('click',      () => AudioEngine.toggleMute());

  /* Volume Slider */
  DOM.volumeSlider.addEventListener('input', event => {
    AudioEngine.setVolume(parseInt(event.target.value, 10));
  });

  /* Ripple click effect */
  document.addEventListener('click', event => {
    const btn = event.target.closest('.ctrl-btn, .btn-primary');
    if (!btn) return;
    const circle = document.createElement('span');
    const diameter = Math.max(btn.clientWidth, btn.clientHeight);
    const radius = diameter / 2;
    const rect = btn.getBoundingClientRect();
    circle.style.cssText = `
      position:absolute;
      width:${diameter}px;
      height:${diameter}px;
      left:${event.clientX - rect.left - radius}px;
      top:${event.clientY - rect.top - radius}px;
      background:rgba(255,255,255,0.25);
      border-radius:50%;
      transform:scale(0);
      animation:rippleAnim 0.5s linear;
      pointer-events:none;
    `;
    btn.style.position = 'relative';
    btn.style.overflow = 'hidden';
    btn.appendChild(circle);
    circle.addEventListener('animationend', () => circle.remove());
  });
}

function injectRippleStyle() {
  const style = document.createElement('style');
  style.textContent = `
    @keyframes rippleAnim {
      to { transform: scale(3); opacity: 0; }
    }
  `;
  document.head.appendChild(style);
}

/* =================================================================
   14. INITIALIZER
================================================================= */
function init() {
  injectRippleStyle();

  const settings = Settings.load();
  Settings.apply(settings);

  ProgressBar.init();
  Keyboard.init();
  SettingsPage.init();
  bindEvents();

  AudioEngine.setFile('sample.wav');

  WSManager.connect();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}