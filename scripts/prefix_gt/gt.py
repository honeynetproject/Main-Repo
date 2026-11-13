"""Prefix-level ground-truth annotation set: library (sampling, supplementary list, prefixes, blinded work
items, training-split evidence for the guideline, validation, merging of two annotation passes, review
workflow).

Independence: this module never imports ai_core.classifier (model, router, rules) and never reads
Phase 10 model outputs. It uses only the dataset, the training split parameters
(scripts/phase10/config.json, read as JSON) and the Phase 7 text builder
(ai_core.sessions.fullsession), which reproduces the training preprocessing.

Sensitive content (decision D4): raw commands, decoded payloads, cumulative command text and the
blinded work items are written only under <out>/private/ (git-ignored). Committed files carry IDs,
labels, fingerprints, statistics and sanitized reasoning.
"""
from __future__ import annotations

import csv
import hashlib
import json
import re
from collections import Counter, defaultdict
from functools import lru_cache
from pathlib import Path
from typing import Dict, Iterable, List, Mapping, Optional, Sequence, Tuple

from ai_core.sessions.fullsession import build_full_session, decode_session

ROOT = Path(__file__).resolve().parents[2]
OUT = ROOT / "data/annotations/phase10_prefix_ground_truth"
PRIVATE = OUT / "private"
DATA = ROOT / "models/data"
PHASE10_CONFIG = ROOT / "scripts/phase10/config.json"

# The seven project labels in model output order (= ai_core.classifier.contract.LABELS; a test checks it).
LABELS = ("Defense Evasion", "Discovery", "Execution", "Harmless", "Impact", "Other", "Persistence")
CHECKPOINTS = (1, 2, 3, 5, 10, 15)
# Evidence strength (guidelines §4). "confirmed" = strongly supported by the dataset's existing labelling
# conventions (a Phase 9 rule, or training co-occurrence n >= 20 and share >= 80%). It is NOT independently
# verified command-level ground truth and not a human judgement; "suspicious" = weaker support.
STRENGTHS = ("confirmed", "suspicious")
STATUSES = ("LABELED", "SUSPICIOUS_ONLY", "INSUFFICIENT_EVIDENCE")
MERGED_STATUSES = STATUSES + ("DISAGREEMENT",)
CONFIDENCES = ("high", "medium", "low")
REVIEW_DECISIONS = ("accept", "correct", "ambiguous", "needs_further_review")
GUIDELINE_VERSION = "1.0"
# Approval is recorded here, in the manifest and in docs/DECISIONS.md (D-078), never inside the guideline file,
# so recording it does not change the guideline's SHA-256. It names the exact approved file hashes; validate-prep
# and assemble refuse if the files differ from them. The sampling report never quotes these hashes, so filling
# them in does not change the report either.
GUIDELINE_APPROVAL = {
    "status": "approved",
    "approved_by": "project owner (chat)",
    "date": "2026-11-09",
    "record": "docs/DECISIONS.md D-078",
    "scope": "annotation guideline v1.0 and the sampling plan/report only; annotation passes are NOT authorized by it",
    "guideline_version": "1.0",
    "guideline_sha256": "6c30a3ffcceb5c6a9a3a1ea6e0da4b4ab52ef4f4bd40f938b13dc37f1f3023cb",
    "sampling_report_sha256": "2400bbf6af5446caa2cbab9287f147d4867a570c100b2f70641670bae8e9ea38",
}
# Separate from approval: annotation (either pass), generating annotations and merging need a separate explicit
# instruction from the owner. Until this is True, assemble refuses to run.
ANNOTATION_AUTHORIZED = False
# Owner decision D-078: a cron listing alone is Persistence 'suspicious'; a prefix whose ONLY Persistence evidence is
# this mapping is SUSPICIOUS_ONLY (even with other confirmed labels) and flagged for mandatory human review.
CRON_LISTING_MAPPING = "PER-01"
MANDATORY_REVIEW_CRON = "persistence_only_from_cron_listing"
GUIDELINE_FILE = "ANNOTATION_GUIDELINES.md"
# Files an annotator may read (guidelines §2); anything else reported in files_read is a blinding breach.
ANNOTATOR_READABLE = ("ANNOTATION_GUIDELINES.md", "payloads.jsonl", "work_items.jsonl")

SAMPLING = {
    "seed": 20261109,
    "per_split": 60,
    "max_commands": 200,
    "campaign_cap": 2,
    "quotas": {"impact": "all eligible", "other": 8, "harmless_only": 6, "harmless_with_attack": 6,
               "min_short_1_4": 8, "min_long_26_200": 8, "min_unseen_campaign": 10},
    "exclusions": ["ambiguous command boundaries (a ';' inside a ' ; '-separated command)",
                   "more than 200 commands (full session cannot be annotated reliably)",
                   "empty training text", "duplicate full text"],
    # Kept apart for traceability only: never annotated in the primary pass, never in primary metrics.
    "supplementary": {"rule": "val/TEST sessions carrying Impact that the ambiguous-boundary rule excluded",
                      "labels": ["Impact"], "exclusion_reason": "ambiguous_boundaries",
                      "primary_metrics": False, "work_items": False},
}


# ---- dataset, split, commands ---------------------------------------------------------------------
def sha256_file(p: Path) -> str:
    h = hashlib.sha256()
    with open(p, "rb") as f:
        for b in iter(lambda: f.read(1 << 20), b""):
            h.update(b)
    return h.hexdigest()


def load_dataset():
    import pyarrow.parquet as pq
    t = pq.read_table(DATA / "raw/ssh_attacks.parquet", columns=["session_id", "full_session", "Set_Fingerprint"]).to_pydict()
    return {"session_id": [str(s) for s in t["session_id"]], "raw": t["full_session"],
            "labels": [tuple(sorted(x)) for x in t["Set_Fingerprint"]]}


def reconstruct_split(n_rows: int) -> Dict[str, list]:
    """The training notebook's split, parameters read from the Phase 10 config (same split)."""
    import numpy as np
    from sklearn.model_selection import train_test_split
    s = json.loads(PHASE10_CONFIG.read_text(encoding="utf-8"))["split"]
    idx = np.arange(n_rows)
    rest, test = train_test_split(idx, test_size=s["test_size"], random_state=s["random_state"])
    train, val = train_test_split(rest, test_size=s["val_size_of_remaining"], random_state=s["random_state"])
    return {"train": train.tolist(), "val": val.tolist(), "test": test.tolist()}


def split_commands(raw_session: str) -> List[str]:
    if not isinstance(raw_session, str) or not raw_session.endswith(" ;"):
        raise ValueError("raw session does not end with ' ;'")
    return raw_session[:-2].split(" ; ")


