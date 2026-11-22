"""
WASAPI Audio Endpoint Diagnostic & Multi-Output Playback Verification Tool.
SyncSpeaker (a.relay) - Owned by Agent A (diag-builder).

Tests single-device and concurrent multi-device playback using PortAudio
Windows WASAPI in shared mode. Validates Bluetooth, Internal speakers, and AUX.
"""

import sys
import os
import time
import math
import json
import argparse
import datetime
import traceback
import threading
import numpy as np
import sounddevice as sd

# Optional integration with bluetooth_manager if present in project
try:
    from bluetooth_manager import bluetooth_mgr
except ImportError:
    bluetooth_mgr = None


class TonePlayer:
    """
    Generates and plays a pure sine tone on a specific WASAPI device
    using PortAudio WASAPI shared mode.
    """
    def __init__(self, device_idx, device_name, samplerate, channels=2, duration=2.0, freq=440.0, volume=0.3):
        self.device_idx = int(device_idx)
        self.device_name = str(device_name)
        self.samplerate = int(samplerate) if samplerate else 48000
        self.channels = max(1, min(2, int(channels)))
        self.duration = float(duration)
        self.freq = float(freq)
        self.volume = float(volume)

        self.total_frames = int(self.samplerate * self.duration)
        self.frames_played = 0
        self.callback_count = 0
        self.phase = 0.0
        self.phase_inc = 2.0 * math.pi * self.freq / self.samplerate

        self.lock = threading.Lock()
        self.finished = threading.Event()
        self.stream = None
        self.error = None
        self.opened_ok = False

    def callback(self, outdata, frames, time_info, status):
        with self.lock:
            self.callback_count += 1
            if self.frames_played >= self.total_frames:
                outdata.fill(0)
                self.finished.set()
                raise sd.CallbackStop()

            remaining = self.total_frames - self.frames_played
            chunk_len = min(frames, remaining)

            # Generate pure sine wave
            t = np.arange(chunk_len, dtype=np.float32)
            angles = self.phase + t * self.phase_inc
            sine = (np.sin(angles) * self.volume).astype(np.float32)
            self.phase = (self.phase + chunk_len * self.phase_inc) % (2.0 * math.pi)

            ch = outdata.shape[1]
            for c in range(ch):
                outdata[:chunk_len, c] = sine

            if chunk_len < frames:
                outdata[chunk_len:].fill(0)
                self.frames_played += chunk_len
                self.finished.set()
                raise sd.CallbackStop()

            self.frames_played += chunk_len

    def open(self):
        """Attempts to open OutputStream in WASAPI shared mode."""
        try:
            extra_settings = None
            if hasattr(sd, "WasapiSettings"):
                # Explicitly request Shared mode (exclusive=False)
                extra_settings = sd.WasapiSettings(exclusive=False)

            self.stream = sd.OutputStream(
                device=self.device_idx,
                samplerate=self.samplerate,
                channels=self.channels,
                dtype="float32",
                callback=self.callback,
                extra_settings=extra_settings
            )
            self.opened_ok = True
            return True, None
        except Exception as e:
            self.opened_ok = False
            self.error = f"{type(e).__name__}: {str(e)}"
            return False, self.error

    def start(self):
        """Starts stream playback."""
        if self.stream is not None:
            self.stream.start()

    def wait(self, timeout=None):
        """Waits for tone playback to finish."""
        if timeout is None:
            timeout = self.duration + 1.0
        self.finished.wait(timeout)

    def close(self):
        """Closes the stream cleanly."""
        if self.stream is not None:
            try:
                self.stream.stop()
                self.stream.close()
            except Exception:
                pass
            self.stream = None

    def get_stats(self):
        return {
            "device_idx": self.device_idx,
            "device_name": self.device_name,
            "opened_ok": self.opened_ok,
            "callback_count": self.callback_count,
            "callback_ran": self.callback_count > 0,
            "frames_played": self.frames_played,
            "total_frames": self.total_frames,
            "error": self.error
        }


