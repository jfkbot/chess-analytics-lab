"""Record OpenTelemetry-shaped agent and evaluation spans as JSONL.

Use the OpenTelemetry GenAI attributes `gen_ai.system`, `gen_ai.request.model`,
`gen_ai.usage.input_tokens`, and `gen_ai.usage.output_tokens` where applicable.
Project attributes are `case.id` (a string), `model.label`, `tool.name`,
`tool.args`, `tool.error`, `evidence_id`, `duckdb.duration_ms`, and `cost_usd`.
Keep attribute values free of secrets. The validator screens attribute keys.
"""

import hashlib
import json
import math
import re
import secrets
import time
from collections.abc import Callable, Iterable, Iterator
from contextlib import contextmanager
from dataclasses import dataclass, fields
from itertools import count
from pathlib import Path
from typing import Protocol

SCHEMA_VERSION = "trace.v1"
ALLOWED_KINDS = frozenset({"agent", "llm", "tool", "eval"})
ALLOWED_STATUSES = frozenset({"ok", "error"})
_SECRET_KEY = re.compile(
    r"(?:^|_)(?:api_key|apikey|authorization|auth|token|access_token|secret|"
    r"password|credential|cookie|bearer)(?:_|$)"
)


@dataclass
class Span:
    schema_version: str
    trace_id: str
    span_id: str
    parent_span_id: str | None
    name: str
    kind: str
    start_ms: int | float
    end_ms: int | float
    status: str
    attributes: dict[str, object]

    def to_record(self) -> dict:
        return {field.name: getattr(self, field.name) for field in fields(self)}

    @classmethod
    def from_record(cls, record: dict) -> "Span":
        if not isinstance(record, dict) or record.keys() != {field.name for field in fields(cls)}:
            raise ValueError("expected a span object with exactly the trace.v1 fields")
        span = cls(**record)
        validate_span(span)
        return span


