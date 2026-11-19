"""Tests for multi-version TZif loading, bounded horizon diff, and read-only cutover planning (URT-004)."""

from __future__ import annotations

import hashlib
import json
import os
from contextlib import closing
import sqlite3
import subprocess
import sys
import threading
import unittest
from copy import deepcopy
from datetime import datetime, timedelta, timezone
from pathlib import Path
from tempfile import TemporaryDirectory
from unittest.mock import patch
from zoneinfo import TZPATH as GLOBAL_TZPATH

from uritime_urt.autodo import DeliveryLedger, StoreSink
from uritime_urt.canonical import canonical_bytes, reference_uri
from uritime_urt.errors import URTError
from uritime_urt.materializer import Materializer
from uritime_urt.recurrence import expand_schedule, normalize_schedule, zone_metadata
from uritime_urt.timeutil import format_instant, parse_instant
from uritime_urt.tzdb_migration import (
    build_tzif_v2_bytes,
    diff_schedule_tzdb,
    load_tzif_source,
    migrate_schedule_descriptor,
    plan_tzdb_cutover,
)


UTC = timezone.utc
PROJECT = Path(__file__).resolve().parents[1]
VECTORS = PROJECT / "tests" / "vectors"
BUNDLE_2026F = VECTORS / "tzif-2026f.json"
BUNDLE_SYN_BASE = VECTORS / "tzif-synthetic-baseline.json"
BUNDLE_SYN_CUT = VECTORS / "tzif-synthetic-cutover.json"
AUTODO_SOURCE = os.environ.get("AUTODO_SOURCE")

TEMPLATE = {
    "objective": "Uruchom zaplanowane zadanie bez zmiany historii.",
    "input": {"job": "tzdb-migration-check"},
    "success": {"path": "/ok", "equals": True},
    "allowed_operations": ["clock.tick"],
}


class _Crash(BaseException):
    """Simulated abrupt worker death without exception cleanup."""


class _IdempotentSink:
    def __init__(self, target_id: str = "test:tzdb-store-v1") -> None:
        self.target_id = target_id
        self.goals: dict[str, dict] = {}
        self.calls: list[str] = []
        self.before_create = None
        self.after_create = None
        self.lock = threading.Lock()

    def create_goal(self, spec, *, now):
        with self.lock:
            self.calls.append(spec["id"])
            call_num = len(self.calls)
        if self.before_create:
            self.before_create(call_num, spec)
        with self.lock:
            existing = self.goals.get(spec["id"])
            if existing is not None and canonical_bytes(existing["spec"]) != canonical_bytes(spec):
                raise ValueError("Immutable goal conflict")
            self.goals.setdefault(
                spec["id"],
                {"id": spec["id"], "spec": deepcopy(spec), "status": "scheduled", "revision": 1},
            )
            receipt = deepcopy(self.goals[spec["id"]])
        if self.after_create:
            self.after_create(call_num, spec)
        return receipt

    def get_goal(self, goal_id: str):
        with self.lock:
            return deepcopy(self.goals[goal_id])


def _schedule_doc(src, *, dtstart: str, tzid: str, rrule: str, exdates: list[str] | None = None) -> dict:
    doc: dict = {
        "urt": "1",
        "kind": "schedule",
        "dtstart": dtstart,
        "tzid": tzid,
        "tzdb": src.zone_metadata(tzid),
        "rrule": rrule,
    }
    if exdates:
        doc["exdates"] = exdates
    return normalize_schedule(doc, tzif_source=src)


def _binding_doc(binding_id: str, schedule_doc: dict, *, policy: str = "catch_up", window: str = "PT3600S") -> dict:
    return {
        "schema": "urt.autodo-binding/v1",
        "id": binding_id,
        "reference": reference_uri(schedule_doc),
        "window": window,
        "goal_template": deepcopy(TEMPLATE),
        "misfire": {"policy": policy, "grace": "PT0S", "max_catch_up": 100},
    }


def _materializer_cfg(
    mat_id: str, schedule_doc: dict, binding_doc: dict, *, target_id: str, start: str, lookahead_seconds: int = 86400
) -> dict:
    return {
        "schema": "urt.materializer/v1",
        "id": mat_id,
        "descriptor": schedule_doc,
        "binding": binding_doc,
        "target_id": target_id,
        "start": start,
        "batch_seconds": 86400,
        "lookahead_seconds": lookahead_seconds,
        "limit": 100,
        "max_scan": 100000,
        "max_batches": 20,
        "lease_seconds": 30,
    }


