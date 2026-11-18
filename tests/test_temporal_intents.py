"""Tests for typed TemporalIntent, event selectors, deterministic resolution and monitors."""
from __future__ import annotations

import ast
import json
from pathlib import Path
import unittest

import jsonschema

import uritime_urt
from uritime_urt import (
    URTError,
    intent_digest,
    normalize,
    parse_uri,
    resolve_temporal_intent,
    select_next_event,
    select_previous_event,
    to_uri,
    validate_temporal_intent,
    validate_temporal_monitor,
)


def _load_schema(name: str) -> dict:
    path = Path(__file__).resolve().parents[1] / "src" / "uritime_urt" / "schemas" / name
    return json.loads(path.read_text(encoding="utf-8"))


def _backup_archive_intent() -> dict:
    return {
        "schema": "urt.temporal-intent/v1",
        "intent_id": "urn:uuid:ce465db7-6948-55b6-baed-1cdf02dd3f1d",
        "revision": 1,
        "source": {
            "kind": "user_text",
            "locale": "pl-PL",
            "text": "Po następnym udanym backupie zarchiwizuj logi bieżącego uruchomienia w usłudze archiwum. Zakończ przed planowanym wdrożeniem.",
        },
        "ast": {
            "op": "all",
            "operands": [
                {
                    "op": "after",
                    "anchor": {
                        "op": "next",
                        "selector": {
                            "domain": "observed_event",
                            "source": "https://autodo.example.org/events",
                            "stream": "backup:host-a",
                            "scope": {"host": "host-a"},
                            "event_type": "BackupCompleted",
                            "result": "succeeded",
                            "order": "stream_sequence",
                            "start_cursor": {
                                "store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
                                "generation": 1,
                                "sequence": 40,
                            },
                            "occurred_not_before": "2026-11-18T09:00:00Z",
                            "late_policy": "exclude_events_before_reference",
                            "tie_breaker": "stream_sequence",
                            "on_missing": "wait",
                            "wait_deadline": "2026-11-18T09:09:00Z",
                        },
                    },
                    "offset": "PT0S",
                },
                {
                    "op": "before",
                    "target": "completion",
                    "anchor": {
                        "domain": "accepted_plan_occurrence",
                        "plan_id": "urn:uuid:ddde1ff1-737e-5a62-b04c-38cb63565d1a",
                        "revision": 2,
                        "occurrence_id": "deployment-1",
                        "planned_for": "2026-11-18T09:10:00Z",
                    },
                    "margin": "PT0S",
                    "boundary": "exclusive",
                },
            ],
        },
        "context": {
            "reference_now": "2026-11-18T09:00:00Z",
            "timezone": "Europe/Warsaw",
            "timezone_source": "explicit_example_profile",
            "tzdb_version": "fixture-context-not-a-live-tzdb-pin",
            "streams": [
                {
                    "source": "https://autodo.example.org/events",
                    "stream": "backup:host-a",
                    "store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
                    "generation": 1,
                    "sequence": 40,
                }
            ],
            "registry_revision": "fixture-registry-1",
            "policy_ref": "urn:uuid:dff0532c-1a3e-5886-9b77-c9dd0bebefbf",
            "causal_completeness": "complete_for_fixture_dependencies",
        },
        "ambiguities": [],
        "provenance": {
            "kind": "synthetic_fixture",
            "construction": "hand-authored typed example",
        },
        "initial_resolution_status": "waiting",
    }


def _backup_event(*, seq: int, occurred_at: str, result: str = "succeeded", generation: int = 1) -> dict:
    return {
        "id": f"urn:uuid:b48aafaf-8422-54aa-9c6e-62a818ac70{seq:02d}",
        "source": "https://autodo.example.org/events",
        "event_name": "BackupCompleted",
        "stream": {
            "id": "backup:host-a",
            "store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
            "generation": generation,
            "sequence": seq,
        },
        "occurred_at": occurred_at,
        "host": "host-a",
        "result": result,
    }


