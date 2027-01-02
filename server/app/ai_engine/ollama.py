"""The one door to language models. Which models are used is a setting: a list that is tried in order (primary, secondary, fallback).

Two kinds of services are supported, so that a model can be changed without changing the program: Ollama, and everything that speaks the
OpenAI format (llama.cpp, vLLM, LM Studio, or a service on the internet). A service outside this network gets only general questions that
contain nothing from the records, and only if an administrator allowed it. Passwords are taken out before any of them."""
import contextvars
import ipaddress
import json
import logging
import re
import time
from collections.abc import Callable
from urllib.parse import urlsplit

import httpx

from ..core.config import get_settings
from ..core.redact import redact

log = logging.getLogger("uplinko.ai")


class AIError(Exception):
    pass


# Every request to a model during one task: which model, how long, how many tokens, or why it failed. The task keeps this list as proof.
trace: contextvars.ContextVar[list | None] = contextvars.ContextVar("ai_trace", default=None)


class Timer:
    """Writes one line per request to a model into the log and into the proof of the task."""

    def __init__(self, m: dict, what: str):
        self.m, self.what, self.start = m, what, time.monotonic()

    def note(self, usage: dict | None = None, error: str = "") -> None:
        entry = {"model": self.m["model"], "for": self.what, "seconds": round(time.monotonic() - self.start, 2), **(usage or {}), **({"error": error} if error else {})}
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
    quick = saved.get("fast", s.ollama_fast_model)
    return {"models": models, "fast": {**default, "model": quick} if quick and quick != "off" else None, "embedding": saved.get("embedding", s.embedding_model)}


def _order(fast: bool) -> list[dict]:
    """Talk and sorting of messages: the fast model first. Planning, questions and explanations: the strong one first. Each stands in for the other."""
    c = config()
    quick = [c["fast"]] if c.get("fast") else []
    models = [*quick, *c["models"]] if fast else [*c["models"], *quick]
    seen: set[tuple] = set()
    here = next((m for m in models if m["provider"] == "ollama" and not m["external"]), None)
    if here and (names := _installed(here["url"])) and not any(m["model"] in names for m in models if m["url"] == here["url"]):
        # None of the chosen models is there (they are still loading after an upgrade): any other language model of this server is better than none.
        models += [{**here, "model": n, "think": False} for n in names if not re.search(r"embed|bge|minilm|:latest$", n)][:1]
    return [m for m in models if not ((k := (m["url"], m["model"])) in seen or seen.add(k))]


def chat(messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None, public: bool = False, fast: bool = False,
         on_text: Callable[[str], None] | None = None, limit: int = 700, temperature: float = 0, what: str = "") -> dict:
    """public: the messages contain nothing from this network, so an outside service may answer if one is set up.
    on_text gets the whole text so far while it is written. If it raises, the model stops at once and the error goes to the caller."""
    clean = [{**m, "content": redact(m.get("content") or "")} for m in messages]
    problem: AIError | None = None
    for m in _order(fast):
        if (m["external"] or not is_local(m["url"])) and not public:
            continue
        if m["provider"] == "ollama" and (names := _installed(m["url"])) and m["model"] not in names:
            problem = problem or AIError(f"The AI model {m['model']} is not installed. Run: sudo uplinko-agent models")
            continue
        t = Timer(m, what or ("plan" if schema else "tools" if tools else "text"))
        try:
            a = one(m, clean, tools, schema, on_text, limit, temperature)
            t.note(a.pop("usage", None))
            return {**a, "model": m["model"]}
        except AIError as e:
            t.note(error=str(e))
            log.warning("AI model %s: %s", m["model"], e)
            problem = problem or e
        except BaseException:   # stopped by the caller, because it has what it needs or the person pressed Stop
            t.note({"stopped": True})
            raise
    raise problem or AIError("No AI model on this server is set up")


