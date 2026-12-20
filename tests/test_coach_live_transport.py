"""Offline live-transport checks. Provider HTTP is mocked; no paid calls."""

import json
import runpy
from io import BytesIO
from pathlib import Path

import pytest

from chess_analytics.analyst.live_runner import recorded_rates
from chess_analytics.analyst.model_catalog import (
    LONG_CONTEXT_PROMPT_TOKENS,
    grok_reservation_usd,
    grok_tier_rates,
    price_grok_usage,
)
from chess_analytics.analyst.pricing import price_usage
from chess_analytics.coach import CoachTools, RecordedToolBackend
from chess_analytics.coach.loop import run_coach_loop
from chess_analytics.coach.loop_instructions import COACH_LOOP_INSTRUCTIONS
from chess_analytics.coach.tools import CLOCK_BUCKETS, COHORT_FILTER_KEYS, METRIC_IDS
from chess_analytics.coach.transport import TurnRequest
from chess_analytics.coach_live_runner import run_coach_eval
from chess_analytics.coach_live_transport import (
    LiveCoachTransport,
    live_coach_factory,
    parse_coach_turn,
    quote_coach_turn,
    require_live_key,
    reservation_config,
    reserve_coach_turn_usd,
)
from chess_analytics.trace import read_trace_jsonl, validate_trace

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / "tests/fixtures/coach_offline.json").read_text())
CASES = FIXTURE["cases"][:1]
CLI = runpy.run_path(str(ROOT / "scripts/run_coach_live_eval.py"))["main"]
KEY = "xai-test-personal-key-w2b"
QUESTION = CASES[0]["question"]
TOOL_TURN = {
    "tool_calls": [
        {
            "call_id": "a",
            "tool": "query_metric",
            "args_json": json.dumps({"metric_id": "mean_centipawn_loss", "filters": {}}),
        }
    ],
    "status": "",
    "answer": "",
}
FINAL_TURN = {
    "tool_calls": [],
    "status": "answered",
    "answer": "Mean loss was 42.5 centipawns [accuracy_1].",
}
USAGE = {
    "input_tokens": 100,
    "output_tokens": 20,
    "input_tokens_details": {"cached_tokens": 10},
    "output_tokens_details": {"reasoning_tokens": 8},
    "total_tokens": 128,
}
TOOLS = (
    "query_metric",
    "compare_openings",
    "analyze_clock_pressure",
)
POSITION_TOOLS = (
    "evaluate_position",
    "compare_candidate_moves",
    "predict_human_moves",
)


def _response(turn, usage=USAGE, model="grok-4.7"):
    return {
        "id": "resp_coach_test",
        "model": model,
        "output": [{"content": [{"type": "output_text", "text": json.dumps(turn)}]}],
        "usage": dict(usage),
    }


def _tools():
    return CoachTools(RecordedToolBackend(FIXTURE["recordings"]))


def _queue(turns):
    pending = list(turns)

    def send(body, key):
        assert key == KEY
        payload = json.loads(body)
        assert payload["model"] == "grok-4.7"
        assert payload["text"]["format"]["type"] == "json_schema"
        assert KEY not in body.decode()
        if not pending:
            raise AssertionError("unexpected extra provider call")
        return _response(pending.pop(0))

    return send


def _live(tmp_path, send, **options):
    options.setdefault("max_run_usd", 1)
    options.setdefault("model", "grok-4.7")
    return run_coach_eval(
        tmp_path,
        CASES,
        tools=_tools(),
        mode="live",
        acknowledged=True,
        transport_factory=live_coach_factory(options["model"], send=send),
        **options,
    )


def test_parse_tool_call_and_final_answer():
    tool = parse_coach_turn(_response(TOOL_TURN))
    assert tool.tool_calls[0].tool == "query_metric"
    assert tool.tool_calls[0].args == {"metric_id": "mean_centipawn_loss", "filters": {}}
    assert tool.usage["input_tokens"] == 100 and tool.usage["output_tokens"] == 20
    assert tool.usage["cached_tokens"] == 10 and tool.usage["cached_input_tokens"] == 10
    assert tool.usage["reasoning_tokens"] == 8 and tool.usage["total_tokens"] == 128
    assert tool.usage["raw"]["output_tokens_details"]["reasoning_tokens"] == 8
    final = parse_coach_turn(_response(FINAL_TURN))
    assert final.status == "answered" and final.text == FINAL_TURN["answer"]
    assert parse_coach_turn({"output": []}).tool_calls == ()


