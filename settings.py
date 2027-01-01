"""Local paths and model names. Override with environment variables if needed."""

import os
from pathlib import Path

ROOT = Path(__file__).resolve().parent
MEMORY = Path(os.getenv("JARVIS_MEMORY", "~/Notes/Memory")).expanduser()
CLIPS = Path(
    os.getenv("JARVIS_CLIPS", "~/.homeassistant/frigate/storage/clips")
).expanduser()
FAST = os.getenv("JARVIS_FAST", "Jarvis-Fast")
SMART = os.getenv("JARVIS_SMART", "Jarvis-Smart")
FRIGATE = os.getenv("FRIGATE_URL", "http://127.0.0.1:5000").rstrip("/")
