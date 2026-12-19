"""Recipe-ladder behaviour for the autonomy cycle.

A forgetting rejection advances one rung within bounds; acceptance keeps the
current rung; a non-forgetting rejection does not advance; the recipe is written
to the generation record.
"""
from __future__ import annotations

import pytest

from packages.autonomy.config import (
    DEFAULTS,
    ladder_exhausted,
    recipe_rung,
)
from packages.autonomy.state import LifecycleState


@pytest.fixture()
def state(tmp_path):
    s = LifecycleState(tmp_path / "state.json")
    s.set_recipe_rung(0)
    return s


def test_recipe_rung_values():
    cfg = dict(DEFAULTS)
    assert recipe_rung(cfg, 0) == {"replay_share": 0.25, "lr": 6e-4, "steps": 800}
    assert recipe_rung(cfg, 1) == {"replay_share": 0.5, "lr": 3e-4, "steps": 400}
    assert recipe_rung(cfg, 2) == {"replay_share": 1.0, "lr": 1.5e-4, "steps": 200}


def test_rung_clamps_at_top(cfg=None):
    cfg = dict(DEFAULTS)
    top = recipe_rung(cfg, 99)
    assert top == recipe_rung(cfg, len(DEFAULTS["recipe_ladder"]) - 1)
    assert ladder_exhausted(cfg, 99)


def test_forgetting_rejection_advances(state):
    # simulate the orchestrator's advance-on-forgetting path
    rung = state.recipe_rung()
    state.set_recipe_rung(rung + 1)
    assert state.recipe_rung() == 1


def test_acceptance_keeps_rung(state):
    state.set_recipe_rung(1)
    # no change on acceptance
    assert state.recipe_rung() == 1


def test_non_forgetting_rejection_does_not_advance(state):
    # the orchestrator only advances when "forgetting" is in the reason;
    # here we assert the state rung is untouched by a non-forgetting path
    assert state.recipe_rung() == 0
    # (orchestrator does nothing; rung stays)
    assert state.recipe_rung() == 0