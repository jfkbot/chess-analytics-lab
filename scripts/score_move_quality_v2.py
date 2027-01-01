"""Score an ADR 0140 receipt or replay offline against the frozen reference."""

from __future__ import annotations

import argparse
import gzip
import json
from pathlib import Path

from chess_analytics.analyst.move_quality_v2 import HOLDOUT, SCOPES, Freeze
from chess_analytics.analyst.move_quality_v2_charts import charts
from chess_analytics.analyst.move_quality_v2_score import score
from chess_analytics.common import digest


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("receipt", type=Path, help="JSON or JSON.gz receipt, replay or fixture")
    parser.add_argument("--scope", choices=SCOPES, help="Score an earlier scope in the ledger")
    parser.add_argument("--project", type=Path, default=Path(__file__).resolve().parents[1])
    parser.add_argument("--output", type=Path, help="Write the scorecard to a new JSON path")
    parser.add_argument("--charts", type=Path, help="Write a new Vega-Lite holdout chart spec")
    args = parser.parse_args(argv)
    try:
        if args.receipt.suffix == ".gz":
            with gzip.open(args.receipt, "rt") as stream:
                receipt = json.load(stream)
        else:
            receipt = json.loads(args.receipt.read_text())
        scorecard = score(Freeze(args.project), receipt, args.scope)
        scorecard["receipt_sha256"] = digest(args.receipt)
        report = json.dumps(scorecard, indent=2, default=float)
        if args.charts:
            if scorecard["scope"] != HOLDOUT or (
                args.output and args.charts.resolve() == args.output.resolve()
            ):
                raise ValueError("charts require a holdout scorecard and a separate output path")
            with args.charts.open("x") as stream:
                stream.write(json.dumps(charts(scorecard), indent=2, default=float) + "\n")
        if args.output:
            with args.output.open("x") as stream:
                stream.write(report + "\n")
        else:
            print(report)
    except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
