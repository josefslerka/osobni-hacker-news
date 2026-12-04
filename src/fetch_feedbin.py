"""Feedbin REST API, pravidla složek a čištění dat před zpracováním."""

import json
import re
from base64 import b64decode
from collections.abc import Iterable, Iterator
from dataclasses import dataclass
from datetime import UTC, datetime
from email.utils import parsedate_to_datetime
from html import unescape
from itertools import batched
from time import sleep
from unicodedata import normalize
from urllib.parse import parse_qs, unquote, unquote_plus, urljoin, urlsplit, urlunsplit

import requests
from bs4 import BeautifulSoup, Comment, Declaration, Doctype, ProcessingInstruction
from pydantic import AnyHttpUrl, TypeAdapter, ValidationError

from .cache import Entry

API_ROOT = "https://api.feedbin.com/v2/"
HTTP_TIMEOUT = 30
MAX_ATTEMPTS = 4
ARTICLE_LIMIT = 6_000
EXTRACT_TIMEOUT = 12
MAX_EXTRACT_BYTES = 1_000_000
DEFAULT_EXCLUDED_CATEGORIES = "Lifestyle & Beletrie"
_ENTRIES_URL = API_ROOT + "entries.json"
_EXTRACT_PATH = re.compile(r"/parser/feedbin/[0-9a-f]{40}")
_HTTP_PREFIX = re.compile(r"^https?://[^/]", re.IGNORECASE | re.ASCII)
_UNSAFE_URL_CHARS = re.compile(r"[\s\\\x00-\x1f\x7f]")
_EMAIL_ADDRESS = re.compile(r"[^\s/@?&]+@[^\s/@?&]+\.[^\s/@?&]+")
_HTTP_URL = TypeAdapter(AnyHttpUrl)
_TRACKING_KEYS = frozenset({
    "access_token", "api_key", "apikey", "auth", "auth_token", "click_id", "contact_id",
    "dclid", "email", "email_address", "eml", "fbclid", "gbraid", "gclid", "igshid",
    "id_token", "jwt", "key", "li_fat_id", "mc_cid", "mc_eid", "mkt_tok", "msclkid",
    "password", "recipient", "ref", "ref_src", "ref_url", "referrer", "refresh_token",
    "session", "session_id", "sfmc_sub", "sid", "sig", "signature", "srsltid", "subscriber",
    "subscriber_id", "token", "ttclid", "twclid", "uid", "user_email", "user_id", "vero_id",
    "wbraid", "yclid", "_ga", "_gl", "_hsenc", "_hsmi",
})
_REMOVE = (
    "head, script, style, iframe, noscript, template, img, picture, svg, canvas, "
    "object, embed, video, audio, form, button, input, select, textarea, "
    "nav, footer, [role='navigation'], [role='contentinfo'], [hidden], "
    "[aria-hidden='true' i], .navigation, .newsletter-footer, .email-footer, .unsubscribe"
)
_BLOCK_TAGS = [
    "address", "article", "blockquote", "div", "dl", "dt", "dd", "figure", "figcaption",
    "h1", "h2", "h3", "h4", "h5", "h6", "hr", "li", "main", "ol", "p", "pre", "section",
    "table", "ul",
]


class FeedbinError(RuntimeError):
    pass


def _keep_query_parameter(parameter: str) -> bool:
    key = parameter.partition("=")[0]
    name = unquote_plus(key).strip().casefold().replace("-", "_").split("[", 1)[0]
    return (
        name not in _TRACKING_KEYS
        and not name.startswith(("utm_", "x_amz_", "x_goog_"))
        and not _EMAIL_ADDRESS.search(unquote_plus(parameter))
        and not re.search(r"(?:^|_)(?:token|email|password|signature)(?:_|$)", name)
    )


def clean_url(value: object) -> str | None:
    if not isinstance(value, str) or not _HTTP_PREFIX.match(value):
        return None
    if _UNSAFE_URL_CHARS.search(value):
        return None
    try:
        _HTTP_URL.validate_python(value)
        parts = urlsplit(value)
    except (ValidationError, ValueError):
        return None
    if not parts.hostname or parts.username is not None or parts.password is not None:
        return None
    if _EMAIL_ADDRESS.search(unquote(parts.path)):
        return None

    query = "&".join(
        parameter for parameter in re.split(r"[&;]", parts.query)
        if parameter and _keep_query_parameter(parameter)
    )
    return urlunsplit((parts.scheme, parts.netloc, parts.path, query, ""))


