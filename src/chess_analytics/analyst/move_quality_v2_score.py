"""Offline v2 scoring, paired inference, and report data."""

from __future__ import annotations

from collections import defaultdict
from decimal import Decimal
from itertools import combinations, product
from math import ceil, floor
from random import Random
from statistics import mean, stdev

from chess_analytics.analyst import move_quality as v1
from chess_analytics.analyst import move_quality_live as live_v1
from chess_analytics.analyst import move_quality_v2 as mq
from chess_analytics.analyst.live_stats import exact_sign_test, wilson_interval

LIVE = "move_quality_v2_live"
REPLAY = "move_quality_v2_replay"
FIXTURE = "move_quality_v2_fixture"
FAILURES = ("format_error", "explicit_refusal", "timeout", "truncation", "tool_error")


def _rate(part, total):
    return part / total if total else None


def _accuracy(rows):
    total = len(rows)
    correct = sum(row["correct"] for row in rows)
    return {
        "submitted": total,
        "correct": correct,
        "accuracy": _rate(correct, total),
        "wilson_95": wilson_interval(correct, total) if total else None,
    }


def _summarize(rows, entries):
    summary = _accuracy(rows)
    cp = [min(row["cp_loss"], v1.CLIP_CP) for row in rows if row["cp_loss"] is not None]
    known = sum(
        (
            Decimal(
                str(
                    entry.get("known_usd", 0)
                    if entry["actual_usd"] is None
                    else entry["actual_usd"]
                )
            )
            for entry in entries
        ),
        Decimal(0),
    )
    unknown = sum(
        (Decimal(str(entry["reserved_usd"])) for entry in entries if entry["actual_usd"] is None),
        Decimal(0),
    )
    cost = None if any(entry["actual_usd"] is None for entry in entries) else known
    summary.update(
        failure_rates={
            failure: {
                "count": count,
                "rate": _rate(count, len(rows)),
            }
            for failure in FAILURES
            for count in [sum(failure in row["failure_types"] for row in rows)]
        },
        gross_usd=cost,
        known_usd=known,
        unknown_reservations_usd=unknown,
        cost_per_correct_usd=None if cost is None else _rate(cost, summary["correct"]),
        mean_cp_loss=mean(cp) if cp else None,
        cp_loss_n=len(cp),
        bands={
            band: _accuracy([row for row in rows if row["band"] == band])
            for band in sorted({row["band"] for row in rows})
        },
        question_types={
            name: _accuracy([row for row in rows if row["question_type"] == name])
            for name in ("best_move", "evaluate_candidate")
        },
    )
    return summary


def _tags(failure, row, answer, case_id):
    reasons = set()
    if failure == "invalid_answer":
        reasons.add("format_error")
    if failure == "truncated_max_tokens":
        reasons.add("truncation")
    if failure in {"invalid_tool_call", "unexpected_tool", "round_limit", "tool_timeout"}:
        reasons.add("tool_error")
    code = row.get("response_errors", {}).get(case_id)
    if (
        code in {"timeout", "timed_out", "request_timeout", "batch_expired"}
        or failure
        in {
            "timeout",
            "tool_timeout",
            "batch_expired",
        }
        or row.get("error_class") == "TimeoutError"
        or row.get("error_http_status") in {408, 504}
    ):
        reasons.add("timeout")
    if answer.get("status") == "refused" and failure is None:
        reasons.add("explicit_refusal")
    return reasons


def _arm_rows(entries, cases, reference):
    results = {}
    settled = set()
    for entry in entries:
        for case_id in entry["case_ids"]:
            case = cases[case_id]
            if case_id not in results:
                results[case_id] = {"tags": set(), "answer": {}, "failure": None}
            row = results[case_id]
            failure = entry.get("failures", {}).get(case_id)
            answer = entry.get("answers", {}).get(case_id, {})
            row["tags"].update(_tags(failure, entry, answer, case_id))
            if failure is not None:
                row["failure"] = failure
            if answer:
                row["answer"] = answer
                if entry["processed"]:
                    settled.add(case_id)
    scored = {}
    for case_id, row in results.items():
        case = cases[case_id]
        answer = row["answer"]
        result = v1.score_case(case, answer, reference[case_id])
        field = "move" if case["question_type"] == "best_move" else "acceptable"
        if answer.get("status") == "answered" and field not in answer:
            row["tags"].add("format_error")
        scored[case_id] = {
            **result,
            "band": case["band"],
            "failure": row["failure"],
            "failure_types": sorted(row["tags"]),
        }
    return scored, settled == cases.keys()


def _repeat(passes, ids):
    if not all(ids <= set(passes[number]) for number in (1, 2, 3)):
        return None
    rows = [[passes[number][cid]["correct"] for cid in sorted(ids)] for number in (1, 2, 3)]
    accuracies = [mean(bits) for bits in rows]
    return {
        "cases": len(ids),
        "pass_accuracies": accuracies,
        "sample_standard_deviation": stdev(accuracies),
        "switching_correctness_fraction": mean(
            len(set(bits)) > 1 for bits in zip(*rows, strict=True)
        ),
    }


