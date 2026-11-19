"""Restricted closed ICS subset support matrix, bounded parser, import/export, and reference checks.

This module intentionally covers a small, auditable subset of RFC 5545 mapped onto
URT v1 closed descriptors (`instant`, `interval`, `schedule`). It never claims full
RFC 5545 compliance, performs strictly data-only transformations (no ledger, goals,
tasks, workers, or schedule execution), and rejects network references such as
VTIMEZONE, TZURL, ALTREP, and ATTACH.
"""

from __future__ import annotations

import calendar
import hashlib
import re
from dataclasses import dataclass
from datetime import date, datetime, timedelta, timezone
from typing import Any

from .canonical import digest, reference_uri
from .errors import URTError
from .model import normalize
from .occurrences import Occurrence, _occurrence, expand
from .recurrence import _resolve_local, _validate_tzid, expand_schedule, load_zone, normalize_schedule, zone_metadata
from .timeutil import ensure_utc, format_instant, parse_duration, parse_instant, parse_local

_UTC = timezone.utc
_WEEKDAYS = ("MO", "TU", "WE", "TH", "FR", "SA", "SU")

_SUPPORT_MATRIX_SCHEMA = "urt.ics-support-matrix/v1"
_PARSED_ICS_SCHEMA = "urt.ics-parsed/v1"
_IMPORT_REPORT_SCHEMA = "urt.ics-import-report/v1"
_VERIFY_REPORT_SCHEMA = "urt.ics-verification-report/v1"

_ICS_UTC_RE = re.compile(r"([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})([0-9]{2})Z\Z")
_ICS_LOCAL_RE = re.compile(r"([0-9]{4})([0-9]{2})([0-9]{2})T([0-9]{2})([0-9]{2})([0-9]{2})\Z")
_ICS_DATE_RE = re.compile(r"[0-9]{8}\Z")
_PROP_NAME_RE = re.compile(r"[A-Z0-9-]+\Z")
_PARAM_NAME_RE = re.compile(r"[A-Z0-9-]+\Z")
_SAFE_META_TEXT_RE = re.compile(r"[^\x00-\x08\x0b\x0c\x0e-\x1f\x7f]*\Z")
_URI_SCHEME_RE = re.compile(r"\b(?:https?|ftp|cid|data|file|webcal)://", re.IGNORECASE)

DEFAULT_ICS_LIMITS: dict[str, int] = {
    "max_bytes": 262_144,
    "max_unfolded_lines": 4_096,
    "max_components": 256,
    "max_properties_per_component": 256,
    "max_line_octets": 8_192,
    "max_exdates": 1_024,
    "max_overrides": 128,
    "max_scan": 100_000,
}

_MAX_HARD_LIMITS: dict[str, int] = {
    "max_bytes": 1_048_576,
    "max_unfolded_lines": 16_384,
    "max_components": 1_024,
    "max_properties_per_component": 512,
    "max_line_octets": 16_384,
    "max_exdates": 1_024,
    "max_overrides": 512,
    "max_scan": 1_000_000,
}

_SUPPORTED_CALENDAR_PROPS = frozenset({"VERSION", "PRODID", "CALSCALE"})
_SUPPORTED_EVENT_TIMING_PROPS = frozenset({"DTSTART", "DTEND", "DURATION", "RRULE", "EXDATE", "RECURRENCE-ID"})
_SUPPORTED_EVENT_METADATA_PROPS = frozenset({"UID", "SUMMARY", "DESCRIPTION", "STATUS", "DTSTAMP", "SEQUENCE", "CREATED", "LAST-MODIFIED"})
_NETWORK_PROPS = frozenset({"TZURL", "ATTACH"})
_UNSUPPORTED_TIME_PROPS = frozenset({"RDATE", "EXRULE", "TRIGGER", "REPEAT", "TZOFFSETFROM", "TZOFFSETTO", "TZNAME"})
_UNSUPPORTED_COMPONENTS = frozenset({"VTIMEZONE", "VTODO", "VJOURNAL", "VFREEBUSY", "VALARM", "STANDARD", "DAYLIGHT"})


@dataclass(frozen=True)
class ICSLimits:
    max_bytes: int = DEFAULT_ICS_LIMITS["max_bytes"]
    max_unfolded_lines: int = DEFAULT_ICS_LIMITS["max_unfolded_lines"]
    max_components: int = DEFAULT_ICS_LIMITS["max_components"]
    max_properties_per_component: int = DEFAULT_ICS_LIMITS["max_properties_per_component"]
    max_line_octets: int = DEFAULT_ICS_LIMITS["max_line_octets"]
    max_exdates: int = DEFAULT_ICS_LIMITS["max_exdates"]
    max_overrides: int = DEFAULT_ICS_LIMITS["max_overrides"]
    max_scan: int = DEFAULT_ICS_LIMITS["max_scan"]

    def validate(self) -> "ICSLimits":
        for key, upper in _MAX_HARD_LIMITS.items():
            val = getattr(self, key)
            if type(val) is not int or val < 1 or val > upper:
                raise URTError("invalid_ics_limits", f"{key} must be an integer in 1..{upper}")
        return self

    def as_dict(self) -> dict[str, int]:
        return {key: getattr(self, key) for key in DEFAULT_ICS_LIMITS}


def _resolve_limits(limits: ICSLimits | dict[str, int] | None) -> ICSLimits:
    if limits is None:
        return ICSLimits().validate()
    if isinstance(limits, ICSLimits):
        return limits.validate()
    if isinstance(limits, dict):
        unknown = set(limits) - set(DEFAULT_ICS_LIMITS)
        if unknown:
            raise URTError("invalid_ics_limits", f"Unknown ICS limit keys: {', '.join(sorted(unknown))}")
        merged = {**DEFAULT_ICS_LIMITS, **limits}
        return ICSLimits(**merged).validate()
    raise URTError("invalid_ics_limits", "limits must be ICSLimits, dict, or None")


