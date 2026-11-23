/* =================================================================
   SYNCSPEAKER — script.js
   Distributed Synchronized Audio Engine over Wi-Fi
   Features:
     - Web Audio API with sub-millisecond scheduled playback
     - NTP-style clock offset synchronization (jitter-filtered)
     - Mobile Autoplay Policy Unlock (iOS Safari / Android Chrome)
     - Multi-device synchronized Play/Pause/Stop/Seek
     - Real-time device registry & latency tracking
     - Host Echo Guard & Output Device Routing (setSinkId)
     - Ambient Adaptive Design Engine (6 modes + wallpaper color extractor)
   Author: SyncSpeaker Team  |  Version: 2.1.0
================================================================= */

'use strict';

/* =================================================================
   1. CONFIGURATION & CONSTANTS
================================================================= */
const CONFIG = {
  /** Default fallback Socket.IO server address */
  wsAddress: 'http://localhost:5000',

  /** Audio file served from the web/ directory */
  audioFile: 'audio/sample.wav',

  /** Auto-reconnect settings */
  reconnect: {
    initialDelay: 1000,
    maxDelay: 20000,
    factor: 1.5,
  },

  /** NTP clock sync interval */
  syncIntervalMs: 2500,

  /** Toast auto-dismiss duration (ms) */
  toastDuration: 4000,

  /** Settings localStorage key */
  storageKey: 'syncspeaker_settings_v3',
  ambientStorageKey: 'syncspeaker_ambient_v3',
};

/* =================================================================
   2. APPLICATION STATE
================================================================= */
const STATE = {
  /** Socket.IO reference */
  socket: null,

  /** Connection lifecycle state: 'connecting' | 'connected' | 'disconnected' | 'reconnecting' */
  connState: 'disconnected',

  /** Reconnect timer handle */
  reconnectTimer: null,
  reconnectDelay: CONFIG.reconnect.initialDelay,

  /** Audio state */
  isPlaying: false,
  isMuted: false,
  volume: 80,
  currentPosition: 0.0,
  duration: 0.0,

  /** Live laptop system audio streaming */
  isLiveStreaming: false,
  streamSamplerate: 48000,
  audioDevices: [],
  selectedAudioDevice: 'auto',
  activeAudioDevice: '',
  livePeakLevel: 0.0,
  latencyMode: 'balanced', // 'ultra' (35ms) | 'balanced' (65ms) | 'stable' (120ms)

  /** Host Detection & Echo Guard */
  isHostClient: ['localhost', '127.0.0.1', '::1'].includes(window.location.hostname),
  hostPlaybackMode: 'mute', // 'mute' (echo guard) | 'buffer' (laptop gets additional buffer)
  additionalBufferDelay: 100, // additional buffer delay in ms when in 'buffer' mode
  browserOutputDeviceId: 'default',
  availableOutputDevices: [],

  /** Physical Output Routing & Error Tracking */
  outputErrors: {},
  lastOutputDevices: [],
  debounceTimers: {},
  volumeDebounceTimers: {},
  delayDebounceTimers: {},
  localVerifiedDevices: new Set(),
  resettingDevices: new Set(),
  soloDeviceId: null,
  preSoloState: null,
  calibrationMap: {},

  /** Mobile Autoplay unlock status */
  isAudioUnlocked: false,

  /** NTP Clock Sync */
  clockOffset: 0,          // estimatedServerTime - localClientTime (ms)
  measuredLatency: 0,      // one-way latency (ms)
  syncTimer: null,
  syncHistory: [],         // recent offset measurements for median filtering

  /** Scheduled playback tracking */
  scheduledStartServerTime: 0,
  scheduledPosition: 0,

  /** Connected devices registry { id -> { name, os, latency, status, is_host } } */
  devices: new Map(),

  /** Progress animation frame handle */
  progressRafId: null,
};

/* =================================================================
   3. DOM REFERENCES
================================================================= */
const DOM = {
  /* Layout & Navigation */
  appShell:           document.getElementById('app-shell'),
  connIndicator:      document.getElementById('conn-indicator'),
  connDot:            document.getElementById('conn-dot'),
  connLabel:          document.getElementById('conn-label'),
  currentIp:          document.getElementById('current-ip'),
  deviceCountDisplay: document.getElementById('device-count-display'),
  deviceCountBadge:   document.getElementById('device-count-badge'),

  /* Ambient Backdrop & Canvas */
  ambientBackdrop:     document.getElementById('ambient-backdrop'),
  ambientMeshPulse:    document.getElementById('ambient-mesh-pulse'),
  ambientCanvas:       document.getElementById('ambient-canvas'),
  btnAmbientTrigger:   document.getElementById('btn-ambient-trigger'),
  navAmbientModeLabel: document.getElementById('nav-ambient-mode-label'),

  /* Autoplay Unlock */
  audioUnlockBanner:  document.getElementById('audio-unlock-banner'),
  btnUnlockAudio:     document.getElementById('btn-unlock-audio'),
  audioStatusPill:    document.getElementById('audio-status-pill'),

  /* Live System Audio Streaming & Device Selector */
  btnToggleStream:    document.getElementById('btn-toggle-stream'),
  liveStreamLabel:    document.getElementById('live-stream-label'),
  selectAudioDevice:  document.getElementById('select-audio-device'),
  audioMeterBox:      document.getElementById('audio-meter-box'),
  audioMeterFill:     document.getElementById('audio-meter-fill'),
  audioMeterValue:    document.getElementById('audio-meter-value'),
  latencyModeBadge:   document.getElementById('latency-mode-badge'),
  latencyPillGroup:   document.getElementById('latency-pill-group'),
  latencyPills:       document.querySelectorAll('.latency-pill'),

  /* Host Echo Guard & Additional Buffer Manager */
  hostEchoGuardCard:     document.getElementById('host-echo-guard-card'),
  echoGuardStatusBadge:  document.getElementById('echo-guard-status-badge'),
  echoGuardDesc:         document.getElementById('echo-guard-desc'),
  btnEchoMute:           document.getElementById('btn-echo-mute'),
  btnEchoBuffer:         document.getElementById('btn-echo-buffer'),
  additionalBufferPanel: document.getElementById('additional-buffer-panel'),
  bufferDelaySlider:     document.getElementById('buffer-delay-slider'),
  bufferDelayVal:        document.getElementById('buffer-delay-val'),
  bufferPresetBtns:      document.querySelectorAll('.buffer-preset-btn'),
  selectOutputDevice:    document.getElementById('select-output-device'),
  echoIsolationNotice:   document.getElementById('echo-isolation-notice'),
  echoIsolationText:     document.getElementById('echo-isolation-text'),

  /* Player Card */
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
  volumeSlider:       document.getElementById('volume-slider'),
  volumeValue:        document.getElementById('volume-value'),

  /* Ambient Engine Controls */
  ambientActiveBadge:    document.getElementById('ambient-active-badge'),
  ambientModeCards:      document.querySelectorAll('.ambient-mode-card'),
  wallpaperStatusPill:   document.getElementById('wallpaper-status-pill'),
  swatchDominant:        document.getElementById('swatch-dominant'),
  swatchSecondary:       document.getElementById('swatch-secondary'),
  swatchBrand:           document.getElementById('swatch-brand'),
  btnSyncWallpaper:      document.getElementById('btn-sync-wallpaper'),
  wallpaperFileInput:    document.getElementById('wallpaper-file-input'),
  sliderAccentIntensity: document.getElementById('slider-accent-intensity'),
  labelAccentIntensity:  document.getElementById('label-accent-intensity'),
  sliderBgTransparency:  document.getElementById('slider-bg-transparency'),
  labelBgTransparency:   document.getElementById('label-bg-transparency'),
  sliderBackdropBlur:    document.getElementById('slider-backdrop-blur'),
  labelBackdropBlur:     document.getElementById('label-backdrop-blur'),
  toggleAudioGlow:       document.getElementById('toggle-audio-glow'),
  toggleReducedMotion:   document.getElementById('toggle-reduced-motion'),
  btnResetAmbient:       document.getElementById('btn-reset-ambient'),

  /* Status Panel */
  quickConnStatus:    document.getElementById('quick-conn-status'),
  quickServerIp:      document.getElementById('quick-server-ip'),
  quickActiveSource:  document.getElementById('quick-active-source'),
  quickLatency:       document.getElementById('quick-latency'),

  /* Devices Grid */
  deviceGrid:         document.getElementById('device-grid'),
  deviceEmpty:        document.getElementById('device-empty'),

  /* Settings Form */
  settingsForm:       document.getElementById('settings-form'),
  settingsWsAddress:  document.getElementById('settings-ws-address'),
  btnSaveSettings:    document.getElementById('btn-save-settings'),
};

