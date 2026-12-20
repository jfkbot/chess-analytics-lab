import json
import re
from collections import Counter
from dataclasses import replace
from pathlib import Path

import pytest

from chess_analytics.trace import (
    SCHEMA_VERSION,
    DeterministicIdGenerator,
    RandomIdGenerator,
    Span,
    TraceWriter,
    deterministic_span_id,
    deterministic_trace_id,
    read_trace_jsonl,
    summarize_trace,
    validate_span,
    validate_trace,
    write_trace_jsonl,
)

TRACES = Path(__file__).parent / "fixtures" / "traces"
SAMPLE = Span(SCHEMA_VERSION, "0a" * 16, "0b" * 8, None, "request", "llm", 0, 12.5, "ok", {})
NEXT_SPAN_ID = "0c" * 8
CASE_IDS = ("coach-case-1", "coach-case-2")


def test_valid_span_and_record():
    span = replace(
        SAMPLE,
        attributes={
            "gen_ai.usage.input_tokens": 40,
            "gen_ai.usage.output_tokens": 12,
            "tool.args": {"filters": ["Caro-Kann", 1, 0.5, True, None]},
        },
    )
    validate_span(span)
    validate_span(span.to_record())
    assert Span.from_record(span.to_record()) == span


@pytest.mark.parametrize(
    ("field", "value"),
    [
        ("schema_version", "trace.v2"),
        ("kind", "step"),
        ("kind", []),
        ("status", "failed"),
        ("status", {}),
        ("trace_id", ""),
        ("trace_id", 1),
        ("trace_id", "g" * 32),
        ("trace_id", "A" * 32),
        ("trace_id", "a" * 31),
        ("trace_id", "0" * 32),
        ("span_id", ""),
        ("span_id", 1),
        ("span_id", "g" * 16),
        ("span_id", "B" * 16),
        ("span_id", "b" * 17),
        ("span_id", "0" * 16),
        ("name", ""),
        ("parent_span_id", ""),
        ("parent_span_id", 1),
        ("parent_span_id", "g" * 16),
        ("parent_span_id", "C" * 16),
        ("parent_span_id", "c" * 15),
        ("parent_span_id", "0" * 16),
        ("parent_span_id", SAMPLE.span_id),
        ("start_ms", True),
        ("start_ms", -1),
        ("start_ms", float("nan")),
        ("end_ms", "12"),
        ("end_ms", float("inf")),
        ("end_ms", -0.5),
        ("end_ms", 0),
        ("attributes", []),
    ],
)
def test_invalid_span_fields(field, value):
    span = replace(SAMPLE, **{field: value})
    if field == "end_ms" and value == 0:
        span = replace(span, start_ms=1)
    with pytest.raises(ValueError, match=field):
        validate_span(span)


def test_record_requires_exact_span_fields():
    record = SAMPLE.to_record()
    with pytest.raises(ValueError, match="fields"):
        Span.from_record(record | {"extra": None})
    del record["parent_span_id"]
    with pytest.raises(ValueError, match="fields"):
        validate_span(record)


def test_record_without_events_uses_empty_list():
    record = SAMPLE.to_record()
    del record["events"]
    assert Span.from_record(record) == SAMPLE
    with pytest.raises(ValueError, match="fields"):
        Span.from_record(record | {"extra": None})


@pytest.mark.parametrize(
    "key",
    [
        "api_key",
        "Authorization",
        "access-token",
        "http.api-key.name",
        "private_key",
        "private-key",
        "private_note",
        "secretAccessKey",
        "AWSSecretKey",
        "HTTPApiKey",
        "request/credential",
        "request credentials",
        "credentials",
        "passwd",
        "pwd",
    ],
)
def test_secret_keys_at_any_depth(key):
    for attributes in ({key: None}, {"tool.args": [{key: None}]}):
        with pytest.raises(ValueError, match="secret-looking"):
            validate_span(replace(SAMPLE, attributes=attributes))


@pytest.mark.parametrize("value", [{1: "bad"}, (1, 2), object(), [float("nan"), float("inf")]])
def test_attributes_require_json_values(value):
    with pytest.raises(ValueError, match="attribute"):
        validate_span(replace(SAMPLE, attributes={"tool.args": value}))


