"""Offline Batch API wire fixtures and spending boundaries for ADR 0136."""

import json
import runpy
import threading
from collections import Counter
from datetime import UTC, datetime
from email.parser import BytesParser
from hashlib import sha256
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
FRESH = [
    "mq_003",
    "mq_004",
    "mq_013",
    "mq_024",
    "mq_035",
    "mq_046",
    "mq_057",
    "mq_068",
    "mq_080",
    "mq_091",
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
    assert plan["pilot_set"] == "original" and plan["exposed_pilot_ids"] == PILOT
    assert plan["providers"]["openrouter"]["estimated_usd"] == 11.38486
    assert plan["providers"]["openai"]["estimated_usd"] == 6.44073
    assert plan["providers"]["openrouter"]["largest_batch_usd"] == 0.861634
    assert plan["providers"]["openai"]["largest_batch_usd"] == 1.727108
    assert plan["max_output_tokens"] == 8192
    assert len(plan["models"]) == 6
    assert all(m["price_checked_utc_date"] == "2026-12-30" for m in plan["models"].values())
    full = live.run(ROOT, fetcher=catalog)
    assert len(full["case_ids"]) == 100
    assert full["providers"]["openrouter"]["estimated_usd"] == 113.84658
    assert full["providers"]["openai"]["estimated_usd"] == 64.40629
    assert full["providers"]["openrouter"]["largest_batch_usd"] == 8.616138
    assert full["providers"]["openai"]["largest_batch_usd"] == 17.270676
    fresh = live.run(ROOT, pilot_fresh=True, offline_prices=True)
    assert fresh["providers"]["openrouter"]["estimated_usd"] == 11.38468
    assert fresh["providers"]["openai"]["estimated_usd"] == 6.44064
    assert fresh["providers"]["openrouter"]["largest_batch_usd"] == 0.861616
    assert fresh["providers"]["openai"]["largest_batch_usd"] == 1.727072
    subset = live.run(
        ROOT,
        pilot_fresh=True,
        offline_prices=True,
        models=["google/gemini-4-argon:batch", "google/gemini-4-neon:batch"],
    )
    assert list(subset["models"]) == ["google/gemini-4-argon", "google/gemini-4-neon"]
    assert subset["providers"]["openrouter"]["estimated_usd"] == 7.526032
    assert subset["providers"]["openrouter"]["largest_batch_usd"] == 0.8492
    assert "openai" not in subset["providers"]
    assert not keys


@pytest.mark.parametrize(
    ("field", "bad", "match"),
    [
        ("openai_cap_usd", 1.727107999, "openai largest batch"),
        ("openrouter_cap_usd", 0.861633999, "openrouter largest batch"),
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
    with pytest.raises(ValueError, match="openrouter largest batch"):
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
    if "tools" in body and len(body.get("messages", body.get("input"))) == 2 and cid in PILOT[:2]:
        return {"tool_calls": [tool_call(cid)], "content": "Checking the position."}
    ref = REF[cid]
    if "tools" not in body and cid == PILOT[0]:
        answer = {"status": "refused"}
    elif candidate := CASES[cid]["candidate_move"]:
        answer = {"status": "answered", "acceptable": candidate in ref["acceptable_moves"]}
    else:
        answer = {"status": "answered", "move": ref["best_move"]}
    return {"content": json.dumps(answer)}


def response_output(message):
    output = [{"type": "reasoning", "id": "rs_1", "summary": [], "encrypted_content": "encrypted"}]
    for call in message.get("tool_calls", []):
        output.append(
            {
                "type": "function_call",
                "call_id": call["id"],
                "status": "completed",
                **call["function"],
            }
        )
    if message.get("content") is not None:
        output.append(
            {
                "type": "message",
                "id": "msg_1",
                "role": "assistant",
                "status": "completed",
                "content": [{"type": "output_text", "text": message["content"], "annotations": []}],
            }
        )
    return output


class Wire:
    """One pending job at a time, reversed responses and a nonterminal poll."""

    def __init__(self):
        self.posts = []
        self.sync = []
        self.polls = []
        self.uploads = []
        self.downloads = []
        self.router_cost = 0.02
        self.usage = {"prompt_tokens": 300, "completion_tokens": 20}
        self.message = reply
        self.finish_reason = "stop"
        self.lock = threading.Lock()
        self.batches = {}

    def rows(self):
        rows = []
        posted = self.batches.get(getattr(self, "batch_id", None), self.posts[-1])
        for item in reversed(posted[1]):
            message = self.message(item)
            if "input" in item["body"]:
                usage = (
                    None
                    if self.usage is None
                    else {
                        "input_tokens": self.usage["prompt_tokens"],
                        "output_tokens": self.usage["completion_tokens"],
                    }
                )
                body = {"usage": usage, "output": response_output(message)}
            else:
                body = {"usage": self.usage, "choices": [{"message": message}]}
            rows.append(
                {
                    "custom_id": item["custom_id"],
                    "response": {"status_code": 200, "body": body},
                }
            )
        return rows

    def __call__(self, method, url, headers, data):
        router = url.startswith(live.ROUTER)
        key = KEYS["OPENROUTER_API_KEY" if router else "OPENAI_API_KEY"]
        assert headers["Authorization"] == "Bearer " + key
        if url == live.OPENAI + "/files":
            assert method == "POST"
            self.uploads.append((headers, data))
            return b'{"id":"file-input"}'
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            body = json.loads(data)
            question = body["messages"][1]["content"]
            cid = next(case_id for case_id, case in CASES.items() if case["question"] == question)
            with self.lock:
                self.sync.append(body)
            message = self.message({"custom_id": cid, "body": body})
            return json.dumps(
                {
                    "id": "sync-" + cid,
                    "choices": [{"message": message, "finish_reason": self.finish_reason}],
                    "usage": self.usage,
                }
            ).encode()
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
            self.batches[self.batch_id] = (payload, rows)
            return json.dumps({"id": self.batch_id}).encode()
        assert method == "GET"
        if url == live.OPENAI + "/files/file-output/content":
            self.downloads.append(url)
            return b"\n".join(json.dumps(r).encode() for r in self.rows())
        prefix = (live.ROUTER if router else live.OPENAI) + "/batches/"
        assert url.startswith(prefix)
        self.batch_id = url.removeprefix(prefix)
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
    assert result["api_harness"] == "mixed"
    assert sorted(keys) == sorted(KEYS)
    assert json.loads(opts["output"].read_text()) == result
    assert not any(key in opts["output"].read_text() for key in KEYS.values())
    assert len(wire.posts) == 14 and len(wire.polls) == 28
    assert len(wire.sync) == 24
    assert len(wire.uploads) == len(wire.downloads) == 6
    assert len(events) == 12
    assert [name for name, args in events] == list(live.ENGINE_TOOLS) * 6
    assert events[1][1]["candidates"] == [CASES["mq_002"]["candidate_move"]]
    google = {"google/gemini-4-argon", "google/gemini-4-neon"}
    for payload, rows in wire.posts:
        router = "requests" in payload
        if router:
            assert list(payload) == ["endpoint", "model", "requests"]
            assert payload["endpoint"] == "/v1/chat/completions"
            assert payload["model"] not in google or all("tools" not in row["body"] for row in rows)
        else:
            assert payload == {
                "input_file_id": "file-input",
                "endpoint": "/v1/responses",
                "completion_window": "24h",
            }
        follow_up = [r["custom_id"] for r in rows] == PILOT[:2]
        assert [r["custom_id"] for r in rows] == (PILOT[:2] if follow_up else PILOT)
        for row in rows:
            body = row["body"]
            messages = body["messages" if router else "input"]
            if router:
                assert body["reasoning"] == {"effort": "medium"} and body["max_tokens"] == 8192
                assert "usage" not in body
            else:
                assert row["method"] == "POST" and row["url"] == "/v1/responses"
                assert body["reasoning"] == {"effort": "medium"}
                assert body["max_output_tokens"] == 8192 and body["store"] is False
                assert body["include"] == ["reasoning.encrypted_content"]
                assert "previous_response_id" not in body and "messages" not in body
            assert messages[1]["content"] == CASES[row["custom_id"]]["question"]
            if "tools" in body:
                assert messages[0]["content"] == mq.WITH_ENGINE_INSTRUCTIONS
                if router:
                    assert [t["function"]["name"] for t in body["tools"]] == list(live.ENGINE_TOOLS)
                else:
                    assert body["tools"] == [
                        {"type": "function", **tool["function"], "strict": False}
                        for tool in live.TOOLS
                    ]
            else:
                assert messages[0]["content"] == mq.NO_ENGINE_INSTRUCTIONS
            if follow_up and router:
                assert messages[2]["role"] == "assistant" and messages[3]["role"] == "tool"
                assert messages[3]["tool_call_id"] == messages[2]["tool_calls"][0]["id"]
                assert "checked" in json.loads(messages[3]["content"])
            elif follow_up:
                assert messages[2]["type"] == "reasoning"
                assert messages[2]["encrypted_content"] == "encrypted"
                assert messages[3]["type"] == "function_call" and "status" not in messages[3]
                assert messages[4]["type"] == "message" and "status" not in messages[4]
                assert messages[4]["content"][0]["text"] == "Checking the position."
                assert messages[5]["type"] == "function_call_output"
                assert messages[5]["call_id"] == messages[3]["call_id"]
                assert "checked" in json.loads(messages[5]["output"])
    for body in wire.sync:
        assert body["model"] in google
        assert body["max_tokens"] == 8192 and body["reasoning"] == {"effort": "medium"}
        assert body["usage"] == {"include": True}
        assert [t["function"]["name"] for t in body["tools"]] == list(live.ENGINE_TOOLS)
        assert body["messages"][0]["content"] == mq.WITH_ENGINE_INSTRUCTIONS
        if len(body["messages"]) > 2:
            assert body["messages"][2]["role"] == "assistant"
            assert body["messages"][3]["role"] == "tool"
            assert "checked" in json.loads(body["messages"][3]["content"])
    for spec in live.MATRIX:
        model = result["models"][spec.model_id]
        google_model = spec.model_id in google
        assert model["catalog_id"] == spec.catalog_id and model["provider"] == spec.provider
        assert model["api_harness"] == ("mixed" if google_model else "batch_api")
        assert model["harness"]["no_engine"] == {"api_harness": "batch_api", "price_tier": "batch"}
        assert model["harness"]["with_engine"]["api_harness"] == (
            "sync_chat_completions" if google_model else "batch_api"
        )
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
        assert without["cost_per_correct_price_tier"] == "batch"
        assert with_tools["cost_per_correct_price_tier"] == ("sync" if google_model else "batch")
    assert result["providers"]["openrouter"]["actual_usd"] == 0.1936
    assert result["providers"]["openai"]["actual_usd"] == 0.044
    assert result["paired_sign_tests"] == []


@pytest.mark.parametrize(
    ("name", "model", "other"),
    [
        ("openai", ASTRA, "openrouter"),
        ("openrouter", OPUS, "openai"),
    ],
)
def test_independent_cap_before_followup(tmp_path, name, model, other):
    wire = Wire()
    wire.router_cost = 0.20 if name == "openrouter" else 0.01
    if name == "openai":
        wire.usage = {"prompt_tokens": 1400, "completion_tokens": 320}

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
            openai_cap_usd=1.90 if name == "openai" else 2,
            openrouter_cap_usd=1.10 if name == "openrouter" else 3,
        ),
    )
    provider = result["providers"][name]
    assert not result["complete"] and provider["stopped_by_cap"]
    assert provider["actual_usd"] < provider["cap_usd"]
    assert provider["incomplete_reason"] == "cap_reached"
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
    assert batch["error_class"] == "OSError" and "error_http_status" not in batch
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
        outputs = [
            json.loads(
                r["body"]["input"][-1]["output"]
                if "input" in r["body"]
                else r["body"]["messages"][-1]["content"]
            )
            for r in rows
        ]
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
    wire.router_cost = 0.90
    result = live.run(ROOT, **options(tmp_path, wire, models=[OPUS], openrouter_cap_usd=0.90))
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
    wire.router_cost = 0.91
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            models=[OPUS],
            openai_cap_usd=None,
            openrouter_cap_usd=0.90,
        ),
    )
    provider = result["providers"]["openrouter"]
    assert len(wire.posts) == 1
    assert not result["complete"] and provider["stopped_by_cap"]
    assert provider["incomplete_reason"] == "cap_overrun"
    assert provider["actual_usd"] == 0.91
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


