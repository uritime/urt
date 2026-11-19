"""Conformance tests for CQRS-015, CQRS-016, and CQRS-032 pinned selectors and constraint graphs."""
from __future__ import annotations

import copy
import json
from pathlib import Path
import unittest

import jsonschema

from uritime_urt import (
    URTError,
    resolve_temporal_intent,
    revise_plan_anchor_resolution,
    select_across_sources,
    select_next_event,
    select_previous_event,
    selector_anchor_key,
    validate_multi_source_selector,
    validate_temporal_constraint_graph,
    validate_temporal_intent,
)


def _load_schema(name: str) -> dict:
    path = Path(__file__).resolve().parents[1] / "src" / "uritime_urt" / "schemas" / name
    return json.loads(path.read_text(encoding="utf-8"))


def _event(
    *,
    eid: str,
    source: str = "https://autodo.example.org/events",
    stream_id: str = "backup:host-a",
    store_id: str = "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
    generation: int = 1,
    seq: int,
    occurred_at: str,
    recorded_at: str | None = None,
    host: str = "host-a",
    result: str = "succeeded",
    event_name: str = "BackupCompleted",
) -> dict:
    payload = {
        "id": eid,
        "source": source,
        "event_name": event_name,
        "stream": {
            "id": stream_id,
            "store_id": store_id,
            "generation": generation,
            "sequence": seq,
        },
        "occurred_at": occurred_at,
        "host": host,
        "result": result,
    }
    if recorded_at is not None:
        payload["recorded_at"] = recorded_at
    return payload


def _base_intent(ast_node: dict, *, revision: int = 1) -> dict:
    return {
        "schema": "urt.temporal-intent/v1",
        "intent_id": "urn:uuid:9a12b38c-77de-59bb-8d2f-3044f38dc001",
        "revision": revision,
        "source": {
            "kind": "user_text",
            "locale": "pl-PL",
            "text": "Sprawdź zgodność kotwic next/previous oraz before/after",
        },
        "ast": ast_node,
        "context": {
            "reference_now": "2026-11-18T09:00:00Z",
            "timezone": "Europe/Warsaw",
            "policy_ref": "urn:uuid:dff0532c-1a3e-5886-9b77-c9dd0bebefbf",
        },
        "ambiguities": [],
        "provenance": {"kind": "synthetic_fixture"},
    }


