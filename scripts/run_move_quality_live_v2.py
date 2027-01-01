"""Quote the frozen ADR 0140 grid or explicitly execute it under written caps."""

from __future__ import annotations

import argparse
import json
from decimal import Decimal
from pathlib import Path

from chess_analytics.analyst import move_quality_v2 as mq
from chess_analytics.analyst.move_quality_v2_live import run_live

PROJECT = Path(__file__).resolve().parents[1]


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group()
    mode.add_argument("--dry-run", action="store_true", help="Quote offline (default)")
    mode.add_argument("--live", action="store_true", help="Send paid requests")
    scope_group = parser.add_mutually_exclusive_group()
    scope_group.add_argument("--holdout", action="store_const", const="holdout", dest="scope")
    scope_group.add_argument("--pilot", action="store_const", const="pilot", dest="scope")
    scope_group.add_argument(
        "--pilot-fresh", action="store_const", const="pilot_fresh", dest="scope"
    )
    parser.add_argument("--resume", type=Path, help="Continue the ledger into a new live receipt")
    parser.add_argument("--model", action="append", help="Repeat to select catalog models")
    parser.add_argument("--models", help="Comma-separated catalog IDs")
    parser.add_argument("--offline-prices", action="store_true", help="Quote frozen rates offline")
    parser.add_argument("--openai-price-checked-utc-date")
    parser.add_argument("--openrouter-price-checked-utc-date")
    parser.add_argument("--acknowledge-personal-account", action="store_true")
    parser.add_argument("--openrouter-cap-usd", type=_usd)
    parser.add_argument("--openai-cap-usd", type=_usd)
    parser.add_argument("--output", type=Path, help="Write to a new JSON path")
    args = parser.parse_args(argv)
    if args.live and args.offline_prices:
        parser.error("--offline-prices is for dry runs")
    if args.resume and not args.live:
        parser.error("--resume requires --live")
    try:
        freeze = mq.Freeze(PROJECT)
        names = args.model
        if args.models is not None:
            csv = [name.strip() for name in args.models.split(",") if name.strip()]
            if not csv:
                parser.error("select distinct catalog models from ADR 0140")
            names = [*(names or []), *csv]
        models = None if args.resume and names is None else freeze.configurations(names)
        supplied = {"openrouter": args.openrouter_cap_usd, "openai": args.openai_cap_usd}
        required = {row["provider"] for row in models.values()} if args.live and models else set()
        caps = mq.caps_for(freeze, supplied, required)
        if args.live:
            path, report = run_live(
                PROJECT,
                freeze,
                models,
                args.scope,
                caps,
                output=args.output,
                resume=args.resume,
                acknowledge=args.acknowledge_personal_account,
                openai_date=args.openai_price_checked_utc_date,
                router_date=args.openrouter_price_checked_utc_date,
            )
            print(
                json.dumps(
                    {
                        "receipt": str(path),
                        "complete": report["complete"],
                        "providers": report["providers"],
                    },
                    indent=2,
                    default=float,
                )
            )
            return 0 if report["complete"] else 1
        payload = json.dumps(
            mq.quote(freeze, models, args.scope or mq.HOLDOUT, caps), indent=2, default=float
        )
        if args.output is not None:
            with args.output.open("x") as stream:
                stream.write(payload + "\n")
        print(payload)
    except (ArithmeticError, KeyError, OSError, TypeError, ValueError) as exc:
        parser.error(str(exc))
    return 0


def _usd(value: str) -> Decimal:
    try:
        return Decimal(value)
    except ArithmeticError as exc:
        raise argparse.ArgumentTypeError("expected a USD amount") from exc


if __name__ == "__main__":
    raise SystemExit(main())
