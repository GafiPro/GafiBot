"""Guild administrator commands."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

from gafibot.services.chatroom import LABEL_PATTERN, validate_gif_url

logger = logging.getLogger(__name__)


class AdminCog(commands.Cog):
    def __init__(self, bot: commands.Bot) -> None:
        self.bot = bot

    @app_commands.command(name="ai_toggle", description="Ativa ou desativa as respostas de IA neste servidor.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ai_toggle(self, interaction: discord.Interaction, enabled: bool) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        await self.bot.database.set_guild_enabled(interaction.guild_id, enabled)
        if not enabled:
            interjector = getattr(self.bot, "chatroom_interjector", None)
            if interjector is not None:
                interjector.clear_guild(interaction.guild_id)
        state = "ativadas" if enabled else "desativadas"
        await interaction.response.send_message(
            f"As respostas de IA foram **{state}** neste servidor.",
            ephemeral=True,
        )

    @app_commands.command(name="ai_channel", description="Define o canal onde o GafiBot responde a perguntas diretas.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ai_channel(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel | None = None,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        await self.bot.database.set_guild_channel(
            interaction.guild_id,
            channel.id if channel is not None else None,
        )
        message = (
            f"As respostas diretas do GafiBot estão limitadas a {channel.mention}."
            if channel is not None
            else "As respostas diretas do GafiBot podem acontecer em qualquer canal."
        )
        await interaction.response.send_message(
            message,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="chatroom", description="Escolhe o canal da participação espontânea e rara do GafiBot.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def chatroom(
        self,
        interaction: discord.Interaction,
        channel: discord.TextChannel,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        await self.bot.database.set_chatroom_channel(interaction.guild_id, channel.id)
        interjector = getattr(self.bot, "chatroom_interjector", None)
        if interjector is not None:
            interjector.clear_guild(interaction.guild_id)
        await interaction.response.send_message(
            f"Chatroom definida para {channel.mention}. O GafiBot só vai considerar interjeições nesse canal.",
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

    @app_commands.command(name="chatroom_off", description="Desliga a participação espontânea do GafiBot.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def chatroom_off(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        await self.bot.database.set_chatroom_channel(interaction.guild_id, None)
        interjector = getattr(self.bot, "chatroom_interjector", None)
        if interjector is not None:
            interjector.clear_guild(interaction.guild_id)
        await interaction.response.send_message(
            "A participação espontânea foi desligada. As respostas normais a menções continuam disponíveis.",
            ephemeral=True,
        )

    @app_commands.command(name="chatroom_status", description="Mostra a configuração da participação espontânea.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def chatroom_status(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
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
            state = "Ativa"
        elif channel_id is None:
            state = "Sem canal configurado"
        elif not guild_enabled or not settings.ai_enabled:
            state = "IA desativada neste servidor ou na configuração global"
        elif settings.chatroom_reply_chance <= 0:
            state = "Probabilidade configurada como 0%"
        elif self.bot.chat_service is None:
            state = "Integração Gemini não configurada"
        elif not settings.allow_api_calls:
            state = "Pedidos à API bloqueados por configuração"
        else:
            state = "Inativa"
        embed = discord.Embed(
            title="GafiBot — Chatroom",
            colour=discord.Colour.green() if active else discord.Colour.orange(),
        )
        embed.add_field(
            name="Estado",
            value=state,
            inline=True,
        )
        embed.add_field(
            name="Canal",
            value=channel.mention if isinstance(channel, discord.TextChannel) else "Não definido",
            inline=True,
        )
        embed.add_field(
            name="Probabilidade inicial",
            value=f"{settings.chatroom_reply_chance * 100:.2f}% por mensagem elegível",
            inline=True,
        )
        embed.add_field(
            name="Limites de proteção",
            value=(
                f"Cooldown global: {settings.chatroom_global_cooldown_seconds}s\n"
                f"Cooldown por pessoa: {settings.chatroom_user_cooldown_seconds}s\n"
                f"Máximo de avaliações: {settings.chatroom_max_checks_per_hour}/hora e "
                f"{settings.chatroom_max_checks_per_day}/dia"
            ),
            inline=False,
        )
        embed.add_field(
            name="Biblioteca de GIFs",
            value=f"{len(gifs)} GIF(s) aprovados por administradores",
            inline=True,
        )
        embed.add_field(
            name="Contexto",
            value=(
                f"Até {settings.chatroom_context_messages} mensagens / "
                f"{settings.chatroom_context_ttl_seconds}s em memória; não é guardado na base de dados."
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="chatroom_gif_add", description="Adiciona um GIF aprovado à biblioteca da chatroom.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    @app_commands.describe(
        label="Nome curto que a IA pode selecionar (ex.: shocked)",
        url="URL HTTPS direta de um ficheiro GIF aprovado",
    )
    async def chatroom_gif_add(
        self,
        interaction: discord.Interaction,
        label: str,
        url: str,
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        if not LABEL_PATTERN.fullmatch(label.strip()):
            await interaction.response.send_message(
                "O nome deve ter 1–24 caracteres: letras, números, hífen ou underscore.",
                ephemeral=True,
            )
            return
        if not validate_gif_url(url):
            await interaction.response.send_message(
                "URL recusado. Usa um link HTTPS direto terminado em .gif, alojado em media.giphy.com, "
                "cdn.discordapp.com ou media.discordapp.net. Confirma manualmente que o GIF é adequado.",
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
            await interaction.response.send_message(reason or "Não foi possível adicionar o GIF.", ephemeral=True)
            return
        await interaction.response.send_message(
            f"GIF **{label.strip()}** adicionado à biblioteca aprovada.",
            ephemeral=True,
        )

    @app_commands.command(name="chatroom_gif_remove", description="Remove um GIF da biblioteca da chatroom.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def chatroom_gif_remove(
        self, interaction: discord.Interaction, label: str
    ) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        removed = await self.bot.database.remove_chatroom_gif(interaction.guild_id, label)
        await interaction.response.send_message(
            f"GIF **{label}** removido." if removed else f"Não encontrei o GIF **{label}**.",
            ephemeral=True,
        )

    @app_commands.command(name="chatroom_gif_list", description="Lista os GIFs aprovados para a chatroom.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def chatroom_gif_list(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        gifs = await self.bot.database.list_chatroom_gifs(interaction.guild_id)
        description = "\n".join(f"• **{gif['label']}**" for gif in gifs) or "Ainda não há GIFs aprovados."
        embed = discord.Embed(
            title="Biblioteca de GIFs da chatroom",
            description=description,
            colour=discord.Colour.blurple(),
        )
        embed.set_footer(text="Apenas administradores podem adicionar ou remover GIFs.")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="ai_usage", description="Mostra a utilização aproximada de IA neste servidor.")
    @app_commands.default_permissions(manage_guild=True)
    @app_commands.checks.has_permissions(manage_guild=True)
    async def ai_usage(self, interaction: discord.Interaction) -> None:
        if interaction.guild_id is None:
            await interaction.response.send_message("Este comando só funciona num servidor.", ephemeral=True)
            return
        today, month = await self.bot.database.usage_stats(interaction.guild_id)
        embed = discord.Embed(
            title="GafiBot — Utilização",
            colour=discord.Colour.blurple(),
            description="Contagem de pedidos reservados; não equivale a uma fatura do fornecedor.",
        )
        embed.add_field(name="Últimas 24 horas", value=str(today), inline=True)
        embed.add_field(name="Últimos 30 dias", value=str(month), inline=True)
        embed.add_field(
            name="Limites configurados",
            value=(
                f"Por utilizador/dia: {self.bot.settings.max_user_requests_per_day}\n"
                f"Por servidor/dia: {self.bot.settings.max_guild_requests_per_day}\n"
                f"Global/30 dias: {self.bot.settings.max_monthly_requests}"
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="owner_status", description="Mostra diagnósticos globais ao proprietário do bot.")
    async def owner_status(self, interaction: discord.Interaction) -> None:
        if interaction.user.id not in self.bot.settings.owner_ids:
            await interaction.response.send_message("Não tens permissão para usar este comando.", ephemeral=True)
            return
        embed = discord.Embed(title="GafiBot — Diagnóstico global", colour=discord.Colour.blurple())
        embed.add_field(name="Servidores", value=str(len(self.bot.guilds)), inline=True)
        embed.add_field(name="Latência Discord", value=f"{self.bot.latency * 1000:.0f} ms", inline=True)
        embed.add_field(name="Ligação IA", value="Configurada" if self.bot.chat_service else "Não configurada", inline=True)
        embed.add_field(name="Modelo", value=self.bot.settings.gemini_model, inline=True)
        embed.add_field(name="Pedidos autorizados", value="Sim" if self.bot.settings.allow_api_calls else "Não", inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    async def cog_app_command_error(
        self, interaction: discord.Interaction, error: app_commands.AppCommandError
    ) -> None:
        if isinstance(error, app_commands.MissingPermissions):
            message = "Precisas da permissão **Gerir Servidor** para usar este comando."
        else:
            logger.warning("Admin command failed (%s).", type(error).__name__)
            message = "Não foi possível concluir o comando."
        if interaction.response.is_done():
            await interaction.followup.send(message, ephemeral=True)
        else:
            await interaction.response.send_message(message, ephemeral=True)
