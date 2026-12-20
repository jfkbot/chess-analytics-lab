"""Offline live-transport checks. Provider HTTP is mocked; no paid calls."""

import json
import runpy
from io import BytesIO
from pathlib import Path

import pytest

from chess_analytics.coach import CoachTools, RecordedToolBackend
from chess_analytics.coach.loop import run_coach_loop
from chess_analytics.coach.transport import TurnRequest
from chess_analytics.coach_live_runner import run_coach_eval
from chess_analytics.coach_live_transport import (
    LiveCoachTransport,
    live_coach_factory,
    parse_coach_turn,
    quote_coach_turn,
    require_live_key,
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
}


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
    assert tool.usage == {"input_tokens": 100, "output_tokens": 20, "cached_tokens": 10}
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


def test_multi_turn_live_loop_records_tokens_and_cost(tmp_path, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", KEY)
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    send = _queue([TOOL_TURN, FINAL_TURN])
    transport = LiveCoachTransport("grok-4.7", send=send)
    result = run_coach_loop(QUESTION, _tools(), transport, max_turns=3, max_tool_calls=2)
    assert result.status == "answered" and result.answer == FINAL_TURN["answer"]
    receipt = _live(tmp_path, _queue([TOOL_TURN, FINAL_TURN]), run_id="live-turns")
    case = receipt["cases"][0]
    assert receipt["source"] == "live" and case["status"] == "answered"
    assert case["input_tokens"] == 200 and case["output_tokens"] == 40
    assert case["turn_usage"][0]["cached_tokens"] == 10
    assert receipt["spent_usd"] == pytest.approx(200 * 2 / 1_000_000 + 40 * 6 / 1_000_000)
    trace = tmp_path / "reports/coach" / receipt["trace_path"]
    spans = read_trace_jsonl(trace)
    validate_trace(spans)
    llm = [span for span in spans if span.kind == "llm"]
    assert llm[0].attributes["gen_ai.request.model"] == "grok-4.7"
    assert llm[0].attributes["gen_ai.usage.input_tokens"] == 100
    assert llm[0].attributes["cached_input_tokens"] == 10
    assert llm[0].attributes["cost_usd"] == pytest.approx(100 * 2 / 1_000_000 + 20 * 6 / 1_000_000)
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
    assert KEY not in case["error"] and "Bearer" not in case["error"]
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


class _UrlResponse(BytesIO):
    def __enter__(self):
        return self

    def __exit__(self, *args):
        return False
