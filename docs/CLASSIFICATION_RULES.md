# Classification Rule Catalogue — deterministic fallback (Phase 9)

**Rule set:** `cdp-rules-v1@sha256:430728c98e35d325` (23 rules) · **Code:** `ai_core/classifier/rules.py` (`RULES`)  
**Evidence:** `docs/phases/evidence/phase9_rule_evidence.json`, produced by `scripts/phase9/rule_evidence.py` · **Date:** 2026-11-08  
**Decision:** D-066 (`docs/DECISIONS.md`). Routing and result semantics: `docs/CLASSIFIER_ROUTER.md`.

This is the only rule catalogue in the repository. Rule IDs are stable. Changing a rule's patterns or label means bumping its version and re-running the evidence script, which exits non-zero if the code and the selected candidates differ. Two tests enforce that:
- `tests/unit/test_rules.py::test_every_rule_is_backed_by_committed_evidence` checks the code against the evidence file.
- `test_catalogue_documents_every_rule_and_version` checks this document against the code.

Cowrie commands run inside an emulated shell. A matching rule means "the session text contains this observable pattern". It does not prove what the attacker intended or that the action took effect.

## 1. What the rules see and how they match

- **Input.** Only the `command_text` given to `ClassifierRouter.classify()`. This is the Phase 7 `full_session` in `section0-v1` form: tokens joined by single spaces. Each token keeps only `a-z A-Z 0-9 / = - .`, drops everything after `=`, and has trailing digits stripped. The model receives exactly the same text. Rules never see metadata, raw events, credentials or the network, and never execute anything.
- **Patterns are literals written in the cleaned form.** For example, `authorized_keys` appears as `authorizedkeys`, `python3` as `python`, and `chmod +x` as `chmod x`. A pattern that the cleaner could never produce is rejected when the rule table is loaded (`RuleSetError`).
- **Four match kinds.** The text is padded with a space on each side, then searched with plain substring search:
  | Kind | Matches when |
  |---|---|
  | `token` | `" pattern "` occurs, i.e. a whole token |
  | `prefix` | `" pattern"` occurs, i.e. a token starting with the pattern |
  | `sequence` | `" tok1 tok2 "` occurs, i.e. consecutive tokens |
  | `substring` | the pattern occurs anywhere inside a token |
- **Bounded cost.** There are no regular expressions and no backtracking. The cost is O(len(text)) per pattern, with 24 patterns in total. Input is capped at 262,144 characters before the rules run. A test checks four adversarial inputs at the cap finish in under 0.5 s.
- **Deterministic.** The same text always gives the same evidence. The order rules were declared in doesn't matter (the engine sorts by rule ID), and the rule-set version is a hash of the canonical table.

## 2. How rules were selected

1. Candidates were proposed from ATT&CK technique descriptions **before** any measurement. There were 47 candidates covering all six non-Harmless labels.
2. Each candidate was measured with the production matcher on the training text of the 186,428 **non-TEST** rows. These are the training and validation rows of the notebook's `train_test_split(test_size=0.2, random_state=42)`. The dataset file is `models/data/processed/ssh_attacks_decoded.parquet`, SHA-256 `954b7a87…9ebf`.
3. A candidate was kept only if all of these held:
   - **precision** P(rule label ∈ session labels | rule matches) **≥ 0.95**;
   - **support ≥ 50** sessions;
   - the behaviour is a plausible indicator of the label.
4. TEST-split figures (46,607 rows) are **reported only**. Nothing was tuned on them.

The label base rates in the non-TEST rows matter when reading precision:

| Label | Base rate |
|---|---:|
| Discovery | 0.996 |
| Persistence | 0.907 |
| Execution | 0.399 |
| Defense Evasion | 0.082 |
| Harmless | 0.0094 |
| Other | 0.0014 |
| Impact | 0.00013 |

A Discovery rule therefore has a lift of about 1. Its value is giving an explicit, explainable reason, not discriminating sessions.

## 3. Rules

