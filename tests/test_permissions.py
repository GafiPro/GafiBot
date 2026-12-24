from types import SimpleNamespace

import pytest

from gafibot.cogs.admin import _is_configured_bot_owner, AdminCog
from gafibot.security.permissions import is_bot_owner


@pytest.mark.parametrize(
    ("user_id", "owner_id", "expected"),
    [
        (100, 100, True),
        (101, 100, False),
        (100, None, False),
        (100, 101, False),
    ],
)
def test_only_the_configured_user_id_is_the_bot_owner(user_id, owner_id, expected):
    assert is_bot_owner(user_id, owner_id) is expected


@pytest.mark.asyncio
async def test_admin_check_denies_everyone_when_owner_id_is_not_configured():
    interaction = SimpleNamespace(
        client=SimpleNamespace(settings=SimpleNamespace(bot_owner_id=None)),
        user=SimpleNamespace(id=123),
    )
    assert not await _is_configured_bot_owner(interaction)


@pytest.mark.asyncio
async def test_admin_check_allows_only_the_configured_owner():
    owner_id = 123456789012345678
    client = SimpleNamespace(settings=SimpleNamespace(bot_owner_id=owner_id))
    owner = SimpleNamespace(client=client, user=SimpleNamespace(id=owner_id))
    other = SimpleNamespace(client=client, user=SimpleNamespace(id=owner_id + 1))

    assert await _is_configured_bot_owner(owner)
    assert not await _is_configured_bot_owner(other)


def test_every_admin_command_has_the_owner_check():
    command_names = (
        "ai_toggle",
        "ai_channel",
        "chatroom",
        "chatroom_off",
        "chatroom_status",
        "chatroom_gif_add",
        "chatroom_gif_remove",
        "chatroom_gif_list",
        "ai_usage",
        "owner_status",
    )
    for name in command_names:
        command = getattr(AdminCog, name)
        assert _is_configured_bot_owner in command.checks
