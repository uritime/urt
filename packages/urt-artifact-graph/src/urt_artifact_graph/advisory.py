"""Optional native D1 evidence-gap advice over the exact deterministic trace corpus."""
import argparse
from copy import deepcopy
import hashlib
import json
from pathlib import Path
import time

from . import assistant as a, profile_bundle as owner
from .replay import digest, instant

SCHEMA = "urn:urt-artifact-graph:advisory:1"
GATE = dict(a.GATE, merge=False)
LIMITATIONS = [
    "Advisory classification only; deterministic diagnosis and evidence are unchanged.",
    "No Validator acceptance, permissions, action dispatch, merge or retry is granted.",
    "The 0.75 threshold is a provisional local proposal, not calibrated confidence.",
    "Model probabilities describe the supplied choices, not proof of factual correctness.",
    "Tag and digest are server-reported metadata, not an attestation of model execution.",
    "Missing observations remain unknown; a transport timeout does not prove non-execution.",
    "No private reasoning, raw model response or exception exchange is serialized.",
]


def _diagnostics():
    from . import diagnostics
    return diagnostics


def _time_value(value):
    if value is not None:
        a._require(isinstance(value, str), "invalid-advisory-time")
        try:
            instant(value)
        except (ValueError, TypeError, OverflowError):
            raise a.AssistantError("invalid-advisory-time") from None
    return value


def _envelope(trace, diagnosis, event_at, observed_at):
    profile, profile_meta = a.question_profile("evidence-gap")
    state = {"trace": deepcopy(trace)}
    if "project_profile" in diagnosis:
        state["project_profile"] = deepcopy(diagnosis["project_profile"])
    encoded = json.dumps(state, sort_keys=True, separators=(",", ":"), allow_nan=False).encode()
    a._require(len(encoded) <= 131072, "decision-state-too-large")
    a._require(isinstance(trace, dict), "invalid-diagnostic-trace")
    as_of = _time_value(trace.get("as_of"))
    event_at, observed_at = _time_value(event_at), _time_value(observed_at)
    if event_at is not None and observed_at is not None:
        a._require(instant(event_at) <= instant(observed_at), "advisory-observed-before-event")
    envelope = dict(
        GATE, schema=SCHEMA, deterministic=diagnosis, question_profile=profile_meta,
        state_input_sha256=hashlib.sha256(encoded).hexdigest(), trace_input_sha256=digest(trace),
        urt=dict(event_at=event_at, observed_at=observed_at, as_of=as_of,
                 event_time_source="caller-declared" if event_at else "unknown",
                 observed_time_source="caller-declared" if observed_at else "unknown",
                 cutoff_source="caller-trace", precision="original UTC string; Fraction comparison"),
        model=dict(requested_tag=a.DEFAULT_MODEL, tag=None, digest=None, revision=None,
                   contract_revision=a.SUBLLM_REVISION, contract_sha256=a.SUBLLM_DECISIONS_SHA256,
                   identity_source="not-observed", model_identity_authenticated=False),
        sources=dict(trace=deepcopy(diagnosis.get("sources", [])), subllm=a.SUBLLM_SOURCE,
                     question_profile="package:urt_artifact_graph/question-profiles.json"),
        limitations=list(LIMITATIONS),
    )
    if "project_profile" in state:
        envelope["sources"]["project_profile"] = deepcopy(state["project_profile"])
    return state, profile, envelope


def _classification(advice):
    if advice["status"] == "ABSTAIN":
        return "ABSTAIN", None, advice["reasons"]
    values = {name: answer["choice"] for name, answer in advice["answers"].items()}
    if "unknown" in values.values():
        return "UNKNOWN", None, ["model-selected-unknown"]
    stage, state, evidence, cause = (values[key] for key in
                                   ("first_gap", "gap_state", "missing_evidence", "reason_category"))
    consistent = (stage == evidence and (stage == "none") == (state == "none") and
                  (stage == "none") == (cause == "none"))
    if not consistent:
        return "ABSTAIN", None, ["inconsistent-advisory-choices"]
    return "CLASSIFIED", values, []


