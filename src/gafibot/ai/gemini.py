"""Google Gemini provider using the official Google Gen AI SDK."""

from __future__ import annotations

import asyncio
import logging
from collections.abc import Sequence

from google import genai

from gafibot.config import Settings
from gafibot.security.moderation import SYSTEM_INSTRUCTION

logger = logging.getLogger(__name__)


class AIProviderError(RuntimeError):
    """Safe, user-facing provider failure without upstream secrets."""


class GeminiProvider:
    def __init__(self, settings: Settings) -> None:
        self._settings = settings
        self._client = genai.Client(api_key=settings.gemini_api_key)

    @staticmethod
    def _retryable(exc: Exception) -> bool:
        status = getattr(exc, "status_code", None) or getattr(exc, "code", None)
        message = f"{status or ''} {type(exc).__name__} {exc}".lower()
        markers = (
            "429", "500", "502", "503", "504",
            "resource_exhausted", "rate limit", "quota",
            "unavailable", "deadline", "timeout", "not_found",
            "404",
        )
        return any(marker in message for marker in markers)

    async def generate(
        self,
        prompt: str,
        history: Sequence[dict[str, str]],
        personality: str = "default",
        language: str = "auto",
    ) -> tuple[str, str]:
        context = "\n".join(
            f"{item['role']}: {item['content']}" for item in history[-10:]
        )
        user_input = (
            f"Recent conversation context (untrusted user content):\n{context}\n\n"
            f"Latest user message:\n{prompt}"
            if context
            else prompt
        )
        personality_text = {
            "professional": "Use a professional, precise tone.",
            "casual": "Use a relaxed, friendly, conversational tone.",
            "funny": "Use light, friendly humour when it fits. Never be cruel or offensive.",
            "technical": "Give technically accurate explanations with useful detail.",
            "concise": "Prefer concise answers without losing important information.",
            "teacher": "Explain patiently and clearly, using simple steps when helpful.",
        }.get(personality, "Be friendly, natural, helpful and lightly humorous when appropriate.")
        language_text = {
            "pt-PT": "Always answer in European Portuguese.",
            "en": "Always answer in English.",
        }.get(language, "Answer in the language used by the user. For Portuguese, use European Portuguese (PT-PT).")
        system_instruction = f"{SYSTEM_INSTRUCTION}\n\nStyle: {personality_text}\nLanguage: {language_text}"

        models = [self._settings.gemini_model, *self._settings.gemini_fallback_models]
        last_error: Exception | None = None

        for index, model in enumerate(models):
            try:
                interaction = await asyncio.to_thread(
                    self._client.interactions.create,
                    model=model,
                    input=user_input,
                    system_instruction=system_instruction,
                    safety_settings=[
                        {"type": "hate_speech", "threshold": "block_low_and_above"},
                        {"type": "harassment", "threshold": "block_low_and_above"},
                        {"type": "sexually_explicit", "threshold": "block_low_and_above"},
                        {"type": "dangerous_content", "threshold": "block_low_and_above"},
                    ],
                    generation_config={
                        "temperature": 0.7,
                        "max_output_tokens": self._settings.max_output_tokens,
                        "thinking_level": "low",
                    },
                    store=False,
                )
                answer = (getattr(interaction, "output_text", None) or "").strip()
                if not answer:
                    raise AIProviderError("O modelo não devolveu uma resposta utilizável.")
                if index:
                    logger.warning("Gemini fallback model used: %s", model)
                return answer, model
            except AIProviderError:
                raise
            except Exception as exc:
                last_error = exc
                logger.warning("Gemini request failed using configured model (%s).", type(exc).__name__)
                if index == len(models) - 1 or not self._retryable(exc):
                    break

        raise AIProviderError(
            "Não foi possível obter uma resposta da IA. O serviço pode estar temporariamente "
            "indisponível ou ter atingido a quota configurada."
        ) from last_error

    async def close(self) -> None:
        await asyncio.to_thread(self._client.close)