def counted_positions(commands: Sequence[str]) -> List[int]:
    return [i for i, c in enumerate(commands) if c.strip()]


def prefix_segments(commands: Sequence[str], k: int) -> Optional[List[str]]:
    pos = counted_positions(commands)
    if k <= 0 or len(pos) < k:
        return None
    return list(commands[: pos[k - 1] + 1])


def fingerprint(text: str) -> str:
    return "sha256:" + hashlib.sha256(text.encode("utf-8")).hexdigest()[:16]


def campaign_key(commands: Sequence[str]) -> str:
    seq = [(c.split() or [""])[0] for c in commands if c.strip()]
    return hashlib.sha256("\x1f".join(seq).encode("utf-8")).hexdigest()[:16]


def length_bucket(n: int) -> str:
    return "short_1_4" if n <= 4 else "medium_5_25" if n <= 25 else "long_26_200" if n <= 200 else "very_long"


def decoded_view(command: str) -> Optional[str]:
    """What the training preprocessing decodes from this command (Base64 'echo ... | base64 --decode'
    payloads), or None when nothing is decoded. Decode failures are reported, not hidden."""
    try:
        d = decode_session(command)
    except IndexError:
        return "<decode failed: 'echo' is the last word of the command; training would raise here>"
    return None if d.strip() == command.strip() else d


# ---- sampling ----------------------------------------------------------------------------------------
def eligible(ds, row: int) -> Tuple[bool, str]:
    cmds = split_commands(ds["raw"][row])
    n = len(counted_positions(cmds))
    if any(";" in c for c in cmds):
        return False, "ambiguous_boundaries"
    if n == 0 or n > SAMPLING["max_commands"]:
        return False, "too_long" if n else "no_commands"
    if not build_full_session(cmds):
        return False, "empty_text"
    return True, ""


def exclusion_reasons(ds, row: int) -> List[str]:
    """Every exclusion rule a session meets (eligible() stops at the first; this is for reporting)."""
    cmds = split_commands(ds["raw"][row])
    n = len(counted_positions(cmds))
    out = []
    if any(";" in c for c in cmds):
        out.append("ambiguous_boundaries")
    if n == 0:
        out.append("no_commands")
    elif n > SAMPLING["max_commands"]:
        out.append("too_long")
    return out


def supplementary_records(ds, split: Mapping[str, Sequence[int]], primary_ids: Iterable[str]) -> List[dict]:
    """Sessions held apart from the primary sample (SAMPLING['supplementary']). They get no work item,
    no prefix records and never enter primary metrics; the list exists so the exclusion is traceable."""
    rule = SAMPLING["supplementary"]
    primary = set(primary_ids)
    out = []
    for name in ("val", "test"):
        for r in sorted(split[name]):
            if not set(rule["labels"]) & set(ds["labels"][r]):
                continue
            reasons = exclusion_reasons(ds, r)
            if rule["exclusion_reason"] not in reasons:
                continue
            cmds = split_commands(ds["raw"][r])
            out.append({"session_id": ds["session_id"][r], "split": name, "n_segments": len(cmds),
                        "segments_with_inner_semicolon": sum(";" in c for c in cmds),
                        "exclusion_reasons": "|".join(reasons), "original_session_labels": "|".join(ds["labels"][r]),
                        "in_primary_sample": ds["session_id"][r] in primary, "primary_metrics": False,
                        "work_item": False})
    out.sort(key=lambda s: (s["split"], int(s["session_id"]) if s["session_id"].isdigit() else s["session_id"]))
    return out


def select_sessions(ds, split_rows: Sequence[int], train_campaigns: set, seed: int, per_split: int,
                    taken_texts: Optional[set] = None, quotas: Optional[Mapping] = None) -> Dict[int, List[str]]:
    """Deterministic quota sampling for one split. Returns row -> selection reasons. `taken_texts`
    (shared across splits) prevents the same full text being selected twice anywhere in the set.
    `quotas` defaults to the D-076 quotas (SAMPLING['quotas']); the sealed TEST sample passes D-087's."""
    import numpy as np
    q = SAMPLING["quotas"] if quotas is None else quotas
    rng = np.random.default_rng(seed)
    order = [int(r) for r in rng.permutation(np.array(sorted(split_rows)))]
    info = {}
    for r in order:
        ok, _ = eligible(ds, r)
        if ok:
            cmds = split_commands(ds["raw"][r])
            info[r] = {"labels": set(ds["labels"][r]), "n": len(counted_positions(cmds)),
                       "camp": campaign_key(cmds), "text": build_full_session(cmds)}
    pool = [r for r in order if r in info]
    chosen: Dict[int, List[str]] = {}
    camp_count = Counter()
    texts = taken_texts if taken_texts is not None else set()

    def can_take(r):
        return r not in chosen and camp_count[info[r]["camp"]] < SAMPLING["campaign_cap"] and info[r]["text"] not in texts

    def take(r, reason):
        chosen[r] = [reason]
        camp_count[info[r]["camp"]] += 1
        texts.add(info[r]["text"])

    def fill(pred, reason, limit):
        for r in pool:
            if len(chosen) >= per_split or limit is not None and sum(1 for x in chosen if pred(x)) >= limit:
                return
            if pred(r) and can_take(r):
                take(r, reason)

    fill(lambda r: "Impact" in info[r]["labels"], "rare_label:Impact", None)
    fill(lambda r: "Other" in info[r]["labels"], "rare_label:Other", q["other"])
    fill(lambda r: info[r]["labels"] == {"Harmless"}, "harmless_only", q["harmless_only"])
    fill(lambda r: "Harmless" in info[r]["labels"] and len(info[r]["labels"]) > 1, "harmless_with_attack",
         q["harmless_with_attack"])
    fill(lambda r: info[r]["n"] <= 4, "short_session", q["min_short_1_4"])
    fill(lambda r: info[r]["n"] >= 26, "long_session", q["min_long_26_200"])
    fill(lambda r: info[r]["camp"] not in train_campaigns, "unseen_campaign", q["min_unseen_campaign"])
    combos = Counter(tuple(sorted(info[r]["labels"])) for r in pool)
    ranked = [c for c, _ in combos.most_common()]
    while len(chosen) < per_split:                       # round-robin over label combinations
        progressed = False
        for combo in ranked:
            if len(chosen) >= per_split:
                break
            for r in pool:
                if tuple(sorted(info[r]["labels"])) == combo and can_take(r):
                    take(r, f"label_combination:{'+'.join(combo)}")
                    progressed = True
                    break
        if not progressed:
            break
    # every reason that applies, for the report (the first one is why it was taken)
    for r in chosen:
        extra = []
        if "Impact" in info[r]["labels"]: extra.append("rare_label:Impact")
        if "Other" in info[r]["labels"]: extra.append("rare_label:Other")
        if "Harmless" in info[r]["labels"]: extra.append("has_Harmless")
        extra.append(f"length:{length_bucket(info[r]['n'])}")
        if info[r]["camp"] not in train_campaigns: extra.append("unseen_campaign")
        chosen[r] = chosen[r] + [e for e in extra if e != chosen[r][0]]
    return chosen