def advise(trace, *, client=None, use_model=True, event_at=None, observed_at=None,
           profile_bundle=None, profile_sha256=None):
    """Classify one trace without replacing its deterministic result or authority.

    ``use_model=False`` guarantees no model call. ``client`` is an explicit test
    or application dependency; the default is the real optional native runtime.
    Caller-declared event/observed times are never invented or copied from a source.
    """
    started = time.monotonic()
    used, reached = client, False
    try:
        diagnosis = _diagnostics().diagnose(trace, profile_bundle=profile_bundle,
                                            profile_sha256=profile_sha256)
        state, profile, result = _envelope(trace, diagnosis, event_at, observed_at)
        result.update(a._model_state())
        result["advisory"] = dict(status="NOT_RUN", classification=None, reason="model-not-requested",
                                  threshold=deepcopy(profile["threshold"]), confidence_calibrated=False)
        result["evidence_scope"] = "deterministic-diagnosis-without-model"
        if diagnosis.get("status") == "INVALID_PROFILE":
            result["advisory"]["reason"] = "invalid-project-profile"
        elif use_model:
            a._require(diagnosis.get("status") == "DIAGNOSED", "invalid-diagnostic-trace")
            used = used if used is not None else a.NativeDecisionClient()
            result["model"]["requested_tag"] = getattr(used, "requested_model", a.DEFAULT_MODEL)
            result["evidence_scope"] = "synthetic-advisory-contract" if getattr(used, "synthetic", False) else "local-native-advisory"
            reached = True
            advice = used.classify(state, "evidence-gap")
            a._require(advice["state_input_sha256"] == result["state_input_sha256"], "advisory-input-binding-mismatch")
            a._require(advice["question_profile"] == result["question_profile"], "advisory-profile-binding-mismatch")
            status, classification, reasons = _classification(advice)
            result["advisory"] = dict(status=status, classification=classification, reasons=reasons,
                                      answers=deepcopy(advice["answers"]), threshold=deepcopy(advice["threshold"]),
                                      confidence_calibrated=False)
            result["model"] = deepcopy(advice["model"])
            result["model_usage"] = deepcopy(advice["model_usage"])
    except a.AssistantError as exc:
        if "result" not in locals():
            result = dict(GATE, schema=SCHEMA, deterministic=None, sources={}, limitations=list(LIMITATIONS),
                          model=None, question_profile=None, state_input_sha256=None, trace_input_sha256=None)
        state_flags = a._model_state(used, reached)
        result["advisory"] = dict(status="UNKNOWN" if state_flags["model_request_attempted"] else "NOT_RUN",
                                  classification=None, reason=str(exc))
    except (ValueError, TypeError, KeyError, OSError):
        if "result" not in locals():
            result = dict(GATE, schema=SCHEMA, deterministic=None, sources={}, limitations=list(LIMITATIONS),
                          model=None, question_profile=None, state_input_sha256=None, trace_input_sha256=None)
        result["advisory"] = dict(status="UNKNOWN" if reached else "NOT_RUN", classification=None,
                                  reason="diagnostic-advisory-unavailable")
    result.update(a._model_state(used, reached))
    # Provenance observed before an unsuccessful call can still be reported.
    if getattr(used, "last_identity", None) is not None and reached:
        result["model"] = deepcopy(used.last_identity)
    classification = result.get("advisory", {}).get("classification")
    diagnosis = result.get("deterministic")
    assessed = classification is not None and diagnosis is not None and diagnosis.get("status") == "DIAGNOSED"
    expected_stage_state = None
    if diagnosis is not None and diagnosis.get("status") == "DIAGNOSED":
        gap = diagnosis.get("first_gap")
        expected_stage_state = dict(stage=gap["stage"] if gap else "none", state=gap["state"] if gap else "none")
    matched = (classification["first_gap"] == expected_stage_state["stage"] and
               classification["gap_state"] == expected_stage_state["state"]) if assessed else None
    result["agreement"] = dict(status="AGREEMENT" if matched is True else "DISAGREEMENT" if matched is False else "NOT_ASSESSED",
                               stage_state_match=matched, deterministic_stage_state=expected_stage_state,
                               scope="Advisory stage/state versus deterministic diagnosis; not independent ground truth")
    result["status"] = "HOLD"
    result["elapsed_ms"] = round((time.monotonic() - started) * 1000, 3)
    return result


def _gap_key(gap):
    return None if gap is None else {key: gap.get(key) for key in ("stage", "state", "reason")}


