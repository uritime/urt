"""Local URT resolution, explicit Autodo handoff and durable horizon processing."""
from __future__ import annotations

import argparse
import json
import os
import signal
import sys
import tempfile
import threading
import uuid
from datetime import datetime, timezone
from pathlib import Path

from . import __version__
from .canonical import read_json, reference_uri, MAX_JSON_BYTES
from .errors import URTError
from .links import bind_resource
from .model import make_schedule, normalize
from .occurrences import expand, contains
from .references import parse_uri, to_uri
from .registry import Registry
from .relations import relate
from .timeutil import parse_instant


def _json_file(name: str):
    if name == "-":
        return read_json(sys.stdin.buffer.read(MAX_JSON_BYTES + 1))
    with Path(name).open("rb") as stream:
        return read_json(stream.read(MAX_JSON_BYTES + 1))


def _document(value: str, registry_path: str | None):
    if value[:4].lower() == "urt:":
        registry = Registry(registry_path, create=False) if registry_path and ":sha256:" in value else None
        return parse_uri(value, registry=registry)
    return normalize(_json_file(value))


def _anchors(doc, registry_path):
    if doc["kind"] != "relative":
        return {}
    if not registry_path:
        raise URTError("unresolved_anchor", "Pass --registry with the immutable observed anchor")
    return Registry(registry_path, create=False).anchors_for(doc)


def _emit(value, output: str | None = None):
    text = value + "\n" if isinstance(value, str) else json.dumps(value, ensure_ascii=False, allow_nan=False, indent=2) + "\n"
    if output is None:
        print(text, end="")
        return
    target = Path(output)
    target.parent.mkdir(parents=True, exist_ok=True)
    fd, name = tempfile.mkstemp(prefix=".urt-write-", dir=target.parent)
    try:
        with os.fdopen(fd, "w", encoding="utf-8") as stream:
            stream.write(text); stream.flush(); os.fsync(stream.fileno())
        os.replace(name, target)
    finally:
        Path(name).unlink(missing_ok=True)


def _input(parser):
    parser.add_argument("input", help="Local descriptor JSON path, '-' stdin, or experimental URT URI")
    parser.add_argument("--registry", help="Explicit local reference/anchor registry; no network lookup")


def _range(parser, now=False):
    parser.add_argument("--after", required=True, help="Inclusive RFC3339 query start")
    parser.add_argument("--before", required=True, help="Exclusive RFC3339 query end")
    parser.add_argument("--limit", type=int, default=100)
    parser.add_argument("--max-scan", type=int, default=100000)
    if now:
        parser.add_argument("--now", required=True, help="Explicit observation time for misfire policy")


def _separate_paths(*names):
    paths = [Path(name).expanduser().resolve() for name in names]
    if len(paths) != len(set(paths)):
        raise URTError("state_path_conflict", "Materializer, delivery ledger and Autodo must use separate files")


def _store_sink(path, *, legacy_path_identity=False, create=True):
    from .autodo import StoreSink, preflight_autodo_store
    resolved = preflight_autodo_store(path, legacy_path_identity=legacy_path_identity)
    if not create and not resolved.is_file():
        raise URTError("autodo_missing", "Initialize the selected Autodo database explicitly first")
    try:
        from subactor_autonomy.store import Store
    except ImportError as exc:
        raise URTError("autodo_unavailable", "Install the separate Autodo package before opening its Store") from exc
    try:
        return StoreSink(Store(resolved), legacy_path_identity=legacy_path_identity)
    except URTError:
        raise
    except Exception as exc:
        raise URTError("autodo_store", f"Cannot open the selected Store: {type(exc).__name__}: {exc}") from exc


