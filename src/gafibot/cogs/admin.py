"""Guild administrator commands."""

from __future__ import annotations

import logging

import discord
from discord import app_commands
from discord.ext import commands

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
        state = "ativadas" if enabled else "desativadas"
        await interaction.response.send_message(
            f"As respostas de IA foram **{state}** neste servidor.",
            ephemeral=True,
        )

    @app_commands.command(name="ai_channel", description="Define o canal onde o GafiBot pode responder.")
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
            f"O GafiBot está limitado a {channel.mention}."
            if channel is not None
            else "O GafiBot pode responder em qualquer canal."
        )
        await interaction.response.send_message(
            message,
            ephemeral=True,
            allowed_mentions=discord.AllowedMentions.none(),
        )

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
