# HEY STEVE — Development Log

## Phase 1 baseline implementation
Status: Core Windows automation foundation preserved.

### Implemented in Phase 1
- Modular command router and orchestration layer.
- Start Menu `.lnk` discovery, Windows App Paths lookup, and PATH fallback.
- Allowlisted website launcher and encoded Google search.
- Fixed Windows handlers for lock, sleep, shutdown, restart, cancel shutdown, and volume.
- Explicit confirmation gate for sleep, shutdown, and restart.
- Lazy one-shot Faster-Whisper speech recognition and microphone recording.
- Text mode that does not initialize speech dependencies or models.
- File + console logging.
- Unit tests for command routing and confirmation behavior.

---

## Phase 2 — Continuous Audio Engine
Status: Implemented and validated on Windows 11 hardware (`ASUS TUF Gaming A15`, Python 3.12 `.venv`).

### Implemented in Phase 2
- `speech/audio_devices.py`: PortAudio input device discovery, default/index/name selection, capability validation (`sd.check_input_settings`), and structured audio exceptions.
- `speech/ring_buffer.py`: Thread-safe circular `RingBuffer` retaining 3–5 seconds (default 4.0s) of mono PCM audio, plus `convert_audio_dtype`.
- `speech/audio_engine.py`: Continuous `AudioEngine` using `sounddevice.InputStream` (16 kHz preferred, mono, `int16`, configurable chunk size), non-blocking callback, bounded thread-safe `queue.Queue` with oldest-chunk eviction and dropped-chunk tracking, off-callback resampling fallback for strict WASAPI devices (e.g. 48 kHz -> 16 kHz), lifecycle management (`start`, `stop`, `restart`, duplicate-stream prevention), lightweight stream watchdog recovery, and `psutil` CPU/RAM diagnostics.
- `speech/__init__.py`: Public exports for Phase 3 integration.
- `config.py` & `requirements.txt`: Added Phase 2 audio configuration defaults (`AUDIO_*`) and `numpy`/`psutil` requirements while preserving Phase 1 settings and `speech/microphone.py`.
- `tests/test_audio_engine.py`: 14 unit tests covering RingBuffer and AudioEngine (mocked `sounddevice`).
- `scripts/verify_audio_engine.py`: Live Windows hardware verification script.

