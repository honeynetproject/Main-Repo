"""UNIT tests for AI expert adjudication (scripts/prefix_gt/ai_adjudicate.py).

Synthetic fixtures only (tiny items, hand-built passes, a small payload table). No dataset, model or real
annotation is read; the real-data run is tests/integration/test_ai_adjudicate_real.py. Standard library only
(.venv and .venv-ml). Covers: the independent detector read, each disagreement-resolution rule, status
precedence (D-079), the cron caution flag, and the record validator — including deliberately corrupted records
that the validator must reject (invalid labels, out-of-range evidence, wrong status, unsanitized rationale).
"""
import copy

import pytest

from scripts.prefix_gt import ai_adjudicate as AJ
from scripts.prefix_gt import gt


# ---- fixtures -------------------------------------------------------------------------------------------------
def item(key, commands, checkpoints=None, decoded=None):
    """commands: list of raw strings. decoded: {i: payload_id} linking a command to a payload."""
    decoded = decoded or {}
    cmds = []
    for i, c in enumerate(commands, 1):
        d = {"i": i, "raw": c}
        if i in decoded:
            d["decoded_payload"] = decoded[i]
        cmds.append(d)
    return {"item_key": key, "n_commands": len(cmds), "checkpoints": checkpoints or list(range(1, len(cmds) + 1)),
            "commands": cmds}


def pass_rec(it, letter, command_evidence, confidence="medium"):
    """command_evidence: {i: [(label, strength, mapping_id)]}. Derives a prefix judgement at every checkpoint."""
    rec = {"item_key": it["item_key"], "annotator_pass": letter, "guideline_version": "1.0",
           "command_evidence": [], "prefixes": []}
    for i, labs in sorted(command_evidence.items()):
        rec["command_evidence"].append({"i": i, "labels": [
            {"label": l, "strength": s, "mapping_id": m, "technique": "T1082",
             "rationale": f"command {i} matches {m}"} for l, s, m in labs]})
    for k in it["checkpoints"]:
        per = {}
        for i, labs in command_evidence.items():
            if i <= k:
                for l, s, m in labs:
                    cur = per.get(l)
                    per[l] = {"label": l, "strength": gt._stronger(cur["strength"], s) if cur else s,
                              "evidence_commands": (cur["evidence_commands"] if cur else []) + [i],
                              "mapping_id": m, "technique": "T1082", "rationale": f"{m}"}
        rec["prefixes"].append({"k": k, "labels": list(per.values()),
                                "status": gt.expected_status({l: e["strength"] for l, e in per.items()}),
                                "confidence": confidence, "reasoning": "synthetic"})
    return rec


PAYLOADS = {
    "P_SSH_DELETE": "#!/bin/bash; cd /tmp; rm -rf .ssh; mkdir .X; cat /tmp/.X/initall | bash",   # ssh delete
    "P_PERL_BOT": "my $x = 1; use IO::Socket; connect; print 'readable perl'",                   # readable
    "P_PLAIN": "echo hello; ls -la",
}


# ---- independent detector read --------------------------------------------------------------------------------
def test_independent_read_detects_ssh_delete_in_decoded_payload():
    stmts = ["echo <<BLOB>> | base64 --decode | bash"] + PAYLOADS["P_SSH_DELETE"].split(";")
    read = AJ.independent_command_read(stmts)
    assert read.get("PER-02") == ("Persistence", "confirmed")


def test_independent_read_no_persistence_for_plain_commands():
    assert AJ.independent_command_read(["uname -a", "ls -la"]) == {}


def test_independent_read_cron_listing_vs_edit():
    assert AJ.independent_command_read(["crontab -l"]).get("PER-01") == ("Persistence", "suspicious")
    assert AJ.independent_command_read(["crontab myfile"]).get("PER-09") == ("Persistence", "confirmed")


# ---- resolution of one-sided (contested) labels ---------------------------------------------------------------
def _resolve(label, proposer_evidence, it, k, payloads=PAYLOADS):
    stmts = AJ.statements_by_command(it, payloads)
    proposer = pass_rec(it, "B", proposer_evidence)
    return AJ.resolve_contest(label, proposer, it, k, stmts, payloads)