def ics_support_matrix() -> dict[str, Any]:
    """Return the closed ICS subset specification, boundary limits, and exact error taxonomy."""
    return {
        "schema": _SUPPORT_MATRIX_SCHEMA,
        "profile": "urt-closed-ics-v1",
        "rfc5545_claim": False,
        "data_only": True,
        "network_fetches": False,
        "statement": (
            "Closed ICS subset mapped to URT v1 (`instant`, `interval`, `schedule`). "
            "No claim of full RFC 5545 compatibility; no VTIMEZONE, TZURL, ATTACH, or network resolution; "
            "import and export perform no scheduling execution and create no ledger, goals, tasks, or workers."
        ),
        "limits": dict(DEFAULT_ICS_LIMITS),
        "components": {
            "accepted": [
                {"name": "VCALENDAR", "cardinality": "exactly_one_root", "notes": "Requires VERSION:2.0; optional PRODID and CALSCALE:GREGORIAN."},
                {
                    "name": "VEVENT",
                    "cardinality": "one_base_plus_bounded_recurrence_overrides",
                    "notes": "Single base VEVENT (`instant`, `interval`, or `schedule`) plus optional bounded override VEVENTs with matching UID and RECURRENCE-ID.",
                },
            ],
            "rejected": {
                "VTIMEZONE": "unsupported_ics_vtimezone",
                "VTODO": "unsupported_ics_component",
                "VJOURNAL": "unsupported_ics_component",
                "VFREEBUSY": "unsupported_ics_component",
                "VALARM": "unsupported_ics_component",
                "STANDARD": "unsupported_ics_component",
                "DAYLIGHT": "unsupported_ics_component",
                "multiple_base_vevents": "multiple_base_events_unsupported",
                "zero_vevents": "empty_ics_calendar",
            },
        },
        "combinations": {
            "accepted": [
                {
                    "case": "instant_utc_or_tzid",
                    "required": ["DTSTART"],
                    "optional": ["UID", "DTEND_EQ_DTSTART", "DURATION_PT0S", "SUMMARY", "DESCRIPTION", "STATUS"],
                    "urt_kind": "instant",
                },
                {
                    "case": "interval_dtend_or_duration",
                    "required": ["DTSTART", "DTEND_GT_DTSTART or DURATION_GT_PT0S"],
                    "optional": ["UID", "SUMMARY", "DESCRIPTION", "STATUS"],
                    "urt_kind": "interval",
                },
                {
                    "case": "schedule_rrule",
                    "required": ["DTSTART (TZID=IANA or ...Z mapped to UTC)", "RRULE (FREQ=DAILY|WEEKLY|MONTHLY)"],
                    "optional": ["EXDATE", "UID", "RECURRENCE-ID + STATUS:CANCELLED", "SUMMARY", "DESCRIPTION", "STATUS"],
                    "urt_kind": "schedule",
                },
            ],
            "rejected": {
                "VALUE=DATE / YYYYMMDD all-day date": "unsupported_ics_date_value",
                "Floating local datetime (no Z and no TZID)": "floating_datetime_rejected",
                "TZID parameter combined with trailing Z": "invalid_ics_datetime",
                "EXDATE without RRULE": "unsupported_ics_combination",
                "DTEND and DURATION together in same VEVENT": "conflicting_dtend_duration",
                "DTEND < DTSTART or negative DURATION": "invalid_ics_interval",
                "Non-zero DTEND/DURATION on recurring RRULE VEVENT": "unsupported_recurring_span",
                "STATUS:CANCELLED on base VEVENT": "cancelled_base_event_unsupported",
                "RRULE FREQ outside {DAILY,WEEKLY,MONTHLY}": "invalid_rrule",
                "Ordinal BYDAY / BYMONTH / BYSETPOS / BYYEARDAY / BYWEEKNO / WKST!=MO": "invalid_rrule",
                "Both COUNT and UNTIL in RRULE": "conflicting_rrule_bounds",
                "Multiple RRULE lines in one VEVENT": "duplicate_ics_property",
                "RDATE / EXRULE / TRIGGER / REPEAT": "unsupported_ics_property",
                "METHOD property (iTIP workflows)": "unsupported_ics_method",
                "CALSCALE != GREGORIAN": "unsupported_ics_calscale",
                "VERSION != 2.0 or missing VERSION": "unsupported_ics_version",
                "TZURL / ATTACH / ALTREP / remote VTIMEZONE reference": "network_reference_rejected",
                "Unknown IANA TZID missing from pinned tzdata": "timezone_unavailable",
                "DST gap on DTSTART or EXDATE": "nonexistent_local_time / invalid_exdate",
                "RECURRENCE-ID RANGE=THISANDFUTURE or RANGE!=absent": "unsupported_ics_range",
                "RECURRENCE-ID without UID or matching base occurrence": "orphan_recurrence_override",
                "RECURRENCE-ID shifted occurrence under reject_rescheduled policy": "unexpressible_recurrence_override",
                "Bytes, lines, components, EXDATE count, or scan budget exceeded": "ics_limit_exceeded",
                "Malformed folding, control chars, CRLF violation, or unclosed components": "malformed_ics",
                "Export of relative/rate descriptors or sub-second timestamps": "unsupported_ics_export",
            },
        },
        "recurrence_id_semantics": {
            "STATUS:CANCELLED": "Validates RECURRENCE-ID matches a generated base schedule occurrence and excludes that UTC instant via base `exdates`, preserving original_occurrence_id.",
            "rescheduled_default_policy": "reject_rescheduled raises URTError('unexpressible_recurrence_override', ...) instead of silently changing IDs.",
            "rescheduled_split_v1_policy": (
                "split_v1 cancels the original occurrence on the base URT v1 `schedule` (`exdates`) and emits an explicit "
                "override descriptor (`instant` or `interval`) linked via `original_occurrence_id`, `original_occurrence_at`, "
                "`shifted_due_at`, and `relation='rescheduled_override_of'`."
            ),
        },
        "metadata_preservation": {
            "lossless_timing": ["DTSTART", "TZID", "DTEND", "DURATION", "RRULE", "EXDATE", "RECURRENCE-ID"],
            "preserved_report_fields": sorted(_SUPPORTED_EVENT_METADATA_PROPS | {"VERSION", "PRODID", "CALSCALE"}),
        },
    }


def _reject_control_chars(text: str, *, allow_crlf_lf: bool = False) -> None:
    if not isinstance(text, str):
        raise URTError("malformed_ics", "ICS payload must be text or UTF-8 bytes")
    for ch in text:
        code = ord(ch)
        if allow_crlf_lf and ch in ("\r", "\n", "\t"):
            continue
        if code < 0x20 or code == 0x7F:
            raise URTError("malformed_ics", f"Control character 0x{code:02x} is forbidden in closed ICS input")


def _unfold_ics_lines(raw: str | bytes, limits: ICSLimits, *, strict_crlf: bool = False) -> tuple[list[str], str, int]:
    if isinstance(raw, bytes):
        if len(raw) > limits.max_bytes:
            raise URTError("ics_limit_exceeded", f"ICS input exceeds max_bytes ({len(raw)} > {limits.max_bytes})")
        raw_bytes = raw
        try:
            text = raw.decode("utf-8")
        except UnicodeDecodeError as exc:
            raise URTError("malformed_ics", "ICS bytes must be valid UTF-8") from exc
    elif isinstance(raw, str):
        try:
            raw_bytes = raw.encode("utf-8")
        except UnicodeEncodeError as exc:
            raise URTError("malformed_ics", "ICS text contains invalid Unicode scalar values") from exc
        if len(raw_bytes) > limits.max_bytes:
            raise URTError("ics_limit_exceeded", f"ICS input exceeds max_bytes ({len(raw_bytes)} > {limits.max_bytes})")
        text = raw
    else:
        raise URTError("malformed_ics", "ICS payload must be str or bytes")

    if not text.strip():
        raise URTError("empty_ics_calendar", "Empty ICS input")
    _reject_control_chars(text, allow_crlf_lf=True)

    # Check bare \r not followed by \n
    idx = 0
    while True:
        pos = text.find("\r", idx)
        if pos == -1:
            break
        if pos + 1 >= len(text) or text[pos + 1] != "\n":
            raise URTError("malformed_ics", "Bare CR without LF is malformed in ICS input")
        idx = pos + 2

    if strict_crlf:
        stripped = text.replace("\r\n", "")
        if "\n" in stripped:
            raise URTError("malformed_ics", "strict_crlf rejects bare LF line endings")

    physical_lines = text.replace("\r\n", "\n").split("\n")
    if physical_lines and physical_lines[-1] == "":
        physical_lines.pop()

    unfolded: list[str] = []
    for raw_line in physical_lines:
        if len(raw_line.encode("utf-8")) > limits.max_line_octets:
            raise URTError("ics_limit_exceeded", f"Physical ICS line exceeds max_line_octets ({limits.max_line_octets})")
        if raw_line.startswith((" ", "\t")):
            if not unfolded:
                raise URTError("malformed_ics", "ICS input cannot start with a folded continuation line")
            combined = unfolded[-1] + raw_line[1:]
            if len(combined.encode("utf-8")) > limits.max_line_octets:
                raise URTError("ics_limit_exceeded", f"Unfolded ICS line exceeds max_line_octets ({limits.max_line_octets})")
            unfolded[-1] = combined
        elif raw_line == "":
            raise URTError("malformed_ics", "Empty line is forbidden inside closed ICS input")
        else:
            unfolded.append(raw_line)
            if len(unfolded) > limits.max_unfolded_lines:
                raise URTError("ics_limit_exceeded", f"ICS unfolded lines exceed max_unfolded_lines ({limits.max_unfolded_lines})")

    return unfolded, hashlib.sha256(raw_bytes).hexdigest(), len(raw_bytes)


