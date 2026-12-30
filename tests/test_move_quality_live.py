"""Offline Batch API wire fixtures and spending boundaries for ADR 0136."""

import json
import runpy
from collections import Counter
from datetime import UTC, datetime
from email.parser import BytesParser
from pathlib import Path

import pytest

from chess_analytics.analyst import move_quality as mq
from chess_analytics.analyst import move_quality_live as live

ROOT = Path(__file__).resolve().parents[1]
PILOT = [
    "mq_001",
    "mq_002",
    "mq_012",
    "mq_023",
    "mq_034",
    "mq_045",
    "mq_056",
    "mq_067",
    "mq_079",
    "mq_090",
]
ASTRA = "gpt-6.3-astra"
OPUS = "anthropic/claude-opus-5.6"
KEYS = {"OPENAI_API_KEY": "fixture-openai-secret", "OPENROUTER_API_KEY": "fixture-router-secret"}
CASES = {c["id"]: c for c in mq.load_cases(ROOT)[1]}
REF = mq.load_reference(ROOT)["cases"]


@pytest.fixture(autouse=True)
def keys(monkeypatch):
    # Never consult the process environment for either key, even on failing tests.
    reads = []
    getenv = live.os.getenv

    def lookup(name, default=None):
        if name in KEYS:
            reads.append(name)
            return KEYS[name]
        return getenv(name, default)

    monkeypatch.setattr(live.os, "getenv", lookup)
    monkeypatch.setattr(live, "HTTPSConnection", lambda *_a, **_kw: pytest.fail("network"))
    return reads


def catalog():
    return {
        "data": [
            {
                "id": m.catalog_id,
                "pricing": {
                    "prompt": str(m.input_rate / 1e6),
                    "completion": str(m.output_rate / 1e6),
                },
            }
            for m in live.MATRIX
            if m.provider == "openrouter"
        ]
    }


def options(tmp_path, http, **overrides):
    return {
        "pilot": True,
        "live": True,
        "acknowledge_personal_account": True,
        "openai_cap_usd": 2,
        "openrouter_cap_usd": 3,
        "openai_price_checked_utc_date": datetime.now(UTC).date().isoformat(),
        "output": tmp_path / "receipt.json",
        "fetcher": catalog,
        "http": http,
        "sleep": lambda _: None,
        "dispatch": lambda *_: ("fixture", {"ok": True}),
        **overrides,
    }


def test_dry_run_and_pilot(keys, tmp_path):
    assert live.select_pilot_cases(list(reversed(CASES.values()))) == PILOT
    assert len({(CASES[i]["phase"], CASES[i]["difficulty"]) for i in PILOT}) == 9
    assert Counter(CASES[i]["question_type"] for i in PILOT) == {
        "best_move": 5,
        "evaluate_candidate": 5,
    }
    output = tmp_path / "plan.json"
    plan = live.run(ROOT, pilot=True, offline_prices=True, output=output)
    assert json.loads(output.read_text()) == plan
    assert plan["kind"] == "dry_run" and plan["case_ids"] == PILOT
    assert plan["providers"]["openrouter"]["estimated_usd"] == 2.2893
    assert plan["providers"]["openai"]["estimated_usd"] == 1.761
    assert len(plan["models"]) == 6
    assert all(m["price_checked_utc_date"] == "2026-12-30" for m in plan["models"].values())
    full = live.run(ROOT, fetcher=catalog)
    assert len(full["case_ids"]) == 100
    assert full["providers"]["openrouter"]["estimated_usd"] == 22.893
    assert full["providers"]["openai"]["estimated_usd"] == 17.61
    assert not keys


