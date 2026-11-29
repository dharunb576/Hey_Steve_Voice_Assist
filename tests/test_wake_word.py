from __future__ import annotations

import json
import sys
import threading
import time
import types
import unittest
from unittest.mock import patch

import numpy as np

from speech.audio_engine import AudioEngine, AudioEngineConfig
from speech.wake_word import (
    OpenWakeWordBackend,
    VoskWakeWordBackend,
    WakeWordBackend,
    WakeWordConfig,
    WakeWordConfigurationError,
    WakeWordDetector,
    WakeWordEvent,
    WakeWordModelError,
    _phrase_present,
)
from tests.test_audio_engine import FakeInputStream, FakeSoundDeviceModule


class ScriptedBackend(WakeWordBackend):
    """Deterministic fake backend for testing WakeWordDetector lifecycle and events."""

    name = "scripted"

    def __init__(self, script: list[tuple[bool, float, dict]] | None = None, raise_on_call: int | None = None):
        self.script = list(script or [])
        self.raise_on_call = raise_on_call
        self.calls = 0
        self.resets = 0

    def process_chunk(self, chunk_int16: np.ndarray):
        self.calls += 1
        if self.raise_on_call is not None and self.calls == self.raise_on_call:
            raise RuntimeError("Simulated detector inference failure")
        if self.script:
            return self.script.pop(0)
        return False, 0.0, {}

    def reset(self) -> None:
        self.resets += 1


