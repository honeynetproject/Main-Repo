"""Phase 13A (D-142, D-143, spec §13.2, §14.2): artifact validator for a policy bundle.

Core bundle files (milestone M7 adds the provenance, evaluation and report files to the same directory):

* ``qtable.json``       cdp-qtable v1, saved with ``params.epsilon = 0.0`` (alpha and gamma as trained);
* ``policy_table.json`` ``cdp-policy-table-v1`` derived from that table (``policy_table.py``);
* ``deployment.json``   ``cdp-deployment-v1``: epsilon 0.0, ``learning: false``, decision function
  ``policy_table``, support model ``cdp-support-v1``, fallback ``cdp-fallback-v1``, ``policy_id`` and the
  expected ``qtable_sha256`` (the cdp-qtable payload checksum) and ``policy_table_sha256``;
* ``SHA256SUMS``        checksums of every file in the bundle.

``validate_bundle`` never repairs anything and returns the first failure cause. The causes cover spec
§13.2's list (missing file, unreadable or invalid JSON, checksum mismatch, wrong ``policy_id`` or
``qtable_sha256``, epsilon not 0, an entry outside {0, 1, 2, 8}, a length other than 144, an unknown
version, an encoding or registry mismatch), plus the Phase 11 scripted table (never a policy, D-149),
a policy table that does not regenerate byte-identically from the Q-table (AC-10), and invalid
deployment settings. ``policy_id`` = ``cdp-policy-<YYYYMMDD>-<first 12 hex of the qtable payload SHA-256>``.
"""
from __future__ import annotations

import re
from dataclasses import dataclass, field
from pathlib import Path
from typing import Optional

from ai_core.observations.encoder import N_STATES, encoding_spec
from ai_core.rl.actions import REGISTRY
from ai_core.rl.agent import LearningParams
from ai_core.rl.store import (QTableCorruptError, QTableIncompatibleError, QTableStoreError, load_qtable, save_qtable,
                              table_sha256)

from . import policy_table as PT
from .canonical import atomic_write_bytes, read_json, sha256_file, write_json
from .support import SUPPORT_ID, SUPPORTED_ACTIONS

DEPLOYMENT_FORMAT, DEPLOYMENT_VERSION = "cdp-deployment", "cdp-deployment-v1"
CORE_FILES = ("deployment.json", "policy_table.json", "qtable.json")
PHASE11_TABLE = {"payload_sha256": "93d7f9d2246fe9b5f6db7ffd5cbd59755d8dbcd171c98bf3404fe7afd26c75de",
                 "table_sha256": "fdd7ab58113a74ea1fe378c8d9cc44ae875f3608a11961fe1e1d88262a009010"}
POLICY_ID = re.compile(r"^cdp-policy-(\d{8})-([0-9a-f]{12})$")
CAUSES = ("missing_file", "invalid_json", "checksum_mismatch", "qtable_invalid", "encoding_or_registry_mismatch",
          "phase11_table", "epsilon_not_zero", "unknown_version", "qtable_sha256_mismatch", "policy_id_mismatch",
          "wrong_length", "unsupported_action", "regeneration_mismatch", "deployment_invalid")


@dataclass(frozen=True)
class Validation:
    ok: bool
    cause: Optional[str] = None
    detail: str = ""
    policy_table: Optional[dict] = field(default=None, repr=False)
    deployment: Optional[dict] = field(default=None, repr=False)


def _fail(cause: str, detail: str = "") -> Validation:
    assert cause in CAUSES
    return Validation(False, cause, detail)


def policy_id_for(qtable_payload_sha256: str, date_yyyymmdd: str) -> str:
    return f"cdp-policy-{date_yyyymmdd}-{qtable_payload_sha256[:12]}"


def write_bundle(directory, table, *, alpha: float, gamma: float, date_yyyymmdd: str, n_min: int = PT.PROPOSED_N_MIN,
                 k_min: int = PT.PROPOSED_K_MIN, coverage_status: str = "provisional",
                 saved_at_utc: Optional[str] = None) -> dict:
    """Write the core bundle files for ``table`` (epsilon 0); returns the deployment document. ``saved_at_utc``
    fixes the cdp-qtable timestamps, which the payload checksum covers, so a rebuild reproduces the hash (AC-11)."""
    directory = Path(directory)
    directory.mkdir(parents=True, exist_ok=True)
    payload_sha = save_qtable(directory / "qtable.json", table, LearningParams(alpha=alpha, gamma=gamma, epsilon=0.0),
                              created_at_utc=saved_at_utc, updated_at_utc=saved_at_utc)
    doc = PT.derive(table, n_min=n_min, k_min=k_min, coverage_status=coverage_status, qtable_payload_sha256=payload_sha)
    atomic_write_bytes(directory / "policy_table.json", PT.serialize(doc))
    deployment = {"format": DEPLOYMENT_FORMAT, "version": DEPLOYMENT_VERSION,
                  "policy_id": policy_id_for(payload_sha, date_yyyymmdd), "epsilon": 0.0, "learning": False,
                  "decision_function": "policy_table", "support_model": SUPPORT_ID, "fallback": PT.FALLBACK_ID,
                  "qtable_sha256": payload_sha, "policy_table_sha256": doc["sha256"]}
    write_json(directory / "deployment.json", deployment)
    write_sums(directory)
    return deployment