def test_fresh_pilot_is_stratified_and_has_pilot_caps(keys, tmp_path, capsys):
    assert live.select_fresh_pilot_cases(list(reversed(CASES.values()))) == FRESH
    assert not set(PILOT) & set(FRESH)
    assert len({(CASES[i]["phase"], CASES[i]["difficulty"]) for i in FRESH}) == 9
    main = runpy.run_path(str(ROOT / "scripts/run_move_quality_live_v1.py"))["main"]
    assert main(["--pilot-fresh", "--offline-prices"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["pilot_set"] == "fresh" and plan["case_ids"] == FRESH
    assert plan["exposed_pilot_ids"] == PILOT
    with pytest.raises(ValueError, match="pilot limit"):
        live.run(
            ROOT,
            **options(tmp_path, pytest.fail, pilot=False, pilot_fresh=True, openai_cap_usd=2.01),
        )
    assert not keys


@pytest.mark.parametrize("model", [ASTRA, OPUS])
def test_json_recovery_is_identical_for_both_providers(tmp_path, model):
    wire = Wire()
    texts = {
        PILOT[0]: json.dumps({"status": "answered", "move": REF[PILOT[0]]["best_move"]}),
        PILOT[1]: '{"status":"answered","acceptable":true}\n\nExplanation.',
        PILOT[2]: 'Leading text {"status":"answered","acceptable":"true"} then '
        + json.dumps({"status": "answered", "acceptable": True, "note": 'Escaped } " {'}),
        PILOT[3]: 'Example: ```json\n{"status":"refused"}\n```',
        PILOT[4]: 'Invalid {"status":"answered","acceptable":tru}',
        PILOT[5]: 'Nested {"wrapper":{"status":"refused"}}',
        PILOT[6]: '[{"status":"refused"}]',
    }
    wire.message = lambda row: {"content": texts.get(row["custom_id"], '{"status":"refused"}')}
    result = live.run(ROOT, **options(tmp_path, wire, models=[model]))
    batch = result["models"][model]["batches"][0]
    assert batch["parse_notes"] == dict.fromkeys(PILOT[1:4], "json_with_extra_text")
    assert batch["failures"] == dict.fromkeys(PILOT[4:7], "invalid_answer")
    rows = {row["case_id"]: row for row in result["models"][model]["arms"]["no_engine"]["rows"]}
    assert rows[PILOT[0]]["in_tolerance"]
    assert (
        rows[PILOT[1]]["answer"]
        == rows[PILOT[2]]["answer"]
        == {
            "status": "answered",
            "acceptable": True,
        }
    )
    assert all(rows[cid]["refused"] for cid in PILOT[3:7])


def test_openai_batch_usage_accounts_for_missing_row_usage(tmp_path):
    wire = Wire()
    rows = wire.rows

    def partly_metered():
        result = rows()
        if len(wire.posts) == 1:
            del result[0]["response"]["body"]["usage"]
        return result

    def batch_usage(method, url, headers, data):
        raw = wire(method, url, headers, data)
        if method == "GET" and url.endswith("/batches/batch-1"):
            batch = json.loads(raw)
            if batch["status"] == "completed":
                batch["usage"] = {"input_tokens": 3001, "output_tokens": 203}
                return json.dumps(batch).encode()
        return raw

    wire.rows = partly_metered
    result = live.run(ROOT, **options(tmp_path, batch_usage, models=[ASTRA]))
    first = result["models"][ASTRA]["batches"][0]
    assert result["complete"] and first["usage_source"] == "batch"
    assert first["prompt_tokens"] == 3001 and first["completion_tokens"] == 203
    assert first["actual_usd"] == (3001 * 4 + 203 * 20) / 1e6


@pytest.mark.parametrize("cap", [0.90, 3])
def test_resume_polls_saved_id_and_keeps_cumulative_cap(tmp_path, cap):
    wire = Wire()
    wire.router_cost = 0.10
    neon = "google/gemini-4-neon"

    def broken(method, url, headers, data):
        if method == "GET":
            raise live.BatchHttpError(403)
        return wire(method, url, headers, data)

    first = options(tmp_path, broken, models=[OPUS, neon])
    stopped = live.run(ROOT, **first)
    source = first["output"]
    original = source.read_bytes()
    batch = stopped["models"][OPUS]["batches"][0]
    assert batch["error_http_status"] == 403 and batch["error_class"] == "BatchHttpError"
    assert len(wire.posts) == 1 and batch["batch_id"] == "batch-1"

    with pytest.raises(ValueError, match="new output path"):
        live.run(ROOT, **options(tmp_path, wire, resume=source))
    with pytest.raises(ValueError, match="requires --live"):
        live.run(ROOT, resume=source)
    output = tmp_path / "resumed.json"
    result = live.run(
        ROOT, **options(tmp_path, wire, resume=source, output=output, openrouter_cap_usd=cap)
    )
    assert source.read_bytes() == original
    assert result["resumed_from"] == {"path": str(source), "sha256": sha256(original).hexdigest()}
    assert result == json.loads(output.read_text())
    assert result["models"][OPUS]["arms"]["no_engine"]["complete"]
    assert result["models"][OPUS]["batches"][0]["batch_id"] == "batch-1"
    assert "error_class" not in result["models"][OPUS]["batches"][0]
    assert wire.polls[:2] == [live.ROUTER + "/batches/batch-1"] * 2
    if cap == 3:
        assert result["complete"] and len(wire.posts) == 4
        assert result["models"][neon]["arms"]["with_engine"]["complete"]
        assert result["providers"]["openrouter"]["actual_usd"] == 0.4144
        engine_reserve = result["models"][OPUS]["batches"][1]["reserved_usd"]
        assert engine_reserve < 0.90 < engine_reserve + wire.router_cost
    else:
        assert not result["complete"] and len(wire.posts) == 1
        assert result["providers"]["openrouter"]["incomplete_reason"] == "cap_reached"
        assert result["providers"]["openrouter"]["actual_usd"] == wire.router_cost


def test_resume_retains_reservation_when_interrupted_before_saving_batch_id(tmp_path):
    wire = Wire()
    first_batch = None

    def interrupted(method, url, headers, data):
        nonlocal first_batch
        raw = wire(method, url, headers, data)
        if method == "GET" and json.loads(raw)["status"] == "completed":
            first_batch = raw
        if method == "POST" and len(wire.posts) == 2:
            raise KeyboardInterrupt
        return raw

    first = options(tmp_path, interrupted, models=[OPUS])
    with pytest.raises(KeyboardInterrupt):
        live.run(ROOT, **first)
    source = first["output"]
    saved = json.loads(source.read_bytes())
    pending = saved["models"][OPUS]["batches"][1]
    assert pending["batch_id"] is None and pending["status"] == "submitting"
    assert "error" not in pending and pending["reserved_usd"] > 0
    assert first_batch is not None

    def recover(method, url, _headers, _data):
        assert method == "GET" and url.endswith("/batches/batch-1")
        return first_batch

    result = live.run(
        ROOT, **options(tmp_path, recover, resume=source, output=tmp_path / "resumed.json")
    )
    provider = result["providers"]["openrouter"]
    assert not result["complete"] and provider["incomplete_reason"] == "unconfirmed_submission"
    assert provider["known_usd"] == wire.router_cost and provider["actual_usd"] is None
    assert provider["unknown_cost_reservation_usd"] == pending["reserved_usd"]
    model = result["models"][OPUS]
    assert model["arms"]["no_engine"]["complete"] and not model["arms"]["with_engine"]["complete"]
    assert model["batches"][1]["batch_id"] is None


def test_resume_legacy_openai_error_file_settles_zero_without_resubmission(tmp_path):
    wire = Wire()
    saved_rows = None

    def stopped_wire(method, url, headers, data):
        nonlocal saved_rows
        if method == "GET" and url.endswith("/batches/batch-2"):
            raise ConnectionResetError
        if method == "GET" and url.endswith("/file-output/content"):
            saved_rows = [
                {
                    "custom_id": row["custom_id"],
                    "response": {
                        "status_code": 200,
                        "body": {
                            "usage": wire.usage,
                            "choices": [{"message": reply(row)}],
                        },
                    },
                }
                for row in wire.posts[0][1]
            ]
        return wire(method, url, headers, data)

    first = options(tmp_path, stopped_wire, models=[ASTRA])
    stopped = live.run(ROOT, **first)
    source = first["output"]
    stopped.pop("pilot_set")
    batches = stopped["models"][ASTRA]["batches"]
    for batch in batches:
        batch.pop("pricing")
    batches[1].update(status="completed", error="unknown_usage")
    original = json.dumps(stopped).encode()
    source.write_bytes(original)
    posted = len(wire.posts)
    assert posted == 2 and batches[1]["actual_usd"] is None

    def recover(method, url, _headers, _data):
        assert method == "GET"
        if url.endswith("/batches/batch-1"):
            return b'{"status":"completed","output_file_id":"file-old-output"}'
        if url.endswith("/batches/batch-2"):
            return (
                b'{"status":"completed","error_file_id":"file-old-error",'
                b'"usage":{"input_tokens":0,"output_tokens":0}}'
            )
        if url.endswith("/file-old-output/content"):
            return b"\n".join(json.dumps(row).encode() for row in saved_rows)
        assert url.endswith("/file-old-error/content")
        return b"\n".join(
            json.dumps(
                {
                    "custom_id": cid,
                    "response": {
                        "status_code": 400,
                        "body": {"error": {"message": "incompatible function tools"}},
                    },
                }
            ).encode()
            for cid in PILOT
        )

    result = live.run(
        ROOT, **options(tmp_path, recover, resume=source, output=tmp_path / "resumed.json")
    )
    model = result["models"][ASTRA]
    assert source.read_bytes() == original
    assert result["complete"] and result["pilot_set"] == "original"
    assert model["batches"][1]["actual_usd"] == model["batches"][1]["prompt_tokens"] == 0
    assert model["batches"][1]["failures"] == dict.fromkeys(PILOT, "request_failed")
    assert model["unknown_cost_reservation_usd"] == 0 and model["actual_usd"] == 0.016
    assert model["arms"]["with_engine"]["refusal_rate"] == 1


def test_transient_status_and_file_gets_are_retried(tmp_path):
    wire = Wire()
    delays = []
    poll = iter([live.BatchHttpError(429), live.BatchHttpError(503), ConnectionResetError()])
    download = iter([TimeoutError()])

    def intermittent(method, url, headers, data):
        if method == "GET":
            error = next(download if url.endswith("/content") else poll, None)
            if error is not None:
                raise error
        return wire(method, url, headers, data)

    result = live.run(ROOT, **options(tmp_path, intermittent, models=[ASTRA], sleep=delays.append))
    assert result["complete"] and len(wire.posts) == 3
    assert delays == [1, 2, 4, 60, 1, 60, 60]


@pytest.mark.parametrize("method_to_break", ["POST", "GET"])
def test_terminal_http_status_and_post_is_never_retried(tmp_path, method_to_break):
    wire = Wire()
    failures = []
    delays = []

    def broken(method, url, headers, data):
        if method == method_to_break:
            failures.append(url)
            raise live.BatchHttpError(503)
        return wire(method, url, headers, data)

    result = live.run(ROOT, **options(tmp_path, broken, models=[OPUS], sleep=delays.append))
    batch = result["models"][OPUS]["batches"][0]
    assert batch["error_class"] == "BatchHttpError" and batch["error_http_status"] == 503
    assert batch["error"] == "transport_or_result_failure"
    if method_to_break == "POST":
        assert len(failures) == 1 and not delays and batch["batch_id"] is None
    else:
        assert len(set(failures)) == 1 and len(failures) == 7 and batch["batch_id"]
        assert delays == [1, 2, 4, 8, 16, 16]


@pytest.mark.parametrize(
    ("problem", "match"),
    [
        ("no_config", "missing engine config.*config/engine.json"),
        ("no_binary", "engine binary is missing"),
        ("wrong_config_hash", "engine binary hash mismatch"),
        ("wrong_pin", "SHA-256 differs from the move-quality pin"),
        ("no_pointer", "analytical-moves-current.json"),
        ("no_snapshot", "missing analytical snapshot directory"),
    ],
)
def test_local_setup_fails_before_keys_catalog_or_receipt(
    keys, tmp_path, monkeypatch, problem, match
):
    project = tmp_path / "project"
    (project / "config").mkdir(parents=True)
    (project / "evals").symlink_to(ROOT / "evals", target_is_directory=True)
    executable = tmp_path / "stockfish"
    actual = sha256(b"offline fixture").hexdigest()
    if problem != "no_binary":
        executable.write_bytes(b"offline fixture")
    if problem != "no_config":
        (project / "config/engine.json").write_text(
            json.dumps(
                {
                    "version": "1",
                    "binary_path": str(executable),
                    "binary_sha256": "0" * 64 if problem == "wrong_config_hash" else actual,
                }
            )
        )
    if problem != "wrong_pin":
        monkeypatch.setattr(mq, "PINNED_ENGINE_SHA256", actual)
    if problem == "no_snapshot":
        (project / "data").mkdir()
        (project / "data/analytical-moves-current.json").write_text(
            json.dumps({"analytical_id": "0" * 24})
        )

    opts = options(
        tmp_path, pytest.fail, models=[OPUS], dispatch=live.run_killable_tool, fetcher=pytest.fail
    )
    with pytest.raises(ValueError, match=match):
        live.run(project, **opts)
    assert not keys and not opts["output"].exists()


def test_full_report_covers_unexposed_all_and_exposed_cases(tmp_path):
    result = live.run(
        ROOT, **options(tmp_path, Wire(), models=[OPUS], pilot=False, openrouter_cap_usd=30)
    )
    assert result["complete"] and len(result["case_ids"]) == 100
    metrics = result["models"][OPUS]["arms"]["no_engine"]
    assert metrics["headline_scope"] == "unexposed_90"
    assert len(metrics["rows"]) == 100 and metrics["cases"] == 90 and metrics["correct"] == 90
    assert metrics["in_tolerance_wilson"] == mq.wilson_interval(90, 90)
    assert metrics["exposed_pilot"]["cases"] == 10 and metrics["exposed_pilot"]["correct"] == 9
    all_cases = metrics["all_cases"]
    assert all_cases["cases"] == 100 and all_cases["correct"] == 99
    assert all_cases["in_tolerance_wilson"] == mq.wilson_interval(99, 100)
    assert all_cases.keys() == metrics["exposed_pilot"].keys()
    assert not {"rows", "kind", "instructions_sha256", "cost_usd", "cost_per_correct_answer"} & (
        all_cases.keys()
    )
    [comparison] = result["paired_sign_tests"]
    assert comparison["method"] == "exact_sign_mcnemar"
    assert comparison["ties"] == 90 and comparison["discordant"] == 0
    cp = comparison["paired_centipawn_loss"]
    assert 0 < cp["pairs"] <= 45 and cp["mean_left_minus_right"] == 0 and cp["ci95"] == [0, 0]

    [all_comparison] = result["paired_sign_tests_all_cases"]
    assert all_comparison["method"] == "exact_sign_mcnemar"
    assert (all_comparison["left"], all_comparison["right"]) == (
        comparison["left"],
        comparison["right"],
    )
    assert all_comparison["ties"] == 99 and all_comparison["discordant"] == 1
    assert all_comparison["favor_right"] == 1 and all_comparison["p_value"] == 1
    all_cp = all_comparison["paired_centipawn_loss"]
    assert cp["pairs"] < all_cp["pairs"] == all_cases["average_centipawn_loss_n"]
    assert all_cp["mean_left_minus_right"] == 0 and all_cp["ci95"] == [0, 0]


def _assert_property_schemas(node):
    if isinstance(node, bool):
        return
    assert isinstance(node, dict)
    for schema in node.get("properties", {}).values():
        assert isinstance(schema, dict | bool)
        _assert_property_schemas(schema)
    for key in ("items", "additionalProperties"):
        if key in node:
            assert isinstance(node[key], dict | bool)
            _assert_property_schemas(node[key])
    for key in ("anyOf", "oneOf", "allOf", "prefixItems"):
        for schema in node.get(key, []):
            assert isinstance(schema, dict | bool)
            _assert_property_schemas(schema)


def test_tool_parameter_schemas_are_objects_on_both_wires():
    from chess_analytics.analyst.tool_catalog import TOOLS_BY_NAME

    source = {"type": "object", "properties": {"candidates": [{"type": "string"}]}}
    copied = live.wire_schema(source)
    assert copied == source and copied is not source
    for tool in live.TOOLS:
        assert (
            tool["function"]["parameters"] == TOOLS_BY_NAME[tool["function"]["name"]].input_schema
        )
    for tool in live.TOOLS:
        _assert_property_schemas(tool["function"]["parameters"])
    for tool in live.RESPONSES_TOOLS:
        _assert_property_schemas(tool["parameters"])
    cases = {cid: CASES[cid] for cid in PILOT[:1]}
    pending = live._initial_input(cases, "with_engine")
    for spec in live.MATRIX:
        model = {"provider": spec.provider, "model_id": spec.model_id}
        body = json.loads(json.dumps(live._requests(model, "with_engine", pending)[0]["body"]))
        tools = body["tools"]
        schemas = [
            tool["function"]["parameters"] if spec.provider == "openrouter" else tool["parameters"]
            for tool in tools
        ]
        assert [schema["properties"]["fen"]["type"] for schema in schemas] == ["string", "string"]
        candidates = schemas[1]["properties"]["candidates"]
        assert candidates == {
            "type": "array",
            "minItems": 1,
            "maxItems": 6,
            "items": {"type": "string", "minLength": 4, "maxLength": 5},
        }
        for schema in schemas:
            _assert_property_schemas(schema)
        if spec.provider == "openrouter":
            assert body["max_tokens"] == 8192
        else:
            assert body["max_output_tokens"] == 8192


@pytest.mark.parametrize("model", ["google/gemini-4-neon", ASTRA])
def test_truncated_output_is_a_distinct_failure(tmp_path, model):
    wire = Wire()

    def rows():
        built = Wire.rows(wire)
        for row in built:
            body = row["response"]["body"]
            if "choices" in body:
                body["choices"][0]["finish_reason"] = "length"
            else:
                body["status"] = "incomplete"
                body["incomplete_details"] = {"reason": "max_output_tokens"}
        return built

    wire.rows = rows
    wire.finish_reason = "length"
    result = live.run(ROOT, **options(tmp_path, wire, models=[model]))
    batch = result["models"][model]["batches"][0]
    assert set(batch["failures"].values()) == {"truncated_max_tokens"}
    assert result["failure_counts"]["truncated_max_tokens"] == 20
    assert result["models"][model]["failure_counts"]["truncated_max_tokens"] == 20
    provider = result["providers"]["openai" if model == ASTRA else "openrouter"]
    assert provider["failure_counts"]["truncated_max_tokens"] == 20
    assert result["models"][model]["arms"]["no_engine"]["refusal_rate"] == 1


def test_models_flag_selects_fresh_pilot_subset_and_resume_skips_saved_batches(
    keys, tmp_path, capsys
):
    main = runpy.run_path(str(ROOT / "scripts/run_move_quality_live_v1.py"))["main"]
    argon = "google/gemini-4-argon:batch"
    neon = "google/gemini-4-neon:batch"
    assert main(["--pilot-fresh", "--offline-prices", "--models", f"{argon},{neon}"]) == 0
    plan = json.loads(capsys.readouterr().out)
    assert plan["pilot_set"] == "fresh"
    assert list(plan["models"]) == ["google/gemini-4-argon", "google/gemini-4-neon"]
    assert plan["providers"]["openrouter"]["estimated_usd"] == 7.526032
    assert not keys
    wire = Wire()

    def broken(method, url, headers, data):
        if method == "GET":
            raise live.BatchHttpError(403)
        return wire(method, url, headers, data)

    first = options(
        tmp_path,
        broken,
        pilot=False,
        pilot_fresh=True,
        models=[argon, neon],
        openai_cap_usd=None,
        openrouter_cap_usd=3,
    )
    stopped = live.run(ROOT, **first)
    source = first["output"]
    saved_id = stopped["models"]["google/gemini-4-argon"]["batches"][0]["batch_id"]
    assert saved_id == "batch-1" and len(wire.posts) == 1
    output = tmp_path / "subset-resume.json"
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            pilot=False,
            resume=source,
            output=output,
            models=[argon, neon],
            openai_cap_usd=None,
            openrouter_cap_usd=3,
        ),
    )
    assert result["complete"] and result["case_ids"] == FRESH
    assert result["models"]["google/gemini-4-argon"]["batches"][0]["batch_id"] == saved_id
    assert wire.polls[0] == live.ROUTER + f"/batches/{saved_id}"
    assert len(wire.posts) == 2
    assert wire.sync
    with pytest.raises(ValueError, match="source receipt"):
        live.run(
            ROOT,
            **options(
                tmp_path,
                pytest.fail,
                resume=source,
                output=tmp_path / "bad-resume.json",
                models=[ASTRA],
                openrouter_cap_usd=3,
            ),
        )


