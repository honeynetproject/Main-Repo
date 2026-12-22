"""OT-36 check (D-428/D-429): run inside the ai-core container, read-only, prints no secret.

    $DCU exec -T ai-core python - [SESSION_ID] < $W/scripts/hybrid/ot36_check.py

Without SESSION_ID it checks the newest session. It asks the container's own API (the token comes from the container's
environment and is never printed) and reads the session's PDF report, if one exists yet. Standard library and
``ai_core`` only, because the ai-core image holds nothing else. ``CHECK_API`` and ``REPORT_DIR`` override the defaults
(Claude used them to test this script against a local API before the owner ran it).
"""
import json
import os
import sys
import urllib.request

BASE = os.environ.get("CHECK_API", "http://127.0.0.1:8000")
REPORT_DIR = os.environ.get("REPORT_DIR", "/app/reports/generated")
SECRET = "Fake1234"                     # the fake password typed in step f; it must never be shown


def get(path):
    req = urllib.request.Request(BASE + path, headers={"Authorization": "Bearer " + os.environ["AI_CORE_API_TOKEN"]})
    with urllib.request.urlopen(req, timeout=10) as r:
        return json.load(r)


def main():
    sid = sys.argv[1] if len(sys.argv) > 1 else get("/api/v1/sessions?status=all&limit=1")["items"][0]["session_id"]
    d = get(f"/api/v1/sessions/{sid}")
    real = [c for c in d["commands"] if c.strip()]
    print(f"session {sid} | {len(real)} commands | status {d.get('status')}")
    steps = d.get("predictions") or []
    print(f"steps {len(steps)} | rule_labels on every step: {bool(steps) and all('rule_labels' in p for p in steps)}")
    for p in steps:
        print(f"  after {p['command_count']:>2} {p['trigger']:<16} model {', '.join(p['predicted_labels']) or 'none'}"
              f" | rules {', '.join(p.get('rule_labels') or []) or 'none'}")
    rank = {s: n for n, s in enumerate(("critical", "high", "medium", "low"))}
    found = sorted(d["detections"]["detections"], key=lambda x: (rank[x["severity"]], x["commands"][0]))
    print(f"techniques {len(found)} | catalogue {d['detections']['version']}")
    for t in found:
        print(f"  {t['technique']:<10} {t['severity']:<6} " + "; ".join(f"#{i} {d['commands'][i - 1]}".replace(SECRET, "<typed password>")
                                                              for i in t["commands"][:2]))
    det = get("/api/v1/detections?limit=50")
    blob = json.dumps(det)
    ex = det.get("technique_examples") or {}
    print(f"overview examples for {len(ex)} techniques | /dev/shm example: "
          f"{any('/dev/shm' in e['text'] for e in ex.get('T1564', []))} | typed password hidden: {SECRET not in blob}"
          f" | masked form shown: {'[redacted]' in blob}")
    rep = d.get("report")
    if not rep:
        print("report: none yet (it is written a few minutes after the session ends; run this again later)")
        return
    from ai_core.reports import pdf
    path = os.path.join(REPORT_DIR, rep["report_id"] + ".pdf")
    text = " ".join(pdf.extract_text(open(path, "rb").read()).split())
    # a "#n command" pair of this session, as v5 prints it in the techniques table (v4 printed only "#n")
    pairs = [f"#{i} " + " ".join(d["commands"][i - 1].split())[:40] for t in found for i in t["commands"][:1]
             if SECRET not in d["commands"][i - 1]]
    techniques_part = text.split("Attack Techniques")[-1]
    version = next((w for w in text.split() if w.startswith("cdp-report-v")), "unknown")
    print(f"report {version} | classification over time: {'Classification over time' in text}"
          f" | hybrid result: {'Hybrid result' in text} | commands in techniques: {bool(pairs) and any(p in techniques_part for p in pairs)}"
          f" | typed password hidden: {SECRET not in text}")


main()