def _split_unquoted(text: str, sep: str) -> list[str]:
    parts: list[str] = []
    buf: list[str] = []
    in_quotes = False
    for ch in text:
        if ch == '"':
            in_quotes = not in_quotes
            buf.append(ch)
        elif ch == sep and not in_quotes:
            parts.append("".join(buf))
            buf.clear()
        else:
            buf.append(ch)
    if in_quotes:
        raise URTError("malformed_ics", "Unterminated quoted parameter value in ICS property")
    parts.append("".join(buf))
    return parts


def _parse_content_line(line: str) -> dict[str, Any]:
    # RFC 5545: name *(";" param) ":" value
    colon_idx = -1
    in_quotes = False
    for idx, ch in enumerate(line):
        if ch == '"':
            in_quotes = not in_quotes
        elif ch == ":" and not in_quotes:
            colon_idx = idx
            break
    if in_quotes or colon_idx <= 0:
        raise URTError("malformed_ics", f"Invalid ICS content line: {line[:80]!r}")

    header = line[:colon_idx]
    value = line[colon_idx + 1 :]
    segments = _split_unquoted(header, ";")
    name = segments[0].upper()
    if not _PROP_NAME_RE.fullmatch(name):
        raise URTError("malformed_ics", f"Invalid ICS property name: {segments[0]!r}")

    params: dict[str, str] = {}
    for seg in segments[1:]:
        if "=" not in seg:
            raise URTError("malformed_ics", f"Malformed parameter segment {seg!r} on {name}")
        p_raw, v_raw = seg.split("=", 1)
        p_name = p_raw.upper()
        if not _PARAM_NAME_RE.fullmatch(p_name) or p_name in params:
            raise URTError("malformed_ics", f"Invalid or duplicate parameter {p_raw!r} on {name}")
        if v_raw.startswith('"') and v_raw.endswith('"') and len(v_raw) >= 2:
            v_clean = v_raw[1:-1]
        else:
            v_clean = v_raw
        params[p_name] = v_clean

    if "ALTREP" in params or "TZURL" in params:
        raise URTError("network_reference_rejected", f"Network reference parameter rejected on {name}")
    if name in _NETWORK_PROPS:
        raise URTError("network_reference_rejected", f"Network/external property {name} is rejected")
    if name in {"DTSTART", "DTEND", "RECURRENCE-ID", "EXDATE"} and _URI_SCHEME_RE.search(value):
        raise URTError("network_reference_rejected", f"Network URI reference rejected on {name}")

    return {"name": name, "params": params, "value": value, "raw": line}


def parse_ics(
    raw: str | bytes,
    *,
    limits: ICSLimits | dict[str, int] | None = None,
    strict_crlf: bool = False,
) -> dict[str, Any]:
    """Parse bounded RFC 5545 text/bytes into structural components without resolving schedules."""
    resolved_limits = _resolve_limits(limits)
    lines, input_sha256, input_bytes = _unfold_ics_lines(raw, resolved_limits, strict_crlf=strict_crlf)

    stack: list[dict[str, Any]] = []
    root: dict[str, Any] | None = None
    component_count = 0

    for line in lines:
        prop = _parse_content_line(line)
        name = prop["name"]
        value = prop["value"]
        if name == "BEGIN":
            if prop["params"]:
                raise URTError("malformed_ics", "BEGIN property must not have parameters")
            comp_name = value.upper()
            if not _PROP_NAME_RE.fullmatch(comp_name):
                raise URTError("malformed_ics", f"Invalid component name {value!r}")
            if comp_name == "VTIMEZONE":
                raise URTError("unsupported_ics_vtimezone", "Inline or referenced VTIMEZONE is rejected; use IANA TZID")
            if comp_name in _UNSUPPORTED_COMPONENTS or comp_name not in {"VCALENDAR", "VEVENT"}:
                raise URTError("unsupported_ics_component", f"ICS component {comp_name} is outside closed v1 subset")
            if not stack and comp_name != "VCALENDAR":
                raise URTError("malformed_ics", f"Top-level ICS component must be VCALENDAR, got {comp_name}")
            if stack and comp_name == "VCALENDAR":
                raise URTError("malformed_ics", "Nested VCALENDAR is forbidden")
            if root is not None and not stack:
                raise URTError("malformed_ics", "Multiple root VCALENDAR blocks are forbidden")
            if stack and stack[-1]["name"] != "VCALENDAR" and comp_name == "VEVENT":
                raise URTError("malformed_ics", "VEVENT may only appear directly inside VCALENDAR")

            component_count += 1
            if component_count > resolved_limits.max_components:
                raise URTError(
                    "ics_limit_exceeded",
                    f"Component count exceeds max_components ({resolved_limits.max_components})",
                )
            node = {"name": comp_name, "properties": [], "components": []}
            if stack:
                stack[-1]["components"].append(node)
            else:
                root = node
            stack.append(node)
            continue

        if name == "END":
            if prop["params"]:
                raise URTError("malformed_ics", "END property must not have parameters")
            if not stack:
                raise URTError("malformed_ics", f"Unexpected END:{value} with no open component")
            expected = stack[-1]["name"]
            if value.upper() != expected:
                raise URTError("malformed_ics", f"Mismatched END:{value}; expected END:{expected}")
            stack.pop()
            continue

        if not stack:
            raise URTError("malformed_ics", f"Property {name} appears outside VCALENDAR")
        current = stack[-1]
        if len(current["properties"]) >= resolved_limits.max_properties_per_component:
            raise URTError(
                "ics_limit_exceeded",
                f"{current['name']} properties exceed max_properties_per_component ({resolved_limits.max_properties_per_component})",
            )
        current["properties"].append({"name": name, "params": prop["params"], "value": value})

    if stack:
        raise URTError("malformed_ics", f"Unclosed component BEGIN:{stack[-1]['name']}")
    if root is None:
        raise URTError("empty_ics_calendar", "No VCALENDAR root component found")

    return {
        "schema": _PARSED_ICS_SCHEMA,
        "input_sha256": input_sha256,
        "input_bytes": input_bytes,
        "unfolded_line_count": len(lines),
        "component_count": component_count,
        "limits": resolved_limits.as_dict(),
        "calendar": root,
    }