class TemporalIntentTests(unittest.TestCase):
    def test_urt_v1_core_and_schemas_preserved(self) -> None:
        doc = normalize({"urt": "1", "kind": "interval", "start": "2026-11-18T09:05:00Z", "end": "2026-11-18T09:10:00Z"})
        uri = to_uri(doc, inline=True)
        self.assertEqual(uri, "urt:v1:interval:2026-11-18T09:05:00Z/2026-11-18T09:10:00Z")
        self.assertEqual(parse_uri(uri), doc)
        hash_uri = to_uri(doc)
        self.assertTrue(hash_uri.startswith("urt:v1:sha256:"))

        intent = _backup_archive_intent()
        jsonschema.validate(intent, _load_schema("temporal-intent-v1.schema.json"))
        idigest = intent_digest(intent)
        self.assertTrue(idigest.startswith("sha256:"))
        self.assertFalse(idigest.startswith("urt:v1:sha256:"))

    def test_purity_and_dependency_direction(self) -> None:
        pkg_dir = Path(__file__).resolve().parents[1] / "src" / "uritime_urt"
        forbidden = {"autodo", "subactor_autonomy", "autonom", "sqlite3", "urllib", "http", "subprocess"}
        for name in ("selectors.py", "intents.py", "resolution.py"):
            tree = ast.parse((pkg_dir / name).read_text(encoding="utf-8"))
            imported: set[str] = set()
            for node in ast.walk(tree):
                if isinstance(node, ast.Import):
                    imported.update(alias.name.split(".")[0] for alias in node.names)
                elif isinstance(node, ast.ImportFrom) and node.module:
                    imported.add(node.module.split(".")[0])
            self.assertFalse(imported & forbidden, f"{name} imported forbidden modules: {imported & forbidden}")

    def test_waiting_late_filter_and_resolution_flow(self) -> None:
        intent = _backup_archive_intent()
        validate_temporal_intent(intent)
        res_schema = _load_schema("resolution-v1.schema.json")
        plans = {("urn:uuid:ddde1ff1-737e-5a62-b04c-38cb63565d1a", 2): {"deployment-1": "2026-11-18T09:10:00Z"}}

        # 1. Late report of yesterday's backup + failed backup + wrong generation are skipped.
        ignored_events = [
            _backup_event(seq=41, occurred_at="2026-11-18T08:55:00Z", result="succeeded"),
            _backup_event(seq=42, occurred_at="2026-11-18T09:02:00Z", result="failed"),
            _backup_event(seq=43, occurred_at="2026-11-18T09:03:00Z", result="succeeded", generation=2),
        ]
        res_wait = resolve_temporal_intent(
            intent,
            observed_events=ignored_events,
            accepted_plans=plans,
            resolved_at="2026-11-18T09:04:00Z",
        )
        jsonschema.validate(res_wait, res_schema)
        self.assertEqual(res_wait["status"], "waiting")
        self.assertFalse(res_wait["dispatch_allowed"])
        self.assertIsNone(res_wait["resolved_urt"])

        # 2. Qualifying backup arrives -> resolves deterministically.
        qualifying = _backup_event(seq=44, occurred_at="2026-11-18T09:05:00Z", result="succeeded")
        res_ok = resolve_temporal_intent(
            intent,
            observed_events=[*ignored_events, qualifying],
            accepted_plans=plans,
            resolved_at="2026-11-18T09:05:00.100000Z",
        )
        jsonschema.validate(res_ok, res_schema)
        self.assertEqual(res_ok["status"], "resolved")
        self.assertTrue(res_ok["dispatch_allowed"])
        self.assertEqual(res_ok["resolved_urt"], "urt:v1:interval:2026-11-18T09:05:00Z/2026-11-18T09:10:00Z")
        self.assertEqual(res_ok["eligibility"]["completion_deadline"], "2026-11-18T09:10:00Z")
        self.assertFalse(res_ok["eligibility"]["completion_deadline_inclusive"])
        self.assertEqual(res_ok["original_reference_now"], "2026-11-18T09:00:00Z")

        # 3. Past wait_deadline without qualifying event -> rejected.
        res_expired = resolve_temporal_intent(
            intent,
            observed_events=ignored_events,
            accepted_plans=plans,
            resolved_at="2026-11-18T09:09:30Z",
        )
        self.assertEqual(res_expired["status"], "rejected")
        self.assertEqual(res_expired["reason"], "wait_deadline_exceeded")

    def test_restart_invariance_dst_and_ambiguity_policies(self) -> None:
        base_intent = {
            "schema": "urt.temporal-intent/v1",
            "intent_id": "urn:uuid:11111111-1111-5111-8111-111111111111",
            "revision": 1,
            "source": {"kind": "user_text", "locale": "pl-PL", "text": "jutro rano"},
            "ast": {"op": "calendar_window", "day": "next_calendar_day", "local_time": "09:00:00", "duration": "PT1H"},
            "context": {"reference_now": "2026-11-18T09:00:00Z", "timezone": "Europe/Warsaw"},
            "ambiguities": [],
            "provenance": {"kind": "unit_test"},
        }
        # Even if restarted days later, next_calendar_day uses original reference_now 2026-11-18 -> 2026-11-19.
        res_later = resolve_temporal_intent(base_intent, resolved_at="2026-11-25T12:00:00Z")
        self.assertEqual(res_later["status"], "resolved")
        self.assertEqual(res_later["descriptor"]["start"], "2026-11-19T08:00:00Z")
        self.assertEqual(res_later["descriptor"]["end"], "2026-11-19T09:00:00Z")

        # DST spring-forward nonexistent local hour 2026-03-29 02:30:00 in Europe/Warsaw.
        spring_gap = dict(base_intent, ast={"op": "calendar_window", "day": "2026-03-29", "local_time": "02:30:00"})
        res_gap = resolve_temporal_intent(spring_gap)
        self.assertEqual(res_gap["status"], "rejected")
        self.assertEqual(res_gap["reason"], "nonexistent_local_time")

        # DST fall-back fold 2026-10-25 02:30:00 fold=0 vs fold=1 differ by 1 hour.
        fold0 = resolve_temporal_intent(dict(base_intent, ast={"op": "calendar_window", "day": "2026-10-25", "local_time": "02:30:00", "fold": 0}))
        fold1 = resolve_temporal_intent(dict(base_intent, ast={"op": "calendar_window", "day": "2026-10-25", "local_time": "02:30:00", "fold": 1}))
        self.assertEqual(fold0["descriptor"]["at"], "2026-10-25T00:30:00Z")
        self.assertEqual(fold1["descriptor"]["at"], "2026-10-25T01:30:00Z")

        # "za chwilę" (policy_alias) is distinct from while and clarifies when unpinned.
        alias_intent = dict(base_intent, ast={"op": "policy_alias", "alias": "za chwilę"})
        res_unclear = resolve_temporal_intent(alias_intent)
        self.assertEqual(res_unclear["status"], "needs_clarification")
        self.assertEqual(res_unclear["reason"], "unpinned_policy_alias")
        res_pinned = resolve_temporal_intent(alias_intent, policy_aliases={"za chwilę": "PT2M"})
        self.assertEqual(res_pinned["status"], "resolved")
        self.assertEqual(res_pinned["descriptor"]["at"], "2026-11-18T09:02:00Z")

    def test_unbounded_future_before_ast_safety_and_monitor(self) -> None:
        unresolved_before = {
            "schema": "urt.resolution/v1",
            "resolution_id": "urn:uuid:10f48e3a-27bb-5eb9-b400-3e11a8fac46c",
            "intent_ref": "urn:uuid:9254a34b-ab16-5e8f-9ee1-feaf08e3d632",
            "source_text": "Zrób backup dziesięć minut przed następną awarią hosta.",
            "status": "needs_clarification",
            "reason": "future_event_has_no_known_timestamp",
            "missing": "known planned boundary or explicitly accepted forecast",
            "resolved_urt": None,
            "dispatch_allowed": False,
            "explanation": "Samo oczekiwanie na fakt awarii nie pozwala wykonać operacji dziesięć minut przed nią.",
        }
        jsonschema.validate(unresolved_before, _load_schema("resolution-v1.schema.json"))

        before_failure = {
            "schema": "urt.temporal-intent/v1",
            "intent_id": "urn:uuid:9254a34b-ab16-5e8f-9ee1-feaf08e3d632",
            "revision": 1,
            "source": {"kind": "user_text", "locale": "pl-PL", "text": "10 minut przed następną awarią"},
            "ast": {"op": "before", "target": "completion", "anchor": {"domain": "observed_event"}, "margin": "PT10M"},
            "context": {"reference_now": "2026-11-18T09:00:00Z", "timezone": "Europe/Warsaw"},
            "ambiguities": [],
            "provenance": {"kind": "unit_test"},
        }
        res = resolve_temporal_intent(before_failure)
        self.assertEqual(res["status"], "rejected")
        self.assertEqual(res["reason"], "unbounded_future_fact_before")
        self.assertFalse(res["dispatch_allowed"])

        # Reject missing timezone, code injection, and unknown AST operators.
        no_tz = dict(before_failure, context={"reference_now": "2026-11-18T09:00:00Z"})
        with self.assertRaises(URTError):
            validate_temporal_intent(no_tz)
        with self.assertRaises(URTError):
            validate_temporal_intent(dict(before_failure, ast={"op": "unknown_op", "code": "os.system('x')"}))

        monitor = {
            "schema": "urt.temporal-monitor/v1",
            "monitor_id": "urn:uuid:53c9c1df-140d-5580-ac88-fd4d4cf4c2d0",
            "plan_id": "urn:uuid:d0344dff-f7a5-56f2-8a4d-2c71d711d5d7",
            "plan_revision": 1,
            "state": "proposal_only",
            "trigger": {
                "mode": "level",
                "predicate": {"observation_type": "ServiceHealthObserved", "source_binding": "health-reader", "scope": {"service": "archive"}, "field": "available", "equals": True},
                "observation_max_age": "PT10S",
                "poll_interval": "PT5S",
                "stability_window": "PT10S",
                "unknown_policy": "suspend_new_dispatch",
            },
            "guard": {
                "until": {"event_type": "PlanCancelled", "plan_id": "urn:uuid:d0344dff-f7a5-56f2-8a4d-2c71d711d5d7"},
                "maximum_duration": "PT1H",
                "maximum_dispatches": 12,
                "minimum_dispatch_interval": "PT5M",
                "maximum_inflight": 1,
            },
            "restart_policy": "resume_persisted_checkpoint_and_latch",
            "cancellation_policy": "stop_future_dispatch; reconcile_already_dispatched_effects",
            "policy_ref": "urn:uuid:dff0532c-1a3e-5886-9b77-c9dd0bebefbf",
        }
        jsonschema.validate(monitor, _load_schema("temporal-monitor-v1.schema.json"))
        validated_monitor = validate_temporal_monitor(monitor)
        self.assertFalse(validated_monitor["dispatch_allowed"])

        # Selector previous event lookup respects cursor sequence.
        hist = select_previous_event(
            {
                **_backup_archive_intent()["ast"]["operands"][0]["anchor"]["selector"],
                "start_cursor": {"store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483", "generation": 1, "sequence": 45},
            },
            [
                _backup_event(seq=42, occurred_at="2026-11-18T09:02:00Z"),
                _backup_event(seq=44, occurred_at="2026-11-18T09:05:00Z"),
                _backup_event(seq=46, occurred_at="2026-11-18T09:07:00Z"),
            ],
        )
        self.assertIsNotNone(hist)
        self.assertEqual(hist["stream"]["sequence"], 44)
        self.assertIsNotNone(uritime_urt.select_next_event)


if __name__ == "__main__":
    unittest.main()
