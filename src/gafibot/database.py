"""Small asynchronous SQLite persistence layer."""

from __future__ import annotations

import asyncio
import os
import time
from pathlib import Path

import aiosqlite

from gafibot.security.crypto import DataCipher


class Database:
    def __init__(
        self,
        path: Path,
        context_ttl_hours: int,
        max_context_messages: int,
        encryption_key: str,
    ) -> None:
        self.path = path
        self.context_ttl_seconds = context_ttl_hours * 3600
        self.max_context_messages = max_context_messages
        self._cipher = DataCipher(encryption_key)
        self._connection: aiosqlite.Connection | None = None
        self._lock = asyncio.Lock()

    async def connect(self) -> None:
        self.path.parent.mkdir(parents=True, mode=0o700, exist_ok=True)
        try:
            os.chmod(self.path.parent, 0o700)
        except OSError:
            pass
        self._connection = await aiosqlite.connect(self.path)
        try:
            os.chmod(self.path, 0o600)
        except OSError:
            pass
        self._connection.row_factory = aiosqlite.Row
        await self._connection.execute("PRAGMA journal_mode=WAL")
        await self._connection.execute("PRAGMA secure_delete=ON")
        await self._connection.execute("PRAGMA foreign_keys=ON")
        await self._connection.execute("PRAGMA synchronous=FULL")
        await self._connection.executescript(
            """
            CREATE TABLE IF NOT EXISTS conversation_messages (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                channel_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                role TEXT NOT NULL CHECK(role IN ('user', 'assistant')),
                content TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_conversation_lookup
                ON conversation_messages(guild_id, channel_id, user_id, created_at);

            CREATE TABLE IF NOT EXISTS guild_settings (
                guild_id TEXT PRIMARY KEY,
                ai_enabled INTEGER NOT NULL DEFAULT 1,
                ai_channel_id TEXT,
                chatroom_channel_id TEXT
            );

            CREATE TABLE IF NOT EXISTS user_settings (
                guild_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                personality TEXT NOT NULL DEFAULT 'default',
                language TEXT NOT NULL DEFAULT 'en',
                PRIMARY KEY(guild_id, user_id)
            );

            CREATE TABLE IF NOT EXISTS usage_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_usage_created ON usage_events(created_at);
            CREATE INDEX IF NOT EXISTS idx_usage_guild_user
                ON usage_events(guild_id, user_id, created_at);

            CREATE TABLE IF NOT EXISTS ambient_events (
                id INTEGER PRIMARY KEY AUTOINCREMENT,
                guild_id TEXT NOT NULL,
                user_id TEXT NOT NULL,
                created_at REAL NOT NULL
            );
            CREATE INDEX IF NOT EXISTS idx_ambient_guild_time
                ON ambient_events(guild_id, created_at);
            CREATE INDEX IF NOT EXISTS idx_ambient_user_time
                ON ambient_events(guild_id, user_id, created_at);

            CREATE TABLE IF NOT EXISTS chatroom_gifs (
                guild_id TEXT NOT NULL,
                label TEXT NOT NULL COLLATE NOCASE,
                url TEXT NOT NULL,
                created_at REAL NOT NULL,
                PRIMARY KEY(guild_id, label)
            );

            CREATE TABLE IF NOT EXISTS bot_settings (
                setting_key TEXT PRIMARY KEY,
                setting_value TEXT NOT NULL
            );
            """
        )
        # Upgrade databases created by earlier GafiBot versions.
        cursor = await self._connection.execute("PRAGMA table_info(guild_settings)")
        columns = {row["name"] for row in await cursor.fetchall()}
        await cursor.close()
        if "chatroom_channel_id" not in columns:
            await self._connection.execute(
                "ALTER TABLE guild_settings ADD COLUMN chatroom_channel_id TEXT"
            )
        # Migrate all legacy language preferences to the only supported language.
        await self._connection.execute(
            "UPDATE user_settings SET language='en' WHERE language <> 'en'"
        )
        await self._migrate_sensitive_values()
        await self._connection.commit()

    async def _migrate_sensitive_values(self) -> None:
        """Encrypt legacy plaintext content and validate already-encrypted rows."""
        conn = self._conn()

        cursor = await conn.execute(
            "SELECT id, content FROM conversation_messages"
        )
        messages = await cursor.fetchall()
        await cursor.close()
        for row in messages:
            stored = row["content"]
            if stored.startswith("enc:v1:"):
                self._cipher.decrypt(stored)
                continue
            await conn.execute(
                "UPDATE conversation_messages SET content=? WHERE id=?",
                (self._cipher.encrypt(stored), row["id"]),
            )

        cursor = await conn.execute("SELECT rowid, url FROM chatroom_gifs")
        gifs = await cursor.fetchall()
        await cursor.close()
        for row in gifs:
            stored = row["url"]
            if stored.startswith("enc:v1:"):
                self._cipher.decrypt(stored)
                continue
            await conn.execute(
                "UPDATE chatroom_gifs SET url=? WHERE rowid=?",
                (self._cipher.encrypt(stored), row["rowid"]),
            )

    def _conn(self) -> aiosqlite.Connection:
        if self._connection is None:
            raise RuntimeError("Database is not connected.")
        return self._connection

    async def close(self) -> None:
        if self._connection is not None:
            await self._connection.close()
            self._connection = None

    async def _checkpoint(self) -> None:
        await self._conn().execute("PRAGMA wal_checkpoint(TRUNCATE)")

    async def purge_expired(self) -> None:
        now = time.time()
        context_cutoff = now - self.context_ttl_seconds
        usage_cutoff = now - (30 * 86400)
        ambient_cutoff = now - (48 * 3600)
        async with self._lock:
            conn = self._conn()
            await conn.execute(
                "DELETE FROM conversation_messages WHERE created_at < ?", (context_cutoff,)
            )
            await conn.execute(
                "DELETE FROM usage_events WHERE created_at < ?", (usage_cutoff,)
            )
            await conn.execute(
                "DELETE FROM ambient_events WHERE created_at < ?", (ambient_cutoff,)
            )
            await conn.commit()

    async def get_history(
        self, guild_id: int, channel_id: int, user_id: int
    ) -> list[dict[str, str]]:
        if self.max_context_messages <= 0:
            return []
        cutoff = time.time() - self.context_ttl_seconds
        async with self._lock:
            cursor = await self._conn().execute(
                """
                SELECT role, content FROM conversation_messages
                WHERE guild_id=? AND channel_id=? AND user_id=? AND created_at>=?
                ORDER BY id DESC LIMIT ?
                """,
                (str(guild_id), str(channel_id), str(user_id), cutoff, self.max_context_messages),
            )
            rows = await cursor.fetchall()
            await cursor.close()
        return [
            {"role": row["role"], "content": self._cipher.decrypt(row["content"])}
            for row in reversed(rows)
        ]

    async def add_exchange(
        self, guild_id: int, channel_id: int, user_id: int, prompt: str, answer: str
    ) -> None:
        if self.max_context_messages <= 0:
            return
        now = time.time()
        cutoff = now - self.context_ttl_seconds
        async with self._lock:
            conn = self._conn()
            await conn.executemany(
                """
                INSERT INTO conversation_messages
                    (guild_id, channel_id, user_id, role, content, created_at)
                VALUES (?, ?, ?, ?, ?, ?)
                """,
                [
                    (str(guild_id), str(channel_id), str(user_id), "user", self._cipher.encrypt(prompt), now),
                    (str(guild_id), str(channel_id), str(user_id), "assistant", self._cipher.encrypt(answer), now),
                ],
            )
            await conn.execute(
                "DELETE FROM conversation_messages WHERE created_at < ?", (cutoff,)
            )
            await conn.execute(
                """
                DELETE FROM conversation_messages
                WHERE guild_id=? AND channel_id=? AND user_id=? AND id NOT IN (
                    SELECT id FROM conversation_messages
                    WHERE guild_id=? AND channel_id=? AND user_id=?
                    ORDER BY id DESC LIMIT ?
                )
                """,
                (
                    str(guild_id), str(channel_id), str(user_id),
                    str(guild_id), str(channel_id), str(user_id),
                    self.max_context_messages,
                ),
            )
            await conn.commit()

    async def clear_conversation(self, guild_id: int, channel_id: int, user_id: int) -> None:
        async with self._lock:
            await self._conn().execute(
                "DELETE FROM conversation_messages WHERE guild_id=? AND channel_id=? AND user_id=?",
                (str(guild_id), str(channel_id), str(user_id)),
            )
            await self._conn().commit()
            await self._checkpoint()

    async def forget_user(self, user_id: int) -> None:
        async with self._lock:
            conn = self._conn()
            await conn.execute(
                "DELETE FROM conversation_messages WHERE user_id=?", (str(user_id),)
            )
            await conn.execute("DELETE FROM user_settings WHERE user_id=?", (str(user_id),))
            await conn.execute("DELETE FROM usage_events WHERE user_id=?", (str(user_id),))
            await conn.execute("DELETE FROM ambient_events WHERE user_id=?", (str(user_id),))
            await conn.commit()
            await self._checkpoint()

    async def is_guild_enabled(self, guild_id: int) -> bool:
        async with self._lock:
            cursor = await self._conn().execute(
                "SELECT ai_enabled FROM guild_settings WHERE guild_id=?", (str(guild_id),)
            )
            row = await cursor.fetchone()
            await cursor.close()
        return True if row is None else bool(row["ai_enabled"])

    async def set_guild_enabled(self, guild_id: int, enabled: bool) -> None:
        async with self._lock:
            await self._conn().execute(
                """
                INSERT INTO guild_settings(guild_id, ai_enabled) VALUES(?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET ai_enabled=excluded.ai_enabled
                """,
                (str(guild_id), int(enabled)),
            )
            await self._conn().commit()

    async def get_guild_channel(self, guild_id: int) -> int | None:
        async with self._lock:
            cursor = await self._conn().execute(
                "SELECT ai_channel_id FROM guild_settings WHERE guild_id=?", (str(guild_id),)
            )
            row = await cursor.fetchone()
            await cursor.close()
        return int(row["ai_channel_id"]) if row and row["ai_channel_id"] else None

    async def set_guild_channel(self, guild_id: int, channel_id: int | None) -> None:
        async with self._lock:
            await self._conn().execute(
                """
                INSERT INTO guild_settings(guild_id, ai_channel_id) VALUES(?, ?)
                ON CONFLICT(guild_id) DO UPDATE SET ai_channel_id=excluded.ai_channel_id
                """,
                (str(guild_id), str(channel_id) if channel_id is not None else None),
            )
            await self._conn().commit()

    async def get_logs_channel(self) -> int | None:
        """Return the globally configured Discord error-log channel."""
        async with self._lock:
            cursor = await self._conn().execute(
                "SELECT setting_value FROM bot_settings WHERE setting_key='logs_channel_id'"
            )
            row = await cursor.fetchone()
            await cursor.close()
        return int(row["setting_value"]) if row else None

    async def set_logs_channel(self, channel_id: int | None) -> None:
        """Set or disable the global Discord error-log channel."""
        async with self._lock:
            if channel_id is None:
                await self._conn().execute(
                    "DELETE FROM bot_settings WHERE setting_key='logs_channel_id'"
                )
            else:
                await self._conn().execute(
                    """
                    INSERT INTO bot_settings(setting_key, setting_value)
                    VALUES('logs_channel_id', ?)
                    ON CONFLICT(setting_key) DO UPDATE SET setting_value=excluded.setting_value
                    """,
                    (str(channel_id),),
                )
            await self._conn().commit()

    async def get_chatroom_channel(self, guild_id: int) -> int | None:
        async with self._lock:
            cursor = await self._conn().execute(
                "SELECT chatroom_channel_id FROM guild_settings WHERE guild_id=?",
                (str(guild_id),),
            )
            row = await cursor.fetchone()
            await cursor.close()
        return int(row["chatroom_channel_id"]) if row and row["chatroom_channel_id"] else None

    async def set_chatroom_channel(self, guild_id: int, channel_id: int | None) -> None:
        async with self._lock:
            await self._conn().execute(
                """
                INSERT INTO guild_settings(guild_id, chatroom_channel_id) VALUES(?, ?)
                ON CONFLICT(guild_id)
                DO UPDATE SET chatroom_channel_id=excluded.chatroom_channel_id
                """,
                (str(guild_id), str(channel_id) if channel_id is not None else None),
            )
            await self._conn().commit()

    async def reserve_ambient_check(
        self,
        guild_id: int,
        user_id: int,
        global_cooldown_seconds: int,
        user_cooldown_seconds: int,
        max_per_hour: int,
        max_per_day: int,
    ) -> bool:
        """Atomically reserve one ambient AI evaluation without storing message content."""
        now = time.time()
        hour_start = now - 3600
        day_start = now - 86400
        async with self._lock:
            conn = self._conn()
            await conn.execute("BEGIN IMMEDIATE")

            cursor = await conn.execute(
                "SELECT MAX(created_at) AS latest FROM ambient_events WHERE guild_id=?",
                (str(guild_id),),
            )
            guild_last = (await cursor.fetchone())["latest"]
            await cursor.close()

            cursor = await conn.execute(
                """
                SELECT MAX(created_at) AS latest FROM ambient_events
                WHERE guild_id=? AND user_id=?
                """,
                (str(guild_id), str(user_id)),
            )
            user_last = (await cursor.fetchone())["latest"]
            await cursor.close()

            cursor = await conn.execute(
                """
                SELECT COUNT(*) AS amount FROM ambient_events
                WHERE guild_id=? AND created_at>=?
                """,
                (str(guild_id), hour_start),
            )
            hour_count = (await cursor.fetchone())["amount"]
            await cursor.close()

            cursor = await conn.execute(
                """
                SELECT COUNT(*) AS amount FROM ambient_events
                WHERE guild_id=? AND created_at>=?
                """,
                (str(guild_id), day_start),
            )
            day_count = (await cursor.fetchone())["amount"]
            await cursor.close()

            cooling_down = (
                guild_last is not None and now - guild_last < global_cooldown_seconds
            ) or (user_last is not None and now - user_last < user_cooldown_seconds)

            if cooling_down or hour_count >= max_per_hour or day_count >= max_per_day:
                await conn.rollback()
                return False

            await conn.execute(
                "INSERT INTO ambient_events(guild_id, user_id, created_at) VALUES(?, ?, ?)",
                (str(guild_id), str(user_id), now),
            )
            await conn.commit()
            return True

    async def get_user_preferences(self, guild_id: int, user_id: int) -> dict[str, str]:
        async with self._lock:
            cursor = await self._conn().execute(
                """
                SELECT personality, language FROM user_settings
                WHERE guild_id=? AND user_id=?
                """,
                (str(guild_id), str(user_id)),
            )
            row = await cursor.fetchone()
            await cursor.close()
        if row is None:
            return {"personality": "default", "language": "en"}
        return {"personality": row["personality"], "language": "en"}

    async def set_user_preference(
        self, guild_id: int, user_id: int, name: str, value: str
    ) -> None:
        if name not in {"personality", "language"}:
            raise ValueError("Unsupported user preference.")
        if name == "language" and value != "en":
            raise ValueError("English is the only supported bot language.")
        async with self._lock:
            await self._conn().execute(
                f"""
                INSERT INTO user_settings(guild_id, user_id, {name}) VALUES(?, ?, ?)
                ON CONFLICT(guild_id, user_id) DO UPDATE SET {name}=excluded.{name}
                """,
                (str(guild_id), str(user_id), value),
            )
            await self._conn().commit()

    async def list_chatroom_gifs(self, guild_id: int) -> list[dict[str, str]]:
        async with self._lock:
            cursor = await self._conn().execute(
                """
                SELECT label, url FROM chatroom_gifs
                WHERE guild_id=? ORDER BY label COLLATE NOCASE
                """,
                (str(guild_id),),
            )
            rows = await cursor.fetchall()
            await cursor.close()
        return [
            {"label": row["label"], "url": self._cipher.decrypt(row["url"])}
            for row in rows
        ]

    async def add_chatroom_gif(
        self, guild_id: int, label: str, url: str, maximum: int = 20
    ) -> tuple[bool, str | None]:
        label = label.strip()
        async with self._lock:
            conn = self._conn()
            await conn.execute("BEGIN IMMEDIATE")
            cursor = await conn.execute(
                "SELECT COUNT(*) AS amount FROM chatroom_gifs WHERE guild_id=?",
                (str(guild_id),),
            )
            count = (await cursor.fetchone())["amount"]
            await cursor.close()
            cursor = await conn.execute(
                "SELECT 1 FROM chatroom_gifs WHERE guild_id=? AND label=?",
                (str(guild_id), label),
            )
            exists = await cursor.fetchone() is not None
            await cursor.close()
            if not exists and count >= maximum:
                await conn.rollback()
                return False, f"The GIF library limit is {maximum} items."
            await conn.execute(
                """
                INSERT INTO chatroom_gifs(guild_id, label, url, created_at)
                VALUES(?, ?, ?, ?)
                ON CONFLICT(guild_id, label)
                DO UPDATE SET url=excluded.url, created_at=excluded.created_at
                """,
                (str(guild_id), label, self._cipher.encrypt(url), time.time()),
            )
            await conn.commit()
        return True, None

    async def remove_chatroom_gif(self, guild_id: int, label: str) -> bool:
        async with self._lock:
            cursor = await self._conn().execute(
                "DELETE FROM chatroom_gifs WHERE guild_id=? AND label=?",
                (str(guild_id), label.strip()),
            )
            deleted = cursor.rowcount > 0
            await cursor.close()
            await self._conn().commit()
        return deleted

    async def reserve_usage(
        self,
        guild_id: int,
        user_id: int,
        max_user_daily: int,
        max_guild_daily: int,
        max_monthly: int,
    ) -> tuple[bool, str | None]:
        now = time.time()
        day_start = now - 86400
        month_start = now - (30 * 86400)
        async with self._lock:
            conn = self._conn()
            await conn.execute("BEGIN IMMEDIATE")
            await conn.execute("DELETE FROM usage_events WHERE created_at < ?", (month_start,))
            cursor = await conn.execute(
                """
                SELECT COUNT(*) AS amount FROM usage_events
                WHERE guild_id=? AND user_id=? AND created_at>=?
                """,
                (str(guild_id), str(user_id), day_start),
            )
            user_count = (await cursor.fetchone())["amount"]
            await cursor.close()

            cursor = await conn.execute(
                """
                SELECT COUNT(*) AS amount FROM usage_events
                WHERE guild_id=? AND created_at>=?
                """,
                (str(guild_id), day_start),
            )
            guild_count = (await cursor.fetchone())["amount"]
            await cursor.close()

            cursor = await conn.execute(
                "SELECT COUNT(*) AS amount FROM usage_events WHERE created_at>=?",
                (month_start,),
            )
            monthly_count = (await cursor.fetchone())["amount"]
            await cursor.close()

            reason: str | None = None
            if user_count >= max_user_daily:
                reason = "You have reached the daily request limit."
            elif guild_count >= max_guild_daily:
                reason = "This server has reached its daily request limit."
            elif monthly_count >= max_monthly:
                reason = "The bot's monthly usage limit has been reached."

            if reason:
                await conn.rollback()
                return False, reason

            await conn.execute(
                "INSERT INTO usage_events(guild_id, user_id, created_at) VALUES(?, ?, ?)",
                (str(guild_id), str(user_id), now),
            )
            await conn.commit()
        return True, None

    async def usage_stats(self, guild_id: int) -> tuple[int, int]:
        now = time.time()
        day_start = now - 86400
        month_start = now - (30 * 86400)
        async with self._lock:
            cursor = await self._conn().execute(
                """
                SELECT
                    SUM(CASE WHEN created_at>=? THEN 1 ELSE 0 END) AS today,
                    SUM(CASE WHEN created_at>=? THEN 1 ELSE 0 END) AS month
                FROM usage_events WHERE guild_id=?
                """,
                (day_start, month_start, str(guild_id)),
            )
            row = await cursor.fetchone()
            await cursor.close()
        return int(row["today"] or 0), int(row["month"] or 0)