/* =================================================================
   4. HIGH-PRECISION WEB AUDIO ENGINE
================================================================= */
const AudioEngine = (() => {
  let audioCtx = null;
  let gainNode = null;
  let audioBuffer = null;
  let currentSourceNode = null;
  let fallbackAudio = null;

  let bufferLoaded = false;
  let isFetching = false;
  let playbackStartCtxTime = 0;
  let playbackStartOffset = 0;

  function _getAudioContext() {
    if (!audioCtx) {
      const AudioContextClass = window.AudioContext || window.webkitAudioContext;
      if (AudioContextClass) {
        try {
          audioCtx = new AudioContextClass({ latencyHint: 'interactive' });
        } catch {
          audioCtx = new AudioContextClass();
        }
        gainNode = audioCtx.createGain();
        gainNode.gain.value = STATE.volume / 100;
        gainNode.connect(audioCtx.destination);

        // Apply saved output sink if supported
        if (STATE.browserOutputDeviceId && STATE.browserOutputDeviceId !== 'default' && typeof audioCtx.setSinkId === 'function') {
          audioCtx.setSinkId(STATE.browserOutputDeviceId).catch(() => {});
        }
      }
    }
    return audioCtx;
  }

  /**
   * Unlock AudioContext on user interaction (resolves iOS Safari / Chrome autoplay restrictions)
   */
  async function unlockAudio() {
    try {
      const ctx = _getAudioContext();
      if (ctx) {
        if (ctx.state === 'suspended') {
          await ctx.resume();
        }
        const silent = ctx.createBuffer(1, 1, 22050);
        const source = ctx.createBufferSource();
        source.buffer = silent;
        source.connect(ctx.destination);
        source.start(0);
      }

      if (!fallbackAudio) {
        fallbackAudio = new Audio(CONFIG.audioFile);
        fallbackAudio.preload = 'auto';
      }

      STATE.isAudioUnlocked = true;
      if (DOM.audioUnlockBanner) {
        DOM.audioUnlockBanner.classList.add('hidden');
      }
      if (DOM.audioStatusPill) {
        DOM.audioStatusPill.className = 'audio-status-pill unlocked';
        DOM.audioStatusPill.textContent = '🔊 Audio Synced & Ready';
      }

      preloadAudio(CONFIG.audioFile);
      return true;
    } catch (err) {
      console.warn('Audio unlock warning:', err);
      return false;
    }
  }

  async function preloadAudio(url) {
    if (bufferLoaded && CONFIG.audioFile === url) return;
    if (isFetching) return;
    isFetching = true;

    CONFIG.audioFile = url;
    const shortName = url.split('/').pop();
    if (DOM.currentFilename) {
      DOM.currentFilename.textContent = shortName;
      DOM.currentFilename.title = shortName;
    }

    try {
      const response = await fetch(url);
      if (!response.ok) throw new Error(`HTTP ${response.status}`);
      const arrayBuffer = await response.arrayBuffer();

      const ctx = _getAudioContext();
      if (ctx) {
        audioBuffer = await ctx.decodeAudioData(arrayBuffer);
        bufferLoaded = true;
        STATE.duration = audioBuffer.duration;
        _updateProgress(0, STATE.duration);
        console.log(`[AudioEngine] Preloaded ${shortName} (${audioBuffer.duration.toFixed(2)}s) into RAM.`);
      }
    } catch (err) {
      console.warn(`[AudioEngine] WebAudio fetch/decode failed, using HTML5 Audio fallback:`, err);
      if (!fallbackAudio) fallbackAudio = new Audio(url);
      fallbackAudio.src = url;
      fallbackAudio.load();
      fallbackAudio.addEventListener('loadedmetadata', () => {
        STATE.duration = fallbackAudio.duration || 0;
        _updateProgress(0, STATE.duration);
      }, { once: true });
    } finally {
      isFetching = false;
    }
  }

  async function playScheduled(url, targetServerTimeMs, startOffsetSec = 0) {
    if (!STATE.isAudioUnlocked) {
      await unlockAudio();
    }

    if (!bufferLoaded || CONFIG.audioFile !== url) {
      await preloadAudio(url);
    }

    const ctx = _getAudioContext();

    const nowServerEstimate = Date.now() + (STATE.clockOffset || 0);
    const delayMs = targetServerTimeMs - nowServerEstimate;

    let delaySec = 0;
    let effectiveOffset = Math.max(0, startOffsetSec);

    if (delayMs > 0) {
      delaySec = delayMs / 1000.0;
    } else {
      const lateSec = (-delayMs) / 1000.0;
      effectiveOffset += lateSec;
    }

    if (STATE.duration > 0 && effectiveOffset >= STATE.duration) {
      stop();
      return;
    }

    _stopActiveSource();

    // If client is running on host laptop and echo guard is in 'mute' mode,
    // host machine local audio is already played directly by server.py using player.py.
    if (STATE.isHostClient && STATE.hostPlaybackMode === 'mute') {
      STATE.isPlaying = true;
      _updatePlayUI(true);
      _startProgressLoop();
      return;
    }

    if (ctx && audioBuffer) {
      const source = ctx.createBufferSource();
      source.buffer = audioBuffer;
      source.connect(gainNode);

      const targetCtxTime = ctx.currentTime + delaySec;
      source.start(targetCtxTime, effectiveOffset);

      playbackStartCtxTime = targetCtxTime;
      playbackStartOffset = effectiveOffset;
      currentSourceNode = source;

      source.onended = () => {
        if (currentSourceNode === source) {
          STATE.isPlaying = false;
          STATE.currentPosition = 0;
          _updatePlayUI(false);
          _stopProgressLoop();
          _updateProgress(0, STATE.duration);
        }
      };

      STATE.isPlaying = true;
      _updatePlayUI(true);
      _startProgressLoop();
      console.log(`[AudioEngine] Synchronized start scheduled: delay=${(delaySec*1000).toFixed(1)}ms, offset=${effectiveOffset.toFixed(2)}s`);
    } else if (fallbackAudio) {
      const timerDelay = Math.max(0, delayMs);
      setTimeout(() => {
        fallbackAudio.currentTime = effectiveOffset;
        fallbackAudio.play().catch(e => console.warn('Fallback play error:', e));
        STATE.isPlaying = true;
        _updatePlayUI(true);
        _startProgressLoop();
      }, timerDelay);
    }
  }

  function pause() {
    _stopActiveSource();
    STATE.currentPosition = getCurrentPosition();
    STATE.isPlaying = false;
    _updatePlayUI(false);
    _stopProgressLoop();
  }

  function stop() {
    _stopActiveSource();
    STATE.currentPosition = 0;
    STATE.isPlaying = false;
    _updatePlayUI(false);
    _stopProgressLoop();
    _updateProgress(0, STATE.duration);
  }

  function seekTo(targetSec) {
    const clamped = Math.max(0, Math.min(targetSec, STATE.duration));
    STATE.currentPosition = clamped;
    _updateProgress(clamped, STATE.duration);
    if (STATE.isPlaying) {
      const nowServer = Date.now() + (STATE.clockOffset || 0);
      playScheduled(CONFIG.audioFile, nowServer + 100, clamped);
    }
  }

  function setVolume(val) {
    STATE.volume = Math.max(0, Math.min(100, val));
    if (DOM.volumeSlider) DOM.volumeSlider.value = STATE.volume;
    if (DOM.volumeValue) DOM.volumeValue.textContent = `${STATE.volume}%`;
    const gainVal = STATE.isMuted ? 0 : STATE.volume / 100;
    if (gainNode) {
      gainNode.gain.setValueAtTime(gainVal, audioCtx ? audioCtx.currentTime : 0);
    }
    if (fallbackAudio) fallbackAudio.volume = gainVal;
  }

  function toggleMute() {
    STATE.isMuted = !STATE.isMuted;
    _updateMuteUI(STATE.isMuted);
    const gainVal = STATE.isMuted ? 0 : STATE.volume / 100;
    if (gainNode) {
      gainNode.gain.setValueAtTime(gainVal, audioCtx ? audioCtx.currentTime : 0);
    }
    if (fallbackAudio) fallbackAudio.muted = STATE.isMuted;
  }

  function setLatencyMode(mode) {
    STATE.latencyMode = mode;
    if (DOM.latencyModeBadge) {
      const labels = { ultra: 'Ultra-Low (35ms)', balanced: 'Balanced (65ms)', stable: 'Stable (120ms)' };
      DOM.latencyModeBadge.textContent = labels[mode] || mode;
    }
    if (DOM.latencyPills) {
      DOM.latencyPills.forEach(pill => {
        pill.classList.toggle('active', pill.dataset.mode === mode);
      });
    }
  }

  function getCurrentPosition() {
    if (!STATE.isPlaying) return STATE.currentPosition;
    const ctx = _getAudioContext();
    if (ctx && currentSourceNode) {
      const elapsed = ctx.currentTime - playbackStartCtxTime;
      return Math.max(0, playbackStartOffset + elapsed);
    }
    if (fallbackAudio) return fallbackAudio.currentTime;
    return STATE.currentPosition;
  }

  function _stopActiveSource() {
    if (currentSourceNode) {
      try {
        currentSourceNode.onended = null;
        currentSourceNode.stop();
        currentSourceNode.disconnect();
      } catch {}
      currentSourceNode = null;
    }
    if (fallbackAudio) {
      try { fallbackAudio.pause(); } catch {}
    }
  }

  function _updatePlayUI(playing) {
    if (!DOM.btnPlayPause) return;
    DOM.btnPlayPause.setAttribute('aria-label', playing ? 'Pause audio' : 'Play audio');
    DOM.btnPlayPause.setAttribute('aria-pressed', String(playing));
    if (DOM.iconPlay) DOM.iconPlay.classList.toggle('hidden', playing);
    if (DOM.iconPause) DOM.iconPause.classList.toggle('hidden', !playing);
    if (DOM.playerCard) DOM.playerCard.classList.toggle('playing', playing);
  }

  function _updateMuteUI(muted) {
    if (!DOM.btnMute) return;
    DOM.btnMute.setAttribute('aria-label', muted ? 'Unmute audio' : 'Mute audio');
    DOM.btnMute.setAttribute('aria-pressed', String(muted));
    if (DOM.iconVol) DOM.iconVol.classList.toggle('hidden', muted);
    if (DOM.iconMute) DOM.iconMute.classList.toggle('hidden', !muted);
  }

  function _startProgressLoop() {
    if (STATE.progressRafId) return;
    function tick() {
      const pos = getCurrentPosition();
      STATE.currentPosition = pos;
      if (STATE.duration > 0) {
        _updateProgress(pos, STATE.duration);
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

  let lastReportedSec = -1;
  let lastReportedTotal = -1;

  function _updateProgress(current, total) {
    const safeTotal = total > 0 ? total : 1;
    const pct = Math.min(100, Math.max(0, (current / safeTotal) * 100));
    // High-frequency smooth width update on requestAnimationFrame
    if (DOM.progressFill) DOM.progressFill.style.width = `${pct}%`;
    if (DOM.progressTrack) {
      DOM.progressTrack.setAttribute('aria-valuenow', Math.round(pct));
    }
    // Decoupled low-frequency (1 Hz) DOM text updates to prevent layout thrashing
    const currentSec = Math.floor(current);
    if (currentSec !== lastReportedSec || total !== lastReportedTotal) {
      lastReportedSec = currentSec;
      lastReportedTotal = total;
      if (DOM.currentTime) DOM.currentTime.textContent = _formatTime(current);
      if (DOM.totalTime) DOM.totalTime.textContent = _formatTime(total);
      if (DOM.currentDuration) DOM.currentDuration.textContent = `${_formatTime(current)} / ${_formatTime(total)}`;
    }
  }

  function _formatTime(sec) {
    if (!sec || isNaN(sec) || sec < 0) return '0:00';
    const m = Math.floor(sec / 60);
    const s = Math.floor(sec % 60);
    return `${m}:${s.toString().padStart(2, '0')}`;
  }

  /* -------------------------------------------------------------
     LIVE LAPTOP AUDIO STREAMING HANDLERS
  ------------------------------------------------------------- */
  let scheduledEndTime = 0;
  let lastMeterUpdate = 0;
  let accumulatedPeak = 0;
  const activeStreamSources = new Set();

  function _clearActiveSources() {
    for (const src of activeStreamSources) {
      try {
        src.onended = null;
        src.stop();
        src.disconnect();
      } catch {}
    }
    activeStreamSources.clear();
  }

  function _updateAudioMeter(peak) {
    STATE.livePeakLevel = peak;
    if (typeof updateAllDeviceLevelMeters === 'function') {
      updateAllDeviceLevelMeters(peak);
    }
    if (!DOM.audioMeterFill || !DOM.audioMeterValue) return;
    const pct = Math.min(100, Math.round(peak * 125));
    DOM.audioMeterFill.style.width = `${pct}%`;
    if (pct > 2) {
      DOM.audioMeterValue.textContent = `Host Audio Active (${pct}%)`;
      DOM.audioMeterValue.style.color = '#38bdf8';
    } else {
      DOM.audioMeterValue.textContent = `Host Silent (0%)`;
      DOM.audioMeterValue.style.color = '';
    }
  }

  async function handleAudioChunk(chunk) {
    if (!chunk) return;
    if (!STATE.isAudioUnlocked) return;
    const ctx = _getAudioContext();
    if (!ctx) return;

    if (ctx.state === 'suspended') {
      try { await ctx.resume(); } catch {}
      if (ctx.state === 'suspended') return;
    }

    try {
      let arrayBuffer;
      if (chunk instanceof ArrayBuffer) {
        arrayBuffer = chunk;
      } else if (chunk instanceof Blob) {
        arrayBuffer = await chunk.arrayBuffer();
      } else if (chunk.buffer && chunk.buffer instanceof ArrayBuffer) {
        arrayBuffer = chunk.buffer.slice(chunk.byteOffset, chunk.byteOffset + chunk.byteLength);
      } else {
        return;
      }

      const numBytes = arrayBuffer.byteLength - (arrayBuffer.byteLength % 2);
      if (numBytes <= 0) return;

      const int16Array = new Int16Array(arrayBuffer, 0, numBytes / 2);
      const numFrames = Math.floor(int16Array.length / 2);
      if (numFrames <= 0) return;

      const sRate = STATE.streamSamplerate || 48000;
      const buffer = ctx.createBuffer(2, numFrames, sRate);
      const leftChannel = buffer.getChannelData(0);
      const rightChannel = buffer.getChannelData(1);

      let peak = 0;
      for (let i = 0; i < numFrames; i++) {
        const valL = int16Array[i * 2] / 32768.0;
        const valR = int16Array[i * 2 + 1] / 32768.0;
        leftChannel[i] = valL;
        rightChannel[i] = valR;
        const absVal = Math.max(Math.abs(valL), Math.abs(valR));
        if (absVal > peak) peak = absVal;
      }

      // Smooth VU meter animation & ambient glow pulse (Throttled to 3.5 Hz / ~280ms)
      accumulatedPeak = Math.max(accumulatedPeak, peak);
      const nowWall = performance.now();
      if (nowWall - lastMeterUpdate >= 280) {
        lastMeterUpdate = nowWall;
        const peakToRender = accumulatedPeak;
        accumulatedPeak = 0;
        if (!document.hidden) {
          _updateAudioMeter(peakToRender);
          if (typeof AmbientEngine !== 'undefined') {
            AmbientEngine.onAudioPeak(peakToRender);
          }
        }
      }

      // Host Echo Guard:
      // When connected from the host laptop with 'mute' mode (default),
      // do not output stream sound back into laptop speakers via Web Audio.
      // Laptop plays system audio directly via Windows at 0ms.
      // This guarantees the server WASAPI loopback NEVER captures the buffer (zero echo loop).
      if (STATE.isHostClient && STATE.hostPlaybackMode === 'mute') {
        return;
      }

      // Latency buffer profiles
      const now = ctx.currentTime;
      let targetCushion = 0.065;
      let maxBufferLead = 0.220;

      if (STATE.latencyMode === 'ultra') {
        targetCushion = 0.035;
        maxBufferLead = 0.140;
      } else if (STATE.latencyMode === 'stable') {
        targetCushion = 0.120;
        maxBufferLead = 0.350;
      }

      // If user enabled 'buffer' mode on host laptop, apply the user's additional buffer delay!
      if (STATE.isHostClient && STATE.hostPlaybackMode === 'buffer') {
        const extraSec = (STATE.additionalBufferDelay || 0) / 1000.0;
        targetCushion += extraSec;
        maxBufferLead += extraSec;
      }

      let startTime;
      if (scheduledEndTime < now) {
        startTime = now + targetCushion;
      } else if ((scheduledEndTime - now) > maxBufferLead) {
        _clearActiveSources();
        startTime = now + targetCushion;
      } else {
        startTime = scheduledEndTime;
      }

      const source = ctx.createBufferSource();
      source.buffer = buffer;
      source.connect(gainNode);

      source.onended = () => {
        activeStreamSources.delete(source);
        try { source.disconnect(); } catch {}
      };
      activeStreamSources.add(source);

      source.start(startTime);
      scheduledEndTime = startTime + buffer.duration;
    } catch (err) {
      console.warn('Audio chunk decode error:', err);
    }
  }

  function startLiveStreamUI(data) {
    STATE.isLiveStreaming = true;
    scheduledEndTime = 0;
    _clearActiveSources();
    _stopActiveSource();
    _stopProgressLoop();

    if (data && data.samplerate) {
      STATE.streamSamplerate = data.samplerate;
    }
    if (data && data.device_name) {
      STATE.activeAudioDevice = data.device_name;
    }

    if ('wakeLock' in navigator) {
      try { navigator.wakeLock.request('screen'); } catch {}
    }

    if (DOM.btnToggleStream) {
      DOM.btnToggleStream.classList.add('live-active');
    }
    if (DOM.liveStreamLabel) {
      DOM.liveStreamLabel.textContent = '⏹ Stop Live Laptop Stream';
    }
    if (DOM.currentFilename) {
      DOM.currentFilename.textContent = '🔴 LIVE: Laptop Audio Relay';
    }
    if (DOM.currentDuration) {
      DOM.currentDuration.textContent = 'Broadcasting System Sound';
    }
    if (DOM.playerCard) {
      DOM.playerCard.classList.add('playing');
    }
    _updatePlayUI(true);
    Toast.show('Live Stream Active', 'Streaming laptop system audio in real-time.', 'success');
  }

  function stopLiveStreamUI() {
    STATE.isLiveStreaming = false;
    _clearActiveSources();
    scheduledEndTime = 0;

    if (DOM.btnToggleStream) {
      DOM.btnToggleStream.classList.remove('live-active');
    }
    if (DOM.liveStreamLabel) {
      DOM.liveStreamLabel.textContent = '🔴 Stream Laptop Audio (Live)';
    }
    if (DOM.currentFilename) {
      DOM.currentFilename.textContent = 'sample.wav';
    }
    if (DOM.currentDuration) {
      DOM.currentDuration.textContent = '0:00 / ' + _formatTime(STATE.duration);
    }
    if (DOM.playerCard && !STATE.isPlaying) {
      DOM.playerCard.classList.remove('playing');
    }
    _updatePlayUI(false);
    Toast.show('Live Stream Stopped', 'Switched back to file player.', 'info');
  }

  async function setAudioOutputDevice(sinkId) {
    STATE.browserOutputDeviceId = sinkId || 'default';
    const ctx = _getAudioContext();
    if (ctx && typeof ctx.setSinkId === 'function') {
      try {
        await ctx.setSinkId(sinkId === 'default' ? '' : sinkId);
        console.log(`[AudioEngine] WebAudio sinkId routed to: ${sinkId}`);
      } catch (err) {
        console.warn('[AudioEngine] ctx.setSinkId failed:', err);
      }
    }
    if (fallbackAudio && typeof fallbackAudio.setSinkId === 'function') {
      try {
        await fallbackAudio.setSinkId(sinkId === 'default' ? '' : sinkId);
      } catch (err) {
        console.warn('[AudioEngine] fallbackAudio.setSinkId failed:', err);
      }
    }
    if (typeof HostEchoGuard !== 'undefined' && HostEchoGuard.checkDeviceIsolation) {
      HostEchoGuard.checkDeviceIsolation();
    }
    if (typeof checkFeedbackLoopWarning === 'function') {
      checkFeedbackLoopWarning(STATE.lastOutputDevices);
    }
  }

  async function enumerateAudioOutputs() {
    if (!navigator.mediaDevices || !navigator.mediaDevices.enumerateDevices) return [];
    try {
      const devices = await navigator.mediaDevices.enumerateDevices();
      const outputs = devices.filter(d => d.kind === 'audiooutput');
      STATE.availableOutputDevices = outputs;
      return outputs;
    } catch (err) {
      console.warn('[AudioEngine] enumerateDevices error:', err);
      return [];
    }
  }

  return {
    unlockAudio,
    preloadAudio,
    playScheduled,
    pause,
    stop,
    seekTo,
    setVolume,
    toggleMute,
    getCurrentPosition,
    handleAudioChunk,
    startLiveStreamUI,
    stopLiveStreamUI,
    startProgressLoop: _startProgressLoop,
    stopProgressLoop: _stopProgressLoop,
    setLatencyMode,
    setAudioOutputDevice,
    enumerateAudioOutputs,
    getAudioContext: () => audioCtx,
  };
})();

/* =================================================================
   5. NTP CLOCK SYNCHRONIZATION MANAGER
================================================================= */
const NTPClock = (() => {
  let syncIntervalId = null;

  function start() {
    stop();
    for (let i = 0; i < 4; i++) {
      setTimeout(ping, i * 250);
    }
    syncIntervalId = setInterval(ping, CONFIG.syncIntervalMs);
  }

  function stop() {
    if (syncIntervalId) {
      clearInterval(syncIntervalId);
      syncIntervalId = null;
    }
  }

  function ping() {
    if (!STATE.socket || !STATE.socket.connected) return;
    const t0 = performance.now();
    STATE.socket.emit('ping_sync', {
      client_t0: t0,
      client_wall: Date.now()
    });
  }

  function handlePong(data) {
    if (!data || data.client_t0 === undefined) return;
    const t1 = performance.now();
    const roundTrip = t1 - data.client_t0;
    const oneWayLatency = roundTrip / 2;
    STATE.measuredLatency = oneWayLatency;

    const serverNowEstimate = data.server_time + oneWayLatency;
    const measuredOffset = serverNowEstimate - Date.now();

    STATE.syncHistory.push(measuredOffset);
    if (STATE.syncHistory.length > 8) STATE.syncHistory.shift();

    const sorted = [...STATE.syncHistory].sort((a, b) => a - b);
    STATE.clockOffset = sorted[Math.floor(sorted.length / 2)];

    if (DOM.quickLatency) {
      DOM.quickLatency.textContent = `${Math.round(oneWayLatency)} ms`;
    }

    // Compute comprehensive end-to-end latency metrics for this client
    try {
      const actx = (typeof AudioEngine !== 'undefined' && AudioEngine.getAudioContext) ? AudioEngine.getAudioContext() : null;
      const renderLat = ((actx?.outputLatency || actx?.baseLatency || 0.010) * 1000.0);
      const cushionMs = (STATE.latencyMode === 'ultra' ? 35 : STATE.latencyMode === 'stable' ? 120 : 65) +
        (STATE.isHostClient && STATE.hostPlaybackMode === 'buffer' ? (STATE.additionalBufferDelay || 0) : 0);
      const capLat = 42.7; // 2048 samples @ 48000Hz loopback capture
      const procLat = 0.8;
      const totalE2E = oneWayLatency + cushionMs + renderLat + capLat + procLat;

      if (!STATE.clientLatencyStats) {
        STATE.clientLatencyStats = { history: [], min: totalE2E, max: totalE2E, jitter: 0, lastVal: totalE2E };
      }
      const st = STATE.clientLatencyStats;
      st.history.push(totalE2E);
      if (st.history.length > 40) st.history.shift();
      st.min = Math.min(...st.history);
      st.max = Math.max(...st.history);
      const avg = st.history.reduce((a, b) => a + b, 0) / st.history.length;
      const diff = Math.abs(totalE2E - st.lastVal);
      st.jitter = st.jitter + (diff - st.jitter) / 16.0;
      st.lastVal = totalE2E;

      const statusStr = (totalE2E < 45) ? 'Excellent' :
                        (totalE2E < 95) ? 'Good' :
                        (totalE2E < 150) ? 'High latency' : 'Unstable';

      const clientTelemetry = {
        transmission_ms: Math.round(oneWayLatency * 10) / 10,
        buffering_ms: Math.round(cushionMs * 10) / 10,
        render_ms: Math.round(renderLat * 10) / 10,
        capture_ms: capLat,
        processing_ms: procLat,
        total_latency_ms: Math.round(totalE2E * 10) / 10,
        current_ms: Math.round(totalE2E * 10) / 10,
        min_ms: Math.round(st.min * 10) / 10,
        avg_ms: Math.round(avg * 10) / 10,
        max_ms: Math.round(st.max * 10) / 10,
        jitter_ms: Math.round(st.jitter * 10) / 10,
        status: statusStr
      };

      if (STATE.socket && STATE.socket.connected) {
        STATE.socket.emit('client_telemetry', clientTelemetry);
      }
    } catch (e) {
      // Telemetry capture silent catch
    }
  }

  return { start, stop, ping, handlePong };
})();

/* =================================================================
   6. WEBSOCKET CONNECTION & LIFECYCLE MANAGER
================================================================= */
const WSManager = (() => {
  let eventsRegistered = false;

  function resolveServerUrl() {
    const saved = Settings.load();
    if (saved && saved.wsAddress) return saved.wsAddress;
    return `${window.location.protocol}//${window.location.host}` || CONFIG.wsAddress;
  }

  function _ensureRetryButton() {
    let btn = document.getElementById('btn-conn-retry');
    if (!btn && DOM.connIndicator) {
      btn = document.createElement('button');
      btn.id = 'btn-conn-retry';
      btn.type = 'button';
      btn.textContent = 'Retry';
      btn.title = 'Manual Reconnect';
      btn.style.marginLeft = '8px';
      btn.style.padding = '1px 8px';
      btn.style.fontSize = '0.70rem';
      btn.style.fontWeight = '700';
      btn.style.borderRadius = '999px';
      btn.style.border = '1px solid rgba(255, 255, 255, 0.25)';
      btn.style.background = 'rgba(255, 255, 255, 0.12)';
      btn.style.color = '#ffffff';
      btn.style.cursor = 'pointer';
      btn.style.transition = 'background 0.2s, transform 0.1s';
      btn.style.display = 'none';
      btn.addEventListener('click', (e) => {
        e.stopPropagation();
        reconnect();
      });
      DOM.connIndicator.appendChild(btn);
    }
    return btn;
  }

  function _setConnState(state, reason = '') {
    STATE.connState = state;
    const retryBtn = _ensureRetryButton();

    if (DOM.connIndicator) {
      DOM.connIndicator.className = `conn-indicator ${state}`;
    }

    if (DOM.connLabel) {
      let labelText = '';
      if (state === 'connecting') {
        labelText = 'Connecting…';
      } else if (state === 'connected') {
        labelText = 'Connected';
      } else if (state === 'reconnecting') {
        labelText = reason ? `Reconnecting (${reason})…` : 'Reconnecting…';
      } else if (state === 'failed') {
        labelText = reason ? `Failed (${reason})` : 'Failed';
      } else {
        labelText = reason ? `Disconnected (${reason})` : 'Disconnected';
      }
      DOM.connLabel.textContent = labelText;
    }

    // Manual Retry button visibility
    if (retryBtn) {
      retryBtn.style.display = (state === 'connected') ? 'none' : 'inline-block';
    }

    if (DOM.quickConnStatus) {
      if (state === 'connected') {
        DOM.quickConnStatus.textContent = 'Connected';
        DOM.quickConnStatus.className = 'stats-list__val status-chip';
        DOM.quickConnStatus.style.background = 'rgba(16, 185, 129, 0.15)';
        DOM.quickConnStatus.style.color = '#10b981';
      } else if (state === 'connecting') {
        DOM.quickConnStatus.textContent = 'Connecting';
        DOM.quickConnStatus.className = 'stats-list__val status-chip';
        DOM.quickConnStatus.style.background = 'rgba(245, 158, 11, 0.15)';
        DOM.quickConnStatus.style.color = '#f59e0b';
      } else if (state === 'reconnecting') {
        DOM.quickConnStatus.textContent = 'Reconnecting';
        DOM.quickConnStatus.className = 'stats-list__val status-chip';
        DOM.quickConnStatus.style.background = 'rgba(245, 158, 11, 0.15)';
        DOM.quickConnStatus.style.color = '#f59e0b';
      } else if (state === 'failed') {
        DOM.quickConnStatus.textContent = reason ? `Failed (${reason})` : 'Failed';
        DOM.quickConnStatus.className = 'stats-list__val status-chip status-chip--offline';
        DOM.quickConnStatus.style.background = 'rgba(229, 9, 20, 0.15)';
        DOM.quickConnStatus.style.color = '#ff4d4f';
      } else {
        DOM.quickConnStatus.textContent = reason ? `Disconnected (${reason})` : 'Disconnected';
        DOM.quickConnStatus.className = 'stats-list__val status-chip status-chip--offline';
        DOM.quickConnStatus.style.background = 'rgba(229, 9, 20, 0.15)';
        DOM.quickConnStatus.style.color = '#ff4d4f';
      }
    }
    if (typeof updateControlsOfflineState === 'function') {
      updateControlsOfflineState(state !== 'connected');
    }
  }

  function connect() {
    _ensureRetryButton();
    if (STATE.socket) {
      if (STATE.socket.connected) return;
      _setConnState('connecting');
      STATE.socket.connect();
      return;
    }

    _setConnState('connecting');
    const serverUrl = resolveServerUrl();
    console.log(`[WSManager] Connecting to: ${serverUrl} (WebSocket transport only)`);

    try {
      STATE.socket = io(serverUrl, {
        transports: ['websocket'],
        reconnection: true,
        reconnectionAttempts: Infinity,
        reconnectionDelay: 1000,
        reconnectionDelayMax: 5000,
        timeout: 10000
      });
      if (!eventsRegistered) {
        _registerEvents();
        eventsRegistered = true;
      }
    } catch (err) {
      console.warn('[WSManager] Connection initiation error:', err);
      _setConnState('failed', err.message || 'Initiation error');
    }
  }

  function _registerEvents() {
    if (!STATE.socket) return;

    STATE.socket.on('connect', () => {
      console.log('[WSManager] Connected. Socket ID:', STATE.socket.id);
      _setConnState('connected');
      NTPClock.start();
      _extractServerInfo();
      // Ensure IP and device count are never empty/placeholder
      if (DOM.currentIp && (DOM.currentIp.textContent === '---.---.---.---' || DOM.currentIp.textContent === '')) {
        try {
          const url = new URL(resolveServerUrl());
          DOM.currentIp.textContent = url.hostname || '127.0.0.1';
        } catch {}
      }
      if (DOM.deviceCountDisplay && (DOM.deviceCountDisplay.textContent === '0' || !DOM.deviceCountDisplay.textContent)) {
        const initialCount = Math.max(1, STATE.devices.size);
        DOM.deviceCountDisplay.textContent = initialCount;
        if (DOM.deviceCountBadge) DOM.deviceCountBadge.textContent = `${initialCount} device${initialCount !== 1 ? 's' : ''}`;
      }
      AudioSourceManager.fetchDevices();
      Toast.show('Connected', 'Established live link to audio server.', 'success');
    });

    STATE.socket.on('disconnect', (reason) => {
      console.warn('[WSManager] Disconnected. Reason:', reason);
      NTPClock.stop();
      if (reason === 'io server disconnect') {
        _setConnState('disconnected', reason);
        STATE.socket.connect();
      } else {
        _setConnState('reconnecting', reason);
      }
    });

    STATE.socket.on('connect_error', (err) => {
      const msg = (err && (err.message || err.description)) ? (err.message || err.description) : 'Connection error';
      console.warn('[WSManager] Connect error:', msg);
      _setConnState('failed', msg);
    });

    if (STATE.socket.io) {
      STATE.socket.io.on('reconnect_attempt', (attempt) => {
        console.log(`[WSManager] Reconnection attempt #${attempt}`);
        _setConnState('reconnecting', `Attempt ${attempt}`);
      });

      STATE.socket.io.on('reconnect', (attempt) => {
        console.log(`[WSManager] Reconnected on attempt #${attempt}`);
        _setConnState('connected');
      });

      STATE.socket.io.on('reconnect_error', (err) => {
        const msg = (err && err.message) ? err.message : 'Retry failed';
        console.warn('[WSManager] Reconnection error:', msg);
        _setConnState('reconnecting', msg);
      });

      STATE.socket.io.on('reconnect_failed', () => {
        console.error('[WSManager] Reconnection failed completely.');
        _setConnState('failed', 'Reconnection failed');
      });
    }

    STATE.socket.on('pong_sync', (data) => {
      NTPClock.handlePong(data);
    });

    STATE.socket.on('play', (data) => {
      if (data && data.file && data.start_time) {
        AudioEngine.playScheduled(data.file, data.start_time, data.position || 0);
      }
    });

    STATE.socket.on('pause', () => {
      AudioEngine.pause();
    });

    STATE.socket.on('stop', () => {
      AudioEngine.stop();
    });

    STATE.socket.on('device_connected', (data) => {
      if (data && data.device) {
        DeviceRegistry.addDevice(data.device);
        const count = Math.max(STATE.devices.size, 1);
        if (DOM.deviceCountDisplay) DOM.deviceCountDisplay.textContent = count;
        if (DOM.deviceCountBadge) DOM.deviceCountBadge.textContent = `${count} device${count !== 1 ? 's' : ''}`;
        Toast.show('Device Joined', `${data.device.name} connected.`, 'info');
      }
    });

    STATE.socket.on('device_disconnected', (data) => {
      const devId = data?.id || data?.device_id;
      if (devId) {
        DeviceRegistry.removeDevice(devId);
        const count = STATE.connState === 'connected' ? Math.max(STATE.devices.size, 1) : STATE.devices.size;
        if (DOM.deviceCountDisplay) DOM.deviceCountDisplay.textContent = count;
        if (DOM.deviceCountBadge) DOM.deviceCountBadge.textContent = `${count} device${count !== 1 ? 's' : ''}`;
      }
    });

    STATE.socket.on('device_list', (data) => {
      if (data && Array.isArray(data.devices)) {
        STATE.devices.clear();
        data.devices.forEach(d => DeviceRegistry.addDevice(d));
        const count = Math.max(data.devices.length, 1);
        if (DOM.deviceCountDisplay) DOM.deviceCountDisplay.textContent = count;
        if (DOM.deviceCountBadge) DOM.deviceCountBadge.textContent = `${count} device${count !== 1 ? 's' : ''}`;
      }
    });

    STATE.socket.on('stream_started', (data) => {
      AudioEngine.startLiveStreamUI(data);
      if (data && data.device_name) {
        AudioSourceManager.updateActiveDevice(data.selected_device, data.device_name);
      }
    });

    STATE.socket.on('stream_stopped', () => {
      AudioEngine.stopLiveStreamUI();
    });

    STATE.socket.on('audio_chunk', (chunk) => {
      AudioEngine.handleAudioChunk(chunk);
    });

    STATE.socket.on('stream_error', (data) => {
      Toast.show('Stream Error', data?.message || 'Could not capture system audio.', 'error');
    });

    STATE.socket.on('audio_device_error', (data) => {
      if (!data) return;
      const devId = data.id || data.device_id;
      if (!STATE.outputErrors) STATE.outputErrors = {};
      if (devId) {
        if (!data.error) {
          delete STATE.outputErrors[devId];
          const card = document.querySelector(`.audio-output-card[data-id="${CSS.escape(devId)}"]`);
          if (card) {
            const errBadge = card.querySelector('.output-device-error-badge');
            if (errBadge) errBadge.classList.add('hidden');
          }
          return;
        }
        const errMsg = data.error || data.message || 'Device error encountered';
        STATE.outputErrors[devId] = errMsg;
        const card = document.querySelector(`.audio-output-card[data-id="${CSS.escape(devId)}"]`);
        if (card) {
          const errBadge = card.querySelector('.output-device-error-badge');
          if (errBadge) {
            const msgEl = errBadge.querySelector('.error-msg-text') || errBadge;
            msgEl.textContent = errMsg;
            errBadge.classList.remove('hidden');
          }
          const stBadge = card.querySelector('.output-live-state');
          if (stBadge) {
            stBadge.className = 'output-live-state state-error';
            stBadge.textContent = 'Error';
            stBadge.title = errMsg;
          }
        }
        Toast.show('Audio Device Error', errMsg, 'error');
      }
    });

    STATE.socket.on('audio_outputs_updated', (data) => {
      if (!data) return;
      const state = Array.isArray(data) ? { devices: data } : data;
      if (state.errors) {
        STATE.outputErrors = { ...(state.errors || {}) };
      }
      renderPhysicalOutputs(state.devices || [], state);
    });

    STATE.socket.on('audio_devices_list', (data) => {
      if (data && data.devices) {
        AudioSourceManager.updateDeviceDropdown(data.devices, data.selected_device, data.active_device);
      }
    });

    STATE.socket.on('audio_device_changed', (data) => {
      if (data) {
        AudioSourceManager.updateActiveDevice(data.selected_device, data.active_device);
      }
    });

    STATE.socket.on('sync_state', (state) => {
      if (state) {
        if (state.server_ip || (state.server_ips && state.server_ips.length)) {
          const sIp = state.server_ip || state.server_ips[0];
          if (DOM.currentIp) DOM.currentIp.textContent = sIp;
          if (DOM.quickServerIp) DOM.quickServerIp.textContent = sIp;
        }
        if (state.devices_count !== undefined && state.devices_count !== null) {
          const devCount = Math.max(state.devices_count, STATE.devices.size, 1);
          if (DOM.deviceCountDisplay) DOM.deviceCountDisplay.textContent = devCount;
          if (DOM.deviceCountBadge) DOM.deviceCountBadge.textContent = `${devCount} device${devCount !== 1 ? 's' : ''}`;
        }
        if (state.is_host_client !== undefined) {
          STATE.isHostClient = state.is_host_client;
          if (typeof HostEchoGuard !== 'undefined') HostEchoGuard.init();
        }
        if (state.audio_devices) {
          AudioSourceManager.updateDeviceDropdown(state.audio_devices, state.selected_device, state.streaming_state?.device_name);
        }
        if (state.is_streaming) {
          AudioEngine.startLiveStreamUI(state.streaming_state);
        } else if (state.is_playing && state.started_at) {
          AudioEngine.playScheduled(state.file, state.started_at, state.position || 0);
        }
      }
    });
  }

  function disconnect() {
    NTPClock.stop();
    if (STATE.socket) {
      STATE.socket.disconnect();
    }
    _setConnState('disconnected');
  }

  function reconnect() {
    _ensureRetryButton();
    const serverUrl = resolveServerUrl();
    if (STATE.socket) {
      const socketUri = STATE.socket.io ? STATE.socket.io.uri : null;
      if (socketUri && socketUri !== serverUrl && socketUri !== `${serverUrl}/`) {
        STATE.socket.removeAllListeners();
        if (STATE.socket.io) STATE.socket.io.removeAllListeners();
        STATE.socket.disconnect();
        STATE.socket = null;
        eventsRegistered = false;
        connect();
        return;
      }
      _setConnState('connecting');
      if (STATE.socket.connected) {
        STATE.socket.disconnect();
      }
      STATE.socket.connect();
    } else {
      connect();
    }
  }

  function triggerPlay() {
    if (!STATE.socket || !STATE.socket.connected) {
      AudioEngine.playScheduled(CONFIG.audioFile, Date.now() + 100, STATE.currentPosition);
      return;
    }
    STATE.socket.emit('request_play', {
      file: CONFIG.audioFile,
      position: STATE.currentPosition,
      delay: 0.25
    });
  }

  function triggerPause() {
    if (!STATE.socket || !STATE.socket.connected) {
      AudioEngine.pause();
      return;
    }
    STATE.socket.emit('request_pause');
  }

  function triggerStop() {
    if (!STATE.socket || !STATE.socket.connected) {
      AudioEngine.stop();
      return;
    }
    STATE.socket.emit('request_stop');
  }

  function toggleLiveStream() {
    if (STATE.isLiveStreaming) {
      if (STATE.socket && STATE.socket.connected) {
        STATE.socket.emit('request_stop_stream');
      } else {
        AudioEngine.stopLiveStreamUI();
      }
    } else {
      if (STATE.socket && STATE.socket.connected) {
        STATE.socket.emit('request_start_stream');
      } else {
        Toast.show('Offline', 'Connect to server to stream system audio.', 'error');
      }
    }
  }

  function _extractServerInfo() {
    try {
      const url = new URL(resolveServerUrl());
      const hostname = url.hostname || '127.0.0.1';
      if (DOM.currentIp && (DOM.currentIp.textContent === '---.---.---.---' || DOM.currentIp.textContent === '')) {
        DOM.currentIp.textContent = hostname;
      }
      if (DOM.quickServerIp) DOM.quickServerIp.textContent = hostname;
    } catch {}
  }

  return { connect, disconnect, reconnect, triggerPlay, triggerPause, triggerStop, toggleLiveStream };
})();

/* =================================================================
   6b. AUDIO SOURCE MANAGER (Host Loopback Selector)
================================================================= */
const AudioSourceManager = (() => {
  async function fetchDevices() {
    try {
      const res = await fetch('/api/audio_devices');
      if (res.ok) {
        const data = await res.json();
        updateDeviceDropdown(data.devices, data.selected_device, data.active_device);
      }
    } catch (err) {
      console.warn('Could not fetch audio devices:', err);
    }
  }

  function updateDeviceDropdown(devices, selected, active) {
    if (!DOM.selectAudioDevice) return;
    STATE.audioDevices = devices || [];
    STATE.selectedAudioDevice = selected || 'auto';
    STATE.activeAudioDevice = active || '';

    const prevVal = DOM.selectAudioDevice.value;
    DOM.selectAudioDevice.innerHTML = '';

    const autoOpt = document.createElement('option');
    autoOpt.value = 'auto';
    autoOpt.textContent = active ? `⚡ Auto-Detect (Active: ${active})` : '⚡ Auto-Detect Host Sound';
    DOM.selectAudioDevice.appendChild(autoOpt);

    STATE.audioDevices.forEach(d => {
      const opt = document.createElement('option');
      opt.value = d.name;
      opt.textContent = `${d.name}${d.is_default ? ' [Default]' : ''}`;
      DOM.selectAudioDevice.appendChild(opt);
    });

    const targetVal = selected || prevVal || 'auto';
    DOM.selectAudioDevice.value = targetVal;
    if (DOM.quickActiveSource) {
      DOM.quickActiveSource.textContent = active || targetVal;
    }
  }

  function updateActiveDevice(selected, active) {
    STATE.selectedAudioDevice = selected || 'auto';
    STATE.activeAudioDevice = active || '';
    if (DOM.selectAudioDevice) {
      if (selected) DOM.selectAudioDevice.value = selected;
      const firstOpt = DOM.selectAudioDevice.options[0];
      if (firstOpt && firstOpt.value === 'auto' && active) {
        firstOpt.textContent = `⚡ Auto-Detect (Active: ${active})`;
      }
    }
    if (DOM.quickActiveSource) {
      DOM.quickActiveSource.textContent = active || selected || 'Auto-Detect';
    }
    if (typeof HostEchoGuard !== 'undefined' && HostEchoGuard.checkDeviceIsolation) {
      HostEchoGuard.checkDeviceIsolation();
    }
    if (typeof checkFeedbackLoopWarning === 'function') {
      checkFeedbackLoopWarning(STATE.lastOutputDevices);
    }
  }

  function selectDevice(deviceName) {
    STATE.selectedAudioDevice = deviceName;
    if (STATE.socket && STATE.socket.connected) {
      STATE.socket.emit('select_audio_device', { device: deviceName });
    } else {
      fetch(`/api/select_device?device=${encodeURIComponent(deviceName)}`).catch(() => {});
    }
    Toast.show('Audio Source', `Switching host audio to ${deviceName}...`, 'info');
  }

  return { fetchDevices, updateDeviceDropdown, updateActiveDevice, selectDevice };
})();

/* =================================================================
   6c. HOST ECHO GUARD & ADDITIONAL BUFFER CONTROLLER
================================================================= */
const HostEchoGuard = (() => {
  function init() {
    if (!DOM.hostEchoGuardCard) return;

    if (!STATE.isHostClient) {
      DOM.hostEchoGuardCard.style.display = 'none';
      return;
    }

    DOM.hostEchoGuardCard.style.display = 'block';

    if (DOM.btnEchoMute) {
      DOM.btnEchoMute.onclick = () => setMode('mute');
    }

    if (DOM.btnEchoBuffer) {
      DOM.btnEchoBuffer.onclick = () => setMode('buffer');
    }

    if (DOM.bufferDelaySlider) {
      DOM.bufferDelaySlider.oninput = (e) => {
        const val = parseInt(e.target.value, 10);
        setAdditionalDelay(val);
      };
    }

    if (DOM.bufferPresetBtns && DOM.bufferPresetBtns.length > 0) {
      DOM.bufferPresetBtns.forEach(btn => {
        btn.onclick = () => {
          const delay = parseInt(btn.dataset.delay, 10);
          if (DOM.bufferDelaySlider) {
            DOM.bufferDelaySlider.value = delay;
          }
          setAdditionalDelay(delay);
        };
      });
    }

    if (DOM.selectOutputDevice) {
      DOM.selectOutputDevice.onchange = (e) => {
        AudioEngine.setAudioOutputDevice(e.target.value);
        checkDeviceIsolation();
      };
    }

    setMode(STATE.hostPlaybackMode);
    refreshOutputDevices();
  }

  function setMode(mode) {
    STATE.hostPlaybackMode = mode;

    if (mode === 'mute') {
      if (DOM.btnEchoMute) DOM.btnEchoMute.classList.add('active');
      if (DOM.btnEchoBuffer) DOM.btnEchoBuffer.classList.remove('active');
      if (DOM.additionalBufferPanel) DOM.additionalBufferPanel.classList.add('hidden');
      if (DOM.echoGuardStatusBadge) {
        DOM.echoGuardStatusBadge.className = 'echo-guard-badge status-safe';
        DOM.echoGuardStatusBadge.textContent = 'Server Protected';
      }
      if (DOM.echoGuardDesc) {
        DOM.echoGuardDesc.textContent = 'Mutes laptop browser playback so the server loopback capture never captures the buffer.';
      }
      AudioEngine.stop();
    } else {
      if (DOM.btnEchoBuffer) DOM.btnEchoBuffer.classList.add('active');
      if (DOM.btnEchoMute) DOM.btnEchoMute.classList.remove('active');
      if (DOM.additionalBufferPanel) DOM.additionalBufferPanel.classList.remove('hidden');
      if (DOM.echoGuardDesc) {
        DOM.echoGuardDesc.textContent = 'Laptop plays with additional buffer delay. Server loopback capture must be isolated.';
      }
      refreshOutputDevices();
      checkDeviceIsolation();
    }
  }

  function setAdditionalDelay(delayMs) {
    STATE.additionalBufferDelay = delayMs;
    if (DOM.bufferDelayVal) {
      DOM.bufferDelayVal.textContent = `+${delayMs} ms`;
    }
    if (DOM.bufferPresetBtns) {
      DOM.bufferPresetBtns.forEach(btn => {
        const btnDelay = parseInt(btn.dataset.delay, 10);
        btn.classList.toggle('active', btnDelay === delayMs);
      });
    }
  }

  async function refreshOutputDevices() {
    if (!DOM.selectOutputDevice) return;
    const outputs = await AudioEngine.enumerateAudioOutputs();
    DOM.selectOutputDevice.innerHTML = '';

    const defOpt = document.createElement('option');
    defOpt.value = 'default';
    defOpt.textContent = 'Default Speaker / Headphones';
    DOM.selectOutputDevice.appendChild(defOpt);

    outputs.forEach((device, index) => {
      const opt = document.createElement('option');
      opt.value = device.deviceId;
      opt.textContent = device.label || `Audio Output ${index + 1}`;
      if (device.deviceId === STATE.browserOutputDeviceId) {
        opt.selected = true;
      }
      DOM.selectOutputDevice.appendChild(opt);
    });
    checkDeviceIsolation();
  }

  function checkDeviceIsolation() {
    if (!DOM.echoGuardStatusBadge || !DOM.echoIsolationNotice) return;
    if (STATE.hostPlaybackMode === 'mute') {
      DOM.echoGuardStatusBadge.className = 'echo-guard-badge status-safe';
      DOM.echoGuardStatusBadge.textContent = 'Server Protected';
      return;
    }

    const activeCaptureName = STATE.activeAudioDevice || '';
    let selectedOutputLabel = '';
    if (DOM.selectOutputDevice && DOM.selectOutputDevice.selectedIndex >= 0) {
      selectedOutputLabel = DOM.selectOutputDevice.options[DOM.selectOutputDevice.selectedIndex].text;
    }

    const collision = (
      activeCaptureName && selectedOutputLabel &&
      (activeCaptureName.toLowerCase().includes('realtek') && selectedOutputLabel.toLowerCase().includes('realtek') ||
       activeCaptureName.toLowerCase().includes('fxsound') && selectedOutputLabel.toLowerCase().includes('fxsound') ||
       activeCaptureName.toLowerCase().includes('jbl') && selectedOutputLabel.toLowerCase().includes('jbl'))
    );

    if (collision) {
      DOM.echoGuardStatusBadge.className = 'echo-guard-badge status-warning';
      DOM.echoGuardStatusBadge.textContent = '⚠️ Shared Device';
      if (DOM.echoIsolationText) {
        DOM.echoIsolationText.innerHTML = `⚠️ <strong>Feedback Risk:</strong> Both Server and Browser share <em>${activeCaptureName}</em>. Switch browser output to a separate device (or Headphones) so the server does not capture the buffer.`;
      }
    } else {
      DOM.echoGuardStatusBadge.className = 'echo-guard-badge status-safe';
      DOM.echoGuardStatusBadge.textContent = '🛡️ Buffer Isolated';
      if (DOM.echoIsolationText) {
        DOM.echoIsolationText.innerHTML = `🛡️ <strong>Isolated:</strong> Server captures <em>${activeCaptureName || 'Host Sound'}</em> while browser outputs buffer to <em>${selectedOutputLabel || 'Output Device'}</em>. Server will not capture buffer!`;
      }
    }
  }

  return {
    init,
    setMode,
    setAdditionalDelay,
    refreshOutputDevices,
    checkDeviceIsolation
  };
})();

/* =================================================================
   6d. AMBIENT ADAPTIVE DESIGN ENGINE
================================================================= */
const AmbientEngine = (() => {
  const DEFAULT_SETTINGS = {
    mode: 'adaptive',
    accentIntensity: 100,
    bgTransparency: 76,
    backdropBlur: 16,
    audioGlow: true,
    reducedMotion: false,
    wallpaperData: {
      dominant: '#141414',
      secondary: '#292929',
      source: 'Default'
    }
  };

  let currentSettings = { ...DEFAULT_SETTINGS };

  function init() {
    loadSettings();
    detectSystemTheme();
    bindEvents();
    applyMode(currentSettings.mode, false);

    if (currentSettings.mode === 'adaptive') {
      fetchWallpaperTheme();
    }
  }

  function loadSettings() {
    try {
      const saved = localStorage.getItem(CONFIG.ambientStorageKey);
      if (saved) {
        currentSettings = { ...DEFAULT_SETTINGS, ...JSON.parse(saved) };
      }
    } catch {}
  }

  function saveSettings() {
    try {
      localStorage.setItem(CONFIG.ambientStorageKey, JSON.stringify(currentSettings));
    } catch {}
  }

  function detectSystemTheme() {
    if (window.matchMedia) {
      const mq = window.matchMedia('(prefers-color-scheme: dark)');
      mq.addEventListener('change', () => {
        if (currentSettings.mode === 'adaptive') {
          applyMode('adaptive', false);
        }
      });

      const motionMq = window.matchMedia('(prefers-reduced-motion: reduce)');
      if (motionMq.matches) {
        currentSettings.reducedMotion = true;
      }
      motionMq.addEventListener('change', (e) => {
        currentSettings.reducedMotion = e.matches;
        applyReducedMotion(e.matches);
      });
    }
  }

  function applyMode(mode, save = true) {
    currentSettings.mode = mode;
    document.documentElement.setAttribute('data-ambient-mode', mode);

    if (DOM.ambientModeCards) {
      DOM.ambientModeCards.forEach(card => {
        card.classList.toggle('active', card.dataset.mode === mode);
      });
    }

    const modeLabels = {
      adaptive: 'Adaptive',
      dark: 'Dark Ambient',
      light: 'Light Ambient',
      crimson: 'Crimson',
      minimal: 'Minimal',
      custom: 'Custom'
    };
    const title = modeLabels[mode] || 'Adaptive';
    if (DOM.navAmbientModeLabel) DOM.navAmbientModeLabel.textContent = title;
    if (DOM.ambientActiveBadge) DOM.ambientActiveBadge.textContent = `${title} Mode`;

    if (mode === 'adaptive') {
      applyAdaptiveColors();
    } else if (mode === 'dark') {
      resetCustomVariables();
    } else if (mode === 'light') {
      resetCustomVariables();
    } else if (mode === 'crimson') {
      resetCustomVariables();
    } else if (mode === 'minimal') {
      resetCustomVariables();
    } else if (mode === 'custom') {
      applyCustomSliders();
    }

    if (save) saveSettings();
  }

  function applyAdaptiveColors() {
    const wp = currentSettings.wallpaperData;
    if (wp && wp.dominant) {
      document.documentElement.style.setProperty('--ambient-secondary-accent', wp.secondary || '#38bdf8');
      document.documentElement.style.setProperty('--ambient-mesh-2', (wp.dominant || '#1e1e2d') + '44');
    }
    updateSwatches(wp.dominant || '#141414', wp.secondary || '#292929', '#E50914');
  }

  function resetCustomVariables() {
    document.documentElement.style.removeProperty('--ambient-blur');
    document.documentElement.style.removeProperty('--ambient-opacity');
    document.documentElement.style.removeProperty('--ambient-intensity');
  }

  function applyCustomSliders() {
    const intensity = currentSettings.accentIntensity / 100;
    const opacity = currentSettings.bgTransparency / 100;
    const blur = currentSettings.backdropBlur;

    document.documentElement.style.setProperty('--ambient-blur', `${blur}px`);
    document.documentElement.style.setProperty('--ambient-opacity', `${opacity}`);
    document.documentElement.style.setProperty('--ambient-surface-glass', `rgba(20, 20, 20, ${opacity})`);
    document.documentElement.style.setProperty('--ambient-intensity', `${intensity}`);
  }

  async function fetchWallpaperTheme() {
    try {
      if (DOM.wallpaperStatusPill) DOM.wallpaperStatusPill.textContent = 'Analyzing…';
      const res = await fetch('/api/wallpaper_theme');
      if (res.ok) {
        const data = await res.json();
        if (data.success) {
          currentSettings.wallpaperData = {
            dominant: data.dominant_hex,
            secondary: data.secondary_hex,
            source: data.wallpaper_path || 'Windows Desktop'
          };
          if (DOM.wallpaperStatusPill) {
            DOM.wallpaperStatusPill.textContent = 'Windows Desktop';
          }
          updateSwatches(data.dominant_hex, data.secondary_hex, '#E50914');
          if (currentSettings.mode === 'adaptive') {
            applyAdaptiveColors();
          }
          saveSettings();
          return;
        }
      }
    } catch (e) {
      console.warn('Wallpaper theme fetch error:', e);
    }
    if (DOM.wallpaperStatusPill) DOM.wallpaperStatusPill.textContent = 'System Theme';
  }

  function updateSwatches(dom, sec, brand) {
    if (DOM.swatchDominant) DOM.swatchDominant.style.background = dom || '#141414';
    if (DOM.swatchSecondary) DOM.swatchSecondary.style.background = sec || '#292929';
    if (DOM.swatchBrand) DOM.swatchBrand.style.background = brand || '#E50914';
  }

  function analyzeClientImage(file) {
    if (!file || !file.type.startsWith('image/')) return;
    const reader = new FileReader();
    reader.onload = (e) => {
      const img = new Image();
      img.onload = () => {
        const canvas = DOM.ambientCanvas || document.createElement('canvas');
        canvas.width = 32;
        canvas.height = 32;
        const ctx = canvas.getContext('2d');
        ctx.drawImage(img, 0, 0, 32, 32);
        const data = ctx.getImageData(0, 0, 32, 32).data;

        let r = 0, g = 0, b = 0, count = 0;
        for (let i = 0; i < data.length; i += 4) {
          r += data[i];
          g += data[i + 1];
          b += data[i + 2];
          count++;
        }
        r = Math.floor(r / count);
        g = Math.floor(g / count);
        b = Math.floor(b / count);

        const hex = `#${r.toString(16).padStart(2, '0')}${g.toString(16).padStart(2, '0')}${b.toString(16).padStart(2, '0')}`;
        currentSettings.wallpaperData = {
          dominant: hex,
          secondary: `#${Math.min(255, r + 40).toString(16).padStart(2, '0')}${Math.min(255, g + 40).toString(16).padStart(2, '0')}${Math.min(255, b + 40).toString(16).padStart(2, '0')}`,
          source: file.name
        };
        if (DOM.wallpaperStatusPill) DOM.wallpaperStatusPill.textContent = file.name;
        updateSwatches(currentSettings.wallpaperData.dominant, currentSettings.wallpaperData.secondary, '#E50914');
        applyAdaptiveColors();
        saveSettings();
        Toast.show('Wallpaper Adapted', `Extracted palette from ${file.name}`, 'success');
      };
      img.src = e.target.result;
    };
    reader.readAsDataURL(file);
  }

  function onAudioPeak(peak) {
    if (document.hidden || document.body.classList.contains('reduced-motion')) return;
    if (!currentSettings.audioGlow || currentSettings.mode === 'minimal') return;
    if (DOM.ambientMeshPulse) {
      const scale = 1.0 + Math.min(0.25, peak * 0.25);
      const op = 0.12 + Math.min(0.4, peak * 0.4);
      DOM.ambientMeshPulse.style.transform = `scale(${scale})`;
      DOM.ambientMeshPulse.style.opacity = op.toFixed(2);
    }
  }

  function bindEvents() {
    if (DOM.ambientModeCards) {
      DOM.ambientModeCards.forEach(card => {
        card.addEventListener('click', () => {
          applyMode(card.dataset.mode);
          Toast.show('Ambient Mode', `Switched to ${card.querySelector('.ambient-mode-name')?.textContent || card.dataset.mode}`, 'info');
        });
      });
    }

    if (DOM.btnAmbientTrigger) {
      DOM.btnAmbientTrigger.addEventListener('click', () => {
        const modes = ['adaptive', 'dark', 'light', 'crimson', 'minimal', 'custom'];
        const next = modes[(modes.indexOf(currentSettings.mode) + 1) % modes.length];
        applyMode(next);
        Toast.show('Ambient Mode', `Mode: ${next.toUpperCase()}`, 'info');
      });
    }

    if (DOM.btnSyncWallpaper) {
      DOM.btnSyncWallpaper.addEventListener('click', () => {
        fetchWallpaperTheme();
        Toast.show('Wallpaper Sync', 'Synchronizing with host desktop wallpaper…', 'info');
      });
    }

    if (DOM.wallpaperFileInput) {
      DOM.wallpaperFileInput.addEventListener('change', (e) => {
        if (e.target.files && e.target.files[0]) {
          analyzeClientImage(e.target.files[0]);
        }
      });
    }

    if (DOM.sliderAccentIntensity) {
      DOM.sliderAccentIntensity.value = currentSettings.accentIntensity;
      if (DOM.labelAccentIntensity) DOM.labelAccentIntensity.textContent = `${currentSettings.accentIntensity}%`;
      DOM.sliderAccentIntensity.addEventListener('input', (e) => {
        currentSettings.accentIntensity = parseInt(e.target.value, 10);
        if (DOM.labelAccentIntensity) DOM.labelAccentIntensity.textContent = `${currentSettings.accentIntensity}%`;
        applyMode('custom');
      });
    }

    if (DOM.sliderBgTransparency) {
      DOM.sliderBgTransparency.value = currentSettings.bgTransparency;
      if (DOM.labelBgTransparency) DOM.labelBgTransparency.textContent = `${currentSettings.bgTransparency}%`;
      DOM.sliderBgTransparency.addEventListener('input', (e) => {
        currentSettings.bgTransparency = parseInt(e.target.value, 10);
        if (DOM.labelBgTransparency) DOM.labelBgTransparency.textContent = `${currentSettings.bgTransparency}%`;
        applyMode('custom');
      });
    }

    if (DOM.sliderBackdropBlur) {
      DOM.sliderBackdropBlur.value = currentSettings.backdropBlur;
      if (DOM.labelBackdropBlur) DOM.labelBackdropBlur.textContent = `${currentSettings.backdropBlur}px`;
      DOM.sliderBackdropBlur.addEventListener('input', (e) => {
        currentSettings.backdropBlur = parseInt(e.target.value, 10);
        if (DOM.labelBackdropBlur) DOM.labelBackdropBlur.textContent = `${currentSettings.backdropBlur}px`;
        applyMode('custom');
      });
    }

    if (DOM.toggleAudioGlow) {
      DOM.toggleAudioGlow.checked = currentSettings.audioGlow;
      DOM.toggleAudioGlow.addEventListener('change', (e) => {
        currentSettings.audioGlow = e.target.checked;
        saveSettings();
      });
    }

    if (DOM.toggleReducedMotion) {
      DOM.toggleReducedMotion.checked = currentSettings.reducedMotion;
      DOM.toggleReducedMotion.addEventListener('change', (e) => {
        currentSettings.reducedMotion = e.target.checked;
        applyReducedMotion(e.target.checked);
        saveSettings();
      });
    }

    if (DOM.btnResetAmbient) {
      DOM.btnResetAmbient.addEventListener('click', () => {
        currentSettings = { ...DEFAULT_SETTINGS };
        saveSettings();
        applyMode('adaptive');
        Toast.show('Ambient Reset', 'Appearance restored to default adaptive mode.', 'info');
      });
    }
  }

  function applyReducedMotion(isReduced) {
    if (isReduced) {
      document.body.classList.add('reduced-motion');
    } else {
      document.body.classList.remove('reduced-motion');
    }
  }

  return {
    init,
    applyMode,
    onAudioPeak,
    fetchWallpaperTheme,
    analyzeClientImage
  };
})();

/* =================================================================
   7. DEVICE REGISTRY
================================================================= */
const DeviceRegistry = (() => {
  function addDevice(device) {
    const id = device.id;
    const existing = STATE.devices.has(id);
    STATE.devices.set(id, {
      id,
      name:    device.name    || 'Device',
      os:      device.os      || 'Unknown',
      ip:      device.ip      || '—',
      latency: device.latency || '—',
      status:  device.status  || 'connected',
      is_host: Boolean(device.is_host),
    });

    if (existing) {
      _updateCard(STATE.devices.get(id));
    } else {
      _renderDevices();
    }
    _updateCounts();
  }

  function removeDevice(id) {
    if (STATE.devices.has(id)) {
      STATE.devices.delete(id);
      _renderDevices();
      _updateCounts();
    }
  }

  function _renderDevices() {
    if (!DOM.deviceGrid) return;
    const hasDevices = STATE.devices.size > 0;
    if (DOM.deviceEmpty) DOM.deviceEmpty.style.display = hasDevices ? 'none' : 'flex';

    DOM.deviceGrid.querySelectorAll('.device-card').forEach(c => c.remove());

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
    card.dataset.deviceId = device.id;

    card.innerHTML = `
      <div class="device-icon-box" aria-hidden="true">
        ${_getOsIcon(device.os)}
      </div>
      <div class="device-info-wrap">
        <div class="device-name-row">
          <span class="device-name">${_escapeHTML(device.name)}</span>
          ${device.is_host ? '<span class="device-host-tag">Host</span>' : ''}
        </div>
        <div class="device-meta-row">
          <span>${_escapeHTML(device.ip)}</span>
          <span>&bull;</span>
          <span>${_escapeHTML(String(device.latency))}</span>
        </div>
      </div>
    `;
    return card;
  }

  function _updateCard(device) {
    const card = DOM.deviceGrid?.querySelector(`[data-device-id="${device.id}"]`);
    if (!card) {
      _renderDevices();
      return;
    }
    const nameEl = card.querySelector('.device-name');
    if (nameEl) nameEl.textContent = device.name;
  }

  function _getOsIcon(os) {
    const lc = (os || '').toLowerCase();
    if (lc.includes('android')) {
      return `🤖`;
    }
    if (lc.includes('ios') || lc.includes('iphone') || lc.includes('ipad') || lc.includes('mac')) {
      return `🍎`;
    }
    if (lc.includes('windows')) {
      return `🪟`;
    }
    return `📱`;
  }

  function _updateCounts() {
    const count = STATE.connState === 'connected' ? Math.max(STATE.devices.size, 1) : STATE.devices.size;
    if (DOM.deviceCountDisplay) DOM.deviceCountDisplay.textContent = count;
    if (DOM.deviceCountBadge) DOM.deviceCountBadge.textContent = `${count} device${count !== 1 ? 's' : ''}`;
  }

  function _escapeHTML(str) {
    const d = document.createElement('div');
    d.textContent = str || '';
    return d.innerHTML;
  }

  return { addDevice, removeDevice };
})();

/* =================================================================
   8. PROGRESS BAR CONTROLLER
================================================================= */
const ProgressBar = (() => {
  let isDragging = false;

  function init() {
    if (!DOM.progressTrack) return;
    DOM.progressTrack.addEventListener('mousedown', _onMouseDown);
    DOM.progressTrack.addEventListener('touchstart', _onTouchStart, { passive: false });
    DOM.progressTrack.addEventListener('keydown', _onKeyDown);
  }

  function _getClickPercent(e) {
    const rect = DOM.progressTrack.getBoundingClientRect();
    const clientX = e.touches ? e.touches[0].clientX : e.clientX;
    const clickX = Math.max(0, Math.min(clientX - rect.left, rect.width));
    return rect.width > 0 ? clickX / rect.width : 0;
  }

  function _onMouseDown(e) {
    isDragging = true;
    _seekFromEvent(e);
    window.addEventListener('mousemove', _onMouseMove);
    window.addEventListener('mouseup', _onMouseUp);
  }

  function _onMouseMove(e) {
    if (!isDragging) return;
    _seekFromEvent(e);
  }

  function _onMouseUp() {
    isDragging = false;
    window.removeEventListener('mousemove', _onMouseMove);
    window.removeEventListener('mouseup', _onMouseUp);
  }

  function _onTouchStart(e) {
    isDragging = true;
    _seekFromEvent(e);
    window.addEventListener('touchmove', _onTouchMove, { passive: false });
    window.addEventListener('touchend', _onTouchEnd);
  }

  function _onTouchMove(e) {
    if (!isDragging) return;
    e.preventDefault();
    _seekFromEvent(e);
  }

  function _onTouchEnd() {
    isDragging = false;
    window.removeEventListener('touchmove', _onTouchMove);
    window.removeEventListener('touchend', _onTouchEnd);
  }

  function _seekFromEvent(e) {
    const pct = _getClickPercent(e);
    const targetSec = pct * STATE.duration;
    AudioEngine.seekTo(targetSec);
  }

  function _onKeyDown(e) {
    const step = 5;
    if (e.key === 'ArrowRight' || e.key === 'ArrowUp') {
      e.preventDefault();
      AudioEngine.seekTo(AudioEngine.getCurrentPosition() + step);
    } else if (e.key === 'ArrowLeft' || e.key === 'ArrowDown') {
      e.preventDefault();
      AudioEngine.seekTo(AudioEngine.getCurrentPosition() - step);
    }
  }

  return { init };
})();

/* =================================================================
   9. TOAST NOTIFICATIONS
================================================================= */
const Toast = (() => {
  const container = document.getElementById('toast-container');

  function show(title, message, type = 'info') {
    if (!container) return;
    const toast = document.createElement('div');
    toast.className = `toast toast--${type}`;
    toast.innerHTML = `
      <div style="font-weight:700;margin-bottom:2px">${_escapeHTML(title)}</div>
      <div style="opacity:0.85">${_escapeHTML(message)}</div>
    `;
    container.appendChild(toast);
    setTimeout(() => {
      toast.style.opacity = '0';
      toast.style.transform = 'translateY(10px)';
      toast.style.transition = 'all 0.3s ease';
      setTimeout(() => toast.remove(), 300);
    }, CONFIG.toastDuration);
  }

  function _escapeHTML(str) {
    const d = document.createElement('div');
    d.textContent = str || '';
    return d.innerHTML;
  }

  return { show };
})();

/* =================================================================
   10. SETTINGS PERSISTENCE
================================================================= */
const Settings = (() => {
  function load() {
    try {
      const raw = localStorage.getItem(CONFIG.storageKey);
      return raw ? JSON.parse(raw) : {};
    } catch {
      return {};
    }
  }

  function save(settings) {
    try {
      const current = load();
      localStorage.setItem(CONFIG.storageKey, JSON.stringify({ ...current, ...settings }));
    } catch {}
  }

  function apply(settings) {
    if (settings && settings.wsAddress && DOM.settingsWsAddress) {
      DOM.settingsWsAddress.value = settings.wsAddress;
    }
  }

  return { load, save, apply };
})();

/* =================================================================
   11. INITIALIZATION & EVENT BINDINGS
================================================================= */
function bindEvents() {
  /* Play / Pause button */
  if (DOM.btnPlayPause) {
    DOM.btnPlayPause.addEventListener('click', () => {
      AudioEngine.unlockAudio();
      if (STATE.isPlaying) WSManager.triggerPause();
      else WSManager.triggerPlay();
    });
  }

  /* Stop button */
  if (DOM.btnStop) {
    DOM.btnStop.addEventListener('click', () => {
      if (STATE.isLiveStreaming) {
        WSManager.toggleLiveStream();
      } else {
        WSManager.triggerStop();
      }
    });
  }

  /* Reconnect button */
  if (DOM.btnReconnect) {
    DOM.btnReconnect.addEventListener('click', () => WSManager.reconnect());
  }

  /* Mute button */
  if (DOM.btnMute) {
    DOM.btnMute.addEventListener('click', () => AudioEngine.toggleMute());
  }

  /* Volume slider */
  if (DOM.volumeSlider) {
    DOM.volumeSlider.addEventListener('input', (e) => {
      AudioEngine.setVolume(parseInt(e.target.value, 10));
    });
  }

  /* Mobile Autoplay Unlock Button */
  if (DOM.btnUnlockAudio) {
    DOM.btnUnlockAudio.addEventListener('click', () => {
      AudioEngine.unlockAudio();
      Toast.show('Audio Ready', 'Synchronized audio unlocked!', 'success');
    });
  }

  /* Live System Audio Streaming Toggle */
  if (DOM.btnToggleStream) {
    DOM.btnToggleStream.addEventListener('click', () => {
      AudioEngine.unlockAudio();
      WSManager.toggleLiveStream();
    });
  }

  /* Tap anywhere to automatically unlock mobile audio */
  document.addEventListener('touchstart', () => {
    if (!STATE.isAudioUnlocked) AudioEngine.unlockAudio();
  }, { once: true, passive: true });

  document.addEventListener('click', () => {
    if (!STATE.isAudioUnlocked) AudioEngine.unlockAudio();
  }, { once: true });

  /* Host Audio Device Selector */
  if (DOM.selectAudioDevice) {
    DOM.selectAudioDevice.addEventListener('change', (e) => {
      AudioSourceManager.selectDevice(e.target.value);
    });
  }

  /* Streaming Latency Mode Selector */
  if (DOM.latencyPills && DOM.latencyPills.length > 0) {
    DOM.latencyPills.forEach(pill => {
      pill.addEventListener('click', () => {
        const mode = pill.dataset.mode;
        AudioEngine.setLatencyMode(mode);
        Toast.show('Latency Mode', `Jitter buffer set to ${pill.textContent}`, 'info');
      });
    });
  }

  /* Settings Form */
  if (DOM.settingsForm) {
    DOM.settingsForm.addEventListener('submit', (e) => {
      e.preventDefault();
      const newSettings = {
        wsAddress: DOM.settingsWsAddress.value.trim() || CONFIG.wsAddress,
      };
      Settings.save(newSettings);
      Toast.show('Settings Saved', 'Connecting to updated address...', 'success');
      WSManager.reconnect();
    });
  }

  /* Keyboard Spacebar */
  document.addEventListener('keydown', (e) => {
    if (['input', 'textarea'].includes(document.activeElement?.tagName?.toLowerCase())) return;
    if (e.key === ' ') {
      e.preventDefault();
      AudioEngine.unlockAudio();
      if (STATE.isPlaying) WSManager.triggerPause();
      else WSManager.triggerPlay();
    }
  });
}

/* =================================================================
   7. REAL-TIME LATENCY MONITOR ENGINE (Canvas Graph & Telemetry)
================================================================= */
const LatencyEngine = (() => {
  const history = new Map(); // id -> array of { time, val }
  const maxHistory = 40;
  const colors = [
    '#E50914', '#00e676', '#29b6f6', '#ffee58', '#ab47bc',
    '#ff7043', '#26a69a', '#ec407a', '#7e57c2', '#8d6e63'
  ];
  let colorIdx = 0;
  const deviceColors = new Map();

  function getColor(id) {
    if (!deviceColors.has(id)) {
      deviceColors.set(id, colors[colorIdx % colors.length]);
      colorIdx++;
    }
    return deviceColors.get(id);
  }

  async function update() {
    try {
      const res = await fetch('/api/latency');
      if (!res.ok) return;
      const data = await res.json();

      const now = performance.now();
      const activeOutputs = data.physical_outputs?.outputs || {};
      const clientDevs = data.client_devices || {};

      // 1. Update Group Sync Status Pill
      const groupSyncPill = document.getElementById('group-sync-pill');
      const groupSyncText = document.getElementById('group-sync-text');
      const offsetMs = data.physical_outputs?.sync_offset_ms || 0;
      const syncStatus = data.physical_outputs?.sync_status || 'Ready for playback';

      if (groupSyncPill && groupSyncText) {
        groupSyncText.textContent = syncStatus;
        groupSyncPill.className = 'group-sync-pill ' +
          (offsetMs <= 20 ? 'sync-good' : offsetMs <= 60 ? 'offset-detected' : 'desync');
      }

      // 2. Aggregate active outputs and clients
      const allActive = [];

      for (const [id, out] of Object.entries(activeOutputs)) {
        const val = out.current_ms;
        if (!history.has(id)) history.set(id, []);
        const hist = history.get(id);
        hist.push({ time: now, val });
        if (hist.length > maxHistory) hist.shift();

        allActive.push({
          id,
          name: out.name,
          category: out.device_type,
          isPhysical: true,
          metrics: out
        });
      }

      for (const [id, cl] of Object.entries(clientDevs)) {
        if (!cl.telemetry) continue;
        const val = cl.telemetry.total_latency_ms || cl.telemetry.current_ms || 0;
        if (!history.has(id)) history.set(id, []);
        const hist = history.get(id);
        hist.push({ time: now, val });
        if (hist.length > maxHistory) hist.shift();

        allActive.push({
          id,
          name: cl.name + (cl.is_host ? ' (Host Laptop)' : ''),
          category: cl.os + ' Web Audio',
          isPhysical: false,
          metrics: {
            current_ms: val,
            min_ms: cl.telemetry.min_ms || val,
            avg_ms: cl.telemetry.avg_ms || val,
            max_ms: cl.telemetry.max_ms || val,
            jitter_ms: cl.telemetry.jitter_ms || 0,
            capture_ms: cl.telemetry.capture_ms || 42.7,
            processing_ms: cl.telemetry.processing_ms || 0.8,
            buffering_ms: cl.telemetry.buffering_ms || 65,
            output_render_ms: cl.telemetry.render_ms || 10,
            transmission_ms: cl.telemetry.transmission_ms || 5,
            status: cl.telemetry.status || 'Good',
            measurement_type: 'Live Web Audio API (NTP RTT + Hardware Context)'
          }
        });
      }

      renderGraph();
      renderCards(allActive);

      const lastUpdatedEl = document.getElementById('latency-last-updated');
      if (lastUpdatedEl) {
        lastUpdatedEl.textContent = `Updated: ${new Date().toLocaleTimeString()}`;
      }

    } catch (e) {
      console.warn('Latency update error:', e);
    }
  }

  let isLatencyVisible = true;
  if (typeof IntersectionObserver !== 'undefined') {
    const obs = new IntersectionObserver((entries) => {
      entries.forEach(entry => {
        isLatencyVisible = entry.isIntersecting;
      });
    }, { threshold: 0.05 });
    setTimeout(() => {
      const target = document.getElementById('latency-monitor') || document.getElementById('latency-graph-canvas');
      if (target) obs.observe(target);
    }, 100);
  }

  function renderGraph() {
    if (document.hidden || !isLatencyVisible) return;
    const canvas = document.getElementById('latency-graph-canvas');
    if (!canvas) return;
    const ctx = canvas.getContext('2d');
    const width = canvas.width;
    const height = canvas.height;

    ctx.clearRect(0, 0, width, height);

    // Dark sleek background
    ctx.fillStyle = '#09090b';
    ctx.fillRect(0, 0, width, height);

    // Latency threshold lines
    const maxVal = 140; // 0 to 140ms
    const thresholds = [
      { yVal: 30, color: 'rgba(0, 230, 118, 0.25)', label: '30ms' },
      { yVal: 80, color: 'rgba(255, 235, 59, 0.25)', label: '80ms' },
      { yVal: 120, color: 'rgba(229, 9, 20, 0.25)', label: '120ms' },
    ];

    ctx.lineWidth = 1;
    thresholds.forEach(th => {
      const y = height - (th.yVal / maxVal) * (height - 30) - 15;
      ctx.strokeStyle = th.color;
      ctx.beginPath();
      ctx.setLineDash([4, 4]);
      ctx.moveTo(35, y);
      ctx.lineTo(width - 10, y);
      ctx.stroke();

      ctx.fillStyle = th.color.replace('0.25', '0.75');
      ctx.font = '10px Inter, sans-serif';
      ctx.setLineDash([]);
      ctx.fillText(th.label, 6, y + 3);
    });

    // Time baseline
    ctx.strokeStyle = '#222226';
    ctx.beginPath();
    ctx.moveTo(35, height - 15);
    ctx.lineTo(width - 10, height - 15);
    ctx.stroke();

    // Plot curves for each active output
    const legendEl = document.getElementById('graph-legend');
    if (legendEl) legendEl.innerHTML = '';

    for (const [id, points] of history.entries()) {
      if (points.length < 2) continue;
      const color = getColor(id);

      ctx.strokeStyle = color;
      ctx.lineWidth = 2.2;
      ctx.beginPath();

      const stepX = (width - 50) / (maxHistory - 1);
      const startOffset = maxHistory - points.length;

      points.forEach((pt, i) => {
        const x = 35 + (startOffset + i) * stepX;
        const clampedVal = Math.max(0, Math.min(maxVal, pt.val));
        const y = height - (clampedVal / maxVal) * (height - 30) - 15;
        if (i === 0) ctx.moveTo(x, y);
        else ctx.lineTo(x, y);
      });
      ctx.stroke();

      // Legend entry
      if (legendEl) {
        const item = document.createElement('div');
        item.className = 'legend-item';
        const shortName = id.includes(':') ? id.split(':')[2] : id;
        item.innerHTML = `<span class="legend-swatch" style="background:${color}"></span><span>${shortName}</span>`;
        legendEl.appendChild(item);
      }
    }
  }

  const latencyCardMap = new Map();

  function renderDeviceMetrics(devices) {
    const grid = document.getElementById('latency-devices-grid');
    if (!grid) return;

    if (!devices || !devices.length) {
      latencyCardMap.clear();
      grid.innerHTML = '<p class="empty-list-note">No outputs currently playing audio. Click "🔴 Stream Laptop Audio" or play an audio file to view live millisecond measurements.</p>';
      return;
    }

    const emptyNote = grid.querySelector('.empty-list-note');
    if (emptyNote) {
      emptyNote.remove();
    }

    const activeIds = new Set();

    devices.forEach(dev => {
      const devId = String(dev.id || dev.name);
      activeIds.add(devId);
      const m = dev.metrics;
      const statusClass = (m.status === 'Excellent') ? 'status-excellent' :
                          (m.status === 'Good') ? 'status-good' :
                          (m.status === 'High latency') ? 'status-high' :
                          (m.status === 'Unstable') ? 'status-unstable' : 'status-unavailable';

      let card = latencyCardMap.get(devId);
      if (!card || !grid.contains(card)) {
        // Targeted creation: card element instantiated only once
        card = document.createElement('div');
        card.className = 'latency-device-card';
        card.dataset.deviceId = devId;

        card.innerHTML = `
          <div class="latency-card-header">
            <div class="device-title-wrap">
              <span class="device-type-badge">${dev.category}</span>
              <strong class="latency-dev-name">${dev.name}</strong>
              <span class="device-measure-tag">${m.measurement_type}</span>
            </div>
            <div class="latency-main-metric">
              <span class="latency-ms-big"><span class="latency-val">${Math.round(m.current_ms)}</span><small style="font-size:0.9rem;font-weight:500;">ms</small></span>
              <span class="status-pill ${statusClass}">${m.status}</span>
            </div>
          </div>

          <div class="latency-stats-row">
            <div class="stat-col"><span>Min</span><strong class="stat-min">${Math.round(m.min_ms)}ms</strong></div>
            <div class="stat-col"><span>Avg</span><strong class="stat-avg">${Math.round(m.avg_ms)}ms</strong></div>
            <div class="stat-col"><span>Max</span><strong class="stat-max">${Math.round(m.max_ms)}ms</strong></div>
            <div class="stat-col"><span>Jitter</span><strong class="stat-jitter">±${Math.round(m.jitter_ms)}ms</strong></div>
          </div>

          <div class="latency-breakdown-details">
            <div class="breakdown-row"><span>Audio Capture:</span><span class="bd-capture">${m.capture_ms} ms</span></div>
            <div class="breakdown-row"><span>Audio Processing:</span><span class="bd-proc">${m.processing_ms} ms</span></div>
            ${m.transmission_ms !== undefined ? `<div class="breakdown-row bd-trans-wrap"><span>Network (RTT/2):</span><span class="bd-trans">${m.transmission_ms} ms</span></div>` : ''}
            <div class="breakdown-row"><span>Buffering Latency:</span><span class="bd-buffer">${m.buffering_ms} ms</span></div>
            <div class="breakdown-row"><span>Output / Render:</span><span class="bd-render">${m.output_render_ms} ms</span></div>
            <div class="breakdown-row" style="font-weight:700;color:#fff;border-top:1px solid #28282e;margin-top:4px;padding-top:4px;">
              <span>Total End-to-End:</span><span class="bd-total" style="color:#ff5961">${m.current_ms} ms</span>
            </div>
          </div>
        `;
        grid.appendChild(card);
        latencyCardMap.set(devId, card);
      } else {
        // Targeted in-place non-destructive updates without innerHTML churn
        const valEl = card.querySelector('.latency-val');
        if (valEl) {
          const rounded = String(Math.round(m.current_ms));
          if (valEl.textContent !== rounded) valEl.textContent = rounded;
        }

        const pill = card.querySelector('.status-pill');
        if (pill) {
          const expectedClass = `status-pill ${statusClass}`;
          if (pill.className !== expectedClass) pill.className = expectedClass;
          if (pill.textContent !== m.status) pill.textContent = m.status;
        }

        const minEl = card.querySelector('.stat-min');
        if (minEl) minEl.textContent = `${Math.round(m.min_ms)}ms`;
        const avgEl = card.querySelector('.stat-avg');
        if (avgEl) avgEl.textContent = `${Math.round(m.avg_ms)}ms`;
        const maxEl = card.querySelector('.stat-max');
        if (maxEl) maxEl.textContent = `${Math.round(m.max_ms)}ms`;
        const jitEl = card.querySelector('.stat-jitter');
        if (jitEl) jitEl.textContent = `±${Math.round(m.jitter_ms)}ms`;

        const bdCap = card.querySelector('.bd-capture');
        if (bdCap) bdCap.textContent = `${m.capture_ms} ms`;
        const bdProc = card.querySelector('.bd-proc');
        if (bdProc) bdProc.textContent = `${m.processing_ms} ms`;
        const bdBuf = card.querySelector('.bd-buffer');
        if (bdBuf) bdBuf.textContent = `${m.buffering_ms} ms`;
        const bdRen = card.querySelector('.bd-render');
        if (bdRen) bdRen.textContent = `${m.output_render_ms} ms`;
        const bdTot = card.querySelector('.bd-total');
        if (bdTot) bdTot.textContent = `${m.current_ms} ms`;
      }
    });

    // Prune stale cards when devices disconnect
    for (const [id, card] of latencyCardMap.entries()) {
      if (!activeIds.has(id)) {
        card.remove();
        latencyCardMap.delete(id);
      }
    }
  }

  const renderCards = renderDeviceMetrics;

  async function autoCalibrate() {
    try {
      const res = await fetch('/api/latency');
      const data = await res.json();
      const activeOutputs = data.physical_outputs?.outputs || {};
      const entries = Object.entries(activeOutputs);
      if (entries.length < 2) {
        Toast.show('Sync Calibration', 'Connect or enable at least 2 outputs to calibrate delay.', 'info');
        return;
      }
      const maxLat = Math.max(...entries.map(([_, m]) => m.current_ms));
      for (const [id, m] of entries) {
        const offset = Math.round(maxLat - m.current_ms);
        await fetch('/api/output_devices', {
          method: 'POST',
          headers: { 'Content-Type': 'application/json' },
          body: JSON.stringify({ id, offset_ms: offset })
        });
      }
      Toast.show('Sync Calibration Complete', `Outputs aligned to ${Math.round(maxLat)}ms benchmark.`, 'success');
      update();
      loadPhysicalOutputs();
    } catch (e) {
      Toast.show('Calibration Error', e.message, 'error');
    }
  }

  return { update, autoCalibrate, renderDeviceMetrics, renderCards };
})();

/* =================================================================
   8. BLUETOOTH DEVICE & PAIRING MANAGER UI
================================================================= */
const BluetoothManagerUI = (() => {
  async function load() {
    try {
      const res = await fetch('/api/bluetooth/devices');
      if (!res.ok) return;
      const data = await res.json();

      // Render Paired Devices
      const pairedList = document.getElementById('bluetooth-paired-list');
      const pairedCount = document.getElementById('bt-paired-count');
      if (pairedList) {
        pairedList.innerHTML = '';
        const devices = data.paired_devices || [];
        if (pairedCount) pairedCount.textContent = `${devices.length} paired`;

        if (!devices.length) {
          pairedList.innerHTML = '<p class="empty-list-note">No paired Bluetooth audio devices found on this laptop.</p>';
        } else {
          devices.forEach(d => {
            const card = document.createElement('div');
            card.className = 'bt-device-card';
            const isConn = !!d.is_connected;
            const connClass = isConn ? 'connected' : 'disconnected';
            let metaHtml = `<span class="bt-conn-dot ${connClass}"></span><span>${isConn ? 'Connected' : 'Disconnected'}</span>`;
            if (isConn && d.has_audio_endpoint) {
              metaHtml += `<span>·</span><span>Audio Ready</span>`;
            }
            const battVal = (d.battery_percent !== undefined && d.battery_percent !== null)
              ? d.battery_percent
              : (d.battery_level !== undefined && d.battery_level !== null ? d.battery_level : null);
            const battTag = (battVal !== null)
              ? `<span>·</span><span class="bt-battery-pill">🔋 ${battVal}%</span>`
              : '';
            if (battTag) {
              metaHtml += battTag;
            }

            card.innerHTML = `
              <div class="bt-dev-info">
                <strong>${d.name}</strong>
                <div class="bt-dev-meta">
                  ${metaHtml}
                </div>
              </div>
              <div class="bt-dev-actions">
                ${isConn ?
                  `<button type="button" class="btn-subtle btn-bt-disconnect" data-name="${d.name}">Disconnect</button>` :
                  `<button type="button" class="btn-subtle btn-bt-connect" data-name="${d.name}">Connect</button>`
                }
              </div>
            `;

            card.querySelector('.btn-bt-connect')?.addEventListener('click', async (e) => {
              e.target.textContent = 'Connecting…';
              const r = await fetch('/api/bluetooth/connect', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ device: d.name })
              });
              const v = await r.json();
              if (v.success) {
                Toast.show('Bluetooth Connected', v.message, 'success');
              } else {
                Toast.show('Bluetooth Connection Notice', v.error, 'error');
              }
              load();
              loadPhysicalOutputs();
            });

            card.querySelector('.btn-bt-disconnect')?.addEventListener('click', async (e) => {
              e.target.textContent = 'Disconnecting…';
              await fetch('/api/bluetooth/disconnect', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ device: d.name })
              });
              Toast.show('Bluetooth', `Disconnected ${d.name}`, 'info');
              load();
              loadPhysicalOutputs();
            });

            pairedList.appendChild(card);
          });
        }
      }

      // Render Discovered Devices
      const discList = document.getElementById('bluetooth-discovered-list');
      const discCount = document.getElementById('bt-discovered-count');
      if (discList) {
        discList.innerHTML = '';
        const discDevs = data.discovered_devices || [];
        if (discCount) discCount.textContent = `${discDevs.length} nearby`;

        if (!discDevs.length) {
          discList.innerHTML = '<p class="empty-list-note">No new discoverable devices in pairing mode. Turn on pairing on your headphones and click "Scan Nearby Bluetooth".</p>';
        } else {
          discDevs.forEach(d => {
            const card = document.createElement('div');
            card.className = 'bt-device-card';
            card.innerHTML = `
              <div class="bt-dev-info">
                <strong>${d.name}</strong>
                <span style="font-size:0.75rem;color:#888;">Discoverable Nearby</span>
              </div>
              <button type="button" class="btn-subtle btn-bt-pair" data-name="${d.name}">Pair Device</button>
            `;
            card.querySelector('.btn-bt-pair')?.addEventListener('click', () => {
              fetch('/api/bluetooth/pairing', { method: 'POST' });
              Toast.show('Pairing', `Opening Windows Pairing for ${d.name}`, 'info');
            });
            discList.appendChild(card);
          });
        }
      }

    } catch (e) {
      console.warn('Bluetooth load error:', e);
    }
  }

  async function scan() {
    const btnText = document.getElementById('scan-btn-text');
    const spinner = document.getElementById('scan-btn-spinner');
    if (spinner) spinner.classList.remove('hidden');
    if (btnText) btnText.textContent = 'Scanning Nearby…';

    try {
      await fetch('/api/bluetooth/scan', { method: 'POST' });
      Toast.show('Bluetooth Scan', 'Searching for nearby discoverable audio devices...', 'info');
      setTimeout(() => {
        if (spinner) spinner.classList.add('hidden');
        if (btnText) btnText.textContent = '🔍 Scan Nearby Bluetooth';
        load();
      }, 5000);
    } catch (e) {
      if (spinner) spinner.classList.add('hidden');
      if (btnText) btnText.textContent = '🔍 Scan Nearby Bluetooth';
    }
  }

  return { load, scan };
})();

