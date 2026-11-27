# HEY STEVE — Development Log

## Phase 1 baseline implementation
Status: Initial implementation prepared; not yet validated on the target Windows 11 laptop.

### Implemented in this package
- Modular command router and orchestration layer.
- Start Menu `.lnk` discovery, Windows App Paths lookup, and PATH fallback.
- Allowlisted website launcher and encoded Google search.
- Fixed Windows handlers for lock, sleep, shutdown, restart, cancel shutdown, and volume.
- Explicit confirmation gate for sleep, shutdown, and restart.
- Lazy one-shot Faster-Whisper speech recognition and microphone recording.
- Text mode that does not initialize speech dependencies or models.
- File + console logging.
- Unit tests for command routing and confirmation behavior.

### Not yet verified
- Actual Start Menu discovery and launching on target Windows profile.
- Windows lock and sleep behavior.
- Shutdown/restart/cancel-shutdown behavior.
- pycaw audio endpoint behavior and device compatibility.
- Microphone permissions, selected input device, and Faster-Whisper transcription.
- End-to-end latency on target laptop.

### Validation performed during packaging
- Source files and project structure generated.
- Unit tests are included; execute on Windows using the README command.
- This environment cannot execute Windows APIs or validate the laptop's microphone/GPU.

### Outstanding engineering improvements
- Add Windows integration tests using a dedicated opt-in test flag.
- Add a GUI/tray interface only if required later.
- Add robust fuzzy matching and a configurable application alias file after observing real Start Menu names.
- Consider running Faster-Whisper on CUDA only after validating the installed CUDA/cuDNN runtime; CPU int8 is the safe default.

## Phase 2 handoff
Keep `automation/` and `assistant/` independent of audio. A future wake-word/audio pipeline should produce recognized text and call `Assistant.handle(text)`. Do not move Windows action logic into the speech package.