@pytest.mark.parametrize(
    ("events", "match"),
    [
        (None, "events must be a list"),
        (["event"], "event must be a dict"),
        ([{"name": "step", "timestamp_ms": 0, 1: "value"}], "string keys"),
        ([{"timestamp_ms": 0}], "event name"),
        ([{"name": "", "timestamp_ms": 0}], "event name"),
        ([{"name": 1, "timestamp_ms": 0}], "event name"),
        ([{"name": "step"}], "event timestamp_ms"),
        *[
            ([{"name": "step", "timestamp_ms": value}], "event timestamp_ms")
            for value in (True, "0", -1, float("inf"), float("nan"))
        ],
        ([{"name": "step", "timestamp_ms": 0, "attributes": []}], "attributes must be a dict"),
        ([{"name": "step", "timestamp_ms": 0, "attributes": {1: True}}], "attribute keys"),
        (
            [{"name": "step", "timestamp_ms": 0, "attributes": {"nested": {"apiKey": True}}}],
            "secret-looking",
        ),
        ([{"name": "step", "timestamp_ms": 0, "extra": {1, 2}}], "JSON-serializable"),
    ],
)
def test_invalid_events(events, match):
    with pytest.raises(ValueError, match=match):
        validate_span(replace(SAMPLE, events=events))


def test_round_trip_preserves_order_and_bytes(tmp_path):
    events = [
        {"name": "step", "timestamp_ms": 0},
        {
            "name": "result",
            "timestamp_ms": 7.5,
            "attributes": {"gen_ai.usage.output_tokens": 3},
            "details": {"values": [1, 2]},
        },
    ]
    spans = [
        SAMPLE,
        replace(SAMPLE, span_id=NEXT_SPAN_ID, attributes={"case.id": "case"}, events=events),
    ]
    path = tmp_path / "first.jsonl"
    rewritten = tmp_path / "second.jsonl"
    write_trace_jsonl(path, iter(spans))
    assert read_trace_jsonl(path) == spans
    write_trace_jsonl(rewritten, read_trace_jsonl(path))
    expected = "".join(
        json.dumps(span.to_record(), sort_keys=True, separators=(",", ":"), allow_nan=False) + "\n"
        for span in spans
    )
    assert rewritten.read_bytes() == path.read_bytes() == expected.encode("utf-8")
    read_trace_jsonl(path)[1].events[1]["details"]["values"].clear()
    assert read_trace_jsonl(path)[1].events == events


def test_invalid_span_does_not_overwrite_existing_trace(tmp_path):
    path = tmp_path / "trace.jsonl"
    write_trace_jsonl(path, [SAMPLE])
    original = path.read_bytes()
    with pytest.raises(ValueError, match="status"):
        write_trace_jsonl(path, [SAMPLE, replace(SAMPLE, status="invalid")])
    assert path.read_bytes() == original


@pytest.mark.parametrize(
    ("spans", "match"),
    [
        ([replace(SAMPLE, parent_span_id=NEXT_SPAN_ID)], "dangling parent_span_id"),
        ([SAMPLE, SAMPLE], "duplicate span_id"),
        (
            [
                replace(SAMPLE, parent_span_id=NEXT_SPAN_ID),
                replace(SAMPLE, span_id=NEXT_SPAN_ID, parent_span_id=SAMPLE.span_id),
            ],
            "parent cycle",
        ),
        ([SAMPLE, replace(SAMPLE, trace_id="0d" * 16, span_id=NEXT_SPAN_ID)], "same trace_id"),
    ],
)
def test_trace_integrity_rejected_by_validation_and_io(tmp_path, spans, match):
    with pytest.raises(ValueError, match=match):
        validate_trace(iter(spans))
    path = tmp_path / "trace.jsonl"
    write_trace_jsonl(path, [SAMPLE])
    original = path.read_bytes()
    with pytest.raises(ValueError, match=match):
        write_trace_jsonl(path, iter(spans))
    assert path.read_bytes() == original
    path.write_text(
        "".join(json.dumps(span.to_record()) + "\n" for span in spans), encoding="utf-8"
    )
    with pytest.raises(ValueError, match=match):
        read_trace_jsonl(path)


def test_trace_validation_accepts_empty_and_deep_traces(tmp_path):
    path = tmp_path / "empty.jsonl"
    write_trace_jsonl(path, [])
    assert path.read_bytes() == b""
    assert read_trace_jsonl(path) == []
    spans = [
        replace(SAMPLE, span_id=f"{index:016x}", parent_span_id=f"{index - 1:016x}")
        for index in range(2, 1_501)
    ]
    root = replace(SAMPLE, span_id=f"{1:016x}", end_ms=0)
    validate_trace([*reversed(spans), root])
    with pytest.raises(ValueError, match="parent cycle"):
        validate_trace([*reversed(spans), replace(root, parent_span_id=spans[-1].span_id)])


@pytest.mark.parametrize("bad_line", [b"{\n", b"\n", b"{}\n", b"[]\n", b"\xff\n"])
def test_read_reports_invalid_line(tmp_path, bad_line):
    path = tmp_path / "trace.jsonl"
    write_trace_jsonl(path, [SAMPLE])
    path.write_bytes(path.read_bytes() + bad_line)
    with pytest.raises(ValueError, match=r"^line 2:"):
        read_trace_jsonl(path)


