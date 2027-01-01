"""ADR 0140 freeze validation, grid, and offline quote."""

from __future__ import annotations

import gzip
import json
from collections import defaultdict
from decimal import Decimal
from pathlib import Path

from chess_analytics.analyst import move_quality as mq
from chess_analytics.analyst import move_quality_live as v1
from chess_analytics.common import digest

MANIFEST = "evals/cases/move_quality_v2_manifest.json"
FILES = {
    "case": "evals/cases/move_quality_v2.json",
    "pilot": "evals/cases/move_quality_v2_pilots.json",
    "reference": "evals/references/move_quality_v2.json",
    "run_plan": "evals/move_quality_v2/run_plan.json",
    "catalog": "evals/move_quality_v2/openrouter_catalog.json",
}
ADR = "docs/adr/0140-move-quality-v2.md"
ARMS = tuple(v1.INSTRUCTIONS)
HOLDOUT = "holdout"
SCOPES = (HOLDOUT, "pilot", "pilot_fresh")


def read(path: Path):
    return json.loads(path.read_text())


def check_hash(path: Path, expected: str) -> None:
    if digest(path) != expected:
        raise ValueError(f"move-quality v2 hash changed: {path.name}")


class Freeze:
    def __init__(self, project: Path):
        manifest = read(project / MANIFEST)
        self.id = digest(project / MANIFEST)
        for name, path in FILES.items():
            if path != manifest[f"{name}_file"]:
                raise ValueError(f"unexpected v2 {name} path")
            check_hash(
                project / path,
                manifest[f"{name}_file_sha256" if name in ("case", "pilot") else f"{name}_sha256"],
            )
        check_hash(project / ADR, manifest["adr_sha256"])
        v1_manifest, _ = mq.load_cases(project)
        if v1_manifest["case_set_sha256"] != manifest["excluded_v1_canonical_sha256"]:
            raise ValueError("excluded v1 case set changed")
        if tuple(manifest["fixtures"]) != tuple(sorted(v1_manifest["fixtures"])):
            raise ValueError("unexpected v2 fixtures")
        for path, expected in manifest["fixtures"].items():
            check_hash(project / path, expected)
        if manifest["instructions"] != {
            arm: mq.instructions_sha256(v1.INSTRUCTIONS[arm]) for arm in ARMS
        }:
            raise ValueError("arm instructions changed")
        self.manifest = manifest
        loaded = {HOLDOUT: read(project / FILES["case"]), **read(project / FILES["pilot"])}
        hashes = {HOLDOUT: manifest["case_set_sha256"], **manifest["pilot_set_sha256"]}
        if (
            set(loaded) != set(SCOPES)
            or {name: mq.case_set_digest(rows) for name, rows in loaded.items()} != hashes
        ):
            raise ValueError("canonical v2 case set changed")
        self.cases = {name: {row["id"]: row for row in loaded[name]} for name in SCOPES}
        reference = read(project / FILES["reference"])
        self.reference = reference["cases"]
        engine = reference["engine"]
        if (
            engine != manifest["engine"]
            or engine["binary_sha256"] != mq.PINNED_ENGINE_SHA256
            or engine["settings"]
            != {
                "clear_hash_before_each_search": True,
                "depth": 12,
                "hash_mb": 16,
                "multipv": "legal_move_count_capped_at_64",
                "multipv_cap": 64,
                "threads": 1,
            }
            or reference["case_set_sha256"] != hashes[HOLDOUT]
            or reference["pilot_set_sha256"] != manifest["pilot_set_sha256"]
            or reference["repeat"] != {"sessions": 2, "scores_matched": True}
            or reference["tolerance_cp"] != mq.TOLERANCE_CP
            or set(self.reference)
            != {case_id for cases in self.cases.values() for case_id in cases}
        ):
            raise ValueError("reference or engine pin changed")
        self.plan = read(project / FILES["run_plan"])
        limits = self.plan["request_limits"]
        if limits != {
            "batch_size": 16,
            "max_rounds": v1.MAX_ROUNDS,
            "planned_engine_rounds": 2,
            "output_tokens": v1.OUTPUT,
            "max_calls_per_response": 4,
        }:
            raise ValueError("request limits changed")
        self.models = {row["id"]: row for row in self.plan["models"]}
        self.catalog = read(project / FILES["catalog"])
        verify_catalog(self.models, self.catalog)
        self.usage = verify_usage(project, self.plan["usage_proxy"])

    def passes(self, scope: str):
        cases = self.cases[scope]
        yield 1, cases
        if scope == HOLDOUT:
            repeats = {case_id: cases[case_id] for case_id in self.manifest["repeat_case_ids"]}
            for number in range(2, self.plan["repeat_passes"] + 1):
                yield number, repeats

    def configurations(self, models: list[str] | None) -> dict:
        aliases = {
            alias: name
            for name in self.models
            for alias in (name, name.removesuffix(":batch"), submit_id(name))
        }
        names = (
            list(self.models) if models is None else [aliases.get(name, name) for name in models]
        )
        if not names or len(names) != len(set(names)) or not set(names) <= self.models.keys():
            raise ValueError("select distinct catalog models from ADR 0140")
        configs = {}
        for name in names:
            spec = self.models[name]
            model_id = submit_id(name)
            vendor = name.split("/", 1)[0]
            prices = {
                "input_usd_per_million": Decimal(spec["batch"][0]),
                "output_usd_per_million": Decimal(spec["batch"][1]),
            }
            if "sync" in spec:
                prices.update(
                    sync_input_usd_per_million=Decimal(spec["sync"][0]),
                    sync_output_usd_per_million=Decimal(spec["sync"][1]),
                )
            for effort in spec["efforts"]:
                configs[f"{name}/{effort}"] = {
                    **prices,
                    "catalog_id": name,
                    "model_id": model_id,
                    "vendor": vendor,
                    "provider": "openai" if vendor == "openai" else "openrouter",
                    "tier": spec["tier"],
                    "effort": effort,
                }
        return configs


