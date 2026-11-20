"""Phase 13A router caches and the D-072 token table (D-148, D-153, D-154; spec §10.3.1, §10.3.2, AC-14).

    .venv-ml/bin/python scripts/phase13a/build_router_cache.py tokens   SPEC.json OUT.sqlite
    .venv/bin/python    scripts/phase13a/build_router_cache.py cache    SPEC.json OUT.sqlite --variant rules [--tokens T]
    .venv-ml/bin/python scripts/phase13a/build_router_cache.py cache    SPEC.json OUT.sqlite --variant model [--tokens T]
    .venv-ml/bin/python scripts/phase13a/build_router_cache.py validate CACHE.sqlite          # jsonschema, 100% of entries
    <variant env>       scripts/phase13a/build_router_cache.py parity   CACHE.sqlite [--sample 500]
    .venv/bin/python    scripts/phase13a/build_router_cache.py content  CACHE.sqlite          # G3-22 content hash

``SPEC.json`` names the instance sets (``e1.instance_set``) and the cadences. Every reachable snapshot text of
every instance (all regimes and text-relevant H levels, ``e1.enumerate_paths``) becomes a classification input
(text, command count, ``section0-v1``, commands since the previous classification) for each cadence.

* ``rules`` is built in the torch-free ``.venv``: the router finds the model runtime missing and every
  non-failed entry must carry ``method = rule_fallback`` and ``fallback_reason = model_runtime_missing``.
* ``model`` is built in ``.venv-ml`` with the pinned checkpoint and ``MODEL_SHA256``; an evaluation-only
  transfer condition (D-148). ``models/`` is read, never modified.

Classification goes only through ``ClassifierRouter.classify`` with ``ClassificationMetadata`` (a test scans this
file's imports from ``ai_core.classifier``). Results are stored verbatim. The data-boundary audit hook of D-150
is installed for every subcommand. Caches are git-ignored data; their SHA-256 is pinned in training configs.
"""
from __future__ import annotations

import argparse
import hashlib
import importlib.util
import json
import os
import platform
import random
import sqlite3
import sys
import time
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))
sys.path.insert(0, str(Path(__file__).resolve().parent))
import data_boundary_plugin  # noqa: E402,F401  - installs the D-150 open() guard for this process

from ai_core.rl_training import e1  # noqa: E402
from ai_core.rl_training import personas, response_model  # noqa: E402
from ai_core.rl_training.canonical import read_json, sha256_file  # noqa: E402
from ai_core.rl_training.classification import (CACHE_FORMAT, TOKEN_TABLE_FORMAT, ClassificationSource,  # noqa: E402
                                                RouterCache, TokenTable, cache_key, text_key)
from ai_core.sessions.fullsession import RULE_ID, build_full_session  # noqa: E402

MODEL_SHA256 = "d2087f59d336150ac07d4a10903862a0467d53f56b6699d21d4199a261bb9ee1"     # docs/MODEL_CONTRACT.md
TOKENIZER_DIR = ROOT / "models/models/distilbert-base-uncased"
SCHEMA = ROOT / "phase0_contracts/schemas/classification-result.schema.json"
PARITY_EXCLUDED = ("session_id", "classification_id", "latency_ms")                    # D-153


def now() -> str:
    return datetime.now(timezone.utc).strftime("%Y-%m-%dT%H:%M:%SZ")


def iter_paths(spec: dict):
    """Every reachable path of every instance of the spec, streamed (``points`` restricts the regimes).
    ``sealed_test`` (M6 pass only, D-206) uses the sealed test set instead, checked against its manifest."""
    points = e1.spec_points(spec)
    insts = e1.iter_instance_set(spec)
    if spec.get("sealed_test"):
        from run_phase13a import sealed_test_instances
        insts = sealed_test_instances()
    for inst in insts:
        yield e1.enumerate_paths(inst, points=points)


def iter_inputs(spec: dict, cadences, tokens=None) -> set:
    inputs = set()
    for paths in iter_paths(spec):
        for c in cadences:
            inputs |= e1.classification_inputs(paths, c, RULE_ID, tokens.count if tokens else None)
    return inputs


