"""General user-facing commands."""

from __future__ import annotations

import logging
import secrets

import discord
from discord import app_commands
from discord.ext import commands

from gafibot.services.chat import ChatError
from gafibot.security.routing import is_ai_channel_allowed
from gafibot.utils.formatting import split_discord_message

logger = logging.getLogger(__name__)


class GeneralCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    async def _generate(self, interaction: discord.Interaction, prompt: str) -> None:
        service = getattr(self.bot, "chat_service", None)
        if service is None:
            await interaction.response.send_message(
                "The AI integration is not configured yet.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if interaction.guild_id is None:
            await interaction.response.send_message(
                "AI commands only work in a server and in the channel configured by the bot owner.",
                ephemeral=True,
            )
            return

        enabled = await self.bot.database.is_guild_enabled(interaction.guild_id)
        if not enabled:
            await interaction.response.send_message(
                "AI replies are disabled in this server.",
                ephemeral=True,
            )
            return

        allowed_channel = await self.bot.database.get_guild_channel(interaction.guild_id)
        if not is_ai_channel_allowed(allowed_channel, interaction.channel_id):
            message = (
                "No AI channel is configured yet. The bot owner must use /ai_channel."
                if allowed_channel is None
                else "Zero Point can only send messages to Gemini in the channel configured by the bot owner."
            )
            await interaction.response.send_message(message, ephemeral=True)
            return

        await interaction.response.defer(thinking=True)
        try:
            answer = await service.respond(
                interaction.guild_id or 0,
                interaction.channel_id or 0,
                interaction.user.id,
                prompt,
            )
        except ChatError as exc:
            answer = str(exc)
        except Exception:
            logger.exception("Unexpected error in an AI slash command.")
            answer = "An unexpected error occurred. Please try again later."

        for chunk in split_discord_message(answer):
            await interaction.followup.send(
                chunk,
                allowed_mentions=discord.AllowedMentions.none(),
            )

    @app_commands.command(name="help", description="Show the available Zero Point commands.")
    async def help_command(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="Zero Point — Help",
            description="Talk to me in the AI channel selected by the bot owner by mentioning me or replying to one of my messages.",
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="Chat",
            value="**/ask** · Ask the AI\n**/reset** · Clear the current conversation\n"
            "**/forget** · Delete your stored data",
            inline=False,
        )
        embed.add_field(
            name="AI tools",
            value="**/explain** · Explain a topic\n**/translate** · Translate text into English\n"
            "**/summarize** · Summarise text\n**/brainstorm** · Generate ideas\n"
            "**/quiz** · Create questions\n**/code** · Programming help\n**/rewrite** · Rewrite text\n**/joke** · Tell a joke",
            inline=False,
        )
        embed.add_field(
            name="Preferences and fun",
            value="**/personality** · Change response style\n**/language** · English-only responses\n"
            "**/privacy** · View privacy information\n**/status** · Bot status\n"
            "**/coinflip**, **/roll**, **/random** · Quick utilities\n"
            "**/chatroom**, **/chatroom_off**, **/chatroom_status** · Spontaneous replies\n"
            "**/chatroom_gif_add**, **/chatroom_gif_remove**, **/chatroom_gif_list** · Approved GIFs",
            inline=False,
        )
        embed.set_footer(text="Zero Point • AI replies are subject to limits and safety filters")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="ask", description="Ask Zero Point a question.")
    @app_commands.describe(question="The question or request you want to send.")
    async def ask(self, interaction: discord.Interaction, question: str) -> None:
        await self._generate(interaction, question)

    @app_commands.command(name="reset", description="Clear the conversation context in this channel.")
    async def reset(self, interaction: discord.Interaction) -> None:
        await self.bot.database.clear_conversation(
            interaction.guild_id or 0,
            interaction.channel_id or 0,
            interaction.user.id,
        )
        await interaction.response.send_message(
            "The conversation in this channel has been cleared.",
            ephemeral=True,
        )

    @app_commands.command(name="forget", description="Delete your stored context and preferences.")
    async def forget(self, interaction: discord.Interaction) -> None:
        await self.bot.database.forget_user(interaction.user.id)
        interjector = getattr(self.bot, "chatroom_interjector", None)
        if interjector is not None:
            interjector.clear_user_everywhere(interaction.user.id)
        await interaction.response.send_message(
            "Your stored conversation data and preferences have been deleted.",
            ephemeral=True,
        )

    @app_commands.command(name="privacy", description="Explain what data Zero Point stores.")
    async def privacy(self, interaction: discord.Interaction) -> None:
        hours = self.bot.settings.context_ttl_hours
        embed = discord.Embed(
            title="Zero Point Privacy",
            description=(
                f"I only store context from conversations where you mention me or use /ask. "
                f"Context expires after {hours} hour(s), unless deleted earlier."
            ),
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="What is stored",
            value="Messages addressed to the bot, replies and basic usage preferences.",
            inline=False,
        )
        embed.add_field(
            name="What is not stored",
            value="I do not archive all server messages or store API keys in the database.",
            inline=False,
        )
        embed.add_field(
            name="Controls",
            value="Use /reset to clear this channel's context or /forget to delete your data.",
            inline=False,
        )
        embed.add_field(
            name="Storage encryption",
            value=(
                "Saved conversation text and approved GIF URLs are encrypted at rest. "
                "Server, channel and user IDs, settings and usage timestamps are not encrypted."
            ),
            inline=False,
        )
        chatroom_channel_id = (
            await self.bot.database.get_chatroom_channel(interaction.guild_id)
            if interaction.guild_id is not None
            else None
        )
        if chatroom_channel_id is None:
            chatroom_description = "Spontaneous chatroom replies are not enabled in this server."
        else:
            chatroom_channel = self.bot.get_channel(chatroom_channel_id)
            channel_name = (
                chatroom_channel.mention
                if isinstance(chatroom_channel, discord.TextChannel)
                else "a configured channel"
            )
            chatroom_description = (
                f"In chatroom {channel_name}, the bot keeps up to "
                f"{self.bot.settings.chatroom_context_messages} messages in RAM for "
                f"{self.bot.settings.chatroom_context_ttl_seconds} seconds. "
                "They are not stored in the database. Only after a local random check of "
                f"{self.bot.settings.chatroom_reply_chance * 100:.2f}% per eligible message "
                "and passing anti-spam limits can recent context be sent "
                "to Gemini to decide between an interjection or silence."
            )
        embed.add_field(
            name="Spontaneous replies",
            value=chatroom_description,
            inline=False,
        )
        embed.add_field(
            name="Chatroom anti-spam records",
            value=(
                "To apply cooldowns and limits, I temporarily store the server ID, "
                "the user ID and the time of each check, for no more than 48 hours. "
                "I do not store chatroom message text in the database. "
                "The /forget command also deletes these records."
            ),
            inline=False,
        )
        embed.add_field(
            name="AI provider",
            value=(
                "Questions are sent to the Gemini API to generate responses. "
                "Zero Point uses requests with provider-side interaction storage disabled "
                "when that option is supported."
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="status", description="Show basic Zero Point status.")
    async def status(self, interaction: discord.Interaction) -> None:
        service_ready = getattr(self.bot, "chat_service", None) is not None
        settings = self.bot.settings
        embed = discord.Embed(title="Zero Point — Status", colour=discord.Colour.green())
        embed.add_field(name="Discord", value="Online" if self.bot.is_ready() else "Connecting", inline=True)
        embed.add_field(name="AI integration", value="Configured" if service_ready else "Not configured", inline=True)
        embed.add_field(name="AI enabled", value="Yes" if settings.ai_enabled else "No", inline=True)
        embed.add_field(
            name="API requests allowed",
            value="Yes" if settings.allow_api_calls else "No",
            inline=True,
        )
        embed.add_field(name="Primary model", value=settings.gemini_model, inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="personality", description="Choose Zero Point's response style.")
    @app_commands.choices(
        style=[
            app_commands.Choice(name="Default", value="default"),
            app_commands.Choice(name="Professional", value="professional"),
            app_commands.Choice(name="Casual", value="casual"),
            app_commands.Choice(name="Light humour", value="funny"),
            app_commands.Choice(name="Technical", value="technical"),
            app_commands.Choice(name="Concise", value="concise"),
            app_commands.Choice(name="Teacher", value="teacher"),
        ]
    )
    async def personality(
        self, interaction: discord.Interaction, style: app_commands.Choice[str]
    ) -> None:
        await self.bot.database.set_user_preference(
            interaction.guild_id or 0, interaction.user.id, "personality", style.value
        )
        await interaction.response.send_message(
            f"Style changed to **{style.name}**.",
            ephemeral=True,
        )

    @app_commands.command(name="language", description="Show Zero Point's fixed response language.")
    async def language(self, interaction: discord.Interaction) -> None:
        await self.bot.database.set_user_preference(
            interaction.guild_id or 0, interaction.user.id, "language", "en"
        )
        await interaction.response.send_message(
            "Zero Point is configured to respond only in English.",
            ephemeral=True,
        )

    @app_commands.command(name="explain", description="Ask for an explanation of any topic.")
    async def explain(self, interaction: discord.Interaction, topic: str) -> None:
        await self._generate(interaction, f"Explain this topic clearly and in an organised way: {topic}")

    @app_commands.command(name="translate", description="Translate text into English.")
    async def translate(self, interaction: discord.Interaction, text: str) -> None:
        await self._generate(
            interaction,
            f"Translate the following text into English. Preserve its meaning and tone:\n{text}",
        )

    @app_commands.command(name="summarize", description="Summarise a text.")
    async def summarize(self, interaction: discord.Interaction, text: str) -> None:
        await self._generate(
            interaction,
            f"Summarise the following text while keeping the key points:\n{text}",
        )

    @app_commands.command(name="brainstorm", description="Generate ideas for a topic or project.")
    async def brainstorm(self, interaction: discord.Interaction, topic: str) -> None:
        await self._generate(
            interaction,
            f"Generate several original and practical ideas for this topic: {topic}",
        )

    @app_commands.command(name="quiz", description="Create a short quiz about a topic.")
    async def quiz(self, interaction: discord.Interaction, topic: str) -> None:
        await self._generate(
            interaction,
            f"Create a short quiz about {topic}, with 5 multiple-choice questions and answers at the end.",
        )

    @app_commands.command(name="code", description="Get help with programming and code.")
    async def code(self, interaction: discord.Interaction, request: str) -> None:
        await self._generate(
            interaction,
            f"Help with this programming request. Explain your decisions and provide safe code where appropriate:\n{request}",
        )

    @app_commands.command(name="rewrite", description="Rewrite text in a different style.")
    async def rewrite(
        self, interaction: discord.Interaction, text: str, style: str = "natural"
    ) -> None:
        await self._generate(
            interaction,
            f"Rewrite the following text in a {style} style while preserving the original information:\n{text}",
        )

    @app_commands.command(name="joke", description="Ask for a joke suitable for the server.")
    async def joke(self, interaction: discord.Interaction) -> None:
        await self._generate(interaction, "Tell a short joke suitable for a general community.")

    @app_commands.command(name="coinflip", description="Flip a virtual coin.")
    async def coinflip(self, interaction: discord.Interaction) -> None:
        result = secrets.choice(("Heads", "Tails"))
        await interaction.response.send_message(f"🪙 **{result}!**")

    @app_commands.command(name="roll", description="Roll virtual dice.")
    async def roll(
        self,
        interaction: discord.Interaction,
        sides: app_commands.Range[int, 2, 100] = 6,
        count: app_commands.Range[int, 1, 10] = 1,
    ) -> None:
        import random

        results = [random.randint(1, sides) for _ in range(count)]
        await interaction.response.send_message(
            f"🎲 Result: **{', '.join(map(str, results))}** (d{sides})"
        )

    @app_commands.command(name="random", description="Generate a random number within a range.")
    async def random_number(
        self,
        interaction: discord.Interaction,
        minimum: int,
        maximum: int,
    ) -> None:
        import random

        if minimum > maximum:
            await interaction.response.send_message(
                "The minimum value cannot be greater than the maximum.",
                ephemeral=True,
            )
            return
        if maximum - minimum > 1_000_000_000:
            await interaction.response.send_message(
                "The range is too large.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"🎯 Result: **{random.randint(minimum, maximum)}**"
        )
