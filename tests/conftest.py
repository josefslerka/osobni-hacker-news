from datetime import UTC, datetime, timedelta

import pytest

from src.cache import Entry


@pytest.fixture
def now():
    return datetime(2026, 12, 3, 12, 23, tzinfo=UTC)


@pytest.fixture
def make_entry(now):
    def make(entry_id=1, **overrides):
        return Entry(**{
            "entry_id": entry_id,
            "published_at": now - timedelta(hours=1),
            "title_orig": "Original title",
            "title_cs": "Český titulek",
            "url": "https://example.org/clanek",
            "source_name": "Testovací zdroj",
            **overrides,
        })

    return make
