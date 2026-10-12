"""Minimal client for Ollama's native /api/chat with tool calling."""
import json
import urllib.error
import urllib.request

from . import config


class OllamaError(Exception):
    pass


def chat(messages: list, tool_defs: list) -> dict:
    body = {
        "model": config.OLLAMA_MODEL,
        "messages": messages,
        "tools": [{"type": "function", "function": {"name": t["name"], "description": t["description"],
                                                    "parameters": t["input_schema"]}} for t in tool_defs],
        "stream": False,
        "keep_alive": config.OLLAMA_KEEP_ALIVE,
        "options": {"temperature": 0},
    }
    if config.OLLAMA_THINK:
        body["think"] = config.OLLAMA_THINK == "true"
    req = urllib.request.Request(f"{config.OLLAMA_URL}/api/chat", json.dumps(body).encode(),
                                 {"Content-Type": "application/json"})
    try:
        with urllib.request.urlopen(req, timeout=120) as r:
            data = json.load(r)
    except urllib.error.HTTPError as e:
        raise OllamaError(f"{e.code}: {e.read().decode(errors='replace')[:300]}") from e
    except (urllib.error.URLError, TimeoutError) as e:
        raise OllamaError(f"cannot reach {config.OLLAMA_URL}: {e}") from e
    msg = data["message"]
    msg.pop("thinking", None)  # don't resend reasoning text
    return msg