def parser():
    root = argparse.ArgumentParser(description="URT v1: experimental temporal URI profile, offline resolver and Autodo adapter")
    root.add_argument("--version", action="version", version=__version__)
    commands = root.add_subparsers(dest="command", required=True)
    validate = commands.add_parser("validate", help="Validate and print temporal normal form")
    _input(validate)
    encode = commands.add_parser("encode", help="Encode hash URI or self-contained inline URI")
    _input(encode); encode.add_argument("--inline", action="store_true")
    schedule = commands.add_parser("schedule", help="Create a calendar descriptor pinned to actual TZif data")
    schedule.add_argument("--dtstart", required=True); schedule.add_argument("--tzid", required=True)
    schedule.add_argument("--rrule", required=True); schedule.add_argument("--exclude", action="append", default=[])
    schedule.add_argument("--tzif", help="Optional explicit versioned TZif bundle or directory; defaults to wheel tzdata")
    schedule.add_argument("--output")
    expansion = commands.add_parser("expand", help="Resolve a complete bounded set of occurrences")
    _input(expansion); _range(expansion)
    membership = commands.add_parser("contains", help="Test temporal membership (not execution eligibility)")
    _input(membership); membership.add_argument("--at", required=True)
    relation = commands.add_parser("relate", help="Compute one of thirteen interval relations")
    relation.add_argument("left"); relation.add_argument("right"); relation.add_argument("--registry")
    link = commands.add_parser("link", help="Associate a URI with a temporal reference")
    _input(link); link.add_argument("--resource", required=True)
    link.add_argument("--relation", choices=["observed_at","valid_during","available_during","scheduled_for"], default="observed_at")
    register = commands.add_parser("register", help="Explicitly store an immutable descriptor")
    _input(register)
    anchor = commands.add_parser("anchor", help="Explicitly record one immutable observed event timestamp")
    anchor.add_argument("--registry", required=True); anchor.add_argument("--id", required=True)
    anchor.add_argument("--at", required=True); anchor.add_argument("--evidence")
    binding = commands.add_parser("binding", help="Create an Autodo binding; does not create any goals")
    _input(binding); binding.add_argument("--id", required=True); binding.add_argument("--template", required=True)
    binding.add_argument("--window"); binding.add_argument("--misfire", choices=["skip","catch_up","coalesce"], default="skip")
    binding.add_argument("--grace", default="PT30S"); binding.add_argument("--max-catch-up", type=int, default=10)
    binding.add_argument("--output")
    autodo = commands.add_parser("autodo", help="Plan or explicitly hand off one-shot goals to local Autodo")
    modes = autodo.add_subparsers(dest="mode", required=True)
    for name in ("plan", "apply"):
        mode = modes.add_parser(name)
        _input(mode); _range(mode, now=True); mode.add_argument("--binding", required=True)
        if name == "apply":
            mode.add_argument("--ledger", required=True); mode.add_argument("--autodo-db", required=True)
            mode.add_argument("--legacy-path-identity", action="store_true", help="Explicit compatibility with old Autodo SDK; no UUID guarantee")
    identity = modes.add_parser("identity", help="Read the strong target identifier from an existing Autodo database")
    identity.add_argument("--autodo-db", required=True)
    upgrade = modes.add_parser("upgrade-target", help="Verify old handoffs and explicitly replace a legacy path pin with Store UUID")
    upgrade.add_argument("--autodo-db", required=True)
    upgrade.add_argument("--ledger", required=True)
    upgrade.add_argument("--binding-id", required=True)
    upgrade.add_argument("--expected-old-target", required=True)
    materializer = commands.add_parser("materializer", help="Persist and process bounded recurring horizons")
    jobs = materializer.add_subparsers(dest="materializer_command", required=True)
    config = jobs.add_parser("config", help="Build immutable configuration without opening Autodo or writing a database")
    _input(config)
    config.add_argument("--binding", required=True); config.add_argument("--id", required=True)
    config.add_argument("--target-id", required=True); config.add_argument("--start", required=True)
    config.add_argument("--batch-seconds", type=int, default=60)
    config.add_argument("--lookahead-seconds", type=int, default=0)
    config.add_argument("--limit", type=int, default=100)
    config.add_argument("--max-scan", type=int, default=100000)
    config.add_argument("--max-batches", type=int, default=10)
    config.add_argument("--lease-seconds", type=int, default=30)
    config.add_argument("--output")
    initialize = jobs.add_parser("init", help="Initialize or verify one immutable materializer configuration")
    initialize.add_argument("--config", required=True); initialize.add_argument("--state", required=True)
    inspect = jobs.add_parser("status", help="Read cursor, active batch and lease without creating missing state")
    inspect.add_argument("--state", required=True)
    inspect_manifest = jobs.add_parser(
        "inspect-manifest", help="Inspect Materializer, DeliveryLedger, and optional Autodo Store read-only"
    )
    inspect_manifest.add_argument("--state", required=True)
    inspect_manifest.add_argument("--ledger", required=True)
    inspect_manifest.add_argument("--autodo-db")
    inspect_manifest.add_argument("--output")
    qualify_mat = jobs.add_parser(
        "qualify", help="Run URT-002 multiprocess fault-injection and latency qualification"
    )
    qualify_mat.add_argument("--output")
    for name in ("tick", "run"):
        job = jobs.add_parser(name)
        job.add_argument("--state", required=True); job.add_argument("--ledger", required=True)
        job.add_argument("--autodo-db", required=True); job.add_argument("--owner")
        job.add_argument("--max-batches", type=int)
        if name == "tick":
            job.add_argument("--now", required=True)
        else:
            job.add_argument("--poll-seconds", type=float, default=2)
            job.add_argument("--max-ticks", type=int)
    tzdb = commands.add_parser("tzdb", help="Compare pinned TZif releases read-only and plan forward cutovers")
    tzdb_modes = tzdb.add_subparsers(dest="tzdb_command", required=True)
    tzdb_diff = tzdb_modes.add_parser("diff", help="Diff bounded occurrences between two explicit TZif sources")
    _input(tzdb_diff)
    tzdb_diff.add_argument("--old-tzif", required=True)
    tzdb_diff.add_argument("--new-tzif", required=True)
    _range(tzdb_diff)
    tzdb_diff.add_argument("--output")
    tzdb_plan = tzdb_modes.add_parser("plan-cutover", help="Plan a future TZif cutover read-only without mutating state")
    _input(tzdb_plan)
    tzdb_plan.add_argument("--old-tzif", required=True)
    tzdb_plan.add_argument("--new-tzif", required=True)
    tzdb_plan.add_argument("--cutover-at", required=True)
    tzdb_plan.add_argument("--preview-before", required=True)
    tzdb_plan.add_argument("--limit", type=int, default=100)
    tzdb_plan.add_argument("--max-scan", type=int, default=100000)
    tzdb_plan.add_argument("--binding")
    tzdb_plan.add_argument("--new-binding-id")
    tzdb_plan.add_argument("--materializer-state")
    tzdb_plan.add_argument("--new-materializer-id")
    tzdb_plan.add_argument("--ledger")
    tzdb_plan.add_argument("--on-pending", choices=["reject", "defer_after_active"], default="reject")
    tzdb_plan.add_argument("--output")
    ics_cmd = commands.add_parser("ics", help="Inspect, import, or export restricted closed-subset ICS")
    ics_modes = ics_cmd.add_subparsers(dest="ics_command", required=True)
    ics_matrix = ics_modes.add_parser("matrix", help="Print the closed ICS subset support matrix and error taxonomy")
    ics_matrix.add_argument("--output")
    ics_parse = ics_modes.add_parser("parse", help="Parse bounded ICS lines/components without execution")
    ics_parse.add_argument("--input", required=True)
    ics_parse.add_argument("--max-bytes", type=int)
    ics_parse.add_argument("--strict-crlf", action="store_true")
    ics_parse.add_argument("--output")
    ics_import = ics_modes.add_parser("import", help="Import closed-subset ICS into URT descriptor and report")
    ics_import.add_argument("--input", required=True)
    ics_import.add_argument("--recurrence-id-policy", choices=["reject_rescheduled", "split_v1"], default="reject_rescheduled")
    ics_import.add_argument("--max-bytes", type=int)
    ics_import.add_argument("--max-scan", type=int)
    ics_import.add_argument("--strict-crlf", action="store_true")
    ics_import.add_argument("--output")
    ics_export = ics_modes.add_parser("export", help="Export URT descriptor to restricted RFC 5545 ICS")
    _input(ics_export)
    ics_export.add_argument("--uid")
    ics_export.add_argument("--summary")
    ics_export.add_argument("--prodid", default="-//uritime//urt-0.2//EN")
    ics_export.add_argument("--output")
    rec_cmd = commands.add_parser("recovery", help="Preflight, back up, migrate, restore, and roll back URT SQLite stores")
    rec_modes = rec_cmd.add_subparsers(dest="recovery_command", required=True)
    for sub in ("preflight", "backup", "migrate", "restore", "rollback"):
        p = rec_modes.add_parser(sub)
        p.add_argument("--registry")
        p.add_argument("--ledger")
        p.add_argument("--state")
        if sub == "preflight":
            p.add_argument("--autodo-db")
        elif sub == "backup":
            p.add_argument("--backup-dir", required=True)
        elif sub == "migrate":
            p.add_argument("--work-dir", required=True)
        elif sub in ("restore", "rollback"):
            p.add_argument("--manifest", required=True)
            if sub == "restore":
                p.add_argument("--autodo-db")
                p.add_argument("--expected-old-target")
                p.add_argument("--rebind", action="store_true")
        p.add_argument("--output")
    res_cmd = commands.add_parser("resolver", help="Opt-in bounded HTTP content resolver and signed envelope verifier")
    res_modes = res_cmd.add_subparsers(dest="resolver_command", required=True)
    res_verify = res_modes.add_parser("verify", help="Verify an offline signed URT envelope against a versioned trust policy")
    res_verify.add_argument("--envelope", required=True)
    res_verify.add_argument("--trust-policy", required=True)
    res_verify.add_argument("--context", default="urt.descriptor-attestation/v1")
    res_verify.add_argument("--now")
    res_verify.add_argument("--output")
    res_fetch = res_modes.add_parser("resolve", help="Explicitly resolve a reference from an allowlisted origin")
    res_fetch.add_argument("--url", required=True)
    res_fetch.add_argument("--expected-reference", required=True)
    res_fetch.add_argument("--allowed-origin", action="append", required=True)
    res_fetch.add_argument("--trust-policy")
    res_fetch.add_argument("--context", default="urt.descriptor-attestation/v1")
    res_fetch.add_argument("--registry")
    res_fetch.add_argument("--cache")
    res_fetch.add_argument("--max-bytes", type=int, default=65536)
    res_fetch.add_argument("--timeout", type=float, default=5.0)
    res_fetch.add_argument("--output")
    sup_cmd = commands.add_parser("supersede", help="Preview, execute, or roll back versioned binding superseding safely")
    sup_modes = sup_cmd.add_subparsers(dest="supersede_command", required=True)
    for sub in ("preview", "plan-rollback"):
        sp = sup_modes.add_parser(sub)
        sp.add_argument("--ledger", required=True)
        sp.add_argument("--autodo-db", required=True)
        sp.add_argument("--old-binding-id", required=True)
        sp.add_argument("--new-binding", required=True)
        sp.add_argument("--new-descriptor", required=True)
        sp.add_argument("--cutoff-at", required=True)
        sp.add_argument("--old-state")
        sp.add_argument("--output")
    sup_exec = sup_modes.add_parser("execute")
    sup_exec.add_argument("--journal", required=True)
    sup_exec.add_argument("--plan", required=True)
    sup_exec.add_argument("--ledger", required=True)
    sup_exec.add_argument("--autodo-db", required=True)
    sup_exec.add_argument("--now", required=True)
    sup_exec.add_argument("--owner", default="urt-supersede")
    sup_exec.add_argument("--old-state")
    sup_exec.add_argument("--expected-old-fence", type=int)
    sup_exec.add_argument("--new-state")
    sup_exec.add_argument("--output")
    reg_cmd = commands.add_parser("registration", help="Inspect scheme name evaluation, dual-runner parity, and RFC 7595 draft")
    reg_modes = reg_cmd.add_subparsers(dest="registration_command", required=True)
    reg_eval = reg_modes.add_parser("evaluate")
    reg_eval.add_argument("--output")
    reg_interop = reg_modes.add_parser("interoperability")
    reg_interop.add_argument("--manifest")
    reg_interop.add_argument("--tzif-bundle")
    reg_interop.add_argument("--output")
    reg_draft = reg_modes.add_parser("draft")
    reg_draft.add_argument("--markdown", action="store_true")
    reg_draft.add_argument("--with-interoperability", action="store_true")
    reg_draft.add_argument("--output")
    return root


