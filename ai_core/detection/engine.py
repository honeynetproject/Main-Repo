"""The technique detection layer ``cdp-detect-v1`` (hybrid classification plan, D-425). Standard library only.

What it is: a descriptive, explainable second opinion next to the classifier, for people. Each rule of
``catalogue_v1.json`` names an ATT&CK technique, its tactic, a severity and one of the project's labels; it is a
regular expression applied to each raw command (the first ``MAX_COMMAND_CHARS`` characters), so pipes, redirections
and device paths that the section0-v1 cleaning removes stay visible. The result holds rule IDs and 1-based command
indices, never command text.

What it is not: an input to the RL agent. Nothing in ``ai_core.adaptive`` or the decision path reads it (D-425);
the read API and the report service compute it from stored commands when asked, so it needs no table and no writer.

``fuse`` combines the latest classifier labels with the detected labels for display: ``confirmed`` (both),
``model_only`` and ``rules_only``. ``unexplained`` lists commands that matched no rule and are not plainly neutral,
so gaps are shown instead of hidden.
"""
from __future__ import annotations

import hashlib
import json
import re
from dataclasses import dataclass
from pathlib import Path
from typing import Iterable, Mapping, Optional, Sequence, Tuple

CATALOGUE_PATH = Path(__file__).with_name("catalogue_v1.json")
CATALOGUE_NAME = "cdp-detect-v1"
MAX_COMMAND_CHARS = 4096
LABELS = ("Defense Evasion", "Discovery", "Execution", "Impact", "Other", "Persistence")
SEVERITIES = ("low", "medium", "high", "critical")
_ID = re.compile(r"^DET-[A-Z]{3}-[0-9]{3}$")
# Commands that say nothing about intent on their own; they are never listed as unexplained.
NEUTRAL = frozenset({"cd", "echo", "exit", "logout", "clear", "true", "false", "pwd", "export", "set", "unset",
                     "alias", "sleep", "history", "bash", "sh", "su", "enable", "help", "test", "["})


class CatalogueError(ValueError):
    """The catalogue is malformed; the layer must not claim to run."""


@dataclass(frozen=True)
class Rule:
    rule_id: str
    technique: str
    name: str
    tactic: str
    label: str
    severity: str
    pattern: "re.Pattern"
    unless: Optional["re.Pattern"]
    description: str

    def matches(self, command: str) -> bool:
        return bool(self.pattern.search(command)) and not (self.unless and self.unless.search(command))


@dataclass(frozen=True)
class Catalogue:
    version: str
    rules: Tuple[Rule, ...]

    def info(self, rule_id: str) -> dict:
        r = next(x for x in self.rules if x.rule_id == rule_id)
        return {"rule_id": r.rule_id, "technique": r.technique, "name": r.name, "tactic": r.tactic, "label": r.label,
                "severity": r.severity, "description": r.description}


def load(path: Path = CATALOGUE_PATH) -> Catalogue:
    raw = Path(path).read_bytes()
    doc = json.loads(raw)
    if doc.get("catalogue") != CATALOGUE_NAME or not isinstance(doc.get("rules"), list) or not doc["rules"]:
        raise CatalogueError(f"not a {CATALOGUE_NAME} catalogue")
    rules, seen = [], set()
    for d in doc["rules"]:
        rid = d.get("id")
        if not (isinstance(rid, str) and _ID.match(rid)) or rid in seen:
            raise CatalogueError(f"invalid or duplicate rule id {rid!r}")
        seen.add(rid)
        if d.get("label") not in LABELS or d.get("severity") not in SEVERITIES:
            raise CatalogueError(f"{rid}: label or severity outside the allowed sets")
        if not re.fullmatch(r"T[0-9]{4}(\.[0-9]{3})?", d.get("technique") or ""):
            raise CatalogueError(f"{rid}: technique must be an ATT&CK ID")
        if not all(isinstance(d.get(k), str) and d[k] for k in ("name", "tactic", "pattern", "description")):
            raise CatalogueError(f"{rid}: name, tactic, pattern and description are required")
        try:
            pat = re.compile(d["pattern"])
            unless = re.compile(d["unless"]) if d.get("unless") else None
        except re.error as e:
            raise CatalogueError(f"{rid}: {e}") from None
        rules.append(Rule(rid, d["technique"], d["name"], d["tactic"], d["label"], d["severity"], pat, unless,
                          d["description"]))
    return Catalogue(f"{CATALOGUE_NAME}@sha256:{hashlib.sha256(raw).hexdigest()[:16]}", tuple(rules))


