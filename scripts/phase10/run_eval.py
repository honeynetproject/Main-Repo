"""Phase 10 offline prefix-policy evaluation runner.

  PY=./.venv-ml/bin/python
  $PY scripts/phase10/run_eval.py infer --split val      # validation sample: used to SELECT the policy
  $PY scripts/phase10/run_eval.py infer --split test     # test sample: final reporting only
  $PY scripts/phase10/run_eval.py lab                    # the captured Phase 5/6 Cowrie sessions (no labels)
  $PY scripts/phase10/run_eval.py latency                # cold start + warm p50/p95 per prefix length, memory
  $PY scripts/phase10/run_eval.py summarize              # recompute every reported figure from the record files

Per-prefix records (no session text) go to reports/phase10/ (git-ignored); aggregate evidence goes to
docs/phases/evidence/phase10_*.json. Inference goes through the Phase 9 ClassifierRouter, i.e. the
deployed preprocessing + model + output checks. Nothing here writes to the dataset or to Cowrie logs.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import os
import platform
import shutil
import sys
import tempfile
import time
from collections import Counter, defaultdict
from datetime import datetime, timezone
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402

from scripts.phase10 import prefix_eval as P  # noqa: E402

CONFIG = ROOT / "scripts/phase10/config.json"
OUT = ROOT / "reports/phase10"
EVIDENCE = ROOT / "docs/phases/evidence"
DATA = ROOT / "models/data"


def status_mib(key: str):
    for line in open("/proc/self/status"):
        if line.startswith(key + ":"):
            return round(int(line.split()[1]) / 1024.0, 1)
    return None


def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def environment() -> dict:
    cpu = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "")
    mem = next((int(l.split()[1]) // 1024 for l in open("/proc/meminfo") if l.startswith("MemTotal")), None)
    env = {"cpu": cpu, "logical_cpus": os.cpu_count(), "ram_total_mib": mem, "os": platform.platform(),
           "python": platform.python_version(), "device": "cpu", "load_average_1m": round(os.getloadavg()[0], 2)}
    try:
        import torch, transformers
        env.update({"torch": torch.__version__, "transformers": transformers.__version__,
                    "torch_threads": torch.get_num_threads()})
    except ImportError:
        pass
    return env


def load_dataset():
    import pyarrow.parquet as pq
    raw = pq.read_table(DATA / "raw/ssh_attacks.parquet", columns=["session_id", "full_session", "Set_Fingerprint"]).to_pydict()
    dec = pq.read_table(DATA / "processed/ssh_attacks_decoded.parquet", columns=["session_id", "full_session"]).to_pydict()
    assert raw["session_id"] == dec["session_id"], "raw and decoded datasets are not row-aligned"
    labels = P.label_matrix(raw["Set_Fingerprint"])
    training_text = [" ".join(t) for t in dec["full_session"]]
    return {"session_id": [str(s) for s in raw["session_id"]], "raw": raw["full_session"], "labels": labels,
            "training_text": training_text}


def make_router(cfg):
    from ai_core.classifier import ClassifierRouter
    t0 = time.perf_counter()
    router = ClassifierRouter(env={"MODEL_DIR": str(ROOT / cfg["model"]["dir"]), "MODEL_SHA256": cfg["model"]["sha256"]})
    cold = time.perf_counter() - t0
    h = router.health()
    if h.mode != "distilbert":
        raise SystemExit(f"model unavailable ({h.model_failure_reason}); refusing to evaluate fallback output as the model")
    return router, cold, h


def metadata_for(rec):
    from ai_core.classifier import ClassificationMetadata
    return ClassificationMetadata(command_count_total=rec.n_commands_prefix, full_session_rule="section0-v1")


def write_jsonl(path: Path, rows):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path: Path):
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]


# ---- infer ----------------------------------------------------------------------------------------
def prepare_split(cfg, ds, split_name):
    """Split reconstruction + verification, campaign keys, sample. No model involved."""
    split = P.reconstruct_split(len(ds["raw"]), cfg["split"])
    verified = P.verify_split_against_saved_labels(split, ds["labels"], DATA / "processed")
    if not all(verified.values()):
        raise SystemExit(f"split reconstruction does not match the saved labels: {verified}")
    P.assert_disjoint(split, session_ids=ds["session_id"])
    seq = {}
    for r in range(len(ds["raw"])):
        seq[r] = P.sequence_key(P.command_name_sequence(P.split_commands(ds["raw"][r])))
    train_seqs = {seq[r] for r in split["train"]}
    sample = P.select_sample(split[split_name], seq, ds["labels"], train_seqs, cfg["sample"])
    return split, verified, seq, train_seqs, sample


def cmd_infer(args, cfg):
    t_start = time.perf_counter()
    rss0 = status_mib("VmRSS")
    ds = load_dataset()
    split, verified, seq, train_seqs, sample = prepare_split(cfg, ds, args.split)
    rows = sorted(sample)
    if args.limit:
        rows = rows[: args.limit]
    train_texts = {ds["training_text"][r] for r in split["train"]}
    sessions, records = [], []
    for r in rows:
        recs = P.build_prefix_records(r, ds["session_id"][r], args.split, ds["raw"][r], cfg["prefix_lengths"],
                                      cfg["include_full_session"])
        full = next(x for x in recs if x.prefix == P.FULL)
        if full.text != ds["training_text"][r]:
            raise SystemExit(f"preprocessing drift: row {r} full-session text differs from the training text")
        records.extend(recs)
        sessions.append({"row": r, "session_id": ds["session_id"][r], "split": args.split,
                         "n_commands": full.n_commands_session, "sequence_key": seq[r],
                         "sequence_seen_in_train": seq[r] in train_seqs,
                         "full_text_identical_to_a_train_text": ds["training_text"][r] in train_texts,
                         "strata": sample[r],
                         "true_labels_full_session": [l for l, v in zip(P.LABELS, ds["labels"][r]) if v]})
    router, cold, health = make_router(cfg)
    rss_loaded = status_mib("VmRSS")
    t_inf = time.perf_counter()
    cache, out = {}, []
    for i in range(0, len(records), 2000):
        out.extend(P.classify_records(records[i:i + 2000], router, metadata_for, cache))
        print(f"[{args.split}] {len(out)}/{len(records)} records, {len(cache)} distinct texts, "
              f"{time.perf_counter() - t_inf:.0f}s", flush=True)
    write_jsonl(OUT / f"records_{args.split}.jsonl", out)
    write_jsonl(OUT / f"sessions_{args.split}.jsonl", sessions)
    meta = {
        "split": args.split, "limit": args.limit, "config_hash": P.config_hash(cfg),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "dataset": {"raw_sha256": sha256_file(DATA / "raw/ssh_attacks.parquet"),
                    "decoded_sha256": sha256_file(DATA / "processed/ssh_attacks_decoded.parquet"),
                    "rows": len(ds["raw"])},
        "split_sizes": {k: int(len(v)) for k, v in split.items()},
        "split_matches_saved_labels": verified,
        "split_disjoint_rows_and_session_ids": True,
        "sample_sessions": len(rows),
        "sample_strata_counts": dict(Counter(s for r in rows for s in sample[r])),
        "records": len(out), "distinct_texts_classified": len(cache),
        "status_counts": dict(Counter(r["status"] for r in out)),
        "method_counts": dict(Counter(str(r["method"]) for r in out)),
        "router": {"mode": health.mode, "model_version": health.model_version, "timeout_ms": health.timeout_ms,
                   "rule_set_version": health.rule_set_version, "cold_start_s": round(cold, 3)},
        "inference_wall_s": round(time.perf_counter() - t_inf, 1), "total_wall_s": round(time.perf_counter() - t_start, 1),
        "memory_mib": {"rss_start": rss0, "rss_after_router": rss_loaded, "rss_end": status_mib("VmRSS"),
                       "peak_rss": status_mib("VmHWM")},
        "environment": environment(),
        "records_sha256": sha256_file(OUT / f"records_{args.split}.jsonl"),
        "sessions_sha256": sha256_file(OUT / f"sessions_{args.split}.jsonl"),
    }
    (OUT / f"meta_{args.split}.json").write_text(json.dumps(meta, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({k: meta[k] for k in ("records", "distinct_texts_classified", "status_counts", "inference_wall_s")}))


# ---- lab (captured Cowrie sessions through the Phase 7 pipeline) ---------------------------------------
def cmd_lab(args, cfg):
    from ai_core.normalizer.follower import LogFollower
    from ai_core.persistence import connect, init_schema
    from ai_core.sessions.fullsession import build_full_session
    from ai_core.sessions.manager import get_commands, get_session
    router, cold, health = make_router(cfg)
    tmp = Path(tempfile.mkdtemp(prefix="phase10-lab-"))
    try:
        shutil.copy(ROOT / "tests/fixtures/cowrie/phase5_6_sanitized.jsonl", tmp / "cowrie.json")
        conn = connect(tmp / "db.sqlite3")
        init_schema(conn)
        LogFollower(conn, tmp / "cowrie.json").replay()
        sids = [r["session_id"] for r in conn.execute("SELECT session_id FROM sessions ORDER BY started_at_utc, session_id")]
        records, sessions = [], []
        for sid in sids:
            s = get_session(conn, sid)
            cmds = get_commands(conn, sid)
            texts = [c["command_text"] for c in cmds]
            assert build_full_session(texts) == s["full_session"]
            pos = P.nonempty_positions(texts)
            t0 = datetime.fromisoformat(s["started_at_utc"].replace("Z", "+00:00"))
            checkpoint_seconds = {}
            for k in cfg["prefix_lengths"]:
                pc = P.prefix_commands(texts, k)
                if pc is None:
                    continue
                t = build_full_session(pc)
                ts = datetime.fromisoformat(cmds[pos[k - 1]]["timestamp_utc"].replace("Z", "+00:00"))
                checkpoint_seconds[str(k)] = round((ts - t0).total_seconds(), 3)
                records.append(P.PrefixRecord(-1, sid, "lab", k, len(pos), k, len(pc) - 1, P.text_fingerprint(t),
                                              len(t), t == s["full_session"], t))
            records.append(P.PrefixRecord(-1, sid, "lab", P.FULL, len(pos), len(pos), len(texts) - 1,
                                          P.text_fingerprint(s["full_session"]), len(s["full_session"]), True,
                                          s["full_session"]))
            sessions.append({"session_id": sid, "n_commands": len(pos), "checkpoint_seconds_from_session_start": checkpoint_seconds})
        out = P.classify_records(records, router, metadata_for, None)
        write_jsonl(OUT / "records_lab.jsonl", out)
        write_jsonl(OUT / "sessions_lab.jsonl", sessions)
        print(json.dumps({"sessions": len(sessions), "records": len(out), "status_counts": dict(Counter(r["status"] for r in out))}))
    finally:
        shutil.rmtree(tmp, ignore_errors=True)


# ---- latency ---------------------------------------------------------------------------------------
def cmd_latency(args, cfg):
    from ai_core.sessions.fullsession import build_full_session
    lc = cfg["latency"]
    rss_start = status_mib("VmRSS")
    ds = load_dataset()
    split, _, _, _, sample = prepare_split(cfg, ds, "val")
    pool = [r for r in sorted(sample) if "uniform_random" in sample[r]
            and len(P.nonempty_positions(P.split_commands(ds["raw"][r]))) >= lc["min_commands"]]
    rng = np.random.default_rng(lc["seed"])
    rows = sorted(rng.choice(np.array(pool), size=min(lc["sessions"], len(pool)), replace=False).tolist())
    del ds["training_text"]
    import torch  # noqa: F401  (import cost is part of the documented RSS breakdown)
    import transformers  # noqa: F401
    rss_imports = status_mib("VmRSS")
    rec = P.LatencyRecorder(lc["warmup_calls"])
    router, cold, health = make_router(cfg)
    rec.record_cold_start(round(cold, 3))
    rss_loaded = status_mib("VmRSS")
    adapter = router._adapter                  # the Phase 8 SessionClassifier wrapped by the router
    buckets = [str(k) for k in cfg["prefix_lengths"]] + [P.FULL]
    inputs = {}
    for r in rows:
        cmds = P.split_commands(ds["raw"][r])
        for b in buckets:
            inputs[(r, b)] = cmds if b == P.FULL else P.prefix_commands(cmds, int(b))
    warm_text = build_full_session(inputs[(rows[0], P.FULL)])
    for _ in range(lc["warmup_calls"]):
        router.classify("warmup", warm_text, P_meta(1))
        rec.record_warmup_call()
    for rep in range(lc["repetitions"]):
        for b in buckets:
            for j, r in enumerate(rows):
                cmds = inputs[(r, b)]
                t0 = time.perf_counter()
                text = build_full_session(cmds)
                rec.record(b, "preprocessing_ms", (time.perf_counter() - t0) * 1000)
                order = ("model", "router") if (j + rep) % 2 == 0 else ("router", "model")
                for which in order:
                    t0 = time.perf_counter()
                    if which == "model":
                        try:
                            adapter.predict(text)
                            rec.record(b, "model_ms", (time.perf_counter() - t0) * 1000)
                        except Exception as exc:  # noqa: BLE001
                            rec.record_failure(b, "model", type(exc).__name__)
                    else:
                        res = router.classify(f"lat-{r}", text, P_meta(len(P.nonempty_positions(cmds))))
                        ms = (time.perf_counter() - t0) * 1000
                        if res.method.value.startswith("distilbert"):
                            rec.record(b, "router_end_to_end_ms", ms)
                        else:
                            rec.record_failure(b, "router", f"{res.method.value}:{res.fallback_reason or res.failure_detail}")
    s = rec.summary()
    out = {
        "script": "scripts/phase10/run_eval.py latency", "config_hash": P.config_hash(cfg),
        "generated_utc": datetime.now(timezone.utc).isoformat(),
        "method": ("fresh process; router (SHA-256 check + load + smoke inference) timed as cold start; "
                   f"{lc['warmup_calls']} warm-up classify calls; then {lc['repetitions']} repetitions x "
                   f"{len(rows)} validation sessions with >= {lc['min_commands']} commands x each prefix length; per call: "
                   "preprocessing (build_full_session), Phase 8 adapter predict (tokenisation + forward + sigmoid), and "
                   "router.classify end to end (validation, worker thread, output checks, result); model and router "
                   "calls alternate order; batch size 1; logging at default (WARNING)."),
        "inference_path": "Phase 9 ClassifierRouter (router_end_to_end_ms) and the Phase 8 adapter directly (model_ms)",
        "sessions": len(rows), "rows": rows,
        **s,
        "memory_mib": {"rss_process_start": rss_start, "rss_after_dataset_and_imports": rss_imports,
                       "rss_after_router_init": rss_loaded, "rss_end": status_mib("VmRSS"), "peak_rss": status_mib("VmHWM"),
                       "method": "/proc/self/status VmRSS (current) and VmHWM (peak resident); the dataset is loaded "
                                 "in this process to build prefixes, so these include ~dataset memory"},
        "environment": environment(),
    }
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "phase10_latency.json").write_text(json.dumps(out, indent=2) + "\n", encoding="utf-8")
    print(json.dumps({"cold_start_s": s["cold_start_s"], "failure_count": s["failure_count"],
                      "router_p95": {b: s["warm"][b]["router_end_to_end_ms"]["p95"] for b in buckets}}))


def P_meta(n):
    from ai_core.classifier import ClassificationMetadata
    return ClassificationMetadata(command_count_total=n, full_session_rule="section0-v1")


# ---- summarize -------------------------------------------------------------------------------------
def _arr(rows, key):
    return np.array([[1 if l in r[key] else 0 for l in P.LABELS] for r in rows], dtype=np.int64).reshape(-1, len(P.LABELS))


def _scores(rows):
    return np.array([r["scores"] for r in rows], dtype=float).reshape(-1, len(P.LABELS))


def split_summary(cfg, split_name):
    recs = read_jsonl(OUT / f"records_{split_name}.jsonl")
    sess = {s["row"]: s for s in read_jsonl(OUT / f"sessions_{split_name}.jsonl")}
    meta = json.loads((OUT / f"meta_{split_name}.json").read_text(encoding="utf-8"))
    by_row = defaultdict(dict)
    for r in recs:
        by_row[r["row"]][str(r["prefix"])] = r
    lengths = [str(k) for k in cfg["prefix_lengths"]]
    summary = {"meta": {k: meta[k] for k in ("config_hash", "sample_sessions", "sample_strata_counts", "records",
                                            "distinct_texts_classified", "status_counts", "method_counts", "router",
                                            "split_sizes", "split_matches_saved_labels",
                                            "split_disjoint_rows_and_session_ids", "dataset", "records_sha256",
                                            "sessions_sha256", "memory_mib", "inference_wall_s", "environment")}}
    # integrity: the files on disk are the ones the meta describes
    summary["records_file_matches_meta"] = sha256_file(OUT / f"records_{split_name}.jsonl") == meta["records_sha256"]
    summary["sessions_file_matches_meta"] = sha256_file(OUT / f"sessions_{split_name}.jsonl") == meta["sessions_sha256"]
    rows_all = sorted(sess)
    uniform = [r for r in rows_all if "uniform_random" in sess[r]["strata"]]
    summary["sample"] = {
        "sessions": len(rows_all), "uniform_random_sessions": len(uniform),
        "sequence_seen_in_train": sum(sess[r]["sequence_seen_in_train"] for r in rows_all),
        "full_text_identical_to_a_train_text": sum(sess[r]["full_text_identical_to_a_train_text"] for r in rows_all),
        "distinct_campaign_sequences": len({sess[r]["sequence_key"] for r in rows_all}),
        "true_label_support_full_session": {l: sum(l in sess[r]["true_labels_full_session"] for r in rows_all) for l in P.LABELS},
        "true_label_support_uniform_random": {l: sum(l in sess[r]["true_labels_full_session"] for r in uniform) for l in P.LABELS},
    }
    # prefix availability and outcomes
    counts = {}
    for k in lengths + [P.FULL]:
        rs = [by_row[r][k] for r in rows_all if k in by_row[r]]
        counts[k] = {"available": len(rs), "unavailable_session_too_short": len(rows_all) - len(rs),
                     "status": dict(Counter(x["status"] for x in rs)),
                     "model_input_identical_to_full": sum(P.model_input_identical_to_full(x) for x in rs if P.is_model_result(x)),
                     "text_equals_full": sum(x["equals_full_text"] for x in rs)}
    summary["prefix_counts"] = counts
    # full-session classification against full-session labels (valid ground truth)
    def full_metrics(rows):
        rs = [by_row[r][P.FULL] for r in rows if P.FULL in by_row[r] and P.is_model_result(by_row[r][P.FULL])]
        yt = np.array([[1 if l in sess[x["row"]]["true_labels_full_session"] else 0 for l in P.LABELS] for x in rs])
        return P.multilabel_metrics(yt.reshape(-1, 7), _arr(rs, "predicted_labels"),
                                    ground_truth_kind="full_session_labels_on_full_session", prefixes=[P.FULL] * len(rs))
    summary["full_session_classification"] = {
        "uniform_random": full_metrics(uniform),
        "whole_stratified_sample": full_metrics(rows_all),
        "note": "Valid ground truth: the dataset labels describe the complete session. uniform_random estimates the "
                "split population; whole_stratified_sample over-represents rare labels and campaigns by design.",
    }
    if split_name == "val":
        sens = {}
        rs = [by_row[r][P.FULL] for r in uniform if P.is_model_result(by_row[r][P.FULL])]
        yt = np.array([[1 if l in sess[x["row"]]["true_labels_full_session"] else 0 for l in P.LABELS] for x in rs])
        sc = _scores(rs)
        for thr in (0.3, 0.4, 0.5, 0.6, 0.7):
            m = P.multilabel_metrics(yt, (sc >= thr).astype(int), ground_truth_kind="full_session_labels_on_full_session",
                                     prefixes=[P.FULL] * len(rs))
            sens[str(thr)] = {"micro_f1": m["micro_f1"], "macro_f1_over_labels_with_support": m["macro_f1_over_labels_with_support"],
                              "per_label_f1": {l: m["per_label"][l]["f1"] for l in P.LABELS}}
        summary["full_session_threshold_sensitivity_descriptive"] = {
            "subset": "val uniform_random", "contract_threshold": cfg["threshold"], "by_threshold": sens,
            "note": "Descriptive only; the 0.5 contract threshold is not changed and nothing is tuned here."}
    # stability: prefix vs the model's own full-session prediction
    def stab(rows, k, weighted, extra_filter=None, rare=None):
        pairs = []
        excluded = Counter()
        for r in rows:
            if k not in by_row[r] or P.FULL not in by_row[r]:
                continue
            a, b = by_row[r][k], by_row[r][P.FULL]
            if sess[r]["n_commands"] <= int(k):
                continue                                        # not longer than the checkpoint
            if not (P.is_model_result(a) and P.is_model_result(b)):
                excluded[f"{a['status']}/{b['status']}"] += 1
                continue
            if extra_filter is not None and not extra_filter(a):
                continue
            if rare is not None and rare not in sess[r]["true_labels_full_session"]:
                continue
            pairs.append((r, a, b))
        w = P.campaign_weights([sess[r]["sequence_key"] for r, _, _ in pairs]) if weighted else None
        m = P.stability_metrics(_arr([a for _, a, _ in pairs], "predicted_labels"), _arr([b for _, _, b in pairs], "predicted_labels"),
                                weights=w, prefix_scores=_scores([a for _, a, _ in pairs]),
                                full_scores=_scores([b for _, _, b in pairs]))
        m["excluded_non_model_pairs"] = dict(excluded)
        m["distinct_campaigns"] = len({sess[r]["sequence_key"] for r, _, _ in pairs})
        return m
    unseen = [r for r in rows_all if not sess[r]["sequence_seen_in_train"]]
    stability = {}
    for k in lengths:
        stability[k] = {
            "campaign_weighted_all_sample": stab(rows_all, k, True),
            "uniform_random_unweighted": stab(uniform, k, False),
            "campaign_weighted_model_input_differs_from_full": stab(rows_all, k, True,
                                                                   extra_filter=lambda a: not P.model_input_identical_to_full(a)),
            "unseen_campaign_sequences_unweighted": stab(unseen, k, False),
            "sessions_with_rare_true_label": {lab: stab(rows_all, k, False, rare=lab) for lab in cfg["sample"]["rare_labels"]},
        }
    summary["stability"] = stability
    # earliest stabilisation per session (all evaluated prefixes from k on equal the full-session label set)
    earliest = Counter()
    for r in uniform:
        if P.FULL not in by_row[r] or not P.is_model_result(by_row[r][P.FULL]):
            earliest["full_not_model"] += 1
            continue
        final = tuple(by_row[r][P.FULL]["predicted_labels"])
        avail = [k for k in lengths if k in by_row[r]]
        stable_from = "full"
        for i, k in enumerate(avail):
            if all(P.is_model_result(by_row[r][j]) and tuple(by_row[r][j]["predicted_labels"]) == final for j in avail[i:]):
                stable_from = k
                break
        earliest[stable_from] += 1
    summary["earliest_stable_prefix_uniform_random"] = {"counts": dict(earliest), "n": len(uniform),
                                                        "definition": "smallest evaluated prefix length from which every later evaluated prefix "
                                                                      "and the full session have the same predicted label set"}
    # policies
    pol = {}
    for name, p in cfg["policies"].items():
        sims = []
        for r in rows_all:
            preds = {(int(k) if k != P.FULL else P.FULL): tuple(v["predicted_labels"]) for k, v in by_row[r].items()
                     if P.is_model_result(v)}
            sims.append((r, P.simulate_policy(sess[r]["n_commands"], preds, p["start"], p["step"])))
        w = P.campaign_weights([sess[r]["sequence_key"] for r, _ in sims])
        cls = np.array([s["classified_before_close"] for _, s in sims])
        fm = [(wi, s["first_matches_final"]) for wi, (_, s) in zip(w, sims) if s["first_matches_final"] is not None]
        pol[name] = {
            **p, "sessions": len(sims),
            "share_classified_before_close_campaign_weighted": float((w * cls).sum() / w.sum()),
            "share_classified_before_close_unweighted": float(cls.mean()),
            "first_result_matches_final_campaign_weighted": float(sum(wi * m for wi, m in fm) / sum(wi for wi, _ in fm)) if fm else None,
            "mean_inferences_per_session_including_close": float(np.mean([s["inferences_including_close"] for _, s in sims])),
            "mean_commands_before_first_result": float(np.mean([s["first_checkpoint"] if s["first_checkpoint"] else sess[r]["n_commands"]
                                                                for r, s in sims])),
            "mean_flips_between_evaluated_checkpoints": float(np.mean([s["flips_between_evaluated_checkpoints"] for _, s in sims])),
            "note": "checkpoints beyond 25 commands are counted but not evaluated (prefixes evaluated: 1,3,5,10,15,20,25,full)",
        }
    summary["policies"] = pol
    return summary


def lab_summary(cfg):
    recs = read_jsonl(OUT / "records_lab.jsonl")
    sess = read_jsonl(OUT / "sessions_lab.jsonl")
    by = defaultdict(dict)
    for r in recs:
        by[r["session_id"]][str(r["prefix"])] = r
    out = {"sessions": len(sess), "sessions_with_commands": sum(s["n_commands"] > 0 for s in sess),
           "n_commands": {s["session_id"]: s["n_commands"] for s in sess}, "policies": {}, "results": {}}
    for name, p in cfg["policies"].items():
        reach = [s for s in sess if s["n_commands"] >= p["start"]]
        out["policies"][name] = {"start": p["start"], "sessions_reaching_first_checkpoint": len(reach),
                                 "seconds_to_first_checkpoint": {s["session_id"]: s["checkpoint_seconds_from_session_start"][str(p["start"])]
                                                                 for s in reach}}
    for s in sess:
        out["results"][s["session_id"]] = {k: {"status": v["status"], "method": v["method"], "labels": v["predicted_labels"],
                                               "failure_detail": v["failure_detail"]} for k, v in sorted(by[s["session_id"]].items())}
    out["note"] = "No ground truth for these lab sessions; shown for coverage/timing and pipeline parity only."
    return out


def cmd_summarize(args, cfg):
    val = split_summary(cfg, "val")
    lat = json.loads((EVIDENCE / "phase10_latency.json").read_text(encoding="utf-8"))
    p95 = {int(k): v["router_end_to_end_ms"]["p95"] for k, v in lat["warm"].items() if k != P.FULL}
    rule = cfg["selection_rule"]
    decision = P.apply_selection_rule({int(k): val["stability"][k]["campaign_weighted_all_sample"] for k in val["stability"]},
                                      p95, rule)
    out = {
        "script": "scripts/phase10/run_eval.py summarize", "generated_utc": datetime.now(timezone.utc).isoformat(),
        "config": cfg, "config_hash": P.config_hash(cfg),
        "ground_truth": {"prefix_level_labels_available": False,
                         "prefix_level_classification_metrics": "not computed - no valid prefix ground truth (approved option A, 2026-11-08)",
                         "full_session_labels_used_only_for": "the full-session checkpoint"},
        "selection": {**decision, "inputs": "val campaign_weighted_all_sample stability + router p95 latency (phase10_latency.json)",
                      "rule": rule, "status": "provisional (no prefix-level ground truth)"},
        "val": val,
    }
    if (OUT / "records_test.jsonl").exists():
        out["test"] = split_summary(cfg, "test")
    if (OUT / "records_lab.jsonl").exists():
        out["lab"] = lab_summary(cfg)
    EVIDENCE.mkdir(parents=True, exist_ok=True)
    (EVIDENCE / "phase10_evaluation.json").write_text(json.dumps(out, indent=1, default=float) + "\n", encoding="utf-8")
    print(json.dumps({"selection": out["selection"]["outcome"], "verdicts": decision["verdicts"]}, indent=1))


def main(argv=None):
    ap = argparse.ArgumentParser(description=__doc__, formatter_class=argparse.RawDescriptionHelpFormatter)
    sub = ap.add_subparsers(dest="cmd", required=True)
    pi = sub.add_parser("infer")
    pi.add_argument("--split", choices=["val", "test"], required=True)
    pi.add_argument("--limit", type=int, default=0, help="smoke test: only the first N sampled sessions")
    pi.add_argument("--out-dir", default=None, help="write records elsewhere (e.g. a reproducibility re-run)")
    sub.add_parser("lab")
    sub.add_parser("latency")
    sub.add_parser("summarize")
    args = ap.parse_args(argv)
    cfg = P.load_config(CONFIG)
    global OUT
    if getattr(args, "out_dir", None):
        OUT = Path(args.out_dir).resolve()
    OUT.mkdir(parents=True, exist_ok=True)
    {"infer": cmd_infer, "lab": cmd_lab, "latency": cmd_latency, "summarize": cmd_summarize}[args.cmd](args, cfg)


if __name__ == "__main__":
    main()
