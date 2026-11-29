# HEY STEVE — Phase 1 & Phase 2

Windows 11 personal voice assistant foundation combining deterministic desktop automation (Phase 1) with a continuous, low-latency background microphone audio engine (Phase 2).

Wake-word detection ("Hey Steve"), continuous speech transcription, voice authentication, and LLM integration are deliberately excluded from Phase 2 and reserved for Phase 3+.

## Requirements
- Windows 11
- Python 3.11+ (tested on Python 3.12.0 in `.venv`)
- VS Code or PowerShell
- Working microphone (check Windows Settings -> Privacy & security -> Microphone)

## Setup (PowerShell)
```powershell
cd path\to\HEY-STEVE
py -3.11 -m venv .venv
.\.venv\Scripts\Activate.ps1
python -m pip install --upgrade pip
pip install -r requirements.txt
```
If PowerShell blocks activation, run:
```powershell
Set-ExecutionPolicy -Scope Process -ExecutionPolicy Bypass
.\.venv\Scripts\Activate.ps1
```

## Phase 1: Desktop Automation Modes

### Run text mode (default; no microphone/model initialization)
```powershell
python main.py
# or
python main.py --mode text
```

Try:
- `open Chrome`
- `launch VS Code`
- `open YouTube`
- `open Gmail`
- `search for Java DSA`
- `lock my laptop`
- `volume up`
- `mute`
- `cancel shutdown`

Type `help` for a short guide and `exit` to quit.

### Run one-shot voice test (Phase 1 legacy mode)
```powershell
python main.py --mode voice --record-seconds 5 --model base.en
```
The model downloads on first use. For a lighter/faster initial test use `tiny.en`.

### Safety
- Shutdown, restart, and sleep require typing exactly `YES` at the confirmation prompt.
- Lock Windows does not require confirmation.
- The router dispatches only known actions. It does not pass arbitrary text to PowerShell, CMD, or a shell.

---

## Phase 2: Continuous Audio Engine

### Architecture
The Phase 2 audio engine runs independently of `assistant/` and `automation/` inside the `speech/` package:
- `speech/audio_devices.py`: PortAudio device discovery (`list_input_devices`, `get_default_input_device`, `resolve_input_device`, `validate_input_settings`) and typed exceptions (`AudioEngineError`, `AudioConfigurationError`, `AudioDeviceError`, `AudioStreamError`).
- `speech/ring_buffer.py`: Thread-safe fixed-capacity NumPy circular buffer (`RingBuffer`) retaining the most recent 3–5 seconds (default 4.0s) of mono audio in chronological order, plus `convert_audio_dtype` for `int16`/`float32` scaling.
- `speech/audio_engine.py`: `AudioEngine` and `AudioEngineConfig` managing:
  - Persistent `sounddevice.InputStream` (16,000 Hz, mono, `int16`, configurable chunk size such as `512` or `1024`).
  - Minimal non-blocking PortAudio callback that copies mono audio frames and tracks status/overflows without logging or running AI inference in the callback thread.
  - Thread-safe bounded `queue.Queue` (`queue_max_chunks=100`) with oldest-chunk eviction on overflow and dropped-chunk counting.
  - Automatic hardware sample-rate fallback + off-callback resampler worker when a strict host API (e.g., Windows WASAPI) rejects 16,000 Hz natively.
  - Lifecycle control (`start()`, `stop()`, `restart()`) with duplicate-stream prevention and a lightweight watchdog thread for unexpected stream drops.
  - Lightweight runtime diagnostics (`get_status()`) including CPU and RSS memory via `psutil`.
- `speech/microphone.py`: Preserved untouched for Phase 1 `--mode voice` compatibility.

