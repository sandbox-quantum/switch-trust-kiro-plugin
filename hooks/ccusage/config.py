"""Configuration constants shared by every agent usage reporter."""

from __future__ import annotations

# Per-agent provenance (sensor type/version, asset id, agent and model
# supplier/manufacturer) lives in an AgentConfig (agent_config.py), not here.
EVENTS_PATH = "agent/events/v1"
DEFAULT_INGESTION_ENDPOINT = "https://ingestion.switchagents.ai"

# Every agent a plugin reports is a vendor-managed CLI.
AGENT_TYPE_MANAGED = 2

# Links the Agent to the Model it used (see build_model_dependency in events.py).
AISPM_DEPENDENCY_TYPE_MODEL = 1

# Throttle: on Stop, skip reporting unless enough time OR tokens accumulated.
STOP_MIN_INTERVAL_S = 60
STOP_MIN_TOKENS = 20000

# A session's first-ever report (no cursor yet) normally covers at most a
# couple of turns -- the first Stop never throttles, so a prior crashed/missed
# invocation can leave a small legitimate backlog. A backlog far past this,
# though, means the plugin was only just enabled partway through a session
# that already had substantial history, which shouldn't be uploaded silently.
# Comfortably above STOP_MIN_TOKENS so normal catch-up is never affected.
MID_SESSION_BACKFILL_TOKENS_THRESHOLD = 10 * STOP_MIN_TOKENS

# Report modes (switch_trust_mode userConfig option) -- see README.md's Report modes table.
REPORT_MODE_NONE = "none"
REPORT_MODE_CONDENSED = "condensed"
REPORT_MODE_TEXT = "text"
REPORT_MODE_FULL = "full"
VALID_REPORT_MODES = (
    REPORT_MODE_NONE,
    REPORT_MODE_CONDENSED,
    REPORT_MODE_TEXT,
    REPORT_MODE_FULL,
)
DEFAULT_REPORT_MODE = REPORT_MODE_FULL

PII_REDACTION_OFF = "off"
PII_REDACTION_DEFAULT = "default"
PII_REDACTION_STRICT = "strict"
PII_REDACTION_LEVELS = (PII_REDACTION_OFF, PII_REDACTION_DEFAULT, PII_REDACTION_STRICT)

HTTP_TIMEOUT_S = 8

HOOK_BUDGET_S = {"stop": 8.0, "end": 13.0}
MIN_POST_TIMEOUT_S = 1.0

STATE_MAX_AGE_S = 30 * 24 * 3600
STATE_MAX_SESSIONS = 500
GC_INTERVAL_S = 3600
GC_TIME_SLICE_S = 0.3

BREAKER_THRESHOLD = 3
BREAKER_BACKOFF_S = (60, 120, 240, 480, 900)

# Throttle for retrying user-email resolution once all fallbacks have failed
# (avoids a ~10s subprocess/network chain on every hook call).
USER_EMAIL_RETRY_INTERVAL_S = 3600

# The settings every plugin offers, by the name each asks for them: the API key,
# the ingestion environment, the report mode, a user-email override and the PII
# redaction level. Where a plugin stores them is its own business (a host-managed
# plugin setting, a config file key); the names are shared, so documentation and
# `status` output speak one vocabulary. Where the host persists a setting under
# one of these names, the name is a stored key and renaming it is a breaking
# change, so the plugin's own tests pin it to its manifest.
OPTION_SWITCH_TRUST_API_KEY = "switch_trust_api_key"
OPTION_SWITCH_TRUST_ENVIRONMENT = "switch_trust_environment"
OPTION_SWITCH_TRUST_MODE = "switch_trust_mode"
OPTION_SWITCH_TRUST_USER_EMAIL = "switch_trust_user_email"
OPTION_SWITCH_TRUST_PII_REDACTION = "switch_trust_pii_redaction"
