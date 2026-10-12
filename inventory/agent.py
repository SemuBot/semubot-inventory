import re
import threading
import time
import uuid
from dataclasses import dataclass, field

import anthropic

from . import config, db, tools

MAX_ROUNDS = 8

INSTRUCTIONS = """You are the voice-operated inventory assistant of a makerspace. Members speak to a kiosk;
their speech is transcribed by Whisper, so expect misheard words and fix them using the catalog below.

How to act:
- Use the read tools freely. Any change goes through the write tools, which only STAGE it; a human
  then confirms on the touchscreen. Stage the complete plan for the request in one go.
- Map what was said to catalog items by id. If several items fit (e.g. "M3 bolts" but there are
  several lengths), or a needed fact is missing, ask ONE short question instead of guessing.
- Consumption and printing need a member name. A "[Badge: Name]" prefix identifies the speaker.
  If nobody is identified, ask who they are.
- Printing: start_print deducts the filament grams and marks the printer busy for that member.
- New stock that is not in the catalog: search first, then create_item.
- "Undo" requests: check recent_activity, then stage undo_transaction.

Your reply is spoken aloud: one or two short plain sentences, no markdown, no lists, no ids.
After staging, read back what will happen and end with "Confirm?". For questions about stock,
answer directly with numbers and units."""


def build_system_prompt(conn) -> str:
    lines = [INSTRUCTIONS, "", "## Members"]
    lines += [u["name"] for u in conn.execute("SELECT name FROM users ORDER BY name")] or ["(none yet)"]
    lines += ["", "## Printers (id: name)"]
    lines += [f"{p['id']}: {p['name']} {p['model']}".strip() for p in conn.execute("SELECT * FROM printers ORDER BY id")]
    lines += ["", "## Catalog (id | name | category | unit | aliases) - quantities via tools"]
    lines += [f"{i['id']} | {i['name']} | {i['category']} | {i['unit']} | {i['aliases']}"
              for i in conn.execute("SELECT * FROM items ORDER BY category, name")]
    return "\n".join(lines)


@dataclass
class Session:
    id: str
    system: str  # frozen for the session so the prompt cache and thinking blocks stay valid
    messages: list = field(default_factory=list)
    staged: list = field(default_factory=list)
    transcripts: list = field(default_factory=list)
    last_active: float = field(default_factory=time.time)


_sessions: dict[str, Session] = {}
_sessions_lock = threading.Lock()
_client = None


def client():
    global _client
    if _client is None:
        _client = anthropic.Anthropic()
    return _client


def get_session(session_id: str | None) -> Session:
    now = time.time()
    with _sessions_lock:
        for sid in [s for s, v in _sessions.items() if now - v.last_active > config.SESSION_TIMEOUT_S]:
            del _sessions[sid]
        s = _sessions.get(session_id or "")
        if s is None:
            with db.connect() as conn:
                s = Session(id=uuid.uuid4().hex, system=build_system_prompt(conn))
            _sessions[s.id] = s
        s.last_active = now
        return s


def end_session(session_id: str):
    with _sessions_lock:
        _sessions.pop(session_id, None)


def _call_claude(s: Session):
    kwargs = dict(
        model=config.CLAUDE_MODEL,
        max_tokens=4096,
        system=[{"type": "text", "text": s.system, "cache_control": {"type": "ephemeral"}}],
        tools=tools.TOOLS,
        messages=s.messages,
        output_config={"effort": config.CLAUDE_EFFORT},
    )
    if config.CLAUDE_FALLBACKS:
        kwargs.update(betas=["server-side-fallback-2026-07-01"], fallbacks="default")
    return client().beta.messages.create(**kwargs)


def run_turn(s: Session, text: str) -> dict:
    """One user utterance -> Claude tool loop. Write tools are staged on the session."""
    s.messages.append({"role": "user", "content": text})
    s.transcripts.append(text)
    t0 = time.perf_counter()
    rounds, reply = 0, ""
    with db.connect() as conn:
        while rounds < MAX_ROUNDS:
            rounds += 1
            resp = _call_claude(s)
            if resp.stop_reason == "refusal":
                s.messages.pop()  # keep history valid for the next turn
                reply = "Sorry, I can't help with that one."
                break
            s.messages.append({"role": "assistant", "content": resp.content})
            if resp.stop_reason != "tool_use":
                reply = " ".join(b.text for b in resp.content if b.type == "text").strip()
                break
            results = []
            for block in resp.content:
                if block.type != "tool_use":
                    continue
                try:
                    if block.name in tools.READ_TOOLS:
                        out = tools.run_read_tool(conn, block.name, dict(block.input))
                    else:
                        action = tools.stage_write_tool(conn, block.name, dict(block.input), s.staged)
                        s.staged.append(action)
                        out = "STAGED (awaiting human confirmation): " + action["summary"]
                        if action["warnings"]:
                            out += ". Warnings: " + "; ".join(action["warnings"])
                    results.append({"type": "tool_result", "tool_use_id": block.id, "content": out})
                except (tools.ToolError, KeyError, TypeError, ValueError) as e:
                    results.append({"type": "tool_result", "tool_use_id": block.id,
                                    "content": f"Error: {e}", "is_error": True})
            s.messages.append({"role": "user", "content": results})
        else:
            reply = "Sorry, that took too many steps. Please try again more simply."
    return {"reply": reply, "llm_ms": (time.perf_counter() - t0) * 1000, "llm_rounds": rounds}


def confirm(s: Session) -> list[str]:
    with db.connect() as conn:
        done = tools.apply_staged(conn, s.staged, transcript=" / ".join(s.transcripts))
    end_session(s.id)
    return done


_YES = re.compile(r"^\W*(yes|yeah|yep|confirm(ed)?|correct|ok(ay)?|do it|jah|jaa|kinnita)\b", re.I)
_NO = re.compile(r"^\W*(no|nope|cancel|stop|never ?mind|ei|katkesta)\W*$", re.I)


def handle_text(session_id: str | None, text: str, badge_user: str | None = None) -> dict:
    """Entry point shared by the web app and CLI."""
    s = get_session(session_id)
    out = {"session_id": s.id, "transcript": text, "applied": [], "pending": [], "timings": {}}
    if s.staged and _YES.match(text):
        out["applied"] = confirm(s)
        out["reply"] = "Done."
        out["session_id"] = None
        return out
    if s.staged and _NO.match(text):
        end_session(s.id)
        out.update(reply="Cancelled, nothing was changed.", session_id=None)
        return out
    if s.staged:
        s.staged.clear()
        text = "(The previously staged actions were discarded; stage the full corrected plan.) " + text
    if badge_user:
        text = f"[Badge: {badge_user}] {text}"
    try:
        r = run_turn(s, text)
    except anthropic.APIError as e:
        end_session(s.id)
        out.update(reply="Sorry, I couldn't reach Claude. Please try again.", session_id=None, error=str(e))
        return out
    out["reply"] = r["reply"]
    out["timings"].update(llm_ms=round(r["llm_ms"]), llm_rounds=r["llm_rounds"])
    out["pending"] = [{"summary": a["summary"], "warnings": a["warnings"]} for a in s.staged]
    return out
