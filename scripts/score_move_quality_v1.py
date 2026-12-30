"""Dry-run scorer for replayed move-quality answers. No model call and no key."""

from __future__ import annotations

import argparse
import json
from pathlib import Path

from chess_analytics.analyst.move_quality import (
    REPLAY_PATH,
    load_reference,
    score_replay,
)

PROJECT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Score a move-quality replay file")
    parser.add_argument("--project", type=Path, default=PROJECT)
    parser.add_argument("--replay", type=Path, default=None)
    parser.add_argument("--dry-run", action="store_true", default=True)
    args = parser.parse_args(argv)
    replay_path = args.replay or (args.project / REPLAY_PATH)
    replay = json.loads(replay_path.read_text())
    reference = load_reference(args.project)
    scored = score_replay(args.project, replay, reference)
    summary = {key: value for key, value in scored.items() if key != "rows"}
    if reference is None:
        summary["reference"] = "skipped"
        summary["reference_reason"] = "reference_not_written"
    print(json.dumps(summary, indent=2, sort_keys=True))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