def _materializer_command(args):
    from .materializer import Materializer, normalize_config
    command = args.materializer_command
    if command == "config":
        doc = _document(args.input, args.registry)
        value = {"schema": "urt.materializer/v1", "id": args.id,
                 "descriptor": doc, "binding": _json_file(args.binding),
                 "anchors": _anchors(doc, args.registry), "target_id": args.target_id,
                 "start": args.start, "batch_seconds": args.batch_seconds,
                 "lookahead_seconds": args.lookahead_seconds, "limit": args.limit,
                 "max_scan": args.max_scan, "max_batches": args.max_batches,
                 "lease_seconds": args.lease_seconds}
        _emit(normalize_config(value), args.output)
        return
    if command == "init":
        _emit(Materializer(args.state, _json_file(args.config)).status())
        return
    if command == "status":
        _emit(Materializer(args.state).status())
        return
    if command == "inspect-manifest":
        from .materializer_qualification import inspect_three_store_manifest
        _emit(inspect_three_store_manifest(args.state, args.ledger, args.autodo_db), args.output)
        return
    if command == "qualify":
        from .materializer_qualification import run_materializer_qualification
        _emit(run_materializer_qualification(), args.output)
        return
    if command == "run":
        if not 0.05 <= args.poll_seconds <= 60 or (args.max_ticks is not None and args.max_ticks < 1):
            raise URTError("invalid_run_options", "poll-seconds must be 0.05..60 and max-ticks positive when specified")
    now = parse_instant(args.now) if command == "tick" else None
    _separate_paths(args.state, args.ledger, args.autodo_db)
    job = Materializer(args.state)
    if args.max_batches is not None and not 1 <= args.max_batches <= job.config["max_batches"]:
        raise URTError("invalid_run_options", "max-batches may only reduce the configured positive batch budget")
    sink = _store_sink(args.autodo_db, create=False)
    if sink.target_id != job.config["target_id"]:
        raise URTError("target_conflict", "Materializer configuration belongs to a different Store identity")
    from .autodo import DeliveryLedger
    ledger = DeliveryLedger(args.ledger)
    owner = args.owner or ("urt-cli-" + uuid.uuid4().hex)
    if command == "tick":
        _emit(job.tick(now=now, owner=owner, ledger=ledger, sink=sink, max_batches=args.max_batches))
        return
    stop = threading.Event()
    previous = {}
    if threading.current_thread() is threading.main_thread():
        for number in (signal.SIGINT, signal.SIGTERM):
            previous[number] = signal.signal(number, lambda *_: stop.set())
    ticks = 0
    try:
        while not stop.is_set() and (args.max_ticks is None or ticks < args.max_ticks):
            result = job.tick(now=datetime.now(timezone.utc), owner=owner, ledger=ledger,
                              sink=sink, max_batches=args.max_batches)
            # One JSON object per line: convenient for journals and supervisors.
            print(json.dumps(result, ensure_ascii=False, allow_nan=False, separators=(",", ":")), flush=True)
            ticks += 1
            if args.max_ticks is None or ticks < args.max_ticks:
                stop.wait(args.poll_seconds)
    finally:
        for number, handler in previous.items():
            signal.signal(number, handler)


