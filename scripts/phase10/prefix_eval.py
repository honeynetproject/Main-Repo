"""Phase 10 offline prefix-policy evaluation library (docs/phases/PHASE10_SPECIFICATION.md).

Offline only: nothing in ai_core imports this module, and it never writes to the dataset or to Cowrie
logs. It reuses, unchanged:
  * the training notebook's split (reconstructed and checked against the saved *_labels.npy);
  * the Phase 7 text builder ai_core.sessions.fullsession.build_full_session (training preprocessing);
  * the Phase 8 label order (ai_core.classifier.contract.LABELS) and threshold.

Two kinds of comparison are kept strictly apart:
  * classification metrics (precision/recall/F1) - only against ground truth that describes the
    evaluated input: full-session labels on the FULL session, or annotated prefix labels;
  * prefix/full-session agreement ("stability") - prefix predictions compared with the model's own
    full-session prediction. This is never accuracy and is never labelled as such.
"""
from __future__ import annotations

import hashlib
import json
import math
from collections import Counter, defaultdict
from dataclasses import dataclass, field
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

import numpy as np

from ai_core.classifier.contract import LABELS
from ai_core.sessions.fullsession import build_full_session

FULL = "full"
SEPARATOR = " ; "
GROUND_TRUTH_KINDS = ("full_session_labels_on_full_session", "prefix_annotations")
STABILITY_KIND = "prefix_full_session_agreement"


class GroundTruthError(ValueError):
    """Raised when labels are used as ground truth for inputs they do not describe."""


# ---- configuration --------------------------------------------------------------------------------
def load_config(path) -> dict:
    cfg = json.loads(Path(path).read_text(encoding="utf-8"))
    lengths = cfg["prefix_lengths"]
    if lengths != sorted(set(lengths)) or not all(isinstance(k, int) and k > 0 for k in lengths):
        raise ValueError("prefix_lengths must be strictly increasing positive integers")
    if not set(cfg["required_prefix_lengths"]) <= set(lengths):
        raise ValueError("required_prefix_lengths must be a subset of prefix_lengths")
    return cfg


def config_hash(cfg: Mapping) -> str:
    return hashlib.sha256(json.dumps(cfg, sort_keys=True, separators=(",", ":")).encode()).hexdigest()[:16]


# ---- split -------------------------------------------------------------------------------------------
def reconstruct_split(n_rows: int, cfg_split: Mapping) -> Dict[str, np.ndarray]:
    """The training notebook's split: test = 20 % of rows, then val = 25 % of the remainder."""
    from sklearn.model_selection import train_test_split
    idx = np.arange(n_rows)
    rest, test = train_test_split(idx, test_size=cfg_split["test_size"], random_state=cfg_split["random_state"])
    train, val = train_test_split(rest, test_size=cfg_split["val_size_of_remaining"],
                                  random_state=cfg_split["random_state"])
    return {"train": train, "val": val, "test": test}


def assert_disjoint(split: Mapping[str, np.ndarray], session_ids: Optional[Sequence] = None) -> None:
    """No row - and, when ids are given, no original session id - may appear in two partitions."""
    names = list(split)
    for i, a in enumerate(names):
        for b in names[i + 1:]:
            if set(split[a].tolist()) & set(split[b].tolist()):
                raise AssertionError(f"rows overlap between {a} and {b}")
            if session_ids is not None:
                ia = {session_ids[r] for r in split[a]}
                ib = {session_ids[r] for r in split[b]}
                if ia & ib:
                    raise AssertionError(f"session ids overlap between {a} and {b}")


def label_matrix(label_sets: Sequence[Iterable[str]]) -> np.ndarray:
    return np.array([[l in set(s) for l in LABELS] for s in label_sets], dtype=np.int64)


def verify_split_against_saved_labels(split, y: np.ndarray, processed_dir) -> Dict[str, bool]:
    out = {}
    for name, ix in split.items():
        p = Path(processed_dir) / f"{name}_labels.npy"
        saved = np.load(p)
        out[name] = bool(saved.shape == y[ix].shape and (saved == y[ix]).all())
    return out


# ---- commands and prefixes ------------------------------------------------------------------------
def split_commands(raw_session: str) -> List[str]:
    """Dataset raw format: commands joined by ' ; ' with a trailing ' ;' (the inverse of
    ai_core.sessions.fullsession.raw_session_string)."""
    if not isinstance(raw_session, str) or not raw_session.endswith(" ;"):
        raise ValueError("raw session does not end with ' ;'")
    return raw_session[:-2].split(SEPARATOR)


