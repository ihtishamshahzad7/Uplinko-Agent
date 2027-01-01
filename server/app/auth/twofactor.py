"""Codes of an authenticator app (TOTP, RFC 6238: SHA-1, 30 seconds, 6 digits) and recovery codes. Every code works once."""
import base64
import hashlib
import hmac
import secrets
import struct
import time
from urllib.parse import quote

import segno
from sqlalchemy.orm import Session

from ..core.crypto import decrypt
from ..models import User
from .security import hash_token

STEP, ISSUER = 30, "Uplinko Agent"
_ABC = "ABCDEFGHJKMNPQRSTUVWXYZ23456789"  # nothing that looks like something else


def new_key() -> str:
    return base64.b32encode(secrets.token_bytes(20)).decode()


def code_at(key: str, step: int) -> str:
    h = hmac.new(base64.b32decode(key), struct.pack(">Q", step), hashlib.sha1).digest()
    o = h[-1] & 15
    return f"{(struct.unpack('>I', h[o:o + 4])[0] & 0x7FFFFFFF) % 1_000_000:06d}"


def address(key: str, username: str) -> str:
    return f"otpauth://totp/{quote(ISSUER)}:{quote(username)}?secret={key}&issuer={quote(ISSUER)}&algorithm=SHA1&digits=6&period={STEP}"


def picture(text: str) -> list[str]:
    """The QR code as rows of 0 and 1; the page draws it itself, so the key goes to no other service."""
    return ["".join("1" if c else "0" for c in row) for row in segno.make(text, error="m").matrix]


def recovery_codes() -> tuple[list[str], list[str]]:
    codes = ["-".join("".join(secrets.choice(_ABC) for _ in range(5)) for _ in range(2)) for _ in range(10)]
    return codes, [_hash(c) for c in codes]


def _hash(code: str) -> str:
    return hash_token("recovery:" + "".join(c for c in code.upper() if c.isalnum()))


def accept(db: Session, u: User, code: str, recovery: bool = True) -> str:
    """"app", "recovery", or "" if the code is wrong or was used before. Locks the person's row, so that two requests cannot use one code."""
    db.refresh(u, ["totp_enc", "totp_step", "recovery"], with_for_update=True)
    plain = code.replace(" ", "").strip()
    if not u.totp_enc:
        return ""
    if plain.isascii() and plain.isdigit() and len(plain) == 6:
        key, at = decrypt(u.totp_enc), int(time.time()) // STEP
        for step in (at, at - 1, at + 1):  # clocks may differ by half a minute
            if step > u.totp_step and hmac.compare_digest(code_at(key, step), plain):
                u.totp_step = step
                return "app"
        return ""
    if recovery and (h := _hash(plain)) in u.recovery:
        u.recovery = [x for x in u.recovery if x != h]
        return "recovery"
    return ""