@pytest.mark.parametrize(
    ("field", "bad", "match"),
    [
        ("openai_cap_usd", 1.760999999, "openai preflight"),
        ("openrouter_cap_usd", 2.289299999, "openrouter preflight"),
        ("openai_cap_usd", None, "openai-cap"),
        ("openrouter_cap_usd", None, "openrouter-cap"),
        ("openai_cap_usd", float("nan"), "positive"),
        ("openrouter_cap_usd", float("inf"), "positive"),
        ("openai_cap_usd", 0, "positive"),
        ("openrouter_cap_usd", -1, "positive"),
        ("openrouter_cap_usd", 3.1, "pilot limit"),
        ("acknowledge_personal_account", False, "personal-account"),
        ("offline_prices", True, "dry runs"),
        ("openai_price_checked_utc_date", "2000-01-01", "recheck"),
    ],
)
def test_preflight_refusal(keys, tmp_path, field, bad, match):
    opts = options(tmp_path, pytest.fail, **{field: bad})
    with pytest.raises(ValueError, match=match):
        live.run(ROOT, **opts)
    assert not keys and not opts["output"].exists()


def test_catalog_uses_only_batch_price_and_fails_closed(keys, tmp_path):
    data = catalog()
    data["data"][0]["pricing"]["completion"] = "0.0001"
    with pytest.raises(ValueError, match="openrouter preflight"):
        live.run(ROOT, **options(tmp_path, pytest.fail, fetcher=lambda: data))
    data["data"][0]["id"] = OPUS
    with pytest.raises(ValueError, match=":batch prices"):
        live.run(ROOT, **options(tmp_path, pytest.fail, fetcher=lambda: data))
    assert not keys


@pytest.mark.parametrize(
    ("name", "model"), [("OPENAI_API_KEY", ASTRA), ("OPENROUTER_API_KEY", OPUS)]
)
def test_only_required_key_and_missing_key(keys, tmp_path, monkeypatch, name, model):
    monkeypatch.setitem(KEYS, name, "")
    with pytest.raises(ValueError, match="missing personal") as exc:
        live.run(ROOT, **options(tmp_path, pytest.fail, models=[model]))
    assert keys == [name] and "secret" not in str(exc.value)


def tool_call(cid):
    args = {"fen": CASES[cid]["fen"]}
    name = "evaluate_position"
    if candidate := CASES[cid]["candidate_move"]:
        name = "compare_candidate_moves"
        args.update(candidates=[candidate], cohort="rated_public")
    return {
        "id": "call-" + cid,
        "type": "function",
        "function": {"name": name, "arguments": json.dumps(args)},
    }


def reply(row):
    cid, body = row["custom_id"], row["body"]
    if "tools" in body and len(body["messages"]) == 2 and cid in PILOT[:2]:
        return {"tool_calls": [tool_call(cid)]}
    ref = REF[cid]
    if "tools" not in body and cid == PILOT[0]:
        answer = {"status": "refused"}
    elif candidate := CASES[cid]["candidate_move"]:
        answer = {"status": "answered", "acceptable": candidate in ref["acceptable_moves"]}
    else:
        answer = {"status": "answered", "move": ref["best_move"]}
    return {"content": json.dumps(answer)}


