"""Phase 13 v2: the owner-run lab tool scripts/phase13v2/deception_lab_test.py (OT-09, T09-v2). [IMPL]

Nothing here touches the lab: transcripts, events and counter captures are synthetic. The tests check the CLI that
OT-09 names, the self-containment needed to copy the file to Kali, the safety of every probe address, and each
evaluator (per profile, isolation, egress, Kali import) on passing and failing inputs. The evaluators' expectations
were also rehearsed against the real Cowrie 3.1.5 classes (scripts/phase13v2/lab_rehearsal.py)."""
import ast
import importlib.util
import ipaddress
import json
import re
import sys
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
SCRIPT = ROOT / "scripts" / "phase13v2" / "deception_lab_test.py"


def load():
    spec = importlib.util.spec_from_file_location("phase13v2_lab_under_test", SCRIPT)
    mod = importlib.util.module_from_spec(spec)
    spec.loader.exec_module(mod)
    return mod


lab = load()
SID = "abcdef123456"
DID = "12345678-1234-4123-8123-123456789abc"


def ev(eventid, **f):
    base = {"eventid": eventid, "session": SID, "src_ip": "198.51.100.77", "extension_version": lab.EXTENSION_VERSION,
            "profile": "PROFILE_A", "decision_id": None}
    base.update(f)
    return base


def applied(profile):
    return {"status": 200, "decision_id": DID, "active_profile": profile}


def applied_event(profile):
    return ev("cdp.deception.profile_applied", profile=profile, decision_id=DID, previous_profile="PROFILE_A",
              action_id=lab.ACTION_FOR[profile])


def test_the_cli_is_exactly_what_ot09_names():
    text = (ROOT / "docs" / "OWNER_TASKS.md").read_text()
    for usage in ("deception_lab_test.py vm-actions", "deception_lab_test.py isolation",
                  "deception_lab_test.py kali --out", "deception_lab_test.py import-kali",
                  "deception_lab_test.py egress"):
        assert usage in text, usage
    for argv in (["vm-actions", "--help"], ["isolation", "--help"], ["egress", "--help"], ["kali", "--help"],
                 ["import-kali", "--help"]):
        with pytest.raises(SystemExit) as e:
            lab.main(argv)
        assert e.value.code == 0


def test_the_tool_is_one_standard_library_file():
    tree = ast.parse(SCRIPT.read_text())
    mods = {(n.module if isinstance(n, ast.ImportFrom) else a.name).split(".")[0]
            for n in ast.walk(tree) if isinstance(n, (ast.Import, ast.ImportFrom))
            for a in (n.names if isinstance(n, ast.Import) else [n])}
    assert mods - {"__future__"} <= set(sys.stdlib_module_names)


def test_every_probe_address_is_a_documentation_address():
    text = json.dumps(lab.PROBES) + json.dumps(lab.NET_BATTERY) + "203.0.113.30"
    docs = [ipaddress.ip_network(n) for n in ("192.0.2.0/24", "198.51.100.0/24", "203.0.113.0/24")]
    addrs = re.findall(r"\b\d{1,3}(?:\.\d{1,3}){3}\b", text)
    assert addrs and all(any(ipaddress.ip_address(a) in n for n in docs) for a in addrs)
    assert set(lab.PROBES) == set(lab.PROFILES)


def test_the_timing_pattern_matches_the_output_line_through_cowries_mode_sequences():
    pat = lab.output_line_pattern("cdp-u0")
    stream = b"\x1b[4hroot@svr04:~# echo cdp-u0\r\n\x1b[4lcdp-u0\r\n\x1b[4hroot@svr04:~# "
    m = pat.search(stream)
    assert m and stream[:m.end()].endswith(b"cdp-u0\r\n") and b"echo" not in stream[m.start():m.end()]
    assert pat.search(b"root@svr04:~# echo cdp-u0\r\ncdp-u0\r\n")                 # without mode sequences too
    assert not pat.search(b"root@svr04:~# echo cdp-u0\r\n")                      # the echoed command alone
    assert not pat.search(b"\ncdp-u01\r\n")


def test_rc_and_event_helpers():
    assert lab.rc_of("x\nrc=4\n") == 4 and lab.rc_of("rc=1\nrc=127") == 127 and lab.rc_of("none") is None
    events = [ev("cdp.deception.net_blocked"), ev("cowrie.command.input")]
    assert len(lab.cdp_events(events)) == 1 and lab.cdp_events(events, "cdp.deception.friction") == []


