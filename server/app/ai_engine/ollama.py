"""The one door to language models. Which models are used is a setting: a list that is tried in order (primary, secondary, fallback).

Two kinds of services are supported, so that a model can be changed without changing the program: Ollama, and everything that speaks the
OpenAI format (llama.cpp, vLLM, LM Studio, or a service on the internet). A service outside this network gets only general questions that
contain nothing from the records, and only if an administrator allowed it. Passwords are taken out before any of them."""
import contextvars
import ipaddress
import json
import logging
import time
from urllib.parse import urlsplit

import httpx

from ..core.config import get_settings
from ..core.redact import redact

log = logging.getLogger("uplinko.ai")


class AIError(Exception):
    pass


# Every request to a model during one task: which model, how long, how many tokens, or why it failed. The task keeps this list as proof.
trace: contextvars.ContextVar[list | None] = contextvars.ContextVar("ai_trace", default=None)


def _note(m: dict, start: float, what: str, usage: dict | None = None, error: str = "") -> None:
    entry = {"model": m["model"], "for": what, "seconds": round(time.monotonic() - start, 1), **(usage or {}), **({"error": error} if error else {})}
    log.info("AI request: %s", entry)
    if (t := trace.get()) is not None:
        t.append(entry)


def is_local(url: str) -> bool:
    host = urlsplit(url).hostname or ""
    try:
        a = ipaddress.ip_address(host)
        return a.is_private or a.is_loopback
    except ValueError:
        return "." not in host or host.endswith((".local", ".lan", ".internal", ".localhost"))


_config: tuple[float, dict] = (0.0, {})


def forget() -> None:
    """After a change of the settings."""
    global _config
    _config = (0.0, {})
    _seen.clear()


def config() -> dict:
    """{"models": [...], "embedding": "name"}; without a setting: the model of the settings file."""
    global _config
    s = get_settings()
    default = {"provider": "ollama", "url": s.ollama_url, "model": s.ollama_model, "think": False, "external": False, "key_enc": ""}
    if _config[1] and time.monotonic() - _config[0] < 15:
        saved = _config[1]
    else:
        saved = {"none": True}
        try:
            from ..core import runtime
            from ..database.session import system_session
            with system_session() as db:
                saved = runtime.read(db, "ai") or saved
        except Exception:  # no database (command line, tests of this file): the settings file is enough
            log.debug("AI settings not readable", exc_info=True)
        _config = (time.monotonic(), saved)
    models = [{**default, **m, "url": m.get("url") or s.ollama_url} for m in saved.get("models", [])] or [default]
    return {"models": models, "embedding": saved.get("embedding", s.embedding_model)}


def chat(messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None, public: bool = False) -> dict:
    """public: the messages contain nothing from this network, so an outside service may answer if one is set up."""
    clean = [{**m, "content": redact(m.get("content") or "")} for m in messages]
    problem: AIError | None = None
    for m in config()["models"]:
        if (m["external"] or not is_local(m["url"])) and not public:
            continue
        start, what = time.monotonic(), "plan" if schema else "tools" if tools else "text"
        try:
            a = one(m, clean, tools, schema)
            _note(m, start, what, a.pop("usage", None))
            return {**a, "model": m["model"]}
        except AIError as e:
            _note(m, start, what, error=str(e))
            log.warning("AI model %s: %s", m["model"], e)
            problem = problem or e
    raise problem or AIError("No AI model on this server is set up")


def one(m: dict, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None) -> dict:
    return (_ollama if m["provider"] == "ollama" else _openai)(m, messages, tools, schema)


def _post(m: dict, path: str, body: dict, headers: dict | None = None) -> dict:
    s = get_settings()
    try:
        r = httpx.post(m["url"].rstrip("/") + path, json=body, headers=headers, timeout=httpx.Timeout(s.ollama_timeout, connect=5))
    except httpx.TimeoutException as e:
        raise AIError(f"The AI model {m['model']} did not answer within {s.ollama_timeout} seconds") from e
    except httpx.HTTPError as e:
        raise AIError(f"The AI service at {urlsplit(m['url']).netloc} is not running or cannot be reached") from e
    if r.status_code == 404:
        raise AIError(f"The AI model {m['model']} is not installed. Run: sudo uplinko-agent models")
    if r.status_code == 429:
        raise AIError(f"The limit of the AI service for {m['model']} is reached")
    if r.status_code != 200:
        raise AIError(f"The AI service returned an error ({r.status_code})")
    try:
        return r.json()
    except json.JSONDecodeError as e:
        raise AIError("The AI service returned an unreadable answer") from e


