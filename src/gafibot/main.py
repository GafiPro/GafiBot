"""Application entry point."""

from __future__ import annotations

import asyncio
import logging
import sys

from gafibot.bot import GafiBot
from gafibot.config import ConfigurationError, Settings


def main() -> None:
    try:
        settings = Settings.from_env()
    except ConfigurationError as exc:
        print(f"Configuration error: {exc}", file=sys.stderr)
        raise SystemExit(2) from exc

    logging.basicConfig(
        level=getattr(logging, settings.log_level),
        format="%(asctime)s | %(levelname)s | %(name)s | %(message)s",
    )
    bot = GafiBot(settings)

    async def run() -> None:
        try:
            await bot.start(settings.discord_token)
        finally:
            await bot.close()

    asyncio.run(run())


if __name__ == "__main__":
    main()