def test_quote_uses_loop_schema_without_a_key():
    body = quote_coach_turn("gpt-6-luna", TurnRequest("inst", QUESTION, ()))
    payload = json.loads(body)
    assert payload["reasoning"] == {"effort": "none"}
    assert payload["text"]["format"]["name"] == "chess_coach_turn"
    grok = json.loads(quote_coach_turn("grok-4.7", TurnRequest("inst", QUESTION, ())))
    assert grok["reasoning"] == {"effort": "low"}
    assert grok["prompt_cache_key"] == "chesslab-coach-live-v1"


def test_quote_includes_loop_tool_argument_contracts():
    request = TurnRequest(COACH_LOOP_INSTRUCTIONS, QUESTION, ())
    payload = json.loads(quote_coach_turn("grok-4.7", request))
    instructions = payload["instructions"]
    enum = payload["text"]["format"]["schema"]["properties"]["tool_calls"]["items"]["properties"][
        "tool"
    ]["enum"]
    assert enum == list(TOOLS)
    for tool in TOOLS:
        assert tool in instructions
        assert tool in COACH_LOOP_INSTRUCTIONS
    for tool in POSITION_TOOLS:
        assert tool not in enum
        assert tool not in instructions
    for metric in METRIC_IDS:
        assert metric in instructions
    for bucket in CLOCK_BUCKETS:
        assert bucket in instructions
    for key in COHORT_FILTER_KEYS:
        assert key in instructions
    assert "args_json" in instructions
    assert "metric_id" in instructions and "filters" in instructions


def test_multi_turn_live_loop_records_tokens_and_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    bodies = []
    queued = _queue([TOOL_TURN, FINAL_TURN])

    def send(body, key):
        bodies.append(body)
        return queued(body, key)

    transport = LiveCoachTransport("grok-4.7", send=send)
    result = run_coach_loop(QUESTION, _tools(), transport, max_turns=3, max_tool_calls=2)
    assert result.status == "answered" and result.answer == FINAL_TURN["answer"]
    outgoing = json.loads(bodies[0])["instructions"]
    assert all(tool in outgoing for tool in TOOLS)
    assert all(tool not in outgoing for tool in POSITION_TOOLS)
    receipt = _live(tmp_path, _queue([TOOL_TURN, FINAL_TURN]), run_id="live-turns")
    case = receipt["cases"][0]
    rates = recorded_rates("grok-4.7")
    turn_cost, _ = price_grok_usage(reservation_config("grok-4.7", rates), USAGE)
    assert receipt["source"] == "live" and case["status"] == "answered"
    assert case["input_tokens"] == 200 and case["output_tokens"] == 40
    assert case["reasoning_tokens"] == 16
    assert case["turn_usage"][0]["cached_tokens"] == 10
    assert case["turn_usage"][0]["reasoning_tokens"] == 8
    assert receipt["spent_usd"] == pytest.approx(2 * turn_cost)
    assert receipt["spent_usd"] != pytest.approx(200 * 2 / 1_000_000 + 40 * 6 / 1_000_000)
    trace = tmp_path / "reports/coach" / receipt["trace_path"]
    spans = read_trace_jsonl(trace)
    validate_trace(spans)
    llm = [span for span in spans if span.kind == "llm"]
    assert llm[0].attributes["gen_ai.request.model"] == "grok-4.7"
    assert llm[0].attributes["gen_ai.usage.input_tokens"] == 100
    assert llm[0].attributes["cached_input_tokens"] == 10
    assert llm[0].attributes["gen_ai.usage.reasoning_tokens"] == 8
    assert llm[0].attributes["cost_usd"] == pytest.approx(turn_cost)
    blob = trace.read_text() + json.dumps(receipt)
    assert KEY not in blob and "Authorization" not in blob