| Rule ID | Version | Label | Match | Description | Technique / rationale | Support (non-TEST) | Precision (non-TEST) | Precision (TEST) |
|---|---|---|---|---|---|---:|---:|---:|
| R-PER-001 | 1 | Persistence | token: `crontab` | Reads or edits the cron table. | T1053.003 Scheduled Task/Job: Cron | 170,932 | 0.9878 | 0.9873 |
| R-PER-002 | 1 | Persistence | substring: `.ssh` | References an .ssh directory (SSH key planting). | T1098.004 Account Manipulation: SSH Authorized Keys | 71,955 | 0.9976 | 0.9974 |
| R-PER-003 | 1 | Persistence | substring: `authorizedkeys` | References authorized_keys (cleaned form 'authorizedkeys'). | T1098.004 Account Manipulation: SSH Authorized Keys | 4,901 | 0.9674 | 0.9648 |
| R-PER-004 | 1 | Persistence | token: `chpasswd` | Changes account passwords in batch. | T1098 Account Manipulation | 73,195 | 1.0000 | 0.9999 |
| R-PER-005 | 1 | Persistence | token: `passwd` | Runs passwd (account password change). | T1098 Account Manipulation | 96,174 | 0.9967 | 0.9966 |
| R-DIS-001 | 1 | Discovery | token: `uname` | Queries kernel/OS information. | T1082 System Information Discovery | 170,458 | 1.0000 | 1.0000 |
| R-DIS-002 | 1 | Discovery | token: `lscpu` | Queries CPU information. | T1082 System Information Discovery | 170,327 | 1.0000 | 1.0000 |
| R-DIS-003 | 1 | Discovery | substring: `/proc/cpuinfo` | Reads /proc/cpuinfo. | T1082 System Information Discovery | 170,629 | 1.0000 | 1.0000 |
| R-DIS-004 | 1 | Discovery | token: `free` | Queries memory information. | T1082 System Information Discovery | 170,487 | 1.0000 | 1.0000 |
| R-DIS-005 | 1 | Discovery | token: `nproc` | Queries the CPU count. | T1082 System Information Discovery | 719 | 1.0000 | 1.0000 |
| R-DIS-006 | 1 | Discovery | token: `whoami` | Queries the current user. | T1033 System Owner/User Discovery | 72 | 1.0000 | 1.0000 |
| R-DIS-007 | 1 | Discovery | token: `w` | Runs w (logged-in users). | T1033 System Owner/User Discovery | 170,504 | 1.0000 | 1.0000 |
| R-DIS-009 | 1 | Discovery | token: `ifconfig`, `netstat` | Queries network configuration/connections. | T1016 / T1049 Network Configuration / Connections Discovery | 498 | 0.9980 | 1.0000 |
| R-DIS-010 | 1 | Discovery | token: `ps` | Lists processes. | T1057 Process Discovery | 50 | 0.9600 | 1.0000 |
| R-DIS-011 | 1 | Discovery | token: `top` | Lists processes interactively. | T1057 Process Discovery | 170,848 | 1.0000 | 1.0000 |
| R-DIS-012 | 1 | Discovery | token: `ls` | Lists files and directories. | T1083 File and Directory Discovery | 170,681 | 0.9994 | 0.9996 |
| R-DIS-014 | 1 | Discovery | substring: `/proc/mounts` | Reads the mount table. | T1082 System Information Discovery | 14,099 | 0.9998 | 1.0000 |
| R-DIS-015 | 1 | Discovery | token: `which` | Checks whether a tool is installed. | T1518 Software Discovery | 170,447 | 1.0000 | 1.0000 |
| R-EXE-001 | 1 | Execution | token: `chmod` | Changes file mode (in this data: making a dropped file executable). | Dataset labelling: Execution. ATT&CK also lists chmod under T1222.002 (Defense Evasion) | 5,711 | 0.9991 | 0.9993 |
| R-EXE-002 | 1 | Execution | token: `nohup` | Starts a process detached from the session. | T1059.004 Command and Scripting Interpreter: Unix Shell | 71,191 | 1.0000 | 1.0000 |
| R-EXE-003 | 1 | Execution | prefix: `./` | Runs a file from the current directory. | T1059.004 / T1204 Execution of a local file | 513 | 0.9766 | 0.9914 |
| R-DEF-001 | 1 | Defense Evasion | token: `chattr` | Changes file attributes (e.g. immutable flag). | T1222.002 File and Directory Permissions Modification: Linux | 538 | 0.9926 | 0.9845 |
| R-DEF-002 | 1 | Defense Evasion | substring: `/dev/shm` | Works in the memory-backed /dev/shm directory. | T1564.001 Hide Artifacts (staging outside persistent storage) | 15,034 | 0.9702 | 0.9695 |

