"""Phase 11 v2 state gate (AC11v2-5): the committed evidence equals a fresh replay of the sanitized lab capture, and
it stays PENDING with its limits stated (fixture reachability is never live coverage)."""
import importlib.util
import json
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
_spec = importlib.util.spec_from_file_location("state_gate", ROOT / "scripts/phase11v2/state_gate.py")
GATE = importlib.util.module_from_spec(_spec)
_spec.loader.exec_module(GATE)


def test_committed_evidence_matches_a_fresh_run():
    assert GATE.main(["--check"]) == 0


def test_evidence_is_pending_and_states_its_limits():
    ev = json.loads(GATE.EVIDENCE.read_text())
    assert ev["verdict"] == "PENDING" and "not live coverage" in ev["evidence_label"]
    assert ev["state_version"] == "cdp-adaptive-state-v1"
    assert any("profile_family" in x for x in ev["not_measurable_without_the_simulator"])
    assert ev["counts"]["decisions"] == ev["counts"]["opening_decisions"] + ev["counts"]["command_decisions"]
    assert sum(ev["reachability"]["visits_per_state"].values()) == ev["counts"]["decisions"]
