"""Fail-closed channel routing for all messages sent to an AI provider."""


def is_ai_channel_allowed(
    configured_channel_id: int | None,
    incoming_channel_id: int | None,
) -> bool:
    """Only allow AI requests when the exact channel was explicitly configured."""
    return (
        configured_channel_id is not None
        and incoming_channel_id is not None
        and configured_channel_id == incoming_channel_id
    )
