"""Phase 13C live watcher: read-only view of an attacker's commands, the agent's decisions and Cowrie's deception
events (scripts/phase13c/watch_live.py)."""
from __future__ import annotations

import json
import sys
from pathlib import Path

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
import watch_live as W  # noqa: E402

from ai_core.persistence.db import connect, init_schema  # noqa: E402

KALI, OTHER = "10.77.10.20", "10.77.10.10"


def _ev(eventid, session, ts, **kw):
    return json.dumps({"eventid": eventid, "session": session, "timestamp": f"2026-11-24T14:00:{ts:02d}.000000Z", **kw})


def _setup(tmp_path):
    log = tmp_path / "cowrie.json"
    log.write_text("\n".join([
        _ev("cowrie.session.connect", "k1", 1, src_ip=KALI),
        _ev("cowrie.session.connect", "v1", 1, src_ip=OTHER),
        _ev("cowrie.command.input", "v1", 2, input="hidden"),
        _ev("cowrie.command.input", "k1", 3, input="ls -la /home/phil"),
        _ev("cdp.deception.profile_applied", "k1", 4, profile="PROFILE_D", previous_profile="PROFILE_A"),
    ]) + "\n")
    db = tmp_path / "platform.sqlite3"
    conn = connect(str(db))
    init_schema(conn)
    q = [3.33, 2.96, 0.0, 3.0, 2.8, 3.37, 2.95, 2.4, 2.83]
    conn.execute("INSERT INTO adaptive_decisions(decision_id, step_id, session_id, kind, mode, policy, state_version, "
                 "state_id, features_json, derivation_json, permitted_json, switch_allowed, selected_action, explored, "
                 "epsilon, q_values_json, submitted, config_sha256, committed_at, decided_at) "
                 "VALUES('d1','k1#3','k1','command','act-frozen','agent','v',160,'{}','{}','[0,1,3,4,5,6,7,8]',1,5,0,0,"
                 "?,1,'c','2026-11-24T14:00:03.900000Z','2026-11-24T14:00:03.950000Z')", (json.dumps(q),))
    conn.execute("INSERT INTO action_results VALUES(?,?,?,?,?,?)",
                 ("d1", "k1", "applied", "profile_applied",
                  json.dumps({"previous_profile": "PROFILE_A", "active_profile": "PROFILE_D"}),
                  "2026-11-24T14:00:04.100000Z"))
    conn.commit()
    conn.close()
    return log, db


def test_the_watcher_shows_only_the_attacker_with_decisions_results_and_cowrie_events(tmp_path):
    log, db = _setup(tmp_path)
    w = W.Watcher(log, db, KALI, from_start=True)
    text = "\n".join(w.poll())
    assert "CONNECT from 10.77.10.20" in text and "$ ls -la /home/phil" in text
    assert "hidden" not in text and "[v1]" not in text
    assert "COWRIE profile_applied" in text and '"profile": "PROFILE_D"' in text
    assert "state 160: stage=RECON tempo=INTERACTIVE_LIKE last_reaction=REPEATED_OR_RETRIED" in text
    assert "-> PROFILE_D_DECOY_RICH (greedy; 8 permitted) Q(chosen)=3.37 Q(No-op)=3.33" in text
    assert "CONTROLLER applied/profile_applied PROFILE_A -> PROFILE_D" in text
    assert w.poll() == []                                    # nothing is shown twice


def test_the_watcher_starts_at_the_end_follows_new_lines_and_the_daily_rotation(tmp_path):
    log, db = _setup(tmp_path)
    w = W.Watcher(log, db, KALI)                             # live mode: earlier lines are not replayed
    assert w.poll() == []
    with open(log, "a") as fh:
        fh.write(_ev("cowrie.session.connect", "k2", 10, src_ip=KALI) + "\n")
        fh.write(_ev("cowrie.command.input", "k2", 11, input="id"))   # incomplete line: held back
    assert w.poll_log() == ["14:00:10.000 [k2] CONNECT from 10.77.10.20"]
    with open(log, "a") as fh:
        fh.write("\n")
    assert w.poll_log() == ["14:00:11.000 [k2] $ id"]
    log.rename(tmp_path / "cowrie.json.2026-11-24")           # Cowrie's daily rotation
    log.write_text(_ev("cowrie.command.input", "k2", 12, input="whoami") + "\n")
    assert w.poll_log() == ["14:00:12.000 [k2] $ whoami"]
