"""URT-006 temporal relation boundaries and error-policy tests."""
from __future__ import annotations

import copy

import pytest

from uritime_urt import URTError, resolve_temporal_intent, validate_temporal_intent


def _intent(ast: dict) -> dict:
    return {
        "schema": "urt.temporal-intent/v1",
        "intent_id": "urn:uuid:relations-1",
        "revision": 1,
        "source": {"kind": "user_text", "locale": "en", "text": "relation fixture"},
        "ast": ast,
        "context": {
            "reference_now": "2026-11-18T09:00:00Z",
            "timezone": "Europe/Warsaw",
            "policy_ref": "urn:uuid:policy-relations",
        },
        "ambiguities": [],
        "provenance": {"kind": "relation_test"},
    }


def _selector(*, on_missing: str, wait_deadline: str | None = None) -> dict:
    selector = {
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
        "on_missing": on_missing,
    }
    if wait_deadline is not None:
        selector["wait_deadline"] = wait_deadline
    return selector


def test_after_next_waiting_and_wait_deadline_boundaries():
    waiting_selector = _selector(on_missing="wait", wait_deadline="2026-11-18T09:09:00Z")
    intent = _intent({"op": "after", "anchor": {"op": "next", "selector": waiting_selector}, "offset": "PT0S"})
    before_deadline = resolve_temporal_intent(intent, resolved_at="2026-11-18T09:05:00Z")
    assert before_deadline["status"] == "waiting"
    assert before_deadline["reason"] == "waiting_for_anchor"
    assert before_deadline["dispatch_allowed"] is False
    expired = resolve_temporal_intent(intent, resolved_at="2026-11-18T09:09:30Z")
    assert expired["status"] == "rejected"
    assert expired["reason"] == "wait_deadline_exceeded"
    assert expired["dispatch_allowed"] is False

    fail_intent = _intent({"op": "after", "anchor": {"op": "next", "selector": _selector(on_missing="fail")}, "offset": "PT0S"})
    fail = resolve_temporal_intent(fail_intent)
    assert fail["status"] == "rejected"
    assert fail["reason"] == "anchor_not_found"


def test_before_plan_margin_inclusive_boundary_and_unknown_future_policy():
    def before_node(*, boundary: str, on_unknown: str = "rejected") -> dict:
        return {
            "op": "before",
            "target": "completion",
            "anchor": {
                "domain": "accepted_plan_occurrence",
                "plan_id": "deploy-1",
                "revision": 1,
                "occurrence_id": "deploy-1",
                "planned_for": "2026-11-18T10:00:00Z",
            },
            "margin": "PT5M",
            "boundary": boundary,
            "on_unknown_deadline": on_unknown,
        }

    plans = {("deploy-1", 1): {"deploy-1": "2026-11-18T10:00:00Z"}}
    exclusive = resolve_temporal_intent(_intent(before_node(boundary="exclusive")), accepted_plans=plans)
    inclusive = resolve_temporal_intent(_intent(before_node(boundary="inclusive")), accepted_plans=plans)
    assert exclusive["status"] == "resolved" and inclusive["status"] == "resolved"
    assert exclusive["descriptor"]["at"] == "2026-11-18T09:55:00Z"
    assert exclusive["eligibility"]["completion_deadline_inclusive"] is False
    assert inclusive["eligibility"]["completion_deadline_inclusive"] is True

    unknown_wait = _intent({
        "op": "before",
        "target": "completion",
        "anchor": {"domain": "unknown_future_fact"},
        "on_unknown_deadline": "waiting",
    })
    result_wait = resolve_temporal_intent(unknown_wait)
    assert result_wait["status"] == "waiting"
    assert result_wait["reason"] == "unbounded_future_fact_before"
    unknown_reject = _intent({
        "op": "before",
        "target": "completion",
        "anchor": {"domain": "unknown_future_fact"},
        "on_unknown_deadline": "rejected",
    })
    result_reject = resolve_temporal_intent(unknown_reject)
    assert result_reject["status"] == "rejected"
    assert result_reject["reason"] == "unbounded_future_fact_before"


def test_previous_cursor_boundary_and_selector_errors():
    selector = _selector(on_missing="fail")
    event = {
        "id": "urn:uuid:event-after-cursor",
        "source": "https://autodo.example.org/events",
        "event_name": "BackupCompleted",
        "stream": {
            "id": "backup:host-a",
            "store_id": "urn:uuid:b6506864-aa44-5c59-8a4e-c2f768145483",
            "generation": 1,
            "sequence": 11,
        },
        "occurred_at": "2026-11-18T09:05:00Z",
        "host": "host-a",
        "result": "succeeded",
    }
    preview = resolve_temporal_intent(_intent({"op": "previous", "selector": selector}), observed_events=[event])
    assert preview["status"] == "rejected"
    assert preview["reason"] == "anchor_not_found"


def test_while_and_until_bounded_duration_validation_and_fail_closed_resolution():
    for op in ("while", "until"):
        for duration_key in ("maximum_duration", "timeout"):
            valid = _intent({"op": op, duration_key: "PT1H"})
            validate_temporal_intent(valid)
        for invalid in ({}, {"maximum_duration": "PT0S"}, {"timeout": "PT0S"}, {"maximum_duration": "-PT1H"}):
            with pytest.raises(URTError):
                validate_temporal_intent(_intent({"op": op, **invalid}))
        resolved = resolve_temporal_intent(_intent({"op": op, "maximum_duration": "PT1H"}))
        assert resolved["status"] == "rejected"
        assert resolved["reason"] == f"unsupported_resolution_op:{op}"
        assert resolved["dispatch_allowed"] is False
    # Validation never mutates caller objects.
    intent = _intent({"op": "while", "maximum_duration": "PT1H"})
    snapshot = copy.deepcopy(intent)
    validate_temporal_intent(intent)
    assert intent == snapshot
