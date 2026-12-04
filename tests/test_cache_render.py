import json
from datetime import timedelta

import pytest
from bs4 import BeautifulSoup

from src.cache import CacheError, load_cache, retain_recent, save_cache
from src.render import render_site


def test_cache_retains_seven_days_and_has_stable_metadata_only_output(tmp_path, now, make_entry):
    cache_path = tmp_path / "data" / "entries.json"
    assert load_cache(cache_path) == {}
    old = make_entry(2, published_at=now - timedelta(days=7, seconds=1))
    boundary = make_entry(3, published_at=now - timedelta(days=7))
    fresh = make_entry(1, first_seen_at=now)
    cache = retain_recent({2: old, 3: boundary, 1: fresh}, now)
    save_cache(cache_path, cache)
    assert load_cache(cache_path) == {1: fresh, 3: boundary}
    assert set(json.loads(cache_path.read_bytes())["1"]) == {
        "entry_id", "published_at", "first_seen_at", "source_name", "url", "title_orig", "title_cs",
        "summary_cs", "category", "is_promo", "summarized",
    }
    before = cache_path.stat().st_mtime_ns
    save_cache(cache_path, {3: boundary, 1: fresh})
    assert cache_path.stat().st_mtime_ns == before


def test_cache_with_extra_body_field_is_rejected(tmp_path, make_entry):
    path = tmp_path / "entries.json"
    record = {**make_entry().model_dump(mode="json"), "content": "Raw body marker"}
    path.write_text(json.dumps({"1": record}), encoding="utf-8")
    with pytest.raises(CacheError):
        load_cache(path)


def test_render_is_standalone_sorted_filtered_and_xss_safe(tmp_path, now, make_entry):
    dangerous = '</script><!--<script><i>text</i>'
    latest = make_entry(9_007_199_254_740_993, title_cs=dangerous, source_name=dangerous, category=dangerous,
                        summary_cs=dangerous, url="javascript:void(0)")
    boundary = make_entry(2, published_at=now - timedelta(hours=48),
                          url="https://example.org/a?id=1&token=secret")
    old = make_entry(3, published_at=now - timedelta(hours=48, seconds=1), title_cs="old record")
    promo = make_entry(4, is_promo=True, title_cs="promotional record")
    future = make_entry(5, published_at=now + timedelta(seconds=1), title_cs="future record")
    dist = tmp_path / "dist"

    assert render_site([promo, old, boundary, latest, future], dist, now) == 2
    assert {file.name for file in dist.iterdir()} == {"index.html"}
    html = (dist / "index.html").read_text(encoding="utf-8")
    soup = BeautifulSoup(html, "html.parser")
    data_script = soup.find("script", id="entries-data")
    assert len(soup.find_all("script")) == 2
    assert not soup.find("script", src=True)
    assert data_script["type"] == "application/json"
    assert r"<\/script>\u003c!--\u003cscript>" in data_script.string
    assert dangerous not in html
    entries = json.loads(data_script.string)
    assert [item["entry_id"] for item in entries] == ["9007199254740993", "2"]
    assert [item["title_cs"] for item in entries] == [dangerous, boundary.title_cs]
    assert entries[0]["first_seen_at"] == entries[0]["published_at"]
    assert entries[0]["url"] is None
    assert entries[1]["url"] == "https://example.org/a?id=1"
    assert "old record" not in html and "promotional record" not in html and "future record" not in html
    assert "JSON.parse(" in html and "textContent" in html and "innerHTML" not in html
    assert soup.find("meta", attrs={"http-equiv": "Content-Security-Policy"})["content"] == (
        "default-src 'none'; style-src 'unsafe-inline'; script-src 'unsafe-inline';"
    )
    assert soup.find("time", id="updated-at")["datetime"] == now.isoformat()
