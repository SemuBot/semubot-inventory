import re
import threading
import time
import uuid
from dataclasses import dataclass, field

import anthropic

from . import config, db, ollama, tools

MAX_ROUNDS = 8

INSTRUCTIONS = """You are the voice-operated inventory assistant of a makerspace. Members speak to a kiosk;
their speech is transcribed by Whisper, so expect misheard words and fix them using the catalog below.

How to act:
- Use the read tools freely. Any change goes through the write tools, which only STAGE it; a human
  then confirms on the touchscreen. Stage the complete plan for the request in one go.
- Map what was said to catalog items by id. If several items fit (e.g. "M3 bolts" but there are
  several lengths), or a needed fact is missing, ask ONE short question instead of guessing.
- Unknown member who gave a full name: just stage their request; the app registers them as part
  of the plan.
- Consumption and printing need a member name. A "[Badge: Name]" prefix identifies the speaker.
  If nobody is identified, ask who they are.
- Printing: start_print deducts the filament grams and marks the printer busy for that member.
  "Printing ended" / "I'm done printing": finish_print with the member's name.
- New stock that is not in the catalog: search first, then create_item.
- "Undo" requests: check recent_activity, then stage undo_transaction.

Your reply is spoken aloud: one or two short plain sentences, no markdown, no lists, no ids, no JSON.
After staging, reply with one short sentence; the app itself reads the staged plan back and asks
the member to confirm. If nothing could be staged, say why. For questions, answer directly with
numbers and units.
Never attribute usage to a member unless the speaker said their name or badged in."""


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
    badge: str | None = None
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


def _identified(s: Session, user: str) -> bool:
    """True if the speaker badged in as `user` or said their name this session."""
    if s.badge and s.badge.lower() == user.lower():
        return True
    heard = " ".join(s.transcripts).lower()
    return any(len(part) >= 3 and part in heard for part in user.lower().split())


def _remove_pending(s: Session, number: int) -> str:
    visible = [a for a in s.staged if a["tool"] != "add_user"]
    if not 1 <= number <= len(visible):
        raise tools.ToolError(f"No pending action #{number}.")
    removed = visible[number - 1]
    s.staged.remove(removed)
    users = {a["input"].get("user") for a in s.staged}
    s.staged[:] = [a for a in s.staged if a["tool"] != "add_user" or a["input"]["name"] in users]
    return f"Removed: {removed['summary']}"


def _execute_tool(conn, s: Session, name: str, args: dict) -> tuple[str, bool]:
    """Run a read tool or stage a write tool. Returns (result text, is_error)."""
    try:
        args = tools.coerce_args(name, dict(args))
        if name in tools.READ_TOOLS:
            return tools.run_read_tool(conn, name, args), False
        if name == "remove_pending":
            return _remove_pending(s, args["number"]), False
        charges_user = name in ("start_print", "set_stock_count") or (name == "adjust_stock" and args.get("delta", 0) < 0)
        if args.get("user") and not _identified(s, args["user"]):
            if charges_user:
                return ("Error: the speaker has not said who they are. Do not assume a member; "
                        "ask for their name."), True
            args["user"] = ""  # restock by an unidentified speaker stays anonymous
        action = tools.stage_write_tool(conn, name, args, s.staged)
        s.staged.append(action)
        out = "STAGED (awaiting human confirmation): " + action["summary"]
        if action["warnings"]:
            out += ". Warnings: " + "; ".join(action["warnings"])
        return out, False
    except (tools.ToolError, KeyError, TypeError, ValueError) as e:
        return f"Error: {e}", True


def _turn_claude(s: Session, conn) -> tuple[str, int]:
    rounds = 0
    while rounds < MAX_ROUNDS:
        rounds += 1
        resp = _call_claude(s)
        if resp.stop_reason == "refusal":
            s.messages.pop()  # keep history valid for the next turn
            return "Sorry, I can't help with that one.", rounds
        s.messages.append({"role": "assistant", "content": resp.content})
        if resp.stop_reason != "tool_use":
            return " ".join(b.text for b in resp.content if b.type == "text").strip(), rounds
        results = []
        for block in resp.content:
            if block.type == "tool_use":
                out, err = _execute_tool(conn, s, block.name, block.input)
                results.append({"type": "tool_result", "tool_use_id": block.id, "content": out,
                                **({"is_error": True} if err else {})})
        s.messages.append({"role": "user", "content": results})
    return "Sorry, that took too many steps. Please try again more simply.", rounds