def assign_keys(rows: Sequence[int], seed: int, prefix: str = "K") -> Dict[int, str]:
    """Opaque annotation keys (K001..., or S001... for the sealed TEST sample) in a seeded shuffled order: they
    reveal neither split nor id."""
    import numpy as np
    rng = np.random.default_rng(seed + 1)
    shuffled = [int(r) for r in rng.permutation(np.array(sorted(rows)))]
    return {r: f"{prefix}{i + 1:03d}" for i, r in enumerate(shuffled)}


# ---- prefixes and blinded work items ------------------------------------------------------------------
def build_session_records(ds, row: int) -> dict:
    cmds = split_commands(ds["raw"][row])
    pos = counted_positions(cmds)
    n = len(pos)
    commands = [{"i": pos.index(j) + 1 if j in pos else None, "segment": j, "raw": c, "decoded": decoded_view(c) if c.strip() else None}
                for j, c in enumerate(cmds)]
    full_text = build_full_session(cmds)
    prefixes = []
    for k in CHECKPOINTS:
        seg = prefix_segments(cmds, k)
        if seg is None:
            continue
        t = build_full_session(seg)
        prefixes.append({"prefix_length": str(k), "k": k, "command_end_segment": len(seg) - 1,
                         "cumulative_command_text": t, "text_fingerprint": fingerprint(t), "text_chars": len(t),
                         "is_full_session": k == n})
    prefixes.append({"prefix_length": "full", "k": n, "command_end_segment": len(cmds) - 1,
                     "cumulative_command_text": full_text, "text_fingerprint": fingerprint(full_text),
                     "text_chars": len(full_text), "is_full_session": True,
                     "same_as_checkpoint": str(n) if n in CHECKPOINTS else None})
    return {"n_commands": n, "commands": commands, "prefixes": prefixes, "campaign_key": campaign_key(cmds)}


BLOB_MIN_CHARS = 200
BLOB_PREVIEW_CHARS = 400
_BLOB = re.compile(r"\S{%d,}" % BLOB_MIN_CHARS)
_BLOB_REF = re.compile(r"<<BLOB (B\d{3}): [\d,]+ chars>>")


class PayloadTable:
    """Deduplicates long encoded tokens (blobs) and decoded payloads across all work items, so each is
    shown to annotators once. Decoded payloads are shown in full; blobs as a preview (full text kept
    privately for validation)."""

    def __init__(self):
        self.blobs: Dict[str, str] = {}        # full token -> B###
        self.payloads: Dict[str, str] = {}     # decoded text -> P###

    def blob_id(self, tok: str) -> str:
        if tok not in self.blobs:
            self.blobs[tok] = f"B{len(self.blobs) + 1:03d}"
        return self.blobs[tok]

    def payload_id(self, text: str) -> str:
        if text not in self.payloads:
            self.payloads[text] = f"P{len(self.payloads) + 1:03d}"
        return self.payloads[text]

    def display_raw(self, cmd: str) -> str:
        return _BLOB.sub(lambda m: f"<<BLOB {self.blob_id(m.group(0))}: {len(m.group(0)):,} chars>>", cmd)

    def annotator_rows(self) -> List[dict]:
        rows = [{"id": pid, "kind": "decoded_payload", "chars": len(t), "text": t,
                 "note": "what the training preprocessing decodes from the command (Base64)"}
                for t, pid in sorted(self.payloads.items(), key=lambda kv: kv[1])]
        rows += [{"id": bid, "kind": "encoded_blob", "chars": len(t), "preview": t[:BLOB_PREVIEW_CHARS],
                  "note": f"long token; first {BLOB_PREVIEW_CHARS} characters shown. If the command also has a "
                          "decoded_payload, read that instead."}
                 for t, bid in sorted(self.blobs.items(), key=lambda kv: kv[1])]
        return rows

    def private_rows(self) -> List[dict]:
        return [{"id": bid, "text": t} for t, bid in sorted(self.blobs.items(), key=lambda kv: kv[1])]


def expand_display(display: str, blob_text: Mapping[str, str]) -> str:
    """Inverse of PayloadTable.display_raw (used by validation)."""
    return _BLOB_REF.sub(lambda m: blob_text[m.group(1)], display)


def work_item(key: str, rec: dict, table: PayloadTable) -> dict:
    """What an annotator sees: an opaque key, the counted commands in order and the checkpoints to judge.
    Long tokens are replaced by <<BLOB B###>> references and decoded payloads by P### references into the
    shared payload table. No dataset id, row, split, labels, scores or rule results."""
    cps = sorted({p["k"] for p in rec["prefixes"]})
    cmds = []
    for c in rec["commands"]:
        if c["i"] is None:
            continue
        d = {"i": c["i"], "raw": table.display_raw(c["raw"])}
        if c["decoded"]:
            d["decoded_payload"] = table.payload_id(c["decoded"])
        cmds.append(d)
    return {"item_key": key, "n_commands": rec["n_commands"], "checkpoints": cps, "commands": cmds}


WORK_ITEM_KEYS = {"item_key", "n_commands", "checkpoints", "commands"}
WORK_COMMAND_KEYS = {"i", "raw", "decoded_payload"}


# ---- training-split evidence for the guideline's contested mappings (counts only, no text) ---------------
# Behaviour detectors are deliberately simple and documented in the guidelines (§6 notes, §13). They are
# applied to the raw command and to each statement of the Base64 payload the training preprocessing decodes
# from it, because that decoded text is what the training data contains.
def _word(w: str) -> str:
    return r"(?<![\w/.-])" + w + r"(?![\w-])"


_SPLIT_STATEMENTS = re.compile(r"[\n;]")
_SPLIT_PARTS = re.compile(r"&&|\|\||\|")
_ENV_PREFIX = re.compile(r"^(?:\s*(?:[A-Za-z_][A-Za-z0-9_]*=\S*|sudo|busybox|command|exec|nohup)\s+)+")
SSH_REF = re.compile(r"\.ssh\b|authorized_keys")
_SSH_WRITE = re.compile(r"(?:>>?|\btee\b(?:\s+-a)?)\s*[^|&;<>]*?(?:\.ssh\b|authorized_keys)")
_DOWNLOAD_OUT = re.compile(r"(?:\s-O\s*|\s-o\s*|--output(?:-document)?[=\s])\S*(?:\.ssh\b|authorized_keys)")
SSH_FORMS = ("key_write", "delete", "prepare", "inspect", "remote_path", "other")    # strongest first
_SSH_DELETE_VERBS = {"rm", "shred", "unlink"}
_SSH_PREPARE_VERBS = {"mkdir", "chmod", "chown", "chattr", "touch", "ln"}
_SSH_INSPECT_VERBS = {"ls", "cat", "head", "tail", "grep", "egrep", "fgrep", "find", "stat", "wc", "file", "less",
                      "more", "du", "cd"}
