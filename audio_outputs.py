"""
Real Windows Output Endpoint Enumeration, Multi-Output Routing & Latency Engine.
Supports simultaneous playback to multiple Bluetooth, USB, and Analog endpoints
with per-device resampling, independent FIFO buffers, underrun monitoring,
clock drift tracking, and real-time millisecond latency measurement.

Features:
- Voicemeeter-Style Persistent Zero-Teardown WASAPI Streams
- 6-State Per-Device FSM (closed, opening, playing, gated, error, resetting)
- 15ms Equal-Power Half-Cosine Gating & Un-gating Fade Ramps
- Mandatory COM (CoInitializeEx Multithreaded) initialization on all PortAudio threads
- Resilient Device Identity Resolution (resilient against shifting PortAudio array indices)
- Continuous Watermark Monitoring & Micro-Resampling Drift Compensation (+/- 100 ppm)
- Strict Error Isolation: per-device error domain, lock-free dispatch, no synchronous teardown
"""

import os
import sys
import time
import json
import collections
import threading
import queue
import numpy as np
import sounddevice as sd
import soundfile as sf
from bluetooth_manager import (
    bluetooth_mgr,
    is_clean_playback_endpoint,
    is_aux_coupled_device,
    HARDWARE_AUX_NOTE
)

def _ensure_com_initialized():
    """Initializes COM for the calling thread if on Windows (multithreaded apartment)."""
    if os.name == "nt":
        try:
            import pythoncom
            pythoncom.CoInitializeEx(pythoncom.COINIT_MULTITHREADED)
        except Exception:
            try:
                import ctypes
                # 0x0 = COINIT_MULTITHREADED, 0x2 = COINIT_APARTMENTTHREADED
                ctypes.windll.ole32.CoInitializeEx(None, 0x0)
            except Exception:
                try:
                    import ctypes
                    ctypes.windll.ole32.CoInitialize(None)
                except Exception:
                    pass


def is_blacklisted_playback_device(name, ident="", active_loopback=""):
    """
    Prevents feedback loops by blacklisting:
    - VB-CABLE endpoints ("cable", "vb-audio")
    - FxSound endpoints ("fxsound")
    - Active loopback capture source device name
    """
    combined = f"{name or ''} {ident or ''}".lower()
    if any(k in combined for k in ("cable", "vb-audio", "fxsound")):
        return True
    if active_loopback:
        ac_low = active_loopback.strip().lower()
        if ac_low and (ac_low in combined or (name and name.lower() in ac_low)):
            return True
    return False


