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
                "A integração de IA ainda não está configurada.",
                ephemeral=True,
                allowed_mentions=discord.AllowedMentions.none(),
            )
            return

        if interaction.guild_id is None:
            await interaction.response.send_message(
                "Os comandos de IA só funcionam num servidor e no canal configurado pelo proprietário.",
                ephemeral=True,
            )
            return

        enabled = await self.bot.database.is_guild_enabled(interaction.guild_id)
        if not enabled:
            await interaction.response.send_message(
                "As respostas de IA estão desativadas neste servidor.",
                ephemeral=True,
            )
            return

        allowed_channel = await self.bot.database.get_guild_channel(interaction.guild_id)
        if not is_ai_channel_allowed(allowed_channel, interaction.channel_id):
            message = (
                "Ainda não existe um canal de IA configurado. O proprietário deve usar /ai_channel."
                if allowed_channel is None
                else "O GafiBot só pode enviar mensagens ao Gemini no canal configurado pelo proprietário."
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
            answer = "Ocorreu um erro inesperado. Tenta novamente mais tarde."

        for chunk in split_discord_message(answer):
            await interaction.followup.send(
                chunk,
                allowed_mentions=discord.AllowedMentions.none(),
            )

    @app_commands.command(name="help", description="Mostra os comandos disponíveis do GafiBot.")
    async def help_command(self, interaction: discord.Interaction) -> None:
        embed = discord.Embed(
            title="GafiBot — Ajuda",
            description="Fala comigo no canal de IA escolhido pelo proprietário, mencionando-me ou respondendo a uma das minhas mensagens.",
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="Conversação",
            value="**/ask** · Perguntar à IA\n**/reset** · Limpar a conversa atual\n"
            "**/forget** · Apagar os teus dados guardados",
            inline=False,
        )
        embed.add_field(
            name="Ferramentas de IA",
            value="**/explain** · Explicar um tema\n**/translate** · Traduzir texto\n"
            "**/summarize** · Resumir texto\n**/brainstorm** · Gerar ideias\n"
            "**/quiz** · Criar perguntas\n**/code** · Ajuda de programação\n**/rewrite** · Reescrever texto",
            inline=False,
        )
        embed.add_field(
            name="Preferências e diversão",
            value="**/personality** · Alterar estilo\n**/language** · Definir idioma\n"
            "**/privacy** · Ver informação de privacidade\n**/status** · Estado do bot\n"
            "**/coinflip**, **/roll**, **/random** · Comandos rápidos\n"
            "**/chatroom**, **/chatroom_off**, **/chatroom_status** · Participação espontânea\n"
            "**/chatroom_gif_add**, **/chatroom_gif_remove**, **/chatroom_gif_list** · GIFs aprovados",
            inline=False,
        )
        embed.set_footer(text="GafiBot • Respostas de IA sujeitas a limites e filtros de segurança")
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="ask", description="Faz uma pergunta ao GafiBot.")
    @app_commands.describe(question="A pergunta ou pedido que queres fazer.")
    async def ask(self, interaction: discord.Interaction, question: str) -> None:
        await self._generate(interaction, question)

    @app_commands.command(name="reset", description="Limpa o contexto da conversa neste canal.")
    async def reset(self, interaction: discord.Interaction) -> None:
        await self.bot.database.clear_conversation(
            interaction.guild_id or 0,
            interaction.channel_id or 0,
            interaction.user.id,
        )
        await interaction.response.send_message(
            "A conversa deste canal foi limpa.",
            ephemeral=True,
        )

    @app_commands.command(name="forget", description="Apaga o contexto e as preferências guardadas sobre ti.")
    async def forget(self, interaction: discord.Interaction) -> None:
        await self.bot.database.forget_user(interaction.user.id)
        interjector = getattr(self.bot, "chatroom_interjector", None)
        if interjector is not None:
            interjector.clear_user_everywhere(interaction.user.id)
        await interaction.response.send_message(
            "Os dados de conversa e as preferências guardadas para a tua conta foram apagados.",
            ephemeral=True,
        )

    @app_commands.command(name="privacy", description="Explica que dados o GafiBot guarda.")
    async def privacy(self, interaction: discord.Interaction) -> None:
        hours = self.bot.settings.context_ttl_hours
        embed = discord.Embed(
            title="Privacidade do GafiBot",
            description=(
                f"Guardo apenas o contexto das conversas em que me mencionas ou usas /ask. "
                f"O contexto expira após {hours} hora(s), salvo limpeza antecipada."
            ),
            colour=discord.Colour.blurple(),
        )
        embed.add_field(
            name="O que é guardado",
            value="Mensagens dirigidas ao bot, respostas e preferências básicas de utilização.",
            inline=False,
        )
        embed.add_field(
            name="O que não é guardado",
            value="Não arquivo todas as mensagens do servidor nem guardo chaves API na base de dados.",
            inline=False,
        )
        embed.add_field(
            name="Controlos",
            value="Usa /reset para limpar o contexto deste canal ou /forget para apagar os teus dados.",
            inline=False,
        )
        chatroom_channel_id = (
            await self.bot.database.get_chatroom_channel(interaction.guild_id)
            if interaction.guild_id is not None
            else None
        )
        if chatroom_channel_id is None:
            chatroom_description = "A participação espontânea não está ativa neste servidor."
        else:
            chatroom_channel = self.bot.get_channel(chatroom_channel_id)
            channel_name = (
                chatroom_channel.mention
                if isinstance(chatroom_channel, discord.TextChannel)
                else "um canal configurado"
            )
            chatroom_description = (
                f"Na chatroom {channel_name}, o bot mantém até "
                f"{self.bot.settings.chatroom_context_messages} mensagens em memória por "
                f"{self.bot.settings.chatroom_context_ttl_seconds} segundos. "
                "Não as grava na base de dados. Só depois de um sorteio local de "
                f"{self.bot.settings.chatroom_reply_chance * 100:.2f}% por mensagem elegível "
                "e de passar os limites anti-spam é que o contexto recente pode ser enviado "
                "ao Gemini para decidir entre uma interjeição ou silêncio."
            )
        embed.add_field(
            name="Participação espontânea",
            value=chatroom_description,
            inline=False,
        )
        embed.add_field(
            name="Registos anti-spam da chatroom",
            value=(
                "Para aplicar cooldowns e limites, guardo temporariamente o ID do servidor, "
                "o ID do utilizador e a hora de cada avaliação, durante no máximo 48 horas. "
                "Não guardo o texto das mensagens da chatroom na base de dados. "
                "O comando /forget também apaga estes registos."
            ),
            inline=False,
        )
        embed.add_field(
            name="Fornecedor de IA",
            value=(
                "As perguntas são enviadas à API Gemini para gerar respostas. "
                "O GafiBot usa pedidos sem armazenamento de interação do lado da API "
                "quando essa opção é suportada."
            ),
            inline=False,
        )
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="status", description="Mostra o estado básico do GafiBot.")
    async def status(self, interaction: discord.Interaction) -> None:
        service_ready = getattr(self.bot, "chat_service", None) is not None
        settings = self.bot.settings
        embed = discord.Embed(title="GafiBot — Estado", colour=discord.Colour.green())
        embed.add_field(name="Discord", value="Ligado" if self.bot.is_ready() else "A ligar", inline=True)
        embed.add_field(name="Integração IA", value="Configurada" if service_ready else "Por configurar", inline=True)
        embed.add_field(name="IA ativada", value="Sim" if settings.ai_enabled else "Não", inline=True)
        embed.add_field(
            name="Pedidos à API autorizados",
            value="Sim" if settings.allow_api_calls else "Não",
            inline=True,
        )
        embed.add_field(name="Modelo principal", value=settings.gemini_model, inline=True)
        await interaction.response.send_message(embed=embed, ephemeral=True)

    @app_commands.command(name="personality", description="Escolhe o estilo de resposta do GafiBot.")
    @app_commands.choices(
        style=[
            app_commands.Choice(name="Predefinido", value="default"),
            app_commands.Choice(name="Profissional", value="professional"),
            app_commands.Choice(name="Descontraído", value="casual"),
            app_commands.Choice(name="Humor leve", value="funny"),
            app_commands.Choice(name="Técnico", value="technical"),
            app_commands.Choice(name="Conciso", value="concise"),
            app_commands.Choice(name="Professor", value="teacher"),
        ]
    )
    async def personality(
        self, interaction: discord.Interaction, style: app_commands.Choice[str]
    ) -> None:
        await self.bot.database.set_user_preference(
            interaction.guild_id or 0, interaction.user.id, "personality", style.value
        )
        await interaction.response.send_message(
            f"Estilo alterado para **{style.name}**.",
            ephemeral=True,
        )

    @app_commands.command(name="language", description="Define o idioma preferido das respostas.")
    @app_commands.choices(
        language=[
            app_commands.Choice(name="Automático", value="auto"),
            app_commands.Choice(name="Português de Portugal", value="pt-PT"),
            app_commands.Choice(name="English", value="en"),
        ]
    )
    async def language(
        self, interaction: discord.Interaction, language: app_commands.Choice[str]
    ) -> None:
        await self.bot.database.set_user_preference(
            interaction.guild_id or 0, interaction.user.id, "language", language.value
        )
        await interaction.response.send_message(
            f"Idioma definido para **{language.name}**.",
            ephemeral=True,
        )

    @app_commands.command(name="explain", description="Pede uma explicação sobre qualquer tema.")
    async def explain(self, interaction: discord.Interaction, topic: str) -> None:
        await self._generate(interaction, f"Explica este tema de forma clara e organizada: {topic}")

    @app_commands.command(name="translate", description="Traduz texto para outro idioma.")
    async def translate(
        self, interaction: discord.Interaction, text: str, target_language: str
    ) -> None:
        await self._generate(
            interaction,
            f"Traduz o texto seguinte para {target_language}. Preserva o sentido e o tom:\n{text}",
        )

    @app_commands.command(name="summarize", description="Resume um texto.")
    async def summarize(self, interaction: discord.Interaction, text: str) -> None:
        await self._generate(
            interaction,
            f"Resume o seguinte texto, mantendo os pontos essenciais:\n{text}",
        )

    @app_commands.command(name="brainstorm", description="Gera ideias para um tema ou projeto.")
    async def brainstorm(self, interaction: discord.Interaction, topic: str) -> None:
        await self._generate(
            interaction,
            f"Gera várias ideias originais e práticas para este tema: {topic}",
        )

    @app_commands.command(name="quiz", description="Cria um pequeno quiz sobre um tema.")
    async def quiz(self, interaction: discord.Interaction, topic: str) -> None:
        await self._generate(
            interaction,
            f"Cria um quiz curto sobre {topic}, com 5 perguntas de escolha múltipla e soluções no fim.",
        )

    @app_commands.command(name="code", description="Ajuda com programação e código.")
    async def code(self, interaction: discord.Interaction, request: str) -> None:
        await self._generate(
            interaction,
            f"Ajuda com este pedido de programação. Explica as decisões e apresenta código seguro quando aplicável:\n{request}",
        )

    @app_commands.command(name="rewrite", description="Reescreve um texto num estilo diferente.")
    async def rewrite(
        self, interaction: discord.Interaction, text: str, style: str = "natural"
    ) -> None:
        await self._generate(
            interaction,
            f"Reescreve o texto seguinte num estilo {style}, mantendo a informação original:\n{text}",
        )

    @app_commands.command(name="joke", description="Pede uma piada adequada ao servidor.")
    async def joke(self, interaction: discord.Interaction) -> None:
        await self._generate(interaction, "Conta uma piada curta e adequada a uma comunidade geral.")

    @app_commands.command(name="coinflip", description="Lança uma moeda virtual.")
    async def coinflip(self, interaction: discord.Interaction) -> None:
        result = secrets.choice(("Cara", "Coroa"))
        await interaction.response.send_message(f"🪙 **{result}!**")

    @app_commands.command(name="roll", description="Lança dados virtuais.")
    async def roll(
        self,
        interaction: discord.Interaction,
        sides: app_commands.Range[int, 2, 100] = 6,
        count: app_commands.Range[int, 1, 10] = 1,
    ) -> None:
        import random

        results = [random.randint(1, sides) for _ in range(count)]
        await interaction.response.send_message(
            f"🎲 Resultado: **{', '.join(map(str, results))}** (d{sides})"
        )

    @app_commands.command(name="random", description="Gera um número aleatório dentro de um intervalo.")
    async def random_number(
        self,
        interaction: discord.Interaction,
        minimum: int,
        maximum: int,
    ) -> None:
        import random

        if minimum > maximum:
            await interaction.response.send_message(
                "O valor mínimo não pode ser superior ao máximo.",
                ephemeral=True,
            )
            return
        if maximum - minimum > 1_000_000_000:
            await interaction.response.send_message(
                "O intervalo é demasiado grande.",
                ephemeral=True,
            )
            return
        await interaction.response.send_message(
            f"🎯 Resultado: **{random.randint(minimum, maximum)}**"
        )
