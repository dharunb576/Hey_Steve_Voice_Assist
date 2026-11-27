from __future__ import annotations
import logging
from pathlib import Path

log = logging.getLogger(__name__)

class SpeechRecognizer:
    """Loads Faster-Whisper only when voice mode is selected."""
    def __init__(self, model_name: str = "base.en", device: str = "cpu"):
        try:
            from faster_whisper import WhisperModel
            self.model = WhisperModel(model_name, device=device, compute_type="int8")
        except Exception as exc:
            log.exception("Could not initialize Faster-Whisper")
            raise RuntimeError(f"Speech model initialization failed: {exc}") from exc

    def transcribe(self, audio_path: str | Path) -> str:
        path = Path(audio_path)
        if not path.is_file():
            raise FileNotFoundError(f"Audio file not found: {path}")
        try:
            segments, _ = self.model.transcribe(str(path), beam_size=1, vad_filter=True)
            text = " ".join(segment.text.strip() for segment in segments).strip()
            if not text:
                raise RuntimeError("No speech was recognized. Try speaking closer to the microphone.")
            return text
        except Exception as exc:
            log.exception("Transcription failed")
            raise RuntimeError(f"Speech recognition failed: {exc}") from exc
