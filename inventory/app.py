import logging
import threading
import time
from contextlib import asynccontextmanager

from fastapi import BackgroundTasks, FastAPI, File, Form, HTTPException, UploadFile
from fastapi.responses import FileResponse, Response
from fastapi.staticfiles import StaticFiles
from pydantic import BaseModel

from . import agent, config, db, export, speech

log = logging.getLogger("inventory")
STATIC = config.ROOT / "inventory" / "static"


@asynccontextmanager
async def lifespan(_app):
    db.init_db()
    threading.Thread(target=speech.load_whisper, daemon=True).start()  # warm up, ~seconds on a Pi
    yield


app = FastAPI(lifespan=lifespan)
app.mount("/static", StaticFiles(directory=STATIC), name="static")


def _after_change():
    speech.vocabulary_prompt(refresh=True)
    export.export_xlsx()


def _respond(result: dict, tasks: BackgroundTasks) -> dict:
    if result.get("applied"):
        tasks.add_task(_after_change)
    log.info("%s -> %s %s", result.get("transcript"), result.get("reply"), result.get("timings"))
    return result


class TextIn(BaseModel):
    text: str
    session_id: str | None = None
    user: str | None = None


class SessionIn(BaseModel):
    session_id: str


@app.get("/")
def index():
    return FileResponse(STATIC / "index.html")


@app.post("/api/voice")
def voice(tasks: BackgroundTasks, audio: UploadFile = File(...), session_id: str = Form(""),
          user: str = Form("")):
    t0 = time.perf_counter()
    text, stt_ms = speech.transcribe(audio.file.read())
    if not text:
        return {"session_id": session_id or None, "transcript": "", "reply": "Sorry, I didn't catch that.",
                "pending": [], "applied": [], "timings": {"stt_ms": round(stt_ms)}}
    result = agent.handle_text(session_id or None, text, user or None)
    result["timings"].update(stt_ms=round(stt_ms), total_ms=round((time.perf_counter() - t0) * 1000))
    return _respond(result, tasks)


@app.post("/api/text")
def text(body: TextIn, tasks: BackgroundTasks):
    t0 = time.perf_counter()
    result = agent.handle_text(body.session_id, body.text, body.user)
    result["timings"]["total_ms"] = round((time.perf_counter() - t0) * 1000)
    return _respond(result, tasks)


@app.post("/api/confirm")
def confirm(body: SessionIn, tasks: BackgroundTasks):
    s = agent.get_session(body.session_id)
    if not s.staged:
        raise HTTPException(409, "Nothing pending (session may have timed out).")
    applied = agent.confirm(s)
    return _respond({"reply": "Done.", "applied": applied, "pending": [], "session_id": None}, tasks)


@app.post("/api/cancel")
def cancel(body: SessionIn):
    agent.end_session(body.session_id)
    return {"reply": "Cancelled, nothing was changed.", "session_id": None}


@app.get("/api/tts")
def tts(text: str):
    if not speech.tts_available():
        raise HTTPException(404, "Piper not configured; client uses browser speech")
    return Response(speech.synthesize(text[:500]), media_type="audio/wav")


@app.get("/api/status")
def status():
    with db.connect() as conn:
        users = [r["name"] for r in conn.execute("SELECT name FROM users ORDER BY name")]
        printers = []
        busy = {j["printer_id"]: j for j in db.open_jobs(conn)}
        for p in conn.execute("SELECT * FROM printers ORDER BY id"):
            j = busy.get(p["id"])
            printers.append({"name": p["name"], "busy": bool(j),
                             "detail": f"{j['user_name']} - {j['filament']} {j['grams']:g} g" if j else "free"})
        low = db.low_stock(conn)
    return {"users": users, "printers": printers, "low_stock": low, "tts": speech.tts_available()}


@app.get("/api/export.xlsx")
def download_export():
    return FileResponse(export.export_xlsx(), filename="inventory.xlsx")
