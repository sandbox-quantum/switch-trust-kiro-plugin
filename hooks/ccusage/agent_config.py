"""What identifies one agent's plugin on the wire: the values every event carries.

Every plugin that reports agent usage shares this package. What differs between
agents on the wire is data, not logic: the sensor and asset ids stamped on every
event and the agent and model provenance. A plugin describes itself with one
frozen `AgentConfig`, defined in a module of its own (so a shipped plugin
contains no other agent's values), and its entrypoint passes it to the functions
that build events and identity. There is no global and no default.

Where files and logs go is not on the wire; see locations.py.
"""

from __future__ import annotations

from dataclasses import dataclass


@dataclass(frozen=True)
class AgentConfig:
    # Wire identity, stamped on every Event.
    sensor_type: str
    asset_id: str
    inventory_session_id: str  # static org-wide session, for inventory currentness
    sensor_version: str

    # Agent provenance (the Agent message).
    agent_library: str
    agent_supplier: str
    agent_manufacturer: str
    # Model provenance (the Model message and the Agent's model dependency).
    # `model_manufacturer` is part of the model fingerprint, so it must match
    # the manufacturer of the same model's row in default_model_pricing.json.
    model_supplier: str
    model_manufacturer: str
