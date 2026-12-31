"""Plan or explicitly submit the frozen move-quality Batch API experiment."""

import argparse
import json
from pathlib import Path

from chess_analytics.analyst.move_quality_live import CHECKED_DATE, MATRIX, run

PROJECT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    pilot = parser.add_mutually_exclusive_group()
    pilot.add_argument("--pilot", action="store_true", help="Use the ten ADR 0136 cases")
    pilot.add_argument(
        "--pilot-fresh", action="store_true", help="Use the ten fresh ADR 0138 cases"
    )
    parser.add_argument("--resume", type=Path, help="Continue a live receipt into a new output")
    parser.add_argument(
        "--model",
        dest="models",
        action="append",
        choices=sorted({v for m in MATRIX for v in (m.catalog_id, m.model_id)}),
        help="Repeat to select models. Defaults to all six.",
    )
    parser.add_argument(
        "--models",
        dest="model_csv",
        help="Comma-separated catalog ids. Defaults to all six.",
    )
    parser.add_argument("--offline-prices", action="store_true", help="Dry run with frozen rates")
    parser.add_argument(
        "--openai-price-checked-utc-date",
        default=CHECKED_DATE,
        help="UTC date the frozen OpenAI Batch rates were confirmed",
    )
    parser.add_argument("--live", action="store_true", help="Submit batches under written caps")
    parser.add_argument(
        "--acknowledge-personal-account",
        action="store_true",
        help="Confirm personal keys and written approval of these run caps",
    )
    parser.add_argument("--openrouter-cap-usd", type=float)
    parser.add_argument("--openai-cap-usd", type=float)
    parser.add_argument("--output", type=Path, help="New JSON path. Live default is under work/")
    args = parser.parse_args(argv)
    payload = vars(args)
    csv = payload.pop("model_csv")
    if csv is not None:
        selected = [part.strip() for part in csv.split(",") if part.strip()]
        if not selected:
            parser.error("select distinct models from ADR 0136")
        payload["models"] = [*(payload["models"] or []), *selected]
    try:
        receipt = run(PROJECT, **payload)
    except (ValueError, OSError) as exc:
        parser.error(str(exc))
    if args.live:
        path = args.output or PROJECT / "work" / f"move-quality-{receipt['run_id']}.json"
        print(
            json.dumps(
                {
                    "receipt": str(path),
                    "complete": receipt["complete"],
                    "providers": receipt["providers"],
                },
                indent=2,
            )
        )
        return 0 if receipt["complete"] else 1
    print(json.dumps(receipt, indent=2))
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
