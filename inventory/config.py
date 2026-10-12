import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DB_PATH = Path(os.getenv("INVENTORY_DB", ROOT / "data" / "inventory.db"))
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", ROOT / "data" / "export"))

CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
CLAUDE_EFFORT = os.getenv("CLAUDE_EFFORT", "low")
CLAUDE_FALLBACKS = os.getenv("CLAUDE_FALLBACKS", "1") == "1"

WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base.en")
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "en") or None  # empty = autodetect
WHISPER_COMPUTE = os.getenv("WHISPER_COMPUTE", "int8")
WHISPER_THREADS = int(os.getenv("WHISPER_THREADS", "4"))

PIPER_MODEL = os.getenv("PIPER_MODEL", "")  # path to .onnx voice; empty = browser speech

SESSION_TIMEOUT_S = int(os.getenv("SESSION_TIMEOUT_S", "180"))
LARGE_CHANGE = float(os.getenv("LARGE_CHANGE", "200"))
LOW_STOCK_DAYS = float(os.getenv("LOW_STOCK_DAYS", "14"))