class Wire:
    """One pending job at a time, reversed responses and a nonterminal poll."""

    def __init__(self):
        self.posts = []
        self.polls = []
        self.uploads = []
        self.downloads = []
        self.router_cost = 0.02
        self.usage = {"prompt_tokens": 300, "completion_tokens": 20}
        self.message = reply

    def rows(self):
        return [
            {
                "custom_id": item["custom_id"],
                "response": {
                    "status_code": 200,
                    "body": {
                        "usage": self.usage,
                        "choices": [{"message": self.message(item)}],
                    },
                },
            }
            for item in reversed(self.posts[-1][1])
        ]

    def __call__(self, method, url, headers, data):
        router = url.startswith(live.ROUTER)
        key = KEYS["OPENROUTER_API_KEY" if router else "OPENAI_API_KEY"]
        assert headers["Authorization"] == "Bearer " + key
        if url == live.OPENAI + "/files":
            assert method == "POST"
            self.uploads.append((headers, data))
            return b'{"id":"file-input"}'
        if method == "POST":
            assert url == (live.ROUTER if router else live.OPENAI) + "/batches"
            payload = json.loads(data)
            if router:
                rows = payload["requests"]
            else:
                headers, raw = self.uploads[-1]
                mime = BytesParser().parsebytes(
                    b"Content-Type: " + headers["Content-Type"].encode() + b"\r\n\r\n" + raw
                )
                purpose, file = mime.get_payload()
                assert purpose.get_param("name", header="Content-Disposition") == "purpose"
                assert purpose.get_payload() == "batch" and file.get_filename().endswith(".jsonl")
                rows = [json.loads(line) for line in file.get_payload().splitlines() if line]
            self.posts.append((payload, rows))
            self.batch_id = "batch-" + str(len(self.posts))
            return json.dumps({"id": self.batch_id}).encode()
        assert method == "GET"
        if url == live.OPENAI + "/files/file-output/content":
            self.downloads.append(url)
            return b"\n".join(json.dumps(r).encode() for r in self.rows())
        assert url == (live.ROUTER if router else live.OPENAI) + "/batches/" + self.batch_id
        self.polls.append(url)
        if self.polls.count(url) == 1:
            return b'{"status":"in_progress"}'
        response = {"id": self.batch_id, "status": "completed"}
        if router:
            response.update(results=self.rows(), usage={"cost": self.router_cost})
        else:
            response["output_file_id"] = "file-output"
        return json.dumps(response).encode()


