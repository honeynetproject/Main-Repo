"""CPU latency benchmark for the Phase 9 ClassifierRouter (both routes). Writes machine-readable JSON.

  ./.venv-ml/bin/python scripts/phase9/router_benchmark.py --out docs/phases/evidence/phase9_router_benchmark.json

Method (same input set as scripts/phase8/benchmark.py: 300 random TEST-split training texts, seed 2024,
sampled in a separate process):
* router start-up timed with the real model (SHA-256 + load + smoke inference) and without it;
* model route: for each text, the Phase 8 adapter (direct) and router.classify() are timed back to
  back in alternating order, so machine-load drift affects both; the paired difference is the router
  overhead (thread hand-off, input/output validation, result building, logging);
* fallback route: a router whose MODEL_DIR is empty (rules only);
* batch size 1, latency includes tokenisation. Logging is at WARNING so per-call INFO lines do not
  dominate; RSS from /proc/self/status.
"""
import argparse
import json
import logging
import platform
import statistics
import subprocess
import sys
import tempfile
import time
from collections import Counter
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))


def _status(key):
    for line in open("/proc/self/status"):
        if line.startswith(key + ":"):
            return int(line.split()[1]) / 1024.0
    return None


def pct(vals, q):
    s = sorted(vals)
    k = (len(s) - 1) * q
    lo, hi = int(k), min(int(k) + 1, len(s) - 1)
    return s[lo] + (s[hi] - s[lo]) * (k - lo)


def summary(v):
    return {"p50": round(pct(v, .5), 3), "p95": round(pct(v, .95), 3), "mean": round(statistics.fmean(v), 3),
            "min": round(min(v), 3), "max": round(max(v), 3), "n": len(v)}


def main():
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", default=None)
    ap.add_argument("--sessions", type=int, default=300)
    ap.add_argument("--warmup", type=int, default=20)
    a = ap.parse_args()
    rss_start = _status("VmRSS")
    with tempfile.TemporaryDirectory() as td:
        tf = Path(td) / "texts.json"
        subprocess.run([sys.executable, str(ROOT / "scripts/phase8/_dump_texts.py"), str(a.sessions), "2024", str(tf)],
                       check=True)
        texts = json.loads(tf.read_text())
    logging.basicConfig(level=logging.WARNING)

    import torch
    from ai_core.classifier import ClassificationMetadata, ClassifierRouter
    md = ClassificationMetadata(command_count_total=1, full_session_rule="section0-v1")

    t0 = time.perf_counter()
    router = ClassifierRouter(env={"MODEL_DIR": str(ROOT / "models/models")})
    init_model_s = time.perf_counter() - t0
    h = router.health()
    assert h.mode == "distilbert", h
    rss_after_load = _status("VmRSS")
    adapter = router._adapter          # the Phase 8 SessionClassifier the router wraps
    for i in range(a.warmup):
        router.classify("warm", texts[i % len(texts)], md)

    direct, routed, overhead = [], [], []
    methods, statuses = Counter(), Counter()
    for i, t in enumerate(texts):
        order = (0, 1) if i % 2 == 0 else (1, 0)
        d = r = None
        for which in order:
            s = time.perf_counter()
            if which == 0:
                adapter.predict(t)
                d = (time.perf_counter() - s) * 1000
            else:
                res = router.classify(f"b{i}", t, md)
                r = (time.perf_counter() - s) * 1000
                methods[res.method.value] += 1
                statuses[res.status.value] += 1
        direct.append(d)
        routed.append(r)
        overhead.append(r - d)

    with tempfile.TemporaryDirectory() as empty:
        t0 = time.perf_counter()
        fb = ClassifierRouter(env={"MODEL_DIR": empty})
        init_fb_s = time.perf_counter() - t0
        assert fb.health().mode == "rule_fallback"
        fb_lat, fb_status, fb_labels = [], Counter(), Counter()
        for i, t in enumerate(texts):
            s = time.perf_counter()
            res = fb.classify(f"f{i}", t, md)
            fb_lat.append((time.perf_counter() - s) * 1000)
            fb_status[res.status.value] += 1
            fb_labels.update(res.predicted_labels)
        rej = []
        for i in range(300):
            s = time.perf_counter()
            fb.classify("r", "cat /etc/passwd | grep root ;", md)
            rej.append((time.perf_counter() - s) * 1000)

    cpu = next((l.split(":", 1)[1].strip() for l in open("/proc/cpuinfo") if l.startswith("model name")), "")
    res = {
        "script": "scripts/phase9/router_benchmark.py",
        "input_set": f"{a.sessions} random TEST-split training texts (seed 2024), same as phase8_benchmark.json",
        "model_version": h.model_version,
        "rule_set_version": h.rule_set_version,
        "timeout_ms": h.timeout_ms,
        "startup_s": {"with_model_sha256_load_smoke": round(init_model_s, 3), "fallback_only": round(init_fb_s, 4)},
        "model_route_ms": {"router_classify": summary(routed), "phase8_adapter_direct": summary(direct),
                           "router_overhead_paired": summary(overhead)},
        "model_route_outcomes": {"method": dict(methods), "status": dict(statuses)},
        "fallback_route_ms": summary(fb_lat),
        "fallback_route_outcomes": {"status": dict(fb_status), "labels": dict(fb_labels)},
        "invalid_input_rejection_ms": summary(rej),
        "memory_mib": {"rss_at_process_start": round(rss_start, 1), "rss_after_router_init": round(rss_after_load, 1),
                       "rss_end": round(_status("VmRSS"), 1), "peak_rss": round(_status("VmHWM"), 1)},
        "environment": {"cpu": cpu, "python": platform.python_version(), "torch": torch.__version__,
                        "torch_threads": torch.get_num_threads(), "platform": platform.platform(),
                        "load_average_1m": round(__import__("os").getloadavg()[0], 2)},
        "notes": "Single run on a shared machine; the playbook sets no latency target, so no pass/fail is claimed.",
    }
    out = json.dumps(res, indent=2)
    print(out)
    if a.out:
        Path(a.out).parent.mkdir(parents=True, exist_ok=True)
        Path(a.out).write_text(out + "\n")


if __name__ == "__main__":
    main()
