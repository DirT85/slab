"""Convergence and next-objective selection for the autonomy loop.

A converged objective is skipped; the first unconverged, data-ready objective
is selected; state survives reload; an all-converged world idles.
"""
import json

from packages.autonomy.objectives import next_unconverged_objective, OBJECTIVES
from packages.autonomy.state import LifecycleState


def _tmp_state(tmp_path, monkeypatch):
    p = tmp_path / "state.json"
    monkeypatch.setattr("packages.autonomy.config.STATE_PATH", p)
    s = LifecycleState(p)
    s.save()
    return s


def test_converged_objective_is_skipped(tmp_path, monkeypatch):
    s = _tmp_state(tmp_path, monkeypatch)
    obj0 = next(iter(OBJECTIVES))
    s.mark_converged(obj0, {"reason": "test", "metrics": {}})
    # data readiness is tested elsewhere; here only selection matters
    monkeypatch.setattr("packages.autonomy.objectives.objective_ready", lambda o: (True, ""))
    obj, reason = next_unconverged_objective(s.converged_objectives())
    if len(OBJECTIVES) == 1:
        assert obj is None and reason == "all objectives converged"
    else:
        assert obj is not None and obj.id != obj0


def test_second_objective_selected_when_present(monkeypatch):
    # register a second objective behind the first; first converged -> second selected
    from packages.autonomy.objectives import Objective
    monkeypatch.setitem(OBJECTIVES, "solana-dev",
                        Objective(id="solana-dev", name="dev", train="solana_docs",
                                  eval="solana_docs", forgetting=["tinystories"],
                                  description="test", mix={"solana_docs": 1.0, "tinystories": 0.25}))
    obj0 = next(iter(OBJECTIVES))
    converged = {obj0}
    # treat every objective as data-ready so selection-order is what we test
    monkeypatch.setattr("packages.autonomy.objectives.objective_ready", lambda o: (True, ""))
    obj, reason = next_unconverged_objective(converged)
    assert obj is not None and obj.id == "solana-dev"


def test_state_survives_reload(tmp_path, monkeypatch):
    s = _tmp_state(tmp_path, monkeypatch)
    s.mark_converged("solana-docs", {"reason": "test", "metrics": {"x": 1}})
    s2 = LifecycleState(s.path)
    assert "solana-docs" in s2.converged_objectives()
    assert s2.load()["recipe_rung"] == 0  # reset for next objective


def test_no_objective_idles(monkeypatch):
    monkeypatch.setattr("packages.autonomy.objectives.OBJECTIVES", {})
    obj, reason = next_unconverged_objective(set())
    assert obj is None and reason == "all objectives converged"