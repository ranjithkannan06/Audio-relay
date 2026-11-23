| Control | UI Event | Endpoint/Socket | Server Handler | Callback Change | Audible Effect |
| :--- | :--- | :--- | :--- | :--- | :--- |
| Volume Slider & Number Input | input/change | POST /api/audio_outputs/configure | api_audio_outputs_configure | Scales buffer samples by volume factor | Continuous smooth volume level adjustment without glitch |
| Mute Toggle Button | click | POST /api/audio_outputs/configure | api_audio_outputs_configure | Sets stream cfg['muted'] zeroing callback buffer | Instant silence on device while keeping PortAudio stream warm |
| Delay Slider (0-500ms) & Number Box | input/change | POST /api/audio_outputs/configure | api_audio_outputs_configure | Shifts ring buffer offset pointer with silence padding/drain | Time-aligns wavefront to eliminate acoustic delay/echo |
| Test Tone Button | click | POST /api/audio_outputs/test | api_test_output | Opens 1s dedicated PortAudio stream playing 440Hz sine | Audible 1-second 440 Hz test beep played on targeted endpoint |
| Solo Play Button | click | POST /api/audio_outputs/configure | api_audio_outputs_configure | Unmutes target output and mutes all other active outputs | Device plays in isolation; re-clicking restores full mix |
| Re-calibrate Button | click | POST /api/latency/calibrate/play | api_calibrate_play | Emits chirp and applies matched-filter acoustic offset | Eliminates inter-device acoustic latency with sub-ms sync |
| Reset Button | click | POST /api/audio_outputs/reset | api_audio_outputs_reset | Tears down stuck stream, reinitializes COM, reopens stream | Restores glitched/frozen audio stream to clean continuous output |
| Confirm Audible Button | click | POST /api/audio_outputs/configure | api_audio_outputs_configure | Persists verified flag in engine state/settings | Validates audible verification badge without interrupting audio |
