"""Typed TemporalIntent and bounded TemporalMonitor validation over URT v1."""
from __future__ import annotations

from typing import Any

from .canonical import digest as jcs_digest
from .errors import URTError
from .recurrence import load_zone
from .selectors import validate_event_selector, validate_multi_source_selector, validate_plan_anchor
from .timeutil import parse_duration, parse_instant

MAX_AST_DEPTH = 8
ALLOWED_OPS = frozenset({
    "all",
    "instant",
    "calendar_window",
    "range",
    "next",
    "previous",
    "after",
    "before",
    "while",
    "until",
    "policy_alias",
})
_FORBIDDEN_CODE_KEYS = frozenset({"code", "python", "sql", "shell", "command", "eval", "exec"})
_MONITOR_MODES = frozenset({"edge", "level", "latch"})
_MONITOR_STATES = frozenset({"proposal_only", "active", "paused", "cancelled", "completed", "expired"})
_UNKNOWN_POLICIES = frozenset({"suspend_new_dispatch", "fail", "retry_observe"})


def _check_no_code(node: dict[str, Any]) -> None:
    bad = _FORBIDDEN_CODE_KEYS.intersection(node)
    if bad:
        raise URTError("invalid_intent_ast", f"AST node cannot contain executable code keys: {sorted(bad)}")


def validate_ast(node: Any, depth: int = 0) -> None:
    """Validate bounded typed TemporalIntent AST without executing or mutating state."""
    if depth > MAX_AST_DEPTH:
        raise URTError("intent_ast_depth", f"AST depth exceeds maximum {MAX_AST_DEPTH}")
    if type(node) is not dict:
        raise URTError("invalid_intent_ast", "AST node must be a JSON object")
    _check_no_code(node)
    op = node.get("op")
    if not isinstance(op, str) or op not in ALLOWED_OPS:
        raise URTError("invalid_intent_ast", f"Unsupported or unknown AST operator: {op!r}")

    if op == "all":
        operands = node.get("operands")
        if not isinstance(operands, list) or not operands:
            raise URTError("invalid_intent_ast", "'all' requires a non-empty operands list")
        for child in operands:
            validate_ast(child, depth + 1)
    elif op in ("next", "previous"):
        selector = node.get("selector")
        if type(selector) is dict and "sources" in selector:
            validate_multi_source_selector(selector)
        else:
            validate_event_selector(selector)
        if "selector_id" in node and node["selector_id"] is not None:
            if not isinstance(node["selector_id"], str) or not node["selector_id"].strip():
                raise URTError("invalid_intent_ast", "selector_id must be a non-empty string")
    elif op == "after":
        anchor = node.get("anchor")
        if type(anchor) is dict and "op" in anchor:
            validate_ast(anchor, depth + 1)
        elif type(anchor) is dict and "domain" in anchor:
            validate_plan_anchor(anchor)
        elif type(anchor) is dict and "at" in anchor:
            parse_instant(anchor["at"])
        else:
            raise URTError("invalid_intent_ast", "'after' requires a valid anchor or sub-expression")
        if "offset" in node and node["offset"] is not None:
            parse_duration(node["offset"], allow_negative=False)
    elif op == "before":
        anchor = node.get("anchor")
        if type(anchor) is dict and "op" in anchor:
            validate_ast(anchor, depth + 1)
        elif type(anchor) is dict and "domain" in anchor:
            validate_plan_anchor(anchor)
        elif type(anchor) is dict and "at" in anchor:
            parse_instant(anchor["at"])
        else:
            raise URTError("invalid_intent_ast", "'before' requires a valid anchor")
        if "target" in node and node["target"] not in ("start", "completion"):
            raise URTError("invalid_intent_ast", "before.target must be 'start' or 'completion'")
        if "margin" in node and node["margin"] is not None:
            parse_duration(node["margin"], allow_negative=False)
        if "boundary" in node and node["boundary"] not in ("exclusive", "inclusive"):
            raise URTError("invalid_intent_ast", "before.boundary must be 'exclusive' or 'inclusive'")
        if "on_unknown_deadline" in node and node["on_unknown_deadline"] is not None:
            if node["on_unknown_deadline"] not in ("rejected", "waiting", "needs_clarification"):
                raise URTError(
                    "invalid_intent_ast",
                    "before.on_unknown_deadline must be 'rejected', 'waiting', or 'needs_clarification'",
                )
        if "allow_accepted_forecast" in node and node["allow_accepted_forecast"] is not None:
            if type(node["allow_accepted_forecast"]) is not bool:
                raise URTError("invalid_intent_ast", "before.allow_accepted_forecast must be a boolean")
    elif op == "instant":
        parse_instant(node.get("at"))
    elif op == "calendar_window":
        day = node.get("day")
        if not isinstance(day, str) or not day.strip():
            raise URTError("invalid_intent_ast", "calendar_window requires 'day'")
        if "local_time" not in node and "day_part" not in node and "start_local" not in node:
            raise URTError("invalid_intent_ast", "calendar_window requires local_time, day_part, or start_local")
        if "duration" in node and node["duration"] is not None:
            parse_duration(node["duration"], allow_negative=False)
    elif op == "range":
        for bound in ("start", "end"):
            val = node.get(bound)
            if type(val) is dict and "op" in val:
                validate_ast(val, depth + 1)
            elif isinstance(val, str):
                parse_instant(val)
            else:
                raise URTError("invalid_intent_ast", f"range.{bound} must be an AST node or instant")
    elif op == "policy_alias":
        alias = node.get("alias")
        if not isinstance(alias, str) or not alias.strip():
            raise URTError("invalid_intent_ast", "policy_alias requires a non-empty 'alias'")
    elif op in ("while", "until"):
        max_dur = node.get("maximum_duration") or node.get("timeout")
        if not isinstance(max_dur, str):
            raise URTError("invalid_intent_ast", f"'{op}' requires bounded maximum_duration or timeout")
        if parse_duration(max_dur, allow_negative=False) <= 0:
            raise URTError("invalid_intent_ast", f"'{op}' maximum_duration must be > 0")