def test_oth01_dropped_when_payload_is_decodable():
    it = item("K1", ["echo <<BLOB B007>> | base64 --decode | perl"], decoded={1: "P_PERL_BOT"})
    c = _resolve("Other", {1: [("Other", "suspicious", "OTH-01")]}, it, 1)
    assert c.keep is False and "readable" in c.basis


def test_oth01_kept_when_blob_has_no_decoded_payload():
    it = item("K1", ["echo <<BLOB B99: 999 chars>> | base64 --decode | sh"])     # no decoded_payload link
    c = _resolve("Other", {1: [("Other", "suspicious", "OTH-01")]}, it, 1)
    assert c.keep is True and c.strength == "suspicious" and c.mapping_id == "OTH-01"


def test_per02_kept_when_decoded_payload_deletes_ssh():
    it = item("K1", ["echo <<BLOB>> | base64 --decode | bash"], decoded={1: "P_SSH_DELETE"})
    c = _resolve("Persistence", {1: [("Persistence", "confirmed", "PER-02")]}, it, 1)
    assert c.keep is True and c.strength == "confirmed" and "ssh_form" in c.verdict


def test_per02_dropped_when_no_ssh_change():
    it = item("K1", ["echo <<BLOB>> | base64 --decode | bash"], decoded={1: "P_PLAIN"})
    c = _resolve("Persistence", {1: [("Persistence", "confirmed", "PER-02")]}, it, 1)
    assert c.keep is False


def test_exe02_dropped_for_bare_busybox_kept_for_dotslash():
    it = item("K1", ["/bin/busybox"])
    assert _resolve("Execution", {1: [("Execution", "confirmed", "EXE-02")]}, it, 1).keep is False
    it2 = item("K1", ["./payload"])
    assert _resolve("Execution", {1: [("Execution", "confirmed", "EXE-02")]}, it2, 1).keep is True


def test_oth02_dropped_for_ping_kept_for_netcat():
    it = item("K1", ["ping 1.2.3.4"])
    assert _resolve("Other", {1: [("Other", "suspicious", "OTH-02")]}, it, 1).keep is False
    it2 = item("K1", ["nc 1.2.3.4 4444"])
    assert _resolve("Other", {1: [("Other", "suspicious", "OTH-02")]}, it2, 1).keep is True


def test_har03_kept_for_pasted_url():
    it = item("K1", ["http://example.test/x.php?id=1"])
    c = _resolve("Harmless", {1: [("Harmless", "suspicious", "HAR-03")]}, it, 1)
    assert c.keep is True and c.strength == "suspicious"


def test_unknown_mapping_is_preserved_unresolved():
    it = item("K1", ["weird"])
    c = _resolve("Impact", {1: [("Impact", "suspicious", "IMP-99")]}, it, 1)
    assert c.keep is None     # no documented detector -> unresolved, never guessed


# ---- whole-prefix adjudication --------------------------------------------------------------------------------
def _adj(it, ev_a, ev_b, k, payloads=PAYLOADS):
    stmts = AJ.statements_by_command(it, payloads)
    a = pass_rec(it, "A", ev_a)
    b = pass_rec(it, "B", ev_b)
    return AJ.adjudicate_prefix(it, k, "validation", a, b, stmts, payloads)


def test_concordant_prefix_is_accepted_unchanged():
    it = item("K1", ["uname -a", "ls"])
    ev = {1: [("Discovery", "confirmed", "DIS-01")]}
    adj = _adj(it, ev, ev, 2)
    assert adj["resolution_status"] == AJ.CONCORDANT
    assert adj["final_label_strengths"] == {"Discovery": "confirmed"} and adj["status"] == "LABELED"
    assert adj["confidence"] == "high"


def test_disagreement_resolved_adds_per02_and_drops_oth01():
    it = item("K1", ["cd /tmp || cd /dev/shm", "echo <<BLOB>>|base64 --decode|bash"], decoded={2: "P_SSH_DELETE"})
    ev_a = {2: [("Execution", "confirmed", "EXE-04")]}
    ev_b = {2: [("Execution", "confirmed", "EXE-04"), ("Other", "suspicious", "OTH-01"),
               ("Persistence", "confirmed", "PER-02")]}
    adj = _adj(it, ev_a, ev_b, 2)
    assert adj["resolution_status"] == AJ.ADJUDICATED
    assert set(adj["final_labels"]) == {"Execution", "Persistence"}       # Other dropped, Persistence kept
    assert adj["status"] == "LABELED"
    assert adj["adjudication"]["changed_vs_pass_a"] == ["Persistence"]
    assert adj["adjudication"]["changed_vs_pass_b"] == ["Other"]


