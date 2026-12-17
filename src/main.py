"""Hodinová aktualizace cache a sestavení statického webu."""

import logging
import os
import sys
from contextlib import AbstractContextManager
from datetime import UTC, datetime
from pathlib import Path

import requests
from dotenv import load_dotenv

from .cache import (
    DISPLAY_WINDOW, OTHER, RETENTION, Cache, CacheError, damaged_text, load_cache, retain_recent, save_cache,
)
from .fetch_feedbin import (
    DEFAULT_EXCLUDED_CATEGORIES, FeedbinClient, FeedbinError, article_text,
    entry_metadata, extracted_article_text, feed_folders,
)
from .render import render_site
from .summarize import Article, Generate, llm_generator, summarize_articles
from .usage import MODELS, Usage, UsageError, add_usage_record, load_usage

ROOT = Path(__file__).resolve().parent.parent


def _report_summary_failure(entry_id: int, reason: str) -> None:
    print(f"Shrnutí položky {entry_id} odloženo. {reason}")


def _collect_entries(
    client: FeedbinClient,
    generator: AbstractContextManager[Generate],
    *,
    excluded_categories: str,
    cached: Cache,
    now: datetime,
) -> Cache:
    sources = client.subscriptions()
    folders = feed_folders(client.taggings(), excluded_categories)
    rows = {
        row["id"]: row for row in client.recent_entries(now - DISPLAY_WINDOW)
        if type(row.get("id")) is int
    }
    # Znovu ověřit složku i u starších položek. Feed ID zůstává jen v paměti.
    for row in client.cached_entries(cached.keys() - rows.keys()):
        rows[row["id"]] = row

    updated: Cache = {}
    pending: list[Article] = []
    empty_inputs = extracted_inputs = 0
    cutoff = now - RETENTION
    for entry_id, row in rows.items():
        feed_id = row.get("feed_id")
        if type(feed_id) is not int or feed_id not in sources or feed_id in folders.excluded_feeds:
            continue
        entry = entry_metadata(row, sources[feed_id])
        if entry is None or not cutoff <= entry.published_at <= now:
            continue

        assigned_category = folders.assigned.get(feed_id)
        previous = cached.get(entry_id)
        first_seen_at = now if previous is None else previous.first_seen_at or previous.published_at
        entry = entry.model_copy(update={"first_seen_at": first_seen_at})
        if (previous is not None and previous.summarized
                and not damaged_text(previous.title_cs, previous.summary_cs)):
            category = assigned_category or (
                previous.category if previous.category in folders.allowed else OTHER
            )
            updated[entry_id] = entry.model_copy(update={
                "title_cs": previous.title_cs, "summary_cs": previous.summary_cs,
                "is_promo": previous.is_promo, "summarized": True, "category": category,
            })
        else:
            text = article_text(row)
            if not text:
                empty_inputs += 1
                text = extracted_article_text(row.get("extracted_content_url"), entry)
                extracted_inputs += bool(text)
            pending.append(Article(entry, text, assigned_category))

    if empty_inputs:
        print(f"Feedbin doplnil text extrakcí u {extracted_inputs} z {empty_inputs} položek bez textu.")

    if pending:
        pending.sort(key=lambda article: article.entry.published_at, reverse=True)
        with generator as generate:
            for entry in summarize_articles(pending, folders.allowed, generate, on_failure=_report_summary_failure):
                updated[entry.entry_id] = entry

    return updated


def update_feed(
    client: FeedbinClient,
    generator: AbstractContextManager[Generate],
    *,
    excluded_categories: str,
    cache_path: Path,
    output_dir: Path,
    now: datetime,
    usage: Usage | None = None,
    run: tuple[int, int] | None = None,
) -> tuple[int, int]:
    usage_path = cache_path.with_name("usage.json")
    records = load_usage(usage_path)
    cached = retain_recent(load_cache(cache_path), now)
    try:
        updated = _collect_entries(client, generator, excluded_categories=excluded_categories, cached=cached, now=now)
    finally:
        if usage is not None and run is not None:
            record = usage.for_run(*run, at=datetime.now(UTC))
            records = add_usage_record(usage_path, records, record)

    shown = render_site(updated.values(), output_dir, now, usage_records=records)
    save_cache(cache_path, updated)
    return shown, sum(not entry.summarized for entry in updated.values())


def main() -> int:
    # SDK mohou v režimu ladění zaznamenávat požadavky. Aplikace vypisuje jen vlastní stav.
    logging.disable(logging.CRITICAL)
    usage = None
    try:
        load_dotenv(ROOT / ".env", interpolate=False, verbose=False)
        # Never pass another provider's credential to OpenRouter, or vice versa.
        default = "openrouter" if os.getenv("OPENROUTER_API_KEY", "").strip() else "gemini"
        provider = (os.getenv("LLM_PROVIDER") or default).strip().casefold()
        if provider not in MODELS:
            print("LLM_PROVIDER musí být openrouter, gemini nebo openai.", file=sys.stderr)
            return 1
        key_name = "OPENROUTER_API_KEY" if provider == "openrouter" else "LLM_API_KEY"
        required = ("FEEDBIN_EMAIL", "FEEDBIN_PASSWORD", key_name)
        missing = [key for key in required if not os.getenv(key, "").strip()]
        if missing:
            print(f"Chybí nastavení {', '.join(missing)}.", file=sys.stderr)
            return 1

        usage = Usage(MODELS[provider])
        run_id = os.getenv("GITHUB_RUN_ID")
        attempt = os.getenv("GITHUB_RUN_ATTEMPT")
        run = (int(run_id), int(attempt)) if run_id and attempt else None
        with requests.Session() as session:
            shown, pending = update_feed(
                FeedbinClient(session, os.environ["FEEDBIN_EMAIL"], os.environ["FEEDBIN_PASSWORD"]),
                llm_generator(provider, os.environ[key_name].strip(), usage),
                excluded_categories=os.getenv("EXCLUDED_CATEGORIES", DEFAULT_EXCLUDED_CATEGORIES),
                cache_path=ROOT / "data" / "entries.json",
                output_dir=ROOT / "dist",
                now=datetime.now(UTC),
                usage=usage,
                run=run,
            )
    except (CacheError, FeedbinError, UsageError) as error:
        print(str(error), file=sys.stderr)
        return 1
    except Exception:
        print("Aktualizace selhala při zpracování dat nebo sestavení webu.", file=sys.stderr)
        return 1
    finally:
        if usage is not None:
            usage.report(os.getenv("GITHUB_STEP_SUMMARY"))

    print(f"Vygenerováno {shown} položek. Položky k opakování shrnutí: {pending}.")
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
