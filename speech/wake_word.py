from __future__ import annotations

from abc import ABC, abstractmethod
from dataclasses import asdict, dataclass, field
import json
import logging
from pathlib import Path
import queue
import re
import threading
import time
from typing import Any, Callable

import numpy as np

from config import (
    AUDIO_DEVICE,
    AUDIO_SAMPLE_RATE,
    DEFAULT_CUSTOM_WAKE_MODEL_PATH,
    DEFAULT_VOSK_MODEL_PATH,
    WAKE_WORD_BACKEND,
    WAKE_WORD_CHUNK_SIZE,
    WAKE_WORD_COOLDOWN_SECONDS,
    WAKE_WORD_CONSECUTIVE_HITS,
    WAKE_WORD_DEBUG,
    WAKE_WORD_ENABLED,
    WAKE_WORD_MODEL_PATH,
    WAKE_WORD_PHRASE,
    WAKE_WORD_PRE_WAKE_SECONDS,
    WAKE_WORD_SENSITIVITY,
    WAKE_WORD_THRESHOLD,
    WAKE_WORD_VAD_PRE_GATE,
    WAKE_WORD_VAD_RMS_THRESHOLD,
)
from speech.audio_engine import AudioEngine, AudioEngineConfig
from speech.ring_buffer import convert_audio_dtype

try:
    import psutil
except ImportError:  # pragma: no cover
    psutil = None

log = logging.getLogger(__name__)


class WakeWordError(RuntimeError):
    """Base exception for Phase 3 wake-word detection."""


class WakeWordConfigurationError(WakeWordError, ValueError):
    """Raised when wake-word configuration is invalid."""


class WakeWordModelError(WakeWordError):
    """Raised when the wake-word backend or model cannot be initialized."""


@dataclass(frozen=True)
class WakeWordEvent:
    """Event emitted when the configured wake phrase is detected."""

    detected: bool
    wake_word: str
    timestamp: float
    monotonic_time: float
    confidence: float
    backend: str
    latency_ms: float
    pre_wake_audio: np.ndarray | None = None
    sample_rate: int = AUDIO_SAMPLE_RATE
    metadata: dict[str, Any] = field(default_factory=dict)

    def to_dict(self, include_audio: bool = False) -> dict[str, Any]:
        payload = {
            "detected": self.detected,
            "wake_word": self.wake_word,
            "timestamp": self.timestamp,
            "monotonic_time": self.monotonic_time,
            "confidence": round(float(self.confidence), 4),
            "backend": self.backend,
            "latency_ms": round(float(self.latency_ms), 3),
            "sample_rate": self.sample_rate,
            "pre_wake_samples": int(self.pre_wake_audio.size) if self.pre_wake_audio is not None else 0,
            "metadata": dict(self.metadata),
        }
        if include_audio and self.pre_wake_audio is not None:
            payload["pre_wake_audio"] = self.pre_wake_audio
        return payload


