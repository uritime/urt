"""Deterministic TemporalIntent resolver lowering approved intents into URT v1 descriptors."""
from __future__ import annotations

import uuid
from datetime import datetime, time, timedelta
from typing import Any, Iterable, Mapping

from .errors import URTError
from .intents import intent_digest, validate_temporal_intent
from .model import normalize
from .recurrence import load_zone
from .references import to_uri
from .selectors import select_next_event, select_previous_event
from .timeutil import UTC, format_instant, parse_duration, parse_instant

_NAMESPACE = uuid.UUID("a3f03d7b-93db-5f1a-8e3c-1c7a52778d99")


def _det_resolution_id(idigest: str, resolved_at: str) -> str:
    return f"urn:uuid:{uuid.uuid5(_NAMESPACE, f'{idigest}:{resolved_at}')}"


def _resolve_plan_boundary(
    anchor: dict[str, Any], accepted_plans: Mapping[tuple[str, int], dict[str, Any]]
) -> tuple[datetime | None, dict[str, Any] | None]:
    domain = anchor.get("domain")
    if domain == "observed_event" or domain == "unknown_future_fact":
        return None, None
    if domain == "accepted_plan_occurrence":
        pid = str(anchor["plan_id"])
        rev = int(anchor.get("revision") or 1)
        occ_id = str(anchor["occurrence_id"])
        plan_entry = accepted_plans.get((pid, rev))
        if plan_entry is not None:
            raw_for = plan_entry.get(occ_id) or plan_entry.get("planned_for")
            if isinstance(raw_for, str):
                ev = {
                    "plan_id": pid,
                    "revision": rev,
                    "planned_for": raw_for,
                }
                if plan_entry.get("source"):
                    ev["source"] = plan_entry["source"]
                return parse_instant(raw_for), ev
        if isinstance(anchor.get("planned_for"), str):
            return parse_instant(anchor["planned_for"]), {
                "plan_id": pid,
                "revision": rev,
                "planned_for": anchor["planned_for"],
            }
    return None, None


def _resolve_calendar_window(
    node: dict[str, Any], ref_now: datetime, tzid: str, policy_aliases: Mapping[str, Any]
) -> tuple[str, dict[str, Any]]:
    zone = load_zone(tzid)
    local_ref = ref_now.astimezone(zone)
    day_spec = node["day"]
    if day_spec == "reference_day":
        target_date = local_ref.date()
    elif day_spec == "next_calendar_day":
        target_date = local_ref.date() + timedelta(days=1)
    else:
        target_date = datetime.fromisoformat(f"{day_spec}T00:00:00").date()

    fold = int(node.get("fold", 0))
    if "local_time" in node:
        hh, mm, ss = (int(x) for x in str(node["local_time"]).split(":"))
        naive = datetime.combine(target_date, time(hh, mm, ss))
        local_dt = naive.replace(tzinfo=zone, fold=fold)
        roundtrip = local_dt.astimezone(UTC).astimezone(zone)
        if roundtrip.replace(tzinfo=None) != naive:
            return "rejected", {"reason": "nonexistent_local_time", "missing": f"{day_spec} {node['local_time']} in {tzid}"}
        if "duration" in node and node["duration"] is not None:
            secs = parse_duration(node["duration"], allow_negative=False)
            start_dt = local_dt.astimezone(UTC)
            end_dt = start_dt + timedelta(seconds=secs)
            return "resolved", {"start": start_dt, "end": end_dt}
        return "resolved", {"at": local_dt.astimezone(UTC)}

    day_part = node.get("day_part")
    if isinstance(day_part, str):
        win = policy_aliases.get(f"day_part:{day_part}")
        if not isinstance(win, dict) or "start" not in win or "end" not in win:
            return "needs_clarification", {
                "reason": "missing_day_part_policy",
                "missing": f"day_part:{day_part}",
            }
        start_local = datetime.combine(target_date, time.fromisoformat(win["start"])).replace(tzinfo=zone, fold=fold)
        end_local = datetime.combine(target_date, time.fromisoformat(win["end"])).replace(tzinfo=zone, fold=fold)
        return "resolved", {"start": start_local.astimezone(UTC), "end": end_local.astimezone(UTC)}

    start_local = datetime.combine(target_date, time.fromisoformat(node["start_local"])).replace(tzinfo=zone, fold=fold)
    end_local = datetime.combine(target_date, time.fromisoformat(node["end_local"])).replace(tzinfo=zone, fold=fold)
    return "resolved", {"start": start_local.astimezone(UTC), "end": end_local.astimezone(UTC)}


