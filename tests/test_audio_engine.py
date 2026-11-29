from __future__ import annotations

import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

import numpy as np

from speech.audio_devices import (
    AudioConfigurationError,
    AudioDeviceError,
    AudioStreamError,
)
from speech.audio_engine import AudioEngine, AudioEngineConfig
from speech.ring_buffer import RingBuffer, convert_audio_dtype


class FakePortAudioError(Exception):
    pass


class FakeInputStream:
    """Simulated sounddevice.InputStream supporting callback injection and fault simulation."""

    instances: list[FakeInputStream] = []

    def __init__(
        self,
        samplerate: float,
        blocksize: int,
        device: int,
        channels: int,
        dtype: str,
        latency: str | float,
        callback,
    ) -> None:
        self.samplerate = samplerate
        self.blocksize = blocksize
        self.device = device
        self.channels = channels
        self.dtype = dtype
        self.latency = latency
        self.callback = callback
        self.active = False
        self.stopped = True
        self.closed = False
        FakeInputStream.instances.append(self)

    def start(self) -> None:
        self.active = True
        self.stopped = False

    def stop(self) -> None:
        self.active = False
        self.stopped = True

    def close(self) -> None:
        self.active = False
        self.stopped = True
        self.closed = True

    def push_audio(self, samples: np.ndarray, status=None) -> None:
        arr = np.asarray(samples, dtype=self.dtype)
        if arr.ndim == 1:
            arr = arr.reshape(-1, 1)
        self.callback(arr, arr.shape[0], None, status)


class FakeSoundDeviceModule(types.ModuleType):
    """Minimal deterministic sounddevice mock for unit testing."""

    def __init__(self) -> None:
        super().__init__("sounddevice")
        self.PortAudioError = FakePortAudioError
        self.default = types.SimpleNamespace(device=[1, 2])
        self._devices = [
            {
                "name": "Output Speakers",
                "hostapi": 0,
                "max_input_channels": 0,
                "max_output_channels": 2,
                "default_samplerate": 48000.0,
                "default_low_input_latency": 0.0,
                "default_high_input_latency": 0.0,
            },
            {
                "name": "Default Laptop Mic",
                "hostapi": 0,
                "max_input_channels": 2,
                "max_output_channels": 0,
                "default_samplerate": 44100.0,
                "default_low_input_latency": 0.01,
                "default_high_input_latency": 0.09,
            },
            {
                "name": "USB Headset Mic",
                "hostapi": 1,
                "max_input_channels": 1,
                "max_output_channels": 0,
                "default_samplerate": 48000.0,
                "default_low_input_latency": 0.005,
                "default_high_input_latency": 0.02,
            },
        ]
        self._hostapis = [{"name": "MME"}, {"name": "Windows WASAPI"}]
        self.rejected_rates_by_device: dict[int, set[int]] = {
            2: {16000},  # USB Headset Mic in WASAPI rejects 16 kHz, accepts 48 kHz
        }
        self.start_error: Exception | None = None
        FakeInputStream.instances.clear()

    def _terminate(self) -> None:
        pass

    def _initialize(self) -> None:
        pass

    def query_devices(self):
        return list(self._devices)

    def query_hostapis(self):
        return list(self._hostapis)

    def check_input_settings(self, device=None, channels=1, dtype="int16", samplerate=16000.0):
        idx = self.default.device[0] if device is None else int(device)
        if idx < 0 or idx >= len(self._devices) or self._devices[idx]["max_input_channels"] <= 0:
            raise FakePortAudioError("Invalid input device")
        rate = int(round(float(samplerate)))
        if rate in self.rejected_rates_by_device.get(idx, set()):
            raise FakePortAudioError(f"Invalid sample rate {rate} [PaErrorCode -9997]")

    def InputStream(self, **kwargs):
        if self.start_error is not None:
            raise self.start_error
        return FakeInputStream(**kwargs)


class RingBufferTests(unittest.TestCase):
    def test_write_wraparound_and_chronological_read(self):
        rb = RingBuffer(capacity_samples=10, sample_rate=10, dtype="int16")
        rb.write(np.arange(1, 7, dtype=np.int16))
        rb.write(np.arange(7, 15, dtype=np.int16))  # total 14 samples; keeps 5..14

        self.assertEqual(rb.available_samples, 10)
        self.assertEqual(rb.total_written_samples, 14)
        np.testing.assert_array_equal(rb.read_recent(), np.arange(5, 15, dtype=np.int16))
        np.testing.assert_array_equal(rb.read_recent(num_samples=4), np.arange(11, 15, dtype=np.int16))
        np.testing.assert_array_equal(rb.read_recent(seconds=0.3), np.arange(12, 15, dtype=np.int16))

    def test_write_larger_than_capacity_keeps_latest(self):
        rb = RingBuffer(capacity_samples=5, sample_rate=16000, dtype="int16")
        rb.write(np.arange(20, dtype=np.int16))
        np.testing.assert_array_equal(rb.read_recent(), np.arange(15, 20, dtype=np.int16))

    def test_dtype_conversion(self):
        arr = np.array([-32768, 0, 32767], dtype=np.int16)
        f32 = convert_audio_dtype(arr, "float32")
        self.assertEqual(f32.dtype, np.float32)
        self.assertAlmostEqual(float(f32[0]), -1.0, places=4)
        self.assertAlmostEqual(float(f32[1]), 0.0, places=4)
        back = convert_audio_dtype(f32, "int16")
        self.assertEqual(back.dtype, np.int16)
        self.assertEqual(int(back[2]), 32767)