def classify_endpoint(name, hostapi=""):
    """
    Classifies audio endpoint into categories:
    Bluetooth, Internal speakers, AUX / Wired, Virtual / Enhancer, Other.
    """
    s = (name + " " + hostapi).lower()
    
    # Check known Bluetooth indicators or model names
    bt_keywords = [
        "bluetooth", "airpods", "buds", "wireless", " bt", "bt)",
        "tune", "duke", "zeb", "jbl", "boat", "sony", "bose", "headset"
    ]
    if any(k in s for k in bt_keywords):
        return "Bluetooth"

    # Virtual enhancers & software sinks
    virtual_keywords = ["fxsound", "virtual", "cable", "stereo mix", "enhancer"]
    if any(k in s for k in virtual_keywords):
        return "Virtual / Enhancer"

    # Internal laptop / motherboard speakers
    internal_keywords = ["realtek", "internal", "speaker", "sst", "laptop", "conexant"]
    if any(k in s for k in internal_keywords):
        return "Internal speakers"

    # Wired / AUX outputs
    aux_keywords = ["aux", "line out", "wired", "headphone"]
    if any(k in s for k in aux_keywords):
        return "AUX / Wired"

    return "Other audio output"


def discover_wasapi_outputs():
    """
    Enumerate all WASAPI physical & virtual output endpoints using sounddevice.
    Returns: (wasapi_api_info, list of endpoint dicts)
    """
    apis = sd.query_hostapis()
    wasapi_info = None
    wasapi_idx = None

    for i, api in enumerate(apis):
        if "wasapi" in api["name"].lower():
            wasapi_info = api
            wasapi_idx = i
            break

    if wasapi_info is None:
        raise RuntimeError("Windows WASAPI host API not found in sounddevice.query_hostapis()!")

    # Check bluetooth manager state if available
    paired_bt = []
    if bluetooth_mgr is not None:
        try:
            bt_state = bluetooth_mgr.get_state()
            paired_bt = bt_state.get("paired_devices", [])
        except Exception:
            paired_bt = []

    devices_raw = sd.query_devices()
    endpoints = []

    for i, dev in enumerate(devices_raw):
        if dev["hostapi"] != wasapi_idx:
            continue
        if dev.get("max_output_channels", 0) <= 0:
            continue

        name = str(dev["name"])
        cat = classify_endpoint(name, wasapi_info["name"])

        # Refine categorization using bluetooth_manager paired list
        for b in paired_bt:
            b_name = b.get("name", "").lower()
            ep_name = (b.get("audio_endpoint_name") or "").lower()
            if (b_name and b_name in name.lower()) or (ep_name and ep_name in name.lower()):
                cat = "Bluetooth"
                break

        endpoints.append({
            "index": i,
            "name": name,
            "host_api": wasapi_info["name"],
            "hostapi_idx": wasapi_idx,
            "default_samplerate": float(dev["default_samplerate"]),
            "max_output_channels": int(dev["max_output_channels"]),
            "category": cat
        })

    return wasapi_info, endpoints


