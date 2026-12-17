import json
from decimal import Decimal
from unittest.mock import Mock

import httpx
import pytest

from src import main
from src.summarize import Article, llm_generator, summarize_articles
from src.usage import OPENROUTER_MODEL, Usage


def mock_router(monkeypatch, handler):
    client = httpx.Client
    monkeypatch.setattr(httpx, "Client", lambda **kw: client(transport=httpx.MockTransport(handler), **kw))


def test_luna_summarizes_and_verifies_and_accounts_for_both_calls(monkeypatch, make_entry, now):
    source = "The council scheduled the opening of the new building for March."
    calls = []

    def handle(request):
        body = json.loads(request.content)
        calls.append((request, body))
        if len(calls) == 1:
            response = {"entry_id": 1, "title_cs": "Termín otevření", "summary_cs": "Budovu otevřou v březnu.",
                        "evidence": [source], "category": None, "is_promo": False}
            billing = {"prompt_tokens": 2000, "completion_tokens": 200, "cost": 0.0002725,
                       "completion_tokens_details": {"reasoning_tokens": 120}}
        else:
            response = {"entry_id": 1, "verdict": "supported"}
            billing = {"prompt_tokens": 1000, "completion_tokens": 100, "prompt_tokens_details": {"cached_tokens": 500}}
        return httpx.Response(200, json={
            "model": OPENROUTER_MODEL, "usage": billing,
            "choices": [{"message": {"content": json.dumps({"items": [response]})}, "finish_reason": "stop"}],
        })

    mock_router(monkeypatch, handle)
    usage = Usage(OPENROUTER_MODEL)
    with llm_generator("openrouter", "test-token", usage) as generate:
        entry, = summarize_articles([Article(make_entry(), source, None)], (), generate)
    assert entry.summarized and entry.title_cs == "Termín otevření"
    assert len(calls) == usage.requests == usage.measured_requests == 2
    for (request, body), name in zip(calls, ["SummaryBatch", "VerificationBatch"], strict=True):
        assert str(request.url) == "https://openrouter.ai/api/v1/chat/completions"
        assert request.headers["authorization"] == "Bearer test-token"
        assert "test-token" not in request.content.decode()
        assert body["model"] == "openai/gpt-6-luna"
        assert body["provider"]["require_parameters"]
        assert body["response_format"]["type"] == "json_schema"
        assert body["response_format"]["json_schema"]["name"] == name
        assert body["response_format"]["json_schema"]["strict"]
    assert json.loads(calls[1][1]["messages"][1]["content"])["articles"][0]["evidence"] == [source]
    assert (usage.input_tokens, usage.cached_input_tokens, usage.output_tokens) == (3000, 500, 300)
    assert usage.priced_requests == 1
    assert usage.estimated_usd() == Decimal("0.0003775")
    assert usage.for_run(123, 1, now).cost_microusd == 378


@pytest.mark.parametrize("status", [200, 401, 402])
def test_router_error_does_not_leak_secrets_or_trigger_a_second_provider(monkeypatch, make_entry, status):
    def handle(request):
        return httpx.Response(status, json={
            "error": {"message": "Test error mentioning test-token"}, "usage": {"cost": 0},
        })

    mock_router(monkeypatch, handle)
    usage = Usage(OPENROUTER_MODEL)
    errors = []
    with llm_generator("openrouter", "test-token", usage) as generate:
        entry, = summarize_articles([Article(make_entry(), "Text článku.", None)], (), generate,
                                    on_failure=lambda _, reason: errors.append(reason))
    assert not entry.summarized
    assert usage.requests == 1
    assert len(errors) == 1 and "test-token" not in errors[0]
    if status == 200:
        assert usage.estimated_usd() == 0
    else:
        assert f"HTTP {status}" in errors[0]
        assert usage.estimated_usd() is None


@pytest.mark.parametrize(("setting", "key", "expected"), [
    ("", "router-only", ("openrouter", "router-only")),
    ("", "", ("gemini", "legacy-only")),
    ("openrouter", "", None),
    ("gemini", "router-only", ("gemini", "legacy-only")),
    ("openai", "router-only", ("openai", "legacy-only")),
])
def test_router_uses_its_own_secret(monkeypatch, setting, key, expected):
    monkeypatch.setattr(main, "load_dotenv", Mock())
    monkeypatch.setattr(main.logging, "disable", Mock())
    monkeypatch.delenv("GITHUB_STEP_SUMMARY", raising=False)
    monkeypatch.setenv("LLM_PROVIDER", setting)
    monkeypatch.setenv("FEEDBIN_EMAIL", "test@example.org")
    monkeypatch.setenv("FEEDBIN_PASSWORD", "test")
    monkeypatch.setenv("LLM_API_KEY", "legacy-only")
    monkeypatch.setenv("OPENROUTER_API_KEY", key)
    generator = Mock()
    monkeypatch.setattr(main, "llm_generator", generator)
    monkeypatch.setattr(main, "update_feed", Mock(return_value=(0, 0)))
    if expected is None:
        assert main.main() == 1
        generator.assert_not_called()
    else:
        assert main.main() == 0
        assert generator.call_args.args[:2] == expected
