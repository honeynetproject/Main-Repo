# Sealed TEST prefix sample — sampling report (D-083, D-087)

Prepared, NOT annotated. Annotation needs the owner's separate explicit instruction (D-083). The only model run ever allowed on this set is the pre-registered one-shot `gt_model_eval test-run` (D-085).

## Parameters

- TEST partition of the notebook split (46607 sessions); seed 20261113; 100 sessions; campaign cap 2; opaque annotation keys with the prefix 'S'.
- Excluded: the 60 D-076 TEST sessions and any session whose full training text equals that of one of the 120 D-076 sessions; D-076 eligibility rules (ambiguous command boundaries, more than 200 commands, empty text).
- Pool after exclusions: 46547 sessions, 46460 eligible with a new full text, 235 campaigns. Ineligible: ambiguous_boundaries 43, too_long 4.
- Annotators read guideline v1.1 (`ANNOTATION_GUIDELINES.md`, SHA-256 `7172f3f3d5fbf11380e3972edb4c82d83fdda936a6e355b80611136aa941b673`).

## Strata: quota, available, selected

| stratum | quota (D-087) | available in pool | selected |
|---|---|---:|---:|
| Impact | all eligible | 0 | 0 |
| Other | 13 | 61 | 2 |
| Harmless only | 10 | 53 | 2 |
| Harmless with an attack label | 10 | 381 | 13 |
| short (1-4 commands) | >= 13 | 128 | 19 |
| long (26-200 commands) | >= 13 | 1253 | 28 |
| unseen campaign | >= 17 | 127 | 34 |

## Sample

- 100 sessions, 585 prefix records (560 distinct judgements), 100 work items, 80 campaigns.
- First selection reason: harmless_only 2, harmless_with_attack 10, label_combination:Defense Evasion+Discovery 2, label_combination:Defense Evasion+Discovery+Execution 6, label_combination:Defense Evasion+Discovery+Execution+Persistence 6, label_combination:Defense Evasion+Discovery+Persistence 4, label_combination:Defense Evasion+Execution 6, label_combination:Discovery 6, label_combination:Discovery+Execution 6, label_combination:Discovery+Execution+Harmless+Persistence 3, label_combination:Discovery+Execution+Persistence 6, label_combination:Discovery+Persistence 7, label_combination:Execution 6, long_session 6, rare_label:Other 2, short_session 11, unseen_campaign 11.
- Length buckets: long_26_200 28, medium_5_25 53, short_1_4 19.
- Original full-session dataset labels (session counts; never prefix ground truth): Defense Evasion 34, Discovery 78, Execution 67, Harmless 15, Other 2, Persistence 47.
- Supplementary (Impact sessions with ambiguous boundaries; no work item, never in metrics): 1.

## Limitations

- Impact: the whole TEST partition holds very few eligible Impact sessions; counts only.
- Other and Harmless supports are small; their figures will be indicative only.
- Strata are filled in the D-076 order; a stratum can stay below quota when the pool is exhausted or the campaign cap binds (see the table).