DOWNLOAD_TOOLS = ("curl", "wget", "tftp", "ftpget")
_DOWNLOAD_VERBS = set(DOWNLOAD_TOOLS)
_TOOL_RX = {t: re.compile(_word(t)) for t in DOWNLOAD_TOOLS}
_PIPE_TO_SHELL = re.compile(r"\|\s*(?:sudo\s+)?(?:sh|bash|ash|dash|zsh|busybox\s+sh)\b")
EXECUTION_INDICATOR = re.compile(
    _word("chmod") + "|" + _word("nohup") + r"|(?:^|[\s(])\./\S|\|\s*(?:sudo\s+)?(?:sh|bash)\b|"
    + _word(r"(?:sh|bash)") + r"\s+-c\b|" + _word("perl") + "|" + _word(r"python[0-9.]*") + "|"
    + _word(r"(?:sh|bash)") + r"\s+\S+\.sh\b")
PERSISTENCE_INDICATORS = {
    "crontab": re.compile(_word("crontab")),
    "passwd": re.compile(_word("passwd")),
    "chpasswd": re.compile(_word("chpasswd")),
    "account": re.compile(_word(r"(?:useradd|adduser|usermod)")),
    "rc_local": re.compile(r"/etc/rc\.local"),
    "init_d": re.compile(r"/etc/init\.d"),
    "systemd": re.compile(r"systemctl\s+enable"),
    "shell_profile": re.compile(r"\.bashrc\b|\.profile\b"),
    "ssh": SSH_REF,
}
_CRONTAB_LIST = re.compile(_word("crontab") + r"\s+-l\b")
SCP_SINK = re.compile(_word("scp") + r"\s+(?:-[A-Za-z]+\s+)*-[A-Za-z]*t[A-Za-z]*\b")


def statements(command: str) -> List[str]:
    """The raw command plus every line/';'-statement of the Base64 payload the training preprocessing decodes
    from it (decoded_view), i.e. the behaviour the training text contains."""
    out = [command]
    d = decoded_view(command)
    if d and not d.startswith("<decode failed"):
        out += [s for s in _SPLIT_STATEMENTS.split(d) if s.strip()]
    return out


def _verb(part: str) -> str:
    p = _ENV_PREFIX.sub("", part.strip())
    return (p.split() or [""])[0].rsplit("/", 1)[-1]


def ssh_form(statement: str) -> Optional[str]:
    """How a statement touches the SSH key store, strongest form first (SSH_FORMS), or None if it does not
    mention `.ssh` / `authorized_keys`:
      key_write   - writes a key or entry: redirect/tee into .ssh or authorized_keys, ssh-keygen, cp/mv/install
                    into .ssh, or a download whose output file is under .ssh
      delete      - rm/shred/unlink of .ssh or authorized_keys
      prepare     - mkdir/chmod/chown/chattr/touch/ln on them, no key written or deleted
      inspect     - reads, lists, searches or changes directory into them (ls, cat, grep, find, cd, ...)
      remote_path - the reference is only part of a download URL / remote path (wget, curl, tftp, ftpget)
      other       - anything else"""
    if not SSH_REF.search(statement):
        return None
    forms = set()
    for part in _SPLIT_PARTS.split(statement):
        if not SSH_REF.search(part) and not re.search(_word("ssh-keygen"), part):
            continue
        v = _verb(part)
        if _SSH_WRITE.search(part) or v == "ssh-keygen" or (v in {"cp", "mv", "install"} and SSH_REF.search(part.split()[-1])):
            forms.add("key_write")
        elif v in _DOWNLOAD_VERBS:
            forms.add("key_write" if _DOWNLOAD_OUT.search(part) else "remote_path")
        elif v in _SSH_DELETE_VERBS:
            forms.add("delete")
        elif v in _SSH_PREPARE_VERBS or (v == "sed" and re.search(r"\s-i\b", part)):
            forms.add("prepare")
        elif v in _SSH_INSPECT_VERBS:
            forms.add("inspect")
        else:
            forms.add("other")
    return next((f for f in SSH_FORMS if f in forms), "other")


def strongest_ssh_form(forms: Iterable[Optional[str]]) -> Optional[str]:
    fs = set(forms)
    return next((f for f in SSH_FORMS if f in fs), None)


def crontab_use(statements_: Sequence[str]) -> Optional[str]:
    """'listing_only' when every crontab invocation is `crontab -l` (output read, never fed back into crontab),
    'edits_or_other' for any other crontab use, None when crontab does not appear."""
    hits = [s for s in statements_ if PERSISTENCE_INDICATORS["crontab"].search(s)]
    if not hits:
        return None
    for s in hits:
        for part in _SPLIT_PARTS.split(s):
            if PERSISTENCE_INDICATORS["crontab"].search(part) and not _CRONTAB_LIST.search(part):
                return "edits_or_other"
    return "listing_only"


def download_use(statements_: Sequence[str], tool: str) -> Optional[dict]:
    """For one download tool: is it used, is its output piped into a shell, and does the session show any
    other execution behaviour (EXECUTION_INDICATOR in a statement part that does not invoke the tool)."""
    rx = _TOOL_RX[tool]
    hits = [s for s in statements_ if rx.search(s)]
    if not hits:
        return None
    piped = any(_PIPE_TO_SHELL.search(s) for s in hits)
    other = any(EXECUTION_INDICATOR.search(part) for s in statements_ for part in re.split(r"&&|\|\||;", s)
                if not rx.search(part))
    return {"piped_to_shell": piped, "other_execution": other}


def _share(n: int, k: int) -> dict:
    return {"sessions": n, "with_label": k, "share": round(k / n, 4) if n else None}


