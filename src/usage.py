"""Měření tokenů a odhad nákladů jednotlivého běhu."""

from dataclasses import dataclass
from decimal import Decimal
from pathlib import Path

GEMINI_MODEL = "gemini-3-flash-preview"
OPENAI_MODEL = "gpt-4o-mini"
MODELS = {"gemini": GEMINI_MODEL, "openai": OPENAI_MODEL}

# Standardní sazby textového API v USD za milion tokenů (vstup, cache, výstup).
_RATES = {
    GEMINI_MODEL: (Decimal("0.50"), Decimal("0.05"), Decimal("3.00")),
    OPENAI_MODEL: (Decimal("0.15"), Decimal("0.075"), Decimal("0.60")),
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
        ) / 1_000_000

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
