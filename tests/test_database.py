from pathlib import Path
import sqlite3

import pytest

from gafibot.database import Database
from gafibot.security.crypto import CIPHER_PREFIX, DataCipherError


TEST_KEY = "MDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDAwMDA="
WRONG_KEY = "MTExMTExMTExMTExMTExMTExMTExMTExMTExMTExMTE="


@pytest.mark.asyncio
async def test_context_isolated_and_can_be_deleted(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.sqlite3", 24, 10, TEST_KEY)
    await database.connect()
    await database.add_exchange(1, 10, 100, "hello", "hi")
    await database.add_exchange(1, 10, 200, "private", "response")

    first = await database.get_history(1, 10, 100)
    second = await database.get_history(1, 10, 200)
    assert [item["content"] for item in first] == ["hello", "hi"]
    assert [item["content"] for item in second] == ["private", "response"]

    await database.clear_conversation(1, 10, 100)
    assert await database.get_history(1, 10, 100) == []
    await database.close()


@pytest.mark.asyncio
async def test_daily_usage_limit_is_enforced(tmp_path: Path) -> None:
    database = Database(tmp_path / "usage.sqlite3", 24, 10, TEST_KEY)
    await database.connect()
    allowed, reason = await database.reserve_usage(1, 100, 1, 10, 10)
    assert allowed and reason is None
    allowed, reason = await database.reserve_usage(1, 100, 1, 10, 10)
    assert not allowed
    assert reason == "You have reached the daily request limit."
    await database.close()


@pytest.mark.asyncio
async def test_chatroom_channel_and_gif_library_are_persistent(tmp_path: Path) -> None:
    database = Database(tmp_path / "chatroom.sqlite3", 24, 10, TEST_KEY)
    await database.connect()

    assert await database.get_chatroom_channel(55) is None
    await database.set_chatroom_channel(55, 987)
    assert await database.get_chatroom_channel(55) == 987

    added, reason = await database.add_chatroom_gif(
        55,
        "surprised",
        "https://media.giphy.com/media/example/giphy.gif",
    )
    assert added and reason is None
    gifs = await database.list_chatroom_gifs(55)
    assert gifs == [{
        "label": "surprised",
        "url": "https://media.giphy.com/media/example/giphy.gif",
    }]

    assert await database.remove_chatroom_gif(55, "surprised")
    assert await database.list_chatroom_gifs(55) == []
    await database.set_chatroom_channel(55, None)
    assert await database.get_chatroom_channel(55) is None
    await database.close()


@pytest.mark.asyncio
async def test_ambient_checks_have_global_cooldown_and_caps(tmp_path: Path) -> None:
    database = Database(tmp_path / "ambient.sqlite3", 24, 10, TEST_KEY)
    await database.connect()

    assert await database.reserve_ambient_check(1, 10, 180, 900, 4, 12)
    # The same server is cooling down, even if a different user triggers the next roll.
    assert not await database.reserve_ambient_check(1, 11, 180, 900, 4, 12)
    assert not await database.reserve_ambient_check(1, 10, 180, 900, 4, 12)

    # A different server has independent rate limits.
    assert await database.reserve_ambient_check(2, 10, 180, 900, 4, 12)
    await database.close()


@pytest.mark.asyncio
async def test_existing_database_is_migrated_with_chatroom_column(tmp_path: Path) -> None:
    path = tmp_path / "legacy.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE guild_settings (
            guild_id TEXT PRIMARY KEY,
            ai_enabled INTEGER NOT NULL DEFAULT 1,
            ai_channel_id TEXT
        )
        """
    )
    connection.commit()
    connection.close()

    database = Database(path, 24, 10, TEST_KEY)
    await database.connect()
    await database.set_chatroom_channel(77, 1234)
    assert await database.get_chatroom_channel(77) == 1234
    await database.close()



@pytest.mark.asyncio
async def test_ambient_hourly_and_daily_caps_are_enforced(tmp_path: Path) -> None:
    database = Database(tmp_path / "ambient-caps.sqlite3", 24, 10, TEST_KEY)
    await database.connect()

    assert await database.reserve_ambient_check(1, 10, 0, 0, 1, 12)
    assert not await database.reserve_ambient_check(1, 11, 0, 0, 1, 12)

    assert await database.reserve_ambient_check(2, 10, 0, 0, 10, 1)
    assert not await database.reserve_ambient_check(2, 11, 0, 0, 10, 1)

    await database.close()



@pytest.mark.asyncio
async def test_language_defaults_to_english_and_rejects_other_preferences(tmp_path: Path) -> None:
    database = Database(tmp_path / "language.sqlite3", 24, 10, TEST_KEY)
    await database.connect()

    preferences = await database.get_user_preferences(1, 100)
    assert preferences["language"] == "en"

    with pytest.raises(ValueError, match="English is the only supported bot language"):
        await database.set_user_preference(1, 100, "language", "pt-PT")

    await database.set_user_preference(1, 100, "language", "en")
    assert (await database.get_user_preferences(1, 100))["language"] == "en"
    await database.close()


@pytest.mark.asyncio
async def test_legacy_language_preferences_are_migrated_to_english(tmp_path: Path) -> None:
    path = tmp_path / "legacy-language.sqlite3"
    connection = sqlite3.connect(path)
    connection.execute(
        """
        CREATE TABLE user_settings (
            guild_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            personality TEXT NOT NULL DEFAULT 'default',
            language TEXT NOT NULL DEFAULT 'auto',
            PRIMARY KEY(guild_id, user_id)
        )
        """
    )
    connection.execute(
        "INSERT INTO user_settings(guild_id, user_id, personality, language) VALUES('1', '100', 'default', 'pt-PT')"
    )
    connection.commit()
    connection.close()

    database = Database(path, 24, 10, TEST_KEY)
    await database.connect()

    assert (await database.get_user_preferences(1, 100))["language"] == "en"
    cursor = await database._conn().execute(
        "SELECT language FROM user_settings WHERE guild_id='1' AND user_id='100'"
    )
    row = await cursor.fetchone()
    await cursor.close()
    assert row["language"] == "en"
    await database.close()



@pytest.mark.asyncio
async def test_conversation_content_and_gif_urls_are_encrypted_at_rest(tmp_path: Path) -> None:
    path = tmp_path / "encrypted.sqlite3"
    database = Database(path, 24, 10, TEST_KEY)
    await database.connect()
    await database.add_exchange(1, 10, 100, "private user message", "private assistant answer")
    added, reason = await database.add_chatroom_gif(
        1, "approved", "https://media.giphy.com/media/private/giphy.gif"
    )
    assert added and reason is None
    await database.close()

    connection = sqlite3.connect(path)
    stored_messages = connection.execute(
        "SELECT content FROM conversation_messages ORDER BY id"
    ).fetchall()
    stored_url = connection.execute(
        "SELECT url FROM chatroom_gifs WHERE label='approved'"
    ).fetchone()[0]
    connection.close()

    assert all(value.startswith(CIPHER_PREFIX) for (value,) in stored_messages)
    assert all("private" not in value for (value,) in stored_messages)
    assert stored_url.startswith(CIPHER_PREFIX)
    assert "private" not in stored_url

    reopened = Database(path, 24, 10, TEST_KEY)
    await reopened.connect()
    history = await reopened.get_history(1, 10, 100)
    gifs = await reopened.list_chatroom_gifs(1)
    assert [item["content"] for item in history] == [
        "private user message",
        "private assistant answer",
    ]
    assert gifs[0]["url"] == "https://media.giphy.com/media/private/giphy.gif"
    await reopened.close()


@pytest.mark.asyncio
async def test_legacy_plaintext_rows_are_encrypted_on_startup(tmp_path: Path) -> None:
    path = tmp_path / "legacy-sensitive.sqlite3"
    connection = sqlite3.connect(path)
    connection.executescript(
        """
        CREATE TABLE conversation_messages (
            id INTEGER PRIMARY KEY AUTOINCREMENT,
            guild_id TEXT NOT NULL,
            channel_id TEXT NOT NULL,
            user_id TEXT NOT NULL,
            role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
            content TEXT NOT NULL,
            created_at REAL NOT NULL
        );
        CREATE TABLE chatroom_gifs (
            guild_id TEXT NOT NULL,
            label TEXT NOT NULL COLLATE NOCASE,
            url TEXT NOT NULL,
            created_at REAL NOT NULL,
            PRIMARY KEY(guild_id, label)
        );
        INSERT INTO conversation_messages
            (guild_id, channel_id, user_id, role, content, created_at)
            VALUES ('1', '10', '100', 'user', 'old private prompt', 9999999999);
        INSERT INTO chatroom_gifs
            (guild_id, label, url, created_at)
            VALUES ('1', 'old', 'https://media.giphy.com/media/old/giphy.gif', 9999999999);
        """
    )
    connection.commit()
    connection.close()

    database = Database(path, 24, 10, TEST_KEY)
    await database.connect()
    history = await database.get_history(1, 10, 100)
    gifs = await database.list_chatroom_gifs(1)
    assert history[0]["content"] == "old private prompt"
    assert gifs[0]["url"] == "https://media.giphy.com/media/old/giphy.gif"

    cursor = await database._conn().execute(
        "SELECT content FROM conversation_messages WHERE id=1"
    )
    stored_message = (await cursor.fetchone())["content"]
    await cursor.close()
    assert stored_message.startswith(CIPHER_PREFIX)
    await database.close()


@pytest.mark.asyncio
async def test_encrypted_database_refuses_a_different_key(tmp_path: Path) -> None:
    path = tmp_path / "wrong-key.sqlite3"
    database = Database(path, 24, 10, TEST_KEY)
    await database.connect()
    await database.add_exchange(1, 10, 100, "secret", "answer")
    await database.close()

    wrong_key_database = Database(path, 24, 10, WRONG_KEY)
    with pytest.raises(DataCipherError, match="original key"):
        await wrong_key_database.connect()
    await wrong_key_database.close()


@pytest.mark.asyncio
async def test_global_logs_channel_can_be_set_persisted_and_disabled(tmp_path: Path) -> None:
    path = tmp_path / "logs.sqlite3"
    database = Database(path, 24, 10, TEST_KEY)
    await database.connect()

    assert await database.get_logs_channel() is None
    await database.set_logs_channel(987654321)
    assert await database.get_logs_channel() == 987654321
    await database.close()

    reopened = Database(path, 24, 10, TEST_KEY)
    await reopened.connect()
    assert await reopened.get_logs_channel() == 987654321

    await reopened.set_logs_channel(None)
    assert await reopened.get_logs_channel() is None
    await reopened.close()