def _tzdb_schedule_input(value: str, registry_path: str | None, old_source):
    if value[:4].lower() != "urt:":
        return _json_file(value)
    import base64
    import re
    from .recurrence import normalize_schedule

    norm = "urt:" + value[4:]
    if len(norm) > 90_000 or not norm.isascii() or any(x in norm for x in ("?", "#", "%", "[", "]", "\\", " ")):
        raise URTError("invalid_uri", "Expected bounded ASCII URT URI")
    if re.fullmatch(r"urt:v1:sha256:[0-9a-f]{64}\Z", norm):
        if not registry_path:
            raise URTError("unresolved_reference", "A hash reference needs an explicit local registry")
        raw_doc = Registry(registry_path, create=False).get(norm)
        if not isinstance(raw_doc, dict) or raw_doc.get("kind") != "schedule":
            raise URTError("invalid_schedule", "TZdb migration applies exclusively to kind='schedule' descriptors")
        normalized = normalize_schedule(raw_doc, tzif_source=old_source)
        if reference_uri(normalized) != norm:
            raise URTError("reference_mismatch", "Registry body does not match reference digest")
        return normalized
    if norm.startswith("urt:v1:json:"):
        encoded = norm[len("urt:v1:json:"):]
        if not encoded or not re.fullmatch(r"[A-Za-z0-9_-]+", encoded):
            raise URTError("invalid_uri", "Expected unpadded base64url")
        try:
            raw = base64.b64decode(encoded + "=" * (-len(encoded) % 4), altchars=b"-_", validate=True)
        except ValueError as exc:
            raise URTError("invalid_uri", "Invalid base64url") from exc
        if base64.urlsafe_b64encode(raw).decode("ascii").rstrip("=") != encoded:
            raise URTError("invalid_uri", "Noncanonical base64 pad bits")
        return read_json(raw)
    raise URTError("invalid_schedule", "TZdb migration requires a schedule JSON descriptor or schedule URI")


