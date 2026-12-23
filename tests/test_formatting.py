from gafibot.utils.formatting import FENCE, sanitise_mentions, split_discord_message


def test_mentions_are_neutralised() -> None:
    value = sanitise_mentions("@everyone <@123> <@&456>")
    assert "@everyone" not in value
    assert "<@123>" not in value
    assert "<@&456>" not in value


def test_long_text_is_split_to_limit() -> None:
    chunks = split_discord_message(("word " * 1200), limit=500)
    assert len(chunks) > 1
    assert all(len(chunk) <= 500 for chunk in chunks)


def test_code_fences_are_balanced_after_splitting() -> None:
    text = FENCE + "python\n" + ("print('hello')\n" * 100) + FENCE
    chunks = split_discord_message(text, limit=180)
    assert len(chunks) > 1
    assert all(len(chunk) <= 180 for chunk in chunks)
    assert all(chunk.count(FENCE) % 2 == 0 for chunk in chunks)


def test_empty_text_has_fallback() -> None:
    assert split_discord_message("   ")
