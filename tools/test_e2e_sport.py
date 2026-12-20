"""INT-006 synthetic sport match/training E2E scenario over public URT APIs."""
from __future__ import annotations

import copy

from uritime_urt import (
    expand,
    make_schedule,
    resolve_temporal_intent,
    revise_plan_anchor_resolution,
    select_previous_event,
)
from uritime_urt.timeutil import parse_instant


def _match_intent() -> dict:
    return {
        "schema": "urt.temporal-intent/v1",
        "intent_id": "urn:uuid:match-plan-1",
        "revision": 1,
        "source": {"kind": "user_text", "locale": "en", "text": "Finish before match completion"},
        "ast": {
            "op": "before",
            "target": "completion",
            "anchor": {
                "domain": "accepted_plan_occurrence",
                "plan_id": "match-1",
                "revision": 1,
                "occurrence_id": "match-1",
                "planned_for": "2026-05-02T18:00:00Z",
            },
            "margin": "PT15M",
            "boundary": "exclusive",
        },
        "context": {"reference_now": "2026-05-01T12:00:00Z", "timezone": "Europe/Warsaw"},
        "ambiguities": [],
        "provenance": {"kind": "synthetic_sport_e2e"},
    }


def _match_event(*, event_id: str, sequence: int, occurred_at: str, recorded_at: str) -> dict:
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


def test_training_schedule_expands_across_dst_transition():
    schedule = make_schedule(
        "2026-03-27T18:00:00",
        "Europe/Warsaw",
        "FREQ=DAILY;COUNT=5",
    )
    after = parse_instant("2026-03-27T00:00:00Z")
    before = parse_instant("2026-04-02T00:00:00Z")
    rows = expand(schedule, after=after, before=before)
    assert [row.due.isoformat() for row in rows] == [
        "2026-03-27T17:00:00+00:00",
        "2026-03-28T17:00:00+00:00",
        "2026-03-29T16:00:00+00:00",
        "2026-03-30T16:00:00+00:00",
        "2026-03-31T16:00:00+00:00",
    ]
    assert [row.nominal for row in rows] == [f"2026-03-{day:02d}T18:00:00" for day in range(27, 32)]
    assert [row.ordinal for row in rows] == [0, 1, 2, 3, 4]
    assert rows == expand(schedule, after=after, before=before)


def test_match_reschedule_revision_changes_deadline_without_mutating_prior_resolution():
    intent = _match_intent()
    original_intent = copy.deepcopy(intent)
    revision_one = {("match-1", 1): {"match-1": "2026-05-02T18:00:00Z"}}
    first = resolve_temporal_intent(
        intent,
        accepted_plans=revision_one,
        resolved_at="2026-05-01T12:00:00Z",
    )
    assert first["status"] == "resolved"
    assert first["descriptor"]["at"] == "2026-05-02T17:45:00Z"
    assert first["eligibility"]["completion_deadline"] == "2026-05-02T17:45:00Z"

    revision_two = {("match-1", 1): {"match-1": "2026-05-03T18:00:00Z"}}
    second = revise_plan_anchor_resolution(
        intent,
        updated_anchor_plan=revision_two,
        new_revision=2,
        resolved_at="2026-05-01T12:30:00Z",
    )
    assert second["status"] == "resolved"
    assert second["intent_revision"] == 2
    assert second["descriptor"]["at"] == "2026-05-03T17:45:00Z"
    assert second["eligibility"]["completion_deadline"] == "2026-05-03T17:45:00Z"
    assert second["resolution_id"] != first["resolution_id"]
    assert intent == original_intent
    repeated = revise_plan_anchor_resolution(
        intent,
        updated_anchor_plan=revision_two,
        new_revision=2,
        resolved_at="2026-05-01T12:30:00Z",
    )
    assert repeated == second


def test_late_match_result_is_hidden_before_knowledge_cutoff_and_visible_after():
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
        "knowledge_cutoff": "2026-05-02T19:00:00Z",
        "late_policy": "exclude_events_before_reference",
        "tie_breaker": "stream_sequence",
        "on_missing": "fail",
    }
    known = _match_event(
        event_id="urn:uuid:match-known",
        sequence=11,
        occurred_at="2026-05-02T18:55:00Z",
        recorded_at="2026-05-02T18:56:00Z",
    )
    late = _match_event(
        event_id="urn:uuid:match-late",
        sequence=12,
        occurred_at="2026-05-02T18:58:00Z",
        recorded_at="2026-05-02T19:05:00Z",
    )
    events = [known, late]
    before_cutoff = select_previous_event(selector, events)
    assert before_cutoff is not None and before_cutoff["id"] == "urn:uuid:match-known"

    after_cutoff = select_previous_event({key: value for key, value in selector.items() if key != "knowledge_cutoff"}, events)
    assert after_cutoff is not None and after_cutoff["id"] == "urn:uuid:match-late"
    assert select_previous_event(selector, events) == before_cutoff
