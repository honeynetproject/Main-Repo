"""Phase 12 v2: analysis helpers for run reports (RL_ADAPTIVE_AGENT §5; D-268). Standard library only.

Input: the tracker's decision or update records (``state_id`` and ``selected_action``; update records also carry
``reward_components``). Collapse is described as in D-127: distinct actions, the largest single-action share and the
entropy of the action frequencies, overall and per state, with no pass/fail threshold. The thresholds belong to the
Phase 13C acceptance plan (OI-R2), which also compares the largest component share with its 70% criterion.
"""
from __future__ import annotations

import math
from collections import Counter, defaultdict
from typing import Dict, Iterable, Mapping


def action_frequency(records: Iterable[Mapping]) -> Dict[int, Counter]:
    """state_id -> Counter of the selected actions."""
    freq = defaultdict(Counter)
    for r in records:
        freq[r["state_id"]][r["selected_action"]] += 1
    return dict(freq)


def describe(counts: Counter) -> dict:
    """Collapse descriptors of one action-frequency Counter."""
    total = sum(counts.values())
    if not total:
        return {"n": 0, "distinct": 0, "largest_share": 0.0, "entropy_bits": 0.0}
    shares = [n / total for n in counts.values()]
    return {"n": total, "distinct": len(counts), "largest_share": max(shares),
            "entropy_bits": 0.0 - math.fsum(p * math.log2(p) for p in shares)}


def collapse(records: Iterable[Mapping]) -> dict:
    """Collapse descriptors over all records and per state."""
    freq = action_frequency(records)
    return {"overall": describe(sum(freq.values(), Counter())),
            "per_state": {s: describe(c) for s, c in sorted(freq.items())}}


def component_shares(records: Iterable[Mapping]) -> Dict[str, float]:
    """Each reward component's share of the absolute return: sum of |value| over records, over the same sum for all
    components."""
    absum = defaultdict(list)
    for r in records:
        for name, v in r["reward_components"].items():
            absum[name].append(abs(v))
    sums = {name: math.fsum(vs) for name, vs in absum.items()}
    total = math.fsum(sums.values())
    return {name: (v / total if total else 0.0) for name, v in sorted(sums.items())}