def _unescape_ics_text(value: str) -> str:
    out: list[str] = []
    idx = 0
    while idx < len(value):
        ch = value[idx]
        if ch == "\\" and idx + 1 < len(value):
            nxt = value[idx + 1]
            if nxt in ("n", "N"):
                out.append("\n")
                idx += 2
                continue
            if nxt in ("\\", ";", ","):
                out.append(nxt)
                idx += 2
                continue
        out.append(ch)
        idx += 1
    return "".join(out)


def _escape_ics_text(value: str) -> str:
    return (
        value.replace("\\", "\\\\")
        .replace("\r\n", "\\n")
        .replace("\n", "\\n")
        .replace(";", "\\;")
        .replace(",", "\\,")
    )


def _parse_ics_datetime_token(
    token: str,
    params: dict[str, str],
    *,
    prop_name: str,
    tzif_source: Any = None,
) -> dict[str, Any]:
    allowed_params = {"TZID", "VALUE"}
    if prop_name == "RECURRENCE-ID":
        allowed_params.add("RANGE")
    extra_params = set(params) - allowed_params
    if extra_params:
        raise URTError("unsupported_ics_parameter", f"Unsupported parameters on {prop_name}: {', '.join(sorted(extra_params))}")
    if "RANGE" in params:
        raise URTError("unsupported_ics_range", f"RANGE parameter on {prop_name} is unsupported in closed v1")
    value_param = params.get("VALUE")
    if value_param is not None:
        upper_val = value_param.upper()
        if upper_val == "DATE":
            raise URTError("unsupported_ics_date_value", f"VALUE=DATE on {prop_name} is outside closed v1 subset")
        if upper_val != "DATE-TIME":
            raise URTError("unsupported_ics_parameter", f"Unsupported VALUE={value_param!r} on {prop_name}")

    if _ICS_DATE_RE.fullmatch(token):
        raise URTError("unsupported_ics_date_value", f"All-day DATE {token!r} on {prop_name} is outside closed v1 subset")

    tzid_param = params.get("TZID")
    m_utc = _ICS_UTC_RE.fullmatch(token)
    if m_utc:
        if tzid_param is not None:
            raise URTError("invalid_ics_datetime", f"{prop_name} cannot specify both TZID and UTC Z suffix")
        y, mo, d, h, mi, s = (int(g) for g in m_utc.groups())
        try:
            dt_utc = datetime(y, mo, d, h, mi, s, tzinfo=_UTC)
        except ValueError as exc:
            raise URTError("invalid_ics_datetime", f"Invalid UTC date/time {token!r} on {prop_name}") from exc
        return {
            "mode": "utc",
            "tzid": "UTC",
            "local_iso": f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}",
            "utc": dt_utc,
            "utc_iso": format_instant(dt_utc),
        }

    m_local = _ICS_LOCAL_RE.fullmatch(token)
    if not m_local:
        raise URTError("invalid_ics_datetime", f"Invalid ICS date-time syntax {token!r} on {prop_name}")
    if tzid_param is None:
        raise URTError("floating_datetime_rejected", f"Floating local date-time {token!r} on {prop_name} without Z or TZID is rejected")

    tzid = _validate_tzid(tzid_param)
    zone = load_zone(tzid, tzif_source=tzif_source)
    meta = zone_metadata(tzid, tzif_source=tzif_source)
    y, mo, d, h, mi, s = (int(g) for g in m_local.groups())
    local_iso = f"{y:04d}-{mo:02d}-{d:02d}T{h:02d}:{mi:02d}:{s:02d}"
    naive = parse_local(local_iso)
    resolved = _resolve_local(naive, zone)
    if resolved is None:
        code = "invalid_exdate" if prop_name == "EXDATE" else "nonexistent_local_time"
        raise URTError(code, f"{prop_name} {local_iso} falls in a DST gap in {tzid}")
    return {
        "mode": "tzid",
        "tzid": tzid,
        "tzdb": meta,
        "local_iso": local_iso,
        "utc": resolved,
        "utc_iso": format_instant(resolved),
    }


def _ics_until_to_rfc3339(raw_until: str) -> str:
    if _ICS_DATE_RE.fullmatch(raw_until):
        raise URTError("unsupported_ics_date_value", "RRULE UNTIL as DATE-only is unsupported; use UTC YYYYMMDDTHHMMSSZ")
    m = _ICS_UTC_RE.fullmatch(raw_until)
    if not m:
        if _ICS_LOCAL_RE.fullmatch(raw_until):
            raise URTError("floating_datetime_rejected", "Floating RRULE UNTIL without Z is rejected")
        raise URTError("invalid_rrule", f"Malformed RRULE UNTIL {raw_until!r}")
    y, mo, d, h, mi, s = (int(g) for g in m.groups())
    try:
        dt = datetime(y, mo, d, h, mi, s, tzinfo=_UTC)
    except ValueError as exc:
        raise URTError("invalid_rrule", f"Invalid RRULE UNTIL calendar timestamp {raw_until!r}") from exc
    return format_instant(dt)


def _translate_ics_rrule(raw_rrule: str) -> str:
    if not isinstance(raw_rrule, str) or not raw_rrule or len(raw_rrule) > 1024:
        raise URTError("invalid_rrule", "RRULE must be a bounded nonempty string")
    translated_parts: list[str] = []
    seen_keys: set[str] = set()
    for part in raw_rrule.split(";"):
        if "=" not in part:
            raise URTError("invalid_rrule", f"Malformed RRULE token {part!r}")
        k, v = part.split("=", 1)
        if not k or not v or k != k.upper():
            raise URTError("invalid_rrule", f"RRULE requires uppercase keys with nonempty values: {part!r}")
        if k in seen_keys:
            raise URTError("invalid_rrule", f"Duplicate RRULE key {k}")
        seen_keys.add(k)
        if k == "UNTIL":
            _ics_until_to_rfc3339(v)
        translated_parts.append(f"{k}={v}")
    return ";".join(translated_parts)


def _find_matching_schedule_occurrence(
    schedule: dict[str, Any],
    target_utc: datetime,
    *,
    max_scan: int,
    tzif_source: Any = None,
) -> Occurrence | None:
    floor_utc = datetime.min.replace(tzinfo=_UTC)
    ceil_utc = datetime.max.replace(tzinfo=_UTC)
    after = target_utc - timedelta(seconds=1) if target_utc > floor_utc + timedelta(seconds=1) else floor_utc
    before = target_utc + timedelta(seconds=1) if target_utc < ceil_utc - timedelta(seconds=1) else ceil_utc
    ref = reference_uri(schedule)
    rows = expand_schedule(
        schedule,
        after=after,
        before=before,
        limit=10,
        max_scan=max_scan,
        tzif_source=tzif_source,
    )
    for due, nominal, ordinal in rows:
        if due == target_utc:
            return _occurrence(ref, due, nominal=nominal, ordinal=ordinal)
    return None


def _build_metadata_snapshot(props: list[dict[str, Any]]) -> tuple[dict[str, Any], list[dict[str, str]]]:
    metadata: dict[str, Any] = {}
    ignored_extra: list[dict[str, str]] = []
    for prop in props:
        name = prop["name"]
        value = prop["value"]
        if name in _SUPPORTED_EVENT_METADATA_PROPS:
            if name in {"SUMMARY", "DESCRIPTION"}:
                metadata[name.lower()] = _unescape_ics_text(value)
            else:
                metadata[name.lower()] = value
        elif name not in _SUPPORTED_EVENT_TIMING_PROPS:
            ignored_extra.append({"property": name, "reason": "unknown_or_non_scheduling_property"})
    return metadata, ignored_extra