def validate_temporal_intent(intent: Any) -> dict[str, Any]:
    """Validate urt.temporal-intent/v1 without calling LLMs, I/O, or clocks."""
    if type(intent) is not dict or intent.get("schema") != "urt.temporal-intent/v1":
        raise URTError("invalid_temporal_intent", "Expected schema 'urt.temporal-intent/v1'")
    for key in ("intent_id", "source", "ast", "context", "ambiguities", "provenance"):
        if key not in intent:
            raise URTError("invalid_temporal_intent", f"Missing required field '{key}'")
    rev = intent.get("revision")
    if type(rev) is not int or rev < 1:
        raise URTError("invalid_temporal_intent", "revision must be integer >= 1")
    source = intent["source"]
    if type(source) is not dict or not isinstance(source.get("text"), str) or not source["text"].strip():
        raise URTError("invalid_temporal_intent", "source.text must be a non-empty string")
    if not isinstance(source.get("locale"), str) or not source["locale"].strip():
        raise URTError("invalid_temporal_intent", "source.locale is required")

    ctx = intent["context"]
    if type(ctx) is not dict:
        raise URTError("invalid_temporal_intent", "context must be a JSON object")
    if "reference_now" not in ctx:
        raise URTError("invalid_temporal_intent", "context.reference_now must be explicitly captured")
    parse_instant(ctx["reference_now"])
    tz = ctx.get("timezone")
    if not isinstance(tz, str) or not tz.strip():
        raise URTError("invalid_temporal_intent", "context.timezone must be explicitly pinned (never inferred from locale)")
    load_zone(tz)

    if not isinstance(intent["ambiguities"], list):
        raise URTError("invalid_temporal_intent", "ambiguities must be a list")
    if type(intent["provenance"]) is not dict:
        raise URTError("invalid_temporal_intent", "provenance must be an object")
    validate_ast(intent["ast"])
    return dict(intent)


def intent_digest(intent: dict[str, Any]) -> str:
    """Compute canonical JCS SHA-256 identity outside the closed urt:v1: descriptor URI namespace."""
    validate_temporal_intent(intent)
    return "sha256:" + jcs_digest(intent)


def validate_temporal_monitor(monitor: Any) -> dict[str, Any]:
    """Validate bounded urt.temporal-monitor/v1 process contract."""
    if type(monitor) is not dict or monitor.get("schema") != "urt.temporal-monitor/v1":
        raise URTError("invalid_temporal_monitor", "Expected schema 'urt.temporal-monitor/v1'")
    for key in ("monitor_id", "plan_id", "plan_revision", "state", "trigger", "guard", "restart_policy", "cancellation_policy", "policy_ref"):
        if key not in monitor:
            raise URTError("invalid_temporal_monitor", f"Missing required monitor field '{key}'")
    if monitor["state"] not in _MONITOR_STATES:
        raise URTError("invalid_temporal_monitor", f"Invalid monitor state: {monitor['state']!r}")
    if type(monitor["plan_revision"]) is not int or monitor["plan_revision"] < 1:
        raise URTError("invalid_temporal_monitor", "plan_revision must be integer >= 1")

    trigger = monitor["trigger"]
    if type(trigger) is not dict or trigger.get("mode") not in _MONITOR_MODES:
        raise URTError("invalid_temporal_monitor", "trigger.mode must be edge, level, or latch")
    if type(trigger.get("predicate")) is not dict:
        raise URTError("invalid_temporal_monitor", "trigger.predicate must be an object")
    if parse_duration(trigger.get("observation_max_age"), allow_negative=False) <= 0:
        raise URTError("invalid_temporal_monitor", "observation_max_age must be > 0")
    if parse_duration(trigger.get("poll_interval"), allow_negative=False) <= 0:
        raise URTError("invalid_temporal_monitor", "poll_interval must be > 0")
    if trigger.get("unknown_policy") not in _UNKNOWN_POLICIES:
        raise URTError("invalid_temporal_monitor", "Unsupported trigger.unknown_policy")

    guard = monitor["guard"]
    if type(guard) is not dict:
        raise URTError("invalid_temporal_monitor", "guard must be an object")
    if parse_duration(guard.get("maximum_duration"), allow_negative=False) <= 0:
        raise URTError("invalid_temporal_monitor", "guard.maximum_duration must be > 0")
    if type(guard.get("maximum_dispatches")) is not int or guard["maximum_dispatches"] < 1:
        raise URTError("invalid_temporal_monitor", "guard.maximum_dispatches must be integer >= 1")
    if type(guard.get("maximum_inflight")) is not int or guard["maximum_inflight"] < 1:
        raise URTError("invalid_temporal_monitor", "guard.maximum_inflight must be integer >= 1")

    validated = dict(monitor)
    validated["dispatch_allowed"] = monitor["state"] == "active"
    return validated
