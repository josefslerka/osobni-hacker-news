"""Sestavení samostatné HTML stránky se seznamem článků."""

import json
import re
from collections.abc import Iterable, Sequence
from datetime import datetime
from pathlib import Path

from jinja2 import Environment, FileSystemLoader, StrictUndefined, select_autoescape

from .cache import DISPLAY_WINDOW, Entry
from .fetch_feedbin import clean_url
from .usage import UsageRecord, usage_overview

_TEMPLATES = Path(__file__).with_name("templates")
_JINJA = Environment(
    loader=FileSystemLoader(_TEMPLATES), autoescape=select_autoescape(("html",)),
    undefined=StrictUndefined, keep_trailing_newline=True,
)


def render_site(
    entries: Iterable[Entry], output_dir: Path, now: datetime, *, usage_records: Sequence[UsageRecord] = (),
) -> int:
    cutoff = now - DISPLAY_WINDOW
    visible = sorted(
        (entry for entry in entries if cutoff <= entry.published_at <= now and not entry.is_promo),
        key=lambda entry: (entry.first_seen_at or entry.published_at, entry.published_at, entry.entry_id),
        reverse=True,
    )
    data = [
        {"entry_id": str(entry.entry_id), "published_at": entry.published_at.isoformat(),
         "first_seen_at": (entry.first_seen_at or entry.published_at).isoformat(),
         "source_name": entry.source_name,
         "url": clean_url(entry.url), "title_orig": entry.title_orig, "title_cs": entry.title_cs,
         "summary_cs": entry.summary_cs, "category": entry.category}
        for entry in visible
    ]
    encoded = json.dumps(data, ensure_ascii=False, separators=(",", ":"))
    # Ochrání konec datového skriptu i zvláštní stavy HTML parseru (<!--, <script).
    entries_json = re.sub(r"</?", lambda match: r"<\/" if match[0] == "</" else r"\u003c", encoded)

    page = _JINJA.get_template("index.html").render(
        updated_at=now.isoformat(), entries_json=entries_json,
        usage=usage_overview(usage_records),
        css=(_TEMPLATES / "style.css").read_text(encoding="utf-8"),
        js=(_TEMPLATES / "feed.js").read_text(encoding="utf-8"),
    )
    output_dir.mkdir(parents=True, exist_ok=True)
    (output_dir / "index.html").write_text(page, encoding="utf-8")
    return len(visible)
