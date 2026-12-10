"""Where this process keeps its state files and its log: set once, at startup.

State and logging are process-wide by nature: `log()` is called from a dozen
places that otherwise know nothing about which agent they serve, and every state
file lives in one directory. Threading these four values through every call would
add an argument to each of them for no gain, so, like Python's own
`logging.basicConfig`, they are configured once by the entrypoint and read by
`state` and `log`. Nothing else is process-global: what goes on the wire is
passed explicitly (see agent_config.py).

There is no default. Reading before `configure` raises, so a plugin that forgets
to configure fails loudly instead of writing into another agent's directory.

This module must not import anything else from the package: `state` and `log`
import it, and most other modules import those.
"""

from __future__ import annotations

# The env var holding a host-provided per-plugin data directory, or None.
state_dir_env: str | None = None
# Otherwise state lives in ~/.switch-trust/<state_dirname>.
state_dirname: str | None = None
log_name: str | None = None
log_tag: str | None = None  # the stderr prefix, shown without brackets


def configure(
    *,
    state_dir_env: str | None,
    state_dirname: str,
    log_name: str,
    log_tag: str,
) -> None:
    """Set where state and logs go. Call once, first thing in an entrypoint."""
    globals().update(
        state_dir_env=state_dir_env,
        state_dirname=state_dirname,
        log_name=log_name,
        log_tag=log_tag,
    )


def configured() -> bool:
    return state_dirname is not None and log_name is not None and log_tag is not None


def require() -> None:
    if not configured():
        raise RuntimeError(
            "locations not configured: call locations.configure() from the entrypoint"
        )
