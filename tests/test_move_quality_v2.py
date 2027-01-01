"""Offline ADR 0140 verification. All provider responses are fixtures."""

from __future__ import annotations

import importlib
import json
import socket
from collections import Counter
from copy import deepcopy
from decimal import Decimal
from pathlib import Path
from shutil import copyfile

import chess
import pytest

from chess_analytics.analyst import move_quality as v1
from chess_analytics.analyst import move_quality_live as live_v1
from chess_analytics.analyst import move_quality_v2 as mq
from chess_analytics.analyst import move_quality_v2_charts as plot
from chess_analytics.analyst import move_quality_v2_live as live
from chess_analytics.analyst import move_quality_v2_score as scorer
from chess_analytics.common import digest

ROOT = Path(__file__).resolve().parents[1]
TODAY = "2027-01-01"
ASTRA = "openai/gpt-6.3-astra:batch"
OPUS = "anthropic/claude-opus-5.6:batch"
ARGON = "google/gemini-4-argon:batch"
QWEN = "qwen/qwen4-35b-a3b:batch"
LUNA = "openai/gpt-6-luna:batch"
FIXTURE = json.loads((ROOT / "tests/fixtures/move_quality_v2_replies.json").read_text())


@pytest.fixture(scope="module")
def freeze():
    return mq.Freeze(ROOT)