class GameBootstrap:
    def __init__(self, cases, *, seed, resamples):
        self.seed = seed
        self.resamples = resamples
        by_game = defaultdict(list)
        for cid, row in cases.items():
            by_game[row["source"], row["game_index"]].append(cid)
        self.games = list(by_game.values())
        rng = Random(seed)
        self.draws = [
            [rng.randrange(len(self.games)) for _ in self.games] for _ in range(resamples)
        ]

    def draws_for(self, differences):
        packed = []
        for game in self.games:
            values = [differences[cid] for cid in game if cid in differences]
            packed.append((sum(values), len(values)))
        draws = []
        for sample in self.draws:
            total = size = 0
            for index in sample:
                value, count = packed[index]
                total += value
                size += count
            draws.append(_rate(total, size))
        return draws

    def interval(self, values):
        draws = sorted(value for value in values if value is not None)
        if not draws:
            return None
        last = len(draws) - 1
        return {
            "lower": draws[floor(last * 0.025)],
            "upper": draws[ceil(last * 0.975)],
            "seed": self.seed,
            "resamples": self.resamples,
            "nonempty_resamples": len(draws),
            "source_games": len(self.games),
            "method": "source_game_cluster_percentile",
        }


def _paired(left, right, bootstrap):
    accuracy = exact_sign_test(
        {cid: [row["correct"]] for cid, row in left.items()},
        {cid: [row["correct"]] for cid, row in right.items()},
    )
    delta = {cid: int(right[cid]["correct"]) - int(row["correct"]) for cid, row in left.items()}
    cp = {
        cid: min(right[cid]["cp_loss"], v1.CLIP_CP) - min(row["cp_loss"], v1.CLIP_CP)
        for cid, row in left.items()
        if row["cp_loss"] is not None and right[cid]["cp_loss"] is not None
    }
    draws = bootstrap.draws_for(delta)
    return {
        **accuracy,
        "accuracy_gap": mean(delta.values()),
        "accuracy_gap_ci95": bootstrap.interval(draws),
        "cp_loss_gap": mean(cp.values()) if cp else None,
        "cp_loss_gap_n": len(cp),
        "cp_loss_gap_ci95": bootstrap.interval(bootstrap.draws_for(cp)) if cp else None,
    }, draws


def _hypotheses(freeze, configs):
    low = [key for key, row in configs.items() if row["effort"] == "low"]
    primary = tuple(f"{name}/low" for name in freeze.plan["primary"])
    yield "primary", (primary[0], "no_engine"), (primary[1], "no_engine")
    for first, second in combinations(low, 2):
        for arm in mq.ARMS:
            if arm == "no_engine" and {first, second} == set(primary):
                continue
            yield "baseline_pair", (first, arm), (second, arm)
    for config in configs:
        yield "engine_lift", (config, "no_engine"), (config, "with_engine")
    luna = [key for key in configs if "gpt-6-luna" in key]
    for (first, second), arm in product(combinations(luna, 2), mq.ARMS):
        yield "effort_pair", (first, arm), (second, arm)


def holm(rows, family_size):
    maximum = 0
    for rank, row in enumerate(sorted(rows, key=lambda row: row["p_value"])):
        maximum = max(maximum, min(1.0, (family_size - rank) * row["p_value"]))
        row["holm_p_value"] = maximum
        row["holm_reject_0_05"] = maximum <= 0.05


def _comparisons(freeze, configs, complete, bootstrap):
    rows = []
    family_size = 0
    lifts = defaultdict(list)
    for kind, left, right in _hypotheses(freeze, configs):
        if kind != "primary":
            family_size += 1
        if left not in complete or right not in complete:
            continue
        result, draws = _paired(complete[left], complete[right], bootstrap)
        model = configs[left[0]]
        transport_change = kind == "engine_lift" and model["vendor"] == "google"
        row = {
            **result,
            "kind": kind,
            "left": list(left),
            "right": list(right),
            "google_transport_change": transport_change,
        }
        if kind == "engine_lift" and model["effort"] == "low":
            lifts[model["tier"]].append((row, draws))
        rows.append(row)
    holm([row for row in rows if row["kind"] != "primary"], family_size)
    return (
        rows,
        family_size,
        {
            tier: {
                "baseline_models": [row["left"][0] for row, _ in values],
                "mean_engine_lift": mean(row["accuracy_gap"] for row, _ in values),
                "ci95": bootstrap.interval(
                    map(mean, zip(*(draws for _, draws in values), strict=True))
                ),
                "google_transport_change": any(row["google_transport_change"] for row, _ in values),
            }
            for tier, values in lifts.items()
        },
    )


