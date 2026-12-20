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
from copy import deepcopy
from dataclasses import dataclass, field, fields
from itertools import count
from pathlib import Path
from typing import Any, Protocol

SCHEMA_VERSION = "trace.v1"
ALLOWED_KINDS = frozenset({"agent", "llm", "tool", "eval"})
ALLOWED_STATUSES = frozenset({"ok", "error"})
_SECRET_KEY = re.compile(
    r"(?:^|_)(?:api_key|apikey|authorization|auth|token|access_token|secret|"
    r"password|credentials?|cookie|bearer|private|passwd|pwd)(?:_|$)"
)
_CAMEL_BOUNDARY = re.compile(r"(?<=[a-z0-9])(?=[A-Z])|(?<=[A-Z])(?=[A-Z][a-z])")
_KEY_SEPARATORS = re.compile(r"[-_./\s]+")
_ALLOWED_TOKEN_KEYS = frozenset({"gen_ai.usage.input_tokens", "gen_ai.usage.output_tokens"})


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
    events: list[dict[str, Any]] = field(default_factory=list)

    def __post_init__(self) -> None:
        self.attributes = deepcopy(self.attributes)
        self.events = deepcopy(self.events)

    def to_record(self) -> dict[str, Any]:
        return deepcopy({item.name: getattr(self, item.name) for item in fields(self)})

    @classmethod
    def from_record(cls, record: object) -> "Span":
        span = cls._from_record(record)
        validate_span(span)
        return span

    @classmethod
    def _from_record(cls, record: object) -> "Span":
        expected = {item.name for item in fields(cls)}
        if not isinstance(record, dict) or record.keys() not in (expected, expected - {"events"}):
            raise ValueError("expected a span object with exactly the trace.v1 fields")
        return cls(**record)


def _validate_attribute(value: object) -> None:
    if isinstance(value, dict):
        for key, item in value.items():
            if not isinstance(key, str):
                raise ValueError("attribute keys must be strings")
            if key not in _ALLOWED_TOKEN_KEYS:
                normalized = _KEY_SEPARATORS.sub("_", _CAMEL_BOUNDARY.sub("_", key).casefold())
                if _SECRET_KEY.search(normalized):
                    raise ValueError(f"secret-looking attribute key {key!r}")
            _validate_attribute(item)
    elif isinstance(value, list):
        for item in value:
            _validate_attribute(item)
    elif isinstance(value, float) and not math.isfinite(value):
        raise ValueError("attribute floats must be finite")
    elif value is not None and not isinstance(value, (str, int, float, bool)):
        raise ValueError(f"unsupported JSON attribute type {type(value).__name__}")


def _validate_attributes(attributes: object) -> None:
    if not isinstance(attributes, dict):
        raise ValueError("attributes must be a dict")
    try:
        _validate_attribute(attributes)
    except RecursionError as exc:
        raise ValueError("attributes contain a cycle or are nested too deeply") from exc


def _validate_timestamp(value: object, name: str) -> None:
    if isinstance(value, bool) or not isinstance(value, (int, float)):
        raise ValueError(f"{name} must be a real number")
    if value < 0 or (isinstance(value, float) and not math.isfinite(value)):
        raise ValueError(f"{name} must be finite and non-negative")


def _validate_events(events: object) -> None:
    if not isinstance(events, list):
        raise ValueError("events must be a list")
    for event in events:
        if not isinstance(event, dict) or any(not isinstance(key, str) for key in event):
            raise ValueError("each event must be a dict with string keys")
        name = event.get("name")
        if not isinstance(name, str) or not name:
            raise ValueError("event name must be a non-empty string")
        _validate_timestamp(event.get("timestamp_ms"), "event timestamp_ms")
        if "attributes" in event:
            _validate_attributes(event["attributes"])
        try:
            json.dumps(event, allow_nan=False, sort_keys=True)
        except (TypeError, ValueError, RecursionError) as exc:
            raise ValueError("event must be JSON-serializable") from exc


def _validate_id(value: object, name: str, size: int) -> None:
    if not isinstance(value, str) or not re.fullmatch(rf"[0-9a-f]{{{size}}}", value):
        raise ValueError(f"{name} must be a {size}-character lowercase hex string")
    if value == "0" * size:
        raise ValueError(f"{name} cannot be all zeros")


def validate_span(span: Span | dict[str, Any]) -> None:
    if isinstance(span, dict):
        Span.from_record(span)
        return
    if span.schema_version != SCHEMA_VERSION:
        raise ValueError(f"schema_version must be {SCHEMA_VERSION!r}")
    if not isinstance(span.kind, str) or span.kind not in ALLOWED_KINDS:
        raise ValueError("kind must be agent, llm, tool, or eval")
    if not isinstance(span.status, str) or span.status not in ALLOWED_STATUSES:
        raise ValueError("status must be ok or error")
    _validate_id(span.trace_id, "trace_id", 32)
    _validate_id(span.span_id, "span_id", 16)
    if span.parent_span_id is not None:
        _validate_id(span.parent_span_id, "parent_span_id", 16)
    if span.parent_span_id == span.span_id:
        raise ValueError("parent_span_id must differ from span_id")
    if not isinstance(span.name, str) or not span.name:
        raise ValueError("name must be a non-empty string")
    _validate_timestamp(span.start_ms, "start_ms")
    _validate_timestamp(span.end_ms, "end_ms")
    if span.end_ms < span.start_ms:
        raise ValueError("end_ms must be at least start_ms")
    _validate_attributes(span.attributes)
    _validate_events(span.events)