def clean_html(html: object) -> str:
    if not isinstance(html, str) or not html.strip():
        return ""
    soup = BeautifulSoup(html, "html.parser")
    for node in soup.select(_REMOVE):
        if node.parent is not None:
            node.decompose()

    for node in soup.find_all(string=True):
        if isinstance(node, (Comment, Declaration, Doctype, ProcessingInstruction)):
            node.extract()
        elif node.find_parent("pre") is None:
            node.replace_with(re.sub(r"\s+", " ", str(node)))

    for node in soup.find_all("br"):
        node.replace_with("\n")
    for node in soup.find_all(["td", "th"]):
        node.insert_after(" ")
    for node in soup.find_all("tr"):
        node.insert_after("\n")
    for node in soup.find_all(_BLOCK_TAGS):
        node.insert_before("\n\n")
        node.insert_after("\n\n")

    lines = [re.sub(r"[ \t]+", " ", line).strip() for line in soup.get_text().splitlines()]
    return re.sub(r"\n{3,}", "\n\n", "\n".join(lines)).strip()


def article_text(row: dict) -> str:
    placeholders = ("", row.get("title"), row.get("url"))
    for field in ("content", "summary"):
        text = clean_html(row.get(field))
        if text not in placeholders:
            return text[:ARTICLE_LIMIT].rstrip()
    return ""


def _extraction_url(value: object, article_url: str) -> str | None:
    if not isinstance(value, str) or _UNSAFE_URL_CHARS.search(value):
        return None
    try:
        parts = urlsplit(value)
        if (parts.scheme, parts.netloc) != ("https", "extract.feedbin.com"):
            return None
        if parts.fragment or not _EXTRACT_PATH.fullmatch(parts.path):
            return None
        query = parse_qs(parts.query, strict_parsing=True, max_num_fields=1)
        encoded, = query.get("base64_url", ())
        target = b64decode(encoded, altchars=b"-_", validate=True).decode("utf-8")
    except ValueError:
        return None
    return value if target == article_url else None


def _article_address(url: str) -> tuple[str, str, str, str]:
    parts = urlsplit(url)
    return parts.scheme, parts.netloc.lower().removeprefix("www."), parts.path.rstrip("/"), parts.query


def _title_words(title: str) -> list[str]:
    return re.findall(r"\w+", normalize("NFC", unescape(title)).casefold())


def extracted_article_text(link: object, entry: Entry) -> str:
    if entry.url is None or (url := _extraction_url(link, entry.url)) is None:
        return ""
    try:
        # Podepsaný odkaz funguje bez přihlášení k API.
        with requests.Session() as session:
            session.trust_env = False
            with session.get(url, timeout=EXTRACT_TIMEOUT, allow_redirects=False, stream=True) as response:
                if response.status_code != 200:
                    return ""
                body = bytearray()
                for chunk in response.iter_content(chunk_size=16_384):
                    body.extend(chunk)
                    if len(body) > MAX_EXTRACT_BYTES:
                        return ""
        extracted = json.loads(body)
    except (requests.RequestException, ValueError):
        return ""

    if not isinstance(extracted, dict):
        return ""
    source_url = clean_url(extracted.get("url"))
    if source_url is None or _article_address(source_url) != _article_address(entry.url):
        return ""
    title = extracted.get("title")
    if not isinstance(title, str):
        return ""
    expected_title = _title_words(entry.title_orig)
    if not expected_title or expected_title not in (_title_words(title), _title_words(title.split(" | ", 1)[0])):
        return ""
    text = article_text(extracted)
    return text if _title_words(text) != expected_title else ""


def _name_key(name: str) -> str:
    return normalize("NFC", name.strip().casefold())


@dataclass(frozen=True)
class Folders:
    assigned: dict[int, str]
    allowed: tuple[str, ...]
    excluded_feeds: set[int]


def feed_folders(taggings: Iterable[dict], excluded_categories: str) -> Folders:
    excluded_names = {_name_key(name) for name in excluded_categories.split(",") if name.strip()}
    names_by_feed: dict[int, set[str]] = {}
    excluded_feeds: set[int] = set()
    for tagging in taggings:
        feed_id, name = tagging.get("feed_id"), tagging.get("name")
        if type(feed_id) is not int or feed_id <= 0 or not isinstance(name, str) or not name.strip():
            raise FeedbinError("Feedbin vrátil neplatné přiřazení složky.")
        if _name_key(name) in excluded_names:
            excluded_feeds.add(feed_id)
        else:
            names_by_feed.setdefault(feed_id, set()).add(name)

    def alphabetical(name: str) -> tuple[str, str]:
        return _name_key(name), name

    assigned = {
        feed_id: min(names, key=alphabetical) for feed_id, names in names_by_feed.items()
        if feed_id not in excluded_feeds
    }
    allowed = {name for names in names_by_feed.values() for name in names}
    return Folders(assigned, tuple(sorted(allowed, key=alphabetical)), excluded_feeds)


def _feedbin_date(value: object) -> datetime | None:
    if not isinstance(value, str):
        return None
    try:
        parsed = datetime.fromisoformat(value)
        return parsed.astimezone(UTC) if parsed.tzinfo is not None else None
    except (ValueError, OverflowError):
        return None