def _validate_calendar_header(cal_props: list[dict[str, Any]]) -> dict[str, Any]:
    seen: dict[str, str] = {}
    for prop in cal_props:
        name = prop["name"]
        val = prop["value"]
        if name == "METHOD":
            raise URTError("unsupported_ics_method", f"VCALENDAR METHOD:{val} iTIP workflow is rejected")
        if name not in _SUPPORTED_CALENDAR_PROPS:
            raise URTError("unsupported_ics_property", f"Unsupported VCALENDAR property {name}")
        if name in seen:
            raise URTError("duplicate_ics_property", f"Duplicate VCALENDAR property {name}")
        seen[name] = val

    if seen.get("VERSION") != "2.0":
        raise URTError("unsupported_ics_version", f"Requires VERSION:2.0, got {seen.get('VERSION')!r}")
    if "CALSCALE" in seen and seen["CALSCALE"].upper() != "GREGORIAN":
        raise URTError("unsupported_ics_calscale", f"Unsupported CALSCALE:{seen['CALSCALE']}")
    return seen


def _extract_vevent_timing(
    vevent: dict[str, Any],
    *,
    limits: ICSLimits,
    tzif_source: Any = None,
) -> dict[str, Any]:
    props = vevent["properties"]
    singletons: dict[str, dict[str, Any]] = {}
    exdate_props: list[dict[str, Any]] = []

    for prop in props:
        name = prop["name"]
        if name in _UNSUPPORTED_TIME_PROPS or (name.startswith("X-") and name not in _SUPPORTED_EVENT_METADATA_PROPS):
            code = "unsupported_ics_rdate" if name == "RDATE" else "unsupported_ics_property"
            raise URTError(code, f"Unsupported VEVENT property {name}")
        if name not in _SUPPORTED_EVENT_TIMING_PROPS and name not in _SUPPORTED_EVENT_METADATA_PROPS:
            raise URTError("unsupported_ics_property", f"Unsupported VEVENT property {name}")
        if name == "EXDATE":
            exdate_props.append(prop)
            continue
        if name in singletons:
            raise URTError("duplicate_ics_property", f"Duplicate VEVENT property {name}")
        singletons[name] = prop

    if "DTSTART" not in singletons:
        if "RECURRENCE-ID" in singletons and singletons.get("STATUS", {}).get("value", "").upper() == "CANCELLED":
            dtstart = _parse_ics_datetime_token(
                singletons["RECURRENCE-ID"]["value"],
                singletons["RECURRENCE-ID"]["params"],
                prop_name="RECURRENCE-ID",
                tzif_source=tzif_source,
            )
        else:
            raise URTError("missing_dtstart", "VEVENT requires DTSTART")
    else:
        dtstart = _parse_ics_datetime_token(
            singletons["DTSTART"]["value"],
            singletons["DTSTART"]["params"],
            prop_name="DTSTART",
            tzif_source=tzif_source,
        )

    dtend = None
    if "DTEND" in singletons:
        dtend = _parse_ics_datetime_token(
            singletons["DTEND"]["value"],
            singletons["DTEND"]["params"],
            prop_name="DTEND",
            tzif_source=tzif_source,
        )

    duration_seconds = None
    if "DURATION" in singletons:
        if singletons["DURATION"]["params"]:
            raise URTError("unsupported_ics_parameter", "DURATION parameters are unsupported in closed v1")
        try:
            duration_seconds = parse_duration(singletons["DURATION"]["value"], allow_negative=True)
        except URTError as exc:
            raise URTError("invalid_ics_interval", f"Unsupported ICS DURATION {singletons['DURATION']['value']!r}: {exc.message}") from exc
        if duration_seconds < 0:
            raise URTError("invalid_ics_interval", "Negative DURATION is rejected")

    if dtend is not None and duration_seconds is not None:
        raise URTError("conflicting_dtend_duration", "VEVENT cannot define both DTEND and DURATION")

    recurrence_id = None
    if "RECURRENCE-ID" in singletons:
        recurrence_id = _parse_ics_datetime_token(
            singletons["RECURRENCE-ID"]["value"],
            singletons["RECURRENCE-ID"]["params"],
            prop_name="RECURRENCE-ID",
            tzif_source=tzif_source,
        )

    rrule_str = None
    if "RRULE" in singletons:
        if singletons["RRULE"]["params"]:
            raise URTError("unsupported_ics_parameter", "RRULE parameters are unsupported in closed v1")
        rrule_str = _translate_ics_rrule(singletons["RRULE"]["value"])

    exdates_utc: list[str] = []
    for ex_prop in exdate_props:
        tokens = ex_prop["value"].split(",")
        if len(exdates_utc) + len(tokens) > limits.max_exdates:
            raise URTError("ics_limit_exceeded", f"EXDATE entries exceed max_exdates ({limits.max_exdates})")
        for token in tokens:
            parsed_ex = _parse_ics_datetime_token(
                token,
                ex_prop["params"],
                prop_name="EXDATE",
                tzif_source=tzif_source,
            )
            exdates_utc.append(parsed_ex["utc_iso"])

    metadata, ignored_props = _build_metadata_snapshot(props)
    return {
        "uid": metadata.get("uid"),
        "status": metadata.get("status", "CONFIRMED").upper() if "status" in metadata else None,
        "dtstart": dtstart,
        "dtend": dtend,
        "duration_seconds": duration_seconds,
        "rrule": rrule_str,
        "exdates": exdates_utc,
        "recurrence_id": recurrence_id,
        "metadata": metadata,
        "ignored_properties": ignored_props,
    }


def _non_recurring_descriptor(event: dict[str, Any], *, tzif_source: Any = None) -> dict[str, Any]:
    start_dt = event["dtstart"]["utc"]
    start_iso = format_instant(start_dt)
    end_dt: datetime | None = None
    if event["dtend"] is not None:
        end_dt = event["dtend"]["utc"]
        if end_dt < start_dt:
            raise URTError("invalid_ics_interval", "DTEND must not precede DTSTART")
        if end_dt == start_dt:
            end_dt = None
    elif event["duration_seconds"] is not None:
        if event["duration_seconds"] > 0:
            end_dt = start_dt + timedelta(seconds=event["duration_seconds"])
    if end_dt is not None:
        return normalize({"urt": "1", "kind": "interval", "start": start_iso, "end": format_instant(end_dt)})
    return normalize({"urt": "1", "kind": "instant", "at": start_iso})