The gaps in the numbering are rejected candidates (§5). IDs are never reused.

**Evidence source for every rule:** the measurements above, from the evidence file. Behaviour on the captured Phase 6 lab sessions is pinned by tests, for example `crontab -l …` → R-PER-001, and `id uname -a pwd ls -la … whoami exit` → R-DIS-001, R-DIS-006, R-DIS-012.

## 4. Policies

- **One label per rule. All matching rules contribute.** The fallback's labels are the union of the matched rules' labels, listed in model output order. This is the multi-label design D-012.
- **Priority and conflicts.** No rule suppresses or overrides another, and evidence is listed sorted by rule ID. Because there are no Harmless rules and no negative rules, two labels can't contradict each other. Each rule contributes at most one evidence item: the first of its patterns that matches, in declared order.
- **No Harmless rule.** Finding no indicator is not evidence that a session is harmless. The fallback never emits `Harmless`. Both the result dataclass and the schema enforce this.
- **No match means uncertain.** If the model failed and no rule matched, the result has `status: uncertain` and no labels or scores, never `Harmless`.
- **Heuristic scores.** In a degraded result, `score_type` is `rule_score` and each label's score is `1.0` if a rule for it matched, `0.0` otherwise. `0.0` means "no rule evidence", not "unlikely". These values are not probabilities, are not calibrated, and must not be compared with or averaged against `model_probability` scores.
- **Supplementary use.** When the model's output is valid but no label reaches 0.5 (uncertain), the same rules run as extra evidence. The method becomes `distilbert_with_rule_evidence`, but the model's labels and scores are left unchanged.
- **Evidence content.** Each `rule_evidence` item holds `rule_id`, `rule_version`, `label`, and `matched`, which is the rule's own pattern. Raw input text never appears in evidence.

## 5. Rejected candidates

The reason column gives the support criterion first; many low-support candidates also fail on precision.

