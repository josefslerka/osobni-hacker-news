import json

import httpx
import pytest
from google.genai.errors import ClientError, ServerError

from src.summarize import Article, SummaryBatch, VerificationBatch, summarize_articles

SOURCE = "The council approved construction and scheduled the opening for March."


def model_item(entry_id, **overrides):
    return {
        "entry_id": entry_id,
        "title_cs": "Nový plán výstavby",
        "summary_cs": "Radní schválili výstavbu. Otevření naplánovali na březen.",
        "evidence": [SOURCE],
        "category": "Doprava",
        "is_promo": False,
        **overrides,
    }


@pytest.mark.parametrize("field,bad", [
    ("title_cs", "Vydavatel\u0000 se spoj\u0004"),
    ("summary_cs", "Otev\u0003en\u0004 na jaře."),
    ("summary_cs", "Radní\u001cschválili."),
    ("summary_cs", "Radn\ufffd schválili."),
    ("title_cs", r"Po\u0003así"),
])
def test_corrupt_text_gets_one_targeted_retry_before_verification(make_entry, field, bad):
    articles = [Article(make_entry(i), SOURCE, None) for i in [1, 2]]
    batches = []

    def generate(body, instructions, schema):
        rows = json.loads(body)["articles"]
        ids = [r["entry_id"] for r in rows]
        if schema is VerificationBatch:
            assert ids == [1, 2]
            assert [r["title_cs"] for r in rows] == ["Nový plán výstavby", "Nový plán města Łódź"]
            return json.dumps({"items":[{"entry_id":i, "verdict":"supported"} for i in ids]})
        batches.append(ids)
        if len(batches) == 1:
            return json.dumps({"items":[model_item(1), model_item(2, **{field:bad})]})
        assert ids == [2] and rows[0]["text"] == SOURCE and bad not in body
        return json.dumps({"items":[model_item(2, title_cs="Nový plán města Łódź")]})

    entries = list(summarize_articles(articles, (), generate))
    assert batches == [[1, 2], [2]]
    assert all(e.summarized for e in entries)
    assert entries[1].title_cs == "Nový plán města Łódź"


@pytest.mark.parametrize("failed", [False, True])
def test_failed_text_repair_cannot_publish_garbage_or_lose_neighbors(make_entry, failed):
    articles = [Article(make_entry(i), SOURCE, None) for i in [1, 2]]
    errors = {}
    batches = []

    def generate(body, instructions, schema):
        ids = [r["entry_id"] for r in json.loads(body)["articles"]]
        if schema is VerificationBatch:
            assert ids == [1]
            return json.dumps({"items":[{"entry_id":1, "verdict":"supported"}]})
        batches.append(ids)
        if failed and len(batches)>1:
            raise TimeoutError
        return json.dumps({"items":[model_item(i, summary_cs="Medi\x01ln\x04 domy") if i==2
                                     else model_item(i) for i in ids]})

    first, second = summarize_articles(articles, (), generate, on_failure=errors.__setitem__)
    assert first.summarized and not second.summarized
    assert second.title_cs == second.title_orig and not second.summary_cs
    assert batches == [[1, 2], [2]] and list(errors) == [2] and "Poškozené znaky" in errors[2]


def test_batch_matches_ids_and_uses_only_allowed_categories(make_entry):
    articles = [
        Article(make_entry(1), SOURCE + "a" * 6_100, "Města"),
        Article(make_entry(2), SOURCE, None),
        Article(make_entry(3), SOURCE, None),
    ]
    calls = []

    def generate(body, instructions, schema):
        calls.append(schema)
        payload = json.loads(body)
        if schema is VerificationBatch:
            assert [item["entry_id"] for item in payload["articles"]] == [1, 2, 3]
            assert payload["articles"][0]["evidence"] == [SOURCE]
            return json.dumps({"items": [{"entry_id": i, "verdict": "supported"} for i in (3, 1, 2)]})
        assert payload["allowed_categories"] == ["Doprava", "Města"]
        assert len(payload["articles"][0]["text"]) == 6_000
        assert payload["articles"][0]["assigned_category"] == "Města"
        return json.dumps({"items": [
            model_item(3, category="Vymyšlená složka", is_promo=True),
            model_item(2, summary_cs="Radní schválili výstavbu.\n\nOtevření bude v březnu."),
            model_item(1),
        ]})

    entries = list(summarize_articles(articles, ("Doprava", "Města"), generate))
    assert calls == [SummaryBatch, VerificationBatch]
    assert [(entry.entry_id, entry.category) for entry in entries] == [
        (1, "Města"), (2, "Doprava"), (3, "Ostatní"),
    ]
    assert all(entry.summarized for entry in entries)
    assert entries[1].summary_cs == "Radní schválili výstavbu. Otevření bude v březnu."
    assert entries[2].is_promo is True