def test_matrix_wire_tools_receipt_and_statistics(keys, tmp_path):
    wire = Wire()
    events = []

    def checked(project, name, args):
        events.append((name, args))
        return "fixture", {"checked": name}

    opts = options(tmp_path, wire, dispatch=checked)
    result = live.run(ROOT, **opts)
    assert result["complete"] and result["kind"] == "fixture"
    assert result["schema_version"] == "move-quality-batch-v1"
    assert result["api_harness"] == "batch_api"
    assert sorted(keys) == sorted(KEYS)
    assert json.loads(opts["output"].read_text()) == result
    assert not any(key in opts["output"].read_text() for key in KEYS.values())
    assert len(wire.posts) == 18 and len(wire.polls) == 36
    assert len(wire.uploads) == len(wire.downloads) == 6
    assert len(events) == 12
    assert [name for name, args in events] == list(live.ENGINE_TOOLS) * 6
    assert events[1][1]["candidates"] == [CASES["mq_002"]["candidate_move"]]
    for index, (payload, rows) in enumerate(wire.posts):
        spec = live.MATRIX[index // 3]
        router = spec.provider == "openrouter"
        if router:
            assert list(payload) == ["endpoint", "model", "requests"]
            assert payload["endpoint"] == "/v1/chat/completions"
            assert payload["model"] == spec.catalog_id.removesuffix(":batch")
        else:
            assert payload == {
                "input_file_id": "file-input",
                "endpoint": "/v1/chat/completions",
                "completion_window": "24h",
            }
        assert [r["custom_id"] for r in rows] == (PILOT[:2] if index % 3 == 2 else PILOT)
        for row in rows:
            body = row["body"]
            messages = body["messages"]
            if router:
                assert body["reasoning"] == {"effort": "medium"} and body["max_tokens"] == 2048
            else:
                assert row["method"] == "POST" and row["url"] == "/v1/chat/completions"
                assert body["model"] == spec.model_id
                assert (
                    body["reasoning_effort"] == "medium" and body["max_completion_tokens"] == 2048
                )
            assert messages[1]["content"] == CASES[row["custom_id"]]["question"]
            if index % 3:
                assert messages[0]["content"] == mq.WITH_ENGINE_INSTRUCTIONS
                assert [t["function"]["name"] for t in body["tools"]] == list(live.ENGINE_TOOLS)
            else:
                assert messages[0]["content"] == mq.NO_ENGINE_INSTRUCTIONS and "tools" not in body
            if index % 3 == 2:
                assert messages[2]["role"] == "assistant" and messages[3]["role"] == "tool"
                assert messages[3]["tool_call_id"] == messages[2]["tool_calls"][0]["id"]
                assert "checked" in json.loads(messages[3]["content"])
    for spec in live.MATRIX:
        model = result["models"][spec.model_id]
        assert model["catalog_id"] == spec.catalog_id and model["provider"] == spec.provider
        assert model["api_harness"] == "batch_api"
        assert model["prompt_tokens"] == 6600 and model["completion_tokens"] == 440
        assert model["input_usd_per_million"] == spec.input_rate
        assert model["output_usd_per_million"] == spec.output_rate
        assert model["price_checked_utc_date"] == datetime.now(UTC).date().isoformat()
        assert all(b["batch_id"] and not b["failures"] for b in model["batches"])
        without, with_tools = model["arms"]["no_engine"], model["arms"]["with_engine"]
        assert without["correct"] == 9 and with_tools["correct"] == 10
        assert without["refusal_rate"] == 0.1
        assert with_tools["in_tolerance_wilson"] == mq.wilson_interval(10, 10)
        assert without["top1_wilson"] == mq.wilson_interval(4, 5)
        assert with_tools["cost_per_correct_answer"] == with_tools["cost_usd"] / 10
    assert result["providers"]["openrouter"]["actual_usd"] == 0.24
    assert result["providers"]["openai"]["actual_usd"] == 0.044
    tests = result["paired_sign_tests"]
    assert len(tests) == 24
    assert sum(t["favor_right"] for t in tests) == 6
    assert all(t["method"] == "exact_sign_mcnemar" for t in tests)


@pytest.mark.parametrize(
    ("name", "model", "other"),
    [
        ("openai", ASTRA, "openrouter"),
        ("openrouter", OPUS, "openai"),
    ],
)
def test_independent_cap_before_followup(tmp_path, name, model, other):
    wire = Wire()
    wire.router_cost = 0.22 if name == "openrouter" else 0.01
    if name == "openai":
        wire.usage = {"prompt_tokens": 1400, "completion_tokens": 1900}

    def repeat(row):
        if "tools" in row["body"]:
            return {"tool_calls": [tool_call(row["custom_id"])]}
        return reply(row)

    wire.message = repeat
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            models=[ASTRA, OPUS],
            openai_cap_usd=1.41 if name == "openai" else 2,
            openrouter_cap_usd=0.705 if name == "openrouter" else 3,
        ),
    )
    provider = result["providers"][name]
    assert not result["complete"] and provider["stopped_by_cap"]
    assert provider["actual_usd"] < provider["cap_usd"]
    assert provider["incomplete_reason"] == "cap"
    assert not result["providers"][other]["stopped_by_cap"]
    stopped = result["models"][model]
    assert not stopped["arms"]["with_engine"]["complete"]
    assert len(stopped["batches"]) in (2, 3)
    assert all(batch["actual_usd"] <= batch["reserved_usd"] for batch in stopped["batches"])
    assert len(wire.posts) == len(stopped["batches"]) + 5
    assert all(
        [model, "with_engine"] not in (t["left"], t["right"]) for t in result["paired_sign_tests"]
    )


