#!/usr/bin/env python3
"""Materialize one explicit finite horizon into a user-selected local Autodo DB.

This does not start a worker or run an operation.  Repeat the same horizon after
an interrupted handoff; the ledger freezes bindings, used anchors and goal specs.
The reviewed Autodo package must be installed or explicitly selected by source.
"""
from __future__ import annotations

import argparse
import json
import sys
from pathlib import Path

from uritime_urt.autodo import DeliveryLedger, StoreSink, plan_goals, preflight_autodo_store
from uritime_urt.canonical import read_json
from uritime_urt.errors import URTError
from uritime_urt.timeutil import parse_instant


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--binding", required=True)
    parser.add_argument("--descriptor", required=True)
    parser.add_argument("--ledger", required=True)
    parser.add_argument("--autodo-db", required=True)
    parser.add_argument("--autodo-source", help="Reviewed local checkout; optional when Autodo is installed")
    parser.add_argument("--anchors", help="JSON map of immutable observed anchor instants")
    parser.add_argument("--after", required=True)
    parser.add_argument("--before", required=True)
    parser.add_argument("--now", required=True, help="Explicit evaluation instant; never used to shift expired windows")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--max-scan", type=int, default=100000)
    args = parser.parse_args(argv)
    try:
        binding = read_json(Path(args.binding).read_bytes())
        descriptor = read_json(Path(args.descriptor).read_bytes())
        options = dict(after=parse_instant(args.after), before=parse_instant(args.before), now=parse_instant(args.now),
                       anchors=read_json(Path(args.anchors).read_bytes()) if args.anchors else None,
                       limit=args.limit, max_scan=args.max_scan)
        # Validate the complete bounded plan before importing/constructing Store,
        # whose current initialization is mutating (see Autodo AUTO-008).
        plan_goals(binding, descriptor, **options)
        autodo_db = preflight_autodo_store(args.autodo_db)
        if args.autodo_source:
            source = Path(args.autodo_source).expanduser().resolve() / "src"
            if not (source / "subactor_autonomy/store.py").is_file():
                raise URTError("invalid_autodo_source", "Expected a reviewed local Autodo source checkout")
            sys.path.insert(0, str(source))
        # Import only the library Store.  No build_runtime, model, worker or proxy.
        from subactor_autonomy.store import Store
        result = DeliveryLedger(args.ledger).materialize(
            binding, descriptor, sink=StoreSink(Store(autodo_db)), **options)
        print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
        return 0
    except (URTError, OSError, ImportError) as exc:
        print(json.dumps({"error": getattr(exc, "code", type(exc).__name__), "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 1


if __name__ == "__main__":
    raise SystemExit(main())
