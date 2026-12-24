from types import SimpleNamespace

import pytest

from gafibot.services.chatroom import (
    ChatroomInterjector,
    parse_ambient_decision,
    validate_gif_url,
)


def settings(**overrides):
    values = {
        "ai_enabled": True,
        "allow_api_calls": True,
        "chatroom_reply_chance": 0.007,
        "chatroom_global_cooldown_seconds": 180,
        "chatroom_user_cooldown_seconds": 900,
        "chatroom_max_checks_per_hour": 4,
        "chatroom_max_checks_per_day": 12,
        "chatroom_context_messages": 8,
        "chatroom_context_ttl_seconds": 120,
        "chatroom_max_message_chars": 600,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


class FakeDatabase:
    def __init__(self, gifs=None, reserved=True):
        self.gifs = gifs or []
        self.reserved = reserved
        self.reserve_calls = 0
        self.gif_calls = 0

    async def reserve_ambient_check(self, **kwargs):
        self.reserve_calls += 1
        return self.reserved

    async def list_chatroom_gifs(self, guild_id):
        self.gif_calls += 1
        return self.gifs


class FakeChatService:
    def __init__(self, result):
        self.result = result
        self.calls = []

    async def judge_chatroom(self, **kwargs):
        self.calls.append(kwargs)
        return self.result


@pytest.mark.asyncio
async def test_failed_probability_gate_never_calls_database_or_ai():
    database = FakeDatabase()
    ai = FakeChatService("TEXT|This should never appear.")
    interjector = ChatroomInterjector(
        settings(), database, ai, roll=lambda: 0.5
    )

    result = await interjector.consider(1, 2, 3, "This is a normal chat message.")

    assert result is None
    assert database.reserve_calls == 0
    assert database.gif_calls == 0
    assert ai.calls == []


@pytest.mark.asyncio
async def test_model_can_choose_silence():
    database = FakeDatabase()
    ai = FakeChatService("NO_REPLY")
    interjector = ChatroomInterjector(
        settings(), database, ai, roll=lambda: 0.0
    )

    result = await interjector.consider(1, 2, 3, "A normal chat message.")

    assert result is None
    assert database.reserve_calls == 1
    assert len(ai.calls) == 1


@pytest.mark.asyncio
async def test_text_interjection_is_short_and_neutral():
    database = FakeDatabase()
    ai = FakeChatService("TEXT|I think the keyboard needs a coffee break.")
    interjector = ChatroomInterjector(
        settings(), database, ai, roll=lambda: 0.0
    )

    result = await interjector.consider(1, 2, 3, "The keyboard is working overtime.")

    assert result is not None
    assert result.kind == "text"
    assert result.value == "I think the keyboard needs a coffee break."
    assert ai.calls[0]["context"] == ["The keyboard is working overtime."]


@pytest.mark.asyncio
async def test_gif_choice_must_match_server_allowlist():
    gifs = [
        {
            "label": "surprised",
            "url": "https://media.giphy.com/media/example/giphy.gif",
        }
    ]
    database = FakeDatabase(gifs=gifs)
    ai = FakeChatService("GIF|surprised")
    interjector = ChatroomInterjector(
        settings(), database, ai, roll=lambda: 0.0
    )

    result = await interjector.consider(1, 2, 3, "That was unexpected.")

    assert result is not None
    assert result.kind == "gif"
    assert result.value == "surprised"
    assert result.url == gifs[0]["url"]
    assert ai.calls[0]["gif_labels"] == ["surprised"]


@pytest.mark.asyncio
async def test_serious_context_is_skipped_before_random_gate():
    database = FakeDatabase()
    ai = FakeChatService("TEXT|Not used.")
    interjector = ChatroomInterjector(
        settings(), database, ai, roll=lambda: 0.0
    )

    result = await interjector.consider(1, 2, 3, "I really need help, this is serious.")

    assert result is None
    assert database.reserve_calls == 0
    assert ai.calls == []
    assert (1, 2) not in interjector._buffers


def test_protocol_rejects_mentions_links_and_unknown_gifs():
    assert parse_ambient_decision("TEXT|Hey @everyone", []) is None
    assert parse_ambient_decision("TEXT|Look at https://example.com", []) is None
    assert parse_ambient_decision("GIF|not-approved", ["surprised"]) is None
    assert parse_ambient_decision("unexpected output", []) is None


def test_gif_url_requires_https_direct_file_and_approved_host():
    assert validate_gif_url("https://media.giphy.com/media/example/giphy.gif")
    assert validate_gif_url("https://cdn.discordapp.com/attachments/1/2/example.gif")
    assert not validate_gif_url("http://media.giphy.com/media/example/giphy.gif")
    assert not validate_gif_url("https://example.com/image.gif")
    assert not validate_gif_url("https://media.giphy.com/media/example/giphy.mp4")
    assert not validate_gif_url("https://media.giphy.com.evil.example/example.gif")



def test_forget_can_remove_a_user_from_the_ephemeral_buffer():
    interjector = ChatroomInterjector(
        settings(), FakeDatabase(), FakeChatService("NO_REPLY"), roll=lambda: 0.5
    )
    interjector._recent_context(1, 2, 10, "first message")
    interjector._recent_context(1, 2, 11, "second message")

    interjector.clear_user_everywhere(10)

    remaining = interjector._buffers[(1, 2)]
    assert [line.user_id for line in remaining] == [11]



@pytest.mark.asyncio
async def test_noneligible_message_clears_previous_context_before_returning():
    interjector = ChatroomInterjector(
        settings(), FakeDatabase(), FakeChatService("NO_REPLY"), roll=lambda: 0.0
    )
    interjector._recent_context(1, 2, 10, "A normal previous message.")

    result = await interjector.consider(1, 2, 11, "https://example.com")

    assert result is None
    assert (1, 2) not in interjector._buffers


@pytest.mark.asyncio
async def test_disabled_chatroom_clears_previous_context():
    interjector = ChatroomInterjector(
        settings(allow_api_calls=False),
        FakeDatabase(),
        FakeChatService("NO_REPLY"),
        roll=lambda: 0.0,
    )
    interjector._recent_context(1, 2, 10, "A normal previous message.")

    result = await interjector.consider(1, 2, 11, "Another normal message")

    assert result is None
    assert (1, 2) not in interjector._buffers