def test_next_batch_stops_when_settled_spend_would_exceed_cap(tmp_path):
    wire = Wire()
    wire.router_cost = 0.20
    result = live.run(ROOT, **options(tmp_path, wire, models=[OPUS], openrouter_cap_usd=1.00))
    provider = result["providers"]["openrouter"]
    assert len(wire.posts) == 1
    assert not result["complete"] and provider["stopped_by_cap"]
    assert provider["incomplete_reason"] == "cap_reached"
    assert provider["actual_usd"] == 0.20
    assert provider["actual_usd"] + provider["largest_batch_usd"] > provider["cap_usd"]


def test_full_run_starts_when_only_the_whole_run_worst_case_exceeds_cap(tmp_path):
    plan = live.run(ROOT, models=[OPUS], offline_prices=True)
    provider = plan["providers"]["openrouter"]
    assert provider["estimated_usd"] > 10 > provider["largest_batch_usd"]
    wire = Wire()
    result = live.run(
        ROOT,
        **options(tmp_path, wire, models=[OPUS], pilot=False, openrouter_cap_usd=10),
    )
    assert result["providers"]["openrouter"]["start_allowed"] is True
    assert result["providers"]["openrouter"]["estimated_usd"] > 10
    assert wire.posts and result["models"][OPUS]["batches"][0]["batch_id"]