def submit_id(name: str) -> str:
    return name.removesuffix(":batch").removeprefix("openai/")


def verify_catalog(models: dict, catalog: dict) -> None:
    ids = {row["id"]: row for row in catalog["data"]}
    for name, spec in models.items():
        _verify_price(ids, name, spec["batch"], spec)
        if "sync" in spec:
            _verify_price(ids, submit_id(name), spec["sync"], spec)


def _verify_price(ids, name, rates, spec):
    row = ids.get(name)
    if row is None:
        raise ValueError(f"missing OpenRouter model: {name}")
    pricing = row["pricing"]
    actual = [v1._amount(pricing[key]) * 1_000_000 for key in ("prompt", "completion")]
    if (
        actual != [Decimal(rate) for rate in rates]
        or v1._amount(pricing.get("request", "0"))
        or row["context_length"] < spec["context"]
        or row["is_open_weight"] is not spec["tier"].startswith("open_")
    ):
        raise ValueError(f"OpenRouter price, context, or weight classification drift: {name}")
    # The reserved requests must remain below any long-context price threshold.
    for override in pricing.get("overrides", []):
        if type(override.get("min_prompt_tokens")) is not int:
            raise ValueError(f"unsupported OpenRouter price override: {name}")


def verify_usage(project: Path, plan: dict) -> dict:
    path = project / "reports/move-quality-full-v1.json.gz"
    if plan["receipt_file"] != path.relative_to(project).as_posix():
        raise ValueError("unexpected usage proxy receipt")
    check_hash(path, plan["receipt_sha256"])
    with gzip.open(path, "rt") as stream:
        receipt = json.load(stream)
    if receipt["run_id"] != plan["run_id"]:
        raise ValueError("usage proxy run changed")
    names = {
        "astra": "gpt-6.3-astra",
        "sol": "gpt-6.2-sol",
        "opus": "anthropic/claude-opus-5.6",
        "sonnet": "anthropic/claude-sonnet-5.6",
        "argon": "google/gemini-4-argon",
        "neon": "google/gemini-4-neon",
    }
    totals: dict[str, dict] = {
        proxy: {
            arm: [
                sum(row[key] for row in receipt["models"][name]["batches"] if row["arm"] == arm)
                for key in ("prompt_tokens", "completion_tokens")
            ]
            for arm in ARMS
        }
        for proxy, name in names.items()
    }
    if totals != plan["tokens_per_100_cases"]:
        raise ValueError("usage proxy tokens changed")
    proxies = plan["router_mean"]
    totals["router mean"] = {
        arm: [
            sum((Decimal(totals[proxy][arm][i]) for proxy in proxies), Decimal(0)) / len(proxies)
            for i in range(2)
        ]
        for arm in ARMS
    }
    return totals


