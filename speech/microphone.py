from __future__ import annotations
import logging, tempfile
from pathlib import Path
from config import MAX_RECORD_SECONDS

log = logging.getLogger(__name__)

def record_audio(seconds: float = 5.0, sample_rate: int = 16000) -> Path:
    if seconds <= 0 or seconds > MAX_RECORD_SECONDS:
        raise ValueError(f"Recording duration must be between 0 and {MAX_RECORD_SECONDS} seconds.")
    try:
        import sounddevice as sd
        from scipy.io.wavfile import write
        audio = sd.rec(int(seconds * sample_rate), samplerate=sample_rate,
                       channels=1, dtype="int16")
        sd.wait()
        path = Path(tempfile.gettempdir()) / "hey_steve_test.wav"
        write(str(path), sample_rate, audio)
        return path
    except Exception as exc:
        log.exception("Microphone recording failed")
        raise RuntimeError(f"Microphone unavailable or recording failed: {exc}") from exc
