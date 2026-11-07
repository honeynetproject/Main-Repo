"""Phase 9 rule evidence: measure every candidate fallback rule on the training dataset.

Selection bar (docs/CLASSIFICATION_RULES.md section 2), applied to the non-TEST rows (train+val
of the notebook split, random_state 42):
  * precision P(rule label in session labels | rule matches) >= 0.95, and
  * support >= 50 matching sessions, and
  * the behaviour is a plausible indicator of the label (candidates failing this are listed
    with a rejection note even when they pass the numeric bar).
TEST-split figures are reported only; they were not used to select or tune anything.

Matching uses the production matcher (ai_core.classifier.rules.Rule) on the training text
(" ".join(decoded tokens)), i.e. exactly the section0-v1 text the router receives.

Needs pyarrow, numpy, scikit-learn (.venv-ml):
    ./.venv-ml/bin/python scripts/phase9/rule_evidence.py --out docs/phases/evidence/phase9_rule_evidence.json
Exit code 1 if ai_core/classifier/rules.py RULES differs from the selected candidates.
"""
from __future__ import annotations

import argparse
import hashlib
import json
import sys
from datetime import date
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT))

import numpy as np  # noqa: E402
import pyarrow.parquet as pq  # noqa: E402

from ai_core.classifier.contract import LABELS  # noqa: E402
from ai_core.classifier.rules import RULES, Rule, RuleEngine, ruleset_version  # noqa: E402
from scripts.phase8._testdata import D, N_TOTAL, test_indices  # noqa: E402

MIN_PRECISION = 0.95
MIN_SUPPORT = 50


def R(rule_id, label, kind, patterns, description, technique, version=1):
    return Rule(rule_id, version, label, kind, tuple(patterns), description, technique)


