"""Real Windows output endpoint enumeration and fault-isolated multi-output playback.

PortAudio's WASAPI host API opens independent shared-mode output streams. Windows
performs endpoint format conversion; device clocks are independent, so we report
latency as unavailable unless PortAudio exposes it and do not promise lockstep.
"""
import os
import threading
import time
import uuid
import json

import numpy as np
import sounddevice as sd
import soundfile as sf


class MultiOutputEngine:
    def __init__(self):
        self.lock = threading.RLock()
        self.settings = {}
        self.groups = {}
        self.streams = {}
        self.source = None
        self.started = None
        self.errors = {}
        self.master_volume = 1.0
        self.master_muted = False
        self.profile = "balanced"
        try:
            with open(os.path.join(os.path.dirname(__file__), "audio_output_groups.json"), encoding="utf8") as f: self.groups = json.load(f)
        except (OSError, ValueError): pass

    @staticmethod
    def _category(name, hostapi):
        s = (name + " " + hostapi).lower()
        if any(x in s for x in ("bluetooth", "airpods", "buds", "wireless", " bt", "bt)")): return "Bluetooth"
        if any(x in s for x in ("usb", "dac")): return "USB"
        if any(x in s for x in ("speaker", "realtek", "internal", "laptop")): return "Internal speakers"
        if any(x in s for x in ("headphone", "headset", "aux")): return "Wired"
        return "Other audio outputs"

    def devices(self):
        try:
            raw = sd.query_devices()
            apis = sd.query_hostapis()
            default_idx = sd.default.device[1]
            default_name = str(raw[int(default_idx)]["name"]) if default_idx is not None and int(default_idx) >= 0 else ""
            result = []
            for i, d in enumerate(raw):
                if int(d.get("max_output_channels", 0)) < 1: continue
                name = str(d["name"])
                host = str(apis[int(d["hostapi"])]["name"])
                if os.name == "nt" and "wasapi" not in host.lower(): continue
                # Stable-enough runtime identity, tied to PortAudio's endpoint ordering.
                ident = f"{d['hostapi']}:{i}:{name}"
                cfg = self.settings.get(ident, {})
                result.append({"id": ident, "name": name, "host_api": host,
                    "category": self._category(name, host), "available": True,
                    # PortAudio confirms an output endpoint exists; it does not
                    # expose Bluetooth pairing or transport connection state.
                    "connected": None, "selected": cfg.get("selected", name == default_name),
                    "volume": cfg.get("volume", 0.8), "muted": cfg.get("muted", False),
                    "channels": int(d["max_output_channels"]), "default_sample_rate": d.get("default_samplerate"),
                    "is_default": name == default_name, "latency": None,
                    "playback": "playing" if ident in self.streams else "stopped",
                    "sync_offset_ms": cfg.get("offset_ms", 0)})
            return result
        except Exception as e:
            return {"error": str(e), "devices": []}

    def configure(self, body):
        with self.lock:
            if "master_volume" in body: self.master_volume = max(0., min(1., float(body["master_volume"])))
            if "master_muted" in body: self.master_muted = bool(body["master_muted"])
            if "profile" in body: self.profile = body["profile"]
            ident = body.get("id")
            if ident:
                cfg = self.settings.setdefault(ident, {})
                for key in ("selected", "volume", "muted", "offset_ms"):
                    if key in body: cfg[key] = body[key]
                if ident in self.streams: self._set_stream_gain(ident)
        return self.state()

    def _set_stream_gain(self, ident):
        # Gain applied in callback; callback reads current settings atomically.
        pass

    def state(self):
        return {"devices": self.devices(), "master_volume": self.master_volume,
            "master_muted": self.master_muted, "profile": self.profile,
            "playing": self.source is not None, "groups": self.groups,
            "errors": self.errors}

    def play(self, filename, mode="all", device_id=None, group=None, position=0.0):
        self.stop()
        try:
            data, rate = sf.read(filename, dtype="float32", always_2d=True)
            data = data[int(max(0.0, float(position)) * rate):]
            if data.shape[1] == 1: data = np.repeat(data, 2, axis=1)
            data = np.clip(data, -1.0, 1.0)
        except Exception as e:
            self.errors["source"] = str(e); return False
        with self.lock:
            self.source = data
            self.started = time.monotonic()
            endpoints = self.devices()
            selected = self.groups.get(group, []) if group else None
            for d in endpoints:
                if not isinstance(d, dict): continue
                if mode == "individual" and d["id"] != device_id: continue
                if mode == "group" and d["id"] not in selected: continue
                if mode == "all" and not d["selected"]: continue
                self._open(d, rate)
            return bool(self.streams)

    def _open(self, device, source_rate):
        ident = device["id"]
        try:
            _, idx, _ = ident.split(":", 2); idx = int(idx)
            d = sd.query_devices(idx)
            channels = min(2, int(d["max_output_channels"]))
            cfg = self.settings.get(ident, {})
            frame = {"position": max(0, int(-float(cfg.get("offset_ms", 0)) * source_rate / 1000)),
                     "delay": max(0, int(float(cfg.get("offset_ms", 0)) * source_rate / 1000))}
            def callback(outdata, frames, timing, status):
                with self.lock:
                    source = self.source
                    if source is None: outdata.fill(0); raise sd.CallbackStop
                    pos = frame["position"]
                    if frame["delay"]:
                        wait = min(frames, frame["delay"]); outdata[:wait].fill(0); frame["delay"] -= wait
                        if wait == frames: return
                        frames -= wait; outdata = outdata[wait:]
                    if pos >= len(source): outdata.fill(0); raise sd.CallbackStop
                    end = min(pos + frames, len(source))
                    chunk = source[pos:end]
                    if len(chunk) < frames: chunk = np.pad(chunk, ((0, frames-len(chunk)), (0, 0)))
                    cfg = self.settings.get(ident, {})
                    gain = (0 if self.master_muted or cfg.get("muted", False) else
                            self.master_volume * float(cfg.get("volume", .8)))
                    outdata[:len(chunk)] = chunk[:, :channels] * gain
                    if len(chunk) < len(outdata): outdata[len(chunk):].fill(0)
                    frame["position"] = end
                    if status: self.errors[ident] = "Output buffer reported an audio status condition"
            stream = sd.OutputStream(device=idx, samplerate=int(source_rate), channels=channels,
                dtype="float32", callback=callback, latency="high")
            stream.start(); self.streams[ident] = stream
        except Exception as e:
            self.errors[ident] = str(e)

    def stop(self):
        with self.lock:
            streams, self.streams = self.streams, {}
            self.source = None
        for stream in streams.values():
            try: stream.stop(); stream.close()
            except Exception: pass

    def test(self, ident):
        # Short generated tone through only the requested physical endpoint.
        endpoint = next((d for d in self.devices() if d.get("id") == ident), None)
        if not endpoint: return False
        tone = (0.12 * np.sin(2*np.pi*440*np.arange(48000)/48000)).astype("float32")[:, None].repeat(2, axis=1)
        try:
            _, raw_idx, _ = ident.split(":", 2); idx = int(raw_idx)
            channels = min(2, int(sd.query_devices(idx)["max_output_channels"]))
            pos = [0]
            def callback(outdata, frames, timing, status):
                start = pos[0]; end = min(start + frames, len(tone)); chunk = tone[start:end, :channels]
                outdata.fill(0); outdata[:len(chunk)] = chunk; pos[0] = end
                if end >= len(tone): raise sd.CallbackStop
            stream = sd.OutputStream(device=idx, samplerate=48000, channels=channels, dtype="float32", callback=callback, latency="high")
            stream.start()
            def close_test():
                try: stream.stop(); stream.close()
                except Exception: pass
            threading.Timer(1.1, close_test).start()
            return True
        except Exception as e:
            self.errors[ident] = str(e); return False

    def save_group(self, name, ids):
        self.groups[name] = list(ids)
        with open(os.path.join(os.path.dirname(__file__), "audio_output_groups.json"), "w", encoding="utf8") as f: json.dump(self.groups, f, indent=2)
        return self.state()


engine = MultiOutputEngine()