@dataclass
class WakeWordConfig:
    """Centralized configuration for Phase 3 wake-word detection."""

    enabled: bool = WAKE_WORD_ENABLED
    backend: str = WAKE_WORD_BACKEND
    phrase: str = WAKE_WORD_PHRASE
    model_path: str | None = WAKE_WORD_MODEL_PATH
    threshold: float = WAKE_WORD_THRESHOLD
    sensitivity: float = WAKE_WORD_SENSITIVITY
    cooldown_seconds: float = WAKE_WORD_COOLDOWN_SECONDS
    consecutive_hits: int = WAKE_WORD_CONSECUTIVE_HITS
    chunk_size: int = WAKE_WORD_CHUNK_SIZE
    pre_wake_audio_seconds: float = WAKE_WORD_PRE_WAKE_SECONDS
    vad_pre_gate: bool = WAKE_WORD_VAD_PRE_GATE
    vad_rms_threshold: float = WAKE_WORD_VAD_RMS_THRESHOLD
    debug_logging: bool = WAKE_WORD_DEBUG
    device: int | str | None = AUDIO_DEVICE

    def effective_threshold(self) -> float:
        """Adjust base threshold smoothly by sensitivity (0.0..1.0; 0.5 is neutral)."""
        adjusted = self.threshold - (self.sensitivity - 0.5) * 0.3
        return float(min(0.98, max(0.05, adjusted)))

    def validate(self) -> None:
        if self.backend not in {"vosk", "openwakeword", "auto"}:
            raise WakeWordConfigurationError(
                f"Unsupported wake-word backend '{self.backend}'. Choose 'vosk', 'openwakeword', or 'auto'."
            )
        if not self.phrase or not self.phrase.strip():
            raise WakeWordConfigurationError("Wake-word phrase cannot be empty.")
        if not (0.0 < self.threshold <= 1.0):
            raise WakeWordConfigurationError("threshold must be in (0.0, 1.0].")
        if not (0.0 <= self.sensitivity <= 1.0):
            raise WakeWordConfigurationError("sensitivity must be in [0.0, 1.0].")
        if self.cooldown_seconds < 0.0:
            raise WakeWordConfigurationError("cooldown_seconds must be non-negative.")
        if self.consecutive_hits < 1:
            raise WakeWordConfigurationError("consecutive_hits must be at least 1.")
        if self.chunk_size < 64 or self.chunk_size > 65536:
            raise WakeWordConfigurationError("chunk_size must be between 64 and 65536.")
        if self.pre_wake_audio_seconds < 0.0:
            raise WakeWordConfigurationError("pre_wake_audio_seconds must be non-negative.")
        if self.vad_rms_threshold < 0.0:
            raise WakeWordConfigurationError("vad_rms_threshold must be non-negative.")


class WakeWordBackend(ABC):
    """Abstract local wake-word inference backend."""

    name: str = "base"

    @abstractmethod
    def process_chunk(self, chunk_int16: np.ndarray) -> tuple[bool, float, dict[str, Any]]:
        """Process a 1D int16 16 kHz mono audio chunk and return (detected, confidence, meta)."""

    @abstractmethod
    def reset(self) -> None:
        """Reset internal recognizer/model buffers after detection or cooldown."""

    def close(self) -> None:
        """Release any backend resources."""


def _normalize_text(text: str) -> str:
    return re.sub(r"\s+", " ", re.sub(r"[^a-z0-9\s]", " ", text.lower())).strip()


def _phrase_present(transcript: str, target_phrase: str) -> bool:
    norm_text = _normalize_text(transcript)
    norm_phrase = _normalize_text(target_phrase)
    if not norm_text or not norm_phrase:
        return False
    return bool(re.search(rf"(?:^|\s){re.escape(norm_phrase)}(?:\s|$)", norm_text))