# Candidate rules, proposed from ATT&CK technique descriptions BEFORE measuring. The bar decides.
CANDIDATES = [
    # Persistence
    R("R-PER-001", "Persistence", "token", ["crontab"], "Reads or edits the cron table.", "T1053.003 Scheduled Task/Job: Cron"),
    R("R-PER-002", "Persistence", "substring", [".ssh"], "References an .ssh directory (SSH key planting).", "T1098.004 Account Manipulation: SSH Authorized Keys"),
    R("R-PER-003", "Persistence", "substring", ["authorizedkeys"], "References authorized_keys (cleaned form 'authorizedkeys').", "T1098.004 Account Manipulation: SSH Authorized Keys"),
    R("R-PER-004", "Persistence", "token", ["chpasswd"], "Changes account passwords in batch.", "T1098 Account Manipulation"),
    R("R-PER-005", "Persistence", "token", ["passwd"], "Runs passwd (account password change).", "T1098 Account Manipulation"),
    R("R-PER-006", "Persistence", "token", ["useradd", "adduser"], "Creates a local account.", "T1136.001 Create Account: Local Account"),
    R("R-PER-007", "Persistence", "token", ["usermod"], "Modifies a local account.", "T1098 Account Manipulation"),
    R("R-PER-008", "Persistence", "substring", ["/etc/rc.local"], "References the rc.local boot script.", "T1037.004 Boot or Logon Initialization Scripts: RC Scripts"),
    R("R-PER-009", "Persistence", "sequence", ["systemctl enable"], "Enables a systemd unit.", "T1543.002 Create or Modify System Process: Systemd Service"),
    # Discovery
    R("R-DIS-001", "Discovery", "token", ["uname"], "Queries kernel/OS information.", "T1082 System Information Discovery"),
    R("R-DIS-002", "Discovery", "token", ["lscpu"], "Queries CPU information.", "T1082 System Information Discovery"),
    R("R-DIS-003", "Discovery", "substring", ["/proc/cpuinfo"], "Reads /proc/cpuinfo.", "T1082 System Information Discovery"),
    R("R-DIS-004", "Discovery", "token", ["free"], "Queries memory information.", "T1082 System Information Discovery"),
    R("R-DIS-005", "Discovery", "token", ["nproc"], "Queries the CPU count.", "T1082 System Information Discovery"),
    R("R-DIS-006", "Discovery", "token", ["whoami"], "Queries the current user.", "T1033 System Owner/User Discovery"),
    R("R-DIS-007", "Discovery", "token", ["w"], "Runs w (logged-in users).", "T1033 System Owner/User Discovery"),
    R("R-DIS-008", "Discovery", "token", ["id"], "Runs id (user and groups).", "T1033 System Owner/User Discovery"),
    R("R-DIS-009", "Discovery", "token", ["ifconfig", "netstat"], "Queries network configuration/connections.", "T1016 / T1049 Network Configuration / Connections Discovery"),
    R("R-DIS-010", "Discovery", "token", ["ps"], "Lists processes.", "T1057 Process Discovery"),
    R("R-DIS-011", "Discovery", "token", ["top"], "Lists processes interactively.", "T1057 Process Discovery"),
    R("R-DIS-012", "Discovery", "token", ["ls"], "Lists files and directories.", "T1083 File and Directory Discovery"),
    R("R-DIS-013", "Discovery", "token", ["pwd"], "Prints the working directory.", "T1083 File and Directory Discovery"),
    R("R-DIS-014", "Discovery", "substring", ["/proc/mounts"], "Reads the mount table.", "T1082 System Information Discovery"),
    R("R-DIS-015", "Discovery", "token", ["which"], "Checks whether a tool is installed.", "T1518 Software Discovery"),
    R("R-DIS-016", "Discovery", "substring", ["/etc/os-release", "/etc/issue"], "Reads the OS release file.", "T1082 System Information Discovery"),
    R("R-DIS-017", "Discovery", "token", ["hostname"], "Queries the host name.", "T1082 System Information Discovery"),
    # Execution
    R("R-EXE-001", "Execution", "token", ["chmod"], "Changes file mode (in this data: making a dropped file executable).", "Dataset labelling: Execution. ATT&CK also lists chmod under T1222.002 (Defense Evasion)"),
    R("R-EXE-002", "Execution", "token", ["nohup"], "Starts a process detached from the session.", "T1059.004 Command and Scripting Interpreter: Unix Shell"),
    R("R-EXE-003", "Execution", "prefix", ["./"], "Runs a file from the current directory.", "T1059.004 / T1204 Execution of a local file"),
    R("R-EXE-004", "Execution", "token", ["perl"], "Runs the Perl interpreter.", "T1059 Command and Scripting Interpreter"),
    R("R-EXE-005", "Execution", "token", ["python"], "Runs the Python interpreter (cleaned 'python3' -> 'python').", "T1059.006 Command and Scripting Interpreter: Python"),
    R("R-EXE-006", "Execution", "token", ["sh"], "Starts sh.", "T1059.004 Command and Scripting Interpreter: Unix Shell"),
    R("R-EXE-007", "Execution", "token", ["bash"], "Starts bash.", "T1059.004 Command and Scripting Interpreter: Unix Shell"),
    R("R-EXE-008", "Execution", "token", ["curl"], "Downloads with curl.", "T1105 Ingress Tool Transfer (Command and Control)"),
    R("R-EXE-009", "Execution", "token", ["wget"], "Downloads with wget.", "T1105 Ingress Tool Transfer (Command and Control)"),
    R("R-EXE-010", "Execution", "token", ["tftp"], "Downloads with tftp.", "T1105 Ingress Tool Transfer (Command and Control)"),
    # Defense Evasion
    R("R-DEF-001", "Defense Evasion", "token", ["chattr"], "Changes file attributes (e.g. immutable flag).", "T1222.002 File and Directory Permissions Modification: Linux"),
    R("R-DEF-002", "Defense Evasion", "substring", ["/dev/shm"], "Works in the memory-backed /dev/shm directory.", "T1564.001 Hide Artifacts (staging outside persistent storage)"),
    R("R-DEF-003", "Defense Evasion", "sequence", ["history -c"], "Clears shell history.", "T1070.003 Indicator Removal: Clear Command History"),
    R("R-DEF-004", "Defense Evasion", "token", ["HISTFILE"], "Touches HISTFILE (e.g. unset HISTFILE).", "T1070.003 / T1562.003 Impair Command History Logging"),
    R("R-DEF-005", "Defense Evasion", "substring", ["/var/log"], "References system log files.", "T1070.002 Indicator Removal: Clear Linux Logs"),
    R("R-DEF-006", "Defense Evasion", "token", ["pkill", "kill", "killall"], "Kills processes.", "T1562.001 Impair Defenses: Disable or Modify Tools"),
    R("R-DEF-007", "Defense Evasion", "token", ["setenforce"], "Changes SELinux enforcement.", "T1562.001 Impair Defenses"),
    # Impact
    R("R-IMP-001", "Impact", "token", ["iptables", "SuSEfirewall"], "Stops or changes the host firewall.", "T1562.004 (ATT&CK: Defense Evasion); dataset labels some of these Impact"),
    R("R-IMP-002", "Impact", "token", ["reboot", "shutdown", "halt"], "Reboots or halts the system.", "T1529 System Shutdown/Reboot"),
    # Other
    R("R-OTH-001", "Other", "substring", ["/dev/udp/"], "Writes to a /dev/udp pseudo-device.", "Dataset 'Other' examples"),
    R("R-OTH-002", "Other", "token", ["UDPTESTDATA"], "UDP test marker string.", "Dataset 'Other' examples"),
]

# Candidates that pass the numeric bar but are rejected on behavioural grounds.
DOMAIN_REJECT = {
    "R-EXE-008": "Downloading is Ingress Tool Transfer (T1105, Command and Control), not execution; the equivalent "
                 "wget candidate has low precision, so the curl figure reflects one campaign, not the behaviour.",
}