class TzdbMigrationTests(unittest.TestCase):
    def setUp(self) -> None:
        self.tmp = TemporaryDirectory(prefix="urt-tzdb-")
        self.addCleanup(self.tmp.cleanup)
        self.base = Path(self.tmp.name)
        self.src_2026f = load_tzif_source(BUNDLE_2026F)
        self.src_base = load_tzif_source(BUNDLE_SYN_BASE)
        self.src_cut = load_tzif_source(BUNDLE_SYN_CUT)

    def assert_error(self, code: str, fn, *args, **kwargs):
        with self.assertRaises(URTError) as raised:
            fn(*args, **kwargs)
        self.assertEqual(raised.exception.code, code)
        return raised.exception

    def _run_cli(self, *args: str, stdin: str | None = None, forbid_sdk: bool = True, autodo_source: Path | None = None):
        env = os.environ.copy()
        env.update({"TZ": "Pacific/Kiritimati", "TZDIR": "/nonexistent", "TZPATH": "/nonexistent", "LC_ALL": "C"})
        paths = [str(PROJECT / "src")]
        if forbid_sdk:
            guard = self.base / "forbid-sdk"
            pkg = guard / "subactor_autonomy"
            pkg.mkdir(parents=True, exist_ok=True)
            (pkg / "__init__.py").write_text("raise RuntimeError('Autodo SDK forbidden')\n", encoding="utf-8")
            paths.append(str(guard))
        if autodo_source is not None:
            paths.append(str(autodo_source.resolve() / "src"))
        env["PYTHONPATH"] = os.pathsep.join(paths)
        env["PYTHONDONTWRITEBYTECODE"] = "1"
        return subprocess.run(
            [sys.executable, "-m", "uritime_urt", *map(str, args)],
            input=stdin,
            text=True,
            encoding="utf-8",
            capture_output=True,
            cwd=self.base,
            env=env,
            timeout=30,
            check=False,
        )

    def test_two_versions_and_directory_source_coexist_without_changing_tzpath_under_hostile_env(self):
        before_tzpath = tuple(GLOBAL_TZPATH)
        tzdir = self.base / "dir-tzif"
        (tzdir / "Synthetic").mkdir(parents=True)
        raw_alt = build_tzif_v2_bytes(types=[(10800, False, "SYNA")], transitions=[], posix_tz="SYNA-3")
        (tzdir / "Synthetic" / "Offset").write_bytes(raw_alt)
        (tzdir / "tzif-manifest.json").write_text(
            json.dumps({
                "schema": "urt.tzif-directory/v1",
                "iana": "2097c",
                "zones": {
                    "Synthetic/Offset": {
                        "path": "Synthetic/Offset",
                        "sha256": hashlib.sha256(raw_alt).hexdigest(),
                        "size_bytes": len(raw_alt),
                    }
                },
            }),
            encoding="utf-8",
        )
        src_dir = load_tzif_source(tzdir)

        with patch.dict(os.environ, {"TZ": "Pacific/Kiritimati", "TZDIR": "/nonexistent", "TZPATH": "/nonexistent", "LC_ALL": "C"}):
            doc_base = _schedule_doc(self.src_base, dtstart="2026-05-12T02:30:00", tzid="Synthetic/Offset", rrule="FREQ=DAILY;COUNT=1")
            doc_cut = _schedule_doc(self.src_cut, dtstart="2026-05-12T02:30:00", tzid="Synthetic/Offset", rrule="FREQ=DAILY;COUNT=1")
            doc_dir = _schedule_doc(src_dir, dtstart="2026-05-12T02:30:00", tzid="Synthetic/Offset", rrule="FREQ=DAILY;COUNT=1")
            doc_war = _schedule_doc(self.src_2026f, dtstart="2026-03-28T02:30:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY;COUNT=1")

            r_base = expand_schedule(doc_base, after=parse_instant("2026-05-11T00:00:00Z"), before=parse_instant("2026-05-13T00:00:00Z"), limit=10, max_scan=100, tzif_source=self.src_base)
            r_cut = expand_schedule(doc_cut, after=parse_instant("2026-05-11T00:00:00Z"), before=parse_instant("2026-05-13T00:00:00Z"), limit=10, max_scan=100, tzif_source=self.src_cut)
            r_dir = expand_schedule(doc_dir, after=parse_instant("2026-05-11T00:00:00Z"), before=parse_instant("2026-05-13T00:00:00Z"), limit=10, max_scan=100, tzif_source=src_dir)
            r_war = expand_schedule(doc_war, after=parse_instant("2026-03-28T00:00:00Z"), before=parse_instant("2026-03-29T00:00:00Z"), limit=10, max_scan=100, tzif_source=self.src_2026f)

            self.assertEqual(format_instant(r_base[0][0]), "2026-05-12T01:30:00Z")
            self.assertEqual(format_instant(r_cut[0][0]), "2026-05-12T00:00:00Z")
            self.assertEqual(format_instant(r_dir[0][0]), "2026-05-11T23:30:00Z")
            self.assertEqual(format_instant(r_war[0][0]), "2026-03-28T01:30:00Z")

            # Hash/version mismatch fails closed without falling back to another source or wheel
            self.assert_error("tzdb_mismatch", expand_schedule, doc_base, after=parse_instant("2026-05-11T00:00:00Z"), before=parse_instant("2026-05-13T00:00:00Z"), limit=10, max_scan=100, tzif_source=self.src_cut)
            self.assert_error("timezone_unavailable", self.src_base.load_zone, "Europe/Warsaw")

        self.assertEqual(tuple(GLOBAL_TZPATH), before_tzpath)

    def test_missing_tampered_and_symlinked_tzif_sources_rejected(self):
        self.assert_error("tzdb_source_missing", load_tzif_source, self.base / "missing.json")
        tampered = json.loads(BUNDLE_SYN_BASE.read_text(encoding="utf-8"))
        tampered["zones"]["Synthetic/Offset"]["sha256"] = "0" * 64
        bad_json = self.base / "tampered.json"
        bad_json.write_text(json.dumps(tampered), encoding="utf-8")
        self.assert_error("tzdb_hash_mismatch", load_tzif_source, bad_json)

        link = self.base / "link-bundle.json"
        link.symlink_to(BUNDLE_SYN_BASE)
        self.assert_error("invalid_tzdb_source", load_tzif_source, link)

    def test_synthetic_controlled_offset_jump_gap_and_fold_diff(self):
        doc = _schedule_doc(self.src_base, dtstart="2026-05-09T02:30:00", tzid="Synthetic/Offset", rrule="FREQ=DAILY")
        after = parse_instant("2026-05-09T00:00:00Z")
        before = parse_instant("2026-05-22T00:00:00Z")
        diff_a = diff_schedule_tzdb(doc, old_source=self.src_base, new_source=self.src_cut, after=after, before=before)
        diff_b = diff_schedule_tzdb(doc, old_source=self.src_base, new_source=self.src_cut, after=after, before=before)

        self.assertEqual(diff_a, diff_b)
        self.assertEqual(diff_a["diff_digest"], diff_b["diff_digest"])
        self.assertIs(diff_a["complete"], True)
        self.assertIs(diff_a["state_mutated"], False)
        self.assertEqual(diff_a["goals_submitted"], 0)
        self.assertNotEqual(diff_a["old_reference"], diff_a["new_reference"])
        self.assertEqual(diff_a["old_source"], self.src_base.zone_info_bytes("Synthetic/Offset"))
        self.assertEqual(diff_a["new_source"], self.src_cut.zone_info_bytes("Synthetic/Offset"))

        self.assertEqual(diff_a["counts"], {"old": 13, "new": 12, "unchanged": 1, "shifted": 11, "added": 0, "removed": 1})
        self.assertEqual(diff_a["unchanged"][0]["nominal"], "2026-05-09T02:30:00")
        self.assertEqual(diff_a["removed"], [{
            **diff_a["removed"][0],
            "nominal": "2026-05-10T02:30:00",
            "old_due": "2026-05-10T01:30:00Z",
            "cause": "dst_gap_created",
        }])
        by_nom = {row["nominal"]: row for row in diff_a["shifted"]}
        self.assertEqual(by_nom["2026-05-11T02:30:00"]["delta_seconds"], -5400)
        self.assertEqual(by_nom["2026-05-11T02:30:00"]["cause"], "standard_offset_changed")
        self.assertEqual(by_nom["2026-05-20T02:30:00"]["new_local"]["status"], "fold")
        self.assertEqual(by_nom["2026-05-20T02:30:00"]["new_local"]["branch_offsets_seconds"], [9000, 5400])
        self.assertEqual(by_nom["2026-05-20T02:30:00"]["delta_seconds"], -5400)
        self.assertEqual(by_nom["2026-05-21T02:30:00"]["delta_seconds"], -1800)

    def test_warsaw_lord_howe_and_apia_diff_vectors_with_real_2026f_bytes(self):
        # Verify tests/vectors/tzif-2026f.json actual SHA-256 matches installed wheel metadata for those zones
        for zone in ("Europe/Warsaw", "Australia/Lord_Howe", "Pacific/Apia"):
            self.assertEqual(self.src_2026f.zone_metadata(zone), zone_metadata(zone))

        # 1. Europe/Warsaw: unchanged + gap_resolved (added) + shifted + gap_created (removed)
        war_doc = _schedule_doc(self.src_2026f, dtstart="2026-03-28T02:30:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY")
        war_diff = diff_schedule_tzdb(
            war_doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            after=parse_instant("2026-03-28T00:00:00Z"),
            before=parse_instant("2026-04-07T00:00:00Z"),
        )
        self.assertEqual(war_diff["counts"], {"old": 9, "new": 9, "unchanged": 2, "shifted": 6, "added": 1, "removed": 1})
        self.assertEqual(war_diff["added"][0]["nominal"], "2026-03-29T02:30:00")
        self.assertEqual(war_diff["added"][0]["cause"], "dst_gap_resolved")
        self.assertEqual(war_diff["removed"][0]["nominal"], "2026-04-05T02:30:00")
        self.assertEqual(war_diff["removed"][0]["cause"], "dst_gap_created")
        self.assertTrue(all(row["delta_seconds"] == 3600 and row["cause"] == "dst_transition_changed" for row in war_diff["shifted"]))

        # 2. Australia/Lord_Howe: 30-minute DST shift (-1800s) + fold->normal diagnostic on 2026-04-05T01:30:00
        lh_fold_doc = _schedule_doc(self.src_2026f, dtstart="2026-04-04T01:30:00", tzid="Australia/Lord_Howe", rrule="FREQ=DAILY")
        lh_fold_diff = diff_schedule_tzdb(
            lh_fold_doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            after=parse_instant("2026-04-03T12:00:00Z"),
            before=parse_instant("2026-04-07T12:00:00Z"),
        )
        by_nom_lh = {r["nominal"]: r for r in lh_fold_diff["unchanged"]}
        self.assertEqual(by_nom_lh["2026-04-05T01:30:00"]["old_local"]["status"], "fold")
        self.assertEqual(by_nom_lh["2026-04-05T01:30:00"]["new_local"]["status"], "normal")
        self.assertEqual(lh_fold_diff["shifted"][0]["nominal"], "2026-04-06T01:30:00")
        self.assertEqual(lh_fold_diff["shifted"][0]["delta_seconds"], -1800)
        self.assertEqual(lh_fold_diff["shifted"][0]["cause"], "dst_transition_changed")

        # 3. Pacific/Apia: standard offset shift (-3600s), standard-offset gap (2026-06-01),
        # and shifted_into_horizon (2026-06-03T13:30+14:00 -> 2026-06-02T23:30:00Z)
        apia_doc = _schedule_doc(self.src_2026f, dtstart="2026-05-31T13:30:00", tzid="Pacific/Apia", rrule="FREQ=DAILY")
        apia_diff = diff_schedule_tzdb(
            apia_doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            after=parse_instant("2026-05-31T00:00:00Z"),
            before=parse_instant("2026-06-03T00:00:00Z"),
        )
        self.assertEqual(apia_diff["counts"], {"old": 3, "new": 3, "unchanged": 1, "shifted": 1, "added": 1, "removed": 1})
        self.assertEqual(apia_diff["removed"][0]["nominal"], "2026-06-01T13:30:00")
        self.assertEqual(apia_diff["removed"][0]["cause"], "dst_gap_created")
        self.assertEqual(apia_diff["added"][0]["nominal"], "2026-06-03T13:30:00")
        self.assertEqual(apia_diff["added"][0]["new_due"], "2026-06-02T23:30:00Z")
        self.assertEqual(apia_diff["added"][0]["cause"], "shifted_into_horizon")
        self.assertEqual(apia_diff["shifted"][0]["delta_seconds"], -3600)
        self.assertEqual(apia_diff["shifted"][0]["cause"], "standard_offset_changed")

    def test_diff_budget_and_migration_profile_rejections(self):
        doc = _schedule_doc(self.src_2026f, dtstart="2026-03-28T02:30:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY")
        self.assert_error(
            "occurrence_limit",
            diff_schedule_tzdb,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            after=parse_instant("2026-03-28T00:00:00Z"),
            before=parse_instant("2026-04-07T00:00:00Z"),
            limit=3,
        )
        self.assert_error(
            "scan_limit",
            diff_schedule_tzdb,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            after=parse_instant("2026-03-28T00:00:00Z"),
            before=parse_instant("2026-04-07T00:00:00Z"),
            max_scan=2,
        )
        self.assert_error(
            "invalid_schedule",
            diff_schedule_tzdb,
            {"urt": "1", "kind": "instant", "at": "2026-03-28T00:00:00Z"},
            old_source=self.src_2026f,
            new_source=self.src_cut,
            after=parse_instant("2026-03-28T00:00:00Z"),
            before=parse_instant("2026-04-07T00:00:00Z"),
        )
        # DTSTART that becomes a gap under new_source fails closed
        gap_dtstart_doc = _schedule_doc(self.src_2026f, dtstart="2026-04-05T02:30:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY")
        self.assert_error(
            "invalid_schedule",
            migrate_schedule_descriptor,
            gap_dtstart_doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
        )

    def test_materializer_active_batch_and_unconfirmed_delivery_control_cutover(self):
        doc = _schedule_doc(self.src_2026f, dtstart="2026-03-28T09:00:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY")
        binding = _binding_doc("war-bind-v1", doc)
        t0 = "2026-03-28T00:00:00Z"
        cfg = _materializer_cfg("war-mat-v1", doc, binding, target_id="test:tzdb-store-v1", start=t0)
        state_path = self.base / "mat-state.sqlite"
        ledger = DeliveryLedger(self.base / "ledger.sqlite")
        sink = _IdempotentSink()
        mat = Materializer(state_path, cfg)

        # Clean batch [2026-03-28T00:00:00Z, 2026-03-29T00:00:00Z)
        mat.tick(now=parse_instant("2026-03-28T08:05:00Z"), owner="worker-a", ledger=ledger, sink=sink, max_batches=1)
        self.assertEqual(len(sink.calls), 1)
        calls_before_plan = len(sink.calls)

        # Reject cutover before committed cursor
        self.assert_error(
            "cutover_before_cursor",
            plan_tzdb_cutover,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-28T12:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="war-bind-v2",
            materializer_state=state_path,
            new_materializer_id="war-mat-v2",
        )
        # Reject duplicate binding/materializer IDs
        self.assert_error(
            "binding_id_conflict",
            plan_tzdb_cutover,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-29T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="war-bind-v1",
            materializer_state=state_path,
            new_materializer_id="war-mat-v2",
        )
        self.assert_error(
            "materializer_id_conflict",
            plan_tzdb_cutover,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-29T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="war-bind-v2",
            materializer_state=state_path,
            new_materializer_id="war-mat-v1",
        )

        # Crash before ledger creates a durable active/pending batch [2026-03-29, 2026-03-30)
        with patch.object(ledger, "materialize", side_effect=_Crash("pending batch")):
            with self.assertRaises(_Crash):
                mat.tick(now=parse_instant("2026-03-29T07:05:00Z"), owner="worker-a", ledger=ledger, sink=sink, max_batches=1)

        self.assert_error(
            "cutover_pending_batch",
            plan_tzdb_cutover,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-30T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="war-bind-v2",
            materializer_state=state_path,
            new_materializer_id="war-mat-v2",
        )
        self.assert_error(
            "cutover_horizon_overlap",
            plan_tzdb_cutover,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-29T12:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="war-bind-v2",
            materializer_state=state_path,
            new_materializer_id="war-mat-v2",
            on_pending="defer_after_active",
        )
        deferred = plan_tzdb_cutover(
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-30T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="war-bind-v2",
            materializer_state=state_path,
            new_materializer_id="war-mat-v2",
            on_pending="defer_after_active",
        )
        self.assertIs(deferred["pending_resolution"]["deferred_after_active"], True)
        self.assertEqual(deferred["goals_submitted"], 0)
        self.assertEqual(len(sink.calls), calls_before_plan)

        # Crash AFTER target create -> unconfirmed delivery MUST always block cutover until recovered
        sink.after_create = lambda *_: (_ for _ in ()).throw(_Crash("reply lost"))
        with self.assertRaises(_Crash):
            mat.tick(now=parse_instant("2026-03-29T07:06:00Z"), owner="worker-a", ledger=ledger, sink=sink, max_batches=1)
        sink.after_create = None
        self.assert_error(
            "cutover_unconfirmed_delivery",
            plan_tzdb_cutover,
            doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-30T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="war-bind-v2",
            materializer_state=state_path,
            new_materializer_id="war-mat-v2",
            on_pending="defer_after_active",
        )

    def test_end_to_end_cutover_and_forward_revision_rollback_preserve_historical_ids_and_receipts(self):
        v1_doc = _schedule_doc(self.src_2026f, dtstart="2026-03-27T09:00:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY")
        v1_binding = _binding_doc("war-v1", v1_doc)
        v1_cfg = _materializer_cfg("mat-v1", v1_doc, v1_binding, target_id="test:tzdb-store-v1", start="2026-03-27T00:00:00Z")
        mat_v1_state = self.base / "mat-v1.sqlite"
        ledger_path = self.base / "shared-ledger.sqlite"
        ledger = DeliveryLedger(ledger_path)
        sink = _IdempotentSink()

        mat_v1 = Materializer(mat_v1_state, v1_cfg)
        tick_v1 = mat_v1.tick(now=parse_instant("2026-03-27T08:05:00Z"), owner="worker-v1", ledger=ledger, sink=sink, max_batches=1)
        self.assertEqual(tick_v1["completed_batches"], 1)
        self.assertEqual(len(sink.goals), 1)
        v1_deliveries_snapshot = deepcopy(ledger.deliveries())
        v1_goals_snapshot = deepcopy(sink.goals)
        v1_call_count = len(sink.calls)

        # Forward cutover plan v1 (2026f) -> v2 (2099z) at 2026-03-28T00:00:00Z
        cutover_plan = plan_tzdb_cutover(
            v1_doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-28T00:00:00Z"),
            preview_before=parse_instant("2026-04-06T00:00:00Z"),
            new_binding_id="war-v2",
            materializer_state=mat_v1_state,
            new_materializer_id="mat-v2",
            ledger_path=ledger_path,
        )
        self.assertEqual(len(sink.calls), v1_call_count)  # Preview submitted zero goals
        self.assertEqual(cutover_plan["ledger_summary"]["acknowledged_preserved"], 1)
        self.assertEqual(cutover_plan["rollback_contract"]["strategy"], "forward_revision")
        self.assertIs(cutover_plan["rollback_contract"]["rewrites_historical_occurrences_or_receipts"], False)

        # Plan forward rollback v2 (2099z) -> v3 (2026f) starting at 2026-03-30T00:00:00Z
        v2_doc = cutover_plan["new_descriptor"]
        v2_binding = cutover_plan["new_binding"]
        rollback_plan = plan_tzdb_cutover(
            v2_doc,
            old_source=self.src_cut,
            new_source=self.src_2026f,
            cutover_at=parse_instant("2026-03-30T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            old_binding=v2_binding,
            new_binding_id="war-v3-rollback",
        )
        self.assertEqual(len(sink.calls), v1_call_count)  # Zero goals from rollback preview either
        self.assertEqual(rollback_plan["new_reference"], reference_uri(v1_doc))

        # Execute forward rollback revision mat-v3 starting at 2026-03-30T00:00:00Z on SAME ledger & sink
        v3_cfg = _materializer_cfg(
            "mat-v3-rollback",
            rollback_plan["new_descriptor"],
            rollback_plan["new_binding"],
            target_id="test:tzdb-store-v1",
            start="2026-03-30T00:00:00Z",
        )
        mat_v3 = Materializer(self.base / "mat-v3.sqlite", v3_cfg)
        tick_v3 = mat_v3.tick(now=parse_instant("2026-03-30T07:05:00Z"), owner="worker-v3", ledger=ledger, sink=sink, max_batches=1)
        self.assertEqual(tick_v3["completed_batches"], 1)

        # Historical v1 ledger rows & receipts remain byte-for-byte untouched
        v1_after = [row for row in ledger.deliveries() if row["binding_id"] == "war-v1"]
        self.assertEqual(v1_after, v1_deliveries_snapshot)
        for gid, goal_record in v1_goals_snapshot.items():
            self.assertEqual(sink.goals[gid], goal_record)

        v3_rows = [row for row in ledger.deliveries() if row["binding_id"] == "war-v3-rollback"]
        self.assertEqual(len(v3_rows), 1)
        self.assertEqual(v3_rows[0]["due"], "2026-03-30T07:00:00Z")
        self.assertEqual(v3_rows[0]["status"], "acknowledged")
        self.assertNotEqual(v3_rows[0]["goal_id"], v1_deliveries_snapshot[0]["goal_id"])

    def test_cli_tzdb_diff_plan_cutover_and_failure_no_output_write(self):
        sched_path = self.base / "syn.json"
        res_sched = self._run_cli(
            "schedule",
            "--dtstart", "2026-05-09T02:30:00",
            "--tzid", "Synthetic/Offset",
            "--rrule", "FREQ=DAILY",
            "--tzif", str(BUNDLE_SYN_BASE),
            "--output", str(sched_path),
        )
        self.assertEqual(res_sched.returncode, 0, res_sched.stderr)
        doc = json.loads(sched_path.read_text(encoding="utf-8"))
        self.assertEqual(doc["tzdb"]["iana"], "2098a")

        res_diff = self._run_cli(
            "tzdb", "diff", str(sched_path),
            "--old-tzif", str(BUNDLE_SYN_BASE),
            "--new-tzif", str(BUNDLE_SYN_CUT),
            "--after", "2026-05-09T00:00:00Z",
            "--before", "2026-05-13T00:00:00Z",
        )
        self.assertEqual(res_diff.returncode, 0, res_diff.stderr)
        diff_json = json.loads(res_diff.stdout)
        self.assertEqual(diff_json["counts"], {"old": 4, "new": 3, "unchanged": 1, "shifted": 2, "added": 0, "removed": 1})

        # Create read-only materializer state & ledger on 2026f and verify CLI does not modify DB bytes
        war_doc = _schedule_doc(self.src_2026f, dtstart="2026-03-28T02:30:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY")
        war_path = self.base / "war.json"
        war_path.write_text(json.dumps(war_doc), encoding="utf-8")
        binding_v1 = _binding_doc("cli-bind-v1", war_doc)
        cfg_v1 = _materializer_cfg("cli-mat-v1", war_doc, binding_v1, target_id="test:tzdb-store-v1", start="2026-03-28T00:00:00Z")
        mat_path = self.base / "cli-mat.sqlite"
        ledger_path = self.base / "cli-ledger.sqlite"
        ledger = DeliveryLedger(ledger_path)
        sink = _IdempotentSink()
        Materializer(mat_path, cfg_v1).tick(now=parse_instant("2026-03-28T01:35:00Z"), owner="cli-test", ledger=ledger, sink=sink, max_batches=1)
        mat_sha = hashlib.sha256(mat_path.read_bytes()).hexdigest()
        ledger_sha = hashlib.sha256(ledger_path.read_bytes()).hexdigest()

        cutover_out = self.base / "cutover-plan.json"
        res_plan = self._run_cli(
            "tzdb", "plan-cutover", str(war_path),
            "--old-tzif", str(BUNDLE_2026F),
            "--new-tzif", str(BUNDLE_SYN_CUT),
            "--cutover-at", "2026-03-29T00:00:00Z",
            "--preview-before", "2026-04-02T00:00:00Z",
            "--materializer-state", str(mat_path),
            "--new-binding-id", "cli-bind-v2",
            "--new-materializer-id", "cli-mat-v2",
            "--output", str(cutover_out),
        )
        self.assertEqual(res_plan.returncode, 0, res_plan.stderr)
        plan_json = json.loads(cutover_out.read_text(encoding="utf-8"))
        self.assertIs(plan_json["state_mutated"], False)
        self.assertIs(plan_json["autodo_imported"], False)
        self.assertEqual(hashlib.sha256(mat_path.read_bytes()).hexdigest(), mat_sha)
        self.assertEqual(hashlib.sha256(ledger_path.read_bytes()).hexdigest(), ledger_sha)

        # Tampered bundle or bad cutover rejects before writing --output
        tampered = json.loads(BUNDLE_2026F.read_text(encoding="utf-8"))
        tampered["zones"]["Europe/Warsaw"]["sha256"] = "0" * 64
        bad_bundle = self.base / "bad-2026f.json"
        bad_bundle.write_text(json.dumps(tampered), encoding="utf-8")
        never_written = self.base / "should-not-exist.json"
        res_fail = self._run_cli(
            "tzdb", "plan-cutover", str(war_path),
            "--old-tzif", str(bad_bundle),
            "--new-tzif", str(BUNDLE_SYN_CUT),
            "--cutover-at", "2026-03-29T00:00:00Z",
            "--preview-before", "2026-04-02T00:00:00Z",
            "--output", str(never_written),
        )
        self.assertEqual(res_fail.returncode, 2)
        self.assertEqual(json.loads(res_fail.stderr)["code"], "tzdb_hash_mismatch")
        self.assertFalse(never_written.exists())

    @unittest.skipUnless(AUTODO_SOURCE, "Set AUTODO_SOURCE for real Autodo Store cutover/rollback check")
    def test_real_autodo_store_preserves_historical_goals_on_forward_rollback(self):
        source = Path(AUTODO_SOURCE).resolve()
        sys.path.insert(0, str(source / "src"))
        from subactor_autonomy.store import Store

        autodo_db = self.base / "autodo.sqlite"
        store = Store(autodo_db)
        sink = StoreSink(store)

        v1_doc = _schedule_doc(self.src_2026f, dtstart="2026-03-27T09:00:00", tzid="Europe/Warsaw", rrule="FREQ=DAILY")
        v1_binding = _binding_doc("real-war-v1", v1_doc)
        v1_cfg = _materializer_cfg("real-mat-v1", v1_doc, v1_binding, target_id=sink.target_id, start="2026-03-27T00:00:00Z")
        ledger_path = self.base / "real-ledger.sqlite"
        ledger = DeliveryLedger(ledger_path)
        mat_v1_path = self.base / "real-mat-v1.sqlite"

        Materializer(mat_v1_path, v1_cfg).tick(now=parse_instant("2026-03-27T08:05:00Z"), owner="real-w1", ledger=ledger, sink=sink, max_batches=1)
        v1_rows_before = ledger.deliveries("real-war-v1")
        self.assertEqual(len(v1_rows_before), 1)
        v1_goal_id = v1_rows_before[0]["goal_id"]
        v1_goal_before = sink.get_goal(v1_goal_id)

        cutover = plan_tzdb_cutover(
            v1_doc,
            old_source=self.src_2026f,
            new_source=self.src_cut,
            cutover_at=parse_instant("2026-03-28T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            new_binding_id="real-war-v2",
            materializer_state=mat_v1_path,
            new_materializer_id="real-mat-v2",
            ledger_path=ledger_path,
        )
        rollback = plan_tzdb_cutover(
            cutover["new_descriptor"],
            old_source=self.src_cut,
            new_source=self.src_2026f,
            cutover_at=parse_instant("2026-03-30T00:00:00Z"),
            preview_before=parse_instant("2026-04-02T00:00:00Z"),
            old_binding=cutover["new_binding"],
            new_binding_id="real-war-v3",
        )

        # Neither plan submission created any goal in real Store
        with closing(sqlite3.connect(autodo_db.as_uri() + "?mode=ro", uri=True)) as db, db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM goals").fetchone()[0], 1)

        v3_cfg = _materializer_cfg(
            "real-mat-v3",
            rollback["new_descriptor"],
            rollback["new_binding"],
            target_id=sink.target_id,
            start="2026-03-30T00:00:00Z",
        )
        Materializer(self.base / "real-mat-v3.sqlite", v3_cfg).tick(
            now=parse_instant("2026-03-30T07:05:00Z"), owner="real-w3", ledger=ledger, sink=sink, max_batches=1
        )

        self.assertEqual(ledger.deliveries("real-war-v1"), v1_rows_before)
        self.assertEqual(sink.get_goal(v1_goal_id), v1_goal_before)
        self.assertEqual(len(ledger.deliveries("real-war-v3")), 1)
        with closing(sqlite3.connect(autodo_db.as_uri() + "?mode=ro", uri=True)) as db, db:
            self.assertEqual(db.execute("SELECT COUNT(*) FROM goals").fetchone()[0], 2)
            self.assertEqual(db.execute("SELECT COUNT(*) FROM actions").fetchone()[0], 0)


if __name__ == "__main__":
    unittest.main()
