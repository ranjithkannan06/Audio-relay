/* =================================================================
   SYNCSPEAKER — script.js
   Complete Vanilla JS Client
   Features: WebSocket, Audio Engine, Device Registry, Toast
             Notifications, Settings, Sidebar, Keyboard Shortcuts,
             Progress Bar, Volume Control, Logs, Theme Toggle
   Author: SyncSpeaker Team  |  Version: 1.0.0
================================================================= */

'use strict';

/* =================================================================
   1. CONFIGURATION & CONSTANTS
   Central config object — edit WebSocket URL here or via Settings.
================================================================= */
const CONFIG = {
  /** Default WebSocket server address */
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

  /** Maximum log entries before pruning */
  maxLogEntries: 200,

  /** Settings localStorage key */
  storageKey: 'syncspeaker_settings',
};

/* =================================================================
   2. APPLICATION STATE
   Single source of truth — all mutable state lives here.
================================================================= */
const STATE = {
  /** WebSocket connection reference */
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

  /** Connected devices registry { id -> { name, os, latency, status, connectedAt } } */
  devices: new Map(),

  /** Current page id */
  activePage: 'home',

  /** Is sidebar collapsed */
  sidebarCollapsed: false,

  /** Is sidebar open on mobile */
  mobileSidebarOpen: false,

  /** Progress animation frame handle */
  progressRafId: null,

  /** Ping interval handle */
  pingInterval: null,

  /** Ping sent timestamp */
  pingSentAt: null,
};

/* =================================================================
   3. DOM REFERENCES
   Cached element lookups — never query the DOM inside loops.
================================================================= */
const DOM = {
  /* Layout */
  appShell:           document.getElementById('app-shell'),
  sidebar:            document.getElementById('sidebar'),
  sidebarToggle:      document.getElementById('sidebar-toggle'),
  mobileSidebarToggle:document.getElementById('mobile-sidebar-toggle'),
  sidebarOverlay:     document.getElementById('sidebar-overlay'),

  /* Top nav */
  pageTitle:          document.getElementById('page-title'),
  connIndicator:      document.getElementById('conn-indicator'),
  connDot:            document.getElementById('conn-dot'),
  connLabel:          document.getElementById('conn-label'),
  currentIp:          document.getElementById('current-ip'),
  deviceCountDisplay: document.getElementById('device-count-display'),

  /* Nav links */
  navLinks:           document.querySelectorAll('.sidebar__nav-link'),
  navDeviceCount:     document.getElementById('nav-device-count'),

  /* Pages */
  pages:              document.querySelectorAll('.page'),
  pageHome:           document.getElementById('page-home'),
  pageDevices:        document.getElementById('page-devices'),
  pageLogs:           document.getElementById('page-logs'),
  pageSettings:       document.getElementById('page-settings'),
  pageAbout:          document.getElementById('page-about'),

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
  btnPause:           document.getElementById('btn-pause'),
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
  quickFile:          document.getElementById('quick-file'),
  quickState:         document.getElementById('quick-state'),
  quickVolume:        document.getElementById('quick-volume'),

  /* Devices */
  deviceGrid:         document.getElementById('device-grid'),
  deviceEmpty:        document.getElementById('device-empty'),
  allDeviceGrid:      document.getElementById('all-device-grid'),
  deviceCountBadge:   document.getElementById('device-count-badge'),
  allDeviceCount:     document.getElementById('all-device-count'),

  /* Logs */
  logList:            document.getElementById('log-list'),
  btnClearLogs:       document.getElementById('btn-clear-logs'),

  /* Settings */
  settingsForm:       document.getElementById('settings-form'),
  toggleDarkMode:     document.getElementById('toggle-dark-mode'),
  settingsVolume:     document.getElementById('settings-volume'),
  settingsVolumeVal:  document.getElementById('settings-volume-val'),
  settingsBuffer:     document.getElementById('settings-buffer'),
  settingsSyncDelay:  document.getElementById('settings-sync-delay'),
  settingsWsAddress:  document.getElementById('settings-ws-address'),
  btnSaveSettings:    document.getElementById('btn-save-settings'),
  btnResetSettings:   document.getElementById('btn-reset-settings'),

  /* Toast */
  toastContainer:     document.getElementById('toast-container'),
};