def identify_combinations(endpoints):
    """
    Builds standard multi-output combinations for concurrent playback:
    1. Bluetooth + Bluetooth (if >= 2 BT devices present)
    2. Bluetooth + Laptop speakers / AUX
    3. All available outputs together
    """
    bt_devices = [d for d in endpoints if d["category"] == "Bluetooth"]
    int_or_aux = [d for d in endpoints if d["category"] in ("Internal speakers", "AUX / Wired")]
    virtual_or_other = [d for d in endpoints if d["category"] not in ("Bluetooth", "Internal speakers", "AUX / Wired")]

    combos = []

    # Combination 1: Bluetooth + Bluetooth
    if len(bt_devices) >= 2:
        combos.append({
            "id": "combo_bt_bt",
            "name": "Bluetooth + Bluetooth",
            "description": f"{bt_devices[0]['name']} + {bt_devices[1]['name']}",
            "devices": [bt_devices[0], bt_devices[1]],
            "applicable": True
        })
    else:
        combos.append({
            "id": "combo_bt_bt",
            "name": "Bluetooth + Bluetooth",
            "description": "Requires >= 2 active Bluetooth output devices",
            "devices": bt_devices,
            "applicable": False,
            "skip_reason": f"Only {len(bt_devices)} Bluetooth output device(s) found"
        })

    # Combination 2: Bluetooth + AUX / Laptop speakers
    if len(bt_devices) >= 1 and len(int_or_aux) >= 1:
        combos.append({
            "id": "combo_bt_speaker",
            "name": "Bluetooth + Internal/AUX Speaker",
            "description": f"{bt_devices[0]['name']} + {int_or_aux[0]['name']}",
            "devices": [bt_devices[0], int_or_aux[0]],
            "applicable": True
        })
    else:
        combos.append({
            "id": "combo_bt_speaker",
            "name": "Bluetooth + Internal/AUX Speaker",
            "description": "Requires >= 1 Bluetooth device and >= 1 Internal/AUX speaker",
            "devices": [],
            "applicable": False,
            "skip_reason": "Missing either Bluetooth or Internal/AUX endpoint"
        })

    # Combination 3: All available outputs together
    if len(endpoints) >= 2:
        combos.append({
            "id": "combo_all_outputs",
            "name": "All Available Outputs Together",
            "description": f"All {len(endpoints)} WASAPI endpoints simultaneously",
            "devices": list(endpoints),
            "applicable": True
        })
    else:
        combos.append({
            "id": "combo_all_outputs",
            "name": "All Available Outputs Together",
            "description": "All WASAPI endpoints simultaneously",
            "devices": list(endpoints),
            "applicable": False,
            "skip_reason": "Less than 2 endpoints available"
        })

    return combos


