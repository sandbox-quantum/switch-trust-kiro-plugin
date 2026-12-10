"""session_id -> the session's files, safely.

V3 sessions live in `~/.kiro/sessions/<workspace-hash>/<session_id>/`. The
workspace hash is not derivable, so the id is globbed for. The id comes from hook
stdin, so it is untrusted: validated before it touches a path, and the resolved
file must stay under the sessions root. `sessions/cli/` is the V2 layout and is
deliberately never matched.
"""

from __future__ import annotations

import glob
import os
import re

SESSION_ID_RE = re.compile(r"^sess_[A-Za-z0-9_-]{1,128}$")
MESSAGES_NAME = "messages.jsonl"
SESSION_JSON_NAME = "session.json"
_V2_DIR = "cli"


def sessions_root() -> str:
    return os.path.join(os.path.expanduser("~"), ".kiro", "sessions")


def is_valid_session_id(session_id: object) -> bool:
    return (
        isinstance(session_id, str) and SESSION_ID_RE.fullmatch(session_id) is not None
    )


def locate(session_id: object) -> str | None:
    """Path to the session's messages.jsonl, or None if invalid, absent or escaping."""
    if not is_valid_session_id(session_id):
        return None
    root = os.path.realpath(sessions_root())
    pattern = os.path.join(glob.escape(root), "*", str(session_id), MESSAGES_NAME)
    found: list[tuple[float, str]] = []
    for candidate in glob.glob(pattern):
        if os.path.basename(os.path.dirname(os.path.dirname(candidate))) == _V2_DIR:
            continue
        real = os.path.realpath(candidate)
        try:
            inside = os.path.commonpath([root, real]) == root
        except ValueError:
            inside = False
        if not inside or not os.path.isfile(real):
            continue
        found.append((os.stat(real).st_mtime, real))
    if not found:
        return None
    return max(found)[1]


def session_json_path(messages_path: str) -> str:
    return os.path.join(os.path.dirname(messages_path), SESSION_JSON_NAME)
