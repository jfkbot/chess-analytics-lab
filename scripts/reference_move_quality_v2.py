"""Build or reproduce the v2 reference using the pinned v1 direct UCI procedure."""

from __future__ import annotations

import argparse
import asyncio
import json
import os
from datetime import UTC, datetime
from pathlib import Path

import chess
import chess.engine

from chess_analytics.analyst import move_quality as mq
from chess_analytics.common import digest, write_json

if __package__:
    from . import build_move_quality_v2_cases as builder
    from . import reference_move_quality_v1 as v1
else:
    import build_move_quality_v2_cases as builder
    import reference_move_quality_v1 as v1

REFERENCE = "evals/references/move_quality_v2.json"
RUN_PLAN = "evals/move_quality_v2/run_plan.json"
CATALOG = "evals/move_quality_v2/openrouter_catalog.json"
ADR = "docs/adr/0140-move-quality-v2.md"


class _DirectUci:
    """Use python-chess UCI on the main thread for the v1 search routine."""

    def __init__(self, binary: Path):
        self.loop = asyncio.Runner()
        try:
            self.transport, self.protocol = self.run(
                chess.engine.popen_uci(str(binary), env={"PATH": os.defpath, "LC_ALL": "C"})
            )
        except BaseException:
            self.loop.close()
            raise
        self.options = self.protocol.options

    def run(self, awaitable):
        return self.loop.run(asyncio.wait_for(awaitable, 30))

    def configure(self, options):
        return self.run(self.protocol.configure(options))

    def analyse(self, board, limit, **kwargs):
        return self.run(self.protocol.analyse(board, limit, **kwargs))

    def close(self):
        try:
            self.run(self.protocol.quit())
        finally:
            self.transport.close()
            self.loop.close()


class _DirectSession(v1._Session):
    def __init__(self, binary: Path):
        self.engine = _DirectUci(binary)
        try:
            v1._configure(self.engine)
        except BaseException:
            self.close()
            raise
        self.name = self.engine.protocol.id.get("name")

    def close(self):
        self.engine.close()


def _score_cases(cases: list[dict], binary: Path) -> dict:
    session = _DirectSession(binary)
    try:
        return {
            "name": session.name,
            "cases": {case["id"]: session.score_board(chess.Board(case["fen"])) for case in cases},
        }
    finally:
        session.close()


def reference(project: Path, binary: Path | None) -> dict:
    if binary is None:
        identity = v1.read_engine_config(project)
        if identity is None or "binary" not in identity:
            raise ValueError(f"pinned Stockfish 16 required: {identity or 'engine_not_configured'}")
        binary = identity["binary"]
    actual = digest(binary)
    if actual != mq.PINNED_ENGINE_SHA256:
        raise ValueError(f"pinned Stockfish 16 hash mismatch: {actual}")
    manifest = json.loads((project / builder.MANIFEST).read_text())
    cases = json.loads((project / builder.CASES).read_text())
    pilots = json.loads((project / builder.PILOTS).read_text())
    if (
        mq.case_set_digest(cases) != manifest["case_set_sha256"]
        or digest(project / builder.CASES) != manifest["case_file_sha256"]
        or digest(project / builder.PILOTS) != manifest["pilot_file_sha256"]
    ):
        raise ValueError("case freeze changed before reference generation")
    rows = [*cases, *(case for scope in builder.PILOT_SCOPES for case in pilots[scope])]
    first = _score_cases(rows, binary)
    second = _score_cases(rows, binary)
    v1._require_repeat(first, second)
    if first["name"] != "Stockfish 16" or second["name"] != first["name"]:
        raise ValueError("unexpected engine identity")
    engine = {
        "binary_sha256": actual,
        "binary_bytes": binary.stat().st_size,
        "binary_path_recorded": False,
        "name": first["name"],
        "settings": {
            "clear_hash_before_each_search": True,
            "depth": v1.DEPTH,
            "hash_mb": v1.HASH_MB,
            "multipv": "legal_move_count_capped_at_64",
            "multipv_cap": v1.MULTIPV_CAP,
            "threads": v1.THREADS,
        },
    }
    return {
        "kind": "move_quality_v2 independent depth-limited reference",
        "case_set_sha256": manifest["case_set_sha256"],
        "pilot_set_sha256": manifest["pilot_set_sha256"],
        "generated_utc": datetime.now(UTC).replace(microsecond=0).isoformat(),
        "tolerance_cp": mq.TOLERANCE_CP,
        "engine": engine,
        "repeat": {"sessions": 2, "scores_matched": True},
        "cases": first["cases"],
    }


def write_reference(project: Path, result: dict) -> dict:
    manifest_path = project / builder.MANIFEST
    manifest = json.loads(manifest_path.read_text())
    reference_path = project / REFERENCE
    reference_path.parent.mkdir(parents=True, exist_ok=True)
    temp = reference_path.with_suffix(".json.tmp")
    with temp.open("w", encoding="utf-8") as stream:
        # One-space indentation keeps the reference below the tracked-file limit.
        json.dump(result, stream, indent=1, sort_keys=True)
        stream.write("\n")
        stream.flush()
        os.fsync(stream.fileno())
    temp.replace(reference_path)
    manifest.update(
        reference_file=REFERENCE,
        reference_sha256=digest(reference_path),
        engine=result["engine"],
        run_plan_file=RUN_PLAN,
        run_plan_sha256=digest(project / RUN_PLAN),
        catalog_file=CATALOG,
        catalog_sha256=digest(project / CATALOG),
        adr_sha256=digest(project / ADR),
    )
    write_json(manifest_path, manifest)
    return manifest


def main() -> None:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--project", type=Path, default=builder.PROJECT)
    parser.add_argument("--engine", type=Path, help="Path to the pinned Stockfish 16 binary")
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--write", action="store_true")
    mode.add_argument("--check", action="store_true")
    args = parser.parse_args()
    result = reference(args.project, args.engine)
    if args.check:
        saved = json.loads((args.project / REFERENCE).read_text())
        saved.pop("generated_utc")
        result.pop("generated_utc")
        if saved != result:
            parser.error("reference differs from the checked-in scores or metadata")
        print("Two Stockfish sessions match the frozen reference.")
    else:
        print(write_reference(args.project, result)["reference_sha256"])


if __name__ == "__main__":
    main()