| Candidate | Label | Match | Support (non-TEST) | Precision (non-TEST) | Reason not selected |
|---|---|---|---:|---:|---|
| R-PER-006 | Persistence | token: `useradd`, `adduser` | 30 | 0.4333 | support < 50 (and precision < 0.95) |
| R-PER-007 | Persistence | token: `usermod` | 1 | 1.0000 | support < 50 |
| R-PER-008 | Persistence | substring: `/etc/rc.local` | 308 | 0.9383 | precision < 0.95 |
| R-PER-009 | Persistence | sequence: `systemctl enable` | 0 | — | support < 50 |
| R-DIS-008 | Discovery | token: `id` | 59 | 0.3559 | precision < 0.95 |
| R-DIS-013 | Discovery | token: `pwd` | 9 | 1.0000 | support < 50 |
| R-DIS-016 | Discovery | substring: `/etc/os-release`, `/etc/issue` | 17 | 0.9412 | support < 50 (and precision < 0.95) |
| R-DIS-017 | Discovery | token: `hostname` | 8 | 1.0000 | support < 50 |
| R-EXE-004 | Execution | token: `perl` | 115 | 0.8783 | precision < 0.95 |
| R-EXE-005 | Execution | token: `python` | 14 | 0.5714 | support < 50 |
| R-EXE-006 | Execution | token: `sh` | 14,369 | 0.0173 | precision < 0.95 |
| R-EXE-007 | Execution | token: `bash` | 168,866 | 0.4333 | precision < 0.95 |
| R-EXE-008 | Execution | token: `curl` | 529 | 0.9962 | Behavioural: downloading is T1105 Ingress Tool Transfer (Command and Control), not execution. The equivalent `wget` candidate has precision 0.05, so this figure reflects one campaign. |
| R-EXE-009 | Execution | token: `wget` | 14,904 | 0.0524 | precision < 0.95 |
| R-EXE-010 | Execution | token: `tftp` | 14,236 | 0.0102 | precision < 0.95 |
| R-DEF-003 | Defense Evasion | sequence: `history -c` | 44 | 0.6591 | support < 50 |
| R-DEF-004 | Defense Evasion | token: `HISTFILE` | 32 | 0.5938 | support < 50 |
| R-DEF-005 | Defense Evasion | substring: `/var/log` | 18 | 0.3889 | support < 50 |
| R-DEF-006 | Defense Evasion | token: `pkill`, `kill`, `killall` | 304 | 0.1974 | precision < 0.95 |
| R-DEF-007 | Defense Evasion | token: `setenforce` | 0 | — | support < 50 |
| R-IMP-001 | Impact | token: `iptables`, `SuSEfirewall` | 21 | 0.1905 | support < 50 (and precision < 0.95) |
| R-IMP-002 | Impact | token: `reboot`, `shutdown`, `halt` | 22 | 0.0000 | support < 50 |
| R-OTH-001 | Other | substring: `/dev/udp/` | 1 | 1.0000 | support < 50 |
| R-OTH-002 | Other | token: `UDPTESTDATA` | 1 | 1.0000 | support < 50 |

## 6. Whole-fallback behaviour on the TEST split (informational)

This applies the union of the selected rules to all 46,607 TEST sessions:

| Label | Precision | Recall |
|---|---:|---:|
| Persistence | 0.987 | 1.000 |
| Discovery | 0.9996 | 0.998 |
| Execution | 0.9999 | 0.975 |
| Defense Evasion | 0.969 | 0.959 |
| Impact | — | 0 |
| Other | — | 0 |
| Harmless | — | 0 |

0.25% of TEST sessions match no rule and would be `uncertain` in fallback mode. In the router benchmark sample of 300 TEST sessions, the fallback route gave 298 `degraded` results and 2 `uncertain` ones.

## 7. Limitations

- **The rules learn the dataset's labelling scheme.** They approximate the labels the model was trained on, which are session-level aggregates of per-command tags. They do not encode an independent judgement of intent. R-EXE-001 (`chmod` → Execution) follows the dataset, while ATT&CK places chmod under Defense Evasion.
- **Campaign dominance.** About 91% of non-TEST sessions share the same reconnaissance commands from a few bot campaigns. Support and precision are therefore inflated, and the TEST split comes from the same campaigns. Precision on live lab traffic is unmeasured.
- **Labels with no rules.** Impact (27 sessions in the whole dataset), Other (327) and Harmless have no rule, so the fallback can never emit them. A degraded result is therefore biased towards Discovery, Persistence, Execution and Defense Evasion.
- **False positives.**
  - `ls`, `w`, `ps`, `top`, `free`, `which`, `passwd`, `chmod` and `crontab -l` are common in benign administration.
  - `.ssh` and `/dev/shm` match any path that contains them.
  - `./` matches any local execution.
  - Reading the crontab (`crontab -l`) counts as Persistence evidence, because the cleaned text keeps `-l` but the dataset labels it that way.
- **False negatives.**
  - Anything outside the 24 patterns.
  - Behaviour hidden by the cleaning step: pipes, quotes, `$()` and values after `=` are removed.
  - Patterns longer than 64 characters.
  - The Discovery commands rejected for low support (`id`, `pwd`, `hostname`, `/etc/os-release`). Because of these, a pure `id pwd` session gets no Discovery evidence.
- **Lab sessions are different.** On the captured Phase 6 sessions, `python -c …` and `hello exit` match no rule and so become `uncertain`.

## 8. Tests

All tests are in `tests/unit/test_rules.py` unless noted.