@pytest.mark.parametrize("invalid_batch", ["not JSON", '{"items": []}', '{"items": [{"entry_id": 1}]}'])
def test_bad_batch_retries_individually_and_stores_a_safe_fallback(make_entry, invalid_batch):
    articles = [Article(make_entry(1), SOURCE, None), Article(make_entry(2), SOURCE, "Města")]
    requests = []
    failures = []

    def generate(body, instructions, schema):
        ids = [row["entry_id"] for row in json.loads(body)["articles"]]
        if schema is VerificationBatch:
            return json.dumps({"items": [{"entry_id": i, "verdict": "supported"} for i in ids]})
        requests.append(ids)
        if len(ids) == 2:
            return invalid_batch
        result = model_item(ids[0]) if ids == [1] else model_item(2, is_promo="false")
        return json.dumps({"items": [result]})

    success, fallback = summarize_articles(
        articles, ("Doprava", "Města"), generate, on_failure=lambda entry_id, reason: failures.append((entry_id, reason)),
    )
    assert requests == [[1, 2], [1], [2]]
    assert failures == [(2, "Model vrátil neplatnou odpověď při tvorbě shrnutí.")]
    assert success.summarized is True
    assert fallback.title_cs == fallback.title_orig
    assert fallback.summary_cs == ""
    assert fallback.category == "Města"
    assert not fallback.summarized and not fallback.is_promo


def test_verbatim_body_is_not_kept_as_summary(make_entry):
    text = "Oprava trati začne v pátek v pět hodin ráno a potrvá až do čtvrtka příštího týdne."
    article = Article(make_entry(), text, None)

    calls = []

    def generate(body, instructions, schema):
        calls.append(schema)
        return json.dumps({"items": [model_item(1, summary_cs=text, evidence=[text])]})

    entry, = summarize_articles([article], (), generate)
    assert not entry.summarized and entry.summary_cs == ""
    assert calls == [SummaryBatch]


def test_provider_failure_uses_fallback_without_disclosing_error(make_entry, caplog, capsys):
    failures = []

    def generate(body, instructions, schema):
        raise RuntimeError("Authorization: placeholder")

    entry, = summarize_articles(
        [Article(make_entry(), "Podklady", None)], (), generate,
        on_failure=lambda entry_id, reason: failures.append((entry_id, reason)),
    )
    assert failures == [(1, "Volání modelu selhalo při tvorbě shrnutí.")]
    assert not entry.summarized
    assert entry.title_cs == entry.title_orig
    assert not caplog.records
    assert capsys.readouterr().err == ""


def test_summary_grounded_in_unrelated_feed_text_is_rejected(make_entry):
    title = "How voters followed election results"
    text = "Apple announced a partnership to bring more newspaper coverage to Siri."
    article = Article(make_entry(title_orig=title), text, "Zprávy")
    checks = []
    failures = []

    def generate(body, instructions, schema):
        if schema is SummaryBatch:
            return json.dumps({"items": [model_item(
                1, summary_cs="Apple oznámil nové partnerství pro asistentku Siri.", evidence=[text],
            )]})
        checks.extend(json.loads(body)["articles"])
        return json.dumps({"items": [{"entry_id": 1, "verdict": "topic_mismatch"}]})

    entry, = summarize_articles(
        [article], (), generate, on_failure=lambda entry_id, reason: failures.append((entry_id, reason)),
    )
    assert len(checks) == 1 and checks[0]["title"] == title and checks[0]["evidence"] == [text]
    assert failures == [(1, "Podle kontroly shrnutí nebo úryvky patří k jinému tématu než titulek.")]
    assert entry.title_cs == title and entry.category == "Zprávy"
    assert not entry.summarized and entry.summary_cs == ""