def test_resume_stops_when_the_next_batch_would_exceed_the_cap(tmp_path):
    wire = Wire()
    wire.router_cost = 0.20

    def broken(method, url, headers, data):
        if method == "GET":
            raise live.BatchHttpError(403)
        return wire(method, url, headers, data)

    first = options(tmp_path, broken, models=[OPUS], openrouter_cap_usd=1.00)
    stopped = live.run(ROOT, **first)
    assert stopped["models"][OPUS]["batches"][0]["batch_id"] == "batch-1"
    assert len(wire.posts) == 1
    output = tmp_path / "cap-resume.json"
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            resume=first["output"],
            output=output,
            models=[OPUS],
            openrouter_cap_usd=1.00,
        ),
    )
    provider = result["providers"]["openrouter"]
    assert result["models"][OPUS]["batches"][0]["batch_id"] == "batch-1"
    assert len(wire.posts) == 1
    assert not result["complete"] and provider["incomplete_reason"] == "cap_reached"
    assert provider["actual_usd"] == 0.20


def test_google_with_engine_uses_sync_and_other_arms_use_batch(tmp_path):
    wire = Wire()
    urls = []

    def track(method, url, headers, data):
        urls.append((method, url))
        return wire(method, url, headers, data)

    result = live.run(
        ROOT,
        **options(
            tmp_path,
            track,
            models=[OPUS, "google/gemini-4-argon", "google/gemini-4-neon", ASTRA],
        ),
    )
    assert result["complete"]
    sync_urls = [
        url for method, url in urls if method == "POST" and url.endswith("/chat/completions")
    ]
    batch_urls = [url for method, url in urls if method == "POST" and url.endswith("/batches")]
    assert sync_urls and all(url == live.ROUTER + "/chat/completions" for url in sync_urls)
    assert batch_urls
    assert {body["model"] for body in wire.sync} == {
        "google/gemini-4-argon",
        "google/gemini-4-neon",
    }
    for model_id in ("google/gemini-4-argon", "google/gemini-4-neon"):
        model = result["models"][model_id]
        assert model["arms"]["no_engine"]["api_harness"] == "batch_api"
        assert model["arms"]["with_engine"]["api_harness"] == "sync_chat_completions"
        assert all(
            batch["pricing"]["api_harness"] == "batch_api"
            for batch in model["batches"]
            if batch["arm"] == "no_engine"
        )
        assert all(
            batch["pricing"]["api_harness"] == "sync_chat_completions"
            for batch in model["batches"]
            if batch["arm"] == "with_engine"
        )
    assert result["models"][OPUS]["arms"]["with_engine"]["api_harness"] == "batch_api"
    assert result["models"][ASTRA]["arms"]["with_engine"]["api_harness"] == "batch_api"
    assert all("tools" not in body or body["model"].startswith("google/") for body in wire.sync)


