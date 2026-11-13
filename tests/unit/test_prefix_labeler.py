"""UNIT tests for the evidence-based prefix labeller (scripts/prefix_gt/prefix_labeler.py).

Synthetic commands plus a real-data agreement check against the AI-adjudicated reference. Standard library only
(.venv and .venv-ml). No model, no torch.
"""
import json
import re

import pytest

from scripts.prefix_gt import gt
from scripts.prefix_gt import prefix_labeler as PL

L = list(PL.LABELS)


def labels(commands):
    return set(PL.label_prefix(commands)["labels"])


def one(command):
    return {l: set(m) for l, m in PL.classify_command(command).items()}


# ---- individual mappings ---------------------------------------------------------------------------------------
def test_discovery_confirmed_literals():
    assert labels(["uname -a"]) == {"Discovery"}
    assert labels(["cat /proc/cpuinfo | grep name"]) == {"Discovery"}
    assert labels(["lscpu"]) == {"Discovery"} and labels(["nproc"]) == {"Discovery"}
    assert "Discovery" in one("ls -la")["Discovery"] or labels(["ls -la"]) == {"Discovery"}


def test_discovery_suspicious_dis15_and_not_id_assignment():
    r = PL.label_prefix(["id"])
    assert r["labels"] == ["Discovery"] and r["label_strengths"]["Discovery"] == "suspicious"
    assert labels(["echo x id=3146"]) == set()          # id= is not the id command


def test_persistence_passwd_chpasswd_confirmed_and_cron_split():
    assert labels(["echo root:x | chpasswd"]) == {"Persistence"}
    assert PL.label_prefix(["passwd"])["label_strengths"]["Persistence"] == "confirmed"
    # cron listing only -> suspicious + caution; cron edit -> confirmed
    lst = PL.label_prefix(["crontab -l"])
    assert lst["label_strengths"]["Persistence"] == "suspicious" and lst["mandatory_review_caution"]
    assert PL.label_prefix(["crontab myjobs"])["label_strengths"]["Persistence"] == "confirmed"


def test_ssh_key_write_is_persistence_inspection_is_discovery():
    assert "Persistence" in one("echo ssh-rsa AAA >> ~/.ssh/authorized_keys")
    assert PL.classify_command("echo k >> ~/.ssh/authorized_keys")["Persistence"] == {"PER-02": "confirmed"}
    # inspecting the key store is Discovery, never Persistence
    assert "Persistence" not in one("cat ~/.ssh/authorized_keys")
    assert "Discovery" in one("cat ~/.ssh/authorized_keys")


def test_execution_mappings_including_path_verb():
    assert labels(["chmod +x x"]) == {"Execution"}
    assert labels(["nohup ./x &"]) == {"Execution"}
    assert labels(["./payload"]) == {"Execution"}
    assert labels(["LC_ALL=C ~/abcdef"]) == {"Execution"}       # run a file by path (not just ./)
    assert labels(["LC_ALL=C /tmp/knrm"]) == {"Execution"}


def test_bare_shell_escape_and_busybox_probe_are_neutral():
    assert labels(["sh"]) == set() and labels(["enable"]) == set() and labels(["shell"]) == set()
    assert labels(["/bin/busybox MIRAI"]) == set()              # presence probe, not EXE-02
    assert labels(["/bin/busybox"]) == set()


def test_download_tool_distinction():
    assert labels(["curl http://h/x -o x"]) == {"Execution"}     # EXE-07 suspicious
    assert PL.label_prefix(["curl http://h/x -o x"])["label_strengths"]["Execution"] == "suspicious"
    assert labels(["wget http://h/x"]) == set()                  # wget download: no label (§7)
    assert labels(["tftp 1.2.3.4 -c get x"]) == set()


def test_defense_evasion_and_impact_literals():
    assert labels(["chattr +i x"]) == {"Defense Evasion"}
    assert "Defense Evasion" in one("cd /dev/shm")
    assert labels(["reboot"]) == {"Impact"}
    assert labels(["rm -rf /"]) == {"Impact"}
    assert labels(["rm -rf /var/tmp/.x"]) == set()               # non-system rm is neutral, not Impact


