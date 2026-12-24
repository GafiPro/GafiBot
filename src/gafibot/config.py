"""Validated application configuration loaded from environment variables."""

from __future__ import annotations

import math
import os
from dataclasses import dataclass
from pathlib import Path

from dotenv import load_dotenv

from gafibot.security.crypto import DataCipher


class ConfigurationError(RuntimeError):
    """Raised when required configuration is missing or invalid."""


def _bool(name: str, default: bool) -> bool:
    raw = os.getenv(name)
    if raw is None:
        return default
    value = raw.strip().lower()
    if value in {"1", "true", "yes", "on"}:
        return True
    if value in {"0", "false", "no", "off"}:
        return False
    raise ConfigurationError(f"{name} must be a boolean value.")


def _int(name: str, default: int, minimum: int, maximum: int) -> int:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = int(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be an integer.") from exc
    if not minimum <= value <= maximum:
        raise ConfigurationError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _float(name: str, default: float, minimum: float, maximum: float) -> float:
    raw = os.getenv(name)
    if raw is None or not raw.strip():
        return default
    try:
        value = float(raw)
    except ValueError as exc:
        raise ConfigurationError(f"{name} must be a number.") from exc
    if not math.isfinite(value) or not minimum <= value <= maximum:
        raise ConfigurationError(f"{name} must be between {minimum} and {maximum}.")
    return value


def _optional_id(name: str) -> int | None:
    raw = os.getenv(name, "").strip()
    if not raw:
        return None
    if not raw.isdecimal():
        raise ConfigurationError(f"{name} must contain one numeric Discord user ID.")
    value = int(raw)
    if not 0 < value < 2**64:
        raise ConfigurationError(f"{name} is outside the valid Discord ID range.")
    return value


@dataclass(frozen=True, slots=True)
class Settings:
    discord_token: str
    gemini_api_key: str
    gemini_model: str
    gemini_fallback_models: tuple[str, ...]
    ai_enabled: bool
    allow_api_calls: bool
    database_path: Path
    database_encryption_key: str
    max_input_chars: int
    max_output_tokens: int
    max_context_messages: int
    context_ttl_hours: int
    user_cooldown_seconds: int
    max_user_requests_per_day: int
    max_guild_requests_per_day: int
    max_monthly_requests: int
    max_concurrent_requests: int
    chatroom_reply_chance: float
    chatroom_global_cooldown_seconds: int
    chatroom_user_cooldown_seconds: int
    chatroom_max_checks_per_hour: int
    chatroom_max_checks_per_day: int
    chatroom_context_messages: int
    chatroom_context_ttl_seconds: int
    chatroom_max_message_chars: int
    bot_owner_id: int | None
    log_level: str

    @classmethod
    def from_env(cls) -> Settings:
        load_dotenv(override=False)

        discord_token = os.getenv("DISCORD_TOKEN", "").strip()
        if not discord_token:
            raise ConfigurationError("DISCORD_TOKEN is required.")

        ai_enabled = _bool("AI_ENABLED", True)
        allow_api_calls = _bool("ALLOW_API_CALLS", False)
        gemini_api_key = os.getenv("GEMINI_API_KEY", "").strip()

        if ai_enabled and allow_api_calls and not gemini_api_key:
            raise ConfigurationError(
                "GEMINI_API_KEY is required when AI_ENABLED and ALLOW_API_CALLS are true."
            )

        fallback_models = tuple(
            model.strip()
            for model in os.getenv("GEMINI_FALLBACK_MODELS", "").split(",")
            if model.strip()
        )
        model = os.getenv("GEMINI_MODEL", "gemini-4-hydrogen").strip()
        if not model:
            raise ConfigurationError("GEMINI_MODEL cannot be empty.")

        database_path = Path(os.getenv("DATABASE_PATH", "data/gafibot.sqlite3")).expanduser()
        database_encryption_key = os.getenv("DATABASE_ENCRYPTION_KEY", "").strip()
        if not database_encryption_key:
            raise ConfigurationError(
                "DATABASE_ENCRYPTION_KEY is required. Generate a Fernet key and store it "
                "in the private environment configuration."
            )
        try:
            DataCipher(database_encryption_key)
        except ValueError as exc:
            raise ConfigurationError(
                "DATABASE_ENCRYPTION_KEY must be a valid Fernet key."
            ) from exc
        log_level = os.getenv("LOG_LEVEL", "INFO").strip().upper()
        if log_level not in {"DEBUG", "INFO", "WARNING", "ERROR"}:
            raise ConfigurationError("LOG_LEVEL must be DEBUG, INFO, WARNING or ERROR.")

        return cls(
            discord_token=discord_token,
            gemini_api_key=gemini_api_key,
            gemini_model=model,
            gemini_fallback_models=fallback_models,
            ai_enabled=ai_enabled,
            allow_api_calls=allow_api_calls,
            database_path=database_path,
            database_encryption_key=database_encryption_key,
            max_input_chars=_int("MAX_INPUT_CHARS", 5000, 100, 20000),
            max_output_tokens=_int("MAX_OUTPUT_TOKENS", 700, 64, 4096),
            max_context_messages=_int("MAX_CONTEXT_MESSAGES", 10, 0, 30),
            context_ttl_hours=_int("CONTEXT_TTL_HOURS", 24, 1, 720),
            user_cooldown_seconds=_int("USER_COOLDOWN_SECONDS", 5, 0, 3600),
            max_user_requests_per_day=_int("MAX_USER_REQUESTS_PER_DAY", 25, 1, 10000),
            max_guild_requests_per_day=_int("MAX_GUILD_REQUESTS_PER_DAY", 200, 1, 100000),
            max_monthly_requests=_int("MAX_MONTHLY_REQUESTS", 1000, 1, 1000000),
            max_concurrent_requests=_int("MAX_CONCURRENT_REQUESTS", 3, 1, 20),
            chatroom_reply_chance=_float("CHATROOM_REPLY_CHANCE", 0.007, 0.0, 0.02),
            chatroom_global_cooldown_seconds=_int(
                "CHATROOM_GLOBAL_COOLDOWN_SECONDS", 180, 0, 86400
            ),
            chatroom_user_cooldown_seconds=_int(
                "CHATROOM_USER_COOLDOWN_SECONDS", 900, 0, 604800
            ),
            chatroom_max_checks_per_hour=_int("CHATROOM_MAX_CHECKS_PER_HOUR", 4, 1, 100),
            chatroom_max_checks_per_day=_int("CHATROOM_MAX_CHECKS_PER_DAY", 12, 1, 1000),
            chatroom_context_messages=_int("CHATROOM_CONTEXT_MESSAGES", 8, 1, 20),
            chatroom_context_ttl_seconds=_int("CHATROOM_CONTEXT_TTL_SECONDS", 120, 1, 3600),
            chatroom_max_message_chars=_int("CHATROOM_MAX_MESSAGE_CHARS", 600, 50, 4000),
            bot_owner_id=_optional_id("BOT_OWNER_ID"),
            log_level=log_level,
        )
