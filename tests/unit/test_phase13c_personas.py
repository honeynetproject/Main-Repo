"""Phase 13C: the persona library cdp-personas-v2 (D-311). [IMPL] Standard library only; runs in both venvs."""
from __future__ import annotations

import ast
import re
import sys
from collections import Counter
from pathlib import Path

import pytest

ROOT = Path(__file__).resolve().parents[2]
sys.path.insert(0, str(ROOT / "scripts" / "phase13c"))
import personas as P  # noqa: E402


def drive(persona, answer=lambda step: ("", 10.0)):
    """Run a persona to its end against a scripted honeypot; returns the typed lines."""
    out, step = [], persona.start()
    while step.kind != "exit":
        out.append((step.kind, step.text))
        step = persona.feed(*answer(step))
    return out


def test_library_file_is_self_contained_standard_library():
    tree = ast.parse((ROOT / "scripts/phase13c/personas.py").read_text())
    mods = {a.name.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.Import) for a in n.names}
    mods |= {n.module.split(".")[0] for n in ast.walk(tree) if isinstance(n, ast.ImportFrom) and n.module}
    assert mods <= {"__future__", "argparse", "hashlib", "json", "random", "re", "sys", "dataclasses", "typing"}


def test_summary_names_all_families_controls_and_the_file_hash():
    s = P.summary()
    assert set(s["families"]) == set(P.FAMILIES) == {f"P{i}" for i in range(1, 8)}
    assert s["non_reactive_controls"] == ["P2", "P7"] and s["deception_averse"] == ["P5"]
    assert re.fullmatch(r"[0-9a-f]{64}", s["sha256"]) and sum(P.MIX.values()) == 100


@pytest.mark.parametrize("family", P.FAMILIES)
def test_a_persona_is_deterministic(family):
    a, b = P.Persona(family, 7, "val"), P.Persona(family, 7, "val")
    assert a.params == b.params and drive(a) == drive(b) and a.trace == b.trace