def _ollama(m: dict, messages: list[dict], tools, schema) -> dict:
    s = get_settings()
    options: dict = {"temperature": 0, "num_ctx": s.ollama_num_ctx}
    if s.ollama_num_thread:
        options["num_thread"] = s.ollama_num_thread
    body: dict = {"model": m["model"], "messages": messages, "stream": False, "think": bool(m["think"]) and not schema, "options": options, "keep_alive": "30m"}
    if tools:
        body["tools"] = tools
    if schema:
        body["format"] = schema
    try:
        r = _post(m, "/api/chat", body)
        return {**r["message"], "usage": {"tokens_in": r.get("prompt_eval_count"), "tokens_out": r.get("eval_count")}}
    except KeyError as e:
        raise AIError("The AI service returned an unreadable answer") from e


def _openai(m: dict, messages: list[dict], tools, schema) -> dict:
    out: list[dict] = []
    waiting: list[str] = []  # this format numbers each tool call and its answer
    for x in messages:
        if x.get("tool_calls"):
            waiting = [f"call_{len(out)}_{n}" for n in range(len(x["tool_calls"]))]
            out.append({"role": "assistant", "content": x["content"] or None, "tool_calls": [
                {"id": i, "type": "function", "function": {"name": c["function"]["name"], "arguments": json.dumps(c["function"].get("arguments") or {})}} for i, c in zip(waiting, x["tool_calls"], strict=True)]})
        elif x["role"] == "tool":
            out.append({"role": "tool", "tool_call_id": waiting.pop(0) if waiting else "call", "content": x["content"]})
        else:
            out.append({"role": x["role"], "content": x["content"]})
    body: dict = {"model": m["model"], "messages": out, "temperature": 0}
    if tools:
        body["tools"] = tools
    if schema:
        body["response_format"] = {"type": "json_schema", "json_schema": {"name": "answer", "schema": schema}}
    headers = {}
    if m.get("key_enc"):
        from ..core.crypto import decrypt
        headers["Authorization"] = f"Bearer {decrypt(m['key_enc'])}"
    base = m["url"].rstrip("/")
    try:
        r = _post(m, "/chat/completions" if base.endswith("/v1") else "/v1/chat/completions", body, headers)
        msg, u = r["choices"][0]["message"], r.get("usage") or {}
        calls = [{"function": {"name": c["function"]["name"], "arguments": json.loads(c["function"]["arguments"] or "{}")}} for c in msg.get("tool_calls") or []]
        return {"role": "assistant", "content": msg.get("content") or "", **({"tool_calls": calls} if calls else {}), "usage": {"tokens_in": u.get("prompt_tokens"), "tokens_out": u.get("completion_tokens")}}
    except (KeyError, IndexError, TypeError, json.JSONDecodeError) as e:
        raise AIError("The AI service returned an unreadable answer") from e


def embed(texts: list[str]) -> list[list[float]] | None:
    """Numbers for the meaning of each text, made on this server. None if no such model is installed; the search then uses words only."""
    c = config()
    m = next((x for x in c["models"] if x["provider"] == "ollama" and is_local(x["url"])), None)
    if not c["embedding"] or not m or c["embedding"] not in _installed(m["url"]):
        return None
    try:
        return _post({**m, "model": c["embedding"]}, "/api/embed", {"model": c["embedding"], "input": [redact(t) for t in texts], "keep_alive": "30m"})["embeddings"]
    except (AIError, KeyError):
        log.warning("Embedding failed", exc_info=True)
        return None


_seen: dict[str, tuple[float, list[str] | None]] = {}


def _installed(url: str) -> list[str]:
    """Names of the models of an Ollama service. Kept for 20 seconds, so that a busy AI service does not hold up every page that shows its state."""
    at, names = _seen.get(url, (0.0, None))
    if not at or time.monotonic() - at > 20:
        try:
            names = [m["name"] for m in httpx.get(f"{url}/api/tags", timeout=4).json().get("models", [])]
        except (httpx.HTTPError, ValueError, KeyError):
            names = None
        _seen[url] = (time.monotonic(), names)
    return [*(names or []), *(n.removesuffix(":latest") for n in names or [])]


def status() -> dict:
    """The first model that can work, and the state of all."""
    c = config()
    models = []
    for m in c["models"]:
        if m["provider"] == "ollama":
            names = _installed(m["url"])
            state = {"running": _seen[m["url"]][1] is not None, "installed": m["model"] in names}
        else:
            state = {"running": True, "installed": True}  # this format has no common way to ask; "Test" in the settings does it
        models.append({"model": m["model"], "provider": m["provider"], "external": m["external"] or not is_local(m["url"]), **state})
    local = [m for m in models if not m["external"]]
    best = next((m for m in local if m["running"] and m["installed"]), local[0] if local else {"model": "", "running": False, "installed": False})
    return {"running": best["running"], "model": best["model"], "installed": best["installed"], "models": models, "embedding": {"model": c["embedding"], "installed": any(c["embedding"] in _installed(m["url"]) for m in c["models"] if m["provider"] == "ollama")}}
