"""Credits to synthetic tokens.

Kiro reports credits, the wire format carries tokens. Credits are sent as
"microcredits", input tokens of the pseudo-model `kiro-credits`, whose price per
1M input tokens is the dollars-per-credit rate (server side, in
default_model_pricing.json, with per-tenant overrides). Cost then comes out as
credits x rate with no change to the cost API.
"""

from __future__ import annotations

import math

MICROCREDITS_PER_CREDIT = 1_000_000
# A single turn costing a million credits is not real; clamp rather than emit
# a value that could overflow a downstream integer.
_MAX_CREDITS = 1_000_000.0


def credits_to_microcredits(credits: object) -> int:
    """Round a credit amount to whole microcredits; anything unusable is 0."""
    if isinstance(credits, bool) or not isinstance(credits, (int, float)):
        return 0
    if not math.isfinite(credits) or credits <= 0:
        return 0
    return round(min(float(credits), _MAX_CREDITS) * MICROCREDITS_PER_CREDIT)