def write_db(out: Path, header: dict, table_sql: str, rows, insert_sql: str) -> str:
    if out.exists():
        raise SystemExit(f"{out} exists; caches are never overwritten")
    out.parent.mkdir(parents=True, exist_ok=True)
    tmp = out.with_suffix(out.suffix + ".tmp")
    tmp.unlink(missing_ok=True)
    db = sqlite3.connect(tmp)
    db.execute("CREATE TABLE header (name TEXT PRIMARY KEY, value TEXT NOT NULL)")
    db.execute(table_sql)
    db.executemany("INSERT INTO header VALUES (?, ?)", [(k, v if isinstance(v, str) else json.dumps(v, sort_keys=True))
                                                       for k, v in header.items()])
    db.executemany(insert_sql, rows)
    db.commit()
    db.execute("VACUUM")
    db.close()
    os.replace(tmp, out)
    return sha256_file(out)


def spec_header(spec: dict, spec_path: Path) -> dict:
    return {"spec": spec, "spec_sha256": sha256_file(spec_path), "persona_catalogue_sha256": personas.catalogue_sha256(),
            "response_catalogue_sha256": response_model.catalogue_sha256(),
            "builder_sha256": sha256_file(Path(__file__)), "python_version": platform.python_version(),
            "build_env": Path(sys.prefix).name, "created_at_utc": now()}


def cmd_tokens(args) -> int:
    from transformers import DistilBertTokenizer
    spec = read_json(args.spec)
    texts = sorted({build_full_session(s.commands) for paths in iter_paths(spec) for p in paths for s in p})
    tok = DistilBertTokenizer.from_pretrained(str(TOKENIZER_DIR), local_files_only=True)
    counts = [len(ids) for ids in tok(texts, truncation=False, verbose=False)["input_ids"]]
    header = {"format": TOKEN_TABLE_FORMAT, "counting": "len(DistilBertTokenizer(text, truncation=False).input_ids) "
              "incl. [CLS]/[SEP], as ai_core/classifier/loader.py counts token_count",
              "tokenizer_dir": str(TOKENIZER_DIR.relative_to(ROOT)),
              "tokenizer_files_sha256": {p.name: sha256_file(p) for p in sorted(TOKENIZER_DIR.iterdir()) if p.is_file()},
              "entries": len(texts), **spec_header(spec, Path(args.spec))}
    sha = write_db(Path(args.out), header, "CREATE TABLE tokens (key TEXT PRIMARY KEY, tokens INTEGER NOT NULL)",
                   [(text_key(t), c) for t, c in zip(texts, counts)], "INSERT INTO tokens VALUES (?, ?)")
    print(json.dumps({"out": args.out, "sha256": sha, "texts": len(texts), "max_tokens": max(counts),
                      "under_128": sum(c < 128 for c in counts)}, indent=2))
    return 0


def _router(variant: str):
    from ai_core.classifier import ClassificationMetadata, ClassifierRouter
    torch_present = importlib.util.find_spec("torch") is not None
    if variant == "rules" and torch_present:
        raise SystemExit("the rules variant is built in the torch-free .venv (spec §10.3.2)")
    if variant == "model":
        if not torch_present or os.environ.get("MODEL_SHA256") != MODEL_SHA256:
            raise SystemExit("the model variant needs .venv-ml and MODEL_SHA256 set to the pinned checkpoint hash")
    router = ClassifierRouter()
    health = router.health()
    if variant == "rules" and (health.mode != "rule_fallback" or health.model_failure_reason != "model_runtime_missing"):
        raise SystemExit(f"rules variant: unexpected router health {health}")
    if variant == "model" and (health.mode != "distilbert" or health.model_state != "available"):
        raise SystemExit(f"model variant: model not available: {health}")
    return router, ClassificationMetadata, health, torch_present