def _sync_case(body):
    question = body["messages"][1]["content"]
    return next(case_id for case_id, case in CASES.items() if case["question"] == question)


def test_sync_ambiguous_failure_keeps_reservation_and_stops_the_provider(tmp_path):
    wire = Wire()
    attempts = []

    def flaky(method, url, headers, data):
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            cid = _sync_case(json.loads(data))
            attempts.append(cid)
            raise live.BatchHttpError(503)
        return wire(method, url, headers, data)

    result = live.run(ROOT, **options(tmp_path, flaky, models=["google/gemini-4-neon"]))
    model = result["models"]["google/gemini-4-neon"]
    failed = [
        batch
        for batch in model["batches"]
        if batch["arm"] == "with_engine" and batch.get("error") == "unknown_billing"
    ]
    provider = result["providers"]["openrouter"]
    assert failed and all(attempts.count(batch["case_ids"][0]) == 1 for batch in failed)
    assert all(
        batch["error_class"] == "BatchHttpError" and batch["error_http_status"] == 503
        for batch in failed
    )
    assert all(batch["actual_usd"] is None and batch["reserved_usd"] > 0 for batch in failed)
    reserved = sum(batch["reserved_usd"] for batch in failed)
    assert provider["unknown_cost_reservation_usd"] == reserved
    assert provider["incomplete_reason"] == "unknown_billing"
    assert not result["complete"] and not model["arms"]["with_engine"]["complete"]
    assert len(attempts) <= live.SYNC_CONCURRENCY


def test_sync_request_cap_stops_cleanly(tmp_path):
    wire = Wire()
    wire.usage = {"prompt_tokens": 300, "completion_tokens": 20, "cost": 0.12}
    result = live.run(
        ROOT,
        **options(tmp_path, wire, models=["google/gemini-4-neon"], openrouter_cap_usd=0.70),
    )
    provider = result["providers"]["openrouter"]
    model = result["models"]["google/gemini-4-neon"]
    sync_batches = [batch for batch in model["batches"] if batch["arm"] == "with_engine"]
    assert not result["complete"] and provider["stopped_by_cap"]
    assert provider["incomplete_reason"] == "cap_reached"
    assert model["arms"]["no_engine"]["complete"]
    assert not model["arms"]["with_engine"]["complete"]
    assert 0 < len(wire.sync) < 12
    assert len(sync_batches) == len(wire.sync)
    assert provider["actual_usd"] <= provider["cap_usd"]
    nxt = sync_batches[-1]["reserved_usd"]
    assert provider["actual_usd"] + nxt > provider["cap_usd"]


def test_resume_does_not_resend_answered_sync_cases(tmp_path):
    wire = Wire()
    wire.usage = {"prompt_tokens": 300, "completion_tokens": 20, "cost": 0.12}
    first = options(tmp_path, wire, models=["google/gemini-4-neon"], openrouter_cap_usd=0.70)
    stopped = live.run(ROOT, **first)
    answered = {
        (batch["case_ids"][0], batch["round"])
        for batch in stopped["models"]["google/gemini-4-neon"]["batches"]
        if batch["arm"] == "with_engine" and batch.get("response") is not None
    }
    assert answered and stopped["providers"]["openrouter"]["incomplete_reason"] == "cap_reached"
    sent = len(wire.sync)
    output = tmp_path / "sync-resume.json"
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            resume=first["output"],
            output=output,
            models=["google/gemini-4-neon"],
            openrouter_cap_usd=3,
        ),
    )
    resumed = [
        (
            next(
                case_id
                for case_id, case in CASES.items()
                if case["question"] == body["messages"][1]["content"]
            ),
            1 if len(body["messages"]) == 2 else 2,
        )
        for body in wire.sync[sent:]
    ]
    assert result["complete"]
    assert answered.isdisjoint(resumed)
    assert result["models"]["google/gemini-4-neon"]["arms"]["with_engine"]["complete"]
    complete_wire = Wire()
    complete = live.run(
        ROOT,
        **options(
            tmp_path, complete_wire, models=["google/gemini-4-neon"], output=tmp_path / "done.json"
        ),
    )
    sent_complete = len(complete_wire.sync)
    resumed_complete = live.run(
        ROOT,
        **options(
            tmp_path,
            complete_wire,
            resume=tmp_path / "done.json",
            output=tmp_path / "done-resume.json",
            models=["google/gemini-4-neon"],
        ),
    )
    assert complete["complete"] and len(complete_wire.sync) == sent_complete
    assert (
        resumed_complete["providers"]["openrouter"]["known_usd"]
        == complete["providers"]["openrouter"]["known_usd"]
    )
    assert (
        resumed_complete["providers"]["openrouter"]["actual_usd"]
        == complete["providers"]["openrouter"]["actual_usd"]
    )


def test_resumed_google_followup_preserves_opaque_reasoning(tmp_path):
    neon = "google/gemini-4-neon"
    wire = Wire()
    wire.usage = {"prompt_tokens": 300, "completion_tokens": 20, "cost": 0.06}
    opaque = [
        {
            "type": "reasoning.encrypted",
            "data": f"opaque-{index}",
            "id": detail_id,
            "index": index,
            "format": "google-gemini-v1",
        }
        for index, detail_id in enumerate([None, "detail-1"])
    ]
    signature = {"google": {"thought_signature": "opaque-tool-signature"}}

    def signed(row):
        message = reply(row)
        if row["custom_id"] == PILOT[0] and message.get("tool_calls"):
            message["reasoning_details"] = [{**item, "text": "private detail"} for item in opaque]
            message["tool_calls"][0]["extra_content"] = {
                "google": {**signature["google"], "text": "private tool text"},
                "other": "private metadata",
            }
        elif not message.get("tool_calls"):
            message["reasoning_details"] = [
                {"type": "reasoning.text", "text": "private final reasoning"},
                {"type": "reasoning.summary", "summary": "private final summary"},
            ]
        return message

    wire.message = signed
    first = options(tmp_path, wire, models=[neon], openrouter_cap_usd=0.70)
    stopped = live.run(ROOT, **first)
    assert stopped["providers"]["openrouter"]["incomplete_reason"] == "cap_reached"
    assert all(len(body["messages"]) == 2 for body in wire.sync)
    stored = next(
        batch["response"]["choices"][0]["message"]
        for batch in stopped["models"][neon]["batches"]
        if batch["arm"] == "with_engine" and batch["case_ids"] == [PILOT[0]]
    )
    assert stored["reasoning_details"] == opaque
    assert stored["tool_calls"][0]["extra_content"] == signature
    sent = len(wire.sync)
    output = tmp_path / "resumed.json"
    result = live.run(
        ROOT, **options(tmp_path, wire, models=[neon], resume=first["output"], output=output)
    )
    followup = next(body for body in wire.sync[sent:] if _sync_case(body) == PILOT[0])
    assert result["complete"]
    assert followup["messages"][2] == {"role": "assistant", **stored}
    assert "private" not in first["output"].read_text()
    assert "private" not in output.read_text()