def price_matches(freeze):
    rules = freeze.plan["tier_pricing"]
    prices = {
        model: Decimal(spec["batch"][0]) * rules["input_million"]
        + Decimal(spec["batch"][1]) * rules["output_million"]
        for model, spec in freeze.models.items()
    }
    closed = [name for name, spec in freeze.models.items() if not spec["tier"].startswith("open_")]
    opened = prices.keys() - set(closed)
    matches = {}
    for name in sorted(opened):
        ratios = {
            candidate: max(prices[name], prices[candidate]) / min(prices[name], prices[candidate])
            for candidate in closed
        }
        nearest = min(ratios.values())
        matches[name] = {
            "reference_price_usd": prices[name],
            "ratio": nearest,
            "closed_models": [
                candidate
                for candidate, ratio in ratios.items()
                if ratio == nearest and ratio <= Decimal(freeze.plan["price_match_max_ratio"])
            ],
        }
    return matches


def _frontier(arms):
    points = [
        {
            "configuration": model,
            "arm": arm,
            "gross_usd": main["gross_usd"],
            "cost_per_correct_usd": main["cost_per_correct_usd"],
            "accuracy": main["accuracy"],
            "wilson_95": main["wilson_95"],
        }
        for model, model_arms in arms.items()
        for arm, passes in model_arms.items()
        if (main := passes[1])["complete"] and main["gross_usd"] is not None
    ]
    return [
        point
        for point in points
        if not any(
            other["gross_usd"] <= point["gross_usd"]
            and other["accuracy"] >= point["accuracy"]
            and (other["gross_usd"] < point["gross_usd"] or other["accuracy"] > point["accuracy"])
            for other in points
        )
    ]


def score(freeze: mq.Freeze, receipt: dict, scope: str | None = None) -> dict:
    kind = receipt["kind"]
    if kind not in {LIVE, REPLAY, FIXTURE} or receipt.get("freeze_sha256") != freeze.id:
        raise ValueError("v2 scorer needs a matching receipt, replay, or fixture freeze")
    scope = scope or receipt["scope"]
    configs = freeze.configurations(None)
    passes = dict(freeze.passes(scope))
    grouped = defaultdict(list)
    for row in receipt["entries"]:
        if row["scope"] != scope:
            continue
        config, arm, number = row["configuration"], row["arm"], row["pass"]
        ids = row["case_ids"]
        if (
            config not in configs
            or arm not in mq.ARMS
            or number not in passes
            or len(ids) != len(set(ids))
            or not set(ids) <= passes[number].keys()
            or not all(set(row.get(field, {})) <= set(ids) for field in ("answers", "failures"))
        ):
            raise ValueError("receipt contains unexpected model, arm, pass or case IDs")
        grouped[config, arm, number].append(row)
    selected = set(receipt["selected_configurations"]) if scope == receipt["scope"] else set()
    present = selected | {config for config, _, _ in grouped}
    if not present <= configs.keys():
        raise ValueError("unexpected receipt configurations")
    arms, repeats, incomplete, complete = {}, {}, [], {}
    for config in sorted(present):
        arms[config] = {}
        for arm in mq.ARMS:
            results, scopes = {}, {}
            for number, cases in passes.items():
                entries = grouped[config, arm, number]
                rows, finished = _arm_rows(entries, cases, freeze.reference)
                summary = _summarize(list(rows.values()), entries)
                summary.update(complete=finished, expected=len(cases), rows=rows)
                scopes[number] = {**summary, **live_v1._arm_harness(configs[config], arm)}
                results[number] = rows if finished else {}
                if not finished:
                    incomplete.append(
                        {
                            "configuration": config,
                            "arm": arm,
                            "pass": number,
                            "submitted": len(rows),
                            "expected": len(cases),
                        }
                    )
            arms[config][arm] = scopes
            if scopes[1]["complete"]:
                complete[config, arm] = results[1]
            if scope == mq.HOLDOUT:
                repeats.setdefault(config, {})[arm] = _repeat(
                    results, set(freeze.manifest["repeat_case_ids"])
                )
    paired, family_size, tier_lifts = [], 0, {}
    if scope == mq.HOLDOUT:
        bootstrap = GameBootstrap(passes[1], **freeze.plan["bootstrap"])
        paired, family_size, tier_lifts = _comparisons(freeze, configs, complete, bootstrap)
    return {
        "kind": kind,
        "scope": scope,
        "freeze_sha256": freeze.id,
        "hashes": {
            key: value
            for key, value in freeze.manifest.items()
            if key.endswith("_sha256") or key in ("fixtures", "instructions")
        },
        "configurations": {
            key: {field: configs[key][field] for field in ("catalog_id", "effort", "tier")}
            for key in sorted(present)
        },
        "arms": arms,
        "incomplete_arms": incomplete,
        "secondary_family_size": family_size,
        "paired": paired,
        "tier_lifts": tier_lifts,
        "repeatability": repeats,
        "cost_accuracy_frontier": _frontier(arms) if scope == mq.HOLDOUT else [],
        "price_matches": price_matches(freeze),
    }