class AudioDeviceStream:
    """
    Manages an independent WASAPI output stream with its own buffer, gain,
    6-state FSM, zero-teardown gating, and micro-resampling drift compensation.
    """
    def __init__(self, ident, device_idx, name, host_api, target_samplerate, channels, cfg, master_gain_fn):
        self.ident = ident
        self.device_idx = device_idx
        self.name = name
        self.host_api = host_api
        self.target_samplerate = int(target_samplerate) if target_samplerate else 48000
        self.channels = min(2, max(1, int(channels)))
        self.cfg = dict(cfg) if cfg else {}
        self.master_gain_fn = master_gain_fn

        # 6-State FSM: 'closed', 'opening', 'playing', 'gated', 'error', 'resetting'
        self.fsm_state = "closed"
        self._is_active = False

        # Zero-teardown persistent gating state & 15ms half-cosine fade ramp
        # 15ms at target_samplerate (e.g. 720 samples at 48kHz, 662 at 44.1kHz)
        self.fade_len = max(64, int(round(0.015 * self.target_samplerate)))
        self.fade_mode = "none"  # "none", "fading_in", "fading_out"
        self.fade_pos = 0
        self.target_gated = not bool(self.cfg.get("selected", True))

        self.stream = None
        self.lock = threading.Lock()
        self.buffer = collections.deque()
        self.total_buffered_frames = 0
        self.in_queue_frames = 0

        # Dedicated per-device queue and worker thread
        self.in_queue = queue.Queue(maxsize=16)
        self.worker_thread = None
        self.stop_worker = threading.Event()

        # Metrics & Latency
        self.driver_latency_ms = 0.0
        self.buffer_latency_ms = 0.0
        self.total_latency_ms = 0.0
        self.capture_latency_ms = 0.0
        self.proc_latency_ms = 0.0
        self.jitter_ms = 0.0
        self.last_callback_time = 0.0
        self.underrun_count = 0
        self.overrun_count = 0
        self.rolling_latency = collections.deque(maxlen=60)
        self.has_started_audio = False
        self.has_aligned_startup = False
        self.last_error = None

        # Delay compensation state (0 to 500 ms)
        self.offset_ms = 0.0
        self.applied_offset_frames = 0

        # DSP Gain & Smoothing state (zipper-free ramp)
        master_vol, master_muted = self.master_gain_fn() if callable(self.master_gain_fn) else (1.0, False)
        vol = max(0.0, min(1.0, float(self.cfg.get("volume", 0.8))))
        muted = bool(self.cfg.get("muted", False)) or master_muted
        self.current_gain = 0.0 if muted else float(master_vol * vol)

        # Telemetry: Live Peak / RMS level
        self.peak_level = 0.0
        self.rms_level = 0.0

        # Lowest Safe Latency configuration
        self.blocksize, self.stream_latency = self.get_device_blocksize_and_latency()

        # Micro-Resampling Drift Compensation
        self.alpha_drift = 0.005
        self.ewma_fill = 0.0
        self.phase_acc = 0.0
        self.drift_ppm = 0.0
        self.buffer_fill_pct = 100.0

        self._update_offset(self.cfg.get("offset_ms", 0.0))

    def get_device_blocksize_and_latency(self):
        """
        Calculates lowest safe blocksize and latency setting based on endpoint type:
        - Wired / AUX / Realtek: blocksize 128-256 frames (~2.7-5.3 ms), latency='low'
        - Virtual (FxSound / CABLE): blocksize 256 frames (~5.3 ms), latency='low'
        - Bluetooth (A2DP): blocksize 512-1024 frames (~11.6-23.2 ms), latency='low'
        """
        name_lower = (self.name or "").lower()
        prof = self.cfg.get("profile", "balanced")

        if any(k in name_lower for k in ("fxsound", "cable", "virtual", "vb-audio")):
            blocksize = 256
            latency = "low"
        elif any(k in name_lower for k in ("bluetooth", "airpods", "buds", "wireless", " bt", "bt)", "zeb", "duke", "tune", "jbl", "boat", "airdopes", "noise", "soundcore")):
            blocksize = 1024 if prof == "stable" else 512
            latency = "low" if prof != "stable" else "high"
        else:
            blocksize = 128 if prof == "low-latency" else 256
            latency = "low"

        return blocksize, latency

    @property
    def delay_frames_remaining(self):
        """Returns the number of delay offset frames corresponding to offset_ms."""
        return int((self.offset_ms / 1000.0) * self.target_samplerate)

    @property
    def is_active(self):
        """Returns True if the stream is running (playing or gated)."""
        return self.fsm_state in ("playing", "gated") and (self._is_active or self.stream is not None)

    @is_active.setter
    def is_active(self, val):
        self._is_active = bool(val)
        if val:
            if self.fsm_state not in ("playing", "gated"):
                self.fsm_state = "playing"
        else:
            if self.fsm_state in ("playing", "gated"):
                self.fsm_state = "closed"

    @property
    def state(self):
        """Returns the current FSM state ('closed', 'opening', 'playing', 'gated', 'error', 'resetting')."""
        return self.fsm_state

    @state.setter
    def state(self, val):
        self.fsm_state = str(val)

    def set_gated(self, gated: bool):
        """
        Transitions the stream between 'playing' and 'gated' states using a smooth
        15ms half-cosine fade ramp without tearing down the underlying WASAPI stream.
        """
        with self.lock:
            self.target_gated = bool(gated)
            if self.fsm_state in ("closed", "error", "resetting"):
                return

            if self.target_gated:
                # Transition to GATED (fade out)
                if self.fsm_state == "playing":
                    if self.fade_mode == "fading_in":
                        self.fade_pos = max(0, self.fade_len - self.fade_pos)
                    else:
                        self.fade_pos = 0
                    self.fade_mode = "fading_out"
                self.fsm_state = "gated"
            else:
                # Transition to PLAYING (fade in)
                if self.fsm_state == "gated":
                    if self.fade_mode == "fading_out":
                        self.fade_pos = max(0, self.fade_len - self.fade_pos)
                    else:
                        self.fade_pos = 0
                    self.fade_mode = "fading_in"
                self.fsm_state = "playing"

    def _update_offset(self, offset_ms):
        """Updates delay compensation offset (clamped to 0-500 ms) incrementally via buffer delta."""
        new_offset = max(0.0, min(500.0, float(offset_ms)))
        self.offset_ms = new_offset

        prof = self.cfg.get("profile", "balanced")
        base_secs = 0.080 if prof == "low-latency" else (0.120 if prof == "balanced" else 0.250)
        offset_secs = self.offset_ms / 1000.0
        self.max_buffered_frames = int(self.target_samplerate * (base_secs + offset_secs + 0.150))

        target_frames = int((new_offset / 1000.0) * self.target_samplerate)
        delta_frames = target_frames - self.applied_offset_frames
        self.applied_offset_frames = target_frames

        # Dynamically adjust live ring buffer by exact delta frames without flushing
        if self.is_active or self._is_active or self.total_buffered_frames > 0:
            with self.lock:
                if delta_frames > 0:
                    silence = np.zeros((delta_frames, self.channels), dtype=np.float32)
                    self.buffer.appendleft(silence)
                    self.total_buffered_frames += delta_frames
                elif delta_frames < 0:
                    excess = -delta_frames
                    while self.buffer and excess > 0:
                        first_chunk = self.buffer[0]
                        chunk_len = len(first_chunk)
                        if chunk_len <= excess:
                            self.total_buffered_frames -= chunk_len
                            excess -= chunk_len
                            self.buffer.popleft()
                        else:
                            self.buffer[0] = first_chunk[excess:]
                            self.total_buffered_frames -= excess
                            excess = 0
                total_active = self.total_buffered_frames + self.in_queue_frames
                self.buffer_latency_ms = (total_active / self.target_samplerate) * 1000.0

    def _worker_loop(self):
        """Dedicated per-device worker thread for resampling, drift steering, and staging frames."""
        _ensure_com_initialized()
        while not self.stop_worker.is_set():
            try:
                item = self.in_queue.get(timeout=0.05)
            except queue.Empty:
                continue

            if item is None or self.stop_worker.is_set():
                break

            try:
                float32_data, source_rate, cap_lat_ms, proc_lat_ms, frames_target = item
                self.has_started_audio = True
                self.capture_latency_ms = cap_lat_ms
                self.proc_latency_ms = proc_lat_ms

                in_frames = len(float32_data)
                if in_frames == 0:
                    with self.lock:
                        self.in_queue_frames = max(0, self.in_queue_frames - frames_target)
                    continue

                # Continuous Watermark Tracking & Adaptive Micro-Resampling
                with self.lock:
                    total_active = self.total_buffered_frames + self.in_queue_frames

                # Target watermark in frames: (40ms baseline safety lead + calibrated offset_ms)
                target_watermark = (0.040 + (self.offset_ms / 1000.0)) * self.target_samplerate
                self.ewma_fill = self.alpha_drift * total_active + (1.0 - self.alpha_drift) * self.ewma_fill
                err_frames = self.ewma_fill - target_watermark

                # Proportional correction strictly clamped to +/- 100 ppm (+/- 0.000100)
                drift_ratio = np.clip(err_frames / (self.target_samplerate * 2.0), -0.000100, 0.000100)
                self.drift_ppm = float(drift_ratio * 1000000.0)
                self.buffer_fill_pct = float(min(200.0, max(0.0, (total_active / max(1.0, target_watermark)) * 100.0)))

                # Sample rate conversion combined with micro-resampling ratio
                base_ratio = self.target_samplerate / float(source_rate)
                # When buffer error > 0 (buffer trending high), drift_ratio > 0.
                # Slightly fewer samples are output (eff_ratio < base_ratio) to drain buffer back to target.
                eff_ratio = base_ratio * (1.0 - drift_ratio)

                ideal_out_frames = in_frames * eff_ratio + self.phase_acc
                out_frames = int(round(ideal_out_frames))
                self.phase_acc = ideal_out_frames - out_frames

                if out_frames > 0:
                    if out_frames != in_frames or int(source_rate) != self.target_samplerate:
                        idx = np.linspace(0, in_frames - 1, out_frames)
                        if float32_data.shape[1] > 1:
                            resampled = np.column_stack([
                                np.interp(idx, np.arange(in_frames), float32_data[:, 0]),
                                np.interp(idx, np.arange(in_frames), float32_data[:, 1])
                            ]).astype(np.float32)
                        else:
                            mono = np.interp(idx, np.arange(in_frames), float32_data[:, 0]).astype(np.float32)
                            resampled = np.column_stack([mono, mono])
                    else:
                        resampled = float32_data
                else:
                    with self.lock:
                        self.in_queue_frames = max(0, self.in_queue_frames - frames_target)
                    continue

                with self.lock:
                    self.in_queue_frames = max(0, self.in_queue_frames - frames_target)
                    # Overrun protection: if buffer exceeds capacity, drop oldest frames
                    if self.total_buffered_frames + len(resampled) > self.max_buffered_frames:
                        self.overrun_count += 1
                        while self.buffer and (self.total_buffered_frames + len(resampled) > self.max_buffered_frames):
                            dropped = len(self.buffer.popleft())
                            self.total_buffered_frames -= dropped

                    self.buffer.append(resampled)
                    self.total_buffered_frames += len(resampled)
                    total_active = self.total_buffered_frames + self.in_queue_frames
                    self.buffer_latency_ms = (total_active / self.target_samplerate) * 1000.0

            except Exception as e:
                self.last_error = str(e)
                self.fsm_state = "error"

    def open(self):
        """Opens PortAudio WASAPI OutputStream for this physical endpoint and starts worker thread."""
        _ensure_com_initialized()
        try:
            self.fsm_state = "opening"
            self.stop_worker.clear()
            while not self.in_queue.empty():
                try:
                    self.in_queue.get_nowait()
                except queue.Empty:
                    break

            with self.lock:
                self.in_queue_frames = 0
                self.buffer.clear()
                seed_frames = int((self.offset_ms / 1000.0) * self.target_samplerate)
                if seed_frames > 0:
                    silence = np.zeros((seed_frames, self.channels), dtype=np.float32)
                    self.buffer.append(silence)
                    self.total_buffered_frames = seed_frames
                else:
                    self.total_buffered_frames = 0
                self.applied_offset_frames = seed_frames

                self.ewma_fill = float(self.total_buffered_frames)
                self.phase_acc = 0.0
                self.drift_ppm = 0.0
                self.buffer_fill_pct = 100.0

            self.worker_thread = threading.Thread(
                target=self._worker_loop,
                name=f"AudioWorker-{self.device_idx}",
                daemon=True
            )
            self.worker_thread.start()

            blocksize, stream_latency = self.get_device_blocksize_and_latency()
            self.blocksize = blocksize
            self.stream_latency = stream_latency

            wasapi_settings = None
            if os.name == "nt":
                try:
                    wasapi_settings = sd.WasapiSettings(exclusive=False)
                except Exception:
                    wasapi_settings = None

            self.stream = sd.OutputStream(
                device=self.device_idx,
                samplerate=self.target_samplerate,
                channels=self.channels,
                dtype="float32",
                blocksize=blocksize,
                callback=self._callback,
                latency=stream_latency,
                extra_settings=wasapi_settings
            )
            self.stream.start()
            self.driver_latency_ms = float(self.stream.latency * 1000.0) if self.stream.latency else 20.0
            self._is_active = True
            self.has_started_audio = False
            self.has_aligned_startup = False
            self.last_error = None

            # Determine initial state: if deselected in cfg, enter gated state immediately
            is_sel = bool(self.cfg.get("selected", True))
            if not is_sel:
                self.fsm_state = "gated"
                self.target_gated = True
                self.fade_mode = "none"
            else:
                self.fsm_state = "playing"
                self.target_gated = False
                self.fade_mode = "none"

            return True
        except Exception as e:
            self.last_error = str(e)
            self.fsm_state = "error"
            self._is_active = False
            self.stop_worker.set()
            return False

    def _callback(self, outdata, frames, timing=None, status=None):
        """
        High-priority real-time audio render callback.
        Applies smooth DSP gain ramp (zipper-noise free), zero-teardown gating,
        and computes live Peak/RMS level telemetry.
        """
        try:
            now = time.perf_counter()
            if status:
                if "underflow" in str(status).lower() or "underrun" in str(status).lower() or getattr(status, "output_underflow", False):
                    self.underrun_count += 1

            # Hardware DAC Spin-Up Alignment:
            # If hardware DAC took time to wake (e.g. Realtek D3 to D0), trim stale backlog
            # Target lead buffer strictly includes self.offset_ms so calibrated offsets are preserved!
            if not self.has_aligned_startup and self.total_buffered_frames > 0:
                self.has_aligned_startup = True
                base_lead_frames = int(0.040 * self.target_samplerate)  # 40ms healthy lead buffer
                offset_lead_frames = int((self.offset_ms / 1000.0) * self.target_samplerate)
                target_start_frames = base_lead_frames + offset_lead_frames
                with self.lock:
                    while not self.in_queue.empty():
                        try:
                            self.in_queue.get_nowait()
                        except queue.Empty:
                            break
                    self.in_queue_frames = 0

                    if self.total_buffered_frames > target_start_frames:
                        excess = self.total_buffered_frames - target_start_frames
                        while self.buffer and excess > 0:
                            first_chunk = self.buffer[0]
                            chunk_len = len(first_chunk)
                            if chunk_len <= excess:
                                self.total_buffered_frames -= chunk_len
                                excess -= chunk_len
                                self.buffer.popleft()
                            else:
                                self.buffer[0] = first_chunk[excess:]
                                self.total_buffered_frames -= excess
                                excess = 0
                        self.buffer_latency_ms = (self.total_buffered_frames / self.target_samplerate) * 1000.0

            # Jitter calculation (interval variation between callbacks)
            if self.last_callback_time > 0:
                delta = (now - self.last_callback_time) * 1000.0
                expected_delta = (frames / self.target_samplerate) * 1000.0
                jitter_diff = abs(delta - expected_delta)
                self.jitter_ms = self.jitter_ms + (jitter_diff - self.jitter_ms) / 16.0
            self.last_callback_time = now

            needed = frames
            filled = 0
            temp_chunks = []

            with self.lock:
                while self.buffer and filled < needed:
                    chunk = self.buffer[0]
                    chunk_len = len(chunk)
                    take = min(chunk_len, needed - filled)
                    temp_chunks.append(chunk[:take])
                    filled += take
                    if take == chunk_len:
                        self.buffer.popleft()
                    else:
                        self.buffer[0] = chunk[take:]
                    self.total_buffered_frames -= take

                total_active = self.total_buffered_frames + self.in_queue_frames
                self.buffer_latency_ms = (total_active / self.target_samplerate) * 1000.0

            # Gating & OFF Device Silence Enforcement:
            # When a device is OFF (selected: False or state == "gated"): MUST output digital silence
            is_off = (not bool(self.cfg.get("selected", False))) or (self.fsm_state == "gated") or (getattr(self, "state", None) == "gated")
            if is_off:
                outdata.fill(0.0)
                self.peak_level = 0.0
                self.rms_level = 0.0
                return

            if filled > 0:
                assembled = np.vstack(temp_chunks)
                if assembled.shape[1] < self.channels:
                    assembled = np.repeat(assembled, self.channels, axis=1)
                assembled = assembled[:, :self.channels]

                master_vol, master_muted = self.master_gain_fn() if callable(self.master_gain_fn) else (1.0, False)
                master_vol = max(0.0, min(1.0, float(master_vol)))
                vol = max(0.0, min(1.0, float(self.cfg.get("volume", 0.8))))
                muted = bool(self.cfg.get("muted", False)) or bool(master_muted)
                target_gain = 0.0 if muted else float(master_vol * vol)

                if self.current_gain is None:
                    self.current_gain = target_gain

                # Smooth gain ramp (64-128 samples / ~2-3 ms) to eliminate zipper noise and clicks
                ramp_len = min(128, max(64, int(round(0.0025 * self.target_samplerate))))
                if abs(target_gain - self.current_gain) < 1e-5:
                    gain_curve = np.full(filled, target_gain, dtype=np.float32)
                    self.current_gain = target_gain
                elif filled >= ramp_len:
                    ramp = np.linspace(self.current_gain, target_gain, ramp_len, endpoint=True, dtype=np.float32)
                    gain_curve = np.empty(filled, dtype=np.float32)
                    gain_curve[:ramp_len] = ramp
                    gain_curve[ramp_len:] = target_gain
                    self.current_gain = target_gain
                else:
                    next_gain = self.current_gain + (target_gain - self.current_gain) * (float(filled) / float(ramp_len))
                    gain_curve = np.linspace(self.current_gain, next_gain, filled, endpoint=True, dtype=np.float32)
                    self.current_gain = next_gain

                with self.lock:
                    current_state = self.fsm_state
                    fade_m = self.fade_mode
                    f_pos = self.fade_pos
                    f_len = self.fade_len

                if fade_m == "fading_in":
                    p_end = f_pos + filled
                    p_arr = np.arange(f_pos, p_end, dtype=np.float32)
                    p_clamped = np.clip(p_arr, 0, f_len)
                    gate_gains = 0.5 * (1.0 - np.cos(np.pi * p_clamped / float(f_len)))
                    gate_gains[p_arr >= f_len] = 1.0
                    with self.lock:
                        if p_end >= f_len:
                            self.fsm_state = "playing"
                            self.fade_mode = "none"
                            self.fade_pos = f_len
                        else:
                            self.fade_pos = p_end
                    outdata[:filled] = assembled * (gain_curve[:, np.newaxis] * gate_gains[:, np.newaxis])
                else:
                    # Standard active playback with smooth gain
                    outdata[:filled] = assembled * gain_curve[:, np.newaxis]

            if filled < needed:
                outdata[filled:].fill(0.0)
                if self.fade_mode != "none":
                    with self.lock:
                        self.fade_pos = min(self.fade_len, self.fade_pos + (needed - filled))
                        if self.fade_pos >= self.fade_len:
                            self.fade_mode = "none"
                if self.has_started_audio and self.fsm_state == "playing":
                    self.underrun_count += 1

            # Live Peak / RMS Level Telemetry:
            # Computed strictly after volume and gating are applied so level meters reflect real acoustic signal
            if filled > 0:
                processed_chunk = outdata[:filled]
                peak = float(np.max(np.abs(processed_chunk)))
                rms = float(np.sqrt(np.mean(np.square(processed_chunk))))
                self.peak_level = round(float(np.clip(peak, 0.0, 1.0)), 4)
                self.rms_level = round(float(np.clip(rms, 0.0, 1.0)), 4)
            else:
                self.peak_level = 0.0
                self.rms_level = 0.0

            instant_total = self.capture_latency_ms + self.proc_latency_ms + self.buffer_latency_ms + self.driver_latency_ms
            if self.total_latency_ms == 0.0 or not self.rolling_latency:
                self.total_latency_ms = instant_total
            else:
                self.total_latency_ms = self.total_latency_ms + (instant_total - self.total_latency_ms) * 0.25
            self.rolling_latency.append(instant_total)
        except Exception as e:
            self.last_error = f"Callback error: {e}"
            self.fsm_state = "error"
            outdata.fill(0)
            self.peak_level = 0.0
            self.rms_level = 0.0

    def feed_audio(self, float32_data, source_rate, cap_lat_ms=0.0, proc_lat_ms=0.0):
        """Feeds float32 audio [-1.0, 1.0], non-blocking push to dedicated device queue."""
        if not self.is_active or self.stream is None:
            return

        if float32_data is None:
            return
        if not isinstance(float32_data, np.ndarray):
            try:
                float32_data = np.asarray(float32_data, dtype=np.float32)
            except Exception as e:
                self.last_error = f"Invalid audio array: {e}"
                return

        if float32_data.ndim == 1:
            float32_data = np.column_stack([float32_data, float32_data])

        in_frames = len(float32_data)
        if in_frames == 0:
            return

        frames_target = int(round(in_frames * (self.target_samplerate / float(source_rate))))
        item = (float32_data, source_rate, cap_lat_ms, proc_lat_ms, frames_target)

        try:
            self.in_queue.put_nowait(item)
            with self.lock:
                self.in_queue_frames += frames_target
        except queue.Full:
            self.overrun_count += 1
            try:
                dropped = self.in_queue.get_nowait()
                with self.lock:
                    self.in_queue_frames = max(0, self.in_queue_frames - dropped[4])
            except queue.Empty:
                pass
            try:
                self.in_queue.put_nowait(item)
                with self.lock:
                    self.in_queue_frames += frames_target
            except queue.Full:
                pass

    def close(self):
        """Closes the stream cleanly and terminates the worker thread."""
        self.fsm_state = "closed"
        self._is_active = False
        self.stop_worker.set()
        try:
            self.in_queue.put_nowait(None)
        except Exception:
            pass
        if self.worker_thread and self.worker_thread.is_alive():
            if threading.current_thread() != self.worker_thread:
                self.worker_thread.join(timeout=0.15)
            self.worker_thread = None
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None
        with self.lock:
            self.buffer.clear()
            self.total_buffered_frames = 0
            self.in_queue_frames = 0
            self.applied_offset_frames = 0
            self.peak_level = 0.0
            self.rms_level = 0.0

    def get_metrics(self):
        """Returns latency, drift, buffer, and DSP telemetry statistics."""
        with self.lock:
            total_active = self.total_buffered_frames + self.in_queue_frames
            self.buffer_latency_ms = (total_active / self.target_samplerate) * 1000.0

        instant_total = self.capture_latency_ms + self.proc_latency_ms + self.buffer_latency_ms + self.driver_latency_ms
        if self.total_latency_ms == 0.0 or not self.rolling_latency:
            self.total_latency_ms = instant_total

        arr = list(self.rolling_latency)
        min_lat = min(arr) if arr else self.total_latency_ms
        avg_lat = (sum(arr) / len(arr)) if arr else self.total_latency_ms
        max_lat = max(arr) if arr else self.total_latency_ms

        if not self.is_active:
            status = "Inactive"
        elif self.underrun_count > 5:
            status = "Unstable"
        elif self.total_latency_ms < 30:
            status = "Excellent"
        elif self.total_latency_ms < 80:
            status = "Good"
        else:
            status = "High latency"

        return {
            "current_ms": round(self.total_latency_ms, 1),
            "min_ms": round(min_lat, 1),
            "avg_ms": round(avg_lat, 1),
            "max_ms": round(max_lat, 1),
            "jitter_ms": round(self.jitter_ms, 1),
            "capture_ms": round(self.capture_latency_ms, 1),
            "processing_ms": round(self.proc_latency_ms, 1),
            "buffering_ms": round(self.buffer_latency_ms, 1),
            "output_render_ms": round(self.driver_latency_ms, 1),
            "underruns": self.underrun_count,
            "overruns": self.overrun_count,
            "status": status,
            "state": self.fsm_state,
            "drift_ppm": round(self.drift_ppm, 1),
            "buffer_fill_pct": round(self.buffer_fill_pct, 1),
            "applied_delay_ms": round(self.offset_ms, 1),
            "blocksize": self.blocksize,
            "peak_level": round(self.peak_level, 4),
            "rms_level": round(self.rms_level, 4),
            "error": self.last_error,
            "measurement_type": "Voicemeeter-Style Persistent WASAPI Engine"
        }