def one(m: dict, messages: list[dict], tools: list[dict] | None = None, schema: dict | None = None, on_text: Callable[[str], None] | None = None, limit: int = 700, temperature: float = 0) -> dict:
    return (_ollama if m["provider"] == "ollama" else _openai)(m, messages, tools, schema, on_text, limit, temperature)


patience: contextvars.ContextVar[int | None] = contextvars.ContextVar("ai_patience", default=None)    # seconds without a sign of life, where more than usual is right


def _wait() -> httpx.Timeout:
    return httpx.Timeout(patience.get() or get_settings().ollama_timeout, connect=5)


def release_others() -> None:
    """At the start: a large model of an earlier version may still fill the memory that the chosen ones need."""
    c = config()
    for m in [x for x in _order(True) if x["provider"] == "ollama" and not x["external"]][:1]:
        keep = {n.removesuffix(":latest") for n in (*(x["model"] for x in _order(True)), c["embedding"]) if n}
        try:
            for x in httpx.get(m["url"].rstrip("/") + "/api/ps", timeout=4).json().get("models", []):
                if x["name"].removesuffix(":latest") not in keep:
                    httpx.post(m["url"].rstrip("/") + "/api/generate", json={"model": x["name"], "keep_alive": 0}, timeout=30)
                    log.info("AI model %s is not used any more and was taken out of the memory", x["name"])
        except (httpx.HTTPError, ValueError, KeyError):
            pass


def _failure(m: dict, status: int, text: str = "") -> AIError:
    if status == 404:
        return AIError(f"The AI model {m['model']} is not installed. Run: sudo uplinko-agent models")
    if status == 429:
        return AIError(f"The limit of the AI service for {m['model']} is reached")
    if "memory" in text or "terminated" in text:
        return AIError(f"The AI model {m['model']} does not fit into the memory that the AI service may use. Run: sudo uplinko-agent tune")
    return AIError(f"The AI service returned an error ({status})")


def _lost(m: dict, e: httpx.HTTPError) -> AIError:
    if isinstance(e, httpx.TimeoutException):
        return AIError(f"The AI model {m['model']} did not answer within {patience.get() or get_settings().ollama_timeout} seconds")
    return AIError(f"The AI service at {urlsplit(m['url']).netloc} is not running or cannot be reached")


def _post(m: dict, path: str, body: dict, headers: dict | None = None) -> dict:
    try:
        r = httpx.post(m["url"].rstrip("/") + path, json=body, headers=headers, timeout=_wait())
    except httpx.HTTPError as e:
        raise _lost(m, e) from e
    if r.status_code != 200:
        raise _failure(m, r.status_code, r.text[:500])
    try:
        return r.json()
    except json.JSONDecodeError as e:
        raise AIError("The AI service returned an unreadable answer") from e


def options(m: dict) -> dict:
    """The same for every request to a model: another context size or thread count would make Ollama load the model again."""
    s = get_settings()
    c = config()
    small = bool(c.get("fast")) and m["model"] == c["fast"]["model"] and m["model"] not in [x["model"] for x in c["models"]]
    threads = (s.ollama_fast_threads if small else 0) or s.ollama_num_thread
    return {"num_ctx": min(4096, s.ollama_num_ctx) if small else s.ollama_num_ctx, **({"num_thread": threads} if threads else {})}