def guideline_evidence(ds, rows: Sequence[int]) -> dict:
    """Session-level co-occurrence counts behind guideline rows PER-01/02/03, EXE-07 and HAR-01 and the
    corresponding §7 entries. `rows` must be the TRAINING split only (never the annotated sample)."""
    ssh = defaultdict(lambda: [0, 0, 0, 0])          # form -> [n, persistence, n_isolated, persistence_isolated]
    cron = defaultdict(lambda: [0, 0, 0, 0])
    dl = {t: defaultdict(lambda: [0, 0]) for t in DOWNLOAD_TOOLS}
    scp = defaultdict(lambda: [0, 0])
    scp_first = 0
    for r in rows:
        cmds = [c for c in split_commands(ds["raw"][r]) if c.strip()]
        st = [s for c in cmds for s in statements(c)]
        labels = set(ds["labels"][r])
        per, exe, har = "Persistence" in labels, "Execution" in labels, "Harmless" in labels
        form = strongest_ssh_form(ssh_form(s) for s in st)
        if form:
            iso = not any(rx.search(s) for k, rx in PERSISTENCE_INDICATORS.items() if k != "ssh" for s in st)
            c = ssh[form]; c[0] += 1; c[1] += per; c[2] += iso; c[3] += per and iso
        cu = crontab_use(st)
        if cu:
            iso = not any(rx.search(s) for k, rx in PERSISTENCE_INDICATORS.items() if k != "crontab" for s in st)
            c = cron[cu]; c[0] += 1; c[1] += per; c[2] += iso; c[3] += per and iso
        for t in DOWNLOAD_TOOLS:
            u = download_use(st, t)
            if u:
                for key, cond in (("all", True), ("piped_to_shell", u["piped_to_shell"]),
                                  ("not_piped", not u["piped_to_shell"]),
                                  ("not_piped_no_other_execution", not u["piped_to_shell"] and not u["other_execution"])):
                    if cond:
                        dl[t][key][0] += 1; dl[t][key][1] += exe
        sinks = [i for i, c in enumerate(cmds) if SCP_SINK.search(c)]
        if sinks:
            key = "single_command" if len(cmds) == 1 else "multi_command"
            scp[key][0] += 1; scp[key][1] += har
            scp["all"][0] += 1; scp["all"][1] += har
            if key == "multi_command" and sinks[0] == 0:
                scp_first += 1

    def iso_block(c):
        return {**_share(c[0], c[1]), "without_other_persistence_indicator": _share(c[2], c[3])}

    out = {
        "basis": "training split only; one count per session; behaviour seen in a raw command or in a statement "
                 "of the Base64 payload the training preprocessing decodes; share = sessions carrying the label "
                 "/ sessions showing the behaviour (session-level co-occurrence, not command-level truth)",
        "training_sessions": len(rows),
        "ssh_key_store_by_strongest_form": {f: iso_block(ssh[f]) for f in SSH_FORMS},
        "crontab": {k: iso_block(cron[k]) for k in ("listing_only", "edits_or_other")},
        "downloads_execution": {t: {k: _share(*dl[t][k]) for k in ("all", "piped_to_shell", "not_piped",
                                                                   "not_piped_no_other_execution")}
                                for t in DOWNLOAD_TOOLS},
        "scp_sink_harmless": {**{k: _share(*scp[k]) for k in ("single_command", "multi_command", "all")},
                              "multi_command_with_scp_as_command_1": scp_first},
    }
    out["cited"] = cited_figures(out)
    return out


def _frac(b: dict) -> str:
    return f"{b['with_label']:,}/{b['sessions']:,}"


def cited_figures(ev: dict) -> Dict[str, str]:
    """The exact strings the guideline quotes (validate-prep checks that each one appears in it)."""
    s, c, d, h = ev["ssh_key_store_by_strongest_form"], ev["crontab"], ev["downloads_execution"], ev["scp_sink_harmless"]
    mod = ("key_write", "delete", "prepare")
    return {
        "PER-02 key write": _frac(s["key_write"]),
        "PER-02 delete": _frac(s["delete"]),
        "PER-03 prepare": _frac(s["prepare"]),
        "SSH inspect only": _frac(s["inspect"]),
        "SSH remote path only": _frac(s["remote_path"]),
        "SSH modifications without another persistence indicator":
            f"{sum(s[f]['without_other_persistence_indicator']['sessions'] for f in mod):,} of "
            f"{sum(s[f]['sessions'] for f in mod):,}",
        "PER-01 listing only": _frac(c["listing_only"]),
        "PER-01 listing only, no other persistence indicator": _frac(c["listing_only"]["without_other_persistence_indicator"]),
        "PER-01 edits": _frac(c["edits_or_other"]),
        "EXE-07 curl all": _frac(d["curl"]["all"]),
        "EXE-07 curl isolated": _frac(d["curl"]["not_piped_no_other_execution"]),
        "ftpget all": _frac(d["ftpget"]["all"]),
        "ftpget isolated": f"{d['ftpget']['not_piped_no_other_execution']['sessions']:,} sessions without other execution behaviour",
        "wget all": _frac(d["wget"]["all"]),
        "wget isolated": _frac(d["wget"]["not_piped_no_other_execution"]),
        "tftp all": _frac(d["tftp"]["all"]),
        "tftp isolated": _frac(d["tftp"]["not_piped_no_other_execution"]),
        "HAR-01 single": _frac(h["single_command"]),
        "HAR-01 multi": _frac(h["multi_command"]),
        "HAR-01 all": _frac(h["all"]),
        "HAR-01 multi with scp first": f"{h['multi_command_with_scp_as_command_1']:,}",
    }


# ---- the guideline's mapping table, as the validator reads it ---------------------------------------------
_MAPPING_ID = re.compile(r"^[A-Z]{3}-\d{2}$")
_LABEL_STRENGTH = re.compile(r"(" + "|".join(LABELS) + r") — (confirmed|suspicious)")


def parse_mapping_table(guideline_text: str) -> Dict[str, Dict[str, str]]:
    """§6 rows -> {mapping_id: {label: strength}}. Only the 'Label(s) and strength' column is read; a
    parenthesised '(plus XXX-nn)' cross-reference adds nothing (the other row is cited separately)."""
    table: Dict[str, Dict[str, str]] = {}
    for line in guideline_text.splitlines():
        if not line.lstrip().startswith("|"):
            continue
        cells = [c.strip() for c in re.split(r"(?<!\\)\|", line.strip())[1:-1]]     # '\|' inside a cell is not a separator
        if len(cells) < 3 or not _MAPPING_ID.match(cells[0]):
            continue
        if cells[0] in table:
            raise ValueError(f"mapping id {cells[0]} appears twice")
        col = re.sub(r"\(plus [^)]*\)", "", cells[2])
        pairs = _LABEL_STRENGTH.findall(col)
        if not pairs:
            raise ValueError(f"mapping {cells[0]}: no 'Label — strength' in {cells[2]!r}")
        table[cells[0]] = dict(pairs)
    return table


def load_mapping_table(path: Optional[Path] = None) -> Dict[str, Dict[str, str]]:
    return parse_mapping_table((path or OUT / GUIDELINE_FILE).read_text(encoding="utf-8"))


