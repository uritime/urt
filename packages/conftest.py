"""Let repository pytest runs collect the stand-alone Artifact Graph tests."""

from pathlib import Path

import pytest


def pytest_configure(config: pytest.Config) -> None:
    # The root distribution installs only uritime_urt. Keep the second src
    # directory local to this test session and out of the root wheel.
    imports = pytest.MonkeyPatch()
    imports.syspath_prepend(str(Path(__file__).parent / "urt-artifact-graph" / "src"))
    config.add_cleanup(imports.undo)
