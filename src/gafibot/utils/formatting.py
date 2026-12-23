"""Discord-safe message formatting helpers."""

from __future__ import annotations

import re

FENCE = chr(96) * 3


def sanitise_mentions(text: str) -> str:
    """Prevent model output from pinging users, roles or everyone."""
    text = text.replace("@everyone", "@\u200beveryone").replace("@here", "@\u200bhere")
    return re.sub(r"<@!?(\d+)>|<@&(\d+)>", "@\u200bmention", text)


def split_discord_message(text: str, limit: int = 1900) -> list[str]:
    """Split long text into Discord-sized chunks while balancing code fences."""
    if limit < 100:
        raise ValueError("The Discord message limit must be at least 100 characters.")
    remaining = sanitise_mentions(text).strip()
    if not remaining:
        return ["Não foi gerado texto para apresentar."]

    chunks: list[str] = []
    reopen_fence = False

    while len(remaining) + (4 if reopen_fence else 0) > limit - 4:
        prefix = f"{FENCE}\n" if reopen_fence else ""
        available = limit - len(prefix) - 4
        boundary = remaining.rfind("\n", 0, available + 1)
        if boundary < available // 2:
            boundary = remaining.rfind(" ", 0, available + 1)
        if boundary <= 0:
            boundary = available

        piece = remaining[:boundary].rstrip()
        remaining = remaining[boundary:].lstrip()
        if not piece:
            piece = remaining[:available]
            remaining = remaining[available:]

        has_open_fence = piece.count(FENCE) % 2 == 1
        if has_open_fence:
            piece += f"\n{FENCE}"
        chunks.append(prefix + piece)
        reopen_fence = has_open_fence

    final_prefix = f"{FENCE}\n" if reopen_fence else ""
    final_chunk = final_prefix + remaining
    if final_chunk.count(FENCE) % 2 == 1:
        final_chunk += f"\n{FENCE}"
    if final_chunk.strip():
        chunks.append(final_chunk)
    return [chunk for chunk in chunks if chunk]