def test_cases_reproduce_and_remain_disjoint(freeze, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    builder = importlib.import_module("scripts.build_move_quality_v2_cases")
    v1_manifest, old = v1.load_cases(ROOT)
    new, pilots, metadata = builder.build(ROOT)
    assert list(freeze.cases["holdout"].values()) == new
    assert pilots == {name: list(freeze.cases[name].values()) for name in mq.SCOPES[1:]}
    assert metadata["candidate_positions"] == 6869
    assert metadata["source_games"] == 128
    assert metadata["excluded_v1_canonical_sha256"] == v1_manifest["case_set_sha256"]
    assert metadata["repeat_case_ids"] == freeze.manifest["repeat_case_ids"]
    seen = {" ".join(row["fen"].split()[:4]) for row in old}
    for case in [*new, *pilots["pilot"], *pilots["pilot_fresh"]]:
        key = " ".join(case["fen"].split()[:4])
        assert key not in seen
        seen.add(key)
        board = chess.Board(case["fen"])
        ref = freeze.reference[case["id"]]
        assert set(ref["moves"]) == {m.uci() for m in board.legal_moves}
        assert ref["best_move"] in ref["acceptable_moves"]
        if case["candidate_move"] is not None:
            assert chess.Move.from_uci(case["candidate_move"]) in board.legal_moves
    for band in metadata["quotas"]:
        rows = [case for case in new if case["band"] == band]
        assert metadata["quotas"][band] == len(rows) == 44
        assert len({(row["source"], row["game_index"]) for row in rows}) == len(rows)
        assert Counter(case["question_type"] for case in rows) == {
            "best_move": 22,
            "evaluate_candidate": 22,
        }
        assert [case["id"] for case in rows[:2]] == [
            case["id"] for case in rows if case["id"] in metadata["repeat_case_ids"]
        ]


def test_reference_writer_reproduces_tracked_file(tmp_path, monkeypatch):
    monkeypatch.syspath_prepend(str(ROOT))
    script = importlib.import_module("scripts.reference_move_quality_v2")
    for item in (mq.MANIFEST, mq.ADR, mq.FILES["run_plan"], mq.FILES["catalog"]):
        path = tmp_path / item
        path.parent.mkdir(parents=True, exist_ok=True)
        copyfile(ROOT / item, path)
    tracked = ROOT / mq.FILES["reference"]
    result = json.loads(tracked.read_text())
    manifest = script.write_reference(tmp_path, result)
    written = tmp_path / manifest["reference_file"]
    assert written.read_bytes() == tracked.read_bytes()
    assert manifest["reference_sha256"] == digest(written)


@pytest.mark.parametrize(
    "name", ["fixture", "case", "pilot", "reference", "run_plan", "catalog", "adr"]
)
def test_hash_drift_fails_before_quoting(tmp_path, freeze, name):
    needed = [
        mq.MANIFEST,
        mq.ADR,
        *mq.FILES.values(),
        v1.MANIFEST_PATH,
        v1.CASES_PATH,
        *freeze.manifest["fixtures"],
        freeze.plan["usage_proxy"]["receipt_file"],
    ]
    target = {
        "fixture": next(iter(freeze.manifest["fixtures"])),
        "adr": mq.ADR,
        **mq.FILES,
    }[name]
    for item in needed:
        path = tmp_path / item
        path.parent.mkdir(parents=True, exist_ok=True)
        if item == target:
            copyfile(ROOT / item, path)
            with path.open("ab") as stream:
                stream.write(b"\n")
        else:
            path.symlink_to(ROOT / item)
    with pytest.raises(ValueError, match="hash changed"):
        mq.Freeze(tmp_path)


def test_quote_uses_no_network_or_credentials(freeze, monkeypatch, capsys):
    def forbidden(*_args, **_kwargs):
        raise AssertionError("dry run attempted network or credential access")

    monkeypatch.syspath_prepend(str(ROOT))
    script = importlib.import_module("scripts.run_move_quality_live_v2")
    with monkeypatch.context() as patch:
        patch.setattr(socket.socket, "connect", forbidden)
        patch.setattr(live, "_transports", forbidden)
        patch.setattr(live.os, "getenv", forbidden)
        assert script.main(["--openrouter-cap-usd", "34", "--openai-cap-usd", "10"]) == 0
    quote = json.loads(capsys.readouterr().out)
    assert quote["kind"] == "move_quality_v2_dry_run"
    assert quote["initial_requests"] == 12960
    assert quote["planned_requests"] == 19440
    assert quote["maximum_requests_before_recovery"] == 32400
    assert quote["trials_per_arm"] == 432
    assert quote["providers"]["openrouter"]["estimated_usd"] == pytest.approx(28.92509352756)
    assert quote["providers"]["openai"]["estimated_usd"] == pytest.approx(6.541273368)
    assert quote["providers"]["openrouter"]["below_85_percent_of_cap"] is False
    assert quote["providers"]["openai"]["below_85_percent_of_cap"] is True
    assert len(freeze.configurations([LUNA])) == 3


@pytest.mark.parametrize("cap", ["NaN", "Infinity", "0", "-1", "10.01"])
def test_openai_cap_must_be_finite_positive_and_within_adr(freeze, cap):
    with pytest.raises(ValueError, match="cap"):
        mq.caps_for(freeze, {"openai": Decimal(cap)}, {"openai"})


def test_openrouter_tiers_and_price_drift(freeze):
    matched = scorer.price_matches(freeze)
    assert matched["moonshotai/kimi-k3.1-pro:batch"]["closed_models"] == [
        "openai/gpt-6.2-sol:batch",
        "anthropic/claude-sonnet-5.6:batch",
    ]
    assert matched["meta/muse-glimmer-30b:batch"]["closed_models"] == [
        "google/gemini-3.1-flash-lite:batch",
    ]
    assert matched[QWEN]["closed_models"] == [LUNA, "anthropic/claude-haiku-5.5:batch"]
    catalog = deepcopy(freeze.catalog)
    catalog["data"][0]["pricing"]["prompt"] = "0.24"
    with pytest.raises(ValueError, match=r"price.*drift"):
        mq.verify_catalog(freeze.models, catalog)


class Provider:
    def __init__(self, freeze):
        self.freeze = freeze
        self.posts = []
        self.gets = []
        self.batches = {}
        self.poll_failure = False
        self.lose_submit_ack = False
        self.sync_unknown = False
        self.sync_tools = False
        self.reject = lambda url, payload: None
        self.router_usage = FIXTURE["router_usage"]
        self.openai_usage = FIXTURE["openai_usage"]
        self.questions = {
            row["question"]: row["id"] for scope in freeze.cases.values() for row in scope.values()
        }

    def answer(self, case_id):
        case = next(scope[case_id] for scope in self.freeze.cases.values() if case_id in scope)
        ref = self.freeze.reference[case_id]
        fields = (
            {"move": ref["best_move"]}
            if case["question_type"] == "best_move"
            else {"acceptable": case["candidate_move"] in ref["acceptable_moves"]}
        )
        return {"status": "answered", **fields}

    def chat(self, case_id, *, tools=False):
        if tools:
            call = {
                "id": "tool_1",
                "type": "function",
                "function": {
                    "name": "evaluate_position",
                    "arguments": json.dumps({"fen": self.freeze.cases["pilot"][case_id]["fen"]}),
                },
                "extra_content": {"google": {"thought_signature": FIXTURE["google_signature"]}},
            }
            message = {"content": None, "tool_calls": [call]}
        else:
            message = {"content": json.dumps(self.answer(case_id))}
        return {
            "choices": [{"finish_reason": "tool_calls" if tools else "stop", "message": message}],
            "usage": self.router_usage,
        }

    def __call__(self, method, url, _headers, data):
        if method == "GET":
            self.gets.append(url)
            if url.endswith("/models"):
                payload = self.freeze.catalog
            elif self.poll_failure:
                raise TimeoutError("synthetic result timeout")
            elif url.endswith("/content"):
                batch_id = url.split("/")[-2]
                return "\n".join(map(json.dumps, self.batches[batch_id])).encode()
            else:
                batch_id = url.split("/")[-1]
                payload = {"id": batch_id, "status": "completed"}
                if "openrouter" in url:
                    payload["results"] = self.batches[batch_id]
                else:
                    payload["output_file_id"] = batch_id
            return json.dumps(payload).encode()

        if url.endswith("/files"):
            payload = [json.loads(line) for line in data.splitlines() if line.startswith(b"{")]
        else:
            payload = json.loads(data)
        self.posts.append((url, payload))
        if status := self.reject(url, payload):
            raise live_v1.BatchHttpError(status)
        if url.endswith("/chat/completions"):
            if self.sync_unknown:
                raise TimeoutError("synthetic response loss")
            messages = payload["messages"]
            case_id = self.questions[messages[1]["content"]]
            return json.dumps(
                self.chat(case_id, tools=self.sync_tools and len(messages) == 2)
            ).encode()
        if self.lose_submit_ack:
            raise KeyboardInterrupt
        if url.endswith("/files"):
            upload = f"batch_{len(self.posts)}"
            self.batches[upload] = [
                {
                    "custom_id": request["custom_id"],
                    "response": {
                        "status_code": 200,
                        "body": {
                            "status": "completed",
                            "usage": self.openai_usage,
                            "output": [
                                {
                                    "type": "message",
                                    "content": [
                                        {
                                            "type": "output_text",
                                            "text": json.dumps(self.answer(request["custom_id"])),
                                        }
                                    ],
                                }
                            ],
                        },
                    },
                }
                for request in payload
            ]
            return json.dumps({"id": upload}).encode()
        if "openai" in url:
            return json.dumps({"id": payload["input_file_id"]}).encode()
        batch_id = f"batch_{len(self.posts)}"
        self.batches[batch_id] = [
            {
                "custom_id": request["custom_id"],
                "response": {
                    "status_code": 200,
                    "body": self.chat(request["custom_id"]),
                },
            }
            for request in payload["requests"]
        ]
        return json.dumps({"id": batch_id}).encode()


def run_fixture(tmp_path, monkeypatch, freeze, models, caps, provider, **kwargs):
    config_path = tmp_path / live.PERSONAL_CONFIG
    config_path.parent.mkdir(exist_ok=True)
    approvals = {
        name: {"written_cap_usd": str(cap)} for name, cap in caps.items() if cap is not None
    }
    if "openai" in approvals:
        approvals["openai"].update(
            price_checked_utc_date=TODAY,
            batch_usd_per_million={
                mq.submit_id(name): spec["batch"]
                for name, spec in freeze.models.items()
                if name.startswith("openai/")
            },
        )
    config_path.write_text(
        json.dumps(
            {
                "personal_account_acknowledged": True,
                "providers": approvals,
            }
        )
    )
    for name in approvals:
        monkeypatch.setenv(live.KEY_NAMES[name], "synthetic-personal-key")
    selected = None if models is None else freeze.configurations(models)
    return live.run_live(
        tmp_path,
        freeze,
        selected,
        kwargs.pop("scope", "pilot"),
        caps,
        acknowledge=True,
        http=provider,
        sleep=lambda _: None,
        today=TODAY,
        openai_date=kwargs.pop("openai_date", TODAY),
        router_date=TODAY,
        preflight=lambda project, fen: (v1.PINNED_ENGINE_SHA256, "fixture-snapshot"),
        **kwargs,
    )


def test_cap_shrinks_batch_and_leaves_other_provider_running(tmp_path, monkeypatch, freeze):
    provider = Provider(freeze)
    provider.openai_usage = {"input_tokens": 5000, "output_tokens": 6900}
    caps = {"openai": Decimal("0.18"), "openrouter": Decimal("1")}
    _, receipt = run_fixture(tmp_path, monkeypatch, freeze, [ASTRA, QWEN], caps, provider)
    uploads = [payload for url, payload in provider.posts if url.endswith("/files")]
    assert [len(requests) for requests in uploads] == [1]
    assert uploads[0][0]["body"]["model"] == "gpt-6.3-astra"
    assert uploads[0][0]["body"]["max_output_tokens"] == 8192
    assert "tools" not in uploads[0][0]["body"]
    router = [payload for url, payload in provider.posts if "openrouter" in url]
    assert all(payload["model"] == "qwen/qwen4-35b-a3b" for payload in router)
    assert all("model" not in row["body"] for payload in router for row in payload["requests"])
    assert all(r["configuration"] == f"{QWEN}/low" for r in receipt["entries"][1:])
    assert receipt["providers"]["openai"]["incomplete_reason"] == "cap_reached"
    assert receipt["providers"]["openai"]["known_usd"] == Decimal("0.158")
    assert receipt["providers"]["openrouter"]["incomplete_reason"] is None
    assert not receipt["complete"]


def test_batch_recovery_polls_prior_id_without_resubmitting(tmp_path, monkeypatch, freeze):
    provider = Provider(freeze)
    provider.poll_failure = True
    caps = {"openai": None, "openrouter": Decimal("1")}
    first, receipt = run_fixture(tmp_path, monkeypatch, freeze, [QWEN], caps, provider)
    row = receipt["entries"][0]
    assert row["batch_id"] and row["actual_usd"] is None
    assert receipt["providers"]["openrouter"]["incomplete_reason"] == "unknown_billing"
    provider.poll_failure = False
    second, resumed = run_fixture(
        tmp_path, monkeypatch, freeze, None, caps, provider, resume=first, scope=None
    )
    assert resumed["scope"] == "pilot" and resumed["complete"]
    assert resumed["resumed_from"]["sha256"] == digest(first)
    assert sum(url.endswith("/batches") for url, _ in provider.posts) == 2
    assert resumed["entries"][0]["batch_id"] == row["batch_id"]
    assert resumed["providers"]["openrouter"]["known_usd"] == Decimal("0.005")
    _, final = run_fixture(tmp_path, monkeypatch, freeze, None, caps, provider, resume=second)
    assert final["complete"] and len(provider.posts) == 2
    assert final["providers"] == resumed["providers"]
    with pytest.raises(ValueError, match="latest receipt"):
        run_fixture(tmp_path, monkeypatch, freeze, None, caps, provider, resume=first)


@pytest.mark.parametrize(("status", "prior_receipt"), [(402, False), (429, False), (429, True)])
@pytest.mark.parametrize("model", [ASTRA, OPUS])
def test_rejected_batch_resumes_at_zero_charge(
    tmp_path, monkeypatch, freeze, model, status, prior_receipt
):
    provider = Provider(freeze)
    billing = "openai" if model == ASTRA else "openrouter"
    caps = {billing: Decimal("2")}
    provider.reject = lambda url, payload: status if url.endswith("/batches") else None
    first, stopped = run_fixture(tmp_path, monkeypatch, freeze, [model], caps, provider)
    (rejected,) = stopped["entries"]
    assert rejected["error_http_status"] == status and rejected["actual_usd"] == 0
    assert not rejected["answers"] and set(rejected["failures"]) == set(rejected["case_ids"])
    assert stopped["providers"][billing]["incomplete_reason"] == "provider_rejected_request"
    assert stopped["providers"][billing]["committed_usd"] == 0
    assert not stopped["complete"]

    if prior_receipt:
        rejected.update(
            status="submitting",
            error="transport_or_result_failure",
            actual_usd=None,
            processed=False,
        )
        live._save(first, stopped)
    provider.reject = lambda url, payload: None
    second, resumed = run_fixture(tmp_path, monkeypatch, freeze, None, caps, provider, resume=first)
    assert resumed["complete"] and len(resumed["entries"]) == 3
    saved, retried, _engine = resumed["entries"]
    assert saved["error_http_status"] == status and Decimal(saved["actual_usd"]) == 0
    assert saved["status"] == "rejected" and saved["failures"]
    assert retried["case_ids"] == saved["case_ids"]
    assert retried["round"] == saved["round"] == 1
    assert retried["attempts"] == saved["attempts"]
    attempts = [payload for url, payload in provider.posts if url.endswith("/batches")]
    assert len(attempts) == 3
    requests = [payload for url, payload in provider.posts if url.endswith("/files")]
    requests = requests or attempts
    assert requests[0] == requests[1]
    expected = Decimal("0.016") if model == ASTRA else Decimal("0.005")
    assert resumed["providers"][billing]["committed_usd"] == expected
    scored = scorer.score(freeze, resumed)["arms"][f"{model}/low"]["no_engine"][1]
    assert scored["complete"] and scored["correct"] == 10

    post_count = len(provider.posts)
    _, final = run_fixture(tmp_path, monkeypatch, freeze, None, caps, provider, resume=second)
    assert final["complete"] and len(provider.posts) == post_count
    assert final["providers"] == resumed["providers"]


def test_unconfirmed_post_blocks_shared_provider_across_scopes(tmp_path, monkeypatch, freeze):
    provider = Provider(freeze)
    provider.lose_submit_ack = True
    caps = {"openai": None, "openrouter": Decimal("1")}
    output = tmp_path / "interrupted.json"
    with pytest.raises(KeyboardInterrupt):
        run_fixture(tmp_path, monkeypatch, freeze, [QWEN], caps, provider, output=output)
    saved = mq.read(output)["entries"][0]
    assert saved["batch_id"] is None and Decimal(saved["reserved_usd"]) > 0
    provider.lose_submit_ack = False
    _, receipt = run_fixture(
        tmp_path, monkeypatch, freeze, [OPUS], caps, provider, resume=output, scope="pilot_fresh"
    )
    assert len(provider.posts) == 1
    assert receipt["providers"]["openrouter"]["unknown_reservations_usd"] == Decimal(
        saved["reserved_usd"]
    )


def test_stale_direct_pricing_stops_before_any_http(tmp_path, monkeypatch, freeze):
    provider = Provider(freeze)
    with pytest.raises(ValueError, match="same-day UTC"):
        run_fixture(
            tmp_path,
            monkeypatch,
            freeze,
            [ASTRA],
            {"openai": Decimal("1"), "openrouter": None},
            provider,
            openai_date="2026-12-31",
        )
    assert not provider.posts and not provider.gets


def test_google_checked_tools_and_sync_billing(tmp_path, monkeypatch, freeze):
    provider = Provider(freeze)
    provider.sync_tools = True
    dispatched = []

    def dispatch(_project, name, args):
        dispatched.append((name, args))
        return "fixture-snapshot", {"value": 17}

    caps = {"openai": None, "openrouter": Decimal("3")}
    output, receipt = run_fixture(
        tmp_path, monkeypatch, freeze, [ARGON], caps, provider, dispatch=dispatch
    )
    assert receipt["complete"]
    sync = [payload for url, payload in provider.posts if url.endswith("/chat/completions")]
    assert len(sync) == 20 and len(dispatched) == 10
    assert len(sync[0]["tools"]) == 2 and sync[0]["max_tokens"] == 8192
    assert sync[0]["reasoning"] == {"effort": "low"}
    assert sync[0]["usage"] == {"include": True}
    assert sync[0]["model"] == "google/gemini-4-argon"
    assistants = [req["messages"][2] for req in sync if len(req["messages"]) > 2]
    assert all(
        msg["tool_calls"][0]["extra_content"]["google"]["thought_signature"]
        == FIXTURE["google_signature"]
        for msg in assistants
    )
    _, resumed = run_fixture(
        tmp_path, monkeypatch, freeze, None, caps, provider, resume=output, dispatch=dispatch
    )
    assert resumed["complete"] and len(dispatched) == 10 and len(provider.posts) == 21


def test_google_sync_timeout_retains_both_pending_reservations(tmp_path, monkeypatch, freeze):
    provider = Provider(freeze)
    provider.sync_unknown = True
    caps = {"openai": None, "openrouter": Decimal("1")}
    output, receipt = run_fixture(tmp_path, monkeypatch, freeze, [ARGON], caps, provider)
    assert len(provider.posts) == 3
    assert receipt["providers"]["openrouter"]["incomplete_reason"] == "unknown_billing"
    pending = receipt["entries"][1:]
    assert len(pending) == 2
    assert all(
        row["actual_usd"] is None and row["error_class"] == "TimeoutError" for row in pending
    )
    _, resumed = run_fixture(tmp_path, monkeypatch, freeze, [QWEN], caps, provider, resume=output)
    assert len(provider.posts) == 3
    assert resumed["providers"]["openrouter"] == receipt["providers"]["openrouter"]


@pytest.mark.parametrize(("status", "prior_receipt"), [(402, False), (429, False), (429, True)])
def test_google_sync_rejection_resumes_tool_history(
    tmp_path, monkeypatch, freeze, status, prior_receipt
):
    provider = Provider(freeze)
    provider.sync_tools = True
    case = next(iter(freeze.cases["pilot"].values()))
    caps = {"openrouter": Decimal("3")}
    dispatched = []

    def dispatch(_project, name, args):
        dispatched.append((name, args))
        return "fixture-snapshot", {"value": 17}

    def is_follow_up(url, body):
        return (
            url.endswith("/chat/completions")
            and len(body["messages"]) > 2
            and body["messages"][1]["content"] == case["question"]
        )

    provider.reject = lambda url, body: status if is_follow_up(url, body) else None
    first, stopped = run_fixture(
        tmp_path, monkeypatch, freeze, [ARGON], caps, provider, dispatch=dispatch
    )
    assert not stopped["complete"]
    (rejected,) = [row for row in stopped["entries"] if row["error_http_status"] == status]
    assert rejected["round"] == 2 and rejected["actual_usd"] == 0
    assert not rejected["answers"] and case["id"] in rejected["failures"]
    assert stopped["providers"]["openrouter"]["incomplete_reason"] == "provider_rejected_request"
    assert stopped["providers"]["openrouter"]["unknown_reservations_usd"] == 0

    if prior_receipt:
        rejected.update(
            status="failed", error="request_failed", answers={case["id"]: {"status": "refused"}}
        )
        live._save(first, stopped)
    provider.reject = lambda url, body: None
    second, resumed = run_fixture(
        tmp_path, monkeypatch, freeze, None, caps, provider, resume=first, dispatch=dispatch
    )
    assert resumed["complete"] and len(dispatched) == 10
    attempts = [body for url, body in provider.posts if is_follow_up(url, body)]
    assert len(attempts) == 2 and attempts[0] == attempts[1]
    (retried,) = [
        row
        for row in resumed["entries"][len(stopped["entries"]) :]
        if row["round"] == 2 and row["case_ids"] == rejected["case_ids"]
    ]
    assert retried["attempts"] == rejected["attempts"]
    assert len(provider.posts) == 22
    assert resumed["providers"]["openrouter"]["committed_usd"] == Decimal("0.0075")
    scored = scorer.score(freeze, resumed)["arms"][f"{ARGON}/low"]["with_engine"][1]
    assert scored["complete"] and scored["correct"] == 10

    _, final = run_fixture(
        tmp_path, monkeypatch, freeze, None, caps, provider, resume=second, dispatch=dispatch
    )
    assert final["complete"] and len(provider.posts) == 22
    assert final["providers"] == resumed["providers"]


def test_repeat_passes_submit_without_response_reuse(tmp_path, monkeypatch, freeze):
    provider = Provider(freeze)
    _, receipt = run_fixture(
        tmp_path,
        monkeypatch,
        freeze,
        [QWEN],
        {"openai": None, "openrouter": Decimal("2")},
        provider,
        scope="holdout",
    )
    assert receipt["complete"]
    entries = receipt["entries"]
    assert max(len(row["case_ids"]) for row in entries) == 16
    assert [
        sum(len(row["case_ids"]) for row in entries if row["pass"] == n) for n in (1, 2, 3)
    ] == [
        792,
        36,
        36,
    ]
    assert len(provider.posts) == len(entries) == len({row["batch_id"] for row in entries})
    assert [entry["pass"] for entry in entries] == sorted(entry["pass"] for entry in entries)
    scored = scorer.score(freeze, receipt)
    assert scored["repeatability"][f"{QWEN}/low"]["no_engine"]["pass_accuracies"] == [1, 1, 1]
    assert scored["paired"][0]["accuracy_gap"] == 0


def _replay(freeze):
    provider = Provider(freeze)
    bad, truncated, refused, timed_out = list(freeze.cases["holdout"])[:4]
    entries = []
    for model in (ASTRA, OPUS):
        for number, cases in freeze.passes("holdout"):
            answers = {case_id: provider.answer(case_id) for case_id in cases}
            failures = {}
            if model == OPUS and number == 1:
                answers[bad] = {"status": "answered"}
                answers[truncated] = answers[refused] = answers[timed_out] = {"status": "refused"}
                failures = {truncated: "truncated_max_tokens", timed_out: "tool_timeout"}
            entries.append(
                {
                    "scope": "holdout",
                    "configuration": f"{model}/low",
                    "pass": number,
                    "arm": "no_engine",
                    "actual_usd": "0",
                    "processed": True,
                    "case_ids": list(cases),
                    "answers": answers,
                    "failures": failures,
                }
            )
    return {
        "kind": scorer.REPLAY,
        "scope": "holdout",
        "freeze_sha256": freeze.id,
        "selected_configurations": [f"{ASTRA}/low", f"{OPUS}/low"],
        "entries": entries,
    }


def test_replay_pairs_wilson_bootstrap_repeat_and_failures(freeze):
    replay = _replay(freeze)
    scored = scorer.score(freeze, replay)
    assert scored["kind"] == scorer.REPLAY
    opus = scored["arms"][f"{OPUS}/low"]["no_engine"][1]
    assert opus["correct"] == 392
    assert opus["wilson_95"]["trials"] == 396
    assert all(rate["count"] == 1 for rate in opus["failure_rates"].values())
    assert sum(summary["submitted"] for summary in opus["bands"].values()) == 396
    repeat = scored["repeatability"][f"{OPUS}/low"]["no_engine"]
    assert repeat["pass_accuracies"] == [pytest.approx(16 / 18), 1, 1]
    assert repeat["sample_standard_deviation"] == pytest.approx((2 / 18) / (3**0.5))
    assert repeat["switching_correctness_fraction"] == pytest.approx(2 / 18)
    assert len(scored["paired"]) == 1 and scored["secondary_family_size"] == 176
    primary = scored["paired"][0]
    assert (
        primary["kind"] == "primary" and primary["discordant"] == 4 and primary["p_value"] == 0.125
    )
    assert primary["accuracy_gap"] == pytest.approx(-4 / 396)
    assert primary["accuracy_gap_ci95"]["source_games"] == 128
    assert primary["accuracy_gap_ci95"]["resamples"] == 2000
    assert primary["cp_loss_gap_ci95"]["lower"] == primary["cp_loss_gap_ci95"]["upper"] == 0
    chart = plot.charts(scored)
    assert len(chart["vconcat"]) == 6
    assert len(chart["vconcat"][0]["data"]["values"]) == 2
    replay["entries"][0]["processed"] = False
    assert not scorer.score(freeze, replay)["paired"]
    replay["freeze_sha256"] = "another freeze"
    with pytest.raises(ValueError, match="matching"):
        scorer.score(freeze, replay)


def test_holm_monotone_and_format_parsing(freeze):
    rows = [{"p_value": 0.01}, {"p_value": 0.015}, {"p_value": 0.04}]
    scorer.holm(rows, 3)
    assert [row["holm_p_value"] for row in rows] == [0.03, 0.03, 0.04]
    cases = freeze.cases["holdout"]
    ids = list(cases)[:4]
    bodies = {
        cid: {"choices": [{"message": {"content": FIXTURE[field]}}]}
        for cid, field in zip(
            ids, ("format_error", "missing_field", "extra_text", "explicit_refusal"), strict=True
        )
    }
    row = {"round": 1, "arm": "no_engine", "case_ids": ids, "failures": {}, "processed": True}
    pending = {cid: [] for cid in ids}
    model = freeze.configurations([OPUS])[f"{OPUS}/low"]
    live._finish(ROOT, row, bodies, pending, cases, model, None)
    scored, _ = scorer._arm_rows([row], cases, freeze.reference)
    assert scored[ids[0]]["failure_types"] == ["format_error"]
    assert scored[ids[1]]["failure_types"] == ["format_error"]
    assert row["parse_notes"][ids[2]] == "json_with_extra_text"
    assert scored[ids[3]]["failure_types"] == ["explicit_refusal"]
