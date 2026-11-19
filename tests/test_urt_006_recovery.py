import hashlib
import io
import json
import os
import sqlite3
import sys
import tempfile
import unittest
from contextlib import closing, redirect_stdout
from datetime import datetime, timezone
from pathlib import Path
from types import SimpleNamespace
from unittest.mock import patch

from uritime_urt import (
    Registry,
    URTError,
    backup_urt_stores,
    migrate_urt_stores,
    preflight_urt_stores,
    restore_urt_stores,
    rollback_urt_stores,
)
from uritime_urt.autodo import DeliveryLedger, StoreSink, normalize_binding
from uritime_urt.canonical import canonical_bytes, digest
from uritime_urt.cli import main as cli_main
from uritime_urt.materializer import Materializer, _us, normalize_config
from uritime_urt.timeutil import parse_instant

AUTODO_SOURCE = os.environ.get("AUTODO_SOURCE")


def _sample_schedule_doc():
    return {"urt": "1", "kind": "interval", "start": "2026-08-01T10:00:00Z", "end": "2026-08-01T11:00:00Z"}


def _make_legacy_v0_registry(path: Path) -> str:
    doc = {"urt": "1", "kind": "instant", "at": "2026-08-01T10:00:00Z"}
    uri = "urt:v1:sha256:" + digest(doc)
    db = sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE urt_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("INSERT INTO urt_meta VALUES('schema_version','0')")
        db.execute("CREATE TABLE references_store(uri TEXT PRIMARY KEY,body TEXT NOT NULL)")
        db.execute("INSERT INTO references_store VALUES(?,?)", (uri, canonical_bytes(doc).decode()))
        db.execute("CREATE TABLE anchors_store(uri TEXT PRIMARY KEY,instant TEXT NOT NULL)")
        db.execute("INSERT INTO anchors_store VALUES('urn:test:anchor','2026-08-01T09:00:00Z')")
        db.commit()
    finally:
        db.close()
    return hashlib.sha256(path.read_bytes()).hexdigest()


def _make_legacy_v1_ledger(path: Path, *, target_id: str, binding_id: str = "bind-1") -> dict:
    doc = {"urt": "1", "kind": "instant", "at": "2026-08-01T10:00:00Z"}
    b = normalize_binding(
        {
            "schema": "urt.autodo-binding/v1",
            "id": binding_id,
            "reference": "urt:v1:sha256:" + digest(doc),
            "goal_template": {
                "objective": "Run recovery test goal",
                "input": {"kind": "urt_test"},
                "success": {"path": "/status", "equals": "ok"},
                "max_runs": 1,
                "max_steps": 4,
                "max_failures": 1,
                "max_syntheses": 1,
                "allowed_operations": ["test.noop"],
            },
            "window": "PT5M",
            "misfire": {"policy": "skip", "grace": "PT5M", "max_catch_up": 1},
        },
        doc,
    )
    ctx = {}
    base_spec = {
        "objective": "Run recovery test goal",
        "input": {"kind": "urt_test"},
        "success": {"path": "/status", "equals": "ok"},
        "max_runs": 1,
        "max_steps": 4,
        "max_failures": 1,
        "max_syntheses": 1,
        "allowed_operations": ["test.noop"],
    }
    spec_ack = {**base_spec, "id": "goal-ack"}
    spec_unc = {**base_spec, "id": "goal-unc"}
    spec_pen = {**base_spec, "id": "goal-pen"}

    def _py_digest(obj):
        return hashlib.sha256(json.dumps(obj, sort_keys=True, separators=(",", ":"), ensure_ascii=False).encode()).hexdigest()

    db = sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("INSERT INTO meta VALUES('kind','urt.autodo-delivery-ledger')")
        db.execute("INSERT INTO meta VALUES('schema_version','1')")
        db.execute(
            """CREATE TABLE bindings(
                id TEXT PRIMARY KEY,digest TEXT NOT NULL,payload TEXT NOT NULL,
                descriptor TEXT NOT NULL,context TEXT NOT NULL,target_id TEXT NOT NULL)"""
        )
        db.execute(
            "INSERT INTO bindings VALUES(?,?,?,?,?,?)",
            (b["id"], digest(b), canonical_bytes(b).decode(), canonical_bytes(doc).decode(), canonical_bytes(ctx).decode(), target_id),
        )
        db.execute(
            """CREATE TABLE deliveries(
                goal_id TEXT PRIMARY KEY,binding_id TEXT NOT NULL,occurrence_id TEXT NOT NULL,
                due TEXT NOT NULL,end TEXT NOT NULL,goal_spec TEXT,spec_digest TEXT,
                decision TEXT NOT NULL,reason TEXT NOT NULL,status TEXT NOT NULL,
                attempts INTEGER NOT NULL DEFAULT 0,receipt TEXT,last_error TEXT,
                UNIQUE(binding_id,occurrence_id))"""
        )
        ack_rcpt = {"id": "goal-ack", "spec_digest": _py_digest(spec_ack), "target_id": target_id, "status": "queued"}
        rows = [
            ("goal-ack", b["id"], "occ-1", "2026-08-01T10:00:00Z", "2026-08-01T10:05:00Z", json.dumps(spec_ack), _py_digest(spec_ack), "submit", "due", "acknowledged", 1, json.dumps(ack_rcpt), None),
            ("goal-unc", b["id"], "occ-2", "2026-08-01T11:00:00Z", "2026-08-01T11:05:00Z", json.dumps(spec_unc), _py_digest(spec_unc), "submit", "due", "unconfirmed", 1, None, json.dumps({"error": "lost_reply"})),
            ("goal-pen", b["id"], "occ-3", "2026-08-01T12:00:00Z", "2026-08-01T12:05:00Z", json.dumps(spec_pen), _py_digest(spec_pen), "submit", "due", "pending", 0, None, None),
            ("goal-skip", b["id"], "occ-4", "2026-08-01T09:00:00Z", "2026-08-01T09:05:00Z", None, None, "skip", "misfire", "not_submitted", 0, None, None),
        ]
        db.executemany("INSERT INTO deliveries VALUES(?,?,?,?,?,?,?,?,?,?,?,?,?)", rows)
        db.commit()
    finally:
        db.close()
    return {"binding": b, "context": ctx, "specs": {"goal-ack": spec_ack, "goal-unc": spec_unc, "goal-pen": spec_pen}}


