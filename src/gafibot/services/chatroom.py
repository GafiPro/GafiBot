"""Rare, opt-in chatroom interjections with ephemeral context."""

from __future__ import annotations

import random
import re
import time
from collections import deque
from dataclasses import dataclass
from urllib.parse import urlparse

from gafibot.config import Settings
from gafibot.database import Database
from gafibot.security.moderation import moderate_input, moderate_output
from gafibot.services.chat import ChatService

SERIOUS_CONTEXT_PATTERNS = (
    re.compile(
        r"\b(help|ajuda|socorro|emergency|urgent|urgente|serious|a sério|"
        r"hospital|doctor|médico|medical|saúde|health|doença|illness|"
        r"morreu|faleceu|luto|grief|funeral|acidente|accident|"
        r"bullying|assédio|ameaça|threat|medo|afraid|scared|"
        r"triste|sad|deprimid[oa]|depressed|ansiedade|anxiety|"
        r"stress|stressed|separação|divórcio|breakup|"
        r"não aguento|can't take it|cannot take it)\b",
        re.IGNORECASE,
    ),
    re.compile(r"\b(?:não\s+é\s+brincadeira|not\s+a\s+joke|i\s+need\s+to\s+talk)\b", re.I),
)
URL_PATTERN = re.compile(r"https?://", re.IGNORECASE)
COMMAND_PATTERN = re.compile(r"^[!/.$]")
LABEL_PATTERN = re.compile(r"^[a-z0-9][a-z0-9_-]{0,23}$", re.IGNORECASE)


@dataclass(frozen=True, slots=True)
class AmbientDecision:
    kind: str
    value: str
    url: str | None = None


@dataclass(frozen=True, slots=True)
class AmbientContextLine:
    user_id: int
    content: str
    created_at: float


def validate_gif_url(url: str) -> bool:
    """Only accept HTTPS direct GIFs from a small manually curated host allowlist."""
    try:
        parsed = urlparse(url.strip())
    except ValueError:
        return False

    hostname = (parsed.hostname or "").lower()
    allowed_host = (
        hostname == "media.giphy.com"
        or bool(re.fullmatch(r"media\d+\.giphy\.com", hostname))
        or hostname in {"cdn.discordapp.com", "media.discordapp.net"}
    )
    try:
        port_is_safe = parsed.port in (None, 443)
    except ValueError:
        return False

    return (
        parsed.scheme == "https"
        and allowed_host
        and port_is_safe
        and not parsed.username
        and not parsed.password
        and parsed.path.lower().endswith(".gif")
        and len(url) <= 500
    )


def parse_ambient_decision(raw: str | None, gif_labels: list[str]) -> AmbientDecision | None:
    """Parse the model's strict action protocol. Anything ambiguous means silence."""
    if not raw:
        return None

    value = raw.strip()
    if value.upper() in {"NO_REPLY", "NO REPLY", "SKIP"}:
        return None

    if value[:5].upper() == "TEXT|":
        text = re.sub(r"\s+", " ", value[5:]).strip()
        if (
            not text
            or len(text) > 220
            or "\n" in value[5:]
            or URL_PATTERN.search(text)
            or "@" in text
            or not moderate_output(text).allowed
        ):
            return None
        return AmbientDecision("text", text)

    if value[:4].upper() == "GIF|":
        requested = value[4:].strip().casefold()
        for label in gif_labels:
            if label.casefold() == requested:
                return AmbientDecision("gif", label)
    return None


class ChatroomInterjector:
    """The chatroom's random gate and short-lived in-memory context."""

    def __init__(
        self,
        settings: Settings,
        database: Database,
        chat_service: ChatService,
        roll=None,
    ) -> None:
        self.settings = settings
        self.database = database
        self.chat_service = chat_service
        self._roll = roll or random.random
        self._buffers: dict[tuple[int, int], deque[AmbientContextLine]] = {}

    def clear_guild(self, guild_id: int) -> None:
        for key in [key for key in self._buffers if key[0] == guild_id]:
            self._buffers.pop(key, None)

    def clear_user_everywhere(self, user_id: int) -> None:
        for key, buffer in list(self._buffers.items()):
            retained = [line for line in buffer if line.user_id != user_id]
            if retained:
                self._buffers[key] = deque(
                    retained,
                    maxlen=self.settings.chatroom_context_messages,
                )
            else:
                self._buffers.pop(key, None)

    def clear_channel(self, guild_id: int, channel_id: int) -> None:
        """Discard temporary context when a channel event breaks conversational continuity."""
        self._buffers.pop((guild_id, channel_id), None)

    def _recent_context(
        self, guild_id: int, channel_id: int, user_id: int, content: str
    ) -> list[str]:
        now = time.monotonic()
        key = (guild_id, channel_id)
        buffer = self._buffers.setdefault(
            key,
            deque(maxlen=self.settings.chatroom_context_messages),
        )
        while buffer and now - buffer[0].created_at > self.settings.chatroom_context_ttl_seconds:
            buffer.popleft()
        buffer.append(
            AmbientContextLine(
                user_id=user_id,
                content=content[: self.settings.chatroom_max_message_chars],
                created_at=now,
            )
        )
        return [line.content for line in buffer]

    async def consider(
        self,
        guild_id: int,
        channel_id: int,
        user_id: int,
        content: str,
    ) -> AmbientDecision | None:
        """Consider one message; the model is only called after the local probability gate."""
        if (
            not self.settings.ai_enabled
            or not self.settings.allow_api_calls
            or self.settings.chatroom_reply_chance <= 0
        ):
            self.clear_channel(guild_id, channel_id)
            return None

        text = content.strip()
        if (
            len(text) < 3
            or len(text) > self.settings.chatroom_max_message_chars
            or COMMAND_PATTERN.match(text)
            or URL_PATTERN.search(text)
        ):
            self.clear_channel(guild_id, channel_id)
            return None

        moderation = moderate_input(text, self.settings.chatroom_max_message_chars)
        if not moderation.allowed or any(pattern.search(text) for pattern in SERIOUS_CONTEXT_PATTERNS):
            self.clear_channel(guild_id, channel_id)
            return None

        context = self._recent_context(guild_id, channel_id, user_id, text)

        # The 0.7% default gate runs locally. No model/API call happens on a failed roll.
        if self._roll() >= self.settings.chatroom_reply_chance:
            return None

        reserved = await self.database.reserve_ambient_check(
            guild_id=guild_id,
            user_id=user_id,
            global_cooldown_seconds=self.settings.chatroom_global_cooldown_seconds,
            user_cooldown_seconds=self.settings.chatroom_user_cooldown_seconds,
            max_per_hour=self.settings.chatroom_max_checks_per_hour,
            max_per_day=self.settings.chatroom_max_checks_per_day,
        )
        if not reserved:
            return None

        gifs = await self.database.list_chatroom_gifs(guild_id)
        labels = [item["label"] for item in gifs]
        raw = await self.chat_service.judge_chatroom(
            guild_id=guild_id,
            user_id=user_id,
            context=context,
            gif_labels=labels,
        )
        decision = parse_ambient_decision(raw, labels)
        if decision is None or decision.kind != "gif":
            return decision

        matching = next(
            (item for item in gifs if item["label"].casefold() == decision.value.casefold()),
            None,
        )
        if matching is None or not validate_gif_url(matching["url"]):
            return None
        return AmbientDecision("gif", decision.value, matching["url"])
