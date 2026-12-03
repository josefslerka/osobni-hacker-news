import json

import pytest

from src.summarize import Article, summarize_articles


def model_item(entry_id, **overrides):
    return {
        "entry_id": entry_id,
        "title_cs": "Nový plán výstavby",
        "summary_cs": "Radní schválili výstavbu. Otevření naplánovali na březen.",
        "category": "Doprava",
        "is_promo": False,
        **overrides,
    }


def test_batch_matches_ids_and_uses_only_allowed_categories(make_entry):
    articles = [
        Article(make_entry(1), "a" * 6_100, "Města"),
        Article(make_entry(2), "Druhé podklady", None),
        Article(make_entry(3), "Třetí podklady", None),
    ]

    def generate(body):
        payload = json.loads(body)
        assert payload["allowed_categories"] == ["Doprava", "Města"]
        assert len(payload["articles"][0]["text"]) == 6_000
        assert payload["articles"][0]["assigned_category"] == "Města"
        return json.dumps({"items": [
            model_item(3, category="Vymyšlená složka", is_promo=True),
            model_item(2, summary_cs="Radní schválili výstavbu.\n\nOtevření bude v březnu."),
            model_item(1),
        ]})

    entries = list(summarize_articles(articles, ("Doprava", "Města"), generate))
    assert [(entry.entry_id, entry.category) for entry in entries] == [
        (1, "Města"), (2, "Doprava"), (3, "Ostatní"),
    ]
    assert all(entry.summarized for entry in entries)
    assert entries[1].summary_cs == "Radní schválili výstavbu. Otevření bude v březnu."
    assert entries[2].is_promo is True


@pytest.mark.parametrize("invalid_batch", ["not JSON", '{"items": []}', '{"items": [{"entry_id": 1}]}'])
def test_bad_batch_retries_individually_and_stores_a_safe_fallback(make_entry, invalid_batch):
    articles = [Article(make_entry(1), "První podklady", None), Article(make_entry(2), "Druhé podklady", "Města")]
    requests = []

    def generate(body):
        ids = [row["entry_id"] for row in json.loads(body)["articles"]]
        requests.append(ids)
        if len(ids) == 2:
            return invalid_batch
        result = model_item(ids[0]) if ids == [1] else model_item(2, is_promo="false")
        return json.dumps({"items": [result]})

    success, fallback = summarize_articles(articles, ("Doprava", "Města"), generate)
    assert requests == [[1, 2], [1], [2]]
    assert success.summarized is True
    assert fallback.title_cs == fallback.title_orig
    assert fallback.summary_cs == ""
    assert fallback.category == "Města"
    assert not fallback.summarized and not fallback.is_promo


def test_verbatim_body_is_not_kept_as_summary(make_entry):
    text = "Oprava trati začne v pátek v pět hodin ráno a potrvá až do čtvrtka příštího týdne."
    article = Article(make_entry(), text, None)

    def generate(body):
        return json.dumps({"items": [model_item(1, summary_cs=text)]})

    entry, = summarize_articles([article], (), generate)
    assert not entry.summarized and entry.summary_cs == ""


def test_provider_failure_uses_fallback_without_disclosing_error(make_entry, caplog, capsys):
    def generate(body):
        raise RuntimeError("Authorization: placeholder")

    entry, = summarize_articles([Article(make_entry(), "Podklady", None)], (), generate)
    assert not entry.summarized
    assert entry.title_cs == entry.title_orig
    assert not caplog.records
    assert capsys.readouterr().err == ""
