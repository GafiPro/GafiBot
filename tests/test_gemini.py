from types import SimpleNamespace
from unittest.mock import AsyncMock, call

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


def make_settings(tmp_path=None, **overrides):
    values = {
        "gemini_api_key": "test-key-not-used",
        "gemini_model": "gemini-4-hydrogen",
        "gemini_fallback_models": (),
        "max_output_tokens": 128,
        "database_path": tmp_path / "data" / "gafibot.sqlite3" if tmp_path else None,
    }
    values.update(overrides)
    return SimpleNamespace(**values)


def test_gemini_sdk_retries_are_disabled_so_provider_controls_fallback(monkeypatch):
    interactions = FakeInteractions()
    client = FakeClient(interactions)
    captured = {}

    def fake_client(**kwargs):
        captured.update(kwargs)
        return client

    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", fake_client)

    provider = GeminiProvider(make_settings())

    assert captured["http_options"].retry_options.attempts == 1
    assert provider.status_summary().splitlines()[2] == (
        "Configured fallbacks: none"
    )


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
async def test_generate_retries_temporary_failures_with_progressive_backoff(monkeypatch):
    class TemporaryProviderFailure(RuntimeError):
        status_code = 503

    interactions = FakeInteractions(
        outputs=["Recovered response"],
        errors=[
            TemporaryProviderFailure("temporarily unavailable"),
            TemporaryProviderFailure("temporarily unavailable"),
            None,
        ],
    )
    client = FakeClient(interactions)
    sleep = AsyncMock()
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)
    monkeypatch.setattr(GeminiProvider, "_sleep", sleep)

    provider = GeminiProvider(make_settings())
    answer, model = await provider.generate("Hello", [])

    assert answer == "Recovered response"
    assert model == "gemini-4-hydrogen"
    assert [request["model"] for request in interactions.calls] == [
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
    ]
    assert sleep.await_args_list == [call(2.0), call(5.0)]


@pytest.mark.asyncio
async def test_generate_moves_to_fallback_after_three_503_attempts(monkeypatch, tmp_path):
    class TemporaryProviderFailure(RuntimeError):
        status_code = 503

    interactions = FakeInteractions(
        outputs=["Recovered on fallback"],
        errors=[
            TemporaryProviderFailure("temporarily unavailable"),
            TemporaryProviderFailure("temporarily unavailable"),
            TemporaryProviderFailure("temporarily unavailable"),
            None,
        ],
    )
    client = FakeClient(interactions)
    sleep = AsyncMock()
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)
    monkeypatch.setattr(GeminiProvider, "_sleep", sleep)

    provider = GeminiProvider(
        make_settings(
            tmp_path,
            gemini_fallback_models=("gemini-3.8-flash", "gemini-3.5-flash-lite"),
        )
    )
    answer, model = await provider.generate("Hello", [])

    assert answer == "Recovered on fallback"
    assert model == "gemini-3.8-flash"
    assert [request["model"] for request in interactions.calls] == [
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
    ]
    assert provider.status_summary().splitlines()[1] == "Active: gemini-3.8-flash"


@pytest.mark.asyncio
async def test_quota_failure_skips_model_and_persists_active_fallback(monkeypatch, tmp_path):
    class QuotaFailure(RuntimeError):
        status_code = 429

    interactions = FakeInteractions(
        outputs=["Fallback answer", "Next answer"],
        errors=[QuotaFailure("resource exhausted"), None, None],
    )
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    settings = make_settings(
        tmp_path,
        gemini_fallback_models=("gemini-3.8-flash", "gemini-3.5-flash-lite"),
    )
    provider = GeminiProvider(settings)

    answer, model = await provider.generate("Hello", [])
    assert (answer, model) == ("Fallback answer", "gemini-3.8-flash")

    second_answer, second_model = await provider.generate("Again", [])
    assert (second_answer, second_model) == ("Next answer", "gemini-3.8-flash")
    assert [request["model"] for request in interactions.calls] == [
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
        "gemini-3.8-flash",
    ]

    state_path = tmp_path / "data" / ".gemini-provider-state.json"
    assert state_path.is_file()

    # A restarted provider restores the same model and quota exclusions for the day.
    restarted_provider = GeminiProvider(settings)
    assert restarted_provider.status_summary().splitlines()[1] == "Active: gemini-3.8-flash"
    assert "gemini-4-hydrogen" in restarted_provider.status_summary()


@pytest.mark.asyncio
async def test_not_found_model_moves_directly_to_fallback(monkeypatch):
    class MissingModel(RuntimeError):
        status_code = 404

    interactions = FakeInteractions(
        outputs=["Fallback response"],
        errors=[MissingModel("model not found"), None],
    )
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    provider = GeminiProvider(
        make_settings(gemini_fallback_models=("gemini-3.8-flash",))
    )
    answer, model = await provider.generate("Hello", [])

    assert (answer, model) == ("Fallback response", "gemini-3.8-flash")
    assert [request["model"] for request in interactions.calls] == [
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
    ]


@pytest.mark.asyncio
async def test_authentication_failure_does_not_try_other_models(monkeypatch):
    class AuthenticationFailure(RuntimeError):
        status_code = 403

    interactions = FakeInteractions(errors=[AuthenticationFailure("permission denied")])
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    provider = GeminiProvider(
        make_settings(gemini_fallback_models=("gemini-3.8-flash",))
    )
    with pytest.raises(AIProviderError, match="API key or project permissions"):
        await provider.generate("Hello", [])

    assert len(interactions.calls) == 1


@pytest.mark.asyncio
async def test_chatroom_judge_uses_the_same_retry_and_fallback_flow(monkeypatch):
    class TemporaryProviderFailure(RuntimeError):
        status_code = 503

    interactions = FakeInteractions(
        outputs=["TEXT|That is a very suspicious sandwich."],
        errors=[
            TemporaryProviderFailure("temporarily unavailable"),
            TemporaryProviderFailure("temporarily unavailable"),
            TemporaryProviderFailure("temporarily unavailable"),
            None,
        ],
    )
    client = FakeClient(interactions)
    sleep = AsyncMock()
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)
    monkeypatch.setattr(GeminiProvider, "_sleep", sleep)

    provider = GeminiProvider(make_settings(gemini_fallback_models=("gemini-3.8-flash",)))
    answer = await provider.judge_chatroom(["A normal message."], [])

    assert answer == "TEXT|That is a very suspicious sandwich."
    assert [request["model"] for request in interactions.calls] == [
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-4-hydrogen",
        "gemini-3.8-flash",
    ]
    assert sleep.await_args_list == [call(2.0), call(5.0)]


@pytest.mark.asyncio
async def test_daily_reset_restores_preferred_model_and_clears_skipped_models(monkeypatch):
    interactions = FakeInteractions()
    client = FakeClient(interactions)
    monkeypatch.setattr("gafibot.ai.gemini.genai.Client", lambda **kwargs: client)

    provider = GeminiProvider(
        make_settings(gemini_fallback_models=("gemini-3.8-flash",))
    )
    provider._active_model = "gemini-3.8-flash"
    provider._quota_exhausted.add("gemini-4-hydrogen")
    provider._unavailable_models.add("gemini-3.8-flash")
    provider._usage_day = "2000-01-01"

    provider._refresh_daily_state()

    assert provider._active_model == "gemini-4-hydrogen"
    assert provider._quota_exhausted == set()
    assert provider._unavailable_models == set()
