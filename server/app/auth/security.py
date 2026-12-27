import hashlib
import secrets

from argon2 import PasswordHasher
from argon2.exceptions import InvalidHashError, VerificationError

_ph = PasswordHasher()  # Argon2id
_DUMMY = _ph.hash(secrets.token_hex(16))


def hash_password(p: str) -> str:
    return _ph.hash(p)


def verify_password(hashed: str | None, p: str) -> bool:
    try:
        ok = _ph.verify(hashed or _DUMMY, p)  # same work for unknown users
        return ok and hashed is not None
    except (VerificationError, InvalidHashError):
        return False


def new_token() -> tuple[str, str]:
    t = secrets.token_urlsafe(32)
    return t, hash_token(t)


def hash_token(t: str) -> str:
    return hashlib.sha256(t.encode()).hexdigest()
