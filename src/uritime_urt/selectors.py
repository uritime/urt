"""Deterministic event and plan-anchor selectors for UR* CQRS streams."""
from __future__ import annotations

from datetime import datetime
from typing import Any, Iterable

from .errors import URTError
from .timeutil import parse_instant

ALLOWED_DOMAINS = frozenset({"observed_event", "accepted_plan_occurrence", "proposal", "forecast"})
ALLOWED_ORDERS = frozenset({"stream_sequence", "occurred_at"})
ALLOWED_LATE_POLICIES = frozenset({"exclude_events_before_reference", "include_within_watermark", "reject_late"})
ALLOWED_ON_MISSING = frozenset({"wait", "empty", "fail"})
ALLOWED_MULTI_SOURCE_TIE_BREAKERS = frozenset({
    "source_order_then_sequence_then_id",
    "source_lex_then_sequence_then_id",
})


def _require_nonempty_str(mapping: dict[str, Any], key: str, code: str) -> str:
    val = mapping.get(key)
    if not isinstance(val, str) or not val.strip():
        raise URTError(code, f"Field '{key}' must be a non-empty string")
    return val


def validate_event_selector(selector: Any) -> dict[str, Any]:
    """Validate a deterministic event selector without guessing stream order or scope."""
    if type(selector) is not dict:
        raise URTError("invalid_selector", "Selector must be a JSON object")
    domain = _require_nonempty_str(selector, "domain", "invalid_selector")
    if domain not in ALLOWED_DOMAINS:
        raise URTError("invalid_selector", f"Unsupported selector domain: {domain!r}")
    _require_nonempty_str(selector, "source", "invalid_selector")
    _require_nonempty_str(selector, "stream", "invalid_selector")
    scope = selector.get("scope")
    if type(scope) is not dict or not scope:
        raise URTError("invalid_selector", "Selector must declare a non-empty 'scope' object")
    order = _require_nonempty_str(selector, "order", "invalid_selector")
    if order not in ALLOWED_ORDERS:
        raise URTError("invalid_selector", f"Unsupported selector order: {order!r}")
    late_policy = _require_nonempty_str(selector, "late_policy", "invalid_selector")
    if late_policy not in ALLOWED_LATE_POLICIES:
        raise URTError("invalid_selector", f"Unsupported late_policy: {late_policy!r}")
    _require_nonempty_str(selector, "tie_breaker", "invalid_selector")
    on_missing = _require_nonempty_str(selector, "on_missing", "invalid_selector")
    if on_missing not in ALLOWED_ON_MISSING:
        raise URTError("invalid_selector", f"Unsupported on_missing policy: {on_missing!r}")

    cursor = selector.get("start_cursor")
    if type(cursor) is not dict:
        raise URTError("invalid_selector", "Selector requires 'start_cursor' with store_id, generation, sequence")
    _require_nonempty_str(cursor, "store_id", "invalid_selector")
    gen, seq = cursor.get("generation"), cursor.get("sequence")
    if type(gen) is not int or gen < 1:
        raise URTError("invalid_selector", "start_cursor.generation must be integer >= 1")
    if type(seq) is not int or seq < 0:
        raise URTError("invalid_selector", "start_cursor.sequence must be integer >= 0")

    if "occurred_not_before" in selector and selector["occurred_not_before"] is not None:
        parse_instant(selector["occurred_not_before"])
    if "knowledge_cutoff" in selector and selector["knowledge_cutoff"] is not None:
        parse_instant(selector["knowledge_cutoff"])
    if "wait_deadline" in selector and selector["wait_deadline"] is not None:
        parse_instant(selector["wait_deadline"])
    return dict(selector)