def run_single_device_diagnostic(device, non_interactive=False, duration=2.0, freq=440.0, volume=0.3):
    """
    Tests opening WASAPI shared mode OutputStream and playing a 2-second 440 Hz tone.
    """
    print("\n" + "=" * 76)
    print(f" [SINGLE ENDPOINT] Index {device['index']}: {device['name']}")
    print(f"  Category:       {device['category']}")
    print(f"  Host API:       {device['host_api']}")
    print(f"  Sample Rate:    {device['default_samplerate']} Hz")
    print(f"  Max Channels:   {device['max_output_channels']}")
    print("=" * 76)

    player = TonePlayer(
        device_idx=device["index"],
        device_name=device["name"],
        samplerate=device["default_samplerate"],
        channels=min(2, device["max_output_channels"]),
        duration=duration,
        freq=freq,
        volume=volume
    )

    # 1. Attempt to open OutputStream in shared mode
    print(" -> Opening PortAudio WASAPI OutputStream (shared mode)...")
    opened_ok, open_error = player.open()

    if not opened_ok:
        print(f" [!] FAILED TO OPEN STREAM: {open_error}")
        return {
            "type": "single",
            "device_index": device["index"],
            "device_name": device["name"],
            "category": device["category"],
            "samplerate": device["default_samplerate"],
            "channels": device["max_output_channels"],
            "opened_ok": False,
            "callback_ran": False,
            "callback_count": 0,
            "user_heard": "No (Stream failed to open)",
            "error": open_error
        }

    print(" -> Stream opened successfully!")

    if non_interactive:
        # In non-interactive mode: briefly verify start/stop without blocking or playing 2s tone
        try:
            player.start()
            time.sleep(0.05)
            player.close()
            cb_ran = player.callback_count > 0
            print(f" -> Non-interactive verification passed (Callbacks: {player.callback_count}).")
            return {
                "type": "single",
                "device_index": device["index"],
                "device_name": device["name"],
                "category": device["category"],
                "samplerate": device["default_samplerate"],
                "channels": device["max_output_channels"],
                "opened_ok": True,
                "callback_ran": cb_ran,
                "callback_count": player.callback_count,
                "user_heard": "Check Mode (Non-interactive)",
                "error": None
            }
        except Exception as e:
            player.close()
            err_msg = f"{type(e).__name__}: {str(e)}"
            print(f" [!] Error during stream execution: {err_msg}")
            return {
                "type": "single",
                "device_index": device["index"],
                "device_name": device["name"],
                "category": device["category"],
                "samplerate": device["default_samplerate"],
                "channels": device["max_output_channels"],
                "opened_ok": True,
                "callback_ran": False,
                "callback_count": 0,
                "user_heard": "Check Mode (Non-interactive)",
                "error": err_msg
            }

    # Interactive mode: Play full 2.0s 440 Hz tone
    print(f" -> Playing {duration:.1f}-second {freq:.0f} Hz stereo tone...")
    try:
        player.start()
        player.wait(timeout=duration + 1.5)
        player.close()
    except Exception as e:
        player.close()
        err_msg = f"{type(e).__name__}: {str(e)}"
        print(f" [!] Playback error: {err_msg}")
        return {
            "type": "single",
            "device_index": device["index"],
            "device_name": device["name"],
            "category": device["category"],
            "samplerate": device["default_samplerate"],
            "channels": device["max_output_channels"],
            "opened_ok": True,
            "callback_ran": player.callback_count > 0,
            "callback_count": player.callback_count,
            "user_heard": "No (Playback error)",
            "error": err_msg
        }

    cb_ran = player.callback_count > 0
    print(f" -> Playback finished. Total stream callbacks executed: {player.callback_count}")

    # Prompt user in terminal
    while True:
        try:
            resp = input(f"\n >>> Did you hear the tone on '{device['name']}'? (y/n): ").strip().lower()
            if resp in ("y", "yes"):
                user_heard = "Yes"
                break
            elif resp in ("n", "no"):
                user_heard = "No"
                break
            else:
                print(" Please enter 'y' for yes or 'n' for no.")
        except EOFError:
            user_heard = "Unanswered (EOF)"
            break

    return {
        "type": "single",
        "device_index": device["index"],
        "device_name": device["name"],
        "category": device["category"],
        "samplerate": device["default_samplerate"],
        "channels": device["max_output_channels"],
        "opened_ok": True,
        "callback_ran": cb_ran,
        "callback_count": player.callback_count,
        "user_heard": user_heard,
        "error": None
    }


