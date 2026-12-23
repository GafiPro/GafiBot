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
    code_continues = False

    while True:
        prefix = f"{FENCE}\n" if code_continues else ""
        if len(prefix) + len(remaining) <= limit:
            final = prefix + remaining
            if final.count(FENCE) % 2:
                final += f"\n{FENCE}"
            if final.strip():
                chunks.append(final)
            break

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

        chunk = prefix + piece
        code_continues = bool(chunk.count(FENCE) % 2)
        if code_continues:
            chunk += f"\n{FENCE}"
        chunks.append(chunk)

    return chunks