@pytest.mark.parametrize("row_cost", [None, 0.015])
def test_router_paginated_row_cost_or_rate_fallback(tmp_path, keys, row_cost):
    wire = Wire()
    wire.usage["cost"] = row_cost
    pages = []

    def paged(method, url, headers, data):
        if "/results" in url:
            pages.append(url)
            rows = wire.rows()
            if url.endswith("/results"):
                return json.dumps({"data": rows[:1], "next_cursor": "a/b+"}).encode()
            assert url.endswith("/results?cursor=a%2Fb%2B")
            return json.dumps({"data": rows[1:], "next_cursor": None}).encode()
        value = json.loads(wire(method, url, headers, data))
        value.pop("results", None)
        value.pop("usage", None)
        return json.dumps(value).encode()

    result = live.run(
        ROOT, **options(tmp_path, paged, models=[OPUS + ":batch"], openai_cap_usd=None)
    )
    assert keys == ["OPENROUTER_API_KEY"]
    assert result["complete"] and len(pages) == 6
    expected = 0.33 if row_cost else 0.0176
    assert result["providers"]["openrouter"]["actual_usd"] == expected


def test_failed_poll_retains_id_reservation_and_no_secret(tmp_path, keys):
    wire = Wire()

    def broken(method, url, headers, data):
        if method == "GET":
            raise OSError(headers["Authorization"])
        return wire(method, url, headers, data)

    opts = options(tmp_path, broken, models=[ASTRA], openrouter_cap_usd=None, fetcher=pytest.fail)
    result = live.run(ROOT, **opts)
    assert keys == ["OPENAI_API_KEY"]
    assert not result["complete"] and len(wire.posts) == 1
    batch = result["models"][ASTRA]["batches"][0]
    assert batch["batch_id"] == "batch-1"
    provider = result["providers"]["openai"]
    assert provider["actual_usd"] is None
    assert provider["unknown_cost_reservation_usd"] == batch["reserved_usd"] > 0
    assert "secret" not in opts["output"].read_text()


@pytest.mark.parametrize("problem", ["missing", "duplicate", "unknown_usage"])
def test_incomplete_results_stop_without_retry(tmp_path, problem):
    wire = Wire()
    rows = wire.rows

    def changed():
        values = rows()
        if problem == "duplicate":
            return values + values[:1]
        if problem == "missing":
            return values[1:]
        del values[0]["response"]["body"]["usage"]
        return values

    wire.rows = changed
    result = live.run(ROOT, **options(tmp_path, wire, models=[ASTRA]))
    provider = result["providers"]["openai"]
    assert not result["complete"] and not result["paired_sign_tests"]
    assert len(wire.posts) == 1 and provider["actual_usd"] is None
    if problem == "unknown_usage":
        assert provider["incomplete_reason"] == "unknown_usage"
        assert provider["known_usd"] > 0


def test_bad_tools_and_round_limit_are_scored(tmp_path):
    wire = Wire()

    def bad(row):
        cid = row["custom_id"]
        if cid not in PILOT[:3]:
            return reply(row)
        if cid == PILOT[2]:
            return {"content": "invalid"}
        call = tool_call(cid)
        if cid == PILOT[0]:
            call["function"]["name"] = "list_metrics"
        return {"tool_calls": [call]}

    wire.message = bad
    result = live.run(ROOT, **options(tmp_path, wire, models=[ASTRA]))
    model = result["models"][ASTRA]
    assert result["complete"] and len(wire.posts) == 5
    assert model["batches"][0]["failures"][PILOT[0]] == "unexpected_tool"
    assert model["batches"][1]["failures"][PILOT[0]] == "invalid_tool_call"
    assert model["batches"][1]["failures"][PILOT[2]] == "invalid_answer"
    assert model["batches"][-1]["failures"] == {PILOT[1]: "round_limit"}
    assert model["arms"]["with_engine"]["refusal_rate"] == 0.3