def _tzdb_command(args):
    from .tzdb_migration import diff_schedule_tzdb, load_tzif_source, plan_tzdb_cutover

    old_src = load_tzif_source(args.old_tzif)
    new_src = load_tzif_source(args.new_tzif)
    doc = _tzdb_schedule_input(args.input, args.registry, old_src)
    if args.tzdb_command == "diff":
        report = diff_schedule_tzdb(
            doc,
            old_source=old_src,
            new_source=new_src,
            after=parse_instant(args.after),
            before=parse_instant(args.before),
            limit=args.limit,
            max_scan=args.max_scan,
        )
        _emit(report, args.output)
        return
    if args.tzdb_command == "plan-cutover":
        old_binding = _json_file(args.binding) if args.binding else None
        plan = plan_tzdb_cutover(
            doc,
            old_source=old_src,
            new_source=new_src,
            cutover_at=parse_instant(args.cutover_at),
            preview_before=parse_instant(args.preview_before),
            limit=args.limit,
            max_scan=args.max_scan,
            old_binding=old_binding,
            new_binding_id=args.new_binding_id,
            materializer_state=args.materializer_state,
            new_materializer_id=args.new_materializer_id,
            ledger_path=args.ledger,
            on_pending=args.on_pending,
        )
        _emit(plan, args.output)
        return


