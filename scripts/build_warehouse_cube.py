"""Append warehouse aggregates to the public dashboard cube.

The script reads a local ``warehouse.duckdb``. It does not download. Cells
under 10 games are dropped, and player or game identifiers are not written.
``opening_game`` is the training selection. ``retained_game`` is not read.
The period window is the min and max ``utc_date`` of standard, non-bot games.
A ``fact_game`` warehouse still builds the analytical grains, including
clock cells when ``fact_move`` has them. The committed cube was rebuilt
with the command below: 569,634 bytes, 34,084 rows, and 1,009,445
``game_cell`` games after the 10-game floor. ``scripts/build_clock_games.py``
then added the clock-game sample. The committed file is 593,637 bytes
and 35,100 rows. The file stays under 10 MB or the write fails.

From the repository root on the machine that has the openings warehouse:

    uv run --locked --no-editable \
      python scripts/build_warehouse_cube.py \
      --warehouse data/openings/published/00e7a73fbf67c401e23b4b4b/warehouse.duckdb

Search order when ``--warehouse`` is omitted: ``CHESSLAB_WAREHOUSE``,
``data/warehouse.duckdb``, ``warehouse.duckdb``, the latest
``data/published/*/warehouse.duckdb``, then the latest
``data/openings/published/*/warehouse.duckdb``.
"""

from __future__ import annotations

import argparse
import sys
from pathlib import Path

import duckdb

ROOT = Path(__file__).resolve().parents[1]
sys.path.insert(0, str(ROOT / "src"))

from chess_analytics.dashboard_cube import (  # noqa: E402
    WAREHOUSE_GRAINS,
    connect,
    locate_warehouse,
    records,
    warehouse_rows,
    warehouse_source,
    write_cube,
)


def main(argv: list[str] | None = None) -> int:
    parser = argparse.ArgumentParser(description="Aggregate warehouse.duckdb into the cube")
    parser.add_argument("--warehouse", type=Path, default=None)
    parser.add_argument(
        "--cube",
        type=Path,
        default=ROOT / "data" / "public" / "dashboard_cube.parquet",
    )
    parser.add_argument("--output", type=Path, default=None)
    args = parser.parse_args(argv)
    source = locate_warehouse(args.warehouse, ROOT)
    if source is None:
        print(
            "No warehouse.duckdb found. Pass --warehouse or set CHESSLAB_WAREHOUSE.",
            file=sys.stderr,
        )
        print(
            "The public cube stays the published aggregate until this command succeeds.",
            file=sys.stderr,
        )
        return 2
    with duckdb.connect(str(source), read_only=True) as connection:
        kind = warehouse_source(connection)
        if not kind:
            print(
                "warehouse is missing fact_game or opening_game.",
                file=sys.stderr,
            )
            return 2
        added = warehouse_rows(connection)
    existing = _read_cube(args.cube) if args.cube.is_file() else []
    kept = [row for row in existing if row["grain"] not in WAREHOUSE_GRAINS]
    destination = args.output or args.cube
    size = write_cube([*kept, *added], destination)
    covered = sum(int(row["games"]) for row in added if row["grain"] == "game_cell")
    print(
        f"Wrote {destination} ({size} bytes, {len(kept) + len(added)} rows, "
        f"{len(added)} from {kind}; game_cell covers {covered} games)"
    )
    return 0


def _read_cube(path: Path) -> list[dict[str, object]]:
    with connect(path) as connection:
        return records(connection.execute('select * from "cube"'))


if __name__ == "__main__":
    raise SystemExit(main())
