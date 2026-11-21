"""Phase 13A (D-141, spec §10.2, §10.4, §12.6): scenario splits, seed sets and leakage checks.

Seed sets are disjoint by construction (domain-separated SHA-256 derivations) and checked anyway:

* ``S_train``: ``seed("cdp-13a-train-v1", master_seed, episode_index)`` — each training run (each agent
  seed) draws its own instances from the training families;
* ``S_val``  : ``seed("cdp-13a-val-v1", family, j)``;
* ``S_plan`` : ``seed("cdp-13a-plan-v1", family, j)`` — baseline planning runs only (never RL, never testing);
* ``S_test^(k)``: ``seed("cdp-13a-test", k, document_sha256, N_k, family, j)``, derivable **only** from an
  approval record that carries the owner nonce N_k (>= 128 bits). No approval record exists before G3,
  so no test seed or script can exist before it (spec §12.6).

Split composition (held-out families, timing ranges) is *proposed* here and fixed at pre-registration
(G3); the values below are labelled as such. Leakage is checked by seed value and by script content
hash (commands, timing, classification spec, branch metadata): any overlap between splits fails, and
duplicates within a split are counted. Scenarios are synthetic only; nothing here reads the Phase 10
dataset, its TEST partition or annotation material (D-149).
"""
from __future__ import annotations

import hashlib
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence

from .canonical import read_json, sha256_file
from .personas import FAMILIES, PersonaInstance, generate

SPLITS_ID = "cdp-splits-v1"
DOMAIN_TRAIN, DOMAIN_VAL, DOMAIN_PLAN, DOMAIN_TEST = ("cdp-13a-train-v1", "cdp-13a-val-v1", "cdp-13a-plan-v1",
                                                      "cdp-13a-test")
DOMAIN_AC3_HELDOUT = "cdp-13a-ac3-heldout-v1"      # AC-3 instances of the held-out families (D-156)
DOMAIN_VAL_13B = "cdp-13b-val-v1"   # 13B (D-210) headroom gate and study; kept out of DOMAINS, which 13A pins
# The seed namespace: every scenario seed is SHA-256("<domain>|<part>|...")[:8]. No domain contains the separator,
# so the domain is exactly the preimage's first field and distinct domains never share a preimage; two seeds of
# different domains coincide only through a 64-bit truncated SHA-256 collision.
DOMAINS = {"train": DOMAIN_TRAIN, "val": DOMAIN_VAL, "plan": DOMAIN_PLAN, "test": DOMAIN_TEST,
           "ac3_heldout": DOMAIN_AC3_HELDOUT}
SEED_SEPARATOR = "|"
# Proposed (spec §10.2: "proposed: F3 and F10, fixed at pre-registration"); not frozen until G3.
PROPOSED_HELD_OUT_FAMILIES = ("F3", "F10")
PROPOSED_TRAINING_FAMILIES = tuple(f for f in FAMILIES if f not in PROPOSED_HELD_OUT_FAMILIES)
PROPOSED_TIMING = {"in_range": (0.75, 1.25), "held_out": (1.5, 2.0)}      # timing-scale ranges; fixed at G3
MIN_NONCE_BITS = 128
_HEX = re.compile(r"^[0-9a-f]+$")


class SplitError(ValueError):
    pass


def seed_preimage(domain: str, *parts) -> bytes:
    if not domain or SEED_SEPARATOR in domain:
        raise SplitError("a seed domain must be non-empty and must not contain the separator")
    return SEED_SEPARATOR.join([domain] + [str(p) for p in parts]).encode("ascii")


def scenario_seed(domain: str, *parts) -> int:
    return int.from_bytes(hashlib.sha256(seed_preimage(domain, *parts)).digest()[:8], "big")


def training_instance(master_seed: int, episode_index: int, family: str) -> PersonaInstance:
    return generate(family, scenario_seed(DOMAIN_TRAIN, master_seed, episode_index), split="train",
                    timing_range=PROPOSED_TIMING["in_range"])


def materialize(split: str, families: Sequence[str], per_family: int,
                timing_range=PROPOSED_TIMING["in_range"]) -> List[PersonaInstance]:
    """Validation or planning instances (never test: see ``derive_test_instances``)."""
    domain = {"val": DOMAIN_VAL, "plan": DOMAIN_PLAN, "val13b": DOMAIN_VAL_13B}.get(split)
    if domain is None:
        raise SplitError("only the val, val13b and plan splits can be materialised directly")
    if not per_family or per_family < 1 or any(f not in FAMILIES for f in families):
        raise SplitError("invalid families or per_family")
    if split.startswith("val") and set(families) & set(PROPOSED_HELD_OUT_FAMILIES):
        raise SplitError("held-out families never appear in validation (spec §10.2)")
    return [generate(f, scenario_seed(domain, f, j), split=split, timing_range=tuple(timing_range))
            for f in families for j in range(per_family)]


# ---- sealed test sets (mechanics only; usable only with an owner approval record) -------------------------

@dataclass(frozen=True)
class ApprovalRecord:
    k: int
    document_sha256: str
    nonce_hex: str
    path: Path
    record_sha256: str


