from pathlib import Path
import sqlite3

import pytest

from gafibot.database import Database


@pytest.mark.asyncio
async def test_context_isolated_and_can_be_deleted(tmp_path: Path) -> None:
    database = Database(tmp_path / "test.sqlite3", 24, 10)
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
    database = Database(tmp_path / "usage.sqlite3", 24, 10)
    await database.connect()
    allowed, reason = await database.reserve_usage(1, 100, 1, 10, 10)
    assert allowed and reason is None
    allowed, reason = await database.reserve_usage(1, 100, 1, 10, 10)
    assert not allowed
    assert reason == "You have reached the daily request limit."
    await database.close()


@pytest.mark.asyncio
async def test_chatroom_channel_and_gif_library_are_persistent(tmp_path: Path) -> None:
    database = Database(tmp_path / "chatroom.sqlite3", 24, 10)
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
    database = Database(tmp_path / "ambient.sqlite3", 24, 10)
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

    database = Database(path, 24, 10)
    await database.connect()
    await database.set_chatroom_channel(77, 1234)
    assert await database.get_chatroom_channel(77) == 1234
    await database.close()



@pytest.mark.asyncio
async def test_ambient_hourly_and_daily_caps_are_enforced(tmp_path: Path) -> None:
    database = Database(tmp_path / "ambient-caps.sqlite3", 24, 10)
    await database.connect()

    assert await database.reserve_ambient_check(1, 10, 0, 0, 1, 12)
    assert not await database.reserve_ambient_check(1, 11, 0, 0, 1, 12)

    assert await database.reserve_ambient_check(2, 10, 0, 0, 10, 1)
    assert not await database.reserve_ambient_check(2, 11, 0, 0, 10, 1)

    await database.close()



@pytest.mark.asyncio
async def test_language_defaults_to_english_and_rejects_other_preferences(tmp_path: Path) -> None:
    database = Database(tmp_path / "language.sqlite3", 24, 10)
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

    database = Database(path, 24, 10)
    await database.connect()

    assert (await database.get_user_preferences(1, 100))["language"] == "en"
    cursor = await database._conn().execute(
        "SELECT language FROM user_settings WHERE guild_id='1' AND user_id='100'"
    )
    row = await cursor.fetchone()
    await cursor.close()
    assert row["language"] == "en"
    await database.close()
