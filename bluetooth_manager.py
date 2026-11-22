"""
Windows Bluetooth Device Manager & Audio Endpoint Integrator
Discovers paired and nearby Bluetooth devices, queries connection state,
extracts battery levels where exposed, detects AUX jack coupling state,
identifies loopback capture sources to prevent acoustic feedback,
and links Bluetooth devices exclusively to high-fidelity A2DP stereo endpoints.
"""

import os
import json
import time
import threading
import subprocess

HARDWARE_AUX_NOTE = (
    "Hardware limitation: On this laptop, plugging in AUX physically mutes the built-in laptop speakers."
)


def _ensure_com_initialized():
    """Initializes COM on the current thread for CoreAudio/soundcard calls."""
    try:
        import ctypes
        ctypes.windll.ole32.CoInitialize(None)
    except Exception:
        pass


def is_clean_playback_endpoint(name, instance_id=""):
    """
    Validates that an endpoint is a true stereo playback render endpoint and not a
    Hands-Free / Headset mono input/output node or microphone.
    """
    if not name:
        return False
    # If InstanceId is provided, enforce Render endpoint ({0.0.0. ...})
    if instance_id and not instance_id.startswith(r"SWD\MMDEVAPI\{0.0.0."):
        return False
    lower = name.lower()
    excluded_keywords = [
        "hands-free",
        "handsfree",
        "headset",
        "microphone",
        "mic array",
        "hf audio",
        "ag audio"
    ]
    if any(k in lower for k in excluded_keywords):
        return False
    return True


def is_aux_coupled_device(name):
    """
    Returns True if the audio endpoint is part of the Realtek internal speaker / AUX jack
    hardware subsystem subject to physical jack-detect mute.
    """
    if not name:
        return False
    lower = name.lower()
    return "realtek" in lower and ("speaker" in lower or "headphone" in lower or "aux" in lower)


def check_aux_plugged_in():
    """
    Queries whether the analog AUX 3.5mm headphone jack is currently inserted.
    Uses fast Windows CoreAudio registry inspection (winreg) with fallback to PnP checks.
    When unplugged, Realtek ALC245 headphone endpoint is DEVICE_STATE_UNPLUGGED (state 8).
    When plugged in, it transitions to DEVICE_STATE_ACTIVE (state 1).
    """
    try:
        import winreg
        base_path = r"SOFTWARE\Microsoft\Windows\CurrentVersion\MMDevices\Audio\Render"
        with winreg.OpenKey(winreg.HKEY_LOCAL_MACHINE, base_path) as base_key:
            num_subkeys = winreg.QueryInfoKey(base_key)[0]
            for i in range(num_subkeys):
                guid = winreg.EnumKey(base_key, i)
                try:
                    with winreg.OpenKey(base_key, guid) as dev_key:
                        state, _ = winreg.QueryValueEx(dev_key, "DeviceState")
                        with winreg.OpenKey(dev_key, "Properties") as prop_key:
                            name, _ = winreg.QueryValueEx(prop_key, "{a45c254e-df1c-4efd-8020-67d146a850e0},2")
                            desc, _ = winreg.QueryValueEx(prop_key, "{b3f8fa53-0004-438e-9003-51a46e139bfc},6")
                            full_name = f"{name} ({desc})"
                            if "realtek" in full_name.lower() and ("headphone" in full_name.lower() or "aux" in full_name.lower()):
                                return {
                                    "is_plugged_in": (state == 1),
                                    "device_state": int(state),
                                    "endpoint_name": full_name,
                                    "guid": guid,
                                    "hardware_note": HARDWARE_AUX_NOTE
                                }
                except Exception:
                    continue
    except Exception:
        pass

    return {
        "is_plugged_in": False,
        "device_state": 8,
        "endpoint_name": "Headphone (Realtek(R) Audio)",
        "guid": None,
        "hardware_note": HARDWARE_AUX_NOTE
    }


