from gafibot.ai.gemini import SAFETY_SETTINGS


def test_gemini_interactions_safety_settings_use_current_sdk_shape():
    assert SAFETY_SETTINGS == [
        {"type": "hate_speech", "threshold": "block_low_and_above"},
        {"type": "harassment", "threshold": "block_low_and_above"},
        {"type": "sexually_explicit", "threshold": "block_low_and_above"},
        {"type": "dangerous_content", "threshold": "block_low_and_above"},
    ]
