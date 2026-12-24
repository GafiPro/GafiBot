"""Authenticated encryption for sensitive values stored in SQLite."""

from __future__ import annotations

import os
from pathlib import Path

from cryptography.fernet import Fernet, InvalidToken


CIPHER_PREFIX = "enc:v1:"


class DataCipherError(RuntimeError):
    """Stored data could not be decrypted with the configured application key."""


class DataCipher:
    """Encrypt selected database fields with an automatically persisted Fernet key.

    Values without the version prefix are treated as legacy plaintext so existing
    databases can be migrated safely during startup.
    """

    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (AttributeError, UnicodeEncodeError, ValueError) as exc:
            raise ValueError("DATABASE_ENCRYPTION_KEY must be a valid Fernet key.") from exc

    def encrypt(self, value: str) -> str:
        token = self._fernet.encrypt(value.encode("utf-8")).decode("ascii")
        return f"{CIPHER_PREFIX}{token}"

    def decrypt(self, value: str) -> str:
        if not value.startswith(CIPHER_PREFIX):
            return value
        token = value[len(CIPHER_PREFIX):]
        try:
            return self._fernet.decrypt(token.encode("ascii")).decode("utf-8")
        except (InvalidToken, UnicodeEncodeError, UnicodeDecodeError, ValueError) as exc:
            raise DataCipherError(
                "Stored database data could not be decrypted. The local encryption key "
                "may be missing, changed or damaged."
            ) from exc


def load_or_create_key(path: Path) -> str:
    """Load the persistent database key, creating it securely on first startup."""
    path = Path(path)
    path.parent.mkdir(parents=True, exist_ok=True, mode=0o700)

    try:
        descriptor = os.open(path, os.O_WRONLY | os.O_CREAT | os.O_EXCL, 0o600)
    except FileExistsError:
        key = path.read_text(encoding="ascii").strip()
    else:
        key = Fernet.generate_key().decode("ascii")
        with os.fdopen(descriptor, "w", encoding="ascii") as key_file:
            key_file.write(key + "\n")
            key_file.flush()
            os.fsync(key_file.fileno())

    try:
        os.chmod(path.parent, 0o700)
        os.chmod(path, 0o600)
    except OSError:
        # Some hosting filesystems do not expose Unix permission bits.
        pass

    DataCipher(key)  # Fail safely if the existing key file is invalid.
    return key