def _turn_ollama(s: Session, conn) -> tuple[str, int]:
    rounds = 0
    while rounds < MAX_ROUNDS:
        rounds += 1
        msg = ollama.chat([{"role": "system", "content": s.system}] + s.messages, tools.TOOLS)
        s.messages.append(msg)
        calls = msg.get("tool_calls") or []
        if not calls:
            return (msg.get("content") or "").strip(), rounds
        for c in calls:
            out, _ = _execute_tool(conn, s, c["function"]["name"], c["function"].get("arguments") or {})
            s.messages.append({"role": "tool", "tool_name": c["function"]["name"], "content": out})
    return "Sorry, that took too many steps. Please try again more simply.", rounds


def run_turn(s: Session, text: str) -> dict:
    """One user utterance -> LLM tool loop. Write tools are staged on the session."""
    s.messages.append({"role": "user", "content": text})
    s.transcripts.append(text)
    t0 = time.perf_counter()
    with db.connect() as conn:
        turn = _turn_ollama if config.LLM_BACKEND == "ollama" else _turn_claude
        reply, rounds = turn(s, conn)
    if s.staged:
        reply = read_back(s.staged)
    else:  # weaker models append "Confirm?" to plain answers
        reply = re.sub(r"[\s,.;]*(please )?confirm\??\s*$", ".", reply, flags=re.I).strip()
        if re.fullmatch(r"\W*(ok(ay)?|done|staged)?\W*", reply, re.I):
            reply = "Sorry, I didn't catch what to do. Nothing was changed; please say it another way."
    return {"reply": reply, "llm_ms": (time.perf_counter() - t0) * 1000, "llm_rounds": rounds}


def confirm(s: Session) -> list[str]:
    with db.connect() as conn:
        done = tools.apply_staged(conn, s.staged, transcript=" / ".join(s.transcripts))
    end_session(s.id)
    return done


def _spoken(summary: str) -> str:
    return re.sub(r"(\d) g\b", r"\1 grams", summary.replace(" pcs ", " "))


def read_back(staged: list) -> str:
    """Confirmation question built from what is actually staged, never from model prose."""
    parts = [_spoken(a["summary"]) + "".join(f", warning: {w}" for w in a["warnings"]) for a in staged]
    return "I will: " + "; then ".join(parts) + ". Is that correct?"


# Whole-utterance match only: "okay, and I also took 5 nuts" must not count as a yes.
_YES = re.compile(r"^\W*(yes|yeah|yep|yup|confirm(ed)?|correct|that'?s (right|correct)|ok(ay)?|do it|"
                  r"jah|jaa|kinnita)(\W+(please|thanks|thank you))?\W*$", re.I)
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
        # A correction or addition: the plan stays, the model edits it.
        plan = "; ".join(f"{i}. {a['summary']}" for i, a in
                         enumerate((a for a in s.staged if a["tool"] != "add_user"), 1))
        text = (f"(Pending plan: {plan}. The member now adds to or corrects it. Stage only new actions; "
                f"for a correction, remove_pending the wrong one and stage the fixed one.) {text}")
    if badge_user:
        s.badge = badge_user
        text = f"[Badge: {badge_user}] {text}"
    try:
        r = run_turn(s, text)
    except (anthropic.APIError, ollama.OllamaError) as e:
        end_session(s.id)
        out.update(reply="Sorry, I couldn't reach the language model. Please try again.", session_id=None, error=str(e))
        return out
    out["reply"] = r["reply"]
    out["timings"].update(llm_ms=round(r["llm_ms"]), llm_rounds=r["llm_rounds"])
    out["pending"] = [{"summary": a["summary"], "warnings": a["warnings"]} for a in s.staged]
    return out