/* =================================================================
   4. AUDIO ENGINE
   Wraps the native HTMLAudioElement with clean play/pause/stop API.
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
      Log.add('Playback started.', 'success');
      QuickStats.updateState('Playing');
    }).catch(err => {
      Log.add(`Playback error: ${err.message}`, 'error');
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
    Log.add('Playback paused.', 'warning');
    QuickStats.updateState('Paused');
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
    Log.add('Playback stopped.', 'info');
    QuickStats.updateState('Idle');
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
    QuickStats.updateVolume(clamped);
  }

  /** Toggle mute */
  function toggleMute() {
    STATE.isMuted = !STATE.isMuted;
    audio.muted = STATE.isMuted;
    _updateMuteUI(STATE.isMuted);
    Log.add(STATE.isMuted ? 'Audio muted.' : 'Audio unmuted.', 'info');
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
    QuickStats.updateFile(shortName);
    Log.add(`Audio file set: ${shortName}`, 'info');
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
    QuickStats.updateState('Idle');
    Log.add('Playback finished.', 'success');
  });

  audio.addEventListener('loadedmetadata', () => {
    _updateProgress(0, audio.duration);
    Log.add(`Audio loaded. Duration: ${_formatTime(audio.duration)}`, 'info');
  });

  audio.addEventListener('error', () => {
    Log.add('Failed to load audio file.', 'error');
  });

  return { play, pause, stop, togglePlayPause, setVolume, toggleMute, seekTo, setFile };
})();