class WakeWordUnitTests(unittest.TestCase):
    def setUp(self):
        self.fake_sd = FakeSoundDeviceModule()
        self.sd_patcher = patch.dict(sys.modules, {"sounddevice": self.fake_sd})
        self.sd_patcher.start()

    def tearDown(self):
        self.sd_patcher.stop()

    def test_config_validation_and_sensitivity_mapping(self):
        cfg = WakeWordConfig(threshold=0.5, sensitivity=0.5)
        self.assertAlmostEqual(cfg.effective_threshold(), 0.5, places=4)

        high_sens = WakeWordConfig(threshold=0.5, sensitivity=0.9)
        low_sens = WakeWordConfig(threshold=0.5, sensitivity=0.1)
        self.assertLess(high_sens.effective_threshold(), 0.5)
        self.assertGreater(low_sens.effective_threshold(), 0.5)

        with self.assertRaises(WakeWordConfigurationError):
            WakeWordConfig(backend="invalid_backend").validate()
        with self.assertRaises(WakeWordConfigurationError):
            WakeWordConfig(threshold=0.0).validate()
        with self.assertRaises(WakeWordConfigurationError):
            WakeWordConfig(cooldown_seconds=-1.0).validate()

    def test_phrase_boundary_matching_avoids_false_substrings(self):
        self.assertTrue(_phrase_present("Hey Steve", "hey steve"))
        self.assertTrue(_phrase_present("ok hey steve open chrome", "hey steve"))
        self.assertFalse(_phrase_present("hey steven", "hey steve"))
        self.assertFalse(_phrase_present("they believe", "hey steve"))

    def test_detection_event_and_pre_wake_buffer_reuse_without_duplicate_stream(self):
        engine = AudioEngine(
            AudioEngineConfig(
                sample_rate=16000,
                chunk_size=512,
                buffer_seconds=3.0,
                enable_watchdog=False,
            )
        )
        backend = ScriptedBackend(
            script=[
                (False, 0.05, {}),
                (False, 0.10, {}),
                (True, 0.91, {"match_type": "partial", "text": "hey steve"}),
            ]
        )
        cfg = WakeWordConfig(
            backend="vosk",
            chunk_size=512,
            cooldown_seconds=1.0,
            pre_wake_audio_seconds=1.0,
        )
        detector = WakeWordDetector(config=cfg, audio_engine=engine, backend=backend)

        received: list[WakeWordEvent] = []
        detector.add_listener(received.append)

        engine.start()
        detector.start()
        try:
            # Verify Phase 2 stream is reused and no second InputStream was created.
            self.assertEqual(len(FakeInputStream.instances), 1)
            stream = FakeInputStream.instances[0]

            for i in range(3):
                stream.push_audio(np.full((512, 1), fill_value=100 + i, dtype=np.int16))

            event = detector.wait_for_wake_word(timeout=2.0)
            self.assertIsNotNone(event)
            self.assertTrue(event.detected)
            self.assertEqual(event.wake_word, "hey steve")
            self.assertAlmostEqual(event.confidence, 0.91, places=3)
            self.assertEqual(event.sample_rate, 16000)
            self.assertIsNotNone(event.pre_wake_audio)
            self.assertEqual(event.pre_wake_audio.dtype, np.int16)
            self.assertEqual(event.pre_wake_audio.size, 3 * 512)
            self.assertEqual(len(received), 1)
            self.assertEqual(len(FakeInputStream.instances), 1)
        finally:
            detector.stop()
            engine.stop()

    def test_cooldown_and_consecutive_hits_suppression(self):
        engine = AudioEngine(AudioEngineConfig(chunk_size=512, enable_watchdog=False))
        backend = ScriptedBackend(
            script=[
                (True, 0.90, {}),   # 1st hit: streak=1 (< consecutive_hits=2) -> ignored
                (True, 0.92, {}),   # 2nd hit: streak=2 -> triggers #1
                (True, 0.95, {}),   # within cooldown -> suppressed
                (True, 0.95, {}),   # within cooldown -> suppressed
            ]
        )
        cfg = WakeWordConfig(
            chunk_size=512,
            consecutive_hits=2,
            cooldown_seconds=0.3,
            pre_wake_audio_seconds=0.0,
        )
        detector = WakeWordDetector(config=cfg, audio_engine=engine, backend=backend)
        detector.start()
        try:
            stream = FakeInputStream.instances[-1]
            for _ in range(4):
                stream.push_audio(np.zeros((512, 1), dtype=np.int16))

            first = detector.wait_for_wake_word(timeout=1.5)
            self.assertIsNotNone(first)
            self.assertIsNone(detector.wait_for_wake_word(timeout=0.15))

            status = detector.get_status()
            self.assertEqual(status["detections_count"], 1)
            self.assertGreaterEqual(status["suppressed_cooldown_count"], 1)

            # Wait past cooldown and trigger again with 2 consecutive hits.
            time.sleep(0.35)
            backend.script.extend([(True, 0.88, {}), (True, 0.93, {})])
            stream.push_audio(np.zeros((512, 1), dtype=np.int16))
            stream.push_audio(np.zeros((512, 1), dtype=np.int16))
            second = detector.wait_for_wake_word(timeout=1.5)
            self.assertIsNotNone(second)
            self.assertEqual(detector.get_status()["detections_count"], 2)
        finally:
            detector.stop()

    def test_backend_and_listener_errors_do_not_crash_detector(self):
        engine = AudioEngine(AudioEngineConfig(chunk_size=512, enable_watchdog=False))
        backend = ScriptedBackend(
            script=[
                (True, 0.95, {}),  # call 1 -> triggers bad listener
                # call 2 -> raises RuntimeError (raise_on_call=2)
                (True, 0.96, {}),  # call 3 -> recovers and triggers good listener
            ],
            raise_on_call=2,
        )
        detector = WakeWordDetector(
            config=WakeWordConfig(chunk_size=512, cooldown_seconds=0.0, pre_wake_audio_seconds=0.0),
            audio_engine=engine,
            backend=backend,
        )
        good_events: list[WakeWordEvent] = []

        def broken_listener(_event):
            raise RuntimeError("Subscriber failure")

        detector.add_listener(broken_listener)
        detector.add_listener(good_events.append)
        detector.start()
        try:
            stream = FakeInputStream.instances[-1]
            for _ in range(3):
                stream.push_audio(np.zeros((512, 1), dtype=np.int16))
                time.sleep(0.03)

            deadline = time.monotonic() + 1.5
            while time.monotonic() < deadline and len(good_events) < 2:
                time.sleep(0.03)

            status = detector.get_status()
            self.assertTrue(detector.is_running)
            self.assertTrue(engine.is_running)
            self.assertEqual(status["detector_errors"], 1)
            self.assertIn("Simulated detector inference failure", status["last_error"])
            self.assertEqual(len(good_events), 2)
        finally:
            detector.stop()

    def test_openwakeword_backend_frames_512_chunks_into_1280_frames(self):
        class FakeOWWModel:
            def __init__(self, wakeword_models, inference_framework="onnx"):
                self.wakeword_models = wakeword_models
                self.inference_framework = inference_framework
                self.models = {"hey_steve": object()}
                self.frames_seen = []
                self.reset_calls = 0

            def predict(self, frame):
                self.frames_seen.append(frame.copy())
                # Trigger on second 1280-sample frame
                return {"hey_steve": 0.87 if len(self.frames_seen) == 2 else 0.02}

            def reset(self):
                self.reset_calls += 1

        fake_oww = types.ModuleType("openwakeword")
        fake_oww_model_mod = types.ModuleType("openwakeword.model")
        fake_oww_model_mod.Model = FakeOWWModel
        fake_oww.model = fake_oww_model_mod

        with patch.dict(
            sys.modules,
            {"openwakeword": fake_oww, "openwakeword.model": fake_oww_model_mod},
        ):
            cfg = WakeWordConfig(backend="openwakeword", model_path="hey_jarvis", threshold=0.5)
            backend = OpenWakeWordBackend(cfg)

            # 5 chunks of 512 samples = 2560 samples = exactly two 1280-sample frames.
            results = [backend.process_chunk(np.ones(512, dtype=np.int16)) for _ in range(5)]
            self.assertEqual([r[0] for r in results], [False, False, False, False, True])
            self.assertAlmostEqual(results[-1][1], 0.87, places=3)
            self.assertEqual(backend._model.inference_framework, "onnx")
            self.assertEqual(len(backend._model.frames_seen), 2)
            self.assertEqual(backend._model.frames_seen[0].shape, (1280,))
            self.assertEqual(backend._model.reset_calls, 1)

    def test_vosk_backend_silence_gate_and_keyword_detection(self):
        import tempfile
        from pathlib import Path

        class FakeKaldiRecognizer:
            def __init__(self, model, samplerate, grammar=None):
                self.grammar = json.loads(grammar) if grammar else None
                self.accept_calls = 0
                self.resets = 0

            def SetWords(self, enabled):
                pass

            def AcceptWaveform(self, data):
                self.accept_calls += 1
                return self.accept_calls == 2

            def PartialResult(self):
                return json.dumps({"partial": "hey"})

            def Result(self):
                return json.dumps({
                    "text": "hey steve",
                    "result": [
                        {"word": "hey", "conf": 0.91},
                        {"word": "steve", "conf": 0.89},
                    ],
                })

            def Reset(self):
                self.resets += 1

        fake_vosk = types.ModuleType("vosk")
        fake_vosk.SetLogLevel = lambda level: None
        fake_vosk.Model = lambda path: object()
        fake_vosk.KaldiRecognizer = FakeKaldiRecognizer

        with tempfile.TemporaryDirectory() as tmp_dir:
            with patch.dict(sys.modules, {"vosk": fake_vosk}):
                cfg = WakeWordConfig(
                    backend="vosk",
                    model_path=tmp_dir,
                    vad_pre_gate=True,
                    vad_rms_threshold=100.0,
                )
                backend = VoskWakeWordBackend(cfg)
                backend._last_speech_monotonic = time.monotonic() - 5.0

                # Digital silence should be gated out without calling AcceptWaveform.
                detected, _, meta = backend.process_chunk(np.zeros(512, dtype=np.int16))
                self.assertFalse(detected)
                self.assertTrue(meta.get("gated_silence"))
                self.assertEqual(backend._recognizer.accept_calls, 0)

                # Speech-level chunks pass gate and match "hey steve" on call 2.
                loud = np.full(512, 1000, dtype=np.int16)
                d1, _, _ = backend.process_chunk(loud)
                d2, conf2, meta2 = backend.process_chunk(loud)
                self.assertFalse(d1)
                self.assertTrue(d2)
                self.assertAlmostEqual(conf2, 0.89, places=3)
                self.assertEqual(meta2["match_type"], "final")

    def test_missing_model_raises_clear_wake_word_model_error(self):
        cfg = WakeWordConfig(backend="vosk", model_path="path/that/does/not/exist")
        fake_vosk = types.ModuleType("vosk")
        fake_vosk.SetLogLevel = lambda level: None
        fake_vosk.Model = lambda path: object()
        fake_vosk.KaldiRecognizer = lambda m, sr, g=None: object()
        with patch.dict(sys.modules, {"vosk": fake_vosk}):
            with self.assertRaises(WakeWordModelError):
                VoskWakeWordBackend(cfg)


if __name__ == "__main__":
    unittest.main()
