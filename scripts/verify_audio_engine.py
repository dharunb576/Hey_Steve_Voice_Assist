"""Practical Windows hardware verification script for HEY STEVE Phase 2 AudioEngine.

Run from the repository root with the virtual environment activated:
    python scripts/verify_audio_engine.py
    python scripts/verify_audio_engine.py --list-devices
    python scripts/verify_audio_engine.py --device 1 --chunk-size 512 --duration 5
    python scripts/verify_audio_engine.py --stability-seconds 30 --monitor
"""

from __future__ import annotations

import argparse
import logging
from pathlib import Path
import sys
import threading
import time

import numpy as np

# Ensure repository root is importable when invoked as `python scripts/verify_audio_engine.py`.
REPO_ROOT = Path(__file__).resolve().parent.parent
if str(REPO_ROOT) not in sys.path:
    sys.path.insert(0, str(REPO_ROOT))

from speech.audio_devices import (  # noqa: E402
    AudioConfigurationError,
    AudioDeviceError,
)
from speech.audio_engine import AudioEngine, AudioEngineConfig  # noqa: E402


def _print_header(title: str) -> None:
    print(f"\n=== {title} ===")


def _print_devices(engine: AudioEngine) -> None:
    devices = engine.list_devices()
    if not devices:
        print("No input devices found.")
        return
    for dev in devices:
        marker = " [DEFAULT]" if dev.is_default_input else ""
        print(
            f"  [{dev.index:>2}] {dev.name} | {dev.host_api} | "
            f"in_ch={dev.max_input_channels} | default_sr={int(dev.default_samplerate)} Hz{marker}"
        )


def _check_capture(
    label: str,
    config: AudioEngineConfig,
    capture_seconds: float,
    monitor: bool = False,
) -> dict:
    _print_header(label)
    engine = AudioEngine(config)
    chunks_received = 0
    total_samples = 0
    rms_values: list[float] = []

    engine.start()
    try:
        # Duplicate start must be prevented cleanly.
        engine.start()
        status_start = engine.get_status()
        assert status_start["running"], "Engine did not enter running state."
        assert status_start["channels"] == 1, f"Expected mono, got {status_start['channels']}"
        assert status_start["sample_rate"] == config.sample_rate

        deadline = time.monotonic() + capture_seconds
        last_report = time.monotonic()
        while time.monotonic() < deadline:
            chunk = engine.get_audio_chunk(timeout=0.25)
            if chunk is None:
                continue
            assert chunk.ndim == 1, f"Expected 1D mono chunk, got shape {chunk.shape}"
            assert chunk.shape[0] == config.chunk_size, (
                f"Expected chunk length {config.chunk_size}, got {chunk.shape[0]}"
            )
            assert str(chunk.dtype) == config.dtype, f"Expected {config.dtype}, got {chunk.dtype}"

            chunks_received += 1
            total_samples += chunk.shape[0]
            rms = float(np.sqrt(np.mean(chunk.astype(np.float32) ** 2)))
            rms_values.append(rms)

            if monitor and (time.monotonic() - last_report) >= 1.0:
                diag = engine.get_status()
                print(
                    f"  t={diag['uptime_seconds']:5.1f}s | chunks={chunks_received} | "
                    f"rms={rms:7.1f} | q={diag['queue_size']}/{diag['queue_maxsize']} | "
                    f"drops={diag['dropped_chunks']} | ovf={diag['input_overflows']} | "
                    f"cpu={diag['cpu_percent']}% | ram={diag['memory_mb']} MB"
                )
                last_report = time.monotonic()

        recent = engine.get_recent_audio(seconds=min(2.0, config.buffer_seconds))
        assert recent.ndim == 1 and recent.size > 0, "Rolling buffer returned empty audio."

        final_status = engine.get_status()
        print(
            f"  Device: [{final_status['device']['index']}] {final_status['device']['name']} "
            f"({final_status['device']['host_api']})"
        )
        print(
            f"  Target Rate: {final_status['sample_rate']} Hz | "
            f"Capture Rate: {final_status['capture_sample_rate']} Hz | "
            f"Resampling: {final_status['resampling_active']}"
        )
        print(
            f"  Chunks: {chunks_received} ({total_samples} samples) | "
            f"Recent buffer: {recent.size} samples ({final_status['buffer_available_seconds']}s)"
        )
        print(
            f"  Callbacks: {final_status['callback_count']} | "
            f"Callback Errors: {final_status['callback_errors']} | "
            f"Overflows: {final_status['input_overflows']} | "
            f"Dropped: {final_status['dropped_chunks']}"
        )
        print(
            f"  CPU: {final_status['cpu_percent']}% | Memory: {final_status['memory_mb']} MB | "
            f"Peak RMS: {max(rms_values, default=0.0):.1f}"
        )
        assert chunks_received > 0, "No audio chunks were captured from the microphone."
        return final_status
    finally:
        engine.stop()


