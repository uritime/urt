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


def main(argv=None) -> int:
    args = parser().parse_args(argv)
    try:
        if args.command == "materializer":
            _materializer_command(args)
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
