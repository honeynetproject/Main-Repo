"""Owner-run Phase 13 lab script scripts/phase13/cowrie_lab_test.py: template comparisons, L5.1 diagnostics, B6.

Nothing here touches the lab: the SSH sessions, controller, honeypot and clock are stand-ins. The tests check that
- output is compared with a PROFILE_G template after removing only set/reset-mode sequences: Cowrie's shell writes
  ESC[4l before every command's output, which made L5.1 and L3.G.* fail although the template was printed;
- genuinely incorrect output still fails (wrong text, missing or extra lines, cursor/erase/colour sequences,
  other control characters), and the "!=" checks L3.G.S2 and L3.S.G can fail again;
- a failing L5.1 minute is identified (minute, expected text, actual output, ssh process state, exception or
  timeout), and L5.2/L5.3 are evaluated as before;
- B6 (`wget &`) is judged once, from exact Cowrie JSONL events, while every other B check keeps its terminal rule.
"""
from __future__ import annotations

import argparse
import importlib.util
import json
from pathlib import Path
from types import SimpleNamespace

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "phase13" / "cowrie_lab_test.py"


def load_script():
    spec = importlib.util.spec_from_file_location("phase13_cowrie_lab_script_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lab = load_script()
TEMPLATES = {p.stem: p.read_text() for p in lab.TEMPLATES.glob("*.txt")}
TEMPLATE = TEMPLATES["uptime"]
EXPECTED = TEMPLATE.rstrip("\n")
STOCK = "15:01:44 up 50 days,  2:07,  1 user,  load average: 0.00, 0.00, 0.00"
ESC4L, ESC4H = "\x1b[4l", "\x1b[4h"
# what the real L5.1 run captured each minute (TTY log of session d9a04e83119f): Cowrie's insert-mode reset first
CAPTURED = ESC4L + EXPECTED
WRONG = ESC4L + STOCK                                  # incorrect output that carries the same terminal sequence


def old_rule(out, template=TEMPLATE):
    """The template comparison exactly as it was written before the normalisation."""
    return lab.norm_lines(out) == lab.norm_lines(template.rstrip("\n"))


def test_the_g_templates_hold_no_control_characters():
    assert set(TEMPLATES) == set(lab.G_COMMANDS)
    for text in TEMPLATES.values():
        assert lab.control_sequences(text) == [] and "\t" not in text


# ---- matches_template -----------------------------------------------------------------------------------

@pytest.mark.parametrize("out", [
    CAPTURED,                                           # the real lab capture
    ESC4L + EXPECTED + ESC4H,                           # with the prompt's insert-mode set after it
    ESC4L + ESC4L + EXPECTED,
    "\x1b[?25l" + EXPECTED + "\x1b[?25h",               # private set/reset mode (cursor hide/show)
    "\x1b[4;20l" + EXPECTED,                            # several mode parameters
    ESC4L + EXPECTED + "   \r",                         # trailing whitespace and CR, as norm_lines always allowed
])
def test_esc_4l_and_other_set_reset_mode_sequences_are_ignored(out):
    assert lab.matches_template(out, TEMPLATE) is True


@pytest.mark.parametrize("name", sorted(TEMPLATES))
def test_every_multi_line_g_template_matches_when_cowrie_prefixes_esc_4l(name):
    out = ESC4L + TEMPLATES[name].rstrip("\n")                  # SshSession.run strips the trailing newline
    assert lab.matches_template(out, TEMPLATES[name]) is True
    assert old_rule(out, TEMPLATES[name]) is False                                 # the defect being fixed
    assert lab.matches_template(out + "\n", TEMPLATES[name]) is old_rule(out[len(ESC4L):] + "\n", TEMPLATES[name])


@pytest.mark.parametrize("out", [
    WRONG,                                              # stock output
    STOCK,
    ESC4L + EXPECTED.replace("213 days", "214 days"),   # one character different
    ESC4L + EXPECTED + "\nextra line",                  # extra line
    ESC4L,                                              # nothing printed
    "",
    ESC4L + EXPECTED.upper(),
    ESC4L + " " + EXPECTED,                             # leading whitespace still counts
    ESC4L + "bash: uptime: command not found",
    "\x1b[2D" + EXPECTED,                               # cursor movement is kept
    EXPECTED + "\x1b[K",                                # erase is kept
    "\x1b[31m" + EXPECTED + "\x1b[0m",                  # colour is kept
    EXPECTED + "\x08",                                  # backspace is kept
    EXPECTED + "\x07",                                  # bell is kept
    "\x1b[4" + EXPECTED,                                # broken sequence is not a mode sequence
])
def test_genuinely_incorrect_output_still_fails(out):
    assert lab.matches_template(out, TEMPLATE) is False


def test_a_missing_line_of_a_multi_line_template_fails():
    lines = TEMPLATES["w"].rstrip("\n").split("\n")
    assert len(lines) > 1
    assert lab.matches_template(ESC4L + "\n".join(lines[:-1]), TEMPLATES["w"]) is False
    assert lab.matches_template(ESC4L + "\n".join(lines[1:]), TEMPLATES["w"]) is False


@pytest.mark.parametrize("out", [EXPECTED, EXPECTED + "\n", EXPECTED + "   ", EXPECTED + "\r", "\r" + EXPECTED, STOCK,
                                 "", EXPECTED + "\nextra line", EXPECTED.upper(), " " + EXPECTED.strip()])
def test_without_terminal_sequences_the_rule_is_the_old_rule(out):
    assert lab.matches_template(out, TEMPLATE) is old_rule(out)


# ---- the L5.1 per-minute loop ---------------------------------------------------------------------------

class FakeSession:
    """Plays a scripted sequence: each item is an output string, an exception to raise, or DIE (exit before run)."""
    DIE = object()

    def __init__(self, script, *, dies_after_run=None):
        self.script, self.calls, self._alive = list(script), [], True
        self.dies_after_run, self.idle_waits, self.closed = dies_after_run, [], False

    def alive(self):
        if self.script and self.script[0] is self.DIE:
            self.script.pop(0)
            self._alive = False
        return self._alive

    def run(self, command):
        self.calls.append(command)
        item = self.script.pop(0)
        if len(self.calls) == self.dies_after_run:
            self._alive = False
        if isinstance(item, BaseException):
            raise item
        return item

    def read_until_exit(self, timeout):
        self.idle_waits.append(timeout)
        self._alive = False
        return "timed out waiting for input: auto-logout\n"

    def close(self):
        self.closed = True


class Clock:
    def __init__(self):
        self.t, self.sleeps = 1000.0, []

    def sleep(self, s):
        self.sleeps.append(s)
        self.t += s

    def __call__(self):
        return self.t


def activity(session, minutes, clock=None):
    clock = clock or Clock()
    lines = []
    res = lab.liveness_activity(session, TEMPLATE, minutes, sleep=clock.sleep, clock=clock,
                                stamp=lambda: f"T+{clock.t - 1000:.0f}", log=lines.append)
    return res, lines


def test_the_captured_lab_output_now_passes_every_minute():
    res, lines = activity(FakeSession([CAPTURED] * 15), 15)
    assert res["pass"] is True and res["failed_minutes"] == [] and res["minutes_run"] == 15
    assert all(r["pass"] and r["actual"] == CAPTURED for r in res["minutes"])
    assert lines[14] == "[L5.1] minute 15/15 +900s: template matched, ssh alive=True"


def test_all_minutes_matching_pass_and_every_minute_is_recorded():
    clock = Clock()
    res, lines = activity(FakeSession([EXPECTED] * 3), 3, clock)
    assert res["pass"] is True and res["first_failed_minute"] is None and res["failed_minutes"] == []
    assert res["aborted"] is None and res["minutes_run"] == 3 and res["expected"] == EXPECTED
    assert [r["minute"] for r in res["minutes"]] == [1, 2, 3]
    assert clock.sleeps == [60.0, 60.0, 60.0]
    for i, r in enumerate(res["minutes"], 1):
        assert r["pass"] is True and r["ssh_alive"] is True and r["error"] is None and r["actual"] == EXPECTED
        assert r["at"] == f"T+{60 * i}" and r["elapsed_s"] == 60.0 * i and r["command"] == "uptime"
        assert "expected" not in r
    assert lines[1] == "[L5.1] minute 2/3 +120s: template matched, ssh alive=True"


def test_incorrect_output_with_esc_4l_names_the_minute_expected_and_actual_and_the_loop_goes_on():
    res, lines = activity(FakeSession([CAPTURED, WRONG, CAPTURED]), 3)
    assert res["pass"] is False and res["first_failed_minute"] == 2 and res["failed_minutes"] == [2]
    assert res["aborted"] is None and res["minutes_run"] == 3            # a mismatch never stopped the loop
    bad = res["minutes"][1]
    assert bad["minute"] == 2 and bad["at"] == "T+120" and bad["elapsed_s"] == 120.0
    assert bad["expected"] == EXPECTED and bad["actual"] == WRONG
    assert bad["ssh_alive"] is True and bad["error"] is None
    assert bad["first_difference"] == {"line": 1, "expected": EXPECTED, "actual": STOCK}   # as compared
    assert bad["control_sequences"] == [ESC4L] and bad["equal_ignoring_control_sequences"] is False
    assert res["minutes"][2]["pass"] is True
    printed = "\n".join(lines)
    assert "[L5.1] minute 2/3 +120s: FAIL (output differs from the template), ssh alive=True" in lines
    assert f"    expected: {EXPECTED!r}" in lines and f"    actual:   {WRONG!r}" in lines
    assert "\\x1b[4l" in printed and "\x1b" not in printed                # shown escaped, never sent to the terminal
    assert "\\u001b[4l" in json.dumps(bad)                                 # escaped in the JSON report as well


def test_a_kept_sequence_fails_and_the_hint_says_it_would_match_without_it():
    res, lines = activity(FakeSession(["\x1b[2D" + EXPECTED]), 1)
    bad = res["minutes"][0]
    assert res["pass"] is False and bad["pass"] is False                   # the hint never turns into a pass
    assert bad["control_sequences"] == ["\x1b[2D"] and bad["equal_ignoring_control_sequences"] is True
    assert "control sequences: ['\\x1b[2D']; equal without them: True" in "\n".join(lines)


def test_a_timeout_names_the_minute_and_the_error_and_stops_the_loop():
    session = FakeSession([CAPTURED, TimeoutError("pattern b'__CDP_x__' not seen; tail=b'...'"), CAPTURED])
    res, lines = activity(session, 3)
    assert res["pass"] is False and res["first_failed_minute"] == 2 and res["minutes_run"] == 2
    assert res["aborted"] == {"minute": 2, "kind": "timeout"}
    assert session.calls == ["uptime", "uptime"]
    bad = res["minutes"][1]
    assert bad["error"] == {"kind": "timeout", "type": "TimeoutError", "message": "pattern b'__CDP_x__' not seen; tail=b'...'"}
    assert bad["actual"] is None and bad["expected"] == EXPECTED and bad["ssh_alive"] is True
    assert "first_difference" not in bad
    assert "[L5.1] minute 2/3 +120s: FAIL (timeout), ssh alive=True" in lines
    assert "    TimeoutError: pattern b'__CDP_x__' not seen; tail=b'...'" in lines


def test_any_other_exception_is_recorded_with_its_type_and_ssh_state():
    session = FakeSession([OSError(5, "Input/output error")], dies_after_run=1)
    res, lines = activity(session, 4)
    assert res["pass"] is False and res["aborted"] == {"minute": 1, "kind": "exception"} and res["minutes_run"] == 1
    bad = res["minutes"][0]
    assert bad["error"]["type"] == "OSError" and "Input/output error" in bad["error"]["message"]
    assert bad["ssh_alive"] is False
    assert "[L5.1] minute 1/4 +60s: FAIL (exception), ssh alive=False" in lines


def test_an_ssh_process_that_exited_is_reported_at_the_minute_it_is_found_without_sending_a_command():
    session = FakeSession([CAPTURED, FakeSession.DIE])
    res, lines = activity(session, 3)
    assert res["pass"] is False and res["first_failed_minute"] == 2 and res["aborted"] == {"minute": 2, "kind": "ssh_exited"}
    assert session.calls == ["uptime"]                                    # nothing was typed into a dead session
    bad = res["minutes"][1]
    assert bad["ssh_alive"] is False and bad["actual"] is None and bad["error"]["kind"] == "ssh_exited"
    assert "[L5.1] minute 2/3 +120s: FAIL (ssh_exited), ssh alive=False" in lines


def test_ssh_state_after_a_passing_minute_is_recorded():
    res, _ = activity(FakeSession([CAPTURED, CAPTURED], dies_after_run=2), 2)
    assert [r["ssh_alive"] for r in res["minutes"]] == [True, False]


@pytest.mark.parametrize("out", [CAPTURED, WRONG, EXPECTED, STOCK, "", ESC4L + EXPECTED + "\nextra", "\x1b[K" + EXPECTED])
def test_each_minute_passes_exactly_when_matches_template_does(out):
    res, _ = activity(FakeSession([out]), 1)
    assert res["pass"] is lab.matches_template(out, TEMPLATE) and res["minutes"][0]["pass"] is res["pass"]


def test_zero_minutes_behaves_as_before():
    res, _ = activity(FakeSession([]), 0)
    assert res["pass"] is True and res["minutes"] == []


@pytest.mark.parametrize("a, b, diff", [
    (["x"], ["x"], None),
    (["x", "y"], ["x"], {"line": 2, "expected": "y", "actual": None}),
    (["x"], ["x", "z"], {"line": 2, "expected": None, "actual": "z"}),
    (["x", "y"], ["x", "q"], {"line": 2, "expected": "y", "actual": "q"}),
])
def test_first_difference(a, b, diff):
    assert lab.first_difference(a, b) == diff


def test_control_sequences_finds_csi_two_byte_escapes_and_c0_characters_once_each():
    assert lab.control_sequences("\x1b[4lA\x1b[4l\x1b[0;31mB\x1bc\x07\tC\n") == ["\x1b[4l", "\x1b[0;31m", "\x1bc", "\x07"]
    assert lab.control_sequences("\x1b7x\x1b8") == ["\x1b7", "\x1b8"]
    assert lab.control_sequences(EXPECTED) == []


# ---- shared stand-ins for the subcommands ---------------------------------------------------------------

def patch_common(monkeypatch, tmp_path, submit):
    monkeypatch.setattr(lab, "read_env", lambda: {})
    monkeypatch.setattr(lab, "credentials", lambda: ("u", "p"))
    ctrl = SimpleNamespace(audit=SimpleNamespace(records=[]))
    adapter = SimpleNamespace(health=lambda force=False: {})
    status = SimpleNamespace(set=lambda sid, st: None)
    monkeypatch.setattr(lab, "make_controller", lambda env, sessions: (None, adapter, status, ctrl))
    monkeypatch.setattr(lab, "submit", submit)
    monkeypatch.setattr(lab.time, "sleep", lambda s: None)
    monkeypatch.setattr(lab, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(lab, "EVIDENCE", tmp_path / "evidence.json")
    monkeypatch.setattr(lab, "ROOT", tmp_path)


def read_results(tmp_path, section):
    evidence = json.loads((tmp_path / "evidence.json").read_text())[section]
    report = json.loads((tmp_path / "reports" / f"cowrie_lab_{section}.json").read_text())
    return evidence, {c["id"]: c for c in evidence["checks"]}, {i["id"]: i for i in report["items"]}


# ---- cmd_sessions: the L3.G and L3.S.G template checks ---------------------------------------------------

class Honeypot:
    """Stand-in Cowrie shell: every output starts with ESC[4l, as in the real lab capture, and has no trailing
    newline, as SshSession.run returns it.

    PROFILE_G (action 8) makes the six G commands print their templates in that session; SAFE_BASELINE (1) and
    PROFILE_A (2) restore stock output. The flags inject genuinely incorrect behaviour.
    """

    # the terminal output the real lab run captured for `wget &` (reports/phase13/cowrie_lab_sessions.json)
    B6_TERMINAL = {"S1": "-bash: wget: command not found", "S2": ""}

    def __init__(self, *, g_prints_templates=True, s2_leaks=False, safe_clears=True, failed=(("S1", "wget &"),),
                 unlogged=()):
        self.g_prints_templates, self.s2_leaks, self.safe_clears = g_prints_templates, s2_leaks, safe_clears
        self.shows, self.closed, self.events = {}, set(), {}
        self.failed, self.unlogged = set(failed), set(unlogged)    # (sid, input) pairs: failed event / no input event

    def log(self, sid, eventid, command):
        self.events.setdefault(sid, []).append({"eventid": eventid, "input": command, "session": sid})

    def output(self, sid, command):
        if (sid, command) not in self.unlogged:
            self.log(sid, "cowrie.command.input", command)
        if (sid, command) in self.failed:
            self.log(sid, "cowrie.command.failed", command)
        if command == lab.B6_COMMAND:
            return ESC4L + self.B6_TERMINAL[sid]
        name = command.split()[0]
        shows = self.shows.get(sid, False) or (sid == "S2" and self.s2_leaks)
        return ESC4L + (TEMPLATES[name] if shows and name in TEMPLATES else f"stock output of {command}").rstrip("\n")

    def submit(self, ctrl, sid, action_id):
        if sid in self.closed:
            return SimpleNamespace(status="expired", result_code="session_not_found")
        if action_id == 8:
            self.shows[sid] = self.g_prints_templates
        elif action_id == 2 or (action_id == 1 and self.safe_clears):
            self.shows[sid] = False
        return SimpleNamespace(status="applied", result_code="applied")


class HoneypotSession:
    def __init__(self, hp, sid):
        self.hp, self.sid = hp, sid

    def run(self, command):
        return self.hp.output(self.sid, command)

    def close(self):
        self.hp.closed.add(self.sid)


@pytest.fixture
def sessions_run(monkeypatch, tmp_path):
    def run(**flags):
        hp = Honeypot(**flags)
        patch_common(monkeypatch, tmp_path, hp.submit)
        opened = iter([(HoneypotSession(hp, "S1"), "S1"), (HoneypotSession(hp, "S2"), "S2")])
        monkeypatch.setattr(lab, "open_session", lambda u, p: next(opened))
        monkeypatch.setattr(lab, "find_session_id", lambda marker, timeout=10.0: "S3")
        monkeypatch.setattr(lab, "SshSession", lambda user, password, command=None: SimpleNamespace(
            read_until_exit=lambda timeout: hp.output("S3", "uptime")))
        monkeypatch.setattr(lab, "log_events", lambda sid: list(hp.events.get(sid, [])))
        lab.cmd_sessions(argparse.Namespace())
        summary, ev, _ = read_results(tmp_path, "sessions")
        report = json.loads((tmp_path / "reports" / "cowrie_lab_sessions.json").read_text())
        return SimpleNamespace(ev=ev, summary=summary, report=report, hp=hp)
    return run


G_IDS = [f"L3.G.{c}" for c in lab.G_COMMANDS] + ["L3.G.args"]


def test_l3_g_checks_pass_when_cowrie_prints_the_templates_behind_esc_4l(sessions_run):
    ev = sessions_run().ev
    assert {cid: ev[cid]["pass"] for cid in G_IDS} == {cid: True for cid in G_IDS}
    assert ev["L3.G0"]["pass"] and ev["L3.G.S2"]["pass"] and ev["L3.S.G"]["pass"]


def test_l3_g_checks_fail_when_profile_g_output_is_genuinely_wrong(sessions_run):
    ev = sessions_run(g_prints_templates=False).ev
    assert {cid: ev[cid]["pass"] for cid in G_IDS} == {cid: False for cid in G_IDS}


def test_l3_g_s2_fails_when_the_other_session_shows_the_templates(sessions_run):
    ev = sessions_run(s2_leaks=True).ev
    assert ev["L3.G.S2"]["pass"] is False                                 # vacuous before: ESC[4l made "!=" always true
    assert all(ev[cid]["pass"] for cid in G_IDS)


def test_l3_s_g_fails_when_safe_baseline_leaves_the_templates_in_place(sessions_run):
    ev = sessions_run(safe_clears=False).ev
    assert ev["L3.S.G"]["pass"] is False                                  # vacuous before, for the same reason
    assert all(ev[cid]["pass"] for cid in G_IDS) and ev["L3.G.S2"]["pass"]


# ---- B6: `wget &` judged from exact JSONL events --------------------------------------------------------

def ev(eventid, command, session="sid"):
    return {"eventid": f"cowrie.command.{eventid}", "input": command, "session": session}


S1_OK = [ev("input", "wget &"), ev("failed", "wget &")]
S2_OK = [ev("input", "wget &")]


def test_b6_passes_with_s1_input_and_failed_and_s2_input_without_failed():
    assert lab.b6_event_evidence(S1_OK, S2_OK) == {"s1_input": True, "s1_failed": True, "s2_input": True,
                                                   "s2_failed": False, "pass": True}


def test_b6_fails_without_the_s1_failed_event():
    res = lab.b6_event_evidence([ev("input", "wget &")], S2_OK)
    assert res["pass"] is False and res["s1_failed"] is False and res["s1_input"] is True


def test_b6_fails_without_the_s1_input_event():
    res = lab.b6_event_evidence([ev("failed", "wget &")], S2_OK)
    assert res["pass"] is False and res["s1_input"] is False


def test_b6_fails_without_the_s2_input_event():
    res = lab.b6_event_evidence(S1_OK, [])
    assert res["pass"] is False and res["s2_input"] is False and res["s2_failed"] is False


def test_b6_fails_when_s2_has_a_failed_event():
    res = lab.b6_event_evidence(S1_OK, S2_OK + [ev("failed", "wget &")])
    assert res["pass"] is False and res["s2_failed"] is True


@pytest.mark.parametrize("other", ["wget", "wget &&", "wget & ", " wget &", "wget  &", "nohup wget &", "true; wget &",
                                   "/usr/bin/wget &", "WGET &", "wget &; true", "curl &"])
def test_events_for_other_commands_never_satisfy_the_exact_match(other):
    res = lab.b6_event_evidence([ev("input", other), ev("failed", other)], [ev("input", other)])
    assert res == {"s1_input": False, "s1_failed": False, "s2_input": False, "s2_failed": False, "pass": False}
    # ... and a failed event for another command in S2 does not count against B6 either
    assert lab.b6_event_evidence(S1_OK, S2_OK + [ev("failed", other)])["pass"] is True


def test_only_the_named_event_ids_count():
    s1 = [ev("input", "wget &"), ev("success", "wget &"), {"eventid": "cowrie.command.failed", "message": "wget &"}]
    res = lab.b6_event_evidence(s1, [ev("input", "wget &")])
    assert res["s1_failed"] is False and res["pass"] is False
    assert lab.b6_event_evidence([{"input": "wget &"}, {}], S2_OK)["s1_input"] is False


def test_the_events_of_the_real_lab_run_shape_pass():
    """Field layout of the 15:21 lab run's records (reports/phase13 run; message text as Cowrie writes it)."""
    s1 = [{"eventid": "cowrie.command.input", "input": "wget &", "message": "CMD: wget &", "session": "5393ad688133"},
          {"eventid": "cowrie.command.failed", "input": "wget &", "message": "Command not found: wget &",
           "session": "5393ad688133"}]
    s2 = [{"eventid": "cowrie.command.input", "input": "wget &", "message": "CMD: wget &", "session": "194acb4e4875"},
          {"eventid": "cowrie.command.success", "input": "wget", "message": "Command found: wget", "session": "194acb4e4875"}]
    assert lab.b6_event_evidence(s1, s2)["pass"] is True


B_IDS = {f"B{i}" for i in range(1, 15)}


def test_cmd_sessions_adds_b6_exactly_once_from_events_and_keeps_every_other_b_check(sessions_run):
    r = sessions_run()
    checks = r.summary["checks"]
    b6 = [c for c in checks if c["id"] == "B6"]
    assert len(b6) == 1 and [i["id"] for i in r.report["items"]].count("B6") == 1
    assert b6[0]["pass"] is True
    assert b6[0]["check"] == ("'wget &' is rejected by SAFE_BASELINE in S1 and is not rejected by stock Cowrie in S2 "
                              "(JSONL event evidence)")
    assert {k: b6[0][k] for k in ("s1_input", "s1_failed", "s2_input", "s2_failed")} == {
        "s1_input": True, "s1_failed": True, "s2_input": True, "s2_failed": False}
    assert "download" not in b6[0]["check"] and "runs" not in b6[0]["check"]
    # wget & is still sent to both sessions and kept in raw.bypass
    bypass = r.report["raw"]["bypass"]
    assert [b for b in bypass if b["id"] == "B6"] == [{"id": "B6", "command": "wget &", "S1": ESC4L + Honeypot.B6_TERMINAL["S1"],
                                                       "S2": ESC4L}]
    assert [e["input"] for e in r.hp.events["S1"] + r.hp.events["S2"]].count("wget &") == 3      # 2 inputs + S1 failed
    # every other bypass command still gets its own terminal-signature check, one per command
    others = [b["id"] for b in bypass if b["id"] not in ("B6", "B14")]
    assert sorted(c["id"] for c in checks if c["id"] in B_IDS - {"B6", "B14"}) == sorted(others)
    assert all(c["check"].endswith("suppressed in S1 (SAFE_BASELINE), runs in S2 (stock)")
               for c in checks if c["id"] in B_IDS - {"B6", "B14"})
    assert [c["id"] for c in checks].count("B14") == 2
    assert [c["id"] for c in checks][-4:] == ["B6", "L7.jsonl.input", "L7.jsonl.failed", "L7.jsonl.closed"]


def test_cmd_sessions_raw_report_has_a_b6_evidence_object(sessions_run):
    r = sessions_run()
    b6 = r.report["raw"]["B6_evidence"]
    assert b6["command"] == "wget &" and b6["pass"] is True
    assert b6["observations"] == {"s1_input": True, "s1_failed": True, "s2_input": True, "s2_failed": False}
    assert b6["terminal"] == {"S1": ESC4L + "-bash: wget: command not found", "S2": ESC4L}
    assert "not evidence of any download or network connection" in b6["basis"]
    assert "B6_evidence" not in json.dumps(r.summary) and "command not found" not in json.dumps(r.summary)


@pytest.mark.parametrize("flags, failing", [
    ({"failed": ()}, "s1_failed"),                                        # S1 not rejected
    ({"unlogged": (("S2", "wget &"),)}, "s2_input"),                      # S2 input missing
    ({"failed": (("S1", "wget &"), ("S2", "wget &"))}, "s2_failed"),      # S2 rejected too
    ({"unlogged": (("S1", "wget &"),)}, "s1_input"),                      # S1 input missing
])
def test_cmd_sessions_b6_fails_on_wrong_event_evidence(sessions_run, flags, failing):
    r = sessions_run(**flags)
    (b6,) = [c for c in r.summary["checks"] if c["id"] == "B6"]
    assert b6["pass"] is False and b6[failing] is (failing == "s2_failed")
    assert r.report["raw"]["B6_evidence"]["pass"] is False


def test_cmd_sessions_b6_ignores_terminal_output(sessions_run, monkeypatch):
    """With the lab's terminal outputs swapped (stock usage line in S2), B6 still follows the events only."""
    monkeypatch.setattr(Honeypot, "B6_TERMINAL", {"S1": "", "S2": "Usage: wget [OPTION]... [URL]..."})
    assert [c for c in sessions_run().summary["checks"] if c["id"] == "B6"][0]["pass"] is True
    assert [c for c in sessions_run(failed=()).summary["checks"] if c["id"] == "B6"][0]["pass"] is False


# ---- cmd_liveness end to end ---------------------------------------------------------------------------

@pytest.fixture
def harness(monkeypatch, tmp_path):
    """cmd_liveness with a fake session/controller; writes the report and evidence under tmp_path."""
    state = SimpleNamespace(session=None, submits=[])

    def run(script, minutes=3, **kw):
        state.session = FakeSession(script, **kw)

        def submit(ctrl, sid, action_id):
            state.submits.append(action_id)
            if action_id == 8:
                return SimpleNamespace(status="applied", result_code="applied")
            gone = not state.session._alive
            return SimpleNamespace(status="expired" if gone else "applied",
                                   result_code="session_not_found" if gone else "applied")
        patch_common(monkeypatch, tmp_path, submit)
        monkeypatch.setattr(lab, "open_session", lambda u, p: (state.session, "sid0001"))
        rc = lab.cmd_liveness(argparse.Namespace(minutes=minutes, idle_wait=240.0))
        summary, ev, rep = read_results(tmp_path, "liveness")
        return rc, ev, rep, summary

    state.run = run
    return state


def test_cmd_liveness_with_the_captured_lab_output_passes_all_four_checks(harness):
    rc, ev, rep, summary = harness.run([CAPTURED] * 15, minutes=15)
    assert rc == 0 and summary["passed"] == 4 and summary["failed"] == 0
    assert ev["L5.1"]["pass"] and ev["L5.1"]["first_failed_minute"] is None and ev["L5.1"]["minutes_run"] == 15
    assert ev["L5.2"]["pass"] and ev["L5.3"]["pass"]
    assert harness.session.idle_waits == [240.0] and harness.submits == [8, 1] and harness.session.closed


def test_cmd_liveness_incorrect_output_fails_l5_1_keeps_l5_2_and_l5_3_and_keeps_raw_text_out_of_the_evidence(harness):
    rc, ev, rep, summary = harness.run([CAPTURED, WRONG, CAPTURED])
    assert rc == 1 and summary["passed"] == 3 and summary["failed"] == 1
    assert ev["L5.1"]["pass"] is False and ev["L5.1"]["first_failed_minute"] == 2 and ev["L5.1"]["failed_minutes"] == [2]
    assert ev["L5.1"]["aborted"] is None
    assert ev["L5.2"]["pass"] and ev["L5.3"]["pass"]                      # evaluated exactly as before
    assert "raw" not in ev["L5.1"]
    evidence_text = json.dumps(summary)
    assert "load average" not in evidence_text and "\\u001b" not in evidence_text
    minute2 = rep["L5.1"]["raw"]["minutes"][1]                           # the git-ignored report has the detail
    assert minute2["actual"] == WRONG and minute2["expected"] == EXPECTED and minute2["control_sequences"] == [ESC4L]


def test_cmd_liveness_abort_fails_l5_1_and_never_passes_l5_2_or_l5_3(harness):
    rc, ev, rep, summary = harness.run([CAPTURED, TimeoutError("pattern not seen")])
    assert rc == 1 and summary["passed"] == 1 and summary["failed"] == 3
    assert ev["L5.1"]["aborted"] == {"minute": 2, "kind": "timeout"} and ev["L5.1"]["minutes_run"] == 2
    for cid in ("L5.2", "L5.3"):
        assert ev[cid]["pass"] is False
        assert ev[cid]["not_evaluated"] == "not evaluated: the activity phase stopped at minute 2 (timeout)"
    assert harness.session.idle_waits == [] and harness.submits == [8] and harness.session.closed
    assert rep["L5.1"]["raw"]["minutes"][1]["error"]["type"] == "TimeoutError"


def test_cmd_liveness_l5_2_still_fails_when_the_idle_wait_does_not_close_the_session(harness, monkeypatch):
    monkeypatch.setattr(FakeSession, "read_until_exit", lambda self, timeout: (self.idle_waits.append(timeout), "")[1])
    rc, ev, rep, summary = harness.run([CAPTURED] * 2, minutes=2)
    assert rc == 1 and ev["L5.1"]["pass"] and ev["L5.2"]["pass"] is False and ev["L5.3"]["pass"] is False
