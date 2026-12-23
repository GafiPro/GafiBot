from pathlib import Path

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
    assert reason == "Atingiste o limite diário de pedidos."
    await database.close()