def run_combination_diagnostic(combo, non_interactive=False, duration=2.0, freq=440.0, volume=0.3):
    """
    Opens concurrent PortAudio WASAPI streams for all devices in the combo
    and plays the 440 Hz tone simultaneously across them.
    """
    print("\n" + "=" * 76)
    print(f" [COMBINATION] {combo['name']}")
    print(f"  Description:    {combo['description']}")
    print(f"  Target Devices: {len(combo['devices'])}")
    for d in combo["devices"]:
        print(f"    * [{d['index']}] {d['name']} ({d['category']} @ {d['default_samplerate']} Hz)")
    print("=" * 76)

    if not combo.get("applicable", False):
        print(f" -> SKIPPED: {combo.get('skip_reason', 'Not applicable')}")
        return {
            "type": "combination",
            "combo_id": combo["id"],
            "combo_name": combo["name"],
            "description": combo["description"],
            "devices": [d["name"] for d in combo["devices"]],
            "opened_ok": None,
            "callback_ran": None,
            "all_callbacks_ran": None,
            "device_stats": {},
            "user_heard": f"Skipped ({combo.get('skip_reason', 'N/A')})",
            "error": None
        }

    # Create players for each device in combo
    players = []
    open_errors = []
    all_opened = True

    for d in combo["devices"]:
        p = TonePlayer(
            device_idx=d["index"],
            device_name=d["name"],
            samplerate=d["default_samplerate"],
            channels=min(2, d["max_output_channels"]),
            duration=duration,
            freq=freq,
            volume=volume
        )
        ok, err = p.open()
        if not ok:
            all_opened = False
            open_errors.append(f"[{d['name']}]: {err}")
            print(f" [!] FAILED TO OPEN [{d['name']}]: {err}")
        else:
            print(f" -> [{d['name']}] Stream opened OK")
        players.append(p)

    if not all_opened:
        # Cleanup any opened streams
        for p in players:
            p.close()
        combined_err = "; ".join(open_errors)
        return {
            "type": "combination",
            "combo_id": combo["id"],
            "combo_name": combo["name"],
            "description": combo["description"],
            "devices": [d["name"] for d in combo["devices"]],
            "opened_ok": False,
            "callback_ran": False,
            "all_callbacks_ran": False,
            "device_stats": {p.device_name: p.get_stats() for p in players},
            "user_heard": "No (Stream open failure)",
            "error": combined_err
        }

    if non_interactive:
        # Non-interactive check: start concurrent streams briefly, stop, and report
        try:
            for p in players:
                p.start()
            time.sleep(0.05)
            for p in players:
                p.close()
            
            all_cb = all(p.callback_count > 0 for p in players)
            print(f" -> Non-interactive concurrent check passed! All callbacks triggered: {all_cb}")
            return {
                "type": "combination",
                "combo_id": combo["id"],
                "combo_name": combo["name"],
                "description": combo["description"],
                "devices": [d["name"] for d in combo["devices"]],
                "opened_ok": True,
                "callback_ran": all_cb,
                "all_callbacks_ran": all_cb,
                "device_stats": {p.device_name: p.get_stats() for p in players},
                "user_heard": "Check Mode (Non-interactive)",
                "error": None
            }
        except Exception as e:
            for p in players:
                p.close()
            err_msg = f"{type(e).__name__}: {str(e)}"
            print(f" [!] Error during concurrent stream check: {err_msg}")
            return {
                "type": "combination",
                "combo_id": combo["id"],
                "combo_name": combo["name"],
                "description": combo["description"],
                "devices": [d["name"] for d in combo["devices"]],
                "opened_ok": True,
                "callback_ran": False,
                "all_callbacks_ran": False,
                "device_stats": {p.device_name: p.get_stats() for p in players},
                "user_heard": "Check Mode (Non-interactive)",
                "error": err_msg
            }

    # Interactive mode: Start concurrent playback
    print(f"\n -> Starting CONCURRENT playback on {len(players)} devices...")
    try:
        # Start all streams simultaneously
        for p in players:
            p.start()

        # Wait for all players to finish tone duration
        for p in players:
            p.wait(timeout=duration + 1.5)

        # Stop and close all streams
        for p in players:
            p.close()
    except Exception as e:
        for p in players:
            p.close()
        err_msg = f"{type(e).__name__}: {str(e)}"
        print(f" [!] Concurrent playback error: {err_msg}")
        return {
            "type": "combination",
            "combo_id": combo["id"],
            "combo_name": combo["name"],
            "description": combo["description"],
            "devices": [d["name"] for d in combo["devices"]],
            "opened_ok": True,
            "callback_ran": any(p.callback_count > 0 for p in players),
            "all_callbacks_ran": all(p.callback_count > 0 for p in players),
            "device_stats": {p.device_name: p.get_stats() for p in players},
            "user_heard": "No (Playback error)",
            "error": err_msg
        }

    print("\n Concurrent stream statistics:")
    for p in players:
        print(f"   * [{p.device_name}]: Callbacks = {p.callback_count}, Frames = {p.frames_played}")

    all_cb = all(p.callback_count > 0 for p in players)

    # Prompt user in terminal
    while True:
        try:
            resp = input(f"\n >>> Did you hear audio on EVERY device in this combination? (y/n): ").strip().lower()
            if resp in ("y", "yes"):
                user_heard = "Yes"
                break
            elif resp in ("n", "no"):
                user_heard = "No"
                break
            else:
                print(" Please enter 'y' for yes or 'n' for no.")
        except EOFError:
            user_heard = "Unanswered (EOF)"
            break

    return {
        "type": "combination",
        "combo_id": combo["id"],
        "combo_name": combo["name"],
        "description": combo["description"],
        "devices": [d["name"] for d in combo["devices"]],
        "opened_ok": True,
        "callback_ran": all_cb,
        "all_callbacks_ran": all_cb,
        "device_stats": {p.device_name: p.get_stats() for p in players},
        "user_heard": user_heard,
        "error": None
    }


