"""Coach runner contracts with synthetic recordings and no provider access."""

import hashlib
import json
import runpy
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import Mock

import pytest

from chess_analytics.coach import CoachTools, RecordedToolBackend
from chess_analytics.coach.loop_instructions import loop_instructions_sha256
from chess_analytics.coach.transport import ReplayTransport
from chess_analytics.coach_live_runner import run_coach_eval
from chess_analytics.trace import read_trace_jsonl, summarize_trace, validate_trace

ROOT = Path(__file__).resolve().parents[1]
FIXTURE = json.loads((ROOT / "tests/fixtures/coach_offline.json").read_text())
REPLAY = json.loads((ROOT / "tests/fixtures/coach_loop_replay.json").read_text())
CASES = FIXTURE["cases"]
CLI = runpy.run_path(str(ROOT / "scripts/run_coach_live_eval.py"))["main"]


def evaluate(tmp_path, cases=CASES, **options):
    options.setdefault("max_run_usd", 1)
    options.setdefault("transport_factory", lambda case: ReplayTransport(REPLAY["chain"]))
    return run_coach_eval(
        tmp_path, cases, tools=CoachTools(RecordedToolBackend(FIXTURE["recordings"])), **options
    )


def artifacts(tmp_path, result):
    folder = tmp_path / "reports/coach"
    receipt = folder / f"coach-eval-receipt-{result['run_id']}.json"
    trace = folder / result["trace_path"]
    assert trace == folder / "traces" / f"{result['run_id']}.jsonl"
    assert json.loads(receipt.read_bytes()) == result
    assert hashlib.sha256(trace.read_bytes()).hexdigest() == result["trace_sha256"]
    validate_trace(read_trace_jsonl(trace))
    return receipt, trace


def test_replay_receipt_and_trace(tmp_path):
    before = sorted((ROOT / "reports").iterdir())
    result = evaluate(tmp_path, run_id="example", git_sha="abc123")
    _, trace = artifacts(tmp_path, result)
    assert result["git_sha"] == "abc123" and result["source"] == "replay"
    assert result["loop_instructions_sha256"] == loop_instructions_sha256()
    assert result["status"] == "complete" and result["summary"]["by_status"] == {"answered": 2}
    assert result["summary"]["cases_run"] == 2 and result["usage_missing"] == 4
    assert result["spent_usd"] == 0.00032 and result["input_tokens"] == 160
    first = result["cases"][0]
    assert first["answer"] == REPLAY["chain"][-1]["text"] and "score" not in first
    assert first["turns"] == 3 and first["tool_calls"] == 2
    assert first["turn_usage"][0]["cost_usd"] == first["cost_usd"] == 0.00016
    spans = read_trace_jsonl(trace)
    assert len([s for s in spans if s.parent_span_id is None]) == 1
    assert summarize_trace(spans)["overall"]["cost_usd"] == result["spent_usd"]
    assert [s.attributes["evidence_id"] for s in spans if s.kind == "tool"] == [
        "accuracy_1",
        "clock_1",
    ] * 2
    assert sorted((ROOT / "reports").iterdir()) == before
    assert not list(tmp_path.rglob("live-eval-receipt-*"))


def test_fixture_is_byte_stable_with_injected_scorer(tmp_path):
    case = SimpleNamespace(id="example", question="Clock?", extra=True)
    scorer = Mock(return_value={"value": 0.5})
    files = []
    for folder in (tmp_path / "a", tmp_path / "b"):
        result = evaluate(
            folder,
            [case],
            mode="fixture",
            deterministic=True,
            scorer=scorer,
            transport_factory=lambda _: ReplayTransport(REPLAY["recovery"]),
        )
        assert result["source"] == "fixture" and result["cases"][0]["score"] == {"value": 0.5}
        paths = artifacts(folder, result)
        files.append([p.read_bytes() for p in paths])
        assert any("tool.error" in s.attributes for s in read_trace_jsonl(paths[1]))
    assert files[0] == files[1]
    assert scorer.call_count == 2 and scorer.call_args.args[0] is case


@pytest.mark.parametrize("incoming,over", [(45000, False), (50000, False), (60000, True)])
def test_stop_before_next_turn_or_case(tmp_path, incoming, over):
    usage = {"input_tokens": incoming, "output_tokens": 0}
    transport = Mock(wraps=ReplayTransport([{**REPLAY["chain"][0], "usage": usage}]))
    factory = Mock(return_value=transport)
    result = evaluate(tmp_path, max_run_usd=0.1, transport_factory=factory)
    assert factory.call_count == transport.complete.call_count == 1
    assert result["status"] == "budget_stopped" and result["over_cap"] is over
    assert result["spent_usd"] == incoming * 2 / 1_000_000
    assert [c["status"] for c in result["cases"]] == ["budget_exhausted", "not_run"]
    assert result["summary"]["cases_not_run"] == 1
    artifacts(tmp_path, result)


def test_first_reservation_does_not_fit(tmp_path):
    factory = Mock()
    result = evaluate(tmp_path, max_run_usd=1e-9, transport_factory=factory)
    factory.assert_not_called()
    assert result["summary"]["cases_not_run"] == len(CASES)
    assert result["status"] == "budget_stopped" and result["spent_usd"] == 0
    artifacts(tmp_path, result)


