"""Single configured Discord account allowed to run administrative bot commands."""


def is_bot_owner(user_id: int, configured_owner_id: int | None) -> bool:
    """Return true only for the one explicitly configured Discord user ID."""
    return configured_owner_id is not None and user_id == configured_owner_id