/* =================================================================
   5. SOCKET.IO MANAGER
   Handles connection lifecycle with Socket.IO protocol.
================================================================= */
const WSManager = (() => {

  /** Open a Socket.IO connection to the configured address */
  function connect() {
    if (STATE.socket && STATE.socket.connected) {
      return; // Already connected
    }

    let address = Settings.get('wsAddress') || CONFIG.wsAddress;
    
    // Automatically use the page's served origin if loaded via HTTP on a local network/localhost
    if (window.location.protocol.startsWith('http') && 
        !window.location.hostname.includes('vercel.app') &&
        window.location.port) {
      address = window.location.origin;
    }

    // Normalize address protocol to HTTP/HTTPS for Socket.IO
    address = address.replace(/^ws/, 'http');

    Log.add(`Connecting to server at ${address}…`, 'info');
    _setConnState('connecting');

    try {
      STATE.socket = io(address, {
        reconnection: false, // We handle reconnection logic manually with exponential back-off
        timeout: 5000
      });
    } catch (err) {
      Log.add(`Connection error: ${err.message}`, 'error');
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

  /** Disconnect gracefully — disables auto-reconnect */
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

  /** Reconnect manually (resets delay) */
  function reconnect() {
    Log.add('Manual reconnect triggered.', 'info');
    STATE.reconnectDelay = CONFIG.reconnect.initialDelay;
    disconnect();
    connect();
  }

  /** Send a message to the server */
  function send(payload) {
    if (STATE.socket && STATE.socket.connected) {
      STATE.socket.emit('message', payload);
    } else {
      Log.add('Cannot send message — not connected.', 'warning');
    }
  }

  /* ---- Private ---- */

  function _onOpen() {
    Log.add('Connected to server.', 'success');
    _setConnState('connected');
    Toast.show('Connected', 'Socket.IO connection established.', 'success');
    STATE.reconnectDelay = CONFIG.reconnect.initialDelay;
    _startPing();
    _extractIPFromURL();
  }

  function _onClose(reason) {
    Log.add(`Disconnected (reason: ${reason}).`, 'warning');
    _setConnState('disconnected');
    _stopPing();
    _scheduleReconnect();
  }

  function _onError(err) {
    Log.add(`Connection error: ${err.message || err}`, 'error');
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
    Log.add(`Reconnecting in ${(delay / 1000).toFixed(1)}s…`, 'info');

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
    }, 10000); // every 10 seconds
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
    const address = Settings.get('wsAddress') || CONFIG.wsAddress;
    try {
      const url = new URL(address);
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
   Tracks connected devices and renders their cards.
================================================================= */
const DeviceRegistry = (() => {

  /** Add or update a device */
  function addDevice(device) {
    const id = device.id || _generateId();
    const existing = STATE.devices.has(id);
    STATE.devices.set(id, {
      id,
      name:        device.name        || 'Unknown Device',
      os:          device.os          || 'Unknown OS',
      latency:     device.latency     || '—',
      status:      device.status      || 'connected',
      connectedAt: device.connectedAt || new Date().toLocaleTimeString(),
    });
    _renderDevices();
    _updateCounts();

    if (!existing) {
      Toast.show('Device Connected', `${device.name || 'A device'} joined.`, 'success');
      Log.add(`Device connected: ${device.name || id}`, 'success');
    }
  }

  /** Remove a device by ID */
  function removeDevice(id) {
    const device = STATE.devices.get(id);
    if (device) {
      Toast.show('Device Disconnected', `${device.name} disconnected.`, 'warning');
      Log.add(`Device disconnected: ${device.name}`, 'warning');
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

    /* Remove old cards (not the empty-state div) */
    const oldCards = DOM.deviceGrid.querySelectorAll('.device-card');
    oldCards.forEach(card => card.remove());

    const oldAllCards = DOM.allDeviceGrid.querySelectorAll('.device-card');
    oldAllCards.forEach(card => card.remove());

    /* Render each device */
    STATE.devices.forEach(device => {
      const card = _createCard(device);
      DOM.deviceGrid.appendChild(card.cloneNode(true));
      DOM.allDeviceGrid.appendChild(card);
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
        <div class="device-meta-row">
          <span class="device-meta-row__key">Since</span>
          <span class="device-meta-row__val">${_escapeHTML(device.connectedAt)}</span>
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
    /* Generic device icon */
    return `<svg viewBox="0 0 24 24" fill="none"><rect x="2" y="5" width="14" height="10" rx="1.5" stroke="currentColor" stroke-width="2"/><path d="M16 10h4l2 3v3h-6V10z" stroke="currentColor" stroke-width="2" stroke-linejoin="round"/><circle cx="6" cy="19" r="1" fill="currentColor"/><circle cx="18" cy="19" r="1" fill="currentColor"/></svg>`;
  }

  function _updateCounts() {
    const count = STATE.devices.size;
    DOM.deviceCountDisplay.textContent = count;
    DOM.navDeviceCount.textContent = count;
    DOM.navDeviceCount.setAttribute('aria-label', `${count} devices`);
    DOM.deviceCountBadge.textContent = `${count} device${count !== 1 ? 's' : ''}`;
    if (DOM.allDeviceCount) DOM.allDeviceCount.textContent = `${count} device${count !== 1 ? 's' : ''}`;
  }

  function _generateId() {
    return `dev_${Date.now()}_${Math.random().toString(36).slice(2, 7)}`;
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
   Queue-based toast system with auto-dismiss and close button.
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

    /* Close button */
    toast.querySelector('.toast__close').addEventListener('click', () => dismiss(toast));

    DOM.toastContainer.appendChild(toast);

    /* Auto-dismiss */
    const timer = setTimeout(() => dismiss(toast), CONFIG.toastDuration);
    toast._dismissTimer = timer;
  }

  /** Animate out and remove a toast */
  function dismiss(toast) {
    if (!toast || !toast.parentNode) return;
    clearTimeout(toast._dismissTimer);
    toast.classList.add('dismissing');
    toast.addEventListener('animationend', () => toast.remove(), { once: true });
    /* Fallback if animation doesn't fire */
    setTimeout(() => { if (toast.parentNode) toast.remove(); }, 400);
  }

  return { show, dismiss };
})();

/* =================================================================
   8. ACTIVITY LOG
   Stores and renders activity log entries.
================================================================= */
const Log = (() => {

  function add(message, level = 'info') {
    const now = new Date();
    const time = now.toLocaleTimeString('en-US', { hour12: false });

    const item = document.createElement('li');
    item.className = `log-entry log-entry--${level}`;
    item.innerHTML = `
      <span class="log-time" aria-label="Time: ${time}">${time}</span>
      <span class="log-msg">${_escapeHTML(message)}</span>
    `;

    DOM.logList.appendChild(item);

    /* Prune old entries */
    const entries = DOM.logList.querySelectorAll('.log-entry');
    if (entries.length > CONFIG.maxLogEntries) {
      entries[0].remove();
    }

    /* Auto-scroll log panel */
    const panel = DOM.logList.closest('.log-panel');
    if (panel) panel.scrollTop = panel.scrollHeight;
  }

  function clear() {
    DOM.logList.innerHTML = '';
    add('Logs cleared.', 'info');
  }

  function _escapeHTML(str) {
    const d = document.createElement('div');
    d.textContent = str;
    return d.innerHTML;
  }

  return { add, clear };
})();

/* =================================================================
   9. QUICK STATS UPDATER
   Updates the quick-stats sidebar panel.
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

  function updateState(state) {
    DOM.quickState.textContent = state;
  }

  function updateVolume(vol) {
    DOM.quickVolume.textContent = `${vol}%`;
  }

  function updateFile(name) {
    DOM.quickFile.textContent = name || '—';
  }

  return { updateConnStatus, updateState, updateVolume, updateFile };
})();

/* =================================================================
   10. SETTINGS MANAGER
   Load/save settings from localStorage, apply on startup.
================================================================= */
const Settings = (() => {
  const DEFAULTS = {
    wsAddress:  'http://localhost:5000',
    volume:     80,
    buffer:     500,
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

    /* Volume */
    const vol = parseInt(settings.volume, 10) || 80;
    AudioEngine.setVolume(vol);
    DOM.settingsVolume.value = vol;
    DOM.settingsVolumeVal.textContent = vol;

    /* WebSocket address */
    if (settings.wsAddress) {
      DOM.settingsWsAddress.value = settings.wsAddress;
    }

    /* Buffer & sync delay */
    if (settings.buffer !== undefined)    DOM.settingsBuffer.value    = settings.buffer;
    if (settings.syncDelay !== undefined) DOM.settingsSyncDelay.value = settings.syncDelay;
  }

  function _applyTheme(theme) {
    document.documentElement.setAttribute('data-theme', theme);
    const isDark = theme === 'dark';
    DOM.toggleDarkMode.setAttribute('aria-checked', String(isDark));
    Log.add(`Theme set to ${theme} mode.`, 'info');
  }

  function reset() {
    localStorage.removeItem(CONFIG.storageKey);
    apply(DEFAULTS);
    Log.add('Settings reset to defaults.', 'info');
    Toast.show('Settings Reset', 'All settings restored to defaults.', 'info');
  }

  return { load, save, get, apply, reset };
})();

/* =================================================================
   11. PAGE ROUTER
   Controls which page section is visible.
================================================================= */
const Router = (() => {
  const PAGE_TITLES = {
    home:     'Home',
    devices:  'Devices',
    logs:     'Activity Logs',
    settings: 'Settings',
    about:    'About',
  };

  /** Navigate to a named page */
  function goTo(pageId) {
    if (STATE.activePage === pageId) return;
    STATE.activePage = pageId;

    /* Show/hide page sections */
    DOM.pages.forEach(page => {
      const isActive = page.id === `page-${pageId}`;
      page.hidden = !isActive;
      page.classList.toggle('active', isActive);
    });

    /* Update nav link active state */
    DOM.navLinks.forEach(link => {
      const isActive = link.dataset.page === pageId;
      link.classList.toggle('active', isActive);
      link.setAttribute('aria-current', isActive ? 'page' : 'false');
    });

    /* Update page title */
    DOM.pageTitle.textContent = PAGE_TITLES[pageId] || pageId;

    /* Close mobile sidebar after navigation */
    Sidebar.closeMobile();

    Log.add(`Navigated to ${PAGE_TITLES[pageId] || pageId}.`, 'info');
  }

  return { goTo };
})();

/* =================================================================
   12. SIDEBAR CONTROLLER
   Handles desktop collapse + mobile open/close.
================================================================= */
const Sidebar = (() => {

  function toggle() {
    STATE.sidebarCollapsed = !STATE.sidebarCollapsed;
    DOM.sidebar.classList.toggle('collapsed', STATE.sidebarCollapsed);
    DOM.sidebarToggle.setAttribute('aria-expanded', String(!STATE.sidebarCollapsed));
    DOM.sidebarToggle.setAttribute('aria-label', STATE.sidebarCollapsed ? 'Expand sidebar' : 'Collapse sidebar');
  }

  function openMobile() {
    STATE.mobileSidebarOpen = true;
    DOM.sidebar.classList.add('mobile-open');
    DOM.sidebarOverlay.classList.add('visible');
    DOM.sidebarOverlay.removeAttribute('aria-hidden');
    DOM.mobileSidebarToggle.setAttribute('aria-expanded', 'true');
  }

  function closeMobile() {
    STATE.mobileSidebarOpen = false;
    DOM.sidebar.classList.remove('mobile-open');
    DOM.sidebarOverlay.classList.remove('visible');
    DOM.sidebarOverlay.setAttribute('aria-hidden', 'true');
    DOM.mobileSidebarToggle.setAttribute('aria-expanded', 'false');
  }

  function toggleMobile() {
    if (STATE.mobileSidebarOpen) {
      closeMobile();
    } else {
      openMobile();
    }
  }

  return { toggle, openMobile, closeMobile, toggleMobile };
})();

/* =================================================================
   13. PROGRESS BAR — Seek interaction
   Mouse and touch drag on the progress track.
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
    /* Update visuals immediately for smooth dragging */
    const pct = frac * 100;
    DOM.progressFill.style.width = `${pct}%`;
    DOM.progressThumb.style.left = `${pct}%`;
    AudioEngine.seekTo(frac);
  }

  function _onEnd() {
    isDragging = false;
  }

  /* Keyboard seek (arrow keys on progress track) */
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
   14. KEYBOARD SHORTCUTS
   Global keyboard accessibility layer.
================================================================= */
const Keyboard = (() => {

  const SHORTCUTS = {
    ' ':         () => AudioEngine.togglePlayPause(),   // Space = Play/Pause
    'm':         () => AudioEngine.toggleMute(),         // M = Mute
    'r':         () => WSManager.reconnect(),            // R = Reconnect
    'ArrowUp':   () => AudioEngine.setVolume(Math.min(100, STATE.volume + 5)),
    'ArrowDown': () => AudioEngine.setVolume(Math.max(0,   STATE.volume - 5)),
  };

  function init() {
    document.addEventListener('keydown', event => {
      /* Skip if focus is inside an input/textarea/select */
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
   15. SETTINGS PAGE — Event Handlers
================================================================= */
const SettingsPage = (() => {

  function init() {
    /* Dark mode toggle */
    DOM.toggleDarkMode.addEventListener('click', () => {
      const isDark = DOM.toggleDarkMode.getAttribute('aria-checked') === 'true';
      const newTheme = isDark ? 'light' : 'dark';
      document.documentElement.setAttribute('data-theme', newTheme);
      DOM.toggleDarkMode.setAttribute('aria-checked', String(!isDark));
      Log.add(`Theme toggled to ${newTheme} mode.`, 'info');
    });

    /* Settings volume slider — live preview */
    DOM.settingsVolume.addEventListener('input', () => {
      const val = parseInt(DOM.settingsVolume.value, 10);
      DOM.settingsVolumeVal.textContent = val;
    });

    /* Save settings */
    DOM.settingsForm.addEventListener('submit', event => {
      event.preventDefault();
      _save();
    });

    /* Reset settings */
    DOM.btnResetSettings.addEventListener('click', () => Settings.reset());
  }

  function _save() {
    const settings = {
      wsAddress:  DOM.settingsWsAddress.value.trim() || CONFIG.wsAddress,
      volume:     parseInt(DOM.settingsVolume.value, 10),
      buffer:     parseInt(DOM.settingsBuffer.value, 10),
      syncDelay:  parseInt(DOM.settingsSyncDelay.value, 10),
      theme:      document.documentElement.getAttribute('data-theme') || 'dark',
    };

    /* Validate WebSocket URL */
    if (!/^wss?:\/\/.+/.test(settings.wsAddress)) {
      Toast.show('Invalid URL', 'WebSocket address must start with ws:// or wss://', 'error');
      DOM.settingsWsAddress.focus();
      return;
    }

    Settings.save(settings);
    AudioEngine.setVolume(settings.volume);
    Toast.show('Settings Saved', 'Your settings have been saved.', 'success');
    Log.add('Settings saved.', 'success');

    /* If WS address changed, reconnect */
    if (settings.wsAddress !== STATE.socket?.url) {
      Log.add('WebSocket address changed — reconnecting…', 'info');
      WSManager.reconnect();
    }
  }

  return { init };
})();

/* =================================================================
   16. DEMO / MOCK DATA
   Injects sample devices for demo purposes when server is not
   reachable. Remove or comment out in production.
================================================================= */
const Demo = (() => {
  const SAMPLE_DEVICES = [
    { id: 'demo_1', name: "Ranjith's Phone",    os: 'Android 14', latency: '12 ms', status: 'connected',   connectedAt: '—' },
    { id: 'demo_2', name: 'iPad Pro',           os: 'iOS 17',     latency: '8 ms',  status: 'connected',   connectedAt: '—' },
    { id: 'demo_3', name: 'Living Room Laptop', os: 'Windows 11', latency: '25 ms', status: 'disconnected',connectedAt: '—' },
  ];

  function load() {
    /* Only inject demo devices if no real server is reachable after 3 seconds */
    setTimeout(() => {
      if (STATE.connState !== 'connected') {
        SAMPLE_DEVICES.forEach(d => DeviceRegistry.addDevice(d));
        Log.add('Demo mode: sample devices loaded.', 'warning');
        Toast.show('Demo Mode', 'No server connection. Showing demo devices.', 'warning');
      }
    }, 3000);
  }

  return { load };
})();

/* =================================================================
   17. EVENT BINDINGS
   Wire all DOM events to their handlers.
================================================================= */
function bindEvents() {

  /* ---- Sidebar ---- */
  DOM.sidebarToggle.addEventListener('click', () => Sidebar.toggle());
  DOM.mobileSidebarToggle.addEventListener('click', () => Sidebar.toggleMobile());
  DOM.sidebarOverlay.addEventListener('click', () => Sidebar.closeMobile());

  /* ---- Navigation ---- */
  DOM.navLinks.forEach(link => {
    link.addEventListener('click', () => {
      const pageId = link.dataset.page;
      if (pageId) Router.goTo(pageId);
    });
  });

  /* ---- Player Controls ---- */
  DOM.btnPlayPause.addEventListener('click', () => AudioEngine.togglePlayPause());
  DOM.btnPause.addEventListener('click',     () => AudioEngine.pause());
  DOM.btnStop.addEventListener('click',      () => AudioEngine.stop());
  DOM.btnReconnect.addEventListener('click', () => WSManager.reconnect());
  DOM.btnMute.addEventListener('click',      () => AudioEngine.toggleMute());

  /* ---- Volume Slider ---- */
  DOM.volumeSlider.addEventListener('input', event => {
    AudioEngine.setVolume(parseInt(event.target.value, 10));
  });

  /* ---- Log clear ---- */
  DOM.btnClearLogs.addEventListener('click', () => Log.clear());

  /* ---- Button ripple effect (any .ctrl-btn or .btn-primary) ---- */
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

/* =================================================================
   18. RIPPLE KEYFRAME INJECTION
   Injects the ripple @keyframes into the document dynamically so
   we don't need inline style dependencies.
================================================================= */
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
   19. INITIALIZER
   Entry point — runs once the DOM is ready.
================================================================= */
function init() {
  /* Inject dynamic styles */
  injectRippleStyle();

  /* Load and apply persisted settings */
  const settings = Settings.load();
  Settings.apply(settings);

  /* Initialize subsystems */
  ProgressBar.init();
  Keyboard.init();
  SettingsPage.init();

  /* Bind all event listeners */
  bindEvents();

  /* Set initial quick stats */
  QuickStats.updateFile('sample.wav');
  QuickStats.updateVolume(settings.volume || 80);

  /* Start WebSocket connection */
  WSManager.connect();

  /* Load demo devices (if server unreachable) */
  // Demo.load();

  /* Log startup */
  Log.add('SyncSpeaker initialized. Connecting to server…', 'info');

  /* Navigate to home page */
  Router.goTo('home');
}

/* =================================================================
   20. DOM READY — Bootstrap
================================================================= */
if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}

/* =================================================================
   21. FUTURE EXTENSION HOOKS
   Exported to window for later integration of:
   Bluetooth, WiFi Direct, WebRTC, Waveform, Equalizer, etc.
================================================================= */
window.SyncSpeaker = {
  /** Core modules */
  AudioEngine,
  WSManager,
  DeviceRegistry,
  Toast,
  Log,
  Settings,
  Router,
  Sidebar,
  QuickStats,

  /** State */
  STATE,
  CONFIG,

  /**
   * Future: Register a new connection transport.
   * Called by Bluetooth / WiFi Direct modules when added.
   * @param {string} name - Transport name (e.g. 'bluetooth')
   * @param {object} transport - Object with { connect(), send(), disconnect() }
   */
  registerTransport(name, transport) {
    this._transports = this._transports || {};
    this._transports[name] = transport;
    Log.add(`Transport registered: ${name}`, 'info');
  },

  /**
   * Future: Register a new visualizer (waveform, equalizer, etc.)
   * @param {string} name
   * @param {object} visualizer - Object with { init(container), update(audioData) }
   */
  registerVisualizer(name, visualizer) {
    this._visualizers = this._visualizers || {};
    this._visualizers[name] = visualizer;
    Log.add(`Visualizer registered: ${name}`, 'info');

    /* Mount into placeholder if exists */
    const placeholder = document.querySelector(`[data-feature="${name}"]`);
    if (placeholder) {
      placeholder.parentElement.style.display = 'block';
      placeholder.style.height = 'auto';
      visualizer.init(placeholder);
    }
  },
};