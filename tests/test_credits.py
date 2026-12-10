"""credits -> microcredits, and the pseudo-model's pricing row."""

from __future__ import annotations

import json
import math
import os

import pytest

from ccusage.fingerprints import make_model_fingerprint
from kirousage.credits import credits_to_microcredits
from kirousage.kiro_config import KIRO, MODEL_NAME

_PRICING = os.path.join(
    os.path.dirname(__file__), "..", "..", "cost", "default_model_pricing.json"
)


@pytest.mark.parametrize(
    "credits,expected",
    [
        (1, 1_000_000),
        (0.04, 40_000),
        (0.057274923383084576, 57_275),
        (0, 0),
        (-1.0, 0),
        (math.nan, 0),
        (math.inf, 0),
        (True, 0),
        ("1.5", 0),
        (None, 0),
        (1e12, 1_000_000_000_000),
    ],
)
def test_conversion(credits, expected) -> None:
    assert credits_to_microcredits(credits) == expected


def test_price_times_microcredits_is_dollars() -> None:
    # 0.91 credits at $0.02/credit; the rate is the row's input price per 1M tokens.
    assert credits_to_microcredits(0.91) * 0.02 / 1_000_000 == pytest.approx(0.0182)


def test_pricing_row_matches_the_plugin_model() -> None:
    """A missing row would silently price every Kiro interaction at 0."""
    if not os.path.isfile(_PRICING):
        pytest.skip("default_model_pricing.json is not available here")
    with open(_PRICING) as fh:
        rows = json.load(fh)["models"]
    wanted = make_model_fingerprint(KIRO.model_manufacturer, MODEL_NAME)
    match = [
        r
        for r in rows
        if make_model_fingerprint(r["manufacturer"], r["name"]) == wanted
    ]
    assert len(match) == 1
    assert match[0]["input_cost_per_1m_tok"] == 0.02  # $ per credit, list rate
    assert match[0]["output_cost_per_1m_tok"] == 0