@pytest.mark.parametrize(
    "ack,cap",
    [
        (False, 1),
        (1, 1),
        (True, None),
        (True, 5.01),
        (True, float("inf")),
        (True, float("nan")),
        (True, -1),
        (True, 0),
        (True, True),
    ],
)
def test_live_refuses_before_factory(tmp_path, ack, cap):
    factory = Mock()
    with pytest.raises(ValueError):
        evaluate(
            tmp_path, mode="live", acknowledged=ack, max_run_usd=cap, transport_factory=factory
        )
    factory.assert_not_called()
    assert not list(tmp_path.iterdir())


def test_refuse_unsafe_destinations_and_unpriced_model(tmp_path):
    for options in (
        {"run_id": "../escape"},
        {"run_id": "live-eval-receipt-x"},
        {"output_dir": tmp_path / "live-eval-receipt-x.json"},
        {"model": "other"},
    ):
        with pytest.raises(ValueError):
            evaluate(tmp_path, **options)
    assert not list(tmp_path.iterdir())


def test_redact_nested_tool_arguments_and_answer(tmp_path):
    secrets = ["sk-fake", "xai-fake", "/home/test/name"]
    turns = [
        {
            "tool_calls": [
                {
                    "call_id": "x",
                    "tool": "query_metric",
                    "args": {
                        "filters": [*secrets, "Authorization", "Bearer"],
                        "apiKey": "opaque",
                        "Authorization": "opaque",
                    },
                }
            ]
        },
        {
            "status": "answered",
            "text": "ordinary secret wording stays; " + " ".join([*secrets, "Bearer token-value"]),
        },
    ]
    result = evaluate(tmp_path, transport_factory=lambda _: ReplayTransport(turns))
    answer = result["cases"][0]["answer"]
    assert "ordinary secret wording stays" in answer
    for path in artifacts(tmp_path, result):
        blob = path.read_text()
        assert all(token not in blob for token in secrets)
        assert "token-value" not in blob
        assert "opaque" not in blob


def test_partial_replay_exhaustion_and_custom_prices(tmp_path):
    turns = [{**REPLAY["chain"][0], "usage": {"input_tokens": 20, "output_tokens": 5}}]
    factory = Mock(side_effect=[ReplayTransport(turns), ReplayTransport(REPLAY["refused"])])
    result = evaluate(
        tmp_path,
        model="other",
        transport_factory=factory,
        rates={"input_usd_per_million": 1, "output_usd_per_million": 4},
    )
    first, second = result["cases"]
    assert first["status"] == "failed" and first["error"] == "replay_exhausted"
    assert first["turns"] == first["tool_calls"] == 1 and second["status"] == "refused"
    assert result["spent_usd"] == 0.00004 and result["output_tokens"] == 5
    artifacts(tmp_path, result)


def test_cli(tmp_path, capsys):
    cases = tmp_path / "cases.json"
    cases.write_text(json.dumps([{"id": "chain", "question": "Example?"}]))
    args = [
        "--cases",
        str(cases),
        "--replay",
        str(ROOT / "tests/fixtures/coach_loop_replay.json"),
        "--output-dir",
        str(tmp_path / "reports/coach"),
        "--run-id",
        "demo",
    ]
    with pytest.raises(SystemExit, match="2"):
        CLI(args)
    assert "--max-run-usd" in capsys.readouterr().err
    args += ["--max-run-usd", "1"]
    assert CLI([*args, "--dry-run"]) == 0
    assert json.loads(capsys.readouterr().out)["first_turns_reserved_usd"] > 0
    assert not (tmp_path / "reports").exists()
    assert CLI(args) == 0
    receipt = Path(capsys.readouterr().out.strip())
    assert receipt == tmp_path / "reports/coach/coach-eval-receipt-demo.json"
    artifacts(tmp_path, json.loads(receipt.read_bytes()))


def test_cli_live_refuses_without_acknowledgement_or_key(tmp_path, capsys, monkeypatch):
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    monkeypatch.delenv("CHESSLAB_XAI_API_KEY", raising=False)
    args = ["--mode", "live", "--max-run-usd", "5", "--output-dir", str(tmp_path)]
    assert CLI(args) != 0 and "acknowledgement" in capsys.readouterr().err
    assert CLI([*args, "--acknowledge-personal-account"]) != 0
    err = capsys.readouterr().err
    assert "explicit personal API key is absent" in err
    assert "live coach transport not enabled in this slice" not in err
    assert not list(tmp_path.iterdir())


def test_cli_live_rejects_empty_project_before_provider_call(tmp_path, capsys, monkeypatch):
    monkeypatch.setenv("CHESSLAB_XAI_API_KEY", "xai-test-personal-key")
    monkeypatch.delenv("CHESSLAB_OPENAI_API_KEY", raising=False)
    calls = []

    def fake_urlopen(*_args, **_kwargs):
        calls.append(True)
        raise AssertionError("provider HTTP must not run")

    monkeypatch.setattr("urllib.request.urlopen", fake_urlopen)
    empty = tmp_path / "empty"
    empty.mkdir()
    code = CLI(
        [
            "--mode",
            "live",
            "--project",
            str(empty),
            "--max-run-usd",
            "5",
            "--acknowledge-personal-account",
            "--output-dir",
            str(tmp_path / "reports/coach"),
        ]
    )
    err = capsys.readouterr().err
    assert code != 0
    assert "analytical-moves-current.json" in err
    assert calls == []
    assert not (tmp_path / "reports").exists()
