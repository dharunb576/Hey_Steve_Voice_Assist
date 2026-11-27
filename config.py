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