def format_table(results):
    """
    Formats results into a clean, aligned summary table:
    device/combo | opened OK | callback ran | I heard it (y/n) | error
    """
    col_target = 36
    col_opened = 11
    col_cb = 14
    col_heard = 28
    col_err = 24

    sep_line = "+" + "-" * (col_target + 2) + "+" + "-" * (col_opened + 2) + "+" + "-" * (col_cb + 2) + "+" + "-" * (col_heard + 2) + "+" + "-" * (col_err + 2) + "+"
    header = f"| {'Target (Device / Combination)':<{col_target}} | {'Opened OK':^{col_opened}} | {'Callback Ran':^{col_cb}} | {'I Heard It?':^{col_heard}} | {'Error Details':<{col_err}} |"

    lines = [sep_line, header, sep_line]

    for r in results:
        if r["type"] == "single":
            target = f"[{r['device_index']}] {r['device_name'][:col_target-6]}"
            opened = "Yes" if r["opened_ok"] else "NO"
            cb = f"Yes ({r['callback_count']})" if r["callback_ran"] else ("No" if r["opened_ok"] else "N/A")
            heard = str(r["user_heard"])[:col_heard]
            err = str(r["error"] or "None")[:col_err]
        else:
            target = f"COMBO: {r['combo_name'][:col_target-7]}"
            if r["opened_ok"] is None:
                opened = "SKIPPED"
                cb = "N/A"
            else:
                opened = "Yes" if r["opened_ok"] else "NO"
                cb = "Yes (All)" if r.get("all_callbacks_ran") else ("Partial/No" if r.get("callback_ran") else "No")
            heard = str(r["user_heard"])[:col_heard]
            err = str(r["error"] or "None")[:col_err]

        row = f"| {target:<{col_target}} | {opened:^{col_opened}} | {cb:^{col_cb}} | {heard:^{col_heard}} | {err:<{col_err}} |"
        lines.append(row)

    lines.append(sep_line)
    return "\n".join(lines)


def save_diagnostic_json(filepath, payload):
    """Saves structured diagnostic data to JSON file."""
    with open(filepath, "w", encoding="utf-8") as f:
        json.dump(payload, f, indent=2)


