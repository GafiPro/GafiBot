"""In-process cooldowns; persistent request quotas live in the database."""

from __future__ import annotations

import asyncio
import time


class CooldownManager:
    def __init__(self, cooldown_seconds: int) -> None:
        self.cooldown_seconds = cooldown_seconds
        self._last_request: dict[int, float] = {}
        self._lock = asyncio.Lock()

    async def reserve(self, user_id: int) -> tuple[bool, int]:
        if self.cooldown_seconds <= 0:
            return True, 0
        now = time.monotonic()
        async with self._lock:
            previous = self._last_request.get(user_id, 0.0)
            remaining = self.cooldown_seconds - (now - previous)
            if remaining > 0:
                return False, max(1, int(remaining + 0.999))
            self._last_request[user_id] = now
            if len(self._last_request) > 10000:
                cutoff = now - self.cooldown_seconds * 4
                self._last_request = {
                    uid: timestamp
                    for uid, timestamp in self._last_request.items()
                    if timestamp >= cutoff
                }
        return True, 0