def validate_trace(spans: Iterable[Span]) -> None:
    """Validate spans and their parent links in any order."""
    trace_id = None
    parents: dict[str, str | None] = {}
    for number, span in enumerate(spans, start=1):
        try:
            validate_span(span)
        except ValueError as exc:
            raise ValueError(f"line {number}: {exc}") from exc
        if trace_id is None:
            trace_id = span.trace_id
        elif span.trace_id != trace_id:
            raise ValueError("all spans must have the same trace_id")
        if span.span_id in parents:
            raise ValueError(f"duplicate span_id {span.span_id!r}")
        parents[span.span_id] = span.parent_span_id

    resolved: set[str] = set()
    for span_id in parents:
        path: set[str] = set()
        current: str | None = span_id
        while current is not None and current not in resolved:
            if current in path:
                raise ValueError(f"parent cycle involving span_id {current!r}")
            if current not in parents:
                raise ValueError(f"dangling parent_span_id {current!r}")
            path.add(current)
            current = parents[current]
        resolved.update(path)


class IdGenerator(Protocol):
    def trace_id(self) -> str: ...
    def span_id(self) -> str: ...


class RandomIdGenerator:
    def trace_id(self) -> str:
        return f"{secrets.randbelow(2**128 - 1) + 1:032x}"

    def span_id(self) -> str:
        return f"{secrets.randbelow(2**64 - 1) + 1:016x}"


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


def _deterministic_id(seed: str, size: int) -> str:
    value = hashlib.sha256(seed.encode()).hexdigest()[:size]
    return value if value.strip("0") else "1".zfill(size)


def deterministic_trace_id(seed: str) -> str:
    return _deterministic_id(seed, 32)


def deterministic_span_id(seed: str) -> str:
    return _deterministic_id(seed, 16)


class _InheritParent:
    pass


_INHERIT_PARENT = _InheritParent()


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
        self._active: list[Span] = []

    @property
    def spans(self) -> list[Span]:
        return deepcopy(self._spans)

    def validate(self) -> None:
        validate_trace(self._spans)

    def append(self, span: Span) -> None:
        validate_span(span)
        if span.trace_id != self.trace_id:
            raise ValueError("span trace_id must match the writer trace_id")
        self._spans.append(deepcopy(span))

    @contextmanager
    def span(
        self,
        name: str,
        kind: str,
        *,
        parent: Span | str | _InheritParent | None = _INHERIT_PARENT,
        attributes: dict[str, object] | None = None,
    ) -> Iterator[Span]:
        start = self._clock()
        span_id = self._ids.span_id()
        if isinstance(parent, _InheritParent):
            parent = self._active[-1] if self._active else None
        parent_id = parent.span_id if isinstance(parent, Span) else parent
        attrs = {} if attributes is None else attributes
        span = Span(
            SCHEMA_VERSION, self.trace_id, span_id, parent_id, name, kind, start, start, "ok", attrs
        )
        validate_span(span)
        self._active.append(span)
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
        else:
            span.end_ms = self._clock()
            self.append(span)
        finally:
            self._active.pop()


def write_trace_jsonl(path: str | Path, spans: Iterable[Span]) -> None:
    """Write a canonical record per line. An empty trace produces an empty file."""
    records = list(spans)
    validate_trace(records)
    lines = [
        json.dumps(span.to_record(), sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        for span in records
    ]
    Path(path).write_text("".join(lines), encoding="utf-8", newline="\n")


def read_trace_jsonl(path: str | Path) -> list[Span]:
    spans = []
    with Path(path).open("rb") as stream:
        for number, line in enumerate(stream, start=1):
            try:
                spans.append(Span._from_record(json.loads(line.decode("utf-8"))))
            except (ValueError, RecursionError) as exc:
                raise ValueError(f"line {number}: {exc}") from exc
    validate_trace(spans)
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
    """Return overall totals and sorted cases, using __trace__ for spans without a nonblank case ID.

    Elapsed time runs from the earliest start to the latest end in each group.
    Only numeric token and cost attributes contribute to sums.
    """
    records = list(spans)
    cases: dict[str, list[Span]] = {}
    for span in records:
        case_id = span.attributes.get("case.id")
        case_key = case_id if isinstance(case_id, str) and case_id.strip() else "__trace__"
        cases.setdefault(case_key, []).append(span)
    return {
        "overall": _totals(records),
        "cases": {key: _totals(cases[key]) for key in sorted(cases)},
    }