def test_a_passing_profile_g_run():
    p = "PROFILE_G"
    before = {"uptime": "12:00:00  up 3 days,  1 user,  load average: 0.00, 0.00, 0.00", "ps aux": "init [2]",
              "systemctl status nginx": "-bash: systemctl: command not found"}
    after = {"uptime": "load average: 0.62, 0.55, 0.49", "ps aux": "/usr/sbin/mariadbd",
             "systemctl status nginx": "* nginx.service - A high performance web server"}
    events = [applied_event(p), ev("cdp.deception.template_served", profile=p, template_id="g_uptime"),
              ev("cdp.deception.template_served", profile=p, template_id="g_ps_aux"),
              ev("cdp.deception.inconsistency", profile=p, command_class="uptime", previous_profile="PROFILE_A")]
    chk = lab.evaluate_profile(p, SID, before, after, applied(p), events)
    assert chk.ok, chk.summary()


def test_a_profile_fails_on_a_wrong_identity_a_transfer_or_a_missing_change():
    p = "SAFE_BASELINE"
    cmd = lab.PROBES[p][0]
    good_before = {cmd: "failed: Network is unreachable.\nrc=4", lab.PROBES[p][1]: "rc=0"}
    good_after = {cmd: "-bash: wget: command not found\nrc=127", lab.PROBES[p][1]: "rc=0"}
    events = [applied_event(p), ev("cdp.deception.net_blocked", profile=p, mode="deny", tool="wget", host=None)]
    assert lab.evaluate_profile(p, SID, good_before, good_after, applied(p), events).ok
    spoofed = events + [ev("cdp.deception.net_blocked", session="other", mode="deny")]
    assert not lab.evaluate_profile(p, SID, good_before, good_after, applied(p), spoofed).ok
    transfer = events + [ev("cowrie.session.file_download")]
    assert not lab.evaluate_profile(p, SID, good_before, good_after, applied(p), transfer).ok
    unchanged = dict(good_after, **{cmd: good_before[cmd]})
    assert not lab.evaluate_profile(p, SID, good_before, unchanged, applied(p), events).ok
    assert not lab.evaluate_profile(p, SID, good_before, good_after, {"status": 422}, events).ok


def delay(p, ms):
    return ev("cdp.deception.delay_applied", profile=p, delay_ms=ms, budget_left_ms=1, budget_exhausted=False)


def typed(text):
    return ev("cowrie.command.input", input=text)


def profile_c_events(markers_run=True):
    """A PROFILE_C session after the apply: each probe, the marker typed after it, then the three timed echoes."""
    p = "PROFILE_C"
    out = [typed("echo __CDP_0123456789__"), applied_event(p)]           # a marker before the apply never counts
    for i, cmd in enumerate(lab.PROBES[p]):
        out += [typed(cmd), delay(p, 700 + 100 * i)]
        if markers_run:
            out += [typed(f"echo __CDP_{i:010x}__"), delay(p, 600)]
    for i in range(lab.TIMED_PROBES):
        out += [typed(f"echo cdp-u{i}"), delay(p, 900)]
    return out


def test_profile_c_needs_bounded_delays_slower_answers_and_kept_type_ahead():
    p = "PROFILE_C"
    out = {c: c.split()[-1] for c in lab.PROBES[p]}
    events = profile_c_events()
    timings = {"before": [0.02, 0.03, 0.02], "after": [0.8, 1.6, 0.9]}
    chk = lab.evaluate_profile(p, SID, out, out, applied(p), events, timings)
    assert chk.ok, chk.summary()
    assert len(chk.items) == 9
    assert not lab.evaluate_profile(p, SID, out, out, applied(p), events + [delay(p, 2500)], timings).ok
    assert not lab.evaluate_profile(p, SID, out, out, applied(p), events, {"before": [0.9], "after": [0.6]}).ok
    # OT-09 run 1: the markers typed during the delays were echoed but never ran, so 6 delays and no marker inputs
    lost = lab.evaluate_profile(p, SID, out, dict.fromkeys(out, ""), applied(p), profile_c_events(False), timings)
    failed = {i["id"] for i in lost.items if not i["pass"]}
    assert failed == {"PROFILE_C.count", "PROFILE_C.typeahead", "PROFILE_C.output"}


STOCK_RUN = (b"\x1b[4hroot@svr04:~# echo cdp-c1\r\n\x1b[4lcdp-c1\r\n\x1b[4hroot@svr04:~# echo __CDP_0123456789__\r\n"
             b"\x1b[4l__CDP_0123456789__\r\n\x1b[4hroot@svr04:~# ")
