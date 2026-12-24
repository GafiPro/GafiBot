import pytest

from gafibot.security.routing import is_ai_channel_allowed


@pytest.mark.parametrize(
    ("configured", "incoming", "expected"),
    [
        (None, 123, False),
        (123, None, False),
        (123, 123, True),
        (123, 124, False),
        (0, 0, True),
    ],
)
def test_ai_requests_require_an_explicit_matching_channel(configured, incoming, expected):
    assert is_ai_channel_allowed(configured, incoming) is expected
