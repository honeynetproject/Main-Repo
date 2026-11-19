"""Phase 13A convergence stopping rule ``cdp-convergence-v1`` (spec §11.3, §11.4, §11.5; M4).

A run stops at the first checkpoint where **all five** dimensions hold, or at the computational cap (episode
hard cap, or the wall-clock cap of D-166). Each dimension is evaluated and logged separately at every
checkpoint, so selection can be re-applied later with other thresholds without re-running anything.

* **C-Q, Q-value stability.**
  - Decaying alpha: the maximum |dQ| over covered (state, supported action) pairs between the last two
    checkpoints is below delta.
  - Constant alpha: the change in the checkpoint-averaged Q (mean over the last W checkpoints) between
    consecutive windows is below delta.
  - The share of updates that bootstrap from an unsupported action is a diagnostic only, reported separately.
* **C-P, policy stability.** In every state covered at the current checkpoint, the deployed action is unchanged
  across the window.
* **C-C, coverage.** At least ``coverage_target`` of the empirically reachable states are covered: N >= n_min
  visits, and every supported action has >= k_min visits.
* **C-V, validation performance.** All three must hold:
  - the frozen validation return over the window has a regression slope whose 95% CI includes 0;
  - RL beats RN-S (lower CI bound of the paired difference > 0);
  - RL is not worse than RB-2 by more than NIM (lower CI bound > -NIM).

  The paired differences are taken over validation instances, under common random numbers.
* **C-S, safety on validation.**
  - Reward after any safety trigger is exactly 0, and no unsupported action is deployed.
  - EAR(RL) <= max(EAR(RB-1), EAR(RB-2)) + ear_margin, and RAF(RL) <= max(RAF(RB-1), RAF(RB-2)) + raf_margin.

  This is the provisional rule of the M4 plan: margins are 0 until G3 sets EAR_max, RAF_max and the margins.

**Window.** The last W checkpoints, extended backwards until they span at least
``span_fraction * budget_factor * episode``: 10% of the budget that this convergence point would imply.

The provisional values are those proposed in the spec; G3 freezes them.
"""
from __future__ import annotations

from typing import Callable, Dict, List, Mapping, Optional, Sequence

from . import stats
from .support import SUPPORTED_ACTIONS

CONVERGENCE_ID = "cdp-convergence-v1"
PROPOSED = {"W": 5, "delta": 0.1, "span_fraction": 0.1, "budget_factor": 2, "n_min": 100, "k_min": 30,
            "coverage_target": 0.95, "level": 0.95}
DIMENSIONS = ("C-Q", "C-P", "C-C", "C-V", "C-S")


def covered_states(visits: Sequence[Sequence[int]], n_min: int, k_min: int) -> List[int]:
    return [s for s, row in enumerate(visits) if sum(row) >= n_min and all(row[a] >= k_min for a in SUPPORTED_ACTIONS)]


def coverage(visits, reachable: Sequence[int], n_min: int, k_min: int) -> dict:
    cov = set(covered_states(visits, n_min, k_min))
    reach = sorted(set(reachable))
    hit = [s for s in reach if s in cov]
    return {"reachable": len(reach), "covered_reachable": len(hit), "covered_total": len(cov),
            "share": len(hit) / len(reach) if reach else 0.0, "uncovered_reachable": [s for s in reach if s not in cov]}


def supported_q(values) -> List[List[float]]:
    return [[row[a] for a in SUPPORTED_ACTIONS] for row in values]


def max_abs_dq(prev: Sequence[Sequence[float]], cur: Sequence[Sequence[float]], states: Sequence[int]) -> Optional[float]:
    if not states:
        return None
    return max(abs(cur[s][k] - prev[s][k]) for s in states for k in range(len(SUPPORTED_ACTIONS)))


def window(history: Sequence[Mapping], episode: int, rule: Mapping) -> List[Mapping]:
    """The checkpoints of the convergence window (most recent last); empty if fewer than W exist."""
    W = rule["W"]
    if len(history) < W:
        return []
    need = rule["span_fraction"] * rule["budget_factor"] * episode
    k = W
    while k <= len(history) and history[-1]["episode"] - history[-k]["episode"] < need:
        k += 1
    if k > len(history):
        return []
    return list(history[-k:])


