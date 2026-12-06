"""Měření tokenů a historie odhadovaných nákladů."""

from collections.abc import Sequence
from dataclasses import dataclass
from datetime import date, datetime
from decimal import Decimal
from pathlib import Path
from zoneinfo import ZoneInfo

from pydantic import (
    AwareDatetime, BaseModel, ConfigDict, NonNegativeInt, PositiveInt, TypeAdapter, ValidationError,
    model_validator,
)

from .cache import write_json

GEMINI_MODEL = "gemini-3-flash-preview"
OPENAI_MODEL = "gpt-4o-mini"
MODELS = {"gemini": GEMINI_MODEL, "openai": OPENAI_MODEL}

# Standardní sazby textového API v USD za milion tokenů (vstup, cache, výstup).
_RATES = {
    GEMINI_MODEL: (Decimal("0.50"), Decimal("0.05"), Decimal("3.00")),
    OPENAI_MODEL: (Decimal("0.15"), Decimal("0.075"), Decimal("0.60")),
}
_MICROUSD = 1_000_000
_PRAGUE = ZoneInfo("Europe/Prague")


class UsageRecord(BaseModel):
    model_config = ConfigDict(frozen=True, strict=True, extra="forbid")

    run_id: PositiveInt
    attempt: PositiveInt
    recorded_at: AwareDatetime
    model: str
    requests: NonNegativeInt
    measured_requests: NonNegativeInt
    cost_microusd: NonNegativeInt | None

    @property
    def identity(self) -> tuple[int, int]:
        return self.run_id, self.attempt

    @model_validator(mode="after")
    def valid_measurement(self):
        has_estimate = bool(self.measured_requests or not self.requests)
        if self.measured_requests > self.requests or (self.cost_microusd is not None) != has_estimate:
            raise ValueError("Neplatný záznam spotřeby.")
        return self


_RECORDS = TypeAdapter(list[UsageRecord])


class UsageError(RuntimeError):
    pass


def load_usage(path: Path) -> list[UsageRecord]:
    try:
        records = _RECORDS.validate_json(path.read_bytes())
    except FileNotFoundError:
        return []
    except (OSError, ValidationError):
        raise UsageError("Historii spotřeby se nepodařilo načíst.") from None
    if len({record.identity for record in records}) != len(records):
        raise UsageError("Historie spotřeby obsahuje duplicitní běh.")
    return records


def save_usage(path: Path, records: Sequence[UsageRecord]) -> None:
    try:
        ordered = sorted(records, key=lambda record: (record.recorded_at, record.identity))
        write_json(path, [record.model_dump(mode="json") for record in ordered])
    except OSError:
        raise UsageError("Historii spotřeby se nepodařilo zapsat.") from None


def add_usage_record(path: Path, records: list[UsageRecord], record: UsageRecord) -> list[UsageRecord]:
    if any(previous.identity == record.identity for previous in records):
        return records
    updated = [*records, record]
    save_usage(path, updated)
    return updated


def _format_day(day: date) -> str:
    return f"{day.day}. {day.month}. {day.year}"


def _format_cost(cost: int | None) -> str:
    if cost is None:
        return "Nedostupný"
    whole, fraction = f"{Decimal(cost) / _MICROUSD:.6f}".split(".")
    return f"{whole},{fraction.rstrip('0').ljust(2, '0')} USD"


def _estimate_sum(records: Sequence[UsageRecord]) -> int | None:
    costs = [record.cost_microusd for record in records if record.cost_microusd is not None]
    return sum(costs) if costs else None


def usage_overview(records: Sequence[UsageRecord]) -> dict[str, str | int] | None:
    if not records:
        return None
    first = min(record.recorded_at for record in records).astimezone(_PRAGUE)
    latest = max(records, key=lambda record: (record.recorded_at, record.identity))
    last_time = latest.recorded_at.astimezone(_PRAGUE)
    daily = [record for record in records if record.recorded_at.astimezone(_PRAGUE).date() == last_time.date()]
    return {
        "since": f"{_format_day(first.date())} v {first:%H:%M}",
        "day": _format_day(last_time.date()),
        "last_at": f"{_format_day(last_time.date())} v {last_time:%H:%M}",
        "total": _format_cost(_estimate_sum(records)),
        "day_total": _format_cost(_estimate_sum(daily)),
        "last": _format_cost(latest.cost_microusd),
        "unmeasured": sum(record.requests - record.measured_requests for record in records),
    }


@dataclass
class Usage:
    model: str
    requests: int = 0
    measured_requests: int = 0
    input_tokens: int = 0
    cached_input_tokens: int = 0
    output_tokens: int = 0

    def record(self, input_tokens: int | None, cached_tokens: int | None, output_tokens: int) -> None:
        if input_tokens is None:
            return
        self.measured_requests += 1
        self.input_tokens += input_tokens
        self.cached_input_tokens += min(cached_tokens or 0, input_tokens)
        self.output_tokens += output_tokens

    def estimated_usd(self) -> Decimal | None:
        if self.requests and not self.measured_requests:
            return None
        input_rate, cached_rate, output_rate = _RATES[self.model]
        return (
            (self.input_tokens - self.cached_input_tokens) * input_rate
            + self.cached_input_tokens * cached_rate
            + self.output_tokens * output_rate
        ) / _MICROUSD

    def for_run(self, run_id: int, attempt: int, at: datetime) -> UsageRecord:
        estimate = self.estimated_usd()
        return UsageRecord(
            run_id=run_id, attempt=attempt, recorded_at=at, model=self.model,
            requests=self.requests, measured_requests=self.measured_requests,
            cost_microusd=None if estimate is None else round(estimate * _MICROUSD),
        )

    def report(self, summary_path: str | None) -> None:
        estimate = self.estimated_usd()
        amount = f"{estimate:.6f}" if estimate is not None else "nedostupný"
        print(
            f"LLM {self.model} | volání {self.requests} | s údaji {self.measured_requests} "
            f"| vstup {self.input_tokens} | cache {self.cached_input_tokens} "
            f"| výstup {self.output_tokens} | odhad USD {amount}"
        )
        if summary_path:
            try:
                with Path(summary_path).open("a", encoding="utf-8") as summary:
                    summary.write(
                        "\n## Spotřeba LLM\n\n"
                        "| Model | Volání | Vstupní tokeny | Z cache | Výstupní tokeny | Odhad USD |\n"
                        "| --- | ---: | ---: | ---: | ---: | ---: |\n"
                        f"| `{self.model}` | {self.requests} | {self.input_tokens} "
                        f"| {self.cached_input_tokens} | {self.output_tokens} | {amount} |\n\n"
                        f"Volání bez tokenových údajů **{self.requests - self.measured_requests}**. "
                        "Odhad za vykázané tokeny vychází ze standardního placeného ceníku. "
                        "Účtovaná částka závisí na tarifu a kvótách poskytovatele.\n"
                    )
            except OSError:
                print("Souhrn spotřeby se nepodařilo připojit k přehledu GitHub Actions.")
