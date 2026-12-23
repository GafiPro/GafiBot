"""Chat orchestration, context isolation, moderation and usage controls."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from gafibot.ai.base import AIProvider
from gafibot.ai.gemini import AIProviderError
from gafibot.config import Settings
from gafibot.database import Database
from gafibot.security.moderation import moderate_input, moderate_output
from gafibot.services.limits import CooldownManager

logger = logging.getLogger(__name__)


class ChatError(RuntimeError):
    """Safe message suitable for displaying to a Discord user."""


class ChatService:
    def __init__(self, settings: Settings, database: Database, provider: AIProvider) -> None:
        self.settings = settings
        self.database = database
        self.provider = provider
        self.cooldowns = CooldownManager(settings.user_cooldown_seconds)
        self._semaphore = asyncio.Semaphore(settings.max_concurrent_requests)

    async def respond(
        self, guild_id: int, channel_id: int, user_id: int, prompt: str
    ) -> str:
        if not self.settings.ai_enabled:
            raise ChatError("A funcionalidade de IA está desativada.")
        if not self.settings.allow_api_calls:
            raise ChatError(
                "A IA está temporariamente bloqueada pela configuração de utilização. "
                "Um administrador tem de verificar a quota e os custos do fornecedor antes de a ativar."
            )

        moderation = moderate_input(prompt, self.settings.max_input_chars)
        if not moderation.allowed:
            raise ChatError(moderation.reason or "Não posso ajudar com esse pedido.")

        allowed, remaining = await self.cooldowns.reserve(user_id)
        if not allowed:
            raise ChatError(f"Espera mais {remaining} segundo(s) antes de voltares a perguntar.")

        reserved, reason = await self.database.reserve_usage(
            guild_id,
            user_id,
            self.settings.max_user_requests_per_day,
            self.settings.max_guild_requests_per_day,
            self.settings.max_monthly_requests,
        )
        if not reserved:
            raise ChatError(reason or "O limite de utilização foi atingido.")

        preferences = await self.database.get_user_preferences(guild_id, user_id)
        history = await self.database.get_history(guild_id, channel_id, user_id)

        async with self._semaphore:
            try:
                answer, _model = await self.provider.generate(
                    prompt=prompt,
                    history=history,
                    personality=preferences["personality"],
                    language=preferences["language"],
                )
            except AIProviderError as exc:
                raise ChatError(str(exc)) from exc

        output_check = moderate_output(answer)
        if not output_check.allowed:
            raise ChatError(output_check.reason or "A resposta foi bloqueada pelos filtros de segurança.")

        await self.database.add_exchange(
            guild_id, channel_id, user_id, prompt[: self.settings.max_input_chars], answer
        )
        return answer

    async def judge_chatroom(
        self,
        guild_id: int,
        user_id: int,
        context: Sequence[str],
        gif_labels: Sequence[str],
    ) -> str | None:
        """Use the same usage limits and concurrency pool as direct chat, without saving context."""
        if not self.settings.ai_enabled or not self.settings.allow_api_calls:
            return None

        reserved, _ = await self.database.reserve_usage(
            guild_id,
            user_id,
            self.settings.max_user_requests_per_day,
            self.settings.max_guild_requests_per_day,
            self.settings.max_monthly_requests,
        )
        if not reserved:
            logger.info("Chatroom AI check skipped because a configured usage limit was reached.")
            return None

        async with self._semaphore:
            try:
                return await self.provider.judge_chatroom(context, gif_labels)
            except AIProviderError as exc:
                logger.warning("Chatroom AI judge unavailable (%s).", type(exc).__name__)
                return None
            except Exception:
                logger.exception("Unexpected error in chatroom AI judge.")
                return None
