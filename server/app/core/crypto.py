"""Encryption of device secrets at rest."""
from cryptography.fernet import Fernet, InvalidToken

from .config import get_settings


def _fernet() -> Fernet:
    key = get_settings().credential_key
    if not key:
        raise RuntimeError("CREDENTIAL_KEY is not configured")
    return Fernet(key.encode())


def encrypt(value: str) -> str:
    return _fernet().encrypt(value.encode()).decode()


def decrypt(value: str) -> str:
    try:
        return _fernet().decrypt(value.encode()).decode()
    except InvalidToken as e:
        raise RuntimeError("Stored credential cannot be decrypted (CREDENTIAL_KEY changed?)") from e
