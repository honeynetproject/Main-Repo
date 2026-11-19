"""Phase 13A V5 (spec §7.5; G2 finding F-01): invocation routes of the mechanical layer and the two-channel lab
replay. The data here is synthetic and built in ``tmp_path``. It is not a Cowrie log from any session. The real
lab replay is in ``test_rl_training_e1.py``."""
import json
import sys
from pathlib import Path

import pytest

from ai_core.rl_training import mechanical as M

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts/phase13a"))
import lab_replay_v5 as R  # noqa: E402


@pytest.mark.parametrize("line,routes,event", [
    ("wget", [("wget", "shell")], True),
    ("true; wget", [("true", "shell"), ("wget", "shell")], True),
    ('echo "R=$(wget)"', [("wget", "shell"), ('echo "R= "', "shell")], True),
    ("wget &", [("wget", "shell")], True),
    ("exec nc", [("nc", "shell")], True),                         # lab B11's nested input logs a failed event
    ('bash -c "tftp"', [("tftp", "shell_c")], False),             # Cowrie logs "tftp" as a nested input instead
    ('sh -c "ftpget"', [("ftpget", "shell_c")], False),
    ('bash -c "exec nc"', [("nc", "shell_c")], False),
    ("busybox wget", [("wget", "wrapper")], False),               # no Cowrie event at all (lab B12)
    ("/bin/busybox nc", [("nc", "wrapper")], False),
    ("sudo /usr/bin/curl", [("/usr/bin/curl", "wrapper")], False),
    ('bash -c "sudo wget"', [("wget", "wrapper")], False),        # the most indirect route wins
])
def test_routes_of_the_lab_forms(line, routes, event):
    assert list(M.routes(line)) == routes
    assert [s for s, _ in M.routes(line)] == list(M.segments(line))
    assert M.failed_event_expected(line, "SAFE_BASELINE") is event
    assert M.failed_event_expected(line, "PROFILE_A") is False


def test_routes_never_change_response_classes():
    for line in ("wget x", "sudo wget", 'sh -c "curl y"', "nohup wget", "env curl", "uname -a; nproc", "./a.sh"):
        assert [s for s, _ in M.routes(line)] == list(M.segments(line))
        for p in ("SAFE_BASELINE", "PROFILE_A", "PROFILE_G"):
            assert M.response_class(line, p) == max(M.response_classes(line, p) or (M.STOCK,),
                                                    key=[M.STOCK, M.TEMPLATE, M.EGRESS_NOT_FOUND].index)
    assert M.shell_c_arguments('bash -c "exec nc"') == ("exec nc",) and M.shell_c_arguments("wget") == ()
    assert M.response_class("./a.sh", "SAFE_BASELINE") == M.STOCK   # payload script: contents not modelled


def _write(tmp_path, *, drop_verdict=None, extra_failed_after=None, drop_failed_after=None):
    t0, t = "2026-01-01T00:00:00.000000Z", iter(range(10, 99))
    bypass = [("B1", "wget"), ("B8", 'bash -c "tftp"'), ("B13", "sudo wget"), ("B10", "./s.sh")]
    items = [{"id": i, "pass": c != drop_verdict, "check": f"'{c}': suppressed in S1 (SAFE_BASELINE), runs in S2 (stock)"}
             for i, c in bypass]
    lab = {"run_at": t0, "items": items,
           "raw": {"sessions": {"S1": "sid1", "S2": "sid2"},
                   "bypass": [{"id": i, "command": c, "S1": "", "S2": ""} for i, c in bypass],
                   "controller_audit": [{"record": "action_result", "result": {
                       "status": "applied", "active_profile": "SAFE_BASELINE", "session_id": "sid1",
                       "completed_at": "2026-01-01T00:00:01.000000Z"}}]}}
    seq = [("input", "wget"), ("failed", "wget"), ("input", 'bash -c "tftp"'), ("input", "tftp"), ("failed", "tftp"),
           ("input", "sudo wget"), ("input", "./s.sh"), ("input", "wget\n"), ("failed", "wget"), ("input", "uname -a")]
    events = []
    for kind, text in seq:
        if kind == "failed" and text == drop_failed_after:
            continue
        events.append({"eventid": f"cowrie.command.{kind}", "session": "sid1", "input": text,
                       "timestamp": f"2026-01-01T00:00:{next(t):02d}.000000Z"})
        if kind == "input" and text == extra_failed_after:
            events.append({"eventid": "cowrie.command.failed", "session": "sid1", "input": text,
                           "timestamp": f"2026-01-01T00:00:{next(t):02d}.000000Z"})
    events.append({"eventid": "cowrie.command.input", "session": "sid2", "input": "wget",
                   "timestamp": f"2026-01-01T00:00:{next(t):02d}.000000Z"})
    (tmp_path / "lab.json").write_text(json.dumps(lab))
    logs = tmp_path / "log"
    logs.mkdir()
    (logs / "cowrie.json").write_text("".join(json.dumps(e) + "\n" for e in events))
    return R.replay(tmp_path / "lab.json", logs)


def test_channels_are_reported_separately(tmp_path):
    res = _write(tmp_path)
    s1 = res["sessions"]["S1"]
    assert res["v5_holds"] and s1["mismatches"] == {}
    assert (s1["input_events"], s1["lab_issued_inputs"], s1["nested_input_events"]) == (7, 5, 2)
    assert s1["script_file_inputs_excluded"] == 1 and s1["predicted_suppressions"] == 5
    ev, vd = s1["cowrie_event_channel"], s1["lab_terminal_verdict_channel"]
    assert (ev["cowrie_failed_events"], ev["on_lab_issued_inputs"], ev["on_nested_inputs"]) == (3, 1, 2)
    assert (vd["predicted_suppressions_without_own_cowrie_event"], vd["of_which_shell_c_with_nested_cowrie_event"],
            vd["of_which_wrapper_no_cowrie_event"]) == (2, 1, 1)
    assert s1["combined_predicted_suppressions_evidenced"] == 5
    assert res["sessions"]["S2"]["predicted_suppressions"] == 0 and res["sessions"]["S2"]["equal"]


@pytest.mark.parametrize("kw", [{"drop_verdict": "sudo wget"},          # wrapper suppression without its verdict
                                {"extra_failed_after": "uname -a"},      # failed event that no route predicts
                                {"drop_failed_after": "wget"},            # predicted shell-route event missing
                                {"extra_failed_after": "sudo wget"}])     # wrapper route must log no event
def test_every_channel_mismatch_fails_v5(tmp_path, kw):
    res = _write(tmp_path, **kw)
    assert not res["v5_holds"] and res["sessions"]["S1"]["mismatches"]
