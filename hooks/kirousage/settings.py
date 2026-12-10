"""Settings: read from one user-home file, never from the project.

`~/.switch-trust/roi_kiro_plugin/config.json` holds the shared setting names
(`OPTION_SWITCH_TRUST_*` in ccusage/config.py). Only this file is read, so a
cloned repository cannot lower redaction or redirect reporting. A symlink or a
non-regular file is refused; a file readable by others is read (refusing would
silently stop reporting) but logged and tightened to 0600.
"""

from __future__ import annotations

import json
import os
import stat

from ccusage import state
from ccusage.log import log

from .kiro_config import CONFIG_FILENAME

_MAX_BYTES = 64 * 1024


def config_path() -> str:
    return os.path.join(state.state_dir(), CONFIG_FILENAME)


def load() -> dict[str, str]:
    """The string-valued settings in the file; {} if absent or unusable."""
    path = config_path()
    try:
        st = os.lstat(path)
    except FileNotFoundError:
        return {}
    except OSError as exc:
        log(f"config unreadable: {type(exc).__name__}")
        return {}
    if not stat.S_ISREG(st.st_mode):
        log("config is not a regular file (symlink?); ignoring it")
        return {}
    if st.st_size > _MAX_BYTES:
        log("config is too large; ignoring it")
        return {}
    if st.st_mode & 0o077:
        log("config is accessible to other users; tightening to 0600")
        try:
            os.chmod(path, 0o600)
        except OSError:
            pass
    try:
        flags = os.O_RDONLY | getattr(os, "O_NOFOLLOW", 0)
        fd = os.open(path, flags)
        with os.fdopen(fd, "r", encoding="utf-8") as fh:
            data = json.load(fh)
    except (OSError, ValueError) as exc:
        log(f"config unreadable: {type(exc).__name__}")
        return {}
    if not isinstance(data, dict):
        log("config is not a JSON object; ignoring it")
        return {}
    return {k: v for k, v in data.items() if isinstance(k, str) and isinstance(v, str)}


def get(option: str, default: str | None = None) -> str | None:
    value = load().get(option)
    return value if value else default
