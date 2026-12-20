"""URT-003/URT-005 time semantics and injected resolver context tests."""
from __future__ import annotations

from uritime_urt import resolve_temporal_intent, select_previous_event


def _event(*, event_id: str, sequence: int, occurred_at: str, recorded_at: str) -> dict:
    return {
        "id": event_id,
        "source": "https://league.example.org/events",
        "event_name": "MatchCompleted",
        "stream": {
            "id": "match:team-a",
            "store_id": "urn:uuid:league-store",
            "generation": 1,
            "sequence": sequence,
        },
        "occurred_at": occurred_at,
        "recorded_at": recorded_at,
        "team": "A",
        "result": "final",
    }


def _selector(*, knowledge_cutoff: str | None) -> dict:
    selector = {
        "domain": "observed_event",
        "source": "https://league.example.org/events",
        "stream": "match:team-a",
        "scope": {"team": "A"},
        "event_type": "MatchCompleted",
        "result": "final",
        "order": "stream_sequence",
        "start_cursor": {
            "store_id": "urn:uuid:league-store",
            "generation": 1,
            "sequence": 20,
        },
        "late_policy": "exclude_events_before_reference",
        "tie_breaker": "stream_sequence",
        "on_missing": "fail",
    }
    if knowledge_cutoff is not None:
        selector["knowledge_cutoff"] = knowledge_cutoff
    return selector


def test_occurred_at_orders_event_time_and_recorded_at_limits_knowledge():
    known = _event(
        event_id="urn:uuid:known",
        sequence=11,
        occurred_at="2026-06-01T10:00:00Z",
        recorded_at="2026-06-01T10:01:00Z",
    )
    late = _event(
        event_id="urn:uuid:late",
        sequence=12,
        occurred_at="2026-06-01T10:04:00Z",
        recorded_at="2026-06-01T10:10:00Z",
    )
    events = [known, late]
    before_late_recorded = select_previous_event(_selector(knowledge_cutoff="2026-06-01T10:05:00Z"), events)
    assert before_late_recorded is not None and before_late_recorded["id"] == "urn:uuid:known"
    after_late_recorded = select_previous_event(_selector(knowledge_cutoff="2026-06-01T10:20:00Z"), events)
    assert after_late_recorded is not None and after_late_recorded["id"] == "urn:uuid:late"
    no_cutoff = select_previous_event(_selector(knowledge_cutoff=None), events)
    assert no_cutoff["occurred_at"] == "2026-06-01T10:04:00Z"
    assert no_cutoff["recorded_at"] == "2026-06-01T10:10:00Z"


def test_scheduled_plan_boundary_is_distinct_from_resolution_timestamp():
    intent = {
        "schema": "urt.temporal-intent/v1",
        "intent_id": "urn:uuid:match-deadline",
        "revision": 1,
        "source": {"kind": "user_text", "locale": "en", "text": "complete before match"},
        "ast": {
            "op": "before",
            "target": "completion",
            "anchor": {
                "domain": "accepted_plan_occurrence",
                "plan_id": "match-1",
                "revision": 1,
                "occurrence_id": "match-1",
                "planned_for": "2026-06-01T18:00:00Z",
            },
            "margin": "PT10M",
            "boundary": "exclusive",
        },
        "context": {"reference_now": "2026-06-01T09:00:00Z", "timezone": "Europe/Warsaw"},
        "ambiguities": [],
        "provenance": {"kind": "time_semantics_test"},
    }
    plans = {("match-1", 1): {"match-1": "2026-06-01T18:00:00Z"}}
    first = resolve_temporal_intent(
        intent,
        accepted_plans=plans,
        resolved_at="2026-06-01T09:00:00Z",
    )
    later = resolve_temporal_intent(
        intent,
        accepted_plans=plans,
        resolved_at="2026-06-01T09:05:00Z",
    )
    assert first["status"] == "resolved"
    assert first["resolved_at"] == "2026-06-01T09:00:00Z"
    assert first["original_reference_now"] == "2026-06-01T09:00:00Z"
    assert first["descriptor"]["at"] == "2026-06-01T17:50:00Z"
    assert later["resolved_at"] == "2026-06-01T09:05:00Z"
    assert later["descriptor"]["at"] == first["descriptor"]["at"]
    assert later["resolution_id"] != first["resolution_id"]
    assert resolve_temporal_intent(intent, accepted_plans=plans, resolved_at="2026-06-01T09:05:00Z") == later


def test_injected_reference_now_and_timezone_are_deterministic():
    def intent(timezone: str) -> dict:
        return {
            "schema": "urt.temporal-intent/v1",
            "intent_id": "urn:uuid:training-window",
            "revision": 1,
            "source": {"kind": "user_text", "locale": "en", "text": "next day 09:00 one hour"},
            "ast": {
                "op": "calendar_window",
                "day": "next_calendar_day",
                "local_time": "09:00:00",
                "duration": "PT1H",
            },
            "context": {"reference_now": "2026-03-28T23:30:00Z", "timezone": timezone},
            "ambiguities": [],
            "provenance": {"kind": "time_semantics_test"},
        }

    warsaw = resolve_temporal_intent(intent("Europe/Warsaw"), resolved_at="2026-03-28T23:30:00Z")
    utc = resolve_temporal_intent(intent("UTC"), resolved_at="2026-03-28T23:30:00Z")
    assert warsaw["status"] == "resolved" and utc["status"] == "resolved"
    assert warsaw["descriptor"]["start"] == "2026-03-30T07:00:00Z"
    assert utc["descriptor"]["start"] == "2026-03-29T09:00:00Z"
    assert warsaw["descriptor"]["start"] != utc["descriptor"]["start"]
    assert resolve_temporal_intent(intent("Europe/Warsaw"), resolved_at="2026-03-28T23:30:00Z") == warsaw
    restarted = resolve_temporal_intent(intent("Europe/Warsaw"), resolved_at="2026-04-05T12:00:00Z")
    assert restarted["descriptor"] == warsaw["descriptor"]
    assert restarted["original_reference_now"] == "2026-03-28T23:30:00Z"
    assert restarted["resolved_at"] == "2026-04-05T12:00:00Z"