class TemporalIntentConformanceTests(unittest.TestCase):
    def test_pinned_anchors_survive_restart_and_later_events(self) -> None:
        selector_node = {
            "op": "next",
            "selector_id": "sel-backup-host-a",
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
                    "sequence": 10,
                },
                "occurred_not_before": "2026-11-18T09:00:00Z",
                "late_policy": "exclude_events_before_reference",
                "tie_breaker": "stream_sequence",
                "on_missing": "wait",
            },
        }
        key = selector_anchor_key(selector_node)
        self.assertEqual(key, "sel-backup-host-a")

        intent = _base_intent({"op": "after", "anchor": selector_node, "offset": "PT0S"})
        ev_first = _event(eid="urn:uuid:1111", seq=11, occurred_at="2026-11-18T09:05:00Z")
        res_initial = resolve_temporal_intent(
            intent,
            observed_events=[ev_first],
            resolved_at="2026-11-18T09:06:00Z",
        )
        jsonschema.validate(res_initial, _load_schema("resolution-v1.schema.json"))
        self.assertEqual(res_initial["status"], "resolved")
        pinned = {key: res_initial["evidence"][0]}

        # Restart with a competing earlier-seq event or empty event buffer still returns pinned anchor.
        ev_override = _event(eid="urn:uuid:2222", seq=12, occurred_at="2026-11-18T09:08:00Z")
        res_restarted = resolve_temporal_intent(
            intent,
            observed_events=[ev_override],
            pinned_anchors=pinned,
            resolved_at="2026-11-18T12:00:00Z",
        )
        self.assertEqual(res_restarted["status"], "resolved")
        self.assertEqual(res_restarted["descriptor"]["at"], "2026-11-18T09:05:00Z")
        self.assertTrue(res_restarted["evidence"][0]["pinned"])
        self.assertEqual(res_restarted["evidence"][0]["id"], "urn:uuid:1111")

    def test_scope_isolation_and_previous_knowledge_cutoff(self) -> None:
        base_selector = {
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
                "sequence": 50,
            },
            "knowledge_cutoff": "2026-11-18T09:05:00Z",
            "late_policy": "exclude_events_before_reference",
            "tie_breaker": "stream_sequence",
            "on_missing": "fail",
        }
        events = [
            _event(eid="wrong-host", seq=12, occurred_at="2026-11-18T09:02:00Z", recorded_at="2026-11-18T09:02:01Z", host="host-b"),
            _event(eid="known-ok", seq=14, occurred_at="2026-11-18T09:03:00Z", recorded_at="2026-11-18T09:03:05Z"),
            _event(eid="learned-after-cutoff", seq=15, occurred_at="2026-11-18T09:04:00Z", recorded_at="2026-11-18T09:06:00Z"),
        ]
        prev = select_previous_event(base_selector, events)
        self.assertIsNotNone(prev)
        self.assertEqual(prev["id"], "known-ok")

        nxt = select_next_event(
            {**base_selector, "start_cursor": {**base_selector["start_cursor"], "sequence": 10}, "on_missing": "wait"},
            [_event(eid="wrong-host", seq=11, occurred_at="2026-11-18T09:02:00Z", host="host-b")],
        )
        self.assertIsNone(nxt)

    def test_multi_source_selector_order_and_tie_breakers(self) -> None:
        multi_sel = {
            "domain": "observed_event",
            "sources": [
                {
                    "source": "https://beta.example.org/events",
                    "stream": "backup:host-a",
                    "start_cursor": {"store_id": "store-beta", "generation": 1, "sequence": 0},
                },
                {
                    "source": "https://alpha.example.org/events",
                    "stream": "backup:host-a",
                    "start_cursor": {"store_id": "store-alpha", "generation": 1, "sequence": 0},
                },
            ],
            "scope": {"host": "host-a"},
            "event_type": "BackupCompleted",
            "order": "stream_sequence",
            "tie_breaker": "source_order_then_sequence_then_id",
            "late_policy": "include_within_watermark",
            "on_missing": "wait",
        }
        with self.assertRaises(URTError) as ctx:
            validate_multi_source_selector(multi_sel)
        self.assertEqual(ctx.exception.code, "invalid_selector")

        ev_alpha = _event(
            eid="ev-a",
            source="https://alpha.example.org/events",
            store_id="store-alpha",
            seq=1,
            occurred_at="2026-11-18T09:05:00Z",
        )
        ev_beta = _event(
            eid="ev-b",
            source="https://beta.example.org/events",
            store_id="store-beta",
            seq=99,
            occurred_at="2026-11-18T09:05:00Z",
        )
        multi_order = {**multi_sel, "order": "occurred_at"}
        chosen_order = select_across_sources(multi_order, [ev_alpha, ev_beta], direction="next")
        self.assertIsNotNone(chosen_order)
        self.assertEqual(chosen_order["id"], "ev-b")

        multi_lex = {**multi_order, "tie_breaker": "source_lex_then_sequence_then_id"}
        chosen_lex = select_across_sources(multi_lex, [ev_alpha, ev_beta], direction="next")
        self.assertIsNotNone(chosen_lex)
        self.assertEqual(chosen_lex["id"], "ev-a")

        # Validates inside TemporalIntent AST too.
        intent = _base_intent({"op": "next", "selector": multi_order})
        validate_temporal_intent(intent)
        res = resolve_temporal_intent(intent, observed_events=[ev_alpha, ev_beta], resolved_at="2026-11-18T09:06:00Z")
        self.assertEqual(res["status"], "resolved")
        self.assertEqual(res["evidence"][0]["id"], "ev-b")

    def test_before_after_range_cycles_and_plan_anchor_revision(self) -> None:
        # Unknown future `before` cannot resolve retroactively even if the event already happened later in observed_events.
        future_ev = _event(eid="deploy-done", event_name="Deployed", seq=5, occurred_at="2026-11-18T09:08:00Z")
        before_unknown = _base_intent(
            {
                "op": "before",
                "target": "completion",
                "anchor": {"domain": "observed_event"},
                "on_unknown_deadline": "needs_clarification",
            }
        )
        res_unknown = resolve_temporal_intent(before_unknown, observed_events=[future_ev], resolved_at="2026-11-18T09:09:00Z")
        jsonschema.validate(res_unknown, _load_schema("resolution-v1.schema.json"))
        self.assertEqual(res_unknown["status"], "needs_clarification")
        self.assertEqual(res_unknown["reason"], "unbounded_future_fact_before")
        self.assertFalse(res_unknown["dispatch_allowed"])

        # `after` referencing a planned boundary (not observed_event) remains waiting.
        after_plan = _base_intent(
            {
                "op": "after",
                "anchor": {
                    "domain": "accepted_plan_occurrence",
                    "plan_id": "plan-1",
                    "revision": 1,
                    "occurrence_id": "backup-1",
                    "planned_for": "2026-11-18T09:01:00Z",
                },
            }
        )
        res_after = resolve_temporal_intent(after_plan)
        self.assertEqual(res_after["status"], "waiting")
        self.assertEqual(res_after["reason"], "after_requires_observed_fact")

        # `range` validates bounds and detects empty_eligibility_window.
        ok_range = _base_intent({"op": "range", "start": "2026-11-18T09:00:00Z", "end": "2026-11-18T09:30:00Z"})
        res_range = resolve_temporal_intent(ok_range)
        self.assertEqual(res_range["status"], "resolved")
        self.assertEqual(res_range["descriptor"]["kind"], "interval")

        empty_range = _base_intent({"op": "range", "start": "2026-11-18T09:30:00Z", "end": "2026-11-18T09:00:00Z"})
        res_empty = resolve_temporal_intent(empty_range)
        self.assertEqual(res_empty["status"], "rejected")
        self.assertEqual(res_empty["reason"], "empty_eligibility_window")

        # Dependency cycle detection.
        self.assertEqual(validate_temporal_constraint_graph({"archive": ["backup"], "backup": []}), ["backup", "archive"])
        with self.assertRaises(URTError) as cyc_ctx:
            validate_temporal_constraint_graph({"a": ["b"], "b": ["c"], "c": ["a"]})
        self.assertEqual(cyc_ctx.exception.code, "temporal_dependency_cycle")

        # Planned anchor shift creates a new revision/resolution without mutating prior objects.
        before_plan = _base_intent(
            {
                "op": "before",
                "target": "completion",
                "anchor": {
                    "domain": "accepted_plan_occurrence",
                    "plan_id": "plan-deploy",
                    "revision": 1,
                    "occurrence_id": "deploy-1",
                },
                "margin": "PT5M",
            },
            revision=1,
        )
        before_snapshot = copy.deepcopy(before_plan)
        rev1 = resolve_temporal_intent(
            before_plan,
            accepted_plans={("plan-deploy", 1): {"deploy-1": "2026-11-18T10:00:00Z"}},
            resolved_at="2026-11-18T09:00:00Z",
        )
        rev2 = revise_plan_anchor_resolution(
            before_plan,
            updated_anchor_plan={("plan-deploy", 1): {"deploy-1": "2026-11-18T10:30:00Z"}},
            new_revision=2,
            resolved_at="2026-11-18T09:05:00Z",
        )
        self.assertEqual(before_plan, before_snapshot)
        self.assertEqual(rev1["descriptor"]["at"], "2026-11-18T09:55:00Z")
        self.assertEqual(rev2["intent_revision"], 2)
        self.assertEqual(rev2["descriptor"]["at"], "2026-11-18T10:25:00Z")
        self.assertNotEqual(rev1["resolution_id"], rev2["resolution_id"])

    def test_selector_anchor_key_isolates_op_and_fail_closed_knowledge_cutoff(self) -> None:
        base_sel = {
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
                "sequence": 10,
            },
            "late_policy": "exclude_events_before_reference",
            "tie_breaker": "stream_sequence",
            "on_missing": "fail",
        }
        next_node = {"op": "next", "selector": copy.deepcopy(base_sel)}
        prev_node = {"op": "previous", "selector": copy.deepcopy(base_sel)}
        k_next = selector_anchor_key(next_node)
        k_prev = selector_anchor_key(prev_node)
        self.assertNotEqual(k_next, k_prev)

        # Resolve a range combining previous + next over identical selectors with separate pinned anchors.
        range_intent = _base_intent({"op": "range", "start": prev_node, "end": next_node})
        pinned = {
            k_prev: {
                "id": "urn:uuid:prev-1",
                "source": "https://autodo.example.org/events",
                "stream": "backup:host-a",
                "store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
                "generation": 1,
                "sequence": 9,
                "occurred_at": "2026-11-18T08:00:00Z",
            },
            k_next: {
                "id": "urn:uuid:next-1",
                "source": "https://autodo.example.org/events",
                "stream": "backup:host-a",
                "store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
                "generation": 1,
                "sequence": 11,
                "occurred_at": "2026-11-18T10:00:00Z",
            },
        }
        res_range = resolve_temporal_intent(range_intent, observed_events=[], pinned_anchors=pinned)
        self.assertEqual(res_range["status"], "resolved")
        self.assertEqual(res_range["descriptor"]["start"], "2026-11-18T08:00:00Z")
        self.assertEqual(res_range["descriptor"]["end"], "2026-11-18T10:00:00Z")

        # knowledge_cutoff must fail closed when recorded_at is missing on both single-source and multi-source selectors.
        sel_cutoff = {
            **base_sel,
            "start_cursor": {**base_sel["start_cursor"], "sequence": 50},
            "knowledge_cutoff": "2026-11-18T09:05:00Z",
        }
        ev_missing_rec = _event(eid="missing-rec", seq=12, occurred_at="2026-11-18T09:01:00Z", recorded_at=None)
        ev_valid_rec = _event(
            eid="valid-rec",
            seq=13,
            occurred_at="2026-11-18T09:02:00Z",
            recorded_at="2026-11-18T09:04:00Z",
        )
        matched_single = select_previous_event(sel_cutoff, [ev_missing_rec])
        self.assertIsNone(matched_single)
        matched_valid = select_previous_event(sel_cutoff, [ev_missing_rec, ev_valid_rec])
        self.assertIsNotNone(matched_valid)
        self.assertEqual(matched_valid["id"], "valid-rec")

        multi_cutoff = {
            "domain": "observed_event",
            "sources": [
                {
                    "source": "https://autodo.example.org/events",
                    "stream": "backup:host-a",
                    "start_cursor": {
                        "store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
                        "generation": 1,
                        "sequence": 0,
                    },
                }
            ],
            "scope": {"host": "host-a"},
            "event_type": "BackupCompleted",
            "order": "occurred_at",
            "tie_breaker": "source_order_then_sequence_then_id",
            "knowledge_cutoff": "2026-11-18T09:05:00Z",
            "late_policy": "include_within_watermark",
            "on_missing": "fail",
        }
        self.assertIsNone(select_across_sources(multi_cutoff, [ev_missing_rec], direction="next"))
        multi_ok = select_across_sources(multi_cutoff, [ev_missing_rec, ev_valid_rec], direction="next")
        self.assertIsNotNone(multi_ok)
        self.assertEqual(multi_ok["id"], "valid-rec")

        # Malformed non-empty recorded_at and occurred_at strings must fail closed (never crash selector matching).
        ev_bad_rec = _event(
            eid="bad-rec",
            seq=11,
            occurred_at="2026-11-18T09:00:30Z",
            recorded_at="not-an-iso-ts",
        )
        ev_bad_calendar_rec = _event(
            eid="bad-cal-rec",
            seq=12,
            occurred_at="2026-11-18T09:00:40Z",
            recorded_at="2026-99-99T00:00:00Z",
        )
        ev_bad_occ = _event(
            eid="bad-occ",
            seq=12,
            occurred_at="not-an-occurred-ts",
            recorded_at="2026-11-18T09:01:00Z",
        )
        sel_next_cutoff = {
            **base_sel,
            "start_cursor": {**base_sel["start_cursor"], "sequence": 10},
            "knowledge_cutoff": "2026-11-18T09:05:00Z",
        }
        self.assertIsNone(select_previous_event(sel_cutoff, [ev_bad_rec, ev_bad_calendar_rec, ev_bad_occ]))
        self.assertIsNone(select_next_event(sel_next_cutoff, [ev_bad_rec, ev_bad_calendar_rec, ev_bad_occ]))
        self.assertIsNone(select_across_sources(multi_cutoff, [ev_bad_rec, ev_bad_calendar_rec, ev_bad_occ], direction="next"))
        next_valid = select_next_event(sel_next_cutoff, [ev_bad_rec, ev_bad_calendar_rec, ev_bad_occ, ev_valid_rec])
        self.assertIsNotNone(next_valid)
        self.assertEqual(next_valid["id"], "valid-rec")
        multi_bad_then_valid = select_across_sources(
            multi_cutoff, [ev_bad_rec, ev_bad_occ, ev_valid_rec], direction="next"
        )
        self.assertIsNotNone(multi_bad_then_valid)
        self.assertEqual(multi_bad_then_valid["id"], "valid-rec")


if __name__ == "__main__":
    unittest.main()