def import_ics(
    raw: str | bytes,
    *,
    recurrence_id_policy: str = "reject_rescheduled",
    limits: ICSLimits | dict[str, int] | None = None,
    strict_crlf: bool = False,
    tzif_source: Any = None,
) -> dict[str, Any]:
    """Validate and convert closed-subset ICS text into URT v1 descriptor(s) with loss/relation report.

    Data-only operation: does not modify ledgers, stores, goals, tasks, or execute schedules.
    """
    if recurrence_id_policy not in {"reject_rescheduled", "split_v1"}:
        raise URTError("invalid_recurrence_id_policy", "recurrence_id_policy must be 'reject_rescheduled' or 'split_v1'")

    resolved_limits = _resolve_limits(limits)
    parsed = parse_ics(raw, limits=resolved_limits, strict_crlf=strict_crlf)
    cal = parsed["calendar"]
    cal_header = _validate_calendar_header(cal["properties"])

    vevents = [comp for comp in cal["components"] if comp["name"] == "VEVENT"]
    if not vevents:
        raise URTError("empty_ics_calendar", "VCALENDAR contains no VEVENT")

    extracted = [_extract_vevent_timing(ev, limits=resolved_limits, tzif_source=tzif_source) for ev in vevents]
    base_events = [ev for ev in extracted if ev["recurrence_id"] is None]
    override_events = [ev for ev in extracted if ev["recurrence_id"] is not None]

    if not base_events:
        raise URTError("orphan_recurrence_override", "RECURRENCE-ID override event has no base VEVENT")
    if len(base_events) > 1:
        raise URTError("multiple_base_events_unsupported", "Closed v1 ICS subset allows at most one base VEVENT")
    if len(override_events) > resolved_limits.max_overrides:
        raise URTError("ics_limit_exceeded", f"Override count exceeds max_overrides ({resolved_limits.max_overrides})")

    base = base_events[0]
    if base["status"] == "CANCELLED":
        raise URTError("cancelled_base_event_unsupported", "Base VEVENT with STATUS:CANCELLED is rejected instead of importing as active")

    if override_events and not base["uid"]:
        raise URTError("orphan_recurrence_override", "Base VEVENT with RECURRENCE-ID overrides requires a UID")

    if base["rrule"] is None:
        if base["exdates"]:
            raise URTError("unsupported_ics_combination", "EXDATE without RRULE is rejected in closed v1")
        if override_events:
            raise URTError("orphan_recurrence_override", "RECURRENCE-ID requires a recurring base VEVENT with RRULE")
        descriptor = _non_recurring_descriptor(base, tzif_source=tzif_source)
        return {
            "schema": _IMPORT_REPORT_SCHEMA,
            "data_only": True,
            "schedule_executed": False,
            "input_sha256": parsed["input_sha256"],
            "input_bytes": parsed["input_bytes"],
            "calendar": cal_header,
            "uid": base["uid"],
            "descriptor": descriptor,
            "reference": reference_uri(descriptor),
            "recurrence_overrides": [],
            "preserved_metadata": base["metadata"],
            "loss_report": {
                "lossless_timing": True,
                "unmapped_metadata_keys": sorted(base["metadata"]),
                "rejected_or_ignored_properties": base["ignored_properties"],
            },
        }

    # Recurring base VEVENT -> URT v1 `schedule`
    if base["dtend"] is not None and base["dtend"]["utc"] != base["dtstart"]["utc"]:
        raise URTError("unsupported_recurring_span", "Recurring VEVENT with non-zero DTEND span is outside v1 schedule descriptor")
    if base["duration_seconds"] is not None and base["duration_seconds"] > 0:
        raise URTError("unsupported_recurring_span", "Recurring VEVENT with non-zero DURATION is outside v1 schedule descriptor")

    base_tzid = base["dtstart"]["tzid"]
    base_candidate: dict[str, Any] = {
        "urt": "1",
        "kind": "schedule",
        "dtstart": base["dtstart"]["local_iso"],
        "tzid": base_tzid,
        "tzdb": zone_metadata(base_tzid, tzif_source=tzif_source),
        "rrule": base["rrule"],
    }
    if base["exdates"]:
        base_candidate["exdates"] = list(base["exdates"])

    # Validate base rule BEFORE applying overrides so RECURRENCE-ID checks target real occurrences.
    base_unexcluded = normalize_schedule(
        {k: v for k, v in base_candidate.items() if k != "exdates"},
        tzif_source=tzif_source,
    )
    unexcluded_ref = reference_uri(base_unexcluded)

    exdates_acc = list(base["exdates"])
    seen_override_instants: set[str] = set()
    recorded_overrides: list[dict[str, Any]] = []

    for ov in override_events:
        if ov["rrule"] is not None or ov["exdates"]:
            raise URTError("unexpressible_recurrence_override", "Override VEVENT with RRULE or EXDATE is unsupported")
        if ov["uid"] != base["uid"]:
            raise URTError("orphan_recurrence_override", f"Override UID {ov['uid']!r} does not match base UID {base['uid']!r}")

        orig_iso = ov["recurrence_id"]["utc_iso"]
        if orig_iso in seen_override_instants:
            raise URTError("duplicate_recurrence_override", f"Duplicate RECURRENCE-ID override for {orig_iso}")
        seen_override_instants.add(orig_iso)

        matched_occ = _find_matching_schedule_occurrence(
            base_unexcluded,
            ov["recurrence_id"]["utc"],
            max_scan=resolved_limits.max_scan,
            tzif_source=tzif_source,
        )
        if matched_occ is None:
            raise URTError(
                "orphan_recurrence_override",
                f"RECURRENCE-ID {orig_iso} is not a generated occurrence of base schedule {unexcluded_ref}",
            )

        if ov["status"] == "CANCELLED":
            if ov["dtend"] is not None or ov["duration_seconds"] is not None:
                raise URTError("unexpressible_recurrence_override", "Cancelled RECURRENCE-ID override cannot redefine DTEND/DURATION")
            # Ensure DTSTART on cancelled override does not silently shift time into a weird non-matching instant if mismatched
            if ov["dtstart"]["utc_iso"] != orig_iso:
                raise URTError("unexpressible_recurrence_override", "Cancelled RECURRENCE-ID override must not silently alter due time")
            exdates_acc.append(orig_iso)
            recorded_overrides.append(
                {
                    "uid": base["uid"],
                    "status": "CANCELLED",
                    "relation": "cancelled_occurrence_of",
                    "original_occurrence_id": matched_occ.occurrence_id,
                    "original_occurrence_at": orig_iso,
                    "base_unexcluded_reference": unexcluded_ref,
                    "mapped_to": "base.exdates",
                }
            )
            continue

        if recurrence_id_policy == "reject_rescheduled":
            raise URTError(
                "unexpressible_recurrence_override",
                f"Rescheduled RECURRENCE-ID {orig_iso} -> {ov['dtstart']['utc_iso']} cannot be represented in single v1 schedule descriptor; use recurrence_id_policy='split_v1' or cancel explicitly",
            )

        ov_desc = _non_recurring_descriptor(ov, tzif_source=tzif_source)
        exdates_acc.append(orig_iso)
        recorded_overrides.append(
            {
                "uid": base["uid"],
                "status": ov["status"] or "CONFIRMED",
                "relation": "rescheduled_override_of",
                "cancelled_from_base": True,
                "original_occurrence_id": matched_occ.occurrence_id,
                "original_occurrence_at": orig_iso,
                "base_unexcluded_reference": unexcluded_ref,
                "shifted_due_at": ov["dtstart"]["utc_iso"],
                "override_descriptor": ov_desc,
                "override_reference": reference_uri(ov_desc),
            }
        )

    if exdates_acc:
        if len(exdates_acc) > resolved_limits.max_exdates:
            raise URTError("ics_limit_exceeded", f"Combined EXDATE entries exceed max_exdates ({resolved_limits.max_exdates})")
        base_candidate["exdates"] = exdates_acc

    descriptor = normalize_schedule(base_candidate, tzif_source=tzif_source)
    return {
        "schema": _IMPORT_REPORT_SCHEMA,
        "data_only": True,
        "schedule_executed": False,
        "input_sha256": parsed["input_sha256"],
        "input_bytes": parsed["input_bytes"],
        "calendar": cal_header,
        "uid": base["uid"],
        "descriptor": descriptor,
        "reference": reference_uri(descriptor),
        "recurrence_overrides": recorded_overrides,
        "preserved_metadata": base["metadata"],
        "loss_report": {
            "lossless_timing": True,
            "unmapped_metadata_keys": sorted(base["metadata"]),
            "rejected_or_ignored_properties": base["ignored_properties"],
        },
    }