def _ics_command(args):
    from .ics import DEFAULT_ICS_LIMITS, export_ics, ics_support_matrix, import_ics, parse_ics

    mode = args.ics_command
    if mode == "matrix":
        _emit(ics_support_matrix(), args.output)
        return
    if mode == "parse":
        raw = Path(args.input).read_bytes()
        limits = None
        if args.max_bytes is not None:
            limits = {**DEFAULT_ICS_LIMITS, "max_bytes": args.max_bytes}
        _emit(parse_ics(raw, limits=limits, strict_crlf=args.strict_crlf), args.output)
        return
    if mode == "import":
        raw = Path(args.input).read_bytes()
        limits = dict(DEFAULT_ICS_LIMITS)
        if args.max_bytes is not None:
            limits["max_bytes"] = args.max_bytes
        if args.max_scan is not None:
            limits["max_scan"] = args.max_scan
        _emit(
            import_ics(
                raw,
                recurrence_id_policy=args.recurrence_id_policy,
                limits=limits,
                strict_crlf=args.strict_crlf,
            ),
            args.output,
        )
        return
    if mode == "export":
        doc = _document(args.input, args.registry)
        rendered = export_ics(doc, uid=args.uid, summary=args.summary, prodid=args.prodid)
        if args.output:
            Path(args.output).write_text(rendered, encoding="utf-8")
        else:
            sys.stdout.write(rendered)
        return


def _recovery_command(args):
    from .recovery import (
        backup_urt_stores,
        migrate_urt_stores,
        preflight_urt_stores,
        restore_urt_stores,
        rollback_urt_stores,
    )

    mode = args.recovery_command
    if mode == "preflight":
        _emit(
            preflight_urt_stores(
                registry_path=args.registry,
                ledger_path=args.ledger,
                state_path=args.state,
                autodo_db_path=args.autodo_db,
            ),
            args.output,
        )
        return
    if mode == "backup":
        _emit(
            backup_urt_stores(
                backup_dir=args.backup_dir,
                registry_path=args.registry,
                ledger_path=args.ledger,
                state_path=args.state,
            ),
            args.output,
        )
        return
    if mode == "migrate":
        _emit(
            migrate_urt_stores(
                work_dir=args.work_dir,
                registry_path=args.registry,
                ledger_path=args.ledger,
                state_path=args.state,
            ),
            args.output,
        )
        return
    if mode == "rollback":
        _emit(
            rollback_urt_stores(
                manifest_path=args.manifest,
                registry_path=args.registry,
                ledger_path=args.ledger,
                state_path=args.state,
            ),
            args.output,
        )
        return
    if mode == "restore":
        sink = _store_sink(args.autodo_db, create=False) if args.autodo_db else None
        _emit(
            restore_urt_stores(
                manifest_path=args.manifest,
                registry_path=args.registry,
                ledger_path=args.ledger,
                state_path=args.state,
                sink=sink,
                expected_old_target_id=args.expected_old_target,
                rebind_on_identity_change=args.rebind,
            ),
            args.output,
        )
        return