def cmd_cache(args) -> int:
    spec = read_json(args.spec)
    router, Meta, health, torch_present = _router(args.variant)
    cadences = spec.get("cadences", ["every_snapshot"])
    tokens = TokenTable(args.tokens) if args.tokens else None
    if "d072_provisional" in cadences and tokens is None:
        raise SystemExit("d072_provisional inputs need --tokens (D-154)")
    inputs = sorted(iter_inputs(spec, cadences, tokens), key=lambda x: (x[0], x[1], -1 if x[3] is None else x[3]))
    t0 = time.perf_counter()

    def rows():                                       # streamed into SQLite (large training caches)
        for text, count, rule, since in inputs:
            res = router.classify("cache", text, Meta(count, rule, since)).to_dict()
            if args.variant == "rules" and res["status"] != "failed" and (
                    res["method"] != "rule_fallback" or res["fallback_reason"] != "model_runtime_missing"):
                raise SystemExit(f"rules variant produced {res['method']}/{res['fallback_reason']}")
            yield cache_key(text, count, rule, since), json.dumps(res, sort_keys=True, separators=(",", ":"))
    n_entries = len(inputs)
    h = health
    header = {"format": CACHE_FORMAT, "variant": args.variant, "torch_present": torch_present, "router_mode": h.mode,
              "model_state": h.model_state, "model_version": h.model_version,
              "fallback_reason": h.model_failure_reason, "rule_set_version": h.rule_set_version,
              "model_sha256": os.environ.get("MODEL_SHA256") if args.variant == "model" else None,
              "cadences": cadences, "token_table_sha256": tokens.sha256 if tokens else None, "entries": n_entries,
              **spec_header(spec, Path(args.spec))}
    sha = write_db(Path(args.out), header, "CREATE TABLE entries (key TEXT PRIMARY KEY, result TEXT NOT NULL)", rows(),
                   "INSERT INTO entries VALUES (?, ?)")
    print(json.dumps({"out": args.out, "sha256": sha, "variant": args.variant, "entries": n_entries,
                      "build_seconds": round(time.perf_counter() - t0, 1)}, indent=2))
    return 0


def _entries(path: Path):
    db = sqlite3.connect(f"file:{path.resolve()}?mode=ro&immutable=1", uri=True)
    yield from ((k, json.loads(v)) for k, v in db.execute("SELECT key, result FROM entries ORDER BY key"))
    db.close()


def content_sha256(path: Path) -> str:
    """SHA-256 over the entries without the D-153 identity fields and ``latency_ms`` (G3-22). Two builds of one spec
    whose results agree field for field have the same content hash, although their file hashes differ."""
    h = hashlib.sha256()
    for key, res in _entries(path):
        kept = {k: v for k, v in res.items() if k not in PARITY_EXCLUDED}
        h.update(f"{key}\0{json.dumps(kept, sort_keys=True, separators=(',', ':'))}\n".encode())
    return h.hexdigest()


def cmd_content(args) -> int:
    print(json.dumps({"cache": args.cache, "file_sha256": sha256_file(Path(args.cache)),
                      "content_sha256": content_sha256(Path(args.cache)), "excluded_fields": list(PARITY_EXCLUDED)},
                     indent=2))
    return 0


