# semubot-inventory

Voice-operated makerspace inventory. Hold the button, say what you took, added or are printing,
confirm on the touchscreen.

> "I'm Veiko Vunder, I used 3 M3 bolts for my robotic arm project."
> "I added 50 M8 nuts."
> "I'm printing 100 g of PLA Galaxy Silver on Bambu Lab #1."
> "Which filaments are running low?" · "Who's using the Prusa?" · "Undo my last one."

```
hold-to-talk (browser, Space or touch)
   │ webm/opus
   ▼
faster-whisper (local, on the Pi) ── vocabulary prompt: member/printer/item names
   │ text
   ▼
LLM with tool calling ── Ollama server (default) or Claude API
   │                     read tools run immediately, write tools are only STAGED
   │ spoken read-back + pending list
   ▼
human taps Confirm (or says "yes")  ──►  SQLite ledger  ──►  inventory.xlsx (read-only view)
```

## Design choices

- **SQLite is the source of truth, the spreadsheet is generated.** `data/export/inventory.xlsx` is
  rewritten after every confirmed change (sheets: Inventory, Low stock, Print jobs, Ledger). Point
  `EXPORT_DIR` at a synced folder to share it. Edits made in the xlsx are not read back.
- **Append-only ledger.** Every change is a row in `transactions`; `items.qty` is a cache of their sum.
  SQLite triggers reject UPDATE/DELETE on the ledger. Mistakes are fixed with `undo` rows, so a bad
  prompt can never destroy history.
- **The LLM never writes directly.** Write tools validate input (known member, item exists, filament is
  tracked in grams, ...) and stage an action. Nothing touches the DB until a human confirms; changes
  above `LARGE_CHANGE` and negative stock are flagged in the confirm box. The spoken "I will: ...
  Is that correct?" is generated from the staged actions by code, so it can't drift from what will
  actually be saved. A spoken "yes"/"no" only counts when it is the whole utterance.
- **Members are identified by name.** Unknown names get "did you mean ...". The Badge dropdown (and
  later an NFC reader) prefixes the request with `[Badge: Name]`. Code refuses to charge stock to a
  member who neither badged in nor said their name in the session, since local models tend to guess.
- **The catalog lives in the system prompt** (cached), quantities are fetched via tools. Each session's
  prompt is frozen at its start; sessions end on confirm/cancel or after `SESSION_TIMEOUT_S`.
- **Speed knobs:** `CLAUDE_EFFORT=low` (default) and Whisper `base.en`. "yes"/"no" while something is
  pending is handled locally without a Claude call.

## LLM backends

`LLM_BACKEND=ollama` (default) talks to an Ollama server's `/api/chat`; the model must have
native tool calling. Tested on the demo catalog:

| model | per command | result |
|---|---|---|
| **qwen3:14b** (`OLLAMA_THINK=false`) | **~1 s** | default; all test conversations correct; 10.9 GB VRAM |
| llama3.3:70b | 3-5 s | correct tool calls; occasional factual slips in answers; 47 GB VRAM |
| qwen2.5-coder:7b | ~0.3 s | unusable: says "Confirm?" without calling any tool |

Known qwen3:14b quirk: for "3 M3 bolts" it picks a length instead of asking. The read-back names the
exact item ("M3x8"), and "twelve millimeter" corrects it before confirming.

`LLM_BACKEND=claude` uses the Claude API (`ANTHROPIC_API_KEY`, `CLAUDE_MODEL`).

## Quick start (laptop)

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env          # pick the LLM backend
.venv/bin/python scripts/seed_demo.py                 # demo data, or:
.venv/bin/python scripts/import_xlsx.py inventory.xlsx --dry-run
.venv/bin/uvicorn inventory.app:app --port 8000       # open http://localhost:8000
.venv/bin/python -m inventory.cli --user "Veiko Vunder"   # typed REPL, no mic needed
```

If ROS is sourced in your shell, run with `env -u PYTHONPATH` so ROS packages don't leak into the venv.

Optional server-side voice (otherwise the browser's `speechSynthesis` is used):

```bash
.venv/bin/python -m piper.download_voices en_US-lessac-medium --data-dir voices
echo PIPER_MODEL=voices/en_US-lessac-medium.onnx >> .env
```

## Measured latency

Whisper on an 8-core x86 laptop, 4 threads, int8, 3-6 s utterances (`scripts/bench_stt.py`):

| model | time per command | notes |
|---|---|---|
| tiny.en | 0.4 s | mangles names ("Mveko Vunder") |
| **base.en** | **0.7 s** | all test phrases correct - default |
| small | 1.9 s | |

Expect roughly 2-3x those times on a Pi 5. Measure with `scripts/bench_stt.py` on your own
recordings. The Claude round trip (typically 2 calls: look up, then stage) is shown under the button
after every command, and so is the speech-to-text time.

## Raspberry Pi kiosk

- Pi 5 + touchscreen + USB mic + speaker. Put `data/` on an SSD rather than the SD card.
- `deploy/semubot-inventory.service` runs the backend on `127.0.0.1:8000` (adjust user/paths).
- Kiosk browser: `chromium --kiosk --use-fake-ui-for-media-stream http://localhost:8000`
  (the flag auto-grants the mic; `localhost` counts as a secure context so `getUserMedia` works).
- Push-to-talk button: any USB arcade-button encoder that sends **Space** works without code.
- Whisper model loads in the background at startup; the first command after boot is slower.

## Backups

1. **Litestream** (`deploy/litestream.yml`) streams every change off the Pi to S3-compatible storage
   (Cloudflare R2, Backblaze B2, MinIO) with 30 days of point-in-time restore. This covers both a dead
   Pi and "restore to before 14:00".
2. **Nightly snapshot** (`deploy/backup-nightly.sh`, cron) copies a `VACUUM INTO` snapshot and the xlsx
   to an rclone remote such as Google Drive.

Never copy the live `.db` with `cp`. Run a restore drill once after setting this up.

## Layout

```
inventory/
  agent.py    LLM tool loop, sessions, read-back, confirm/cancel, yes/no shortcut
  tools.py    tool schemas, validation + staging, apply_staged()
  db.py       schema, ledger helpers, fuzzy search, low-stock projection
  speech.py   faster-whisper STT, optional Piper TTS
  export.py   xlsx view
  app.py      FastAPI endpoints + static kiosk UI
  cli.py      typed REPL
scripts/      seed_demo, import_xlsx, bench_stt
deploy/       systemd unit, litestream config, nightly backup
```

## Ideas not built yet

- NFC badge reader (RC522) filling the Badge field.
- Bambu Lab local MQTT to close print jobs automatically and use the real filament usage.
- Telegram/Slack bot on the same `agent.handle_text`.
- Weekly low-stock digest via cron.
