from __future__ import annotations

from dataclasses import dataclass
import logging
import math
import queue
import threading
import time
from typing import Any

import numpy as np

from config import (
    AUDIO_BUFFER_SECONDS,
    AUDIO_CHANNELS,
    AUDIO_CHUNK_SIZE,
    AUDIO_DEVICE,
    AUDIO_DTYPE,
    AUDIO_QUEUE_MAX_CHUNKS,
    AUDIO_SAMPLE_RATE,
)
from speech.audio_devices import (
    AudioConfigurationError,
    AudioDeviceError,
    AudioDeviceInfo,
    AudioEngineError,
    AudioStreamError,
    list_input_devices,
    resolve_input_device,
    validate_input_settings,
)
from speech.ring_buffer import RingBuffer, convert_audio_dtype

try:
    import psutil
except ImportError:  # pragma: no cover - optional diagnostics dependency
    psutil = None

log = logging.getLogger(__name__)

_SUPPORTED_DTYPES = {"int16", "float32"}


_RESAMPLE_POLY = None


def _get_resample_poly():
    global _RESAMPLE_POLY
    if _RESAMPLE_POLY is None:
        try:
            from scipy.signal import resample_poly
            _RESAMPLE_POLY = resample_poly
        except Exception:
            _RESAMPLE_POLY = False
    return _RESAMPLE_POLY if _RESAMPLE_POLY is not False else None


def _resample_chunk(
    samples: np.ndarray,
    src_rate: int,
    dst_rate: int,
    target_dtype: np.dtype,
) -> np.ndarray:
    """Resample a 1D mono audio chunk from src_rate to dst_rate off the audio callback."""
    if src_rate == dst_rate or samples.size == 0:
        return convert_audio_dtype(samples, target_dtype)

    float_samples = convert_audio_dtype(samples, np.float32)
    resample_poly = _get_resample_poly()
    if resample_poly is not None:
        gcd = math.gcd(int(dst_rate), int(src_rate))
        up = int(dst_rate) // gcd
        down = int(src_rate) // gcd
        resampled = resample_poly(float_samples, up, down).astype(np.float32, copy=False)
    else:
        new_length = max(1, int(round(float_samples.size * (dst_rate / float(src_rate)))))
        x_old = np.linspace(0.0, 1.0, num=float_samples.size, endpoint=False)
        x_new = np.linspace(0.0, 1.0, num=new_length, endpoint=False)
        resampled = np.interp(x_new, x_old, float_samples).astype(np.float32, copy=False)

    return convert_audio_dtype(resampled, target_dtype)


@dataclass
class AudioEngineConfig:
    """Configuration for the Phase 2 continuous microphone audio engine."""

    sample_rate: int = AUDIO_SAMPLE_RATE
    channels: int = AUDIO_CHANNELS
    chunk_size: int = AUDIO_CHUNK_SIZE
    dtype: str = AUDIO_DTYPE
    buffer_seconds: float = AUDIO_BUFFER_SECONDS
    queue_max_chunks: int = AUDIO_QUEUE_MAX_CHUNKS
    device: int | str | None = AUDIO_DEVICE
    allow_sample_rate_fallback: bool = True
    auto_restart_on_error: bool = True
    enable_watchdog: bool = True
    watchdog_interval_seconds: float = 0.5
    stall_timeout_seconds: float = 3.0
    latency: str | float = "low"

    def validate(self) -> None:
        if isinstance(self.sample_rate, bool) or not isinstance(self.sample_rate, int):
            raise AudioConfigurationError("sample_rate must be an integer.")
        if self.sample_rate < 8000 or self.sample_rate > 192000:
            raise AudioConfigurationError(
                f"Unsupported sample_rate {self.sample_rate}. Must be between 8000 and 192000 Hz."
            )
        if self.channels != 1:
            raise AudioConfigurationError(
                f"AudioEngine requires mono audio (channels=1); got channels={self.channels}."
            )
        if self.dtype not in _SUPPORTED_DTYPES:
            raise AudioConfigurationError(
                f"Unsupported audio dtype '{self.dtype}'. Choose from: {sorted(_SUPPORTED_DTYPES)}."
            )
        if isinstance(self.chunk_size, bool) or not isinstance(self.chunk_size, int):
            raise AudioConfigurationError("chunk_size must be an integer.")
        if self.chunk_size < 64 or self.chunk_size > 65536:
            raise AudioConfigurationError(
                f"chunk_size {self.chunk_size} out of range (64..65536)."
            )
        if self.buffer_seconds <= 0 or self.buffer_seconds > 60:
            raise AudioConfigurationError(
                f"buffer_seconds {self.buffer_seconds} must be between 0 and 60 seconds."
            )
        if isinstance(self.queue_max_chunks, bool) or not isinstance(self.queue_max_chunks, int):
            raise AudioConfigurationError("queue_max_chunks must be an integer.")
        if self.queue_max_chunks < 1:
            raise AudioConfigurationError("queue_max_chunks must be at least 1.")


