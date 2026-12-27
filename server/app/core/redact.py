"""Keeps secrets out of places where they do not belong: AI prompts, saved chats, notes and custom fields."""
import re

_PAIR = re.compile(r"(?im)\b(pass(?:word|wd|phrase)?|secret|community|token|api[ _-]?key|psk|pre[ _-]?shared(?:[ _-]?key)?|private[ _-]?key)\b(\s*(?:is|=|:|hai)\s*)(\S+)")
_PEM = re.compile(r"-----BEGIN [A-Z ]*PRIVATE KEY-----.*?(?:-----END [A-Z ]*PRIVATE KEY-----|\Z)", re.S)
_WG = re.compile(r"(?im)^\s*(?:PrivateKey|PresharedKey)\s*=\s*[A-Za-z0-9+/]{43}=")


def redact(text: str) -> str:
    return _PAIR.sub(r"\1\2[removed]", _PEM.sub("[private key removed]", text))


def has_private_key(text: str) -> bool:
    return bool(_WG.search(text) or "PRIVATE KEY-----" in text)


def clean(value):
    """Redact every text inside a nested structure; whole values under a secret-like name are dropped."""
    if isinstance(value, str):
        return redact(value)
    if isinstance(value, dict):
        return {k: "[removed]" if isinstance(v, str) and v and _PAIR.search(f"{k}: x") else clean(v) for k, v in value.items()}
    if isinstance(value, (list, tuple)):
        return [clean(v) for v in value]
    return value
