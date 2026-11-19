"""Phase 13A (spec §6.7): deterministic run metrics.

Everything here is a pure function of the transition and episode records, accumulated in a fixed
order, and stored as JSON in every checkpoint, so a resumed run continues the same sums and ends
with metrics identical to an uninterrupted run (AC-1). No wall-clock value is ever recorded here.

M1 records learning curves per window of episodes (mean return, mean |dQ| over all updates),
counts of actions, selection modes, outcomes and terminal reasons, truncations, unsupported
bootstrapping (a diagnostic, D-137), and the greedy-action change count between checkpoints over
the nine actions. Coverage, covered-pair |dQ|, the policy table and validation metrics are added by
later milestones; they need thresholds fixed at G3 or the frozen evaluator (M2).
"""
from __future__ import annotations

import copy
from typing import List, Optional

from ai_core.observations.encoder import N_STATES

UNSUPPORTED_ACTIONS = frozenset({3, 4, 5, 6, 7})     # B-F (D-130)


def _zero_window(index: int, first_episode: int) -> dict:
    return {"window": index, "first_episode": first_episode, "episodes": 0, "steps": 0, "return_sum": 0.0,
            "abs_dq_sum": 0.0}


def empty_metrics(window_episodes: int) -> dict:
    return {"window_episodes": window_episodes, "episodes": 0, "steps": 0, "return_sum": 0.0, "abs_dq_sum": 0.0,
            "action_counts": [0] * 9, "selection_modes": {"explore": 0, "exploit": 0},
            "outcomes": {}, "outcome_codes": {}, "terminal_reasons": {}, "truncated_episodes": 0,
            "safety_trigger_episodes": 0, "closing_decisions": 0, "unsupported_selections": 0,
            "bootstrap_updates": 0, "unsupported_bootstrap": 0,
            "current_window": _zero_window(0, 0), "windows": [], "checkpoints": [], "previous_greedy": None}


def _bump(d: dict, key) -> None:
    k = "null" if key is None else str(key)
    d[k] = d.get(k, 0) + 1


class RunMetrics:
    def __init__(self, state: dict):
        self.s = state

    @classmethod
    def new(cls, window_episodes: int) -> "RunMetrics":
        return cls(empty_metrics(window_episodes))

    @classmethod
    def from_dict(cls, state: dict) -> "RunMetrics":
        return cls(copy.deepcopy(state))

    def to_dict(self) -> dict:
        return copy.deepcopy(self.s)

    def add_transition(self, rec: dict) -> None:
        s = self.s
        dq = abs(rec["updated_q"] - rec["previous_q"])
        s["steps"] += 1
        s["abs_dq_sum"] += dq
        s["action_counts"][rec["action_id"]] += 1
        s["selection_modes"][rec["selection_mode"]] += 1
        _bump(s["outcomes"], rec["outcome"])
        _bump(s["outcome_codes"], rec["outcome_code"])
        if rec["action_id"] in UNSUPPORTED_ACTIONS:
            s["unsupported_selections"] += 1
        if rec["terminal_reason"] == "session_closed":
            s["closing_decisions"] += 1
        if rec["bootstrap_action"] is not None:
            s["bootstrap_updates"] += 1
            s["unsupported_bootstrap"] += int(bool(rec["unsupported_bootstrap"]))
        w = s["current_window"]
        w["steps"] += 1
        w["abs_dq_sum"] += dq

    def add_episode(self, ep: dict) -> None:
        s = self.s
        s["episodes"] += 1
        s["return_sum"] += ep["total_reward"]
        _bump(s["terminal_reasons"], ep["terminal_reason"])
        s["truncated_episodes"] += int(ep["truncated"])
        s["safety_trigger_episodes"] += int(ep["safety_trigger"])
        w = s["current_window"]
        w["episodes"] += 1
        w["return_sum"] += ep["total_reward"]
        if w["episodes"] == s["window_episodes"]:
            self._close_window()

    def _close_window(self) -> None:
        s, w = self.s, self.s["current_window"]
        s["windows"].append({"window": w["window"], "first_episode": w["first_episode"],
                             "last_episode": w["first_episode"] + w["episodes"] - 1, "episodes": w["episodes"],
                             "steps": w["steps"], "mean_return": w["return_sum"] / w["episodes"],
                             "mean_abs_dq": (w["abs_dq_sum"] / w["steps"]) if w["steps"] else None})
        s["current_window"] = _zero_window(w["window"] + 1, w["first_episode"] + w["episodes"])

    def record_checkpoint(self, episode_index: int, greedy: List[Optional[int]]) -> dict:
        """Greedy (lowest-ID argmax over nine) per visited state; None for unvisited states."""
        prev = self.s["previous_greedy"]
        visited = sum(1 for g in greedy if g is not None)
        changed = None if prev is None else sum(1 for a, b in zip(prev, greedy)
                                                 if a is not None and b is not None and a != b)
        entry = {"episode_index": episode_index, "visited_states": visited, "greedy_changes_since_previous": changed}
        self.s["checkpoints"].append(entry)
        self.s["previous_greedy"] = list(greedy)
        return entry

    def summary(self) -> dict:
        s = self.s
        out = {k: copy.deepcopy(v) for k, v in s.items() if k not in ("previous_greedy", "current_window")}
        out["mean_return"] = s["return_sum"] / s["episodes"] if s["episodes"] else None
        out["mean_abs_dq"] = s["abs_dq_sum"] / s["steps"] if s["steps"] else None
        out["unsupported_bootstrap_share"] = (s["unsupported_bootstrap"] / s["bootstrap_updates"]
                                              if s["bootstrap_updates"] else None)
        out["open_window"] = copy.deepcopy(s["current_window"])
        return out


def greedy_vector(table) -> List[Optional[int]]:
    """Lowest-ID argmax over all nine actions per state, None for never-visited states."""
    out: List[Optional[int]] = []
    for s in range(N_STATES):
        if sum(table.visits(s, a) for a in range(9)) == 0:
            out.append(None)
        else:
            row = table.row(s)
            out.append(row.index(max(row)))
    return out
