# semubot-inventory

Voice-operated makerspace inventory. Hold the button, say what you took, added or are printing,
then confirm the read-back.

> "I'm Veiko Vunder, I used 3 M3 bolts for my robotic arm." · "I added 50 M8 nuts."
> "I'm printing 100 g of PLA Galaxy Silver on Bambu Lab #1." · "Which filaments are running low?"
> "Who's using the Prusa?" · "Undo my last one."

```
hold-to-talk (browser: touch or Space)
  → faster-whisper base.en (local)
  → LLM with tool calling (Ollama server with qwen3:14b, or Claude API)
      read tools run immediately, write tools only STAGE actions
  → "I will: … Is that correct?"  →  member says yes / taps Yes
  → SQLite ledger  →  data/export/inventory.xlsx
```

## Quick start

```bash
python3 -m venv .venv && .venv/bin/pip install -r requirements.txt
cp .env.example .env
.venv/bin/python scripts/seed_demo.py        # demo data, or scripts/import_xlsx.py <file> --dry-run
.venv/bin/uvicorn inventory.app:app --port 8000   # http://localhost:8000 (mic needs localhost/HTTPS)
.venv/bin/python -m inventory.cli --user "Veiko Vunder"   # typed REPL, no mic
```

With ROS sourced, prefix commands with `env -u PYTHONPATH` so ROS packages don't leak into the venv.
Reset demo data: `rm -rf data && .venv/bin/python scripts/seed_demo.py`.

## How it stays safe

- **Nothing is saved without confirmation.** Write tools validate and stage; the read-back is built by
  code from the staged actions, never from model prose. Spoken "yes"/"no" counts only as the whole
  utterance, so "okay, and 5 nuts" adds to the plan instead of confirming it. Corrections edit the
  pending plan (`remove_pending`).
- **No guessing who.** Stock is only charged to a member who badged in or said their name. A new full
  name is registered as part of the plan; a first name alone or a look-alike name gets a question.
- **Append-only ledger.** `items.qty` caches the sum of `transactions`; triggers block UPDATE/DELETE
  there. Mistakes are reversed with undo rows.
- **Warnings** in the read-back for negative stock and large changes (`LARGE_CHANGE`, `LARGE_CHANGE_G`).
- **The spreadsheet is output only**, rewritten after each confirmed change. Point `EXPORT_DIR` at a
  synced folder to share it; edits in it are not read back.

## Models

Configured in `.env` (see `.env.example`). Tested on the demo conversations:

| `LLM_BACKEND` / model | per command | notes |
|---|---|---|
| **ollama `qwen3:14b`**, `OLLAMA_THINK=false` | **0.5-1.3 s** | default; all tests pass; 10.9 GB VRAM |
| ollama `llama3.3:70b`, `OLLAMA_THINK=` | 3-5 s | works; 47 GB VRAM |
| ollama `qwen2.5-coder:7b` | 0.3 s | unusable: never calls tools |
| claude `claude-opus-5-5` | - | needs `ANTHROPIC_API_KEY` (not covered by a Pro subscription) |

qwen3:14b picks a bolt length instead of asking; the read-back shows "M3x8" and "twelve millimeter"
fixes it. Whisper on an x86 laptop: `tiny.en` 0.4 s (mangles names), **`base.en` 0.7 s**, `small`
1.9 s; expect 2-3x on a Pi 5 (`scripts/bench_stt.py`). Timings show in the UI after each command.

Server-side voice instead of the browser's `speechSynthesis`:
`.venv/bin/python -m piper.download_voices en_US-lessac-medium --data-dir voices`, then
`PIPER_MODEL=voices/en_US-lessac-medium.onnx` in `.env`.

## Raspberry Pi kiosk

- Pi 5, touchscreen, USB mic, speaker; keep `data/` on an SSD.
- `deploy/semubot-inventory.service` runs the backend on `127.0.0.1:8000`.
- `chromium --kiosk --use-fake-ui-for-media-stream http://localhost:8000` (auto-grants the mic).
- Any USB arcade-button encoder that sends Space works as push-to-talk.

## Backups

- `deploy/litestream.yml`: continuous replication to S3-compatible storage, 30 days point-in-time restore.
- `deploy/backup-nightly.sh` (cron): `VACUUM INTO` snapshot + xlsx to an rclone remote
  (needs `apt install sqlite3 rclone`).

Never `cp` the live database. Do one restore drill after setup.

## Layout

```
inventory/  agent.py (LLM loop, sessions, read-back)  tools.py (schemas, staging, apply)
            db.py (schema, search, low stock)  speech.py (Whisper, Piper)  export.py (xlsx)
            ollama.py  app.py (FastAPI + static UI)  cli.py
scripts/    seed_demo, import_xlsx, bench_stt
deploy/     systemd unit, litestream config, nightly backup
```

## Not built yet

NFC badge reader · Bambu Lab MQTT to close print jobs with real filament usage · Telegram/Slack
front end on `agent.handle_text` · weekly low-stock digest.