def test_harmless_only_for_positive_behaviours_never_from_absence():
    assert labels(["scp -t /tmp/x"]) == {"Harmless"}
    assert labels(["exit"]) == set() and labels(["cd /tmp", "clear"]) == set()   # not Harmless


def test_decoded_payload_is_judged():
    # base64 of: rm -rf .ssh ; wget ... ; a decodable dota-style payload piped into bash
    import base64
    payload = "#!/bin/bash\nrm -rf .ssh\ncd /tmp\n./x"
    b = base64.b64encode(payload.encode()).decode()
    got = labels([f'echo {b} | base64 --decode | bash'])
    assert "Execution" in got and "Persistence" in got          # EXE-04 + PER-02 (.ssh delete in payload)


def test_no_lookahead_and_multilabel():
    cmds = ["cd /tmp", "uname", "chmod 700 ~/.ssh"]
    assert labels(cmds[:1]) == set()                            # cd alone -> nothing
    assert labels(cmds[:2]) == {"Discovery"}                    # + uname
    three = labels(cmds)                                        # + chmod on .ssh: Execution (chmod) & Persistence (prepare)
    assert {"Discovery", "Execution", "Persistence"} <= three


def test_status_precedence_d079():
    # confirmed Discovery + cron-listing-only Persistence -> LABELED, caution flag kept
    r = PL.label_prefix(["uname", "crontab -l"])
    assert r["status"] == "LABELED" and r["mandatory_review_caution"]
    assert PL.label_prefix(["crontab -l"])["status"] == "SUSPICIOUS_ONLY"
    assert PL.label_prefix(["cd /tmp"])["status"] == "INSUFFICIENT_EVIDENCE"


def test_label_and_strength_vectors_use_model_order():
    r = PL.label_prefix(["uname", "crontab -l"])
    assert PL.label_vector(r["labels"]) == [1 if l in ("Discovery", "Persistence") else 0 for l in L]
    sv = PL.strength_vector(r["label_strengths"])
    assert sv[L.index("Discovery")] == 2 and sv[L.index("Persistence")] == 1 and sv[L.index("Execution")] == 0


# ---- agreement with the AI-adjudicated reference: VALIDATION prefixes only ------------------------------------
# D-082/D-086: TEST reference records are discarded at load and never scored, so the labeller (whose output trains
# prefix models) is no longer accepted against TEST. On 2026-11-13 validation gave 304/311 label sets, 309/311 statuses.
PRIV = gt.PRIVATE
HAVE = all((PRIV / n).is_file() for n in ("work_items.jsonl", "payloads.jsonl")) and \
    (PRIV / "final_gt/prefix_ground_truth.jsonl").is_file()


@pytest.mark.skipif(not HAVE, reason="private reference absent")
def test_labeller_agrees_with_the_adjudicated_reference():
    wi = {w["item_key"]: w for w in map(json.loads, open(PRIV / "work_items.jsonl", encoding="utf-8"))}
    pay = {r["id"]: r.get("text") for r in map(json.loads, open(PRIV / "payloads.jsonl", encoding="utf-8"))}
    gtr = {r["prefix_id"]: r for r in map(json.loads, open(PRIV / "final_gt/prefix_ground_truth.jsonl", encoding="utf-8"))
           if r["split"] == "validation"}
    assert gtr and all(r["split"] == "validation" for r in gtr.values())

    def stmts_for(item):
        out = {}
        for c in item["commands"]:
            st = [c["raw"]]
            pid = c.get("decoded_payload")
            if pid and pay.get(pid):
                st += [s for s in re.split(r"[\n;]", pay[pid]) if s.strip()]
            out[c["i"]] = st
        return out

    exact = tot = status = 0
    for key, w in wi.items():
        sm = stmts_for(w)
        counted = [c["i"] for c in w["commands"] if c["raw"].strip()]
        for k in w["checkpoints"]:
            pid = f"{key}@{k}"
            if pid not in gtr:
                continue
            stmts = [sm[i] for i in range(1, counted[k - 1] + 1) if i in sm]
            r = PL.label_prefix_statements(stmts)
            tot += 1
            exact += set(r["labels"]) == set(gtr[pid]["labels"] or [])
            status += r["status"] == gtr[pid]["status"]
    assert exact / tot >= 0.95, f"label-set agreement {exact}/{tot}"
    assert status / tot >= 0.95, f"status agreement {status}/{tot}"