def cmd_validate(args) -> int:
    import jsonschema
    validator = jsonschema.Draft202012Validator(json.loads(SCHEMA.read_text()))
    cache = RouterCache(args.cache)
    bad, n, methods = [], 0, {}
    for key, res in _entries(Path(args.cache)):
        n += 1
        errs = list(validator.iter_errors(res))
        if errs:
            bad.append(key)
        methods[f"{res['method']}/{res['fallback_reason']}/{res['status']}"] = methods.get(
            f"{res['method']}/{res['fallback_reason']}/{res['status']}", 0) + 1
    out = {"cache": str(args.cache), "cache_sha256": cache.sha256, "variant": cache.header.get("variant"),
           "entries": n, "schema": str(SCHEMA.relative_to(ROOT)), "schema_sha256": sha256_file(SCHEMA),
           "invalid": len(bad), "invalid_keys": bad[:20], "method_fallback_status": methods, "validated_at_utc": now(),
           "ok": not bad and n > 0}
    Path(str(args.cache) + ".validation.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


def cmd_parity(args) -> int:
    from ai_core.observations.builder import ObservationBuilder, SessionMemory
    cache = RouterCache(args.cache)
    variant = cache.header["variant"]
    router, Meta, health, _ = _router(variant)
    builder = ObservationBuilder(id_factory=lambda: "00000000-0000-4000-8000-000000000000",
                                 clock=lambda: "2026-01-01T00:00:00.000000Z")
    field_mismatch, obs_mismatch = [], []
    # inputs are re-enumerated from the cache's own spec, then sampled, so the text is known for each key
    spec = json.loads(cache.header["spec"])
    tokens = None
    if cache.header.get("token_table_sha256") not in (None, "null") and args.tokens:
        tokens = TokenTable(args.tokens, cache.header["token_table_sha256"])
    cads = [c for c in json.loads(cache.header["cadences"]) if not (c == "d072_provisional" and tokens is None)]
    inputs = iter_inputs(spec, cads, tokens)
    by_key = {cache_key(*x): x for x in inputs}
    keys = sorted(by_key)
    picked = random.Random(f"cdp-13a-cache-parity:{cache.sha256}").sample(keys, min(args.sample, len(keys)))
    for key in picked:
        text, count, rule, since = by_key[key]
        cached = cache.get(key)
        fresh = router.classify("cache", text, Meta(count, rule, since)).to_dict()
        diff = sorted(k for k in set(cached) | set(fresh) if k not in PARITY_EXCLUDED and cached.get(k) != fresh.get(k))
        if diff:
            field_mismatch.append({"key": key, "fields": diff})
        row = {"session_id": "parity", "started_at_utc": "2026-01-01T00:00:00.000000Z",
               "last_activity_at_utc": "2026-01-01T00:00:10.000000Z", "command_count": count, "full_session": text,
               "full_session_rule": rule, "status": "active"}
        rebound = dict(cached, session_id="parity", classification_id="00000000-0000-4000-8000-000000000001")
        fresh2 = dict(fresh, session_id="parity", classification_id="00000000-0000-4000-8000-000000000001")
        a = builder.build(row, rebound, SessionMemory())
        b = builder.build(row, fresh2, SessionMemory())
        if (a.state_id, a.features, a.derivation) != (b.state_id, b.features, b.derivation):
            obs_mismatch.append(key)
    out = {"cache": str(args.cache), "cache_sha256": cache.sha256, "variant": variant, "sample": len(picked),
           "sample_seed": f"cdp-13a-cache-parity:{cache.sha256}", "excluded_fields": list(PARITY_EXCLUDED),
           "result_field_mismatches": len(field_mismatch), "derived_observation_mismatches": len(obs_mismatch),
           "examples": field_mismatch[:5], "checked_at_utc": now(),
           "ok": len(picked) > 0 and not field_mismatch and not obs_mismatch}
    Path(str(args.cache) + f".parity-{Path(sys.prefix).name}.json").write_text(json.dumps(out, indent=2) + "\n")
    print(json.dumps(out, indent=2))
    return 0 if out["ok"] else 1


def main(argv=None) -> int:
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    p = sub.add_parser("tokens"); p.add_argument("spec"); p.add_argument("out"); p.set_defaults(fn=cmd_tokens)
    p = sub.add_parser("cache"); p.add_argument("spec"); p.add_argument("out")
    p.add_argument("--variant", choices=["rules", "model"], required=True); p.add_argument("--tokens")
    p.set_defaults(fn=cmd_cache)
    p = sub.add_parser("validate"); p.add_argument("cache"); p.set_defaults(fn=cmd_validate)
    p = sub.add_parser("parity"); p.add_argument("cache"); p.add_argument("--sample", type=int, default=500)
    p.add_argument("--tokens"); p.set_defaults(fn=cmd_parity)
    p = sub.add_parser("content"); p.add_argument("cache"); p.set_defaults(fn=cmd_content)
    args = ap.parse_args(argv)
    return args.fn(args)


if __name__ == "__main__":
    raise SystemExit(main())
