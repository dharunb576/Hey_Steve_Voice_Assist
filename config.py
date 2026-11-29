from pathlib import Path
import os

PROJECT_DIR = Path(__file__).resolve().parent
DATA_DIR = PROJECT_DIR / "data"
LOG_DIR = PROJECT_DIR / "logs"
AUDIO_DIR = DATA_DIR / "audio"
for directory in (DATA_DIR, LOG_DIR, AUDIO_DIR):
    directory.mkdir(parents=True, exist_ok=True)

DEFAULT_VOLUME_STEP = int(os.getenv("HEY_STEVE_VOLUME_STEP", "5"))
MAX_RECORD_SECONDS = 30
ALLOWED_WEBSITES = {
    "youtube": "https://www.youtube.com",
    "google": "https://www.google.com",
    "github": "https://github.com",
    "gmail": "https://mail.google.com",
}

# Phase 2 - Continuous Audio Engine defaults
def _parse_audio_device(raw: str | None) -> int | str | None:
    if raw is None:
        return None
    cleaned = raw.strip()
    if not cleaned:
        return None
    return int(cleaned) if cleaned.isdigit() else cleaned


AUDIO_SAMPLE_RATE = int(os.getenv("HEY_STEVE_AUDIO_SAMPLE_RATE", "16000"))
AUDIO_CHANNELS = int(os.getenv("HEY_STEVE_AUDIO_CHANNELS", "1"))
AUDIO_DTYPE = os.getenv("HEY_STEVE_AUDIO_DTYPE", "int16")
AUDIO_CHUNK_SIZE = int(os.getenv("HEY_STEVE_AUDIO_CHUNK_SIZE", "1024"))
AUDIO_BUFFER_SECONDS = float(os.getenv("HEY_STEVE_AUDIO_BUFFER_SECONDS", "4.0"))
AUDIO_QUEUE_MAX_CHUNKS = int(os.getenv("HEY_STEVE_AUDIO_QUEUE_MAX_CHUNKS", "100"))
AUDIO_DEVICE = _parse_audio_device(os.getenv("HEY_STEVE_AUDIO_DEVICE"))

# Phase 3 - Wake-Word Detection defaults
MODELS_DIR = DATA_DIR / "models"
MODELS_DIR.mkdir(parents=True, exist_ok=True)
DEFAULT_VOSK_MODEL_PATH = MODELS_DIR / "vosk-model-small-en-us-0.15"
DEFAULT_CUSTOM_WAKE_MODEL_PATH = MODELS_DIR / "hey_steve.onnx"

WAKE_WORD_ENABLED = os.getenv("HEY_STEVE_WAKE_WORD_ENABLED", "true").strip().lower() in {
    "1", "true", "yes", "on"
}
WAKE_WORD_BACKEND = os.getenv("HEY_STEVE_WAKE_WORD_BACKEND", "vosk").strip().lower()
WAKE_WORD_PHRASE = os.getenv("HEY_STEVE_WAKE_WORD_PHRASE", "hey steve").strip().lower()
WAKE_WORD_MODEL_PATH = os.getenv("HEY_STEVE_WAKE_WORD_MODEL_PATH") or None
WAKE_WORD_THRESHOLD = float(os.getenv("HEY_STEVE_WAKE_WORD_THRESHOLD", "0.5"))
WAKE_WORD_SENSITIVITY = float(os.getenv("HEY_STEVE_WAKE_WORD_SENSITIVITY", "0.5"))
WAKE_WORD_COOLDOWN_SECONDS = float(os.getenv("HEY_STEVE_WAKE_WORD_COOLDOWN_SECONDS", "2.0"))
WAKE_WORD_CONSECUTIVE_HITS = int(os.getenv("HEY_STEVE_WAKE_WORD_CONSECUTIVE_HITS", "1"))
WAKE_WORD_CHUNK_SIZE = int(os.getenv("HEY_STEVE_WAKE_WORD_CHUNK_SIZE", str(AUDIO_CHUNK_SIZE)))
WAKE_WORD_PRE_WAKE_SECONDS = float(os.getenv("HEY_STEVE_WAKE_WORD_PRE_WAKE_SECONDS", "2.0"))
WAKE_WORD_VAD_PRE_GATE = os.getenv("HEY_STEVE_WAKE_WORD_VAD_PRE_GATE", "true").strip().lower() in {
    "1", "true", "yes", "on"
}
WAKE_WORD_VAD_RMS_THRESHOLD = float(os.getenv("HEY_STEVE_WAKE_WORD_VAD_RMS_THRESHOLD", "120.0"))
WAKE_WORD_DEBUG = os.getenv("HEY_STEVE_WAKE_WORD_DEBUG", "false").strip().lower() in {
    "1", "true", "yes", "on"
}