def requests(model: dict, arm: str, pending: dict) -> list[dict]:
    rows = v1._requests(model, arm, pending)
    # The v1 helper shares its options across rows. Replace the whole reasoning item.
    for row in rows:
        row["body"]["reasoning"] = {"effort": model["effort"]}
    return rows


def caps_for(freeze: Freeze, supplied: dict, required: set) -> dict:
    caps = {}
    for provider, maximum in freeze.plan["caps_usd"].items():
        value = supplied.get(provider)
        if value is None and provider not in required:
            caps[provider] = None
            continue
        try:
            cap = v1._amount(value)
        except (ArithmeticError, ValueError) as exc:
            raise ValueError(f"{provider} requires a finite positive written cap") from exc
        if not 0 < cap <= Decimal(maximum):
            raise ValueError(f"{provider} cap must be positive and at most ${maximum}")
        caps[provider] = cap
    return caps


def quote(freeze: Freeze, configs: dict, scope: str, caps: dict) -> dict:
    passes = list(freeze.passes(scope))
    trials = sum(len(cases) for _, cases in passes)
    limits = freeze.plan["request_limits"]
    expected = limits["planned_engine_rounds"]
    maximum = limits["max_rounds"]
    providers: dict[str, dict] = defaultdict(lambda: defaultdict(Decimal))
    details = {}
    for key, model in configs.items():
        provider = providers[model["provider"]]
        details[key] = {}
        proxy = freeze.models[model["catalog_id"]]["proxy"]
        for arm in ARMS:
            priced = v1._priced(model, arm)
            prompt, completion = freeze.usage[proxy][arm]
            if model["effort"] == "high":
                completion *= freeze.plan["usage_proxy"]["high_output_multiplier"]
            cost = Decimal(trials) / 100 * v1._price(priced, prompt, completion)
            size = 1 if v1._sync_arm(model, arm) else limits["batch_size"]
            outgoing = requests(priced, arm, v1._initial_input(passes[0][1], arm))
            reserves = sorted((v1._reservation(priced, [row]) for row in outgoing), reverse=True)
            largest = sum(reserves[:size])
            planned = trials * (expected if arm == "with_engine" else 1)
            worst = trials * (maximum if arm == "with_engine" else 1)
            details[key][arm] = {
                **v1._arm_harness(model, arm),
                "estimated_usd": cost,
                "largest_initial_reservation_usd": largest,
                "initial_requests": trials,
                "planned_requests": planned,
                "maximum_requests_before_recovery": worst,
            }
            provider["estimated_usd"] += cost
            provider["largest_initial_reservation_usd"] = max(
                provider["largest_initial_reservation_usd"], largest
            )
            provider["initial_requests"] += trials
            provider["planned_requests"] += planned
            provider["maximum_requests_before_recovery"] += worst
    for name, provider in providers.items():
        cap = caps[name]
        provider["cap_usd"] = cap
        provider["fraction_of_cap"] = None if cap is None else provider["estimated_usd"] / cap
        provider["below_85_percent_of_cap"] = (
            None
            if cap is None
            else provider["estimated_usd"] < cap * Decimal(freeze.plan["estimate_threshold"])
        )
        for key in ("initial_requests", "planned_requests", "maximum_requests_before_recovery"):
            provider[key] = int(provider[key])
    return {
        "kind": "move_quality_v2_dry_run",
        "freeze_sha256": freeze.id,
        "scope": scope,
        "configurations": len(configs),
        "trials_per_arm": trials,
        "initial_requests": 2 * trials * len(configs),
        "planned_requests": (1 + expected) * trials * len(configs),
        "maximum_requests_before_recovery": (1 + maximum) * trials * len(configs),
        "providers": dict(providers),
        "grid": details,
    }