def test_read_reports_invalid_span_line(tmp_path):
    path = tmp_path / "trace.jsonl"
    write_trace_jsonl(path, [SAMPLE])
    invalid = SAMPLE.to_record() | {"status": "invalid"}
    path.write_text(path.read_text(encoding="utf-8") + json.dumps(invalid) + "\n", encoding="utf-8")
    with pytest.raises(ValueError, match=r"^line 2: status"):
        read_trace_jsonl(path)


def test_id_generators():
    def generate(ids):
        trace_id = ids.trace_id()
        first, second = ids.span_id(), ids.span_id()
        assert re.fullmatch(r"[0-9a-f]{32}", trace_id)
        assert re.fullmatch(r"[0-9a-f]{16}", first)
        assert re.fullmatch(r"[0-9a-f]{16}", second)
        assert first != second
        return trace_id, first, second

    assert generate(DeterministicIdGenerator("sample")) == generate(
        DeterministicIdGenerator("sample")
    )
    assert generate(DeterministicIdGenerator("sample")) != generate(
        DeterministicIdGenerator("other")
    )
    generate(RandomIdGenerator())


def test_writer_records_children_and_reraises_body_error():
    clock = iter((0, 1, 3, 4, 8, 10))
    writer = TraceWriter(DeterministicIdGenerator("writer"), clock=lambda: next(clock))
    error = RuntimeError("test tool failure")
    with writer.span("coach", "agent") as parent:
        with writer.span("turn", "llm") as turn:
            turn.attributes["gen_ai.usage.output_tokens"] = 12
        with (
            pytest.raises(RuntimeError) as raised,
            writer.span("query_metric", "tool", parent=parent.span_id) as tool,
        ):
            raise error
        assert raised.value is error
    assert writer.spans == [turn, tool, parent]
    assert turn.parent_span_id == tool.parent_span_id == parent.span_id
    assert parent.parent_span_id is None
    assert (parent.status, parent.start_ms, parent.end_ms) == ("ok", 0, 10)
    assert (tool.status, tool.start_ms, tool.end_ms) == ("error", 4, 8)
    assert tool.attributes == {"exception.type": "RuntimeError"}
    prebuilt = replace(SAMPLE, trace_id=writer.trace_id)
    writer.append(prebuilt)
    assert writer.spans[-1] == prebuilt
    writer.validate()


def test_writer_uses_active_parent_unless_explicitly_overridden():
    writer = TraceWriter(clock=lambda: 0)
    with writer.span("outer", "agent") as outer:
        with writer.span("child", "llm") as child:
            with writer.span("grandchild", "tool") as grandchild:
                assert grandchild.parent_span_id == child.span_id
            with writer.span("new root", "agent", parent=None) as root:
                assert root.parent_span_id is None
                with writer.span("override by span", "tool", parent=outer) as by_span:
                    assert by_span.parent_span_id == outer.span_id
                with writer.span("override by id", "tool", parent=child.span_id) as by_id:
                    assert by_id.parent_span_id == child.span_id
        with pytest.raises(ValueError, match="dangling parent_span_id"):
            writer.validate()
        assert child.parent_span_id == outer.span_id
    writer.validate()


def test_writer_preserves_body_exception_if_recording_fails():
    writer = TraceWriter(clock=lambda: 0)
    with pytest.raises(RuntimeError, match="body failed"), writer.span("tool", "tool") as span:
        span.attributes["password"] = "placeholder"
        raise RuntimeError("body failed")
    assert writer.spans == []
    with writer.span("next", "agent") as next_span:
        assert next_span.parent_span_id is None


def test_writer_restores_active_parent_after_recording_error():
    writer = TraceWriter(clock=lambda: 0)
    with writer.span("outer", "agent") as outer:
        with pytest.raises(ValueError, match="secret-looking"), writer.span("tool", "tool") as tool:
            tool.attributes["pwd"] = "placeholder"
        with writer.span("next", "tool") as sibling:
            assert sibling.parent_span_id == outer.span_id
    writer.validate()


