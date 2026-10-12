"""Time Whisper on audio files, e.g. to choose WHISPER_MODEL on the Pi.
Usage: WHISPER_MODEL=base python scripts/bench_stt.py clip1.wav clip2.webm"""
import sys
import time
from pathlib import Path

sys.path.insert(0, str(Path(__file__).resolve().parent.parent))
from inventory import config, db, speech  # noqa: E402

db.init_db()
t0 = time.perf_counter()
speech.load_whisper()
print(f"model={config.WHISPER_MODEL} compute={config.WHISPER_COMPUTE} threads={config.WHISPER_THREADS}"
      f" load {time.perf_counter() - t0:.1f} s")
for path in sys.argv[1:]:
    data = Path(path).read_bytes()
    speech.transcribe(data)  # warm-up
    text, ms = speech.transcribe(data)
    print(f"{ms / 1000:5.2f} s  {path}: {text}")