### Configuration
Defaults in `config.py` (overridable via environment variables or `AudioEngineConfig`):
- `HEY_STEVE_AUDIO_SAMPLE_RATE` (default `16000`)
- `HEY_STEVE_AUDIO_CHANNELS` (default `1`, mono enforced)
- `HEY_STEVE_AUDIO_DTYPE` (default `int16`)
- `HEY_STEVE_AUDIO_CHUNK_SIZE` (default `1024`)
- `HEY_STEVE_AUDIO_BUFFER_SECONDS` (default `4.0`)
- `HEY_STEVE_AUDIO_QUEUE_MAX_CHUNKS` (default `100`)
- `HEY_STEVE_AUDIO_DEVICE` (default unset -> Windows default input device; accepts device index or name substring)

### Microphone Selection & Diagnostics
List detected input devices:
```powershell
.\.venv\Scripts\python.exe scripts\verify_audio_engine.py --list-devices
```

Run live capture verification and 1-second diagnostics on the default microphone:
```powershell
.\.venv\Scripts\python.exe scripts\verify_audio_engine.py --duration 3 --monitor
```

Test a specific microphone index or name substring and chunk size (e.g., WASAPI device or `512` frames):
```powershell
.\.venv\Scripts\python.exe scripts\verify_audio_engine.py --device 15 --chunk-size 512 --duration 3 --monitor
```

Run an extended stability test (e.g., 30 seconds):
```powershell
.\.venv\Scripts\python.exe scripts\verify_audio_engine.py --stability-seconds 30 --monitor
```

### Diagnostics Fields (`AudioEngine.get_status()`)
- `running`, `stream_active`, `state` (`running` / `stopped` / `reconnecting` / `error`)
- `device` (`index`, `name`, `host_api`, `max_input_channels`, `default_samplerate`, `is_default_input`)
- `sample_rate`, `capture_sample_rate`, `resampling_active`, `channels`, `dtype`, `chunk_size`
- `buffer_seconds`, `buffer_available_seconds`, `buffer_available_samples`
- `callback_count`, `callback_errors`, `last_callback_error`, `input_overflows`, `last_stream_status`
- `dropped_chunks`, `queue_size`, `queue_maxsize`, `stream_restarts`, `last_stream_error`
- `uptime_seconds`, `cpu_percent`, `memory_mb`

## Tests
Run all automated unit tests (Phase 1 router/validation + Phase 2 mocked audio engine & ring buffer):
```powershell
.\.venv\Scripts\python.exe -m unittest discover -s tests -v
```

## Known Limitations (Phase 2)
- Physical USB/Bluetooth microphone hot-unplug behavior depends on Windows PortAudio host API driver reporting and should be verified manually if using external hot-pluggable mics.
- Some Windows WASAPI devices reject 16,000 Hz directly (e.g., 48,000 Hz native); `AudioEngine` handles this automatically via off-callback resampling unless `allow_sample_rate_fallback=False`.

---

## Phase 3: Wake-Word Detection ("Hey Steve")

### Engine Selection & Honest Model Support
Phase 3 (`speech/wake_word.py`) connects to Phase 2's `AudioEngine` (reusing the single persistent microphone stream) and supports two local, CPU-only, offline backends:
1. **`vosk` (Default for `"Hey Steve"` without custom training)**:
   - Uses `vosk` (`vosk-model-small-en-us-0.15`, ~40 MB) in full-vocabulary streaming mode with word-boundary phrase matching and an RMS silence pre-gate (`vad_pre_gate=True`).
   - Detects **"Hey Steve"** directly out of the box with zero custom model training, low idle CPU (~1.6%–3.1%), ~169 MB RAM, and no GPU usage.
2. **`openwakeword` (ONNX Runtime CPU backend)**:
   - Supports custom trained `.onnx` models (`data/models/hey_steve.onnx`) or built-in pretrained models (e.g. `hey_jarvis`, `hey_mycroft`, `alexa`).
   - **Important limitation**: `openWakeWord` does **not** ship a pretrained `"Hey Steve"` model. Unless you train and supply a custom `hey_steve.onnx`, `openwakeword` only detects its pretrained phrases (such as `"hey_jarvis"`).

