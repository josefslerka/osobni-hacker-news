import json
from contextlib import nullcontext
from datetime import UTC, datetime, timedelta
from decimal import Decimal
from types import SimpleNamespace
from unittest.mock import Mock

from google import genai
from google.genai.types import GenerateContentResponseUsageMetadata

from src.summarize import Article, VERIFICATION_INSTRUCTION, llm_generator, summarize_articles
from src.usage import GEMINI_MODEL, OPENAI_MODEL, Usage, add_usage_record, load_usage, usage_overview


def test_gemini_reports_cache_thinking_and_validation_retry(monkeypatch, make_entry):
    source = "The council scheduled the opening of the new building for March."
    model = Mock()
    model.generate_content.side_effect = [
        SimpleNamespace(text="malformed JSON", usage_metadata=GenerateContentResponseUsageMetadata(
            prompt_token_count=1_000, cached_content_token_count=400,
            candidates_token_count=20, thoughts_token_count=30, total_token_count=1_050,
        )),
        SimpleNamespace(text=json.dumps({"items": [{
            "entry_id": 1, "title_cs": "Nový plán", "summary_cs": "Otevření je plánováno na březen.",
            "evidence": [source], "category": None, "is_promo": False,
        }]}), usage_metadata=GenerateContentResponseUsageMetadata(
            prompt_token_count=200, candidates_token_count=40, thoughts_token_count=10,
        )),
        SimpleNamespace(text='{"items":[{"entry_id":1,"verdict":"supported"}]}',
                        usage_metadata=GenerateContentResponseUsageMetadata(
                            prompt_token_count=100, candidates_token_count=16,
                        )),
    ]
    monkeypatch.setattr(genai, "Client", lambda **kwargs: nullcontext(SimpleNamespace(models=model)))
    usage = Usage(GEMINI_MODEL)

    with llm_generator("gemini", "placeholder", usage) as generate:
        entry, = summarize_articles([Article(make_entry(), source, None)], (), generate)

    assert entry.summarized
    assert model.generate_content.call_args.kwargs["model"] == "gemini-3-flash-preview"
    assert model.generate_content.call_args.kwargs["config"].system_instruction == VERIFICATION_INSTRUCTION
    assert usage.requests == usage.measured_requests == 3
    assert (usage.input_tokens, usage.cached_input_tokens, usage.output_tokens) == (1300, 400, 116)
    assert usage.estimated_usd() == Decimal("0.000818")


def test_usage_reports_partial_estimate_and_unmeasured_calls(tmp_path, capsys):
    usage = Usage(OPENAI_MODEL, requests=2)
    assert usage.estimated_usd() is None
    usage.record(input_tokens=1_000, cached_tokens=500, output_tokens=200)
    assert usage.estimated_usd() == Decimal("0.0002325")

    summary = tmp_path / "summary.md"
    usage.report(str(summary))
    assert "Volání bez tokenových údajů **1**" in summary.read_text(encoding="utf-8")
    assert "LLM gpt-4o-mini | volání 2 | s údaji 1" in capsys.readouterr().out
    assert Usage(GEMINI_MODEL).estimated_usd() == 0


def test_usage_history_counts_attempts_once_and_uses_prague_dates(tmp_path):
    path = tmp_path / "usage.json"
    first_time = datetime(2026, 12, 3, 22, 55, tzinfo=UTC)
    usage = Usage(GEMINI_MODEL, requests=1)
    usage.record(input_tokens=1_000, cached_tokens=0, output_tokens=500)
    first = usage.for_run(123, 1, first_time)
    second = Usage(GEMINI_MODEL, requests=2).for_run(123, 2, first_time + timedelta(minutes=10))

    records = add_usage_record(path, load_usage(path), first)
    records = add_usage_record(path, records, second)
    assert add_usage_record(path, records, first) == load_usage(path) == [first, second]
    assert usage_overview(records) == {
        "since": "3. 12. 2026 v 23:55", "day": "4. 12. 2026", "last_at": "4. 12. 2026 v 00:05",
        "total": "0,002 USD", "day_total": "Nedostupný", "last": "Nedostupný", "unmeasured": 2,
    }
