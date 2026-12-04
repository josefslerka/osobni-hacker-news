import json
from base64 import urlsafe_b64encode
from datetime import timedelta
from unittest.mock import Mock

import pytest
import requests

from src.fetch_feedbin import (
    FeedbinClient,
    FeedbinError,
    article_text,
    clean_html,
    clean_url,
    entry_metadata,
    extracted_article_text,
    feed_folders,
)


def response(status=200, rows=None, **headers):
    result = requests.Response()
    result.status_code = status
    result.headers.update(headers)
    result._content = json.dumps(rows or []).encode()
    result._content_consumed = True
    return result


def test_html_is_clean_plain_text():
    markup = """<!doctype html><html><head><title>metadata</title></head><body>
    <nav>Menu</nav><div aria-hidden="true">Náhled</div><script>script</script>
    <style>style</style><iframe>frame</iframe><img src="https://example.org/pixel" alt="Pixel">
    <p>První <strong>odstavec</strong>.</p><p>Druhý &amp; poslední.</p>
    <footer>Odhlásit odběr</footer><!-- komentář --></body></html>"""
    assert clean_html(markup) == "První odstavec.\n\nDruhý & poslední."


def test_article_input_uses_cleaned_summary_and_caps_length():
    assert article_text({"content": "<img src='pixel'>", "summary": "<p>Náhradní text.</p>"}) == "Náhradní text."
    assert article_text({"content": "<p>" + "ž" * 6_005 + "</p>"}) == "ž" * 6_000
    assert article_text({"content": "<p>Titulek</p>", "title": "Titulek", "summary": "<p>Popis.</p>"}) == "Popis."


def signed_extraction_link(url):
    encoded = urlsafe_b64encode(url.encode()).decode()
    return f"https://extract.feedbin.com/parser/feedbin/{'a' * 40}?base64_url={encoded}"


def test_extracts_the_same_article_without_credentials_or_redirects(monkeypatch, make_entry):
    entry = make_entry(title_orig="Today's test article")
    link = signed_extraction_link(entry.url)
    result = response(rows={
        "url": "https://www.example.org/clanek/",
        "title": "Today’s test article | Example",
        "content": "<nav>Menu</nav><p>" + "ž" * 6_005 + "</p>",
    })
    session = requests.Session()
    session.get = Mock(return_value=result)
    monkeypatch.setattr("src.fetch_feedbin.requests.Session", lambda: session)

    assert extracted_article_text(link, entry) == "ž" * 6_000
    assert session.auth is None and not session.trust_env
    session.get.assert_called_once_with(link, timeout=12, allow_redirects=False, stream=True)


def test_extract_rejects_an_unrelated_link_without_making_a_request(monkeypatch, make_entry):
    entry = make_entry()
    session = Mock()
    monkeypatch.setattr("src.fetch_feedbin.requests.Session", session)
    other_article = signed_extraction_link("https://example.org/other")
    other_host = signed_extraction_link(entry.url).replace("extract.feedbin.com", "example.org")
    assert extracted_article_text(other_article, entry) == ""
    assert extracted_article_text(other_host, entry) == ""
    session.assert_not_called()


@pytest.mark.parametrize("status, overrides", [
    (302, {}), (503, {}), (200, {"url": "https://example.org/other"}),
    (200, {"title": "Unrelated headline"}),
])
def test_extract_skips_redirects_errors_and_mismatched_results(monkeypatch, make_entry, status, overrides):
    entry = make_entry()
    result = response(status, rows={
        "url": entry.url, "title": entry.title_orig, "content": "<p>Podklady z článku.</p>", **overrides,
    })
    session = requests.Session()
    session.get = Mock(return_value=result)
    monkeypatch.setattr("src.fetch_feedbin.requests.Session", lambda: session)

    assert extracted_article_text(signed_extraction_link(entry.url), entry) == ""


@pytest.mark.parametrize("value", [
    None, "", "//example.org/a", "mailto:reader@example.org", "javascript:void(0)",
    "data:text/plain,hello", "https:///example.org", "https://example.org:99999/",
    "https://user:pass@example.org/", "https://exa\nmple.org/", "https://example.org\\a",
    "https://example.org/subscriber/reader%40example.org",
])
def test_invalid_or_personal_url_is_removed(value):
    assert clean_url(value) is None


