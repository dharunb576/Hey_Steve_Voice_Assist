from __future__ import annotations

import threading
import numpy as np


def convert_audio_dtype(audio: np.ndarray, target_dtype: str | np.dtype) -> np.ndarray:
    """Convert a 1D PCM audio array between int16 and float32 with proper scaling."""
    target = np.dtype(target_dtype)
    if audio.dtype == target:
        return np.ascontiguousarray(audio)

    if audio.dtype == np.int16 and target == np.float32:
        return np.ascontiguousarray(audio.astype(np.float32) / 32768.0)

    if audio.dtype == np.float32 and target == np.int16:
        scaled = np.round(audio * 32768.0)
        clipped = np.clip(scaled, -32768.0, 32767.0)
        return np.ascontiguousarray(clipped.astype(np.int16))

    return np.ascontiguousarray(audio.astype(target))


class RingBuffer:
    """Thread-safe fixed-capacity circular buffer for 1D mono PCM audio samples."""

    def __init__(
        self,
        capacity_samples: int,
        sample_rate: int = 16000,
        dtype: str | np.dtype = "int16",
    ) -> None:
        if capacity_samples <= 0:
            raise ValueError("capacity_samples must be positive.")
        if sample_rate <= 0:
            raise ValueError("sample_rate must be positive.")

        self._capacity = int(capacity_samples)
        self._sample_rate = int(sample_rate)
        self._dtype = np.dtype(dtype)
        self._buffer = np.zeros(self._capacity, dtype=self._dtype)
        self._write_pos = 0
        self._size = 0
        self._total_written = 0
        self._lock = threading.Lock()

    @property
    def capacity_samples(self) -> int:
        return self._capacity

    @property
    def sample_rate(self) -> int:
        return self._sample_rate

    @property
    def dtype(self) -> np.dtype:
        return self._dtype

    @property
    def duration_seconds(self) -> float:
        return self._capacity / float(self._sample_rate)

    @property
    def available_samples(self) -> int:
        with self._lock:
            return self._size

    @property
    def available_seconds(self) -> float:
        return self.available_samples / float(self._sample_rate)

    @property
    def total_written_samples(self) -> int:
        with self._lock:
            return self._total_written

    def write(self, samples: np.ndarray) -> int:
        """Append 1D audio samples into the ring buffer, overwriting oldest data if full."""
        arr = np.asarray(samples, dtype=self._dtype)
        if arr.ndim != 1:
            arr = np.reshape(arr, (-1,))
        count = int(arr.shape[0])
        if count == 0:
            return 0

        with self._lock:
            if count >= self._capacity:
                # Keep only the most recent capacity_samples.
                tail = arr[-self._capacity :]
                self._buffer[:] = tail
                self._write_pos = 0
                self._size = self._capacity
            else:
                first_part = min(count, self._capacity - self._write_pos)
                self._buffer[self._write_pos : self._write_pos + first_part] = arr[:first_part]
                remaining = count - first_part
                if remaining > 0:
                    self._buffer[:remaining] = arr[first_part:]
                self._write_pos = (self._write_pos + count) % self._capacity
                self._size = min(self._capacity, self._size + count)

            self._total_written += count
        return count

    def read_recent(
        self,
        seconds: float | None = None,
        num_samples: int | None = None,
        dtype: str | np.dtype | None = None,
    ) -> np.ndarray:
        """Return a contiguous copy of the most recent audio in chronological order."""
        if seconds is not None and num_samples is not None:
            raise ValueError("Specify either seconds or num_samples, not both.")
        if seconds is not None and seconds < 0:
            raise ValueError("seconds must be non-negative.")
        if num_samples is not None and num_samples < 0:
            raise ValueError("num_samples must be non-negative.")

        with self._lock:
            if self._size == 0:
                out = np.empty(0, dtype=self._dtype)
                return convert_audio_dtype(out, dtype) if dtype is not None else out

            if seconds is not None:
                requested = int(round(seconds * self._sample_rate))
            elif num_samples is not None:
                requested = int(num_samples)
            else:
                requested = self._size

            to_read = min(self._size, max(0, requested))
            if to_read == 0:
                out = np.empty(0, dtype=self._dtype)
                return convert_audio_dtype(out, dtype) if dtype is not None else out

            start = (self._write_pos - to_read) % self._capacity
            if start + to_read <= self._capacity:
                out = self._buffer[start : start + to_read].copy()
            else:
                first = self._capacity - start
                out = np.concatenate(
                    (self._buffer[start:], self._buffer[: to_read - first])
                ).copy()

        if dtype is not None:
            return convert_audio_dtype(out, dtype)
        return out

    def clear(self) -> None:
        """Reset the ring buffer contents."""
        with self._lock:
            self._buffer.fill(0)
            self._write_pos = 0
            self._size = 0
