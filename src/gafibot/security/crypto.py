"""Authenticated encryption for sensitive values stored in SQLite."""

from __future__ import annotations

from cryptography.fernet import Fernet, InvalidToken


CIPHER_PREFIX = "enc:v1:"


class DataCipherError(RuntimeError):
    """Stored data could not be decrypted with the configured application key."""


class DataCipher:
    """Encrypt selected database fields with an externally supplied Fernet key.

    Values without the version prefix are treated as legacy plaintext so existing
    databases can be migrated safely during startup.
    """

    def __init__(self, key: str) -> None:
        try:
            self._fernet = Fernet(key.encode("ascii"))
        except (AttributeError, UnicodeEncodeError, ValueError) as exc:
            raise ValueError("DATABASE_ENCRYPTION_KEY must be a valid Fernet key.") from exc

    def encrypt(self, value: str) -> str:
        if value.startswith(CIPHER_PREFIX):
            self.decrypt(value)
            return value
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
                "Stored database data could not be decrypted. Check that "
                "DATABASE_ENCRYPTION_KEY is the original key for this database."
            ) from exc
