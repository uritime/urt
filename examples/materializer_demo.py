#!/usr/bin/env python3
"""Demonstrate real local Store + persistent horizons + receipt recovery.

Only a pure local math expression is executed. All databases are temporary.
The model fixture refuses every inference call; SubLLM and GPU are not started.
"""
from __future__ import annotations

import argparse
from datetime import timedelta
import json
from pathlib import Path
import sys
import tempfile

from uritime_urt import to_uri
from uritime_urt.autodo import DeliveryLedger, StoreSink
from uritime_urt.errors import URTError
from uritime_urt.materializer import Materializer
from uritime_urt.timeutil import parse_instant


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    parser.add_argument("--autodo-source", help="Reviewed Autodo 0.2.0 checkout; unnecessary when installed")
    args = parser.parse_args(argv)
    if args.autodo_source:
        source = Path(args.autodo_source).resolve() / "src"
        if not (source / "subactor_autonomy/store.py").is_file():
            parser.error("Expected a reviewed Autodo source checkout")
        sys.path.insert(0, str(source))
    from subactor_autonomy.store import Store, advance_generation
    from subactor_autonomy.engine import Supervisor
    from subactor_autonomy.execution import Executor
    from subactor_autonomy.registry import Registry as OperationRegistry

    class NoInference:
        calls = 0
        def complete_json(self, *args, **kwargs):
            self.calls += 1
            raise AssertionError("Recovery must not call a model")
        def select_operation(self, *args, **kwargs):
            self.calls += 1
            raise AssertionError("Recovery must not select another operation")

    start = parse_instant("2026-11-18T12:00:00Z")
    with tempfile.TemporaryDirectory(prefix="urt-materializer-demo-") as temporary:
        root = Path(temporary)
        store = Store(root / "autonomy.db")
        sink = StoreSink(store)
        executor = Executor()
        registry = OperationRegistry(store, executor); registry.seed()
        doc = {"urt": "1", "kind": "rate", "start": "2026-11-18T12:00:00Z", "every": "PT60S", "count": 3}
        binding = {"schema": "urt.autodo-binding/v1", "id": "materializer-demo-v1", "reference": to_uri(doc),
                   "window": "PT300S", "misfire": {"policy": "skip", "grace": "PT30S", "max_catch_up": 10},
                   "goal_template": {"objective": "Dodaj a i b dla wystąpienia.", "input": {"a": 2, "b": 3},
                                     "success": {"path": "/result", "equals": 5}, "allowed_operations": ["math.add"]}}
        config = {"schema": "urt.materializer/v1", "id": "demo", "descriptor": doc, "binding": binding,
                  "target_id": sink.target_id, "start": doc["start"], "batch_seconds": 60,
                  "lookahead_seconds": 180, "max_batches": 3}
        ledger = DeliveryLedger(root / "deliveries.sqlite")
        materializer = Materializer(root / "cursor.sqlite", config)
        first = materializer.tick(now=start, owner="materializer-first", ledger=ledger, sink=sink)
        assert len(store.goals()) == 3

        # Simulate a worker stopping immediately after committing its receipt.
        lease = store.claim("stopped-worker", start.timestamp(), 3)
        operation = registry.get("math.add")
        action = store.start_action(lease, operation, {"a": 2, "b": 3}, start.timestamp())
        result = executor.execute(operation["definition"], {"a": 2, "b": 3})
        store.finish_action(lease, action, (start + timedelta(seconds=1)).timestamp(), result=result)
        restarted = Store(store.path)
        llm = NoInference()
        supervisor = Supervisor(restarted, OperationRegistry(restarted, executor), executor, llm,
                                clock=lambda: (start + timedelta(seconds=4)).timestamp(), lease_seconds=3)
        supervisor.tick()
        recovered = restarted.get_goal(lease["id"])
        assert recovered["status"] == "succeeded" and recovered["successful_runs"] == 1
        assert len(restarted.actions(lease["id"])) == 1 and llm.calls == 0

        replay = Materializer(materializer.path).tick(
            now=start, owner="materializer-restarted", ledger=DeliveryLedger(ledger.path), sink=StoreSink(restarted))
        assert len(restarted.goals()) == 3 and replay["completed_batches"] == 0
        identity = restarted.identity()
        advance_generation(restarted.path, expected_uuid=identity["database_uuid"], expected_generation=identity["generation"])
        refused = False
        try:
            Materializer(materializer.path).tick(now=start, owner="after-restore", ledger=ledger, sink=StoreSink(Store(restarted.path)))
        except URTError as exc:
            refused = exc.code == "target_conflict"
        assert refused
        output = {"schema": "urt.materializer-demo/v1", "goals_created": 3,
                  "completed_batches": first["completed_batches"], "cursor": first["cursor"],
                  "restarted_completed_batches": replay["completed_batches"],
                  "receipt_recovery_status": recovered["status"], "successful_runs": recovered["successful_runs"],
                  "actions_for_recovered_goal": 1, "model_calls": llm.calls,
                  "changed_store_generation_refused": refused, "external_effects": False}
        print(json.dumps(output, ensure_ascii=False, indent=2))


if __name__ == "__main__":
    main()