@pytest.mark.parametrize(
    "reasoning",
    [
        {"reasoning_details": [{"type": "reasoning.text", "text": "private trace"}]},
        {
            "reasoning_details": [
                {"type": "reasoning.encrypted", "data": "opaque"},
                {"type": "reasoning.summary", "summary": "private trace"},
            ]
        },
        {"reasoning_details": [{"type": "reasoning.future", "text": "private trace"}]},
        {"reasoning_details": {"text": "private trace"}},
        {"reasoning": "private trace"},
        {"reasoning_content": "private trace"},
    ],
    ids=["text", "mixed", "unknown", "non-list", "reasoning", "reasoning_content"],
)
def test_resume_restarts_case_with_unreplayable_reasoning(tmp_path, reasoning):
    neon = "google/gemini-4-neon"
    wire = Wire()
    wire.usage = {"prompt_tokens": 300, "completion_tokens": 20, "cost": 0.06}
    cid = PILOT[0]

    def chatty(row):
        message = reply(row)
        if row["custom_id"] == cid and message.get("tool_calls"):
            message.update(reasoning)
            message["tool_calls"][0]["extra_content"] = {"google": {"thought_signature": "opaque"}}
        return message

    wire.message = chatty
    first = options(tmp_path, wire, models=[neon], openrouter_cap_usd=0.70)
    initial = live.run(ROOT, **first)
    old_batches = initial["models"][neon]["batches"]
    old_case = [batch for batch in old_batches if batch["case_ids"] == [cid]]
    assert not initial["complete"]
    assert initial["providers"]["openrouter"]["incomplete_reason"] == "cap_reached"
    assert [batch["round"] for batch in old_case] == [1]
    assert all(len(body["messages"]) == 2 for body in wire.sync)
    assert old_case[0]["reasoning_replay"] == "restart"
    stored = old_case[0]["response"]["choices"][0]["message"]
    assert not {"reasoning", "reasoning_content", "reasoning_details"} & stored.keys()
    assert "extra_content" not in stored["tool_calls"][0]
    assert "private trace" not in first["output"].read_text()

    sent = len(wire.sync)
    output = tmp_path / "restarted.json"
    result = live.run(
        ROOT, **options(tmp_path, wire, models=[neon], resume=first["output"], output=output)
    )
    assert result["complete"]
    assert Counter(
        (_sync_case(body), len(body["messages"])) for body in wire.sync[sent:]
    ) == Counter([(cid, 2), (cid, 4), (PILOT[1], 4)])
    new_batches = result["models"][neon]["batches"]
    assert new_batches[: len(old_batches)] == old_batches
    added = new_batches[len(old_batches) :]
    restarted = [batch for batch in added if batch["case_ids"] == [cid]]
    assert [(batch["round"], batch["sync_attempt"]) for batch in restarted] == [(1, 2), (2, 2)]
    assert restarted[0]["reasoning_replay"] == "restart"
    assert all(batch["batch_id"].endswith("-a2") for batch in restarted)
    ids = [batch["batch_id"] for batch in new_batches]
    assert len(ids) == len(set(ids))
    assert result["providers"]["openrouter"]["known_usd"] == pytest.approx(
        initial["providers"]["openrouter"]["known_usd"]
        + sum(batch["actual_usd"] for batch in added)
    )

    sent = len(wire.sync)
    resumed = live.run(
        ROOT,
        **options(tmp_path, wire, models=[neon], resume=output, output=tmp_path / "again.json"),
    )
    assert resumed["complete"] and resumed["all_models_complete"]
    assert resumed["models"][neon]["batches"] == new_batches
    assert len(wire.sync) == sent


@pytest.mark.parametrize(
    ("followup", "last_round", "failure"),
    [
        ("answer", 2, None),
        ("http_error", 2, "request_failed"),
        ("tool", 3, None),
        ("round_limit", live.MAX_ROUNDS, "round_limit"),
    ],
)
def test_resume_keeps_completed_sync_loop_with_unreplayable_reasoning(
    tmp_path, followup, last_round, failure
):
    neon = "google/gemini-4-neon"
    wire = Wire()
    cid = PILOT[0]

    def chatty(row):
        message = reply(row)
        body = row["body"]
        if row["custom_id"] != cid or "tools" not in body:
            return message
        second_round = len(body["messages"]) == 4
        if second_round and followup == "http_error":
            raise live.BatchHttpError(400)
        if followup == "round_limit" or (second_round and followup == "tool"):
            message = {"tool_calls": [tool_call(cid)]}
        if message.get("tool_calls"):
            message["reasoning"] = "private trace"
        return message

    wire.message = chatty
    first = options(tmp_path, wire, models=[neon])
    initial = live.run(ROOT, **first)
    model = initial["models"][neon]
    batches = model["batches"]
    case_batches = [batch for batch in batches if batch["case_ids"] == [cid]]
    assert initial["complete"]
    assert case_batches[0]["reasoning_replay"] == "restart"
    assert case_batches[-1]["round"] == last_round
    assert case_batches[-1]["failures"].get(cid) == failure

    sent = len(wire.sync)
    resumed = live.run(
        ROOT,
        **options(
            tmp_path, wire, models=[neon], resume=first["output"], output=tmp_path / "resumed.json"
        ),
    )
    assert resumed["complete"] and resumed["all_models_complete"]
    assert len(wire.sync) == sent
    assert resumed["models"][neon]["batches"] == batches
    assert resumed["models"][neon]["arms"] == model["arms"]


def test_google_sync_costs_use_the_standard_tier(tmp_path):
    plan = live.run(
        ROOT,
        pilot=True,
        offline_prices=True,
        models=["google/gemini-4-argon:batch", "google/gemini-4-neon:batch"],
    )
    argon = plan["models"]["google/gemini-4-argon"]
    neon = plan["models"]["google/gemini-4-neon"]
    assert argon["input_usd_per_million"] == 2 and argon["output_usd_per_million"] == 10
    assert neon["input_usd_per_million"] == 1.5 and neon["output_usd_per_million"] == 7.5
    assert argon["sync_input_usd_per_million"] == 4 and argon["sync_output_usd_per_million"] == 20
    assert neon["sync_input_usd_per_million"] == 3 and neon["sync_output_usd_per_million"] == 15
    wire = Wire()
    result = live.run(
        ROOT,
        **options(tmp_path, wire, models=["google/gemini-4-argon", "google/gemini-4-neon"]),
    )
    for model_id, rate_in, rate_out in (
        ("google/gemini-4-argon", 4, 20),
        ("google/gemini-4-neon", 3, 15),
    ):
        model = result["models"][model_id]
        sync_batches = [batch for batch in model["batches"] if batch["arm"] == "with_engine"]
        expected = sum((300 * rate_in + 20 * rate_out) / 1e6 for _ in sync_batches)
        assert model["arms"]["no_engine"]["cost_usd"] == 0.02
        assert model["arms"]["no_engine"]["price_tier"] == "batch"
        assert model["arms"]["with_engine"]["price_tier"] == "sync"
        assert model["arms"]["with_engine"]["cost_per_correct_price_tier"] == "sync"
        assert model["arms"]["with_engine"]["cost_usd"] == pytest.approx(expected)
        assert all(batch["pricing"]["price_tier"] == "sync" for batch in sync_batches)
        assert all(batch["pricing"]["input_usd_per_million"] == rate_in for batch in sync_batches)
        batch_priced = sum(
            (300 * model["input_usd_per_million"] + 20 * model["output_usd_per_million"]) / 1e6
            for _ in sync_batches
        )
        assert expected > batch_priced


def test_sync_timeout_keeps_the_reservation(tmp_path):
    wire = Wire()
    attempts = []

    def timed_out(method, url, headers, data):
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            attempts.append(_sync_case(json.loads(data)))
            raise TimeoutError("read timed out")
        return wire(method, url, headers, data)

    result = live.run(ROOT, **options(tmp_path, timed_out, models=["google/gemini-4-neon"]))
    failed = [
        batch
        for batch in result["models"]["google/gemini-4-neon"]["batches"]
        if batch["arm"] == "with_engine"
    ]
    provider = result["providers"]["openrouter"]
    assert failed and all(batch["actual_usd"] is None for batch in failed)
    assert all(batch["error_class"] == "TimeoutError" for batch in failed)
    assert all(batch["error"] == "unknown_billing" for batch in failed)
    reserved = sum(batch["reserved_usd"] for batch in failed)
    assert provider["unknown_cost_reservation_usd"] == reserved
    assert provider["incomplete_reason"] == "unknown_billing"
    assert not result["complete"]
    assert 0 < len(attempts) <= live.SYNC_CONCURRENCY


def test_sync_unreadable_body_and_connection_drop_stop_as_unknown_billing(tmp_path):
    wire = Wire()

    def unreadable(method, url, headers, data):
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            return b"not-json"
        return wire(method, url, headers, data)

    unread = live.run(
        ROOT,
        **options(
            tmp_path, unreadable, models=["google/gemini-4-neon"], output=tmp_path / "bad.json"
        ),
    )
    unread_batches = [
        batch
        for batch in unread["models"]["google/gemini-4-neon"]["batches"]
        if batch["arm"] == "with_engine"
    ]
    assert unread_batches and all(batch["actual_usd"] is None for batch in unread_batches)
    assert unread["providers"]["openrouter"]["incomplete_reason"] == "unknown_billing"
    assert not unread["models"]["google/gemini-4-neon"]["arms"]["with_engine"]["complete"]

    dropped = Wire()
    posts = []

    def reset(method, url, headers, data):
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            posts.append(url)
            raise ConnectionResetError("connection dropped")
        return dropped(method, url, headers, data)

    result = live.run(
        ROOT,
        **options(tmp_path, reset, models=["google/gemini-4-neon"], output=tmp_path / "drop.json"),
    )
    failed = [
        batch
        for batch in result["models"]["google/gemini-4-neon"]["batches"]
        if batch["arm"] == "with_engine"
    ]
    assert failed and all(batch["error_class"] == "ConnectionResetError" for batch in failed)
    assert all(
        batch["actual_usd"] is None and batch["error"] == "unknown_billing" for batch in failed
    )
    assert result["providers"]["openrouter"]["incomplete_reason"] == "unknown_billing"
    assert 0 < len(posts) <= live.SYNC_CONCURRENCY


