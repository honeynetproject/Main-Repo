"""Phase 13A: checks on transition logs.

* ``verify_q_updates`` (AC-2a): replays a run's transition records, in order, into a fresh zero
  table and checks that every record satisfies the Q-learning update **exactly** (bit for bit):
  ``previous_q`` equals the replayed Q(s, a); for a non-terminal transition ``bootstrap_value``
  equals max over all nine Q(s', .) and ``bootstrap_action`` is its lowest-ID argmax;
  ``target`` = r (terminal) or r + gamma * bootstrap_value; ``updated_q`` = Q + alpha * (target - Q),
  using the logged alpha and gamma. Any difference raises ``LogVerificationError``.
* ``phase12_projection`` (spec §6.8): projects a record onto the Phase 12 simulator's fields, so a
  compatibility run's log can be compared byte for byte with the approved Phase 12 log.
"""
from __future__ import annotations

import hashlib
from typing import Iterable, Mapping

from ai_core.observations.encoder import N_STATES

from .canonical import canonical_line

# The fields of a Phase 12 project-reward transition record (ai_core/rl/simulator.py).
PHASE12_RECORD_KEYS = ("episode_id", "scenario", "step", "session_id", "state_id", "state_features", "action_id",
                       "action_code", "action_description", "selection_mode", "reward", "reward_source",
                       "next_state_id", "next_state_features", "previous_q", "target", "updated_q", "terminal",
                       "terminal_reason", "classification_available", "classification_reason", "outcome",
                       "reward_components")

# Compatibility anchor (spec §6.8, D-144): Phase 12 C0, seed 20261116, 1,000 episodes.
COMPAT_ANCHOR = {"seed": 20261116, "episodes": 1000, "reward_config": "C0",
                 "table_sha256": "b3adf597f63a7740623e653ea10c9f222cfc1c5ec41d87476ed961b62b6fa7a4",
                 "log_sha256": "15f46835f9b6a10f5380b47b8c81edf13a3f8fe71c7b39aa82f271c26addc75c",
                 "source": "docs/phases/evidence/phase12_experiments.json (C0, seed 20261116)"}


class LogVerificationError(AssertionError):
    pass


def phase12_projection(record: Mapping) -> dict:
    return {k: record[k] for k in PHASE12_RECORD_KEYS}


def phase12_projection_sha256(records: Iterable[Mapping]) -> str:
    h = hashlib.sha256()
    for r in records:
        h.update(canonical_line(phase12_projection(r)))
    return h.hexdigest()


def verify_q_updates(records: Iterable[Mapping]) -> dict:
    q = [[0.0] * 9 for _ in range(N_STATES)]
    visits = [[0] * 9 for _ in range(N_STATES)]
    n = terminal = 0
    for r in records:
        where = f"{r.get('episode_id')} step {r.get('step')}"
        s, a = r["state_id"], r["action_id"]
        reward, alpha, gamma = r["reward"], r["alpha"], r["gamma"]
        if r["previous_q"] != q[s][a]:
            raise LogVerificationError(f"{where}: previous_q {r['previous_q']!r} != replayed {q[s][a]!r}")
        if r["terminal"]:
            terminal += 1
            if r["next_state_id"] is not None or r["bootstrap_value"] is not None:
                raise LogVerificationError(f"{where}: a terminal transition has no next state or bootstrap")
            target = reward
        else:
            row = q[r["next_state_id"]]
            best = max(row)
            if r["bootstrap_value"] != best or r["bootstrap_action"] != row.index(best):
                raise LogVerificationError(f"{where}: bootstrap {r['bootstrap_value']!r}/{r['bootstrap_action']!r} "
                                           f"!= replayed {best!r}/{row.index(best)}")
            if r["unsupported_bootstrap"] != (row.index(best) in (3, 4, 5, 6, 7)):
                raise LogVerificationError(f"{where}: unsupported_bootstrap flag is wrong")
            target = reward + gamma * best
        if r["target"] != target:
            raise LogVerificationError(f"{where}: target {r['target']!r} != {target!r}")
        updated = q[s][a] + alpha * (target - q[s][a])
        if r["updated_q"] != updated:
            raise LogVerificationError(f"{where}: updated_q {r['updated_q']!r} != {updated!r}")
        q[s][a] = updated
        visits[s][a] += 1
        n += 1
    return {"transitions_verified": n, "terminal_transitions": terminal, "replayed_values": q,
            "replayed_visits": visits}
