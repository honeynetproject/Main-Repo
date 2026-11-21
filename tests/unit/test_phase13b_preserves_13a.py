"""Phase 13B (D-210, Q8): 13B adds opt-in code to ai_core/rl_training; 13A's default behaviour must not move.

The hashes below were computed at commit 0e14a42, before any 13B code existed. A failure here means a 13B
change altered 13A behaviour: stop and report, never re-pin silently."""
import json

from ai_core.rl_training import run_training
from ai_core.rl_training.canonical import sha256_json
from ai_core.rl_training.policies import myopic_table

CFG = {"schema": "cdp-train-config-v1", "seeds": {"master_seed": 13}, "budget": {"hard_cap_episodes": 300},
       "environment": {"id": "E1", "scenario_catalogue": "cdp-personas-v1",
                       "response_model": {"version": "cdp-response-v1", "regime": "R+"}},
       "support_model": {"id": "cdp-support-v1"},
       "learning": {"alpha": {"kind": "visit_count", "omega": 0.8},
                    "epsilon": {"kind": "exponential_decay", "start": 1.0, "end": 0.01, "decay_episodes": 200}},
       "logging": {"transitions": True}}


def test_a_13a_e1_run_is_byte_identical(tmp_path):
    r = run_training({**CFG, "output": {"root": str(tmp_path)}})
    man = json.loads((r.run_dir / "manifest.json").read_text())
    assert man["config_sha256"] == "4504b1b7549a589c42fc502285fcf248fdbc90937b732d53a68c6d8e04f50b47"
    assert man["transition_log_sha256"] == "29eb1739e91dd106aae014430dc22d8584613a5b1f4a7950d52d96915d6f3879"
    assert man["final_table_sha256"] == "e4daf8bb99bb99ddc287eda9d2ca68ebfeb7c98ea730f804778dc56f0e055d6a"


def test_rb2_is_unchanged():
    assert sha256_json(sorted(myopic_table().items())) == \
        "a84c509071230709ceb859d0781666bddf3ae13bfe5e1fb167f081b3908b534c"
