#!/usr/bin/env python3
"""Append one official-rebalance observation to the fill ledger.

Measurement only. Does not change official cash BIL, the 4 bp assumption,
or close-confirm / next-open execution.

    python scripts/append_execution_ledger.py --seed
    python scripts/append_execution_ledger.py --event path/to/event.json
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[1]
if str(ROOT) not in sys.path:
    sys.path.insert(0, str(ROOT))

from src.execution_ledger import (  # noqa: E402
    empty_ledger,
    ensure_seed,
    load_ledger,
    write_ledger,
    append_event,
)

DEFAULT_DIR = ROOT / "data" / "execution_ledger"


def _load_or_empty(directory: Path) -> dict:
    path = directory / "ledger.json"
    if not path.is_file():
        return empty_ledger()
    return load_ledger(path)


def main(argv=None) -> int:
    parser = argparse.ArgumentParser(description="Append a read-only execution observation.")
    parser.add_argument("--directory", default=str(DEFAULT_DIR), help="Ledger directory.")
    parser.add_argument("--seed", action="store_true", help="Ensure the 2026-11-02 drill-record seed exists.")
    parser.add_argument("--event", help="JSON file with one event to append.")
    args = parser.parse_args(argv)
    if args.seed == bool(args.event):
        parser.error("pass exactly one of --seed or --event")
    directory = Path(args.directory)
    ledger = _load_or_empty(directory)
    if args.seed:
        updated, added = ensure_seed(ledger)
        write_ledger(directory, updated)
        print(
            f"{'seeded' if added else 'seed already present'} {directory / 'ledger.json'} "
            f"n_events={updated['n_events']} (observational; official cash stays BIL)"
        )
        return 0
    event = json.loads(Path(args.event).read_text(encoding="utf-8"))
    updated = append_event(ledger, event)
    write_ledger(directory, updated)
    print(
        f"appended {event.get('event_id')} to {directory / 'ledger.json'} "
        f"n_events={updated['n_events']} (observational; no slippage conclusion)"
    )
    return 0


if __name__ == "__main__":
    raise SystemExit(main())
