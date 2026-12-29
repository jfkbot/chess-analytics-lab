"""Command-line entry point for immutable monthly extracts."""

import argparse
import json
from http.client import HTTPException
from pathlib import Path

import duckdb

from .loader import ConflictError
from .monthly import MEMORY_LIMIT, THREADS, load_months
from .remote import DISK_BUDGET


def main(argv: list[str] | None = None) -> None:
    parser = argparse.ArgumentParser(description="Build or verify a Lichess Parquet snapshot.")
    parser.add_argument("--output", required=True, type=Path, help="snapshot root")
    parser.add_argument(
        "--month",
        dest="months",
        required=True,
        action="append",
        help="YYYY-MM from 2013-01 to 2025-09 (repeatable)",
    )
    parser.add_argument("--manifest", type=Path, help="JSON shard list in place of discovery")
    parser.add_argument("--allow-network", action="store_true", help="allow anonymous HTTPS")
    parser.add_argument(
        "--disk-budget-bytes",
        type=int,
        default=DISK_BUDGET,
        help=f"output root budget (default {DISK_BUDGET})",
    )
    parser.add_argument(
        "--max-download-bytes", type=int, help="total byte cap for tree pages and shards"
    )
    parser.add_argument(
        "--memory-limit", default=MEMORY_LIMIT, help=f"DuckDB memory limit (default {MEMORY_LIMIT})"
    )
    parser.add_argument(
        "--threads", type=int, default=THREADS, help=f"DuckDB threads (default {THREADS})"
    )
    try:
        receipt = load_months(**vars(parser.parse_args(argv)))
    except ConflictError as error:
        parser.error(f"{error} {json.dumps(error.counts, sort_keys=True)}")
    except (ValueError, OSError, HTTPException, duckdb.Error) as error:
        parser.error(str(error))
    print(json.dumps(receipt, sort_keys=True))


if __name__ == "__main__":
    main()