### Validation performed (Phase 2)
- Ran `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: 26/26 tests passed (12 Phase 1 + 14 Phase 2).
- Ran `.\.venv\Scripts\python.exe scripts\verify_audio_engine.py --duration 3 --stability-seconds 10 --monitor` on default device `[1] Microphone Array (Realtek(R) Au` (MME, native 16,000 Hz): passed with 0 callback errors, 0 overflows, 0 dropped chunks during active consumption, ~39.5 MB RAM, 0–3% CPU, and stable thread count across restarts.
- Ran `.\.venv\Scripts\python.exe scripts\verify_audio_engine.py --device 15 --duration 2 --monitor` on WASAPI device `[15] Microphone Array (Realtek(R) Audio)`: verified automatic fallback from rejected 16,000 Hz to 48,000 Hz capture with off-callback resampling to 16,000 Hz mono `int16` chunks.

### Notes / Hardware Findings
- `sounddevice.default.device` is a `_InputOutputPair` sequence object (not `list`/`tuple`), so indexing `[0]` is required rather than `isinstance(..., (list, tuple))`.
- Windows WASAPI `Microphone Array` (device 15) rejects 16,000 Hz natively (`PaErrorCode -9997`) and requires 48,000 Hz; off-callback `scipy.signal.resample_poly` (pre-loaded before stream start when resampling is active) handles this cleanly.
- Physical hot-unplug of an external USB/Bluetooth microphone during live streaming was simulated via mock stream failure/disappearance in unit tests; real physical unplug verification remains a manual hardware check.

## Phase 3 handoff
Connect the Phase 3 wake-word detector (e.g., `openWakeWord`) to `AudioEngine`:
1. Start `AudioEngine` with `sample_rate=16000`, `channels=1`, `dtype="int16"`, `chunk_size=1280` (80ms) or `512`/`1024` (with small frame accumulator).
2. Read chunks in a consumer thread via `engine.get_audio_chunk(timeout=0.2)` and feed them to the wake-word model.
3. On wake-word detection, optionally pull pre-wake audio context with `engine.get_recent_audio(seconds=...)`, capture the command utterance, transcribe via `SpeechRecognizer`, and pass the recognized text to `Assistant.handle(text)`.

---

## Phase 3 — Wake-Word Detection
Status: Implemented and verified locally on Windows 11 (`ASUS TUF Gaming A15`, Python 3.12 `.venv`).

### Implemented in Phase 3
- `speech/wake_word.py`: `WakeWordConfig`, `WakeWordEvent`, `WakeWordDetector`, `VoskWakeWordBackend`, `OpenWakeWordBackend`, and `create_wake_word_backend`.
- `config.py` & `speech/__init__.py`: Centralized `WAKE_WORD_*` settings and public exports.
- `tests/test_wake_word.py`: 8 unit tests covering config/sensitivity, word-boundary matching, Phase 2 `AudioEngine` stream reuse (single `InputStream`), `pre_wake_audio` snapshot, cooldown/consecutive-hit suppression, error containment, `openWakeWord` 1280-sample framing, and `Vosk` silence gating.
- `scripts/verify_wake_word.py`: Model downloader (`--download-vosk-model`, `--download-openwakeword-models`), interactive `--listen` tester, and `--benchmark-seconds` profiler.

### Engine Evaluation & Design Findings
- `openWakeWord` (`openwakeword 0.6.0` installed with `--no-deps` + `onnxruntime 1.32.0` + `scikit-learn`) works cleanly on Windows Python 3.12 CPU-only, but **does not ship a pretrained `"Hey Steve"` model** (confirmed via SAPI speech test: `hey_jarvis` triggered at `0.965`, while `"Hey Steve"` scored `0`).
- `vosk` (`vosk 0.3.45` + `vosk-model-small-en-us-0.15`) detects `"Hey Steve"` directly offline with zero custom training.
- Testing on synthesized 16 kHz SAPI speech showed that a cramped 2-word Vosk grammar `["hey steve", "[unk]"]` caused false positives on `"Hey Steven"` and `"Hey team, stay seated"`. Switching `VoskWakeWordBackend` to full-vocabulary mode (`KaldiRecognizer(model, 16000.0)`) with word-boundary matching and an RMS silence pre-gate achieved `100%` hit rate on `"Hey Steve"`, `"Hey Steve, open Google Chrome"`, and noisy `"Hey Steve"`, with `0` false triggers on `"Hey Steven"`, `"Hey team, stay seated"`, `"Hey Jarvis"`, and unrelated speech.
- Starting `WakeWordDetector` (loading the model) before opening the PortAudio stream eliminated the startup `ovf=1` overflow observed during early testing.

### Validation performed (Phase 3)
- `.\.venv\Scripts\python.exe -m unittest discover -s tests -v`: **34/34 tests passed** (12 Phase 1 + 14 Phase 2 + 8 Phase 3).
- SAPI 16 kHz speech test (`scratch/test_sapi_wakeword.py`): verified true positives, noisy phrase robustness, and false-activation rejection for Vosk (`"hey steve"`) and verified `openWakeWord` (`"hey_jarvis"`).
- Live mic 8s benchmark (`vosk`): `125` chunks, `avg=0.16 ms` (`max=0.40 ms`) gated silence latency, `1.6%–3.1%` CPU, `168.77 MB` RAM, `0` overflows, `0` drops.
- Live mic 8s benchmark (`openwakeword` `hey_jarvis`): `154` chunks, `avg=3.12 ms` (`max=10.91 ms`) latency, `4.7%–8.6%` CPU, `181.68 MB` RAM, `0` overflows, `0` drops.
- Live human voice in a noisy/fan room and multi-minute soak runs require manual execution via `scripts/verify_wake_word.py --listen`.

## Phase 4 handoff
Subscribe to `WakeWordDetector.add_listener()` or `wait_for_wake_word()`:
1. On `WakeWordEvent`, capture post-wake command audio from the already-running `AudioEngine.get_audio_chunk()` stream (using silence/VAD endpointing, optionally combined with `event.pre_wake_audio` if needed).
2. Transcribe the command utterance with `SpeechRecognizer` (Faster-Whisper) and pass the command text to `Assistant.handle(text)`.
3. Keep `WakeWordDetector` paused or rely on cooldown/state gating while Phase 4 records/executes the spoken command (and handles `"YES"` voice confirmation for sleep/shutdown/restart).