@pytest.mark.parametrize("review_fails", [False, True])
def test_evidence_from_another_article_is_rejected_before_review(make_entry, review_fails):
    other_source = "The newspaper reported that an election result was contested."
    articles = [Article(make_entry(1), other_source, None), Article(make_entry(2), SOURCE, None)]
    reviewed = []
    failures = []

    def generate(body, instructions, schema):
        if schema is SummaryBatch:
            return json.dumps({"items": [model_item(1), model_item(2)]})
        ids = [item["entry_id"] for item in json.loads(body)["articles"]]
        reviewed.extend(ids)
        if review_fails:
            raise RuntimeError("Soukromá odpověď poskytovatele")
        return json.dumps({"items": [{"entry_id": i, "verdict": "supported"} for i in ids]})

    rejected, second = summarize_articles(
        articles, (), generate, on_failure=lambda entry_id, reason: failures.append((entry_id, reason)),
    )
    assert reviewed == [2]
    assert not rejected.summarized and rejected.summary_cs == ""
    assert second.summarized == (not review_fails)
    assert failures[0] == (1, "Citovaný úryvek se v podkladovém textu nenašel.")
    assert failures[1:] == ([(2, "Volání modelu selhalo při ověření shrnutí.")] if review_fails else [])


def test_empty_source_is_not_sent_to_model(make_entry):
    failures = []

    def generate(*args):
        pytest.fail("Článek bez podkladů volal model.")

    entry, = summarize_articles(
        [Article(make_entry(), " \n", None)], (), generate,
        on_failure=lambda entry_id, reason: failures.append((entry_id, reason)),
    )
    assert not entry.summarized and entry.summary_cs == ""
    assert failures == [(1, "Z Feedbinu se nepodařilo získat použitelný text.")]


def test_incomplete_review_retries_individual_articles(make_entry):
    articles = [Article(make_entry(1), SOURCE, None), Article(make_entry(2), SOURCE, None)]
    reviewed = []

    def generate(body, instructions, schema):
        ids = [item["entry_id"] for item in json.loads(body)["articles"]]
        if schema is SummaryBatch:
            return json.dumps({"items": [model_item(i) for i in ids]})
        reviewed.append(ids)
        return json.dumps({"items": [{
            "entry_id": ids[0], "verdict": "supported" if ids[0] == 1 else "unsupported_claims",
        }]})

    supported, rejected = summarize_articles(articles, (), generate)
    assert reviewed == [[1, 2], [1], [2]]
    assert supported.summarized and not rejected.summarized


@pytest.mark.parametrize("phase, name", [(SummaryBatch, "tvorbě shrnutí"), (VerificationBatch, "ověření shrnutí")])
def test_temporary_model_failure_retries_two_smaller_groups(make_entry, monkeypatch, phase, name):
    articles = [Article(make_entry(entry_id), SOURCE, None) for entry_id in range(1, 5)]
    phase_calls = []
    failures = []
    delays = []
    monkeypatch.setattr("src.summarize.sleep", delays.append)

    def generate(body, instructions, schema):
        ids = [row["entry_id"] for row in json.loads(body)["articles"]]
        if schema is phase:
            phase_calls.append(ids)
            if len(ids) == 4:
                raise httpx.ReadTimeout("Neveřejný obsah chyby")
            if ids == [3, 4]:
                raise ServerError(503, {"error": {"message": "Neveřejný obsah odpovědi"}})
        if schema is VerificationBatch:
            return json.dumps({"items": [{"entry_id": i, "verdict": "supported"} for i in ids]})
        return json.dumps({"items": [model_item(i) for i in ids]})

    entries = list(summarize_articles(
        articles, (), generate, on_failure=lambda entry_id, reason: failures.append((entry_id, reason)),
    ))
    assert phase_calls == [[1, 2, 3, 4], [1, 2], [3, 4]] and delays == [1]
    assert [entry.entry_id for entry in entries if entry.summarized] == [1, 2]
    assert failures == [(i, f"Volání modelu selhalo při {name}. HTTP 503.") for i in (3, 4)]


def test_model_rate_limit_is_logged_without_splitting_batch(make_entry):
    articles = [Article(make_entry(entry_id), SOURCE, None) for entry_id in (1, 2)]
    calls = []
    failures = []

    def generate(body, instructions, schema):
        calls.append(schema)
        raise ClientError(429, {"error": {"message": "Neveřejný obsah odpovědi"}})

    entries = list(summarize_articles(
        articles, (), generate, on_failure=lambda entry_id, reason: failures.append((entry_id, reason)),
    ))
    assert calls == [SummaryBatch]
    assert all(not entry.summarized for entry in entries)
    assert failures == [(i, "Volání modelu selhalo při tvorbě shrnutí. HTTP 429.") for i in (1, 2)]