def _validate_attribute(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("attribute keys must be strings")
            if _SECRET_KEY.search(key.casefold().replace("-", "_").replace(".", "_")):
                raise ValueError(f"secret-looking attribute key {key!r}")
            _validate_attribute(item)
    elif isinstance(value, list):
        for item in value:
            _validate_attribute(item)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("attribute floats must be finite")
    elif value is not None and not isinstance(value, (str, int, float, bool)):
        raise ValueError(f"unsupported JSON attribute type {type(value).__name__}")


def validate_span(span: Span | dict) -> None:
    if isinstance(span, dict):
        Span.from_record(span)
        return
    if span.schema_version != SCHEMA_VERSION:
        raise ValueError(f"schema_version must be {SCHEMA_VERSION!r}")
    if not isinstance(span.kind, str) or span.kind not in ALLOWED_KINDS:
        raise ValueError("kind must be agent, llm, tool, or eval")
    if not isinstance(span.status, str) or span.status not in ALLOWED_STATUSES:
        raise ValueError("status must be ok or error")
    for field in ("trace_id", "span_id", "name", "parent_span_id"):
        value = getattr(span, field)
        if field == "parent_span_id" and value is None:
            continue
        if not isinstance(value, str) or not value:
            raise ValueError(f"{field} must be a non-empty string")
    if span.parent_span_id == span.span_id:
        raise ValueError("parent_span_id must differ from span_id")
    for field, value in (("start_ms", span.start_ms), ("end_ms", span.end_ms)):
        if isinstance(value, bool) or not isinstance(value, (int, float)):
            raise ValueError(f"{field} must be a real number")
        if value < 0 or (isinstance(value, float) and not math.isfinite(value)):
            raise ValueError(f"{field} must be finite and non-negative")
    if span.end_ms < span.start_ms:
        raise ValueError("end_ms must be at least start_ms")
    if not isinstance(span.attributes, dict):
        raise ValueError("attributes must be a dict")
    try:
        _validate_attribute(span.attributes)
    except RecursionError as exc:
        raise ValueError("attributes contain a cycle or are nested too deeply") from exc


class IdGenerator(Protocol):
    def trace_id(self) -> str: ...
    def span_id(self) -> str: ...


class RandomIdGenerator:
    def trace_id(self) -> str:
        return secrets.token_hex(16)

    def span_id(self) -> str:
        return secrets.token_hex(8)


class DeterministicIdGenerator:
    def __init__(self, seed: str) -> None:
        self._seed = seed
        self._counter = count()

    def _next_id(self, size: int) -> str:
        return hashlib.sha256(f"{self._seed}:{next(self._counter)}".encode()).hexdigest()[:size]

    def trace_id(self) -> str:
        return self._next_id(32)

    def span_id(self) -> str:
        return self._next_id(16)


class TraceWriter:
    """Collect spans in the order they finish or are appended."""

    def __init__(
        self,
        id_generator: IdGenerator | None = None,
        *,
        trace_id: str | None = None,
        clock: Callable[[], int | float] | None = None,
    ) -> None:
        self._ids = RandomIdGenerator() if id_generator is None else id_generator
        self.trace_id = self._ids.trace_id() if trace_id is None else trace_id
        self._clock = (lambda: time.monotonic_ns() / 1_000_000) if clock is None else clock
        self._spans: list[Span] = []

    @property
    def spans(self) -> list[Span]:
        return self._spans.copy()

    def append(self, span: Span) -> None:
        validate_span(span)
        if span.trace_id != self.trace_id:
            raise ValueError("span trace_id must match the writer trace_id")
        self._spans.append(span)

    @contextmanager
    def span(
        self,
        name: str,
        kind: str,
        *,
        parent: Span | str | None = None,
        attributes: dict[str, object] | None = None,
    ) -> Iterator[Span]:
        start = self._clock()
        span_id = self._ids.span_id()
        parent_id = parent.span_id if isinstance(parent, Span) else parent
        attrs = {} if attributes is None else attributes.copy()
        span = Span(
            SCHEMA_VERSION, self.trace_id, span_id, parent_id, name, kind, start, start, "ok", attrs
        )
        validate_span(span)
        try:
            yield span
        except BaseException as exc:
            try:
                span.status = "error"
                span.attributes["exception.type"] = type(exc).__name__
                span.end_ms = self._clock()
                self.append(span)
            except Exception as recording_error:
                exc.add_note(f"Could not record trace span: {recording_error}")
            raise
        span.end_ms = self._clock()
        self.append(span)


def write_trace_jsonl(path: str | Path, spans: Iterable[Span]) -> None:
    """Write a canonical record per line. An empty trace produces an empty file."""
    lines = []
    for span in spans:
        validate_span(span)
        lines.append(
            json.dumps(span.to_record(), sort_keys=True, separators=(",", ":"), allow_nan=False)
            + "\n"
        )
    Path(path).write_text("".join(lines), encoding="utf-8", newline="\n")


def read_trace_jsonl(path: str | Path) -> list[Span]:
    spans = []
    with Path(path).open("rb") as stream:
        for number, line in enumerate(stream, start=1):
            try:
                spans.append(Span.from_record(json.loads(line.decode("utf-8"))))
            except (ValueError, RecursionError) as exc:
                raise ValueError(f"line {number}: {exc}") from exc
    return spans


def _totals(spans: list[Span]) -> dict[str, int | float]:
    def sum_attribute(key: str) -> int | float:
        values = (span.attributes.get(key) for span in spans)
        return sum(
            value
            for value in values
            if isinstance(value, (int, float)) and not isinstance(value, bool)
        )

    return {
        "span_count": len(spans),
        "total_ms": max((span.end_ms for span in spans), default=0)
        - min((span.start_ms for span in spans), default=0),
        "input_tokens": sum_attribute("gen_ai.usage.input_tokens"),
        "output_tokens": sum_attribute("gen_ai.usage.output_tokens"),
        "cost_usd": sum_attribute("cost_usd"),
        "tool_calls": sum(span.kind == "tool" for span in spans),
        "error_count": sum(span.status == "error" for span in spans),
    }


def summarize_trace(spans: Iterable[Span]) -> dict:
    """Return overall totals and sorted cases, using __trace__ for spans without a string case ID.

    Elapsed time runs from the earliest start to the latest end in each group.
    Only numeric token and cost attributes contribute to sums.
    """
    records = list(spans)
    cases: dict[str, list[Span]] = {}
    for span in records:
        case_id = span.attributes.get("case.id")
        cases.setdefault(case_id if isinstance(case_id, str) else "__trace__", []).append(span)
    return {
        "overall": _totals(records),
        "cases": {key: _totals(cases[key]) for key in sorted(cases)},
    }