def test_checked_engine_functions_for_both_providers(tmp_path, monkeypatch):
    from chess_analytics.analyst import engine
    from chess_analytics.analyst.tools import CheckedTools
    from chess_analytics.common import digest, write_json

    binary = ROOT / "tests/fixtures/engines/fake_uci.py"
    write_json(
        tmp_path / "config/engine.json",
        {"version": "1", "binary_path": str(binary), "binary_sha256": digest(binary)},
    )

    class FixtureEngine:
        def __init__(self):
            self.id = {"name": "Offline UCI"}
            self.options = {"Threads": None, "Hash": None, "Clear Hash": None}

        def configure(self, options):
            assert set(options) <= self.options.keys()

        def analyse(self, board, limit):
            return {
                "score": engine.chess.engine.PovScore(engine.chess.engine.Cp(10), board.turn),
                "pv": list(board.legal_moves)[:1],
                "depth": limit.depth,
                "nodes": 100,
            }

        def quit(self):
            pass

    monkeypatch.setattr(
        engine.chess.engine.SimpleEngine, "popen_uci", lambda *a, **k: FixtureEngine()
    )
    monkeypatch.setattr("chess_analytics.analyst.tools.current_snapshot", lambda _: tmp_path)
    tools = CheckedTools(tmp_path)

    def checked(project, name, args):
        return tools.dataset_id, tools.execute(name, args)

    wire = Wire()
    opts = options(tmp_path, wire, models=[ASTRA, OPUS], dispatch=checked)
    result = live.run(ROOT, **opts)
    assert result["complete"] and len(wire.posts) == 6
    for _, rows in wire.posts[2::3]:
        outputs = [json.loads(r["body"]["messages"][-1]["content"]) for r in rows]
        assert all(out["engine"]["binary_sha256"] == digest(binary) for out in outputs)
        assert "root" in outputs[0]
        assert outputs[1]["candidates"][0]["uci"] == CASES[PILOT[1]]["candidate_move"]


@pytest.mark.parametrize("status", ["failed", "expired", "cancelled"])
def test_terminal_failures_keep_partial_results_and_cost(tmp_path, status):
    wire = Wire()

    def partial(method, url, headers, data):
        value = json.loads(wire(method, url, headers, data))
        if "results" in value:
            value.update(status=status, results=value["results"][:2])
        return json.dumps(value).encode()

    result = live.run(ROOT, **options(tmp_path, partial, models=[OPUS]))
    model = result["models"][OPUS]
    assert model["actual_usd"] == 0.02 and len(wire.posts) == 1
    arm = model["arms"]["no_engine"]
    assert not arm["complete"] and len(arm["rows"]) == 2 and len(arm["pending"]) == 8
    assert result["providers"]["openrouter"]["incomplete_reason"] == "batch_" + status


def test_stop_on_exact_cap_without_submitting_another_batch(tmp_path):
    wire = Wire()
    wire.router_cost = 0.75
    result = live.run(ROOT, **options(tmp_path, wire, models=[OPUS], openrouter_cap_usd=0.75))
    assert len(wire.posts) == 1
    assert result["providers"]["openrouter"]["stopped_by_cap"]
    assert not result["complete"]


def test_reject_overwriting_a_receipt_before_submitting(tmp_path):
    opts = options(tmp_path, pytest.fail)
    opts["output"].write_text("existing")
    with pytest.raises(FileExistsError):
        live.run(ROOT, **opts)
    assert opts["output"].read_text() == "existing"


