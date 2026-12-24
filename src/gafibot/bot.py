"""Discord client and event routing."""

from __future__ import annotations

import asyncio
import logging
import re
import traceback

import discord
from discord import app_commands
from discord.ext import commands, tasks

from gafibot.ai.base import AIProvider
from gafibot.ai.gemini import AIProviderError, GeminiProvider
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
        self._error_log_lock = asyncio.Lock()
        self._next_error_log_at = 0.0
        self._suppressed_error_logs = 0
        self._synced_guild_command_guilds: set[int] = set()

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
            await self.report_error("Syncing Discord application commands", exc)

    @tasks.loop(hours=1)
    async def retention_cleanup(self) -> None:
        await self.database.purge_expired()

    @retention_cleanup.before_loop
    async def before_retention_cleanup(self) -> None:
        await self.wait_until_ready()

    @retention_cleanup.error
    async def retention_cleanup_error(self, error: BaseException) -> None:
        logger.error("Retention cleanup task failed (%s).", type(error).__name__)
        await self.report_error("Background retention cleanup", error)

    async def on_ready(self) -> None:
        user_id = self.user.id if self.user else "unknown"
        logger.info("Connected to Discord as %s (ID %s).", self.user, user_id)
        for guild in self.guilds:
            await self._sync_guild_commands(guild)

    async def _sync_guild_commands(self, guild: discord.Guild) -> None:
        """Publish the current application commands to a guild immediately."""
        if guild.id in self._synced_guild_command_guilds:
            return

        self.tree.copy_global_to(guild=guild)
        try:
            synced = await self.tree.sync(guild=guild)
        except discord.HTTPException as exc:
            logger.error(
                "Application command sync failed for guild %s (%s).",
                guild.id,
                type(exc).__name__,
            )
            await self.report_error(f"Syncing application commands in guild {guild.id}", exc)
            return

        self._synced_guild_command_guilds.add(guild.id)
        command_names = ", ".join(sorted(command.name for command in synced))
        logger.info(
            "Synced %s application commands for guild %s: %s",
            len(synced),
            guild.id,
            command_names or "none",
        )

    async def on_guild_join(self, guild: discord.Guild) -> None:
        await self._sync_guild_commands(guild)

    async def on_guild_remove(self, guild: discord.Guild) -> None:
        self._synced_guild_command_guilds.discard(guild.id)

    async def report_error(self, source: str, error: BaseException) -> None:
        """Send a privacy-safe diagnostic to the configured Discord log channel."""
        try:
            channel_id = await self.database.get_logs_channel()
        except Exception as database_error:
            logger.warning(
                "Could not read the configured error log channel (%s).",
                type(database_error).__name__,
            )
            return

        if channel_id is None:
            return

        loop = asyncio.get_running_loop()
        async with self._error_log_lock:
            if loop.time() < self._next_error_log_at:
                self._suppressed_error_logs += 1
                return
            self._next_error_log_at = loop.time() + 15
            suppressed = self._suppressed_error_logs
            self._suppressed_error_logs = 0

        channel = self.get_channel(channel_id)
        if channel is None:
            try:
                channel = await self.fetch_channel(channel_id)
            except discord.HTTPException as fetch_error:
                logger.warning(
                    "Could not access the configured error log channel (%s).",
                    type(fetch_error).__name__,
                )
                return

        if not isinstance(channel, discord.TextChannel):
            logger.warning("Configured error log destination is not a text channel.")
            return

        frames = traceback.extract_tb(error.__traceback__) if error.__traceback__ else []
        if frames:
            frame = frames[-1]
            location = f"{frame.filename.rsplit('/', 1)[-1]}:{frame.lineno} in {frame.name}"
        else:
            location = "Location unavailable"

        embed = discord.Embed(
            title="Zero Point — Error report",
            description=(
                "An unexpected error occurred. Detailed diagnostic information remains "
                "in the hosting console."
            ),
            colour=discord.Colour.red(),
            timestamp=discord.utils.utcnow(),
        )
        embed.add_field(name="Source", value=source[:200], inline=True)
        embed.add_field(name="Exception", value=type(error).__name__[:100], inline=True)
        embed.add_field(name="Code location", value=location[:200], inline=False)
        if suppressed:
            embed.add_field(
                name="Additional errors suppressed",
                value=f"{suppressed} additional error notification(s) in the last 15 seconds.",
                inline=False,
            )
        embed.set_footer(text="User messages, conversation contents and credentials are not included.")

        try:
            await channel.send(
                embed=embed,
                allowed_mentions=discord.AllowedMentions.none(),
            )
        except discord.HTTPException as send_error:
            logger.warning(
                "Could not deliver an error report to Discord (%s).",
                type(send_error).__name__,
            )

    async def on_app_command_error(
        self,
        interaction: discord.Interaction,
        error: app_commands.AppCommandError,
    ) -> None:
        if isinstance(error, app_commands.CheckFailure):
            return
        original = error.original if isinstance(error, app_commands.CommandInvokeError) else error
        command_name = interaction.command.name if interaction.command else "unknown"
        source = f"Slash command /{command_name}"
        logger.error("%s failed (%s).", source, type(original).__name__)
        await self.report_error(source, original)

    async def on_command_error(
        self,
        context: commands.Context,
        error: commands.CommandError,
    ) -> None:
        if isinstance(error, (commands.CommandNotFound, commands.CheckFailure)):
            return
        original = error.original if isinstance(error, commands.CommandInvokeError) else error
        command_name = context.command.qualified_name if context.command else "unknown"
        source = f"Text command {command_name}"
        logger.error("%s failed (%s).", source, type(original).__name__)
        await self.report_error(source, original)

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
                embed.set_footer(text=f"Zero Point · {decision.value}")
                await message.channel.send(
                    embed=embed,
                    allowed_mentions=discord.AllowedMentions.none(),
                )
        except discord.HTTPException as exc:
            logger.warning("Chatroom interjection could not be sent (%s).", type(exc).__name__)
            await self.report_error("Sending a chatroom response", exc)

    async def on_message(self, message: discord.Message) -> None:
        if message.author.bot or message.webhook_id is not None or self.user is None:
            return

        # Direct AI conversations are supported only inside guilds.
        if message.guild is None:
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
                        "I am not configured to respond to AI requests right now. "
                        "Please contact the server owner."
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
                        if isinstance(exc.__cause__, AIProviderError):
                            await self.report_error("AI provider request", exc.__cause__)
                        await message.reply(
                            str(exc),
                            mention_author=False,
                            allowed_mentions=discord.AllowedMentions.none(),
                        )
                    except discord.HTTPException as exc:
                        logger.warning("Discord could not send a reply (%s).", type(exc).__name__)
                    except Exception as exc:
                        logger.exception("Unexpected error while handling a chat message.")
                        await self.report_error("Handling an AI chat message", exc)
            elif guild_enabled and allowed_channel is None:
                await message.reply(
                    "AI is blocked on this server until the owner configures an allowed channel. "
                    "I do not process AI conversations in other channels.",
                    mention_author=False,
                    allowed_mentions=discord.AllowedMentions.none(),
                )

            # Mentions and replies are conversational input, not text commands.
            return

        # The ambient feature is deliberately separate from direct mentions/replies.
        if self.chatroom_interjector is not None:
            try:
                await self._handle_chatroom_message(message)
            except Exception as exc:
                logger.exception("Unexpected error while checking the configured chatroom.")
                await self.report_error("Checking the spontaneous chatroom", exc)

        await self.process_commands(message)

    async def close(self) -> None:
        if self.retention_cleanup.is_running():
            self.retention_cleanup.cancel()
        await super().close()
        if self.provider is not None:
            await self.provider.close()
        await self.database.close()