def validate_multi_source_selector(selector: Any) -> dict[str, Any]:
    """Validate a deterministic multi-source selector requiring total-order correlation."""
    if type(selector) is not dict:
        raise URTError("invalid_selector", "Selector must be a JSON object")
    domain = _require_nonempty_str(selector, "domain", "invalid_selector")
    if domain not in ALLOWED_DOMAINS:
        raise URTError("invalid_selector", f"Unsupported selector domain: {domain!r}")
    sources = selector.get("sources")
    if not isinstance(sources, list) or not sources:
        raise URTError("invalid_selector", "Multi-source selector requires non-empty 'sources' list")
    for idx, entry in enumerate(sources):
        if type(entry) is not dict:
            raise URTError("invalid_selector", f"sources[{idx}] must be a JSON object")
        _require_nonempty_str(entry, "source", "invalid_selector")
        _require_nonempty_str(entry, "stream", "invalid_selector")
        cursor = entry.get("start_cursor")
        if type(cursor) is not dict:
            raise URTError("invalid_selector", f"sources[{idx}] requires 'start_cursor'")
        _require_nonempty_str(cursor, "store_id", "invalid_selector")
        gen, seq = cursor.get("generation"), cursor.get("sequence")
        if type(gen) is not int or gen < 1:
            raise URTError("invalid_selector", f"sources[{idx}].start_cursor.generation must be integer >= 1")
        if type(seq) is not int or seq < 0:
            raise URTError("invalid_selector", f"sources[{idx}].start_cursor.sequence must be integer >= 0")

    scope = selector.get("scope")
    if type(scope) is not dict or not scope:
        raise URTError("invalid_selector", "Selector must declare a non-empty 'scope' object")
    order = _require_nonempty_str(selector, "order", "invalid_selector")
    tie_breaker = _require_nonempty_str(selector, "tie_breaker", "invalid_selector")
    if len(sources) > 1:
        if order == "stream_sequence":
            raise URTError(
                "invalid_selector",
                "Multi-source selector cannot compare bare local stream_sequence across sources; use order='occurred_at'",
            )
        if order != "occurred_at":
            raise URTError("invalid_selector", f"Unsupported multi-source selector order: {order!r}")
        if tie_breaker not in ALLOWED_MULTI_SOURCE_TIE_BREAKERS:
            raise URTError(
                "invalid_selector",
                f"Multi-source selector requires explicit tie_breaker in {sorted(ALLOWED_MULTI_SOURCE_TIE_BREAKERS)}",
            )
    elif order not in ALLOWED_ORDERS:
        raise URTError("invalid_selector", f"Unsupported selector order: {order!r}")

    late_policy = _require_nonempty_str(selector, "late_policy", "invalid_selector")
    if late_policy not in ALLOWED_LATE_POLICIES:
        raise URTError("invalid_selector", f"Unsupported late_policy: {late_policy!r}")
    on_missing = _require_nonempty_str(selector, "on_missing", "invalid_selector")
    if on_missing not in ALLOWED_ON_MISSING:
        raise URTError("invalid_selector", f"Unsupported on_missing policy: {on_missing!r}")

    if "occurred_not_before" in selector and selector["occurred_not_before"] is not None:
        parse_instant(selector["occurred_not_before"])
    if "knowledge_cutoff" in selector and selector["knowledge_cutoff"] is not None:
        parse_instant(selector["knowledge_cutoff"])
    if "wait_deadline" in selector and selector["wait_deadline"] is not None:
        parse_instant(selector["wait_deadline"])
    return dict(selector)


def validate_plan_anchor(anchor: Any) -> dict[str, Any]:
    """Validate an accepted-plan / proposal / forecast / event anchor reference."""
    if type(anchor) is not dict:
        raise URTError("invalid_anchor", "Anchor must be a JSON object")
    domain = _require_nonempty_str(anchor, "domain", "invalid_anchor")
    if domain not in ALLOWED_DOMAINS and domain != "unknown_future_fact":
        raise URTError("invalid_anchor", f"Unsupported anchor domain: {domain!r}")
    if domain == "accepted_plan_occurrence":
        _require_nonempty_str(anchor, "plan_id", "invalid_anchor")
        _require_nonempty_str(anchor, "occurrence_id", "invalid_anchor")
        rev = anchor.get("revision")
        if rev is not None and (type(rev) is not int or rev < 1):
            raise URTError("invalid_anchor", "Plan anchor revision must be integer >= 1")
        if "planned_for" in anchor and anchor["planned_for"] is not None:
            parse_instant(anchor["planned_for"])
    return dict(anchor)


def _event_field(event: dict[str, Any], key: str) -> Any:
    if key in event:
        return event[key]
    data = event.get("data")
    if isinstance(data, dict) and key in data:
        return data[key]
    return None


def _event_stream(event: dict[str, Any]) -> dict[str, Any]:
    data = event.get("data")
    if isinstance(data, dict) and isinstance(data.get("stream"), dict):
        return data["stream"]
    if isinstance(event.get("stream"), dict):
        return event["stream"]
    return {
        "id": event.get("stream_id") or event.get("subject"),
        "store_id": event.get("store_id"),
        "generation": event.get("generation"),
        "sequence": event.get("sequence", event.get("seq")),
    }


def _parse_event_instant(raw: Any) -> datetime | None:
    if not isinstance(raw, str) or not raw.strip():
        return None
    try:
        return parse_instant(raw)
    except URTError:
        return None


def _match_single_source_event(
    event: dict[str, Any],
    *,
    source_expected: str,
    stream_expected: str,
    cursor: dict[str, Any],
    direction: str,
    expected_type: Any,
    expected_result: Any,
    scope: dict[str, Any],
    late_policy: str,
    cutoff_dt: datetime | None,
    knowledge_cutoff_dt: datetime | None,
) -> tuple[int, str, str, datetime, dict[str, Any]] | None:
    source = event.get("source")
    if source != source_expected:
        return None
    stream = _event_stream(event)
    if stream.get("id") != stream_expected:
        return None
    if stream.get("store_id") != cursor["store_id"] or stream.get("generation") != cursor["generation"]:
        return None
    seq = stream.get("sequence")
    if type(seq) is not int:
        return None
    if direction == "next" and seq <= cursor["sequence"]:
        return None
    if direction == "previous" and seq > cursor["sequence"]:
        return None

    if expected_type is not None:
        actual_name = _event_field(event, "event_name") or event.get("event_type")
        if actual_name != expected_type:
            return None
    if expected_result is not None and _event_field(event, "result") != expected_result:
        return None
    if not all(_event_field(event, k) == v for k, v in scope.items()):
        return None

    if knowledge_cutoff_dt is not None:
        rec_dt = _parse_event_instant(_event_field(event, "recorded_at"))
        if rec_dt is None or rec_dt > knowledge_cutoff_dt:
            return None

    occ_dt = _parse_event_instant(_event_field(event, "occurred_at") or event.get("time"))
    if occ_dt is None:
        return None
    if cutoff_dt is not None and late_policy in (
        "exclude_events_before_reference",
        "reject_late",
    ) and occ_dt < cutoff_dt:
        return None

    eid = str(event.get("id") or _event_field(event, "event_id") or "")
    return (seq, str(source), eid, occ_dt, event)


