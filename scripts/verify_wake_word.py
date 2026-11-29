"""Practical Windows verification & benchmark script for HEY STEVE Phase 3 Wake-Word Detection.

Examples:
    python scripts/verify_wake_word.py --download-vosk-model
    python scripts/verify_wake_word.py --listen
    python scripts/verify_wake_word.py --benchmark-seconds 20
    python scripts/verify_wake_word.py --backend openwakeword --model-path hey_jarvis --listen
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys
import time
import urllib.request
import zipfile

REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from config import DEFAULT_VOSK_MODEL_PATH, MODELS_DIR  # noqa: E402
from speech.audio_engine import AudioEngine, AudioEngineConfig  # noqa: E402
from speech.wake_word import (  # noqa: E402
    WakeWordConfig,
    WakeWordDetector,
    WakeWordEvent,
)

VOSK_SMALL_EN_URL = "https://alphacephei.com/vosk/models/vosk-model-small-en-us-0.15.zip"


def download_vosk_model() -> int:
    MODELS_DIR.mkdir(parents=True, exist_ok=True)
    if DEFAULT_VOSK_MODEL_PATH.is_dir():
        print(f"Vosk model already exists at: {DEFAULT_VOSK_MODEL_PATH}")
        return 0

    zip_path = MODELS_DIR / "vosk-model-small-en-us-0.15.zip"
    print(f"Downloading {VOSK_SMALL_EN_URL} -> {zip_path} ...")
    urllib.request.urlretrieve(VOSK_SMALL_EN_URL, zip_path)
    print("Extracting model archive...")
    with zipfile.ZipFile(zip_path, "r") as zf:
        zf.extractall(MODELS_DIR)
    zip_path.unlink(missing_ok=True)
    if not DEFAULT_VOSK_MODEL_PATH.is_dir():
        print("ERROR: Extraction completed, but expected model folder was not found.")
        return 1
    print(f"Vosk model ready at: {DEFAULT_VOSK_MODEL_PATH}")
    return 0


def download_openwakeword_models() -> int:
    try:
        import openwakeword.utils
    except ImportError:
        print(
            "openwakeword is not installed. Install with:\n"
            '  pip install --no-deps "openwakeword>=0.5.0"\n'
            "  pip install onnxruntime scikit-learn requests"
        )
        return 1

    print("Downloading openWakeWord pretrained ONNX models...")
    openwakeword.utils.download_models()
    print("openWakeWord models downloaded.")
    return 0


def _build_detector(args: argparse.Namespace) -> tuple[AudioEngine, WakeWordDetector]:
    device = int(args.device) if isinstance(args.device, str) and args.device.isdigit() else args.device
    audio_engine = AudioEngine(
        AudioEngineConfig(
            sample_rate=16000,
            channels=1,
            chunk_size=args.chunk_size,
            dtype="int16",
            buffer_seconds=4.0,
            device=device,
        )
    )
    wake_cfg = WakeWordConfig(
        backend=args.backend,
        phrase=args.phrase,
        model_path=args.model_path,
        threshold=args.threshold,
        sensitivity=args.sensitivity,
        cooldown_seconds=args.cooldown,
        consecutive_hits=args.consecutive_hits,
        chunk_size=args.chunk_size,
        pre_wake_audio_seconds=args.pre_wake_seconds,
        vad_pre_gate=not args.no_vad_gate,
        debug_logging=args.debug,
        device=device,
    )
    detector = WakeWordDetector(config=wake_cfg, audio_engine=audio_engine)
    return audio_engine, detector


def run_live(args: argparse.Namespace, duration_seconds: float | None) -> int:
    audio_engine, detector = _build_detector(args)

    def on_wake(event: WakeWordEvent) -> None:
        buf_sec = (
            event.pre_wake_audio.size / float(event.sample_rate)
            if event.pre_wake_audio is not None
            else 0.0
        )
        print(
            f"\n>>> WAKE WORD DETECTED! phrase='{event.wake_word}' | "
            f"backend={event.backend} | conf={event.confidence:.3f} | "
            f"latency={event.latency_ms:.2f}ms | pre_wake_buf={buf_sec:.2f}s <<<\n"
        )

    detector.add_listener(on_wake)
    # Start detector first so model loading finishes before PortAudio stream begins.
    detector.start()

    status0 = detector.get_status()
    dev = status0["audio_status"]["device"]
    print("\n=== Phase 3 Wake-Word Monitor ===")
    print(f"Backend:   {status0['backend']}")
    print(f"Phrase:    '{status0['phrase']}'")
    print(f"Mic:       [{dev['index']}] {dev['name']} ({dev['host_api']})")
    print(f"Threshold: {status0['threshold']} (effective={status0['effective_threshold']}, sensitivity={status0['sensitivity']})")
    print(f"Cooldown:  {status0['cooldown_seconds']}s | Chunk: {args.chunk_size} samples")
    if duration_seconds is None:
        print("Listening continuously... Say your wake phrase! Press Ctrl+C to stop.\n")
    else:
        print(f"Running for {duration_seconds:.1f}s (speak, test noise, or test similar phrases)...\n")

    start_time = time.monotonic()
    last_print = start_time
    try:
        while True:
            now = time.monotonic()
            if duration_seconds is not None and (now - start_time) >= duration_seconds:
                break
            if (now - last_print) >= 2.0:
                diag = detector.get_status()
                a = diag["audio_status"]
                print(
                    f"  t={diag['uptime_seconds']:5.1f}s | chunks={diag['chunks_processed']} | "
                    f"hits={diag['detections_count']} | cooled={diag['suppressed_cooldown_count']} | "
                    f"avg_lat={diag['avg_latency_ms']:.2f}ms (max={diag['max_latency_ms']:.2f}ms) | "
                    f"ovf={a['input_overflows']} drops={a['dropped_chunks']} | "
                    f"cpu={diag['cpu_percent']}% ram={diag['memory_mb']}MB"
                )
                last_print = now
            time.sleep(0.1)
    except KeyboardInterrupt:
        print("\nStopping wake-word monitor...")
    finally:
        final = detector.get_status()
        detector.stop()
        audio_engine.stop()

    a = final["audio_status"]
    print("\n=== Phase 3 Summary ===")
    print(f"  Chunks processed:    {final['chunks_processed']}")
    print(f"  Detections:          {final['detections_count']}")
    print(f"  Cooldown suppressed: {final['suppressed_cooldown_count']}")
    print(f"  Detector errors:     {final['detector_errors']}")
    print(f"  Avg / Max latency:   {final['avg_latency_ms']:.2f} ms / {final['max_latency_ms']:.2f} ms")
    print(f"  CPU / RAM:           {final['cpu_percent']}% / {final['memory_mb']} MB")
    print(f"  Audio overflows/drops: {a['input_overflows']} / {a['dropped_chunks']}")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify HEY STEVE Phase 3 Wake-Word Detection.")
    parser.add_argument("--download-vosk-model", action="store_true", help="Download vosk-model-small-en-us-0.15 into data/models/.")
    parser.add_argument("--download-openwakeword-models", action="store_true", help="Download default openWakeWord ONNX models.")
    parser.add_argument("--listen", action="store_true", help="Run continuous interactive wake-word listening until Ctrl+C.")
    parser.add_argument("--benchmark-seconds", type=float, default=0.0, help="Run timed benchmark and print CPU/RAM/latency metrics.")
    parser.add_argument("--backend", choices=("vosk", "openwakeword", "auto"), default="vosk")
    parser.add_argument("--phrase", default="hey steve", help="Wake phrase (for vosk or reporting).")
    parser.add_argument("--model-path", default=None, help="Path to Vosk dir, .onnx file, or openWakeWord pretrained name.")
    parser.add_argument("--device", default=None, help="Microphone device index or name substring.")
    parser.add_argument("--chunk-size", type=int, default=1024, help="Audio chunk size in samples (e.g. 512, 1024, 1280).")
    parser.add_argument("--threshold", type=float, default=0.5)
    parser.add_argument("--sensitivity", type=float, default=0.5)
    parser.add_argument("--cooldown", type=float, default=2.0)
    parser.add_argument("--consecutive-hits", type=int, default=1)
    parser.add_argument("--pre-wake-seconds", type=float, default=2.0)
    parser.add_argument("--no-vad-gate", action="store_true", help="Disable silence RMS pre-gate for Vosk.")
    parser.add_argument("--debug", action="store_true", help="Enable verbose debug logging.")
    args = parser.parse_args()

    logging.basicConfig(
        level=logging.DEBUG if args.debug else logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    if args.download_vosk_model:
        return download_vosk_model()
    if args.download_openwakeword_models:
        return download_openwakeword_models()
    if args.listen:
        return run_live(args, duration_seconds=None)
    if args.benchmark_seconds > 0:
        return run_live(args, duration_seconds=args.benchmark_seconds)

    parser.print_help()
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