def approval_problems(out: Optional[Path] = None) -> List[str]:
    """Why the recorded approval does not cover the current files (empty list = it does)."""
    out = out or OUT
    a = GUIDELINE_APPROVAL
    p = []
    if a.get("status") != "approved":
        p.append(f"guideline approval status is {a.get('status')!r}")
    if a.get("guideline_version") != GUIDELINE_VERSION:
        p.append("approval names a different guideline version")
    g, r = out / GUIDELINE_FILE, out / "SAMPLING_REPORT.md"
    if not g.exists() or a.get("guideline_sha256") != sha256_file(g):
        p.append("approval was recorded against a different guideline SHA-256")
    if not r.exists() or a.get("sampling_report_sha256") != sha256_file(r):
        p.append("approval was recorded against a different sampling-report SHA-256")
    return p


# ---- sanitization (committed text must not carry raw attacker content) --------------------------------
_URL = re.compile(r"(?i)\b(?:https?|ftp|tftp)://\S+")
_IPV4 = re.compile(r"\b(?:\d{1,3}\.){3}\d{1,3}\b")
_LONGTOKEN = re.compile(r"[A-Za-z0-9+/=_\-]{32,}")
_LONGHEX = re.compile(r"\b[0-9a-fA-F]{32,}\b")


def _looks_encoded(tok: str) -> bool:
    """Base64-like (upper + lower + digit mix) or long hex. Paths and '+'-joined label lists are not."""
    return bool(re.search(r"[A-Z]", tok) and re.search(r"[a-z]", tok) and re.search(r"\d", tok)) or bool(_LONGHEX.fullmatch(tok))


_HEXDIGEST = re.compile(r"\b[0-9a-f]{64}\b")
_TOKEN_SPLIT = re.compile(r"[\s\"'`|&;<>()=:,]+")
VERBATIM_CHARS = 24


@lru_cache(maxsize=512)
def _command_grams(commands: Tuple[str, ...]) -> frozenset:
    """Every 24-character window of the session's commands (exact verbatim-copy detection at any offset)."""
    return frozenset(c[i:i + VERBATIM_CHARS] for c in commands for i in range(len(c) - VERBATIM_CHARS + 1))


def secret_like_tokens(raw_commands: Iterable[str]) -> set:
    """Tokens of the session's commands that could be credentials or unique identifiers: 8+ characters with
    both letters and digits, not a path and not an option. Short enough to slip past the 24-character
    verbatim check, so they are matched one by one."""
    out = set()
    for c in raw_commands:
        for t in _TOKEN_SPLIT.split(c or ""):
            t = t.strip(".")
            if len(t) >= 8 and "/" not in t and not t.startswith("-") and re.search(r"[A-Za-z]", t) and re.search(r"\d", t):
                out.add(t)
    return out


def sanitization_problems(text: str, raw_commands: Iterable[str] = ()) -> List[str]:
    """Reasons a committed text field is unsafe: URLs, IPv4 addresses, long encoded-looking tokens, a
    verbatim copy (>= 24 characters) of a raw command or decoded payload of the session, or a copy of one of
    its secret-like tokens (secret_like_tokens). SHA-256 hex digests are allowed.
    Residual risk: a short credential made only of letters or only of digits is not detected mechanically;
    the human review of committed text (guidelines §10) covers it."""
    p = []
    if not text:
        return p
    if _URL.search(text):
        p.append("url")
    if _IPV4.search(text):
        p.append("ipv4")
    if any(_looks_encoded(t) for t in _LONGTOKEN.findall(_HEXDIGEST.sub("", text))):
        p.append("long_encoded_token")
    raw_commands = tuple(c for c in raw_commands if c)
    if len(text) >= VERBATIM_CHARS and raw_commands:
        grams = _command_grams(raw_commands)
        if any(text[i:i + VERBATIM_CHARS] in grams for i in range(len(text) - VERBATIM_CHARS + 1)):
            p.append("verbatim_command_text")
    words = set(_TOKEN_SPLIT.split(text)) | {w.strip(".") for w in _TOKEN_SPLIT.split(text)}
    if secret_like_tokens(raw_commands) & words:
        p.append("secret_like_token")
    return p


# ---- annotation outputs: validation ---------------------------------------------------------------------
def _labels_of(entries) -> Dict[str, str]:
    return {e["label"]: e["strength"] for e in entries}


def expected_status(label_strengths: Mapping[str, str], persistence_only_from_cron_listing: bool = False) -> str:
    """§8. The cron-listing rule (D-078) makes the prefix SUSPICIOUS_ONLY even when other labels are confirmed."""
    if not label_strengths:
        return "INSUFFICIENT_EVIDENCE"
    if persistence_only_from_cron_listing and "Persistence" in label_strengths:
        return "SUSPICIOUS_ONLY"
    return "LABELED" if "confirmed" in label_strengths.values() else "SUSPICIOUS_ONLY"


def _stronger(a: Optional[str], b: Optional[str]) -> str:
    return "confirmed" if "confirmed" in (a, b) else "suspicious"