def test_status_precedence_confirmed_not_overridden_by_suspicious_persistence():
    # Discovery confirmed + cron-listing-only Persistence (suspicious) -> LABELED with caution flag (D-079/D-080)
    it = item("K1", ["uname", "crontab -l"])
    ev = {1: [("Discovery", "confirmed", "DIS-01")], 2: [("Persistence", "suspicious", "PER-01")]}
    adj = _adj(it, ev, ev, 2)
    assert adj["status"] == "LABELED"
    assert adj["mandatory_review_caution"] is True
    assert adj["final_label_strengths"]["Persistence"] == "suspicious"


def test_insufficient_evidence_never_becomes_harmless():
    it = item("K1", ["cd /tmp", "exit"])
    adj = _adj(it, {}, {}, 2)
    assert adj["final_labels"] == [] and adj["status"] == "INSUFFICIENT_EVIDENCE"
    assert "Harmless" not in (adj["final_labels"] or [])


# ---- the record validator: valid passes, corrupted records are rejected ---------------------------------------
def _valid_record():
    it = item("K1", ["uname -a", "ls"])
    ev = {1: [("Discovery", "confirmed", "DIS-01")]}
    adj = _adj(it, ev, ev, 2)
    return AJ.ground_truth_record(adj), it


def test_valid_record_passes_validation():
    rec, it = _valid_record()
    assert AJ.validate_record(rec, it) == []


def test_validator_rejects_invalid_label():
    rec, it = _valid_record()
    bad = copy.deepcopy(rec)
    bad["labels"] = ["Discovery", "NotARealClass"]
    bad["label_strengths"]["NotARealClass"] = "confirmed"
    assert any("seven-class" in e for e in AJ.validate_record(bad, it))


def test_validator_rejects_evidence_beyond_checkpoint():
    rec, it = _valid_record()
    bad = copy.deepcopy(rec)
    bad["evidence"][0]["evidence_commands"] = [1, 99]        # 99 > k=2
    assert any("outside 1.." in e for e in AJ.validate_record(bad, it))


def test_validator_rejects_wrong_status():
    rec, it = _valid_record()
    bad = copy.deepcopy(rec)
    bad["status"] = "SUSPICIOUS_ONLY"                         # has a confirmed label -> must be LABELED
    errs = AJ.validate_record(bad, it)
    assert any("D-079" in e or "SUSPICIOUS_ONLY" in e for e in errs)


def test_validator_rejects_insufficient_with_labels():
    rec, it = _valid_record()
    bad = copy.deepcopy(rec)
    bad["status"] = "INSUFFICIENT_EVIDENCE"
    assert AJ.validate_record(bad, it)                        # labels present with INSUFFICIENT_EVIDENCE


def test_validator_rejects_label_strength_mismatch():
    rec, it = _valid_record()
    bad = copy.deepcopy(rec)
    bad["label_strengths"] = {"Execution": "confirmed"}      # disagrees with labels == ["Discovery"]
    assert any("disagree" in e for e in AJ.validate_record(bad, it))


def test_validator_rejects_unsanitized_rationale():
    rec, it = _valid_record()
    bad = copy.deepcopy(rec)
    bad["rationale"] = "connects to http://198.51.100.9/evil.sh and 10.0.0.1"
    assert any("sanitization" in e for e in AJ.validate_record(bad, [c["raw"] for c in it["commands"]]))


def test_validator_rejects_invalid_resolution_status():
    rec, _ = _valid_record()
    bad = copy.deepcopy(rec)
    bad["resolution_status"] = "MADE_UP"
    assert any("resolution_status" in e for e in AJ.validate_record(bad))


def test_unresolved_record_requires_null_labels():
    rec, _ = _valid_record()
    bad = copy.deepcopy(rec)
    bad["resolution_status"] = AJ.UNRESOLVED
    bad["labels"] = ["Discovery"]                            # unresolved must carry null labels
    assert any("null labels" in e for e in AJ.validate_record(bad))