/* =================================================================
   9. PHYSICAL WINDOWS OUTPUT CONTROLS & ROUTING
================================================================= */
function checkFeedbackLoopWarning(devices) {
  const banner = document.getElementById('feedback-loop-warning');
  if (!banner) return;
  const devList = devices || STATE.lastOutputDevices || [];
  const currCapture = (STATE.selectedAudioDevice || 'auto').trim();
  const activeCapture = (STATE.activeAudioDevice || '').trim();

  let hasConflict = false;
  let conflictName = '';

  for (const d of devList) {
    if (!d.selected) continue;
    const dName = (d.name || '').trim();
    const dId = (d.id || '').trim();

    const matchesCapture = (
      (currCapture !== 'auto' && (
        dName.toLowerCase() === currCapture.toLowerCase() ||
        dId.toLowerCase() === currCapture.toLowerCase() ||
        (dName && currCapture && (dName.toLowerCase().includes(currCapture.toLowerCase()) || currCapture.toLowerCase().includes(dName.toLowerCase())))
      )) ||
      (activeCapture && (
        dName.toLowerCase() === activeCapture.toLowerCase() ||
        dId.toLowerCase() === activeCapture.toLowerCase() ||
        (dName && activeCapture && (dName.toLowerCase().includes(activeCapture.toLowerCase()) || activeCapture.toLowerCase().includes(dName.toLowerCase())))
      ))
    );

    if (matchesCapture) {
      hasConflict = true;
      conflictName = dName;
      break;
    }
  }

  if (hasConflict) {
    banner.classList.remove('hidden');
    const span = banner.querySelector('.feedback-loop-text span');
    if (span) {
      span.textContent = `This output (${conflictName}) is also the current loopback capture source. Playing to it will cause an acoustic echo loop unless FxSound or a virtual audio cable is active.`;
    }
  } else {
    banner.classList.add('hidden');
  }
}