def _to_ics_utc_compact(iso_text: str) -> str:
    dt = ensure_utc(parse_instant(iso_text))
    if dt.microsecond:
        raise URTError("unsupported_ics_export", f"Timestamp {iso_text!r} has sub-second microseconds outside integer-second ICS profile")
    return f"{dt.year:04d}{dt.month:02d}{dt.day:02d}T{dt.hour:02d}{dt.minute:02d}{dt.second:02d}Z"


def _to_ics_local_compact(local_iso: str) -> str:
    dt = parse_local(local_iso)
    return f"{dt.year:04d}{dt.month:02d}{dt.day:02d}T{dt.hour:02d}{dt.minute:02d}{dt.second:02d}"


def _fold_ics_line(line: str, limit: int = 75) -> list[str]:
    encoded = line.encode("utf-8")
    if len(encoded) <= limit:
        return [line]
    chunks: list[str] = []
    current = ""
    current_bytes = 0
    max_chunk = limit
    for ch in line:
        ch_len = len(ch.encode("utf-8"))
        if current_bytes + ch_len > max_chunk:
            chunks.append(current)
            current = " " + ch
            current_bytes = 1 + ch_len
            max_chunk = limit
        else:
            current += ch
            current_bytes += ch_len
    if current:
        chunks.append(current)
    return chunks


def _validate_ics_uid_or_text(value: str, *, field: str) -> str:
    if not isinstance(value, str) or not value or len(value) > 512 or not _SAFE_META_TEXT_RE.fullmatch(value):
        raise URTError("invalid_ics_property", f"{field} must be bounded safe text without control chars")
    return value


def export_ics(
    document: dict[str, Any],
    *,
    uid: str | None = None,
    prodid: str = "-//uritime//urt-0.2//EN",
    summary: str | None = None,
    tzif_source: Any = None,
) -> str:
    """Export a supported URT v1 descriptor (`instant`, `interval`, `schedule`) into restricted RFC 5545 ICS."""
    if not isinstance(document, dict):
        raise URTError("unsupported_ics_export", "URT descriptor object required for ICS export")
    kind = document.get("kind")
    if kind not in {"instant", "interval", "schedule"}:
        raise URTError("unsupported_ics_export", f"Descriptor kind={kind!r} cannot be exported to closed static ICS")

    norm = normalize_schedule(document, tzif_source=tzif_source) if kind == "schedule" else normalize(document)
    uid_val = _validate_ics_uid_or_text(uid if uid is not None else f"{digest(norm)[:24]}@urt.local", field="UID")
    prodid_val = _validate_ics_uid_or_text(prodid, field="PRODID")

    lines = [
        "BEGIN:VCALENDAR",
        "VERSION:2.0",
        f"PRODID:{prodid_val}",
        "CALSCALE:GREGORIAN",
        "BEGIN:VEVENT",
        f"UID:{uid_val}",
    ]

    if norm["kind"] == "instant":
        stamp = _to_ics_utc_compact(norm["at"])
        lines.append(f"DTSTAMP:{stamp}")
        lines.append(f"DTSTART:{stamp}")
    elif norm["kind"] == "interval":
        start_ics = _to_ics_utc_compact(norm["start"])
        end_ics = _to_ics_utc_compact(norm["end"])
        lines.append(f"DTSTAMP:{start_ics}")
        lines.append(f"DTSTART:{start_ics}")
        lines.append(f"DTEND:{end_ics}")
    else:
        tzid = norm["tzid"]
        dtstart_local = _to_ics_local_compact(norm["dtstart"])
        zone = load_zone(tzid, tzif_source=tzif_source)
        dtstart_utc = _resolve_local(parse_local(norm["dtstart"]), zone)
        if dtstart_utc is None:
            raise URTError("nonexistent_local_time", "Schedule DTSTART falls in a DST gap")
        lines.append(f"DTSTAMP:{format_instant(dtstart_utc).replace('-', '').replace(':', '')}")
        if tzid == "UTC":
            lines.append(f"DTSTART:{dtstart_local}Z")
        else:
            lines.append(f"DTSTART;TZID={tzid}:{dtstart_local}")

        lines.append(f"RRULE:{norm['rrule']}")

        if norm.get("exdates"):
            compact_ex = [_to_ics_utc_compact(ex) for ex in norm["exdates"]]
            lines.append(f"EXDATE:{','.join(compact_ex)}")

    if summary is not None:
        lines.append(f"SUMMARY:{_escape_ics_text(_validate_ics_uid_or_text(summary, field='SUMMARY'))}")

    lines.extend(["END:VEVENT", "END:VCALENDAR"])
    folded: list[str] = []
    for line in lines:
        folded.extend(_fold_ics_line(line))
    return "\r\n".join(folded) + "\r\n"