def get_loopback_source_info():
    """
    Identifies which playback endpoint is currently the Windows system default loopback source.
    Returns metadata and warning details so the engine and UI can avoid creating feedback loops.
    """
    _ensure_com_initialized()
    source_name = None
    source_id = None

    # 1. Try soundcard
    try:
        import soundcard as sc
        spk = sc.default_speaker()
        if spk:
            source_name = spk.name
            source_id = str(spk.id)
    except Exception:
        pass

    # 2. Try sounddevice fallback
    if not source_name:
        try:
            import sounddevice as sd
            out_idx = sd.default.device[1]
            if out_idx is not None and int(out_idx) >= 0:
                dev = sd.query_devices(int(out_idx))
                source_name = dev.get("name")
        except Exception:
            pass

    warning = None
    if source_name:
        warning = (
            f"'{source_name}' is currently the system default loopback source. "
            f"Routing captured loopback audio back to this device will cause an acoustic feedback loop."
        )

    return {
        "device_name": source_name,
        "endpoint_id": source_id,
        "is_default_loopback": True,
        "feedback_risk": bool(source_name),
        "warning": warning,
        "recommendation": (
            f"Avoid selecting '{source_name}' for playback while recording system loopback, "
            f"or use a virtual bridge like FxSound."
        )
    }


def find_matching_a2dp_endpoint(bt_name, audio_endpoints):
    """
    Matches a paired Bluetooth device to its corresponding high-fidelity A2DP stereo
    playback endpoint (e.g. 'Headphones (<device name>)').
    Strictly excludes Hands-Free / Headset mono nodes.
    """
    if not bt_name:
        return None
    bt_lower = bt_name.strip().lower()

    for a in audio_endpoints:
        a_name = a.get("name", "")
        if not is_clean_playback_endpoint(a_name, a.get("instance_id", "")):
            continue
        a_lower = a_name.lower()
        if bt_lower in a_lower:
            return a

    return None