class AudioEngineTests(unittest.TestCase):
    def setUp(self):
        self.fake_sd = FakeSoundDeviceModule()
        self.sd_patcher = patch.dict(sys.modules, {"sounddevice": self.fake_sd})
        self.sd_patcher.start()

    def tearDown(self):
        self.sd_patcher.stop()

    def test_device_listing_and_default_selection(self):
        engine = AudioEngine(AudioEngineConfig(enable_watchdog=False))
        devices = engine.list_devices()
        self.assertEqual(len(devices), 2)
        self.assertEqual(devices[0].index, 1)
        self.assertTrue(devices[0].is_default_input)

        engine.start()
        try:
            status = engine.get_status()
            self.assertTrue(status["running"])
            self.assertEqual(status["device"]["index"], 1)
            self.assertEqual(status["sample_rate"], 16000)
            self.assertEqual(status["channels"], 1)
        finally:
            engine.stop()

    def test_specific_microphone_selection_and_resampling_fallback(self):
        cfg = AudioEngineConfig(
            device="USB Headset",
            sample_rate=16000,
            chunk_size=512,
            enable_watchdog=False,
        )
        engine = AudioEngine(cfg)
        engine.start()
        try:
            status = engine.get_status()
            self.assertEqual(status["device"]["index"], 2)
            self.assertEqual(status["sample_rate"], 16000)
            self.assertEqual(status["capture_sample_rate"], 48000)
            self.assertTrue(status["resampling_active"])

            stream = FakeInputStream.instances[-1]
            # Push 1536 samples at 48 kHz -> resamples to 512 samples at 16 kHz.
            tone = (np.sin(np.linspace(0, 2 * np.pi, 1536)) * 8000).astype(np.int16)
            stream.push_audio(tone)

            chunk = engine.get_audio_chunk(timeout=1.0)
            self.assertIsNotNone(chunk)
            self.assertEqual(chunk.shape, (512,))
            self.assertEqual(chunk.dtype, np.int16)
            self.assertGreater(engine.get_recent_audio().size, 0)
        finally:
            engine.stop()

    def test_strict_unsupported_sample_rate_rejected(self):
        cfg = AudioEngineConfig(
            device=2,
            sample_rate=16000,
            allow_sample_rate_fallback=False,
            enable_watchdog=False,
        )
        engine = AudioEngine(cfg)
        with self.assertRaises(AudioConfigurationError):
            engine.start()

    def test_invalid_config_and_invalid_device_rejected(self):
        with self.assertRaises(AudioConfigurationError):
            AudioEngine(AudioEngineConfig(channels=2))
        with self.assertRaises(AudioConfigurationError):
            AudioEngine(AudioEngineConfig(sample_rate=100))

        engine = AudioEngine(AudioEngineConfig(device=99, enable_watchdog=False))
        with self.assertRaises(AudioDeviceError):
            engine.start()

        engine_name = AudioEngine(AudioEngineConfig(device="NonExistentMic", enable_watchdog=False))
        with self.assertRaises(AudioDeviceError):
            engine_name.start()

    def test_continuous_capture_queue_and_rolling_buffer(self):
        cfg = AudioEngineConfig(
            sample_rate=16000,
            chunk_size=512,
            buffer_seconds=3.0,
            queue_max_chunks=10,
            enable_watchdog=False,
        )
        engine = AudioEngine(cfg)
        engine.start()
        try:
            stream = FakeInputStream.instances[-1]
            for i in range(5):
                samples = np.full((512, 1), fill_value=i + 1, dtype=np.int16)
                stream.push_audio(samples)

            for i in range(5):
                chunk = engine.get_audio_chunk(timeout=0.5)
                self.assertIsNotNone(chunk)
                self.assertEqual(chunk.ndim, 1)
                self.assertEqual(chunk.shape, (512,))
                self.assertEqual(chunk.dtype, np.int16)
                self.assertTrue(np.all(chunk == i + 1))

            recent = engine.get_recent_audio()
            self.assertEqual(recent.shape, (5 * 512,))
            self.assertEqual(int(recent[0]), 1)
            self.assertEqual(int(recent[-1]), 5)
        finally:
            engine.stop()

    def test_queue_overflow_and_dropped_chunk_tracking(self):
        cfg = AudioEngineConfig(
            chunk_size=512,
            queue_max_chunks=3,
            enable_watchdog=False,
        )
        engine = AudioEngine(cfg)
        engine.start()
        try:
            stream = FakeInputStream.instances[-1]
            for i in range(6):
                stream.push_audio(np.full((512, 1), fill_value=i, dtype=np.int16))

            status = engine.get_status()
            self.assertEqual(status["dropped_chunks"], 3)
            self.assertEqual(status["queue_size"], 3)

            # Oldest chunks were evicted, so chunks 3, 4, 5 remain.
            values = [int(engine.get_audio_chunk(block=False)[0]) for _ in range(3)]
            self.assertEqual(values, [3, 4, 5])
            self.assertIsNone(engine.get_audio_chunk(block=False))
        finally:
            engine.stop()

    def test_callback_error_and_overflow_status_handling(self):
        engine = AudioEngine(AudioEngineConfig(chunk_size=512, enable_watchdog=False))
        engine.start()
        try:
            stream = FakeInputStream.instances[-1]
            fake_status = types.SimpleNamespace(input_overflow=True)
            def _str():
                return "input overflow"
            fake_status.__str__ = lambda self=None: "input overflow"
            stream.push_audio(np.zeros((512, 1), dtype=np.int16), status=fake_status)

            # Inject bad callback input to verify callback exception containment.
            stream.callback(None, 512, None, None)

            status = engine.get_status()
            self.assertEqual(status["input_overflows"], 1)
            self.assertEqual(status["callback_errors"], 1)
            self.assertIsNotNone(status["last_callback_error"])
            self.assertTrue(engine.is_running)
        finally:
            engine.stop()

    def test_duplicate_start_and_clean_restart_without_thread_leak(self):
        engine = AudioEngine(AudioEngineConfig(chunk_size=512, watchdog_interval_seconds=0.1))
        base_threads = threading.active_count()
        engine.start()
        try:
            self.assertEqual(len(FakeInputStream.instances), 1)
            engine.start()  # Duplicate start must be ignored safely.
            self.assertEqual(len(FakeInputStream.instances), 1)

            threads_after_start = threading.active_count()
            engine.restart()
            engine.restart()
            self.assertEqual(len(FakeInputStream.instances), 3)
            self.assertTrue(FakeInputStream.instances[0].closed)
            self.assertTrue(FakeInputStream.instances[1].closed)
            self.assertTrue(FakeInputStream.instances[2].active)
            self.assertEqual(engine.get_status()["stream_restarts"], 2)
            self.assertLessEqual(threading.active_count(), threads_after_start)
        finally:
            engine.stop()

        time.sleep(0.05)
        self.assertFalse(engine.is_running)
        self.assertLessEqual(threading.active_count(), base_threads)

    def test_stream_disconnection_and_watchdog_recovery(self):
        cfg = AudioEngineConfig(
            chunk_size=512,
            watchdog_interval_seconds=0.05,
            stall_timeout_seconds=1.0,
            auto_restart_on_error=True,
        )
        engine = AudioEngine(cfg)
        engine.start()
        try:
            first_stream = FakeInputStream.instances[-1]
            # Simulate unexpected PortAudio stream drop / device glitch.
            first_stream.active = False
            first_stream.stopped = True

            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and engine.get_status()["stream_restarts"] < 1:
                time.sleep(0.05)

            status = engine.get_status()
            self.assertGreaterEqual(status["stream_restarts"], 1)
            self.assertEqual(status["state"], "running")
            self.assertTrue(FakeInputStream.instances[-1].active)

            # Now simulate permanent device disappearance.
            self.fake_sd._devices.pop(1)
            self.fake_sd.default.device = [-1, 2]
            current_stream = FakeInputStream.instances[-1]
            current_stream.active = False
            current_stream.stopped = True

            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and engine.get_status()["state"] != "error":
                time.sleep(0.05)

            status = engine.get_status()
            self.assertEqual(status["state"], "error")
            self.assertIn("Recovery failed", status["last_stream_error"])
        finally:
            engine.stop()

    def test_startup_failure_raises_audio_stream_error_and_cleans_up(self):
        self.fake_sd.start_error = RuntimeError("Device busy")
        engine = AudioEngine(AudioEngineConfig(enable_watchdog=False))
        with self.assertRaises(AudioStreamError):
            engine.start()
        self.assertFalse(engine.is_running)
        self.assertEqual(engine.get_status()["state"], "error")

    def test_diagnostics_include_cpu_and_memory(self):
        engine = AudioEngine(AudioEngineConfig(enable_watchdog=False))
        status = engine.get_status()
        self.assertIn("cpu_percent", status)
        self.assertIn("memory_mb", status)
        self.assertIsNotNone(status["memory_mb"])
        self.assertGreater(status["memory_mb"], 0.0)


if __name__ == "__main__":
    unittest.main()
