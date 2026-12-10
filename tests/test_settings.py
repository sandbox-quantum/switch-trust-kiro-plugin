from __future__ import annotations

import json
import os
import stat

from ccusage.config import OPTION_SWITCH_TRUST_API_KEY, OPTION_SWITCH_TRUST_MODE
from kirousage import settings


def _write(data, mode=0o600) -> str:
    path = settings.config_path()
    with open(path, "w") as fh:
        fh.write(data if isinstance(data, str) else json.dumps(data))
    os.chmod(path, mode)
    return path


def test_absent_file_gives_defaults() -> None:
    assert settings.get(OPTION_SWITCH_TRUST_API_KEY) is None
    assert settings.get(OPTION_SWITCH_TRUST_MODE, "full") == "full"


def test_reads_string_values_only() -> None:
    _write(
        {OPTION_SWITCH_TRUST_API_KEY: "sk_x", OPTION_SWITCH_TRUST_MODE: 3, "n": None}
    )
    assert settings.get(OPTION_SWITCH_TRUST_API_KEY) == "sk_x"
    assert settings.get(OPTION_SWITCH_TRUST_MODE) is None


def test_empty_value_is_unset() -> None:
    _write({OPTION_SWITCH_TRUST_MODE: ""})
    assert settings.get(OPTION_SWITCH_TRUST_MODE, "full") == "full"


def test_malformed_json_and_wrong_shape_are_ignored() -> None:
    _write("{not json")
    assert settings.load() == {}
    _write("[1, 2]")
    assert settings.load() == {}


def test_symlink_is_refused(tmp_path) -> None:
    target = tmp_path / "elsewhere.json"
    target.write_text(json.dumps({OPTION_SWITCH_TRUST_API_KEY: "sk_x"}))
    os.symlink(target, settings.config_path())
    assert settings.load() == {}


def test_loose_permissions_are_read_and_tightened() -> None:
    path = _write({OPTION_SWITCH_TRUST_API_KEY: "sk_x"}, mode=0o644)
    assert settings.get(OPTION_SWITCH_TRUST_API_KEY) == "sk_x"
    assert stat.S_IMODE(os.stat(path).st_mode) == 0o600


def test_oversized_file_is_ignored() -> None:
    _write({OPTION_SWITCH_TRUST_API_KEY: "x" * 100_000})
    assert settings.load() == {}