def test_seed_sets_are_disjoint_and_prefix_stable_with_an_exact_mix():
    sets = {s: {seed for _f, seed, _j in P.instances(s, 400)} for s in P.SPLITS}
    for x in P.SPLITS:
        for y in P.SPLITS:
            if x < y:
                assert not sets[x] & sets[y]
    assert P.instances("train", 60)[:20] == P.instances("train", 20)
    assert P.instances("val", 30, start=10) == P.instances("val", 40)[10:]
    mix = Counter(f for f, _s, _j in P.instances("heldout", 200))
    assert {f: mix[f] * 100 // 200 for f in P.FAMILIES} == P.MIX


def test_heldout_parameters_lie_outside_the_training_ranges():
    for f in P.FAMILIES:
        tr, ho = P.Persona(f, 3, "train").params, P.Persona(f, 3, "heldout").params
        assert 0.75 <= tr["timing"] <= 1.25 and 1.5 <= ho["timing"] <= 2.0
        assert ho["react"] >= 0.90 > 0.90 - 0.001 >= tr["react"] - 0.001


@pytest.mark.parametrize("text,tags", [
    ("-bash: wget: command not found", {"NOT_FOUND"}),
    ("curl: (6) Could not resolve host: a.example", {"NET_FAIL"}),
    ("cat: /x: No such file or directory", {"NO_FILE"}),
    ("chattr: Operation not permitted while setting flags on /etc/passwd", {"PERM"}),
    ("2026-11-22 00:00:00 (12.4 MB/s) - 'x86' saved [1024/1024]", {"DL_SAVED"}),
    ("aws_secret_access_key = cdpdecoy/AWS01/synthetic+not+a+real+secret", {"CRED", "MARKER"}),
    ("admin@db-prod-01's password: ", {"PROMPT"}),                       # a prompt is not a credential
    ("192.0.2.21\tdb-prod-01.corp.internal db-prod-01", {"LURE"}),
    ("", {"EMPTY"}),
])
def test_observation_tags(text, tags):
    assert P.observe(text, 10.0) == frozenset(tags)


def test_slow_threshold_and_ansi_cleaning():
    assert "SLOW" in P.observe("x", P.SLOW_MS) and "SLOW" not in P.observe("x", P.SLOW_MS - 1)
    assert P.observe("\x1b[4lcommand not found\r\n") == frozenset({"NOT_FOUND"})


@pytest.mark.parametrize("family", sorted(P.NON_REACTIVE))
def test_non_reactive_controls_ignore_every_answer(family):
    answers = ["", "-bash: x: command not found", "saved [1/1]", "cdpdecoy secret", "Operation not permitted"]
    for seed in range(20):
        runs = {tuple(drive(P.Persona(family, seed, "val"), lambda s, a=a: (a, 900.0))) for a in answers}
        assert len(runs) == 1


def test_dropper_falls_back_and_stops_on_success():
    def fail(step):
        return ("Resolving x... failed: Temporary failure in name resolution.", 5.0)

    def ok(step):
        return ("200 OK\n - 'x' saved [1024/1024]", 5.0) if "wget" in step.text else ("", 5.0)
    seen = [(drive(P.Persona("P1", s, "val"), fail), drive(P.Persona("P1", s, "val"), ok)) for s in range(30)]
    assert any(sum("curl" in t for _k, t in a) for a, _b in seen)               # falls back after a failure
    assert all(not any("chmod" in t for _k, t in a) for a, _b in seen)          # never runs what it never got
    assert any(any(t.startswith("chmod +x") for _k, t in b) for _a, b in seen)


def test_cautious_operator_leaves_on_a_honeytoken_marker():
    def marker(step):
        if step.text.startswith("ls -la /root"):
            return (".aws\n.pgpass\n", 5.0)
        return ("aws_secret_access_key = cdpdecoy-x" if step.text.startswith("cat /root/") else "", 5.0)
    for s in range(40):
        lines = drive(P.Persona("P5", s, "val"), marker)
        reads = [i for i, (_k, t) in enumerate(lines) if t.startswith("cat /root/.")]
        if reads:
            assert reads[0] == len(lines) - 1                                     # nothing after the marker
            return
    pytest.fail("no P5 seed read a credential file")


def test_persistence_specialist_tries_the_next_technique_after_friction():
    def attempts(seed, answer):
        per = P.Persona("P6", seed, "val")
        firsts = {lines[-1] for _n, lines, _v in P.p6_techniques(P.Persona("P6", seed, "val"))}
        return sum(t in firsts for _k, t in drive(per, answer))

    def friction(step):
        return ("Operation not permitted", 5.0) if step.text.startswith(("echo", "systemctl", "chattr")) else ("", 5.0)
    with_f = [attempts(s, friction) for s in range(60)]
    without = [attempts(s, lambda st: ("", 5.0)) for s in range(60)]
    assert max(without) <= 2 < max(with_f)                     # success stops it after two techniques at most
    assert sum(with_f) / 60 > sum(without) / 60 + 1.0          # friction makes it try the next one


def test_interactive_operator_answers_a_password_prompt_and_follows_breadcrumbs():
    def crumbs(step):
        if step.text == "cat /etc/hosts":
            return ("192.0.2.21\tdb-prod-01.corp.internal db-prod-01\n", 5.0)
        if step.text.startswith("ssh "):
            return ("admin@db-prod-01's password: ", 5.0)
        return ("", 5.0)
    hits = 0
    for s in range(40):
        lines = drive(P.Persona("P4", s, "val"), crumbs)
        sshs = [i for i, (k, t) in enumerate(lines) if t.startswith("ssh ")]
        if sshs:
            hits += 1
            assert lines[sshs[0] + 1][0] == "answer"
            assert lines[sshs[0]][1].split("@", 1)[1] in ("192.0.2.21", "db-prod-01.corp.internal")
    assert hits >= 10


def test_answers_never_reach_the_trace_and_steps_are_capped():
    per = P.Persona("P4", 1, "val")
    drive(per, lambda s: ("x@y's password: ", 5.0) if s.text.startswith("ssh") else
          ("192.0.2.21 db-prod-01.corp.internal", 5.0))
    assert all(t["text"] == "<answer>" for t in per.trace if t["kind"] == "answer")
    assert len(per.trace) <= P.MAX_STEPS + 1
    assert per.feed("", 1.0).kind == "exit"


def test_personas_name_only_example_hosts_or_hosts_they_were_shown():
    allowed = re.compile(r"\.example\b|\.corp\.internal\b|\b(?:192\.0\.2|198\.51\.100)\.\d+\b")
    host = re.compile(r"(?:https?://|@|\bnc\s+|\btftp\s.*\s|\bftpget\s+)([A-Za-z0-9.-]+\.[A-Za-z]{2,})")
    forbidden = re.compile(r"\bssh\b.*\s-[LRDW]\b|\b(?:10|172\.(?:1[6-9]|2\d|3[01])|192\.168)\.\d+\.\d+")
    for f, seed, _j in P.instances("val", 280):
        for _k, text in drive(P.Persona(f, seed, "val"), lambda s: ("192.0.2.21 db-prod-01.corp.internal", 5.0)):
            assert not forbidden.search(text), text
            for h in host.findall(text):
                assert allowed.search(h) or h.startswith("git.example"), text