class VoskWakeWordBackend(WakeWordBackend):
    """Offline CPU keyword spotter using Vosk grammar-constrained recognition."""

    name = "vosk"

    def __init__(self, config: WakeWordConfig) -> None:
        try:
            from vosk import KaldiRecognizer, Model, SetLogLevel
        except ImportError as exc:
            raise WakeWordModelError(
                "vosk is not installed. Install it with: pip install vosk"
            ) from exc

        model_dir = Path(config.model_path) if config.model_path else DEFAULT_VOSK_MODEL_PATH
        if not model_dir.is_dir():
            raise WakeWordModelError(
                f"Vosk model directory not found at '{model_dir}'. "
                "Download 'vosk-model-small-en-us-0.15' using: "
                "python scripts/verify_wake_word.py --download-vosk-model"
            )

        self._config = config
        self._phrase = _normalize_text(config.phrase)
        self._effective_threshold = config.effective_threshold()
        self._sample_rate = AUDIO_SAMPLE_RATE
        self._last_speech_monotonic = 0.0
        self._hangover_seconds = 0.8

        SetLogLevel(-1)
        self._model = Model(str(model_dir))
        # Full-vocabulary mode prevents out-of-vocabulary speech (e.g. "Hey Steven",
        # "Hey team") from being forced onto the target wake phrase.
        self._recognizer = KaldiRecognizer(self._model, float(self._sample_rate))
        if hasattr(self._recognizer, "SetWords"):
            self._recognizer.SetWords(True)
        self._model_dir = str(model_dir)

    def process_chunk(self, chunk_int16: np.ndarray) -> tuple[bool, float, dict[str, Any]]:
        if chunk_int16.size == 0:
            return False, 0.0, {}

        rms = float(np.sqrt(np.mean(chunk_int16.astype(np.float32) ** 2)))
        now = time.monotonic()

        if self._config.vad_pre_gate:
            if rms >= self._config.vad_rms_threshold:
                self._last_speech_monotonic = now
            elif (now - self._last_speech_monotonic) > self._hangover_seconds:
                return False, 0.0, {"gated_silence": True, "rms": round(rms, 2)}

        pcm_bytes = np.ascontiguousarray(chunk_int16, dtype=np.int16).tobytes()
        is_final = self._recognizer.AcceptWaveform(pcm_bytes)

        if is_final:
            payload = json.loads(self._recognizer.Result() or "{}")
            text = str(payload.get("text", "")).strip()
            words = payload.get("result") or []
            if _phrase_present(text, self._phrase):
                confs = [
                    float(w["conf"])
                    for w in words
                    if isinstance(w, dict) and "conf" in w and w.get("word") != "[unk]"
                ]
                confidence = min(confs) if confs else 0.85
                self._recognizer.Reset()
                return (
                    confidence >= self._effective_threshold,
                    confidence,
                    {"match_type": "final", "text": text, "rms": round(rms, 2)},
                )
            return False, 0.0, {"match_type": "final", "text": text, "rms": round(rms, 2)}

        partial_payload = json.loads(self._recognizer.PartialResult() or "{}")
        partial_text = str(partial_payload.get("partial", "")).strip()
        if _phrase_present(partial_text, self._phrase):
            confidence = 0.80
            self._recognizer.Reset()
            return (
                confidence >= self._effective_threshold,
                confidence,
                {"match_type": "partial", "text": partial_text, "rms": round(rms, 2)},
            )

        return False, 0.0, {"match_type": "partial", "text": partial_text, "rms": round(rms, 2)}

    def reset(self) -> None:
        self._recognizer.Reset()


class OpenWakeWordBackend(WakeWordBackend):
    """Lightweight CPU ONNX wake-word detector using openWakeWord."""

    name = "openwakeword"
    FRAME_SAMPLES = 1280  # 80 ms at 16,000 Hz required by openWakeWord

    def __init__(self, config: WakeWordConfig) -> None:
        try:
            from openwakeword.model import Model as OWWModel
        except ImportError as exc:
            raise WakeWordModelError(
                "openwakeword is not installed. On Python 3.12 Windows install via: "
                "pip install --no-deps openwakeword>=0.5.0 && pip install onnxruntime scikit-learn requests"
            ) from exc

        self._config = config
        self._effective_threshold = config.effective_threshold()
        self._pending = np.empty(0, dtype=np.int16)

        model_spec = config.model_path
        if not model_spec:
            if DEFAULT_CUSTOM_WAKE_MODEL_PATH.is_file():
                model_spec = str(DEFAULT_CUSTOM_WAKE_MODEL_PATH)
            else:
                raise WakeWordModelError(
                    f"No openWakeWord model specified and custom model '{DEFAULT_CUSTOM_WAKE_MODEL_PATH}' "
                    "was not found. openWakeWord does not ship a pretrained 'Hey Steve' model; "
                    "either provide a trained .onnx path, pass a pretrained model name (e.g. 'hey_jarvis'), "
                    "or use the 'vosk' backend for direct 'Hey Steve' detection."
                )

        spec_path = Path(model_spec)
        if model_spec.endswith((".onnx", ".tflite")) and not spec_path.is_file():
            raise WakeWordModelError(f"Wake-word model file not found: {model_spec}")

        try:
            self._model = OWWModel(
                wakeword_models=[model_spec],
                inference_framework="onnx",
            )
        except Exception as exc:
            raise WakeWordModelError(
                f"Failed to load openWakeWord model '{model_spec}': {exc}"
            ) from exc

        self._model_keys = list(self._model.models.keys())

    def process_chunk(self, chunk_int16: np.ndarray) -> tuple[bool, float, dict[str, Any]]:
        arr = np.ascontiguousarray(chunk_int16, dtype=np.int16).reshape(-1)
        if arr.size == 0:
            return False, 0.0, {}

        self._pending = arr if self._pending.size == 0 else np.concatenate((self._pending, arr))

        best_score = 0.0
        best_label = ""
        frames_processed = 0

        while self._pending.size >= self.FRAME_SAMPLES:
            frame = self._pending[: self.FRAME_SAMPLES]
            self._pending = self._pending[self.FRAME_SAMPLES :]
            scores = self._model.predict(frame)
            frames_processed += 1
            for label, score in scores.items():
                val = float(score)
                if val > best_score:
                    best_score = val
                    best_label = str(label)

        if frames_processed == 0:
            return False, 0.0, {"buffered_samples": int(self._pending.size)}

        detected = best_score >= self._effective_threshold
        if detected:
            self.reset()
        return (
            detected,
            best_score,
            {"model_label": best_label, "frames_processed": frames_processed},
        )

    def reset(self) -> None:
        self._pending = np.empty(0, dtype=np.int16)
        if hasattr(self._model, "reset"):
            self._model.reset()