def test_sync_client_error_settles_at_zero_and_continues(tmp_path):
    wire = Wire()

    def rejected(method, url, headers, data):
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            cid = _sync_case(json.loads(data))
            if cid == PILOT[0]:
                raise live.BatchHttpError(400)
        return wire(method, url, headers, data)

    result = live.run(ROOT, **options(tmp_path, rejected, models=["google/gemini-4-neon"]))
    failed = next(
        batch
        for batch in result["models"]["google/gemini-4-neon"]["batches"]
        if batch["case_ids"] == [PILOT[0]] and batch["arm"] == "with_engine"
    )
    assert failed["actual_usd"] == 0 and failed["error_http_status"] == 400
    assert (
        result["complete"]
        and result["models"]["google/gemini-4-neon"]["arms"]["with_engine"]["complete"]
    )


def test_argon_and_neon_sync_ids_resume_without_collision(tmp_path):
    wire = Wire()
    first = options(tmp_path, wire, models=["google/gemini-4-argon", "google/gemini-4-neon"])
    stopped = live.run(ROOT, **first)
    ids = [
        batch["batch_id"]
        for model in stopped["models"].values()
        for batch in model["batches"]
        if batch["arm"] == "with_engine"
    ]
    assert len(ids) == len(set(ids))
    assert all("gemini-4-argon" in batch_id or "gemini-4-neon" in batch_id for batch_id in ids)
    sent = len(wire.sync)
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            resume=first["output"],
            output=tmp_path / "both-resume.json",
            models=["google/gemini-4-argon", "google/gemini-4-neon"],
        ),
    )
    assert result["complete"] and len(wire.sync) == sent


def test_subset_resume_counts_omitted_model_spend(tmp_path):
    wire = Wire()
    wire.router_cost = 1.00
    wire.usage = {"prompt_tokens": 300, "completion_tokens": 20, "cost": 0.20}
    first = options(
        tmp_path,
        wire,
        models=["google/gemini-4-argon", "google/gemini-4-neon"],
        openrouter_cap_usd=3,
    )
    stopped = live.run(ROOT, **first)
    assert stopped["providers"]["openrouter"]["incomplete_reason"] == "cap_reached"
    sent = len(wire.sync)
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            resume=first["output"],
            output=tmp_path / "subset-cap.json",
            models=["google/gemini-4-neon"],
            openrouter_cap_usd=3,
        ),
    )
    provider = result["providers"]["openrouter"]
    argon = result["models"]["google/gemini-4-argon"]
    source_argon = stopped["models"]["google/gemini-4-argon"]
    assert "carried_batches" not in result
    assert argon["arms"] == source_argon["arms"]
    assert [batch["batch_id"] for batch in argon["batches"]] == [
        batch["batch_id"] for batch in source_argon["batches"]
    ]
    assert provider["known_usd"] > 2
    assert provider["incomplete_reason"] in {"cap_reached", "cap_overrun"}
    assert len(wire.sync) == sent


def test_neon_subset_resume_completes_with_argon_unfinished(tmp_path):
    argon, neon = "google/gemini-4-argon", "google/gemini-4-neon"
    wire = Wire()
    wire.usage = {"prompt_tokens": 300, "completion_tokens": 20, "cost": 0.12}
    first = options(tmp_path, wire, models=[argon, neon], openrouter_cap_usd=0.90)
    stopped = live.run(ROOT, **first)
    assert stopped["selected_models"] == [argon, neon]
    assert not stopped["complete"] and not stopped["all_models_complete"]
    assert stopped["providers"]["openrouter"]["incomplete_reason"] == "cap_reached"
    assert not stopped["models"][argon]["arms"]["with_engine"]["complete"]
    sent = len(wire.sync)
    result = live.run(
        ROOT,
        **options(
            tmp_path, wire, models=[neon], resume=first["output"], output=tmp_path / "neon.json"
        ),
    )
    assert result["selected_models"] == [neon]
    assert result["complete"] and not result["all_models_complete"]
    assert result["models"][argon] == stopped["models"][argon]
    assert all(arm["complete"] for arm in result["models"][neon]["arms"].values())
    assert len(wire.sync) > sent and all(body["model"] == neon for body in wire.sync[sent:])


def test_subset_completion_excludes_provider_used_only_by_omitted_models(tmp_path, keys):
    neon = "google/gemini-4-neon"
    wire = Wire()

    def broken(method, url, headers, data):
        if method == "GET" and url.startswith(live.OPENAI):
            raise live.BatchHttpError(403)
        return wire(method, url, headers, data)

    first = options(tmp_path, broken, models=[ASTRA, neon])
    stopped = live.run(ROOT, **first)
    assert not stopped["complete"] and stopped["providers"]["openai"]["incomplete_reason"]
    keys.clear()
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            models=[neon],
            openai_cap_usd=None,
            resume=first["output"],
            output=tmp_path / "neon.json",
        ),
    )
    assert result["complete"] and not result["all_models_complete"]
    assert result["providers"]["openai"]["incomplete_reason"]
    assert keys == ["OPENROUTER_API_KEY"]


@pytest.mark.parametrize("recorded", [True, False])
def test_resume_rejects_mismatched_output_limit(tmp_path, recorded):
    neon = "google/gemini-4-neon"
    first = options(tmp_path, Wire(), models=[neon])
    source = live.run(ROOT, **first)
    if recorded:
        source["max_output_tokens"] = 2048
    else:
        del source["max_output_tokens"]
    first["output"].write_text(json.dumps(source))
    output = tmp_path / "rejected.json"
    with pytest.raises(
        ValueError, match="resume receipt max_output_tokens 2048 differs from the current 8192"
    ):
        live.run(
            ROOT,
            **options(
                tmp_path,
                pytest.fail,
                models=[neon],
                resume=first["output"],
                output=output,
                fetcher=lambda: pytest.fail("unexpected catalog fetch"),
            ),
        )
    assert not output.exists()


def test_resume_polls_legacy_google_with_engine_batch(tmp_path):
    wire = Wire()
    first = options(tmp_path, wire, models=["google/gemini-4-neon"])
    receipt = live.run(ROOT, **first)
    assert receipt["complete"]
    legacy = json.loads(first["output"].read_text())
    legacy_rows = []
    for cid in PILOT:
        body = {
            "messages": [
                {"role": "system", "content": "engine"},
                {"role": "user", "content": CASES[cid]["question"]},
            ],
            "tools": [{}, {}],
        }
        legacy_rows.append({"custom_id": cid, "body": body})
    wire.batches["batch-legacy"] = ({"requests": legacy_rows}, legacy_rows)
    tool_results = {}
    tools = {}
    for cid in PILOT[:2]:
        call = tool_call(cid)
        tools[cid] = [call["function"]["name"]]
        tool_results[cid] = [
            {"id": call["id"], "name": call["function"]["name"], "result": {"ok": True}}
        ]
    legacy["models"]["google/gemini-4-neon"]["batches"] = [
        batch
        for batch in legacy["models"]["google/gemini-4-neon"]["batches"]
        if batch["arm"] == "no_engine"
    ] + [
        {
            "arm": "with_engine",
            "round": 1,
            "case_ids": PILOT,
            "batch_id": "batch-legacy",
            "status": "completed",
            "reserved_usd": 0.4,
            "pricing": {
                "input_usd_per_million": 1.5,
                "output_usd_per_million": 7.5,
                "price_checked_utc_date": "2026-12-30",
            },
            "actual_usd": 0.02,
            "prompt_tokens": 300,
            "completion_tokens": 20,
            "missing_usage": [],
            "failures": {},
            "tools": tools,
            "tool_results": tool_results,
        }
    ]
    legacy_path = tmp_path / "legacy.json"
    legacy_path.write_text(json.dumps(legacy))
    posts = len(wire.posts)
    sent = len(wire.sync)

    def no_tools(*_args, **_kwargs):
        raise AssertionError("resume must not re-execute tools")

    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            resume=legacy_path,
            output=tmp_path / "legacy-resume.json",
            models=["google/gemini-4-neon"],
            dispatch=no_tools,
        ),
    )
    assert any(url.endswith("/batches/batch-legacy") for url in wire.polls)
    assert len(wire.posts) == posts
    resumed = result["models"]["google/gemini-4-neon"]
    assert any(batch["batch_id"] == "batch-legacy" for batch in resumed["batches"])
    assert all(len(body["messages"]) > 2 for body in wire.sync[sent:])
    assert result["complete"]
    assert result["models"]["google/gemini-4-neon"]["arms"]["with_engine"]["complete"]


