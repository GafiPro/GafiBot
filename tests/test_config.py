import pytest
from gafibot.config import ConfigurationError, Settings
from gafibot.services.chatroom import ChatroomInterjector


ENV_NAMES = (
    "DISCORD_TOKEN", "GEMINI_API_KEY", "GEMINI_MODEL", "GEMINI_FALLBACK_MODELS",
    "AI_ENABLED", "ALLOW_API_CALLS", "DATABASE_PATH", "MAX_INPUT_CHARS",
    "MAX_OUTPUT_TOKENS", "MAX_CONTEXT_MESSAGES", "CONTEXT_TTL_HOURS",
    "USER_COOLDOWN_SECONDS", "MAX_USER_REQUESTS_PER_DAY",
    "MAX_GUILD_REQUESTS_PER_DAY", "MAX_MONTHLY_REQUESTS",
    "MAX_CONCURRENT_REQUESTS", "CHATROOM_REPLY_CHANCE",
    "CHATROOM_GLOBAL_COOLDOWN_SECONDS", "CHATROOM_USER_COOLDOWN_SECONDS",
    "CHATROOM_MAX_CHECKS_PER_HOUR", "CHATROOM_MAX_CHECKS_PER_DAY",
    "CHATROOM_CONTEXT_MESSAGES", "CHATROOM_CONTEXT_TTL_SECONDS",
    "CHATROOM_MAX_MESSAGE_CHARS", "BOT_OWNER_ID", "LOG_LEVEL", "DATABASE_ENCRYPTION_KEY",
)


@pytest.fixture
def clean_environment(monkeypatch):
    for name in ENV_NAMES:
        monkeypatch.delenv(name, raising=False)
    monkeypatch.setenv("DISCORD_TOKEN", "test-token")
    monkeypatch.setenv("DATABASE_ENCRYPTION_KEY", "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA=")
    monkeypatch.setattr("gafibot.config.load_dotenv", lambda **kwargs: None)


def test_defaults_include_chatroom_settings(clean_environment):
    settings = Settings.from_env()

    assert settings.chatroom_reply_chance == pytest.approx(0.007)
    assert settings.chatroom_global_cooldown_seconds == 180
    assert settings.chatroom_user_cooldown_seconds == 900
    assert settings.chatroom_max_checks_per_hour == 4
    assert settings.chatroom_max_checks_per_day == 12
    assert settings.chatroom_context_messages == 8
    assert settings.chatroom_context_ttl_seconds == 120
    assert settings.chatroom_max_message_chars == 600
    assert settings.allow_api_calls is False
    assert settings.bot_owner_id is None


@pytest.mark.parametrize("value", ["not-a-number", "nan", "inf", "-inf", "-0.1", "0.0201"])
def test_invalid_chatroom_probability_is_rejected(clean_environment, monkeypatch, value):
    monkeypatch.setenv("CHATROOM_REPLY_CHANCE", value)
    with pytest.raises(ConfigurationError):
        Settings.from_env()


def test_chatroom_probability_can_be_disabled(clean_environment, monkeypatch):
    monkeypatch.setenv("CHATROOM_REPLY_CHANCE", "0")
    assert Settings.from_env().chatroom_reply_chance == 0


@pytest.mark.parametrize(
    ("name", "value"),
    [
        ("CHATROOM_GLOBAL_COOLDOWN_SECONDS", "-1"),
        ("CHATROOM_MAX_CHECKS_PER_HOUR", "0"),
        ("CHATROOM_CONTEXT_MESSAGES", "0"),
        ("CHATROOM_CONTEXT_MESSAGES", "21"),
        ("CHATROOM_CONTEXT_TTL_SECONDS", "0"),
        ("CHATROOM_MAX_MESSAGE_CHARS", "49"),
    ],
)
def test_chatroom_integer_bounds_are_validated(clean_environment, monkeypatch, name, value):
    monkeypatch.setenv(name, value)
    with pytest.raises(ConfigurationError):
        Settings.from_env()


@pytest.mark.asyncio
async def test_chatroom_service_accepts_real_settings_and_reaches_probability_gate(
    clean_environment, monkeypatch
):
    class FakeDatabase:
        reserve_calls = 0

        async def reserve_ambient_check(self, **kwargs):
            self.reserve_calls += 1
            return True

    class FakeChatService:
        calls = 0

        async def judge_chatroom(self, **kwargs):
            self.calls += 1
            return "NO_REPLY"

    monkeypatch.setenv("AI_ENABLED", "true")
    monkeypatch.setenv("ALLOW_API_CALLS", "true")
    monkeypatch.setenv("GEMINI_API_KEY", "not-used-by-this-test")
    settings = Settings.from_env()
    database = FakeDatabase()
    chat = FakeChatService()
    interjector = ChatroomInterjector(settings, database, chat, roll=lambda: 0.5)

    result = await interjector.consider(1, 2, 3, "A normal eligible message")

    assert result is None
    assert database.reserve_calls == 0
    assert chat.calls == 0


def test_api_calls_require_a_gemini_key(clean_environment, monkeypatch):
    monkeypatch.setenv("ALLOW_API_CALLS", "true")
    with pytest.raises(ConfigurationError):
        Settings.from_env()


def test_discord_token_is_required(clean_environment, monkeypatch):
    monkeypatch.delenv("DISCORD_TOKEN")
    with pytest.raises(ConfigurationError):
        Settings.from_env()



@pytest.mark.parametrize("value", ["not-a-number", "1,2", "-1", "0", str(2**64)])
def test_invalid_bot_owner_id_is_rejected(clean_environment, monkeypatch, value):
    monkeypatch.setenv("BOT_OWNER_ID", value)
    with pytest.raises(ConfigurationError):
        Settings.from_env()


def test_single_bot_owner_id_is_loaded(clean_environment, monkeypatch):
    monkeypatch.setenv("BOT_OWNER_ID", "123456789012345678")
    assert Settings.from_env().bot_owner_id == 123456789012345678


def test_database_encryption_key_is_required(monkeypatch, clean_environment):
    monkeypatch.delenv("DATABASE_ENCRYPTION_KEY")
    with pytest.raises(ConfigurationError, match="DATABASE_ENCRYPTION_KEY is required"):
        Settings.from_env()


@pytest.mark.parametrize("value", ["not-a-key", "short", ""])
def test_invalid_database_encryption_key_is_rejected(monkeypatch, clean_environment, value):
    monkeypatch.setenv("DATABASE_ENCRYPTION_KEY", value)
    with pytest.raises(ConfigurationError):
        Settings.from_env()