def test_url_filters_tracking_and_preserves_article_parameters():
    url = (
        "HTTPS://example.org/news?id=003&UTM_Source=feed&%75tm_medium=email"
        "&FBCLID=X&gclid=y&mc_cid=c&mc_eid=e&access-token=secret&email%5B0%5D=private"
        "&recipient=any&label=reader%40example.org&page=2&q=a%20b&edition=cs&edition=en#token=x"
    )
    assert clean_url(url) == "https://example.org/news?id=003&page=2&q=a%20b&edition=cs&edition=en"
    assert clean_url("http://example.org/a?token=secret") == "http://example.org/a"


def test_dynamic_folders_skip_a_feed_in_any_excluded_folder():
    folders = feed_folders([
        {"feed_id": 1, "name": "Zahraničí"},
        {"feed_id": 1, "name": "analýzy"},
        {"feed_id": 2, "name": "Lifestyle & Beletrie"},
        {"feed_id": 2, "name": "Zahraničí"},
        {"feed_id": 3, "name": "Soukromé"},
    ], " lifestyle & beletrie , SOUKROMÉ ")
    assert folders.assigned == {1: "analýzy"}
    assert folders.allowed == ("analýzy", "Zahraničí")
    assert folders.excluded_feeds == {2, 3}


def test_invalid_tagging_stops_the_run():
    with pytest.raises(FeedbinError):
        feed_folders([{"name": "Soukromé"}], "Soukromé")


def test_newsletter_with_no_url_uses_source_name(now):
    entry = entry_metadata({"id": 5, "title": "Zaslaný newsletter", "created_at": now.isoformat()}, "Týdeník")
    assert entry.source_name == "Týdeník"
    assert entry.url is None
    assert entry.title_orig == entry.title_cs == "Zaslaný newsletter"
    assert entry.published_at == now


def test_api_retries_rate_limit_and_server_error_then_follows_link(monkeypatch, now):
    session = Mock()
    session.get.side_effect = [
        response(429, **{"Retry-After": "3"}),
        response(503),
        response(rows=[{"id": 11}], Link='<?page=2>; rel="next"'),
        response(rows=[{"id": 12}]),
    ]
    delays = []
    monkeypatch.setattr("src.fetch_feedbin.sleep", delays.append)
    client = FeedbinClient(session, "reader@example.org", "placeholder")
    assert list(client.recent_entries(now - timedelta(hours=48))) == [{"id": 11}, {"id": 12}]
    assert session.auth == ("reader@example.org", "placeholder")
    assert delays == [3, 2]
    first, *_, last = session.get.call_args_list
    assert first.kwargs == {
        "params": {"since": "2026-12-01T12:23:00Z", "per_page": "100"},
        "timeout": 30, "allow_redirects": False,
    }
    assert last.args[0] == "https://api.feedbin.com/v2/entries.json?page=2"
    assert last.kwargs["params"] == first.kwargs["params"]


def test_pages_cannot_send_feedbin_credentials_to_another_host(now):
    session = Mock()
    session.get.return_value = response(Link='<https://example.org/entries.json?page=2>; rel="next"')
    client = FeedbinClient(session, "reader@example.org", "placeholder")
    with pytest.raises(FeedbinError, match="další stránku"):
        list(client.recent_entries(now))
    assert session.get.call_count == 1


def test_http_errors_do_not_surface_response_content(now):
    session = Mock()
    session.get.return_value = response(401, rows=[{"authorization": "placeholder"}])
    client = FeedbinClient(session, "reader@example.org", "placeholder")
    with pytest.raises(FeedbinError) as error:
        list(client.recent_entries(now))
    assert str(error.value) == "Feedbin vrátil HTTP 401."
    assert session.get.call_count == 1


def test_cache_metadata_lookups_are_batched_and_limited_to_requested_ids():
    session = Mock()
    session.get.side_effect = [response(rows=[{"id": 1}, {"id": 230}]), response(rows=[{"id": 101}])]
    client = FeedbinClient(session, "reader@example.org", "placeholder")
    assert list(client.cached_entries(range(1, 103))) == [{"id": 1}, {"id": 101}]
    first, second = session.get.call_args_list
    assert len(first.kwargs["params"]["ids"].split(",")) == 100
    assert second.kwargs["params"]["ids"] == "101,102"
