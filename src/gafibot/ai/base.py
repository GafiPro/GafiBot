"""Provider contract used by the chat service."""

from __future__ import annotations

from collections.abc import Sequence
from typing import Protocol


class AIProvider(Protocol):
    async def generate(
        self,
        prompt: str,
        history: Sequence[dict[str, str]],
        personality: str = "default",
        language: str = "auto",
    ) -> tuple[str, str]:
        """Return generated text and the model identifier used."""

    async def judge_chatroom(
        self,
        context: Sequence[str],
        gif_labels: Sequence[str],
    ) -> str | None:
        """Return NO_REPLY, TEXT|..., or GIF|...; return None on provider errors."""

    async def close(self) -> None:
        """Release provider resources."""