def load_approval_record(path, document_path) -> ApprovalRecord:
    """The k-th pre-registration approval record: k, the approved document's SHA-256 and the owner nonce."""
    path, document_path = Path(path), Path(document_path)
    try:
        rec = read_json(path)
    except (OSError, ValueError) as e:
        raise SplitError(f"unreadable approval record: {type(e).__name__}") from None
    if not isinstance(rec, dict) or set(rec) != {"k", "document_sha256", "nonce_hex", "approved_at_utc",
                                                 "approver_quote"}:
        raise SplitError("an approval record needs exactly k, document_sha256, nonce_hex, approved_at_utc, "
                         "approver_quote")
    k, doc, nonce = rec["k"], rec["document_sha256"], rec["nonce_hex"]
    if not isinstance(k, int) or isinstance(k, bool) or k < 1:
        raise SplitError("k must be an int >= 1")
    if not isinstance(nonce, str) or not _HEX.match(nonce) or len(nonce) * 4 < MIN_NONCE_BITS:
        raise SplitError(f"the owner nonce must be at least {MIN_NONCE_BITS} bits of lowercase hex")
    if not isinstance(doc, str) or not _HEX.match(doc) or len(doc) != 64:
        raise SplitError("document_sha256 must be 64 lowercase hex")
    if not document_path.is_file() or sha256_file(document_path) != doc:
        raise SplitError("the approved document does not match the record's document_sha256")
    return ApprovalRecord(k, doc, nonce, path, sha256_file(path))


def derive_test_seed(record: ApprovalRecord, family: str, j: int, *, domain: str = DOMAIN_TEST) -> int:
    return scenario_seed(domain, record.k, record.document_sha256, record.nonce_hex, family, j)


def derive_test_instances(record: ApprovalRecord, composition: Mapping[str, Mapping], *,
                          domain: str = DOMAIN_TEST) -> List[PersonaInstance]:
    """``composition``: family -> {"count": n, "timing_range": [lo, hi]}, as pre-registered."""
    out = []
    for family, spec in composition.items():
        if family not in FAMILIES:
            raise SplitError(f"unknown family {family!r}")
        for j in range(spec["count"]):
            out.append(generate(family, derive_test_seed(record, family, j, domain=domain), split=f"test{record.k}",
                                timing_range=tuple(spec["timing_range"])))
    return out


# ---- leakage checks --------------------------------------------------------------------------------------

def check_disjoint(sets: Mapping[str, Iterable[PersonaInstance]], agent_seeds: Sequence[int] = ()) -> dict:
    """Seed and content-hash overlaps between named sets (must be empty) and duplicates within each set."""
    seeds: Dict[str, set] = {}
    hashes: Dict[str, set] = {}
    duplicates: Dict[str, int] = {}
    for name, instances in sets.items():
        insts = list(instances)
        seeds[name] = {i.seed for i in insts}
        hs = [i.content_sha256 for i in insts]
        hashes[name] = set(hs)
        duplicates[name] = len(hs) - len(hashes[name])
    names = sorted(sets)
    seed_overlaps = {f"{a}&{b}": len(seeds[a] & seeds[b]) for i, a in enumerate(names) for b in names[i + 1:]}
    hash_overlaps = {f"{a}&{b}": len(hashes[a] & hashes[b]) for i, a in enumerate(names) for b in names[i + 1:]}
    agent_overlap = sorted(set(agent_seeds) & set().union(*seeds.values())) if seeds else []
    ok = not any(seed_overlaps.values()) and not any(hash_overlaps.values()) and not agent_overlap
    return {"ok": ok, "sizes": {n: len(seeds[n]) for n in names}, "seed_overlaps": seed_overlaps,
            "content_hash_overlaps": hash_overlaps, "duplicates_within": duplicates,
            "agent_seed_overlap": agent_overlap}


def split_spec() -> dict:
    return {"id": SPLITS_ID, "domains": dict(DOMAINS),
            "status": "held-out families and timing ranges are PROPOSED; fixed at pre-registration (G3)",
            "proposed_held_out_families": list(PROPOSED_HELD_OUT_FAMILIES),
            "proposed_training_families": list(PROPOSED_TRAINING_FAMILIES),
            "proposed_timing_scale": {k: list(v) for k, v in PROPOSED_TIMING.items()},
            "test_derivation": "seed(cdp-13a-test, k, SHA-256 of the approved document, owner nonce >= 128 bits, "
                               "family, j); only from an approval record (spec §12.6). After derivation, "
                               "check_disjoint must cover the test instances against train, val, plan and the AC-3 "
                               "held-out instances (seed and content hash) before any use"}


def training_families(families: Optional[Sequence[str]]) -> tuple:
    fams = tuple(families) if families else PROPOSED_TRAINING_FAMILIES
    bad = [f for f in fams if f not in FAMILIES or f in PROPOSED_HELD_OUT_FAMILIES]
    if bad or not fams:
        raise SplitError(f"training families must be non-held-out catalogue families; got {bad or 'none'}")
    return fams