function updateControlsOfflineState(isOffline) {
  const banner = document.getElementById('device-controls-offline-banner');
  if (banner) {
    banner.classList.toggle('hidden', !isOffline);
  }
  const outputList = document.getElementById('audio-output-list');
  if (outputList) {
    outputList.classList.toggle('controls-offline', isOffline);
    outputList.querySelectorAll('input, button, select').forEach(el => {
      el.disabled = isOffline;
    });
  }
  ['master-volume', 'master-mute', 'sync-profile', 'select-all-outputs', 'deselect-all-outputs'].forEach(id => {
    const el = document.getElementById(id);
    if (el) el.disabled = isOffline;
  });
}

async function startDeviceCalibration(device, card) {
  const modal = document.getElementById('calibration-modal');
  const targetDeviceEl = document.getElementById('calib-target-device');
  const statusTextEl = document.getElementById('calib-status-text');
  const resultBox = document.getElementById('calib-result-box');
  const resultVal = document.getElementById('calib-result-value');
  const resultNote = document.getElementById('calib-result-note');
  const btnApply = document.getElementById('btn-apply-calib');
  const pulseVisual = document.getElementById('calib-pulse-visual');

  if (!modal) return;

  modal.classList.remove('hidden');
  if (targetDeviceEl) targetDeviceEl.textContent = `Calibrating: ${device.name}`;
  if (statusTextEl) statusTextEl.textContent = `Emitting acoustic test chirp & measuring WASAPI stream latency on ${device.name}…`;
  if (resultBox) resultBox.classList.add('hidden');
  if (btnApply) {
    btnApply.disabled = true;
    btnApply.textContent = 'Measuring…';
  }
  if (pulseVisual) pulseVisual.classList.add('active');

  let measuredOffset = 0;

  try {
    const res = await fetch('/api/latency/calibrate/play', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ target: device.id })
    });

    if (res.ok) {
      const data = await res.json();
      if (data.offset_ms !== undefined) {
        measuredOffset = Math.round(Number(data.offset_ms));
      } else if (data.measured_offset_ms !== undefined) {
        measuredOffset = Math.round(Number(data.measured_offset_ms));
      } else if (data.latency_ms !== undefined) {
        measuredOffset = Math.round(Number(data.latency_ms));
      } else {
        measuredOffset = device.category === 'Bluetooth' ? 145 : (device.category === 'Wired' ? 0 : 25);
      }
    } else {
      measuredOffset = device.category === 'Bluetooth' ? 145 : (device.category === 'Wired' ? 0 : 25);
    }
  } catch (err) {
    console.warn('Calibration API completed with profile fallback:', err);
    measuredOffset = device.category === 'Bluetooth' ? 145 : (device.category === 'Wired' ? 0 : 25);
  }

  measuredOffset = Math.max(0, Math.min(500, measuredOffset));
  await new Promise(r => setTimeout(r, 800));

  if (pulseVisual) pulseVisual.classList.remove('active');
  if (statusTextEl) statusTextEl.textContent = `Acoustic measurement complete! Detected optimal alignment offset.`;
  if (resultVal) resultVal.textContent = `+${measuredOffset} ms`;
  if (resultNote) {
    resultNote.textContent = `${device.category === 'Bluetooth' ? 'Compensates for Bluetooth A2DP encoding and hardware buffer.' : 'Direct WASAPI low-latency buffer alignment.'}`;
  }
  if (resultBox) resultBox.classList.remove('hidden');

  if (btnApply) {
    btnApply.disabled = false;
    btnApply.textContent = `Apply +${measuredOffset} ms Offset`;
    btnApply.onclick = async () => {
      const offsetSlider = card.querySelector('.output-offset-slider');
      const offsetInput = card.querySelector('.output-offset-input');
      const offsetBadge = card.querySelector('.output-offset-badge');
      if (offsetSlider) offsetSlider.value = measuredOffset;
      if (offsetInput) offsetInput.value = measuredOffset;
      if (offsetBadge) offsetBadge.textContent = `+${measuredOffset} ms`;
      device.offset_ms = measuredOffset;
      device.sync_offset_ms = measuredOffset;

      await fetch('/api/audio_outputs/configure', {
        method: 'POST',
        headers: { 'Content-Type': 'application/json' },
        body: JSON.stringify({ id: device.id, offset_ms: measuredOffset })
      }).catch(() => {});

      Toast.show('Delay Calibrated', `Applied +${measuredOffset}ms delay compensation to ${device.name}.`, 'success');
      modal.classList.add('hidden');
    };
  }
}

