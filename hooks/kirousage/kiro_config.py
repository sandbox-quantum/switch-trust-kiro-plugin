"""Kiro's values: its wire identity, where its state and logs go, its throttle."""

from __future__ import annotations

from ccusage import locations
from ccusage.agent_config import AgentConfig

# Both the agent and the model are reported as Amazon's. The model manufacturer
# is part of the model fingerprint, so it must equal the `manufacturer` of the
# `kiro-credits` row in Switch Trust's model pricing table; changing either later
# orphans the pricing of rows already written.
KIRO = AgentConfig(
    sensor_type="kiro_plugin",
    asset_id="kiro",
    inventory_session_id="kiro",
    sensor_version="0.1.0",
    agent_library="Kiro",
    agent_supplier="Amazon",
    agent_manufacturer="Amazon",
    model_supplier="Amazon",
    model_manufacturer="Amazon",
)

# Kiro does not expose the real model, only credits, which are reported as
# "microcredits" input tokens of this pseudo-model (see credits.py).
MODEL_NAME = "kiro-credits"

# Agent names are "<AGENT_NAME_PREFIX> — <user email>".
AGENT_NAME_PREFIX = "Kiro"

# Kiro hooks get no host-provided data directory, so state is always under
# ~/.switch-trust/<STATE_DIRNAME>, next to config.json.
STATE_DIR_ENV = None
STATE_DIRNAME = "roi_kiro_plugin"
LOG_NAME = "kirousage.log"
LOG_TAG = "kirousage"
CONFIG_FILENAME = "config.json"

# The throttle and backfill thresholds count microcredits, not tokens.
# 1 credit = 1_000_000 microcredits = $0.02 at the list rate.
STOP_MIN_MICROCREDITS = 1_000_000
MID_SESSION_BACKFILL_MICROCREDITS = 20_000_000

# A session this long without a write is treated as ended for the stale sweep.
SWEEP_IDLE_S = 300


def configure_locations() -> None:
    """Point the shared state and log code at Kiro's directory and log file."""
    locations.configure(
        state_dir_env=STATE_DIR_ENV,
        state_dirname=STATE_DIRNAME,
        log_name=LOG_NAME,
        log_tag=LOG_TAG,
    )