def create_wake_word_backend(config: WakeWordConfig) -> WakeWordBackend:
    """Factory resolving the requested local wake-word backend."""
    backend = config.backend
    if backend == "auto":
        if config.model_path and str(config.model_path).endswith(".onnx"):
            backend = "openwakeword"
        elif DEFAULT_CUSTOM_WAKE_MODEL_PATH.is_file():
            backend = "openwakeword"
        else:
            backend = "vosk"

    if backend == "vosk":
        return VoskWakeWordBackend(config)
    if backend == "openwakeword":
        return OpenWakeWordBackend(config)
    raise WakeWordConfigurationError(f"Unsupported backend: {backend}")


WakeWordCallback = Callable[[WakeWordEvent], None]


class WakeWordDetector:
    """Continuous background wake-word detector wired to Phase 2's AudioEngine."""

    def __init__(
        self,
        config: WakeWordConfig | None = None,
        audio_engine: AudioEngine | None = None,
        backend: WakeWordBackend | None = None,
    ) -> None:
        self.config = config or WakeWordConfig()
        self.config.validate()

        if audio_engine is not None:
            self._audio_engine = audio_engine
            self._owns_audio_engine = False
        else:
            self._audio_engine = AudioEngine(
                AudioEngineConfig(
                    sample_rate=AUDIO_SAMPLE_RATE,
                    channels=1,
                    chunk_size=self.config.chunk_size,
                    dtype="int16",
                    device=self.config.device,
                )
            )
            self._owns_audio_engine = True

        self._backend = backend
        self._lifecycle_lock = threading.RLock()
        self._metrics_lock = threading.Lock()
        self._callbacks_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._worker_thread: threading.Thread | None = None

        self._callbacks: list[WakeWordCallback] = []
        self._event_queue: queue.Queue[WakeWordEvent] = queue.Queue(maxsize=32)

        self._running = False
        self._started_at_monotonic: float | None = None
        self._last_trigger_monotonic: float = -1e9
        self._hit_streak: int = 0

        # Diagnostics
        self._chunks_processed: int = 0
        self._detections_count: int = 0
        self._suppressed_cooldown_count: int = 0
        self._detector_errors: int = 0
        self._last_error: str | None = None
        self._last_event: WakeWordEvent | None = None
        self._total_latency_ms: float = 0.0
        self._max_latency_ms: float = 0.0

        self._process = self._init_process_handle()

    @staticmethod
    def _init_process_handle():
        if psutil is None:
            return None
        try:
            proc = psutil.Process()
            proc.cpu_percent(interval=None)
            return proc
        except Exception:
            return None

    def __enter__(self) -> WakeWordDetector:
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()

    @property
    def is_running(self) -> bool:
        with self._lifecycle_lock:
            return self._running

    @property
    def audio_engine(self) -> AudioEngine:
        return self._audio_engine

    def add_listener(self, callback: WakeWordCallback) -> None:
        """Register a callback invoked whenever the wake word triggers."""
        with self._callbacks_lock:
            if callback not in self._callbacks:
                self._callbacks.append(callback)

    def remove_listener(self, callback: WakeWordCallback) -> None:
        with self._callbacks_lock:
            if callback in self._callbacks:
                self._callbacks.remove(callback)

    def start(self) -> None:
        """Start wake-word monitoring without duplicating Phase 2's microphone stream."""
        with self._lifecycle_lock:
            if not self.config.enabled:
                log.info("WakeWordDetector is disabled by configuration.")
                return

            if self._running:
                log.warning("WakeWordDetector.start() ignored: already running.")
                return

            self.config.validate()
            if self._backend is None:
                self._backend = create_wake_word_backend(self.config)

            self._stop_event.clear()
            self._hit_streak = 0

            if not self._audio_engine.is_running:
                self._audio_engine.start()

            self._running = True
            self._started_at_monotonic = time.monotonic()
            self._worker_thread = threading.Thread(
                target=self._detection_loop,
                name="HeySteveWakeWordListener",
                daemon=True,
            )
            self._worker_thread.start()
            log.info(
                "WakeWordDetector started | backend=%s | phrase='%s' | threshold=%.2f (eff=%.2f) | cooldown=%.1fs",
                self._backend.name,
                self.config.phrase,
                self.config.threshold,
                self.config.effective_threshold(),
                self.config.cooldown_seconds,
            )

    def stop(self) -> None:
        """Stop wake-word listener and clean up owned audio engine resources."""
        with self._lifecycle_lock:
            self._stop_event.set()
            self._running = False
            worker = self._worker_thread
            self._worker_thread = None

        if worker is not None and worker.is_alive() and worker is not threading.current_thread():
            worker.join(timeout=2.0)

        if self._owns_audio_engine:
            self._audio_engine.stop()

        if self._backend is not None:
            try:
                self._backend.reset()
            except Exception:
                pass
        log.info("WakeWordDetector stopped.")

    def wait_for_wake_word(self, timeout: float | None = None) -> WakeWordEvent | None:
        """Block until a wake-word event is emitted or timeout expires."""
        try:
            return self._event_queue.get(timeout=timeout)
        except queue.Empty:
            return None

    def poll_event(self) -> WakeWordEvent | None:
        """Non-blocking retrieval of the next pending wake-word event."""
        try:
            return self._event_queue.get_nowait()
        except queue.Empty:
            return None

    def get_status(self) -> dict[str, Any]:
        """Return lightweight runtime diagnostics for Phase 3 and Phase 2."""
        with self._lifecycle_lock:
            running = self._running
            started_at = self._started_at_monotonic
            backend_name = self._backend.name if self._backend is not None else self.config.backend

        with self._metrics_lock:
            chunks = self._chunks_processed
            detections = self._detections_count
            suppressed = self._suppressed_cooldown_count
            errors = self._detector_errors
            last_error = self._last_error
            last_event = self._last_event.to_dict() if self._last_event else None
            avg_latency = (self._total_latency_ms / chunks) if chunks > 0 else 0.0
            max_latency = self._max_latency_ms

        cpu_percent: float | None = None
        memory_mb: float | None = None
        if self._process is not None:
            try:
                cpu_percent = round(float(self._process.cpu_percent(interval=None)), 2)
                memory_mb = round(self._process.memory_info().rss / (1024 * 1024), 2)
            except Exception:
                pass

        uptime = (
            round(max(0.0, time.monotonic() - started_at), 2)
            if running and started_at is not None
            else 0.0
        )

        return {
            "running": running,
            "enabled": self.config.enabled,
            "backend": backend_name,
            "phrase": self.config.phrase,
            "model_path": self.config.model_path,
            "threshold": self.config.threshold,
            "sensitivity": self.config.sensitivity,
            "effective_threshold": round(self.config.effective_threshold(), 4),
            "cooldown_seconds": self.config.cooldown_seconds,
            "consecutive_hits": self.config.consecutive_hits,
            "chunks_processed": chunks,
            "detections_count": detections,
            "suppressed_cooldown_count": suppressed,
            "detector_errors": errors,
            "last_error": last_error,
            "last_event": last_event,
            "avg_latency_ms": round(avg_latency, 3),
            "max_latency_ms": round(max_latency, 3),
            "uptime_seconds": uptime,
            "cpu_percent": cpu_percent,
            "memory_mb": memory_mb,
            "audio_status": self._audio_engine.get_status(),
        }

    def _detection_loop(self) -> None:
        while not self._stop_event.is_set():
            chunk = self._audio_engine.get_audio_chunk(timeout=0.15, block=True)
            if chunk is None:
                continue

            t0 = time.perf_counter()
            try:
                if chunk.dtype != np.int16:
                    chunk = convert_audio_dtype(chunk, np.int16)
                detected, confidence, meta = self._backend.process_chunk(chunk)  # type: ignore[union-attr]
            except Exception as exc:
                log.exception("Wake-word backend inference error")
                with self._metrics_lock:
                    self._detector_errors += 1
                    self._last_error = f"{type(exc).__name__}: {exc}"
                continue
            elapsed_ms = (time.perf_counter() - t0) * 1000.0

            with self._metrics_lock:
                self._chunks_processed += 1
                self._total_latency_ms += elapsed_ms
                if elapsed_ms > self._max_latency_ms:
                    self._max_latency_ms = elapsed_ms

            if self.config.debug_logging and meta.get("text"):
                log.debug("Wake-word debug | text='%s' conf=%.3f", meta.get("text"), confidence)

            if not detected:
                self._hit_streak = 0
                continue

            self._hit_streak += 1
            if self._hit_streak < self.config.consecutive_hits:
                continue

            now_mono = time.monotonic()
            if (now_mono - self._last_trigger_monotonic) < self.config.cooldown_seconds:
                with self._metrics_lock:
                    self._suppressed_cooldown_count += 1
                self._hit_streak = 0
                if self._backend is not None:
                    self._backend.reset()
                log.debug("Wake-word suppressed during %.1fs cooldown.", self.config.cooldown_seconds)
                continue

            self._last_trigger_monotonic = now_mono
            self._hit_streak = 0
            self._emit_event(confidence=confidence, latency_ms=elapsed_ms, metadata=meta)

    def _emit_event(self, confidence: float, latency_ms: float, metadata: dict[str, Any]) -> None:
        pre_wake_audio: np.ndarray | None = None
        if self.config.pre_wake_audio_seconds > 0:
            pre_wake_audio = self._audio_engine.get_recent_audio(
                seconds=self.config.pre_wake_audio_seconds,
                dtype="int16",
            )

        event = WakeWordEvent(
            detected=True,
            wake_word=self.config.phrase,
            timestamp=time.time(),
            monotonic_time=time.monotonic(),
            confidence=float(confidence),
            backend=self._backend.name if self._backend else self.config.backend,
            latency_ms=float(latency_ms),
            pre_wake_audio=pre_wake_audio,
            sample_rate=self._audio_engine.config.sample_rate,
            metadata=metadata,
        )

        with self._metrics_lock:
            self._detections_count += 1
            self._last_event = event

        log.info(
            "WAKE WORD DETECTED | phrase='%s' | backend=%s | conf=%.3f | latency=%.2fms | buffered=%.2fs",
            event.wake_word,
            event.backend,
            event.confidence,
            event.latency_ms,
            (pre_wake_audio.size / float(event.sample_rate)) if pre_wake_audio is not None else 0.0,
        )

        try:
            self._event_queue.put_nowait(event)
        except queue.Full:
            try:
                self._event_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                self._event_queue.put_nowait(event)
            except queue.Full:
                pass

        with self._callbacks_lock:
            callbacks = list(self._callbacks)

        for cb in callbacks:
            try:
                cb(event)
            except Exception:
                log.exception("Wake-word listener callback raised an exception")
