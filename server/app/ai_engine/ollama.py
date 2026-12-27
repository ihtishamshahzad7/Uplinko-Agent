"""Thin client for Ollama's native API."""
import json
import time

import httpx

from ..core.config import get_settings
from ..core.redact import redact


class AIError(Exception):
    pass


def chat(messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None) -> dict:
    s = get_settings()
    options: dict = {"temperature": 0, "num_ctx": s.ollama_num_ctx}
    if s.ollama_num_thread:
        options["num_thread"] = s.ollama_num_thread
    body: dict = {"model": s.ollama_model, "messages": [{**m, "content": redact(m.get("content") or "")} for m in messages], "stream": False, "think": False, "options": options, "keep_alive": "30m"}
    if tools:
        body["tools"] = tools
    if schema:
        body["format"] = schema
    try:
        r = httpx.post(f"{s.ollama_url}/api/chat", json=body, timeout=httpx.Timeout(s.ollama_timeout, connect=5))
    except httpx.TimeoutException as e:
        raise AIError("The AI model took too long to answer") from e
    except httpx.HTTPError as e:
        raise AIError("The AI service is not running") from e
    if r.status_code == 404:
        raise AIError(f"The AI model {s.ollama_model} is not installed. Run: sudo uplinko-agent models")
    if r.status_code != 200:
        raise AIError(f"The AI service returned an error ({r.status_code})")
    try:
        return r.json()["message"]
    except (KeyError, json.JSONDecodeError) as e:
        raise AIError("The AI service returned an unreadable answer") from e


_seen: dict[str, tuple[float, dict]] = {}


def status() -> dict:
    """Kept for 20 seconds, so that a busy AI service does not hold up every page that shows its state."""
    s = get_settings()
    at, last = _seen.get(s.ollama_url, (0.0, {}))
    if last and time.monotonic() - at < 20:
        return last
    r = _status(s)
    _seen[s.ollama_url] = (time.monotonic(), r)
    return r


def _status(s) -> dict:
    try:
        names = [m["name"] for m in httpx.get(f"{s.ollama_url}/api/tags", timeout=4).json().get("models", [])]
        return {"running": True, "model": s.ollama_model, "installed": s.ollama_model in names}
    except (httpx.HTTPError, ValueError, KeyError):
        return {"running": False, "model": s.ollama_model, "installed": False}