class MultiOutputEngine:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings = {}
        self.groups = {}
        self.streams = {}   # ident -> AudioDeviceStream
        self.file_thread = None
        self.is_file_playing = False
        self.is_live_routing = False
        self.master_volume = 1.0
        self.master_muted = False
        self.active_loopback_device = None
        self.profile = "balanced"
        self.errors = {}
        self.config_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio_output_config.json")
        self.groups_file = os.path.join(os.path.dirname(os.path.abspath(__file__)), "audio_output_groups.json")

        self._load_config()

        try:
            if os.path.exists(self.groups_file):
                with open(self.groups_file, encoding="utf8") as f:
                    self.groups = json.load(f)
        except (OSError, ValueError):
            pass

    def _load_config(self):
        """Loads persistent device configuration from audio_output_config.json."""
        if not os.path.exists(self.config_file):
            return
        try:
            with open(self.config_file, "r", encoding="utf8") as f:
                data = json.load(f)
            if not isinstance(data, dict):
                return
            if "master_muted" in data:
                self.master_muted = bool(data["master_muted"])
            if "master_volume" in data:
                try:
                    vol = float(data["master_volume"])
                    if vol <= 0.0 and not self.master_muted:
                        self.master_volume = 1.0
                    else:
                        self.master_volume = max(0.0, min(1.0, vol))
                except (ValueError, TypeError):
                    self.master_volume = 1.0
            else:
                self.master_volume = 1.0
            if "profile" in data:
                self.profile = str(data["profile"])
            devs = data.get("devices", {})
            if isinstance(devs, dict):
                for ident, d_cfg in devs.items():
                    if isinstance(d_cfg, dict):
                        self.settings[ident] = {
                            "volume": max(0.0, min(1.0, float(d_cfg.get("volume", 0.8)))),
                            "muted": bool(d_cfg.get("muted", False)),
                            "selected": bool(d_cfg.get("selected", False)),
                            "offset_ms": max(0.0, min(500.0, float(d_cfg.get("offset_ms", 0.0))))
                        }
        except Exception as e:
            print(f"[MultiOutputEngine] Error loading config: {e}")

    def _save_config(self):
        """Persists device configuration to audio_output_config.json synchronously."""
        try:
            with self.lock:
                data = {
                    "master_volume": self.master_volume,
                    "master_muted": self.master_muted,
                    "profile": self.profile,
                    "devices": dict(self.settings)
                }
            with open(self.config_file, "w", encoding="utf8") as f:
                json.dump(data, f, indent=2)
        except Exception as e:
            print(f"[MultiOutputEngine] Error saving config: {e}")

    def _async_save_config(self, data):
        """Saves config to disk asynchronously to prevent lock contention and disk lag."""
        def _saver():
            try:
                with open(self.config_file, "w", encoding="utf8") as f:
                    json.dump(data, f, indent=2)
            except Exception as e:
                print(f"[MultiOutputEngine] Error saving config asynchronously: {e}")
        threading.Thread(target=_saver, daemon=True, name="ConfigSaverThread").start()

    def _async_close_stream(self, stream_obj):
        """Closes stream and worker thread asynchronously off the high-priority audio path."""
        def _closer():
            try:
                stream_obj.close()
            except Exception:
                pass
        threading.Thread(target=_closer, daemon=True, name=f"StreamCloser-{getattr(stream_obj, 'device_idx', 'x')}").start()

    def _get_master_gain(self):
        return (self.master_volume, self.master_muted)

    @staticmethod
    def _category(name, hostapi):
        s = (name + " " + hostapi).lower()
        if any(x in s for x in ("fxsound", "cable", "virtual", "vb-audio")):
            return "Virtual"
        if any(x in s for x in ("bluetooth", "airpods", "buds", "wireless", " bt", "bt)", "zeb", "duke", "tune", "jbl", "boat", "airdopes", "noise", "soundcore")):
            return "Bluetooth"
        if any(x in s for x in ("usb", "dac")):
            return "USB"
        if any(x in s for x in ("speaker", "realtek", "internal", "laptop")):
            return "Internal speakers"
        if any(x in s for x in ("headphone", "headset", "aux")):
            return "Wired"
        return "Other audio outputs"

    def _resolve_device_info(self, ident):
        """
        Dynamically resolves the live PortAudio device index and WASAPI endpoint info
        for a given ident, resilient to PortAudio device index shifting.
        """
        _ensure_com_initialized()
        try:
            raw = sd.query_devices()
            apis = sd.query_hostapis()
        except Exception:
            return None, None, None

        parts = ident.split(":", 2)
        target_idx = None
        target_name = None
        target_hostapi = None

        if len(parts) == 3:
            try:
                target_hostapi = int(parts[0])
                target_idx = int(parts[1])
                target_name = parts[2]
            except ValueError:
                target_name = parts[2]
        elif len(parts) == 2:
            target_name = parts[1]
        else:
            target_name = ident

        # 1. Quick check: does target_idx exist, match target_name, and belong to WASAPI?
        if target_idx is not None and 0 <= target_idx < len(raw):
            d = raw[target_idx]
            host = apis[int(d["hostapi"])]["name"]
            if "wasapi" in host.lower() and int(d.get("max_output_channels", 0)) > 0:
                if not target_name or d["name"] == target_name:
                    return target_idx, d, host

        # 2. Dynamic scan: match WASAPI endpoint by exact device name
        if target_name:
            for i, d in enumerate(raw):
                if int(d.get("max_output_channels", 0)) < 1:
                    continue
                host = apis[int(d["hostapi"])]["name"]
                if "wasapi" not in host.lower():
                    continue
                if d["name"] == target_name:
                    return i, d, host

        # 3. Fuzzy match: case-insensitive or stripped naming (resilient to Windows PnP index prefixes)
        if target_name:
            clean_target = target_name.lower().replace("(r)", "").replace("  ", " ").strip()
            for i, d in enumerate(raw):
                if int(d.get("max_output_channels", 0)) < 1:
                    continue
                host = apis[int(d["hostapi"])]["name"]
                if "wasapi" not in host.lower():
                    continue
                d_name = d["name"].lower().replace("(r)", "").replace("  ", " ").strip()
                if clean_target in d_name or d_name in clean_target:
                    return i, d, host

        # 4. Fallback: if target_idx is within bounds
        if target_idx is not None and 0 <= target_idx < len(raw):
            d = raw[target_idx]
            host = apis[int(d["hostapi"])]["name"]
            return target_idx, d, host

        return None, None, None

    def devices(self):
        """Enumerate all WASAPI physical output endpoints and enrich with Bluetooth & status telemetry."""
        _ensure_com_initialized()
        try:
            raw = sd.query_devices()
            apis = sd.query_hostapis()
            default_idx = sd.default.device[1]
            default_name = str(raw[int(default_idx)]["name"]) if default_idx is not None and 0 <= int(default_idx) < len(raw) else ""

            # Fetch fresh Bluetooth state
            try:
                bt_state = bluetooth_mgr.get_state()
                paired_bt = bt_state.get("paired_devices", [])
            except Exception:
                paired_bt = []

            # Query active loopback / capture source info
            active_loopback = (getattr(self, "active_loopback_device", "") or "").strip()
            if not active_loopback:
                try:
                    if "server" in sys.modules:
                        srv = sys.modules["server"]
                        with getattr(srv, "streaming_lock", threading.Lock()):
                            active_loopback = (getattr(srv, "streaming_state", {}).get("device_name") or "").strip()
                except Exception:
                    pass
            if not active_loopback:
                try:
                    lb_info = bluetooth_mgr.get_loopback_source_info()
                    active_loopback = (lb_info.get("device_name") or "").strip()
                except Exception:
                    active_loopback = ""
            loopback_name = active_loopback.lower()

            # Thread-safe snapshot of settings, streams, and errors to prevent iteration size mutation
            with self.lock:
                settings_copy = dict(self.settings)
                streams_copy = dict(self.streams)
                errors_copy = dict(self.errors)

            result = []
            for i, d in enumerate(raw):
                if int(d.get("max_output_channels", 0)) < 1:
                    continue
                name = str(d["name"])
                host = str(apis[int(d["hostapi"])]["name"])
                if os.name == "nt" and "wasapi" not in host.lower():
                    continue

                ident = f"{d['hostapi']}:{i}:{name}"

                # Feedback prevention & capture endpoint filtering:
                # NEVER list active loopback capture source, CABLE endpoints, or FxSound endpoints
                if is_blacklisted_playback_device(name, ident, active_loopback):
                    continue

                # Strictly filter out Hands-Free (*Hands-Free*, *Headset*) and telephony/capture nodes
                if not is_clean_playback_endpoint(name):
                    continue
                cfg = settings_copy.get(ident)
                if not cfg:
                    for k, v in settings_copy.items():
                        if k.endswith(f":{name}"):
                            cfg = v
                            break
                if not cfg:
                    cfg = {}

                # Check if this endpoint belongs to a known Bluetooth device
                matched_bt = None
                for b in paired_bt:
                    if (b.get("name") and b["name"].lower() in name.lower()) or (b.get("audio_endpoint_name") and b["audio_endpoint_name"].lower() in name.lower()):
                        matched_bt = b
                        break

                category = self._category(name, host)
                if matched_bt:
                    category = "Bluetooth"

                # Match stream object by ident or resiliently by device name
                stream_obj = streams_copy.get(ident)
                if not stream_obj:
                    for s_id, s in streams_copy.items():
                        if getattr(s, "name", None) == name:
                            stream_obj = s
                            break

                if stream_obj:
                    fsm_state = stream_obj.fsm_state
                    latency_metrics = None
                    try:
                        latency_metrics = stream_obj.get_metrics()
                        underruns = latency_metrics.get("underruns", 0)
                        drift_ppm = latency_metrics.get("drift_ppm", 0.0)
                        buffer_fill_pct = latency_metrics.get("buffer_fill_pct", 100.0)
                        peak_level = latency_metrics.get("peak_level", 0.0)
                        rms_level = latency_metrics.get("rms_level", 0.0)
                    except Exception:
                        underruns = stream_obj.underrun_count
                        drift_ppm = getattr(stream_obj, "drift_ppm", 0.0)
                        buffer_fill_pct = getattr(stream_obj, "buffer_fill_pct", 100.0)
                        peak_level = getattr(stream_obj, "peak_level", 0.0)
                        rms_level = getattr(stream_obj, "rms_level", 0.0)
                    err_msg = stream_obj.last_error or errors_copy.get(ident)
                else:
                    fsm_state = "closed"
                    latency_metrics = None
                    underruns = 0
                    drift_ppm = 0.0
                    buffer_fill_pct = 0.0
                    peak_level = 0.0
                    rms_level = 0.0
                    err_msg = errors_copy.get(ident)

                is_loopback = bool(loopback_name and (loopback_name in name.lower() or name.lower() in loopback_name))
                is_coupled = is_aux_coupled_device(name)
                is_sel = bool(cfg.get("selected", name == default_name))
                vol = float(cfg.get("volume", 0.8))
                is_muted = bool(cfg.get("muted", False))
                offset_val = float(cfg.get("offset_ms", 0.0))

                result.append({
                    "id": ident,
                    "name": name,
                    "host_api": host,
                    "category": category,
                    "available": True,
                    "connected": matched_bt["is_connected"] if matched_bt else True,
                    "battery_percent": matched_bt.get("battery_percent") if matched_bt else None,
                    "has_audio_endpoint": True,
                    "enabled": is_sel,
                    "selected": is_sel,
                    "volume": vol,
                    "mute": is_muted,
                    "muted": is_muted,
                    "offset_ms": offset_val,
                    "sync_offset_ms": offset_val,
                    "state": fsm_state,
                    "playback": fsm_state,
                    "last_error": err_msg,
                    "error": err_msg,
                    "underruns": underruns,
                    "drift_ppm": drift_ppm,
                    "buffer_fill_pct": buffer_fill_pct,
                    "applied_delay_ms": offset_val,
                    "verification_status": "unverified",
                    "channels": int(d["max_output_channels"]),
                    "default_sample_rate": d.get("default_samplerate"),
                    "is_default": name == default_name,
                    "latency": latency_metrics,
                    "peak_level": round(peak_level, 4),
                    "rms_level": round(rms_level, 4),
                    "is_loopback_source": is_loopback,
                    "is_aux_coupled": is_coupled,
                    "hardware_note": HARDWARE_AUX_NOTE if is_coupled else None
                })
            return result
        except Exception as e:
            return [{"id": "err", "name": "Error enumerating devices", "error": str(e)}]

    def configure(self, body):
        """
        Updates device configuration (enable/disable, volume, mute, offset) dynamically.
        Voicemeeter-Style Zero-Teardown Persistent Streams:
        - When 'selected' is toggled to False: transitions stream to 'gated' with a 15ms half-cosine fade-out.
          The PortAudio WASAPI stream is kept warm and running.
        - When 'selected' is toggled to True: transitions stream back to 'playing' with a 15ms half-cosine fade-in.
        """
        _ensure_com_initialized()
        ident = body.get("id")
        should_open = False
        config_to_save = None

        with self.lock:
            if "master_volume" in body:
                self.master_volume = max(0.0, min(1.0, float(body["master_volume"])))
            if "master_muted" in body:
                self.master_muted = bool(body["master_muted"])
            if "profile" in body:
                self.profile = str(body["profile"])

            if ident:
                # Clear error for this specific ident upon re-configuration
                self.errors.pop(ident, None)

                cfg = self.settings.setdefault(ident, {})
                for key in ("selected", "enabled", "volume", "muted", "mute", "offset_ms", "sync_offset_ms"):
                    if key in body:
                        if key in ("offset_ms", "sync_offset_ms"):
                            cfg["offset_ms"] = max(0.0, min(500.0, float(body[key])))
                        elif key == "volume":
                            cfg["volume"] = max(0.0, min(1.0, float(body[key])))
                        elif key in ("muted", "mute"):
                            cfg["muted"] = bool(body[key])
                        elif key in ("selected", "enabled"):
                            cfg["selected"] = bool(body[key])

                is_sel = bool(cfg.get("selected", False))

                # Check if stream already exists
                if ident in self.streams:
                    stream_obj = self.streams[ident]
                    stream_obj.cfg = dict(cfg)
                    if "offset_ms" in body or "sync_offset_ms" in body:
                        stream_obj._update_offset(cfg["offset_ms"])

                    # Zero-Teardown Gating:
                    if not is_sel:
                        stream_obj.set_gated(True)
                    else:
                        stream_obj.set_gated(False)
                        self.errors.pop(ident, None)
                elif is_sel and (self.is_live_routing or self.is_file_playing):
                    should_open = True

            config_to_save = {
                "master_volume": self.master_volume,
                "master_muted": self.master_muted,
                "profile": self.profile,
                "devices": dict(self.settings)
            }

        if config_to_save:
            self._async_save_config(config_to_save)

        if should_open:
            self._open_stream_for_device(ident)

        return self.state()

    def reset_device(self, ident):
        """
        Explicitly tears down a stuck stream (calls stop/close with proper error catching)
        and attempts to re-open it clean.
        """
        _ensure_com_initialized()
        with self.lock:
            old_stream = self.streams.pop(ident, None)
            self.errors.pop(ident, None)

        if old_stream:
            try:
                old_stream.fsm_state = "resetting"
                old_stream.close()
            except Exception:
                pass

        time.sleep(0.05)  # Brief pause for WASAPI endpoint driver quiescence
        ok = self._open_stream_for_device(ident)
        return ok

    def _open_stream_for_device(self, ident):
        """
        Opens or re-uses a single device stream by ident with full COM initialization,
        resilient index resolution, and zero engine lock contention during device open.
        """
        _ensure_com_initialized()

        # Check if stream already exists and is active (e.g. gated)
        with self.lock:
            if ident in self.streams:
                existing = self.streams[ident]
                if existing.is_active:
                    existing.set_gated(False)
                    self.errors.pop(ident, None)
                    return True

        idx, d, host = self._resolve_device_info(ident)
        if idx is None or d is None:
            err_msg = f"Device endpoint not found for ident '{ident}'"
            with self.lock:
                self.errors[ident] = err_msg
            return False

        # Guard against opening blacklisted endpoints (feedback prevention)
        active_lb = (getattr(self, "active_loopback_device", "") or "").strip()
        if not active_lb:
            try:
                if "server" in sys.modules:
                    active_lb = (getattr(sys.modules["server"], "streaming_state", {}).get("device_name") or "").strip()
            except Exception:
                pass
        if not active_lb:
            try:
                active_lb = (bluetooth_mgr.get_loopback_source_info().get("device_name") or "").strip()
            except Exception:
                active_lb = ""

        if is_blacklisted_playback_device(d["name"], ident, active_lb):
            err_msg = f"Cannot open blacklisted endpoint '{d['name']}' (preventing feedback loop)"
            with self.lock:
                self.errors[ident] = err_msg
            return False

        with self.lock:
            cfg = dict(self.settings.get(ident, {}))
            if not cfg:
                target_name = d["name"]
                for k, v in self.settings.items():
                    if k.endswith(f":{target_name}"):
                        cfg = dict(v)
                        break
            cfg["profile"] = self.profile

        s = AudioDeviceStream(
            ident=ident,
            device_idx=idx,
            name=d["name"],
            host_api=host,
            target_samplerate=d.get("default_samplerate", 48000),
            channels=d.get("max_output_channels", 2),
            cfg=cfg,
            master_gain_fn=self._get_master_gain
        )

        # Open stream without holding engine lock
        if s.open():
            with self.lock:
                if self.is_live_routing or self.is_file_playing:
                    old_s = self.streams.get(ident)
                    self.streams[ident] = s
                    self.errors.pop(ident, None)
                else:
                    old_s = s

            if old_s and old_s is not s:
                self._async_close_stream(old_s)
            elif old_s is s and not (self.is_live_routing or self.is_file_playing):
                self._async_close_stream(s)
            return True
        else:
            err_msg = s.last_error or "Failed to open audio stream"
            with self.lock:
                self.errors[ident] = err_msg
            return False

    def start_live_routing(self, source_rate=48000, channels=2):
        """Starts simultaneous live routing for all selected output devices."""
        _ensure_com_initialized()
        with self.lock:
            self.is_live_routing = True
            endpoints = self.devices()
            selected_ids = [d["id"] for d in endpoints if isinstance(d, dict) and d.get("selected")]

        for ident in selected_ids:
            try:
                self._open_stream_for_device(ident)
            except Exception as e:
                with self.lock:
                    self.errors[ident] = str(e)

        with self.lock:
            return bool(self.streams)

    def feed_live_chunk(self, raw_int16_bytes, source_rate=48000, channels=2, cap_lat_ms=21.3, proc_lat_ms=0.5):
        """
        Dispatches captured audio chunk to all active device streams non-blockingly.
        NEVER executes synchronous stream close under engine lock on the live audio path.
        """
        if not self.streams or not (self.is_live_routing or self.is_file_playing):
            return

        try:
            arr = np.frombuffer(raw_int16_bytes, dtype=np.int16).astype(np.float32) / 32768.0
            if channels == 2:
                float_data = arr.reshape(-1, 2)
            else:
                float_data = np.column_stack([arr, arr])
        except Exception:
            return

        with self.lock:
            active_items = list(self.streams.items())

        for ident, stream_obj in active_items:
            try:
                if stream_obj.is_active:
                    stream_obj.feed_audio(float_data, source_rate, cap_lat_ms, proc_lat_ms)
                elif stream_obj.fsm_state == "error":
                    self.errors[ident] = stream_obj.last_error or "Stream in error state"
            except Exception as e:
                stream_obj.last_error = str(e)
                stream_obj.fsm_state = "error"
                self.errors[ident] = str(e)

    def stop_live_routing(self):
        """Stops live routing cleanly."""
        self.stop()

    def play(self, filename, mode="all", device_id=None, group=None, position=0.0):
        """Plays audio file through selected endpoints with per-device resampling and timing."""
        _ensure_com_initialized()
        self.stop()
        try:
            data, rate = sf.read(filename, dtype="float32", always_2d=True)
            data = data[int(max(0.0, float(position)) * rate):]
            if data.shape[1] == 1:
                data = np.repeat(data, 2, axis=1)
            data = np.clip(data, -1.0, 1.0)
        except Exception as e:
            with self.lock:
                self.errors["source"] = str(e)
            return False

        with self.lock:
            self.is_file_playing = True
            endpoints = self.devices()
            selected = self.groups.get(group, []) if group else None
            target_ids = []
            for d in endpoints:
                if not isinstance(d, dict):
                    continue
                if mode == "individual" and d["id"] != device_id:
                    continue
                if mode == "group" and d["id"] not in selected:
                    continue
                if mode == "all" and not d["selected"]:
                    continue
                target_ids.append(d["id"])

        for ident in target_ids:
            try:
                self._open_stream_for_device(ident)
            except Exception as e:
                with self.lock:
                    self.errors[ident] = str(e)

        with self.lock:
            if not self.streams:
                self.is_file_playing = False
                return False

        def file_feeder():
            chunk_frames = 2048
            idx = 0
            total_len = len(data)
            chunk_duration = chunk_frames / rate
            while self.is_file_playing and idx < total_len:
                t_start = time.perf_counter()
                chunk = data[idx:min(idx + chunk_frames, total_len)]
                idx += len(chunk)

                with self.lock:
                    active_streams = list(self.streams.values())

                for s in active_streams:
                    try:
                        if s.is_active:
                            s.feed_audio(chunk, rate, cap_lat_ms=0.0, proc_lat_ms=0.5)
                    except Exception as e:
                        s.last_error = str(e)
                        s.fsm_state = "error"

                elapsed = time.perf_counter() - t_start
                sleep_time = max(0.0, chunk_duration - elapsed)
                if sleep_time > 0:
                    time.sleep(sleep_time)
            self.is_file_playing = False

        self.file_thread = threading.Thread(target=file_feeder, daemon=True, name="FileFeederThread")
        self.file_thread.start()
        return True

    def stop(self):
        """Stops both live routing and file playback across all endpoints."""
        with self.lock:
            self.is_file_playing = False
            self.is_live_routing = False
            active = list(self.streams.values())
            self.streams.clear()

        for s in active:
            try:
                s.close()
            except Exception:
                pass

    def test(self, ident):
        """Plays 440 Hz test tone through only the requested physical endpoint."""
        _ensure_com_initialized()
        try:
            endpoint = next((d for d in self.devices() if d.get("id") == ident), None)
            if not endpoint:
                with self.lock:
                    self.errors[ident] = "Endpoint not found"
                return False

            sr = endpoint.get("default_sample_rate") or 48000
            sr = int(sr)
            duration = 1.2
            t = np.linspace(0, duration, int(sr * duration), endpoint=False)
            tone = (0.15 * np.sin(2 * np.pi * 440 * t)).astype(np.float32)
            stereo = np.column_stack([tone, tone])

            idx, d, host = self._resolve_device_info(ident)
            if idx is None or d is None:
                with self.lock:
                    self.errors[ident] = "Device index resolution failed"
                return False

            channels = min(2, int(d.get("max_output_channels", 2)))
            pos = [0]

            def callback(outdata, frames, timing, status):
                start = pos[0]
                end = min(start + frames, len(stereo))
                chunk = stereo[start:end, :channels]
                outdata.fill(0)
                outdata[:len(chunk)] = chunk
                pos[0] = end
                if end >= len(stereo):
                    raise sd.CallbackStop

            wasapi_settings = None
            if os.name == "nt":
                try:
                    wasapi_settings = sd.WasapiSettings(exclusive=False)
                except Exception:
                    wasapi_settings = None

            test_stream = sd.OutputStream(
                device=idx,
                samplerate=sr,
                channels=channels,
                dtype="float32",
                callback=callback,
                latency="high",
                extra_settings=wasapi_settings
            )
            test_stream.start()

            def closer():
                time.sleep(1.4)
                try:
                    test_stream.stop()
                    test_stream.close()
                except Exception:
                    pass

            threading.Thread(target=closer, daemon=True, name="TestStreamCloser").start()
            with self.lock:
                self.errors.pop(ident, None)
            return True
        except Exception as e:
            with self.lock:
                self.errors[ident] = str(e)
            return False

    def save_group(self, name, ids):
        with self.lock:
            self.groups[name] = list(ids)
            data_to_save = dict(self.groups)
        try:
            with open(self.groups_file, "w", encoding="utf8") as f:
                json.dump(data_to_save, f, indent=2)
        except Exception as e:
            print(f"[MultiOutputEngine] Error saving groups: {e}")
        return self.state()

    def state(self):
        devices_list = self.devices()
        active_peaks = [d.get("peak_level", 0.0) for d in devices_list if isinstance(d, dict)]
        active_rms = [d.get("rms_level", 0.0) for d in devices_list if isinstance(d, dict)]
        overall_peak = round(max(active_peaks, default=0.0), 4)
        overall_rms = round(max(active_rms, default=0.0), 4)
        with self.lock:
            return {
                "devices": devices_list,
                "master_volume": self.master_volume,
                "master_muted": self.master_muted,
                "profile": self.profile,
                "playing": self.is_file_playing or self.is_live_routing,
                "is_live_routing": self.is_live_routing,
                "is_file_playing": self.is_file_playing,
                "groups": dict(self.groups),
                "errors": dict(self.errors),
                "peak_level": overall_peak,
                "rms_level": overall_rms
            }

    get_state = state

    def get_latency_matrix(self):
        """Calculates group latency, synchronization offset, and per-device statistics."""
        with self.lock:
            active_metrics = {}
            latencies = []
            for ident, stream_obj in self.streams.items():
                if stream_obj.is_active:
                    try:
                        m = stream_obj.get_metrics()
                        active_metrics[ident] = {
                            "name": stream_obj.name,
                            "device_type": self._category(stream_obj.name, stream_obj.host_api),
                            **m
                        }
                        latencies.append(m["current_ms"])
                    except Exception as e:
                        stream_obj.last_error = str(e)
                        stream_obj.fsm_state = "error"
                        self.errors[ident] = str(e)

            sync_offset = round(max(latencies) - min(latencies), 1) if len(latencies) > 1 else 0.0

            if not latencies:
                sync_status = "No active outputs"
            elif sync_offset <= 15:
                sync_status = f"Perfect Sync (±{sync_offset}ms)"
            elif sync_offset <= 45:
                sync_status = f"Good Sync (±{sync_offset}ms)"
            else:
                sync_status = f"Offset Detected ({sync_offset}ms difference)"

            return {
                "active_count": len(active_metrics),
                "sync_offset_ms": sync_offset,
                "sync_status": sync_status,
                "outputs": active_metrics
            }

engine = MultiOutputEngine()