def _resolve_node(
    node: dict[str, Any],
    *,
    ref_now: datetime,
    tzid: str,
    events: tuple[dict[str, Any], ...],
    accepted_plans: Mapping[tuple[str, int], dict[str, Any]],
    policy_aliases: Mapping[str, Any],
    check_time: datetime,
) -> tuple[str, dict[str, Any]]:
    op = node["op"]
    if op == "instant":
        return "resolved", {"at": parse_instant(node["at"]), "evidence": []}
    if op == "policy_alias":
        alias = node["alias"]
        dur = policy_aliases.get(alias)
        if not isinstance(dur, str):
            return "needs_clarification", {"reason": "unpinned_policy_alias", "missing": alias}
        secs = parse_duration(dur, allow_negative=False)
        return "resolved", {"at": ref_now + timedelta(seconds=secs), "evidence": []}
    if op == "calendar_window":
        status, info = _resolve_calendar_window(node, ref_now, tzid, policy_aliases)
        return status, {**info, "evidence": []}
    if op in ("next", "previous"):
        sel = node["selector"]
        match = select_next_event(sel, events) if op == "next" else select_previous_event(sel, events)
        if match is None:
            if op == "next" and sel["on_missing"] == "wait":
                dl = sel.get("wait_deadline")
                if dl and check_time >= parse_instant(dl):
                    return "rejected", {"reason": "wait_deadline_exceeded", "missing": sel["event_type"]}
                return "waiting", {"reason": "waiting_for_anchor", "missing": sel.get("event_type", sel["stream"])}
            return "rejected", {"reason": "anchor_not_found", "missing": sel["stream"]}
        stream = match.get("stream") if isinstance(match.get("stream"), dict) else match.get("data", {}).get("stream", {})
        raw_occ = match.get("occurred_at") or match.get("data", {}).get("occurred_at") or match.get("time")
        ev = {
            "source": match.get("source"),
            "id": match.get("id"),
            "stream": stream.get("id") or sel["stream"],
            "generation": stream.get("generation"),
            "sequence": stream.get("sequence"),
            "occurred_at": raw_occ,
        }
        return "resolved", {"at": parse_instant(raw_occ), "evidence": [ev], "resolved_stream": stream}
    if op == "after":
        anchor = node["anchor"]
        secs = parse_duration(node.get("offset", "PT0S"), allow_negative=False)
        if "op" in anchor:
            status, sub = _resolve_node(
                anchor,
                ref_now=ref_now,
                tzid=tzid,
                events=events,
                accepted_plans=accepted_plans,
                policy_aliases=policy_aliases,
                check_time=check_time,
            )
            if status != "resolved":
                return status, sub
            at = sub["at"] + timedelta(seconds=secs)
            return "resolved", {"not_before": at, "at": at, "evidence": sub.get("evidence", [])}
        at = parse_instant(anchor["at"]) + timedelta(seconds=secs)
        return "resolved", {"not_before": at, "at": at, "evidence": []}
    if op == "before":
        margin = parse_duration(node.get("margin", "PT0S"), allow_negative=False)
        inclusive = node.get("boundary", "exclusive") == "inclusive"
        target_kind = node.get("target", "completion")
        anchor = node["anchor"]
        if anchor.get("domain") in ("observed_event", "unknown_future_fact") or (
            isinstance(anchor.get("op"), str) and anchor["op"] in ("next", "previous")
        ):
            return "rejected", {
                "reason": "unbounded_future_fact_before",
                "missing": "known planned boundary or explicitly accepted forecast",
            }
        if "at" in anchor:
            deadline = parse_instant(anchor["at"]) - timedelta(seconds=margin)
            return "resolved", {
                "deadline": deadline,
                "target": target_kind,
                "inclusive": inclusive,
                "evidence": [],
            }
        deadline_pt, ev = _resolve_plan_boundary(anchor, accepted_plans)
        if deadline_pt is None:
            return "rejected", {
                "reason": "unbounded_future_fact_before",
                "missing": "accepted_plan_occurrence",
            }
        return "resolved", {
            "deadline": deadline_pt - timedelta(seconds=margin),
            "target": target_kind,
            "inclusive": inclusive,
            "evidence": [ev] if ev else [],
        }
    if op == "all":
        not_before: datetime | None = None
        deadline: datetime | None = None
        target_kind = "completion"
        inclusive = False
        evidence: list[dict[str, Any]] = []
        for child in node["operands"]:
            status, sub = _resolve_node(
                child,
                ref_now=ref_now,
                tzid=tzid,
                events=events,
                accepted_plans=accepted_plans,
                policy_aliases=policy_aliases,
                check_time=check_time,
            )
            if status != "resolved":
                return status, sub
            evidence.extend(sub.get("evidence", []))
            if "not_before" in sub:
                cand = sub["not_before"]
                not_before = cand if not_before is None else max(not_before, cand)
            if "deadline" in sub:
                cand_d = sub["deadline"]
                if deadline is None or cand_d < deadline:
                    deadline = cand_d
                    target_kind = sub.get("target", target_kind)
                    inclusive = bool(sub.get("inclusive", False))
        if not_before is not None and deadline is not None:
            if not_before >= deadline:
                return "rejected", {"reason": "empty_eligibility_window", "missing": "start < end"}
            return "resolved", {
                "start": not_before,
                "end": deadline,
                "target": target_kind,
                "inclusive": inclusive,
                "evidence": evidence,
            }
        if not_before is not None:
            return "resolved", {"at": not_before, "evidence": evidence}
        if deadline is not None:
            return "resolved", {"at": deadline, "evidence": evidence}
    return "rejected", {"reason": f"unsupported_resolution_op:{op}", "missing": op}