def _match_candidates(
    selector: dict[str, Any], events: Iterable[dict[str, Any]], *, direction: str
) -> list[tuple[int, str, str, datetime, dict[str, Any]]]:
    sel = validate_event_selector(selector)
    cursor = sel["start_cursor"]
    cutoff_dt = parse_instant(sel["occurred_not_before"]) if sel.get("occurred_not_before") else None
    knowledge_cutoff_dt = parse_instant(sel["knowledge_cutoff"]) if sel.get("knowledge_cutoff") else None
    matched: list[tuple[int, str, str, datetime, dict[str, Any]]] = []

    for event in events:
        if not isinstance(event, dict):
            continue
        item = _match_single_source_event(
            event,
            source_expected=sel["source"],
            stream_expected=sel["stream"],
            cursor=cursor,
            direction=direction,
            expected_type=sel.get("event_type"),
            expected_result=sel.get("result"),
            scope=sel["scope"],
            late_policy=sel["late_policy"],
            cutoff_dt=cutoff_dt,
            knowledge_cutoff_dt=knowledge_cutoff_dt,
        )
        if item is not None:
            matched.append(item)
    return matched


def select_next_event(selector: dict[str, Any], events: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Deterministically select the first qualifying event after selector.start_cursor."""
    matched = _match_candidates(selector, events, direction="next")
    if not matched:
        return None
    if selector.get("order") == "occurred_at":
        matched.sort(key=lambda item: (item[3], item[0], item[1], item[2]))
    else:
        matched.sort(key=lambda item: (item[0], item[1], item[2]))
    return matched[0][4]


def select_previous_event(selector: dict[str, Any], events: Iterable[dict[str, Any]]) -> dict[str, Any] | None:
    """Deterministically select the latest qualifying event at or before selector.start_cursor."""
    matched = _match_candidates(selector, events, direction="previous")
    if not matched:
        return None
    if selector.get("order") == "occurred_at":
        matched.sort(key=lambda item: (item[3], item[0], item[1], item[2]), reverse=True)
    else:
        matched.sort(key=lambda item: (item[0], item[1], item[2]), reverse=True)
    return matched[0][4]


def select_across_sources(
    selector: dict[str, Any], events: Iterable[dict[str, Any]], *, direction: str = "next"
) -> dict[str, Any] | None:
    """Deterministically select next or previous event across multiple streams/sources without comparing bare sequences."""
    if direction not in ("next", "previous"):
        raise URTError("invalid_selector", f"Unsupported selector direction: {direction!r}")
    sel = validate_multi_source_selector(selector)
    cutoff_dt = parse_instant(sel["occurred_not_before"]) if sel.get("occurred_not_before") else None
    knowledge_cutoff_dt = parse_instant(sel["knowledge_cutoff"]) if sel.get("knowledge_cutoff") else None
    tie_breaker = sel["tie_breaker"]
    candidates: list[tuple[Any, Any, int, str, dict[str, Any]]] = []

    for event in events:
        if not isinstance(event, dict):
            continue
        for idx, entry in enumerate(sel["sources"]):
            item = _match_single_source_event(
                event,
                source_expected=entry["source"],
                stream_expected=entry["stream"],
                cursor=entry["start_cursor"],
                direction=direction,
                expected_type=sel.get("event_type"),
                expected_result=sel.get("result"),
                scope=sel["scope"],
                late_policy=sel["late_policy"],
                cutoff_dt=cutoff_dt,
                knowledge_cutoff_dt=knowledge_cutoff_dt,
            )
            if item is not None:
                seq, source_str, eid, occ_dt, matched_ev = item
                source_tie: Any = (
                    idx if tie_breaker == "source_order_then_sequence_then_id" else (source_str, entry["stream"])
                )
                candidates.append((occ_dt, source_tie, seq, eid, matched_ev))
                break

    if not candidates:
        return None
    if len(sel["sources"]) == 1 and sel["order"] == "stream_sequence":
        candidates.sort(key=lambda c: (c[2], str(c[1]), c[3]), reverse=(direction == "previous"))
    else:
        candidates.sort(key=lambda c: (c[0], c[1], c[2], c[3]), reverse=(direction == "previous"))
    return candidates[0][4]