| Area | Tests |
|---|---|
| Positive, per rule and per pattern | `test_each_rule_matches_each_of_its_patterns` |
| Negative and boundary | `test_token_rules_do_not_match_inside_longer_tokens`, `test_prefix_rule_matches_only_at_token_start`, `test_substring_rules_match_inside_paths`, `test_negative_examples_give_no_evidence` |
| Captured Phase 6 sessions | `test_captured_phase6_sessions`; in fallback through the router: `tests/integration/test_router_isolation.py`, `tests/integration/test_router_real.py::test_real_artifact_faults_route_to_a_marked_fallback` |
| Multi-label and conflict policy | `test_all_matching_rules_contribute_sorted_by_rule_id`, `test_one_evidence_item_per_rule_first_pattern_wins`, `test_no_rule_ever_supports_harmless` |
| Determinism | `test_evaluation_is_deterministic_and_independent_of_declaration_order`; router level: `tests/unit/test_router_unit.py::test_fallback_is_deterministic` |
| Bounded cost and safety | `test_evaluation_cost_is_bounded_on_adversarial_long_input`, `test_matching_uses_no_regular_expressions_or_side_effects` |
| Table validation | `test_malformed_rule_tables_are_rejected` (19 malformed tables), `test_default_table_validates` |
| Evidence and catalogue agreement | `test_every_rule_is_backed_by_committed_evidence`, `test_catalogue_documents_every_rule_and_version` |

## 9. `cdp-rules-v2`: the opt-in live fallback (D-422)

`cdp-rules-v2` is `cdp-rules-v1` with one rule changed. It lives in `ai_core/orchestrator/fallback_rules.py`, not in `ai_core/classifier/`: D-227 keeps that package byte-identical to the v2 base, and the pinned 13C simulator builds its router from `RuleEngine.default` (v1). The live service uses v2 only when `CLASSIFIER_RULESET=cdp-rules-v2` is set; unset or unknown means v1. Version string: `cdp-rules-v2@sha256:8e4abc3e8ea0cf2b`.

| Rule | Version | Label | Kind | Patterns | Why it changed |
|---|---|---|---|---|---|
| R-PER-002 | 2 | Persistence | sequence | 42 forms: `rm -rf`, `rm -fr`, `rm -r`, `mkdir`, `mkdir -p`, `chmod`, `chmod -R go` followed by `.ssh`, `/.ssh`, `/root/.ssh` (with or without a trailing `/`) | v1 matched any `.ssh` substring, so reading the key store (`cat /root/.ssh/config`, `ls -la ~/.ssh`) counted as Persistence. Guideline v1.1 section 5: inspecting is not establishing persistence; deleting, creating or changing the permissions of `.ssh` is (PER-02, PER-03). Writing a key stays with R-PER-003 |

**Evidence** (`docs/phases/evidence/hybrid_rule_evidence_v2.json`, `scripts/hybrid/rule_evidence_v2.py`). The old script `scripts/phase9/rule_evidence.py` reads the TEST split, which the owner data rule forbids, so v2 is measured on the incremental-prefix **training** file only (its manifest certifies 0 validation or TEST rows; the script checks that and the file's SHA-256 before opening it). Labels are guideline v1.1 prefix labels, the labels the prefix model learned. Bar as in section 2, per prefix weighted by count: R-PER-002 v2 precision 1.000 on 54,296 distinct prefixes (Persistence base rate 0.783). Of v1's 54,308 matches it drops 10 distinct prefixes, which carry Persistence only 18 % of the time. Disclosure: the 42 forms were chosen after a look at the `.ssh` command contexts in that training file.

**Not changed on purpose:** R-PER-001 (`crontab`). The owner's D-078 makes a cron listing alone Persistence "suspicious" (guideline PER-01), and on the training file every prefix whose cron use is a listing carries Persistence. A cron listing in the lab is therefore labelled by convention, not by mistake.

**Tests:** `tests/unit/test_fallback_rules_v2.py` (only R-PER-002 differs; read forms no longer match and change forms still do; selection defaults to v1; code, evidence and this section agree).