def test_openai_error_file_id_is_ingested(tmp_path):
    wire = Wire()
    failed = set(PILOT[:2])

    def with_error_file(method, url, headers, data):
        no_engine = bool(wire.posts) and "tools" not in wire.posts[-1][1][0]["body"]
        if url == live.OPENAI + "/files/file-error/content":
            wire.downloads.append(url)
            rows = []
            for row in wire.rows():
                if row["custom_id"] in failed:
                    rows.append(
                        {
                            "custom_id": row["custom_id"],
                            "error": {"code": "server_error"},
                            "response": {
                                "status_code": 500,
                                "body": {"usage": wire.usage},
                            },
                        }
                    )
            return b"\n".join(json.dumps(row).encode() for row in rows)
        if url == live.OPENAI + "/files/file-output/content":
            wire.downloads.append(url)
            kept = [row for row in wire.rows() if not no_engine or row["custom_id"] not in failed]
            return b"\n".join(json.dumps(row).encode() for row in kept)
        raw = wire(method, url, headers, data)
        if method == "GET" and "/batches/" in url:
            value = json.loads(raw)
            if value.get("status") == "completed" and no_engine:
                value["error_file_id"] = "file-error"
                return json.dumps(value).encode()
        return raw

    result = live.run(
        ROOT, **options(tmp_path, with_error_file, models=[ASTRA], openrouter_cap_usd=None)
    )
    model = result["models"][ASTRA]
    first = model["batches"][0]
    assert live.OPENAI + "/files/file-error/content" in wire.downloads
    assert live.OPENAI + "/files/file-output/content" in wire.downloads
    assert first["failures"] == {PILOT[0]: "request_failed", PILOT[1]: "request_failed"}
    assert model["arms"]["no_engine"]["refusal_rate"] == 0.2
    assert result["complete"] and len(wire.posts) == 3


def test_post_submission_cap_overrun_halts_provider(tmp_path):
    wire = Wire()
    wire.router_cost = 0.72
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            models=[OPUS],
            openai_cap_usd=None,
            openrouter_cap_usd=0.71,
        ),
    )
    provider = result["providers"]["openrouter"]
    assert len(wire.posts) == 1
    assert not result["complete"] and provider["stopped_by_cap"]
    assert provider["incomplete_reason"] == "cap_overrun"
    assert provider["actual_usd"] == 0.72
    assert provider["actual_usd"] > provider["cap_usd"]


def test_cli_dry_run_arguments_and_exit_codes(keys, tmp_path, capsys):
    main = runpy.run_path(str(ROOT / "scripts/run_move_quality_live_v1.py"))["main"]
    output = tmp_path / "plan.json"
    assert (
        main(
            [
                "--pilot",
                "--offline-prices",
                "--model",
                ASTRA,
                "--output",
                str(output),
            ]
        )
        == 0
    )
    receipt = json.loads(output.read_text())
    printed = json.loads(capsys.readouterr().out)
    assert receipt == printed
    assert receipt["kind"] == "dry_run" and receipt["pilot"]
    assert receipt["case_ids"] == PILOT
    assert list(receipt["models"]) == [ASTRA]
    assert not keys
    with pytest.raises(SystemExit) as live_refused:
        main(["--live", "--pilot", "--offline-prices"])
    assert live_refused.value.code == 2
    with pytest.raises(SystemExit) as bad_model:
        main(["--model", "not-a-model"])
    assert bad_model.value.code == 2
    assert not keys


@pytest.mark.parametrize("status", ["failed", "expired", "cancelled"])
def test_terminal_batch_keeps_status_when_results_fetch_fails(tmp_path, status):
    wire = Wire()
    fetches = []

    def missing_results(method, url, headers, data):
        if method == "GET" and url.endswith("/results"):
            fetches.append(url)
            raise live.BatchHttpError(404)
        raw = wire(method, url, headers, data)
        if method == "GET" and "/batches/" in url:
            value = json.loads(raw)
            if value.get("status") == "completed":
                value["status"] = status
                value.pop("results", None)
                return json.dumps(value).encode()
        return raw

    result = live.run(
        ROOT,
        **options(tmp_path, missing_results, models=[OPUS], openai_cap_usd=None),
    )
    batch = result["models"][OPUS]["batches"][0]
    provider = result["providers"]["openrouter"]
    assert len(wire.posts) == 1 and fetches == [live.ROUTER + "/batches/batch-1/results"]
    assert batch["status"] == status
    assert batch["error"] == "batch_" + status
    assert batch["results_http_status"] == 404
    assert provider["incomplete_reason"] == "batch_" + status
    assert provider["unknown_cost_reservation_usd"] == 0
    assert batch["actual_usd"] == 0.02
    assert not result["complete"]
