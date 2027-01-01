"""Freeze the ADR 0140 cases offline using the v1 PGN walk."""

from __future__ import annotations

import argparse
from collections import Counter, defaultdict
from hashlib import sha256
from pathlib import Path

from chess_analytics.analyst import move_quality as mq
from chess_analytics.common import digest, write_json

if __package__:
    from . import build_move_quality_v1_cases as v1
else:
    import build_move_quality_v1_cases as v1

PROJECT = v1.PROJECT
CASES = "evals/cases/move_quality_v2.json"
PILOTS = "evals/cases/move_quality_v2_pilots.json"
MANIFEST = "evals/cases/move_quality_v2_manifest.json"
QUOTA = 44
PILOT_SCOPES = ("pilot", "pilot_fresh")


def build(project: Path) -> tuple[list, dict, dict]:
    v1_manifest, v1_cases = mq.load_cases(project)
    excluded = {" ".join(case["fen"].split()[:4]) for case in v1_cases}
    bands = defaultdict(list)
    candidates = v1.collect_positions(project)
    for key, row in candidates.items():
        if key not in excluded:
            bands[row["phase"], row["difficulty"]].append(row)

    main, repeats = [], []
    pilot_rows: dict[str, list[dict]] = {scope: [] for scope in PILOT_SCOPES}
    for phase, difficulty in sorted(v1.QUOTAS):
        band = f"{phase}_{difficulty}"
        rows = sorted(
            bands[phase, difficulty], key=lambda row: sha256(row["fen_key"].encode()).hexdigest()
        )
        by_game = {}
        for row in rows:
            by_game.setdefault((row["source"], row["game_index"]), row)
        chosen = list(by_game.values())
        if len(chosen) < QUOTA + 4:
            raise ValueError(f"insufficient distinct source games for {band}")
        for rank, row in enumerate(chosen[:QUOTA], 1):
            case = make_case(row, len(main) + 1, band, "holdout")
            main.append(case)
            if rank <= 2:
                repeats.append(case["id"])
        for offset, scope in enumerate(PILOT_SCOPES):
            pilot_rows[scope].extend(chosen[QUOTA + 2 * offset : QUOTA + 2 * offset + 2])

    pilots = {}
    for scope, rows in pilot_rows.items():
        selected = rows[::2] + rows[1:2]
        pilots[scope] = [
            make_case(row, index, f"{row['phase']}_{row['difficulty']}", scope)
            for index, row in enumerate(selected, 1)
        ]

    metadata = {
        "case_set": "move_quality_v2",
        "canonicalization": "sha256 of json.dumps(cases sorted by id, sort_keys=True) utf-8",
        "built_by": "scripts/build_move_quality_v2_cases.py",
        "candidate_positions": len(candidates) - len(excluded),
        "excluded_v1_canonical_sha256": v1_manifest["case_set_sha256"],
        "fixtures": {path: digest(project / path) for path in v1.FIXTURES},
        "instructions": {
            "no_engine": mq.instructions_sha256(mq.NO_ENGINE_INSTRUCTIONS),
            "with_engine": mq.instructions_sha256(mq.WITH_ENGINE_INSTRUCTIONS),
        },
        "quotas": dict(sorted(Counter(case["band"] for case in main).items())),
        "question_types": dict(Counter(case["question_type"] for case in main)),
        "repeat_case_ids": repeats,
        "source_games": len({(case["source"], case["game_index"]) for case in main}),
        "max_continuation_ply": v1.MAX_PLY,
        "cases": len(main),
    }
    return main, pilots, metadata


def make_case(row: dict, index: int, band: str, scope: str) -> dict:
    question = "best_move" if index % 2 else "evaluate_candidate"
    prefix = {"holdout": "mq2", "pilot": "mq2p", "pilot_fresh": "mq2f"}[scope]
    return {
        **v1._case(index, row, question),
        "id": f"{prefix}_{index:03d}",
        "band": band,
        "split": scope,
    }


def write_cases(project: Path) -> dict:
    cases, pilots, manifest = build(project)
    write_json(project / CASES, cases)
    write_json(project / PILOTS, pilots)
    manifest.update(
        case_file=CASES,
        case_file_sha256=digest(project / CASES),
        case_set_sha256=mq.case_set_digest(cases),
        pilot_file=PILOTS,
        pilot_file_sha256=digest(project / PILOTS),
        pilot_set_sha256={scope: mq.case_set_digest(rows) for scope, rows in pilots.items()},
    )
    previous = project / MANIFEST
    if previous.is_file():
        import json

        frozen = json.loads(previous.read_text())
        if all(frozen.get(key) == value for key, value in manifest.items()):
            return frozen
    write_json(previous, manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=PROJECT)
    args = parser.parse_args()
    print(write_cases(args.project)["case_set_sha256"])


if __name__ == "__main__":
    main()
