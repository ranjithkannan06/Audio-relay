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

  function _updateProgress(current, total) {
    const safeTotal = total > 0 ? total : 1;
    const pct = Math.min(100, Math.max(0, (current / safeTotal) * 100));
    if (DOM.progressFill) DOM.progressFill.style.width = `${pct}%`;
    if (DOM.progressTrack) {
      DOM.progressTrack.setAttribute('aria-valuenow', Math.round(pct));
    }
    if (DOM.currentTime) DOM.currentTime.textContent = _formatTime(current);
    if (DOM.totalTime) DOM.totalTime.textContent = _formatTime(total);
    if (DOM.currentDuration) DOM.currentDuration.textContent = `${_formatTime(current)} / ${_formatTime(total)}`;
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

      // Smooth VU meter animation & ambient glow pulse
      const nowWall = performance.now();
      if (nowWall - lastMeterUpdate > 50) {
        lastMeterUpdate = nowWall;
        _updateAudioMeter(peak);
        if (typeof AmbientEngine !== 'undefined') {
          AmbientEngine.onAudioPeak(peak);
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
    setLatencyMode,
    setAudioOutputDevice,
    enumerateAudioOutputs,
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
  }

  return { start, stop, ping, handlePong };
})();

/* =================================================================
   6. WEBSOCKET CONNECTION & LIFECYCLE MANAGER
================================================================= */
const WSManager = (() => {
  function resolveServerUrl() {
    const saved = Settings.load();
    if (saved && saved.wsAddress) return saved.wsAddress;
    return `${window.location.protocol}//${window.location.host}` || CONFIG.wsAddress;
  }

  function connect() {
    if (STATE.socket && STATE.socket.connected) return;
    _setConnState('connecting');

    const serverUrl = resolveServerUrl();
    console.log(`[WSManager] Connecting to: ${serverUrl}`);

    try {
      STATE.socket = io(serverUrl, {
        reconnection: false,
        timeout: 5000,
        transports: ['websocket', 'polling']
      });
      _registerEvents();
    } catch (err) {
      console.warn('[WSManager] Connection initiation error:', err);
      _scheduleReconnect();
    }
  }

  function _registerEvents() {
    if (!STATE.socket) return;

    STATE.socket.on('connect', () => {
      console.log('[WSManager] Connected. Socket ID:', STATE.socket.id);
      _setConnState('connected');
      STATE.reconnectDelay = CONFIG.reconnect.initialDelay;
      NTPClock.start();
      _extractServerInfo();
      AudioSourceManager.fetchDevices();
      Toast.show('Connected', 'Established live link to audio server.', 'success');
    });

    STATE.socket.on('disconnect', (reason) => {
      console.warn('[WSManager] Disconnected. Reason:', reason);
      _setConnState('disconnected');
      NTPClock.stop();
      _scheduleReconnect();
    });

    STATE.socket.on('connect_error', (err) => {
      console.warn('[WSManager] Connect error:', err.message);
      _setConnState('disconnected');
      _scheduleReconnect();
    });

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
        Toast.show('Device Joined', `${data.device.name} connected.`, 'info');
      }
    });

    STATE.socket.on('device_disconnected', (data) => {
      if (data && data.id) {
        DeviceRegistry.removeDevice(data.id);
      }
    });

    STATE.socket.on('device_list', (data) => {
      if (data && Array.isArray(data.devices)) {
        STATE.devices.clear();
        data.devices.forEach(d => DeviceRegistry.addDevice(d));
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
      if (state && state.is_host_client !== undefined) {
        STATE.isHostClient = state.is_host_client;
        if (typeof HostEchoGuard !== 'undefined') HostEchoGuard.init();
      }
      if (state && state.audio_devices) {
        AudioSourceManager.updateDeviceDropdown(state.audio_devices, state.selected_device, state.streaming_state?.device_name);
      }
      if (state && state.is_streaming) {
        AudioEngine.startLiveStreamUI(state.streaming_state);
      } else if (state && state.is_playing && state.started_at) {
        AudioEngine.playScheduled(state.file, state.started_at, state.position || 0);
      }
    });
  }

  function disconnect() {
    _clearReconnectTimer();
    NTPClock.stop();
    if (STATE.socket) {
      STATE.socket.disconnect();
      STATE.socket = null;
    }
    _setConnState('disconnected');
  }

  function reconnect() {
    STATE.reconnectDelay = CONFIG.reconnect.initialDelay;
    disconnect();
    connect();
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

  function _setConnState(state) {
    STATE.connState = state;
    if (DOM.connIndicator) {
      DOM.connIndicator.className = `conn-indicator ${state}`;
    }
    if (DOM.connLabel) {
      const labels = {
        connecting: 'Connecting…',
        connected: 'Online (Connected)',
        disconnected: 'Disconnected',
        reconnecting: 'Reconnecting…',
      };
      DOM.connLabel.textContent = labels[state] || state;
    }
    if (DOM.quickConnStatus) {
      DOM.quickConnStatus.textContent = state === 'connected' ? 'Active' : 'Offline';
      DOM.quickConnStatus.className = `stats-list__val status-chip ${state === 'connected' ? '' : 'status-chip--offline'}`;
    }
  }

  function _scheduleReconnect() {
    if (STATE.reconnectTimer) return;
    _setConnState('reconnecting');
    const delay = STATE.reconnectDelay;
    console.log(`[WSManager] Reconnecting in ${delay}ms...`);
    STATE.reconnectTimer = setTimeout(() => {
      STATE.reconnectTimer = null;
      STATE.reconnectDelay = Math.min(
        CONFIG.reconnect.maxDelay,
        STATE.reconnectDelay * CONFIG.reconnect.factor
      );
      connect();
    }, delay);
  }

  function _clearReconnectTimer() {
    if (STATE.reconnectTimer) {
      clearTimeout(STATE.reconnectTimer);
      STATE.reconnectTimer = null;
    }
  }

  function _extractServerInfo() {
    try {
      const url = new URL(resolveServerUrl());
      if (DOM.currentIp) DOM.currentIp.textContent = url.hostname;
      if (DOM.quickServerIp) DOM.quickServerIp.textContent = url.hostname;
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
    const count = STATE.devices.size;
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

async function loadPhysicalOutputs() {
  const list = document.getElementById('audio-output-list');
  if (!list) return;
  try {
    const response = await fetch('/api/output_devices');
    const state = await response.json();
    list.replaceChildren();
    if (state.error) { list.textContent = `Windows audio endpoint enumeration failed: ${state.error}`; return; }
    const groups = new Map();
    state.devices.forEach(d => { if (!groups.has(d.category)) groups.set(d.category, []); groups.get(d.category).push(d); });
    if (!state.devices.length) { list.textContent = 'No Windows output endpoints were reported by the audio driver.'; return; }
    for (const [category, devices] of groups) {
      const heading = document.createElement('h3'); heading.textContent = category; heading.style.gridColumn = '1 / -1'; list.append(heading);
      for (const d of devices) {
        const card = document.createElement('article'); card.className = 'audio-output-card';
        card.innerHTML = `<div class="audio-output-top"><label><input type="checkbox" class="output-select"> <strong></strong></label><span class="output-state">Available</span></div><p></p><label>Volume <input class="output-volume" type="range" min="0" max="100"></label><div><button class="output-mute">Mute</button><button class="output-test">Test</button><button class="output-play-one">Play here only</button></div><label>Sync offset (ms) <input class="output-offset" type="number" min="-500" max="500" step="1"></label>`;
        card.querySelector('strong').textContent = d.name;
        card.querySelector('p').textContent = `${d.host_api} · ${d.channels} output channels · ${d.default_sample_rate || 'Format varies'} Hz default · latency unavailable`;
        card.querySelector('.output-select').checked = d.selected;
        card.querySelector('.output-volume').value = Math.round(d.volume * 100);
        card.querySelector('.output-mute').textContent = d.muted ? 'Unmute' : 'Mute';
        card.querySelector('.output-offset').value = d.sync_offset_ms;
        card.dataset.id = d.id;
        const update = async values => { await fetch('/api/output_devices', {method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:d.id,...values})}); };
        card.querySelector('.output-select').onchange = e => update({selected:e.target.checked});
        card.querySelector('.output-volume').oninput = e => update({volume:Number(e.target.value)/100});
        card.querySelector('.output-mute').onclick = async e => { d.muted=!d.muted; e.target.textContent=d.muted?'Unmute':'Mute'; await update({muted:d.muted}); };
        card.querySelector('.output-offset').onchange = e => update({offset_ms:Number(e.target.value)||0});
        card.querySelector('.output-test').onclick = async e => { e.target.textContent='Testing…'; const r=await fetch('/api/output_devices/test',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({id:d.id})}); const result=await r.json(); e.target.textContent=result.success?'Played test tone':'Test failed'; setTimeout(()=>e.target.textContent='Test',2200); };
        card.querySelector('.output-play-one').onclick = async () => { await fetch('/api/output_play',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:'individual',device_id:d.id})}); };
        list.append(card);
      }
    }
    const select = document.getElementById('output-group-select'); const previous = select.value; select.replaceChildren(new Option('Choose saved group',''));
    Object.keys(state.groups||{}).forEach(name=>select.add(new Option(name,name))); if(previous) select.value=previous;
  } catch (error) { list.textContent = `Could not load Windows audio endpoints: ${error.message}`; }
}