def _ollama(m: dict, messages: list[dict], tools, schema, on_text=None, limit: int = 700, temperature: float = 0) -> dict:
    """Read as it is written. So a long answer never runs into a time limit, and a model that nobody waits for any more stops."""
    body: dict = {"model": m["model"], "messages": messages, "stream": True, "think": bool(m["think"]) and not schema, "keep_alive": -1,
                  "options": {"temperature": temperature, "num_predict": limit * (4 if m["think"] and not schema else 1), **options(m)}}
    if tools:
        body["tools"] = tools
    if schema:
        body["format"] = schema
    text, calls, thought, r, start, first = "", [], False, {}, time.monotonic(), None
    try:
        with httpx.stream("POST", m["url"].rstrip("/") + "/api/chat", json=body, timeout=_wait()) as resp:
            if resp.status_code != 200:
                resp.read()
                raise _failure(m, resp.status_code, resp.text[:500])
            for line in resp.iter_lines():
                if not line.strip():
                    continue
                r = json.loads(line)
                if "error" in r:
                    raise _failure(m, 500, str(r["error"]))
                part = r["message"]
                first = first or time.monotonic() - start
                thought = thought or bool(part.get("thinking"))
                calls += part.get("tool_calls") or []
                if part.get("content"):
                    text += part["content"]
                    if on_text:
                        on_text(text)
    except httpx.HTTPError as e:
        raise _lost(m, e) from e
    except (json.JSONDecodeError, KeyError, TypeError) as e:
        raise AIError("The AI service returned an unreadable answer") from e
    if not r:
        raise AIError("The AI service returned an empty answer")
    sec = lambda k: (r.get(k) or 0) / 1e9  # noqa: E731
    usage = {"first": round(first or 0, 2), "tokens_in": r.get("prompt_eval_count"), "cached": r.get("prompt_eval_cached_count"), "tokens_out": r.get("eval_count")}
    if sec("eval_duration"):
        usage["rate"] = round(r["eval_count"] / sec("eval_duration"), 1)
    if sec("load_duration") > 0.5:
        usage["load"] = round(sec("load_duration"), 1)
    if thought:
        usage["thought"] = True
    return {"role": "assistant", "content": text, **({"tool_calls": calls} if calls else {}), "usage": {k: v for k, v in usage.items() if v is not None}}


def _openai(m: dict, messages: list[dict], tools, schema, on_text=None, limit: int = 700, temperature: float = 0) -> dict:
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
    body: dict = {"model": m["model"], "messages": out, "temperature": temperature, "max_tokens": limit}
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
        if on_text and msg.get("content"):
            on_text(msg["content"])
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


def loaded() -> tuple[frozenset, frozenset] | None:
    """(the models of this server that should be in memory, those that are). None if the service does not answer."""
    want, have = set(), set()
    for m in _order(True):
        if m["provider"] != "ollama" or m["external"]:
            continue
        try:
            have |= {x["name"].removesuffix(":latest") for x in httpx.get(m["url"].rstrip("/") + "/api/ps", timeout=4).json().get("models", [])}
        except (httpx.HTTPError, ValueError, KeyError):
            return None
        if m["model"] in _installed(m["url"]):
            want.add(m["model"].removesuffix(":latest"))
    c = config()
    first = [x for x in (c.get("fast"), c["models"][0]) if x]   # a third model is only a reserve
    want = want & {x["model"].removesuffix(":latest") for x in first} or want   # without the chosen ones: what stands in for them
    return frozenset(want), frozenset(have & want)


def status() -> dict:
    """The first model that can work, and the state of all."""
    c = config()
    models = []
    for m in _order(False):
        if m["provider"] == "ollama":
            names = _installed(m["url"])
            state = {"running": _seen[m["url"]][1] is not None, "installed": m["model"] in names}
        else:
            state = {"running": True, "installed": True}  # this format has no common way to ask; "Test" in the settings does it
        models.append({"model": m["model"], "provider": m["provider"], "external": m["external"] or not is_local(m["url"]), **state})
    local = [m for m in models if not m["external"]]
    best = next((m for m in local if m["running"] and m["installed"]), local[0] if local else {"model": "", "running": False, "installed": False})
    return {"running": best["running"], "model": best["model"], "installed": best["installed"], "fast": (c["fast"] or {}).get("model", "") if c.get("fast") else "", "models": models, "embedding": {"model": c["embedding"], "installed": any(c["embedding"] in _installed(m["url"]) for m in c["models"] if m["provider"] == "ollama")}}