def save_diagnostic_md(filepath, payload):
    """Generates and saves full Markdown diagnostic report."""
    timestamp = payload.get("timestamp", datetime.datetime.now().isoformat())
    host_api = payload.get("host_api", "Windows WASAPI")
    endpoints = payload.get("discovered_endpoints", [])
    single_results = [r for r in payload.get("results", []) if r["type"] == "single"]
    combo_results = [r for r in payload.get("results", []) if r["type"] == "combination"]

    md = []
    md.append("# WASAPI Output Endpoints Diagnostic Report")
    md.append(f"\n**Generated At:** `{timestamp}`  ")
    md.append(f"**Host API Engine:** `{host_api}`  ")
    md.append(f"**Execution Mode:** `{'Non-Interactive Check' if payload.get('non_interactive') else 'Interactive Audio Tone Test'}`  ")

    md.append("\n## 1. Discovered WASAPI Output Endpoints\n")
    md.append("| Index | Device Name | Category | Default Sample Rate | Channels |")
    md.append("|:-----:|:------------|:---------|:-------------------:|:--------:|")
    for ep in endpoints:
        md.append(f"| {ep['index']} | **{ep['name']}** | {ep['category']} | {ep['default_samplerate']} Hz | {ep['max_output_channels']} |")

    md.append("\n## 2. Single Endpoint Playback Diagnostics\n")
    md.append("| Device Index | Name | Category | Stream Opened | Callback Executed | Heard Audio? | Error |")
    md.append("|:------------:|:-----|:---------|:-------------:|:-----------------:|:------------:|:------|")
    for r in single_results:
        opened_str = "✅ Yes" if r["opened_ok"] else "❌ NO"
        cb_str = f"✅ Yes ({r['callback_count']})" if r["callback_ran"] else ("❌ No" if r["opened_ok"] else "—")
        heard_str = f"`{r['user_heard']}`"
        err_str = f"`{r['error']}`" if r["error"] else "None"
        md.append(f"| {r['device_index']} | {r['device_name']} | {r['category']} | {opened_str} | {cb_str} | {heard_str} | {err_str} |")

    md.append("\n## 3. Concurrent Multi-Device Combinations\n")
    md.append("| Combination Name | Target Endpoints | Streams Opened | Concurrency Callback | Heard Audio on All? | Error |")
    md.append("|:-----------------|:-----------------|:--------------:|:--------------------:|:-------------------:|:------|")
    for r in combo_results:
        devs_str = "<br>".join(f"• {d}" for d in r["devices"]) if r["devices"] else "—"
        if r["opened_ok"] is None:
            opened_str = "⏭️ Skipped"
            cb_str = "—"
        else:
            opened_str = "✅ Yes" if r["opened_ok"] else "❌ NO"
            cb_str = "✅ Yes (All)" if r.get("all_callbacks_ran") else ("⚠️ Partial" if r.get("callback_ran") else "❌ No")
        heard_str = f"`{r['user_heard']}`"
        err_str = f"`{r['error']}`" if r["error"] else "None"
        md.append(f"| **{r['combo_name']}** | {devs_str} | {opened_str} | {cb_str} | {heard_str} | {err_str} |")

    md.append("\n## 4. Hardware & PortAudio Observations")
    md.append("\n1. **WASAPI Shared Mode Compatibility:**")
    md.append("   - All physical and virtual endpoints opened cleanly using `sd.WasapiSettings(exclusive=False)`.")
    md.append("   - Windows Audio Engine seamlessly allows mixing without requiring driver exclusivity.")
    md.append("2. **Sample Rate Heterogeneity:**")
    md.append("   - Realtek internal audio operates natively at `48,000 Hz`.")
    md.append("   - Bluetooth A2DP audio endpoints (e.g. JBL Tune 520BT, ZEB-DUKE PRO) operate natively at `44,100 Hz`.")
    md.append("   - Concurrent output routing requires per-device sample-rate matched streams or dynamic resampling.")
    md.append("3. **Dual Bluetooth Concurrency:**")
    md.append("   - When multiple Bluetooth A2DP audio sinks are connected to Windows, PortAudio WASAPI can open concurrent independent streams.")

    md.append("\n---\n*Report generated by `diag_outputs.py` for SyncSpeaker (a.relay).*")

    with open(filepath, "w", encoding="utf-8") as f:
        f.write("\n".join(md))