def nonempty_positions(commands: Sequence[str]) -> List[int]:
    """Commands that count toward checkpoints. Whitespace-only entries do not count (as in Phase 7,
    D-059), but they are kept inside a prefix so the text matches the full session exactly."""
    return [i for i, c in enumerate(commands) if c.strip()]


def prefix_commands(commands: Sequence[str], k: int) -> Optional[List[str]]:
    """The first k counted commands (plus any empty entries between them), in original order.
    None when the session has fewer than k commands - never padded or duplicated."""
    if not isinstance(k, int) or k <= 0:
        raise ValueError("k must be a positive int")
    pos = nonempty_positions(commands)
    if len(pos) < k:
        return None
    return list(commands[: pos[k - 1] + 1])


def text_fingerprint(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def command_name_sequence(commands: Sequence[str]) -> Tuple[str, ...]:
    """Campaign 'shape': the first word of each counted command."""
    return tuple((c.split() or [""])[0] for c in commands if c.strip())


def sequence_key(seq: Sequence[str]) -> str:
    return hashlib.sha256("\x1f".join(seq).encode("utf-8")).hexdigest()[:16]


@dataclass
class PrefixRecord:
    row: int
    session_id: str
    split: str
    prefix: object                 # int k or "full"
    n_commands_session: int
    n_commands_prefix: int
    command_end_index: int         # index (into the ' ; '-split list) of the last command included
    text_fingerprint: str
    text_chars: int
    equals_full_text: bool
    text: str = field(repr=False, default="")   # kept in memory only; never written to results

    def public(self) -> dict:
        d = dict(self.__dict__)
        d.pop("text")
        return d


def build_prefix_records(row: int, session_id: str, split: str, raw_session: str,
                         lengths: Sequence[int], include_full: bool = True) -> List[PrefixRecord]:
    cmds = split_commands(raw_session)
    n = len(nonempty_positions(cmds))
    full_text = build_full_session(cmds)
    out = []
    for k in lengths:
        pc = prefix_commands(cmds, k)
        if pc is None:
            continue                           # unavailable: the session is shorter than k
        t = build_full_session(pc)
        out.append(PrefixRecord(row, session_id, split, k, n, k, len(pc) - 1, text_fingerprint(t), len(t),
                                t == full_text, t))
    if include_full:
        out.append(PrefixRecord(row, session_id, split, FULL, n, n, len(cmds) - 1, text_fingerprint(full_text),
                                len(full_text), True, full_text))
    return out


# ---- sampling ----------------------------------------------------------------------------------------
def select_sample(split_rows: Sequence[int], sequences: Mapping[int, str], labels: np.ndarray,
                  train_sequences: set, cfg_sample: Mapping) -> Dict[int, List[str]]:
    """Deterministic stratified sample of one split. Returns row -> strata names."""
    rng = np.random.default_rng(cfg_sample["seed"])
    rows = sorted(int(r) for r in split_rows)
    strata: Dict[int, set] = defaultdict(set)
    n_uniform = min(cfg_sample["uniform_random"], len(rows))
    for r in rng.choice(np.array(rows), size=n_uniform, replace=False).tolist():
        strata[int(r)].add("uniform_random")
    for lab in cfg_sample["rare_labels"]:
        li = LABELS.index(lab)
        for r in rows:
            if labels[r, li]:
                strata[r].add(f"rare_label:{lab}")
    if cfg_sample.get("include_unseen_sequences", True):
        for r in rows:
            if sequences[r] not in train_sequences:
                strata[r].add("unseen_sequence")
    by_seq: Dict[str, List[int]] = defaultdict(list)
    for r in rows:
        by_seq[sequences[r]].append(r)
    cap = cfg_sample["per_sequence_cap"]
    for key in sorted(by_seq):
        members = by_seq[key]
        pick = members if len(members) <= cap else sorted(rng.choice(np.array(members), size=cap, replace=False).tolist())
        for r in pick:
            strata[int(r)].add("per_sequence_cap")
    return {r: sorted(s) for r, s in sorted(strata.items())}


# ---- inference through the deployed interface ---------------------------------------------------------
def scores_to_array(scores: Optional[Mapping[str, float]]) -> Optional[List[float]]:
    """Map a name-keyed score dict to LABELS order. Keys are used by NAME, never by position."""
    if scores is None:
        return None
    if set(scores) != set(LABELS):
        raise ValueError(f"scores must have exactly the seven labels, got {sorted(scores)}")
    return [float(scores[l]) for l in LABELS]


def result_fields(result) -> dict:
    """Classification fields of a Phase 9 ClassificationResult (no session identity, no text)."""
    return {
        "method": result.method.value, "status": result.status.value,
        "score_type": result.score_type.value if result.score_type else None,
        "scores": scores_to_array(result.scores),
        "predicted_labels": list(result.predicted_labels),
        "model_version": result.model_version,
        "fallback_reason": result.fallback_reason.value if result.fallback_reason else None,
        "failure_category": result.failure_category.value if result.failure_category else None,
        "failure_detail": result.failure_detail,
        "input_truncated": result.input_truncated,
        "router_latency_ms": result.latency_ms,
    }


def classify_records(records: Sequence[PrefixRecord], router, metadata_factory, cache: Optional[dict] = None) -> List[dict]:
    """Classify every record through router.classify(). Every record yields exactly one output row:
    failures, fallbacks and harness errors are recorded, never dropped. Identical texts reuse one
    result when a cache is given (inference is deterministic); reused rows are marked cached=True and
    their latency is not a measurement."""
    rows = []
    for rec in records:
        hit = cache.get(rec.text_fingerprint) if cache is not None else None
        cached = hit is not None
        if hit is None:
            try:
                res = result_fields(router.classify(f"ds-{rec.session_id}", rec.text, metadata_factory(rec)))
            except Exception as exc:  # noqa: BLE001 - recorded, not dropped
                res = {"method": None, "status": "harness_error", "score_type": None, "scores": None,
                       "predicted_labels": [], "model_version": None, "fallback_reason": None,
                       "failure_category": None, "failure_detail": type(exc).__name__,
                       "input_truncated": None, "router_latency_ms": None}
            if cache is not None and res["status"] != "harness_error":
                cache[rec.text_fingerprint] = res
        else:
            res = hit
        row = {**rec.public(), **res, "cached": cached}
        if cached:
            row["router_latency_ms"] = None
        rows.append(row)
    return rows


def is_model_result(row: Mapping) -> bool:
    return row.get("method") in ("distilbert", "distilbert_with_rule_evidence")


def model_input_identical_to_full(row: Mapping) -> bool:
    """A prefix whose text equals the full session, or which is itself over the 128-token limit,
    gives the model exactly the full session's input (head truncation keeps the same first tokens)."""
    return bool(row["equals_full_text"] or row.get("input_truncated") is True)


# ---- classification metrics (valid ground truth only) ---------------------------------------------------
def require_valid_ground_truth(kind: str, prefixes: Sequence[object], equals_full: Optional[Sequence[bool]] = None):
    """Full-session labels describe only the complete session: they may score a prefix only when the
    prefix IS the full session. Anything else needs annotated prefix labels."""
    if kind not in GROUND_TRUTH_KINDS:
        raise GroundTruthError(f"unknown ground-truth kind {kind!r}")
    if kind == "full_session_labels_on_full_session":
        for i, p in enumerate(prefixes):
            full = p == FULL or (equals_full is not None and equals_full[i])
            if not full:
                raise GroundTruthError("full-session labels cannot be ground truth for an incomplete prefix "
                                       f"(prefix={p!r}); report prefix/full-session agreement instead")


def multilabel_metrics(y_true: np.ndarray, y_pred: np.ndarray, *, ground_truth_kind: str,
                       prefixes: Sequence[object], equals_full: Optional[Sequence[bool]] = None) -> dict:
    """Per-label precision/recall/F1/support, micro and macro F1, predicted-label counts and the Harmless
    false-positive rate. Undefined values (zero denominators) are None, never 0."""
    require_valid_ground_truth(ground_truth_kind, prefixes, equals_full)
    y_true = np.asarray(y_true, dtype=bool)
    y_pred = np.asarray(y_pred, dtype=bool)
    if y_true.shape != y_pred.shape or y_true.shape[1] != len(LABELS):
        raise ValueError("y_true / y_pred must both be (n, 7) in LABELS order")
    per = {}
    tp_all = fp_all = fn_all = 0
    f1s = []
    for i, l in enumerate(LABELS):
        t, p = y_true[:, i], y_pred[:, i]
        tp, fp, fn = int((t & p).sum()), int((~t & p).sum()), int((t & ~p).sum())
        prec = tp / (tp + fp) if tp + fp else None
        rec = tp / (tp + fn) if tp + fn else None
        f1 = (2 * prec * rec / (prec + rec) if prec and rec else 0.0) if prec is not None and rec is not None else None
        per[l] = {"support": int(t.sum()), "predicted": int(p.sum()), "tp": tp, "fp": fp, "fn": fn,
                  "precision": prec, "recall": rec, "f1": f1}
        tp_all, fp_all, fn_all = tp_all + tp, fp_all + fp, fn_all + fn
        if per[l]["support"] > 0 and f1 is not None:
            f1s.append(f1)
    micro_p = tp_all / (tp_all + fp_all) if tp_all + fp_all else None
    micro_r = tp_all / (tp_all + fn_all) if tp_all + fn_all else None
    if micro_p is None or micro_r is None:
        micro_f1 = None
    else:
        micro_f1 = 0.0 if micro_p + micro_r == 0 else 2 * micro_p * micro_r / (micro_p + micro_r)
    hi = LABELS.index("Harmless")
    neg = ~y_true[:, hi]
    harmless_fp = int((neg & y_pred[:, hi]).sum())
    return {
        "metric_kind": "classification", "ground_truth_kind": ground_truth_kind, "n": int(len(y_true)),
        "per_label": per, "micro_f1": micro_f1, "micro_precision": micro_p, "micro_recall": micro_r,
        "macro_f1_over_labels_with_support": (sum(f1s) / len(f1s)) if f1s else None,
        "labels_without_support": [l for l in LABELS if per[l]["support"] == 0],
        "harmless_false_positives": {"count": harmless_fp, "denominator": int(neg.sum()),
                                     "rate": harmless_fp / int(neg.sum()) if neg.sum() else None,
                                     "definition": "sessions predicted Harmless whose true label set lacks Harmless / "
                                                   "sessions whose true label set lacks Harmless"},
        "predicted_label_count_distribution": {str(k): int(v) for k, v in
                                               sorted(Counter(y_pred.sum(axis=1).tolist()).items())},
    }


# ---- stability (prefix vs the model's own full-session prediction) -----------------------------------
def campaign_weights(sequence_keys: Sequence[str]) -> np.ndarray:
    """Each campaign (command-name sequence) gets the same total weight."""
    c = Counter(sequence_keys)
    return np.array([1.0 / c[k] for k in sequence_keys], dtype=float)


def stability_metrics(prefix_pred: np.ndarray, full_pred: np.ndarray, weights: Optional[np.ndarray] = None,
                      prefix_scores: Optional[np.ndarray] = None, full_scores: Optional[np.ndarray] = None) -> dict:
    """Agreement between prefix predictions and the model's full-session predictions.
    NOT accuracy: the reference is the model's own output, not ground truth."""
    a = np.asarray(prefix_pred, dtype=bool)
    b = np.asarray(full_pred, dtype=bool)
    if a.shape != b.shape or (a.size and a.shape[1] != len(LABELS)):
        raise ValueError("prediction arrays must be (n, 7) in LABELS order")
    n = len(a)
    w = np.ones(n) if weights is None else np.asarray(weights, dtype=float)
    out = {"metric_kind": STABILITY_KIND, "is_accuracy": False, "reference": "model prediction on the full session",
           "n": int(n), "weighted": weights is not None}
    if n == 0:
        out.update({"exact_set_agreement": None, "per_label": {}})
        return out
    same = (a == b).all(axis=1)
    out["exact_set_agreement"] = float((w * same).sum() / w.sum())
    per = {}
    for i, l in enumerate(LABELS):
        agree = a[:, i] == b[:, i]
        per[l] = {"agreement": float((w * agree).sum() / w.sum()),
                  "full_positive_count": int(b[:, i].sum()),
                  "appears_only_in_full": int((~a[:, i] & b[:, i]).sum()),     # label arrives later
                  "disappears_by_full": int((a[:, i] & ~b[:, i]).sum())}
        if prefix_scores is not None and full_scores is not None:
            d = np.asarray(full_scores)[:, i] - np.asarray(prefix_scores)[:, i]
            per[l]["mean_abs_score_change"] = float(np.abs(d).mean())
            per[l]["mean_score_change_full_minus_prefix"] = float(d.mean())
    out["per_label"] = per
    return out


# ---- latency -------------------------------------------------------------------------------------
def percentile(vals: Sequence[float], q: float) -> float:
    s = sorted(vals)
    if not s:
        raise ValueError("no samples")
    k = (len(s) - 1) * q
    lo, hi = int(math.floor(k)), min(int(math.floor(k)) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def summarize_latency(samples_ms: Sequence[float]) -> dict:
    return {"n": len(samples_ms), "p50": round(percentile(samples_ms, .5), 3), "p95": round(percentile(samples_ms, .95), 3),
            "mean": round(sum(samples_ms) / len(samples_ms), 3), "min": round(min(samples_ms), 3),
            "max": round(max(samples_ms), 3)}


class LatencyRecorder:
    """Keeps cold start (model load) apart from warm, post-warm-up inference samples."""

    def __init__(self, warmup_calls: int):
        self.warmup_calls = warmup_calls
        self.cold_start_s: Optional[float] = None
        self._warmed = 0
        self.samples: Dict[str, Dict[str, List[float]]] = defaultdict(lambda: defaultdict(list))
        self.failures: List[dict] = []

    def record_cold_start(self, seconds: float):
        if self.cold_start_s is not None:
            raise RuntimeError("cold start already recorded")
        self.cold_start_s = seconds

    def warmup_done(self) -> bool:
        return self._warmed >= self.warmup_calls

    def record_warmup_call(self):
        self._warmed += 1

    def record(self, bucket: str, stage: str, ms: float):
        if not self.warmup_done():
            raise RuntimeError("warm-up not complete: steady-state samples must follow the warm-up")
        self.samples[bucket][stage].append(ms)

    def record_failure(self, bucket: str, stage: str, detail: str):
        self.failures.append({"bucket": bucket, "stage": stage, "detail": detail})

    def summary(self) -> dict:
        return {"cold_start_s": self.cold_start_s, "warmup_calls": self._warmed,
                "warm": {b: {s: summarize_latency(v) for s, v in st.items()} for b, st in self.samples.items()},
                "failures": list(self.failures), "failure_count": len(self.failures)}


# ---- live checkpoint policies -----------------------------------------------------------------------
def policy_checkpoints(n_commands: int, start: int, step: int) -> List[int]:
    """Command counts at which a policy classifies (session close is handled separately)."""
    if n_commands < start:
        return []
    return list(range(start, n_commands + 1, step))


def simulate_policy(n_commands: int, preds_by_k: Mapping[object, Tuple[str, ...]], start: int, step: int) -> dict:
    """One session under one policy. preds_by_k maps an evaluated prefix length (and "full") to its
    predicted label set; checkpoints that were not evaluated are counted but not compared."""
    cps = policy_checkpoints(n_commands, start, step)
    final = preds_by_k.get(FULL)
    evaluated = [k for k in cps if k in preds_by_k]
    seq = [tuple(preds_by_k[k]) for k in evaluated]
    flips = sum(1 for x, y in zip(seq, seq[1:]) if x != y)
    first = cps[0] if cps else None
    first_pred = preds_by_k.get(first) if first is not None else None
    return {
        "classified_before_close": bool(cps),
        "first_checkpoint": first,
        "inferences_including_close": len(cps) + 1,
        "evaluated_checkpoints": evaluated,
        "first_matches_final": (tuple(first_pred) == tuple(final)) if (first_pred is not None and final is not None) else None,
        "flips_between_evaluated_checkpoints": flips,
    }


# ---- selection rule --------------------------------------------------------------------------------
def apply_selection_rule(stability_by_k: Mapping[int, dict], p95_by_k: Mapping[int, float], rule: Mapping) -> dict:
    """Pre-registered rule (approved 2026-11-08), applied to VALIDATION results only: the earliest
    candidate whose campaign-weighted exact-set agreement, per-label agreement (labels with enough
    full-session positives) and p95 latency all pass."""
    verdicts = {}
    selected = None
    for k in rule["candidates"]:
        st = stability_by_k.get(k)
        reasons = []
        if st is None or st.get("exact_set_agreement") is None:
            reasons.append("no stability result")
        else:
            if st["exact_set_agreement"] < rule["min_exact_set_agreement_campaign_weighted"]:
                reasons.append(f"exact-set agreement {st['exact_set_agreement']:.4f} < "
                               f"{rule['min_exact_set_agreement_campaign_weighted']}")
            for lab, v in st["per_label"].items():
                if v["full_positive_count"] >= rule["min_label_positives"] and v["agreement"] < rule["min_per_label_agreement"]:
                    reasons.append(f"{lab} agreement {v['agreement']:.4f} < {rule['min_per_label_agreement']}")
        p95 = p95_by_k.get(k)
        if p95 is None:
            reasons.append("no latency measurement")
        elif p95 > rule["max_p95_latency_ms"]:
            reasons.append(f"p95 latency {p95:.1f} ms > {rule['max_p95_latency_ms']} ms")
        verdicts[str(k)] = {"passes": not reasons, "reasons": reasons}
        if not reasons and selected is None:
            selected = k
    return {"selected_start": selected, "verdicts": verdicts, "decided_on": rule["decided_on"],
            "outcome": ("start_at_%d" % selected) if selected is not None else "no_candidate_passed"}
