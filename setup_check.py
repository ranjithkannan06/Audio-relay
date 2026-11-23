"""
Audio Setup & Virtual Routing Diagnostic Subsystem
Detects VB-CABLE installation, verifies Windows default playback routing,
determines capture mode (Virtual Cable vs Direct Loopback), checks direct speaker path isolation,
and provides step-by-step guidance for echo-free, low-latency audio relay.
"""

import os
import sys
import sounddevice as sd

try:
    import soundcard as sc
    SOUNDCARD_AVAILABLE = True
except ImportError:
    SOUNDCARD_AVAILABLE = False


def find_vbcable_endpoints():
    """
    Scans for VB-CABLE recording ("CABLE Output") and playback ("CABLE Input") endpoints.
    Returns:
        dict: {
            "cable_input_found": bool,
            "cable_output_found": bool,
            "cable_input_name": str or None,
            "cable_output_name": str or None,
            "cable_output_index": int or None,
            "is_installed": bool
        }
    """
    cable_in_found = False
    cable_out_found = False
    cable_in_name = None
    cable_out_name = None
    cable_out_idx = None

    try:
        raw = sd.query_devices()
        apis = sd.query_hostapis()
        for i, d in enumerate(raw):
            name = str(d.get("name", ""))
            name_lower = name.lower()
            max_in = int(d.get("max_input_channels", 0))
            max_out = int(d.get("max_output_channels", 0))

            # Playback endpoint: "CABLE Input"
            if max_out > 0:
                if "cable input" in name_lower or ("vb-audio" in name_lower and "input" in name_lower):
                    cable_in_found = True
                    if not cable_in_name:
                        cable_in_name = name

            # Recording endpoint: "CABLE Output" / "CABLE-A" / "VB-Audio"
            if max_in > 0:
                if "cable output" in name_lower or "cable-a" in name_lower or ("vb-audio" in name_lower and "output" in name_lower):
                    # Prefer WASAPI if available
                    hostapi_idx = d.get("hostapi", 0)
                    host_name = apis[hostapi_idx]["name"] if hostapi_idx < len(apis) else ""
                    if not cable_out_found or "wasapi" in host_name.lower():
                        cable_out_found = True
                        cable_out_name = name
                        cable_out_idx = i
    except Exception:
        pass

    # Secondary check with soundcard if needed
    if not (cable_in_found and cable_out_found) and SOUNDCARD_AVAILABLE:
        try:
            for s in sc.all_speakers():
                s_name = s.name.lower()
                if "cable input" in s_name or ("vb-audio" in s_name and "input" in s_name):
                    cable_in_found = True
                    if not cable_in_name:
                        cable_in_name = s.name
            for m in sc.all_microphones(include_loopback=True):
                m_name = m.name.lower()
                if "cable output" in m_name or "cable-a" in m_name or ("vb-audio" in m_name and "output" in m_name):
                    cable_out_found = True
                    if not cable_out_name:
                        cable_out_name = m.name
        except Exception:
            pass

    return {
        "cable_input_found": cable_in_found,
        "cable_output_found": cable_out_found,
        "cable_input_name": cable_in_name,
        "cable_output_name": cable_out_name,
        "cable_output_index": cable_out_idx,
        "is_installed": bool(cable_in_found and cable_out_found)
    }


def get_default_playback_device_name():
    """Returns the name of the active Windows default playback device."""
    default_name = "Unknown"
    try:
        out_idx = sd.default.device[1]
        if out_idx is not None and int(out_idx) >= 0:
            dev = sd.query_devices(int(out_idx))
            default_name = str(dev.get("name", "Unknown"))
    except Exception:
        pass

    if (default_name == "Unknown" or not default_name) and SOUNDCARD_AVAILABLE:
        try:
            spk = sc.default_speaker()
            if spk and spk.name:
                default_name = spk.name
        except Exception:
            pass

    return default_name


def run_setup_check(capture_running=None, capture_mode=None):
    """
    Executes comprehensive setup checks for Virtual Cable mode vs Direct Loopback.
    
    Returns:
        dict with exact keys:
        - vbcable_installed (bool): detects "CABLE Input" and "CABLE Output"
        - default_output_device (str): name of Windows default playback device
        - is_default_cable (bool): True if default output is "CABLE Input"
        - capture_mode (str): "virtual_cable" or "loopback_fallback"
        - capture_running (bool): is capture worker actively streaming
        - direct_path_blocked (bool): True if default output is virtual cable, preventing direct unattenuated speaker blast
        - guidance (str): step-by-step instructions if VB-CABLE is missing
    """
    endpoints = find_vbcable_endpoints()
    vbcable_installed = endpoints["is_installed"]

    default_output = get_default_playback_device_name()
    def_lower = default_output.lower()
    is_default_cable = bool("cable input" in def_lower or ("vb-audio" in def_lower and "input" in def_lower))

    direct_path_blocked = bool(is_default_cable)

    # Resolve capture running status
    if capture_running is None:
        try:
            import server
            capture_running = bool(getattr(server, "streaming_state", {}).get("is_streaming", False))
        except Exception:
            capture_running = False

    # Resolve capture mode
    if capture_mode is None:
        try:
            import server
            active_mode = getattr(server, "streaming_state", {}).get("capture_mode")
            if active_mode:
                capture_mode = active_mode
        except Exception:
            pass

    if capture_mode is None:
        if endpoints["cable_output_found"]:
            capture_mode = "virtual_cable"
        else:
            capture_mode = "loopback_fallback"

    # Generate step-by-step guidance
    if not vbcable_installed:
        guidance = (
            "VB-CABLE Virtual Audio Device is not detected.\n"
            "To isolate audio and prevent direct speaker echo:\n"
            "1. Download and install VB-CABLE Driver from https://vb-audio.com/Cable/\n"
            "2. Open Windows Sound Settings (or run 'mmsys.cpl') and set 'CABLE Input' as the Default Playback Device.\n"
            "3. Restart the application. Audio will route through the virtual cable with low latency."
        )
    elif not is_default_cable:
        guidance = (
            f"VB-CABLE is installed, but the Windows Default Playback Device is currently set to '{default_output}'.\n"
            "To isolate audio and block unattenuated speaker blast:\n"
            "1. Open Windows Sound Settings (or run 'mmsys.cpl').\n"
            "2. Set 'CABLE Input' as the Default Playback Device."
        )
    else:
        guidance = (
            "Virtual Cable Mode is fully configured and active. "
            "Windows default playback routes to 'CABLE Input', blocking direct speaker blast. "
            "WASAPI low-latency capture is active on 'CABLE Output'."
        )

    return {
        "vbcable_installed": vbcable_installed,
        "default_output_device": default_output,
        "is_default_cable": is_default_cable,
        "capture_mode": capture_mode,
        "capture_running": bool(capture_running),
        "direct_path_blocked": direct_path_blocked,
        "guidance": guidance,
    }


if __name__ == "__main__":
    import json
    res = run_setup_check()
    print(json.dumps(res, indent=2))