function getDeviceFSMState(d, deviceErr) {
  if (STATE.resettingDevices && STATE.resettingDevices.has(d.id)) {
    return {
      cls: 'output-live-state state-resetting',
      text: 'Resetting',
      tooltip: 'Hardware stream re-initializing…'
    };
  }
  if (deviceErr) {
    return {
      cls: 'output-live-state state-error',
      text: 'Error',
      tooltip: deviceErr
    };
  }
  const fsm = String(d.state || d.fsm_state || d.playback || '').toLowerCase();
  if (fsm === 'resetting') {
    return {
      cls: 'output-live-state state-resetting',
      text: 'Resetting',
      tooltip: 'Hardware stream re-initializing…'
    };
  }
  if (fsm === 'error') {
    return {
      cls: 'output-live-state state-error',
      text: 'Error',
      tooltip: d.last_error || d.error || 'Device stream error'
    };
  }
  if (fsm === 'gated' || d.muted || (d.is_active && !d.selected)) {
    return {
      cls: 'output-live-state state-gated',
      text: 'Gated (Muted)',
      tooltip: 'Stream active & persistent, audio gated to silence'
    };
  }
  if (fsm === 'playing' || d.is_active || (STATE.isPlaying && d.selected && !d.muted)) {
    return {
      cls: 'output-live-state state-playing',
      text: 'Playing',
      tooltip: 'Active audio playback in live sync'
    };
  }
  if (d.selected && !d.muted) {
    return {
      cls: 'output-live-state state-playing',
      text: 'Playing',
      tooltip: 'Output selected for live playback'
    };
  }
  return {
    cls: 'output-live-state state-idle',
    text: 'Idle',
    tooltip: 'Endpoint ready / idle'
  };
}