def test_invalid_sync_cost_stops_as_unknown_usage(tmp_path):
    wire = Wire()

    def bad_cost(method, url, headers, data):
        raw = wire(method, url, headers, data)
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            body = json.loads(raw)
            body["usage"] = {**body["usage"], "cost": "nope"}
            return json.dumps(body).encode()
        return raw

    result = live.run(ROOT, **options(tmp_path, bad_cost, models=["google/gemini-4-neon"]))
    failed = [
        batch
        for batch in result["models"]["google/gemini-4-neon"]["batches"]
        if batch["arm"] == "with_engine"
    ]
    assert failed and all(batch.get("response") is not None for batch in failed)
    assert all(
        batch["actual_usd"] is None and batch["error"] == "unknown_usage" for batch in failed
    )
    assert result["providers"]["openrouter"]["incomplete_reason"] == "unknown_usage"
    assert not result["complete"]


@pytest.mark.parametrize("status", [401, 402, 429])
def test_sync_account_errors_stop_the_provider(tmp_path, status):
    wire = Wire()
    attempts = []

    def rejected(method, url, headers, data):
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            attempts.append(_sync_case(json.loads(data)))
            raise live.BatchHttpError(status)
        return wire(method, url, headers, data)

    result = live.run(
        ROOT,
        **options(
            tmp_path,
            rejected,
            models=["google/gemini-4-neon"],
            output=tmp_path / f"http-{status}.json",
        ),
    )
    model = result["models"]["google/gemini-4-neon"]
    failed = [batch for batch in model["batches"] if batch["arm"] == "with_engine"]
    assert failed and all(batch["error_http_status"] == status for batch in failed)
    assert all(batch["actual_usd"] == 0 for batch in failed)
    assert result["providers"]["openrouter"]["incomplete_reason"] == f"provider_http_{status}"
    assert not result["complete"] and not model["arms"]["with_engine"]["complete"]
    assert 0 < len(attempts) <= live.SYNC_CONCURRENCY


def test_sync_receipt_keeps_scoring_fields_only(tmp_path):
    wire = Wire()

    def chatty(method, url, headers, data):
        raw = wire(method, url, headers, data)
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            body = json.loads(raw)
            message = body["choices"][0]["message"]
            message["reasoning_details"] = [{"type": "reasoning.text", "text": "private plan"}]
            message["reasoning"] = "hidden chain"
            body["provider"] = "Google"
            return json.dumps(body).encode()
        return raw

    result = live.run(ROOT, **options(tmp_path, chatty, models=["google/gemini-4-neon"]))
    sync_batches = [
        batch
        for batch in result["models"]["google/gemini-4-neon"]["batches"]
        if batch["arm"] == "with_engine"
    ]
    assert result["complete"] and sync_batches
    for batch in sync_batches:
        stored = batch["response"]
        message = stored["choices"][0]["message"]
        assert set(stored) == {"choices", "usage"}
        assert "reasoning_details" not in message and "reasoning" not in message
        assert "content" in message or "tool_calls" in message
        assert set(stored["usage"]) <= {"prompt_tokens", "completion_tokens", "cost"}
        dumped = json.dumps(stored)
        assert "private plan" not in dumped and "hidden chain" not in dumped


def test_resume_restarts_when_an_earlier_round_cannot_replay_reasoning(tmp_path):
    neon = "google/gemini-4-neon"
    wire = Wire()
    wire.usage = {"prompt_tokens": 300, "completion_tokens": 20, "cost": 0.12}
    cid = PILOT[0]

    def mixed(row):
        message = reply(row)
        body = row["body"]
        if row["custom_id"] != cid or "tools" not in body:
            return message
        if len(body["messages"]) == 2:
            message["reasoning"] = "private round one"
            message["tool_calls"][0]["extra_content"] = {"google": {"thought_signature": "sig-1"}}
        elif len(body["messages"]) == 4:
            message = {"tool_calls": [tool_call(cid)], "content": "Checking again."}
            message["reasoning_details"] = [
                {
                    "type": "reasoning.encrypted",
                    "data": "opaque-round-two",
                    "format": "google-gemini-v1",
                }
            ]
        return message

    wire.message = mixed
    first = options(tmp_path, wire, models=[neon], openrouter_cap_usd=1.40)
    stopped = live.run(ROOT, **first)
    case_batches = [
        batch
        for batch in stopped["models"][neon]["batches"]
        if batch["arm"] == "with_engine" and batch["case_ids"] == [cid]
    ]
    assert stopped["providers"]["openrouter"]["incomplete_reason"] == "cap_reached"
    assert [batch["round"] for batch in case_batches] == [1, 2]
    assert case_batches[0]["reasoning_replay"] == "restart"
    assert "reasoning_replay" not in case_batches[1]
    assert "private round one" not in first["output"].read_text()

    sent = len(wire.sync)
    result = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            models=[neon],
            resume=first["output"],
            output=tmp_path / "restarted.json",
            openrouter_cap_usd=3,
        ),
    )
    resumed = [body for body in wire.sync[sent:] if _sync_case(body) == cid]
    assert result["complete"]
    assert any(len(body["messages"]) == 2 for body in resumed)
    old_ids = {batch["batch_id"] for batch in case_batches}
    new_case = [
        batch
        for batch in result["models"][neon]["batches"]
        if batch["case_ids"] == [cid] and batch["batch_id"] not in old_ids
    ]
    assert new_case and all(batch.get("sync_attempt") == 2 for batch in new_case)
    assert new_case[0]["round"] == 1
    assert not any(batch["round"] == 3 and batch.get("sync_attempt", 1) == 1 for batch in new_case)


def test_resume_keeps_a_recorded_tool_timeout_without_new_spend(tmp_path):
    neon = "google/gemini-4-neon"
    wire = Wire()
    calls = {"count": 0}

    def timeout_then_succeed(project, name, args):
        calls["count"] += 1
        if calls["count"] == 1:
            raise TimeoutError("tool worker killed after 30-second deadline")
        return ("fixture", {"ok": True})

    first = options(tmp_path, wire, models=[neon], dispatch=timeout_then_succeed)
    initial = live.run(ROOT, **first)
    failed = [
        batch
        for batch in initial["models"][neon]["batches"]
        if batch["failures"].get(PILOT[0]) == "invalid_tool_call"
        or batch["failures"].get(PILOT[1]) == "invalid_tool_call"
    ]
    assert initial["complete"] and failed
    spend = initial["providers"]["openrouter"]["known_usd"]
    sent = len(wire.sync)
    before = calls["count"]

    def unexpected(*_args, **_kwargs):
        raise AssertionError("resume must not re-execute tools")

    resumed = live.run(
        ROOT,
        **options(
            tmp_path,
            wire,
            models=[neon],
            resume=first["output"],
            output=tmp_path / "timeout-resume.json",
            dispatch=unexpected,
        ),
    )
    assert resumed["complete"]
    assert len(wire.sync) == sent
    assert calls["count"] == before
    assert resumed["providers"]["openrouter"]["known_usd"] == spend
    assert (
        resumed["providers"]["openrouter"]["actual_usd"]
        == initial["providers"]["openrouter"]["actual_usd"]
    )
    assert any(
        "invalid_tool_call" in batch.get("failures", {}).values()
        for batch in resumed["models"][neon]["batches"]
    )


def test_sync_receipt_strips_nested_plaintext_reasoning(tmp_path):
    neon = "google/gemini-4-neon"
    wire = Wire()
    sentinel = "private-nested-reasoning"
    saved = []
    original = live._save

    def capture(receipt, output):
        public = original(receipt, output)
        saved.append(json.dumps(public))
        return public

    def nested(method, url, headers, data):
        raw = wire(method, url, headers, data)
        if method == "POST" and url == live.ROUTER + "/chat/completions":
            body = json.loads(raw)
            message = body["choices"][0]["message"]
            if message.get("tool_calls"):
                arguments = json.loads(message["tool_calls"][0]["function"]["arguments"])
                arguments["reasoning"] = sentinel
                arguments["thinking"] = sentinel
                message["tool_calls"][0]["function"]["arguments"] = json.dumps(arguments)
                message["tool_calls"][0]["id"] = {"reasoning_content": sentinel, "id": "call"}
            body["usage"]["cost"] = {"reasoning": sentinel, "amount": 0.01}
            body["usage"]["prompt_tokens"] = {"thinking": sentinel}
            return json.dumps(body).encode()
        return raw

    live._save = capture
    try:
        result = live.run(ROOT, **options(tmp_path, nested, models=[neon]))
    finally:
        live._save = original
    assert saved and all(sentinel not in item for item in saved)
    assert sentinel not in json.dumps(result)
    assert sentinel not in (tmp_path / "receipt.json").read_text()


def test_resume_refuses_a_receipt_from_before_the_current_format(tmp_path):
    neon = "google/gemini-4-neon"
    first = options(tmp_path, Wire(), models=[neon])
    source = live.run(ROOT, **first)
    source.pop("resume_format")
    source.pop("selected_models")
    source.pop("all_models_complete")
    first["output"].write_text(json.dumps(source))
    output = tmp_path / "rejected-format.json"
    with pytest.raises(ValueError, match="resume receipt predates the current format"):
        live.run(
            ROOT,
            **options(
                tmp_path,
                pytest.fail,
                models=[neon],
                resume=first["output"],
                output=output,
                fetcher=lambda: pytest.fail("unexpected catalog fetch"),
            ),
        )
    assert not output.exists()
