"""Guild administrator commands."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from gafibot.services.chatroom import LABEL_PATTERN, validate_gif_url

logger = logging.getLogger(__name__)


async def _is_configured_bot_owner(interaction: discord.Interaction) -> bool:
    """Only the Discord application owner may run administrative slash commands."""
    client = interaction.client
    app_info = getattr(client, "application", None)
    if app_info is None:
        try:
            app_info = await client.application_info()
        except discord.HTTPException:
            logger.warning("Could not retrieve Discord application ownership information.")
            return False
    owner = getattr(app_info, "owner", None)
    return owner is not None and interaction.user.id == owner.id

class AdminCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="ai_toggle", description="Enable or disable AI replies in this server.")
    @app_commands.check(_is_configured_bot_owner)
    async def ai_toggle(self, interaction: discord.Interaction, enabled: bool) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        await self.bot.database.set_guild_enabled(interaction.guild_id, enabled)
        if not enabled:
            interjector = getattr(self.bot, "chatroom_interjector", None)
            if interjector is not None:
                interjector.clear_guild(interaction.guild_id)
        state = "enabled" if enabled else "disabled"
        await interaction.response.send_message(
            f"AI replies have been **{state}** in this server.",
            ephemeral=True,
        )

    @app_commands.command(name="ai_channel", description="Set the only channel where Zero Point can send prompts to Gemini.")
    @app_commands.check(_is_configured_bot_owner)
    async def ai_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        await self.bot.database.set_guild_channel(
            interaction.guild_id,
            channel.id if channel is not None else None,
        )
        message = (
            f"Direct Zero Point replies are limited to {channel.mention}."
            if channel is not None
            else "Direct AI replies are disabled. Select a channel with /ai_channel to enable them."
        )
        await interaction.response.send_message(
            message,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="chatroom", description="Choose the channel for rare, spontaneous Zero Point interjections.")
    @app_commands.check(_is_configured_bot_owner)
    async def chatroom(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        await self.bot.database.set_chatroom_channel(interaction.guild_id, channel.id)
        interjector = getattr(self.bot, "chatroom_interjector", None)
        if interjector is not None:
            interjector.clear_guild(interaction.guild_id)
        await interaction.response.send_message(
            f"Chatroom set to {channel.mention}. Zero Point will only consider spontaneous interjections in that channel.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="chatroom_off", description="Disable spontaneous Zero Point interjections.")
    @app_commands.check(_is_configured_bot_owner)
    async def chatroom_off(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        await self.bot.database.set_chatroom_channel(interaction.guild_id, None)
        interjector = getattr(self.bot, "chatroom_interjector", None)
        if interjector is not None:
            interjector.clear_guild(interaction.guild_id)
        await interaction.response.send_message(
            "Spontaneous interjections are disabled. Normal direct replies remain available.",
            ephemeral=True,
        )

    @app_commands.command(name="chatroom_status", description="Show the spontaneous chatroom configuration.")
    @app_commands.check(_is_configured_bot_owner)
    async def chatroom_status(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        channel_id = await self.bot.database.get_chatroom_channel(interaction.guild_id)
        gifs = await self.bot.database.list_chatroom_gifs(interaction.guild_id)
        channel = self.bot.get_channel(channel_id) if channel_id is not None else None
        settings = self.bot.settings
        guild_enabled = await self.bot.database.is_guild_enabled(interaction.guild_id)
        active = (
            channel_id is not None
            and self.bot.chat_service is not None
            and settings.ai_enabled
            and settings.allow_api_calls
            and guild_enabled
            and settings.chatroom_reply_chance > 0
        )
        if active:
            state = "Active"
        elif channel_id is None:
            state = "No channel configured"
        elif not guild_enabled or not settings.ai_enabled:
            state = "AI is disabled in this server or globally"
        elif settings.chatroom_reply_chance <= 0:
            state = "Probability is set to 0%"
        elif self.bot.chat_service is None:
            state = "Gemini integration is not configured"
        elif not settings.allow_api_calls:
            state = "API requests are blocked by configuration"
        else:
            state = "Inactive"
        embed = discord.Embed(
            title="Zero Point — Chatroom",
            colour=discord.Colour.green() if active else discord.Colour.orange(),
        )
        embed.add_field(
            name="Status",
            value=state,
            inline=True,
        )
        embed.add_field(
            name="Channel",
            value=channel.mention if isinstance(channel, discord.TextChannel) else "Not set",
            inline=True,
        )
        embed.add_field(
            name="Initial probability",
            value=f"{settings.chatroom_reply_chance * 100:.2f}% per eligible message",
            inline=True,
        )
        embed.add_field(
            name="Safety limits",
            value=(
                f"Global cooldown: {settings.chatroom_global_cooldown_seconds}s\n"
                f"Per-user cooldown: {settings.chatroom_user_cooldown_seconds}s\n"
                f"Maximum checks: {settings.chatroom_max_checks_per_hour}/per hour and "
                f"{settings.chatroom_max_checks_per_day}/per day"
            ),
            inline=False,
        )
        embed.add_field(
            name="GIF library",
            value=f"{len(gifs)} GIF(s) approved by the bot owner",
            inline=True,
        )
        embed.add_field(
            name="Context",
            value=(
                f"Up to {settings.chatroom_context_messages} messages / "
                f"{settings.chatroom_context_ttl_seconds}s in RAM; not stored in the database."
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="chatroom_gif_add", description="Add an approved GIF to the chatroom library.")
    @app_commands.check(_is_configured_bot_owner)
    @app_commands.describe(
        label="Short label the AI can select (e.g. shocked)",
        url="Direct HTTPS URL to an approved GIF file",
    )
    async def chatroom_gif_add(
        self,
        interaction: discord.Interaction,
        label: str,
        url: str,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        if not LABEL_PATTERN.fullmatch(label.strip()):
            await interaction.response.send_message(
                "The label must be 1–24 characters: letters, numbers, hyphens or underscores.",
                ephemeral=True,
            )
            return
        if not validate_gif_url(url):
            await interaction.response.send_message(
                "URL rejected. Use a direct HTTPS link ending in .gif, hosted on media.giphy.com, "
                "cdn.discordapp.com or media.discordapp.net. Manually confirm that the GIF is appropriate.",
                ephemeral=True,
            )
            return
        added, reason = await self.bot.database.add_chatroom_gif(
            interaction.guild_id,
            label.strip(),
            url.strip(),
            maximum=20,
        )
        if not added:
            await interaction.response.send_message(reason or "Could not add the GIF.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"GIF **{label.strip()}** added to the approved library.",
            ephemeral=True,
        )

    @app_commands.command(name="chatroom_gif_remove", description="Remove a GIF from the chatroom library.")
    @app_commands.check(_is_configured_bot_owner)
    async def chatroom_gif_remove(
        self, interaction: discord.Interaction, label: str
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        removed = await self.bot.database.remove_chatroom_gif(interaction.guild_id, label)
        await interaction.response.send_message(
            f"GIF **{label}** removed." if removed else f"Could not find GIF **{label}**.",
            ephemeral=True,
        )

    @app_commands.command(name="chatroom_gif_list", description="List the approved chatroom GIFs.")
    @app_commands.check(_is_configured_bot_owner)
    async def chatroom_gif_list(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        gifs = await self.bot.database.list_chatroom_gifs(interaction.guild_id)
        description = "\n".join(f"• **{gif['label']}**" for gif in gifs) or "There are no approved GIFs yet."
        embed = discord.Embed(
            title="Chatroom GIF library",
            description=description,
            colour=discord.Colour.blurple(),
        )
        embed.set_footer(text="Only the Discord application owner can manage this library.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="ai_usage", description="Show approximate AI usage in this server.")
    @app_commands.check(_is_configured_bot_owner)
    async def ai_usage(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("This command can only be used in a server.", ephemeral=True)
            return
        today, month = await self.bot.database.usage_stats(interaction.guild_id)
        embed = discord.Embed(
            title="Zero Point — Usage",
            colour=discord.Colour.blurple(),
            description="Count of reserved requests; this is not a provider invoice.",
        )
        embed.add_field(name="Last 24 hours", value=str(today), inline=True)
        embed.add_field(name="Last 30 days", value=str(month), inline=True)
        embed.add_field(
            name="Configured limits",
            value=(
                f"Per user/day: {self.bot.settings.max_user_requests_per_day}\n"
                f"Per server/day: {self.bot.settings.max_guild_requests_per_day}\n"
                f"Global/30 days: {self.bot.settings.max_monthly_requests}"
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="owner_status", description="Show global diagnostics to the bot owner.")
    @app_commands.check(_is_configured_bot_owner)
    @app_commands.command(
        name="logs_channel",
        description="Set or disable the bot's global error log channel.",
    )
    @app_commands.check(_is_configured_bot_owner)
    @app_commands.describe(channel="Text channel for technical error reports; omit to disable.")
    async def logs_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        guild = interaction.guild
        if guild is None or interaction.guild_id is None:
            await interaction.response.send_message(
                "This command can only be used in a server.",
                ephemeral=True,
            )
            return

        if channel is None:
            await self.bot.database.set_logs_channel(None)
            await interaction.response.send_message(
                "Discord error reporting has been disabled.",
                ephemeral=True,
            )
            return

        if channel.guild.id != guild.id:
            await interaction.response.send_message(
                "The log channel must belong to this server.",
                ephemeral=True,
            )
            return

        bot_member = guild.me
        if bot_member is None and self.bot.user is not None:
            bot_member = guild.get_member(self.bot.user.id)
        if bot_member is None:
            await interaction.response.send_message(
                "I could not verify my permissions in that channel.",
                ephemeral=True,
            )
            return

        permissions = channel.permissions_for(bot_member)
        if not (permissions.view_channel and permissions.send_messages and permissions.embed_links):
            await interaction.response.send_message(
                "I need permission to view the channel, send messages and embed links there.",
                ephemeral=True,
            )
            return

        await self.bot.database.set_logs_channel(channel.id)
        await interaction.response.send_message(
            f"Global error reports will be sent to {channel.mention}. "
            "Reports contain technical error details and code location, but not message contents, "
            "API keys or tokens. Use /logs_channel without a channel to disable reporting.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    async def owner_status(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(title="Zero Point — Global diagnostics", colour=discord.Colour.blurple())
        embed.add_field(name="Servers", value=str(len(self.bot.guilds)), inline=True)
        embed.add_field(name="Discord latency", value=f"{self.bot.latency * 1000:.0f} ms", inline=True)
        embed.add_field(name="AI connection", value="Configured" if self.bot.chat_service else "Not configured", inline=True)
        embed.add_field(name="Model", value=self.bot.settings.gemini_model, inline=True)
        embed.add_field(name="API requests allowed", value="Yes" if self.bot.settings.allow_api_calls else "No", inline=True)
        provider = getattr(self.bot, "provider", None)
        if provider is not None:
            embed.add_field(
                name="Model failover",
                value=provider.status_summary(),
                inline=False,
            )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.CheckFailure):
            message = "This command is restricted to the Discord application owner."
        else:
            original = (
                error.original
                if isinstance(error, app_commands.CommandInvokeError)
                else error
            )
            logger.warning("Admin command failed (%s).", type(original).__name__)
            command_name = interaction.command.name if interaction.command else "unknown"
            report_error = getattr(self.bot, "report_error", None)
            if report_error is not None:
                await report_error(f"Slash command /{command_name}", original)
            message = "The command could not be completed."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