# PROFILE_C with the D-242 fix: the typed-ahead marker is echoed at once, runs after the delayed echo, no prompt between
TYPEAHEAD_RUN = (b"\x1b[4hroot@svr04:~# echo cdp-c1\r\necho __CDP_0123456789__\r\n\x1b[4lcdp-c1\r\n"
                 b"\x1b[4l__CDP_0123456789__\r\n\x1b[4hroot@svr04:~# ")
# OT-09 run 1 (8d704c66): the marker was echoed but never ran; the old parser returned '' for every probe
RUN1_LOST = b"\x1b[4hroot@svr04:~# echo cdp-c1\r\necho __CDP_0123456789__\r\n\x1b[4lcdp-c1\r\n\x1b[4hroot@svr04:~# "


def test_run_output_parsing_handles_type_ahead_and_refuses_a_lost_marker():
    marker = "__CDP_0123456789__"
    done = lab.run_done_pattern(marker)
    for stream in (STOCK_RUN, TYPEAHEAD_RUN):
        assert done.search(stream)
        assert lab.parse_run_output(stream, "echo cdp-c1", marker) == "cdp-c1"
    assert not done.search(RUN1_LOST)                       # run() now times out instead of returning ''
    with pytest.raises(ValueError):
        lab.parse_run_output(RUN1_LOST, "echo cdp-c1", marker)
    multi = STOCK_RUN.replace(b"cdp-c1\r\n\x1b[4h", b"line one\r\nline two\r\n\x1b[4h", 1)
    assert lab.parse_run_output(multi, "echo cdp-c1", marker) == "line one\nline two"
    assert lab.RUN_MARKER.fullmatch("echo " + marker) and not lab.RUN_MARKER.fullmatch("echo CDP-ID-0123456789ab")


def test_isolation_evaluator():
    out1 = {"uptime": "load average: 0.62", "ls /root/.aws": "credentials", "wget http://203.0.113.30/i": "unreachable"}
    out2 = {"uptime": "load average: 0.00", "ls /root/.aws": "No such file or directory",
            "wget http://203.0.113.30/i": "-bash: wget: command not found"}
    ev1 = [ev("cdp.deception.template_served", session="s1")]
    ev2 = [ev("cdp.deception.net_blocked", session="s2")]
    assert lab.evaluate_isolation("s1", "s2", out1, out2, ev1, ev2).ok
    assert not lab.evaluate_isolation("s1", "s2", out1, dict(out2, uptime="load average: 0.62"), ev1, ev2).ok
    assert not lab.evaluate_isolation("s1", "s2", out1, out2, ev1, ev2 + [ev("cdp.deception.template_served",
                                                                              session="s2")]).ok


EGRESS_BEFORE = ("       0        0 DROP       0    --  *      *       172.28.0.10         !172.28.0.0/24        "
                 "ctstate NEW /* cdp-cowrie-egress */\n")


def test_egress_counters():
    assert lab.parse_egress(EGRESS_BEFORE) == [(0, 0, "DROP", EGRESS_BEFORE.strip())]
    assert lab.evaluate_egress(EGRESS_BEFORE, EGRESS_BEFORE).ok
    after = EGRESS_BEFORE.replace("       0        0 DROP", "       3      180 DROP")
    chk = lab.evaluate_egress(EGRESS_BEFORE, after)
    assert not chk.ok and chk.items[-1]["packets"] == 3
    assert not lab.evaluate_egress("", "").ok                                    # no rule: never a pass


# The firewall executor's inbound rule (deploy/firewall-executor, D-035) names Cowrie only as the DESTINATION.
EXECUTOR_RULE = ("       5      300 DROP       6    --  *      *       0.0.0.0/0            172.28.0.10          "
                 "tcp dpt:2222 match-set cdp_blocked src\n")
CHAIN_HEADER = ("Chain DOCKER-USER (1 references)\n"
                "    pkts      bytes target     prot opt in     out     source               destination\n")
CHAIN_TAIL = "       9      900 RETURN     0    --  *      *       0.0.0.0/0            0.0.0.0/0\n"


