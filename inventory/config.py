import os
from pathlib import Path

from dotenv import load_dotenv

ROOT = Path(__file__).resolve().parent.parent
load_dotenv(ROOT / ".env")

DB_PATH = Path(os.getenv("INVENTORY_DB", ROOT / "data" / "inventory.db"))
EXPORT_DIR = Path(os.getenv("EXPORT_DIR", ROOT / "data" / "export"))

LLM_BACKEND = os.getenv("LLM_BACKEND", "ollama")  # ollama|claude

OLLAMA_URL = os.getenv("OLLAMA_URL", "http://localhost:11434")
OLLAMA_MODEL = os.getenv("OLLAMA_MODEL", "qwen3:14b")
OLLAMA_KEEP_ALIVE = os.getenv("OLLAMA_KEEP_ALIVE", "30m")  # how long the model stays in VRAM
OLLAMA_THINK = os.getenv("OLLAMA_THINK", "false")  # "false" skips qwen3 reasoning; empty = don't send (non-thinking models)

CLAUDE_MODEL = os.getenv("CLAUDE_MODEL", "claude-opus-5-5")
CLAUDE_EFFORT = os.getenv("CLAUDE_EFFORT", "low")
CLAUDE_FALLBACKS = os.getenv("CLAUDE_FALLBACKS", "1") == "1"

WHISPER_MODEL = os.getenv("WHISPER_MODEL", "base.en")
WHISPER_LANGUAGE = os.getenv("WHISPER_LANGUAGE", "en") or None  # empty = autodetect
WHISPER_COMPUTE = os.getenv("WHISPER_COMPUTE", "int8")
WHISPER_THREADS = int(os.getenv("WHISPER_THREADS", "4"))

PIPER_MODEL = os.getenv("PIPER_MODEL", "")  # path to .onnx voice; empty = browser speech

SESSION_TIMEOUT_S = int(os.getenv("SESSION_TIMEOUT_S", "180"))
LARGE_CHANGE = float(os.getenv("LARGE_CHANGE", "200"))  # pcs, m, ...
LARGE_CHANGE_G = float(os.getenv("LARGE_CHANGE_G", "1000"))  # grams: about a full spool
LOW_STOCK_DAYS = float(os.getenv("LOW_STOCK_DAYS", "14"))