def _resolver_command(args):
    from .resolver import ContentResolver, verify_signed_envelope

    if args.resolver_command == "verify":
        env = _json_file(args.envelope)
        policy = _json_file(args.trust_policy)
        now_dt = parse_instant(args.now) if args.now else None
        _emit(
            verify_signed_envelope(env, trust_policy=policy, expected_context=args.context, now=now_dt),
            args.output,
        )
        return
    if args.resolver_command == "resolve":
        policy = _json_file(args.trust_policy) if args.trust_policy else None
        reg = Registry(args.registry) if args.registry else None
        resolver = ContentResolver(
            allowed_origins=args.allowed_origin,
            max_bytes=args.max_bytes,
            timeout_seconds=args.timeout,
            cache_path=args.cache,
        )
        _emit(
            resolver.resolve(
                args.url,
                expected_reference=args.expected_reference,
                registry=reg,
                trust_policy=policy,
                expected_context=args.context,
            ),
            args.output,
        )
        return


def _supersede_command(args):
    from .supersede import execute_binding_supersede, plan_supersede_rollback, preview_binding_supersede

    sink = _store_sink(args.autodo_db, create=False)
    if args.supersede_command == "preview":
        _emit(
            preview_binding_supersede(
                ledger_path=args.ledger,
                old_binding_id=args.old_binding_id,
                new_binding=_json_file(args.new_binding),
                new_descriptor=_document(args.new_descriptor, None),
                cutoff_at=args.cutoff_at,
                sink=sink,
                old_state_path=args.old_state,
            ),
            args.output,
        )
        return
    if args.supersede_command == "plan-rollback":
        _emit(
            plan_supersede_rollback(
                ledger_path=args.ledger,
                current_binding_id=args.old_binding_id,
                rollback_binding=_json_file(args.new_binding),
                rollback_descriptor=_document(args.new_descriptor, None),
                cutoff_at=args.cutoff_at,
                sink=sink,
                current_state_path=args.old_state,
            ),
            args.output,
        )
        return
    if args.supersede_command == "execute":
        _emit(
            execute_binding_supersede(
                journal_path=args.journal,
                plan=_json_file(args.plan),
                ledger_path=args.ledger,
                sink=sink,
                now=args.now,
                owner=args.owner,
                old_state_path=args.old_state,
                expected_old_fence=args.expected_old_fence,
                new_state_path=args.new_state,
            ),
            args.output,
        )
        return


