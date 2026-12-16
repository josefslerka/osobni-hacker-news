import json
from contextlib import nullcontext
from datetime import timedelta
from unittest.mock import Mock

import pytest
from bs4 import BeautifulSoup

from src.cache import load_cache, save_cache
from src.main import update_feed
from src.summarize import VerificationBatch
from src.usage import GEMINI_MODEL, Usage, load_usage


@pytest.mark.parametrize("previous", [
    {"summarized": False},
    {"summarized": True, "title_cs":"Vydavatel\x00", "summary_cs":"Správný text."},
    {"summarized": True, "summary_cs":"V informa\x03n\x04m prostoru."},
])
def test_update_rechecks_all_folders_and_only_sends_new_or_failed_articles(tmp_path, now, make_entry, monkeypatch, previous):
    path = tmp_path / "data" / "entries.json"
    output = tmp_path / "dist"
    old_date = now - timedelta(days=3)
    published_recently = now - timedelta(hours=1)
    retry_seen = now - timedelta(minutes=30)
    late_publication = now - timedelta(hours=18)
    evidence = "Plánovaná úprava začne na jaře."
    extract_link = "https://extract.feedbin.com/test"
    extract = Mock(return_value=evidence)
    monkeypatch.setattr("src.main.extracted_article_text", extract)
    save_cache(path, {
        1: make_entry(1, summarized=True, summary_cs="Uložené shrnutí.", category="Původní složka"),
        2: make_entry(2, published_at=old_date, summarized=True),
        3: make_entry(3, first_seen_at=retry_seen, **previous),
        5: make_entry(5, published_at=now - timedelta(days=8), summarized=True),
        6: make_entry(6, published_at=old_date, summarized=True),
        7: make_entry(7, published_at=old_date, summarized=True, category="Starý odhad"),
    })
    legacy_data = json.loads(path.read_bytes())
    del legacy_data["1"]["first_seen_at"]
    path.write_text(json.dumps(legacy_data), encoding="utf-8")

    def row(entry_id, feed_id, published=None, **extra):
        return {"id": entry_id, "feed_id": feed_id, "title": f"Titulek {entry_id}",
                "content": f"<p>Pouze vstup modelu. {evidence}</p>", "published": (published or now).isoformat(),
                "url": "https://example.org/clanek?token=dropme&id=11", **extra}

    client = Mock()
    client.subscriptions.return_value = {10: "Testovací zdroj", 20: "Soukromý zdroj", 30: "Newsletter"}
    client.taggings.return_value = [
        {"feed_id": 10, "name": "Veřejné"},
        {"feed_id": 20, "name": "Veřejné"},
        {"feed_id": 20, "name": "Soukromí"},
    ]
    late_row = row(4, 30, late_publication, content="", extracted_content_url=extract_link)
    client.recent_entries.return_value = [
        row(1, 10, published_recently), row(3, 10, published_recently),
        late_row, late_row,
        row(8, 10), row(9, 20, content="Soukromý vstup"),
    ]
    client.cached_entries.return_value = [row(2, 20, old_date), row(6, 40, old_date), row(7, 30, old_date)]

    def generate(body, instructions, schema):
        request = json.loads(body)
        if schema is VerificationBatch:
            assert "Pouze vstup modelu" not in body and "Soukromý vstup" not in body
            return json.dumps({"items": [
                {"entry_id": item["entry_id"], "verdict": "supported"} for item in request["articles"]
            ]})
        assert request["allowed_categories"] == ["Veřejné"]
        assert "Soukromý vstup" not in body and "dropme" not in body
        assert [item["entry_id"] for item in request["articles"]] == [8, 3, 4]
        assert request["articles"][2]["assigned_category"] is None
        assert request["articles"][2]["text"] == evidence
        return json.dumps({"items": [
            {"entry_id": entry_id, "title_cs": f"Nový titul {entry_id}",
             "summary_cs": "Významná změna se projeví během jara.", "evidence": [evidence], "category": "Veřejné",
             "is_promo": entry_id == 8}
            for entry_id in (3, 4, 8)
        ]})

    options = dict(excluded_categories="Soukromí", cache_path=path, output_dir=output, now=now)
    assert update_feed(client, nullcontext(generate), **options) == (3, 0)
    extract.assert_called_once()
    assert extract.call_args.args[0] == extract_link and extract.call_args.args[1].entry_id == 4
    client.recent_entries.assert_called_once_with(now - timedelta(hours=48))
    client.cached_entries.assert_called_once_with({2, 6, 7})
    data = load_cache(path)
    assert set(data) == {1, 3, 4, 7, 8}
    assert data[1].first_seen_at == published_recently
    assert data[3].first_seen_at == retry_seen
    assert data[4].first_seen_at == now
    assert data[1].summary_cs == "Uložené shrnutí." and data[1].category == "Veřejné"
    assert data[4].category == "Veřejné" and data[7].category == "Ostatní"
    assert "Pouze vstup modelu" not in path.read_text(encoding="utf-8")
    assert "dropme" not in path.read_text(encoding="utf-8")
    html = (output / "index.html").read_text(encoding="utf-8")
    script = BeautifulSoup(html, "html.parser").find("script", id="entries-data")
    rendered = json.loads(script.string)
    assert [item["entry_id"] for item in rendered] == ["4", "3", "1"]
    assert rendered[0]["published_at"] == late_publication.isoformat()
    assert rendered[0]["first_seen_at"] == now.isoformat()
    assert "Pouze vstup modelu" not in html

    client.cached_entries.return_value = [row(7, 30, old_date)]
    unused = Mock()
    assert update_feed(client, nullcontext(unused), **(options | {"now": now + timedelta(hours=1)})) == (3, 0)
    unused.assert_not_called()
    extract.assert_called_once()
    assert load_cache(path) == data


def test_failed_build_preserves_measured_cost(tmp_path, now, monkeypatch):
    usage = Usage(GEMINI_MODEL, requests=1)

    def collect(*args, **kwargs):
        usage.record(input_tokens=1_000, cached_tokens=0, output_tokens=500)
        raise RuntimeError("Chyba po volání modelu")

    monkeypatch.setattr("src.main._collect_entries", collect)
    path = tmp_path / "entries.json"
    output = tmp_path / "dist"
    with pytest.raises(RuntimeError, match="Chyba po volání modelu"):
        update_feed(
            Mock(), nullcontext(Mock()), excluded_categories="", cache_path=path,
            output_dir=output, now=now, usage=usage, run=(123, 1),
        )

    record, = load_usage(tmp_path / "usage.json")
    assert record.identity == (123, 1) and record.cost_microusd == 2_000
    assert not path.exists() and not output.exists()