def sha256_file(p):
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def main(argv=None) -> int:
    ap = argparse.ArgumentParser()
    ap.add_argument("--out", type=Path, required=True)
    args = ap.parse_args(argv)
    path = D / "processed/ssh_attacks_decoded.parquet"
    t = pq.read_table(path, columns=["full_session", "Set_Fingerprint"]).to_pydict()
    assert len(t["full_session"]) == N_TOTAL
    padded = [f" {' '.join(toks)} " for toks in t["full_session"]]
    y = np.array([[l in set(s) for l in LABELS] for s in t["Set_Fingerprint"]], dtype=bool)
    is_test = np.zeros(N_TOTAL, dtype=bool)
    is_test[test_indices()] = True
    tr, te = ~is_test, is_test
    base = {l: float(y[tr, i].mean()) for i, l in enumerate(LABELS)}

    def stats(match, mask, li):
        m = match & mask
        n = int(m.sum())
        hits = int((m & y[:, li]).sum())
        return n, (hits / n if n else None)

    rows, matches = [], {}
    for c in CANDIDATES:
        match = np.fromiter((c.first_match(p) is not None for p in padded), dtype=bool, count=N_TOTAL)
        matches[c.rule_id] = match
        li = LABELS.index(c.label)
        n_tr, p_tr = stats(match, tr, li)
        n_te, p_te = stats(match, te, li)
        passes = bool(n_tr >= MIN_SUPPORT and p_tr is not None and p_tr >= MIN_PRECISION)
        rows.append({
            **c.canonical(), "description": c.description, "technique": c.technique,
            "non_test": {"support": n_tr, "precision": p_tr,
                         "lift": (p_tr / base[c.label]) if p_tr is not None and base[c.label] else None},
            "test": {"support": n_te, "precision": p_te},
            "passes_numeric_bar": passes,
            "domain_rejection": DOMAIN_REJECT.get(c.rule_id),
            "selected": passes and c.rule_id not in DOMAIN_REJECT,
        })

    selected = [c for c, r in zip(CANDIDATES, rows) if r["selected"]]
    prod_ok = sorted(r.canonical()["rule_id"] for r in RULES) == sorted(c.rule_id for c in selected) and \
        all(next(c for c in selected if c.rule_id == r.rule_id).canonical() == r.canonical() for r in RULES)

    # Whole fallback on the TEST split (union of selected rules per label); informational only.
    fb = {}
    any_match = np.zeros(N_TOTAL, dtype=bool)
    for i, l in enumerate(LABELS):
        pred = np.zeros(N_TOTAL, dtype=bool)
        for c in selected:
            if c.label == l:
                pred |= matches[c.rule_id]
        any_match |= pred
        tp = int((pred & y[:, i] & te).sum())
        fp = int((pred & ~y[:, i] & te).sum())
        fn = int((~pred & y[:, i] & te).sum())
        fb[l] = {"tp": tp, "fp": fp, "fn": fn, "precision": tp / (tp + fp) if tp + fp else None,
                 "recall": tp / (tp + fn) if tp + fn else None}
    out = {
        "generated": date.today().isoformat(),
        "script": "scripts/phase9/rule_evidence.py",
        "dataset": {"path": str(path.relative_to(ROOT)), "sha256": sha256_file(path), "rows": N_TOTAL,
                    "non_test_rows": int(tr.sum()), "test_rows": int(te.sum()),
                    "split": "sklearn train_test_split(test_size=0.2, random_state=42) as in the training notebook"},
        "selection_bar": {"min_precision": MIN_PRECISION, "min_support": MIN_SUPPORT, "applied_to": "non_test rows",
                          "plus": "documented behavioural plausibility"},
        "label_base_rates_non_test": base,
        "candidates": rows,
        "selected_rule_ids": [c.rule_id for c in selected],
        "production_ruleset_version": ruleset_version(RULES) if RULES else None,
        "selected_ruleset_version": RuleEngine(selected).version if selected else None,
        "production_matches_selected": bool(prod_ok),
        "fallback_on_test_split": {"per_label": fb, "sessions": int(te.sum()),
                                   "no_rule_match_fraction": float((~any_match & te).sum() / te.sum())},
        "caveats": [
            "Discovery is present in >99% of sessions, so its precision is close to the base rate (lift ~1).",
            "About 91% of sessions come from a few repeated bot campaigns, which inflates support and precision.",
            "Precision is session-level label agreement with the dataset's labelling scheme, not proof of attacker intent.",
        ],
    }
    args.out.parent.mkdir(parents=True, exist_ok=True)
    args.out.write_text(json.dumps(out, indent=1) + "\n")
    for r in rows:
        nt = r["non_test"]
        print(f"{r['rule_id']} {r['label']:15s} {r['kind']:9s} {str(r['patterns']):40s} "
              f"n={nt['support']:7d} p={nt['precision'] if nt['precision'] is None else round(nt['precision'], 4)} "
              f"test_p={r['test']['precision'] if r['test']['precision'] is None else round(r['test']['precision'], 4)} "
              f"{'SELECTED' if r['selected'] else ('reject(domain)' if r['passes_numeric_bar'] else 'reject')}")
    print("fallback on TEST:", json.dumps(fb))
    print("no_rule_match_fraction(TEST):", out["fallback_on_test_split"]["no_rule_match_fraction"])
    print("production_matches_selected:", prod_ok)
    return 0 if prod_ok else 1


if __name__ == "__main__":
    raise SystemExit(main())
