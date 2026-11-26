"""Agent v2: the bundle ``cdp-adaptive-bundle-v2`` (Revision 3 §8.1 step 3 and §8.3; D-341). Standard library only.

A bundle directory holds ``qtable.json`` (``cdp-adaptive-qtable-v2``) and ``manifest.json``: format, table format,
versions, provenance (commit and code hashes, persona set and positions, seeds, episode counts, the candidate's
selection and confirmation record), configuration and its SHA-256, update count and the table's SHA-256. A bundle is
a starting table: its ``applied_episodes`` must be empty and ``journal_seq`` 0. ``validate_bundle`` refuses any
mismatch; a v1 bundle is refused here and a v2 bundle is refused by ``store.validate_bundle``. v1 bundles are never
written or changed by this module.
"""
from __future__ import annotations

import hashlib
import json
from datetime import datetime, timezone
from pathlib import Path
from typing import Mapping

from . import store_mc
from .store import CorruptError, IncompatibleError, StoreError, _read, atomic_write, file_sha256

BUNDLE_FORMAT = "cdp-adaptive-bundle-v2"
TABLE_FILE, MANIFEST_FILE = "qtable.json", "manifest.json"
PROVENANCE_KEYS = ("commit", "persona_set", "seeds", "episodes", "candidate")


def export_bundle(source: Path, out_dir: Path, provenance: Mapping) -> dict:
    if set(provenance) != set(PROVENANCE_KEYS):
        raise StoreError(f"provenance must give exactly {PROVENANCE_KEYS}")
    out_dir = Path(out_dir)
    if out_dir.exists() and any(out_dir.iterdir()):
        raise StoreError(f"{out_dir} is not empty")
    doc = _read(source)
    _agent, applied, seq = store_mc.from_document(doc)
    if applied or seq:
        raise StoreError("a bundle is a starting table: applied_episodes must be empty and journal_seq 0")
    data = Path(source).read_bytes()
    manifest = {"format": BUNDLE_FORMAT, "qtable_format": store_mc.QTABLE_FORMAT, "versions": dict(store_mc.VERSIONS),
                "provenance": dict(provenance), "configuration": doc["config"], "config_sha256": doc["config_sha256"],
                "updates": doc["counters"]["updates"], "sha256sums": {TABLE_FILE: hashlib.sha256(data).hexdigest()},
                "created_at": datetime.now(timezone.utc).isoformat()}
    atomic_write(out_dir / TABLE_FILE, data)
    atomic_write(out_dir / MANIFEST_FILE, json.dumps(manifest, indent=1, sort_keys=True).encode() + b"\n")
    return manifest


def validate_bundle(bundle_dir: Path):
    """``(agent, manifest)`` if every version field matches the running code and every hash checks out."""
    bundle_dir = Path(bundle_dir)
    m = _read(bundle_dir / MANIFEST_FILE)
    if not isinstance(m, dict) or m.get("format") != BUNDLE_FORMAT or m.get("qtable_format") != store_mc.QTABLE_FORMAT:
        raise CorruptError(f"not a {BUNDLE_FORMAT} manifest")
    if m.get("versions") != store_mc.VERSIONS:
        raise IncompatibleError(f"bundle versions {m.get('versions')} differ from the running code's {store_mc.VERSIONS}")
    if not isinstance(m.get("provenance"), dict) or set(m["provenance"]) != set(PROVENANCE_KEYS):
        raise CorruptError("manifest provenance incomplete")
    sums = m.get("sha256sums")
    if not isinstance(sums, dict) or set(sums) != {TABLE_FILE} or file_sha256(bundle_dir / TABLE_FILE) != sums[TABLE_FILE]:
        raise CorruptError("SHA-256 of qtable.json does not match the manifest")
    agent, applied, seq = store_mc.load(bundle_dir / TABLE_FILE, expected_config_sha256=m.get("config_sha256"))
    if applied or seq:
        raise CorruptError("a bundle table must have no applied episodes and journal_seq 0")
    if m.get("configuration") != agent.config.to_dict() or m.get("updates") != agent.updates:
        raise CorruptError("manifest configuration or update count does not match the table")
    return agent, m