def test_budget_cutoff_before_provider_call(tmp_path, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    calls = []

    def send(body, key):
        calls.append(body)
        return _response(FINAL_TURN)

    receipt = _live(tmp_path, send, max_run_usd=1e-9, run_id="live-cap")
    assert calls == []
    assert receipt["status"] == "budget_stopped" and receipt["spent_usd"] == 0
    assert receipt["cases"][0]["status"] == "not_run"


def test_http_error_is_recorded_without_the_key(tmp_path, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)

    def send(body, key):
        raise RuntimeError(f"provider HTTP 500: boom {key} Authorization: Bearer {key}")

    receipt = _live(tmp_path, send, run_id="live-http")
    case = receipt["cases"][0]
    assert case["status"] == "failed"
    assert "provider HTTP 500" in case["error"]
    assert KEY not in case["error"] and "Bearer" not in case["error"]
    assert receipt["held_usd"] > 0
    trace = (tmp_path / "reports/coach" / receipt["trace_path"]).read_text()
    assert KEY not in trace and KEY not in json.dumps(receipt)
    validate_trace(read_trace_jsonl(tmp_path / "reports/coach" / receipt["trace_path"]))


def test_missing_key_fails_before_http(monkeypatch):
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CHESSLAB_XAI_API_KEY", raising=False)
    with pytest.raises(ValueError, match="explicit personal API key is absent"):
        require_live_key("grok-4.7")

    def forbidden(*_args, **_kwargs):
        raise AssertionError("missing key reached the provider")

    transport = LiveCoachTransport("grok-4.7", send=forbidden)
    with pytest.raises(ValueError, match="explicit personal API key is absent"):
        transport.complete(TurnRequest("inst", QUESTION, ()))


def test_default_transport_posts_to_xai(monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    captured = {}

    def fake_urlopen(request, timeout=None):
        captured["url"] = request.full_url
        captured["timeout"] = timeout
        captured["auth"] = request.get_header("Authorization")
        captured["body"] = request.data
        return _UrlResponse(json.dumps(_response(FINAL_TURN)).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    response = LiveCoachTransport("grok-4.7").complete(TurnRequest("inst", QUESTION, ()))
    assert response.status == "answered"
    assert captured["url"] == "https://api.x.ai/v1/responses"
    assert captured["timeout"] == 180
    assert captured["auth"] == f"Bearer {KEY}"
    assert KEY not in captured["body"].decode()


def test_cli_live_uses_mocked_http(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    pending = [TOOL_TURN, FINAL_TURN, TOOL_TURN, FINAL_TURN]

    def fake_urlopen(request, timeout=None):
        assert request.full_url == "https://api.x.ai/v1/responses"
        return _UrlResponse(json.dumps(_response(pending.pop(0))).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps(FIXTURE["cases"]))
    code = CLI(
        [
            "--mode",
            "live",
            "--cases",
            str(cases),
            "--max-run-usd",
            "5",
            "--acknowledge-personal-account",
            "--tool-backend",
            "recorded",
            "--output-dir",
            str(tmp_path / "reports/coach"),
            "--run-id",
            "cli-live",
        ]
    )
    assert code == 0
    receipt = json.loads((tmp_path / "reports/coach/coach-eval-receipt-cli-live.json").read_text())
    assert receipt["source"] == "live" and receipt["summary"]["cases_run"] == 2
    assert KEY not in json.dumps(receipt)
    trace = tmp_path / "reports/coach" / receipt["trace_path"]
    validate_trace(read_trace_jsonl(trace))
    assert KEY not in trace.read_text()
    assert "coach-eval-receipt-cli-live.json" in capsys.readouterr().out


def test_live_reservation_uses_quoted_request_bytes_and_grok_long_context():
    rates = recorded_rates("grok-4.7")
    request = TurnRequest(COACH_LOOP_INSTRUCTIONS, QUESTION, ())
    body = quote_coach_turn("grok-4.7", request)
    quoted, tier = grok_reservation_usd(body, reservation_config("grok-4.7", rates), "low")
    reserved = reserve_coach_turn_usd("grok-4.7", request, rates)
    assert float(reserved) == pytest.approx(quoted) and tier == "short"
    naive = quote_coach_turn("grok-4.7", TurnRequest("inst", QUESTION, ()))
    assert len(body) > len(naive)
    long_request = TurnRequest(COACH_LOOP_INSTRUCTIONS, "x" * (LONG_CONTEXT_PROMPT_TOKENS + 50), ())
    long_body = quote_coach_turn("grok-4.7", long_request)
    long_cost, long_tier = grok_reservation_usd(
        long_body, reservation_config("grok-4.7", rates), "low"
    )
    assert long_tier == "long"
    assert (
        grok_tier_rates(LONG_CONTEXT_PROMPT_TOKENS, reservation_config("grok-4.7", rates))[3]
        == "long"
    )
    assert float(reserve_coach_turn_usd("grok-4.7", long_request, rates)) == pytest.approx(
        long_cost
    )
    openai = reserve_coach_turn_usd("gpt-6-luna", request, recorded_rates("gpt-6-luna"))
    luna_body = quote_coach_turn("gpt-6-luna", request)
    assert openai > 0 and len(luna_body) > 0
    cost, _ = price_usage(reservation_config("grok-4.7", rates), USAGE)
    assert cost > (USAGE["input_tokens"] * 2 + USAGE["output_tokens"] * 6) / 1_000_000


def test_raised_provider_error_holds_reservation_and_stops(tmp_path, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    rates = recorded_rates("grok-4.7")
    reserve = float(
        reserve_coach_turn_usd(
            "grok-4.7",
            TurnRequest(COACH_LOOP_INSTRUCTIONS, FIXTURE["cases"][0]["question"], ()),
            rates,
        )
    )
    calls = []

    def send(body, key):
        calls.append(body)
        raise TimeoutError("provider timed out after dispatch")

    receipt = run_coach_eval(
        tmp_path,
        FIXTURE["cases"],
        tools=_tools(),
        mode="live",
        acknowledged=True,
        max_run_usd=reserve * 1.001,
        model="grok-4.7",
        transport_factory=live_coach_factory("grok-4.7", send=send),
        run_id="live-hold",
    )
    assert len(calls) == 1
    assert receipt["held_usd"] == pytest.approx(reserve)
    assert receipt["spent_usd"] == 0
    assert receipt["status"] == "budget_stopped"
    assert [case["status"] for case in receipt["cases"]] == ["failed", "not_run"]
    assert receipt["held_usd"] + receipt["spent_usd"] <= receipt["max_run_usd"]


def test_cli_live_selects_coach_live_backend(tmp_path, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    seen = {}

    class FakeLive:
        def __init__(self, project, fallback=None, timeout_s=30.0):
            seen["project"] = Path(project)
            seen["constructed"] = True

        def execute(self, name, args):
            seen["call"] = (name, args)
            return {
                "evidence_id": "accuracy_1",
                "values": {"evaluable_moves": 40, "mean_centipawn_loss": 42.5},
            }

    monkeypatch.setattr("chess_analytics.coach_backends.CoachLiveBackend", FakeLive)
    pending = [TOOL_TURN, FINAL_TURN]

    def fake_urlopen(request, timeout=None):
        return _UrlResponse(json.dumps(_response(pending.pop(0))).encode())

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps(FIXTURE["cases"][:1]))
    project = tmp_path / "project"
    project.mkdir()
    code = CLI(
        [
            "--mode",
            "live",
            "--cases",
            str(cases),
            "--project",
            str(project),
            "--max-run-usd",
            "5",
            "--acknowledge-personal-account",
            "--output-dir",
            str(tmp_path / "reports/coach"),
            "--run-id",
            "cli-live-backend",
        ]
    )
    assert code == 0
    assert seen.get("constructed") is True
    assert seen["project"] == project
    assert seen["call"][0] == "query_metric"


def test_cli_live_missing_project_fails_before_http(tmp_path, monkeypatch, capsys):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)

    def forbidden(*_args, **_kwargs):
        raise AssertionError("provider HTTP started before the live project was opened")

    monkeypatch.setattr("urllib.request.urlopen", forbidden)
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps(FIXTURE["cases"][:1]))
    code = CLI(
        [
            "--mode",
            "live",
            "--cases",
            str(cases),
            "--project",
            str(tmp_path / "missing-project"),
            "--max-run-usd",
            "5",
            "--acknowledge-personal-account",
            "--output-dir",
            str(tmp_path / "reports/coach"),
        ]
    )
    assert code != 0
    assert "coach eval:" in capsys.readouterr().err
    assert not (tmp_path / "reports").exists()


class _UrlResponse(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False