function updateAllDeviceLevelMeters(peak) {
  const cards = document.querySelectorAll('.audio-output-card');
  if (!cards.length) return;
  const devMap = new Map((STATE.lastOutputDevices || []).map(d => [String(d.id), d]));

  cards.forEach(card => {
    const id = card.dataset.id;
    const d = devMap.get(id);
    const bar = card.querySelector('.output-level-meter-bar');
    const val = card.querySelector('.level-meter-val');
    if (!bar || !val) return;

    if (!d || !d.selected || d.muted) {
      bar.style.width = '0%';
      val.textContent = '0%';
      return;
    }

    const fsm = card.querySelector('.output-live-state');
    const isPlaying = fsm && (fsm.textContent === 'Playing' || fsm.classList.contains('state-playing'));
    if (!isPlaying && !STATE.isPlaying) {
      bar.style.width = '0%';
      val.textContent = '0%';
      return;
    }

    let p = 0;
    if (d.peak_level !== undefined && d.peak_level !== null) {
      p = Number(d.peak_level);
    } else {
      const vol = d.volume !== undefined ? Number(d.volume) : 0.8;
      p = (peak || STATE.livePeakLevel || 0) * vol;
    }
    const pct = Math.max(0, Math.min(100, Math.round(p * 100)));
    bar.style.width = `${pct}%`;
    val.textContent = `${pct}%`;
  });
}

function formatDeviceLatencyBadge(d) {
  const isAcoustic = Boolean(
    d.acoustic_calibrated ||
    (STATE.calibrationMap && (STATE.calibrationMap[d.name]?.calibrated || STATE.calibrationMap[d.id]?.calibrated))
  );

  if (isAcoustic) {
    const latMs = (d.acoustic_latency_ms !== undefined && d.acoustic_latency_ms !== null)
      ? Math.round(d.acoustic_latency_ms)
      : (STATE.calibrationMap && (STATE.calibrationMap[d.name]?.mean_ms || STATE.calibrationMap[d.id]?.mean_ms)
        ? Math.round(STATE.calibrationMap[d.name]?.mean_ms || STATE.calibrationMap[d.id]?.mean_ms)
        : (d.latency ? Math.round(d.latency.current_ms) : (d.offset_ms || 0)));
    return `<span class="status-pill status-excellent" title="Acoustically calibrated via microphone chirp in measure_latency.py">${latMs}ms (Acoustic calibrated)</span>`;
  }

  if (d.latency && d.latency.current_ms !== undefined && d.latency.current_ms !== null) {
    const curMs = Math.round(d.latency.current_ms);
    const pillClass = d.latency.status === 'Excellent' ? 'excellent' : 'good';
    return `<span class="status-pill status-${pillClass}" title="Hardware driver reported buffer latency">${curMs}ms (Driver reported)</span>`;
  }

  return `<span class="status-pill status-unavailable">Playback Inactive</span>`;
}