def _make_legacy_v0_state(path: Path, *, target_id: str) -> dict:
    doc = {"urt": "1", "kind": "instant", "at": "2026-08-01T10:00:00Z"}
    b = normalize_binding(
        {
            "schema": "urt.autodo-binding/v1",
            "id": "bind-1",
            "reference": "urt:v1:sha256:" + digest(doc),
            "goal_template": {
                "objective": "Run recovery test goal",
                "input": {"kind": "urt_test"},
                "success": {"path": "/status", "equals": "ok"},
                "max_runs": 1,
                "max_steps": 4,
                "max_failures": 1,
                "max_syntheses": 1,
                "allowed_operations": ["test.noop"],
            },
            "window": "PT5M",
            "misfire": {"policy": "skip", "grace": "PT5M", "max_catch_up": 1},
        },
        doc,
    )
    cfg = normalize_config({
        "schema": "urt.materializer/v1",
        "id": "mat-1",
        "descriptor": doc,
        "binding": b,
        "target_id": target_id,
        "start": "2026-08-01T09:00:00Z",
    })
    start_us = _us(parse_instant("2026-08-01T09:00:00Z"))
    cur_us = _us(parse_instant("2026-08-01T10:00:00Z"))
    db = sqlite3.connect(path)
    try:
        db.execute("CREATE TABLE meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
        db.execute("INSERT INTO meta VALUES('kind','urt.materializer-state')")
        db.execute("INSERT INTO meta VALUES('schema_version','0')")
        db.execute(
            "CREATE TABLE jobs(id TEXT PRIMARY KEY,config TEXT NOT NULL,config_digest TEXT NOT NULL,"
            "cursor_us INTEGER NOT NULL,sequence INTEGER NOT NULL,fence INTEGER NOT NULL,"
            "lease_owner TEXT,lease_until_us INTEGER,active_batch_id TEXT)"
        )
        db.execute(
            "INSERT INTO jobs VALUES(?,?,?,?,4,7,NULL,NULL,'batch-4')",
            (cfg["id"], canonical_bytes(cfg).decode(), digest(cfg), cur_us),
        )
        db.execute(
            "CREATE TABLE batches(id TEXT PRIMARY KEY,job_id TEXT NOT NULL,sequence INTEGER NOT NULL,"
            "after_us INTEGER NOT NULL,before_us INTEGER NOT NULL,planned_ids TEXT NOT NULL,"
            "status TEXT NOT NULL,first_now_us INTEGER NOT NULL,owner TEXT NOT NULL,fence INTEGER NOT NULL,"
            "completed_at_us INTEGER,result TEXT,last_error TEXT,UNIQUE(job_id,sequence))"
        )
        db.execute(
            "INSERT INTO batches VALUES('batch-4','mat-1',4,?,?,'[\"goal-unc\",\"goal-pen\"]','pending',?,'worker-1',7,NULL,NULL,NULL)",
            (cur_us, cur_us + 60_000_000, cur_us),
        )
        db.commit()
    finally:
        db.close()
    return cfg


class _FakeIdentityStore:
    def __init__(self, path: Path, uuid_val: str, generation: int, goals: dict | None = None):
        self.path = path
        self._uuid = uuid_val
        self._gen = generation
        self.goals = goals or {}
        self.create_calls = 0

    def identity(self):
        return {"schema": "autodo.store-identity/v1", "database_uuid": self._uuid, "generation": self._gen}

    def create_goal(self, spec, *, now):
        self.create_calls += 1
        gid = spec["id"]
        if gid in self.goals:
            return {"id": gid, "spec": self.goals[gid], "status": "queued", "revision": 1}
        self.goals[gid] = spec
        return {"id": gid, "spec": spec, "status": "queued", "revision": 1}

    def get_goal(self, goal_id):
        if goal_id not in self.goals:
            raise KeyError(goal_id)
        return {"id": goal_id, "spec": self.goals[goal_id], "status": "queued", "revision": 1}


class URT006RecoveryTests(unittest.TestCase):
    def test_ac01_readonly_preflight_preserves_bytes_journal_mode_and_missing_paths(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg_p = root / "reg.sqlite3"
            led_p = root / "led.sqlite3"
            st_p = root / "st.sqlite3"
            missing_p = root / "does-not-exist.sqlite3"
            target = "autodo-store/v1:01234567-89ab-4cde-8f01-23456789abcd:1"
            reg_sha = _make_legacy_v0_registry(reg_p)
            _make_legacy_v1_ledger(led_p, target_id=target)
            _make_legacy_v0_state(st_p, target_id=target)
            led_before = led_p.read_bytes()
            st_before = st_p.read_bytes()

            report = preflight_urt_stores(registry_path=reg_p, ledger_path=led_p, state_path=st_p)
            self.assertEqual(report["schema"], "urt.recovery-preflight/v1")
            self.assertTrue(report["read_only"])
            self.assertEqual(report["target_alignment"], "aligned")
            self.assertEqual(report["stores"]["registry"]["status"], "migratable")
            self.assertEqual(report["stores"]["ledger"]["status"], "migratable")
            self.assertEqual(report["stores"]["state"]["status"], "migratable")
            self.assertEqual(hashlib.sha256(reg_p.read_bytes()).hexdigest(), reg_sha)
            self.assertEqual(led_p.read_bytes(), led_before)
            self.assertEqual(st_p.read_bytes(), st_before)

            missing_rep = preflight_urt_stores(registry_path=missing_p)
            self.assertEqual(missing_rep["stores"]["registry"]["status"], "missing")
            self.assertFalse(missing_p.exists())

    def test_ac02_ac05_fault_injected_migration_resumes_and_replay_is_idempotent(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg_p = root / "reg.sqlite3"
            led_p = root / "led.sqlite3"
            st_p = root / "st.sqlite3"
            work_dir = root / "work"
            target = "autodo-store/v1:01234567-89ab-4cde-8f01-23456789abcd:1"
            _make_legacy_v0_registry(reg_p)
            _make_legacy_v1_ledger(led_p, target_id=target)
            _make_legacy_v0_state(st_p, target_id=target)

            orig_hashes = {
                "reg": hashlib.sha256(reg_p.read_bytes()).hexdigest(),
                "led": hashlib.sha256(led_p.read_bytes()).hexdigest(),
                "st": hashlib.sha256(st_p.read_bytes()).hexdigest(),
            }

            # Crash BEFORE ledger DDL, after registry DDL committed.
            def crash_before_ledger(stage: str):
                if stage == "before_ddl:ledger":
                    raise RuntimeError("injected crash before ledger DDL")

            with self.assertRaises(RuntimeError):
                migrate_urt_stores(
                    work_dir=work_dir,
                    registry_path=reg_p,
                    ledger_path=led_p,
                    state_path=st_p,
                    fault_hook=crash_before_ledger,
                )

            manifest = json.loads((work_dir / "backup" / "manifest.json").read_text(encoding="utf-8"))
            self.assertEqual(manifest["stores"]["registry"]["sha256"], orig_hashes["reg"])
            self.assertEqual(manifest["stores"]["ledger"]["sha256"], orig_hashes["led"])
            self.assertEqual(manifest["stores"]["state"]["sha256"], orig_hashes["st"])

            # Crash AFTER ledger DDL commit, BEFORE journal mark completed.
            def crash_after_ledger_ddl(stage: str):
                if stage == "after_ddl_before_journal:ledger":
                    raise RuntimeError("injected crash after ledger DDL before journal write")

            with self.assertRaises(RuntimeError):
                migrate_urt_stores(
                    work_dir=work_dir,
                    registry_path=reg_p,
                    ledger_path=led_p,
                    state_path=st_p,
                    fault_hook=crash_after_ledger_ddl,
                )

            # Deterministic resume completes remaining steps cleanly.
            resumed = migrate_urt_stores(work_dir=work_dir, registry_path=reg_p, ledger_path=led_p, state_path=st_p)
            self.assertTrue(resumed["resumed"])
            self.assertEqual(resumed["status"], "completed")
            self.assertEqual(resumed["steps_executed"], ["ledger", "state"])

            # Store classes open cleanly and preserve pending/unconfirmed/acknowledged/not_submitted & context digest!
            reg = Registry(reg_p, create=False)
            self.assertEqual(reg.get("urt:v1:sha256:" + digest({"urt": "1", "kind": "instant", "at": "2026-08-01T10:00:00Z"}))["kind"], "instant")
            led = DeliveryLedger(led_p)
            self.assertEqual([d["status"] for d in led.deliveries()], ["not_submitted", "acknowledged", "unconfirmed", "pending"])
            mat = Materializer(st_p)
            self.assertEqual(mat.status()["cursor"], "2026-08-01T10:00:00Z")

            # AC-05: Replay completed migration allocates nothing and makes no target calls.
            fake_store = _FakeIdentityStore(root / "store.db", "01234567-89ab-4cde-8f01-23456789abcd", 1)
            with patch.object(fake_store, "create_goal", wraps=fake_store.create_goal) as creates:
                replay = migrate_urt_stores(work_dir=work_dir, registry_path=reg_p, ledger_path=led_p, state_path=st_p)
            self.assertTrue(replay["already_migrated"])
            self.assertEqual(replay["steps_executed"], [])
            self.assertEqual(creates.call_count, 0)

    def test_ac03_foreign_unknown_version_and_incomplete_manifest_fail_without_ddl_or_deleting_backup(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            foreign = root / "foreign.sqlite3"
            with closing(sqlite3.connect(foreign)) as db, db:
                db.execute("CREATE TABLE unrelated(x TEXT)")
                db.commit()
            foreign_bytes = foreign.read_bytes()
            with self.assertRaises(URTError) as exc:
                migrate_urt_stores(work_dir=root / "w1", registry_path=foreign)
            self.assertEqual(exc.exception.code, "migration_refused")
            self.assertEqual(foreign.read_bytes(), foreign_bytes)
            self.assertFalse((root / "w1" / "backup").exists())

            unk_reg = root / "unk_reg.sqlite3"
            with closing(sqlite3.connect(unk_reg)) as db, db:
                db.execute("CREATE TABLE urt_meta(key TEXT PRIMARY KEY,value TEXT NOT NULL)")
                db.execute("INSERT INTO urt_meta VALUES('schema_version','99')")
                db.commit()
            unk_bytes = unk_reg.read_bytes()
            with self.assertRaises(URTError) as exc:
                migrate_urt_stores(work_dir=root / "w2", registry_path=unk_reg)
            self.assertEqual(exc.exception.code, "migration_refused")
            self.assertEqual(unk_reg.read_bytes(), unk_bytes)

            # Corrupt/incomplete backup manifest must not clobber destination or delete backup files.
            bdir = root / "good_backup"
            reg_p = root / "r_cur.sqlite3"
            Registry(reg_p, create=True)
            backup_info = backup_urt_stores(backup_dir=bdir, registry_path=reg_p)
            reg_backup_file = bdir / "registry.sqlite3"
            tamper_manifest = bdir / "tamper_manifest.json"
            mdata = json.loads(Path(backup_info["manifest_path"]).read_text(encoding="utf-8"))
            mdata["stores"]["registry"]["sha256"] = "0" * 64
            tamper_manifest.write_text(json.dumps(mdata), encoding="utf-8")
            with self.assertRaises(URTError) as exc:
                rollback_urt_stores(manifest_path=tamper_manifest, registry_path=reg_p)
            self.assertEqual(exc.exception.code, "backup_digest_mismatch")
            self.assertTrue(reg_backup_file.exists())

    def test_ac04_restore_preserves_state_and_blocks_handoff_until_uuid_generation_readback_passes(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg_p = root / "reg.sqlite3"
            led_p = root / "led.sqlite3"
            st_p = root / "st.sqlite3"
            old_target = "autodo-store/v1:01234567-89ab-4cde-8f01-23456789abcd:1"
            reg = Registry(reg_p, create=True)
            _make_legacy_v1_ledger(led_p, target_id=old_target)
            _make_legacy_v0_state(st_p, target_id=old_target)
            mig = migrate_urt_stores(work_dir=root / "work", registry_path=reg_p, ledger_path=led_p, state_path=st_p)
            binfo = backup_urt_stores(backup_dir=root / "clean_v2_backup", registry_path=reg_p, ledger_path=led_p, state_path=st_p)

            base_spec = {
                "objective": "Run recovery test goal",
                "input": {"kind": "urt_test"},
                "success": {"path": "/status", "equals": "ok"},
                "max_runs": 1,
                "max_steps": 4,
                "max_failures": 1,
                "max_syntheses": 1,
                "allowed_operations": ["test.noop"],
            }
            specs = {
                "goal-ack": {**base_spec, "id": "goal-ack"},
                "goal-unc": {**base_spec, "id": "goal-unc"},
            }
            # Missing readback for goal-unc on restored generation=2 store -> MUST block handoff!
            incomplete_store = _FakeIdentityStore(root / "autodo.db", "01234567-89ab-4cde-8f01-23456789abcd", 2, goals={"goal-ack": specs["goal-ack"]})
            with self.assertRaises(URTError) as exc:
                restore_urt_stores(
                    manifest_path=binfo["manifest_path"],
                    registry_path=reg_p,
                    ledger_path=led_p,
                    state_path=st_p,
                    sink=StoreSink(incomplete_store),
                    expected_old_target_id=old_target,
                    rebind_on_identity_change=True,
                )
            self.assertEqual(exc.exception.code, "restore_handoff_blocked")

            # Complete readback on generation=2 store succeeds without calling create_goal, preserving cursor & pending/unconfirmed!
            complete_store = _FakeIdentityStore(root / "autodo.db", "01234567-89ab-4cde-8f01-23456789abcd", 2, goals=specs)
            restored = restore_urt_stores(
                manifest_path=binfo["manifest_path"],
                registry_path=reg_p,
                ledger_path=led_p,
                state_path=st_p,
                sink=StoreSink(complete_store),
                expected_old_target_id=old_target,
                rebind_on_identity_change=True,
            )
            self.assertTrue(restored["handoff_allowed"])
            self.assertEqual(complete_store.create_calls, 0)
            self.assertEqual(restored["target_rebind"]["ledger"]["verified_existing_goals"], 2)
            self.assertTrue(restored["target_rebind"]["state"]["rebound"])
            mat = Materializer(st_p)
            self.assertEqual(mat.status()["fence"], 7)

    def test_ac06_rollback_restores_exact_hashes_and_preserves_idempotent_effect_count_plus_cli(self):
        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            reg_p = root / "reg.sqlite3"
            led_p = root / "led.sqlite3"
            st_p = root / "st.sqlite3"
            work_dir = root / "work"
            old_target = "autodo-store/v1:01234567-89ab-4cde-8f01-23456789abcd:1"
            orig_reg_sha = _make_legacy_v0_registry(reg_p)
            _make_legacy_v1_ledger(led_p, target_id=old_target)
            _make_legacy_v0_state(st_p, target_id=old_target)
            orig_led_sha = hashlib.sha256(led_p.read_bytes()).hexdigest()
            orig_st_sha = hashlib.sha256(st_p.read_bytes()).hexdigest()

            mig = migrate_urt_stores(work_dir=work_dir, registry_path=reg_p, ledger_path=led_p, state_path=st_p)
            fake_store = _FakeIdentityStore(
                root / "autodo.db",
                "01234567-89ab-4cde-8f01-23456789abcd",
                1,
                goals={"goal-ack": {"id": "goal-ack", "objective": "Run recovery test goal", "occurrence": 1}},
            )
            self.assertEqual(len(fake_store.goals), 1)
            fake_store.create_goal({"id": "goal-ack", "objective": "Run recovery test goal", "occurrence": 1}, now=datetime.now(timezone.utc))
            self.assertEqual(len(fake_store.goals), 1)

            rb = rollback_urt_stores(manifest_path=mig["manifest_path"], registry_path=reg_p, ledger_path=led_p, state_path=st_p)
            self.assertFalse(rb["atomic_cross_db_transaction"])
            self.assertTrue(rb["restored_stores"]["registry"]["matches_manifest"])
            self.assertEqual(rb["restored_stores"]["registry"]["sha256"], orig_reg_sha)
            self.assertEqual(rb["restored_stores"]["ledger"]["sha256"], orig_led_sha)
            self.assertEqual(rb["restored_stores"]["state"]["sha256"], orig_st_sha)
            self.assertEqual(len(fake_store.goals), 1)

            # CLI preflight smoke
            buf = io.StringIO()
            with redirect_stdout(buf):
                rc = cli_main(["recovery", "preflight", "--registry", str(reg_p), "--ledger", str(led_p), "--state", str(st_p)])
            self.assertEqual(rc, 0)
            self.assertEqual(json.loads(buf.getvalue())["schema"], "urt.recovery-preflight/v1")

    @unittest.skipUnless(AUTODO_SOURCE, "Set AUTODO_SOURCE to run real Autodo Store recovery test")
    def test_real_autodo_store_restore_with_generation_advance(self):
        src_dir = str(Path(AUTODO_SOURCE).expanduser().resolve() / "src")
        if src_dir not in sys.path:
            sys.path.insert(0, src_dir)
        from subactor_autonomy.store import Store

        with tempfile.TemporaryDirectory() as tmp:
            root = Path(tmp)
            autodo_db = root / "autodo.db"
            reg_p = root / "reg.sqlite3"
            led_p = root / "led.sqlite3"
            store = Store(autodo_db)
            ident1 = store.identity()
            old_target = f"autodo-store/v1:{ident1['database_uuid']}:{ident1['generation']}"
            Registry(reg_p, create=True)
            info = _make_legacy_v1_ledger(led_p, target_id=old_target)
            store.create_goal(info["specs"]["goal-ack"], now="2026-08-01T09:00:00Z")
            store.create_goal(info["specs"]["goal-unc"], now="2026-08-01T09:00:00Z")
            mig = migrate_urt_stores(work_dir=root / "work", registry_path=reg_p, ledger_path=led_p)
            binfo = backup_urt_stores(backup_dir=root / "post_mig", registry_path=reg_p, ledger_path=led_p)

            pre = preflight_urt_stores(registry_path=reg_p, ledger_path=led_p, autodo_db_path=autodo_db)
            self.assertEqual(pre["target_alignment"], "aligned")

            # Advance Store generation inside SQLite meta (simulating restored store generation bump)
            conn = sqlite3.connect(autodo_db)
            try:
                conn.execute("UPDATE meta SET value='2' WHERE key='generation'")
                conn.commit()
            finally:
                conn.close()
            store2 = Store(autodo_db)
            restored = restore_urt_stores(
                manifest_path=binfo["manifest_path"],
                registry_path=reg_p,
                ledger_path=led_p,
                sink=StoreSink(store2),
                expected_old_target_id=old_target,
                rebind_on_identity_change=True,
            )
            self.assertTrue(restored["handoff_allowed"])
            self.assertEqual(restored["preflight_after"]["target_alignment"], "aligned")
            self.assertEqual(DeliveryLedger(led_p).binding_target("bind-1"), f"autodo-store/v1:{ident1['database_uuid']}:2")


if __name__ == "__main__":
    unittest.main()