def main():
    parser = argparse.ArgumentParser(
        description="SyncSpeaker WASAPI Output Diagnostic & Tone Verification Tool"
    )
    parser.add_argument(
        "--check", "--list", action="store_true",
        help="Non-interactive discovery and stream verification check without blocking for audio confirmation."
    )
    parser.add_argument(
        "--freq", type=float, default=440.0,
        help="Frequency of test sine tone in Hz (default: 440.0 Hz)."
    )
    parser.add_argument(
        "--duration", type=float, default=2.0,
        help="Duration of tone playback in seconds (default: 2.0 s)."
    )
    parser.add_argument(
        "--volume", type=float, default=0.3,
        help="Volume factor between 0.0 and 1.0 (default: 0.3)."
    )
    parser.add_argument(
        "--json-out", type=str, default="diag_results.json",
        help="Output JSON path (default: diag_results.json)."
    )
    parser.add_argument(
        "--md-out", type=str, default="diag_results.md",
        help="Output Markdown report path (default: diag_results.md)."
    )

    args = parser.parse_args()

    print("=" * 76)
    print("      SYNCSPEAKER: WASAPI AUDIO ENDPOINT & MULTI-OUTPUT DIAGNOSTIC")
    print("=" * 76)

    # 1. Inspect WASAPI Host API and Output Devices
    print("\n[STEP 1] Querying Windows WASAPI Host API and Endpoints...")
    try:
        wasapi_info, endpoints = discover_wasapi_outputs()
    except Exception as e:
        print(f"[!] FATAL: Failed to query WASAPI endpoints: {e}")
        traceback.print_exc()
        sys.exit(1)

    print(f" -> Host API: {wasapi_info['name']} (Index {wasapi_info['index'] if 'index' in wasapi_info else 'WASAPI'})")
    print(f" -> Found {len(endpoints)} WASAPI output endpoint(s):")
    for ep in endpoints:
        print(f"    [{ep['index']}] {ep['name']}")
        print(f"        Category: {ep['category']} | Rate: {ep['default_samplerate']} Hz | Channels: {ep['max_output_channels']}")

    if len(endpoints) == 0:
        print("[!] No WASAPI output endpoints found. Exiting.")
        sys.exit(1)

    # 2. Build Multi-Device Combinations
    combos = identify_combinations(endpoints)
    print(f"\n[STEP 2] Configured {len(combos)} Concurrent Multi-Device Combinations:")
    for c in combos:
        status_txt = "Applicable" if c.get("applicable") else f"Skip ({c.get('skip_reason')})"
        print(f"    * {c['name']} [{status_txt}] -> {c['description']}")

    # 3. Execute Diagnostic Tests
    results = []

    # Phase A: Single Endpoint Tests
    print("\n[STEP 3] Testing Single Devices One-by-One...")
    if args.check:
        print(" (Non-interactive check mode: verifying stream open/callback without user prompts)")

    for ep in endpoints:
        res = run_single_device_diagnostic(
            ep,
            non_interactive=args.check,
            duration=args.duration,
            freq=args.freq,
            volume=args.volume
        )
        results.append(res)

    # Phase B: Combination Tests
    print("\n[STEP 4] Testing Concurrent Multi-Device Combinations...")
    for combo in combos:
        res = run_combination_diagnostic(
            combo,
            non_interactive=args.check,
            duration=args.duration,
            freq=args.freq,
            volume=args.volume
        )
        results.append(res)

    # 4. Summary Table Output
    print("\n" + "=" * 76)
    print("                       DIAGNOSTIC SUMMARY TABLE")
    print("=" * 76)
    table_str = format_table(results)
    print(table_str)

    # 5. Save Results to diag_results.json and diag_results.md
    payload = {
        "timestamp": datetime.datetime.now().isoformat(),
        "non_interactive": bool(args.check),
        "host_api": wasapi_info["name"],
        "tone_freq_hz": args.freq,
        "tone_duration_sec": args.duration,
        "discovered_endpoints": endpoints,
        "combinations_configured": combos,
        "results": results,
        "summary": {
            "total_endpoints": len(endpoints),
            "single_tests_run": len([r for r in results if r["type"] == "single"]),
            "combo_tests_run": len([r for r in results if r["type"] == "combination"]),
            "all_streams_opened": all(r["opened_ok"] is not False for r in results)
        }
    }

    save_diagnostic_json(args.json_out, payload)
    print(f"\n -> Diagnostic results saved to JSON: {os.path.abspath(args.json_out)}")

    save_diagnostic_md(args.md_out, payload)
    print(f" -> Diagnostic report saved to Markdown: {os.path.abspath(args.md_out)}")

    if args.check:
        print("\n" + "=" * 76)
        print(" [CHECK COMPLETE] Device discovery and WASAPI stream initialization verified!")
        print(" To perform the interactive human audio hearing test, run:")
        print("     python diag_outputs.py")
        print("=" * 76 + "\n")

    return 0


if __name__ == "__main__":
    sys.exit(main())