class AudioEngine:
    """Continuous low-latency microphone capture engine for Phase 3 wake-word integration."""

    def __init__(self, config: AudioEngineConfig | None = None) -> None:
        self.config = config or AudioEngineConfig()
        self.config.validate()

        self._np_dtype = np.dtype(self.config.dtype)
        self._lifecycle_lock = threading.RLock()
        self._metrics_lock = threading.Lock()
        self._stop_event = threading.Event()
        self._resampler_stop_event = threading.Event()

        self._stream: Any = None
        self._active_device: AudioDeviceInfo | None = None
        self._capture_sample_rate: int = self.config.sample_rate
        self._capture_chunk_size: int = self.config.chunk_size
        self._resampling_active: bool = False

        self._running: bool = False
        self._state: str = "stopped"
        self._started_at_monotonic: float | None = None
        self._last_callback_monotonic: float | None = None

        buffer_capacity = int(round(self.config.buffer_seconds * self.config.sample_rate))
        self._ring_buffer = RingBuffer(
            capacity_samples=buffer_capacity,
            sample_rate=self.config.sample_rate,
            dtype=self.config.dtype,
        )
        self._audio_queue: queue.Queue[np.ndarray] = queue.Queue(
            maxsize=self.config.queue_max_chunks
        )
        self._raw_queue: queue.Queue[np.ndarray] | None = None

        self._resampler_thread: threading.Thread | None = None
        self._watchdog_thread: threading.Thread | None = None

        # Diagnostics counters
        self._callback_count: int = 0
        self._callback_errors: int = 0
        self._last_callback_error: str | None = None
        self._input_overflows: int = 0
        self._last_stream_status: str | None = None
        self._dropped_chunks: int = 0
        self._stream_restarts: int = 0
        self._last_stream_error: str | None = None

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

    def __enter__(self) -> AudioEngine:
        self.start()
        return self

    def __exit__(self, exc_type, exc_val, exc_tb) -> None:
        self.stop()

    @property
    def is_running(self) -> bool:
        with self._lifecycle_lock:
            return self._running

    def list_devices(self, refresh: bool = False) -> list[AudioDeviceInfo]:
        """List available microphone input devices."""
        return list_input_devices(refresh=refresh)

    def set_device(
        self,
        device: int | str | None,
        restart_if_running: bool = True,
    ) -> AudioDeviceInfo:
        """Validate and select a microphone device, optionally restarting active capture."""
        resolved = resolve_input_device(device)
        with self._lifecycle_lock:
            self.config.device = resolved.index
            if self._running and restart_if_running:
                self.restart()
        return resolved

    def start(self) -> None:
        """Start continuous background microphone streaming."""
        with self._lifecycle_lock:
            if self._running and self._stream is not None:
                log.warning("AudioEngine.start() ignored: stream is already running.")
                return

            self.config.validate()
            self._stop_event.clear()
            self._clear_queues()
            self._ring_buffer.clear()
            self._reset_session_metrics()

            try:
                device_info = resolve_input_device(self.config.device)
                capture_rate, capture_chunk_size = self._negotiate_sample_rate(device_info)
                self._open_and_start_stream(device_info, capture_rate, capture_chunk_size)

                self._running = True
                self._state = "running"
                self._started_at_monotonic = time.monotonic()
                self._last_callback_monotonic = self._started_at_monotonic

                if self.config.enable_watchdog and self.config.watchdog_interval_seconds > 0:
                    self._watchdog_thread = threading.Thread(
                        target=self._watchdog_worker,
                        name="HeySteveAudioWatchdog",
                        daemon=True,
                    )
                    self._watchdog_thread.start()

                log.info(
                    "AudioEngine started | device=[%s] %s | target_rate=%d Hz | "
                    "capture_rate=%d Hz | chunk=%d | buffer=%.1fs",
                    device_info.index,
                    device_info.name,
                    self.config.sample_rate,
                    self._capture_sample_rate,
                    self.config.chunk_size,
                    self.config.buffer_seconds,
                )
            except Exception as exc:
                self._cleanup_runtime()
                self._state = "error"
                self._last_stream_error = str(exc)
                if isinstance(exc, AudioEngineError):
                    raise
                raise AudioStreamError(f"Failed to start AudioEngine: {exc}") from exc

    def stop(self) -> None:
        """Stop microphone streaming and release all stream/thread resources."""
        with self._lifecycle_lock:
            self._stop_event.set()
            self._cleanup_runtime()
            self._state = "stopped"
            log.info("AudioEngine stopped.")

    def restart(self) -> None:
        """Cleanly stop and restart the audio stream without duplicating threads."""
        with self._lifecycle_lock:
            log.info("Restarting AudioEngine...")
            self.stop()
            self.start()
            with self._metrics_lock:
                self._stream_restarts += 1

    def get_audio_chunk(
        self,
        timeout: float | None = 0.1,
        block: bool = True,
    ) -> np.ndarray | None:
        """Retrieve the next 1D mono audio chunk from the thread-safe queue."""
        try:
            if block:
                return self._audio_queue.get(timeout=timeout)
            return self._audio_queue.get_nowait()
        except queue.Empty:
            return None

    def get_recent_audio(
        self,
        seconds: float | None = None,
        dtype: str | None = None,
    ) -> np.ndarray:
        """Retrieve recent rolling-buffer audio in chronological order."""
        return self._ring_buffer.read_recent(seconds=seconds, dtype=dtype)

    def get_status(self) -> dict[str, Any]:
        """Return lightweight runtime diagnostics for the audio engine."""
        with self._lifecycle_lock:
            stream = self._stream
            running = self._running
            state = self._state
            device_dict = self._active_device.to_dict() if self._active_device else None
            capture_rate = self._capture_sample_rate
            resampling = self._resampling_active
            started_at = self._started_at_monotonic

        stream_active = False
        if stream is not None:
            try:
                stream_active = bool(stream.active)
            except Exception:
                stream_active = False

        with self._metrics_lock:
            callback_count = self._callback_count
            callback_errors = self._callback_errors
            last_callback_error = self._last_callback_error
            input_overflows = self._input_overflows
            last_stream_status = self._last_stream_status
            dropped_chunks = self._dropped_chunks
            stream_restarts = self._stream_restarts
            last_stream_error = self._last_stream_error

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
            "stream_active": stream_active,
            "state": state,
            "device": device_dict,
            "sample_rate": self.config.sample_rate,
            "capture_sample_rate": capture_rate,
            "resampling_active": resampling,
            "channels": self.config.channels,
            "dtype": self.config.dtype,
            "chunk_size": self.config.chunk_size,
            "buffer_seconds": self.config.buffer_seconds,
            "buffer_available_seconds": round(self._ring_buffer.available_seconds, 3),
            "buffer_available_samples": self._ring_buffer.available_samples,
            "callback_count": callback_count,
            "callback_errors": callback_errors,
            "last_callback_error": last_callback_error,
            "input_overflows": input_overflows,
            "last_stream_status": last_stream_status,
            "dropped_chunks": dropped_chunks,
            "queue_size": self._audio_queue.qsize(),
            "queue_maxsize": self._audio_queue.maxsize,
            "stream_restarts": stream_restarts,
            "last_stream_error": last_stream_error,
            "uptime_seconds": uptime,
            "cpu_percent": cpu_percent,
            "memory_mb": memory_mb,
        }

    def _negotiate_sample_rate(self, device_info: AudioDeviceInfo) -> tuple[int, int]:
        """Validate requested sample rate or fall back cleanly if allowed."""
        target_rate = self.config.sample_rate
        ok, err = validate_input_settings(
            device_index=device_info.index,
            sample_rate=target_rate,
            channels=self.config.channels,
            dtype=self.config.dtype,
        )
        if ok:
            return target_rate, self.config.chunk_size

        if not self.config.allow_sample_rate_fallback:
            raise AudioConfigurationError(
                f"Device [{device_info.index}] '{device_info.name}' does not support "
                f"{target_rate} Hz mono {self.config.dtype}: {err}"
            )

        fallback_rate = int(round(device_info.default_samplerate or 0))
        if fallback_rate <= 0:
            raise AudioConfigurationError(
                f"Device [{device_info.index}] '{device_info.name}' rejected {target_rate} Hz "
                f"and reported no valid default sample rate: {err}"
            )

        fallback_ok, fallback_err = validate_input_settings(
            device_index=device_info.index,
            sample_rate=fallback_rate,
            channels=self.config.channels,
            dtype=self.config.dtype,
        )
        if not fallback_ok:
            raise AudioConfigurationError(
                f"Device [{device_info.index}] '{device_info.name}' rejected both {target_rate} Hz "
                f"({err}) and default {fallback_rate} Hz ({fallback_err})."
            )

        scaled_chunk = max(
            64,
            int(round(self.config.chunk_size * (fallback_rate / float(target_rate)))),
        )
        log.warning(
            "Device [%s] '%s' rejected %d Hz (%s); capturing at %d Hz and resampling to %d Hz.",
            device_info.index,
            device_info.name,
            target_rate,
            err,
            fallback_rate,
            target_rate,
        )
        return fallback_rate, scaled_chunk

    def _open_and_start_stream(
        self,
        device_info: AudioDeviceInfo,
        capture_rate: int,
        capture_chunk_size: int,
    ) -> None:
        import sounddevice as sd

        self._active_device = device_info
        self._capture_sample_rate = capture_rate
        self._capture_chunk_size = capture_chunk_size
        self._resampling_active = capture_rate != self.config.sample_rate

        if self._resampling_active:
            _get_resample_poly()
            self._resampler_stop_event.clear()
            self._raw_queue = queue.Queue(maxsize=max(self.config.queue_max_chunks, 64))
            self._resampler_thread = threading.Thread(
                target=self._resampler_worker,
                args=(capture_rate, self.config.sample_rate),
                name="HeySteveAudioResampler",
                daemon=True,
            )
            self._resampler_thread.start()
        else:
            self._raw_queue = None

        stream = sd.InputStream(
            samplerate=float(capture_rate),
            blocksize=capture_chunk_size,
            device=device_info.index,
            channels=self.config.channels,
            dtype=self.config.dtype,
            latency=self.config.latency,
            callback=self._audio_callback,
        )
        self._stream = stream
        stream.start()

    def _cleanup_runtime(self) -> None:
        self._running = False
        self._resampler_stop_event.set()
        stream = self._stream
        self._stream = None

        if stream is not None:
            try:
                stream.stop()
            except Exception:
                log.debug("Error stopping audio stream", exc_info=True)
            try:
                stream.close()
            except Exception:
                log.debug("Error closing audio stream", exc_info=True)

        current_thread = threading.current_thread()
        for attr in ("_resampler_thread", "_watchdog_thread"):
            worker = getattr(self, attr)
            setattr(self, attr, None)
            if worker is not None and worker.is_alive() and worker is not current_thread:
                worker.join(timeout=2.0)

        self._raw_queue = None

    def _clear_queues(self) -> None:
        for q in (self._audio_queue, self._raw_queue):
            if q is None:
                continue
            while True:
                try:
                    q.get_nowait()
                except queue.Empty:
                    break

    def _reset_session_metrics(self) -> None:
        with self._metrics_lock:
            self._callback_count = 0
            self._callback_errors = 0
            self._last_callback_error = None
            self._input_overflows = 0
            self._last_stream_status = None
            self._dropped_chunks = 0
            self._last_stream_error = None

    def _enqueue_chunk(self, target_queue: queue.Queue[np.ndarray], chunk: np.ndarray) -> None:
        try:
            target_queue.put_nowait(chunk)
        except queue.Full:
            with self._metrics_lock:
                self._dropped_chunks += 1
            try:
                target_queue.get_nowait()
            except queue.Empty:
                pass
            try:
                target_queue.put_nowait(chunk)
            except queue.Full:
                pass

    def _audio_callback(self, indata: np.ndarray, frames: int, time_info: Any, status: Any) -> None:
        """Real-time PortAudio callback: must stay minimal, non-blocking, and exception-safe."""
        try:
            now = time.monotonic()
            overflow = bool(getattr(status, "input_overflow", False)) if status else False
            status_text = str(status).strip() if status else None

            with self._metrics_lock:
                self._callback_count += 1
                self._last_callback_monotonic = now
                if overflow:
                    self._input_overflows += 1
                if status_text:
                    self._last_stream_status = status_text

            if indata.ndim == 2:
                chunk = np.array(indata[:, 0], dtype=self._np_dtype, copy=True)
            else:
                chunk = np.array(indata, dtype=self._np_dtype, copy=True).reshape(-1)

            raw_q = self._raw_queue
            if raw_q is not None:
                self._enqueue_chunk(raw_q, chunk)
            else:
                self._ring_buffer.write(chunk)
                self._enqueue_chunk(self._audio_queue, chunk)
        except Exception as exc:
            with self._metrics_lock:
                self._callback_errors += 1
                self._last_callback_error = f"{type(exc).__name__}: {exc}"

    def _resampler_worker(self, src_rate: int, dst_rate: int) -> None:
        """Background thread converting fallback hardware rates into exact target chunks."""
        pending = np.empty(0, dtype=self._np_dtype)
        chunk_size = self.config.chunk_size

        while not self._stop_event.is_set() and not self._resampler_stop_event.is_set():
            raw_q = self._raw_queue
            if raw_q is None:
                break
            try:
                raw_chunk = raw_q.get(timeout=0.1)
            except queue.Empty:
                continue

            try:
                resampled = _resample_chunk(raw_chunk, src_rate, dst_rate, self._np_dtype)
                if resampled.size == 0:
                    continue
                pending = (
                    resampled if pending.size == 0 else np.concatenate((pending, resampled))
                )
                while pending.size >= chunk_size:
                    out_chunk = np.ascontiguousarray(pending[:chunk_size])
                    pending = pending[chunk_size:]
                    self._ring_buffer.write(out_chunk)
                    self._enqueue_chunk(self._audio_queue, out_chunk)
            except Exception as exc:
                log.exception("Resampler worker failure")
                with self._metrics_lock:
                    self._last_stream_error = f"Resampler error: {exc}"

    def _watchdog_worker(self) -> None:
        """Lightweight supervisor detecting unexpected stream stops or device disconnects."""
        interval = max(0.1, float(self.config.watchdog_interval_seconds))
        stall_limit = max(1.0, float(self.config.stall_timeout_seconds))

        while not self._stop_event.wait(interval):
            with self._lifecycle_lock:
                if not self._running or self._stop_event.is_set():
                    break
                stream = self._stream
                last_cb = self._last_callback_monotonic

            needs_recovery = False
            reason = ""

            if stream is None:
                needs_recovery = True
                reason = "Audio stream handle is missing."
            else:
                try:
                    if not stream.active or getattr(stream, "stopped", False):
                        needs_recovery = True
                        reason = "PortAudio input stream became inactive."
                except Exception as exc:
                    needs_recovery = True
                    reason = f"Audio stream status check failed: {exc}"

            if not needs_recovery and last_cb is not None:
                if (time.monotonic() - last_cb) > stall_limit:
                    needs_recovery = True
                    reason = f"No audio callbacks received for over {stall_limit:.1f}s."

            if not needs_recovery:
                continue

            log.warning("AudioEngine watchdog detected stream issue: %s", reason)
            with self._metrics_lock:
                self._last_stream_error = reason

            if not self.config.auto_restart_on_error:
                with self._lifecycle_lock:
                    self._state = "error"
                continue

            self._attempt_recovery()

    def _attempt_recovery(self) -> None:
        with self._lifecycle_lock:
            if self._stop_event.is_set() or not self._running:
                return
            self._state = "reconnecting"

            old_stream = self._stream
            self._stream = None
            if old_stream is not None:
                try:
                    old_stream.stop()
                except Exception:
                    pass
                try:
                    old_stream.close()
                except Exception:
                    pass

            if self._resampler_thread is not None and self._resampler_thread.is_alive():
                self._resampler_stop_event.set()
                self._resampler_thread.join(timeout=1.0)
                self._resampler_thread = None

            try:
                device_info = resolve_input_device(self.config.device, refresh=True)
                capture_rate, capture_chunk_size = self._negotiate_sample_rate(device_info)
                self._open_and_start_stream(device_info, capture_rate, capture_chunk_size)
                self._state = "running"
                self._last_callback_monotonic = time.monotonic()
                with self._metrics_lock:
                    self._stream_restarts += 1
                    self._last_stream_error = None
                log.info("AudioEngine recovered stream on [%s] %s.", device_info.index, device_info.name)
            except Exception as exc:
                self._state = "error"
                with self._metrics_lock:
                    self._last_stream_error = f"Recovery failed: {exc}"
                log.warning("AudioEngine stream recovery failed: %s", exc)
