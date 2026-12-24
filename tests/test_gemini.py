from types import SimpleNamespace

import pytest

from gafibot.ai.gemini import AIProviderError, GeminiProvider, SAFETY_SETTINGS


def test_gemini_interactions_safety_settings_use_current_sdk_shape():
    assert SAFETY_SETTINGS == [
        {"type": "hate_speech", "threshold": "block_low_and_above"},
        {"type": "harassment", "threshold": "block_low_and_above"},
        {"type": "sexually_explicit", "threshold": "block_low_and_above"},
        {"type": "dangerous_content", "threshold": "block_low_and_above"},
    ]


class FakeInteractions:
    def __init__(self, outputs=None, errors=None):
        self.outputs = list(outputs or ["test response"])
        self.errors = list(errors or [])
        self.calls = []

    def create(self, **kwargs):
        self.calls.append(kwargs)
        if self.errors:
            error = self.errors.pop(0)
            if error is not None:
                raise error
        output = self.outputs.pop(0) if self.outputs else "fallback response"
        return SimpleNamespace(output_text=output)


class FakeClient:
    def __init__(self, interactions):
        self.interactions = interactions
        self.closed = False

    def close(self):
        self.closed = True


def make_settings(**overrides):
    values = {
        "gemini_api_key": "test-key-not-used",
        "gemini_model": "gemini-4-hydrogen",
        "gemini_fallback_models": (),
        "max_output_tokens": 128,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


@pytest.mark.asyncio
async def test_generate_uses_stateless_request_timeout_and_safety(monkeypatch):
    interactions = FakeInteractions(["A tested response"])
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    provider = GeminiProvider(make_settings())
    answer, model = await provider.generate("Hello", [], language="pt-PT")

    assert answer == "A tested response"
    assert model == "gemini-4-hydrogen"
    request = interactions.calls[0]
    assert request["store"] is False
    assert request["timeout"] == 30.0
    assert request["safety_settings"] == SAFETY_SETTINGS
    assert "Always answer in English" in request["system_instruction"]
    assert "Portuguese" not in request["system_instruction"]

    await provider.close()
    assert client.closed


@pytest.mark.asyncio
async def test_generate_retries_with_configured_fallback(monkeypatch):
    class TemporaryProviderFailure(RuntimeError):
        status_code = 503

    interactions = FakeInteractions(
        outputs=["Recovered response"],
        errors=[TemporaryProviderFailure("temporarily unavailable")],
    )
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    provider = GeminiProvider(
        make_settings(gemini_fallback_models=("gemini-approved-fallback",))
    )
    answer, model = await provider.generate("Hello", [])

    assert answer == "Recovered response"
    assert model == "gemini-approved-fallback"
    assert [call["model"] for call in interactions.calls] == [
        "gemini-4-hydrogen",
        "gemini-approved-fallback",
    ]
    assert all(call["timeout"] == 30.0 for call in interactions.calls)


@pytest.mark.asyncio
async def test_generate_returns_safe_error_without_leaking_provider_exception(monkeypatch):
    interactions = FakeInteractions(errors=[ValueError("private-key-detail")])
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    provider = GeminiProvider(make_settings())
    with pytest.raises(AIProviderError) as error:
        await provider.generate("Hello", [])

    assert "private-key-detail" not in str(error.value)



@pytest.mark.asyncio
async def test_chatroom_judge_requires_english_interjections(monkeypatch):
    interactions = FakeInteractions(["TEXT|That is a very suspicious sandwich."])
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    provider = GeminiProvider(make_settings())
    answer = await provider.judge_chatroom(["A normal message."], [])

    assert answer == "TEXT|That is a very suspicious sandwich."
    assert "All text interjections must be in English." in interactions.calls[0]["system_instruction"]
    assert "Always answer in English" in interactions.calls[0]["system_instruction"]
