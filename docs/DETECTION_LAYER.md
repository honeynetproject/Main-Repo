# Technique detection layer `cdp-detect-v1` (D-425)

The hybrid classification plan (D-422 to D-425) gives people two views of each attacker session:

| Layer | Answers | Output | Feeds the RL agent |
|---|---|---|---|
| DistilBERT prefix model (D-423), rule fallback `cdp-rules-v1`/`v2` when the model is down (D-422) | "What kind of attack is this?" | Up to 7 labels with scores | Yes, from the D-072 checkpoint (15 commands) on, as before |
| **Detection layer `cdp-detect-v1`** (this document) | "Exactly what did the attacker do, and with which command?" | ATT&CK technique, tactic, severity, project label, command indices | **Never** |

## What it is

- **Catalogue:** `ai_core/detection/catalogue_v1.json`, 47 rules (D-429 added DET-DEF-011 for `/dev/shm`). Each has an ID (`DET-XXX-nnn`), an ATT&CK technique ID and name, a tactic, a severity (`low`, `medium`, `high`, `critical`), one project label (`Defense Evasion`, `Discovery`, `Execution`, `Impact`, `Other`, `Persistence`), a Python regular expression and an optional `unless` expression.
- **Input:** each raw command as stored (`commands.command_text`), its first 4,096 characters. The section0-v1 cleaning is not applied, so pipes, redirections and paths such as `/dev/tcp/` stay visible.
- **Output** (`ai_core.detection.detect`): the matching rules with the 1-based indices of the commands they matched, the labels they support, the highest severity, and **unexplained commands**: commands no rule matched that are not plainly neutral (`cd`, `echo`, `exit`, ...). No command text is copied into the result.
- **Fusion** (`fuse`): the session's newest classification and the detected labels, one row per label: `confirmed` (both layers), `model_only`, `rules_only`. On the D-421 TEST run the model rarely missed an attack stage but over-escalated more often (0.089 against the rules' 0.015), so `model_only` and `rules_only` are both worth a look.
- **Per step** (`labels_at`, D-428): the labels the rules had found after the first N non-empty commands, the same commands a classification with `command_count` N saw. Matching is per command, so one pass over the session gives every step.
- **Coverage of the fallback rules** (D-429): for every rule of `cdp-rules-v2` the technique rules give the same label, except three deliberate conventions (reading `authorized_keys` is Discovery; `chmod 600` is not execution; `./` as an argument runs nothing). `tests/unit/test_detection.py` pins one example per fallback rule. Over the 4,541 live lab sessions of 2026-12-23, three sessions differ, all from those conventions.
- **Label conventions** follow guideline v1.1: a cron listing is Persistence "suspicious" (D-078, `DET-DIS-009`, severity low); reading the SSH key store is Discovery (`DET-DIS-010`), changing it is Persistence (`DET-PER-002`); a download is Execution (dataset convention). Tactics outside the six attack labels (Command and Control, Credential Access, Lateral Movement, Exfiltration, Collection, Privilege Escalation) roll up to `Other`, which the model never predicted on TEST.

## Where it runs

Computed on read from stored commands: the read API (`/api/v1/sessions/{id}`: `detections`, `intent` and, D-428, `rule_labels` on every prediction; `/api/v1/detections`: per-session summaries of the newest sessions, one neutral name per technique ID, and up to two masked example commands per technique) and the report service. It has no table, no writer and no place in the live pipeline, so it cannot change ingestion, the database schema or any decision. 1,000 live lab sessions take about 0.1 s.

**Isolation (tested):** `ai_core/detection` is standard library only; no module of `ai_core/adaptive`, `ai_core/orchestrator`, `ai_core/rl`, `ai_core/observations`, `controller` or `safety_guard` imports it (`tests/unit/test_detection.py`).

## On the dashboard (D-426, D-428)

- **Session page:** the "Classifier" fact reads "DistilBERT + technique rules (hybrid)", and the summary names what each side found and where they agree. **Classification over time** lists every change: after how many commands, when, why (live update, agent checkpoint, session closed), the classifier's labels next to the technique rules' labels on the same commands, with labels new since the row before marked; each change is also a line in "What happened". It sits in the part of the page that refreshes every few seconds, so rows appear while the attacker types (live updates need `DISPLAY_CLASSIFICATION=1`, D-424). The "Classification" box shows the fused labels, each with its source (`model and rules agree`, `model only`, `rules only`; `fallback rules` instead of `model` when the model was unavailable). A new **Attack techniques** panel lists every detected technique, most severe first, with its tactic, a severity badge and up to two of the commands that triggered it (the command text is HTML-escaped), then the commands no rule explains and the catalogue version.
- **Overview:** a **Techniques seen** card ranks the techniques over the newest sessions (the same limit as the session list) and counts the sessions with a high or critical finding. Under each technique, up to two different commands that matched it, newest sessions first, each linked to its session and masked like the report (D-428).
- An AI Core built before D-425 has no `/api/v1/detections` route and no `detections` field: both places then say that technique detection needs the updated AI Core instead of failing.

## In the PDF report (D-427, D-428)

Reports from `cdp-report-v4` on have an **Attack Techniques** section after "What the Classifier Said": a table of the matched techniques (most severe first, with tactic and severity), the commands no rule explains, plus a limitation bullet. From `cdp-report-v5` (D-428) the techniques table shows up to three commands per technique (`#7 cat /etc/shadow`), taken from the report's own commands table and so masked the same way, and "What the Classifier Said" opens with the hybrid result (labels by source) and a classification-over-time table; the classifier output adds the technique rules' labels on the same commands. Detection runs on the raw commands so redaction cannot hide a pattern; the content stores only command numbers, so a redacted password never reaches the report. STIX bundles are unchanged (observed data only, D-367); adding ATT&CK objects to them would need an owner decision. Reports written before v4 keep their content.

## Changing the catalogue

The JSON is generated by `scripts/hybrid/build_detection_catalogue.py`. It is JSON because real attack patterns contain words that `ai_core` Python files may not contain (`tests/integration/test_replay_e2e.py`).

1. Edit the rule list in the builder.
2. Run `python3 scripts/hybrid/build_detection_catalogue.py ai_core/detection/catalogue_v1.json`.
3. Add a positive example for each new rule to `POSITIVE` in `tests/unit/test_detection.py` (the test requires one per rule), plus any false-positive trap.
4. Run the regression. The version string (`cdp-detect-v1@sha256:<first 16 hex of the JSON>`) changes with any edit and is printed in every API response and report.

## Limits

- Signatures catch what someone thought of. The unexplained-commands list is how the dashboard shows the rest instead of hiding it.
- The rules were written from ATT&CK descriptions and checked on synthetic examples and the lab's sessions; they carry no measured precision. Their severities are a judgement, not a score.
- Regular expressions run on attacker-controlled text; inputs are capped at 4,096 characters a command and a test bounds the time on hostile input.