def validate_pass_output(ann: Mapping, item: Mapping, mapping: Optional[Mapping[str, Mapping[str, str]]] = None,
                         raw_texts: Iterable[str] = ()) -> List[str]:
    """Structural, evidence and sanitization checks of one annotator's output for one work item.
    `mapping` is the guideline's §6 table (parse_mapping_table); when given, every cited mapping row must exist
    and carry the cited label with exactly its listed strength ('UNLISTED' allows only 'suspicious').
    `raw_texts` are the session's raw commands and decoded payload texts: rationale and reasoning are
    committed, so they must not copy them (§10)."""
    errs = []
    key = item["item_key"]
    if ann.get("item_key") != key:
        return [f"{key}: item_key mismatch"]
    if ann.get("guideline_version") != GUIDELINE_VERSION:
        errs.append(f"{key}: guideline_version {ann.get('guideline_version')!r} is not the current {GUIDELINE_VERSION!r}")
    if ann.get("annotator_pass") not in ("A", "B"):
        errs.append(f"{key}: annotator_pass must be 'A' or 'B'")
    read = ann.get("files_read")
    if not isinstance(read, list) or not read:
        errs.append(f"{key}: files_read must list every file read")
    else:
        bad = [f for f in read if Path(str(f)).name not in ANNOTATOR_READABLE]
        if bad:
            errs.append(f"{key}: blinding breach - read files outside {ANNOTATOR_READABLE}: {bad}")
    raw_texts = [t for t in raw_texts if t]

    def check_text(where, text):
        if not isinstance(text, str) or not text.strip():
            errs.append(f"{key} {where}: empty rationale/reasoning")
            return
        pr = sanitization_problems(text, raw_texts)
        if pr:
            errs.append(f"{key} {where}: committed text carries raw attacker content {pr}")

    def check_mapping(where, e):
        if mapping is None:
            return
        mid = e.get("mapping_id")
        if mid == "UNLISTED":
            if e["strength"] != "suspicious":
                errs.append(f"{key} {where}: an UNLISTED behaviour can only be 'suspicious' (§4 rule 5)")
        elif mid not in mapping:
            errs.append(f"{key} {where}: unknown mapping_id {mid!r}")
        elif e["label"] not in mapping[mid]:
            errs.append(f"{key} {where}: mapping {mid} does not support {e['label']} (it lists {sorted(mapping[mid])})")
        elif mapping[mid][e["label"]] != e["strength"]:
            errs.append(f"{key} {where}: {mid} gives {e['label']} strength {mapping[mid][e['label']]!r}, not {e['strength']!r}")

    n = item["n_commands"]
    valid_i = {c["i"] for c in item["commands"]}
    cmd_labels: Dict[int, Dict[str, str]] = defaultdict(dict)
    for ce in ann.get("command_evidence", []):
        i = ce.get("i")
        if i not in valid_i:
            errs.append(f"{key}: command evidence for non-existent command {i}")
            continue
        for e in ce.get("labels", []):
            if e.get("label") not in LABELS:
                errs.append(f"{key}: label outside the seven-label schema: {e.get('label')!r}")
            elif e.get("strength") not in STRENGTHS:
                errs.append(f"{key}: bad strength {e.get('strength')!r}")
            else:
                cmd_labels[i][e["label"]] = _stronger(cmd_labels[i].get(e["label"]), e["strength"])
                if e["label"] == "Persistence" and e.get("mapping_id") == CRON_LISTING_MAPPING and e["strength"] != "suspicious":
                    errs.append(f"{key} command {i}: {CRON_LISTING_MAPPING} (cron listing) is always 'suspicious' (D-078)")
                check_mapping(f"command {i} {e['label']}", e)
                check_text(f"command {i} rationale", e.get("rationale"))
    seen = set()
    for p in ann.get("prefixes", []):
        k = p.get("k")
        if k in seen:
            errs.append(f"{key}: repeated annotation record for k={k}")
        seen.add(k)
        if k not in item["checkpoints"]:
            errs.append(f"{key}: annotation for a checkpoint that does not exist: k={k}")
            continue
        ls = {}
        for e in p.get("labels", []):
            if e.get("label") not in LABELS:
                errs.append(f"{key} k={k}: label outside schema {e.get('label')!r}")
                continue
            if e.get("strength") not in STRENGTHS:
                errs.append(f"{key} k={k}: bad strength")
                continue
            ev = e.get("evidence_commands") or []
            if not ev:
                errs.append(f"{key} k={k}: {e['label']} has no evidence commands")
            for i in ev:
                if not isinstance(i, int) or i < 1 or i > k:
                    errs.append(f"{key} k={k}: {e['label']} cites command {i} outside the prefix (1..{k})")
                elif e["label"] not in cmd_labels.get(i, {}):
                    errs.append(f"{key} k={k}: {e['label']} cites command {i}, which has no {e['label']} command evidence")
            if e["label"] in ls:
                errs.append(f"{key} k={k}: label {e['label']} listed twice")
            ls[e["label"]] = e["strength"]
        if p.get("status") not in STATUSES:
            errs.append(f"{key} k={k}: bad status {p.get('status')!r}")
        elif p["status"] != expected_status(ls, persistence_only_from_cron_listing(ann, k)):
            errs.append(f"{key} k={k}: status {p['status']} inconsistent with labels {ls}")
        if p.get("confidence") not in CONFIDENCES:
            errs.append(f"{key} k={k}: bad confidence {p.get('confidence')!r}")
        check_text(f"k={k} reasoning", p.get("reasoning"))
        for e in p.get("labels", []):
            if e.get("rationale"):
                check_text(f"k={k} {e.get('label')} rationale", e["rationale"])
        # prefix labels must be exactly what the command-level evidence within the prefix supports (no
        # lookahead), each with the strongest strength among those commands (§1)
        support: Dict[str, str] = {}
        for i, labs in cmd_labels.items():
            if i <= k:
                for lab, st in labs.items():
                    support[lab] = _stronger(support.get(lab), st)
        if set(ls) != set(support):
            errs.append(f"{key} k={k}: prefix labels {sorted(ls)} != command evidence within prefix {sorted(support)}")
        for lab in set(ls) & set(support):
            if ls[lab] != support[lab]:
                errs.append(f"{key} k={k}: {lab} strength {ls[lab]!r} but the strongest evidence in 1..{k} is {support[lab]!r}")
    missing = set(item["checkpoints"]) - seen
    if missing:
        errs.append(f"{key}: missing checkpoint annotations {sorted(missing)}")
    return errs


# ---- merging two blinded passes (mechanical; no adjudication by a non-blind party) -----------------
def persistence_mappings(ann: Mapping, k: int) -> set:
    """Mapping ids of the Persistence command evidence among commands 1..k of one pass output."""
    return {e.get("mapping_id") for ce in ann.get("command_evidence", []) if isinstance(ce.get("i"), int) and ce["i"] <= k
            for e in ce.get("labels", []) if e.get("label") == "Persistence"}


def persistence_only_from_cron_listing(ann: Optional[Mapping], k: int) -> bool:
    """True when the ONLY Persistence evidence in commands 1..k is the cron-listing mapping (D-078). Any other
    Persistence evidence (confirmed or not) makes it False, so separate evidence is never downgraded."""
    m = persistence_mappings(ann or {}, k)
    return bool(m) and m == {CRON_LISTING_MAPPING}


def merge_prefix(a: Optional[Mapping], b: Optional[Mapping], a_cron_listing_only: bool = False,
                 b_cron_listing_only: bool = False) -> dict:
    la = _labels_of(a.get("labels", [])) if a else {}
    lb = _labels_of(b.get("labels", [])) if b else {}
    agreed = {l: ("confirmed" if la[l] == lb[l] == "confirmed" else "suspicious") for l in set(la) & set(lb)}
    disagree = sorted(set(la) ^ set(lb))
    strength_disagree = sorted(l for l in set(la) & set(lb) if la[l] != lb[l])
    cron_only = a_cron_listing_only or b_cron_listing_only     # conservative: either pass's Persistence rests on PER-01
    if disagree or a is None or b is None:
        status = "DISAGREEMENT"          # a missing judgement is never read as agreement
    else:
        status = expected_status(agreed, cron_only)
    conf_rank = {"high": 2, "medium": 1, "low": 0}
    ca = (a or {}).get("confidence", "low"); cb = (b or {}).get("confidence", "low")
    conf = min(ca, cb, key=lambda c: conf_rank.get(c, 0))
    if status == "DISAGREEMENT" or strength_disagree:
        conf = "low"
    proposal = status != "DISAGREEMENT"   # a disagreement carries no proposed labels; nothing resolves it here
    return {"prefix_labels": sorted(agreed) if proposal else [], "prefix_label_strengths": agreed if proposal else {},
            "agreed_labels": sorted(agreed), "pass_a_labels": la, "pass_b_labels": lb,
            "disagreement_labels": disagree, "strength_disagreement_labels": strength_disagree,
            "annotation_status": status, "confidence": conf,
            "mandatory_review": MANDATORY_REVIEW_CRON if cron_only else "",
            "pass_a_status": (a or {}).get("status"), "pass_b_status": (b or {}).get("status")}