def write_sums(directory) -> None:
    directory = Path(directory)
    files = sorted(p for p in directory.iterdir() if p.is_file() and p.name != "SHA256SUMS")
    atomic_write_bytes(directory / "SHA256SUMS",
                       "".join(f"{sha256_file(p)}  {p.name}\n" for p in files).encode("ascii"))


def validate_bundle(directory) -> Validation:  # noqa: C901 - one check per failure cause
    d = Path(directory)
    for name in CORE_FILES + ("SHA256SUMS",):
        if not (d / name).is_file():
            return _fail("missing_file", name)
    try:
        lines = (d / "SHA256SUMS").read_text(encoding="ascii").splitlines()
    except (OSError, UnicodeDecodeError):
        return _fail("checksum_mismatch", "unreadable SHA256SUMS")
    sums = {}
    for line in lines:
        parts = line.split("  ", 1)
        if len(parts) != 2 or len(parts[0]) != 64:
            return _fail("checksum_mismatch", "malformed SHA256SUMS")
        sums[parts[1]] = parts[0]
    if not set(CORE_FILES) <= set(sums):
        return _fail("checksum_mismatch", "SHA256SUMS does not list every core file")
    for name, sha in sums.items():
        if not (d / name).is_file():
            return _fail("missing_file", name)
        if sha256_file(d / name) != sha:
            return _fail("checksum_mismatch", name)
    try:
        policy, deployment = read_json(d / "policy_table.json"), read_json(d / "deployment.json")
    except (OSError, ValueError, UnicodeDecodeError) as e:
        return _fail("invalid_json", type(e).__name__)
    if not isinstance(policy, dict) or not isinstance(deployment, dict):
        return _fail("invalid_json", "not JSON objects")
    try:
        stored = load_qtable(d / "qtable.json")
    except QTableIncompatibleError as e:
        return _fail("encoding_or_registry_mismatch", str(e))
    except (QTableCorruptError, QTableStoreError) as e:
        return _fail("qtable_invalid", str(e))
    if stored.sha256 == PHASE11_TABLE["payload_sha256"] or \
            table_sha256(stored.table, stored.params) == PHASE11_TABLE["table_sha256"]:
        return _fail("phase11_table", "the Phase 11 scripted-reward table is never a policy (D-149)")
    if stored.params.epsilon != 0.0:
        return _fail("epsilon_not_zero", f"qtable.json params.epsilon = {stored.params.epsilon}")
    if (deployment.get("format"), deployment.get("version")) != (DEPLOYMENT_FORMAT, DEPLOYMENT_VERSION):
        return _fail("unknown_version", "deployment.json")
    if deployment.get("epsilon") != 0.0 or isinstance(deployment.get("epsilon"), bool):
        return _fail("epsilon_not_zero", f"deployment.json epsilon = {deployment.get('epsilon')!r}")
    if (deployment.get("learning") is not False or deployment.get("decision_function") != "policy_table"
            or deployment.get("support_model") != SUPPORT_ID or deployment.get("fallback") != PT.FALLBACK_ID):
        return _fail("deployment_invalid", "learning, decision_function, support_model or fallback")
    if (policy.get("format"), policy.get("version"), policy.get("fallback")) != (PT.FORMAT, PT.VERSION, PT.FALLBACK_ID):
        return _fail("unknown_version", "policy_table.json")
    if not PT.checksum_ok(policy) or deployment.get("policy_table_sha256") != policy.get("sha256"):
        return _fail("checksum_mismatch", "policy table checksum")
    if deployment.get("qtable_sha256") != stored.sha256 or policy.get("qtable_payload_sha256") != stored.sha256:
        return _fail("qtable_sha256_mismatch", "deployment/policy table vs qtable.json payload")
    m = POLICY_ID.match(str(deployment.get("policy_id")))
    if not m or m.group(2) != stored.sha256[:12]:
        return _fail("policy_id_mismatch", str(deployment.get("policy_id")))
    if policy.get("state_encoding") != encoding_spec() or policy.get("actions") != REGISTRY.snapshot():
        return _fail("encoding_or_registry_mismatch", "policy_table.json")
    entries = policy.get("entries")
    if not isinstance(entries, list) or len(entries) != N_STATES:
        return _fail("wrong_length", f"{len(entries) if isinstance(entries, list) else 'no'} entries")
    for i, e in enumerate(entries):
        if not isinstance(e, dict) or e.get("state_id") != i:
            return _fail("wrong_length", f"entry {i} out of order")
        a = e.get("action_id")
        if not isinstance(a, int) or isinstance(a, bool) or a not in SUPPORTED_ACTIONS:
            return _fail("unsupported_action", f"state {i}: {a!r}")
    cov = policy.get("coverage") or {}
    try:
        regenerated = PT.derive(stored.table, n_min=cov["n_min"], k_min=cov["k_min"], coverage_status=cov["status"],
                                qtable_payload_sha256=stored.sha256, shield=policy.get("shield"))
    except (KeyError, TypeError):
        return _fail("unknown_version", "policy table coverage block")
    if PT.serialize(regenerated) != PT.serialize(policy):
        return _fail("regeneration_mismatch", "policy table does not regenerate from qtable.json")
    return Validation(True, None, "", policy, deployment)
