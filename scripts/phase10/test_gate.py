"""Owner gate for the one-shot Phase 10 TEST evaluation (D-085, D-086).

`python -m scripts.phase10.gt_model_eval test-run` refuses to start unless all three values below are set by the
project owner's explicit instruction, recorded in docs/DECISIONS.md. Setting them is the authorization; nothing else
is. This file is deliberately NOT in the pre-registration's frozen_files (D-084), so switching the gate on does not
change any frozen hash. Approval of D-086 (2026-11-13) did not set it.
"""

TEST_EVALUATION_AUTHORIZED = False

# e.g. "docs/DECISIONS.md D-0xx, project owner in chat, YYYY-MM-DD"
AUTHORIZATION_RECORD = None

# SHA-256 of scripts/phase10/test_preregistration.json as approved by the owner; test-run refuses any other file.
PREREGISTRATION_SHA256 = None