def label_agreement(pairs: Sequence[Tuple[Mapping[str, str], Mapping[str, str]]]) -> dict:
    """AI pass A vs AI pass B agreement per label (presence), with Cohen's kappa. NOT human agreement."""
    out = {"kind": "AI_pass_A_vs_AI_pass_B (not human agreement)", "n_prefixes": len(pairs), "per_label": {}}
    for l in LABELS:
        a = [l in x for x, _ in pairs]; b = [l in y for _, y in pairs]
        n = len(a)
        if n == 0:
            continue
        po = sum(x == y for x, y in zip(a, b)) / n
        pa, pb = sum(a) / n, sum(b) / n
        pe = pa * pb + (1 - pa) * (1 - pb)
        kappa = None if pe == 1 else (po - pe) / (1 - pe)
        out["per_label"][l] = {"observed_agreement": po, "cohen_kappa": kappa, "pass_a_positive": sum(a), "pass_b_positive": sum(b)}
    out["exact_label_set_agreement"] = (sum(set(x) == set(y) for x, y in pairs) / len(pairs)) if pairs else None
    return out


# ---- review workflow ------------------------------------------------------------------------------------
REVIEW_COLUMNS = ["annotation_id", "session_id", "split", "prefix_length", "proposed_labels", "proposed_status",
                  "agreed_labels", "pass_a_labels", "pass_b_labels", "disagreement_labels", "evidence_mappings",
                  "confidence", "mandatory_review", "review_decision", "reviewed_labels", "reviewer", "review_date",
                  "review_notes"]
_DATE = re.compile(r"^\d{4}-\d{2}-\d{2}$")


def parse_label_list(s: str) -> List[str]:
    return [x.strip() for x in (s or "").split("|") if x.strip()]


def validate_review_row(row: Mapping[str, str], raw_texts: Iterable[str] = ()) -> List[str]:
    """A filled review row. Empty decision = not yet reviewed (allowed). A DISAGREEMENT has no proposal, so it
    can be corrected (explicit labels), marked ambiguous or sent for further review, but never 'accept'ed."""
    d = (row.get("review_decision") or "").strip()
    if not d:
        return []
    aid = row.get("annotation_id")
    errs = []
    if d not in REVIEW_DECISIONS:
        errs.append(f"{aid}: decision must be one of {REVIEW_DECISIONS}")
    if not (row.get("reviewer") or "").strip():
        errs.append(f"{aid}: reviewer name is required")
    if not _DATE.match((row.get("review_date") or "").strip()):
        errs.append(f"{aid}: review_date must be YYYY-MM-DD")
    labs = parse_label_list(row.get("reviewed_labels", ""))
    bad = [l for l in labs if l not in LABELS and l != "INSUFFICIENT_EVIDENCE"]
    if bad:
        errs.append(f"{aid}: reviewed labels outside the schema: {bad}")
    if len(labs) != len(set(labs)):
        errs.append(f"{aid}: a reviewed label is repeated")
    if d == "correct" and not labs:
        errs.append(f"{aid}: 'correct' needs reviewed_labels (or INSUFFICIENT_EVIDENCE)")
    if d == "accept" and (row.get("proposed_status") or "").strip() == "DISAGREEMENT":
        errs.append(f"{aid}: a DISAGREEMENT has no proposal to accept; use 'correct' with reviewed_labels, "
                    "'ambiguous' or 'needs_further_review'")
    if d == "accept" and labs and sorted(labs) != sorted(parse_label_list(row.get("proposed_labels", ""))):
        errs.append(f"{aid}: 'accept' with different reviewed_labels; use 'correct'")
    if "INSUFFICIENT_EVIDENCE" in labs and len(labs) > 1:
        errs.append(f"{aid}: INSUFFICIENT_EVIDENCE cannot be combined with labels")
    probs = sanitization_problems(row.get("review_notes", ""), raw_texts)
    if probs:
        errs.append(f"{aid}: review notes must not contain raw attacker content ({probs})")
    return errs


def reviewed_ground_truth(row: Mapping[str, str]) -> Optional[List[str]]:
    """The human-reviewed label set, or None when the row is not usable as ground truth (unreviewed,
    ambiguous, needs_further_review, or an 'accept' of a DISAGREEMENT, which validation also rejects)."""
    d = (row.get("review_decision") or "").strip()
    if d == "accept":
        if (row.get("proposed_status") or "").strip() == "DISAGREEMENT":
            return None
        labs = parse_label_list(row.get("proposed_labels", ""))
        return [] if labs == ["INSUFFICIENT_EVIDENCE"] else labs
    if d == "correct":
        labs = parse_label_list(row.get("reviewed_labels", ""))
        return [] if labs == ["INSUFFICIENT_EVIDENCE"] else labs
    return None


# ---- CSV helpers -----------------------------------------------------------------------------------------
def write_csv(path: Path, rows: Sequence[Mapping], columns: Sequence[str]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", newline="", encoding="utf-8") as f:
        w = csv.DictWriter(f, fieldnames=list(columns), extrasaction="ignore")
        w.writeheader()
        for r in rows:
            w.writerow({k: (json.dumps(v, ensure_ascii=False, sort_keys=True) if isinstance(v, (dict, list)) else v)
                        for k, v in r.items()})


def read_csv(path: Path) -> List[dict]:
    with open(path, newline="", encoding="utf-8") as f:
        return list(csv.DictReader(f))


def write_jsonl(path: Path, rows: Iterable[Mapping]):
    path.parent.mkdir(parents=True, exist_ok=True)
    with open(path, "w", encoding="utf-8") as f:
        for r in rows:
            f.write(json.dumps(r, ensure_ascii=False, sort_keys=True) + "\n")


def read_jsonl(path: Path) -> List[dict]:
    with open(path, encoding="utf-8") as f:
        return [json.loads(l) for l in f if l.strip()]