def entry_metadata(row: dict, source_name: str) -> Entry | None:
    entry_id = row.get("id")
    if type(entry_id) is not int or entry_id <= 0:
        return None
    published_at = _feedbin_date(row.get("published")) or _feedbin_date(row.get("created_at"))
    if published_at is None:
        return None

    title = row.get("title")
    if not isinstance(title, str) or not title.strip():
        title = "Bez titulku"
    url = clean_url(row.get("url"))
    host = urlsplit(url).hostname if url else None
    return Entry(
        entry_id=entry_id, published_at=published_at,
        source_name=source_name or host or "Feedbin",
        url=url, title_orig=title, title_cs=title,
    )


def _retry_delay(header: str | None, attempt: int) -> float:
    if header:
        try:
            return min(max(int(header), 0), 60)
        except ValueError:
            try:
                when = parsedate_to_datetime(header)
                return min(max((when - datetime.now(UTC)).total_seconds(), 0), 60)
            except (TypeError, ValueError, OverflowError):
                pass
    return 2 ** attempt


class FeedbinClient:
    def __init__(self, session: requests.Session, email: str, password: str):
        self._session = session
        self._session.auth = (email, password)
        self._session.trust_env = False

    def _get(
        self, url: str, params: dict[str, str] | None = None,
    ) -> tuple[list[dict], str | None]:
        for attempt in range(MAX_ATTEMPTS):
            retry_after = None
            try:
                response = self._session.get(
                    url, params=params, timeout=HTTP_TIMEOUT, allow_redirects=False,
                )
            except (requests.Timeout, requests.ConnectionError):
                error = "Feedbin neodpověděl."
            except requests.RequestException:
                raise FeedbinError("Požadavek na Feedbin selhal.") from None
            else:
                with response:
                    status = response.status_code
                    if status == 200:
                        try:
                            rows = response.json()
                        except ValueError:
                            raise FeedbinError("Feedbin vrátil neplatný JSON.") from None
                        if not isinstance(rows, list) or not all(isinstance(row, dict) for row in rows):
                            raise FeedbinError("Feedbin vrátil neočekávaný formát dat.")
                        return rows, response.links.get("next", {}).get("url")
                    error = f"Feedbin vrátil HTTP {status}."
                    if status != 429 and not 500 <= status <= 599:
                        raise FeedbinError(error)
                    retry_after = response.headers.get("Retry-After")
            if attempt + 1 == MAX_ATTEMPTS:
                raise FeedbinError(error)
            sleep(_retry_delay(retry_after, attempt))

        raise AssertionError("Feedbin retry loop ended without a result")

    def subscriptions(self) -> dict[int, str]:
        rows, _ = self._get(API_ROOT + "subscriptions.json")
        sources = {}
        for row in rows:
            feed_id, title = row.get("feed_id"), row.get("title")
            if type(feed_id) is not int or feed_id <= 0:
                raise FeedbinError("Feedbin vrátil neplatný odběr.")
            sources[feed_id] = title.strip() if isinstance(title, str) else ""
        return sources

    def taggings(self) -> list[dict]:
        rows, _ = self._get(API_ROOT + "taggings.json")
        return rows

    def _entry_pages(self, query: dict[str, str]) -> Iterator[dict]:
        url = _ENTRIES_URL
        params = query
        seen: set[str] = set()
        while True:
            if url in seen:
                raise FeedbinError("Feedbin opakuje odkaz na stejnou stránku.")
            seen.add(url)
            rows, next_link = self._get(url, params)
            yield from rows
            if not next_link:
                return

            try:
                next_url = urljoin(url, next_link)
                parts = urlsplit(next_url)
            except ValueError:
                raise FeedbinError("Neplatný odkaz na další stránku Feedbinu.") from None
            if (parts.scheme, parts.netloc, parts.path) != (
                "https", "api.feedbin.com", "/v2/entries.json",
            ) or parts.fragment or _UNSAFE_URL_CHARS.search(next_url):
                raise FeedbinError("Neplatný odkaz na další stránku Feedbinu.")
            link_query = parse_qs(parts.query, keep_blank_values=True)
            # Některé relativní odkazy obsahují jen číslo stránky.
            params = {name: value for name, value in query.items() if name not in link_query}
            url = next_url

    def recent_entries(self, since: datetime) -> Iterator[dict]:
        return self._entry_pages({
            "since": since.isoformat().replace("+00:00", "Z"), "per_page": "100",
        })

    def cached_entries(self, entry_ids: Iterable[int]) -> Iterator[dict]:
        for batch in batched(sorted(entry_ids), 100):
            requested = set(batch)
            for row in self._entry_pages({"ids": ",".join(map(str, batch)), "per_page": "100"}):
                entry_id = row.get("id")
                if type(entry_id) is int and entry_id in requested:
                    yield row
