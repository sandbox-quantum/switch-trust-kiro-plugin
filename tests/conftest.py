"""Import paths and per-test isolation for the Kiro plugin tests.

The shared `ccusage` package lives in roi_cc_plugin/hooks (Bazel provides it via
the lib_ccusage_core dependency; a plain pytest run adds it here). State and logs
go under a throwaway HOME, so no test touches a real ~/.kiro or ~/.switch-trust.
"""

from __future__ import annotations

import os
import sys

import pytest

_HERE = os.path.dirname(__file__)
for _p in (
    os.path.join(_HERE, "..", "hooks"),
    os.path.join(_HERE, "..", "..", "roi_cc_plugin", "hooks"),
    os.path.join(_HERE, "..", "installer"),
    _HERE,
):
    if os.path.isdir(_p) and _p not in sys.path:
        sys.path.append(_p)

from kirousage.kiro_config import configure_locations  # noqa: E402

configure_locations()


@pytest.fixture(autouse=True)
def _isolated_home(tmp_path):
    """A throwaway HOME. Uses its own MonkeyPatch so a test calling the shared
    `monkeypatch.undo()` cannot restore the real HOME and write into it."""
    home = tmp_path / "home"
    home.mkdir()
    patch = pytest.MonkeyPatch()
    patch.setenv("HOME", str(home))
    try:
        yield home
    finally:
        patch.undo()