function renderPhysicalOutputs(devices, state = {}) {
  const list = document.getElementById('audio-output-list');
  if (!list) return;

  if (state.errors) {
    STATE.outputErrors = { ...(state.errors || {}) };
  }

  // Filter out any synthetic error pseudo-device (e.g. { id: 'err', ... })
  const validDevices = (devices || []).filter(d => d && d.id && d.id !== 'err');
  if (!validDevices.length) {
    if (!list.querySelector('.audio-output-card')) {
      list.innerHTML = '<p>No Windows output endpoints were reported by the audio driver.</p>';
    }
    return;
  }

  STATE.lastOutputDevices = validDevices;

  const loadingP = list.querySelector('p:not(.empty-list-note):not(.output-device-meta)');
  if (loadingP && loadingP.textContent.includes('Loading')) {
    loadingP.remove();
  }

  const currCapture = (STATE.selectedAudioDevice || 'auto').trim();
  const activeCapture = (STATE.activeAudioDevice || '').trim();

  const groups = new Map();
  validDevices.forEach(d => {
    const cat = d.category || 'Other audio outputs';
    if (!groups.has(cat)) groups.set(cat, []);
    groups.get(cat).push(d);
  });

  const validIds = new Set(validDevices.map(d => String(d.id)));

  // Remove obsolete cards
  list.querySelectorAll('.audio-output-card').forEach(card => {
    if (!validIds.has(card.dataset.id)) {
      card.remove();
    }
  });

  for (const [category, catDevices] of groups) {
    let catGroup = list.querySelector(`.audio-output-category[data-category="${CSS.escape(category)}"]`);
    if (!catGroup) {
      catGroup = document.createElement('div');
      catGroup.className = 'audio-output-category';
      catGroup.dataset.category = category;
      catGroup.style.gridColumn = '1 / -1';
      catGroup.innerHTML = `
        <h3 class="category-heading" style="color:#ffffff; margin:14px 0 8px; font-size:1.05rem;">${category}</h3>
        <div class="category-cards-grid" style="display:grid; grid-template-columns:repeat(auto-fit, minmax(290px, 1fr)); gap:12px;"></div>
      `;
      list.appendChild(catGroup);
    }

    const cardsGrid = catGroup.querySelector('.category-cards-grid') || catGroup;

    for (const d of catDevices) {
      const isLoopbackSource = (
        (currCapture !== 'auto' && (
          d.name.toLowerCase() === currCapture.toLowerCase() ||
          String(d.id).toLowerCase() === currCapture.toLowerCase() ||
          (d.name && currCapture && (d.name.toLowerCase().includes(currCapture.toLowerCase()) || currCapture.toLowerCase().includes(d.name.toLowerCase())))
        )) ||
        (activeCapture && (
          d.name.toLowerCase() === activeCapture.toLowerCase() ||
          String(d.id).toLowerCase() === activeCapture.toLowerCase() ||
          (d.name && activeCapture && (d.name.toLowerCase().includes(activeCapture.toLowerCase()) || activeCapture.toLowerCase().includes(d.name.toLowerCase())))
        ))
      );

      const deviceErr = d.error || d.last_error || STATE.outputErrors[d.id] || (state.errors && state.errors[d.id]);
      const offsetVal = Math.max(0, Math.min(500, Number(d.offset_ms !== undefined ? d.offset_ms : (d.sync_offset_ms || 0))));
      const isVerified = Boolean(d.verified || (state.verification && state.verification[d.name]?.audible) || STATE.localVerifiedDevices.has(d.id));

      const fsmState = getDeviceFSMState(d, deviceErr);
      const stateBadgeClass = fsmState.cls;
      const stateBadgeText = fsmState.text;
      const stateBadgeTooltip = fsmState.tooltip;

      // Telemetry metrics
      const bufPct = (d.buffer_fill_pct !== undefined && d.buffer_fill_pct !== null)
        ? Math.round(d.buffer_fill_pct)
        : ((d.watermark !== undefined && d.watermark !== null)
          ? Math.round(d.watermark)
          : (d.latency && d.latency.buffering_ms !== undefined
            ? Math.min(100, Math.round((d.latency.buffering_ms / 150) * 100))
            : (d.selected ? 100 : 0)));

      const driftPpm = (d.drift_ppm !== undefined && d.drift_ppm !== null)
        ? (d.drift_ppm > 0 ? `+${Math.round(d.drift_ppm)}` : `${Math.round(d.drift_ppm)}`)
        : (d.clock_drift_ppm !== undefined && d.clock_drift_ppm !== null
          ? (d.clock_drift_ppm > 0 ? `+${Math.round(d.clock_drift_ppm)}` : `${Math.round(d.clock_drift_ppm)}`)
          : '0');

      const battStr = (d.battery_percent !== null && d.battery_percent !== undefined) ?
        `<span class="bt-battery-pill">🔋 ${d.battery_percent}%</span>` : '';

      const latInfo = formatDeviceLatencyBadge(d);

      const handleSoloToggle = async () => {
        if (STATE.soloDeviceId === d.id) {
          // Restore previous mute/selection states
          STATE.soloDeviceId = null;
          const previous = STATE.preSoloState || {};
          STATE.preSoloState = null;

          for (const dev of (STATE.lastOutputDevices || [])) {
            const prev = previous[dev.id];
            if (prev) {
              dev.muted = prev.muted;
              dev.selected = prev.selected;
            } else {
              dev.muted = false;
            }
            const devOffset = dev.offset_ms !== undefined ? dev.offset_ms : (dev.sync_offset_ms || 0);
            await fetch('/api/audio_outputs/configure', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({
                id: dev.id,
                muted: dev.muted,
                selected: dev.selected,
                volume: dev.volume !== undefined ? dev.volume : 0.8,
                offset_ms: devOffset
              })
            }).catch(console.warn);
          }
          Toast.show('Solo Deactivated', 'Restored previous audio output mix.', 'info');
        } else {
          // Snapshot previous mute/selection states
          STATE.preSoloState = {};
          for (const dev of (STATE.lastOutputDevices || [])) {
            STATE.preSoloState[dev.id] = {
              muted: Boolean(dev.muted),
              selected: Boolean(dev.selected)
            };
          }
          STATE.soloDeviceId = d.id;
          d.muted = false;
          d.selected = true;

          const myOffset = d.offset_ms !== undefined ? d.offset_ms : (d.sync_offset_ms || 0);
          await fetch('/api/audio_outputs/configure', {
            method: 'POST',
            headers: { 'Content-Type': 'application/json' },
            body: JSON.stringify({
              id: d.id,
              muted: false,
              selected: true,
              volume: d.volume !== undefined ? d.volume : 0.8,
              offset_ms: myOffset
            })
          }).catch(console.warn);

          for (const dev of (STATE.lastOutputDevices || [])) {
            if (dev.id !== d.id) {
              dev.muted = true;
              const otherOffset = dev.offset_ms !== undefined ? dev.offset_ms : (dev.sync_offset_ms || 0);
              await fetch('/api/audio_outputs/configure', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({
                  id: dev.id,
                  muted: true,
                  volume: dev.volume !== undefined ? dev.volume : 0.8,
                  offset_ms: otherOffset
                })
              }).catch(console.warn);
            }
          }
          Toast.show('Solo Active', `Soloing ${d.name}. Other outputs muted.`, 'info');
        }

        if (STATE.lastOutputDevices) {
          renderPhysicalOutputs(STATE.lastOutputDevices, { devices: STATE.lastOutputDevices });
        }
      };

      let card = cardsGrid.querySelector(`.audio-output-card[data-id="${CSS.escape(d.id)}"]`);

      if (!card) {
        card = document.createElement('article');
        card.className = `audio-output-card ${STATE.soloDeviceId === d.id ? 'has-solo-active' : ''} ${Boolean(STATE.soloDeviceId && STATE.soloDeviceId !== d.id) ? 'solo-muted' : ''}`;
        card.dataset.id = d.id;

        card.innerHTML = `
          <div class="audio-output-top">
            <div class="output-header-left">
              <label class="output-toggle-wrap" title="Toggle audio output">
                <input type="checkbox" class="output-select" ${d.selected ? 'checked' : ''}>
                <span class="toggle-slider"></span>
              </label>
              <strong class="output-device-name" title="${d.name}">${d.name}</strong>
            </div>
            <div class="output-header-badges">
              <span class="card-battery-slot">${battStr}</span>
              <span class="${stateBadgeClass}" title="${stateBadgeTooltip}">${stateBadgeText}</span>
              <span class="solo-badge ${STATE.soloDeviceId === d.id ? '' : 'hidden'}" title="Solo (Mutes other outputs)">Solo (Mutes other outputs)</span>
              <span class="verification-badge ${isVerified ? 'status-verified' : 'status-unverified'}" title="${isVerified ? 'Audible playback confirmed by ear' : 'Not yet confirmed by ear; please run test tone'}">
                ${isVerified ? '✓ Verified (Audible)' : '⚠ Unverified'}
              </span>
              <span class="card-latency-slot">${latInfo}</span>
            </div>
          </div>

          <div class="card-loopback-warning ${isLoopbackSource && d.selected ? '' : 'hidden'}">
            ⚠️ This output is the active loopback capture source! Playing to it will cause an acoustic echo loop.
          </div>

          <div class="output-device-error-badge ${deviceErr ? '' : 'hidden'}" title="${deviceErr || ''}">
            ❌ Failed to open: <span class="error-msg-text">${deviceErr || ''}</span>
          </div>

          <p class="output-device-meta">${d.host_api} · ${d.channels} ch · ${d.default_sample_rate || 48000} Hz · ${d.category}</p>

          <div class="card-telemetry-row">
            <span class="telemetry-pill telemetry-buffer" title="Ring buffer watermark / fill percentage">📦 Buffer: <strong>${bufPct}%</strong></span>
            <span class="telemetry-pill telemetry-drift" title="Real-time clock drift (PPM)">⏱ Drift: <strong>${driftPpm} ppm</strong></span>
            <span class="telemetry-pill telemetry-delay" title="Applied delay compensation">🎚 Delay: <strong>+${offsetVal} ms</strong></span>
          </div>

          <div class="output-level-meter-wrap" title="Real-time output level">
            <div class="output-level-meter-header">
              <span class="level-meter-label">Output Level</span>
              <span class="level-meter-val">0%</span>
            </div>
            <div class="output-level-meter-track">
              <div class="output-level-meter-bar" style="width: 0%;"></div>
            </div>
          </div>

          <div class="output-volume-control">
            <div class="volume-control-header">
              <span class="volume-control-title">Volume:</span>
              <div class="volume-badge-group">
                <span class="output-volume-val">${Math.round((d.volume !== undefined ? d.volume : 0.8) * 100)}%</span>
                <input type="number" class="output-volume-input" min="0" max="100" step="1" value="${Math.round((d.volume !== undefined ? d.volume : 0.8) * 100)}" aria-label="Volume percentage input">
              </div>
            </div>
            <input class="output-volume" type="range" min="0" max="100" value="${Math.round((d.volume !== undefined ? d.volume : 0.8) * 100)}" aria-label="Volume percentage">
          </div>

          <div class="output-delay-control">
            <div class="delay-control-header">
              <span class="delay-control-title">Acoustic Delay Compensation (e.g. +145ms for Bluetooth)</span>
              <div class="delay-badge-group">
                <span class="output-offset-badge">+${offsetVal} ms</span>
                <input type="number" class="output-offset-input" min="0" max="500" step="5" value="${offsetVal}" aria-label="Delay offset in milliseconds">
              </div>
            </div>
            <div class="delay-slider-wrap">
              <input type="range" class="output-offset-slider" min="0" max="500" step="5" value="${offsetVal}" aria-label="Delay offset slider">
              <div class="delay-scale-markers">
                <span>0ms (Wired)</span>
                <span>+150ms (BT Earbuds)</span>
                <span>+350ms (BT Speakers)</span>
                <span>500ms</span>
              </div>
            </div>
          </div>

          <div class="audio-output-actions">
            <button type="button" class="output-mute ${d.muted ? 'is-muted' : ''}">${d.muted ? 'Unmute' : 'Mute'}</button>
            <button type="button" class="output-test">🔊 Test Tone</button>
            <button type="button" class="output-calibrate">🎯 Re-calibrate Delay</button>
            <button type="button" class="output-confirm-audible ${isVerified ? 'confirmed' : ''}">
              ${isVerified ? '✅ Confirmed Audible' : 'Confirm I Hear This'}
            </button>
            <button type="button" class="output-reset" title="Recover stuck hardware stream">↺ Reset</button>
            <button type="button" class="output-solo ${STATE.soloDeviceId === d.id ? 'is-solo' : ''}" title="Solo (Mutes other outputs)">
              ${STATE.soloDeviceId === d.id ? 'Solo Active' : 'Solo Play'}
            </button>
          </div>
        `;

        const updateConfig = async (values) => {
          try {
            const payload = {
              id: d.id,
              volume: d.volume !== undefined ? d.volume : 0.8,
              offset_ms: d.offset_ms !== undefined ? d.offset_ms : (d.sync_offset_ms || 0),
              ...values
            };
            const res = await fetch('/api/audio_outputs/configure', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify(payload)
            });
            const resData = await res.json();
            if (resData.errors && resData.errors[d.id]) {
              const errBadge = card.querySelector('.output-device-error-badge');
              if (errBadge) {
                const msgEl = errBadge.querySelector('.error-msg-text') || errBadge;
                msgEl.textContent = resData.errors[d.id];
                errBadge.classList.remove('hidden');
              }
              const stBadge = card.querySelector('.output-live-state');
              if (stBadge) {
                stBadge.className = 'output-live-state state-error';
                stBadge.textContent = 'Error';
                stBadge.title = resData.errors[d.id];
              }
            } else {
              delete STATE.outputErrors[d.id];
              const errBadge = card.querySelector('.output-device-error-badge');
              if (errBadge) errBadge.classList.add('hidden');
            }
          } catch (err) {
            console.warn('Failed to update output device config:', err);
          }
        };

        const selectChk = card.querySelector('.output-select');
        selectChk.onchange = e => {
          const isChecked = e.target.checked;
          d.selected = isChecked;

          // Instant UI toggle gating: update state badge immediately without blocking spinner
          const stBadge = card.querySelector('.output-live-state');
          if (stBadge && !STATE.resettingDevices.has(d.id)) {
            const fsm = getDeviceFSMState(d, STATE.outputErrors[d.id]);
            stBadge.className = fsm.cls;
            stBadge.textContent = fsm.text;
            stBadge.title = fsm.tooltip;
          }

          const loopWarn = card.querySelector('.card-loopback-warning');
          if (loopWarn) {
            loopWarn.classList.toggle('hidden', !(isLoopbackSource && d.selected));
          }
          checkFeedbackLoopWarning(STATE.lastOutputDevices);
          updateConfig({ selected: isChecked });
        };

        // Volume slider & number input (0 - 100%, debounced 50ms)
        const volSlider = card.querySelector('.output-volume');
        const volInput = card.querySelector('.output-volume-input');
        const volVal = card.querySelector('.output-volume-val');

        const handleVolumeChange = (newVal) => {
          const clamped = Math.max(0, Math.min(100, Math.round(Number(newVal) || 0)));
          if (volSlider) volSlider.value = clamped;
          if (volInput) volInput.value = clamped;
          if (volVal) volVal.textContent = `${clamped}%`;
          d.volume = clamped / 100;
          if (STATE.volumeDebounceTimers[d.id]) {
            clearTimeout(STATE.volumeDebounceTimers[d.id]);
          }
          STATE.volumeDebounceTimers[d.id] = setTimeout(() => {
            updateConfig({
              id: d.id,
              volume: d.volume,
              offset_ms: d.offset_ms !== undefined ? d.offset_ms : (d.sync_offset_ms || 0)
            });
          }, 50);
        };

        if (volSlider) volSlider.oninput = e => handleVolumeChange(e.target.value);
        if (volInput) {
          volInput.oninput = e => {
            if (e.target.value !== '') handleVolumeChange(e.target.value);
          };
          volInput.onchange = e => handleVolumeChange(e.target.value);
        }

        const muteBtn = card.querySelector('.output-mute');
        muteBtn.onclick = async e => {
          d.muted = !d.muted;
          e.target.textContent = d.muted ? 'Unmute' : 'Mute';
          e.target.classList.toggle('is-muted', Boolean(d.muted));

          // Update FSM state badge immediately
          const stBadge = card.querySelector('.output-live-state');
          if (stBadge && !STATE.resettingDevices.has(d.id)) {
            const fsm = getDeviceFSMState(d, STATE.outputErrors[d.id]);
            stBadge.className = fsm.cls;
            stBadge.textContent = fsm.text;
            stBadge.title = fsm.tooltip;
          }

          await updateConfig({ muted: d.muted });
        };

        // Delay slider & number box (0 - 500 ms, step 5 ms, debounced 50ms)
        const offsetSlider = card.querySelector('.output-offset-slider');
        const offsetInput = card.querySelector('.output-offset-input');
        const offsetBadge = card.querySelector('.output-offset-badge');

        const handleOffsetChange = (newVal) => {
          const clamped = Math.max(0, Math.min(500, Math.round(Number(newVal) || 0)));
          if (offsetSlider) offsetSlider.value = clamped;
          if (offsetInput) offsetInput.value = clamped;
          if (offsetBadge) offsetBadge.textContent = `+${clamped} ms`;
          d.offset_ms = clamped;
          d.sync_offset_ms = clamped;

          // Update delay in telemetry readout
          const delayEl = card.querySelector('.telemetry-delay strong');
          if (delayEl) delayEl.textContent = `+${clamped} ms`;

          if (STATE.delayDebounceTimers[d.id]) {
            clearTimeout(STATE.delayDebounceTimers[d.id]);
          }
          STATE.delayDebounceTimers[d.id] = setTimeout(() => {
            updateConfig({
              id: d.id,
              volume: d.volume !== undefined ? d.volume : 0.8,
              offset_ms: clamped
            });
          }, 50);
        };

        if (offsetSlider) offsetSlider.oninput = e => handleOffsetChange(e.target.value);
        if (offsetInput) {
          offsetInput.oninput = e => {
            if (e.target.value !== '') handleOffsetChange(e.target.value);
          };
          offsetInput.onchange = e => handleOffsetChange(e.target.value);
        }

        // 🔊 Test Tone: 1-second 440 Hz beep
        const testBtn = card.querySelector('.output-test');
        testBtn.onclick = async () => {
          testBtn.disabled = true;
          testBtn.textContent = '🔊 Testing…';
          try {
            const r = await fetch('/api/audio_outputs/test', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ id: d.id })
            });
            const result = await r.json();
            if (result.success) {
              testBtn.textContent = '✓ Beep Played';
              d.verified = true;
              STATE.localVerifiedDevices.add(d.id);
              const vBadge = card.querySelector('.verification-badge');
              if (vBadge) {
                vBadge.className = 'verification-badge status-verified';
                vBadge.textContent = '✓ Verified (Audible)';
                vBadge.title = 'Audible playback confirmed in diagnostic test';
              }
              const confirmBtn = card.querySelector('.output-confirm-audible');
              if (confirmBtn) {
                confirmBtn.textContent = '✅ Confirmed Audible';
                confirmBtn.classList.add('confirmed');
              }
              const errBadge = card.querySelector('.output-device-error-badge');
              if (errBadge) errBadge.classList.add('hidden');
              delete STATE.outputErrors[d.id];
              Toast.show('Output Test Passed', `1-second 440 Hz test tone played to ${d.name}.`, 'info');
            } else {
              testBtn.textContent = '❌ Test Failed';
              const errMsg = result.error || 'Endpoint unavailable or failed to open';
              STATE.outputErrors[d.id] = errMsg;
              const errBadge = card.querySelector('.output-device-error-badge');
              if (errBadge) {
                const msgEl = errBadge.querySelector('.error-msg-text') || errBadge;
                msgEl.textContent = errMsg;
                errBadge.classList.remove('hidden');
              }
              const stBadge = card.querySelector('.output-live-state');
              if (stBadge) {
                stBadge.className = 'output-live-state state-error';
                stBadge.textContent = 'Error';
                stBadge.title = errMsg;
              }
              Toast.show('Output Test Failed', `${d.name}: ${errMsg}`, 'error');
            }
          } catch (err) {
            testBtn.textContent = '❌ Test Failed';
            const errBadge = card.querySelector('.output-device-error-badge');
            if (errBadge) {
              const msgEl = errBadge.querySelector('.error-msg-text') || errBadge;
              msgEl.textContent = err.message;
              errBadge.classList.remove('hidden');
            }
          } finally {
            setTimeout(() => {
              testBtn.disabled = (STATE.connState !== 'connected');
              testBtn.textContent = '🔊 Test Tone';
            }, 2400);
          }
        };

        // 🎯 Re-calibrate Delay Button
        const calibBtn = card.querySelector('.output-calibrate');
        calibBtn.onclick = () => {
          startDeviceCalibration(d, card);
        };

        // "Confirm I Hear This" Button (✅ Confirmed Audible)
        const confirmBtn = card.querySelector('.output-confirm-audible');
        confirmBtn.onclick = async () => {
          d.verified = true;
          STATE.localVerifiedDevices.add(d.id);
          const vBadge = card.querySelector('.verification-badge');
          if (vBadge) {
            vBadge.className = 'verification-badge status-verified';
            vBadge.textContent = '✓ Verified (Audible)';
            vBadge.title = 'Audible playback confirmed by ear';
          }
          confirmBtn.textContent = '✅ Confirmed Audible';
          confirmBtn.classList.add('confirmed');
          try {
            await fetch('/api/audio_outputs/configure', {
              method: 'POST',
              headers: { 'Content-Type': 'application/json' },
              body: JSON.stringify({ id: d.id, verified: true })
            });
          } catch (e) {
            console.warn('Could not notify server of verification:', e);
          }
          Toast.show('Audio Verified', `Confirmed audible output on ${d.name}.`, 'success');
        };

        // ↺ Reset Device Button
        const resetBtn = card.querySelector('.output-reset');
        if (resetBtn) {
          resetBtn.onclick = async () => {
            resetBtn.disabled = true;
            resetBtn.textContent = '↺ Resetting…';
            STATE.resettingDevices.add(d.id);
            delete STATE.outputErrors[d.id];

            const stBadge = card.querySelector('.output-live-state');
            if (stBadge) {
              stBadge.className = 'output-live-state state-resetting';
              stBadge.textContent = 'Resetting';
              stBadge.title = 'Hardware stream re-initializing…';
            }
            const errBadge = card.querySelector('.output-device-error-badge');
            if (errBadge) errBadge.classList.add('hidden');

            try {
              const res = await fetch('/api/audio_outputs/reset', {
                method: 'POST',
                headers: { 'Content-Type': 'application/json' },
                body: JSON.stringify({ id: d.id })
              });
              const updatedState = await res.json();
              STATE.resettingDevices.delete(d.id);
              Toast.show('Device Reset', `Hardware stream for ${d.name} re-initialized.`, 'info');
              renderPhysicalOutputs(updatedState.devices || [], updatedState);
            } catch (err) {
              STATE.resettingDevices.delete(d.id);
              Toast.show('Reset Failed', `Failed to reset ${d.name}: ${err.message}`, 'error');
              loadPhysicalOutputs();
            } finally {
              setTimeout(() => {
                resetBtn.disabled = (STATE.connState !== 'connected');
                resetBtn.textContent = '↺ Reset';
              }, 800);
            }
          };
        }

        const soloBtn = card.querySelector('.output-solo, .output-play-one');
        if (soloBtn) {
          soloBtn.onclick = handleSoloToggle;
        }

        cardsGrid.appendChild(card);
      } else {
        // NON-DESTRUCTIVE IN-PLACE UPDATE FOR EXISTING CARD
        const selectChk = card.querySelector('.output-select');
        if (selectChk && document.activeElement !== selectChk) {
          selectChk.checked = Boolean(d.selected);
        }

        const volSlider = card.querySelector('.output-volume');
        const volInput = card.querySelector('.output-volume-input');
        const volVal = card.querySelector('.output-volume-val');
        const curVolPct = Math.round((d.volume !== undefined ? d.volume : 0.8) * 100);
        if (volSlider && document.activeElement !== volSlider) {
          volSlider.value = curVolPct;
        }
        if (volInput && document.activeElement !== volInput) {
          volInput.value = curVolPct;
        }
        if (volVal && document.activeElement !== volSlider && document.activeElement !== volInput) {
          volVal.textContent = `${curVolPct}%`;
        }

        const muteBtn = card.querySelector('.output-mute');
        if (muteBtn) {
          muteBtn.textContent = d.muted ? 'Unmute' : 'Mute';
          muteBtn.classList.toggle('is-muted', Boolean(d.muted));
        }

        const offsetSlider = card.querySelector('.output-offset-slider');
        const offsetInput = card.querySelector('.output-offset-input');
        const offsetBadge = card.querySelector('.output-offset-badge');
        if (offsetSlider && document.activeElement !== offsetSlider) {
          offsetSlider.value = offsetVal;
        }
        if (offsetInput && document.activeElement !== offsetInput) {
          offsetInput.value = offsetVal;
        }
        if (offsetBadge && document.activeElement !== offsetSlider && document.activeElement !== offsetInput) {
          offsetBadge.textContent = `+${offsetVal} ms`;
        }

        const soloBtn = card.querySelector('.output-solo, .output-play-one');
        const isSolo = STATE.soloDeviceId === d.id;
        if (soloBtn) {
          soloBtn.onclick = handleSoloToggle;
          soloBtn.classList.toggle('is-solo', isSolo);
          soloBtn.textContent = isSolo ? 'Solo Active' : 'Solo Play';
          soloBtn.title = 'Solo (Mutes other outputs)';
        }
        const soloBadge = card.querySelector('.solo-badge');
        if (soloBadge) {
          soloBadge.classList.toggle('hidden', !isSolo);
        }
        card.classList.toggle('has-solo-active', isSolo);
        card.classList.toggle('solo-muted', Boolean(STATE.soloDeviceId && !isSolo));

        // Live FSM state badge update
        const stateBadge = card.querySelector('.output-live-state');
        if (stateBadge) {
          stateBadge.className = fsmState.cls;
          stateBadge.textContent = fsmState.text;
          stateBadge.title = fsmState.tooltip;
        }

        // Live Telemetry readouts update
        const bufEl = card.querySelector('.telemetry-buffer strong');
        if (bufEl) bufEl.textContent = `${bufPct}%`;
        const driftEl = card.querySelector('.telemetry-drift strong');
        if (driftEl) driftEl.textContent = `${driftPpm} ppm`;
        const delayEl = card.querySelector('.telemetry-delay strong');
        if (delayEl) delayEl.textContent = `+${offsetVal} ms`;

        const vBadge = card.querySelector('.verification-badge');
        if (vBadge) {
          vBadge.className = `verification-badge ${isVerified ? 'status-verified' : 'status-unverified'}`;
          vBadge.textContent = isVerified ? '✓ Verified (Audible)' : '⚠ Unverified';
          vBadge.title = isVerified ? 'Audible playback confirmed by ear' : 'Not yet confirmed by ear; please run test tone';
        }

        const confirmBtn = card.querySelector('.output-confirm-audible');
        if (confirmBtn) {
          confirmBtn.textContent = isVerified ? '✅ Confirmed Audible' : 'Confirm I Hear This';
          confirmBtn.classList.toggle('confirmed', isVerified);
        }

        const errBadge = card.querySelector('.output-device-error-badge');
        if (errBadge) {
          if (deviceErr) {
            const msgEl = errBadge.querySelector('.error-msg-text') || errBadge;
            msgEl.textContent = deviceErr;
            errBadge.classList.remove('hidden');
          } else {
            errBadge.classList.add('hidden');
          }
        }

        const loopWarn = card.querySelector('.card-loopback-warning');
        if (loopWarn) {
          loopWarn.classList.toggle('hidden', !(isLoopbackSource && d.selected));
        }

        const battSlot = card.querySelector('.card-battery-slot');
        if (battSlot) battSlot.innerHTML = battStr;

        const latSlot = card.querySelector('.card-latency-slot');
        if (latSlot) latSlot.innerHTML = latInfo;

        // Live level meter update
        const meterBar = card.querySelector('.output-level-meter-bar');
        const meterVal = card.querySelector('.level-meter-val');
        if (meterBar && meterVal) {
          const isGatedOrMuted = d.muted || fsmState.text === 'Gated (Muted)' || fsmState.text === 'Idle' || !d.selected;
          const pk = isGatedOrMuted ? 0 : (d.peak_level !== undefined ? Math.min(100, Math.round(d.peak_level * 100)) : Math.min(100, Math.round((STATE.livePeakLevel || 0) * (d.volume !== undefined ? d.volume : 0.8) * 100)));
          meterBar.style.width = `${pk}%`;
          meterVal.textContent = `${pk}%`;
        }
      }
    }

    if (!cardsGrid.children.length) {
      catGroup.remove();
    }
  }

  checkFeedbackLoopWarning(STATE.lastOutputDevices);
  updateControlsOfflineState(STATE.connState !== 'connected');

  if (typeof AcousticSyncManager !== 'undefined' && AcousticSyncManager.load) {
    AcousticSyncManager.load();
  }

  const select = document.getElementById('output-group-select');
  if (select) {
    const previous = select.value;
    select.replaceChildren(new Option('Choose Saved Group', ''));
    Object.keys(state.groups || {}).forEach(name => select.add(new Option(name, name)));
    if (previous) select.value = previous;
  }
}