def test_span_and_writer_copy_nested_attributes_and_events():
    filters = {"families": ["Caro-Kann"]}
    attributes = {"tool.args": {"filters": filters}}
    events = [{"name": "step", "timestamp_ms": 0, "attributes": {"details": [1]}}]
    span = replace(SAMPLE, attributes=attributes, events=events)
    filters["families"].append("French")
    events[0]["attributes"]["details"].append(2)
    assert span.attributes == {"tool.args": {"filters": {"families": ["Caro-Kann"]}}}
    assert span.events[0]["attributes"]["details"] == [1]

    record = span.to_record()
    restored = Span.from_record(record)
    record["attributes"]["tool.args"]["filters"]["families"].clear()
    record["events"][0]["attributes"]["details"].clear()
    assert restored == span
    assert restored.events[0]["attributes"]["details"] == [1]

    writer = TraceWriter(trace_id=span.trace_id)
    writer.append(span)
    span.attributes["tool.args"]["filters"]["families"].clear()
    span.events[0]["attributes"]["details"].clear()
    returned = writer.spans[0]
    assert returned == restored
    returned.attributes["tool.args"]["filters"]["families"].clear()
    returned.events[0]["attributes"]["details"].clear()
    assert writer.spans == [restored]


def test_writer_snapshots_live_span_at_exit():
    writer = TraceWriter(clock=lambda: 0)
    with writer.span("turn", "llm") as span:
        span.events.append({"name": "step", "timestamp_ms": 0})
        span.attributes["tool.args"] = {"limit": 1}
    span.events.clear()
    span.attributes["tool.args"]["limit"] = 2
    [recorded] = writer.spans
    assert recorded.events == [{"name": "step", "timestamp_ms": 0}]
    assert recorded.attributes == {"tool.args": {"limit": 1}}


@pytest.mark.parametrize(
    ("run", "expected"),
    [
        (
            "a",
            [
                (14, 685, 1490, 324, 0.00219, 4, 0),
                (7, 345, 720, 157, 0.00104, 2, 0),
                (7, 325, 770, 167, 0.00115, 2, 0),
            ],
        ),
        (
            "b",
            [
                (15, 799, 1750, 390, 0.00177, 5, 1),
                (6, 310, 540, 178, 0.00060, 2, 0),
                (9, 469, 1210, 212, 0.00117, 3, 1),
            ],
        ),
    ],
)
def test_fixture_summary(run, expected):
    spans = read_trace_jsonl(TRACES / f"coach_sample_{run}.jsonl")
    summary = summarize_trace(reversed(spans))
    assert tuple(summary["cases"]) == CASE_IDS
    assert set(summary) == {"overall", "cases"}
    groups = [summary["overall"], *(summary["cases"][case_id] for case_id in CASE_IDS)]
    for totals, values in zip(groups, expected, strict=True):
        span_count, elapsed, input_tokens, output_tokens, cost, calls, errors = values
        assert totals == {
            "span_count": span_count,
            "total_ms": elapsed,
            "input_tokens": input_tokens,
            "output_tokens": output_tokens,
            "cost_usd": pytest.approx(cost),
            "tool_calls": calls,
            "error_count": errors,
        }


@pytest.mark.parametrize("attributes", [{}, {"case.id": ""}, {"case.id": " \t"}])
def test_summary_groups_spans_without_case_id(attributes):
    summary = summarize_trace([replace(SAMPLE, attributes=attributes)])
    assert summary["cases"] == {"__trace__": summary["overall"]}
    assert summary["overall"]["total_ms"] == 12.5
    assert summarize_trace([])["overall"]["total_ms"] == 0


@pytest.mark.parametrize("run", ["a", "b"])
def test_fixture_structure_and_canonical_bytes(tmp_path, run):
    path = TRACES / f"coach_sample_{run}.jsonl"
    spans = read_trace_jsonl(path)
    assert {span.attributes["case.id"] for span in spans} == set(CASE_IDS)
    assert {span.attributes["model.label"] for span in spans} == {f"fixture-model-{run}"}
    assert {span.attributes["fixture.source"] for span in spans} == {"hand-authored synthetic"}
    seed = f"fixture-model-{run}"
    assert {span.trace_id for span in spans} == {deterministic_trace_id(seed)}
    assert all(span.events == [] for span in spans)
    assert min(span.start_ms for span in spans) == 0
    for case in CASE_IDS:
        group = [span for span in spans if span.attributes["case.id"] == case]
        name_counts = Counter(span.name for span in group)
        occurrences: Counter[str] = Counter()
        for span in group:
            occurrences[span.name] += 1
            step = (
                f"{span.name}#{occurrences[span.name]}" if name_counts[span.name] > 1 else span.name
            )
            assert span.span_id == deterministic_span_id(f"{seed}:{case}:{step}")
        [root] = [span for span in group if span.parent_span_id is None]
        assert root.kind == "agent"
        assert sum(span.kind == "llm" for span in group) >= 2
        assert any(span.kind == "tool" for span in group)
        for child in group:
            if child is not root:
                assert child.parent_span_id == root.span_id
                assert root.start_ms <= child.start_ms <= child.end_ms <= root.end_ms
    canonical = tmp_path / "canonical.jsonl"
    write_trace_jsonl(canonical, spans)
    assert path.read_bytes() == canonical.read_bytes()