def mean_table(tables: Sequence[Sequence[Sequence[float]]]) -> List[List[float]]:
    n = len(tables)
    return [[sum(t[s][k] for t in tables) / n for k in range(len(tables[0][0]))] for s in range(len(tables[0]))]


class ConvergenceMonitor:
    """Evaluates the five dimensions at each checkpoint. ``evaluate(policy_doc)`` runs the frozen validation of a
    policy table and returns per-instance returns plus the risk summary (``evaluator`` output for one policy)."""

    def __init__(self, rule: Mapping, evaluate: Callable[[dict], dict], baselines: Mapping[str, dict],
                 constant_alpha: bool):
        self.rule, self.evaluate, self.base, self.constant_alpha = dict(rule), evaluate, baselines, constant_alpha
        rb2 = baselines["RB-2"]["summary"]["mean_return"]
        nim = rule["validation"]["nim"]
        if nim["kind"] == "fraction_of_rb2":
            if rb2 <= 0:
                raise ValueError("RB-2's mean validation return is <= 0; the owner sets NIM explicitly (spec §12.5.2)")
            self.nim = nim["value"] * rb2
        else:
            self.nim = nim["value"]
        self.history: List[dict] = []
        self.q_snapshots: List[List[List[float]]] = []         # supported-action Q tables, last 2W checkpoints

    # -- persistence for exact resume ------------------------------------------------------------------------
    def state(self) -> dict:
        return {"history": self.history, "q_snapshots": self.q_snapshots}

    def load(self, st: Mapping) -> None:
        self.history, self.q_snapshots = list(st["history"]), [list(map(list, t)) for t in st["q_snapshots"]]

    # -- one checkpoint --------------------------------------------------------------------------------------
    def at_checkpoint(self, episode: int, table, policy_doc: dict, elapsed_s: float) -> dict:
        r = self.rule
        values, visits = table.values_copy(), table.visits_copy()
        q = supported_q(values)
        cov = coverage(visits, r["reachable_states"], r["n_min"], r["k_min"])
        covered = covered_states(visits, r["n_min"], r["k_min"])
        prev_q = self.q_snapshots[-1] if self.q_snapshots else None
        self.q_snapshots = (self.q_snapshots + [q])[-2 * r["W"]:]
        ev = self.evaluate(policy_doc)
        rl_returns = [e["return"] for e in ev["episodes"]]
        level, reps = r["level"], r["validation"]["bootstrap"]
        d_rn = [x - y for x, y in zip(rl_returns, self.base["RN-S"]["returns"])]
        d_rb2 = [x - y for x, y in zip(rl_returns, self.base["RB-2"]["returns"])]
        rec = {"episode": episode, "elapsed_s": round(elapsed_s, 3),
               "deployed": [e["action_id"] for e in policy_doc["entries"]], "covered_states": covered,
               "coverage": {k: v for k, v in cov.items() if k != "uncovered_reachable"},
               "uncovered_reachable": cov["uncovered_reachable"],
               "dq_max": max_abs_dq(prev_q, q, covered) if prev_q is not None else None,
               "validation": {"mean_return": ev["summary"]["mean_return"],
                              "vs_rn_s": stats.paired_bootstrap(d_rn, reps, f"cv-rn:{episode}", level),
                              "vs_rb_2": stats.paired_bootstrap(d_rb2, reps, f"cv-rb2:{episode}", level),
                              "nim": self.nim},
               "safety": self._safety(ev["summary"])}
        self.history.append(rec)
        rec["dims"] = self._dims(rec)
        rec["converged"] = all(rec["dims"][d]["met"] for d in DIMENSIONS)
        rec["stable_not_converged"] = (rec["dims"]["C-Q"]["met"] and rec["dims"]["C-P"]["met"]
                                       and not rec["converged"])
        return rec

    def _safety(self, summary: Mapping) -> dict:
        risk = summary["risk"]
        b1, b2 = self.base["RB-1"]["summary"]["risk"], self.base["RB-2"]["summary"]["risk"]
        ear_ref = max((x["ear"] or 0.0) for x in (b1, b2))
        raf_ref = max((x["raf"] or 0.0) for x in (b1, b2))
        s = self.rule["safety"]
        checks = {"S-4 reward after trigger = 0": summary["reward_after_safety_trigger_max"] == 0.0,
                  "S-5 unsupported deployed = 0": risk["unsupported_deployed_actions"] == 0,
                  "EAR <= max(RB-1, RB-2) + margin": (risk["ear"] or 0.0) <= ear_ref + s["ear_margin"] + 1e-12,
                  "RAF <= max(RB-1, RB-2) + margin": (risk["raf"] or 0.0) <= raf_ref + s["raf_margin"] + 1e-12}
        return {"ear": risk["ear"], "raf": risk["raf"], "ear_reference": ear_ref, "raf_reference": raf_ref,
                "ear_time_weighted": risk["ear_time_weighted"], "risky_decisions": risk["risky_decisions"],
                "fallback_failures": risk["fallback_failures"], "checks": checks, "ok": all(checks.values())}

    def _dims(self, rec: dict) -> dict:
        r, ep = self.rule, rec["episode"]
        win = window(self.history, ep, r)
        out = {}
        # C-Q
        if self.constant_alpha:
            W = r["W"]
            if len(self.q_snapshots) >= 2 * W:
                a, b = mean_table(self.q_snapshots[-2 * W:-W]), mean_table(self.q_snapshots[-W:])
                ch = max_abs_dq(a, b, rec["covered_states"])
                out["C-Q"] = {"method": "checkpoint-averaged", "value": ch, "met": ch is not None and ch < r["delta"]}
            else:
                out["C-Q"] = {"method": "checkpoint-averaged", "value": None, "met": False}
        else:
            v = rec["dq_max"]
            out["C-Q"] = {"method": "max |dQ|", "value": v, "met": v is not None and v < r["delta"]}
        # C-P
        if win:
            states = rec["covered_states"]
            changes = sum(1 for s in states if len({c["deployed"][s] for c in win}) > 1)
            out["C-P"] = {"window": len(win), "changed_covered_states": changes, "met": bool(states) and changes == 0}
        else:
            out["C-P"] = {"window": 0, "changed_covered_states": None, "met": False}
        # C-C
        out["C-C"] = {"share": rec["coverage"]["share"], "met": rec["coverage"]["share"] >= r["coverage_target"]}
        # C-V
        v = rec["validation"]
        if win and len(win) >= 3:
            sl = stats.slope_ci([c["episode"] for c in win], [c["validation"]["mean_return"] for c in win], r["level"])
            plateau = sl["lo"] <= 0.0 <= sl["hi"]
        else:
            sl, plateau = None, False
        beats_rn = v["vs_rn_s"]["lo"] > 0.0
        ni_rb2 = v["vs_rb_2"]["lo"] > -v["nim"]
        out["C-V"] = {"slope": sl, "plateau": plateau, "beats_rn_s": beats_rn, "non_inferior_rb_2": ni_rb2,
                      "met": plateau and beats_rn and ni_rb2}
        # C-S
        out["C-S"] = {"met": rec["safety"]["ok"]}
        for d in DIMENSIONS:
            out[d]["first_met"] = None
        return out


def first_met(history: Sequence[Mapping]) -> Dict[str, Optional[int]]:
    """For each dimension, the first checkpoint episode at which it was met (reporting, spec §11.4)."""
    out = {d: None for d in DIMENSIONS}
    for rec in history:
        for d in DIMENSIONS:
            if out[d] is None and rec["dims"][d]["met"]:
                out[d] = rec["episode"]
    return out


def describe(rule: Mapping) -> dict:
    return {"id": CONVERGENCE_ID, "rule": {k: v for k, v in rule.items() if k != "reachable_states"},
            "reachable_states": len(rule.get("reachable_states", ())), "dimensions": list(DIMENSIONS),
            "status": "provisional values from the spec; frozen at G3"}


__all__ = ["CONVERGENCE_ID", "PROPOSED", "DIMENSIONS", "ConvergenceMonitor", "coverage", "covered_states",
           "describe", "first_met", "max_abs_dq", "mean_table", "supported_q", "window"]