def run_verification(args: argparse.Namespace) -> int:
    logging.basicConfig(
        level=logging.INFO,
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )

    probe_engine = AudioEngine()
    _print_header("Available Microphone Input Devices")
    _print_devices(probe_engine)
    if args.list_devices:
        return 0

    devices = probe_engine.list_devices()
    if not devices:
        print("FAIL: No microphone input devices detected.")
        return 1

    # 1. Default microphone test (or requested device)
    _check_capture(
        label=f"Continuous Capture Check (chunk_size={args.chunk_size})",
        config=AudioEngineConfig(
            device=args.device,
            sample_rate=16000,
            channels=1,
            chunk_size=args.chunk_size,
            buffer_seconds=4.0,
        ),
        capture_seconds=args.duration,
        monitor=args.monitor,
    )

    # 2. Alternate chunk size check (512 vs 1024)
    alt_chunk = 512 if args.chunk_size != 512 else 1024
    _check_capture(
        label=f"Alternate Chunk Size Check (chunk_size={alt_chunk})",
        config=AudioEngineConfig(
            device=args.device,
            sample_rate=16000,
            channels=1,
            chunk_size=alt_chunk,
            buffer_seconds=4.0,
        ),
        capture_seconds=1.5,
        monitor=False,
    )

    # 3. Start / Stop / Restart lifecycle & thread count stability
    _print_header("Start / Stop / Restart Lifecycle Check")
    threads_before = threading.active_count()
    lifecycle_engine = AudioEngine(
        AudioEngineConfig(device=args.device, chunk_size=args.chunk_size, buffer_seconds=4.0)
    )
    lifecycle_engine.start()
    time.sleep(0.5)
    lifecycle_engine.restart()
    time.sleep(0.5)
    lifecycle_engine.restart()
    time.sleep(0.5)
    diag_after_restart = lifecycle_engine.get_status()
    chunk_after_restart = lifecycle_engine.get_audio_chunk(timeout=1.0)
    assert chunk_after_restart is not None, "No audio received after restart."
    lifecycle_engine.stop()
    time.sleep(0.2)
    threads_after = threading.active_count()
    print(
        f"  Restarts: {diag_after_restart['stream_restarts']} | "
        f"Threads before={threads_before}, after stop={threads_after}"
    )

    # 4. Invalid device & strict unsupported sample rate checks
    _print_header("Invalid Device & Sample Rate Guard Check")
    try:
        AudioEngine(AudioEngineConfig(device=9999)).start()
        raise AssertionError("Expected AudioDeviceError for invalid device 9999.")
    except AudioDeviceError as exc:
        print(f"  Invalid device rejected cleanly: {exc}")

    try:
        AudioEngine(AudioEngineConfig(sample_rate=100)).start()
        raise AssertionError("Expected AudioConfigurationError for invalid sample rate 100.")
    except AudioConfigurationError as exc:
        print(f"  Invalid sample rate rejected cleanly: {exc}")

    # 5. Queue overflow & dropped chunk tracking on real hardware
    _print_header("Real-Stream Queue Overflow & Dropped Chunk Check")
    ovf_engine = AudioEngine(
        AudioEngineConfig(
            device=args.device,
            chunk_size=512,
            queue_max_chunks=2,
            buffer_seconds=3.0,
        )
    )
    ovf_engine.start()
    try:
        time.sleep(0.5)  # ~15 chunks produced while queue_max_chunks=2
        ovf_diag = ovf_engine.get_status()
        print(
            f"  Callbacks: {ovf_diag['callback_count']} | "
            f"Queue: {ovf_diag['queue_size']}/{ovf_diag['queue_maxsize']} | "
            f"Dropped chunks: {ovf_diag['dropped_chunks']}"
        )
        assert ovf_diag["dropped_chunks"] > 0, "Expected dropped_chunks > 0 when consumer is paused."
    finally:
        ovf_engine.stop()

    # 6. Optional extended stability run
    if args.stability_seconds > 0:
        _check_capture(
            label=f"Extended Stability Run ({args.stability_seconds}s)",
            config=AudioEngineConfig(
                device=args.device,
                sample_rate=16000,
                channels=1,
                chunk_size=args.chunk_size,
                buffer_seconds=4.0,
            ),
            capture_seconds=args.stability_seconds,
            monitor=True,
        )

    print("\nALL REQUESTED HARDWARE CHECKS PASSED.")
    return 0


def main() -> int:
    parser = argparse.ArgumentParser(description="Verify HEY STEVE Phase 2 AudioEngine on Windows.")
    parser.add_argument("--list-devices", action="store_true", help="List available input devices and exit.")
    parser.add_argument("--device", default=None, help="Input device index or substring (default: system default).")
    parser.add_argument("--chunk-size", type=int, default=1024, help="Audio chunk size in frames (e.g. 512, 1024).")
    parser.add_argument("--duration", type=float, default=3.0, help="Capture check duration in seconds.")
    parser.add_argument(
        "--stability-seconds",
        type=float,
        default=0.0,
        help="Optional extended stability capture duration in seconds (e.g. 30 or 60).",
    )
    parser.add_argument("--monitor", action="store_true", help="Print 1-second live diagnostics during capture.")
    args = parser.parse_args()
    if isinstance(args.device, str) and args.device.isdigit():
        args.device = int(args.device)
    return run_verification(args)


if __name__ == "__main__":
    raise SystemExit(main())