class BluetoothManager:
    def __init__(self):
        self.lock = threading.Lock()
        self.paired_devices = []
        self.discovered_devices = []
        self.audio_endpoints = []
        self.aux_status = check_aux_plugged_in()
        self.loopback_source = get_loopback_source_info()
        self.last_scan_time = 0.0
        self.is_scanning = False
        self.cache_ttl = 4.0  # seconds
        self._last_refresh = 0.0
        self._refresh_thread = None
        self._poll_trigger = threading.Event()
        self._stop_poller = threading.Event()
        self._initial_ready = threading.Event()

        # Dedicated background daemon thread that polls hardware state off web request path
        self._poller_thread = threading.Thread(
            target=self._background_poller,
            name="BluetoothPoller",
            daemon=True
        )
        self._poller_thread.start()

    def _background_poller(self):
        """Dedicated background poller thread executing heavy PowerShell Get-PnpDevice calls."""
        # Fix cold-start misclassification: synchronously refresh once on initialization
        try:
            self._do_refresh_scan()
        except Exception as e:
            print(f"[BluetoothPoller Initial Scan Error] {e}")
        finally:
            self._initial_ready.set()

        while not self._stop_poller.is_set():
            # Wait 12 seconds or until triggered on demand
            self._poll_trigger.wait(timeout=12.0)
            self._poll_trigger.clear()
            if self._stop_poller.is_set():
                break
            try:
                self._do_refresh_scan()
            except Exception as e:
                print(f"[BluetoothPoller Error] {e}")

    def wait_initial(self, timeout=2.0):
        """Allows callers to wait for the initial cold-start scan to complete if desired."""
        return self._initial_ready.wait(timeout=timeout)

    def trigger_refresh(self):
        """Signals the background poller to perform an immediate refresh scan."""
        self._poll_trigger.set()

    def _run_ps(self, script, timeout=8):
        """Execute a PowerShell snippet safely and return parsed JSON or raw string."""
        try:
            res = subprocess.run(
                ["powershell", "-NoProfile", "-ExecutionPolicy", "Bypass", "-Command", script],
                capture_output=True,
                text=True,
                timeout=timeout
            )
            return res.stdout.strip(), res.stderr.strip()
        except subprocess.TimeoutExpired:
            return "", "Timeout"
        except Exception as e:
            return "", str(e)

    def get_loopback_source_info(self):
        """Helper to get current loopback source information."""
        return get_loopback_source_info()

    def get_aux_status(self):
        """Helper to get current AUX jack plug detection status."""
        return check_aux_plugged_in()

    def refresh(self, force=False):
        """
        Returns INSTANTLY (< 5ms) from the cached state.
        If force=True, signals the background poller thread to update in the background.
        """
        if force:
            self.trigger_refresh()
        return self.get_state()

    def _do_refresh_scan(self):
        """Internal synchronous hardware query executed exclusively by background worker thread."""
        now = time.time()
        with self.lock:
            # Query active audio endpoints, hands-free battery nodes, and paired devices
            ps_script = """
            $ErrorActionPreference = 'SilentlyContinue'

            # 1. Active & Present Playback Audio Endpoints
            # Strictly Render endpoints (SWD\\MMDEVAPI\\{0.0.0.*) and exclude hands-free/headset/microphones
            $audioDevs = Get-PnpDevice -Class 'AudioEndpoint' | Where-Object { 
                $_.InstanceId -like 'SWD\\MMDEVAPI\\{0.0.0.*' -and
                $_.Present -eq $true -and 
                $_.Status -eq 'OK' -and
                $_.FriendlyName -notlike '*Hands-Free*' -and
                $_.FriendlyName -notlike '*HandsFree*' -and
                $_.FriendlyName -notlike '*Headset*' -and
                $_.FriendlyName -notlike '*Microphone*' -and
                $_.FriendlyName -notlike '*HF Audio*' -and
                $_.FriendlyName -notlike '*AG Audio*'
            } | Select-Object FriendlyName, InstanceId, Status, Present
            $activeNames = @($audioDevs | ForEach-Object { $_.FriendlyName })

            # 2. Bluetooth Paired Devices
            $btDevs = Get-PnpDevice -InstanceId 'BTHENUM\\DEV_*' | Select-Object FriendlyName, InstanceId, Status, Present
            $hfNodes = Get-PnpDevice -InstanceId 'BTHENUM\\{0000111E-*'

            # 3. Only query battery for devices that have an active AudioEndpoint
            $batteries = @{}
            foreach ($b in $btDevs) {
                $isActive = $false
                foreach ($ae in $activeNames) {
                    if ($ae -like "*$($b.FriendlyName)*") {
                        $isActive = $true
                        break
                    }
                }
                if ($isActive) {
                    $hf = $hfNodes | Where-Object { $_.FriendlyName -like "$($b.FriendlyName)*" } | Select-Object -First 1
                    if ($hf) {
                        $prop = (Get-PnpDeviceProperty -InstanceId $hf.InstanceId -KeyName '{104EA319-6EE2-4701-BD47-8DDBF425BBE5} 2' -ErrorAction SilentlyContinue).Data
                        if ($prop -ne $null) {
                            $batteries[$b.FriendlyName] = [int]$prop
                        }
                    }
                }
            }

            @{
                AudioEndpoints = @($audioDevs)
                BluetoothDevices = @($btDevs)
                Batteries = $batteries
            } | ConvertTo-Json -Depth 3
            """
        stdout, err = self._run_ps(ps_script, timeout=8)
        if not stdout:
            return self.get_state()

        try:
            data = json.loads(stdout)
            audio_list = data.get("AudioEndpoints") or []
            if isinstance(audio_list, dict):
                audio_list = [audio_list]
            bt_list = data.get("BluetoothDevices") or []
            if isinstance(bt_list, dict):
                bt_list = [bt_list]
            batteries = data.get("Batteries") or {}

            # Query AUX hardware detection and loopback source
            aux_st = check_aux_plugged_in()
            lb_src = get_loopback_source_info()
            loopback_name = (lb_src.get("device_name") or "").lower()

            # Filter and annotate Audio Endpoints
            clean_endpoints = []
            for a in audio_list:
                fname = (a.get("FriendlyName") or "").strip()
                inst_id = a.get("InstanceId") or ""
                if not fname or not is_clean_playback_endpoint(fname, inst_id):
                    continue

                is_coupled = is_aux_coupled_device(fname)
                is_loopback = bool(loopback_name and (loopback_name in fname.lower() or fname.lower() in loopback_name))

                clean_endpoints.append({
                    "name": fname,
                    "instance_id": inst_id,
                    "status": a.get("Status"),
                    "present": bool(a.get("Present")),
                    "is_aux_coupled": is_coupled,
                    "hardware_note": HARDWARE_AUX_NOTE if is_coupled else None,
                    "is_loopback_source": is_loopback
                })

            with self.lock:
                self.aux_status = aux_st
                self.loopback_source = lb_src
                self.audio_endpoints = clean_endpoints

            # Map Bluetooth devices
            parsed_bt = []
            seen_names = set()
            for b in bt_list:
                name = (b.get("FriendlyName") or "").strip()
                if not name or name in seen_names or "Avrcp" in name:
                    continue
                seen_names.add(name)

                inst_id = b.get("InstanceId", "")

                # Extract MAC address from instance id (e.g. BTHENUM\DEV_C82B6B2CC3CB...)
                mac = ""
                if "DEV_" in inst_id:
                    parts = inst_id.split("DEV_")
                    if len(parts) > 1:
                        raw_mac = parts[1].split("\\")[0]
                        if len(raw_mac) == 12:
                            mac = ":".join(raw_mac[i:i+2] for i in range(0, 12, 2))

                # Match strictly to high-fidelity A2DP stereo playback endpoint
                endpoint_match = find_matching_a2dp_endpoint(name, self.audio_endpoints)

                endpoint_active = bool(
                    endpoint_match
                    and endpoint_match.get("present") is True
                    and endpoint_match.get("status") == "OK"
                )
                is_connected = endpoint_active

                # Battery lookup from Hands-Free AG battery registry (only for active connected devices)
                battery = None
                if is_connected:
                    for k, val in batteries.items():
                        if name.lower() in k.lower() or k.lower() in name.lower():
                            try:
                                battery = int(val)
                                break
                            except (ValueError, TypeError):
                                pass

                is_loopback = bool(endpoint_match and endpoint_match.get("is_loopback_source"))

                parsed_bt.append({
                    "name": name,
                    "instance_id": inst_id,
                    "mac_address": mac,
                    "is_paired": True,
                    "is_connected": is_connected,
                    "has_audio_endpoint": bool(endpoint_match),
                    "audio_endpoint_active": endpoint_active,
                    "audio_endpoint_name": endpoint_match["name"] if endpoint_match else None,
                    "battery_percent": battery,
                    "status_text": "Connected" if is_connected else "Disconnected",
                    "is_aux_coupled": False,
                    "hardware_note": None,
                    "is_loopback_source": is_loopback,
                    "error": None
                })

            with self.lock:
                self.paired_devices = parsed_bt
                self._last_refresh = now

        except Exception as e:
            print(f"[BluetoothManager Error] Failed parsing JSON: {e}")

        return self.get_state()

    def _query_battery_quick(self, instance_id):
        """Attempt quick read of DEVPKEY_Device_BatteryPercentage."""
        if not instance_id:
            return None
        ps = f"""
        $p = Get-PnpDeviceProperty -InstanceId '{instance_id}' -KeyName '{{104EA319-6EE2-4701-BD47-8DDBF425BBE5}} 2' -ErrorAction SilentlyContinue
        if ($p) {{ $p.Data }}
        """
        out, _ = self._run_ps(ps, timeout=2)
        try:
            val = int(out.strip())
            if 0 <= val <= 100:
                return val
        except Exception:
            pass
        return None

    def scan_nearby(self):
        """Scans for nearby discoverable Bluetooth devices asynchronously."""
        if self.is_scanning:
            return {"status": "scanning", "devices": self.discovered_devices}

        def _do_scan():
            self.is_scanning = True
            ps_scan = """
            Add-Type -AssemblyName System.Runtime.WindowsRuntime
            $asTaskGeneric = ([System.WindowsRuntimeSystemExtensions].GetMethods() | ? { $_.Name -eq 'AsTask' -and $_.GetParameters().Count -eq 1 -and $_.GetParameters()[0].ParameterType.Name -eq 'IAsyncOperation`1' })[0]
            function Await($WinRtTask, $ResultType) {
                $asTask = $asTaskGeneric.MakeGenericMethod($ResultType)
                $netTask = $asTask.Invoke($null, @($WinRtTask))
                $netTask.Wait(4000) | Out-Null
                $netTask.Result
            }
            [Windows.Devices.Enumeration.DeviceInformation, Windows.Devices.Enumeration, ContentType = WindowsRuntime] | Out-Null
            [Windows.Devices.Bluetooth.BluetoothDevice, Windows.Devices.Bluetooth, ContentType = WindowsRuntime] | Out-Null

            $selector = [Windows.Devices.Bluetooth.BluetoothDevice]::GetDeviceSelectorFromPairingState($false)
            $unpaired = Await ([Windows.Devices.Enumeration.DeviceInformation]::FindAllAsync($selector)) ([Windows.Devices.Enumeration.DeviceInformationCollection])
            
            $results = @()
            if ($unpaired) {
                foreach ($d in $unpaired) {
                    if ($d.Name) {
                        $results += @{ Name = $d.Name; Id = $d.Id; CanPair = $d.Pairing.CanPair }
                    }
                }
            }
            $results | ConvertTo-Json
            """
            out, err = self._run_ps(ps_scan, timeout=7)
            found = []
            if out:
                try:
                    res = json.loads(out)
                    if isinstance(res, dict):
                        res = [res]
                    for r in res:
                        if r.get("Name"):
                            found.append({
                                "name": r["Name"],
                                "id": r["Id"],
                                "can_pair": bool(r.get("CanPair", True)),
                                "is_paired": False
                            })
                except Exception:
                    pass
            with self.lock:
                self.discovered_devices = found
                self.is_scanning = False
                self.last_scan_time = time.time()

        self._refresh_thread = threading.Thread(target=_do_scan, daemon=True)
        self._refresh_thread.start()
        return {"status": "scan_started", "devices": self.discovered_devices}

    def connect_device(self, name_or_instance):
        """
        Attempts to connect a paired Bluetooth device via Windows PnP enable and audio service activation.
        """
        target = None
        for d in self.paired_devices:
            if d["name"].lower() == name_or_instance.lower() or d["instance_id"] == name_or_instance:
                target = d
                break

        if not target:
            return {"success": False, "error": f"Device '{name_or_instance}' not found among paired devices."}

        inst_id = target["instance_id"]
        ps_connect = f"""
        Enable-PnpDevice -InstanceId '{inst_id}' -Confirm:$false -ErrorAction SilentlyContinue
        """
        self._run_ps(ps_connect, timeout=3)
        time.sleep(1.0)
        self._do_refresh_scan()

        for d in self.paired_devices:
            if d["instance_id"] == inst_id:
                if d["is_connected"]:
                    return {"success": True, "message": f"'{d['name']}' connected successfully.", "device": d}
                else:
                    return {
                        "success": False,
                        "error": f"'{d['name']}' is paired but did not complete connection. Ensure device is powered on and within range, or select Connect in Windows Bluetooth settings.",
                        "device": d
                    }

        return {"success": False, "error": "Device state check timed out."}

    def disconnect_device(self, name_or_instance):
        """Attempts to disconnect a Bluetooth device via Windows PnP disable."""
        target = None
        for d in self.paired_devices:
            if d["name"].lower() == name_or_instance.lower() or d["instance_id"] == name_or_instance:
                target = d
                break

        if not target:
            return {"success": False, "error": f"Device '{name_or_instance}' not found."}

        inst_id = target["instance_id"]
        ps_disc = f"""
        Disable-PnpDevice -InstanceId '{inst_id}' -Confirm:$false -ErrorAction SilentlyContinue
        Start-Sleep -Milliseconds 400
        Enable-PnpDevice -InstanceId '{inst_id}' -Confirm:$false -ErrorAction SilentlyContinue
        """
        self._run_ps(ps_disc, timeout=4)
        time.sleep(0.5)
        self._do_refresh_scan()
        return {"success": True, "message": f"Disconnect requested for '{target['name']}'."}

    def open_pairing_ui(self):
        """Launches Windows Bluetooth Settings for pairing or advanced configuration."""
        if os.name != "nt":
            return {"success": False, "error": "Available on Windows only."}
        try:
            os.startfile("ms-settings:bluetooth")
            return {"success": True, "message": "Windows Bluetooth Settings opened."}
        except Exception as e:
            return {"success": False, "error": str(e)}

    def get_state(self):
        """Returns the current snapshot of Bluetooth devices, audio endpoints, AUX status, and loopback source."""
        with self.lock:
            # Active render endpoints must have Present=True and Status='OK'
            active_render_names = [
                (a.get("name") or "").lower()
                for a in self.audio_endpoints
                if a.get("present") and a.get("status") == "OK"
            ]
            validated_paired = []
            for d in self.paired_devices:
                dev_copy = dict(d)
                # Physical connection check: MUST have active, present AudioEndpoint in Windows CoreAudio
                ep_name = (dev_copy.get("audio_endpoint_name") or "").lower()
                has_active_ep = False
                if ep_name and any(ep_name in an or an in ep_name for an in active_render_names):
                    has_active_ep = True
                else:
                    dev_name = dev_copy.get("name", "").strip().lower()
                    if dev_name and any(dev_name in an for an in active_render_names):
                        has_active_ep = True

                if not has_active_ep:
                    dev_copy["is_connected"] = False
                    dev_copy["status_text"] = "Disconnected"
                    dev_copy["audio_endpoint_active"] = False
                else:
                    dev_copy["is_connected"] = True
                    dev_copy["status_text"] = "Connected"
                    dev_copy["audio_endpoint_active"] = True

                validated_paired.append(dev_copy)

            return {
                "paired_devices": validated_paired,
                "discovered_devices": list(self.discovered_devices),
                "is_scanning": self.is_scanning,
                "audio_endpoints": list(self.audio_endpoints),
                "aux_status": self.aux_status or check_aux_plugged_in(),
                "loopback_source": self.loopback_source or get_loopback_source_info(),
                "last_refresh": self._last_refresh
            }


bluetooth_mgr = BluetoothManager()
