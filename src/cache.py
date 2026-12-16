"""Metadata ve veřejné cache s retencí sedm dní."""

import json
import re
from datetime import datetime, timedelta
from pathlib import Path
from tempfile import NamedTemporaryFile
from typing import Annotated

from pydantic import AwareDatetime, BaseModel, ConfigDict, Field, TypeAdapter, ValidationError

OTHER = "Ostatní"
RETENTION = timedelta(days=7)
DISPLAY_WINDOW = timedelta(hours=48)

# JSON can legally encode e.g. U+0003 in place of a letter. Keep regular
# whitespace (tab, CR, LF), foreign names and combining marks intact.
_DAMAGED = re.compile(
    r"[\x00-\x08\x0b\x0c\x0e-\x1f\x7f-\x9f\ufffd]"
    r"|\\u(?:00(?:0[0-8bcef]|1[0-9a-f]|7f|[89][0-9a-f])|fffd)", re.I
)


def damaged_text(*parts: str) -> bool:
    return any(_DAMAGED.search(part) for part in parts)


class Entry(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    entry_id: Annotated[int, Field(gt=0)]
    published_at: AwareDatetime
    first_seen_at: AwareDatetime | None = None
    source_name: str
    url: str | None
    title_orig: str
    title_cs: str
    summary_cs: str = ""
    category: str = OTHER
    is_promo: bool = False
    summarized: bool = False


Cache = dict[int, Entry]
_CACHE_ADAPTER = TypeAdapter(dict[str, Entry])


class CacheError(RuntimeError):
    pass


def load_cache(path: Path) -> Cache:
    try:
        data = _CACHE_ADAPTER.validate_json(path.read_bytes())
    except FileNotFoundError:
        return {}
    except (OSError, ValidationError):
        raise CacheError("Cache data/entries.json se nepodařilo načíst.") from None
    if any(key != str(entry.entry_id) for key, entry in data.items()):
        raise CacheError("ID v cache se neshoduje s klíčem záznamu.")
    return {entry.entry_id: entry for entry in data.values()}


def retain_recent(cache: Cache, now: datetime) -> Cache:
    cutoff = now - RETENTION
    return {
        entry_id: entry for entry_id, entry in cache.items()
        if cutoff <= entry.published_at <= now
    }


def save_cache(path: Path, cache: Cache) -> None:
    data = {str(key): entry.model_dump(mode="json") for key, entry in sorted(cache.items())}
    try:
        write_json(path, data)
    except OSError:
        raise CacheError("Cache data/entries.json se nepodařilo zapsat.") from None


def write_json(path: Path, data: object) -> None:
    encoded = (json.dumps(data, ensure_ascii=False, indent=2) + "\n").encode("utf-8")
    temporary_path = None
    try:
        if path.exists() and path.read_bytes() == encoded:
            return
        path.parent.mkdir(parents=True, exist_ok=True)
        with NamedTemporaryFile(
            dir=path.parent, prefix=f".{path.stem}-", suffix=".tmp", delete=False,
        ) as temporary:
            temporary_path = Path(temporary.name)
            temporary.write(encoded)
        temporary_path.replace(path)
        temporary_path = None
    finally:
        if temporary_path is not None:
            temporary_path.unlink(missing_ok=True)
