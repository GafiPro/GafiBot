"""Discord client and event routing."""

from __future__ import annotations

import logging
import re

import discord
from discord.ext import commands, tasks

from gafibot.ai.base import AIProvider
from gafibot.ai.gemini import GeminiProvider
from gafibot.config import Settings
from gafibot.database import Database
from gafibot.services.chat import ChatError, ChatService
from gafibot.services.chatroom import ChatroomInterjector
from gafibot.security.routing import is_ai_channel_allowed
from gafibot.utils.formatting import split_discord_message

logger = logging.getLogger(__name__)


class GafiBot(commands.Bot):
    def __init__(self, settings: Settings) -> None:
        intents = discord.Intents.default()
        intents.message_content = True
        super().__init__(
            command_prefix=commands.when_mentioned,
            intents=intents,
            allowed_mentions=discord.AllowedMentions.none(),
            help_command=None,
        )
        self.settings = settings
        self.database = Database(
            settings.database_path,
            settings.context_ttl_hours,
            settings.max_context_messages,
            settings.database_encryption_key,
        )
        self.provider: AIProvider | None = None
        self.chat_service: ChatService | None = None
        self.chatroom_interjector: ChatroomInterjector | None = None

    async def setup_hook(self) -> None:
        await self.database.connect()
        await self.database.purge_expired()
        if self.settings.gemini_api_key:
            self.provider = GeminiProvider(self.settings)
            self.chat_service = ChatService(self.settings, self.database, self.provider)
            self.chatroom_interjector = ChatroomInterjector(
                self.settings,
                self.database,
                self.chat_service,
            )

        from gafibot.cogs.admin import AdminCog
        from gafibot.cogs.general import GeneralCog

        await self.add_cog(GeneralCog(self))
        await self.add_cog(AdminCog(self))
        self.retention_cleanup.start()

        try:
            synced = await self.tree.sync()
            logger.info("Synced %s application commands.", len(synced))
        except discord.HTTPException as exc:
            logger.error("Application command sync failed (%s).", type(exc).__name__)

    @tasks.loop(hours=1)
    async def retention_cleanup(self) -> None:
        await self.database.purge_expired()

    @retention_cleanup.before_loop
    async def before_retention_cleanup(self) -> None:
        await self.wait_until_ready()

    async def on_ready(self) -> None:
        user_id = self.user.id if self.user else "unknown"
        logger.info("Connected to Discord as %s (ID %s).", self.user, user_id)

    async def _handle_chatroom_message(self, message: discord.Message) -> None:
        """Check only the configured channel; all other server messages are ignored here."""
        if self.chatroom_interjector is None or message.guild is None:
            return

        channel_id = await self.database.get_chatroom_channel(message.guild.id)
        if channel_id is None or channel_id != message.channel.id:
            return

        if (
            message.type is not discord.MessageType.default
            or message.attachments
            or message.mentions
            or message.role_mentions
            or message.mention_everyone
        ):
            self.chatroom_interjector.clear_channel(message.guild.id, message.channel.id)
            return

        if not await self.database.is_guild_enabled(message.guild.id):
            self.chatroom_interjector.clear_channel(message.guild.id, message.channel.id)
            return

        decision = await self.chatroom_interjector.consider(
            guild_id=message.guild.id,
            channel_id=message.channel.id,
            user_id=message.author.id,
            content=message.content,
        )
        if decision is None:
            return

        try:
            if decision.kind == "text":
                await message.channel.send(
                    decision.value,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
            elif decision.kind == "gif" and decision.url:
                embed = discord.Embed(colour=discord.Colour.blurple())
                embed.set_image(url=decision.url)
                embed.set_footer(text=f"GafiBot · {decision.value}")
                await message.channel.send(
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
        except discord.HTTPException as exc:
            logger.warning("Chatroom interjection could not be sent (%s).", type(exc).__name__)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.webhook_id is not None or self.user is None:
            return

        if message.guild is None:
            # Mention/reply messages have already been handled as AI chat above.
        # Do not pass them to the text-command parser, which would interpret
        # the first word (for example, "hello") as a command name.
        if not mentioned and not replied_to_bot:
            await self.process_commands(message)
            return

        mentioned = self.user in message.mentions
        replied_to_bot = False
        reference = message.reference

        if reference and reference.message_id:
            resolved = reference.resolved
            if not isinstance(resolved, discord.Message):
                try:
                    resolved = await message.channel.fetch_message(reference.message_id)
                except (discord.NotFound, discord.Forbidden, discord.HTTPException):
                    resolved = None
            replied_to_bot = (
                isinstance(resolved, discord.Message)
                and resolved.author.id == self.user.id
            )

        if mentioned or replied_to_bot:
            if self.chatroom_interjector is not None:
                self.chatroom_interjector.clear_channel(message.guild.id, message.channel.id)

            guild_enabled = await self.database.is_guild_enabled(message.guild.id)
            allowed_channel = await self.database.get_guild_channel(message.guild.id)
            channel_allowed = is_ai_channel_allowed(allowed_channel, message.channel.id)

            if guild_enabled and channel_allowed:
                if self.chat_service is None:
                    response = (
                        "I am not configured to use AI yet. "
                        "The bot owner must add the Gemini key as a hosting Secret "
                        "and review the usage configuration."
                    )
                    await message.reply(
                        response,
                        mention_author=False,
                        allowed_mentions=discord.AllowedMentions.none(),
                    )
                else:
                    prompt = re.sub(rf"<@!?{self.user.id}>", "", message.content).strip()
                    if not prompt and replied_to_bot:
                        prompt = "Continue the conversation based on my previous reply."
                    if not prompt:
                        prompt = "Hello! How can I help?"

                    try:
                        async with message.channel.typing():
                            answer = await self.chat_service.respond(
                                message.guild.id,
                                message.channel.id,
                                message.author.id,
                                prompt,
                            )
                        chunks = split_discord_message(answer)
                        for index, chunk in enumerate(chunks):
                            if index == 0:
                                await message.reply(
                                    chunk,
                                    mention_author=False,
                                    allowed_mentions=discord.AllowedMentions.none(),
                                )
                            else:
                                await message.channel.send(
                                    chunk,
                                    allowed_mentions=discord.AllowedMentions.none(),
                                )
                    except ChatError as exc:
                        await message.reply(
                            str(exc),
                            mention_author=False,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                    except discord.HTTPException as exc:
                        logger.warning("Discord could not send a reply (%s).", type(exc).__name__)
                    except Exception:
                        logger.exception("Unexpected error while handling a chat message.")
            elif guild_enabled and allowed_channel is None:
                await message.reply(
                    "AI is blocked on this server until the owner configures a channel "
                    "with /ai_channel. I do not send messages from other channels to Gemini.",
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

        # The ambient feature is deliberately separate from direct mentions/replies.
        elif self.chatroom_interjector is not None:
            try:
                await self._handle_chatroom_message(message)
            except Exception:
                logger.exception("Unexpected error while checking the configured chatroom.")

        await self.process_commands(message)

    async def close(self) -> None:
        if self.retention_cleanup.is_running():
            self.retention_cleanup.cancel()
        await super().close()
        if self.provider is not None:
            await self.provider.close()
        await self.database.close()
