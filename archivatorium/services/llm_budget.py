"""Document and request budgets for structured metadata and tagging."""

from __future__ import annotations

import importlib
import logging
from bisect import bisect_left
from collections.abc import Callable
from dataclasses import dataclass
from functools import partial
from pathlib import Path
from threading import Lock
from typing import Any
from unicodedata import normalize

from archivatorium.services.provenance import digest

logger = logging.getLogger(__name__)
DOCUMENT_TOKEN_LIMIT = 32_000
TokenCounter = Callable[[str], int]


class SizingError(RuntimeError):
    """A terminal context failure with a message safe to log."""


@dataclass(frozen=True, slots=True)
class ContextLimits:
    total: int
    completion: int
    tokenizer_family: str | None = None
    framing: int = 0


def positive_int(value: object) -> int | None:
    return value if type(value) is int and value > 0 else None


def context_rejected(exc: Exception) -> bool:
    """Recognize explicit capacity errors without exposing response bodies."""
    if getattr(exc, "status_code", None) not in (400, 413, 422):
        return False
    if getattr(exc, "code", None) == "context_length_exceeded":
        return True
    message = str(getattr(exc, "error", None) or getattr(exc, "message", "")).lower()
    return any(
        phrase in message
        for phrase in (
            "context length",
            "context window",
            "context size",
            "input length exceeds",
            "prompt is too long",
        )
    )


class _LocalTokenizer:
    def __init__(self, tokenizer: Any, source_digest: str) -> None:
        self._tokenizer = tokenizer
        self.source_digest = source_digest

    def __call__(self, text: str) -> int:
        return len(self._tokenizer.encode(text, add_special_tokens=False).ids)

    def extent_hint(self, text: str, tokens: int, *, tail: bool) -> int:
        offsets: list[tuple[int, int]] = self._tokenizer.encode(
            text, add_special_tokens=False
        ).offsets
        if len(offsets) <= tokens:
            return len(text)
        if tail:
            return len(text) - offsets[-tokens][0]
        return offsets[tokens][0]


def load_tokenizer(path: Path) -> _LocalTokenizer:
    try:
        module = importlib.import_module("tokenizers")
    except ImportError:
        raise SizingError("--llm-tokenizer-file requires the model-tokenizer extra") from None
    try:
        raw = path.read_bytes()
        tokenizer = module.Tokenizer.from_str(raw.decode("utf-8"))
        tokenizer.no_truncation()
        tokenizer.no_padding()
    except Exception:  # noqa: BLE001 - malformed tokenizer errors can include the file contents
        raise SizingError("Could not load a valid tokenizer from --llm-tokenizer-file") from None

    return _LocalTokenizer(tokenizer, digest(raw))


def _gemma_bytes(text: str) -> int:
    return len(text.encode("utf-8")) + 2 * text.count(" ")


def _qwen_bytes(text: str) -> int:
    return max(len(text.encode("utf-8")), len(normalize("NFC", text).encode("utf-8")))


def conservative_counter(family: str | None) -> TokenCounter:
    # Each BPE token consumes at least one byte of normalized input.
    if family == "gemma4":
        return _gemma_bytes
    if family == "qwen3.8":
        return _qwen_bytes
    raise SizingError(
        "No verified tokenizer for this model; supply a matching --llm-tokenizer-file"
    )


@dataclass(frozen=True, slots=True)
class PassBudget:
    kind: str
    limits: ContextLimits
    count: TokenCounter
    allowance: int
    request_cost: Callable[[str], int] | None = None

    def allows(self, source: str) -> bool:
        return self.count(source) <= self.allowance and (
            self.request_cost is None or self.request_cost(source) <= self.input_limit
        )

    @property
    def input_limit(self) -> int:
        return self.limits.total - self.limits.completion - self.limits.framing

    def validate_request(self, *parts: str) -> None:
        if sum(map(self.count, parts)) > self.input_limit:
            raise SizingError(f"{self.kind} request exceeds the verified model context")

    def extent(self, text: str, start: int = 0, *, tail: bool = False) -> int:
        """Find a fitting extent without tokenizing the entire remaining tail each time."""
        available = len(text) - start
        if not available:
            return 0

        def candidate(length: int) -> str:
            return text[len(text) - length :] if tail else text[start : start + length]

        def fits(length: int) -> bool:
            return self.allows(candidate(length))

        upper = min(available, self.allowance)
        lower = 0
        while fits(upper):
            if upper == available:
                return upper
            lower = upper
            upper = min(available, upper * 2)
        if isinstance(self.count, _LocalTokenizer):
            hint = self.count.extent_hint(candidate(upper), self.allowance, tail=tail)
            if lower < hint < upper and fits(hint):
                lower = hint
        extent = bisect_left(range(lower + 1, upper), True, key=lambda n: not fits(n)) + lower
        if not extent:
            raise SizingError(f"{self.kind} budget cannot fit one source character")
        return extent

    def excerpt(self, text: str, *, tail: bool = False) -> str:
        extent = self.extent(text, tail=tail)
        return text[len(text) - extent :] if tail else text[:extent]


class BudgetPolicy:
    def __init__(
        self, discover: Callable[[], ContextLimits], *, counter: TokenCounter | None = None
    ) -> None:
        self._discover = discover
        self._counter = counter
        self._resolved: tuple[ContextLimits, TokenCounter] | str | None = None
        self._lock = Lock()

    def _resolve(self) -> tuple[ContextLimits, TokenCounter]:
        with self._lock:
            if self._resolved is None:
                try:
                    limits = self._discover()
                    count = self._counter or conservative_counter(limits.tokenizer_family)
                    if self._counter is None:
                        logger.info("Using conservative document token accounting")
                    self._resolved = limits, count
                except SizingError as exc:
                    self._resolved = str(exc)
            if isinstance(self._resolved, str):
                raise SizingError(self._resolved)
            return self._resolved

    def for_pass(
        self,
        kind: str,
        overhead: int | Callable[[TokenCounter], int],
        *,
        request_cost: Callable[[TokenCounter, str], int] | None = None,
    ) -> PassBudget:
        limits, count = self._resolve()
        fixed = overhead(count) if callable(overhead) else overhead
        remaining = limits.total - limits.completion - limits.framing - fixed
        if remaining <= 0:
            raise SizingError(
                f"{kind} has no room for source text in the {limits.total}-token context "
                f"after {fixed + limits.framing} overhead and {limits.completion} completion tokens"
            )
        allowance = min(DOCUMENT_TOKEN_LIMIT, remaining)
        if allowance < DOCUMENT_TOKEN_LIMIT:
            logger.info("%s source allowance reduced to %d by model context", kind, allowance)
        cost = partial(request_cost, count) if request_cost is not None else None
        return PassBudget(kind, limits, count, allowance, cost)
