"""Verify the offline core package without importing it or following installer URLs."""
from __future__ import annotations

import hashlib
import importlib.util
import json
from pathlib import Path
import shutil
import stat
import subprocess
import sys
import tempfile
import tomllib
import unittest
import warnings
import zipfile

ROOT = Path(__file__).resolve().parents[1]
SCRIPT = ROOT / "scripts" / "verify.py"
SPEC = importlib.util.spec_from_file_location("verify_urt", SCRIPT)
verify = importlib.util.module_from_spec(SPEC)
SPEC.loader.exec_module(verify)
VERSION = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]["version"]
WHEEL = ROOT / "wheelhouse" / f"uritime_urt-{VERSION}-py3-none-any.whl"
PIN = hashlib.sha256(WHEEL.read_bytes()).hexdigest()
OTHER = "0" * 64
DIST = f"uritime_urt-{VERSION}.dist-info"


class InstalledCoreTests(unittest.TestCase):
    def setUp(self):
        tmp = tempfile.TemporaryDirectory()
        self.addCleanup(tmp.cleanup)
        self.root = Path(tmp.name).resolve()
        self.site = self.root / "private-site"
        self.package = self.site / "uritime_urt"
        self.info = self.site / DIST
        self.record = self.info / "direct_url.json"
        with zipfile.ZipFile(WHEEL) as archive:
            archive.extractall(self.site)
        self.origin = {"url": "https://private.invalid/artifact.whl?key=confidential",
                       "archive_info": {"hashes": {"sha256": PIN}, "hash": "sha256=" + PIN}}
        self.record.write_text(json.dumps(self.origin), encoding="utf-8")

    def check(self, status, *, pin=PIN, root=ROOT, site=None, **expected):
        result = verify.check_installed(site or self.site, pin, root=root)
        self.assertEqual(result["status"], status, result)
        for key, value in expected.items():
            self.assertEqual(result[key], value, result)
        return result

    def test_match_including_data_and_preserving_installer_generated_files(self):
        (self.info / "RECORD").write_bytes(b"installer updated this file")
        (self.package / "__pycache__").mkdir()
        (self.package / "__pycache__" / "cli.cpython-311.pyc").write_bytes(b"cache")
        self.check("MATCH", source="MATCH", installed="MATCH", wheel_pin="MATCH",
                   metadata="MATCH", installer_archive="MATCH")
        (self.package / "__pycache__" / "extra.py").touch()
        self.check("MISMATCH", installed="MISMATCH")

    def test_payload_alone_cannot_identify_the_archive(self):
        for digest in (PIN, OTHER):
            for info in ({"hash": "sha256=" + digest}, {"hashes": {"sha256": digest}}):
                with self.subTest(digest=digest, info=info):
                    self.record.write_text(json.dumps(dict(self.origin, archive_info=info)))
                    status = "MATCH" if digest == PIN else "MISMATCH"
                    self.check(status, installer_archive=status, installed="MATCH", source="MATCH")

    def test_missing_and_conflicting_records_are_unknown(self):
        self.record.unlink()
        self.check("UNKNOWN", installed="MATCH", installer_archive="UNKNOWN")
        for record in ("{", "[]", '{"archive_info":null}', '{"archive_info":{"hash":"sha256=' + PIN + '"}}',
                       json.dumps(dict(self.origin, dir_info={"editable": True})),
                       json.dumps(dict(self.origin, url="")), json.dumps(dict(self.origin, url="https:///bad")),
                       json.dumps(dict(self.origin, size=float("nan"))),
                       json.dumps(self.origin).replace('"archive_info":', '"archive_info": {}, "archive_info":'),
                       json.dumps(self.origin).replace('"sha256":', '"sha256": null, "sha256":')):
            self.record.write_text(record)
            self.check("UNKNOWN", installer_archive="UNKNOWN")
        for info in ({}, {"hashes": "bad"}, {"hash": 1}, {"hash": "sha256=x"},
                     {"hashes": {"sha256": PIN, "SHA256": OTHER}},
                     {"hash": "sha256=" + OTHER, "hashes": {"sha256": PIN}},
                     {"hash": "sha256=" + PIN, "hashes": {"sha256": None}}):
            self.record.write_text(json.dumps(dict(self.origin, archive_info=info)))
            self.check("UNKNOWN", installer_archive="UNKNOWN")

    def test_changed_missing_and_extra_package_files(self):
        file = self.package / "py.typed"
        original = file.read_bytes()
        file.write_bytes(original + b"extra")
        self.check("MISMATCH", installed="MISMATCH", installer_archive="MATCH")
        file.unlink()
        self.check("MISMATCH", installed="MISMATCH")
        file.write_bytes(original)
        (self.package / "extra.py").touch()
        self.check("MISMATCH", installed="MISMATCH")

    def test_missing_wrong_and_ambiguous_distribution_identity(self):
        self.info.rename(self.site / "uritime_urt-0.1.0.dist-info")
        self.check("UNKNOWN", metadata="UNKNOWN", installer_archive="UNKNOWN")
        (self.site / "uritime_urt-0.1.0.dist-info").rename(self.info)
        competing = self.site / "URITIME_URT-0.1.0.dist-info"
        competing.mkdir()
        self.check("UNKNOWN", metadata="UNKNOWN", installer_archive="UNKNOWN")
        competing.rmdir()
        (self.info / "METADATA").unlink()
        self.check("UNKNOWN", metadata="UNKNOWN", installed="MATCH")
        (self.info / "METADATA").write_bytes(b"Name: uritime-urt\nVersion: 0.1.0\n")
        self.check("MISMATCH", metadata="MISMATCH", installed="MATCH")

    def test_installed_module_is_never_imported(self):
        flag = self.root / "executed"
        (self.package / "__init__.py").write_text(f"open({str(flag)!r}, 'w').close()")
        self.check("MISMATCH", installed="MISMATCH")
        self.assertFalse(flag.exists())

    def test_missing_site_and_bad_archive(self):
        self.check("UNKNOWN", site=self.root / "absent", installed="UNKNOWN")
        wheel = self.copy_project()
        wheel.write_bytes(b"not a wheel")
        self.check("UNKNOWN", root=self.root, pin=hashlib.sha256(wheel.read_bytes()).hexdigest(),
                   wheel_pin="MATCH", source="UNKNOWN", installed="UNKNOWN")
        wheel.unlink()
        self.check("UNKNOWN", root=self.root, wheel_pin="UNKNOWN")

    def test_wrong_or_invalid_pin(self):
        self.check("MISMATCH", pin=OTHER, wheel_pin="MISMATCH", installed="UNKNOWN")
        for pin in ("", "a" * 63, "Z" * 64, PIN + "\n"):
            self.check("UNKNOWN", pin=pin, wheel_pin="UNKNOWN")

    def test_unsafe_site_paths_and_links(self):
        self.check("UNKNOWN", site=self.site / ".." / self.site.name)
        alias = self.root / "alias"
        alias.symlink_to(self.site, target_is_directory=True)
        self.check("UNKNOWN", site=alias)
        outside = self.root / "outside"
        self.record.rename(outside)
        self.record.symlink_to(outside)
        self.check("UNKNOWN", installer_archive="UNKNOWN")
        file = self.package / "py.typed"
        file.unlink()
        file.symlink_to(ROOT / "src/uritime_urt/py.typed")
        self.check("UNKNOWN", installed="UNKNOWN")

    def copy_project(self):
        shutil.copyfile(ROOT / "pyproject.toml", self.root / "pyproject.toml")
        shutil.copytree(ROOT / "src/uritime_urt", self.root / "src/uritime_urt",
                        ignore=shutil.ignore_patterns("__pycache__"))
        wheel = self.root / "wheelhouse" / WHEEL.name
        wheel.parent.mkdir()
        shutil.copyfile(WHEEL, wheel)
        return wheel

    def test_source_disagreement_is_independent(self):
        self.copy_project()
        (self.root / "src/uritime_urt/py.typed").unlink()
        self.check("MISMATCH", root=self.root, source="MISMATCH", installed="MATCH",
                   installer_archive="MATCH")

    def test_ambiguous_or_unsafe_wheel_members_are_not_extracted(self):
        wheel = self.copy_project()
        link = zipfile.ZipInfo("uritime_urt/link")
        link.external_attr = stat.S_IFLNK << 16
        for member in ("uritime_urt/../escape", "/escaped", "uritime_urt//cli.py",
                       "uritime_urt/py.typed", "uritime_urt/a\\b", link):
            with self.subTest(member=member), warnings.catch_warnings():
                warnings.simplefilter("ignore", UserWarning)
                shutil.copyfile(WHEEL, wheel)
                with zipfile.ZipFile(wheel, "a") as archive:
                    archive.writestr(member, b"unexpected")
                pin = hashlib.sha256(wheel.read_bytes()).hexdigest()
                self.check("UNKNOWN", pin=pin, root=self.root, installed="UNKNOWN")
                self.assertFalse((self.root / "escape").exists())

    def test_cli_is_read_only_and_redacts_inputs(self):
        def run(*args):
            result = subprocess.run([sys.executable, "-IB", str(SCRIPT), *map(str, args)],
                                    cwd=self.root, capture_output=True, text=True, timeout=15)
            for private in (str(self.root), "private-site", "confidential", "private.invalid", "https://"):
                self.assertNotIn(private, result.stdout + result.stderr)
            return result
        before = {p: p.stat().st_mtime_ns for p in self.root.rglob("*")}
        check = ["--check-installed", self.site]
        pin = ["--wheel-sha256", PIN]
        result = run(*check, *pin)
        self.assertEqual(result.returncode, 0, result.stderr)
        self.assertEqual(json.loads(result.stdout)["status"], "MATCH")
        self.assertEqual(run(*check, "--wheel-sha256", OTHER).returncode, 1)
        for args in (check, pin, check + pin + ["--output-dir", self.root],
                     check + pin + ["--autodo-source", self.root], check + pin + check):
            self.assertEqual(run(*args).returncode, 2)
        self.assertEqual(run(*check, *pin, "--bad", self.root).returncode, 2)
        self.assertEqual({p: p.stat().st_mtime_ns for p in self.root.rglob("*")}, before)
