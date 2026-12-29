# MultiAudio review and release checks

**Release assessment.** Windows and Linux have local test builds. The macOS implementation is a source preview. I reviewed the audio, UI, installer, settings and background execution paths. The automated tests cover part of this system. They cannot establish acoustic sync, long-term reliability or installer behavior on clean machines.

## Issues addressed

| Area | What could go wrong | Change |
| --- | --- | --- |
| Output selection | Names like Headphones and JBL also matched wired devices. A Linux stream could move to a different sink. | Windows matches active audio endpoint containers with Bluetooth PnP containers. Linux accepts BlueZ sink names and pins render streams. |
| Windows startup | Failure to construct the audio engine could silently show simulated devices. | Report startup failures. Simulation remains available to tests. |
| Windows capture | Start initialized capture twice. The recovery callback waited for a null capture even though the stopped object remained assigned. | Initialize from refresh once and recover only if the stopped capture still owns the slot. |
| Windows setup | A button with both Click and Command could invoke driver setup, rename, default switching or restoration twice. | Use one command per button. Run manual setup checks off the UI thread. |
| Timing | Windows accepted 1,000 ms while the engine capped delay at 500 ms. The previous 500 ms queue left no headroom for processing. | Validate finite input, align the UI to 500 ms and enlarge both rings. |
| Audio overflow | Oversized writes could exceed the Windows array bounds. The Linux retention calculation could discard the entire incoming block. | Retain the newest samples, count drops and test oversized writes on both platforms. |
| Memory and scheduling | Windows copied pipeline references on every capture callback, retained disconnected buffers and forced memory trimming when hidden. | Refresh the output snapshot on topology changes, release unplugged pipelines, reduce render scratch storage and pause hidden meters. |
| Preferences | Windows created a new save timer for every slider update and cleared the dirty flag before a successful write. Linux CLI commands could persist a changed restore preference. | Reuse the pending timer, clear dirty state after replacement and separate CLI shutdown behavior from stored settings. |
| Background operation | Startup options used different registry locations. A Linux window could disappear without an available tray. | Align current-user startup with minimized mode. On Linux without a tray, show the window at startup and quit on close. |
| Audio defaults | An explicit restore could trigger automatic switching back. Linux could redirect all audio to a virtual device before a speaker was selected. | Disable automatic reassertion on explicit restore. GUI startup on Linux leaves setup to the user. |
| Distribution | Build scripts killed processes by name. Setup opened inbound firewall access and checked driver certificate text without validating the file signature. | Remove process killing, use a loopback-only dashboard, verify Windows trust and check the publisher. |
| Layout | Both desktop windows had fixed widths and an obsolete wired-only profile could silence every Bluetooth output. | Add resizing, clearer empty states and local dashboard access. Migrate the old profile to Balanced on load. |

## Highest-priority remaining work

1. **Validate actual Bluetooth routing.** Test Windows classic Bluetooth and LE Audio, Linux BlueZ with PulseAudio and PipeWire, and two independent macOS devices. Custom sink names or missing Windows container metadata can exclude legitimate devices. Record which profiles and adapters support simultaneous streams. The app cannot make a disconnected device available.
2. **Handle loss of the last output.** Windows and Linux can continue feeding the virtual output with no audible destination. Decide whether to offer restoration or wait for reconnection. Automatic fallback to built-in speakers would violate the Bluetooth-only expectation.
3. **Exercise races and failure recovery.** Run a long playback test while changing delay, unplugging devices, sleeping and restarting the Linux audio daemon. Windows ring resets and delay changes still touch state from outside the normal producer and consumer. Linux monitor callbacks and stream control need thread-sanitizer coverage. The Linux monitor now retries a failed daemon connection. Verify stream recovery after a real daemon restart.
4. **Finish macOS validation and controls.** Build the Qt 6 app on a Mac and verify stacked output, device removal, default restoration and menu-bar behavior. Volume and mute require writable hardware properties. Verify grouped changes and delay in frames on multiple device models. The app does not provide the Windows pipeline counters. Test launch after a crash for stale aggregate devices.
5. **Verify installation and upgrades.** Test standard-user launch after elevation, login startup, VB-CABLE cancellation, upgrade with an existing driver, reboot, uninstall and previous-output restoration. The native Windows fallback was built here. The Inno Setup path still needs an independent run. Confirm signing and driver distribution terms before public release. Package Linux for target distributions and sign and notarize the Mac app.
6. **Improve diagnostics and performance evidence.** Replace remaining empty exception handlers with rate-limited, actionable errors. Avoid reporting an active virtual endpoint as proof that audio is audible. Measure idle CPU, resident memory, time to first sound, underruns and relative delay at 1, 2 and 4 outputs. No hardware benchmark or battery-life claim is justified yet.
7. **Complete dashboard testing.** Verify desktop and web changes bidirectionally during rapid edits and disconnects. Exercise rejected origins, expired tokens and server shutdown on all platforms. The Qt HTTP implementation handles a small set of browser requests. Keep it loopback-only. Test keyboard access, high contrast, text scaling and screen readers.

## Verification performed

- Windows solution compiled. All 69 MSTest cases passed on this Windows machine, including WPF layout at three widths and driver detection. Tests use temporary preferences and a separate registry key. Hardware-dependent tests can pass with no active Bluetooth outputs.
- The self-contained Windows application and native installer were published. Running the application with **--check-driver** returned 0 on this machine. This only verifies driver detection.
- Ubuntu under WSL built the Qt application. Both CTest targets passed, including eight native checks and a loopback server test that loads the page, rejects a missing token and handles an authorized JSON command.
- Checked the web layout at 1,120 and 390 CSS pixels with sample data. The speaker alignment estimator passed synthetic checks for silence, interference, delayed inverted signals and suggested offsets. No live Bluetooth playback or end-to-end installation was exercised. The native windows were not visually validated on all display scales.
- The extracted amd64 Debian package ran with Qt offscreen and an intentionally absent PulseAudio socket. A relaunch initially crashed with SIGPIPE. After removing the unused socket write, 30 launches returned successfully with the original process alive. Three RSS readings over 12 seconds were 41,804, 41,820 and 41,820 KiB. This short check does not test hardware recovery or long-term memory use.
- Headless Edge with sample devices issued the expected volume, delay, mute and enable commands. This tests browser interaction with a simulated server.
- No Apple SDK was available locally. The macOS build workflow was added but has not run.

## Manual acceptance test

Start at low volume. Connect speakers A and B along with a wired headset. Verify only A and B appear. Play a short spoken recording. Mute each output independently, adjust volume and add 50 ms delay from both control surfaces. Hide the window, disconnect and reconnect B, then resume after sleep. Confirm A stays audible, the wired headset never receives a routed stream, saved settings return and no duplicate cards appear. Quit from the tray and verify the dashboard stops and the previous output is restored when configured. Repeat after login and after upgrading.