### Installation & Model Setup (PowerShell)
```powershell
.\.venv\Scripts\Activate.ps1
pip install vosk scikit-learn requests
# On Python 3.12 Windows, install openWakeWord without tflite-runtime:
pip install --no-deps "openwakeword>=0.5.0"

# Download the offline Vosk English model (~40 MB) into data/models/:
.\.venv\Scripts\python.exe scripts\verify_wake_word.py --download-vosk-model

# Optional: download openWakeWord ONNX models:
.\.venv\Scripts\python.exe scripts\verify_wake_word.py --download-openwakeword-models
```

### Configuration (`config.py` / Environment Variables)
- `HEY_STEVE_WAKE_WORD_ENABLED` (default `true`)
- `HEY_STEVE_WAKE_WORD_BACKEND` (`vosk`, `openwakeword`, or `auto`; default `vosk`)
- `HEY_STEVE_WAKE_WORD_PHRASE` (default `hey steve`)
- `HEY_STEVE_WAKE_WORD_MODEL_PATH` (default `data/models/vosk-model-small-en-us-0.15` for Vosk, or `.onnx` / pretrained name for openWakeWord)
- `HEY_STEVE_WAKE_WORD_THRESHOLD` (default `0.5`) & `HEY_STEVE_WAKE_WORD_SENSITIVITY` (default `0.5`)
- `HEY_STEVE_WAKE_WORD_COOLDOWN_SECONDS` (default `2.0`)
- `HEY_STEVE_WAKE_WORD_CONSECUTIVE_HITS` (default `1`)
- `HEY_STEVE_WAKE_WORD_PRE_WAKE_SECONDS` (default `2.0` captured from Phase 2's `RingBuffer` only when triggered)
- `HEY_STEVE_WAKE_WORD_VAD_PRE_GATE` (default `true`) & `HEY_STEVE_WAKE_WORD_VAD_RMS_THRESHOLD` (default `120.0`)
- `HEY_STEVE_WAKE_WORD_DEBUG` (default `false`)

### Pre-Wake Buffer Strategy
During idle listening, no duplicate audio buffer is maintained. Only when `"Hey Steve"` is detected does `WakeWordDetector` copy the last `pre_wake_audio_seconds` (2.0s) from Phase 2's `RingBuffer` into `WakeWordEvent.pre_wake_audio`. Meanwhile `AudioEngine` keeps streaming post-wake speech continuously so Phase 4 can capture the command immediately without missing words.

### Manual Wake-Word Testing Commands
```powershell
# 1. Automated unit tests (Phase 1 + Phase 2 + Phase 3)
.\.venv\Scripts\python.exe -m unittest discover -s tests -v

# 2. Live interactive listening for "Hey Steve" (Vosk offline)
.\.venv\Scripts\python.exe scripts\verify_wake_word.py --listen

# 3. Live listening with debug partial transcripts & custom cooldown/sensitivity
.\.venv\Scripts\python.exe scripts\verify_wake_word.py --listen --cooldown 2.0 --sensitivity 0.5 --debug

# 4. Timed CPU/RAM/latency benchmark (e.g., 20 seconds)
.\.venv\Scripts\python.exe scripts\verify_wake_word.py --benchmark-seconds 20

# 5. Optional: test openWakeWord pretrained proxy model ("Hey Jarvis")
.\.venv\Scripts\python.exe scripts\verify_wake_word.py --backend openwakeword --model-path hey_jarvis --listen
```

### Troubleshooting
- **Model not found**: Run `.\.venv\Scripts\python.exe scripts\verify_wake_word.py --download-vosk-model`.
- **High room fan noise skipping/not triggering**: Lower or disable the RMS pre-gate (`--no-vad-gate` or tune `HEY_STEVE_WAKE_WORD_VAD_RMS_THRESHOLD`), or increase `--sensitivity 0.7`.
- **Repeated triggers on one phrase**: Increase `--cooldown 3.0` or `--consecutive-hits 2`.

### Phase 3 Status
Completed (wake-word event system ready; Phase 4 continuous Whisper transcription + command handoff not yet wired into `main.py`).