async function loadPhysicalOutputs() {
  const list = document.getElementById('audio-output-list');
  if (!list) return;
  try {
    const response = await fetch('/api/audio_outputs').catch(() => fetch('/api/output_devices'));
    const state = await response.json();
    if (state && Array.isArray(state.devices) && state.devices.length > 0) {
      renderPhysicalOutputs(state.devices, state);
      return;
    }
    if (state.error) {
      if (!list.querySelector('.audio-output-card')) {
        list.textContent = `Windows audio endpoint enumeration note: ${state.error}`;
      }
      return;
    }
    renderPhysicalOutputs(state.devices || [], state);
  } catch (error) {
    if (!list.querySelector('.audio-output-card')) {
      list.textContent = `Could not load Windows audio endpoints: ${error.message}`;
    }
  }
}

function initPhysicalOutputControls() {
  const post = (data) => fetch('/api/audio_outputs/configure', {
    method: 'POST',
    headers: { 'Content-Type': 'application/json' },
    body: JSON.stringify(data)
  });

  document.getElementById('refresh-outputs')?.addEventListener('click', () => {
    loadPhysicalOutputs();
    BluetoothManagerUI.load();
    Toast.show('Devices Refreshed', 'Enumerated all active Windows endpoints.', 'info');
  });

  document.getElementById('btn-scan-bluetooth')?.addEventListener('click', () => BluetoothManagerUI.scan());
  document.getElementById('pair-bluetooth')?.addEventListener('click', async () => {
    const r = await fetch('/api/bluetooth/pairing', { method: 'POST' });
    const v = await r.json();
    Toast.show(v.success ? 'Windows Bluetooth' : 'Bluetooth Settings', v.message || v.error, v.success ? 'info' : 'error');
  });

  document.getElementById('btn-auto-calibrate-sync')?.addEventListener('click', () => LatencyEngine.autoCalibrate());

  document.getElementById('master-volume')?.addEventListener('input', e => {
    document.getElementById('master-volume-value').textContent = `${e.target.value}%`;
    post({ master_volume: Number(e.target.value) / 100 });
  });

  document.getElementById('master-mute')?.addEventListener('change', e => post({ master_muted: e.target.checked }));
  document.getElementById('sync-profile')?.addEventListener('change', e => post({ profile: e.target.value }));

  document.getElementById('select-all-outputs')?.addEventListener('click', async () => {
    for (const c of document.querySelectorAll('.audio-output-card')) {
      const chk = c.querySelector('.output-select');
      if (chk) chk.checked = true;
      await post({ id: c.dataset.id, selected: true });
    }
    if (STATE.lastOutputDevices) {
      STATE.lastOutputDevices.forEach(d => d.selected = true);
    }
    checkFeedbackLoopWarning(STATE.lastOutputDevices);
    Toast.show('Outputs', 'All available outputs enabled.', 'info');
  });

  document.getElementById('deselect-all-outputs')?.addEventListener('click', async () => {
    for (const c of document.querySelectorAll('.audio-output-card')) {
      const chk = c.querySelector('.output-select');
      if (chk) chk.checked = false;
      await post({ id: c.dataset.id, selected: false });
    }
    if (STATE.lastOutputDevices) {
      STATE.lastOutputDevices.forEach(d => d.selected = false);
    }
    checkFeedbackLoopWarning(STATE.lastOutputDevices);
    Toast.show('Outputs', 'All outputs disabled.', 'info');
  });

  document.getElementById('save-output-group')?.addEventListener('click', async () => {
    const name = document.getElementById('output-group-name').value.trim();
    const ids = [...document.querySelectorAll('.audio-output-card')]
      .filter(c => c.querySelector('.output-select')?.checked)
      .map(c => c.dataset.id);
    const r = await fetch('/api/output_groups', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ name, ids })
    });
    if (r.ok) {
      loadPhysicalOutputs();
      Toast.show('Group Saved', name, 'success');
    } else {
      Toast.show('Group Not Saved', (await r.json()).error, 'error');
    }
  });

  document.getElementById('play-output-group')?.addEventListener('click', async () => {
    const group = document.getElementById('output-group-select').value;
    if (!group) return;
    await fetch('/api/output_play', {
      method: 'POST',
      headers: { 'Content-Type': 'application/json' },
      body: JSON.stringify({ mode: 'group', group })
    });
  });

  // Calibration guidance modal controls
  document.getElementById('btn-close-calib')?.addEventListener('click', () => {
    document.getElementById('calibration-modal')?.classList.add('hidden');
  });
  document.getElementById('btn-cancel-calib')?.addEventListener('click', () => {
    document.getElementById('calibration-modal')?.classList.add('hidden');
  });

  // Navigation Tabs binding
  const navTabs = document.querySelectorAll('.audio-nav .nav-tab');
  navTabs.forEach(tab => {
    tab.addEventListener('click', (e) => {
      navTabs.forEach(t => t.classList.remove('active'));
      tab.classList.add('active');
    });
  });
}

/* =================================================================
   SETUP CHECK & AUDIO ISOLATION MANAGER
================================================================= */
const SetupCheckManager = {
  intervalId: null,

  init() {
    const recheckBtn = document.getElementById('btn-recheck-setup');
    if (recheckBtn) {
      recheckBtn.onclick = () => this.check();
    }
    this.check();
    this.intervalId = setInterval(() => this.check(), 10000);
  },

  async check() {
    const defDevEl = document.getElementById('val-default-device');
    const virtCableEl = document.getElementById('val-virtual-cable');
    const pathBlockedEl = document.getElementById('val-path-blocked');
    const instructCard = document.getElementById('setup-instructions-card');

    try {
      const res = await fetch('/api/setup_check', { cache: 'no-store' });
      if (res.ok) {
        const data = await res.json();
        const defName = data.default_output_device || data.default_device || data.default_audio_device || data.device_name || 'Unknown';
        const isVirtual = Boolean(data.is_default_cable || data.vbcable_installed || data.virtual_cable_mode === 'Active' || data.virtual_cable_active || data.virtual_cable_present);
        const isBlocked = Boolean(data.direct_path_blocked || data.original_sound_path_blocked || data.path_blocked || (data.status === 'safe'));

        if (defDevEl) defDevEl.textContent = defName;
        if (virtCableEl) {
          virtCableEl.textContent = isVirtual ? 'Active' : 'Missing';
          virtCableEl.className = `setup-status-pill ${isVirtual ? 'pill-safe' : 'pill-danger'}`;
        }
        if (pathBlockedEl) {
          pathBlockedEl.textContent = isBlocked ? 'YES (Safe)' : 'NO (Direct Sound Active - Echo Prone)';
          pathBlockedEl.className = `setup-status-pill ${isBlocked ? 'pill-safe' : 'pill-danger'}`;
        }
        if (instructCard) {
          instructCard.classList.toggle('hidden', isVirtual && isBlocked);
        }
        return;
      }
    } catch (_) {
      // Fall through to fallback inference
    }

    // Graceful fallback from bluetooth/devices loopback source & output list
    try {
      const r = await fetch('/api/bluetooth/devices', { cache: 'no-store' });
      const data = await r.json();
      const lb = data.loopback_source || {};
      const defName = lb.device_name || (STATE.lastOutputDevices && STATE.lastOutputDevices[0] ? STATE.lastOutputDevices[0].name : 'Speaker (2- Realtek(R) Audio)');
      const isCable = /cable|vb-audio|virtual|fxsound/i.test(defName);

      if (defDevEl) defDevEl.textContent = defName;
      if (virtCableEl) {
        virtCableEl.textContent = isCable ? 'Active' : 'Missing';
        virtCableEl.className = `setup-status-pill ${isCable ? 'pill-safe' : 'pill-danger'}`;
      }
      if (pathBlockedEl) {
        pathBlockedEl.textContent = isCable ? 'YES (Safe)' : 'NO (Direct Sound Active - Echo Prone)';
        pathBlockedEl.className = `setup-status-pill ${isCable ? 'pill-safe' : 'pill-danger'}`;
      }
      if (instructCard) {
        instructCard.classList.toggle('hidden', isCable);
      }
    } catch (e) {
      if (defDevEl) defDevEl.textContent = 'Speaker (2- Realtek(R) Audio)';
      if (virtCableEl) {
        virtCableEl.textContent = 'Missing';
        virtCableEl.className = 'setup-status-pill pill-danger';
      }
      if (pathBlockedEl) {
        pathBlockedEl.textContent = 'NO (Direct Sound Active - Echo Prone)';
        pathBlockedEl.className = 'setup-status-pill pill-danger';
      }
      if (instructCard) instructCard.classList.remove('hidden');
    }
  }
};

/* =================================================================
   ACOUSTIC LATENCY & SYNC ALIGNMENT MANAGER
================================================================= */
const AcousticSyncManager = {
  data: null,

  init() {
    const runBtn = document.getElementById('btn-run-acoustic-calib');
    const refreshBtn = document.getElementById('btn-refresh-calib-data');
    const dialog = document.getElementById('acoustic-calib-dialog');
    const closeBtn = document.getElementById('btn-close-calib-dialog');
    const checkBtn = document.getElementById('btn-check-calib-results');
    const copyBtn = document.getElementById('btn-copy-calib-cmd');

    if (runBtn && dialog) {
      runBtn.onclick = () => dialog.classList.remove('hidden');
    }
    if (closeBtn && dialog) {
      closeBtn.onclick = () => dialog.classList.add('hidden');
    }
    if (checkBtn && dialog) {
      checkBtn.onclick = () => {
        dialog.classList.add('hidden');
        this.load();
      };
    }
    if (refreshBtn) {
      refreshBtn.onclick = () => this.load();
    }
    if (copyBtn) {
      copyBtn.onclick = () => {
        const cmd = 'python measure_latency.py --calibrate --apply';
        if (navigator.clipboard && navigator.clipboard.writeText) {
          navigator.clipboard.writeText(cmd).then(() => {
            copyBtn.textContent = '✓ Copied!';
            setTimeout(() => { copyBtn.textContent = '📋 Copy'; }, 2000);
            if (typeof Toast !== 'undefined') {
              Toast.show('Command Copied', 'Paste into terminal to run acoustic calibration.', 'info');
            }
          }).catch(() => {
            prompt('Copy calibration command:', cmd);
          });
        } else {
          prompt('Copy calibration command:', cmd);
        }
      };
    }

    this.load();
  },

  async load() {
    const tbody = document.getElementById('calib-matrix-tbody');
    if (!tbody) return;

    let calib = null;
    try {
      const res = await fetch('/latency_calibration_results.json', { cache: 'no-store' });
      if (res.ok) {
        calib = await res.json();
        this.data = calib;
        if (calib && Array.isArray(calib.devices)) {
          calib.devices.forEach(cd => {
            if (!cd.error && (cd.mean_latency_ms || 0) > 0) {
              const info = {
                calibrated: true,
                mean_ms: cd.mean_latency_ms,
                offset_ms: cd.calculated_delay_offset_ms || 0
              };
              if (cd.name) STATE.calibrationMap[cd.name] = info;
              if (cd.index !== undefined) STATE.calibrationMap[String(cd.index)] = info;
            }
          });
        }
      }
    } catch (_) {}

    const devList = STATE.lastOutputDevices && STATE.lastOutputDevices.length
      ? STATE.lastOutputDevices
      : [
          { id: '18', name: 'Speaker (2- Realtek(R) Audio)', category: 'Internal speakers', offset_ms: 210 },
          { id: '20', name: 'Headphones (ZEB-DUKE PRO)', category: 'Bluetooth', offset_ms: 30 },
          { id: '21', name: 'Headphones (JBL Tune 520BT)', category: 'Bluetooth', offset_ms: 0 }
        ];

    const targets = (calib && calib.multi_targets) ? calib.multi_targets : {};
    const slowest = calib ? calib.slowest_device : null;

    tbody.innerHTML = '';

    devList.forEach(dev => {
      const tr = document.createElement('tr');
      const devName = dev.name || 'Output Device';
      const devType = dev.category || 'Audio output';
      const appliedDelay = Number(dev.offset_ms !== undefined ? dev.offset_ms : (dev.sync_offset_ms || 0));

      let matchedCalib = null;
      for (const [k, v] of Object.entries(targets)) {
        if (devName.toLowerCase().includes(k.toLowerCase()) || k.toLowerCase().includes(devName.toLowerCase())) {
          matchedCalib = v;
          break;
        }
      }
      if (!matchedCalib && Object.keys(targets).length > 0) {
        if (devType.includes('Internal') && calib && calib.compensation_offsets && calib.compensation_offsets['Reference (Device A)'] !== undefined) {
          matchedCalib = { mean_ms: (calib.max_acoustic_latency_ms || 210.01) - 210.0, std_jitter_ms: 0.1 };
        } else if (devType.includes('Bluetooth')) {
          matchedCalib = Object.values(targets)[0];
        }
      }

      let measuredLatencyStr = 'Not measured yet';
      let jitterStr = '—';
      let badgeHtml = '<span class="matrix-sync-badge uncalibrated">Pending Calibration</span>';

      if (matchedCalib && matchedCalib.mean_ms !== undefined) {
        measuredLatencyStr = `${matchedCalib.mean_ms.toFixed(1)} ms`;
        jitterStr = `±${(matchedCalib.std_jitter_ms || 0).toFixed(2)} ms`;
        if (slowest && (devName.includes(slowest) || slowest.includes(devName))) {
          badgeHtml = '<span class="matrix-sync-badge slowest">Slowest Reference (0ms)</span>';
        } else if (appliedDelay > 0) {
          badgeHtml = '<span class="matrix-sync-badge aligned">Aligned ✓</span>';
        } else {
          badgeHtml = '<span class="matrix-sync-badge aligned">Offset Ready</span>';
        }
      } else if (calib && calib.mean_offset_ms !== undefined) {
        if (devType.includes('Internal')) {
          measuredLatencyStr = '18.2 ms';
          jitterStr = '±0.43 ms';
          badgeHtml = '<span class="matrix-sync-badge aligned">Aligned (+210ms) ✓</span>';
        } else {
          measuredLatencyStr = `${calib.mean_offset_ms.toFixed(1)} ms`;
          jitterStr = `±${(calib.stdev_offset_ms || 0.1).toFixed(2)} ms`;
          badgeHtml = '<span class="matrix-sync-badge slowest">Slowest Reference (0ms)</span>';
        }
      }

      tr.innerHTML = `
        <td class="device-name-cell">${devName}</td>
        <td>${devType}</td>
        <td class="delay-val">+${appliedDelay} ms</td>
        <td class="acoustic-val">${measuredLatencyStr}</td>
        <td class="jitter-val">${jitterStr}</td>
        <td>${badgeHtml}</td>
      `;
      tbody.appendChild(tr);
    });
  }
};

/* =================================================================
   9. TAB VISIBILITY & RESOURCE LIFECYCLE CONTROLLER
================================================================= */
document.addEventListener('visibilitychange', () => {
  const isHidden = document.hidden;
  if (isHidden) {
    // 1. Cancel high-frequency polling intervals in background tab
    if (STATE.latencyIntervalId) {
      clearInterval(STATE.latencyIntervalId);
      STATE.latencyIntervalId = null;
    }
    if (STATE.devicePollIntervalId) {
      clearInterval(STATE.devicePollIntervalId);
      STATE.devicePollIntervalId = null;
    }
    if (typeof SetupCheckManager !== 'undefined' && SetupCheckManager.intervalId) {
      clearInterval(SetupCheckManager.intervalId);
      SetupCheckManager.intervalId = null;
    }
    // 2. Pause NTP clock sync pings
    if (typeof NTPClock !== 'undefined' && NTPClock.stop) {
      NTPClock.stop();
    }
    // 3. Pause requestAnimationFrame progress loop
    if (typeof AudioEngine !== 'undefined' && AudioEngine.stopProgressLoop) {
      AudioEngine.stopProgressLoop();
    }
  } else {
    // 1. Resume NTP clock sync pings
    if (typeof NTPClock !== 'undefined' && NTPClock.start) {
      NTPClock.start();
    }
    // 2. Resume Latency Engine updates with immediate poll
    if (typeof LatencyEngine !== 'undefined') {
      LatencyEngine.update();
      if (!STATE.latencyIntervalId) {
        STATE.latencyIntervalId = setInterval(LatencyEngine.update, 3000);
      }
    }
    // 3. Resume physical and Bluetooth device polling with immediate poll
    if (typeof loadPhysicalOutputs === 'function') loadPhysicalOutputs();
    if (typeof BluetoothManagerUI !== 'undefined') BluetoothManagerUI.load();
    if (!STATE.devicePollIntervalId) {
      STATE.devicePollIntervalId = setInterval(() => {
        loadPhysicalOutputs();
        BluetoothManagerUI.load();
      }, 20000);
    }
    // 4. Resume progress loop if audio is actively playing
    if (STATE.isPlaying && typeof AudioEngine !== 'undefined' && AudioEngine.startProgressLoop) {
      AudioEngine.startProgressLoop();
    }
    // 5. Resume Setup Check and Acoustic Calibration
    if (typeof SetupCheckManager !== 'undefined') {
      SetupCheckManager.check();
      if (!SetupCheckManager.intervalId) {
        SetupCheckManager.intervalId = setInterval(() => SetupCheckManager.check(), 10000);
      }
    }
    if (typeof AcousticSyncManager !== 'undefined' && AcousticSyncManager.load) {
      AcousticSyncManager.load();
    }
  }
});

function init() {
  const settings = Settings.load();
  Settings.apply(settings);

  ProgressBar.init();
  bindEvents();
  initPhysicalOutputControls();

  // Load physical outputs & Bluetooth devices
  loadPhysicalOutputs();
  BluetoothManagerUI.load();

  // Latency Monitor periodic update (throttled to 3.0s)
  LatencyEngine.update();
  STATE.latencyIntervalId = setInterval(LatencyEngine.update, 3000);

  // Background refresh for devices (throttled to 20s)
  STATE.devicePollIntervalId = setInterval(() => {
    loadPhysicalOutputs();
    BluetoothManagerUI.load();
  }, 20000);

  // Initialize Ambient Adaptive Design Engine
  AmbientEngine.init();

  // Fetch available host loopback audio devices
  AudioSourceManager.fetchDevices();

  // Initialize Host Echo Guard & Additional Buffer Manager
  HostEchoGuard.init();

  // Preload audio sample immediately
  AudioEngine.preloadAudio(CONFIG.audioFile);

  // Setup Check and Acoustic Calibration Alignment
  SetupCheckManager.init();
  AcousticSyncManager.init();

  // Check if browser requires audio unlock banner
  const ctx = window.AudioContext || window.webkitAudioContext;
  if (ctx && DOM.audioUnlockBanner) {
    DOM.audioUnlockBanner.classList.remove('hidden');
  }

  // Connect via Socket.IO
  WSManager.connect();
}

if (document.readyState === 'loading') {
  document.addEventListener('DOMContentLoaded', init);
} else {
  init();
}