def test_egress_counts_only_rules_whose_source_is_cowrie():
    full = CHAIN_HEADER + EGRESS_BEFORE + EXECUTOR_RULE + CHAIN_TAIL               # a whole-chain capture
    assert lab.parse_egress(full) == [(0, 0, "DROP", EGRESS_BEFORE.strip())]
    assert lab.evaluate_egress(full, full).ok
    # inbound drops of attacker packets while the egress counter stays at 0: still 0 outbound packets
    busy = full.replace("       5      300 DROP", "      12      720 DROP")
    chk = lab.evaluate_egress(full, busy)
    assert chk.ok and chk.items[-1]["packets"] == 0
    # without the D-177 egress rule, the executor's rule must not stand in for it
    only_executor = CHAIN_HEADER + EXECUTOR_RULE + CHAIN_TAIL
    assert lab.parse_egress(only_executor) == []
    assert not lab.evaluate_egress(only_executor, only_executor).ok
    # a /32 source spelling is still Cowrie; a neighbour address is not
    assert len(lab.parse_egress(EGRESS_BEFORE.replace("172.28.0.10 ", "172.28.0.10/32 "))) == 1
    assert lab.parse_egress(EGRESS_BEFORE.replace("172.28.0.10 ", "172.28.0.100")) == []


def test_kali_checks_and_import():
    transcript = {}
    for cmd in lab.NET_BATTERY:
        tool = cmd.split()[0]
        transcript[cmd] = {"wget": "rc=4", "curl": "rc=7", "nc": "rc=1", "tftp": "rc=1", "ftpget": "rc=1",
                           "/usr/bin/../bin/wget": "rc=4"}[tool]
    checks = lab.kali_session_checks(transcript)
    assert len(checks) == len(lab.NET_BATTERY) and all(ok for _, _, ok in checks)
    assert not all(ok for _, _, ok in lab.kali_session_checks(dict(transcript, **{lab.NET_BATTERY[0]: "rc=127"})))
    kali = {"probes": [{"id": c, "check": d, "pass": ok} for c, d, ok in checks], "markers": ["CDP-KALI-0123456789ab"]}
    events = [ev("cdp.deception.net_blocked", mode="offline", session="kali1") for _ in lab.NET_BATTERY]
    assert lab.evaluate_import(kali, {"CDP-KALI-0123456789ab": events}).ok
    assert not lab.evaluate_import(kali, {"CDP-KALI-0123456789ab": []}).ok
    assert not lab.evaluate_import(kali, {"CDP-KALI-0123456789ab": events + [ev("cowrie.session.file_download",
                                                                                session="kali1")]}).ok


def test_save_writes_pass_fail_only_and_tracks_the_overall_verdict(tmp_path, monkeypatch):
    monkeypatch.setattr(lab, "EVIDENCE", tmp_path / "docs" / "phase13v2_lab.json")
    monkeypatch.setattr(lab, "REPORTS", tmp_path / "reports")
    monkeypatch.setattr(lab, "ROOT", tmp_path)
    chk = lab.Checks("PROFILE_A")
    chk.add("x", "ok", True)
    assert lab.save("vm-actions", [chk], {"transcript": "secret-free raw"}) == 0
    data = json.loads(lab.EVIDENCE.read_text())
    assert data["profiles"] == {"PROFILE_A": {"pass": True, "passed": 1, "total": 1}}
    assert data["overall"] == {"complete": False, "pass": False} and "secret-free raw" not in json.dumps(data)
    assert (tmp_path / "reports" / "deception_lab_vm-actions.json").is_file()
    for section in ("isolation", "kali", "egress"):
        c = lab.Checks(section)
        c.add("y", "ok", True)
        lab.save(section, [c], {})
    assert json.loads(lab.EVIDENCE.read_text())["overall"] == {"complete": True, "pass": True}
    bad = lab.Checks("egress")
    bad.add("z", "no", False)
    assert lab.save("egress", [bad], {}) == 1
    assert json.loads(lab.EVIDENCE.read_text())["overall"]["pass"] is False


def test_credentials_and_extension_configuration(tmp_path, monkeypatch):
    db = tmp_path / "userdb.txt"
    db.write_text("# comment\nroot:x:!root\nroot:x:*\n")
    monkeypatch.setattr(lab, "USERDB", db)
    user, pw = lab.credentials()
    assert user == "root" and pw.startswith("cdp-lab-")
    db.write_text("admin:x:s3cr3t\n")
    assert lab.credentials() == ("admin", "s3cr3t")
    with pytest.raises(SystemExit):
        lab.Extension({"CDP_CONTROL_URL": "http://172.28.0.10:2224", "CDP_CONTROL_TOKEN": "short"})
    with pytest.raises(SystemExit):
        lab.Extension({"CDP_CONTROL_URL": "https://x/path", "CDP_CONTROL_TOKEN": "t" * 40})
    ext = lab.Extension({"CDP_CONTROL_TOKEN": "t" * 40})
    assert (ext.host, ext.port) == ("172.28.0.10", 2224)