function initPhysicalOutputControls() {
  const post = (data) => fetch('/api/output_devices',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify(data)});
  document.getElementById('refresh-outputs')?.addEventListener('click',loadPhysicalOutputs);
  document.getElementById('pair-bluetooth')?.addEventListener('click',async()=>{const r=await fetch('/api/bluetooth/pairing',{method:'POST'});const v=await r.json();Toast.show(v.success?'Windows Bluetooth':'Bluetooth settings',v.message||v.error,v.success?'info':'error');});
  document.getElementById('master-volume')?.addEventListener('input',e=>{document.getElementById('master-volume-value').textContent=`${e.target.value}%`;post({master_volume:Number(e.target.value)/100});});
  document.getElementById('master-mute')?.addEventListener('change',e=>post({master_muted:e.target.checked}));
  document.getElementById('sync-profile')?.addEventListener('change',e=>post({profile:e.target.value}));
  document.getElementById('select-all-outputs')?.addEventListener('click',async()=>{for(const c of document.querySelectorAll('.audio-output-card')){c.querySelector('.output-select').checked=true;await post({id:c.dataset.id,selected:true});}});
  document.getElementById('deselect-all-outputs')?.addEventListener('click',async()=>{for(const c of document.querySelectorAll('.audio-output-card')){c.querySelector('.output-select').checked=false;await post({id:c.dataset.id,selected:false});}});
  document.getElementById('save-output-group')?.addEventListener('click',async()=>{const name=document.getElementById('output-group-name').value.trim();const ids=[...document.querySelectorAll('.audio-output-card')].filter(c=>c.querySelector('.output-select').checked).map(c=>c.dataset.id);const r=await fetch('/api/output_groups',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({name,ids})});if(r.ok){loadPhysicalOutputs();Toast.show('Group saved',name,'success');}else Toast.show('Group not saved',(await r.json()).error,'error');});
  document.getElementById('play-output-group')?.addEventListener('click',async()=>{const group=document.getElementById('output-group-select').value;if(!group)return;await fetch('/api/output_play',{method:'POST',headers:{'Content-Type':'application/json'},body:JSON.stringify({mode:'group',group})});});
}

function init() {
  const settings = Settings.load();
  Settings.apply(settings);

  ProgressBar.init();
  bindEvents();
  initPhysicalOutputControls();
  loadPhysicalOutputs();
  setInterval(loadPhysicalOutputs, 10000);

  // Initialize Ambient Adaptive Design Engine
  AmbientEngine.init();

  // Fetch available host loopback audio devices
  AudioSourceManager.fetchDevices();

  // Initialize Host Echo Guard & Additional Buffer Manager
  HostEchoGuard.init();

  // Preload audio sample immediately
  AudioEngine.preloadAudio(CONFIG.audioFile);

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
