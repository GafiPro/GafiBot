from types import SimpleNamespace

import pytest

from gafibot.bot import GafiBot


@pytest.mark.asyncio
async def test_guild_application_commands_are_synced_once() -> None:
    class FakeTree:
        def __init__(self) -> None:
            self.copied_guilds = []
            self.synced_guilds = []

        def copy_global_to(self, *, guild) -> None:
            self.copied_guilds.append(guild.id)

        async def sync(self, *, guild):
            self.synced_guilds.append(guild.id)
            return [SimpleNamespace(name="logs_channel")]

    bot = SimpleNamespace(
        tree=FakeTree(),
        _synced_guild_command_guilds=set(),
    )
    guild = SimpleNamespace(id=123456)

    await GafiBot._sync_guild_commands(bot, guild)
    await GafiBot._sync_guild_commands(bot, guild)

    assert bot.tree.copied_guilds == [guild.id]
    assert bot.tree.synced_guilds == [guild.id]
    assert guild.id in bot._synced_guild_command_guilds