def _registration_command(args):
    from .registration import (
        build_rfc7595_registration_draft,
        evaluate_uri_scheme_name,
        render_rfc7595_markdown,
        verify_dual_implementation_conformance,
    )

    mode = args.registration_command
    if mode == "evaluate":
        _emit(evaluate_uri_scheme_name(), args.output)
        return
    if mode == "interoperability":
        _emit(
            verify_dual_implementation_conformance(
                manifest_path=args.manifest,
                tzif_bundle_path=args.tzif_bundle,
            ),
            args.output,
        )
        return
    if mode == "draft":
        interop = verify_dual_implementation_conformance() if args.with_interoperability else None
        draft = build_rfc7595_registration_draft(interop_report=interop)
        if args.markdown:
            rendered = render_rfc7595_markdown(draft)
            if args.output:
                Path(args.output).write_text(rendered, encoding="utf-8")
            else:
                sys.stdout.write(rendered)
        else:
            _emit(draft, args.output)
        return


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "materializer":
            _materializer_command(args)
            return 0
        if args.command == "tzdb":
            _tzdb_command(args)
            return 0
        if args.command == "ics":
            _ics_command(args)
            return 0
        if args.command == "recovery":
            _recovery_command(args)
            return 0
        if args.command == "resolver":
            _resolver_command(args)
            return 0
        if args.command == "supersede":
            _supersede_command(args)
            return 0
        if args.command == "registration":
            _registration_command(args)
            return 0
        if args.command == "autodo" and args.mode in {"identity", "upgrade-target"}:
            if args.mode == "identity":
                sink = _store_sink(args.autodo_db, create=False)
                _emit({"target_id": sink.target_id, "identity": sink.store.identity(),
                       "legacy_path_target_id": sink.legacy_path_target_id})
            else:
                _separate_paths(args.ledger, args.autodo_db)
                if not Path(args.ledger).is_file():
                    raise URTError("ledger_missing", "Target upgrade requires an existing delivery ledger")
                from .autodo import DeliveryLedger
                sink = _store_sink(args.autodo_db, create=False)
                _emit(DeliveryLedger(args.ledger).upgrade_target(
                    args.binding_id, expected_old_target=args.expected_old_target, sink=sink))
            return 0
        if args.command == "schedule":
            if args.tzif:
                from .recurrence import normalize_schedule
                from .tzdb_migration import load_tzif_source

                src = load_tzif_source(args.tzif)
                candidate = {
                    "urt": "1",
                    "kind": "schedule",
                    "dtstart": args.dtstart,
                    "tzid": args.tzid,
                    "tzdb": src.zone_metadata(args.tzid),
                    "rrule": args.rrule,
                }
                if args.exclude:
                    candidate["exdates"] = list(args.exclude)
                _emit(normalize_schedule(candidate, tzif_source=src), args.output)
            else:
                _emit(make_schedule(args.dtstart, args.tzid, args.rrule, args.exclude), args.output)
            return 0
        if args.command == "anchor":
            _emit(Registry(args.registry).put_anchor(args.id, args.at, evidence=args.evidence))
            return 0
        if args.command == "relate":
            _emit({"relation": relate(_document(args.left, args.registry), _document(args.right, args.registry))})
            return 0
        doc = _document(args.input, args.registry)
        if args.command == "validate":
            _emit({"valid": True, "reference": reference_uri(doc), "document": doc})
        elif args.command == "encode":
            _emit(to_uri(doc, inline=args.inline))
        elif args.command == "register":
            if not args.registry:
                raise URTError("registry_required", "register requires an explicit --registry path")
            _emit({"reference": Registry(args.registry).put(doc)})
        elif args.command == "expand":
            rows = expand(doc, after=parse_instant(args.after), before=parse_instant(args.before),
                          limit=args.limit, max_scan=args.max_scan, anchors=_anchors(doc, args.registry))
            _emit({"reference": reference_uri(doc), "complete": True, "occurrences": [r.as_dict() for r in rows]})
        elif args.command == "contains":
            _emit({"contains": contains(doc, parse_instant(args.at), anchors=_anchors(doc, args.registry))})
        elif args.command == "link":
            _emit(bind_resource(args.resource, doc, relation=args.relation))
        elif args.command == "binding":
            from .autodo import normalize_binding
            value = {"schema": "urt.autodo-binding/v1", "id": args.id, "reference": reference_uri(doc),
                     "goal_template": _json_file(args.template),
                     "misfire": {"policy": args.misfire, "grace": args.grace, "max_catch_up": args.max_catch_up}}
            if args.window is not None:
                value["window"] = args.window
            _emit(normalize_binding(value, doc), args.output)
        elif args.command == "autodo":
            from .autodo import plan_goals, DeliveryLedger
            binding = _json_file(args.binding)
            params = {"after": parse_instant(args.after), "before": parse_instant(args.before),
                      "now": parse_instant(args.now), "limit": args.limit, "max_scan": args.max_scan,
                      "anchors": _anchors(doc, args.registry)}
            plan = plan_goals(binding, doc, **params)  # All validation before state/SDK construction.
            if args.mode == "plan":
                _emit({"mode": "plan", "state_mutated": False, "autodo_imported": False, "plan": plan})
            else:
                _separate_paths(args.ledger, args.autodo_db)
                sink = _store_sink(args.autodo_db, legacy_path_identity=args.legacy_path_identity)
                ledger = DeliveryLedger(args.ledger)
                _emit(ledger.materialize(binding, doc, sink=sink, **params))
        return 0
    except URTError as exc:
        print(json.dumps({"ok": False, "code": exc.code, "message": exc.message}, ensure_ascii=False), file=sys.stderr)
        return 2
    except (OSError, UnicodeError) as exc:
        print(json.dumps({"ok": False, "code": "io_error", "message": str(exc)}, ensure_ascii=False), file=sys.stderr)
        return 2


if __name__ == "__main__":
    raise SystemExit(main())
