from types import SimpleNamespace

import pytest

from gafibot.cogs.admin import _is_configured_bot_owner, AdminCog


@pytest.mark.asyncio
async def test_admin_check_denies_access_when_discord_owner_is_unavailable():
    interaction = SimpleNamespace(
        client=SimpleNamespace(application=SimpleNamespace(owner=None)),
        user=SimpleNamespace(id=123),
    )
    assert not await _is_configured_bot_owner(interaction)


@pytest.mark.asyncio
async def test_admin_check_allows_only_the_discord_application_owner():
    owner_id = 123456789012345678
    client = SimpleNamespace(
        application=SimpleNamespace(owner=SimpleNamespace(id=owner_id))
    )
    owner = SimpleNamespace(client=client, user=SimpleNamespace(id=owner_id))
    other = SimpleNamespace(client=client, user=SimpleNamespace(id=owner_id + 1))

    assert await _is_configured_bot_owner(owner)
    assert not await _is_configured_bot_owner(other)


@pytest.mark.asyncio
async def test_admin_check_fetches_application_info_when_not_cached():
    owner_id = 987654321
    class Client:
        application = None

        async def application_info(self):
            return SimpleNamespace(owner=SimpleNamespace(id=owner_id))

    interaction = SimpleNamespace(
        client=Client(),
        user=SimpleNamespace(id=owner_id),
    )
    assert await _is_configured_bot_owner(interaction)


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
        "logs_channel",
    )
    for name in command_names:
        command = getattr(AdminCog, name)
        assert _is_configured_bot_owner in command.checks
