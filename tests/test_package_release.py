"""A package version names one content: the wheel, the sources and the metadata agree."""
from __future__ import annotations

import importlib.util
from pathlib import Path
from tempfile import TemporaryDirectory
import tomllib
import unittest
import zipfile

from uritime_urt import __version__
from uritime_urt.resolution import DEFAULT_RESOLVER_VERSION

ROOT = Path(__file__).resolve().parents[1]
_SPEC = importlib.util.spec_from_file_location("urt_package_script", ROOT / "scripts" / "package.py")
package_script = importlib.util.module_from_spec(_SPEC)
_SPEC.loader.exec_module(package_script)


class PackageReleaseTests(unittest.TestCase):
    def test_package_version_follows_the_project_metadata(self):
        project = tomllib.loads((ROOT / "pyproject.toml").read_text(encoding="utf-8"))["project"]
        self.assertEqual(__version__, project["version"])

    def test_reports_changed_missing_and_extra_files(self):
        with TemporaryDirectory(prefix="urt-wheel-") as temporary:
            package = Path(temporary) / "sample"
            (package / "__pycache__").mkdir(parents=True)
            (package / "__pycache__" / "same.pyc").write_bytes(b"ignored")
            for name in ("same.py", "changed.py", "source_only.py"):
                (package / name).write_text(name)
            wheel = Path(temporary) / "sample.whl"
            with zipfile.ZipFile(wheel, "w") as archive:
                archive.writestr("sample/same.py", "same.py")
                archive.writestr("sample/changed.py", "older")
                archive.writestr("sample/wheel_only.py", "")
                archive.writestr("sample-1.0.dist-info/METADATA", "Name: sample")
            self.assertEqual(package_script.wheel_mismatches(wheel, package),
                             ["changed.py", "source_only.py", "wheel_only.py"])

    def test_resolver_reports_the_package_version(self):
        self.assertEqual(DEFAULT_RESOLVER_VERSION, f"uritime-urt-{__version__}")


if __name__ == "__main__":
    unittest.main()
