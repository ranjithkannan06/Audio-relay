# JBL & Diagnostics Root-Cause Analysis
1. **Endpoint Status**: WASAPI reports JBL as `DeviceState.Active` and default render endpoint (`AudioEngine.cs:320`), but its Bluetooth audio stream stalled.
2. **Stream Still Fed**: `AudioEngine.cs:306-308` pushes capture samples to all `_pipelines.Values` unconditionally without checking `IsRoutingActive` or device state.
3. **Underrun/Overflow Counting**: `AudioRingBuffer.cs:68,119` counts raw **float samples** (not frames or events). They keep counting while paused because capture still writes (`AudioEngine.cs:307`) and `OutputDevicePipeline.cs:317` reads ring buffer before checking `isGated` (line 326).
4. **Resample Clamp (1.00010x)**: `DriftCompensator.cs:11,29,51` clamps PPM to `[-100, +100]`. Fill at 17% vs 50% target gives error `-0.33 * 500 = -165 ppm`, clamped at `-100 ppm`. `Ratio = 48000 / (48000 * (1 - 100e-6)) = 1.00010x`. Proves buffer history had prolonged severe deficit (< 30%).
5. **Redmi "Playing" While Paused**: `OutputDevicePipeline.cs:145` sets `Playing` on init when `Info.Enabled=true`. `AudioEngine.cs:347` creates pipelines as enabled without checking `IsRoutingActive`. `SetEnabled(false)` (line 180) only sets `FadingOut`; UI maps state directly (`DeviceItemViewModel.cs:144`).
6. **Proposed Minimal Fixes (Apply None)**:
- **Stray 'True' [App]**: In `MainWindow.xaml:545`, remove local `Text="{Binding IsDiagnosticsExpanded...}"` so Style Triggers control header text.
- **Capture Push When Inactive [Core]**: In `AudioEngine.cs:306`, check `if (!IsRoutingActive) return;` before pushing audio to pipelines.
- **Gated State on Creation/Pause [Core]**: In `AudioEngine.cs:354`, initialize pipeline as gated if `!IsCableInputDefault`; in `OutputDevicePipeline.cs:145,183`, only enter `Playing` if routing active.
- **Gated Buffer Pull [Core]**: In `OutputDevicePipeline.cs:316-327`, move `isGated` check before `_ringBuffer.Read` to avoid draining ring buffer while paused.
- **Metric Units [Core]**: In `AudioRingBuffer.cs:68,119`, divide sample counts by channels (`/ 2`) to count audio frames instead of raw samples.
