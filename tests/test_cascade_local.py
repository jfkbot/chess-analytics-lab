import json
from unittest.mock import Mock, patch

import pytest

from chess_analytics import cascade_local, cascade_policy, cascade_replay, jev_e2e
from chess_analytics.analyst import core
from chess_analytics.common import digest, read_json, write_json

PLAN = {
    "status": "answered",
    "interpretation": "descriptive_observed_prefix",
    "actions": [
        {
            "tool": "query_metric",
            "args": {"metric_id": "opening_usage", "filters": {"family": "Vienna Game"}},
        }
    ],
}
VALID = {**PLAN, "confidence": 0.75}
REFUSAL = {**VALID, "status": "unsupported", "actions": []}


def _reply(content):
    if not isinstance(content, str):
        content = json.dumps(content)
    return 200, json.dumps({"message": {"content": content}, "done": True}).encode()


def test_explicit_opt_in_required_before_staging_or_transport(project):
    transport = Mock()
    with (
        patch.object(cascade_local.live_eval, "stage_live_fixture") as stage,
        pytest.raises(ValueError, match="--enable-ollama"),
    ):
        cascade_local.measure(project, transport=transport)
    stage.assert_not_called()
    transport.assert_not_called()


def test_measure_executes_typed_plans_and_times_only_routing_inputs(project, live_eval_stage):
    cases = read_json(project / jev_e2e.CASE_FILE)
    transport = Mock(side_effect=[_reply(VALID)] + [_reply(REFUSAL)] * 31)
    with (
        patch.object(core, "execute_plan", wraps=core.execute_plan) as execute,
        patch.object(cascade_local, "time") as clock,
    ):
        clock.monotonic.side_effect = [10, 10.25] * 32
        result = cascade_local.measure(
            project,
            stage=live_eval_stage,
            enabled=True,
            model="test:3b",
            timeout=4,
            transport=transport,
        )
    assert result["kind"] == "local_ollama_measurement"
    assert result["model"] == "test:3b"
    assert result["endpoint"] == "http://127.0.0.1:11434/api/chat"
    assert result["gross_cost_usd"] == 0
    assert result["provenance"]["case_sha256"] == digest(project / jev_e2e.CASE_FILE)
    assert result["provenance"]["latency"] == "measured"
    rows = result["tier1"]
    assert len(rows) == transport.call_count == execute.call_count == 32
    for case, request, execution, row in zip(
        cases, transport.call_args_list, execute.call_args_list, rows, strict=True
    ):
        payload, timeout = request.args
        assert timeout == 4 and payload["model"] == "test:3b"
        assert payload["format"] == "json" and not payload["stream"]
        system, user = payload["messages"]
        assert user == {"role": "user", "content": case["question"]}
        assert "confidence" in system["content"] and "evaluation_coverage" in system["content"]
        assert all(key not in json.dumps(payload) for key in ("expected_", "cohort", case["id"]))
        assert execution.args == (live_eval_stage, case["question"], row["plan"])
        assert execution.kwargs == {"source": "local_ollama_measurement"}
        assert row["plan"].keys() == cascade_policy.PLAN_FIELDS
        assert row["confidence"] == 0.75
        assert row["latency_seconds"] == 0.25
    assert rows[0]["plan"] == PLAN and rows[0]["deterministic_reason"] is None
    assert rows[0]["passed"] and rows[0]["evidence_ids"]
    assert rows[1]["deterministic_reason"] == "tier1_refusal"


def test_malformed_replies_fail_closed_and_later_cases_still_run(project, live_eval_stage):
    malformed = [
        (200, b"bad gateway"),
        (200, b"{}"),
        _reply("not JSON"),
        _reply("[]"),
        _reply(PLAN),
        _reply({**VALID, "extra": True}),
        _reply({**VALID, "interpretation": ""}),
        _reply({**VALID, "actions": []}),
        _reply(json.dumps(VALID).replace('{"status"', '{"confidence":0,"status"')),
        *[_reply({**VALID, "confidence": x}) for x in (None, True, "1", -1, 1.01, float("nan"))],
    ]
    bad_tool = _reply({**VALID, "actions": [{"tool": "unknown", "args": {}}]})
    transport = Mock(side_effect=malformed + [bad_tool] + [_reply(REFUSAL)] * (31 - len(malformed)))
    result = cascade_local.measure(
        project, stage=live_eval_stage, enabled=True, transport=transport
    )
    rows = result["tier1"]
    assert len(rows) == 32
    for row in rows[: len(malformed)]:
        assert row["deterministic_reason"] == "plan_validation_failure"
        assert not row["passed"] and "Malformed" in row["failures"][0]
        if row["plan"]:
            assert row["confidence"] == VALID["confidence"]
        else:
            assert row["confidence"] is None
    assert rows[7]["plan"] == {**PLAN, "actions": []}
    assert rows[len(malformed)]["deterministic_reason"] == "tool_failure"
    assert rows[-1]["deterministic_reason"] == "tier1_refusal"
    json.dumps(result, allow_nan=False)


@pytest.mark.parametrize(
    ("effect", "message"),
    [
        (ConnectionRefusedError(), "server unavailable"),
        (TimeoutError(), "timed out"),
        ((503, b"server busy"), "HTTP 503"),
        ((404, b'{"error":"model llama not found"}'), "model .* not found"),
        ((200, b'{"error":"model llama not found"}'), "model .* not found"),
    ],
)
def test_server_errors_abort_measurement(project, live_eval_stage, effect, message):
    transport = Mock(side_effect=[effect])
    with pytest.raises(cascade_local.OllamaError, match=message):
        cascade_local.measure(project, stage=live_eval_stage, enabled=True, transport=transport)
    transport.assert_called_once()


def test_offline_guard_propagates(project, live_eval_stage):
    with (
        patch.object(core, "execute_plan", side_effect=AssertionError("offline guard")),
        pytest.raises(AssertionError, match="offline guard"),
    ):
        cascade_local.measure(
            project, stage=live_eval_stage, enabled=True, transport=Mock(return_value=_reply(VALID))
        )


def test_changed_gold_only_changes_scoring(project, tmp_path, live_eval_stage):
    def run(repo):
        transport = Mock(side_effect=[_reply(VALID)] + [_reply(REFUSAL)] * 31)
        result = cascade_local.measure(
            repo, stage=live_eval_stage, enabled=True, transport=transport
        )
        return transport.call_args_list, result["tier1"]

    cases = read_json(project / jev_e2e.CASE_FILE)
    cases[0]["expected_result"] = {"numerator": 999}
    cases[0]["cohort"] = "changed"
    cases[-1]["expected_status"] = "needs_clarification"
    reference = read_json(project / cascade_replay.REFERENCE)
    reference["expected_results"][cases[0]["id"]] = {"numerator": 999}
    write_json(tmp_path / jev_e2e.CASE_FILE, cases)
    write_json(tmp_path / cascade_replay.REFERENCE, reference)
    requests, original = run(project)
    changed_requests, altered = run(tmp_path)
    assert requests == changed_requests
    assert original[0]["passed"] and "result_values" in altered[0]["failures"]
    assert original[-1]["passed"] and "status" in altered[-1]["failures"]
    for before, after in zip(original, altered, strict=True):
        for key in ("case_id", "plan", "confidence", "deterministic_reason"):
            assert before[key] == after[key]
    thresholds = [0, 0.75, 0.8, 1.01]
    assert list(cascade_policy.sweep(original, thresholds)) == list(
        cascade_policy.sweep(altered, thresholds)
    )