def resolve_temporal_intent(
    intent: dict[str, Any],
    *,
    observed_events: Iterable[dict[str, Any]] = (),
    accepted_plans: Mapping[tuple[str, int], dict[str, Any]] | None = None,
    policy_aliases: Mapping[str, Any] | None = None,
    resolved_at: str | None = None,
    resolver_version: str = "uritime-urt-0.2.0",
) -> dict[str, Any]:
    """Deterministically resolve a validated TemporalIntent into a TemporalResolution + URT v1 descriptor."""
    validated = validate_temporal_intent(intent)
    idigest = intent_digest(validated)
    ctx = validated["context"]
    ref_now = parse_instant(ctx["reference_now"])
    orig_ref = format_instant(ref_now)
    check_str = format_instant(parse_instant(resolved_at)) if resolved_at else orig_ref
    check_dt = parse_instant(check_str)
    aliases = dict(policy_aliases or {})
    plans = dict(accepted_plans or {})
    events_tuple = tuple(observed_events)

    base = {
        "schema": "urt.resolution/v1",
        "resolution_id": _det_resolution_id(idigest, check_str),
        "intent_ref": validated["intent_id"],
        "intent_revision": validated["revision"],
        "intent_digest": idigest,
        "resolved_at": check_str,
        "original_reference_now": orig_ref,
        "policy_ref": ctx.get("policy_ref", ""),
        "resolver_version": resolver_version,
    }
    if validated["ambiguities"]:
        return {
            **base,
            "status": "needs_clarification",
            "reason": "unresolved_ambiguities",
            "missing": "; ".join(str(x) for x in validated["ambiguities"]),
            "resolved_urt": None,
            "dispatch_allowed": False,
        }

    try:
        status, info = _resolve_node(
            validated["ast"],
            ref_now=ref_now,
            tzid=ctx["timezone"],
            events=events_tuple,
            accepted_plans=plans,
            policy_aliases=aliases,
            check_time=check_dt,
        )
    except URTError as exc:
        return {
            **base,
            "status": "rejected",
            "reason": exc.code,
            "missing": str(exc),
            "resolved_urt": None,
            "dispatch_allowed": False,
        }

    if status != "resolved":
        return {
            **base,
            "status": status,
            "reason": info.get("reason", status),
            "missing": info.get("missing", ""),
            "resolved_urt": None,
            "dispatch_allowed": False,
        }

    if "start" in info and "end" in info:
        descriptor = normalize({"urt": "1", "kind": "interval", "start": format_instant(info["start"]), "end": format_instant(info["end"])})
        dl_key = "completion_deadline" if info.get("target", "completion") == "completion" else "start_not_after"
        eligibility = {
            "not_before": descriptor["start"],
            "deadline_guarantee": "constraint_checked_by_runtime; not a prediction of completion",
            dl_key: descriptor["end"],
            f"{dl_key}_inclusive": bool(info.get("inclusive", False)),
        }
    else:
        descriptor = normalize({"urt": "1", "kind": "instant", "at": format_instant(info["at"])})
        eligibility = {"not_before": descriptor["at"]}

    return {
        **base,
        "status": "resolved",
        "evidence": info.get("evidence", []),
        "context_streams": list(ctx.get("streams", [])),
        "descriptor": descriptor,
        "resolved_urt": to_uri(descriptor, inline=True),
        "eligibility": eligibility,
        "dispatch_allowed": True,
    }
