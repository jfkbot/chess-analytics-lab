"""Run coach replay, fixture, or live cases, or quote a proposed live evaluation."""

import argparse
import json
import os
import sys
from pathlib import Path

from chess_analytics import coach_backends
from chess_analytics.coach import CoachTools, RecordedToolBackend
from chess_analytics.coach.budget import FIRST_LIVE_COACH_MODEL
from chess_analytics.coach.transport import ReplayTransport
from chess_analytics.coach_live_runner import run_coach_eval


class _LazyLiveBackend:
    """Open the warehouse backend only when a live tool actually runs."""

    def __init__(self, project: Path):
        self._project = project
        self._inner = None

    def execute(self, name: str, args: dict) -> dict:
        if self._inner is None:
            self._inner = coach_backends.CoachLiveBackend(self._project)
        return self._inner.execute(name, args)


ROOT = Path(__file__).resolve().parents[1]
FIXTURE = ROOT / "tests/fixtures/coach_offline.json"


def _items(path, field):
    data = json.loads(path.read_text(encoding="utf-8"))
    items = data.get(field) if isinstance(data, dict) else data
    if not isinstance(items, list) or not all(isinstance(item, dict) for item in items):
        raise ValueError(f"expected a list of {field}")
    return items


def _tool_backend(args) -> str:
    if args.tool_backend:
        return args.tool_backend
    return "live" if args.mode == "live" else "recorded"


def _project(args) -> Path:
    if args.project is not None:
        return args.project
    env = os.environ.get("CHESSLAB_PROJECT")
    return Path(env) if env else ROOT


def _tools(args, backend: str):
    if args.dry_run:
        return CoachTools(RecordedToolBackend([]))
    if backend == "live":
        if args.mode != "live":
            raise ValueError("live tool backend requires --mode live")
        return CoachTools(_LazyLiveBackend(_project(args)))
    return CoachTools(RecordedToolBackend(_items(args.recordings, "recordings")))


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__, allow_abbrev=False)
    parser.add_argument("--mode", choices=["replay", "fixture", "live"], default="replay")
    parser.add_argument("--replay", type=Path)
    parser.add_argument("--cases", type=Path, default=FIXTURE)
    parser.add_argument("--recordings", type=Path, default=FIXTURE)
    parser.add_argument("--tool-backend", choices=["recorded", "live"])
    parser.add_argument("--project", type=Path)
    parser.add_argument("--model", default=FIRST_LIVE_COACH_MODEL)
    parser.add_argument("--max-run-usd", type=float, required=True)
    parser.add_argument("--acknowledge-personal-account", action="store_true")
    parser.add_argument("--output-dir", type=Path, default=Path("reports/coach"))
    parser.add_argument("--run-id")
    parser.add_argument("--deterministic", action="store_true")
    parser.add_argument("--dry-run", action="store_true")
    args = parser.parse_args(argv)
    try:
        cases = _items(args.cases, "cases")
        tools = _tools(args, _tool_backend(args))
        factory = None
        if args.mode != "live":
            if args.replay is None:
                raise ValueError("--replay is required in offline modes")
            replay = json.loads(args.replay.read_text(encoding="utf-8"))
            if not isinstance(replay, dict) or not all(
                isinstance(replay.get(case.get("id")), list) for case in cases
            ):
                raise ValueError("expected a replay list for each case id")

            def factory(case):
                return ReplayTransport(replay[case["id"]])
        elif args.replay:
            raise ValueError("cannot label replay turns as live")
        # Live mode leaves factory unset so the runner installs the provider transport.
        result = run_coach_eval(
            ROOT,
            cases,
            model=args.model,
            mode=args.mode,
            max_run_usd=args.max_run_usd,
            acknowledged=args.acknowledge_personal_account,
            output_dir=args.output_dir,
            deterministic=args.deterministic,
            run_id=args.run_id,
            tools=tools,
            transport_factory=factory,
            dry_run=args.dry_run,
        )
        if args.dry_run:
            print(json.dumps(result, sort_keys=True))
        else:
            print(args.output_dir / f"coach-eval-receipt-{result['run_id']}.json")
        return 0
    except (ValueError, OSError, KeyError, TypeError, RuntimeError) as exc:
        print(f"coach eval: {exc}", file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