def evaluate_ics_reference_occurrences(
    raw_ics: str | bytes,
    *,
    after: datetime,
    before: datetime,
    tzif_source: Any = None,
) -> list[str]:
    """Clean-room stdlib reference evaluator independent of uritime_urt.recurrence.expand_schedule.

    Operates directly on parsed ICS fields using zoneinfo + calendar enumeration so conformance
    tests cross-check `import_ics` + `occurrences.expand` without circular dependency.
    """
    after_utc = ensure_utc(after)
    before_utc = ensure_utc(before)
    parsed = parse_ics(raw_ics)
    cal = parsed["calendar"]
    _validate_calendar_header(cal["properties"])
    vevents = [c for c in cal["components"] if c["name"] == "VEVENT"]
    extracted = [_extract_vevent_timing(ev, limits=ICSLimits(), tzif_source=tzif_source) for ev in vevents]
    base = next(ev for ev in extracted if ev["recurrence_id"] is None)
    overrides = [ev for ev in extracted if ev["recurrence_id"] is not None]

    excluded = {parse_instant(ex) for ex in base["exdates"]}
    for ov in overrides:
        if ov["status"] == "CANCELLED":
            excluded.add(ov["recurrence_id"]["utc"])

    if base["rrule"] is None:
        dt0 = base["dtstart"]["utc"]
        return [format_instant(dt0)] if after_utc <= dt0 < before_utc else []

    tzid = base["dtstart"]["tzid"]
    zone = load_zone(tzid, tzif_source=tzif_source)
    start_naive = parse_local(base["dtstart"]["local_iso"])
    tokens = dict(part.split("=", 1) for part in base["rrule"].split(";"))
    freq = tokens["FREQ"]
    interval = int(tokens.get("INTERVAL", "1"))
    count = int(tokens["COUNT"]) if "COUNT" in tokens else None
    until_utc = parse_instant(_ics_until_to_rfc3339(tokens["UNTIL"])) if "UNTIL" in tokens else None
    byday = set(tokens["BYDAY"].split(",")) if "BYDAY" in tokens else None
    bymonthday = {int(x) for x in tokens["BYMONTHDAY"].split(",")} if "BYMONTHDAY" in tokens else None

    def _ref_resolve(naive_dt: datetime) -> datetime | None:
        dt0 = naive_dt.replace(tzinfo=zone, fold=0)
        dt1 = naive_dt.replace(tzinfo=zone, fold=1)
        u0 = dt0.astimezone(_UTC)
        u1 = dt1.astimezone(_UTC)
        valid0 = u0.astimezone(zone).replace(tzinfo=None) == naive_dt
        valid1 = u1.astimezone(zone).replace(tzinfo=None) == naive_dt
        if not valid0 and not valid1:
            return None  # DST gap: skip
        if valid0 and valid1:
            return min(u0, u1)
        return u0 if valid0 else u1

    results: list[str] = []
    produced_count = 0

    def _accept(candidate_naive: datetime) -> tuple[bool, bool]:
        nonlocal produced_count
        resolved = _ref_resolve(candidate_naive)
        if resolved is None:
            return False, False
        if until_utc is not None and resolved > until_utc:
            return False, True
        produced_count += 1
        if resolved not in excluded and after_utc <= resolved < before_utc:
            results.append(format_instant(resolved))
        if count is not None and produced_count >= count:
            return True, True
        return True, False

    t_time = start_naive.time()
    d0 = start_naive.date()
    limit_date = (before_utc + timedelta(days=2)).date()

    if freq == "DAILY":
        cur_ord = d0.toordinal()
        end_ord = limit_date.toordinal()
        while cur_ord <= end_ord:
            cand = datetime.combine(date.fromordinal(cur_ord), t_time)
            _, stop = _accept(cand)
            if stop:
                break
            cur_ord += interval
    elif freq == "WEEKLY":
        target_days = { _WEEKDAYS.index(d) for d in byday } if byday else { d0.weekday() }
        week_monday = d0 - timedelta(days=d0.weekday())
        while week_monday <= limit_date:
            for wd in sorted(target_days):
                day = week_monday + timedelta(days=wd)
                if day < d0 or day > limit_date:
                    continue
                _, stop = _accept(datetime.combine(day, t_time))
                if stop:
                    break
            else:
                week_monday += timedelta(weeks=interval)
                continue
            break
    elif freq == "MONTHLY":
        target_mdays = bymonthday if bymonthday else {d0.day}
        month_idx = d0.year * 12 + (d0.month - 1)
        limit_idx = limit_date.year * 12 + (limit_date.month - 1)
        while month_idx <= limit_idx:
            yr, mo0 = divmod(month_idx, 12)
            mo = mo0 + 1
            last_day = calendar.monthrange(yr, mo)[1]
            for dom in sorted(target_mdays):
                if dom <= last_day:
                    day = date(yr, mo, dom)
                    if day >= d0 and day <= limit_date:
                        _, stop = _accept(datetime.combine(day, t_time))
                        if stop:
                            break
            else:
                month_idx += interval
                continue
            break

    return results


def verify_ics_vector_suite(vectors: list[dict[str, Any]], *, tzif_source: Any = None) -> dict[str, Any]:
    """Run vector cases against import/export and clean-room reference evaluator; report any mismatch."""
    cases_out: list[dict[str, Any]] = []
    mismatches: list[dict[str, Any]] = []

    for vec in vectors:
        cid = vec["id"]
        kind = vec["kind"]
        if kind == "valid_roundtrip":
            imp = import_ics(
                vec["ics"],
                recurrence_id_policy=vec.get("recurrence_id_policy", "reject_rescheduled"),
                tzif_source=tzif_source,
            )
            desc = imp["descriptor"]
            window = vec["window"]
            after_dt = parse_instant(window["after"])
            before_dt = parse_instant(window["before"])
            urt_rows = [r.as_dict()["due"] for r in expand(desc, after=after_dt, before=before_dt, limit=1000, max_scan=100_000)]
            ref_rows = evaluate_ics_reference_occurrences(vec["ics"], after=after_dt, before=before_dt, tzif_source=tzif_source)
            expected_rows = vec.get("expected_occurrences", ref_rows)
            exported = export_ics(desc, uid=vec.get("uid", imp.get("uid") or cid), tzif_source=tzif_source)
            reimported = import_ics(exported, tzif_source=tzif_source)
            rt_rows = [r.as_dict()["due"] for r in expand(reimported["descriptor"], after=after_dt, before=before_dt, limit=1000, max_scan=100_000)]
            ok = (urt_rows == expected_rows == ref_rows == rt_rows) and (reference_uri(desc) == reference_uri(reimported["descriptor"]))
            entry = {
                "id": cid,
                "kind": kind,
                "status": "pass" if ok else "mismatch",
                "reference": imp["reference"],
                "occurrence_count": len(urt_rows),
            }
            if not ok:
                mismatches.append({
                    "id": cid,
                    "urt_rows": urt_rows,
                    "ref_rows": ref_rows,
                    "expected_rows": expected_rows,
                    "rt_rows": rt_rows,
                    "orig_ref": reference_uri(desc),
                    "rt_ref": reference_uri(reimported["descriptor"]),
                })
            cases_out.append(entry)
        elif kind == "reject":
            got_code = None
            try:
                import_ics(
                    vec["ics"],
                    recurrence_id_policy=vec.get("recurrence_id_policy", "reject_rescheduled"),
                    limits=vec.get("limits"),
                    strict_crlf=bool(vec.get("strict_crlf", False)),
                    tzif_source=tzif_source,
                )
            except URTError as exc:
                got_code = exc.code
            ok = got_code == vec["expected_error"]
            entry = {"id": cid, "kind": kind, "status": "pass" if ok else "mismatch", "expected_error": vec["expected_error"], "actual_error": got_code}
            if not ok:
                mismatches.append(entry)
            cases_out.append(entry)
        elif kind == "split_override":
            imp = import_ics(vec["ics"], recurrence_id_policy="split_v1", tzif_source=tzif_source)
            ov = imp["recurrence_overrides"][0] if imp["recurrence_overrides"] else {}
            ok = (
                ov.get("relation") == "rescheduled_override_of"
                and ov.get("original_occurrence_at") == vec["expected_original_at"]
                and ov.get("shifted_due_at") == vec["expected_shifted_at"]
                and bool(ov.get("original_occurrence_id"))
            )
            entry = {"id": cid, "kind": kind, "status": "pass" if ok else "mismatch", "override": ov}
            if not ok:
                mismatches.append(entry)
            cases_out.append(entry)
        else:
            raise URTError("invalid_vector_kind", f"Unknown verification vector kind {kind!r}")

    return {
        "schema": _VERIFY_REPORT_SCHEMA,
        "total_cases": len(cases_out),
        "passed_cases": sum(1 for c in cases_out if c["status"] == "pass"),
        "mismatch_count": len(mismatches),
        "mismatches": mismatches,
        "cases": cases_out,
    }


__all__ = [
    "DEFAULT_ICS_LIMITS",
    "ICSLimits",
    "evaluate_ics_reference_occurrences",
    "export_ics",
    "ics_support_matrix",
    "import_ics",
    "parse_ics",
    "verify_ics_vector_suite",
]
