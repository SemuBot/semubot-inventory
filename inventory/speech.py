import io
import threading
import time
import wave

from . import config, db

_whisper = None
_whisper_lock = threading.Lock()
_piper = None
_prompt_cache = {"text": None}


def load_whisper():
    global _whisper
    with _whisper_lock:
        if _whisper is None:
            from faster_whisper import WhisperModel
            _whisper = WhisperModel(config.WHISPER_MODEL, device="cpu",
                                    compute_type=config.WHISPER_COMPUTE, cpu_threads=config.WHISPER_THREADS)
    return _whisper


def vocabulary_prompt(refresh=False) -> str:
    """Member and item names bias Whisper toward correct spellings."""
    if refresh or _prompt_cache["text"] is None:
        with db.connect() as conn:
            users = [r["name"] for r in conn.execute("SELECT name FROM users ORDER BY id")]
            printers = [r["name"] for r in conn.execute("SELECT name FROM printers ORDER BY id")]
            items = [r["name"] for r in conn.execute(
                "SELECT i.name FROM items i LEFT JOIN transactions t ON t.item_id = i.id"
                " GROUP BY i.id ORDER BY COUNT(t.id) DESC LIMIT 60")]
        text = (f"Makerspace inventory. Members: {', '.join(users)}. Printers: {', '.join(printers)}. "
                f"Items: {', '.join(items)}.")
        _prompt_cache["text"] = text[:900]  # Whisper keeps only ~224 prompt tokens
    return _prompt_cache["text"]


def transcribe(audio: bytes) -> tuple[str, float]:
    model = load_whisper()
    t0 = time.perf_counter()
    with _whisper_lock:  # CTranslate2 model on a Pi: one job at a time
        segments, _ = model.transcribe(io.BytesIO(audio), language=config.WHISPER_LANGUAGE, beam_size=1,
                                       vad_filter=True, initial_prompt=vocabulary_prompt())
        text = " ".join(s.text.strip() for s in segments).strip()
    return text, (time.perf_counter() - t0) * 1000


def tts_available() -> bool:
    return bool(config.PIPER_MODEL)


def synthesize(text: str) -> bytes:
    global _piper
    if _piper is None:
        from piper import PiperVoice
        _piper = PiperVoice.load(config.PIPER_MODEL)
    buf = io.BytesIO()
    with wave.open(buf, "wb") as wf:
        _piper.synthesize_wav(text, wf)
    return buf.getvalue()