_DEFAULT: Optional[Catalogue] = None


def default() -> Catalogue:
    global _DEFAULT
    if _DEFAULT is None:
        _DEFAULT = load()
    return _DEFAULT


def _first_word(command: str) -> str:
    for tok in command.replace(";", " ").split():
        if "=" not in tok and tok not in ("sudo", "nohup", "time"):
            return tok.rsplit("/", 1)[-1]
    return ""


def detect(commands: Sequence[str], catalogue: Optional[Catalogue] = None) -> dict:
    """Every rule that matches at least one command, with the 1-based indices of the commands it matched, ordered by
    first match; the labels they support; and the commands no rule explains."""
    cat = catalogue or default()
    hits: dict = {}
    unexplained = []
    for i, cmd in enumerate(commands, 1):
        if not isinstance(cmd, str) or not cmd.strip():
            continue
        text = cmd[:MAX_COMMAND_CHARS]
        matched = False
        for r in cat.rules:
            if r.matches(text):
                hits.setdefault(r.rule_id, []).append(i)
                matched = True
        if not matched and _first_word(text) not in NEUTRAL:
            unexplained.append(i)
    detections = [dict(cat.info(rid), commands=idx) for rid, idx in sorted(hits.items(), key=lambda kv: (kv[1][0], kv[0]))]
    labels = sorted({d["label"] for d in detections})
    return {"version": cat.version, "commands_scanned": sum(1 for c in commands if isinstance(c, str) and c.strip()),
            "detections": detections, "labels": labels, "unexplained_commands": unexplained,
            "highest_severity": max((d["severity"] for d in detections), key=SEVERITIES.index, default=None)}


def technique_names(catalogue: Optional[Catalogue] = None) -> dict:
    """One name per ATT&CK technique ID for views that group by technique (D-428). Several rules can share an ID with
    names for their own case ("Cron (listing)", "Cron (change)"); the shared name drops that case: the common name
    without the bracketed part, else the longest part before the colon ("Unix Shell")."""
    names: dict = {}
    for r in (catalogue or default()).rules:
        names.setdefault(r.technique, []).append(r.name)
    out = {}
    for t, ns in names.items():
        if len(set(ns)) == 1:
            out[t] = ns[0]
            continue
        bare = {re.sub(r"\s*\([^)]*\)$", "", n) for n in ns}
        out[t] = bare.pop() if len(bare) == 1 else max((n.split(":")[0].strip() for n in ns), key=len)
    return out


def labels_at(result: Mapping, commands: Sequence[str], command_count: Optional[int]) -> list:
    """The labels the rules had found once ``command_count`` non-empty commands were typed (D-428).

    ``result`` is ``detect(commands)``. A classification's ``command_count`` counts non-empty commands, while the
    indices in ``result`` count every stored command, empty lines included, so the cut is the position of the
    ``command_count``-th non-empty command. Matching is per command, so this equals ``detect`` on that prefix."""
    if command_count is None:
        return list(result["labels"])
    cut, seen = 0, 0
    for i, cmd in enumerate(commands, 1):
        if seen >= command_count:
            break
        if isinstance(cmd, str) and cmd.strip():
            seen, cut = seen + 1, i
    return sorted({d["label"] for d in result["detections"] if d["commands"] and d["commands"][0] <= cut})


def fuse(model_labels: Optional[Iterable[str]], detected_labels: Iterable[str], *, method: Optional[str] = None) -> list:
    """One row per label for display: confirmed by both layers, the classifier only, or the rules only. ``Harmless``
    comes only from the model and is shown as such (it often co-occurs with attack labels, D-010)."""
    model, rules = set(model_labels or ()), set(detected_labels)
    rows = []
    for label in sorted(model | rules):
        source = "confirmed" if label in model and label in rules else "model_only" if label in model else "rules_only"
        rows.append({"label": label, "source": source, "model_method": method if label in model else None})
    return rows


def summary(result: Mapping) -> dict:
    """The compact per-session form the overview uses: technique IDs, labels and the highest severity."""
    return {"techniques": sorted({d["technique"] for d in result["detections"]}),
            "rules": [d["rule_id"] for d in result["detections"]], "labels": list(result["labels"]),
            "highest_severity": result["highest_severity"], "unexplained": len(result["unexplained_commands"])}
