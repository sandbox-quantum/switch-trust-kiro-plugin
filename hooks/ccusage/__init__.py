"""Shared implementation package for an agent usage reporter.

Everything here is agent-agnostic. What differs per agent is an `AgentConfig`
(agent_config.py: what goes on the wire, passed explicitly to the functions that
build events and identity) and where state and logs go (locations.py, configured
once at startup). Both are defined in the plugin's own module; so are the
agent-specific parts (transcript parser, settings, entrypoint), which live
alongside this package, not in it.
"""
