"""URT: experimental temporal references and deterministic task materialization."""
from importlib import metadata as _metadata
from pathlib import Path as _Path


def _read_version() -> str:
    """Prefer the VERSION file of a source checkout over an unrelated installed copy."""
    root = _Path(__file__).resolve().parents[2]
    if (root / "src" / __name__).is_dir():
        return (root / "VERSION").read_text(encoding="utf-8").strip()
    return _metadata.version("uritime-urt")


__version__ = _read_version()

from .clock import Clock, FakeClock, SystemClock
from .errors import URTError
from .ics import export_ics, ics_support_matrix, import_ics, parse_ics
from .intervals import (
    Interval,
    interval_contains,
    interval_intersection,
    intervals_overlap,
    union_intervals,
)
from .intents import intent_digest, validate_temporal_intent, validate_temporal_monitor
from .links import bind_resource
from .model import make_schedule, normalize
from .occurrences import Occurrence, contains, expand
from .plan_handoff import (
    PlanHandoffController,
    build_plan_handoff_binding,
    build_plan_materializer_config,
)
from .recovery import (
    backup_urt_stores,
    migrate_urt_stores,
    preflight_urt_stores,
    restore_urt_stores,
    rollback_urt_stores,
)
from .references import parse_uri, to_uri
from .registration import (
    build_rfc7595_registration_draft,
    build_scheme_compatibility_plan,
    evaluate_uri_scheme_name,
    verify_dual_implementation_conformance,
)
from .registry import Registry
from .relations import relate
from .resolver import (
    ContentResolver,
    sign_urt_descriptor,
    validate_trust_policy,
    verify_signed_envelope,
)
from .resolution import (
    resolve_temporal_intent,
    revise_plan_anchor_resolution,
    selector_anchor_key,
    validate_temporal_constraint_graph,
)
from .selectors import (
    select_across_sources,
    select_next_event,
    select_previous_event,
    validate_event_selector,
    validate_multi_source_selector,
    validate_plan_anchor,
)
from .supersede import (
    BindingSupersedeJournal,
    execute_binding_supersede,
    plan_supersede_rollback,
    preview_binding_supersede,
)

__all__ = [
    "Clock",
    "FakeClock",
    "SystemClock",
    "Interval",
    "interval_contains",
    "interval_intersection",
    "intervals_overlap",
    "union_intervals",
    "URTError",
    "normalize",
    "make_schedule",
    "Occurrence",
    "expand",
    "contains",
    "to_uri",
    "parse_uri",
    "Registry",
    "relate",
    "bind_resource",
    "validate_event_selector",
    "validate_multi_source_selector",
    "validate_plan_anchor",
    "select_across_sources",
    "select_next_event",
    "select_previous_event",
    "validate_temporal_intent",
    "intent_digest",
    "validate_temporal_monitor",
    "resolve_temporal_intent",
    "revise_plan_anchor_resolution",
    "selector_anchor_key",
    "validate_temporal_constraint_graph",
    "PlanHandoffController",
    "build_plan_handoff_binding",
    "build_plan_materializer_config",
    "ics_support_matrix",
    "parse_ics",
    "import_ics",
    "export_ics",
    "preflight_urt_stores",
    "backup_urt_stores",
    "migrate_urt_stores",
    "restore_urt_stores",
    "rollback_urt_stores",
    "ContentResolver",
    "sign_urt_descriptor",
    "validate_trust_policy",
    "verify_signed_envelope",
    "BindingSupersedeJournal",
    "preview_binding_supersede",
    "execute_binding_supersede",
    "plan_supersede_rollback",
    "evaluate_uri_scheme_name",
    "verify_dual_implementation_conformance",
    "build_rfc7595_registration_draft",
    "build_scheme_compatibility_plan",
    "__version__",
]