def benchmark(cases=None, *, client=None, use_model=True):
    """One shared corpus, with independent deterministic and model columns.

    No-model, failed and synthetic runs never report model accuracy. A completed
    run measures only these supplied cases, not a population or production gate.
    """
    cases = _diagnostics().load_cases() if cases is None else deepcopy(cases)
    a._require(isinstance(cases, list) and 1 <= len(cases) <= 1000, "invalid-diagnostic-corpus")
    identities = [row["id"] for row in cases]
    a._require(len(set(identities)) == len(identities), "duplicate-diagnostic-case")
    used = client if client is not None else (a.NativeDecisionClient() if use_model else None)
    rows = []
    identity = None
    identity_changed = False
    for case in cases:
        # Only trace is passed, never expected_first_gap or the deterministic answer.
        advice = advise(case["trace"], client=used, use_model=use_model)
        diagnosis = advice["deterministic"]
        expected = case["expected_first_gap"]
        match = diagnosis is not None and _gap_key(diagnosis.get("first_gap")) == _gap_key(expected)
        classification = advice["advisory"].get("classification")
        expected_stage = expected["stage"] if expected is not None else "none"
        expected_state = expected["state"] if expected is not None else "none"
        correct = bool(classification and classification["first_gap"] == expected_stage and
                       classification["gap_state"] == expected_state)
        if advice["model_inference_confirmed"]:
            current = advice["model"]
            if identity is not None and current != identity:
                identity_changed = True
            identity = current
        rows.append(dict(id=case["id"], expected_first_gap=deepcopy(expected),
                         deterministic=diagnosis, deterministic_matches_expected=match,
                         advisory=advice, model_matches_expected=correct if advice["model_inference_confirmed"] else None))
    completed = sum(r["advisory"]["model_inference_confirmed"] for r in rows)
    statuses = [r["advisory"]["advisory"]["status"] for r in rows]
    synthetic = bool(getattr(used, "synthetic", False))
    quality = ("NOT_MEASURED_SYNTHETIC" if synthetic else "UNKNOWN" if not completed and any(r["advisory"]["model_request_attempted"] for r in rows) else "NOT_RUN" if not completed else
               "INCOMPLETE" if completed != len(rows) or identity_changed else "MEASURED_ON_SUPPLIED_CASES")
    measured = quality == "MEASURED_ON_SUPPLIED_CASES"
    return dict(GATE, schema="urn:urt-artifact-graph:advisory-benchmark:1", status="COMPLETED",
                evidence_scope="diagnostic-corpus-comparison", corpus_sha256=digest(cases),
                question_profile=a.question_profile("evidence-gap")[1], model=identity,
                model_quality_status=quality, synthetic=synthetic,
                summary=dict(planned_cases=len(rows), deterministic_expected_matches=sum(r["deterministic_matches_expected"] for r in rows),
                             model_completed=completed, model_not_run=statuses.count("NOT_RUN"),
                             model_unknown=statuses.count("UNKNOWN"), model_abstentions=statuses.count("ABSTAIN"),
                             model_classified=statuses.count("CLASSIFIED"),
                             model_accuracy=sum(bool(r["model_matches_expected"]) for r in rows) / len(rows) if measured else None,
                             model_identity_changed=identity_changed),
                cases=rows, limitations=list(LIMITATIONS) + [
                    "Model accuracy, when measured, compares only first-gap stage and state on this supplied corpus.",
                    "Cause and missing-evidence classifications remain advisory; deterministic detail is retained separately.",
                    "Synthetic transport tests do not measure model quality."])


def offline_demo():
    case = _diagnostics().load_cases()[0]
    result = advise(case["trace"], use_model=False)
    result.update(synthetic=True, evidence_scope="synthetic-advisory-demo", model_quality_status="NOT_RUN")
    return result


def main(argv=None):
    parser = argparse.ArgumentParser(description=__doc__)
    mode = parser.add_mutually_exclusive_group(required=True)
    mode.add_argument("--offline-demo", action="store_true")
    mode.add_argument("--benchmark", action="store_true")
    mode.add_argument("--case")
    mode.add_argument("--trace", type=Path)
    parser.add_argument("--no-model", action="store_true", help="Guarantee no native runtime import or model call")
    parser.add_argument("--model", default=a.DEFAULT_MODEL)
    parser.add_argument("--endpoint", default=a.DEFAULT_ENDPOINT)
    parser.add_argument("--expected-model-digest")
    parser.add_argument("--model-revision", help="Optional caller-declared model revision")
    parser.add_argument("--timeout", type=float, default=30)
    parser.add_argument("--event-at")
    parser.add_argument("--observed-at")
    owner.arguments(parser)
    args = parser.parse_args(argv)
    try:
        options = owner.options(args, explicit_input=args.trace is not None)
        if args.offline_demo:
            result = offline_demo()
        else:
            client = None if args.no_model else a.NativeDecisionClient(args.endpoint, args.model, args.timeout,
                                                                       args.expected_model_digest, model_revision=args.model_revision)
            if args.benchmark:
                result = benchmark(client=client, use_model=not args.no_model)
            else:
                if args.case:
                    cases = [case for case in _diagnostics().load_cases() if case["id"] == args.case]
                    a._require(len(cases) == 1, "unknown-diagnostic-case")
                    trace = cases[0]["trace"]
                else:
                    a._require(args.trace.is_file() and args.trace.stat().st_size <= 131072, "invalid-trace-file")
                    trace = a._json(args.trace.read_bytes())
                result = advise(trace, client=client, use_model=not args.no_model,
                                event_at=args.event_at, observed_at=args.observed_at, **options)
    except a.AssistantError as exc:
        result = dict(GATE, schema=SCHEMA, status="HOLD", reason=str(exc), **a._model_state())
    except (ValueError, TypeError, KeyError, OSError, RecursionError, OverflowError):
        result = dict(GATE, schema=SCHEMA, status="HOLD", reason="local-advisory-unavailable", **a._model_state())
    print(json.dumps(result, ensure_ascii=False, indent=2, allow_nan=False))
    if (result.get("deterministic") or {}).get("status") in {"INVALID_TRACE", "INVALID_PROFILE"}:
        return 2
    if args.offline_demo or args.no_model:
        return 0 if result.get("deterministic") is not None or result.get("status") == "COMPLETED" else 2
    return 0 if result.get("model_inference_confirmed") or result.get("model_quality_status") == "MEASURED_ON_SUPPLIED_CASES" else 2


if __name__ == "__main__":
    raise SystemExit(main())
